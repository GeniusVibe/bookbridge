import copy,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from bookbridge import design,jobs,reader_settings,reader_state
from bookbridge.settings import config,lock_file

class ReaderAppearanceTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.c=config();self.addon=next(a for a in self.c['ui']['reader']['addons'] if a['id']=='appearance')
  self.patches=[patch.object(jobs,'DATA',self.root),patch.object(jobs,'DB',self.root/'books.sqlite3'),patch.object(reader_state,'config',lambda:copy.deepcopy(self.c))]
  for p in self.patches:p.start()
  jobs.init()
 def tearDown(self):
  for p in reversed(self.patches):p.stop()
  self.temp.cleanup()
 def invalid(self,change):
  reader=copy.deepcopy(self.c['ui']['reader']);change(next(a for a in reader['addons'] if a['id']=='appearance'))
  with self.assertRaises(ValueError):reader_settings.validate_reader(reader)
 def test_defaults_come_from_the_catalog_and_tokens_cover_every_concrete_theme(self):
  data=reader_state.get_appearance();self.assertEqual(data['values'],self.addon['defaults']);self.assertEqual(data['overrides'],{})
  themes=[t for t in self.addon['themes'] if t['id']!='auto'];self.assertEqual(set(data['tokens']),{t['id'] for t in themes})
  for theme in themes:
   tokens=data['tokens'][theme['id']];self.assertEqual(tokens['color-surface'],theme['surface']);self.assertEqual(tokens['color-workspace'],theme['surface'])
   self.assertGreaterEqual(design.contrast(tokens['color-primary-text'],theme['surface']),4.5,theme['id'])
   self.assertFalse(any(k.startswith(('font-','space-','radius-')) for k in tokens))
 def test_explicit_choice_persists_without_touching_configuration_and_resets(self):
  before=copy.deepcopy(self.c);saved=reader_state.save_appearance({'overrides':{'theme':'sepia','hyphens':False}})
  self.assertEqual(saved['values'],{**self.addon['defaults'],'theme':'sepia','hyphens':False});self.assertEqual(reader_state.get_appearance()['overrides'],{'theme':'sepia','hyphens':False})
  self.assertEqual(self.c,before);self.assertEqual(reader_state.save_appearance({'overrides':{}})['values'],self.addon['defaults'])
 def test_values_outside_the_catalog_are_rejected(self):
  for body in [None,[],{},{'overrides':None},{'overrides':{'theme':'neon'}},{'overrides':{'hyphens':'yes'}},{'overrides':{'unknown':'x'}},{'overrides':{'theme':'night'},'extra':1}]:
   with self.assertRaises(ValueError):reader_state.save_appearance(body)
  self.assertEqual(reader_state.get_appearance()['overrides'],{})
 def test_retired_and_corrupt_stored_choices_fall_back_individually(self):
  reader_state.save_appearance({'overrides':{'theme':'sepia','font':'sans'}});self.addon['themes']=[t for t in self.addon['themes'] if t['id']!='sepia']
  self.assertEqual(reader_state.get_appearance()['overrides'],{'font':'sans'})
  for raw in ['{broken','[]']:
   with jobs.connection() as db:db.execute('UPDATE reader_appearance SET data=? WHERE id=1',(raw,))
   with self.assertLogs(level='WARNING'):self.assertEqual(reader_state.get_appearance()['overrides'],{})
 def test_disabled_addon_stops_the_api_but_keeps_saved_data(self):
  reader_state.save_appearance({'overrides':{'theme':'night'}});self.addon['enabled']=False
  for call in (reader_state.get_appearance,lambda:reader_state.save_appearance({'overrides':{}})):
   with self.assertRaises(ValueError):call()
  self.addon['enabled']=True;self.assertEqual(reader_state.get_appearance()['overrides'],{'theme':'night'})
 def test_catalog_validation_guards_contrast_css_and_defaults(self):
  theme=lambda a:next(t for t in a['themes'] if t['id']=='night')
  self.invalid(lambda a:theme(a).update(ink=theme(a)['surface']))
  self.invalid(lambda a:theme(a).update(surface='black'))
  self.invalid(lambda a:theme(a).update(page_filter='url(x)'))
  self.invalid(lambda a:a['fonts'][0].update(stack='Arial;}body{display:none'))
  self.invalid(lambda a:a['defaults'].update(theme='missing'))
  self.invalid(lambda a:a['auto_themes'].update(dark='auto'))
  self.invalid(lambda a:a['spacings'][0].update(line_height=9))
  self.invalid(lambda a:a['margins'][0].update(measure_em=5))
  self.invalid(lambda a:a['labels'].pop('fixed_hint'))

class WindowsPortTests(unittest.TestCase):
 def test_offline_translation_engine_imports_from_the_pinned_requirements(self):
  import ctranslate2
  self.assertTrue(ctranslate2.__version__)
 def test_connection_block_closes_the_database_file(self):
  with tempfile.TemporaryDirectory() as tmp,patch.object(jobs,'DB',Path(tmp)/'books.sqlite3'):
   with jobs.connection() as db:db.execute('CREATE TABLE t(v)');db.execute('INSERT INTO t VALUES(1)')
   with self.assertRaises(sqlite3.ProgrammingError):db.execute('SELECT 1')
   with jobs.connection() as db:self.assertEqual(db.execute('SELECT v FROM t').fetchone()[0],1)
   with self.assertRaises(RuntimeError),jobs.connection() as db:
    db.execute('INSERT INTO t VALUES(2)');raise RuntimeError
   with jobs.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM t').fetchone()[0],1,'an error still rolls back')
   (Path(tmp)/'books.sqlite3').unlink()
 def test_second_holder_of_the_lock_file_is_refused_until_release(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'server.lock'
   with open(path,'w', encoding='utf-8') as first:
    lock_file(first,wait=False)
    with open(path,'w', encoding='utf-8') as second,self.assertRaises(BlockingIOError):lock_file(second,wait=False)
   with open(path,'w', encoding='utf-8') as third:lock_file(third,wait=False)
