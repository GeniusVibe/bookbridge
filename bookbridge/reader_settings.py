from . import settings
from .library import LOCATION_PROTOCOL
from .ui import sheet_config
from .archives import validate_limits
from .design import contrast
import re

LABELS={'mode','spread','fullscreen','exit_fullscreen','toc','empty_toc','opening','error','search','find','download','previous','next','page','smaller','larger','options'}
LABELS|={'preview_source','preview_full','preview_bilingual','preview_convert','preview_scan'}
LABELS|={'progress','preview_error','position','zoom','font_size','fit_page','fit_width','pixels','indexing','navigation_unavailable','state_error','save_error','index_cache_error','reset_view','paper','paper_help'}
LABELS|={'progress_percent','progress_screen','progress_book','progress_chapter','zoom_reset','back'}
EPUB_LABELS={'section','search_empty','searching','position_reset'}
MODE_IDS={'pages','vertical','horizontal'}
SPREAD_IDS={'auto','single','double'}
LIMITS={'spread_min_width':(360,2048),'save_delay_ms':(0,5000),'bookmark_label_max_chars':(1,1000)}
HOST_ACTIONS={'library','notes','settings'}
APPEARANCE_CATALOGS={'theme':'themes','font':'fonts','spacing':'spacings','margin':'margins','align':'aligns'}


def validate_appearance(a):
    for key in APPEARANCE_CATALOGS.values():
        rows=a.get(key)
        if not isinstance(rows,list) or not 1<=len(rows)<=12 or any(not isinstance(row,dict) or not isinstance(row.get('id'),str) or not re.fullmatch('[a-z][a-z0-9_-]{0,31}',row['id']) or not isinstance(row.get('label'),str) or not row['label'].strip() for row in rows) or len({row['id'] for row in rows})!=len(rows):raise ValueError('Проверьте каталоги оформления чтения.')
    defaults=a.get('defaults')
    if not isinstance(defaults,dict) or set(defaults)!={*APPEARANCE_CATALOGS,'hyphens'} or type(defaults['hyphens']) is not bool or any(defaults[key] not in {row['id'] for row in a[name]} for key,name in APPEARANCE_CATALOGS.items()):raise ValueError('Проверьте оформление чтения по умолчанию.')
    concrete={row['id'] for row in a['themes'] if row['id']!='auto'};auto=a.get('auto_themes')
    if not concrete or not isinstance(auto,dict) or set(auto)!={'light','dark'} or not set(auto.values())<=concrete:raise ValueError('Проверьте автоматический выбор темы чтения.')
    for row in a['themes']:
        if row['id']=='auto':continue
        if type(row.get('dark')) is not bool or any(not isinstance(row.get(k),str) or not re.fullmatch('#[0-9a-fA-F]{6}',row[k]) for k in ('surface','ink','muted','border','desk')) or not isinstance(row.get('page_filter'),str) or not re.fullmatch(r'none|[a-z-]+\([0-9.]+(deg|%)?\)( [a-z-]+\([0-9.]+(deg|%)?\))*',row['page_filter']):raise ValueError('Проверьте цвета темы чтения.')
        if contrast(row['ink'],row['surface'])<4.5 or contrast(row['muted'],row['surface'])<3:raise ValueError('Контраст темы чтения слишком низкий.')
    if any(not isinstance(row.get('stack'),str) or not re.fullmatch(r'[A-Za-z0-9 ,"-]+',row['stack']) or type(row.get('force')) is not bool for row in a['fonts']):raise ValueError('Проверьте шрифты чтения.')
    if any(type(row.get('line_height')) not in (int,float) or not 1<=row['line_height']<=2.5 for row in a['spacings']):raise ValueError('Проверьте междустрочные интервалы.')
    if any(type(row.get('measure_em')) not in (int,float) or not 20<=row['measure_em']<=45 for row in a['margins']):raise ValueError('Проверьте поля текста.')


def validate_reader(r,input_formats=None):
    if not isinstance(r,dict):raise ValueError('Настройки чтения должны быть объектом.')
    opts=r.get('gestures',{})
    if not isinstance(opts,dict) or type(opts.get('edge_fraction')) not in (int,float) or not .1<=opts['edge_fraction']<=.35:raise ValueError('Проверьте зоны перелистывания.')
    for key,low,high in [('max_move_px',1,30),('max_tap_ms',50,500),('double_click_ms',200,600),('swipe_min_px',20,200),('swipe_max_ms',50,2000),('wheel_turn_ms',50,1000)]:
        if type(opts.get(key)) is not int or not low<=opts[key]<=high:raise ValueError('Проверьте параметры тапов.')
    if type(opts.get('swipe_axis_ratio')) not in (int,float) or not 1<=opts['swipe_axis_ratio']<=3:raise ValueError('Проверьте направление свайпа.')
    labels=r.get('labels')
    if not isinstance(labels,dict) or not LABELS<=set(labels) or any(not isinstance(labels[k],str) or not labels[k].strip() for k in LABELS):raise ValueError('Проверьте подписи в настройках чтения.')
    modes=r.get('modes')
    if not isinstance(modes,list) or len(modes)!=3 or any(not isinstance(m,dict) for m in modes):raise ValueError('Проверьте режимы чтения.')
    ids=[m.get('id') for m in modes]
    if any(not isinstance(i,str) for i in ids) or len(set(ids))!=3 or set(ids)!=MODE_IDS:raise ValueError('Проверьте идентификаторы режимов чтения.')
    for m in modes:
        if not isinstance(m.get('label'),str) or not m['label'].strip():raise ValueError('Проверьте названия режимов чтения.')
    spreads=r.get('spreads')
    if not isinstance(spreads,list) or len(spreads)!=3 or any(not isinstance(s,dict) for s in spreads):raise ValueError('Проверьте развороты.')
    sids=[s.get('id') for s in spreads]
    if any(not isinstance(i,str) for i in sids) or len(set(sids))!=3 or set(sids)!=SPREAD_IDS:raise ValueError('Проверьте идентификаторы разворотов.')
    if any(not isinstance(s.get('label'),str) or not s['label'].strip() for s in spreads):raise ValueError('Проверьте названия разворотов.')
    if not isinstance(r.get('default_mode'),str) or r['default_mode'] not in set(ids):raise ValueError('Проверьте режим чтения по умолчанию.')
    if not isinstance(r.get('default_spread'),str) or r['default_spread'] not in SPREAD_IDS:raise ValueError('Проверьте разворот по умолчанию.')
    for key,(low,high) in LIMITS.items():
        value=r.get(key)
        if type(value) is not int or not low<=value<=high:raise ValueError(f'Проверьте значение «{key}» в настройках чтения: от {low} до {high}.')
    if 'archive' in r:validate_limits(r['archive'])
    paper=r.get('paper',{});formats=paper.get('formats') if isinstance(paper,dict) else None
    if not isinstance(paper,dict) or set(paper)!={'default','default_fixed','inset','sheet_padding_px','sheet_padding_compact_px','sheet_padding_block_px','sheet_padding_block_compact_px','formats'} or any(type(paper[k]) is not int or not 0<=paper[k]<=160 for k in paper if k not in ('default','default_fixed','formats')) or not isinstance(formats,list) or not 1<=len(formats)<=20:raise ValueError('Проверьте форматы листа читалки.')
    seen=set()
    for p in formats:
        if not isinstance(p,dict) or not isinstance(p.get('id'),str) or not re.fullmatch('[a-z][a-z0-9_-]{0,31}',p['id']) or p['id'] in seen or not isinstance(p.get('label'),str) or not p['label'].strip():raise ValueError('Проверьте каталог форматов листа.')
        seen.add(p['id'])
        if p['id']=='screen':
            if set(p)!={'id','label'}:raise ValueError('Формат экрана не требует размеров.')
        elif 'ratio' in p:
            if set(p)!={'id','label','ratio','margin','min_page_px','inset_compact'} or type(p['ratio']) is not float or not .4<=p['ratio']<=1 or type(p['margin']) is not float or not 0<=p['margin']<=.25 or type(p['min_page_px']) is not int or not 200<=p['min_page_px']<=800 or type(p['inset_compact']) is not int or not 0<=p['inset_compact']<=32:raise ValueError('Проверьте пропорции листа книги.')
        elif set(p)!={'id','label','width_mm','height_mm'} or any(type(p.get(k)) not in (int,float) or not 25<=p[k]<=1000 for k in ('width_mm','height_mm')):raise ValueError('Проверьте размеры листа в миллиметрах.')
    if 'screen' not in seen or not isinstance(paper['default'],str) or paper['default'] not in seen or paper['default_fixed'] not in {p['id'] for p in formats if 'ratio' not in p}:raise ValueError('Проверьте исходный формат листа.')
    z=r.get('zoom');views=r.get('progress_views')
    if not isinstance(z,dict) or set(z)!={'min','max','wheel_plain','wheel_speed','wheel_line_px','hud_ms','settle_ms'} or type(z['wheel_plain']) is not bool or type(z['min']) not in (int,float) or type(z['max']) not in (int,float) or not .1<=z['min']<1<z['max']<=8 or type(z['wheel_speed']) is not float or not 0<z['wheel_speed']<=.02 or any(type(z[k]) is not int or not 1<=z[k]<=10000 for k in ('wheel_line_px','hud_ms','settle_ms')):raise ValueError('Проверьте масштаб листа.')
    if not isinstance(views,list) or not views or any(not isinstance(v,dict) or set(v)!={'id','label'} or v['id'] not in {'percent','screen','book','chapter'} or not isinstance(v['label'],str) or not v['label'].strip() for v in views) or len({v['id'] for v in views})!=len(views):raise ValueError('Проверьте виды прогресса чтения.')
    actions=r.get('host_actions')
    if not isinstance(actions,list) or len(actions)>8 or any(not isinstance(row,dict) or set(row)!={'id','icon','label'} or any(not isinstance(row[k],str) or not row[k].strip() for k in row) or row['id'] not in HOST_ACTIONS for row in actions) or len({row['id'] for row in actions})!=len(actions):raise ValueError('Проверьте действия панели читалки.')
    nav=r.get('navigation',{})
    if not isinstance(nav,dict) or type(nav.get('enabled')) is not bool:raise ValueError('Проверьте параметры быстрого перехода.')
    fits=nav.get('pdf_fit_by_mode')
    if not isinstance(fits,dict) or set(fits)!=MODE_IDS or any(v not in ('page-fit','page-width') for v in fits.values()):raise ValueError('Проверьте вписывание PDF в режимах чтения.')
    for key,low,high in [('preview_delay_ms',0,1000),('index_delay_ms',0,5000),('state_timeout_ms',50,10000),('preview_width',64,512),('preview_height',64,640),('screen_rate_min_locations',1,100),('preview_cache',1,24),('preview_chars',40,1000),('progress_steps',100,10000),('location_chars',200,10000)]:
        if type(nav.get(key)) is not int or not low<=nav[key]<=high:raise ValueError('Проверьте параметры быстрого перехода.')
    if type(nav.get('index_cache_max_bytes')) is not int or not 1024<=nav['index_cache_max_bytes']<=4*1024*1024:raise ValueError('Проверьте размер кэша индекса.')
    low,high=nav.get('pdf_zoom_min'),nav.get('pdf_zoom_max')
    if type(low) not in (int,float) or type(high) not in (int,float) or not .1<=low<high<=10:raise ValueError('Проверьте границы масштаба PDF.')
    scales=nav.get('pdf_scales')
    if not isinstance(scales,list) or not 1<=len(scales)<=20 or any(type(v) not in (int,float) or not low<=v<=high for v in scales) or scales!=sorted(set(scales)):raise ValueError('Проверьте варианты масштаба PDF.')
    if 'epub' in r:
        epub=r['epub']
        if not isinstance(epub,dict) or set(epub)!={'font_min','font_max','font_default','font_step','search_limit','open_timeout_ms'}:raise ValueError('Проверьте параметры читалки EPUB.')
        for key in ('font_min','font_max','font_default','font_step','search_limit','open_timeout_ms'):
            if type(epub[key]) is not int:raise ValueError('Проверьте параметры читалки EPUB.')
        if not 8<=epub['font_min']<=epub['font_default']<=epub['font_max']<=72:raise ValueError('Проверьте размеры шрифта читалки EPUB: от 8 до 72.')
        if not 1<=epub['font_step']<=16:raise ValueError('Проверьте шаг шрифта читалки EPUB: от 1 до 16.')
        if not 1000<=epub['open_timeout_ms']<=120000:raise ValueError('Время открытия EPUB: от 1 до 120 секунд.')
        if not 1<=epub['search_limit']<=1000:raise ValueError('Проверьте предел поиска читалки EPUB: от 1 до 1000.')
        if not EPUB_LABELS<=set(labels) or any(not isinstance(labels[k],str) or not labels[k].strip() for k in EPUB_LABELS):raise ValueError('Проверьте подписи в настройках чтения.')
    if 'engines' in r:
        engines=r['engines']
        if not isinstance(engines,list) or not engines or any(not isinstance(e,dict) for e in engines):raise ValueError('Проверьте каталог читалок.')
        seen_ids=set();seen_formats=set()
        for e in engines:
            eid=e.get('id')
            if not isinstance(eid,str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}',eid) or eid in seen_ids:raise ValueError('Проверьте идентификаторы читалок.')
            seen_ids.add(eid)
            if not isinstance(e.get('label'),str) or not e['label'].strip():raise ValueError('Проверьте названия читалок.')
            if type(e.get('enabled')) is not bool or type(e.get('reflowable',False)) is not bool:raise ValueError('Проверьте признак включения читалок.')
            formats=e.get('formats')
            if not isinstance(formats,list) or not formats or any(not isinstance(f,str) or f not in (input_formats or settings.config()['formats']['input']) for f in formats) or len(formats)!=len(set(formats)):raise ValueError('Проверьте форматы читалок.')
            if e['enabled']:
                if seen_formats&set(formats):raise ValueError('Проверьте форматы читалок: форматы включённых читалок не должны повторяться.')
                seen_formats|=set(formats)
            _reader_path(e.get('module'),'.mjs')
            scripts=e.get('scripts')
            if not isinstance(scripts,list) or any(not isinstance(s,str) for s in scripts):raise ValueError('Проверьте скрипты читалок.')
            for s in scripts:_reader_path(s,'.js')
    if 'addons' in r:
        addons=r['addons']
        if not isinstance(addons,list) or len(addons)>32 or any(not isinstance(a,dict) for a in addons):raise ValueError('Проверьте каталог дополнений.')
        seen_addon_ids=set();seen_addon_modules=set()
        engine_modules={e['module'] for e in r.get('engines',[]) if isinstance(e,dict)}
        for a in addons:
            aid=a.get('id')
            if not isinstance(aid,str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}',aid) or aid in seen_addon_ids:raise ValueError('Проверьте идентификаторы дополнений.')
            seen_addon_ids.add(aid)
            if not isinstance(a.get('label'),str) or not a['label'].strip():raise ValueError('Проверьте названия дополнений.')
            if type(a.get('enabled')) is not bool:raise ValueError('Проверьте признак включения дополнений.')
            _reader_path(a.get('module'),'.mjs')
            if 'engines' in a and (not isinstance(a['engines'],list) or not a['engines'] or any(not isinstance(e,str) or e not in {row['id'] for row in r.get('engines',[])} for e in a['engines']) or len(set(a['engines']))!=len(a['engines'])):raise ValueError('Проверьте движки дополнения.')
            if a['enabled']:
                if a['module'] in seen_addon_modules or a['module'] in engine_modules:raise ValueError('Проверьте пути модулей дополнений: пути включённых дополнений должны быть уникальны и не совпадать с читалками.')
                seen_addon_modules.add(a['module'])
            if aid=='selection' and 'annotations' in a:
                opts=a['annotations']
                if not isinstance(opts,dict) or type(opts.get('enabled')) is not bool or type(opts.get('note_max_chars')) is not int or not 1<=opts['note_max_chars']<=10000:raise ValueError('Проверьте настройки пометок.')
                if not isinstance(opts.get('export_filename'),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.json',opts['export_filename']):raise ValueError('Проверьте имя файла пометок.')
                palette=opts.get('colors')
                if not isinstance(palette,list) or not 1<=len(palette)<=8:raise ValueError('Проверьте палитру пометок.')
                colors=set()
                for color in palette:
                    if not isinstance(color,dict) or not isinstance(color.get('id'),str) or not re.fullmatch('[a-z][a-z0-9_-]{0,31}',color['id']) or color['id'] in colors:raise ValueError('Проверьте цвета пометок.')
                    colors.add(color['id'])
                    if not isinstance(color.get('label'),str) or not color['label'].strip() or not isinstance(color.get('value'),str) or not re.fullmatch('#[0-9a-fA-F]{6}',color['value']):raise ValueError('Проверьте палитру пометок.')
            addon_labels=a.get('labels')
            if aid=='chrome':
                if any(type(a.get(key)) is not bool for key in ('auto_hide_reading','keep_progress_visible')):raise ValueError('Проверьте настройки скрытия панелей чтения.')
                for key,low,high in [('hide_delay_ms',500,30000),('leave_delay_ms',0,5000),('reveal_delay_ms',0,1000),('reveal_zone_px',8,160),('hold_margin_px',0,160),('transition_ms',0,1000)]:
                    if type(a.get(key)) is not int or not low<=a[key]<=high:raise ValueError('Проверьте параметры панелей чтения.')
            if aid=='appearance':validate_appearance(a)
            if aid=='overview':
                for key,low,high in [('preview_size',64,384),('cache_size',2,128),('concurrency',1,4),('overscan',0,4),('scroll_span_px',65536,4000000)]:
                    if type(a.get(key)) is not int or not low<=a[key]<=high:raise ValueError('Проверьте параметры обзора книги.')
                views=a.get('views')
                if not isinstance(views,list) or len(views)!=2 or any(not isinstance(v,dict) or set(v)!={'id','label','icon'} or v['id'] not in ('grid','strip') or not isinstance(v['label'],str) or not v['label'].strip() or v['icon'] not in ('grid','toc') for v in views) or {v['id'] for v in views}!={'grid','strip'} or a.get('default_view') not in ('grid','strip'):raise ValueError('Проверьте виды обзора книги.')
            required={'bookmarks':{'open','add','title','empty','remove','error'},'selection':{'action','error','too_long','copy','note','notes','color','undo','export','export_help'},'chrome':{'reveal'},'overview':{'open','pages','sections','view','jump','error','retry'},'positions':{'error','upgrade'},'appearance':{'open','theme','font','size','sheet','spacing','margin','align','hyphens','reset','error','fixed_hint'}}.get(aid,set())
            if not isinstance(addon_labels,dict) or not required<=set(addon_labels):raise ValueError('Проверьте обязательные подписи дополнения.')
            if not isinstance(addon_labels,dict) or not addon_labels or any(not isinstance(k,str) or not k.strip() or not isinstance(v,str) or not v.strip() for k,v in addon_labels.items()):raise ValueError('Проверьте подписи дополнений.')
        if addons and (not isinstance(labels.get('addon_error'),str) or not labels['addon_error'].strip()):raise ValueError('Проверьте подписи в настройках чтения.')


def _reader_path(path,ext):
    import re
    if not isinstance(path,str) or not path.endswith(ext) or not re.fullmatch(r'[A-Za-z0-9_./-]+',path):raise ValueError('Проверьте пути файлов читалок: допустимы только локальные относительные пути.')
    if any(part in ('','.','..') for part in path.split('/')):raise ValueError('Проверьте пути файлов читалок: переходы по каталогам запрещены.')


def _reader(c=None):
    ui=(c if c is not None else settings.config()).get('ui')
    reader=ui.get('reader') if isinstance(ui,dict) else None
    if not isinstance(reader,dict):raise ValueError('В настройках отсутствует раздел чтения ui.reader.')
    validate_reader(reader)
    return reader


def _preferences(c):
    reader=_reader(c)
    return {'sheets':sheet_config(c),'reader':reader,'mode':reader['default_mode'],'spread':reader['default_spread'],'selection_limit':c['ui']['quick_translation']['max_chars'],'location_protocol':LOCATION_PROTOCOL}


def preferences():return _preferences(settings.config())


def save_preferences(body):
    if not isinstance(body,dict) or set(body)!={'mode','spread'}:raise ValueError('Передайте только режим и разворот чтения.')
    with settings.LOCK:
        c=settings.config()
        reader=_reader(c)
        mode,spread=body['mode'],body['spread']
        if not isinstance(mode,str) or mode not in {m['id'] for m in reader['modes']}:raise ValueError('Неизвестный режим чтения.')
        if not isinstance(spread,str) or spread not in {s['id'] for s in reader['spreads']}:raise ValueError('Неизвестный разворот.')
        reader['default_mode']=mode
        reader['default_spread']=spread
        settings.save_config(c)
    return _preferences(c)

# The state plugin owns per-book data; configuration remains the default source.
from .reader_state import get_state,save_state,get_index,save_index,get_appearance,save_appearance
