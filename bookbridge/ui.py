"""Single configuration-backed copy and template binding for the application shell."""
import html
import json
import re
from html.parser import HTMLParser
from .settings import ASSETS

TOKEN=re.compile(r'\{\{(copy\.[a-z0-9_]+|reader\.labels\.[a-z0-9_]+|ui\.default_(?:view(?:_label)?|input)|app\.name|formats\.input)\}\}')

SHARED={'close','save','done','loading','all_books','locale'}  # read by BookBridge.dialog/date/size and by plugin modules the scan below does not see


class Contract(HTMLParser):
    def __init__(self):super().__init__();self.fields=set();self.copy=set()
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='input' and a.get('type')=='number':self.fields.add(a.get('id'))
        self.copy.update(v for k,v in attrs if k=='data-copy' or k.startswith('data-copy-'))


def render(source,c):
    def replace(match):
        key=match.group(1)
        if key.startswith('reader.labels.'):return html.escape(c['ui']['reader']['labels'][key[14:]],quote=True)
        if key=='ui.default_view_label':return html.escape(next(r['label'] for r in c['ui']['navigation'] if r['id']==c['ui']['default_view']),quote=True)
        if key.startswith('ui.'):return html.escape(c['ui'][key[3:]],quote=True)
        value=c['app']['name'] if key=='app.name' else ', '.join(f.upper() for f in c['formats']['input']) if key=='formats.input' else c['ui']['copy'][key[5:]]
        return html.escape(value,quote=True)
    return TOKEN.sub(replace,source)


def data_script(c):
    data=json.dumps(c['ui']['copy'],ensure_ascii=False)
    for char,escaped in [('<','\\u003c'),('>','\\u003e'),('&','\\u0026'),('\u2028','\\u2028'),('\u2029','\\u2029')]:data=data.replace(char,escaped)
    return 'window.BookBridgeUI='+data+';'


def validate(c):
    for field,catalog in [('default_view','navigation'),('default_input','input_modes')]:
        if c['ui'].get(field) not in [r['id'] for r in c['ui'][catalog]]:raise ValueError('Проверьте начальный экран и режим ввода.')
    points=c['ui'].get('breakpoints',{})
    if not isinstance(points,dict) or set(points)!={'compact','large'} or any(type(n) not in (int,float) for n in points.values()) or not 20<=points['compact']<points['large']<=120:raise ValueError('Проверьте точки адаптации интерфейса.')
    copy=c['ui'].get('copy')
    if not isinstance(copy,dict) or not copy or any(not isinstance(k,str) or not re.fullmatch('[a-z][a-z0-9_]*',k) or not isinstance(v,str) or not v.strip() for k,v in copy.items()):raise ValueError('Проверьте единый каталог подписей интерфейса.')
    row=next(r for r in c['plugins']['builtins'] if r['id']=='workspace')
    source=(ASSETS/row['frontend']).read_text(encoding='utf-8')
    template=(ASSETS/row['template']).read_text(encoding='utf-8')
    contract=Contract();contract.feed(template)
    if contract.fields!=set(c['ui']['fields']):raise ValueError('Поля формы и схема настроек расходятся.')
    source+='\n'+(ASSETS/'reader/loader.mjs').read_text(encoding='utf-8')
    for group in ('engines','addons'):
        for item in c['ui']['reader'][group]:
            file=(ASSETS/'reader'/item['module']).resolve()
            if file.is_relative_to((ASSETS/'reader').resolve()) and file.is_file():source+='\n'+file.read_text(encoding='utf-8')
    required=set(re.findall(r'(?:copy|message)\([\'\"]([a-z0-9_]+)[\'\"]',source))
    required.update(key[5:] for key in TOKEN.findall(template) if key.startswith('copy.'))
    required.update(contract.copy);required.update(c['ui']['job_status_labels'].values());required.update({'error_setting_range','error_config_changed'}|SHARED)
    required.update(row['label_key'] for row in c['ui']['fields'].values())
    missing=required-set(copy)
    if missing:raise ValueError('Не найдены подписи интерфейса: '+', '.join(sorted(missing)))


def sheet_config(c):
    return {**c['ui']['sheets'],'breakpoint_rem':c['ui']['breakpoints']['compact']}


def stylesheet(source,c):
    points=c['ui']['breakpoints']
    for name,key in [('regular','compact'),('large','large'),('compact','compact')]:
        limit=points[key]+(0 if name=='compact' else .001)
        source=source.replace('@media (--'+name+')',f'@media ({"max" if name=="compact" else "min"}-width: {limit:g}rem)')
    return source
