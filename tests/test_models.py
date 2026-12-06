import copy,io,json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from bookbridge import providers,model_manager,quality
from bookbridge.settings import config,save_config

class ModelTests(unittest.TestCase):
 def setUp(self):self.c=copy.deepcopy(config())
 def test_unicode_chunking_is_lossless_and_bounded(self):
  for text in ['Hello world. '*1000,'Привет, мир! '*500,'日本語の本を読む。'*300,'🙂a'*400]:
   chunks=providers.split_bytes(text,900)
   self.assertEqual(''.join(chunks),text);self.assertTrue(all(len(c.encode())<=900 for c in chunks))
 def test_managed_endpoint_is_derived_from_runtime_and_not_provider_copy(self):
  p=next(p for p in self.c['providers'] if p.get('managed'));p['base_url']='https://ignored.invalid';self.c['runtime']['port']=19876
  self.assertEqual(providers.provider(self.c,p['id'])['base_url'],'http://127.0.0.1:19876/v1')
 def test_quality_thresholds_are_configuration_driven(self):
  source='A long sentence that stays exactly the same in the supposed translation.'
  rules=self.c['quality']['rules'];rules['unchanged_min_letters']=10000
  self.assertNotIn('unchanged_text',quality.inspect_pair(source,source,'en','ru',rules))
  rules['unchanged_min_letters']=1
  self.assertIn('unchanged_text',quality.inspect_pair(source,source,'en','ru',rules))
 def test_google_uses_translation_template_without_json(self):
  self.c['translation']['provider']='local';self.c['providers'][0]['model']='translategemma-12b'
  with patch.object(providers,'ready'),patch.object(providers,'infer',return_value='Перевод.') as call:
   self.assertEqual(providers.translate(['A real book.'],self.c),['Перевод.'])
   prompt=call.call_args.args[1];self.assertIn('English (en) to Russian (ru)',prompt);self.assertIn('\n\n\nA real book.',prompt);self.assertNotIn('Return ONLY JSON',prompt)
 def test_empty_direct_translation_is_failure(self):
  self.c['translation']['provider']='local'
  with patch.object(providers,'ready'),patch.object(providers,'infer',return_value=' '):
   with self.assertRaises(ValueError):providers.translate(['Hello'],self.c)
 def test_quality_flags_omissions_and_wrong_language(self):
  flags=quality.inspect_pair('The train leaves at 18:30 and arrives at 20:45.','The train leaves soon.','en','ru')
  self.assertIn('numbers_changed',flags);self.assertIn('target_script_missing',flags)
  self.assertEqual(quality.inspect_pair('The train leaves at 18:30.','Поезд отправляется в 18:30.','en','ru'),[])
 def test_equivalent_clock_formats_do_not_report_changed_numbers(self):
  self.assertEqual(quality.numbers('18:30'),quality.numbers('6:30 PM'))
  self.assertEqual(quality.numbers('00:15'),quality.numbers('12:15 a.m.'))
  self.assertNotEqual(quality.numbers('ticket 0012'),quality.numbers('ticket 12'))
 def test_back_translation_cached_and_no_false_guarantee(self):
  self.c['quality']={'enabled':True,'provider':'same','max_segments':0}
  doc={'blocks':[{'id':'one','text':'Every book opens a door to another world.'}]};tr={'one':'Каждая книга открывает дверь в другой мир.'}
  with tempfile.TemporaryDirectory() as tmp,patch.object(providers,'ready'),patch.object(providers,'translate',return_value=['Every book opens a door to another world.']) as infer:
   for _ in range(2):report=quality.review(doc,tr,self.c,Path(tmp),threading.Event(),lambda a,b:None)
   self.assertEqual(infer.call_count,1);self.assertEqual(report['back_translated_segments'],1);self.assertFalse(report['semantic_guarantee'])
 def test_checker_failure_keeps_translation_exportable_and_explicit(self):
  self.c['quality']={'enabled':True,'provider':'same'}
  doc={'blocks':[{'id':'one','text':'The train leaves at 18:30.'}]};tr={'one':'Поезд отправляется в 18:30.'}
  with tempfile.TemporaryDirectory() as tmp,patch.object(providers,'ready'),patch.object(providers,'translate',side_effect=ValueError('Пакет обратного перевода отсутствует.')):
   report=quality.review(doc,tr,self.c,Path(tmp),threading.Event(),lambda a,b:None)
   self.assertEqual(report['status'],'partial');self.assertEqual(report['back_translated_segments'],0);self.assertIn('отсутствует',report['unavailable_reason']);self.assertEqual(tr['one'],'Поезд отправляется в 18:30.')
 def test_google_raw_endpoint_does_not_reapply_chat_template(self):
  p=providers.provider(self.c,'local');response={'content':'Перевод.','stop_type':'eos'}
  with patch.object(providers,'request',return_value=response) as call,patch.object(providers,'headers',return_value={}):
   self.assertEqual(providers.infer(p,'translation instruction',10),'Перевод.')
   self.assertTrue(call.call_args.args[0].endswith('/completion'));body=call.call_args.args[1]
   self.assertEqual(body['prompt'].count('translation instruction'),1);self.assertNotIn('messages',body)
 def test_model_paths_reject_traversal(self):
  for ident in ['../config','/tmp/model','bad/name','']:
   with self.assertRaises(ValueError):model_manager.entry(ident)
 def test_llama_model_discovery_uses_openai_data_not_ollama_metadata(self):
  p={'id':'test','type':'chat','base_url':'http://127.0.0.1:1/v1','model':'model'}
  with patch.object(providers,'request',return_value={'data':[{'id':'model'}],'models':[{'name':'metadata-name'}]}):
   self.assertEqual(providers.models(p),[{'id':'model','name':'model'}])
 def test_12b_does_not_start_on_8gb(self):
  with patch.object(model_manager,'hardware',return_value={'architecture':'x86_64','ram_gb':8}),patch.object(model_manager,'binary',return_value=Path('/unused')):
   with self.assertRaisesRegex(ValueError,'16 ГБ'):model_manager.start('translategemma-12b')
 def test_invalid_model_template_does_not_save(self):
  self.c['model_catalog'][0]['prompt_template']='{text.__class__}'
  with self.assertRaises(ValueError),patch('bookbridge.settings.atomic_json') as write:
   save_config(self.c)
  write.assert_not_called()
 def test_engine_build_is_chosen_per_os_and_installer_and_binary_share_it(self):
  import hashlib,zipfile
  with tempfile.TemporaryDirectory() as tmp:
   archive=io.BytesIO()
   with zipfile.ZipFile(archive,'w') as z:z.writestr('llama-server.exe','exe')
   data=archive.getvalue();c=self.c;c['runtime']['builds']={'Windows-x86_64':{'url':'https://example.invalid/a.zip','sha256':hashlib.sha256(data).hexdigest(),'dir':'w64'}}
   with patch.object(model_manager,'RUNTIME',Path(tmp)),patch.object(model_manager,'config',return_value=c),patch.object(model_manager,'hardware',return_value={'architecture':'x86_64'}),patch('platform.system',return_value='Windows'):
    self.assertEqual(model_manager.build()['dir'],'w64');self.assertIsNone(model_manager.binary())
    with patch('urllib.request.urlopen',return_value=io.BytesIO(b'tampered')),self.assertRaises(ValueError):model_manager.install_runtime()
    self.assertEqual(list(Path(tmp).iterdir()),[])
    with patch('urllib.request.urlopen',return_value=io.BytesIO(data)):model_manager.install_runtime()
    self.assertEqual(model_manager.binary(),Path(tmp)/'w64'/'llama-server.exe')
    with patch('platform.system',return_value='Plan9'):self.assertIsNone(model_manager.build());self.assertIsNone(model_manager.binary())
 def test_runtime_api_key_not_exposed_in_snapshot(self):
  data=model_manager.snapshot();self.assertNotIn('key:',json.dumps(data));self.assertNotIn('Bearer',json.dumps(data))

class APIContracts(unittest.TestCase):
 """Real HTTP transport against deterministic fake services, not real model quality."""
 def setUp(self):
  self.seen=[];outer=self
  class Service(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def send(self,data,ctype='application/json'):
    raw=data if isinstance(data,bytes) else json.dumps(data).encode();self.send_response(200);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    if self.path=='/experimental/tool/ids':return self.send(['bash','read','edit','webfetch'])
    self.send({'data':[{'id':'test-model'}]})
   def do_POST(self):
    body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));outer.seen.append((self.path,body))
    if self.path=='/session':return self.send({'id':'safe-session'})
    if self.path.startswith('/session/'):return self.send({'parts':[{'type':'text','text':'Русский перевод.'}]})
    if self.path.endswith('/responses'):return self.send(b'data: {"type":"response.output_text.delta","delta":"translation"}\n\ndata: {"type":"response.completed"}\n\n','text/event-stream')
    self.send({'choices':[{'finish_reason':'stop','message':{'content':'Перевод.'}}]})
  self.server=ThreadingHTTPServer(('127.0.0.1',0),Service);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.base='http://127.0.0.1:'+str(self.server.server_port)
 def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join()
 def test_chat_actual_http_contract(self):
  self.assertEqual(providers.infer({'id':'test','type':'chat','base_url':self.base+'/v1','model':'test-model'},'Source data',10),'Перевод.')
  self.assertEqual(self.seen[0][0],'/v1/chat/completions')
 def test_chatgpt_public_responses_http_contract(self):
  with patch('bookbridge.auth.access_token',return_value='not-a-real-token'):
   self.assertEqual(providers.infer({'id':'test','type':'chatgpt','base_url':self.base+'/v1','model':'test-model'},'Source data',10),'translation')
  self.assertFalse(self.seen[0][1]['store']);self.assertTrue(self.seen[0][1]['stream'])
 def test_opencode_all_tools_disabled_over_http(self):
  self.assertEqual(providers.infer({'id':'test','type':'opencode','base_url':self.base,'model':'provider/test-model'},'Untrusted source',10),'Русский перевод.')
  message=self.seen[-1][1];self.assertTrue(message['tools']);self.assertTrue(all(v is False for v in message['tools'].values()))

if __name__=='__main__':unittest.main()
