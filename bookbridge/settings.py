from http.server import ThreadingHTTPServer
from pathlib import Path
import hashlib,json,logging,os,re,shutil,string,threading,time,urllib.error,urllib.parse,urllib.request
try:import fcntl
except ImportError:fcntl=None;import msvcrt
from .design import contrast
ROOT=Path(__file__).resolve().parent.parent
ASSETS=ROOT/'static'
DATA=ROOT/'data'; DATA.mkdir(exist_ok=True,mode=0o700)
LOCK=threading.RLock()

def lock_file(stream,wait=True):
    """Exclusive inter-process lock held until the stream closes; BlockingIOError when busy."""
    if fcntl:return fcntl.flock(stream,fcntl.LOCK_EX|(0 if wait else fcntl.LOCK_NB))
    stream.seek(0)
    while True:
        try:return msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            if not wait:raise BlockingIOError('Файл занят другим процессом.') from None
            time.sleep(.05)

def file_sha256(path):
    with open(path,'rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()

class Listener(ThreadingHTTPServer):
    """One page asks for dozens of files at once; beyond the default queue of 5 Windows resets the connection."""
    @property
    def request_queue_size(self):return config()['app']['request_queue']

def replace_file(source,target):
    """Windows refuses while anything still reads the target, an antivirus included; the reader lets go within milliseconds."""
    for pause in (.01,.02,.05,.1,.2,.4):
        try:return os.replace(source,target)
        except PermissionError:time.sleep(pause)
    os.replace(source,target)

def read_json(path):
    """Under the lock of atomic_json: on Windows a read caught inside a replace is refused."""
    with LOCK:return json.loads(Path(path).read_text(encoding='utf-8'))

def ensure_space(size,c=None):
    if type(size) is not int or size<0:raise ValueError('Некорректный размер файла.')
    reserve=(c or config())['app']['min_free_disk_mb']*1024*1024
    if shutil.disk_usage(DATA).free-size<reserve:raise ValueError('Недостаточно свободного места для книги. Освободите место и повторите загрузку.')

def spare(path):return path.with_suffix(path.suffix+'.bak')

def atomic_json(path,value,private=False,keep_spare=False):
    """On the disk before it counts; a second copy answers for the few files nothing can be read without."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with LOCK:
        for target in (path,spare(path)) if keep_spare else (path,):
            tmp=target.with_suffix(target.suffix+'.tmp')
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600 if private else 0o644)
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            replace_file(tmp,target)
            if private:os.chmod(target,0o600)
        if fcntl:  # POSIX keeps a rename only once its folder is flushed; Windows journals it itself
            fd=os.open(path.parent,os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)

def read_kept(path):
    """Raw text and value of a file with a spare copy, which takes over if the disk lost the file."""
    for source in (path,spare(path)):
        try:raw=source.read_text(encoding='utf-8');value=json.loads(raw)
        except (OSError,ValueError):continue
        if source!=path:logging.warning('%s was damaged: its spare copy answered',path.name)
        return raw,value
    raise ValueError(f'Файл {path.name} повреждён. Восстановите его из резервной копии.')

def keep_spares():
    """A file written before spares existed gets one at the first start."""
    for path in (ROOT/'config.json',DATA/'secrets.json'):
        if path.exists() and not spare(path).exists():shutil.copyfile(path,spare(path))

CONFIG_VERSION=5

def _theme_font_keys(c):
    # Themes once kept a raw CSS font stack; the catalogue in design.FONTS stores a key and its labels.
    from .design import FONTS
    theme=c['ui']['theme'];font=str(theme.get('font',''))
    if font not in FONTS:theme['font']=next((k for k,v in FONTS.items() if v==font),'humanist' if 'Avenir' in font else 'serif' if 'Georgia' in font or 'Times' in font else 'system')
    theme.setdefault('font_labels',{'system':'Системный','humanist':'Avenir / Segoe','serif':'Georgia'})

def _texts_to_config(c):
    # Status texts, quality labels and the sign-in page used to live in code; the wording below is frozen as it was then.
    c['translation'].setdefault('messages',{
        'job_interrupted':'Работа приостановлена после закрытия программы. Можно продолжить.','job_queued':'Ожидает обработки.',
        'job_cancel_export':'Останавливаю после текущего этапа оформления. Перевод сохранён.','job_cancel_request':'Останавливаю после текущего запроса. Готовый перевод сохранится.',
        'job_paused':'Работа приостановлена.','job_preparing':'Подготавливаю текст…','job_translating':'Перевожу текст…','job_cached':'Использую сохранённый перевод…',
        'job_progress':'Перевожу текст. Готовые части сохраняются автоматически.','job_stopped':'Приостановлено. Готовые части сохранены.','job_reviewing':'Проверяю перевод…',
        'job_review_progress':'Проверяю перевод: {done} из {total} частей.','job_review_stopped':'Проверка приостановлена; готовый перевод сохранён.',
        'job_exporting':'Сохраняю оформление и проверяю документ…','job_export_stopped':'Оформление приостановлено. Перевод сохранён; продолжите, чтобы завершить документ.','job_done':'Документ готов.',
        'status_unverified':'Подключение настроено; выполните тестовый перевод.','status_package_ready':'Пакет установлен.','status_package_missing':'Установите пакет для выбранной пары языков.',
        'status_not_configured':'Выберите модель и адрес подключения.','status_not_signed_in':'Требуется вход ChatGPT и разрешение использовать план.',
        'status_starting':'Модель загружается в память.','status_ready':'Модель готова.','status_stopped':'Запустите выбранную модель кнопкой на главном экране.',
        'status_external_only':'Эта модель подключается через API другого устройства.','status_not_installed':'Модель не скачана. Откройте «Модели на устройстве».',
        'status_insufficient_memory':'Рекомендуется от {gb} ГБ памяти. Выберите меньшую модель или внешний API.','status_working':'Модель выполняет запрос.',
        'status_error':'Последний запрос завершился ошибкой. Выполните тест подключения.','status_verified':'Получен реальный ответ модели; дата проверки указана ниже.'})
    c['quality'].setdefault('labels',{
        'empty_translation':'Пустой перевод','unchanged_text':'Текст остался без перевода','numbers_changed':'Числа отличаются от оригинала','possibly_shortened':'Перевод заметно короче оригинала',
        'target_script_missing':'Не найдены буквы ожидаемого языка','possibly_repeated':'Возможны повторения','back_translation_differs':'Обратный перевод сильно отличается; проверьте смысл вручную'})
    c.setdefault('oauth',{}).setdefault('messages',{
        'connected':'Аккаунт подключён. Вернитесь в BookBridge и выберите модель.','no_plan':'Вход выполнен без разрешения использовать план. Повторите вход с разрешением или используйте API.',
        'failed':'Не удалось завершить вход. Проверьте доступность ChatGPT и попробуйте снова.','back':'Вернуться в BookBridge'})
    # Values now derived or never read: the cover ink is the theme surface, the source formats default to the input formats.
    c['ui'].get('library',{}).pop('cover_ink',None);c['ui'].get('reader',{}).get('labels',{}).pop('search_open',None)
    c.get('runtime',{}).pop('minimum_macos',None);c.get('integrations',{}).get('google_cli',{}).pop('authentication_docs',None)
    sources=c.get('sources',{})
    if sorted(sources.get('formats',[]))==sorted(c['formats']['input']):sources.pop('formats')

def _measure_and_engine_builds(c):
    # Text width was rem of the interface (52rem = 90-110 characters); classic typography counts it in em of the book text: 56-72 characters.
    for addon in c['ui'].get('reader',{}).get('addons',[]):
        for row in addon.get('margins',[]):
            if 'measure_rem' in row:row['measure_em']={'narrow':36,'normal':32,'wide':28}.get(row['id'],min(40,round(row.pop('measure_rem')*.6)));row.pop('measure_rem',None)
    # One pinned macOS x64 archive became a build per OS and processor; the folder name keeps an existing manual install.
    r=c.get('runtime',{})
    if 'url' in r and 'builds' not in r:r['builds']={'Darwin-x86_64':{'url':r['url'],'sha256':r['sha256'],'dir':'llama-'+r.get('release','')}}
    for key in ('url','sha256','architecture'):r.pop(key,None)

def _user_cabinet(c):
    # The cabinet section and its summary rows are new in v4; older saved configs gain them once, keeping every other value.
    ui=c.setdefault('ui',{})
    ui.setdefault('cabinet',{'hint':'Здесь только сводка: выберите строку, чтобы изменить настройку в её разделе.','rows':[{'id':'account','label':'Аккаунт ChatGPT','section':'connections'},{'id':'translator','label':'Переводчик','section':'connections'},{'id':'languages','label':'Языки перевода','section':'offline'},{'id':'appearance','label':'Оформление','section':'appearance'}]})
    sections=ui.get('settings_sections')
    if isinstance(sections,list) and not any(isinstance(g,dict) and g.get('id')=='cabinet' for g in sections):
        sections.insert(0,{'id':'cabinet','label':'Кабинет','panels':[{'id':'cabinet'}]})

def _bookbridge_account(c):
    # The full BookBridge account lives on the cloud sync server (Better Auth cabinet); the local cabinet only links to it via ui.cabinet.auth_url, which must match the Worker's BETTER_AUTH_URL + /cabinet.
    cabinet=c.get('ui',{}).get('cabinet')
    if not isinstance(cabinet,dict):return
    cabinet.setdefault('auth_url','https://bookbridge.example.com/cabinet')
    rows=cabinet.get('rows')
    if isinstance(rows,list) and not any(isinstance(r,dict) and r.get('id')=='bookbridge' for r in rows):
        rows.insert(0,{'id':'bookbridge','label':'Аккаунт BookBridge'})
    if cabinet.get('hint')=='Здесь только сводка: выберите строку, чтобы изменить настройку в её разделе.':
        cabinet['hint']='Здесь только сводка: выберите строку, чтобы изменить настройку в её разделе. Полный аккаунт BookBridge открывается на сервере синхронизации.'

MIGRATIONS={1:_theme_font_keys,2:_texts_to_config,3:_measure_and_engine_builds,4:_user_cabinet,5:_bookbridge_account}

def migrate(c):
    version=c.get('config_version',0)
    if type(version) is not int or not 0<=version<=CONFIG_VERSION:raise ValueError('Конфигурация создана более новой версией приложения. Обновите приложение.')
    for step in range(version+1,CONFIG_VERSION+1):MIGRATIONS[step](c)
    c['config_version']=CONFIG_VERSION
    return c

def config():
    with LOCK:
        path=ROOT/'config.json';raw,c=read_kept(path)
        if c.get('config_version')==CONFIG_VERSION:return c
        version=c.get('config_version',0);c=migrate(c)
        path.with_name(f'config.v{version}.backup.json').write_text(raw,encoding='utf-8');atomic_json(path,c)
        return c

class ConfigConflict(ValueError):pass

def config_revision(c):return hashlib.sha256(json.dumps(c,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def save_versioned(c,revision):
    with LOCK:
        current=config()
        if revision!=config_revision(current):raise ConfigConflict(current['ui']['copy']['error_config_changed'])
        save_config(c)
        return {'ok':True,'config_revision':config_revision(c)}

def save_config(c):
    from .design import validate_theme
    skew=c.get('oauth',{}).get('clock_skew_seconds',0)
    if type(skew) is not int or not 0<=skew<=120:raise ValueError('Запас времени входа: целое число от 0 до 120 секунд.')
    if 'theme' not in c.setdefault('ui', {}):
        c['ui']['theme'] = config()['ui']['theme']
    validate_theme(c['ui']['theme'])
    if c['app']['host']!='127.0.0.1':raise ValueError('Основной адрес остаётся 127.0.0.1. Доступ с телефона включается отдельно.')
    folder=Path(c['app']['exports_folder'])
    if folder.is_absolute() or '..' in folder.parts or not folder.parts:raise ValueError('Папка готовых документов должна находиться внутри папки приложения.')
    if type(c['app']['port']) is not int or not 1024<=c['app']['port']<=65535:raise ValueError('Недопустимый порт.')
    if type(c['app'].get('request_queue')) is not int or not 16<=c['app']['request_queue']<=1024:raise ValueError('Очередь соединений: от 16 до 1024.')
    if not 1<=float(c['app']['request_idle_timeout'])<=600:raise ValueError('Время ожидания передачи: от 1 до 600 секунд.')
    if int(c['app']['min_free_disk_mb'])<64:raise ValueError('Запас свободного диска: не менее 64 МБ.')
    validate_fields(c)
    if not 1<=int(c['app']['max_parallel_jobs'])<=4:raise ValueError('Одновременных книг: от 1 до 4. Изменение требует перезапуска.')
    if c['ui']['default_output'] not in c['formats']['output']:raise ValueError('Проверьте формат по умолчанию.')
    ui=c['ui']
    if 'reader' in ui:
        from .reader_settings import validate_reader
        validate_reader(ui['reader'],c['formats']['input'])
    sheet=ui.get('sheets')
    if sheet is not None:
        if not isinstance(sheet,dict) or type(sheet.get('enabled')) is not bool:raise ValueError('Проверьте настройки мобильных панелей.')
        h=sheet.get('heights',{})
        if not isinstance(h,dict) or set(h)!={'compact','expanded'} or any(type(v) not in (int,float) for v in h.values()) or not 30<=h['compact']<h['expanded']<=96:raise ValueError('Проверьте высоту мобильных панелей.')
        if type(sheet.get('dismiss')) not in (int,float) or not 0<sheet['dismiss']<1 or any(type(sheet.get(k)) is not int or not low<=sheet[k]<=high for k,low,high in (('glide_ms',0,2000),('drag_px',1,64))):raise ValueError('Проверьте жесты мобильных панелей.')
        if sheet.get('default_state') not in h or any(not isinstance(sheet.get('labels',{}).get(k),str) or not sheet['labels'][k].strip() for k in ('resize',)):raise ValueError('Проверьте подписи мобильных панелей.')
    if type(ui.get('preview_page_size')) is not int or not 1<=ui['preview_page_size']<=200:raise ValueError('Размер страницы предпросмотра: целое число от 1 до 200.')
    if any(not isinstance(row,dict) or not isinstance(row.get('icon'),str) or not row['icon'].strip() for row in ui.get('navigation') or []):raise ValueError('Проверьте значки навигации.')
    for key,allowed in [('navigation',{'translate','read','documents'}),('input_modes',{'document','text'})]:
        rows=ui[key];ids=[row['id'] for row in rows]
        required=allowed-({'read'} if key=='navigation' else set())
        extra=[row for row in rows if row['id'] not in allowed]
        if len(ids)!=len(set(ids)) or not required<=set(ids) or key!='navigation' and extra or any(not isinstance(row['label'],str) or not row['label'].strip() for row in rows):raise ValueError('Проверьте каталог навигации и настроек.')
        if any(not re.fullmatch('[a-z][a-z0-9_]*',row['id']) or not isinstance(row.get('plugin'),str) or not re.fullmatch(r'plugins/[a-z0-9_-]+\.mjs',str(row.get('module'))) for row in extra):raise ValueError('Экран плагина должен указывать плагин и модуль.')
    sections=ui['settings_sections']
    allowed_sections={'cabinet','connections','models','offline','layout','appearance','plugins','config','plan','quality'}
    if not isinstance(sections,list) or not sections:raise ValueError('Проверьте каталог навигации и настроек.')
    for g in sections:
        if not isinstance(g,dict):raise ValueError('Проверьте каталог навигации и настроек.')
    group_ids=[g.get('id') for g in sections]
    if any(not isinstance(i,str) or not i.strip() for i in group_ids) or len(group_ids)!=len(set(group_ids)):raise ValueError('Проверьте каталог навигации и настроек.')
    seen_panels=set()
    for g in sections:
        label=g.get('label','')
        if not isinstance(label,str) or not label.strip():raise ValueError('Проверьте каталог навигации и настроек.')
        panels=g.get('panels',[g])
        if not isinstance(panels,list) or not panels:raise ValueError('Проверьте каталог навигации и настроек.')
        for p in panels:
            if not isinstance(p,dict) or not isinstance(p.get('id'),str) or p['id'] not in allowed_sections:raise ValueError('Проверьте каталог навигации и настроек.')
            if 'label' in p and (not isinstance(p['label'],str) or not p['label'].strip()):raise ValueError('Проверьте каталог навигации и настроек.')
            if 'collapsed' in p and type(p['collapsed']) is not bool:raise ValueError('Проверьте каталог навигации и настроек.')
            if p['id'] in seen_panels:raise ValueError('Проверьте каталог навигации и настроек.')
            seen_panels.add(p['id'])
    if seen_panels!=allowed_sections:raise ValueError('Проверьте каталог навигации и настроек.')
    cabinet=ui.get('cabinet');targets=set(group_ids)|seen_panels
    def cabinet_row_ok(r):
        if not isinstance(r,dict) or not isinstance(r.get('label'),str) or not r['label'].strip():return False
        # The BookBridge account row links out to the sync server's cabinet (ui.cabinet.auth_url); every other row opens its owning section.
        if r.get('id')=='bookbridge':return 'section' not in r
        return r.get('id') in {'account','translator','languages','appearance'} and r.get('section') in targets
    auth_url=cabinet.get('auth_url','') if isinstance(cabinet,dict) else None
    parsed_auth_url=urllib.parse.urlparse(auth_url) if isinstance(auth_url,str) else None
    auth_url_ok=isinstance(auth_url,str) and (not auth_url or (parsed_auth_url.scheme in {'http','https'} and parsed_auth_url.netloc and not any(ch.isspace() for ch in auth_url)))
    if not isinstance(cabinet,dict) or not isinstance(cabinet.get('rows'),list) or not cabinet['rows'] or any(not cabinet_row_ok(r) for r in cabinet['rows']) or len({r['id'] for r in cabinet['rows']})!=len(cabinet['rows']) or not auth_url_ok or ('hint' in cabinet and (not isinstance(cabinet['hint'],str) or not cabinet['hint'].strip())):raise ValueError('Проверьте состав кабинета пользователя.')
    if 'library' in ui:
        lib=ui['library']
        if not isinstance(lib,dict):raise ValueError('Проверьте настройки каталога книг.')
        if not isinstance(lib.get('view'),str) or lib['view'] not in {'tiles','list'}:raise ValueError('Проверьте вид каталога книг.')
        views=lib.get('views')
        if not isinstance(views,list) or len(views)!=2:raise ValueError('Проверьте виды каталога книг.')
        if any(not isinstance(v,dict) or not isinstance(v.get('id'),str) for v in views):raise ValueError('Проверьте виды каталога книг.')
        vids=[v.get('id') for v in views]
        if set(vids)!={'tiles','list'} or len(vids)!=len(set(vids)):raise ValueError('Проверьте виды каталога книг.')
        if any(not isinstance(v,dict) or not isinstance(v.get('label'),str) or not v['label'].strip() for v in views):raise ValueError('Проверьте виды каталога книг.')
        if not isinstance(lib.get('view_label'),str) or not lib['view_label'].strip():raise ValueError('Проверьте название каталога книг.')
        for key,active,allowed in [('sorts','sort',{'recent','added','title','author','progress'}),('filters','filter',{'all','reading','unread','finished','translations'})]:
            rows=lib.get(key)
            if not isinstance(rows,list) or not rows or any(not isinstance(v,dict) or v.get('id') not in allowed or not isinstance(v.get('label'),str) or not v['label'].strip() for v in rows) or len({v['id'] for v in rows})!=len(rows) or lib.get(active) not in {v['id'] for v in rows}:raise ValueError('Проверьте сортировки и фильтры каталога книг.')
        palette=lib.get('cover_palette');lib.pop('cover_ink',None)
        if not isinstance(palette,list) or not 1<=len(palette)<=16 or any(not isinstance(v,str) or not re.fullmatch('#[0-9a-fA-F]{6}',v) or contrast(cover_ink(c),v)<4.5 for v in palette):raise ValueError('Проверьте цвета обложек: текст на обложке должен читаться.')
        for key,low,high in [('continue_count',0,24),('add_poll_ms',100,5000),('add_timeout_ms',1000,600000)]:
            if type(lib.get(key)) is not int or not low<=lib[key]<=high:raise ValueError('Проверьте параметры каталога книг.')
        for key,low,high in [('finished_at',.5,1),('tile_rem',4,20),('tile_compact_rem',4,20)]:
            if type(lib.get(key)) not in (int,float) or not low<=lib[key]<=high:raise ValueError('Проверьте параметры каталога книг.')
        cover_limits(lib.get('cover'))
        library_metadata_limit(c)
        for key in ('search_delay_ms','position_delay_ms'):
            if type(lib.get(key)) is not int or not 0<=lib[key]<=10000:raise ValueError('Проверьте задержки каталога книг.')
    if ui['default_input'] not in {'document','text'}:raise ValueError('Выберите режим ввода по умолчанию.')
    for key in ('poll_ms','model_poll_ms','toast_ms'):
        if not 500<=int(c['ui'][key])<=60000:raise ValueError('Интервалы интерфейса: от 500 до 60000 миллисекунд.')
    for key in ('threads','beam_size','max_source_tokens','max_batch_size','max_decoding_length'):
        if not 1<=int(c['offline'][key])<=4096:raise ValueError('Проверьте параметры языкового пакета.')
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',c['layout']['translation_color']):raise ValueError('Цвет перевода: #RRGGBB.')
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',c['layout']['text_color']) or not 1<=c['layout']['line_height']<=2:raise ValueError('Проверьте цвет текста и межстрочный интервал.')
    if sum(bool(p.get('managed')) for p in c['providers'])!=1:raise ValueError('Укажите одно управляемое локальное подключение.')
    from .plugins import validate as validate_plugins
    from .extensions import validate as validate_extensions
    from .ui import validate as validate_ui
    from .exporters import validate_pdf_preservation
    validate_extensions(c)
    validate_ui(c)
    validate_plugins(c)
    validate_pdf_preservation(c['layout'])
    ids=set()
    for p in c['providers']:
        if p['id'] in ids:raise ValueError('Идентификаторы подключений должны отличаться.')
        ids.add(p['id'])
        if p['type'] not in ('argos','chatgpt','responses','chat','ollama','opencode'):raise ValueError('Неизвестный тип подключения.')
        if p['base_url'] and not p['base_url'].startswith(('https://','http://')):raise ValueError('Адрес API должен начинаться с http:// или https://.')
    if c['translation']['provider'] not in ids:raise ValueError('Выберите подключение.')
    q=c.get('quality',{})
    check_messages(c['translation'].get('messages'),'Проверьте тексты состояния перевода.');check_messages(q.get('labels'),'Проверьте подписи признаков проверки качества.');check_messages(c.get('oauth',{}).get('messages'),'Проверьте тексты страницы входа.')
    for key,value in q['rules'].items():
        if type(value) not in (int,float) or not 0<=value<=10000:raise ValueError('Проверьте пороги проверки качества.')
    for key in ('shortened_ratio','repeat_unique_ratio','back_overlap_ratio'):
        if not 0<=q['rules'][key]<=1:raise ValueError('Относительные пороги качества: от 0 до 1.')
    if not 1<=c['app']['slow_job_seconds']<=86400:raise ValueError('Проверьте порог времени обработки.')
    if not 1<=int(c['ui']['quick_translation']['max_chars'])<=100000:raise ValueError('Проверьте ограничение длины быстрого перевода.')
    if q.get('provider','same') not in ids|{'same'}:raise ValueError('Выберите подключение для проверки.')
    if type(q.get('max_segments',0)) is not int or q.get('max_segments',0)<0:raise ValueError('Количество частей для проверки должно быть целым неотрицательным числом.')
    if 'runtime' in c:
        r=c['runtime']
        if type(r['port']) is not int or not 1024<=r['port']<=65535 or r['port']==c['app']['port']:raise ValueError('Проверьте отдельный порт движка моделей.')
        if not 512<=int(r['context'])<=32768 or not 1<=int(r['threads'])<=64:raise ValueError('Проверьте память контекста и потоки движка.')
        if any(not b['url'].startswith('https://') or not re.fullmatch(r'[a-f0-9]{64}',b['sha256']) or not re.fullmatch(r'[A-Za-z0-9_.-]+',b['dir']) for b in r.get('builds',{}).values()):raise ValueError('Сборка движка: нужны HTTPS, SHA256 и простое имя папки.')
    seen=set()
    for m in c.get('model_catalog',[]):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',m['id']) or m['id'] in seen:raise ValueError('Проверьте идентификаторы моделей.')
        seen.add(m['id'])
        if m.get('url') and (not m['url'].startswith('https://') or not re.fullmatch(r'[a-f0-9]{64}',m['sha256'])):raise ValueError('Для скачивания модели нужны HTTPS и SHA256.')
        if not 64<=int(m.get('max_source_bytes',0))<=16000:raise ValueError('Проверьте размер фрагмента модели.')
        fields={key for _,key,_,_ in string.Formatter().parse(m.get('prompt_template','')) if key is not None}
        if fields-{'source','target','source_name','target_name','text'} or 'text' not in fields:raise ValueError('Проверьте шаблон запроса модели.')
    atomic_json(ROOT/'config.json',c,keep_spare=True)

def check_messages(block,error):
    """A block of visible texts: non-empty strings whose {fields} parse. A test ties the keys to the code that says them."""
    if not isinstance(block,dict) or not block or any(not isinstance(v,str) or not v.strip() for v in block.values()):raise ValueError(error)
    for v in block.values():
        try:list(string.Formatter().parse(v))
        except ValueError:raise ValueError(error) from None
    return block

def library_metadata_limit(c):
    n=c['ui']['library'].get('metadata_max_chars')
    if type(n) is not int or not 1<=n<=10000:raise ValueError('Проверьте ограничение длины сведений о книге.')
    return n

COVER_LIMITS={'width':1024,'height':1024,'max_source_bytes':134217728,'max_image_bytes':33554432,'max_image_pixels':40000000,'max_zip_entries':20000}

def cover_limits(cover):
    """ui.library.cover: exactly the COVER_LIMITS keys, whole numbers from 1 up to each ceiling; covers.py reads it through here."""
    if not isinstance(cover,dict) or set(cover)!=set(COVER_LIMITS):raise ValueError('Проверьте параметры обложек.')
    if any(type(cover[key]) is not int or not 1<=cover[key]<=limit for key,limit in COVER_LIMITS.items()):raise ValueError('Проверьте параметры обложек.')
    return dict(cover)

def cover_ink(c):return c['ui']['theme']['colors']['surface']

ID=re.compile('[a-f0-9]{32}')

def is_id(value):return isinstance(value,str) and ID.fullmatch(value) is not None

def reader_formats(c=None,reflowable=None):
    """Formats of the reader engines (ui.reader.engines[].formats); reflowable True/False keeps only engines with/without that flag."""
    return tuple(f for e in (c or config())['ui']['reader']['engines'] if reflowable is None or bool(e.get('reflowable'))==reflowable for f in e['formats'])

def format_names(formats,union='или'):
    names=[f.upper() for f in formats]
    return ', '.join(names[:-1])+' '+union+' '+names[-1] if len(names)>1 else ''.join(names)

def secrets():
    p=DATA/'secrets.json'
    with LOCK:return read_kept(p)[1] if p.exists() or spare(p).exists() else {}

def put_secret(key,value):
    with LOCK:
        data=secrets()
        if value:data[key]=value
        else:data.pop(key,None)
        atomic_json(DATA/'secrets.json',data,True,keep_spare=True)

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

class SafeRedirects(urllib.request.HTTPRedirectHandler):
    """A key or password belongs to the address it was meant for: a redirect elsewhere goes on without it."""
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        follow=super().redirect_request(req,fp,code,msg,headers,newurl)
        if follow and urllib.parse.urlsplit(newurl)[:2]!=urllib.parse.urlsplit(req.full_url)[:2]:
            for name in ('Authorization','Cookie'):follow.remove_header(name)
        return follow

urllib.request.install_opener(urllib.request.build_opener(SafeRedirects))

class RemoteError(RuntimeError):
    def __init__(self,status,message,code=None):self.status=status;self.code=code;super().__init__(message)

REAUTH_CODES=frozenset({'invalid_grant','invalid_refresh_token','token_expired','refresh_token_expired','refresh_token_invalidated','refresh_token_reused'})

def oauth_code(error):
    try:raw=error.read(16384)
    except Exception:return None
    try:body=json.loads(raw)
    except ValueError:return None
    if not isinstance(body,dict):return None
    value=body.get('error')
    if isinstance(value,dict):value=value.get('code')
    return value if isinstance(value,str) and value in REAUTH_CODES|{'invalid_client'} else None

def request(url,data=None,headers=None,timeout=120,form=False,stream=False,method=None):
    if not url.startswith(('http://','https://')):raise ValueError('Неверный адрес сервиса.')
    h={'User-Agent':'BookBridge/1.0',**(headers or {})}
    if data is not None:
        if form:
            from urllib.parse import urlencode
            body=urlencode(data).encode();h['Content-Type']='application/x-www-form-urlencoded'
        else:body=json.dumps(data,ensure_ascii=False).encode();h['Content-Type']='application/json'
    else:body=None
    req=urllib.request.Request(url,body,h,method=method)
    try:
        r=urllib.request.urlopen(req,timeout=timeout)
        if stream:return r
        with r:
            raw=r.read()
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as e:
        # Do not expose provider bodies: they may echo source text or credentials.
        message={401:'Проверьте вход или API-ключ.',403:'Доступ запрещён сервисом. Проверьте права аккаунта и доступность модели.',404:'Адрес или модель не найдены.',429:'Исчерпан лимит запросов или средств.'}.get(e.code,'Сервис временно недоступен.')
        raise RemoteError(e.code,f'HTTP {e.code}. {message}',oauth_code(e)) from None
    except (urllib.error.URLError,TimeoutError,OSError):raise RemoteError(0,'Нет связи с сервисом. Проверьте адрес, интернет и запущен ли локальный сервер.') from None


def fill_missing(value,defaults):
    """Add newly introduced fields to old job snapshots without changing saved choices."""
    import copy
    result=copy.deepcopy(value)
    for key,default in defaults.items():
        if key not in result:result[key]=copy.deepcopy(default)
        elif isinstance(default,dict) and isinstance(result[key],dict):result[key]=fill_missing(result[key],default)
    return result


def field_rules(c):
    from .design import NUMBER_RANGES
    if not isinstance(c['ui'].get('fields'),dict):raise ValueError('Проверьте схему полей настроек.')
    result={}
    for identity,row in c['ui']['fields'].items():
        if 'max_field' in row and (not isinstance(row['max_field'],str) or row['max_field'] not in c['ui']['fields'] or row['max_field']==identity):raise ValueError('Проверьте зависимые ограничения полей.')
        rule=dict(row)
        if 'theme_range' in row:rule['minimum'],rule['maximum']=NUMBER_RANGES[row['theme_range']]
        result[identity]=rule
    return result


def validate_fields(c):
    import math
    rules=field_rules(c)
    for identity,row in rules.items():
        if row.get('type') not in ('integer','number') or not isinstance(row.get('path'),list) or not row['path'] or any(not isinstance(k,str) or k in ('__proto__','constructor','prototype') for k in row['path']):raise ValueError('Проверьте схему настроек.')
        low,high=row['minimum'],row['maximum']
        if row.get('max_field'):
            bound=c
            for key in rules[row['max_field']]['path']:bound=bound[key]
            high=min(high,bound)
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (low,high,row['step'])) or low>high or row['step']<=0:raise ValueError('Проверьте ограничения настроек.')
        value=c
        for key in row['path']:value=value[key]
        if type(value) not in ((int,) if row['type']=='integer' else (int,float)) or not math.isfinite(value) or not low<=value<=high or abs((value-low)/row['step']-round((value-low)/row['step']))>1e-8:
            message=c['ui']['copy']['error_setting_range'];values={'name':c['ui']['copy'][row['label_key']],'min':low,'max':high}
            for k,v in values.items():message=message.replace('{'+k+'}',str(v))
            raise ValueError(message)
