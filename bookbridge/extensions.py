"""Registry for bundled application plugins; installed native plugins keep their own runtime."""
import importlib,inspect,json,logging
import re
from pathlib import Path
from .settings import config
from .core_contract import FILES
HOOKS={'startup':0,'job_done':1,'server':1,'shutdown':0}
_HOOK_ERRORS={}

SOURCES={'native':('plugins','catalog'),'builtin':('plugins','builtins'),'addon':('ui','reader','addons'),'engine':('ui','reader','engines')}


def _rows(c,kind):
    value=c
    for key in SOURCES[kind]:value=value[key]
    return value


def validate(c):
    rows=c['plugins'].get('builtins',[])
    if not isinstance(rows,list):raise ValueError('Проверьте каталог встроенных расширений.')
    ids=set();owned=set()
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str) or not re.fullmatch('[a-z][a-z0-9_]*',row['id']) or row['id'] in ids:raise ValueError('Проверьте идентификатор расширения.')
        ids.add(row['id'])
        if type(row.get('enabled')) is not bool or type(row.get('required')) is not bool or row['required'] and not row['enabled']:raise ValueError('Обязательное расширение нельзя отключить.')
        if not isinstance(row.get('label'),str) or not row['label'].strip():raise ValueError('Укажите название расширения.')
        name=row.get('module','')
        if not isinstance(name,str) or not re.fullmatch('[a-z][a-z0-9_]*',name):raise ValueError('Некорректный модуль расширения.')
        file=Path(__file__).parent/(name+'.py')
        if file.is_symlink() or not file.is_file() or 'bookbridge/'+name+'.py' in FILES:raise ValueError('Встроенный модуль не найден или относится к ядру.')
        for key,suffix in [('frontend','.js'),('template','.html'),('boot','.mjs')]:
            if key in row:
                if not isinstance(row[key],str) or not row[key].startswith('plugins/') or not row[key].endswith(suffix):raise ValueError('Проверьте точку входа интерфейса расширения.')
                asset(row[key])
        if 'routes' in row and (row['routes']!='/api/'+row['id']+'/' or any(not callable(getattr(importlib.import_module('.'+name,__package__),method,None)) for method in ('get','post'))):raise ValueError('Проверьте маршруты расширения.')
        if row['id']=='workspace' and (not row['required'] or not {'frontend','template'}<=set(row)):raise ValueError('Рабочая область должна быть обязательным расширением.')
        if row['id']=='workspace' and any(not callable(getattr(importlib.import_module('.'+name,__package__),method,None)) for method in ('get','post')):raise ValueError('Модуль рабочей области не поддерживает API ядра.')
        files=row.get('files',[])
        if not isinstance(files,list) or any(not isinstance(f,str) or Path(f).is_absolute() or any(p in ('','.','..') for p in f.split('/')) or '\\' in f or f in FILES or f in owned for f in files):raise ValueError('Проверьте границы ядра и расширений.')
        root=Path(__file__).resolve().parent.parent
        if any(not (root/f).resolve().is_relative_to(root) or (root/f).resolve()!=root/f for f in files):raise ValueError('Ресурсы расширения должны находиться в его пакете.')
        owned.update(files)
        hooks=row.get('hooks',{})
        if not isinstance(hooks,dict) or not set(hooks)<=set(HOOKS) or any(not isinstance(method,str) or not re.fullmatch('[a-z][a-z0-9_]*',method) for method in hooks.values()):raise ValueError('Проверьте события расширения.')
        if row['enabled'] and 'validator' in row:
            if not isinstance(row['validator'],str) or not re.fullmatch('[a-z][a-z0-9_]*',row['validator']):raise ValueError('Проверьте проверку настроек расширения.')
            getattr(importlib.import_module('.'+name,__package__),row['validator'])(c)
        if row['enabled']:
            for event,method in hooks.items():
                try:inspect.signature(getattr(_module(row['id'],c),method)).bind(*([None]*HOOKS[event]))
                except (AttributeError,TypeError,ValueError):raise ValueError('Обработчик расширения не соответствует событию.') from None
    if 'workspace' not in ids:raise ValueError('Не найдена рабочая область приложения.')
    enabled={r['id'] for r in rows if r['enabled']};required={r['id'] for r in rows if r['required']}
    for row in rows:
        deps=row.get('requires',[])
        if not isinstance(deps,list) or any(not isinstance(d,str) or d not in ids or d==row['id'] for d in deps) or row['enabled'] and not set(deps)<=enabled:raise ValueError('Не включены необходимые зависимости расширения.')
        if row['required'] and not set(deps)<=required:raise ValueError('Обязательное расширение не может зависеть от необязательного.')
    groups=c['plugins'].get('groups',[])
    if not isinstance(groups,list) or len(groups)!=len(SOURCES) or any(not isinstance(g,dict) for g in groups) or {g.get('id') for g in groups}!=set(SOURCES) or any(not isinstance(g.get('label'),str) or not g['label'].strip() or type(g.get('collapsed',False)) is not bool for g in groups):raise ValueError('Проверьте группы расширений.')


def asset(name,section=''):
    from .settings import ASSETS
    if section not in ('','reader'):raise ValueError('Неизвестный раздел ресурсов.')
    root=(ASSETS/section).resolve()
    if not isinstance(name,str) or not name or '\\' in name:raise ValueError('Некорректный ресурс расширения.')
    file=(root/name).resolve()
    if not file.is_relative_to(root) or not file.is_file():raise ValueError('Ресурс расширения не найден.')
    return file


def plugin_asset(path,c=None):
    # Only files a plugin declares and only while it is enabled.
    rows=(c or config())['plugins']['builtins']
    if not any(r['enabled'] and 'static'+path in r.get('files',[]) for r in rows):raise ValueError('Ресурс расширения не найден.')
    return asset(path[1:])


def descriptor(identity,c=None):
    c=c or config()
    row=next((r for r in c['plugins'].get('builtins',[]) if r['id']==identity),None)
    if not row or not row['enabled']:raise ValueError('Необходимое расширение недоступно.')
    return row


def is_enabled(identity,c=None):
    return any(r['id']==identity and r['enabled'] for r in (c or config())['plugins']['builtins'])


def active(identity):
    c=config();return _module(identity,c) if is_enabled(identity,c) else None


_passed=''  # the last config that passed: the full check costs far more than the request it guards


def checked(c):
    global _passed
    text=json.dumps(c,ensure_ascii=False)
    if text!=_passed:validate(c);_passed=text


def _module(identity,c):
    row=descriptor(identity,c)
    # Only bundled modules inside this package; this does not install third-party code.
    return importlib.import_module('.'+row['module'],__package__)


def load(identity):
    c=config();checked(c)
    return _module(identity,c)


def notify(event,*args,plugin=None):
    if event not in HOOKS or len(args)!=HOOKS[event]:raise ValueError('Неизвестное событие расширений.')
    c=config();checked(c);errors=[]
    for row in c['plugins']['builtins']:
        method=row.get('hooks',{}).get(event)
        if not row['enabled'] or not method or plugin is not None and row['id']!=plugin:continue
        try:getattr(_module(row['id'],c),method)(*args);_HOOK_ERRORS.pop(row['id'],None)
        except Exception as error:
            if row['required']:raise  # a core plugin that cannot start must stop the start, not hide behind a log line
            logging.warning('Builtin hook failed (id=%s,event=%s,type=%s)',row['id'],event,type(error).__name__);_HOOK_ERRORS[row['id']]={'event':event,'type':type(error).__name__};errors.append(row['id'])
    return errors


class Context:
    def __init__(self,kernel):
        self.kernel=kernel;self._config=config();checked(self._config)
    def __getattr__(self,name):
        if any(r['id']==name for r in self._config['plugins']['builtins']):return _module(name,self._config)
        return getattr(self.kernel,name)
    def route(self,path):
        row=next((r for r in self._config['plugins']['builtins'] if r['enabled'] and r.get('routes') and path.startswith(r['routes'])),None)
        return _module(row['id'],self._config) if row else self.workspace


def catalog(c=None):
    from . import plugins
    c=c or config();native={r['id']:r for r in plugins.catalog(c)};rows=[]
    for kind in SOURCES:
        for source in _rows(c,kind):
            status=native.get(source['id'],{})
            row={**source,**status,'installed':status.get('installed',False),'trusted_native':status.get('trusted_native',False)} if kind=='native' else source
            installed=row.get('installed',kind!='native') is True;trusted=row.get('trusted_native',kind!='native') is True;required=row.get('required',False)
            rows.append({**row,'kind':kind,'installed':installed,'required':required,'blocked':required or not installed or not trusted,'config_namespace':'.'.join(SOURCES[kind]),'runtime_error':_HOOK_ERRORS.get(row['id']) if kind=='builtin' else None})
    return {'groups':c['plugins']['groups'],'extensions':rows}


def toggle(body):
    from .settings import LOCK,save_config
    if type(body) is not dict or set(body)!={'kind','id','enabled'} or not isinstance(body['kind'],str) or body['kind'] not in SOURCES or not isinstance(body['id'],str) or type(body['enabled']) is not bool:raise ValueError('Укажите тип, идентификатор и состояние расширения.')
    with LOCK:
        c=config();row=next((r for r in _rows(c,body['kind']) if r['id']==body['id']),None)
        if row is None:raise ValueError('Расширение не найдено.')
        status=next(r for r in catalog(c)['extensions'] if r['kind']==body['kind'] and r['id']==body['id'])
        if status['required'] and not body['enabled'] or body['enabled'] and status['blocked'] and not status['required']:raise ValueError('Это состояние расширения недоступно.')
        row['enabled']=body['enabled'];save_config(c)
    if body['kind']=='builtin' and body['enabled'] and row.get('hooks',{}).get('startup'):notify('startup',plugin=row['id'])
    return {'ok':True}
