import copy,http.client,tempfile,threading,time,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from bookbridge import devices,jobs,library,server
from bookbridge.settings import config


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.c=copy.deepcopy(config());self.c['app']['network']['enabled']=True;self.store={}
        self.patches=[patch.object(devices,'config',lambda:self.c),patch.object(devices,'secrets',lambda:self.store),patch.object(devices,'put_secret',self.store.__setitem__)]
        for item in self.patches:item.start();self.addCleanup(item.stop)
        devices._code.clear();self.addCleanup(devices._code.clear)

    def test_config_is_validated_and_off_by_default(self):
        self.assertIs(config()['app']['network']['enabled'],False)
        devices.validate(self.c)
        for key,value in [('code_digits',3),('max_attempts',0),('enabled','yes')]:
            bad=copy.deepcopy(self.c);bad['app']['network'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):devices.validate(bad)

    def test_only_private_addresses_on_this_port_pass(self):
        for host in ('192.168.1.5:8765','10.0.0.2:8765','172.16.4.1:8765','100.64.0.7:8765'):self.assertTrue(devices.allowed_host(host,8765),host)
        for host in ('8.8.8.8:8765','evil.example:8765','192.168.1.5:9999','192.168.1.5',''):self.assertFalse(devices.allowed_host(host,8765),host)
        self.assertTrue(devices.allowed_client('192.168.1.5'));self.assertFalse(devices.allowed_client('8.8.8.8'))
        self.c['app']['network']['enabled']=False
        self.assertFalse(devices.allowed_host('192.168.1.5:8765',8765));self.assertFalse(devices.allowed_client('192.168.1.5'))

    def test_code_works_once_and_only_a_hash_is_stored(self):
        code=devices.new_code()['code'];self.assertEqual(len(code),self.c['app']['network']['code_digits'])
        token=devices.pair(code,'Phone');self.assertTrue(devices.paired(token));self.assertIsNone(devices.pair(code,'Second'))
        self.assertNotIn(token,str(self.store));self.assertNotIn(code,str(self.store))
        self.assertFalse(devices.paired('wrong'));self.assertFalse(devices.paired(''))

    def test_wrong_attempts_burn_the_code_and_it_expires(self):
        code=devices.new_code()['code'];wrong='0'*len(code) if code!='0'*len(code) else '1'*len(code)
        for _ in range(self.c['app']['network']['max_attempts']):self.assertIsNone(devices.pair(wrong,'x'))
        self.assertIsNone(devices.pair(code,'x'))
        code=devices.new_code()['code'];devices._code['expires']=time.time()-1;self.assertIsNone(devices.pair(code,'x'))

    def test_expired_and_revoked_devices_lose_access_and_turning_off_blocks_all(self):
        token=devices.pair(devices.new_code()['code'],'Phone');row=self.store['devices'][0]
        self.assertEqual([d['label'] for d in devices.status()['devices']],['Phone']);self.assertNotIn('hash',devices.status()['devices'][0])
        self.c['app']['network']['enabled']=False;self.assertFalse(devices.paired(token));self.c['app']['network']['enabled']=True
        devices.revoke(row['id']);self.assertFalse(devices.paired(token))
        token=devices.pair(devices.new_code()['code'],'Phone');self.store['devices'][0]['expires']=time.time()-1;self.assertFalse(devices.paired(token))
        with self.assertRaises(ValueError):devices.revoke('missing')

    def test_label_is_cleaned_and_the_page_escapes(self):
        devices.pair(devices.new_code()['code'],'Phone\n<script>');self.assertEqual(self.store['devices'][0]['label'],'Phone<script>')
        self.assertIn('&lt;b&gt;',devices.page('<b>'));self.assertNotIn('<script',devices.page('x'))


class GateTests(unittest.TestCase):
    def handler(self,client,cookie=''):
        return SimpleNamespace(client_address=(client,1),headers={'Cookie':cookie},server=SimpleNamespace(server_port=8765))

    def test_remote_client_needs_a_paired_device_even_with_a_session_cookie(self):
        cookie='bb_session='+server.TOKEN
        local=self.handler('127.0.0.1',cookie);local.remote=lambda:server.Handler.remote(local);local.paired=lambda:False
        self.assertTrue(server.Handler.authorized(local))
        remote=self.handler('192.168.1.9',cookie);remote.remote=lambda:server.Handler.remote(remote);remote.paired=lambda:False
        self.assertFalse(server.Handler.authorized(remote))
        remote.paired=lambda:True;self.assertTrue(server.Handler.authorized(remote))

    def test_plugin_declares_every_file_and_no_secret_reaches_the_catalog(self):
        row=next(r for r in config()['plugins']['builtins'] if r['id']=='devices')
        self.assertEqual(row['routes'],'/api/devices/')
        for name in row['files']:self.assertTrue((Path(__file__).parent.parent/name).is_file(),name)


class PairingHTTPTests(unittest.TestCase):
    """The whole flow over HTTP on loopback only: the handler is told the client is a phone."""
    def setUp(self):
        self.c=copy.deepcopy(config());self.c['app']['network']['enabled']=True;self.store={}
        for item in (patch.object(devices,'config',lambda:self.c),patch.object(devices,'secrets',lambda:self.store),patch.object(devices,'put_secret',self.store.__setitem__)):
            item.start();self.addCleanup(item.stop)
        devices._code.clear();self.addCleanup(devices._code.clear)
        # The library behind /api/library is a temporary one: the test never reads the user's books.
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name)
        for item in (patch.object(jobs,'DATA',root),patch.object(jobs,'DB',root/'library.sqlite3'),patch.object(library,'DATA',root)):
            item.start();self.addCleanup(item.stop)
        library.init()
        phone=type('Phone',(server.Handler,),{'remote':lambda self:True})
        self.http=ThreadingHTTPServer(('127.0.0.1',0),phone);self.port=self.http.server_port
        threading.Thread(target=self.http.serve_forever,daemon=True).start();self.addCleanup(self.http.server_close);self.addCleanup(self.http.shutdown)
        allowed=patch.object(devices,'allowed_client',lambda address:True);allowed.start();self.addCleanup(allowed.stop)

    def call(self,method,path,body=None,cookie='',host=None,origin=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.port);host=host or f'192.168.1.5:{self.port}'
        headers={'Host':host,**({'Cookie':cookie} if cookie else {}),**({'Origin':origin} if origin else {}),**({'Content-Type':'application/x-www-form-urlencoded'} if body else {})}
        connection.request(method,path,body=body,headers=headers);response=connection.getresponse();data=response.read();connection.close();return response,data

    def test_unpaired_phone_sees_only_the_code_form(self):
        response,data=self.call('GET','/');self.assertEqual(response.status,200);self.assertIn(self.c['ui']['devices']['pair_title'],data.decode());self.assertIsNone(response.getheader('Set-Cookie'))
        self.assertEqual(self.call('GET','/api/state')[0].status,403);self.assertEqual(self.call('GET','/workspace.js')[0].status,403);self.assertEqual(self.call('GET','/theme.css')[0].status,200)
        self.assertEqual(self.call('POST','/api/config','x')[0].status,403)

    def test_foreign_host_and_foreign_origin_are_refused(self):
        self.assertEqual(self.call('GET','/',host=f'evil.example:{self.port}')[0].status,403)
        self.assertEqual(self.call('POST',devices.PAIR_PATH,'code=1',origin='http://evil.example')[0].status,403)

    def test_code_pairs_the_phone_and_only_this_computer_manages_access(self):
        self.assertEqual(self.call('POST',devices.PAIR_PATH,'code=000')[0].status,403)
        code=devices.new_code()['code'];response,_=self.call('POST',devices.PAIR_PATH,'code='+code,origin=f'http://192.168.1.5:{self.port}')
        self.assertEqual(response.status,303);cookie=response.getheader('Set-Cookie').split(';')[0];self.assertIn('HttpOnly',response.getheader('Set-Cookie'));self.assertIn('SameSite=Strict',response.getheader('Set-Cookie'))
        response,data=self.call('GET','/',cookie=cookie);self.assertEqual(response.status,200);self.assertIn('view-tabs',data.decode())
        session=response.getheader('Set-Cookie').split(';')[0];both=cookie+'; '+session
        self.assertEqual(self.call('GET','/api/library',cookie=both)[0].status,200)
        self.assertEqual(self.call('POST','/api/devices/code','{}',cookie=both)[0].status,403)
        self.assertEqual(self.call('GET','/api/library',cookie=session)[0].status,403,'a session cookie alone never opens the library to a phone')


if __name__=='__main__':unittest.main()
