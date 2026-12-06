import copy,json,tempfile,threading,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from bookbridge import jobs,library,library_results,settings

class LibraryResultTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve();self.c=settings.config();self.c['app']['min_free_disk_mb']=64
  self.patches=[patch.object(jobs,'DATA',self.root),patch.object(jobs,'DB',self.root/'library.sqlite3'),patch.object(library,'DATA',self.root),patch.object(library_results,'config',lambda:copy.deepcopy(self.c))]
  for p in self.patches:p.start()
  jobs.init();library.init();self.source=self.make_source('Original source.');self.original=jobs.original(self.source);self.original_bytes=self.original.read_bytes()
 def tearDown(self):
  next(p for p in self.c['plugins']['builtins'] if p['id']=='library_results')['enabled']=False
  self.wait_imports()
  for p in reversed(self.patches):p.stop()
  self.temp.cleanup()
 def wait_imports(self):
  deadline=time.monotonic()+10
  while time.monotonic()<deadline:
   thread=library_results._THREAD
   if thread is None:return
   thread.join(.05)
  self.fail('Do not restore real DATA while a fixture worker is still alive')
 def make_source(self,text):
  identity=uuid.uuid4().hex;folder=jobs.file_dir(identity);folder.mkdir(parents=True);p=folder/'original.txt';p.write_text(text, encoding='utf-8');jobs.analyse(identity,p,'Original.txt');return library.register(identity)['id']
 def make_job(self,text='Переведённый текст.',source=None,mode='full'):
  identity=uuid.uuid4().hex;folder=jobs.job_dir(identity);folder.mkdir(parents=True);p=folder/'BookBridge.txt';p.write_text(text, encoding='utf-8')
  data={'id':identity,'file_id':source or self.source,'state':'done','name':'Original.txt','format':'txt','mode':mode,'output':p.name,'source':'en','target':'ru','provider':'fixture','provider_label':'Test provider','settings':{'providers':[{'id':'fixture','model':'configured-model','api_key':'must-never-export'}]},'created':time.time(),'updated':time.time(),'report':{'warnings':[]}}
  with jobs.connection() as db:db.execute('INSERT INTO jobs VALUES(?,?)',(identity,json.dumps(data)))
  return identity,p
 def test_auto_adapter_copies_exact_bytes_and_exposes_only_provenance(self):
  identity,result=self.make_job();book=library_results.register(identity);self.assertEqual(book['origin'],'output');self.assertEqual(book['title'],library.get_book(self.source)['title']);self.assertEqual(jobs.original(book['id']).read_bytes(),result.read_bytes());self.assertEqual(self.original.read_bytes(),self.original_bytes)
  data=book['outputs'][0];self.assertEqual(data['job_id'],identity);self.assertEqual(data['source_book_id'],self.source);self.assertEqual(data['configured_model'],'configured-model');self.assertNotIn('must-never-export',json.dumps(book));self.assertNotIn('api_key',json.dumps(book));self.assertEqual(jobs.getjob(identity)['library_book_id'],book['id'])
  self.assertEqual(jobs.getfile(book['id'])['warnings'],[])
 def test_retry_duplicate_jobs_and_modified_version_do_not_duplicate_or_overwrite(self):
  identity,result=self.make_job();book=library_results.register(identity);library.update_details(book['id'],'Edited','Author');library.set_trashed(book['id'],True)
  again=library_results.register(identity);self.assertEqual(again['id'],book['id']);self.assertEqual(again['title'],'Edited');self.assertTrue(again['trashed']);self.assertEqual(len(again['outputs']),1);self.assertEqual(jobs.getjob(identity)['library_state'],'trashed')
  other,_=self.make_job();self.assertEqual(library_results.register(other)['id'],book['id']);self.assertEqual(len(library.get_book(book['id'])['outputs']),2)
  old=jobs.original(book['id']).read_bytes();result.write_text('A different result version.', encoding='utf-8');new=library_results.register(identity);self.assertNotEqual(new['id'],book['id']);self.assertEqual(jobs.original(book['id']).read_bytes(),old)
 def test_identical_conversion_keeps_source_book_role_and_only_links_result(self):
  identity,_=self.make_job(self.original_bytes.decode(),mode='convert');book=library_results.register(identity);self.assertEqual(book['id'],self.source);self.assertEqual(book['origin'],'source');self.assertEqual(len(library.list_books()['books']),1);self.assertEqual(book['outputs'][0]['mode'],'convert')
 def test_duplicate_uploaded_source_resolves_the_canonical_original(self):
  duplicate=uuid.uuid4().hex;folder=jobs.file_dir(duplicate);folder.mkdir(parents=True);p=folder/'original.txt';p.write_bytes(self.original_bytes);jobs.analyse(duplicate,p,'Duplicate.txt')
  library.update_details(self.source,'Original title','Original author');identity,_=self.make_job(source=duplicate);book=library_results.register(identity);self.assertEqual(book['outputs'][0]['source_file_id'],duplicate);self.assertEqual(book['outputs'][0]['source_book_id'],self.source);self.assertEqual(book['title'],'Original title');self.assertEqual(book['author'],'Original author')
 def test_disabled_plugin_preserves_library_and_reports_no_success(self):
  identity,_=self.make_job();next(p for p in self.c['plugins']['builtins'] if p['id']=='library_results')['enabled']=False
  with self.assertRaises(ValueError):library_results.register(identity)
  library_results.after_job(identity);self.assertEqual(len(library.list_books()['books']),1);self.assertNotIn('library_book_id',jobs.getjob(identity))
 def test_export_remains_done_when_copy_fails_and_successful_retry_clears_warning(self):
  identity,_=self.make_job()
  with patch.object(library_results,'_copy',side_effect=OSError('private error detail')):library_results.after_job(identity)
  job=jobs.getjob(identity);self.assertEqual(job['state'],'done');self.assertTrue(job['library_error']);self.assertIn(self.c['ui']['copy']['error_result_library'],job['report']['warnings']);self.assertNotIn('private error detail',json.dumps(job))
  library_results.register(identity);job=jobs.getjob(identity);self.assertIsNone(job['library_error']);self.assertNotIn(self.c['ui']['copy']['error_result_library'],job['report']['warnings'])
 def test_source_and_lock_symlinks_and_unready_jobs_are_rejected(self):
  identity,result=self.make_job();saved=result.read_bytes();outside=self.root/'outside.txt';outside.write_text('do not change', encoding='utf-8');result.unlink();result.symlink_to(outside)
  with self.assertRaises(ValueError):library_results.register(identity)
  result.unlink();result.write_bytes(saved);lock=self.root/'library-results.lock';lock.unlink(missing_ok=True);lock.symlink_to(outside)
  with self.assertRaises(OSError):library_results.register(identity)
  lock.unlink();jobs.update(identity,state='exporting')
  with self.assertRaises(ValueError):library_results.register(identity)
  self.assertEqual(outside.read_text(encoding='utf-8'),'do not change');self.assertEqual(len(library.list_books()['books']),1)
 def test_interrupted_copy_is_not_imported_as_an_original_and_can_resume(self):
  identity,_=self.make_job()
  with patch.object(library_results.library,'register',side_effect=RuntimeError('interrupted')):
   with self.assertRaises(RuntimeError):library_results.register(identity)
  self.assertEqual(library.backfill(),{'added':0,'failed':0});self.assertEqual(len(library.list_books()['books']),1)
  book=library_results.register(identity);self.assertEqual(book['origin'],'output');self.assertTrue((jobs.file_dir(book['id'])/jobs.RESULT_MARKER).is_file())
 def test_disk_reserve_failure_is_visible_and_does_not_modify_source(self):
  identity,_=self.make_job()
  with patch.object(jobs.shutil,'disk_usage',return_value=type('Usage',(),{'free':0})()):
   with self.assertRaises(ValueError):library_results.register(identity)
  self.assertEqual(self.original.read_bytes(),self.original_bytes);self.assertEqual(len(library.list_books()['books']),1)
 def test_corrupt_provenance_is_not_silently_returned_as_empty(self):
  identity,_=self.make_job();book=library_results.register(identity)
  with jobs.connection() as db:db.execute('UPDATE book_outputs SET data=? WHERE file_id=?',('{bad',book['id']))
  with self.assertLogs(level='WARNING'),self.assertRaises(ValueError):library.get_book(book['id'])
 def test_background_rescan_and_off_on_preserve_idempotency(self):
  self.make_job('First result.');self.make_job('Second result.');library_results.start_backfill();library_results.start_backfill()
  self.wait_imports()
  self.assertIsNone(library_results._THREAD);self.assertEqual(library_results.status()['failed'],0);self.assertEqual(len(library.list_books()['books']),3)
  row=next(p for p in self.c['plugins']['builtins'] if p['id']=='library_results');row['enabled']=False;library_results.start_backfill();self.assertIsNone(library_results._THREAD);row['enabled']=True;library_results.start_backfill()
  self.wait_imports()
  self.assertEqual(len(library.list_books()['books']),3)
 def test_generic_job_hook_and_its_failure_boundary(self):
  from bookbridge import extensions
  identity,_=self.make_job()
  with patch.object(extensions,'config',lambda:copy.deepcopy(self.c)):
   self.assertEqual(extensions.notify('job_done',identity),[]);self.assertTrue(jobs.getjob(identity)['library_book_id'])
   with patch.object(library_results,'after_job',side_effect=RuntimeError('private detail')),self.assertLogs(level='WARNING'):
    self.assertEqual(extensions.notify('job_done',identity),['library_results'])
   row=next(p for p in extensions.catalog(self.c)['extensions'] if p['id']=='library_results');self.assertEqual(row['runtime_error']['type'],'RuntimeError');self.assertNotIn('private detail',json.dumps(row))
   extensions.notify('job_done',identity)
   bad=copy.deepcopy(self.c);next(p for p in bad['plugins']['builtins'] if p['id']=='library_results')['hooks']['startup']='register'
   with self.assertRaises(ValueError):extensions.validate(bad)
