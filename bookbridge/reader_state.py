"""Per-document appearance, the global reading style and disposable EPUB indexes; originals are never modified."""
import copy,json,logging,math,re
from contextlib import closing
from . import jobs,library,reader_books,extensions,design
from .settings import DATA,config,atomic_json,digest,file_sha256,is_id


def _scope(kind,identity,engine):
    if engine not in ('pdf','epub'):raise ValueError('Неизвестная читалка.')
    if kind not in ('source','output') or not is_id(identity):raise ValueError('Неверный адрес книги.')
    if kind=='source':
        jobs.source_directory(identity);meta=jobs.getfile(identity);ready=meta.get('state')=='ready'
    else:
        directory=jobs.job_dir(identity)
        if directory.is_symlink() or directory.resolve().parent!=(jobs.DATA/'jobs').resolve():raise ValueError('Неверный каталог результата.')
        meta=jobs.getjob(identity);ready=meta.get('state')=='done'
    if not ready:raise ValueError('Книга ещё не готова.')
    from .reader_settings import _reader
    reader=_reader(config());matches=[e for e in reader['engines'] if e['enabled'] and meta.get('format') in e['formats']]
    if len(matches)!=1 or matches[0]['id']!=engine:raise ValueError('Читалка не соответствует книге.')
    return reader,matches[0]


def _defaults(reader,engine):
    return {'paper':reader['paper']['default' if engine=='epub' else 'default_fixed'],**({'font_size':reader['epub']['font_default'],'zoom':1} if engine=='epub' else {'scale':reader['navigation']['pdf_fit_by_mode'][reader['default_mode']]})}


def _validate(reader,engine,values):
    key='font_size' if engine=='epub' else 'scale'
    if not isinstance(values,dict) or not set(values)<={key,'paper',*(['zoom'] if engine=='epub' else [])}:raise ValueError('Неизвестная настройка вида.')
    result={}
    for name,value in values.items():
        if value is None:continue
        if name=='paper':valid=isinstance(value,str) and value in {p['id'] for p in reader['paper']['formats'] if engine=='epub' or 'ratio' not in p}
        elif name=='zoom':valid=type(value) in (int,float) and reader['zoom']['min']<=value<=reader['zoom']['max']
        elif engine=='epub':valid=type(value) is int and reader['epub']['font_min']<=value<=reader['epub']['font_max']
        else:valid=value in ('page-fit','page-width') or type(value) in (int,float) and math.isfinite(value) and reader['navigation']['pdf_zoom_min']<=value<=reader['navigation']['pdf_zoom_max']
        if not valid:raise ValueError('Настройка вида вне разрешённых границ.')
        result[name]=value
    return result


def _connection():
    db=jobs.connection()
    try:
        db.execute('CREATE TABLE IF NOT EXISTS reader_state(kind TEXT,id TEXT,engine TEXT,data TEXT NOT NULL,writer TEXT,seq INTEGER NOT NULL,PRIMARY KEY(kind,id,engine))');db.execute('CREATE TABLE IF NOT EXISTS reader_appearance(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL)');db.commit()
    except Exception:db.close();raise
    return db


def _row(db,kind,identity,engine):
    return db.execute('SELECT data,writer,seq FROM reader_state WHERE kind=? AND id=? AND engine=?',(kind,identity,engine)).fetchone()


def _stored(row,reader,engine):
    try:return _validate(reader,engine,json.loads(row['data'])) if row else {},False
    except (ValueError,TypeError):
        logging.warning('Invalid reader appearance; using configured defaults')
        return {},True


def _response(row,reader,engine):
    values,warning=_stored(row,reader,engine)
    return {'settings':{**_defaults(reader,engine),**values},'overrides':list(values),'writer':row['writer'] if row else None,'seq':row['seq'] if row else 0,'warning':warning}


def get_state(kind,identity,engine):
    reader,adapter=_scope(kind,identity,engine)
    with closing(_connection()) as db:return _response(_row(db,kind,identity,engine),reader,adapter['id'])


def save_state(body):
    if not isinstance(body,dict) or set(body)!={'kind','id','engine','writer','seq','changes'}:raise ValueError('Неверные поля настроек книги.')
    kind,identity,engine,writer,seq=(body[k] for k in ('kind','id','engine','writer','seq'))
    reader,adapter=_scope(kind,identity,engine)
    if not is_id(writer) or type(seq) is not int or not 1<=seq<=2**53-1:raise ValueError('Неверный номер записи настроек.')
    changes=body['changes'];_validate(reader,engine,changes)
    with closing(_connection()) as db,db:
        db.execute('BEGIN IMMEDIATE');row=_row(db,kind,identity,engine)
        if row and row['writer']==writer and seq<=row['seq']:return _response(row,reader,engine)
        values,_=_stored(row,reader,engine);values.update(changes);values=_validate(reader,engine,values)
        db.execute('INSERT OR REPLACE INTO reader_state VALUES(?,?,?,?,?,?)',(kind,identity,engine,json.dumps(values,ensure_ascii=False),writer,seq))
        return _response(_row(db,kind,identity,engine),reader,engine)


def _appearance_addon():
    from .reader_settings import _reader
    addon=next((a for a in _reader(config()).get('addons',[]) if a['id']=='appearance'),None)
    if not addon or not addon['enabled']:raise ValueError('Оформление чтения отключено.')
    return addon


def _appearance_valid(addon,key,value):
    from .reader_settings import APPEARANCE_CATALOGS
    if key in ('hyphens','anchors'):return type(value) is bool
    if key=='font' and (fonts:=extensions.active('reader_fonts')) and fonts.known(value):return True
    return key in APPEARANCE_CATALOGS and isinstance(value,str) and value in {row['id'] for row in addon[APPEARANCE_CATALOGS[key]]}


def _appearance_tokens(addon):
    # Reading themes reuse the application's generator, so derived states need no second palette.
    c=config();result={}
    for row in addon['themes']:
        if row['id']=='auto':continue
        themed=copy.deepcopy(c);themed['ui']['theme']['colors'].update(background=row['surface'],**{k:row[k] for k in ('surface','ink','muted','border')})
        result[row['id']]={k:v for k,v in design.tokens(themed).items() if k.startswith(('color-','shadow-'))}|{'color-workspace':row['surface']}
    return result


def get_appearance():
    addon=_appearance_addon()
    with closing(_connection()) as db:row=db.execute('SELECT data FROM reader_appearance WHERE id=1').fetchone()
    try:stored=json.loads(row['data']) if row else {}
    except ValueError:stored=None
    if not isinstance(stored,dict):
        logging.warning('Invalid reading style; using configured defaults');stored={}
    # Catalog entries may be retired; each surviving choice stays valid on its own.
    overrides={k:v for k,v in stored.items() if _appearance_valid(addon,k,v)}
    return {'values':{**addon['defaults'],**overrides},'overrides':overrides,'tokens':_appearance_tokens(addon)}


def save_appearance(body):
    addon=_appearance_addon()
    if not isinstance(body,dict) or set(body)!={'overrides'} or not isinstance(body['overrides'],dict):raise ValueError('Неверные поля оформления.')
    if any(not _appearance_valid(addon,k,v) for k,v in body['overrides'].items()):raise ValueError('Настройка оформления вне каталога.')
    with closing(_connection()) as db,db:db.execute('INSERT OR REPLACE INTO reader_appearance VALUES(1,?)',(json.dumps(body['overrides'],ensure_ascii=False),))
    return get_appearance()


def _index_context(kind,identity):
    reader,engine=_scope(kind,identity,'epub');prepared=reader_books.prepare(identity,kind)
    scripts=[file_sha256(extensions.asset(s,'reader')) for s in engine['scripts']]
    key=digest([file_sha256(prepared),reader['navigation']['location_chars'],scripts])
    return reader['navigation']['index_cache_max_bytes'],key


def _index_path(kind,identity):
    base=DATA/'reader-index';folder=base/kind
    for directory in (base,folder):
        if directory.is_symlink() or directory.exists() and not directory.is_dir():raise ValueError('Повреждён каталог индекса.')
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    target=folder/(identity+'.json')
    for file in (target,target.with_suffix('.json.tmp')):
        if file.is_symlink() or file.exists() and not file.is_file():raise ValueError('Повреждён файл индекса.')
    return target


def _locations(value,key,budget):
    if not isinstance(value,list) or not value or any(not isinstance(v,str) or not 9<len(v)<=library.LOCATION_LIMIT or not v.startswith('epubcfi(') or not v.endswith(')') or re.search('[\x00-\x1f\x7f]',v) for v in value):raise ValueError('Неверные позиции текста.')
    if len(json.dumps({'key':key,'locations':value},ensure_ascii=False,indent=2).encode())>budget:raise ValueError('Индекс превышает размер кэша.')
    return value


def get_index(kind,identity):
    budget,key=_index_context(kind,identity);path=_index_path(kind,identity)
    try:
        if path.stat().st_size>budget:raise ValueError('Индекс превышает размер кэша.')
        data=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or set(data)!={'key','locations'} or data['key']!=key:raise ValueError('Индекс устарел.')
        return {'key':key,'locations':_locations(data['locations'],key,budget)}
    except FileNotFoundError:return {'key':key,'locations':None}
    except (ValueError,OSError):
        logging.warning('Invalid reader index; regeneration required')
        return {'key':key,'locations':None}


def save_index(body):
    if not isinstance(body,dict) or set(body)!={'kind','id','key','locations'}:raise ValueError('Неверные поля индекса.')
    budget,key=_index_context(body['kind'],body['id'])
    if body['key']!=key:raise ValueError('Книга или движок изменились. Постройте индекс заново.')
    locations=_locations(body['locations'],key,budget)
    atomic_json(_index_path(body['kind'],body['id']),{'key':key,'locations':locations})
    return {'key':key,'locations':locations}
