"""Phones on the local network: explicit opt-in, one-time pairing code, private addresses only."""
import contextlib,hashlib,html,ipaddress,logging,re,secrets as random,socket,threading,time
from urllib.parse import parse_qs
from .settings import LOCK as CONFIG_LOCK,Listener,config,save_config,secrets,put_secret

SHARED_SPACE=ipaddress.ip_network('100.64.0.0/10')
PAIR_PATH='/api/devices/pair'
PUBLIC_PATHS={'/theme.css','/components.css','/icon.svg','/manifest.webmanifest','/icon-180.png','/icon-192.png','/icon-512.png'}
LOCK=threading.Lock()
_code={};_servers={};_handler=None


def validate(c):
    n=c['app'].get('network');labels=c['ui'].get('devices')
    if not isinstance(n,dict) or set(n)!={'enabled','code_digits','code_ttl_seconds','max_attempts','device_days','max_devices','local_only'} or type(n['enabled']) is not bool or not isinstance(n['local_only'],list) or any(not isinstance(v,str) or not v.startswith('/api/') for v in n['local_only']):raise ValueError('Проверьте доступ с телефона.')
    for key,low,high in [('code_digits',6,10),('code_ttl_seconds',60,3600),('max_attempts',1,20),('device_days',1,3650),('max_devices',1,50)]:
        if type(n[key]) is not int or not low<=n[key]<=high:raise ValueError('Проверьте доступ с телефона.')
    required={'open','title','intro','warning','enable','disable','address','code','new_code','code_help','devices','empty','revoke','pair_title','pair_help','pair_label','pair_action','pair_error','pair_blocked'}
    if not isinstance(labels,dict) or not required<=set(labels) or any(not isinstance(labels[k],str) or not labels[k].strip() for k in required):raise ValueError('Проверьте подписи доступа с телефона.')


def enabled(c=None):return (c or config())['app']['network']['enabled'] is True


def _private(address):
    try:ip=ipaddress.ip_address(address)
    except ValueError:return False
    return ip.is_private or ip.version==4 and ip in SHARED_SPACE


def allowed_client(address):return enabled() and _private(address)


def allowed_host(host,port):
    # Names other than this computer's are refused, so a hostile page cannot rebind its domain to this server.
    name,_,value=host.rpartition(':')
    if not enabled() or value!=str(port):return False
    return _private(name.strip('[]')) or name.casefold()==socket.gethostname().casefold()+'.local'


def _hash(value):return hashlib.sha256(value.encode()).hexdigest()


def _rows():
    now=time.time();return [row for row in secrets().get('devices',[]) if row['expires']>now]


def paired(token):
    if not token or not enabled():return False
    digest=_hash(token)
    return any(random.compare_digest(row['hash'],digest) for row in _rows())


def new_code():
    n=config()['app']['network'];code=''.join(random.choice('0123456789') for _ in range(n['code_digits']))
    with LOCK:_code.update(hash=_hash(code),expires=time.time()+n['code_ttl_seconds'],attempts=0)
    return {'code':code,'expires':_code['expires']}


def pair(code,label):
    n=config()['app']['network']
    with LOCK:
        if not _code or time.time()>=_code['expires']:_code.clear();return None
        _code['attempts']+=1
        if not random.compare_digest(_code['hash'],_hash(str(code))):
            if _code['attempts']>=n['max_attempts']:_code.clear()
            return None
        _code.clear()
    token=random.token_urlsafe(32);now=time.time()
    row={'id':random.token_hex(8),'label':re.sub(r'[\x00-\x1f\x7f]','',str(label))[:80],'hash':_hash(token),'created':now,'expires':now+n['device_days']*86400}
    put_secret('devices',(_rows()+[row])[-n['max_devices']:])
    return token


def addresses():
    found=set()
    with contextlib.suppress(OSError):found|={row[4][0] for row in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET)}
    # Connecting a UDP socket only picks the outgoing interface: nothing is sent.
    with contextlib.suppress(OSError),socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
        probe.connect(('10.255.255.255',1));found.add(probe.getsockname()[0])
    return sorted(a for a in found if _private(a) and not ipaddress.ip_address(a).is_loopback)


def listen(handler):
    global _handler
    _handler=handler;sync()


def sync():
    # Loopback stays bound by the kernel; only these extra sockets follow the switch, so no restart is needed.
    if _handler is None:return
    c=config();wanted=set(addresses()) if enabled(c) else set()
    for address in set(_servers)-wanted:
        server=_servers.pop(address);server.shutdown();server.server_close()
    for address in wanted-set(_servers):
        try:server=Listener((address,c['app']['port']),_handler)
        except OSError as error:logging.warning('Network listener failed (%s)',type(error).__name__);continue
        _servers[address]=server;threading.Thread(target=server.serve_forever,daemon=True).start()


def set_enabled(value):
    if type(value) is not bool:raise ValueError('Укажите, включён ли доступ.')
    with CONFIG_LOCK:
        c=config();c['app']['network']['enabled']=value;save_config(c)
    if not value:
        with LOCK:_code.clear()
    sync();return status()


def status():
    c=config();port=c['app']['port']
    return {'enabled':enabled(c),'urls':[f'http://{a}:{port}' for a in addresses()] if enabled(c) else [],'devices':[{k:row[k] for k in ('id','label','created')} for row in _rows()],'code_expires':_code.get('expires')}


def revoke(identity):
    rows=_rows();left=[row for row in rows if row['id']!=identity]
    if len(left)==len(rows):raise ValueError('Устройство не найдено.')
    put_secret('devices',left);return status()


def page(message=''):
    c=config();L=c['ui']['devices'];e=html.escape;digits=c['app']['network']['code_digits']
    note=f'<p class="notice error" role="alert">{e(message)}</p>' if message else ''
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
            '<link rel="icon" href="/icon.svg"><link rel="apple-touch-icon" href="/icon-180.png"><link rel="manifest" href="/manifest.webmanifest"><meta name="apple-mobile-web-app-capable" content="yes"><link rel="stylesheet" href="/theme.css"><link rel="stylesheet" href="/components.css">'
            f'<title>{e(c["app"]["name"])}</title></head><body><main class="text-preview"><h1>{e(L["pair_title"])}</h1><p>{e(L["pair_help"])}</p>{note}'
            f'<form method="post" action="{PAIR_PATH}"><label class="field"><span>{e(L["pair_label"])}</span>'
            f'<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="{digits}" required autofocus></label>'
            f'<button class="primary">{e(L["pair_action"])}</button></form><p class="hint">{e(L["warning"])}</p></main></body></html>')


def _pair_request(self):
    length=min(int(self.headers.get('Content-Length','0')),512)
    form=parse_qs(self.rfile.read(max(length,0)).decode('utf-8','replace'))
    token=pair(form.get('code',[''])[0].strip(),self.headers.get('User-Agent','')) if not self.authorized() else None
    if not token:return self.result(page(config()['ui']['devices']['pair_error']),status=403,content_type='text/html; charset=utf-8')
    days=config()['app']['network']['device_days']
    self.send_response(303);self.send_header('Location','/');self.send_header('Content-Length','0');self.send_header('Cache-Control','no-store')
    self.send_header('Set-Cookie',f'bb_device={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={days*86400}');self.end_headers()


def get(self,path,q,services):
    if path=='/api/devices/status':return self.result({**status(),'local':not self.remote()})
    self.result({'error':'Не найдено.'},404)


def post(self,path,q,services):
    if path==PAIR_PATH:return _pair_request(self)
    if self.remote():raise PermissionError('Управлять доступом можно только на этом компьютере.')
    body=self.body()
    if path=='/api/devices/enabled':return self.result(set_enabled(body['enabled']))
    if path=='/api/devices/code':
        if not enabled():raise ValueError('Сначала включите доступ с телефона.')
        return self.result(new_code())
    if path=='/api/devices/revoke':return self.result(revoke(body['id']))
    self.result({'error':'Не найдено.'},404)
