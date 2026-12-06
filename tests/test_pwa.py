import copy,json,re,unittest
from bookbridge import devices,pwa
from bookbridge.settings import config

class PWA(unittest.TestCase):
 def setUp(self):self.c=config()
 def test_manifest_is_installable_and_built_from_config(self):
  m=pwa.manifest(self.c);self.assertEqual((m['name'],m['start_url'],m['scope'],m['display'],m['id']),(self.c['app']['name'],'/','/','standalone','/'))
  sizes={row['sizes'] for row in m['icons']};self.assertLessEqual({'192x192','512x512'},sizes);self.assertIn('maskable',{row['purpose'] for row in m['icons']})
  self.assertEqual(m['theme_color'],self.c['ui']['theme']['colors']['primary'])
 def test_worker_carries_only_the_cache_rules(self):
  text=pwa.worker(self.c);self.assertNotIn(pwa.PLACEHOLDER,text);rules=json.loads(re.search(r'const CONFIG=(\{.*\});',text).group(1))
  self.assertEqual(set(rules),{'cache','cache_paths','cache_prefixes','book_prefix','max_books','timeout_ms','retry_ms','settle_ms','state_path','state_private'});self.assertEqual(rules['max_books'],self.c['pwa']['max_books'])
 def test_nothing_private_is_cached(self):
  rows=self.c['pwa']['cache_paths']+self.c['pwa']['cache_prefixes']
  for row in rows:self.assertFalse(re.search('secret|auth|devices|sources|config|providers|plugins/run',row),row)
 def test_pairing_page_can_be_installed_before_the_device_is_paired(self):
  page=devices.page();self.assertIn('rel="manifest"',page);self.assertIn('apple-touch-icon',page)
  self.assertLessEqual({'/manifest.webmanifest','/icon-180.png','/icon-192.png','/icon-512.png'},devices.PUBLIC_PATHS)
 def test_bad_settings_are_refused(self):
  pwa.validate(self.c)
  for key,value in [('max_books',0),('timeout_ms',True),('cache_paths',[]),('cache_paths',['relative']),('cache',''),('book_prefix','api')]:
   c=copy.deepcopy(self.c);c['pwa'][key]=value
   with self.assertRaises(ValueError,msg=key):pwa.validate(c)
  c=copy.deepcopy(self.c);del c['pwa']['labels']['offline']
  with self.assertRaises(ValueError):pwa.validate(c)

if __name__=='__main__':unittest.main()
