"""Optional trusted result-to-library adapter. Files are immutable private copies."""
import hashlib,json,logging,os,re,stat,tempfile,threading
from pathlib import Path
from . import jobs,library,extensions
from .settings import config,file_sha256,digest,atomic_json,lock_file,is_id

_LOCK=threading.RLock();_STATUS_LOCK=threading.Lock();_THREAD=None;_RESCAN=False;_IMPORTS=set()
_STATUS={'done':0,'total':0,'failed':0,'error':None}

def enabled(c=None):
    return extensions.is_enabled('library_results',c)

def _require_enabled(c=None):
    if not enabled(c):raise ValueError('Автодобавление в библиотеку отключено.')

def status():
    with _STATUS_LOCK:return {**_STATUS,'running':bool(_THREAD is not None and _THREAD.is_alive() or any(t.is_alive() for t in _IMPORTS))}

def _state(**values):
    with _STATUS_LOCK:_STATUS.update(values)

def _metadata(job):
    provider=next((p for p in job.get('settings',{}).get('providers',[]) if p['id']==job['provider']),{})
    data={'version':library.RESULT_VERSION,'source_file_id':job['file_id'],'source_book_id':None,'mode':job['mode'],'source':job['source'],'target':job['target'],'provider':job['provider'],'provider_label':job['provider_label'],'configured_model':provider.get('model'),'created':job['updated'],'warnings':(job.get('report') or {}).get('warnings',[])};library.validate_result(job['id'],data)
    with jobs.connection() as db:
        source=db.execute('SELECT file_id FROM books WHERE file_id=?',(job['file_id'],)).fetchone()
        if not source:
            try:source=db.execute('SELECT file_id FROM books WHERE sha256=?',(file_sha256(jobs.original(job['file_id'])),)).fetchone()
            except (FileNotFoundError,ValueError):logging.warning('Original of ready result is unavailable for linking')
    data['source_book_id']=source['file_id'] if source else None;return data

def _copy(source,directory,fmt,expected,c):
    target=directory/('original.'+fmt)
    if target.is_symlink() or any(p.is_symlink() for p in directory.iterdir()):raise ValueError('В копии результата обнаружена ссылка.')
    if target.exists():
        if not target.is_file() or file_sha256(target)!=expected:raise ValueError('Копия результата отличается от ожидаемого файла.')
        return target
    if any(directory.glob('original.*')):raise ValueError('В каталоге уже есть другой оригинал.')
    jobs.ensure_space(source.stat().st_size,c);fd,name=tempfile.mkstemp(prefix='.result-',dir=directory);tmp=Path(name)
    try:
        checksum=hashlib.sha256()
        with os.fdopen(fd,'wb') as out,source.open('rb') as incoming:
            while chunk:=incoming.read(1024*1024):jobs.ensure_space(len(chunk),c);out.write(chunk);checksum.update(chunk)
            out.flush();os.fsync(out.fileno())
        if checksum.hexdigest()!=expected:raise ValueError('Результат изменился во время копирования. Повторите добавление.')
        try:os.link(tmp,target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or file_sha256(target)!=expected:raise ValueError('Файл результата уже существует с другим содержимым.') from None
    finally:tmp.unlink(missing_ok=True)
    return target

def _register(identity,c):
    _require_enabled()
    job=jobs.getjob(identity)
    if job.get('state')!='done' or job.get('id')!=identity:raise ValueError('Документ ещё не готов или сведения задания повреждены.')
    directory=jobs.job_dir(identity);name=job.get('output');fmt=job.get('format')
    if (jobs.DATA/'jobs').is_symlink() or (jobs.DATA/'files').is_symlink() or directory.is_symlink() or directory.resolve().parent!=(jobs.DATA/'jobs').resolve() or not isinstance(name,str) or Path(name).name!=name or not name or '\\' in name or fmt not in c['formats']['output']:raise ValueError('Некорректный файл результата.')
    source=directory/name
    if source.is_symlink() or not source.is_file() or source.suffix.lower()!='.'+fmt:raise ValueError('Файл результата не найден или недопустим.')
    sha=file_sha256(source);library.init();data=_metadata(job);library.validate_result(identity,data)
    with jobs.connection() as db:existing=db.execute('SELECT file_id FROM books WHERE sha256=?',(sha,)).fetchone()
    if existing:
        _require_enabled()
        book=library.link_result(existing['file_id'],identity,data)
    else:
        file_id=digest(['bookbridge-library-result-v1',identity,sha])[:32];folder=jobs.source_directory(file_id);folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        marker=folder/jobs.RESULT_MARKER;expected={'version':1,'job_id':identity,'sha256':sha}
        if marker.is_symlink() or marker.with_suffix(marker.suffix+'.tmp').is_symlink():raise ValueError('Недопустимая ссылка в происхождении копии.')
        if marker.exists():
            if not marker.is_file() or marker.stat().st_size>1024 or json.loads(marker.read_text(encoding='utf-8'))!=expected:raise ValueError('Происхождение копии не совпадает с результатом.')
        else:
            if any(p.name!=marker.name+'.tmp' for p in folder.iterdir()):raise ValueError('Каталог копии уже занят неизвестными данными.')
            atomic_json(marker,expected,private=True)
        original=_copy(source,folder,fmt,sha,c);display=Path(job['name']).stem+' · '+job['target']+'.'+fmt;meta_path=folder/'meta.json'
        if meta_path.is_symlink() or (folder/'document.json').is_symlink():raise ValueError('Недопустимые данные копии результата.')
        meta=jobs.getfile(file_id) if meta_path.is_file() else {}
        if meta.get('state')!='ready':jobs.analyse(file_id,original,display);meta=jobs.getfile(file_id)
        if meta.get('state')!='ready':raise ValueError(meta.get('error') or 'Не удалось прочитать готовый результат.')
        if file_sha256(original)!=sha:raise ValueError('Контрольная сумма копии результата не совпала.')
        _require_enabled()
        book=library.register(file_id,output=(identity,data))
    latest=jobs.getjob(identity);report=latest.get('report') or {};warning=latest.get('library_warning')
    if warning:report['warnings']=[w for w in report.get('warnings',[]) if w!=warning]
    jobs.update(identity,library_book_id=book['id'],library_state='trashed' if book['trashed'] else 'ready',library_error=None,library_warning=None,report=report)
    return book

def register(identity):
    c=config()
    _require_enabled(c)
    if not is_id(identity):raise ValueError('Укажите готовое задание.')
    worker=threading.current_thread()
    with _STATUS_LOCK:_IMPORTS.add(worker)
    try:
        with _LOCK:
            # Windows has no O_NOFOLLOW: a link in place of the lock is refused before it is opened.
            if (jobs.DATA/'library-results.lock').is_symlink():raise OSError('library lock is a link')
            fd=os.open(jobs.DATA/'library-results.lock',os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
            with os.fdopen(fd,'r+') as lock:
                if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):raise ValueError('Повреждён файл блокировки библиотеки.')
                lock_file(lock)
                return _register(identity,c)
    finally:
        with _STATUS_LOCK:_IMPORTS.discard(worker)

def after_job(identity):
    if not enabled():return
    c=config();jobs.update(identity,library_state='adding',message=c['ui']['copy']['status_result_adding'])
    try:return register(identity)
    except Exception as error:
        if not enabled():jobs.update(identity,library_state='disabled',message=c['ui']['copy']['status_document_ready']);return
        logging.warning('Ready result was not added (type=%s)',type(error).__name__);job=jobs.getjob(identity);report=job.get('report') or {};warning=c['ui']['copy']['error_result_library']
        if warning not in report.setdefault('warnings',[]):report['warnings'].append(warning)
        jobs.update(identity,library_state='error',library_error=True,library_warning=warning,report=report)
    finally:jobs.update(identity,message=c['ui']['copy']['status_document_ready'])

def _backfill(error_message):
    global _THREAD,_RESCAN
    try:
        while True:
            _state(done=0,total=0,failed=0,error=None)
            with jobs.connection() as db:rows=db.execute('SELECT id,data FROM jobs ORDER BY rowid').fetchall()
            ready=[];failed=0
            for row in rows:
                try:
                    job=json.loads(row['data'])
                    if not isinstance(job,dict):raise ValueError('job')
                    if job.get('state')=='done':ready.append(row['id'])
                except (ValueError,TypeError):failed+=1;logging.warning('Result backfill: unreadable job metadata')
            _state(total=len(ready),failed=failed,error=error_message if failed else None)
            for n,identity in enumerate(ready,1):
                if not enabled():break
                try:
                    book=after_job(identity)
                    if not enabled():break
                    if book is None:failed+=1;_state(error=error_message)
                except Exception as error:
                    if not enabled():break
                    failed+=1;logging.warning('Result backfill failed (%s)',type(error).__name__);_state(error=error_message);jobs.update(identity,library_state='error',library_error=True)
                _state(done=n,failed=failed)
            with _STATUS_LOCK:
                if _RESCAN and enabled():_RESCAN=False;continue
                _RESCAN=False;_THREAD=None;return
    except Exception as error:
        logging.warning('Result backfill stopped (%s)',type(error).__name__);_state(error=error_message)
    finally:
        with _STATUS_LOCK:
            if _THREAD is threading.current_thread():_RESCAN=False;_THREAD=None

def start_backfill():
    global _THREAD,_RESCAN
    with _STATUS_LOCK:
        c=config()
        if not enabled(c):return
        if _THREAD is not None and _THREAD.is_alive():_RESCAN=True;return
        _STATUS.update(done=0,total=0,failed=0,error=None);_THREAD=threading.Thread(target=_backfill,args=(c['ui']['copy']['error_result_backfill'],),daemon=True,name='library-results');_THREAD.start()
