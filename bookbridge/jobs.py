import sqlite3,json,uuid,time,threading,re,hashlib,concurrent.futures,copy,logging,shutil
from pathlib import Path
from .settings import DATA,config,atomic_json,digest,ensure_space,fill_missing,read_json,is_id
from .documents import DOCUMENT_SCHEMA,extract
from .exporters import export
from . import extensions,providers
DB=DATA/'library.sqlite3';ACTIVE={};LOCK=threading.RLock();POOL=concurrent.futures.ThreadPoolExecutor(max_workers=config()['app']['max_parallel_jobs'])
RESULT_MARKER='result-origin.json'
LINK_FILE='link.json'

class Connection(sqlite3.Connection):
    """A with-block also closes: Windows cannot replace or delete a database that is still open."""
    def __exit__(self,*error):
        try:return super().__exit__(*error)
        finally:self.close()

def connection():
    c=sqlite3.connect(DB,timeout=30,factory=Connection);c.row_factory=sqlite3.Row;return c

def init():
    with connection() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, translation TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS memory(key TEXT PRIMARY KEY, text TEXT NOT NULL, translation TEXT NOT NULL, source TEXT, target TEXT)')

init()

def say(key,c=None,**values):return (c or config())['translation']['messages'][key].format(**values)

def recover():
    message=say('job_interrupted')
    with connection() as c:
        for row in c.execute('SELECT id,data FROM jobs').fetchall():
            v=json.loads(row['data'])
            if v['state'] in ('queued','running','exporting','cancelling'):v.update(state='paused',message=message);c.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(v,ensure_ascii=False),row['id']))

def stop():
    for event in ACTIVE.values():event.set()

def file_dir(identity):
    if not is_id(identity):raise ValueError('Файл не найден.')
    return DATA/'files'/identity

def source_directory(identity):
    directory=file_dir(identity)
    if directory.is_symlink() or directory.resolve().parent!=(DATA/'files').resolve():
        raise ValueError('Каталог вне данных или является ссылкой.')
    return directory

def original(identity):
    directory=source_directory(identity)
    original = None
    for entry in sorted(directory.iterdir()):
        if entry.is_symlink():
            raise ValueError("Недопустимая ссылка на файл.")
        if not entry.is_file() or not entry.name.startswith("original."):
            continue
        if original is not None:
            raise ValueError("Найдено несколько оригиналов.")
        if entry.resolve().parent != directory.resolve():
            raise ValueError("Оригинал вне каталога.")
        original = entry
    if original is None:
        if (directory/LINK_FILE).is_file():
            sources=extensions.active('sources')
            if sources is None:raise ValueError('Книга лежит в подключённой папке, а расширение подключённых папок выключено.')
            return sources.resolve(identity)
        raise ValueError("Оригинал не найден.")
    return original

def remove_link(identity):
    """Drop the service folder of a linked book; the person's file lives outside it."""
    directory=source_directory(identity)
    if any(directory.glob('original.*')):raise ValueError('В каталоге лежит оригинал.')
    shutil.rmtree(directory,ignore_errors=True)

def require_translation_text(doc,mode,source,target):
    if mode!='convert' and source!=target and not any(isinstance(b.get('text'),str) and b['text'].strip() for b in doc['blocks']):raise ValueError('В документе нет текста для перевода. Для сканов сначала нужен OCR; книгу можно читать или преобразовать без перевода.')

def job_dir(identity):
    if not is_id(identity):raise ValueError('Задание не найдено.')
    return DATA/'jobs'/identity

def analyse(identity,path,name):
    directory=file_dir(identity)
    try:
        doc=extract(path,directory/'parsed',name=name);atomic_json(directory/'document.json',doc)
        characters=sum(len(b['text']) for b in doc['blocks'])
        meta={'id':identity,'name':name,'state':'ready','format':doc['format'],'pages':doc.get('pages',0),'blocks':sum(bool(b['text']) for b in doc['blocks']),'characters':characters,'translation_available':characters>0,'warnings':doc.get('warnings',[])}
    except Exception as e:
        logging.warning('Document analysis failed (%s)',type(e).__name__)
        meta={'id':identity,'name':name,'state':'error','error':str(e) if isinstance(e,ValueError) else 'Не удалось прочитать документ. Проверьте целостность файла и установленную поддержку формата.'}
    atomic_json(directory/'meta.json',meta)
    if meta.get('state')=='ready' and not (directory/RESULT_MARKER).exists():
        try:
            from .library import register
            register(identity)
        except Exception as e:
            logging.warning('Library index failed (%s)',type(e).__name__)
            meta.setdefault('warnings',[]).append('Не удалось добавить книгу в библиотеку. Оригинал сохранён.')
            atomic_json(directory/'meta.json',meta)

def getfile(identity):
    meta=read_json(file_dir(identity)/'meta.json')
    meta.setdefault('translation_available',True)
    return meta
def given_name(identity,file):
    """The name the book came with; a folder that lost its card still has the file."""
    try:return getfile(identity)['name']
    except (OSError,ValueError,KeyError):return file.name

def document(identity):
    directory=file_dir(identity);raw=(directory/'document.json').read_text(encoding='utf-8')
    # The file keeps the absolute paths of the day the book was read: a folder moved since must not cost the book.
    old=re.search(r'"([^"]*?)'+identity,raw)
    if old:raw=raw.replace(old.group(1)+identity,json.dumps(str(directory))[1:-1])
    doc=json.loads(raw)
    if (directory/LINK_FILE).is_file():doc['original_path' if 'original_path' in doc else 'path']=str(original(identity))
    if doc.get('schema')!=DOCUMENT_SCHEMA:
        try:
            source=original(identity)
            fresh=extract(source,directory/'parsed',name=given_name(identity,source))
            # A hand-made or older title that does not come from the file name
            # is user data: keep it across regeneration.
            if doc.get('title') and doc['title'] not in (source.stem,fresh.get('title')):fresh['title']=doc['title']
            if doc.get('author') and not fresh.get('author'):fresh['author']=doc['author']
            atomic_json(directory/'document.json',fresh);doc=fresh
        except Exception:
            pass  # keep the cached document usable rather than failing the read
    return doc

def getjob(identity):
    with connection() as c:row=c.execute('SELECT data FROM jobs WHERE id=?',(identity,)).fetchone()
    if not row:raise ValueError('Задание не найдено.')
    return json.loads(row['data'])

def update(identity,**values):
    with LOCK:
        v=getjob(identity);v.update(values);v['updated']=time.time()
        with connection() as c:c.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(v,ensure_ascii=False),identity))
        return v

def listjobs():
    with connection() as c:rows=c.execute("SELECT json_remove(data,'$.settings') AS data FROM jobs ORDER BY rowid DESC LIMIT 100").fetchall()
    return [json.loads(row['data']) for row in rows]

def public(v):return {k:val for k,val in v.items() if k not in ('settings',)}

def create(file_id,options):
    doc=document(file_id);c=config();c=copy.deepcopy(c)
    for key in ('provider','source','target'):
        if key in options:c['translation'][key]=str(options[key])
    for key in ('source','target'):
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{1,15}',c['translation'][key]):raise ValueError('Укажите код языка, например ru, en или pt-BR.')
    p=providers.provider(c)
    if options.get('mode') not in ('full','bilingual','convert'):raise ValueError('Выберите режим документа.')
    fmt=options.get('format','pdf')
    if fmt not in c['formats']['output']:raise ValueError('Недопустимый формат результата.')
    require_translation_text(doc,options['mode'],c['translation']['source'],c['translation']['target'])
    if options['mode']!='convert' and not options.get('reuse_job') and c['translation']['source']!=c['translation']['target']:providers.ready(p)
    if 'check_quality' in options:c.setdefault('quality',{})['enabled']=bool(options['check_quality'])
    identity=uuid.uuid4().hex;directory=job_dir(identity);directory.mkdir(parents=True)
    v={'id':identity,'file_id':file_id,'name':getfile(file_id)['name'],'state':'queued','mode':options['mode'],'format':fmt,'provider':p['id'],'provider_label':p['label'],'source':c['translation']['source'],'target':c['translation']['target'],'settings':c,'use_memory':bool(options.get('use_memory',True)),'created':time.time(),'updated':time.time(),'progress':0,'done':0,'total':0,'cached':0,'message':say('job_queued',c),'report':None}
    with connection() as db:db.execute('INSERT INTO jobs VALUES(?,?)',(identity,json.dumps(v,ensure_ascii=False)))
    reuse=options.get('reuse_job')
    if reuse:
        old=getjob(reuse)
        if old['file_id']!=file_id or old['source']!=v['source'] or old['target']!=v['target']:raise ValueError('Готовый перевод относится к другому документу или языку.')
        source=job_dir(reuse)/'translations.json'
        if source.exists():
            import shutil
            shutil.copyfile(source,directory/'translations.json')
    start(identity);return public(v)

def start(identity):
    with LOCK:
        if identity in ACTIVE:return
        cancel=threading.Event();ACTIVE[identity]=cancel;update(identity,state='queued',message=say('job_queued'));POOL.submit(run,identity,cancel)

def cancel(identity):
    with LOCK:
        if identity in ACTIVE:
            message=say('job_cancel_export' if getjob(identity)['state']=='exporting' else 'job_cancel_request')
            ACTIVE[identity].set();update(identity,state='cancelling',message=message)
        else:update(identity,state='paused',message=say('job_paused'))

def split(text,limit):
    if len(text)<=limit:return [text]
    parts=[]
    while len(text)>limit:
        cut=max(text.rfind('. ',0,limit),text.rfind('\n',0,limit),text.rfind(' ',0,limit))
        if cut<limit//3:cut=limit
        else:cut+=1
        parts.append(text[:cut]);text=text[cut:]
    if text:parts.append(text)
    return parts

def memory_key(text,source,target):return digest([text,source,target])

def import_memory(data):
    source=data['source'];target=data['target'];rows=data['items'];count=0
    with connection() as db:
        for row in rows:
            text=row['text'];translation=row['translation']
            if not isinstance(text,str) or not isinstance(translation,str) or not text.strip() or not translation.strip():raise ValueError('Память перевода содержит пустую или неверную запись.')
            db.execute('INSERT OR REPLACE INTO memory VALUES(?,?,?,?,?)',(memory_key(text,source,target),text,translation,source,target));count+=1
    if count==0:raise ValueError('В файле нет записей перевода.')
    return count

def export_memory():
    with connection() as db:rows=db.execute('SELECT text,translation,source,target FROM memory').fetchall()
    return [dict(r) for r in rows]

def run(identity,cancel_event):
    start_time=time.monotonic();directory=job_dir(identity)
    try:
        v=getjob(identity);c=fill_missing(v['settings'],config());p=providers.provider(c);doc=document(v['file_id']);transpath=directory/'translations.json'
        require_translation_text(doc,v['mode'],v['source'],v['target'])
        translated=json.loads(transpath.read_text(encoding='utf-8')) if transpath.exists() else {}
        update(identity,state='running',error=None,message=say('job_preparing',c))
        memory={}
        if v['use_memory']:
            with connection() as db:memory={r['key']:r['translation'] for r in db.execute('SELECT key,translation FROM memory WHERE source=? AND target=?',(v['source'],v['target']))}
        tasks={};rebuild={};cache_hit=0
        fingerprint=digest([p,c['translation']['instruction'],c['translation']['glossary'],c['offline']])
        with connection() as db:
            for b in doc['blocks']:
                if not b['text']:continue
                bid=str(b['id']);text=b['text']
                if bid in translated:continue
                if v['mode']=='convert' or v['source']==v['target'] or not any(ch.isalpha() for ch in text):translated[bid]=text;continue
                key=memory_key(text,v['source'],v['target'])
                if key in memory:translated[bid]=memory[key];cache_hit+=1;continue
                chunks=split(text,c['translation']['batch_chars']//2)
                keys=[]
                for chunk in chunks:
                    key=digest([chunk,v['source'],v['target'],fingerprint]);keys.append(key)
                    row=db.execute('SELECT translation FROM cache WHERE key=?',(key,)).fetchone()
                    if row:tasks.setdefault(key,{'text':chunk,'translation':row['translation']});cache_hit+=1
                    else:tasks.setdefault(key,{'text':chunk,'translation':None})
                rebuild[bid]=keys
        pending=[(key,val['text']) for key,val in tasks.items() if val['translation'] is None];total=len(pending);done=0
        update(identity,total=total,done=0,cached=cache_hit,message=say('job_translating' if pending else 'job_cached',c))
        batches=[];batch=[];size=0
        for key,text in pending:
            if batch and size+len(text)>c['translation']['batch_chars']:batches.append(batch);batch=[];size=0
            batch.append((key,text));size+=len(text)
        if batch:batches.append(batch)
        workers=1 if p['type'] in ('argos','ollama','opencode') or p.get('local') else c['translation']['workers']
        pool=concurrent.futures.ThreadPoolExecutor(max_workers=workers);futures={};iterator=iter(batches);errors=[]
        def submit():
            if cancel_event.is_set() or errors:return
            try:batch=next(iterator)
            except StopIteration:return
            future=pool.submit(providers.translate,[text for _,text in batch],c);futures[future]=batch
        def save_partial():
            for bid,keys in rebuild.items():
                if all(tasks[k]['translation'] is not None for k in keys):translated[bid]=' '.join(tasks[k]['translation'] for k in keys)
            atomic_json(transpath,translated)
        try:
            for _ in range(workers):submit()
            while futures:
                ready,_=concurrent.futures.wait(futures,timeout=.5,return_when=concurrent.futures.FIRST_COMPLETED)
                if not ready:continue
                for future in ready:
                    batch=futures.pop(future)
                    try:
                        result=future.result()
                        if len(result)!=len(batch):raise ValueError('Переводчик пропустил части документа.')
                        if any(not isinstance(val,str) or not val.strip() for val in result):raise ValueError('Переводчик вернул пустой текст.')
                    except Exception as error:errors.append(error);continue
                    with connection() as db:
                        for (key,text),val in zip(batch,result):
                            tasks[key]['translation']=val;db.execute('INSERT OR REPLACE INTO cache VALUES(?,?)',(key,val))
                    done+=len(batch);save_partial();elapsed=time.monotonic()-start_time
                    eta=round(elapsed/done*(total-done)) if done else None
                    update(identity,done=done,progress=round(done/max(total,1)*90),elapsed=round(elapsed),eta=eta,message=say('job_progress',c))
                    submit()
        finally:pool.shutdown(wait=True,cancel_futures=True)
        save_partial()
        if cancel_event.is_set():update(identity,state='paused',message=say('job_stopped',c),elapsed=round(time.monotonic()-start_time));return
        if errors:raise errors[0]
        expected={str(b['id']) for b in doc['blocks'] if b['text']}
        if not expected.issubset(translated):raise ValueError('Не весь текст переведён. Продолжите задание; готовые части сохранены.')
        quality=None
        if v['mode']!='convert' and v['source']!=v['target']:
            from .quality import review
            update(identity,message=say('job_reviewing',c),progress=91)
            quality=review(doc,translated,c,directory,cancel_event,lambda done,total:update(identity,message=say('job_review_progress',c,done=done,total=total),progress=91+round(done/max(total,1)*2)))
            if cancel_event.is_set():update(identity,state='paused',message=say('job_review_stopped',c));return
        update(identity,state='exporting',progress=94,message=say('job_exporting',c))
        outfile=directory/('BookBridge-'+v['mode']+'.'+v['format'])
        report=export(doc,translated,v['mode'],v['format'],outfile,c)
        if cancel_event.is_set():
            update(identity,state='paused',message=say('job_export_stopped',c),elapsed=round(time.monotonic()-start_time));return
        if quality:
            report['quality']=quality
            if quality.get('status')=='partial':report.setdefault('warnings',[]).append('Перевод сохранён. Обратная проверка не завершена: '+quality['unavailable_reason'])
            if quality['issue_count']:report.setdefault('warnings',[]).append(f"Проверьте подозрительные части перевода: {quality['issue_count']}. Подробности в отчёте проверки.")
        elapsed=round(time.monotonic()-start_time)
        if elapsed>c['app']['slow_job_seconds']:report.setdefault('warnings',[]).append(f"Обработка заняла больше {c['app']['slow_job_seconds']} секунд. Скорость зависит от объёма книги, оборудования и выбранной модели.")
        update(identity,state='done',progress=100,message=say('job_done',c),output=outfile.name,report=report,elapsed=elapsed,eta=0)
        if extensions.notify('job_done',identity):
            report.setdefault('warnings',[]).append(c['ui']['copy']['error_extension_failed']);update(identity,report=report)
    except Exception as e:
        logging.warning('Job failed (%s)',type(e).__name__)
        from .settings import RemoteError
        msg=str(e) if isinstance(e,(ValueError,RemoteError)) else 'Произошла ошибка обработки. Готовые части сохранены; можно продолжить или выбрать другой формат.'
        update(identity,state='error',error=msg,message=msg,elapsed=round(time.monotonic()-start_time))
    finally:
        with LOCK:ACTIVE.pop(identity,None)
