import concurrent.futures,json,sqlite3,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from bookbridge import jobs,library,settings

class OrderedLocations(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.stack=[]
  for module,key,value in [(jobs,'DATA',self.root),(jobs,'DB',self.root/'library.sqlite3'),(library,'DATA',self.root)]:
   p=patch.object(module,key,value);p.start();self.stack.append(p)
  jobs.init();library.init();self.id=uuid.uuid4().hex;folder=jobs.file_dir(self.id);folder.mkdir(parents=True);self.original=folder/'original.txt';self.original.write_text('Настоящая тестовая книга.\nOriginal bytes stay intact.', encoding='utf-8');self.sha=settings.file_sha256(self.original)
  settings.atomic_json(folder/'meta.json',{'id':self.id,'name':'Book.txt','format':'txt','state':'ready','pages':0,'characters':50});settings.atomic_json(folder/'document.json',{'path':str(self.original),'title':'Book','blocks':[]});library.register(self.id)
 def tearDown(self):
  self.assertEqual(settings.file_sha256(self.original),self.sha)
  for p in reversed(self.stack):p.stop()
  self.tmp.cleanup()
 def body(self,seq=1,writer='a'*32,value=None):return {'id':self.id,'location':{'type':'epub_cfi','value':value or f'epubcfi(/6/{seq})'},'writer':writer,'seq':seq}
 def test_newer_write_wins_reversed_delivery_and_repeat_does_not_change_opened(self):
  latest=library.save_location(self.body(2));before=latest['opened'];stale=library.save_location(self.body(1));self.assertEqual(stale['location'],latest['location']);self.assertFalse(stale['write']['applied']);self.assertEqual(stale['write']['seq'],2);self.assertEqual(stale['opened'],before)
  duplicate=library.save_location(self.body(2));self.assertFalse(duplicate['write']['applied']);self.assertEqual(duplicate['opened'],before)
 def test_writer_watermark_survives_another_window_and_receipt_is_unambiguous(self):
  a=library.save_location(self.body(2));b=library.save_location(self.body(1,'b'*32,'epubcfi(/6/20)'))
  for seq in (1,2):
   result=library.save_location(self.body(seq));self.assertEqual(result['location'],b['location']);self.assertEqual(result['write']['location'],a['location']);self.assertEqual(result['opened'],b['opened'])
  with self.assertRaises(ValueError):library.save_location(self.body(2,value='epubcfi(/6/44)'))
  self.assertEqual(library.get_book(self.id)['location'],b['location'])
 def test_concurrent_arrivals_keep_highest_sequence(self):
  with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda seq:library.save_location(self.body(seq)),reversed(range(1,21))))
  self.assertEqual(library.get_book(self.id)['location']['value'],'epubcfi(/6/20)')
 def test_legacy_clients_remain_compatible_and_cannot_reset_order_watermarks(self):
  library.save_location(self.body(2));legacy={'id':self.id,'location':{'type':'epub_cfi','value':'epubcfi(/6/30)'}};response=library.save_location(legacy);self.assertNotIn('write',response);self.assertEqual(library.save_location(self.body(1))['location'],legacy['location'])
 def test_rejects_incomplete_ambiguous_and_invalid_requests(self):
  bad=[{**self.body(),'extra':True},{k:v for k,v in self.body().items() if k!='seq'},self.body(True),self.body(0),self.body(1.5),self.body(2**53),self.body(writer='A'*32),self.body(writer=None),self.body(value='not-a-cfi'),self.body(value='epubcfi(/6/\x7f)'),{**self.body(),'writer':None,'seq':None}]
  for body in bad:
   with self.subTest(body_keys=sorted(body)),self.assertRaises(ValueError):library.save_location(body)
  self.assertIsNone(library.get_book(self.id)['location'])
 def test_book_and_receipt_commit_atomically(self):
  old=library.save_location(self.body(1))['location']
  with jobs.connection() as db:db.execute("CREATE TRIGGER fail_receipt BEFORE INSERT ON location_writers BEGIN SELECT RAISE(ABORT,'fixture'); END")
  with self.assertRaises(sqlite3.IntegrityError):library.save_location(self.body(2))
  self.assertEqual(library.get_book(self.id)['location'],old)
  with jobs.connection() as db:self.assertEqual(db.execute('SELECT seq FROM location_writers').fetchone()['seq'],1)
 def test_corrupt_receipt_is_visible_failure_not_empty_success(self):
  library.save_location(self.body(2))
  with jobs.connection() as db:db.execute("UPDATE location_writers SET data='broken'")
  with self.assertLogs(level='WARNING'),self.assertRaises(ValueError):library.save_location(self.body(1))
