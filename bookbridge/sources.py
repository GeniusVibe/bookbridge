"""Book sources: folders, SFTP, WebDAV and Google Docs appear in the library without copies.

Truth stays in the source and in library rows. data/files/<id>/link.json only says where the file lives;
source_files is a disposable hash cache: losing it costs a re-read, never a book.
"""
import json,logging,os,posixpath,re,shutil,threading,time,uuid
from collections import Counter
from pathlib import Path
from . import extensions,jobs,library
from .documents import extract
from .settings import LOCK,atomic_json,config,file_sha256,is_id,put_secret,read_json,replace_file,save_config,secrets
from .source_adapters import ADAPTERS,Folder,say

_SCAN=threading.Lock();_START=threading.Lock();_STATUS=threading.Lock();_ABORT=threading.Event();_WAKE=threading.Event()
_THREAD=None;_QUEUE=[];_LIVE={'changes':0,'progress':None}
KEEP='keep'  # a listed file that could not be judged in this pass keeps its place
FIELD_TYPES={'text','number','select','textarea'}


def _c(c=None):return (c or config())['sources']
def _formats(c=None):
    c=c or config();return c['sources']['formats'] if 'formats' in c['sources'] else c['formats']['input']  # without its own list: every format the application opens
def _limits(c):return {**_c(c),'formats':_formats(c),'protected':str(jobs.DATA)}
def _say(key,c=None,**values):return say(_c(c),key,**values)
def _root():return jobs.DATA/'sources'
def _fmt(path):return posixpath.splitext(path)[1].lower().lstrip('.')
def _physical(identity):return any(jobs.source_directory(identity).glob('original.*'))
def _kept(sha,fmt):return _root()/'cache'/(sha+'.'+fmt)


def init():
    (_root()/'cache').mkdir(parents=True,exist_ok=True,mode=0o700)
    with jobs.connection() as db:db.execute('CREATE TABLE IF NOT EXISTS source_files(source TEXT NOT NULL,path TEXT NOT NULL,size INTEGER NOT NULL,mtime REAL NOT NULL,sha256 TEXT,error TEXT,PRIMARY KEY(source,path))')


def validate(c):
    s=c.get('sources')
    if not isinstance(s,dict):raise ValueError('Проверьте раздел источников книг.')
    for key,low,high in (('scan_minutes',1,1440),('max_depth',1,64),('max_files',1,1000000),('cache_mb',16,1048576),('timeout_seconds',1,300),('max_listing_mb',1,256),('max_field_chars',64,65536),('failed_shown',1,500),('ui_poll_ms',200,60000),('idle_poll_ms',1000,3600000)):
        if type(s.get(key)) is not int or not low<=s[key]<=high:raise ValueError('Проверьте пределы источников книг.')
    formats=_formats(c)
    if not isinstance(formats,list) or not formats or not set(formats)<=set(c['formats']['input']):raise ValueError('Форматы источников должны входить в список форматов приложения.')
    if not isinstance(s.get('skip_prefixes'),list) or any(not isinstance(v,str) or not v for v in s['skip_prefixes']):raise ValueError('Проверьте пропускаемые имена источников.')
    url=s.get('gdoc_export_url')
    if not isinstance(url,str) or not url.startswith('https://') or '{id}' not in url or '{format}' not in url:raise ValueError('Проверьте адрес экспорта Google Docs.')
    for group in ('labels','messages'):
        if not isinstance(s.get(group),dict) or any(not isinstance(v,str) or not v.strip() for v in s[group].values()):raise ValueError('Проверьте подписи источников книг.')
    b=s.get('browse')
    if not isinstance(b,dict) or type(b.get('max_folders')) is not int or not 1<=b['max_folders']<=5000 or not isinstance(b.get('start'),list) or any(not isinstance(r,dict) or any(not isinstance(r.get(k),str) or not r[k].strip() for k in ('path','label')) for r in b['start']):raise ValueError('Проверьте выбор папки.')
    d=s.get('discovery')
    if not isinstance(d,dict) or not isinstance(d.get('roots'),list) or any(not isinstance(v,str) or not v.strip() for v in d['roots']) or any(type(d.get(k)) is not int or d[k]<1 for k in ('max_depth','max_files','max_results')):raise ValueError('Проверьте поиск папок с книгами.')
    rows=s.get('adapters');schema={}
    if not isinstance(rows,list) or not rows:raise ValueError('Проверьте типы источников книг.')
    for row in rows:
        if not isinstance(row,dict) or row.get('id') not in ADAPTERS or row['id'] in schema or any(not isinstance(row.get(k),str) or not row[k].strip() for k in ('label','hint')) or not isinstance(row.get('fields'),list) or not row['fields']:raise ValueError('Проверьте типы источников книг.')
        schema[row['id']]={}
        for field in row['fields']:
            if not isinstance(field,dict) or not re.fullmatch('[a-z_]+',str(field.get('id'))) or field['id'] in schema[row['id']] or not isinstance(field.get('label'),str) or not field['label'].strip() or field.get('type') not in FIELD_TYPES or type(field.get('secret',False)) is not bool or type(field.get('required',False)) is not bool:raise ValueError('Проверьте поля формы источника.')
            if field['type']=='select' and (not isinstance(field.get('options'),list) or not field['options'] or any(not isinstance(o,dict) or o.get('id') not in formats or not isinstance(o.get('label'),str) for o in field['options'])):raise ValueError('Проверьте варианты поля источника.')
            schema[row['id']][field['id']]=field
    ids=set();rows=s.get('connections')
    if not isinstance(rows,list):raise ValueError('Проверьте подключённые источники.')
    for row in rows:
        if not isinstance(row,dict) or not re.fullmatch('[a-f0-9]{12}',str(row.get('id'))) or row['id'] in ids or row.get('type') not in schema or not isinstance(row.get('label'),str) or not isinstance(row.get('fields'),dict):raise ValueError('Проверьте подключённые источники.')
        ids.add(row['id'])
        if any(key not in schema[row['type']] or schema[row['type']][key].get('secret') or not isinstance(value,str) for key,value in row['fields'].items()):raise ValueError('Пароль и ключ источника нельзя хранить в настройках.')


def _adapter(row,c,secret=None):
    (_root()/'cache').mkdir(parents=True,exist_ok=True,mode=0o700)
    return ADAPTERS[row['type']](row['fields'],secrets().get('source:'+row['id'],{}) if secret is None else secret,_limits(c),_root()/'cache')


def _row(identity,c):
    row=next((r for r in _c(c)['connections'] if r['id']==identity),None)
    if row is None:raise _say('source_unknown',c)
    return row


def read_link(identity):
    try:link=read_json(jobs.source_directory(identity)/jobs.LINK_FILE)
    except (OSError,ValueError):return None
    return link if isinstance(link,dict) and isinstance(link.get('sha256'),str) and isinstance(link.get('name'),str) and isinstance(link.get('locations'),list) else None


def _write_link(identity,link):atomic_json(jobs.source_directory(identity)/jobs.LINK_FILE,link)


def _links(clean=True):
    found={};root=jobs.DATA/'files'
    if root.is_dir():
        with os.scandir(root) as entries:
            for e in entries:
                if not is_id(e.name) or not os.path.isfile(os.path.join(e.path,jobs.LINK_FILE)):continue
                if not os.path.isfile(os.path.join(e.path,'meta.json')):
                    if clean:jobs.remove_link(e.name)  # interrupted first read; such callers hold _SCAN
                    continue
                link=read_link(e.name)
                if link:found[e.name]=link
    return found


def _trim(keep,c):
    """Oldest-used files go first; a file open for reading stays until the next pass."""
    rows=[(f.stat().st_mtime,f.stat().st_size,f) for f in keep.parent.iterdir() if f.is_file() and not f.name.startswith('.')]
    total=sum(r[1] for r in rows);limit=_c(c)['cache_mb']*1048576
    for _,size,file in sorted(rows,key=lambda r:r[:2]):
        if total<=limit:break
        if file==keep:continue
        try:file.unlink();total-=size
        except OSError:pass


def _fetch(adapter,path,size,c,expected=None):
    jobs.ensure_space(size,c);spooled=adapter.fetch(path)
    if spooled.parent!=_root()/'cache':raise _say('outside',c)  # never move a person's own file
    try:
        sha=file_sha256(spooled)
        if expected and sha!=expected:raise _say('source_changed',c,name=posixpath.basename(path))
        kept=_kept(sha,_fmt(path));replace_file(spooled,kept)
    finally:spooled.unlink(missing_ok=True)
    _trim(kept,c);return kept


def _cached(adapter,path,size,sha,c):
    kept=_kept(sha,_fmt(path))
    if kept.is_file():os.utime(kept);return kept
    return _fetch(adapter,path,size,c,sha)


def resolve(identity):
    """Real file of a linked book for jobs.original; it is only ever read."""
    c=config();link=read_link(identity)
    if link is None:raise _say('link_broken',c)
    rows={r['id']:r for r in _c(c)['connections']};remote=[]
    for place in link['locations']:
        if place['source'] not in rows:continue
        adapter=_adapter(rows[place['source']],c);local=adapter.local_path(place['path'])
        if local is None:remote.append((adapter,place))
        elif local.is_file():return local
    error=_say('book_missing',c,name=link['name'])
    for adapter,place in remote:
        kept=_kept(link['sha256'],_fmt(place['path']))
        if kept.is_file():os.utime(kept);return kept
        if not extensions.is_enabled('sources',c):error=_say('plugin_off',c);continue
        try:
            with adapter:return _fetch(adapter,place['path'],place['size'],c,link['sha256'])
        except ValueError as failure:error=failure
    raise error


class _Pass:
    """One walk of one source. Hashes decide identity; paths only say where a book lives now."""
    def __init__(self,row,adapter,c):
        self.source=row['id'];self.adapter=adapter;self.c=c;self.links=_links();self.failed=[];self.seen={}
        self.by_sha={link['sha256']:identity for identity,link in self.links.items()}
        self.by_path={(x['source'],x['path']):identity for identity,link in self.links.items() for x in link['locations']}

    def visit(self,entry,known):
        path=entry['path'];same=bool(known) and known['size']==entry['size'] and known['mtime']==entry['mtime'];sha=None
        try:
            if same and known['error']:self.failed.append({'path':path,'error':known['error']});self.seen[path]=KEEP;return
            sha=known['sha256'] if same else self.digest(entry)
            if sha is None:self.seen[path]=KEEP;return
            self.bind(entry,sha);self.seen[path]=sha
            if not same:self.remember(entry,sha,None)
        except Exception as error:
            logging.warning('Source file failed (%s)',type(error).__name__);message=str(error) if isinstance(error,ValueError) else _c(self.c)['messages']['read_failed']
            self.failed.append({'path':path,'error':message});self.seen[path]=KEEP
            if sha:self.remember(entry,sha,message)

    def remember(self,entry,sha,error):
        with jobs.connection() as db:db.execute('INSERT OR REPLACE INTO source_files VALUES(?,?,?,?,?,?)',(self.source,entry['path'],entry['size'],entry['mtime'],sha,error))

    def digest(self,entry):
        local=self.adapter.local_path(entry['path'])
        if local is None:return _fetch(self.adapter,entry['path'],entry['size'],self.c).stem
        sha=file_sha256(local);after=os.stat(local)
        return sha if (after.st_size,after.st_mtime)==(entry['size'],entry['mtime']) else None  # still being written

    def file(self,entry,sha):
        local=self.adapter.local_path(entry['path'])
        return _cached(self.adapter,entry['path'],entry['size'],sha,self.c) if local is None else local

    def bind(self,entry,sha):
        key=(self.source,entry['path']);book=self.by_sha.get(sha);holder=self.by_path.get(key)
        if book is None and holder is not None and not _physical(holder) and all((x['source'],x['path'])==key for x in self.links[holder]['locations']):
            self.refresh(holder,entry,sha);book=holder  # same place, new content, no other copy holds the old one
        self.attach(self.create(entry,sha) if book is None else book,entry)

    def refresh(self,identity,entry,sha):
        """Same book, new content: the library row and every derived file follow the new bytes."""
        directory=jobs.source_directory(identity);link=self.links[identity]
        doc=extract(self.file(entry,sha),directory/'parsed');characters=sum(len(b['text']) for b in doc['blocks'])
        atomic_json(directory/'document.json',doc)
        atomic_json(directory/'meta.json',{**jobs.getfile(identity),'state':'ready','format':doc['format'],'pages':doc.get('pages',0),'blocks':sum(bool(b['text']) for b in doc['blocks']),'characters':characters,'translation_available':characters>0,'warnings':doc.get('warnings',[])})
        for stale in directory.glob('.cover-*'):stale.unlink(missing_ok=True)
        shutil.rmtree(directory/'reader',ignore_errors=True)
        library.update_file(identity,sha,link['name'],doc['format'],doc.get('pages',0),characters)
        self.by_sha.pop(link['sha256'],None);link['sha256']=sha;self.by_sha[sha]=identity;_write_link(identity,link);_LIVE['changes']+=1

    def create(self,entry,sha):
        identity=uuid.uuid4().hex;directory=jobs.source_directory(identity);directory.mkdir(parents=True,mode=0o700)
        name=entry.get('name') or posixpath.basename(entry['path']);link={'version':1,'sha256':sha,'name':name,'locations':[],'missing':False}
        try:
            place={'source':self.source,'path':entry['path'],'size':entry['size'],'mtime':entry['mtime']}
            _write_link(identity,{**link,'locations':[place]})
            jobs.analyse(identity,self.file(entry,sha),name);meta=jobs.getfile(identity)
            if meta.get('state')!='ready':raise ValueError(meta.get('error') or _c(self.c)['messages']['read_failed'])
            book=library.register(identity)['id']  # repeated on purpose: it reports which book owns this hash
        except BaseException:jobs.remove_link(identity);raise
        if book==identity:_LIVE['changes']+=1
        else:
            jobs.remove_link(identity)
            if book in self.links and self.links[book]['sha256']!=sha:raise _say('stale_hash',self.c)
        self.links.setdefault(book,link);self.by_sha[sha]=book;return book

    def attach(self,identity,entry):
        link=self.links[identity];key=(self.source,entry['path']);place={'source':self.source,'path':entry['path'],'size':entry['size'],'mtime':entry['mtime']}
        if place in link['locations'] and not link.get('missing'):return
        link['locations']=[x for x in link['locations'] if (x['source'],x['path'])!=key]+[place];link['missing']=False;link.pop('lost',None)
        if link.pop('restore',False):library.set_trashed(identity,False)
        _write_link(identity,link);self.by_path[key]=identity;_LIVE['changes']+=1

    def finish(self,complete):
        for identity,link in self.links.items():
            keep=[x for x in link['locations'] if x['source']!=self.source or self.seen.get(x['path']) in (link['sha256'],KEEP) or (x['path'] not in self.seen and not complete)]
            missing=not keep and not _physical(identity)
            if len(keep)==len(link['locations']) and bool(link.get('missing'))==missing:continue
            if missing and not link.get('missing'):link['lost']=self.source
            link.update(locations=keep,missing=missing);_write_link(identity,link);_LIVE['changes']+=1
        gone=[{'id':i,'name':link['name']} for i,link in self.links.items() if link.get('missing') and link.get('lost')==self.source]
        return {'books':sum(any(x['source']==self.source for x in link['locations']) for link in self.links.values()),'missing':gone}


def _finish(source,**values):
    with _STATUS:
        data=_status();data[source]={**data.get(source,{}),**values};atomic_json(_root()/'status.json',data)


def _status():
    try:return read_json(_root()/'status.json')
    except (OSError,ValueError):return {}


def _scan_source(row,c):
    source=row['id'];_LIVE['progress']={'source':source,'done':0,'total':0}
    try:
        with _adapter(row,c) as adapter:
            entries=adapter.list();work=_Pass(row,adapter,c);complete=adapter.complete;_LIVE['progress']['total']=len(entries)
            with jobs.connection() as db:known={r['path']:r for r in db.execute('SELECT * FROM source_files WHERE source=?',(source,))}
            for n,entry in enumerate(entries,1):
                if _ABORT.is_set():return
                work.visit(entry,known.get(entry['path']));_LIVE['progress']['done']=n
    except Exception as error:
        logging.warning('Source scan failed (%s)',type(error).__name__)
        return _finish(source,error=str(error) if isinstance(error,ValueError) else _c(c)['messages']['unavailable'],checked=time.time())
    summary=work.finish(complete);gone=set(known)-set(work.seen)
    if complete and gone:
        with jobs.connection() as db:db.executemany('DELETE FROM source_files WHERE source=? AND path=?',[(source,p) for p in gone])
    _finish(source,error=None,checked=time.time(),scanned=time.time(),files=len(entries),partial=not complete,failed=work.failed[:_c(c)['failed_shown']],failed_total=len(work.failed),**summary)


def scan(source=None):
    """One pass over one or all sources. A request during a pass is picked up right after it."""
    _QUEUE.append(source)
    if not _SCAN.acquire(blocking=False):return False
    try:
        init()
        while _QUEUE:
            wanted=_QUEUE.pop(0);c=config()
            for row in _c(c)['connections']:
                if wanted in (None,row['id']) and not _ABORT.is_set():_scan_source(row,c)
        return True
    finally:_LIVE['progress']=None;_SCAN.release()


def _loop():
    global _THREAD
    try:
        while extensions.is_enabled('sources',config()):
            try:scan()
            except Exception as error:logging.warning('Source polling failed (%s)',type(error).__name__)
            _WAKE.wait(_c()['scan_minutes']*60);_WAKE.clear()
    finally:
        with _START:_THREAD=None


def start():
    global _THREAD
    with _START:
        if _THREAD is None or not _THREAD.is_alive():_THREAD=threading.Thread(target=_loop,daemon=True,name='sources');_THREAD.start()


def request_scan(body):
    """The «Обновить» button: failed files get another try, the walk runs in the background."""
    c=config();source=body.get('id');init()
    if source is not None:_row(source,c)
    with jobs.connection() as db:db.execute('DELETE FROM source_files WHERE error IS NOT NULL AND (?1 IS NULL OR source=?1)',(source,))
    threading.Thread(target=scan,args=(source,),daemon=True,name='sources-scan').start()
    return {**state(),'running':True}


def _public(row,status,kept,c):
    schema=next(a for a in _c(c)['adapters'] if a['id']==row['type'])
    hidden={f['id'] for f in schema['fields'] if f.get('secret')}
    return {'id':row['id'],'type':row['type'],'kind':schema['label'],'label':row['label'],'fields':{k:v for k,v in row['fields'].items() if k not in hidden},'has_secret':bool(kept.get('source:'+row['id'])),'status':status.get(row['id'],{})}


def state():
    c=config();status=_status();kept=secrets()
    return {'running':_SCAN.locked(),'changes':_LIVE['changes'],'progress':_LIVE['progress'],'connections':[_public(row,status,kept,c) for row in _c(c)['connections']]}


def _form(body,c):
    """Splits a filled form into stored fields and secrets by the schema from config."""
    s=_c(c);schema=next((a for a in s['adapters'] if a['id']==body.get('type')),None) if type(body) is dict else None
    if schema is None or not isinstance(body.get('fields'),dict) or set(body['fields'])-{f['id'] for f in schema['fields']}:raise _say('form_invalid',c)
    fields={};secret={}
    for row in schema['fields']:
        value=body['fields'].get(row['id'],'')
        if not isinstance(value,(str,int)) or isinstance(value,bool) or len(str(value))>s['max_field_chars']:raise _say('form_invalid',c)
        value=str(value).strip() or str(row.get('default',''))
        if row.get('required') and not value:raise _say('form_required',c,label=row['label'])
        if value:(secret if row.get('secret') else fields)[row['id']]=value
    return schema['id'],ADAPTERS[schema['id']].clean(fields,secret,_limits(c)),secret


def check(body):
    """The «Проверить» button: a connection and a walk, nothing is stored."""
    c=config()
    if type(body) is dict and 'id' in body:row=_row(body['id'],c);secret=None
    else:kind,fields,secret=_form(body,c);row={'id':'','type':kind,'fields':fields}
    with _adapter(row,c,secret) as adapter:found=len(adapter.list())
    return {'ok':True,'files':found,'partial':not adapter.complete,'host_key':getattr(adapter,'host_key',None)}


def add(body):
    c=config();kind,fields,secret=_form(body,c)
    if any(r['type']==kind and {k:v for k,v in r['fields'].items() if k!='host_key'}=={k:v for k,v in fields.items() if k!='host_key'} for r in _c(c)['connections']):raise _say('source_duplicate',c)
    with _adapter({'id':'','type':kind,'fields':fields},c,secret) as adapter:
        adapter.list()
        if getattr(adapter,'host_key',None):fields['host_key']=adapter.host_key  # first contact pins the server key
    row={'id':uuid.uuid4().hex[:12],'type':kind,'label':adapter.title(),'fields':fields}
    with LOCK:
        c=config();c['sources']['connections'].append(row);save_config(c)
    if secret:put_secret('source:'+row['id'],secret)
    return request_scan({'id':row['id']})


def remove(body):
    """Disconnect: only links go. Files stay; books without a place move to the trash with their notes."""
    identity=body.get('id') if type(body) is dict else None;c=config();source=_row(identity,c)['id']
    _ABORT.set()
    with _SCAN:
        _ABORT.clear();init()
        for book,link in _links().items():
            keep=[x for x in link['locations'] if x['source']!=source]
            if len(keep)==len(link['locations']) and link.get('lost')!=source:continue
            link['locations']=keep;link.pop('lost',None)
            if not keep and not _physical(book):
                link['missing']=True
                if not library.get_book(book)['trashed']:library.set_trashed(book,True);link['restore']=True
            _write_link(book,link);_LIVE['changes']+=1
        with jobs.connection() as db:db.execute('DELETE FROM source_files WHERE source=?',(source,))
        with LOCK:
            c=config();c['sources']['connections']=[r for r in c['sources']['connections'] if r['id']!=source];save_config(c)
        put_secret('source:'+source,None)
        with _STATUS:
            data=_status();data.pop(source,None);atomic_json(_root()/'status.json',data)
    return state()


def books():
    """Which connections hold each book on the shelf: the library switcher filters by this map."""
    shelf=[b['id'] for b in library.list_books()['books']];links=_links(False);found={}
    # A file that left its folder leaves the shelf too; its notes wait in case it comes back.
    gone=[book for book in shelf if links.get(book,{}).get('missing')]
    for book in shelf:
        where={x['source'] for x in links.get(book,{}).get('locations',[])}
        if where:found[book]=sorted(where)
    return {'books':found,'total':len(shelf)-len(gone),'missing':gone}


def _connected(path,s):return any(r['type']=='folder' and path.is_relative_to(r['fields']['path']) for r in s['connections'])


def _places(s,limits):
    """First screen of the picker: configured places that exist, then the drives."""
    rows=[(Path(os.path.expandvars(r['path'])).expanduser(),r['label']) for r in s['browse']['start']]+[(Path(d),d) for d in getattr(os,'listdrives',lambda:['/'])()]
    found=[]
    for path,label in rows:
        try:found.append({'name':label,'path':str(path),'books':Folder({'path':str(path)},{},limits,None).count()})
        except OSError:continue  # no such folder, or a drive without a disc
    return found


def browse(body):
    """Folder picker with the rights of /add: names and counts only, nothing is connected."""
    c=config();s=_c(c);limits=_limits(c);path=body.get('path') if type(body) is dict else None
    if not path:return {'path':'','crumbs':[],'folders':_places(s,limits),'books':0,'more':False,'connected':False}
    if not isinstance(path,str) or len(path)>s['max_field_chars']:raise _say('form_invalid',c)
    if Path(path).is_symlink() or Path(path).is_junction():raise _say('outside',c)
    folder=Folder(Folder.clean({'path':path},{},limits),{},limits,None);root=folder.root
    try:view=folder.browse()
    except OSError:raise folder.explain(None) from None
    return {**view,'path':str(root),'crumbs':[{'name':p.name or str(p),'path':str(p)} for p in (*reversed(root.parents),root)],'folders':[{**f,'path':str(root/f['name'])} for f in view['folders']],'connected':_connected(root,s)}


def _walk(c):
    """Bounded walk of the discovery roots: every book file with its absolute path and size."""
    d=_c(c)['discovery'];limits={**_limits(c),'max_depth':d['max_depth'],'max_files':d['max_files']}
    for start_at in d['roots']:
        path=Path(os.path.expandvars(start_at)).expanduser()
        if not path.is_absolute() or not path.is_dir():continue
        try:rows=Folder({'path':str(path)},{},limits,None).list()
        except ValueError:continue
        for entry in rows:yield path.joinpath(*entry['path'].split('/')),entry['size']


def discover(body=None):
    """Suggestions only: walks the configured roots and connects nothing."""
    c=config();s=_c(c);counts={}
    for file,_ in _walk(c):counts.setdefault(str(file.parent),Counter())[_fmt(file.name)]+=1
    folders=[{'path':p,'count':sum(v.values()),'formats':dict(v),'connected':_connected(Path(p),s)} for p,v in counts.items()]
    return {'folders':sorted(folders,key=lambda f:(-f['count'],f['path']))[:s['discovery']['max_results']]}


def find(body):
    """File-name search over the discovery roots: words in any order, nothing is read or connected."""
    c=config();s=_c(c);query=body.get('query') if type(body) is dict else None;found={};fold=lambda text:text.casefold().replace('ё','е')
    if not isinstance(query,str) or not query.strip() or len(query)>s['max_field_chars']:raise _say('find_query',c)
    for file,size in _walk(c):
        if all(word in fold(file.name) for word in fold(query).split()):found[str(file)]={'path':str(file),'name':file.name,'folder':str(file.parent),'size':size}
    rows=sorted(found.values(),key=lambda f:(f['name'].casefold(),f['path']))
    return {'files':rows[:s['discovery']['max_results']],'total':len(rows)}


def add_file(body):
    """«Добавить»: one file becomes an ordinary upload. The person's file is only read; the library's SHA-256 decides if it is new."""
    c=config();s=_c(c);path=body.get('path') if type(body) is dict else None
    if not isinstance(path,str) or len(path)>s['max_field_chars']:raise _say('form_invalid',c)
    file=Path(path);identity=uuid.uuid4().hex;directory=jobs.file_dir(identity)
    if not file.is_absolute() or file.is_symlink() or not file.is_file() or _fmt(file.name) not in _formats(c):raise _say('file_unavailable',c,name=file.name)
    if file.resolve().is_relative_to(jobs.DATA.resolve()):raise _say('folder_data',c)
    try:
        jobs.ensure_space(file.stat().st_size,c);directory.mkdir(parents=True,mode=0o700);target=directory/('original.'+_fmt(file.name));shutil.copyfile(file,target)
        jobs.analyse(identity,target,file.name);meta=jobs.getfile(identity)
        if meta.get('state')!='ready':raise ValueError(meta.get('error') or s['messages']['read_failed'])
        book=library.register(identity)  # repeated on purpose: it reports which book owns this hash
    except BaseException as error:
        shutil.rmtree(directory,ignore_errors=True)
        if isinstance(error,OSError):raise _say('file_unavailable',c,name=file.name) from None
        raise
    if book['id']==identity:return {'book':book,'duplicate':False}
    shutil.rmtree(directory,ignore_errors=True)
    if book['trashed']:library.set_trashed(book['id'],False)
    return {'book':library.get_book(book['id']),'duplicate':True}


def get(self,path,q,services):
    if path=='/api/sources/state':return self.result(state())
    if path=='/api/sources/books':return self.result(books())
    self.result({'error':'Не найдено.'},404)


def post(self,path,q,services):
    action={'/api/sources/add':add,'/api/sources/check':check,'/api/sources/scan':request_scan,'/api/sources/remove':remove,'/api/sources/discover':discover,'/api/sources/browse':browse,'/api/sources/find':find,'/api/sources/add-file':add_file}.get(path)
    if action is None:return self.result({'error':'Не найдено.'},404)
    self.result(action(self.body()))
