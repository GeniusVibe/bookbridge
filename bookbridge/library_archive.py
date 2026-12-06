"""Архив библиотеки: ZIP-экспорт и импорт, локальные резервные копии, каталог OPDS.
В архив попадают только файлы книг, сведения о книгах и пометки; ключи, data/secrets и настройки подключений не читаются вовсе."""
import functools,hashlib,json,logging,math,os,re,shutil,tempfile,threading,time,uuid,zipfile,zlib
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape
from . import annotated_copy,annotations,bookmarks,extensions,jobs,library
from .archives import read_member,scan,validate_limits
from .exporters import esc
from .settings import ID as HEX,atomic_json,config,file_sha256,replace_file

TYPE='bookbridge.library-archive';FORMAT=1;ROUTE='/api/library_archive/'
SHA=re.compile('[a-f0-9]{64}')
PATH=re.compile(r'books/([a-f0-9]{32})/(original\.[a-z0-9]{1,8}|marks\.json)')
BROKEN=(zipfile.BadZipFile,zlib.error,EOFError,NotImplementedError,RuntimeError,OSError,UnicodeDecodeError,json.JSONDecodeError)
ATOM='application/atom+xml;profile=opds-catalog;kind=acquisition'
_BUSY=threading.Lock();_SLOCK=threading.Lock();_SCHED_LOCK=threading.Lock();_SCHED={'thread':None}
_STATE={'state':'idle','op':None,'message':'','done':0,'total':0,'result':None,'error':None}


def cfg(c=None):return (c or config())['library_archive']


def validate(c):
    s=c.get('library_archive');err=ValueError('Проверьте настройки архива библиотеки.')
    num=lambda d,k,lo,hi:type(d.get(k)) is int and lo<=d[k]<=hi
    if not isinstance(s,dict):raise err
    L,K,B,O=s.get('labels'),s.get('kinds'),s.get('backup'),s.get('opds')
    if not isinstance(L,dict) or not L or any(not isinstance(v,str) or not v.strip() for v in L.values()):raise err
    if not isinstance(K,list) or not K or len({k.get('id') for k in K if isinstance(k,dict)})!=len(K) or any(not isinstance(k,dict) or k.get('id') not in ('originals','marks','books_marks') or type(k.get('originals')) is not bool or type(k.get('marks')) is not bool or not (k['originals'] or k['marks']) or not isinstance(k.get('label'),str) or not isinstance(k.get('hint'),str) for k in K):raise err
    validate_limits(s.get('limits'))
    if not all(num(s,k,lo,hi) for k,lo,hi in (('max_upload_bytes',1,2**40),('chunk_bytes',4096,16777216),('meta_bytes',1024,2**30),('poll_ms',200,10000))) or not isinstance(s.get('stored_formats'),list) or any(not isinstance(f,str) for f in s['stored_formats']):raise err
    if not isinstance(B,dict) or B.get('kind') not in {k['id'] for k in K} or not num(B,'every_days',0,3650) or not num(B,'keep',1,1000) or not num(B,'check_seconds',10,86400) or not num(B,'startup_delay_seconds',0,3600) or not re.fullmatch('[A-Za-z0-9_-]+',str(B.get('folder'))) or not re.fullmatch('[a-z][a-z0-9-]*',str(B.get('prefix'))):raise err
    if not isinstance(O,dict) or any(not isinstance(O.get(k),str) or not O[k].strip() for k in ('title','search_label')) or not num(O,'page_size',1,1000):raise err
    annotated_copy.validate(c)


# ---------- состояние длинных операций ----------
def _set(**v):
    with _SLOCK:_STATE.update(v)


def status():
    with _SLOCK:return dict(_STATE)


def _begin(op):
    """Занимает архив для одной операции; состояние «идёт» видно сразу, до старта потока."""
    if not _BUSY.acquire(blocking=False):raise ValueError('Дождитесь завершения другой операции с архивом.')
    _set(state='running',op=op,message='',done=0,total=0,result=None,error=None)


def _end(**values):
    """Итог и освобождение архива под одной блокировкой: «готово» не бывает раньше, чем архив свободен."""
    with _SLOCK:_STATE.update(values);_BUSY.release()


def _run(fn):
    """Выполняет операцию и освобождает архив; ошибки превращаются в понятное сообщение."""
    try:outcome={'result':fn(lambda done,total,message='':_set(done=done,total=total,message=message)),'state':'done'}
    except ValueError as e:outcome={'error':str(e),'state':'error'}
    except BaseException as e:
        logging.warning('Archive operation failed (%s)',type(e).__name__);outcome={'error':'Не удалось выполнить операцию с архивом. Изменения отменены.','state':'error'}
    _end(**outcome)


def _start(op,fn):
    _begin(op);threading.Thread(target=_run,args=(fn,),daemon=True).start()


# ---------- экспорт ----------
def _source(file_id):
    """(файл оригинала или None, есть ли link.json). jobs.original не вызывается: для подключённой книги он ходит к источнику, а большой файл копировать нельзя."""
    try:
        d=jobs.source_directory(file_id);files=[p for p in d.glob('original.*') if p.is_file() and not p.is_symlink()]
    except (ValueError,OSError):return None,False
    return (files[0] if len(files)==1 else None),(d/'link.json').is_file()


def plan(kind_id,book_id=None):
    """Что попадёт в архив: решается до начала записи, чтобы ошибка вернулась обычным ответом."""
    s=cfg();kind=next((k for k in s['kinds'] if k['id']==kind_id),None)
    if kind is None:raise ValueError('Выберите вид архива.')
    if book_id is not None:library.get_book(book_id)
    lim=s['limits'];budget=lim['max_total_bytes']-s['meta_bytes'];entries=lim['max_entries']-1
    with jobs.connection() as db:
        rows=db.execute('SELECT * FROM books'+(' WHERE file_id=?' if book_id else '')+' ORDER BY added,file_id',(book_id,) if book_id else ()).fetchall()
        marked={r[0] for r in db.execute('SELECT book_id FROM reader_annotations WHERE deleted=0 UNION SELECT book_id FROM reader_bookmarks')}
    items=[]
    for r in rows:
        has=bool(kind['marks'] and r['file_id'] in marked)
        if not has and not kind['originals']:continue
        src,linked=_source(r['file_id']);size=src.stat().st_size if src else 0
        why=None if not kind['originals'] else 'linked' if src is None and linked else 'missing' if src is None else 'too_large' if size>lim['max_member_bytes'] else 'archive_limit' if size>budget or entries<1 else None
        stored=kind['originals'] and why is None
        if stored:budget-=size;entries-=1
        entries-=has
        if entries<0:raise ValueError('В архиве слишком много файлов. Экспортируйте книги по одной.')
        items.append({'row':dict(r),'src':src if stored else None,'size':size if stored else 0,'why':why,'marks':has})
    return {'kind':kind,'scope':'book' if book_id else 'library','items':items}


def _marks(book_id):
    with jobs.connection() as db:
        a=[dict(r) for r in db.execute('SELECT id,anchor,color,note,created FROM reader_annotations WHERE book_id=? AND deleted=0 ORDER BY created,id',(book_id,))]
        m=[dict(r) for r in db.execute('SELECT id,location,label,created FROM reader_bookmarks WHERE book_id=? ORDER BY created,id',(book_id,))]
    for r in a:r['anchor']=json.loads(r['anchor'])
    for r in m:r['location']=json.loads(r['location'])
    return {'annotations':a,'bookmarks':m}


def _put(z,name,src,deflate,chunk):
    """Пишет файл в архив потоком и считает SHA-256 тех же байт; оригинал не перекодируется."""
    st=src.stat();zi=zipfile.ZipInfo(name,time.localtime(max(st.st_mtime,315619200))[:6])
    zi.compress_type=zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED;zi.file_size=st.st_size;zi.external_attr=0o600<<16
    h=hashlib.sha256();n=0
    with src.open('rb') as f,z.open(zi,'w') as w:
        while b:=f.read(chunk):h.update(b);w.write(b);n+=len(b)
    return h.hexdigest(),n


def _file_name(name):
    """Имя для манифеста: одно странное имя не должно сделать всю копию невосстановимой."""
    clean=re.sub(r'[\x00-\x1f\\/]','_',name);return clean if clean and Path(clean).name==clean else 'book'


def _squeezable(src,chunk,limit):
    """Сжатие выше предела импорта сделало бы свою же копию «подозрительной»: такой файл хранится как есть."""
    with src.open('rb') as f:head=f.read(chunk)
    return 2*len(head)<limit*len(zlib.compress(head))


def _entry(it,digest):
    r=it['row'];f=it['src']
    try:location=json.loads(r['location']) if r['location'] else None
    except ValueError:location=None
    return {'id':r['file_id'],'title':r['title'],'author':r['author'],'name':_file_name(r['name']),'format':r['format'],'pages':r['pages'],'characters':r['characters'],'sha256':digest or r['sha256'],'progress':r['progress'],'position':r['position'],'location':location,'trashed':bool(r['trashed']),'stored':'file' if f else 'metadata','reason':it['why'],'linked':it['why']=='linked','ext':f.suffix[1:].lower() if f else None,'marks':it['marks']}


def write_zip(out,p,progress=None):
    """Потоковая запись в любой файл или сокет; манифест идёт последним, когда известны все суммы."""
    s=cfg();chunk=s['chunk_bytes'];total=len(p['items'])
    man={'type':TYPE,'format_version':FORMAT,'app':'BookBridge','created':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'kind':p['kind']['id'],'scope':p['scope'],'books':[],'files':[]}
    with zipfile.ZipFile(out,'w') as z:
        for n,it in enumerate(p['items']):
            if progress:progress(n,total,it['row']['title'])
            i=it['row']['file_id'];digest=None
            if it['src']:
                ext=it['src'].suffix[1:].lower();name=f'books/{i}/original.{ext}'
                digest,size=_put(z,name,it['src'],ext not in s['stored_formats'] and _squeezable(it['src'],chunk,s['limits']['max_compression_ratio']),chunk);man['files'].append({'path':name,'size':size,'sha256':digest,'role':'original'})
            if it['marks']:
                data=json.dumps(_marks(i),ensure_ascii=False).encode();name=f'books/{i}/marks.json'
                z.writestr(name,data,zipfile.ZIP_DEFLATED);man['files'].append({'path':name,'size':len(data),'sha256':hashlib.sha256(data).hexdigest(),'role':'marks'})
            man['books'].append(_entry(it,digest))
        z.writestr('manifest.json',json.dumps(man,ensure_ascii=False,indent=1).encode(),zipfile.ZIP_DEFLATED)
    reasons={}
    for b in man['books']:
        if b['reason']:reasons[b['reason']]=reasons.get(b['reason'],0)+1
    return {'books':total,'files':sum(f['role']=='original' for f in man['files']),'metadata_only':sum(b['stored']!='file' for b in man['books'] if b['reason']),'reasons':reasons}


# ---------- проверка и импорт ----------
def _manifest(m,infos,formats):
    bad=ValueError('Манифест архива содержит неверные данные.')
    if not isinstance(m,dict) or m.get('type')!=TYPE or type(m.get('format_version')) is not int:raise ValueError('Это не архив библиотеки BookBridge.')
    if not 1<=m['format_version']<=FORMAT:raise ValueError('Версия формата архива не поддерживается этой версией BookBridge.')
    books,files=m.get('books'),m.get('files')
    if not isinstance(books,list) or not isinstance(files,list):raise bad
    sizes={i.filename:i.file_size for i in infos};paths={}
    for f in files:
        if not isinstance(f,dict) or set(f)!={'path','size','sha256','role'} or not isinstance(f['path'],str) or not PATH.fullmatch(f['path']) or f['path'] in paths or type(f['size']) is not int or sizes.get(f['path'])!=f['size'] or not isinstance(f['sha256'],str) or not SHA.fullmatch(f['sha256']) or f['role']!=('marks' if f['path'].endswith('marks.json') else 'original'):raise bad
        paths[f['path']]=f
    if set(paths)|{'manifest.json'}!=set(sizes):raise ValueError('Список файлов манифеста не совпадает с архивом.')
    ids=set()
    for b in books:
        if not isinstance(b,dict) or not isinstance(b.get('id'),str) or not HEX.fullmatch(b['id']) or b['id'] in ids or not isinstance(b.get('sha256'),str) or not SHA.fullmatch(b['sha256']) or b.get('stored') not in ('file','metadata') or any(not isinstance(b.get(k),str) for k in ('title','author','name')) or not b['name'] or Path(b['name']).name!=b['name'] or '\\' in b['name'] or any(ord(c)<32 for c in b['name']):raise bad
        ids.add(b['id']);original=f"books/{b['id']}/original.{b.get('ext')}"
        if (b['stored']=='file')!=(original in paths) or b['stored']=='file' and (b['ext'] not in formats or paths[original]['sha256']!=b['sha256']) or (f"books/{b['id']}/marks.json" in paths)!=bool(b.get('marks')):raise bad
    if any(PATH.fullmatch(p).group(1) not in ids for p in paths):raise bad
    return m


def _marks_data(d):
    if not isinstance(d,dict) or not isinstance(d.get('annotations'),list) or not isinstance(d.get('bookmarks'),list) or any(not isinstance(a,dict) or set(a)!={'id','anchor','color','note','created'} for a in d['annotations']) or any(not isinstance(a,dict) or set(a)!={'id','location','label','created'} for a in d['bookmarks']):raise ValueError('Файл пометок содержит неверные данные.')
    return d


def check(path):
    """Полная проверка без записи в библиотеку: ZIP, пределы, манифест, пути, SHA-256 каждого файла, формат пометок."""
    s=cfg();lim=s['limits'];formats=set(config()['formats']['input']);marks={}
    try:
        with zipfile.ZipFile(path) as z:
            infos,names=scan(z,lim)
            if 'manifest.json' not in names:raise ValueError('В архиве нет манифеста.')
            m=_manifest(json.loads(read_member(z,'manifest.json',s['meta_bytes'])),infos,formats)
            for f in m['files']:
                if f['role']=='marks' and f['size']>s['meta_bytes']:raise ValueError('Файл пометок слишком велик.')
                h=hashlib.sha256();n=0;parts=[]
                with z.open(f['path']) as r:
                    while b:=r.read(s['chunk_bytes']):
                        n+=len(b);h.update(b)
                        if n>f['size']:break
                        if f['role']=='marks':parts.append(b)
                if n!=f['size'] or h.hexdigest()!=f['sha256']:raise ValueError('Контрольная сумма не совпала: архив повреждён или изменён.')
                if f['role']=='marks':marks[PATH.fullmatch(f['path']).group(1)]=_marks_data(json.loads(b''.join(parts)))
    except BROKEN:raise ValueError('Архив повреждён или не является архивом BookBridge.') from None
    return {'manifest':m,'marks':marks,'files':{f['path']:f for f in m['files']},'summary':{'kind':str(m.get('kind'))[:40],'books':len(m['books']),'files':sum(f['role']=='original' for f in m['files']),'marks':sum(len(v['annotations'])+len(v['bookmarks']) for v in marks.values())}}


def _sql(sql,*params):
    with jobs.connection() as db:db.execute(sql,params)


def _forget(ident):
    shutil.rmtree(jobs.file_dir(ident),ignore_errors=True)
    for table,column in (('books','file_id'),('book_outputs','file_id'),('location_writers','book_id'),('reader_annotations','book_id'),('reader_bookmarks','book_id')):_sql(f'DELETE FROM {table} WHERE {column}=?',ident)


def _rollback(undo):
    for step in reversed(undo):
        try:step()
        except Exception as e:logging.warning('Import rollback step failed (%s)',type(e).__name__)


def _try(fn,*args):
    try:fn(*args)
    except (ValueError,TypeError):pass


def _free(ident):
    with jobs.connection() as db:taken=db.execute('SELECT 1 FROM books WHERE file_id=?',(ident,)).fetchone()
    return not taken and not jobs.file_dir(ident).exists()


def _unpack(z,f,dst,sha,chunk):
    h=hashlib.sha256()
    with z.open(f['path']) as r,open(dst,'xb') as w:
        while block:=r.read(chunk):h.update(block);w.write(block)
        w.flush();os.fsync(w.fileno())
    if h.hexdigest()!=sha:raise ValueError('Контрольная сумма книги не совпала.')


def _heal(z,ident,b,p,chunk):
    """Книга уже есть: потерянный или повреждённый файл возвращается из архива, а запись, пустая после потери базы, дополняется."""
    d=jobs.file_dir(ident);kept=next(d.glob('original.*'),None)
    if b['stored']=='file' and not (d/jobs.LINK_FILE).is_file() and (kept is None or file_sha256(kept)!=b['sha256']):
        f=p['files'][f"books/{b['id']}/original.{b['ext']}"];jobs.ensure_space(f['size']);d.mkdir(parents=True,exist_ok=True)
        part=d/'.restore.part';part.unlink(missing_ok=True)
        try:
            _unpack(z,f,part,b['sha256'],chunk)
            if kept is not None:kept.unlink()
            replace_file(part,d/('original.'+b['ext']))
        finally:part.unlink(missing_ok=True)
        if not (d/'document.json').is_file():jobs.analyse(ident,d/('original.'+b['ext']),b['name'])
    book=library.get_book(ident)
    if not book.get('progress') and not book.get('location'):
        _try(library.update_details,ident,b['title'],b['author']);_try(library.set_progress,ident,b.get('progress'));_try(library.set_position,ident,b.get('position'));_try(library.set_location,ident,b.get('location'))


def _place(z,b,p,res,undo,chunk):
    """Находит книгу по SHA-256 или добавляет её из архива; возвращает идентификатор книги в библиотеке."""
    with jobs.connection() as db:row=db.execute('SELECT file_id FROM books WHERE sha256=?',(b['sha256'],)).fetchone()
    if row:_heal(z,row['file_id'],b,p,chunk);res['duplicates']+=1;return row['file_id']
    if b['stored']!='file':raise ValueError('Книги нет в библиотеке, а её файла нет в архиве'+(' (подключена из папки).' if b.get('linked') else '.'))
    f=p['files'][f"books/{b['id']}/original.{b['ext']}"];ident=b['id'] if _free(b['id']) else uuid.uuid4().hex
    jobs.ensure_space(f['size']);d=jobs.file_dir(ident);d.mkdir(parents=True)
    try:
        dst=d/('original.'+b['ext']);_unpack(z,f,dst,b['sha256'],chunk)
        atomic_json(d/'meta.json',{'id':ident,'name':b['name'],'state':'reading'});jobs.analyse(ident,dst,b['name'])
        if jobs.getfile(ident).get('state')!='ready':raise ValueError('Книгу не удалось прочитать.')
        with jobs.connection() as db:row=db.execute('SELECT file_id FROM books WHERE sha256=?',(b['sha256'],)).fetchone()
        if row is None:raise ValueError('Книгу не удалось добавить в библиотеку.')
    except BaseException:_forget(ident);raise
    if row['file_id']!=ident:_forget(ident);res['duplicates']+=1;return row['file_id']
    undo.append(functools.partial(_forget,ident))
    _try(library.update_details,ident,b['title'],b['author']);_try(library.set_progress,ident,b.get('progress'));_try(library.set_position,ident,b.get('position'));_try(library.set_location,ident,b.get('location'))
    if b.get('trashed') is True:_try(library.set_trashed,ident,True)
    res['added']+=1;return ident


def _stamp(v):return float(v) if type(v) in (int,float) and math.isfinite(v) else time.time()


def _mark_id(db,table,candidate):
    return candidate if isinstance(candidate,str) and HEX.fullmatch(candidate) and not db.execute(f'SELECT 1 FROM {table} WHERE id=?',(candidate,)).fetchone() else uuid.uuid4().hex


def _merge(tid,marks,res,undo):
    """Пометки и закладки добавляются к уже имеющимся; совпавшие по положению не дублируются и не перезаписываются."""
    if not marks:return
    meta=jobs.getfile(tid);limit=config()['ui']['quick_translation']['max_chars']
    try:opts=annotations.options()
    except ValueError:opts=None
    with jobs.connection() as db:
        for a in marks['annotations']:
            try:
                if opts is None:raise ValueError('off')
                anchor=annotations.validate_content(a['anchor'],a['color'],a['note'],meta,opts,limit)
            except (ValueError,TypeError):res['invalid_marks']+=1;continue
            old=db.execute('SELECT id,deleted FROM reader_annotations WHERE book_id=? AND anchor=?',(tid,anchor)).fetchone()
            if old and not old['deleted']:continue
            if old:
                db.execute('UPDATE reader_annotations SET deleted=0,color=?,note=? WHERE id=?',(a['color'],a['note'],old['id']));undo.append(functools.partial(_sql,'UPDATE reader_annotations SET deleted=1 WHERE id=?',old['id']))
            else:
                i=_mark_id(db,'reader_annotations',a['id']);db.execute('INSERT INTO reader_annotations(id,book_id,anchor,color,note,created) VALUES(?,?,?,?,?,?)',(i,tid,anchor,a['color'],a['note'],_stamp(a['created'])));undo.append(functools.partial(_sql,'DELETE FROM reader_annotations WHERE id=?',i))
            res['annotations']+=1
        for m in marks['bookmarks']:
            try:location=bookmarks._validate_location(m['location'],meta);label=bookmarks._validate_label(m['label'])
            except (ValueError,TypeError):res['invalid_marks']+=1;continue
            key=json.dumps(location,ensure_ascii=False)
            if db.execute('SELECT 1 FROM reader_bookmarks WHERE book_id=? AND location=?',(tid,key)).fetchone():continue
            i=_mark_id(db,'reader_bookmarks',m['id']);db.execute('INSERT INTO reader_bookmarks(id,book_id,location,label,created) VALUES(?,?,?,?,?)',(i,tid,key,label,_stamp(m['created'])));undo.append(functools.partial(_sql,'DELETE FROM reader_bookmarks WHERE id=?',i));res['bookmarks']+=1


def apply(path,p,progress=None):
    """Запись после успешной проверки. Неожиданный сбой откатывает всё уже добавленное; нечитаемая книга пропускается с причиной."""
    chunk=cfg()['chunk_bytes'];res={'added':0,'duplicates':0,'annotations':0,'bookmarks':0,'invalid_marks':0,'skipped':[]};undo=[];books=p['manifest']['books']
    try:
        with zipfile.ZipFile(path) as z:
            for n,b in enumerate(books):
                if progress:progress(n,len(books),b['title'])
                try:tid=_place(z,b,p,res,undo,chunk)
                except ValueError as e:res['skipped'].append({'id':b['id'],'title':b['title'],'reason':str(e)});continue
                _merge(tid,p['marks'].get(b['id']),res,undo)
    except BaseException:_rollback(undo);raise
    res['skipped_count']=len(res['skipped']);res['skipped']=res['skipped'][:20];return res


def import_file(path,progress=None):
    return apply(path,check(path),progress)


# ---------- резервные копии ----------
def _folder():
    d=jobs.DATA/cfg()['backup']['folder']
    if d.is_symlink():raise ValueError('Папка резервных копий недопустима.')
    return d


def _backups():
    """Файлы копий от старых к новым: имя содержит время, поэтому порядок имён хронологический."""
    b=cfg()['backup'];d=_folder();pattern=re.compile(re.escape(b['prefix'])+r'-\d{8}-\d{6}-\d{6}\.zip')
    return sorted(p for p in d.iterdir() if pattern.fullmatch(p.name) and p.is_file() and not p.is_symlink()) if d.is_dir() else []


def _originals(path):
    try:
        with zipfile.ZipFile(path) as z:return sum('/original.' in n for n in z.namelist())
    except BROKEN:return 0


def make_backup(progress=None):
    b=cfg()['backup'];p=plan(b['kind']);jobs.ensure_space(sum(it['size'] for it in p['items']))
    now=time.time();d=_folder();d.mkdir(exist_ok=True,mode=0o700);name=f"{b['prefix']}-{time.strftime('%Y%m%d-%H%M%S',time.localtime(now))}-{int(now*1e6)%1000000:06d}.zip";part=d/(name+'.part')
    try:
        with open(part,'wb') as out:stats=write_zip(out,p,progress);out.flush();os.fsync(out.fileno())
        check(part)  # копию, которую нельзя восстановить, надо увидеть сейчас, а не в день беды
        os.chmod(part,0o600);replace_file(part,d/name)
    finally:part.unlink(missing_ok=True)
    kept=_backups();recent=max(map(_originals,kept[-b['keep']:]));spared=next((f for f in reversed(kept[:-b['keep']]) if _originals(f)>recent),None)
    for old in kept[:-b['keep']]:
        if old==spared:continue  # копия после потери файлов не вытесняет ту, где они ещё есть
        try:old.unlink(missing_ok=True)
        except OSError:logging.warning('Old backup could not be removed')
    return {'name':name,'size':(d/name).stat().st_size,**stats}


def list_backups():
    s=cfg();rows=[]
    for p in reversed(_backups()):
        st=p.stat();row={'name':p.name,'size':st.st_size,'created':st.st_mtime,'books':None,'metadata_only':None}
        try:
            with zipfile.ZipFile(p) as z:m=json.loads(read_member(z,'manifest.json',s['meta_bytes']))
            row.update(books=len(m['books']),metadata_only=sum(x['stored']!='file' for x in m['books']),kind=m['kind'])
        except BROKEN+(KeyError,TypeError):row['error']=True
        rows.append(row)
    return rows


def _backup_path(name):
    b=cfg()['backup'];p=_folder()/str(name)
    if not re.fullmatch(re.escape(b['prefix'])+r'-\d{8}-\d{6}-\d{6}\.zip',str(name)) or p.is_symlink() or not p.is_file():raise ValueError('Резервная копия не найдена.')
    return p


def restore(name,progress=None):
    return import_file(_backup_path(name),progress)


def due(now=None):
    every=cfg()['backup']['every_days'];files=_backups()
    return bool(every) and (not files or (now or time.time())-files[-1].stat().st_mtime>=every*86400)


def tick():
    """Один шаг расписания: копия делается, только если срок вышел и архив свободен."""
    if not due():return False
    try:_begin('backup')
    except ValueError:return False
    _run(make_backup);return True


def _loop():
    wait=cfg()['backup']['startup_delay_seconds']
    while True:
        time.sleep(wait)
        try:
            if not extensions.is_enabled('library_archive'):return
            wait=cfg()['backup']['check_seconds'];tick()
        except Exception as e:logging.warning('Backup schedule failed (%s)',type(e).__name__);wait=3600


def start_scheduler():
    with _SCHED_LOCK:
        if _SCHED['thread'] and _SCHED['thread'].is_alive():return
        _SCHED['thread']=threading.Thread(target=_loop,daemon=True);_SCHED['thread'].start()


def state():
    b=cfg()['backup'];rows=list_backups()
    return {'status':status(),'backups':rows,'next':rows[0]['created']+b['every_days']*86400 if rows and b['every_days'] else None}


# ---------- OPDS (только чтение) ----------
def _xml(v):return esc(str(v))


def _stamp_utc(t):return time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(t or 0))


def _link(rel,href,typ):return f'<link rel="{rel}" href="{escape(href,{chr(34):"&quot;"})}" type="{typ}"/>'


def opds(q,mime):
    s=cfg()['opds'];off=q.get('offset','0')
    if not off.isdigit():raise ValueError('Неверное смещение каталога.')
    off=int(off);term=q.get('q','');found=library.list_books(term)['books'];page=found[off:off+s['page_size']];tail=('q='+quote(term)) if term else ''
    head=[_link('self',ROUTE+'opds'+('?'+tail if tail else ''),ATOM),_link('start',ROUTE+'opds',ATOM),_link('search',ROUTE+'opds/search.xml','application/opensearchdescription+xml')]
    if off+len(page)<len(found):head.append(_link('next',f'{ROUTE}opds?offset={off+len(page)}'+('&'+tail if tail else ''),ATOM))
    rows=[]
    for b in page:
        src,linked=_source(b['id']);cover='/api/library/cover?id='+b['id']
        links=([_link('http://opds-spec.org/acquisition','/api/source?id='+b['id'],mime.get('.'+b['format'],'application/octet-stream'))] if src or linked else [])+[_link('http://opds-spec.org/image',cover,'image/png'),_link('http://opds-spec.org/image/thumbnail',cover,'image/png')]
        rows.append(f"<entry><title>{_xml(b['title'])}</title><id>urn:bookbridge:book:{b['id']}</id><updated>{_stamp_utc(b['added'])}</updated>"+(f"<author><name>{_xml(b['author'])}</name></author>" if b['author'] else '')+''.join(links)+'</entry>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom"><id>urn:bookbridge:library</id>'
            f"<title>{_xml(s['title'])}</title><updated>{_stamp_utc(max((b['added'] or 0 for b in found),default=0))}</updated><author><name>{_xml(s['title'])}</name></author>"+''.join(head)+''.join(rows)+'</feed>').encode()


def opensearch():
    s=cfg()['opds']
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">'
            f"<ShortName>{_xml(s['title'])}</ShortName><Description>{_xml(s['search_label'])}</Description><Url type=\"{ATOM}\" template=\"{ROUTE}opds?q={{searchTerms}}\"/></OpenSearchDescription>").encode()


# ---------- HTTP ----------
def _stream(self,write,filename):
    self.send_response(200);self.send_header('Content-Type','application/zip');self.send_header('Content-Disposition','attachment; filename="'+filename+'"');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
    if self.command!='HEAD':write(self.wfile)


def _send_file(path):
    def write(out):
        with open(path,'rb') as f:
            while block:=f.read(cfg()['chunk_bytes']):out.write(block)
    return write


def _book(book_id):
    """Книга с контрольной суммой и активными пометками: всё, что нужно отдельной выгрузке."""
    b=library.get_book(book_id)
    with jobs.connection() as db:b['sha256']=db.execute('SELECT sha256 FROM books WHERE file_id=?',(book_id,)).fetchone()[0]
    return b,_marks(book_id)


def _attach(self,kind,name,size,write,headers=()):
    self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(size));self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(name));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
    for key,value in headers:self.send_header(key,value)
    self.end_headers()
    if self.command!='HEAD':write(self.wfile)


def _annotated(self,book_id,mime):
    """Копия живёт только на время ответа: её папка удаляется сразу после отправки."""
    b,m=_book(book_id);folder=jobs.DATA/'tmp';folder.mkdir(exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory(prefix='copy-',dir=folder,ignore_cleanup_errors=True) as work:
        file,counts=annotated_copy.build(b,m,Path(work))
        _attach(self,mime.get(file.suffix,'application/octet-stream'),annotated_copy.copy_name(b),file.stat().st_size,_send_file(file),[('X-BookBridge-'+k.title(),str(v)) for k,v in counts.items()])


def get(self,path,q,services):
    name=path[len(ROUTE):]
    if name=='state':return self.result(state())
    if name=='status':return self.result(status())
    if name=='book':return self.result(annotated_copy.offer(*_book(q.get('id')),services.MIME))
    if name=='notes':
        b,m=_book(q.get('id'));data=annotated_copy.notes_text(b,m).encode();return _attach(self,'text/markdown; charset=utf-8',annotated_copy.notes_name(b),len(data),lambda out:out.write(data))
    if name=='annotated':return _annotated(self,q.get('id'),services.MIME)
    if name=='export':
        p=plan(q.get('kind'),q.get('id'));return _stream(self,lambda out:write_zip(out,p),f"bookbridge-{p['kind']['id']}-{(q.get('id') or 'library')[:8]}-{time.strftime('%Y%m%d')}.zip")
    if name=='backup':
        file=_backup_path(q.get('name'));return _stream(self,_send_file(file),file.name)
    if name=='opds':return self.result(opds(q,services.MIME),content_type=ATOM+'; charset=utf-8')
    if name=='opds/search.xml':return self.result(opensearch(),content_type='application/opensearchdescription+xml; charset=utf-8')
    self.result({'error':'Не найдено.'},404)


def _upload(self):
    s=cfg()
    try:length=int(self.headers.get('Content-Length','0'))
    except ValueError:length=0
    try:_begin('import')
    except ValueError:self.drain();raise
    tmp=None;started=False
    try:
        if not 0<length<=s['max_upload_bytes']:self.drain();raise ValueError('Файл архива пустой или больше допустимого размера.')
        jobs.ensure_space(2*length);folder=jobs.DATA/'tmp';folder.mkdir(exist_ok=True,mode=0o700);fd,tmp=tempfile.mkstemp(prefix='import-',suffix='.zip',dir=folder)
        with os.fdopen(fd,'wb') as out:
            left=length
            while left:
                block=self.rfile.read(min(s['chunk_bytes'],left))
                if not block:raise ValueError('Загрузка прервалась. Выберите файл повторно.')
                out.write(block);left-=len(block)
        p=check(tmp)

        def work(progress):
            try:return apply(tmp,p,progress)
            finally:Path(tmp).unlink(missing_ok=True)
        started=True;threading.Thread(target=_run,args=(work,),daemon=True).start()
        return self.result({'started':True,'summary':p['summary']})
    finally:
        if not started:
            if tmp:Path(tmp).unlink(missing_ok=True)
            _end(state='idle',op=None)


def post(self,path,q,services):
    name=path[len(ROUTE):]
    if name=='import':return _upload(self)
    body=self.body()
    if name=='backup':_start('backup',make_backup);return self.result({'started':True})
    if name=='restore':
        if not isinstance(body,dict) or set(body)!={'name'}:raise ValueError('Укажите резервную копию.')
        file=_backup_path(body['name']);_start('restore',lambda progress:import_file(file,progress));return self.result({'started':True})
    self.result({'error':'Не найдено.'},404)
