"""Installable app: the manifest and the service worker, both built from config.pwa."""
import json
from pathlib import Path

WORKER=Path(__file__).resolve().parent.parent/'static'/'plugins'/'pwa-sw.js'
PLACEHOLDER='/*CONFIG*/{}'


def validate(c):
    p=c.get('pwa');error='Проверьте настройки установки приложения.'
    if not isinstance(p,dict) or set(p)!={'description','categories','cache','cache_paths','cache_prefixes','book_prefix','max_books','timeout_ms','retry_ms','settle_ms','state_path','state_private','labels'}:raise ValueError(error)
    if any(not isinstance(p[k],str) or not p[k].strip() for k in ('description','cache')) or not isinstance(p['book_prefix'],str) or not p['book_prefix'].startswith('/'):raise ValueError(error)
    for key in ('categories','cache_paths','cache_prefixes','state_private'):
        if not isinstance(p[key],list) or not p[key] or any(not isinstance(v,str) or not v for v in p[key]):raise ValueError(error)
    if any(not v.startswith('/') for k in ('cache_paths','cache_prefixes') for v in p[k]):raise ValueError(error)
    for key,low,high in [('max_books',1,500),('timeout_ms',500,30000),('retry_ms',0,600000),('settle_ms',0,60000)]:
        if type(p[key]) is not int or not low<=p[key]<=high:raise ValueError(error)
    required={'install','title','intro','offline','iphone_title','iphone_steps','android_title','android_steps','computer_title','computer_steps','plain_http'}
    if not isinstance(p['labels'],dict) or not required<=set(p['labels']):raise ValueError(error)
    for key in required:
        value=p['labels'][key];rows=value if isinstance(value,list) else [value]
        if not rows or any(not isinstance(v,str) or not v.strip() for v in rows):raise ValueError(error)


def manifest(c):
    p=c['pwa'];colors=c['ui']['theme']['colors'];name=c['app']['name'];icon=lambda n,purpose:{'src':f'/icon-{n}.png','sizes':f'{n}x{n}','type':'image/png','purpose':purpose}
    return {'id':'/','name':name,'short_name':name,'description':p['description'],'lang':'ru','start_url':'/','scope':'/','display':'standalone','orientation':'any','categories':p['categories'],
            'background_color':colors['surface'],'theme_color':colors['primary'],'icons':[icon(192,'any'),icon(512,'any'),icon(512,'maskable')]}


def worker(c):
    p=c['pwa'];keys=('cache','cache_paths','cache_prefixes','book_prefix','max_books','timeout_ms','retry_ms','settle_ms','state_path','state_private')
    return WORKER.read_text(encoding='utf-8').replace(PLACEHOLDER,json.dumps({k:p[k] for k in keys},ensure_ascii=False))


def get(self,path,q,services):
    c=services.config()
    if path=='/manifest.webmanifest':return self.result(json.dumps(manifest(c),ensure_ascii=False),content_type='application/manifest+json',cache=True)
    if path=='/sw.js':return self.result(worker(c),content_type='text/javascript; charset=utf-8',cache=True)
    raise FileNotFoundError(path)


def post(self,path,q,services):raise FileNotFoundError(path)
