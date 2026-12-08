from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit,parse_qs,unquote
from pathlib import Path
from http.cookies import SimpleCookie
import sys,json,uuid,threading,secrets as random,mimetypes,shutil,logging,webbrowser,time,os,hashlib,ipaddress
from .settings import Listener,keep_spares,ROOT,DATA,config,save_config,secrets,put_secret,atomic_json,field_rules,config_revision,save_versioned,ConfigConflict,lock_file,cover_ink,format_names
from . import design,plugins,extensions,ui
import pymupdf as fitz
from .documents import tool
import html
TOKEN=random.token_urlsafe(32)
PUBLIC_ASSETS={'/app.js','/style.css','/components.css','/library.mjs','/library-picker.mjs','/sheets.mjs','/sheets-loader.mjs'}
PUBLIC_ROUTES={'/','/theme.css','/icon.svg','/manifest.webmanifest','/sw.js','/icon-180.png','/icon-192.png','/icon-512.png','/auth/callback','/ui-data.js','/workspace.js'}
UPLOAD_LOCK=threading.Lock()
MIME={'.pdf':'application/pdf','.epub':'application/epub+zip','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.fb2':'application/xml','.txt':'text/plain; charset=utf-8','.djvu':'image/vnd.djvu','.djv':'image/vnd.djvu'}

def _callback_page(message,stage='',http=0):
    safe_msg=html.escape(str(message))
    safe_stage=html.escape(str(stage)) if stage else ''
    http_int=int(http) if isinstance(http,int) and http>0 else 0
    extra=f' (HTTP {http_int})' if http_int else ''
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/theme.css"><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/components.css">'
            '<title>BookBridge</title></head><body><main class="text-preview"><h2>'+safe_msg+extra+'</h2>'
            +('<p>'+safe_stage+'</p>' if safe_stage else '')
            +'<a href="/">'+html.escape(config()['oauth']['messages']['back'])+'</a></main></body></html>')

class Handler(BaseHTTPRequestHandler):
    server_version='BookBridge'
    def setup(self):
        super().setup();self.connection.settimeout(config()['app']['request_idle_timeout'])
    def log_message(self,*args):pass  # OAuth callback URLs must never enter logs.
    def end_headers(self):
        super().end_headers();self._response_started=True
    def result(self,value,status=200,content_type='application/json; charset=utf-8',cookie=False,cache=False,download=None):
        if getattr(self,'_response_started',False):self.close_connection=True;return
        body=json.dumps(value,ensure_ascii=False).encode() if isinstance(value,(dict,list)) else value if isinstance(value,bytes) else value.encode()
        cache=cache and status==200 and not cookie and not content_type.startswith('text/html')
        tag='"'+hashlib.sha256(body).hexdigest()+'"' if cache else None
        if tag and any(v.strip().removeprefix('W/') in (tag,'*') for v in self.headers.get('If-None-Match','').split(',')):status=304
        self.send_response(status);self.send_header('Content-Type',content_type)
        if status!=304:self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','private, no-cache' if cache else 'no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
        if tag:self.send_header('ETag',tag)
        if download:self.send_header('Content-Disposition','attachment; filename="'+download+'"')
        if cookie:self.send_header('Set-Cookie',f'bb_session={TOKEN}; HttpOnly; SameSite=Strict; Path=/')
        if content_type.startswith('text/html'):
            policy="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self'; object-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
            if self.path.startswith('/reader/'):
                policy="default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline' blob:; img-src 'self' data: blob:; font-src 'self' data: blob:; worker-src 'self' blob:; connect-src 'self'; frame-src 'self' blob:; frame-ancestors 'self'; base-uri 'self'; form-action 'none'"
            self.send_header('Content-Security-Policy',policy)
        self.end_headers()
        if self.command!='HEAD' and status!=304:self.wfile.write(body)
    def do_HEAD(self):self.do_GET()
    def authorized(self):
        cookie=SimpleCookie(self.headers.get('Cookie',''));item=cookie.get('bb_session')
        return item is not None and random.compare_digest(item.value,TOKEN) and (not self.remote() or self.paired())
    def remote(self):return not ipaddress.ip_address(self.client_address[0]).is_loopback
    def devices(self):return extensions.active('devices')
    def local_only(self,path):
        if self.remote() and path.startswith(tuple(config()['app']['network']['local_only'])):raise PermissionError('Это можно только на самом компьютере.')
    def paired(self):
        item=SimpleCookie(self.headers.get('Cookie','')).get('bb_device');devices=self.devices()
        return bool(item and devices and devices.paired(item.value))
    def validate_host(self):
        host=self.headers.get('Host','');allowed={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
        devices=self.devices()
        if self.remote() and not (devices and devices.allowed_client(self.client_address[0])) or host not in allowed and not (devices and devices.allowed_host(host,self.server.server_port)):raise PermissionError('Неверный адрес приложения.')
    def body(self):
        length=int(self.headers.get('Content-Length','0'))
        if length<0:raise ValueError('Неверная длина запроса.')
        if length>8*1024*1024:raise ValueError('Настройки или память перевода слишком велики. Загружайте книги через поле документа.')
        return json.loads(self.rfile.read(length) or b'{}')
    def do_GET(self):
        self._response_started=False
        try:
            self.validate_host();url=urlsplit(self.path);path=url.path;q={k:v[0] for k,v in parse_qs(url.query).items()}
            if self.remote() and not self.paired():
                devices=self.devices()
                if path=='/':return self.result(devices.page(),content_type='text/html; charset=utf-8')
                if path not in devices.PUBLIC_PATHS:raise PermissionError('Сначала подключите устройство кодом.')
            elif path not in PUBLIC_ROUTES|PUBLIC_ASSETS and not self.authorized():raise PermissionError('Откройте главную страницу BookBridge.')
            self.local_only(path);services=extensions.Context(sys.modules[__name__])
            return services.route(path).get(self,path,q,services)
        except (KeyError,ValueError,FileNotFoundError) as e:self.result({'error':str(e) if isinstance(e,ValueError) else 'Файл или настройка не найдены.'},400)
        except PermissionError as e:self.result({'error':str(e)},403)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:
            from .settings import RemoteError
            if isinstance(e,RemoteError):logging.warning('GET failed (%s)',type(e).__name__)
            else:logging.exception('GET failed')
            self.result({'error':str(e) if isinstance(e,RemoteError) else 'Не удалось выполнить действие. Проверьте подключение.'},400)
    def drain(self):
        # Windows resets a socket closed with unread input, which hides the 403 from the client.
        try:self.rfile.read(min(max(int(self.headers.get('Content-Length','0')),0),65536))
        except (ValueError,OSError):pass
    def do_POST(self):
        self._response_started=False
        try:
            self.validate_host();origin=self.headers.get('Origin');path=urlsplit(self.path).path
            if origin and origin!='http://'+self.headers.get('Host',''):raise PermissionError('Запрос с другого сайта отклонён.')
            services=extensions.Context(sys.modules[__name__])
            if self.remote() and path==services.devices.PAIR_PATH:return services.devices.post(self,path,{},services)
            if not self.authorized():raise PermissionError('Откройте главную страницу BookBridge.')
            self.local_only(path);return services.route(path).post(self,path,{},services)
        except PermissionError as e:self.drain();self.result({'error':str(e)},403)
        except Exception as e:
            from .settings import RemoteError
            if isinstance(e,(ValueError,RemoteError)):logging.warning('POST failed (%s)',type(e).__name__)
            else:logging.exception('POST failed')
            self.result({'error':str(e) if isinstance(e,(ValueError,RemoteError)) else 'Не удалось выполнить действие. Проверьте введённые настройки.'},409 if isinstance(e,ConfigConflict) else 400)

def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--no-open',action='store_true');args=parser.parse_args()
    lock=open(DATA/'server.lock','w', encoding='utf-8')
    try:lock_file(lock,wait=False)
    except BlockingIOError:
        print('BookBridge уже запущен.',flush=True);return
    keep_spares();c=config();extensions.notify('startup');server=Listener((c['app']['host'],c['app']['port']),Handler);url=f'http://127.0.0.1:{server.server_port}';extensions.notify('server',Handler)
    print('BookBridge: '+url,flush=True)
    if not args.no_open:webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        try:extensions.notify('shutdown')
        finally:server.server_close()
if __name__=='__main__':main()
