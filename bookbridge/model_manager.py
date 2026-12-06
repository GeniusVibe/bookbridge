"""Pinned data downloads and a single, owned, loopback llama.cpp process."""
from pathlib import Path
import atexit,hashlib,json,os,platform,re,shutil,subprocess,threading,time,urllib.request,functools
from .settings import ROOT,DATA,config,atomic_json,put_secret,secrets,request,file_sha256,replace_file

DIRECTORY=DATA/'gguf';DIRECTORY.mkdir(exist_ok=True)
LOCK=threading.RLock();DOWNLOADS={};PROCESS=None;LOADED=None;STARTING=False
TRANSITION=threading.Lock()
RUNTIME=ROOT/'vendor'/'llama'

ARCHITECTURES={'amd64':'x86_64','x64':'x86_64','aarch64':'arm64'}

def memory_bytes():
    if os.name=='nt':
        import ctypes
        class Status(ctypes.Structure):
            _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(name,ctypes.c_ulonglong) for name in ('total','free','page_total','page_free','virtual_total','virtual_free','extended')]
        state=Status(length=ctypes.sizeof(Status))
        return state.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)) else 0
    try:return os.sysconf('SC_PAGE_SIZE')*os.sysconf('SC_PHYS_PAGES')
    except (AttributeError,OSError,ValueError):return 0

@functools.lru_cache(maxsize=1)
def hardware():
    machine=platform.machine().casefold()
    return {'architecture':ARCHITECTURES.get(machine,machine),'ram_gb':round(memory_bytes()/2**30,1),
            'cpu':platform.processor(),'os':f'{platform.system()} {platform.release()}'.strip()}

def entry(identity,c=None):
    if not re.fullmatch(r'[a-zA-Z0-9_.-]+',identity):raise ValueError('Неверное имя модели.')
    for row in (c or config()).get('model_catalog',[]):
        if row['id']==identity:return row
    raise ValueError('Модель отсутствует в каталоге конфигурации.')

def model_path(identity):
    entry(identity)
    return DIRECTORY/(identity+'.gguf')

def build(c=None):
    """The one answer to "which llama.cpp build fits this computer": config runtime.builds keyed by OS-architecture."""
    return (c or config())['runtime'].get('builds',{}).get(f"{platform.system()}-{hardware()['architecture']}")

def binary():
    row=build()
    paths=[*(RUNTIME/row['dir']).rglob('llama-server'),*(RUNTIME/row['dir']).rglob('llama-server.exe')] if row else []
    return paths[0] if paths else None

def install_runtime():
    """Pinned official build: HTTPS, SHA256 before unpacking, then the folder appears in one rename."""
    row=build()
    if not row:raise ValueError('Для этого устройства нет сборки движка. Подключите модель через API или Ollama.')
    if binary():return {'ok':True}
    with LOCK:
        target=RUNTIME/row['dir'];part=target.with_name(target.name+'.part');archive=RUNTIME/('download-'+row['url'].rsplit('/',1)[-1])
        RUNTIME.mkdir(parents=True,exist_ok=True);shutil.rmtree(part,ignore_errors=True)
        try:
            with urllib.request.urlopen(urllib.request.Request(row['url'],headers={'User-Agent':'BookBridge/1.0'}),timeout=120) as r,open(archive,'wb') as f:shutil.copyfileobj(r,f)
            if file_sha256(archive)!=row['sha256']:raise ValueError('SHA256 движка не совпала. Файл удалён; повторите установку.')
            shutil.unpack_archive(archive,part,**({} if archive.suffix=='.zip' else {'filter':'data'}))  # zipfile already strips unsafe paths
            if target.exists():shutil.rmtree(target)
            part.rename(target)
        except OSError:raise ValueError('Не удалось скачать или распаковать движок. Проверьте интернет и место на диске.') from None
        finally:archive.unlink(missing_ok=True);shutil.rmtree(part,ignore_errors=True)
    if not binary():raise ValueError('В архиве движка нет llama-server.')
    return {'ok':True}

def snapshot():
    with LOCK:
        running=PROCESS is not None and PROCESS.poll() is None
        rows=[]
        for row in config().get('model_catalog',[]):
            path=model_path(row['id']);marker=path.with_suffix('.verified.json')
            verified=False
            if path.exists() and marker.exists():
                try:
                    proof=json.loads(marker.read_text(encoding='utf-8'));stat=path.stat()
                    verified=proof.get('sha256')==row['sha256'] and proof.get('size')==stat.st_size and proof.get('mtime_ns')==stat.st_mtime_ns
                except (ValueError,OSError):pass
            rows.append({**{k:row.get(k) for k in ('id','name','size','recommended_ram_gb','license','publisher','source_url','external_only')},
                'installed':verified,'partial_bytes':path.with_suffix('.gguf.part').stat().st_size if path.with_suffix('.gguf.part').exists() else 0,
                'download':{k:v for k,v in DOWNLOADS.get(row['id'],{}).items() if k!='cancel'},'loaded':running and LOADED==row['id']})
        return {'models':rows,'loaded':LOADED if running else None,'running':running,'starting':STARTING,'runtime_installed':bool(binary()),'runtime_available':bool(build()),'hardware':hardware()}

def verify_file(identity):
    row=entry(identity);path=model_path(identity)
    with open(path,'rb') as f:
        if f.read(4)!=b'GGUF':raise ValueError('Файл не является моделью GGUF.')
        f.seek(0)
        checksum=hashlib.file_digest(f,'sha256').hexdigest()
    if checksum!=row['sha256']:raise ValueError('Контрольная сумма модели не совпала. Файл нельзя запускать; удалите и скачайте заново.')
    stat=path.stat();atomic_json(path.with_suffix('.verified.json'),{'sha256':checksum,'size':stat.st_size,'mtime_ns':stat.st_mtime_ns})

def download(identity):
    row=entry(identity)
    if row.get('external_only') or not row.get('url'):raise ValueError('Эта модель доступна через внешний API. Укажите его в подключениях.')
    if not row['url'].startswith('https://') or not re.fullmatch('[a-f0-9]{64}',row['sha256']):raise ValueError('Для загрузки нужны HTTPS-адрес и SHA256 в конфигурации.')
    with LOCK:
        if any(v.get('state')=='downloading' for v in DOWNLOADS.values()):raise ValueError('Дождитесь текущей загрузки или остановите её.')
        cancel=threading.Event();DOWNLOADS[identity]={'state':'downloading','bytes':0,'total':row['size'],'message':'Скачиваю модель…','cancel':cancel}
    def run():
        part=model_path(identity).with_suffix('.gguf.part');state=DOWNLOADS[identity]
        try:
            existing=part.stat().st_size if part.exists() else 0
            headers={'User-Agent':'BookBridge/1.0'}
            if existing:headers['Range']=f'bytes={existing}-'
            if existing!=row['size']:
                with urllib.request.urlopen(urllib.request.Request(row['url']+'?download=true',headers=headers),timeout=120) as r:
                    if r.status!=206:existing=0
                    elif not r.headers.get('Content-Range','').startswith(f'bytes {existing}-'):raise ValueError('Сервер вернул неверный диапазон файла.')
                    with open(part,'ab' if existing else 'wb') as f:
                        state['bytes']=existing
                        while not cancel.is_set():
                            chunk=r.read(1024*1024)
                            if not chunk:break
                            f.write(chunk);state['bytes']+=len(chunk)
                            if state['bytes']>row['size']:raise ValueError('Размер файла превысил указанный в каталоге.')
            if cancel.is_set():state.update(state='paused',message='Загрузка приостановлена; её можно продолжить.');return
            if part.stat().st_size!=row['size']:raise ValueError('Загрузка неполная. Продолжите её.')
            state['message']='Проверяю контрольную сумму…'
            # Verify before publishing the final filename.
            if file_sha256(part)!=row['sha256']:raise ValueError('SHA256 не совпала. Удалите неполный файл и повторите загрузку.')
            replace_file(part,model_path(identity));verify_file(identity)
            state.update(state='done',message='Скачана и проверена. Теперь можно запустить.')
        except Exception as e:
            state.update(state='error',message=str(e) if isinstance(e,ValueError) else 'Загрузка прервалась. Её можно продолжить.')
    threading.Thread(target=run,daemon=True).start()
    return {'ok':True}

def cancel_download(identity):
    with LOCK:
        value=DOWNLOADS.get(identity)
        if value and value.get('cancel'):value['cancel'].set()
    return {'ok':True}

def _stop():
    global PROCESS,LOADED
    from . import jobs
    if jobs.ACTIVE:raise ValueError('Сначала приостановите перевод или дождитесь завершения.')
    with LOCK:
        if STARTING:raise ValueError('Дождитесь запуска модели.')
        if PROCESS is not None and PROCESS.poll() is None:
            PROCESS.terminate()
            try:PROCESS.wait(timeout=10)
            except subprocess.TimeoutExpired:PROCESS.kill();PROCESS.wait(timeout=5)
        PROCESS=None;LOADED=None
    return {'ok':True}

def _start(identity):
    global PROCESS,LOADED,STARTING
    row=entry(identity);c=config();opts=c['runtime'];hw=hardware();exe=binary()
    if not exe:raise ValueError('Движок llama.cpp не установлен. Нажмите «Установить движок».')
    # Leave room for the OS and KV cache rather than forcing the computer into swap.
    if row['recommended_ram_gb']>hw['ram_gb']:raise ValueError(f"Для {row['name']} рекомендуется от {row['recommended_ram_gb']} ГБ памяти. Выберите модель с меньшими требованиями или подключите внешний API.")
    if not any(v['id']==identity and v['installed'] for v in snapshot()['models']):raise ValueError('Сначала скачайте модель и дождитесь проверки файла.')
    _stop()
    with LOCK:
        STARTING=True
        import secrets as secure
        key=secure.token_urlsafe(32);put_secret('key:'+next(p['id'] for p in c['providers'] if p.get('managed')),key)
        env={**os.environ,'LLAMA_API_KEY':key}
        try:
            PROCESS=subprocess.Popen([str(exe),'-m',str(model_path(identity)),'--alias',identity,'--host','127.0.0.1','--port',str(opts['port']),'-c',str(opts['context']),'-t',str(opts['threads']),'-ngl','0','--parallel','1','--no-webui','--log-disable'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
            LOADED=identity
        except Exception:
            STARTING=False;raise ValueError('Не удалось запустить движок для этого устройства.') from None
    try:
        deadline=time.monotonic()+opts['startup_timeout']
        while time.monotonic()<deadline:
            if PROCESS.poll() is not None:raise ValueError('Движок завершил работу при загрузке модели. Проверьте совместимость сборки и доступную память.')
            try:
                r=request(f"http://127.0.0.1:{opts['port']}/v1/models",headers={'Authorization':'Bearer '+key},timeout=2)
                if r and any(x.get('id')==identity for x in r.get('data',[])):return {'ok':True,'loaded':identity}
            except Exception:pass
            time.sleep(.5)
        raise ValueError('Модель не успела запуститься. Проверьте память и повторите запуск.')
    except Exception:
        if PROCESS and PROCESS.poll() is None:PROCESS.terminate();PROCESS.wait(timeout=10)
        PROCESS=None;LOADED=None;raise
    finally:STARTING=False

def _delete(identity):
    from . import jobs
    if jobs.ACTIVE:raise ValueError('Сначала приостановите перевод.')
    with LOCK:
        if LOADED==identity:raise ValueError('Сначала остановите эту модель.')
        if DOWNLOADS.get(identity,{}).get('state')=='downloading':raise ValueError('Сначала остановите загрузку.')
        path=model_path(identity)
        for file in (path,path.with_suffix('.gguf.part'),path.with_suffix('.verified.json')):file.unlink(missing_ok=True)
        DOWNLOADS.pop(identity,None)
    return {'ok':True}

def transition(action,*args):
    if not TRANSITION.acquire(blocking=False):raise ValueError('Дождитесь завершения переключения модели.')
    try:return action(*args)
    finally:TRANSITION.release()

def start(identity):return transition(_start,identity)
def stop():return transition(_stop)
def delete(identity):return transition(_delete,identity)

def cleanup():
    for value in DOWNLOADS.values():value.get('cancel',threading.Event()).set()
    if PROCESS and PROCESS.poll() is None:
        PROCESS.terminate()
        try:PROCESS.wait(timeout=5)
        except subprocess.TimeoutExpired:PROCESS.kill()
atexit.register(cleanup)
