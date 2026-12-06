import base64,hashlib,logging,math,secrets as random,time,uuid,threading
from urllib.parse import urlencode
from .settings import config,secrets,put_secret,request,RemoteError,REAUTH_CODES
LOCK=threading.RLock();PENDING={};STATUS={}
LOG=logging.getLogger(__name__)

class AuthError(ValueError):pass

# phase is one of waiting/working/connected/error/missing_grant; never the OAuth state.
def _set(phase,stage,message,http=0):
    with LOCK:
        STATUS.clear();STATUS.update({'state':phase,'stage':stage,'message':message,'time':int(time.time()),'http':int(http or 0)})

def status():
    with LOCK:return dict(STATUS)

def _log(stage,error=None,http=0):
    LOG.warning('chatgpt auth stage=%s exception=%s http=%s',stage,type(error).__name__ if error else '-',int(http or 0))

# state is accepted for readable call sites and deliberately ignored: it must never enter STATUS.
def _fail(state,stage,message,error=None,phase='error'):
    http=error.status if isinstance(error,RemoteError) else 0
    _set(phase,stage,message,http);_log(stage,error,http)
    return AuthError(message)

def _text(value):return isinstance(value,str) and bool(value.strip())

def _seconds(value):return type(value) in (int,float) and math.isfinite(value) and value>0

def accounts():
    values=secrets().get('chatgpt_accounts',{});required=config()['oauth']['required_scope']
    return [{'id':key,'email':v.get('email','ChatGPT'),'enabled':required in v.get('scopes',[]) and not v.get('reauth_required'),'needs_login':bool(v.get('reauth_required'))} for key,v in values.items()]

def begin(port,profile=None,fresh=False):
    oauth=config()['oauth']
    if fresh:put_secret('chatgpt_retry_registration',None)
    saved=secrets();host=saved.get('host_id')
    if not host:
        host='urn:uuid:'+str(uuid.uuid4());put_secret('host_id',host);saved=secrets()
    all_accounts=saved.get('chatgpt_accounts',{})
    account=all_accounts.get(profile,{}) if profile else {}
    if profile and not account:raise AuthError('Сохранённый аккаунт не найден. Добавьте его новым входом.')
    retry=saved.get('chatgpt_retry_registration');client=account.get('client_id')
    if not account and not all_accounts and isinstance(retry,dict):client=retry.get('client_id')
    if not isinstance(client,str) or not client.strip():client=oauth['registration_client']
    state=random.token_urlsafe(32);nonce=random.token_urlsafe(32);verifier=random.token_urlsafe(64)
    redirect=f'http://127.0.0.1:{port}/auth/callback'
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    with LOCK:
        for key in list(PENDING):
            if time.time()-PENDING[key]['time']>900:PENDING.pop(key,None)
        PENDING[state]={'nonce':nonce,'verifier':verifier,'redirect':redirect,'time':time.time(),'account':account,'profile':profile,'client':client}
    _set('waiting','waiting','Ожидание входа в ChatGPT.')
    params={'client_id':client,'ext_agent_host_id':host,'response_type':'code','redirect_uri':redirect,'scope':oauth['scopes'],'resource':oauth['resource'],'state':state,'nonce':nonce,'code_challenge_method':'S256','code_challenge':challenge}
    if client==oauth['registration_client']:params['agent_name_hint']=config()['app']['name']
    elif account:
        if account.get('email'):params['login_hint']=account['email']
        if account.get('id_token'):params['id_token_hint']=account['id_token']
        # Returning account without the plan scope asks again; ordinary sign-in never forces consent.
        if oauth['required_scope'] not in account.get('scopes',[]):params['prompt']='consent'
    return oauth['authorize_url']+'?'+urlencode(params)

def _jwks(oauth):
    disc=request(oauth['discovery_url'])
    uri=disc.get('jwks_uri') if isinstance(disc,dict) else None
    if not isinstance(uri,str) or not uri.startswith('https://'):raise AuthError('Некорректные метаданные проверки подписи ChatGPT.')
    data=request(uri)
    if not isinstance(data,dict) or not isinstance(data.get('keys'),list) or not data['keys']:raise AuthError('Некорректный набор ключей проверки подписи ChatGPT.')
    return data

def callback(params):
    import jwt
    state=params.get('state');state=state if isinstance(state,str) else ''
    with LOCK:pending=PENDING.pop(state,None)
    if not pending or time.time()-pending['time']>900:raise _fail(state,'state','Вход просрочен или проверка состояния не пройдена. Начните вход заново.')
    if params.get('error'):raise _fail(state,'cancel','Вход не завершён. Вы можете подключить аккаунт позднее.')
    code=params.get('code')
    if not _text(code):raise _fail(state,'missing_grant','ChatGPT не вернул код авторизации. Начните вход заново.',phase='missing_grant')
    old=pending['account'];oauth=config()['oauth'];client=params.get('client_id') or old.get('client_id') or pending.get('client')
    if not isinstance(client,str) or not client or client==oauth['registration_client']:raise _fail(state,'verification','ChatGPT не вернул регистрацию приложения. Начните вход заново.')
    if old and client!=old.get('client_id'):raise _fail(state,'verification','Регистрация аккаунта не совпала. Начните вход заново.')
    issued=pending.get('client')
    if isinstance(issued,str) and issued!=oauth['registration_client'] and client!=issued:raise _fail(state,'verification','Регистрация аккаунта не совпала. Начните вход заново.')
    _set('working','code_exchange','Вход выполняется…')
    with LOCK:
        if not old:put_secret('chatgpt_retry_registration',{'client_id':client})
        regs=secrets().get('chatgpt_registrations',{});regs[client]={'client_id':client};put_secret('chatgpt_registrations',regs)
    try:tok=request(oauth['token_url'],{'grant_type':'authorization_code','client_id':client,'code':code,'code_verifier':pending['verifier'],'redirect_uri':pending['redirect'],'resource':oauth['resource']},form=True)
    except Exception as e:raise _fail(state,'code_exchange','Не удалось получить токены ChatGPT. Начните вход заново.',e) from None
    if not isinstance(tok,dict):raise _fail(state,'code_exchange','ChatGPT вернул некорректный ответ. Начните вход заново.')
    if not _text(tok.get('id_token')) or not _text(tok.get('access_token')):raise _fail(state,'code_exchange','ChatGPT вернул неполный набор токенов. Начните вход заново.')
    if 'refresh_token' in tok and not _text(tok.get('refresh_token')):raise _fail(state,'code_exchange','ChatGPT вернул некорректный токен обновления. Начните вход заново.')
    expires=tok.get('expires_in',3600)
    if not _seconds(expires):raise _fail(state,'code_exchange','ChatGPT вернул некорректный срок действия токена. Начните вход заново.')
    scope=tok.get('scope','')
    if not isinstance(scope,str):raise _fail(state,'code_exchange','ChatGPT вернул некорректный набор разрешений. Начните вход заново.')
    try:jwks=_jwks(oauth)
    except Exception as e:raise _fail(state,'discovery','Не удалось получить ключи проверки ChatGPT. Проверьте связь и повторите вход.',e) from None
    try:
        skew=oauth.get('clock_skew_seconds',0)
        if type(skew) is not int or not 0<=skew<=120:raise AuthError('Некорректная настройка допуска времени проверки входа.')
        header=jwt.get_unverified_header(tok['id_token']);kid=header.get('kid')
        if header.get('alg')!='RS256' or not isinstance(kid,str) or not kid:raise AuthError('Некорректный заголовок токена.')
        jwk=jwt.PyJWKSet.from_dict(jwks)[kid]
        if jwk.algorithm_name!='RS256':raise AuthError('Некорректный алгоритм ключа.')
        claims=jwt.decode(tok['id_token'],jwk.key,algorithms=['RS256'],audience=client,issuer=oauth['issuer'],options={'require':['exp','sub','iss','aud','nonce']},leeway=skew)
        if claims.get('nonce')!=pending['nonce']:raise AuthError('Проверка nonce не пройдена.')
        if not _text(claims.get('sub')):raise AuthError('Токен не содержит идентификатор аккаунта.')
        if old and old.get('subject')!=claims.get('sub'):raise AuthError('Выбран другой аккаунт.')
    except jwt.ImmatureSignatureError as e:raise _fail(state,'verification','Токен ещё не действует. Проверьте автоматическую дату и время и начните вход заново.',e) from None
    except Exception as e:raise _fail(state,'verification','Проверка входа ChatGPT не пройдена. Начните вход заново.',e) from None
    try:
        acc={**tok,'client_id':client,'subject':claims['sub'],'email':claims.get('email','ChatGPT'),'expires_at':time.time()+expires,'scopes':scope.split()}
        account_key=hashlib.sha256((client+'|'+claims['sub']).encode()).hexdigest()[:24]
        with LOCK:
            saved=secrets().get('chatgpt_accounts',{});saved[account_key]=acc
            put_secret('chatgpt_accounts',saved);put_secret('chatgpt_active',account_key);put_secret('chatgpt_retry_registration',None)
    except Exception as e:raise _fail(state,'storage','Не удалось сохранить аккаунт ChatGPT. Повторите вход.',e) from None
    enabled=oauth['required_scope'] in acc['scopes']
    if enabled:_set('connected','connected','Аккаунт ChatGPT подключён.')
    else:_set('missing_grant','missing_grant','Аккаунт подключён без разрешения использовать план. Повторите вход и разрешите доступ.')
    return enabled

def access_token():
    with LOCK:
        saved=secrets();active=saved.get('chatgpt_active');all_accounts=saved.get('chatgpt_accounts',{});acc=all_accounts.get(active)
        if not acc:raise AuthError('Сначала нажмите «Continue with ChatGPT» в настройках.')
        oauth=config()['oauth']
        if oauth['required_scope'] not in acc.get('scopes',[]):raise AuthError('Аккаунт подключён без разрешения использовать план. Повторите вход и разрешите доступ.')
        if acc.get('expires_at',0)<time.time()+60:
            if not acc.get('refresh_token') or not acc.get('client_id'):raise AuthError('Войдите в ChatGPT заново.')
            try:new=request(oauth['token_url'],{'grant_type':'refresh_token','client_id':acc['client_id'],'refresh_token':acc['refresh_token'],'resource':oauth['resource']},form=True)
            except Exception as e:
                if isinstance(e,RemoteError) and getattr(e,'code',None) in REAUTH_CODES:
                    acc={**acc,'access_token':'','refresh_token':'','expires_at':0,'reauth_required':True}
                    all_accounts[active]=acc;put_secret('chatgpt_accounts',all_accounts)
                    raise _fail('','refresh','Сессия ChatGPT завершена. Нажмите «Continue with ChatGPT», чтобы войти заново.',e) from None
                _log('refresh',e,e.status if isinstance(e,RemoteError) else 0)
                raise AuthError('Не удалось обновить доступ к ChatGPT. Проверьте связь и повторите; если ошибка останется, войдите заново.') from None
            if not isinstance(new,dict) or not isinstance(new.get('access_token'),str) or not new['access_token'].strip():raise AuthError('ChatGPT вернул некорректный токен доступа. Войдите заново.')
            if 'refresh_token' in new and not _text(new.get('refresh_token')):raise AuthError('ChatGPT вернул некорректный токен обновления. Войдите заново.')
            expires=new.get('expires_in')
            if not _seconds(expires):raise AuthError('ChatGPT вернул некорректный срок действия токена. Войдите заново.')
            scope=new.get('scope')
            if scope is not None and not isinstance(scope,str):raise AuthError('ChatGPT вернул некорректный набор разрешений. Войдите заново.')
            scopes=acc.get('scopes',[]) if scope is None else scope.split()
            if oauth['required_scope'] not in scopes:raise AuthError('Аккаунт подключён без разрешения использовать план. Повторите вход и разрешите доступ.')
            # A omitted rotating refresh token keeps the stored one; a provided one replaces it.
            acc={**acc,**new,'expires_at':time.time()+expires,'scopes':scopes}
            all_accounts[active]=acc;put_secret('chatgpt_accounts',all_accounts)
        return acc['access_token']

def select(profile):
    with LOCK:
        if profile not in secrets().get('chatgpt_accounts',{}):raise AuthError('Аккаунт не найден.')
        put_secret('chatgpt_active',profile);STATUS.clear()

def signout(profile):
    acc=secrets().get('chatgpt_accounts',{}).get(profile,{})
    confirmed=False
    if acc.get('refresh_token'):
        try:
            disc=request(config()['oauth']['discovery_url'])
            request(disc['revocation_endpoint'],{'token':acc['refresh_token'],'token_type_hint':'refresh_token','client_id':acc['client_id']},form=True);confirmed=True
        except Exception as e:_log('revocation',e,e.status if isinstance(e,RemoteError) else 0)
    with LOCK:
        saved=secrets();all_accounts=saved.get('chatgpt_accounts',{})
        all_accounts.pop(profile,None);put_secret('chatgpt_accounts',all_accounts)
        if saved.get('chatgpt_active')==profile:put_secret('chatgpt_active','');STATUS.clear()
    return {'revoked':confirmed,'message':'Аккаунт отключён.' if confirmed else 'Аккаунт отключён локально. Удалённый отзыв не подтверждён; при необходимости отзовите доступ в настройках ChatGPT.'}
