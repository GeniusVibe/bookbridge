import copy,json,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from bookbridge import jobs,reader_state,reader_books
from bookbridge.settings import atomic_json,config,file_sha256

class ReaderStateTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.c=config();self.source=uuid.uuid4().hex;self.other=uuid.uuid4().hex;self.writer='1'*32
  self.patches=[patch.object(jobs,'DATA',self.root),patch.object(jobs,'DB',self.root/'books.sqlite3'),patch.object(reader_state,'DATA',self.root),patch.object(reader_state,'config',lambda:copy.deepcopy(self.c))]
  for p in self.patches:p.start()
  jobs.init();self.make_source(self.source,'txt');self.make_source(self.other,'pdf')
  self.prepared=self.root/'prepared.epub';self.prepared.write_bytes(b'prepared immutable EPUB');self.vendor=self.root/'vendor.js';self.vendor.write_text('vendor version1', encoding='utf-8')
  self.patches.extend([patch.object(reader_books,'prepare',return_value=self.prepared),patch.object(reader_state.extensions,'asset',return_value=self.vendor)])
  for p in self.patches[-2:]:p.start()
 def tearDown(self):
  for p in reversed(self.patches):p.stop()
  self.temp.cleanup()
 def make_source(self,identity,fmt):
  folder=jobs.file_dir(identity);folder.mkdir(parents=True);original=folder/('original.'+fmt);original.write_bytes(b'untouched original')
  atomic_json(folder/'meta.json',{'id':identity,'name':'fixture.'+fmt,'format':fmt,'state':'ready','pages':3});atomic_json(folder/'document.json',{'path':str(original),'format':fmt,'blocks':[]})
 def save(self,value,seq=1,writer=None,identity=None,engine='epub',kind='source'):
  return reader_state.save_state({'kind':kind,'id':identity or self.source,'engine':engine,'writer':writer or self.writer,'seq':seq,'changes':{'font_size' if engine=='epub' else 'scale':value}})
 def test_per_book_defaults_persistence_and_reset(self):
  original=jobs.original(self.source);before=file_sha256(original);cfg=copy.deepcopy(self.c)
  self.assertEqual(reader_state.get_state('source',self.source,'epub')['settings']['font_size'],self.c['ui']['reader']['epub']['font_default'])
  self.assertEqual(self.save(24)['settings'],{'paper':self.c['ui']['reader']['paper']['default'],'font_size':24,'zoom':1});self.assertEqual(reader_state.get_state('source',self.source,'epub')['overrides'],['font_size'])
  self.assertEqual(self.save('page-width',identity=self.other,engine='pdf')['settings'],{'paper':self.c['ui']['reader']['paper']['default_fixed'],'scale':'page-width'})
  self.assertEqual(self.save(None,seq=2)['overrides'],[]);self.assertEqual(file_sha256(original),before);self.assertEqual(self.c,cfg)
 def test_pdf_defaults_follow_the_same_configured_fit_policy(self):
  self.c['ui']['reader']['default_mode']='horizontal';self.c['ui']['reader']['navigation']['pdf_fit_by_mode']['horizontal']='page-width'
  self.assertEqual(reader_state.get_state('source',self.other,'pdf')['settings']['scale'],'page-width')
  self.c['ui']['reader']['navigation']['pdf_fit_by_mode']['horizontal']='page-fit'
  self.assertEqual(reader_state.get_state('source',self.other,'pdf')['settings']['scale'],'page-fit')
 def test_late_same_writer_ignored_new_writer_can_start_at_one(self):
  self.save(26,seq=90);self.assertEqual(self.save(18,seq=1)['settings']['font_size'],26)
  self.assertEqual(self.save(20,seq=1,writer='2'*32)['settings']['font_size'],20)
  self.save(None,seq=2,writer='2'*32);self.assertEqual(self.save(28,seq=1,writer='2'*32)['overrides'],[])
 def test_scope_validation_and_pdf_djvu(self):
  bad=[('source',self.other,'epub'),('output',self.source,'epub'),('source','../bad','pdf'),('unknown',self.source,'epub'),('source',self.source,None)]
  for args in bad:
   with self.subTest(args=args),self.assertRaises(ValueError):reader_state.get_state(*args)
  identity=uuid.uuid4().hex;self.make_source(identity,'djvu');self.assertEqual(self.save(1.25,identity=identity,engine='pdf')['settings'],{'paper':self.c['ui']['reader']['paper']['default_fixed'],'scale':1.25})
  folder=jobs.job_dir(self.source);folder.mkdir(parents=True)
  with jobs.connection() as db:db.execute('INSERT INTO jobs VALUES(?,?)',(self.source,json.dumps({'id':self.source,'state':'done','format':'txt'})))
  self.save(24);self.save(30,kind='output');self.assertEqual(reader_state.get_state('source',self.source,'epub')['settings'],{'paper':self.c['ui']['reader']['paper']['default'],'font_size':24,'zoom':1});self.assertEqual(reader_state.get_state('output',self.source,'epub')['settings'],{'paper':self.c['ui']['reader']['paper']['default'],'font_size':30,'zoom':1})
 def test_invalid_values_and_disabled_engine(self):
  for value in [True,18.5,1,1000,'24',{},[]]:
   with self.subTest(value=value),self.assertRaises(ValueError):self.save(value)
  for value in [True,float('nan'),float('inf'),0,'untrusted']:
   with self.subTest(value=value),self.assertRaises(ValueError):self.save(value,identity=self.other,engine='pdf')
  for seq in [True,0,-1,2**53]:
   with self.subTest(seq=seq),self.assertRaises(ValueError):self.save(24,seq=seq)
  self.c['ui']['reader']['engines'][1]['enabled']=False
  with self.assertRaises(ValueError):self.save(24)
 def test_stored_corruption_and_config_changes_use_defaults_with_warning(self):
  self.save(24)
  with jobs.connection() as db:db.execute('UPDATE reader_state SET data=?',('{bad',))
  with self.assertLogs(level='WARNING'):data=reader_state.get_state('source',self.source,'epub')
  self.assertTrue(data['warning']);self.assertEqual(data['overrides'],[])
  self.save(24,seq=2);self.c['ui']['reader']['epub'].update(font_min=26,font_default=28)
  with self.assertLogs(level='WARNING'):data=reader_state.get_state('source',self.source,'epub')
  self.assertEqual(data['settings'],{'paper':self.c['ui']['reader']['paper']['default'],'font_size':28,'zoom':1})
 def test_index_roundtrip_content_vendor_and_stride_invalidation(self):
  cache=reader_state.get_index('source',self.source);self.assertIsNone(cache['locations']);locations=['epubcfi(/6/2!/4/1:0)','epubcfi(/6/2!/4/1:12)']
  body={'kind':'source','id':self.source,'key':cache['key'],'locations':locations};reader_state.save_index(body);self.assertEqual(reader_state.get_index('source',self.source)['locations'],locations)
  self.vendor.write_text('vendor version2', encoding='utf-8')
  with self.assertLogs(level='WARNING'):fresh=reader_state.get_index('source',self.source)
  self.assertNotEqual(fresh['key'],cache['key']);self.assertIsNone(fresh['locations'])
  with self.assertRaises(ValueError):reader_state.save_index(body)
  before=fresh['key'];self.c['ui']['reader']['navigation']['location_chars']+=1
  with self.assertLogs(level='WARNING'):fresh=reader_state.get_index('source',self.source)
  self.assertNotEqual(fresh['key'],before);before=fresh['key'];self.prepared.write_bytes(b'new prepared content')
  with self.assertLogs(level='WARNING'):fresh=reader_state.get_index('source',self.source)
  self.assertNotEqual(fresh['key'],before)
 def test_index_corruption_limits_and_symlinks(self):
  key=reader_state.get_index('source',self.source)['key'];target=self.root/'reader-index/source'/f'{self.source}.json';target.write_text('{bad', encoding='utf-8')
  with self.assertLogs(level='WARNING'):self.assertIsNone(reader_state.get_index('source',self.source)['locations'])
  for locations in [[],['text'],['epubcfi(\n)'],['epubcfi('+'a'*3000+')']]:
   with self.subTest(locations=locations),self.assertRaises(ValueError):reader_state.save_index({'kind':'source','id':self.source,'key':key,'locations':locations})
  outside=self.root/'outside';outside.write_text('preserved', encoding='utf-8');target.unlink();target.symlink_to(outside)
  with self.assertRaises(ValueError):reader_state.get_index('source',self.source)
  self.assertEqual(outside.read_text(encoding='utf-8'),'preserved');target.unlink();target.with_suffix('.json.tmp').symlink_to(outside)
  with self.assertRaises(ValueError):reader_state.save_index({'kind':'source','id':self.source,'key':key,'locations':['epubcfi(/6/2)']})
  self.assertEqual(outside.read_text(encoding='utf-8'),'preserved')
 def test_cache_directory_symlinks_and_unicode_byte_budget(self):
  key=reader_state.get_index('source',self.source)['key'];self.c['ui']['reader']['navigation']['index_cache_max_bytes']=1024
  value='epubcfi(/6/2!['+'Ж'*200+'])'
  with self.assertRaises(ValueError):reader_state.save_index({'kind':'source','id':self.source,'key':key,'locations':[value]*3})
  base=self.root/'reader-index';folder=base/'source';folder.rmdir();outside=self.root/'external';outside.mkdir();folder.symlink_to(outside,target_is_directory=True)
  with self.assertRaises(ValueError):reader_state.get_index('source',self.source)
  self.assertEqual(list(outside.iterdir()),[]);folder.unlink();base.rmdir();base.symlink_to(outside,target_is_directory=True)
  with self.assertRaises(ValueError):reader_state.get_index('source',self.source)
  self.assertEqual(list(outside.iterdir()),[])
 def test_new_writer_may_arrive_out_of_order_and_reload_never_locks_out(self):
  self.save(26,seq=2);self.assertEqual(self.save(20,seq=1)['settings']['font_size'],26)
  self.save(30,seq=2**53-1);self.assertEqual(self.save(22,seq=1,writer='3'*32)['settings']['font_size'],22)
 def test_paper_override_merges_and_resets_fields_without_mutating_original(self):
  before=file_sha256(jobs.original(self.source));self.save(24)
  body={'kind':'source','id':self.source,'engine':'epub','writer':self.writer,'seq':2,'changes':{'paper':'a4'}}
  result=reader_state.save_state(body);self.assertEqual(result['settings'],{'paper':'a4','font_size':24,'zoom':1});self.assertEqual(set(result['overrides']),{'paper','font_size'})
  body.update(seq=3,changes={'font_size':None});result=reader_state.save_state(body);self.assertEqual(result['settings']['paper'],'a4');self.assertEqual(result['overrides'],['paper'])
  body.update(seq=4,changes={'paper':None});self.assertEqual(reader_state.save_state(body)['overrides'],[])
  for value in ('unknown',{},True,12):
   body.update(seq=5,changes={'paper':value})
   with self.subTest(value=value),self.assertRaises(ValueError):reader_state.save_state(body)
  self.assertEqual(file_sha256(jobs.original(self.source)),before)
 def change(self,changes,seq=1,engine='epub',identity=None,writer=None):
  return reader_state.save_state({'kind':'source','id':identity or (self.source if engine=='epub' else self.other),'engine':engine,'writer':writer or self.writer,'seq':seq,'changes':changes})
 def test_zoom_is_an_epub_setting_validated_against_the_configured_range(self):
  Z=self.c['ui']['reader']['zoom'];self.assertEqual(reader_state.get_state('source',self.source,'epub')['settings']['zoom'],1);self.assertNotIn('zoom',reader_state.get_state('source',self.other,'pdf')['settings'])
  seq=0
  for value in (1.5,Z['min'],Z['max'],2,1):
   seq+=1;result=self.change({'zoom':value},seq=seq);self.assertEqual(result['settings']['zoom'],value);self.assertEqual(result['overrides'],['zoom'])
  seq+=1;self.assertEqual(self.change({'zoom':None},seq=seq)['overrides'],[]);self.assertEqual(reader_state.get_state('source',self.source,'epub')['settings']['zoom'],1)
  self.change({'zoom':2},seq=seq+1);seq+=1;before=reader_state.get_state('source',self.source,'epub')
  for value in (Z['min']/2,Z['max']+.01,0,-1,True,False,'2',float('nan'),float('inf'),[],{}):
   seq+=1
   with self.subTest(value=value),self.assertRaises(ValueError):self.change({'zoom':value},seq=seq)
  self.assertEqual(reader_state.get_state('source',self.source,'epub'),before,'a refused value leaves the stored state alone')
 def test_zoom_sits_beside_the_other_fields_and_belongs_only_to_epub(self):
  self.change({'font_size':24,'zoom':2});result=self.change({'paper':'a4'},seq=2);self.assertEqual(result['settings'],{'paper':'a4','font_size':24,'zoom':2});self.assertEqual(set(result['overrides']),{'font_size','zoom','paper'})
  result=self.change({'zoom':None},seq=3);self.assertEqual(set(result['overrides']),{'font_size','paper'});self.assertEqual(result['settings']['zoom'],1)
  with self.assertRaises(ValueError):self.change({'zoom':1.5},engine='pdf')
  self.assertEqual(self.change({'scale':1.25},engine='pdf')['settings'],{'paper':self.c['ui']['reader']['paper']['default_fixed'],'scale':1.25})
 def test_zoom_stored_before_the_range_was_narrowed_falls_back_with_a_warning(self):
  self.change({'zoom':2.5,'font_size':24});self.c['ui']['reader']['zoom'].update(max=2)
  with self.assertLogs(level='WARNING'):data=reader_state.get_state('source',self.source,'epub')
  self.assertTrue(data['warning']);self.assertEqual(data['settings']['zoom'],1);self.assertEqual(data['overrides'],[])
 def test_a_ratio_sheet_is_for_reflowable_books_and_never_valid_for_pdf(self):
  paper=self.c['ui']['reader']['paper'];ratio=[p['id'] for p in paper['formats'] if 'ratio' in p];physical=[p['id'] for p in paper['formats'] if 'ratio' not in p];self.assertEqual(ratio,['book'])
  self.assertEqual(self.change({'paper':'book'})['settings']['paper'],'book')
  seq=0
  for name in ratio:
   seq+=1
   with self.subTest(paper=name),self.assertRaises(ValueError):self.change({'paper':name},seq=seq,engine='pdf')
  for name in physical:
   seq+=1;self.assertEqual(self.change({'paper':name},seq=seq,engine='pdf')['settings']['paper'],name)
  self.assertIn(paper['default_fixed'],physical)
 def test_paper_catalog_validation_uses_one_configured_catalog(self):
  from bookbridge.reader_settings import validate_reader
  for edit in (lambda p:p.update(default='missing'),lambda p:p['formats'].append(dict(p['formats'][0])),lambda p:p['formats'][1].update(width_mm=float('nan')),lambda p:p['formats'][1].update(height_mm=True),lambda p:p['formats'][0].update(width_mm=210)):
   reader=copy.deepcopy(self.c['ui']['reader']);edit(reader['paper'])
   with self.assertRaises(ValueError):validate_reader(reader)
