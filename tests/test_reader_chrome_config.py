import copy,unittest
from bookbridge.settings import config
from bookbridge.reader_settings import validate_reader

class ReadingChromeConfigTests(unittest.TestCase):
 def test_visibility_options_are_strict_booleans_and_counter_labels_required(self):
  base=config()['ui']['reader']
  for key in ('auto_hide_reading','keep_progress_visible'):
   for value in ('false',0,None):
    with self.subTest(key=key,value=value):
     reader=copy.deepcopy(base);next(a for a in reader['addons'] if a['id']=='chrome')[key]=value
     with self.assertRaises(ValueError):validate_reader(reader)
  for key in ('progress_percent','progress_screen','progress_book','progress_chapter','zoom_reset','back'):
   for value in ('   ',None,7,'MISSING'):
    with self.subTest(label=key,value=value):
     reader=copy.deepcopy(base)
     if value=='MISSING':del reader['labels'][key]
     else:reader['labels'][key]=value
     with self.assertRaises(ValueError):validate_reader(reader)
   with self.subTest(label=key,value=''):
    reader=copy.deepcopy(base);reader['labels'][key]=''
    with self.assertRaises(ValueError):validate_reader(reader)
 def test_retired_compact_counter_labels_are_not_required_and_progress_views_follow_the_labels(self):
  base=config()['ui']['reader']
  for key in ('position_compact','position_unit_compact','position_screen_compact'):
   self.assertNotIn(key,base['labels'])
   reader=copy.deepcopy(base);reader['labels'].pop(key,None);validate_reader(reader)
  self.assertEqual([row['id'] for row in base['progress_views']],['percent','screen','book','chapter'])
  for row in base['progress_views']:self.assertTrue(row['label'].strip())
  for row in base['progress_views']:self.assertIn('progress_'+row['id'],base['labels'],'every view has a text template of its own')
 def test_normal_and_legacy_visibility_policies_are_valid_without_disabling_data_features(self):
  for value in (False,True):
   reader=copy.deepcopy(config()['ui']['reader']);addon=next(a for a in reader['addons'] if a['id']=='chrome');addon.update(auto_hide_reading=value,keep_progress_visible=value);validate_reader(reader)
   self.assertTrue(next(a for a in reader['addons'] if a['id']=='selection')['annotations']['enabled'])
