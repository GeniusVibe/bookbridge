# tests/test_auth.py
import copy,io,math,time,unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlparse
import jwt,cryptography.hazmat.primitives.asymmetric.rsa as rsa
from cryptography.hazmat.primitives import hashes,serialization
from bookbridge import auth
from bookbridge.settings import RemoteError,request as settings_request
import urllib.error

def _make_rsa():
    k=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    pub=k.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return k,pub

PRIV,PUB_PEM=_make_rsa()
JWK={
    'kty':'RSA','kid':'test-kid','alg':'RS256','use':'sig',
    'n':jwt.utils.base64url_encode(
        PRIV.public_key().public_numbers().n.to_bytes(256,'big')
    ).decode(),
    'e':jwt.utils.base64url_encode(b'\x01\x00\x01').decode(),
}
OAUTH={
    'authorize_url':'https://example.com/authorize','token_url':'https://example.com/token',
    'discovery_url':'https://example.com/.well-known/openid-configuration',
    'issuer':'https://example.com','resource':'https://api.example.com',
    'scopes':'openid profile email plan','required_scope':'plan',
    'registration_client':'reg-client',
}
CONFIG={'app':{'name':'BookBridge'},'oauth':OAUTH}

def _sign_token(claims,private=PRIV):
    return jwt.encode(claims,private,algorithm='RS256',headers={'kid':'test-kid'})

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.store={}
        self.req_calls=[]
        self.nonce=None
        patchers=[patch('bookbridge.auth.config',return_value=CONFIG),patch('bookbridge.auth.secrets',side_effect=lambda:copy.deepcopy(self.store)),patch('bookbridge.auth.put_secret',side_effect=lambda k,v:(self.store.update({k:v}) if v is not None else self.store.pop(k,None))),patch('bookbridge.auth.request',side_effect=self._request_side_effect)]
        for p in patchers:self.addCleanup(p.stop);p.start()
        auth.PENDING.clear();auth.STATUS.clear()
        self.addCleanup(auth.PENDING.clear)
        self.addCleanup(auth.STATUS.clear)

    def _request_side_effect(self,url,data=None,**kw):
        self.req_calls.append((url,data,kw))
        if url==OAUTH['discovery_url']:
            return {'jwks_uri':'https://example.com/jwks'}
        if url=='https://example.com/jwks':
            return {'keys':[JWK]}
        if url==OAUTH['token_url'] and isinstance(data,dict):
            if data.get('grant_type')=='authorization_code':
                return getattr(self,'_token_response',None) or self._default_token_response(data)
            if data.get('grant_type')=='refresh_token':
                return getattr(self,'_refresh_response',None) or self._default_refresh_response(data)
        raise RemoteError(404,'not mocked')

    def _default_token_response(self,data=None,extra_claims=None,expires=3600,scope='openid plan',aud=None,nonce=None):
        n=nonce or self.nonce or 'n'
        a=aud or (data.get('client_id') if isinstance(data,dict) else None) or 'dyn-c'
        cl={'iss':OAUTH['issuer'],'sub':'user1','aud':a,'nonce':n,'exp':int(time.time())+expires,'iat':int(time.time()),'email':'u@example.com'}
        if extra_claims:cl.update(extra_claims)
        return {'id_token':_sign_token(cl),'access_token':'at-ok','expires_in':expires,'scope':scope}

    def _default_refresh_response(self,data=None,expires=3600,scope=None):
        r={'access_token':'at-refreshed','expires_in':expires}
        if scope is not None:r['scope']=scope
        return r

    def _begin(self,port=8000,profile=None,fresh=False):
        url=auth.begin(port,profile=profile,fresh=fresh)
        qs=parse_qs(urlparse(url).query)
        self.nonce=qs['nonce'][0]
        return url

    def _callback_params_from_pending(self,state,code='c-ok',client=None):
        p={'state':state,'code':code}
        if client:p['client_id']=client
        return p

    def test_begin_first_dynamic_login_pkce_redirect_and_fresh_state(self):
        with self.subTest('first login uses registration client and S256 challenge'):
            url=self._begin(port=9001)
            self.assertIn('client_id=reg-client',url)
            self.assertIn('redirect_uri=http%3A%2F%2F127.0.0.1%3A9001%2Fauth%2Fcallback',url)
            self.assertIn('code_challenge_method=S256',url)
            state=list(auth.PENDING.keys())[0]
            pending=auth.PENDING[state]
            import base64,hashlib
            expected=base64.urlsafe_b64encode(hashlib.sha256(pending['verifier'].encode()).digest()).decode().rstrip('=')
            self.assertIn(f'code_challenge={expected}',url)
        with self.subTest('fresh=True clears retry registration'):
            self.store['chatgpt_retry_registration']={'client_id':'old'}
            self._begin(fresh=True)
            self.assertNotIn('chatgpt_retry_registration',self.store)

    def test_begin_reuses_failed_retry_client_until_fresh(self):
        self.store['chatgpt_retry_registration']={'client_id':'retry-c'}
        url1=self._begin()
        self.assertIn('client_id=retry-c',url1)
        url2=self._begin()
        self.assertIn('client_id=retry-c',url2)
        url3=self._begin(fresh=True)
        self.assertIn('client_id=reg-client',url3)
        self.assertNotIn('chatgpt_retry_registration',self.store)

    def test_callback_wrong_or_expired_state_denied_before_network(self):
        self.req_calls.clear()
        with self.assertRaises(auth.AuthError):auth.callback({'state':'nope','code':'c'})
        self.assertFalse(self.req_calls)
        url=self._begin();state=list(auth.PENDING.keys())[0]
        auth.PENDING[state]['time']=time.time()-1000
        with self.assertRaises(auth.AuthError):auth.callback({'state':state,'code':'c'})
        self.assertFalse(self.req_calls)

    def test_callback_state_replay_after_valid_callback_denied(self):
        url=self._begin();state=list(auth.PENDING.keys())[0]
        params=self._callback_params_from_pending(state,client='dyn-c')
        self.assertTrue(auth.callback(params))
        self.req_calls.clear()
        with self.assertRaises(auth.AuthError):
            auth.callback(params)
        network=[c for c in self.req_calls if c[0]!=OAUTH['discovery_url'] and c[0]!='https://example.com/jwks']
        self.assertFalse(network)
        s=auth.status()
        self.assertNotIn(state,str(s))

    def test_callback_client_mismatch_rejected(self):
        url=self._begin();state=list(auth.PENDING.keys())[0]
        self.store['chatgpt_accounts']={'acc':{'client_id':'other-c','subject':'user1'}}
        auth.PENDING[state]['account']={'client_id':'other-c','subject':'user1'}
        with self.assertRaises(auth.AuthError):
            auth.callback(self._callback_params_from_pending(state,client='wrong-c'))

    def test_callback_valid_signature_and_required_claims_stores_account(self):
        url=self._begin();state=list(auth.PENDING.keys())[0]
        ok=auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
        self.assertTrue(ok)
        accs=self.store.get('chatgpt_accounts',{})
        self.assertEqual(len(accs),1)
        stored=list(accs.values())[0]
        self.assertEqual(stored['client_id'],'dyn-c')
        self.assertEqual(stored['subject'],'user1')
        self.assertEqual(self.store.get('chatgpt_active'),list(accs.keys())[0])

    def test_callback_missing_nonce_or_invalid_signature_rejected_no_account(self):
        for case in ('missing_nonce','wrong_nonce','bad_iss','bad_aud','expired','empty_sub','bad_sig'):
            with self.subTest(case=case):
                url=self._begin();state=list(auth.PENDING.keys())[0]
                base=self._default_token_response(aud='dyn-c',nonce=self.nonce)
                claims=jwt.decode(base['id_token'],options={'verify_signature':False})
                if case=='missing_nonce':claims.pop('nonce',None)
                elif case=='wrong_nonce':claims['nonce']='other'
                elif case=='bad_iss':claims['iss']='https://wrong.example.com'
                elif case=='bad_aud':claims['aud']='wrong-client'
                elif case=='expired':claims['exp']=int(time.time())-100
                elif case=='empty_sub':claims['sub']=''
                if case=='bad_sig':
                    other,_=_make_rsa()
                    tok=_sign_token(claims,private=other)
                else:
                    tok=_sign_token(claims)
                self._token_response={'id_token':tok,'access_token':'at-ok','expires_in':3600,'scope':'openid plan'}
                with self.assertRaises(auth.AuthError):
                    auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
                self.assertNotIn('chatgpt_accounts',self.store)
                self._token_response=None

    def test_callback_missing_plan_scope_returns_false_and_disables_account(self):
        url=self._begin();state=list(auth.PENDING.keys())[0]
        self._token_response=self._default_token_response(scope='openid profile')
        ok=auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
        self.assertFalse(ok)
        acc=list(self.store['chatgpt_accounts'].values())[0]
        self.assertNotIn('plan',acc['scopes'])

    def test_callback_malformed_or_nonfinite_expiry_or_invalid_scope_rejected_without_overwrite(self):
        existing={'existing':{'client_id':'c','subject':'s','scopes':['plan'],'access_token':'old','expires_at':time.time()+9999}}
        for case in ('empty_exp','nonfinite_exp','bad_scope'):
            with self.subTest(case=case):
                self.store['chatgpt_accounts']=copy.deepcopy(existing)
                url=self._begin();state=list(auth.PENDING.keys())[0]
                if case=='empty_exp':
                    self._token_response=self._default_token_response(expires=0)
                elif case=='nonfinite_exp':
                    resp=self._default_token_response();resp['expires_in']=float('nan');self._token_response=resp
                else:
                    resp=self._default_token_response();resp['scope']=123;self._token_response=resp
                with self.assertRaises(auth.AuthError):
                    auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
                self.assertEqual(list(self.store['chatgpt_accounts'].keys()),['existing'])
                self._token_response=None

    def test_status_contains_only_semantic_fields(self):
        self._begin()
        s=auth.status()
        allowed={'state','stage','message','time','http'}
        self.assertLessEqual(set(s.keys()),allowed)
        forbidden=('code','token','nonce','access_token','refresh_token','secret')
        for k,v in s.items():
            self.assertIsInstance(v,(str,int))
            self.assertFalse(any(term in str(v).lower() for term in forbidden))

    def test_status_http_error_excludes_oauth_values_and_secret_marker(self):
        self._begin();state=list(auth.PENDING.keys())[0]
        self._token_response=None
        with patch('bookbridge.auth.request',side_effect=RemoteError(400,'secret-marker xyz')):
            with self.assertRaises(auth.AuthError):
                auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
        s=auth.status()
        self.assertEqual(s.get('http'),400)
        blob=' '.join(str(v) for v in s.values()).lower()
        for term in ('secret-marker','xyz',state,'c-ok','at-ok'):
            self.assertNotIn(term,blob)

    def test_access_token_refresh_rotates_and_preserves_omitted_refresh_token(self):
        acc_key='acc1'
        self.store['chatgpt_accounts']={acc_key:{
            'client_id':'c','subject':'s','scopes':['plan'],'access_token':'old',
            'refresh_token':'rt-old','expires_at':time.time()-10}}
        self.store['chatgpt_active']=acc_key
        self._refresh_response={'access_token':'new-at','expires_in':3600,'refresh_token':'rt-new','scope':'openid plan'}
        tok=auth.access_token()
        self.assertEqual(tok,'new-at')
        updated=self.store['chatgpt_accounts'][acc_key]
        self.assertEqual(updated['refresh_token'],'rt-new')
        self._refresh_response={'access_token':'newer-at','expires_in':3600,'scope':'openid plan'}
        self.store['chatgpt_accounts'][acc_key]['expires_at']=time.time()-10
        tok2=auth.access_token()
        self.assertEqual(tok2,'newer-at')
        self.assertEqual(self.store['chatgpt_accounts'][acc_key]['refresh_token'],'rt-new')

    def test_access_token_refresh_failures_leave_old_account_intact(self):
        acc_key='acc1'
        original={'client_id':'c','subject':'s','scopes':['plan'],'access_token':'old',
                  'refresh_token':'rt-old','expires_at':time.time()-10}
        for case in ('missing_at','malformed_rt','scope_removed','nonfinite_exp'):
            with self.subTest(case=case):
                self.store['chatgpt_accounts']={acc_key:copy.deepcopy(original)}
                self.store['chatgpt_active']=acc_key
                if case=='missing_at':
                    self._refresh_response={'expires_in':3600,'scope':'openid plan'}
                elif case=='malformed_rt':
                    self._refresh_response={'access_token':'x','expires_in':3600,'scope':'openid plan','refresh_token':''}
                elif case=='scope_removed':
                    self._refresh_response={'access_token':'x','expires_in':3600,'scope':'openid'}
                else:
                    self._refresh_response={'access_token':'x','expires_in':float('nan'),'scope':'openid plan'}
                with self.assertRaises(auth.AuthError):auth.access_token()
                self.assertEqual(self.store['chatgpt_accounts'][acc_key]['access_token'],'old')
                self._refresh_response=None

    def test_begin_retry_client_retained_after_exchange_error_and_reused(self):
        url1=self._begin();state=list(auth.PENDING.keys())[0]
        with patch('bookbridge.auth.request',side_effect=RemoteError(400,'fail')):
            with self.assertRaises(auth.AuthError):
                auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
        retry=self.store.get('chatgpt_retry_registration')
        self.assertIsInstance(retry,dict)
        self.assertEqual(retry.get('client_id'),'dyn-c')
        url2=self._begin()
        qs=parse_qs(urlparse(url2).query)
        self.assertEqual(qs['client_id'][0],'dyn-c')
        s=auth.status()
        blob=' '.join(str(v) for v in s.values()).lower()
        for term in ('fail','secret','dyn-c',state):
            self.assertNotIn(term,blob)

    def test_settings_request_catches_httperror_and_masks_secret(self):
        body=b'{"error":"invalid_grant","secret":"SECRETMARK"}'
        err=urllib.error.HTTPError('https://x',400,'Bad',{},io.BytesIO(body))
        with patch('urllib.request.urlopen',side_effect=err):
            with self.assertRaises(RemoteError) as ctx:
                settings_request('https://x',data={})
        ex=ctx.exception
        with self.subTest('code parsed from known error string'):
            self.assertEqual(ex.code,'invalid_grant')
        with self.subTest('status preserved'):
            self.assertEqual(ex.status,400)
        with self.subTest('message excludes secret marker'):
            self.assertNotIn('SECRETMARK',str(ex))
        with self.subTest('malformed body ignored'):
            bad=urllib.error.HTTPError('https://x',400,'Bad',{},io.BytesIO(b'{'))
            with patch('urllib.request.urlopen',side_effect=bad):
                with self.assertRaises(RemoteError) as c2:settings_request('https://x',data={})
            self.assertIsNone(c2.exception.code)
        with self.subTest('unknown code ignored'):
            unk=urllib.error.HTTPError('https://x',400,'Bad',{},io.BytesIO(b'{"error":"weird"}'))
            with patch('urllib.request.urlopen',side_effect=unk):
                with self.assertRaises(RemoteError) as c3:settings_request('https://x',data={})
            self.assertIsNone(c3.exception.code)
        with self.subTest('reflected source text ignored'):
            refl=urllib.error.HTTPError('https://x',400,'Bad',{},io.BytesIO(b'echo SECRETMARK'))
            with patch('urllib.request.urlopen',side_effect=refl):
                with self.assertRaises(RemoteError) as c4:settings_request('https://x',data={})
            self.assertIsNone(c4.exception.code)

    def test_seed_expired_account_raises_invalid_grant_and_discards_tokens_locally(self):
        key='seed'
        self.store['chatgpt_accounts']={key:{
            'client_id':'c','subject':'s','email':'u@example.com','scopes':['plan'],
            'access_token':'old-at','refresh_token':'old-rt','expires_at':time.time()-10,
            'id_token':'hint'}}
        self.store['chatgpt_active']=key
        err=RemoteError(400,'secret',code='invalid_grant')
        with patch('bookbridge.auth.request',side_effect=err):
            with self.assertRaises(auth.AuthError):auth.access_token()
        acc=self.store['chatgpt_accounts'][key]
        with self.subTest('tokens discarded but identity retained'):
            self.assertFalse(acc.get('access_token'));self.assertFalse(acc.get('refresh_token'))
            self.assertEqual(acc['client_id'],'c');self.assertEqual(acc['id_token'],'hint')
        with self.subTest('second call fails locally without network'):
            self.req_calls.clear()
            with self.assertRaises(auth.AuthError):auth.access_token()
            net=[c for c in self.req_calls if c[0]!=OAUTH['discovery_url'] and c[0]!='https://example.com/jwks']
            self.assertFalse(net)
        with self.subTest('begin uses exact client'):
            url=auth.begin(8000,profile=key)
            self.assertIn('client_id=c',url)
        with self.subTest('temporary 503 preserves record'):
            self.store['chatgpt_accounts']={key:{
                'client_id':'c','subject':'s','scopes':['plan'],
                'access_token':'keep','refresh_token':'keep','expires_at':time.time()-10}}
            self.store['chatgpt_active']=key
            with patch('bookbridge.auth.request',side_effect=RemoteError(503,'tmp')):
                with self.assertRaises(auth.AuthError):auth.access_token()
            kept=self.store['chatgpt_accounts'][key]
            self.assertEqual(kept['access_token'],'keep');self.assertEqual(kept['refresh_token'],'keep')

    def test_signout_empty_discovery_removes_active_and_keeps_simulated_other(self):
        self.store['chatgpt_accounts']={'a':{'client_id':'c','subject':'s','refresh_token':'rt-a'}}
        self.store['chatgpt_active']='a'
        auth._set('connected','connected','ok')
        def fake_req(url,*a,**k):
            if url==OAUTH['discovery_url']:
                self.store['chatgpt_accounts']['b']={'client_id':'o','subject':'o'}
                return {}
            raise RemoteError(404,'no revocation')
        with patch('bookbridge.auth.request',side_effect=fake_req):
            res=auth.signout('a')
        with self.subTest('returns dict with revoked false'):
            self.assertIsInstance(res,dict);self.assertFalse(res['revoked'])
        with self.subTest('original removed and other kept'):
            self.assertNotIn('a',self.store['chatgpt_accounts']);self.assertIn('b',self.store['chatgpt_accounts'])
        with self.subTest('active cleared and status reset'):
            self.assertNotEqual(self.store.get('chatgpt_active'),'a')
            s=auth.status();blob=' '.join(str(v) for v in s.values()).lower()
            self.assertNotIn('connected',blob)

    def test_strict_jwt_algorithm_none_and_hs256_rejected(self):
        for alg in ('none','HS256'):
            with self.subTest(alg=alg):
                url=self._begin();state=list(auth.PENDING.keys())[0]
                claims={'iss':OAUTH['issuer'],'sub':'user1','aud':'dyn-c','nonce':self.nonce,'exp':int(time.time())+3600,'iat':int(time.time()),'email':'u@example.com'}
                if alg=='none':
                    tok=jwt.encode(claims,'',algorithm='none',headers={'kid':'test-kid'})
                else:
                    tok=jwt.encode(claims,'test-only-negative-hmac-key-32-bytes',algorithm='HS256',headers={'kid':'test-kid'})
                self._token_response={'id_token':tok,'access_token':'at-ok','expires_in':3600,'scope':'openid plan'}
                with self.assertRaises(auth.AuthError):
                    auth.callback(self._callback_params_from_pending(state,client='dyn-c'))
                self.assertNotIn('chatgpt_accounts',self.store)
                self._token_response=None

if __name__=='__main__':
    unittest.main()
