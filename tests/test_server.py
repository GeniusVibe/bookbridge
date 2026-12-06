import http.cookiejar,json,tempfile,threading,unittest,urllib.request,urllib.error,socket,time
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from bookbridge import extensions,server,jobs,library
from bookbridge.settings import config,atomic_json
auth=extensions.load('auth')

class ServerTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();(self.root/'static').mkdir();(self.root/'static'/'index.html').write_text('<html>BookBridge</html>', encoding='utf-8')
  self.patches=[patch.object(jobs,'DATA',self.root),patch.object(jobs,'DB',self.root/'library.sqlite3'),patch.object(server,'ROOT',self.root)]
  for p in self.patches:p.start()
  jobs.init();library.init();self.id='a'*32;self.fileid='b'*32;directory=jobs.job_dir(self.id);directory.mkdir(parents=True);self.data=b'%PDF-1.7\n'+b'1234567890'*100;(directory/'BookBridge.pdf').write_bytes(self.data)
  self.job={'id':self.id,'state':'done','output':'BookBridge.pdf','name':'Моя книга.pdf','mode':'full','target':'ru'}
  with jobs.connection() as db:db.execute('INSERT INTO jobs VALUES(?,?)',(self.id,json.dumps(self.job)))
  fd=jobs.file_dir(self.fileid);fd.mkdir(parents=True);(fd/'original.pdf').write_bytes(self.data);atomic_json(fd/'document.json',{'path':str(directory/'BookBridge.pdf')})
  self.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start();self.base='http://127.0.0.1:'+str(self.http.server_port)
  self.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));self.client.open(self.base+'/').read()
 def tearDown(self):
  self.http.shutdown();self.http.server_close();self.thread.join()
  for p in reversed(self.patches):p.stop()
  self.tmp.cleanup()
 def test_reader_ui_modules_are_served_as_javascript(self):
  from bookbridge.settings import ROOT
  with patch.object(server,'ROOT',ROOT):
   for path in ('/library-picker.mjs','/sheets.mjs','/sheets-loader.mjs','/reader/selection-panel.mjs','/reader/anchors.mjs','/reader/annotations.mjs','/reader/navigation.mjs'):
    with self.subTest(path=path):
     response=self.client.open(self.base+path)
     self.assertIn('javascript',response.headers['Content-Type']);self.assertTrue(response.read())
 def test_static_revalidation_and_private_access(self):
  response=self.client.open(self.base+'/app.js');body=response.read();tag=response.headers['ETag']
  self.assertTrue(body);self.assertEqual(response.headers['Cache-Control'],'private, no-cache')
  for value in (tag,'W/'+tag,'"other", '+tag,'*'):
   with self.assertRaises(urllib.error.HTTPError) as result:self.client.open(urllib.request.Request(self.base+'/app.js',headers={'If-None-Match':value}))
   self.assertEqual(result.exception.code,304);self.assertEqual(result.exception.read(),b'');self.assertEqual(result.exception.headers['ETag'],tag)
  private=self.client.open(self.base+'/reader/anchors.mjs');private.read()
  with self.assertRaises(urllib.error.HTTPError) as result:urllib.request.urlopen(urllib.request.Request(self.base+'/reader/anchors.mjs',headers={'If-None-Match':private.headers['ETag']}))
  self.assertEqual(result.exception.code,403);self.assertEqual(result.exception.headers['Cache-Control'],'no-store')
 def test_changed_theme_invalidates_etag_and_dynamic_data_stays_uncached(self):
  response=self.client.open(self.base+'/theme.css');response.read();tag=response.headers['ETag'];c=config();c['ui']['theme']['colors']['primary']='#087463'
  with patch.object(server,'config',return_value=c):
   response=self.client.open(urllib.request.Request(self.base+'/theme.css',headers={'If-None-Match':tag}))
   self.assertEqual(response.status,200);self.assertNotEqual(response.headers['ETag'],tag);self.assertIn(b'#087463',response.read())
  for path in ('/','/api/state','/api/download?id='+self.id):
   response=self.client.open(urllib.request.Request(self.base+path,headers={'If-None-Match':'*'}));response.read()
   self.assertEqual(response.status,200);self.assertEqual(response.headers['Cache-Control'],'no-store');self.assertIsNone(response.headers.get('ETag'))
 def test_request_dispatch_validates_registry_once(self):
  from bookbridge import extensions
  extensions._passed=''  # the same config is checked once, however many requests follow
  with patch.object(extensions,'validate',wraps=extensions.validate) as validate:
   for _ in range(2):
    response=self.client.open(self.base+'/api/state');self.assertIn('provider_status',json.load(response));self.assertEqual(validate.call_count,1)
 def test_per_book_reader_state_real_http_saves_and_resets_without_config_write(self):
  directory=jobs.file_dir(self.fileid);atomic_json(directory/'meta.json',{'id':self.fileid,'format':'pdf','state':'ready'})
  url=self.base+'/api/reader/state?kind=source&id='+self.fileid+'&engine=pdf';before=config();response=self.client.open(url);initial=json.load(response);self.assertEqual(response.headers['Cache-Control'],'no-store');self.assertEqual(initial['overrides'],[])
  body={'kind':'source','id':self.fileid,'engine':'pdf','writer':'1'*32,'seq':1,'changes':{'scale':1.5}}
  def save():return json.load(self.client.open(urllib.request.Request(self.base+'/api/reader/state',json.dumps(body).encode(),{'Origin':self.base,'Content-Type':'application/json'})))
  self.assertEqual(save()['settings']['scale'],1.5);self.assertEqual(json.load(self.client.open(url))['overrides'],['scale']);self.assertEqual(config(),before)
  body.update(seq=2,changes={'scale':None});self.assertEqual(save()['overrides'],[])
  body.update(seq=3,changes={'paper':'a5','scale':1.25});self.assertEqual(save()['settings'],{'paper':'a5','scale':1.25});self.assertEqual(json.load(self.client.open(url))['settings']['paper'],'a5')
  body.update(seq=4,changes={'paper':None});self.assertEqual(save()['overrides'],['scale'])
  with self.assertRaises(urllib.error.HTTPError) as result:urllib.request.urlopen(url)
  self.assertEqual(result.exception.code,403)
 def test_ordered_location_http_keeps_latest_and_rejects_untrusted_requests(self):
  import concurrent.futures
  library.init();identity='c'*32;folder=jobs.file_dir(identity);folder.mkdir(parents=True);original=folder/'original.txt';original.write_text('Тестовая книга. Original bytes.', encoding='utf-8');before=original.read_bytes();atomic_json(folder/'meta.json',{'id':identity,'name':'Positions.txt','format':'txt','state':'ready'});atomic_json(folder/'document.json',{'path':str(original),'title':'Positions','blocks':[]});library.register(identity)
  def send(seq,client=None,origin=None):
   body={'id':identity,'writer':'d'*32,'seq':seq,'location':{'type':'epub_cfi','value':f'epubcfi(/6/{seq})'}}
   with (client or self.client).open(urllib.request.Request(self.base+'/api/library/location',json.dumps(body).encode(),{'Origin':origin or self.base,'Content-Type':'application/json'}),timeout=10) as r:return json.load(r)
  entered=threading.Event();release=threading.Event();native=library.save_location
  def delayed(body):
   if body['seq']==1:entered.set();release.wait(5)
   return native(body)
  with patch.object(library,'save_location',side_effect=delayed),concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
   first=pool.submit(send,1)
   try:self.assertTrue(entered.wait(3));latest=send(2)
   finally:release.set()
   old=first.result(timeout=10)
  self.assertFalse(old['write']['applied']);self.assertEqual(old['location'],latest['location']);self.assertEqual(library.get_book(identity)['location']['value'],'epubcfi(/6/2)');self.assertEqual(original.read_bytes(),before)
  for client,origin in [(urllib.request.build_opener(),self.base),(self.client,'https://attacker.invalid')]:
   with self.assertRaises(urllib.error.HTTPError) as error:send(3,client,origin)
   self.assertEqual(error.exception.code,403)
 def test_startup_scripts_defer_in_dependency_order(self):
  from bookbridge.settings import ROOT
  from lxml import html
  tree=html.fromstring((ROOT/'static/plugins/workspace.html').read_text(encoding='utf-8'));scripts=tree.xpath('//script[@src]')
  ordered=[e.get('src') for e in scripts if e.get('type')!='module']
  self.assertEqual(ordered,['/ui-data.js','/app.js','/workspace.js']);self.assertTrue(all(e.get('defer') is not None for e in scripts if e.get('type')!='module'))
 def test_result_library_endpoint_is_private_and_survives_plugin_disable(self):
  import pymupdf
  from bookbridge import library,library_results,extensions
  library.init();fd=jobs.file_dir(self.fileid);atomic_json(fd/'meta.json',{'id':self.fileid,'state':'ready','format':'pdf','name':'Source.pdf','pages':1});atomic_json(fd/'document.json',{'path':str(fd/'original.pdf'),'title':'Source title'});library.register(self.fileid)
  with pymupdf.open() as pdf:pdf.new_page().insert_text((50,70),'A real result page.');pdf.save(jobs.job_dir(self.id)/'valid.pdf')
  self.job.update(output='valid.pdf',file_id=self.fileid,format='pdf',source='en',provider='fixture',provider_label='Test provider',settings={'providers':[]},updated=time.time())
  with jobs.connection() as db:db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(self.job),self.id))
  c=config();row=next(p for p in c['plugins']['builtins'] if p['id']=='library_results');row['enabled']=True
  def request():return urllib.request.Request(self.base+'/api/library/result',json.dumps({'id':self.id}).encode(),{'Origin':self.base,'Content-Type':'application/json'})
  with patch.object(extensions,'config',return_value=c),patch.object(library_results,'config',return_value=c):
   book=json.load(self.client.open(request()));self.assertEqual(book['origin'],'output');self.assertEqual(book['outputs'][0]['job_id'],self.id)
   self.assertEqual(json.load(self.client.open(request()))['id'],book['id']);self.assertEqual(len(library.list_books()['books']),2)
   self.assertEqual(self.client.open(self.base+'/api/source?id='+book['id']).read(),(jobs.job_dir(self.id)/'valid.pdf').read_bytes())
   with self.assertRaises(urllib.error.HTTPError) as result:urllib.request.urlopen(request())
   self.assertEqual(result.exception.code,403);row['enabled']=False
   with self.assertRaises(urllib.error.HTTPError) as result:self.client.open(request())
   self.assertEqual(result.exception.code,400);self.assertEqual(json.load(self.client.open(self.base+'/api/library/book?id='+book['id']))['id'],book['id'])
 def test_annotation_restore_and_export_use_authenticated_http_and_preserve_original(self):
  import hashlib
  from bookbridge import annotations,library
  annotations.init();library.init();directory=jobs.file_dir(self.fileid);original=directory/'original.pdf';before=hashlib.sha256(original.read_bytes()).hexdigest()
  atomic_json(directory/'meta.json',{'id':self.fileid,'format':'pdf','pages':1,'state':'ready','name':'Temporary HTTP book.pdf','sha256':before})
  with patch.object(library,'DATA',self.root):library.register(self.fileid)
  def post(path,body):return json.load(self.client.open(urllib.request.Request(self.base+path,json.dumps(body).encode(),{'Origin':self.base,'Content-Type':'application/json'})))
  body={'id':self.fileid,'anchor':{'scope':'pdf:1','start':0,'end':5,'quote':'Hello'},'color':'blue','note':'Заметка 📚'}
  mark=post('/api/reader/annotations',body)['marks'][0];identity={'id':self.fileid,'mark_id':mark['id']}
  self.assertEqual(post('/api/reader/annotations/remove',identity)['marks'],[]);self.assertEqual(post('/api/reader/annotations/restore',identity)['marks'],[mark])
  url=self.base+'/api/reader/annotations/export?id='+self.fileid;response=self.client.open(url);data=json.load(response)
  self.assertIn('attachment',response.headers['Content-Disposition']);self.assertIn('application/json',response.headers['Content-Type']);self.assertEqual(response.headers['Cache-Control'],'no-store');self.assertEqual(data['marks'],[mark]);self.assertEqual(data['books'][0]['sha256'],before)
  with self.assertRaises(urllib.error.HTTPError) as result:urllib.request.urlopen(url)
  self.assertEqual(result.exception.code,403);self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),before)
 def test_complete_download_and_head_and_range(self):
  url=self.base+'/api/download?id='+self.id;r=self.client.open(url);self.assertEqual(r.read(),self.data);self.assertIn('attachment',r.headers['Content-Disposition'])
  r=self.client.open(urllib.request.Request(url,method='HEAD'));self.assertEqual(r.read(),b'');self.assertEqual(int(r.headers['Content-Length']),len(self.data))
  r=self.client.open(urllib.request.Request(url,headers={'Range':'bytes=10-29'}));self.assertEqual(r.status,206);self.assertEqual(r.read(),self.data[10:30])
 def test_original_djvu_download_keeps_native_bytes_and_inline_keeps_pdf(self):
  import hashlib
  directory=jobs.file_dir(self.fileid);(directory/'original.pdf').unlink();native=b'AT&TFORM'+bytes(range(256));original=directory/'original.djvu';original.write_bytes(native)
  url=self.base+'/api/source?id='+self.fileid;response=self.client.open(url)
  self.assertEqual(hashlib.sha256(response.read()).digest(),hashlib.sha256(native).digest());self.assertEqual(response.headers['Content-Type'],'image/vnd.djvu');self.assertEqual(response.headers['Cache-Control'],'no-store')
  response=self.client.open(url+'&inline=1');self.assertEqual(response.read(),self.data);self.assertEqual(response.headers['Content-Type'],'application/pdf')
  response=self.client.open(urllib.request.Request(url,headers={'Range':'bytes=8-23'}));self.assertEqual(response.status,206);self.assertEqual(response.read(),native[8:24]);self.assertEqual(original.read_bytes(),native)
 def test_original_download_rejects_ambiguous_files_and_symlinks(self):
  directory=jobs.file_dir(self.fileid);url=self.base+'/api/source?id='+self.fileid
  other=directory/'original.txt';other.write_bytes(b'ambiguous')
  with self.assertRaises(urllib.error.HTTPError) as result:self.client.open(url)
  self.assertEqual(result.exception.code,400);other.unlink()
  original=directory/'original.pdf';original.unlink();original.symlink_to(jobs.job_dir(self.id)/'BookBridge.pdf')
  with self.assertRaises(urllib.error.HTTPError) as result:self.client.open(url)
  self.assertEqual(result.exception.code,400)
 def test_invalid_range_rejected(self):
  with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(urllib.request.Request(self.base+'/api/download?id='+self.id,headers={'Range':'bytes=9000-'}))
  self.assertEqual(error.exception.code,416)
 def test_theme_and_icon_follow_single_configuration(self):
  c=config();c['ui']['theme']['colors']['primary']='#087463'
  with patch.object(server,'config',return_value=c):
   response=self.client.open(self.base+'/theme.css');self.assertIn('text/css',response.headers['Content-Type']);self.assertIn('--color-primary: #087463;',response.read().decode())
   self.assertIn('#087463',self.client.open(self.base+'/icon.svg').read().decode())
 def test_state_and_reader_share_sheet_configuration(self):
  from bookbridge import settings
  c=config();c['ui']['breakpoints']['compact']=51.25;c['ui']['sheets']['labels']['resize']='Высота панели'
  with patch.object(server,'config',return_value=c),patch.object(settings,'config',return_value=c):
   state=json.load(self.client.open(self.base+'/api/state'))
   prefs=json.load(self.client.open(self.base+'/api/reader/preferences'))
  self.assertEqual(state['sheet_config'],prefs['sheets'])
  self.assertEqual(state['sheet_config']['breakpoint_rem'],51.25)
  self.assertEqual(state['sheet_config']['labels']['resize'],'Высота панели')
 def test_direct_local_save_works_without_browser_download(self):
  req=urllib.request.Request(self.base+'/api/save-local',json.dumps({'id':self.id}).encode(),{'Origin':self.base,'Content-Type':'application/json'})
  result=json.load(self.client.open(req));self.assertEqual(Path(result['path']).read_bytes(),self.data);self.assertTrue(Path(result['path']).is_relative_to(self.root));self.assertIn('Моя книга',result['filename'])
 def test_cross_origin_write_rejected(self):
  req=urllib.request.Request(self.base+'/api/save-local',json.dumps({'id':self.id}).encode(),{'Origin':'https://attacker.invalid','Content-Type':'application/json'})
  with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(req)
  self.assertEqual(error.exception.code,403)
 def test_private_document_requires_session(self):
  with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(self.base+'/api/download?id='+self.id)
  self.assertEqual(error.exception.code,403)
 def test_dns_rebinding_host_rejected(self):
  with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(urllib.request.Request(self.base+'/',headers={'Host':'attacker.invalid'}))
  self.assertEqual(error.exception.code,403)
 def test_reader_cannot_traverse_files(self):
  (self.root/'secret.txt').write_text('secret', encoding='utf-8')
  with self.assertRaises(urllib.error.HTTPError):self.client.open(self.base+'/reader/%2e%2e/%2e%2e/secret.txt')
 def test_upload_rejects_insufficient_disk_before_creating_file(self):
  from collections import namedtuple
  usage=namedtuple('Usage','total used free')(1000,900,100)
  req=urllib.request.Request(self.base+'/api/upload',b'abc',{'Origin':self.base,'X-Filename':'book.txt','Content-Type':'application/octet-stream'})
  with patch.object(server.shutil,'disk_usage',return_value=usage):
   with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(req)
   self.assertEqual(error.exception.code,400);self.assertIn('мест',json.loads(error.exception.read())['error'])
  self.assertFalse(server.UPLOAD_LOCK.locked())
 def test_upload_collision_does_not_remove_existing_directory(self):
  from types import SimpleNamespace
  directory=jobs.file_dir(self.fileid);original=directory/'original.txt';original.write_bytes(b'original preserved')
  req=urllib.request.Request(self.base+'/api/upload',b'abc',{'Origin':self.base,'X-Filename':'book.txt','Content-Type':'application/octet-stream'})
  with patch.object(server.uuid,'uuid4',return_value=SimpleNamespace(hex=self.fileid)):
   with self.assertRaises(urllib.error.HTTPError):self.client.open(req)
  self.assertEqual(original.read_bytes(),b'original preserved');self.assertFalse(server.UPLOAD_LOCK.locked())
 def test_repeated_upload_points_at_the_stored_book_and_leaves_no_folder(self):
  send=lambda:json.loads(self.client.open(urllib.request.Request(self.base+'/api/upload','Одна и та же книга.'.encode(),{'Origin':self.base,'X-Filename':'same.txt','Content-Type':'application/octet-stream'})).read())
  first=send()['id']
  for _ in range(100):
   if (jobs.file_dir(first)/'document.json').exists():break
   time.sleep(.05)
  library.register(first);folders=len(list((jobs.DATA/'files').iterdir()))
  self.assertEqual(send()['id'],first);self.assertEqual(len(list((jobs.DATA/'files').iterdir())),folders)
 def test_a_burst_of_connections_waits_in_the_configured_queue(self):
  listener=server.Listener(('127.0.0.1',0),server.Handler)
  try:self.assertEqual(listener.request_queue_size,config()['app']['request_queue'])
  finally:listener.server_close()
  self.assertGreaterEqual(config()['app']['request_queue'],64)
 def test_stalled_upload_times_out_and_releases_lock(self):
  c=config();c['app']['request_idle_timeout']=1
  with patch.object(server,'config',return_value=c):
   client=socket.create_connection(('127.0.0.1',self.http.server_port),timeout=4)
   headers=f'POST /api/upload HTTP/1.1\r\nHost: 127.0.0.1:{self.http.server_port}\r\nOrigin: {self.base}\r\nCookie: bb_session={server.TOKEN}\r\nX-Filename: stalled.txt\r\nContent-Length: 100\r\nConnection: close\r\n\r\nx'
   started=time.monotonic();client.sendall(headers.encode());data=client.recv(4096);client.close()
   self.assertLess(time.monotonic()-started,3.5);self.assertIn(b'400',data)
  self.assertFalse(server.UPLOAD_LOCK.locked())
 def test_auth_callback_success_returns_html_with_styles_and_viewport(self):
  with patch.object(auth,'callback',return_value=True),patch.object(auth,'status',return_value={}):
   r=self.client.open(self.base+'/auth/callback?code=x')
   body=r.read().decode()
   self.assertEqual(r.status,200);self.assertIn('text/html',r.headers['Content-Type'])
   self.assertIn('<meta name="viewport"',body);self.assertIn('/theme.css',body);self.assertIn('/style.css',body)
 def test_auth_callback_auth_error_escapes_message_and_uses_http_status(self):
  with patch.object(auth,'callback',side_effect=auth.AuthError('<bad>')),patch.object(auth,'status',return_value={'stage':'code_exchange','http':400}):
   with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(self.base+'/auth/callback?code=x')
   self.assertEqual(error.exception.code,400);body=error.exception.read().decode()
   self.assertIn('&lt;bad&gt;',body);self.assertNotIn('<bad>',body);self.assertIn('(HTTP 400)',body);self.assertIn('code_exchange',body)
 def test_auth_callback_unexpected_error_does_not_echo_secret(self):
  with patch.object(auth,'callback',side_effect=RuntimeError('SECRETMARK')):
   with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(self.base+'/auth/callback?code=x')
   self.assertEqual(error.exception.code,400);self.assertNotIn(b'SECRETMARK',error.exception.read())
 def test_auth_start_rejects_non_bool_fresh(self):
  req=urllib.request.Request(self.base+'/api/auth/start',json.dumps({'fresh':'yes'}).encode(),{'Origin':self.base,'Content-Type':'application/json'})
  with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(req)
  self.assertEqual(error.exception.code,400)
 def test_auth_start_forwards_bool_true_to_begin(self):
  with patch.object(auth,'begin',return_value='https://example.test/auth') as mock_begin:
   req=urllib.request.Request(self.base+'/api/auth/start',json.dumps({'fresh':True}).encode(),{'Origin':self.base,'Content-Type':'application/json'})
   result=json.load(self.client.open(req))
   self.assertEqual(result['url'],'https://example.test/auth');mock_begin.assert_called_once()
   args,kwargs=mock_begin.call_args;self.assertIs(kwargs.get('fresh'),True)
 def test_save_local_legacy_target_with_slashes_stays_under_root(self):
  job={'id':self.id,'state':'done','output':'BookBridge.pdf','name':'Моя книга.pdf','mode':'full','target':'ru/../../escape'}
  with jobs.connection() as db:db.execute('UPDATE jobs SET data=? WHERE id=?',(json.dumps(job),self.id))
  req=urllib.request.Request(self.base+'/api/save-local',json.dumps({'id':self.id}).encode(),{'Origin':self.base,'Content-Type':'application/json'})
  result=json.load(self.client.open(req));saved=Path(result['path']).resolve()
  self.assertTrue(saved.is_relative_to(self.root));self.assertEqual(saved.parent,self.root/config()['app'].get('exports_folder','Готовые документы'))
 def test_HEAD_auth_callback_never_invokes_auth_callback(self):
  with patch.object(auth,'callback') as mock:
   with self.assertRaises(urllib.error.HTTPError) as error:self.client.open(urllib.request.Request(self.base+'/auth/callback?code=x',method='HEAD'))
   self.assertEqual(error.exception.code,405);self.assertIn('GET',error.exception.headers['Allow']);self.assertEqual(error.exception.read(),b'')
   mock.assert_not_called()

if __name__=='__main__':unittest.main()
