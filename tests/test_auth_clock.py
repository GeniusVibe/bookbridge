# tests/test_auth_clock.py
import copy,time,unittest
from unittest.mock import patch
import tests.test_auth as fixtures
from bookbridge import auth

class ClockTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.AuthTests('setUp')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def _run(self,skew,future=None,expired=None,skew_invalid=False):
        cfg=copy.deepcopy(fixtures.CONFIG)
        cfg['oauth']['clock_skew_seconds']=skew
        self.fixture._token_response=None
        with patch('bookbridge.auth.config',return_value=cfg):
            url=self.fixture._begin()
            state=list(auth.PENDING.keys())[0]
            if not skew_invalid:
                now=int(time.time())
                extra={}
                if future is not None:
                    extra['iat']=now+future;extra['nbf']=now+future;extra['exp']=now+3600
                if expired is not None:
                    extra['exp']=now-expired
                self.fixture._token_response=self.fixture._default_token_response(
                    extra_claims=extra,expires=3600)
                return auth.callback(self.fixture._callback_params_from_pending(state,client='dyn-c'))
            self.fixture._token_response=self.fixture._default_token_response(expires=3600)
            with self.assertRaises(auth.AuthError):
                auth.callback(self.fixture._callback_params_from_pending(state,client='dyn-c'))
        self.assertNotIn('chatgpt_accounts',self.fixture.store)

    def test_future_iat_nbf_within_skew_accepted(self):
        self.assertIs(self._run(120,future=70),True)

    def test_future_iat_nbf_beyond_skew_rejected(self):
        with self.assertRaises(auth.AuthError):
            self._run(120,future=150)
        self.assertNotIn('chatgpt_accounts',self.fixture.store)

    def test_immature_message_advises_clock(self):
        with self.assertRaises(auth.AuthError) as ctx:
            self._run(120,future=150)
        self.assertIn('дату и время',str(ctx.exception))

    def test_recently_expired_beyond_skew_rejected(self):
        with self.assertRaises(auth.AuthError):
            self._run(120,expired=150)
        self.assertNotIn('chatgpt_accounts',self.fixture.store)

    def test_zero_skew_rejects_any_future_iat(self):
        with self.assertRaises(auth.AuthError):
            self._run(0,future=70)
        self.assertNotIn('chatgpt_accounts',self.fixture.store)

    def test_invalid_skew_values_rejected_without_account(self):
        for bad in (True,-1,121,1.5,'120',None):
            with self.subTest(skew=bad):
                self._run(bad,skew_invalid=True)
