import json,tempfile,unittest
from pathlib import Path
from unittest import mock
from bookbridge import settings
from bookbridge.design import validate_theme

class ConfigMigrations(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  patch=mock.patch.object(settings,'ROOT',self.root);patch.start();self.addCleanup(patch.stop)
  self.current=json.loads((Path(settings.__file__).parent.parent/'config.json').read_text(encoding='utf-8'))
 def write(self,c):(self.root/'config.json').write_text(json.dumps(c,ensure_ascii=False),encoding='utf-8')
 def old(self,font):
  c=json.loads(json.dumps(self.current));c.pop('config_version');c['ui']['theme']['font']=font;c['ui']['theme'].pop('font_labels');return c
 def test_old_theme_moves_to_the_font_catalogue_and_keeps_a_backup(self):
  for font,key in [('Georgia, "Times New Roman", serif','serif'),('"Avenir Next", sans-serif','humanist'),('Helvetica','system'),('serif','serif')]:
   self.write(self.old(font));c=settings.config()
   self.assertEqual((c['config_version'],c['ui']['theme']['font']),(settings.CONFIG_VERSION,key));validate_theme(c['ui']['theme'])
   self.assertEqual(json.loads((self.root/'config.v0.backup.json').read_text(encoding='utf-8'))['ui']['theme']['font'],font)
   self.assertEqual(json.loads((self.root/'config.json').read_text(encoding='utf-8'))['ui']['theme']['font'],key)
 def test_current_version_is_not_rewritten(self):
  self.write(self.current);before=(self.root/'config.json').read_bytes();self.assertEqual(settings.config(),self.current)
  self.assertEqual((self.root/'config.json').read_bytes(),before);self.assertEqual([p.name for p in self.root.iterdir()],['config.json'])
 def test_newer_or_broken_version_is_refused_untouched(self):
  for version in (settings.CONFIG_VERSION+1,'1',-1):
   c=dict(self.current,config_version=version);self.write(c);before=(self.root/'config.json').read_bytes()
   with self.assertRaisesRegex(ValueError,'более новой версией'):settings.config()
   self.assertEqual((self.root/'config.json').read_bytes(),before);self.assertEqual([p.name for p in self.root.iterdir()],['config.json'])

 def test_v2_text_width_moves_to_em_and_engine_becomes_per_os(self):
  c=json.loads(json.dumps(self.current));c['config_version']=2;r=c['runtime'];mac=r['builds']['Darwin-x86_64']
  r.pop('builds');r.update(url=mac['url'],sha256=mac['sha256'],architecture='x86_64')
  for addon in c['ui']['reader']['addons']:
   for row in addon.get('margins',[]):row['measure_rem']=52;row.pop('measure_em',None)
  self.write(c);m=settings.config()
  self.assertEqual(m['config_version'],settings.CONFIG_VERSION);self.assertEqual(m['runtime']['builds'],{'Darwin-x86_64':{'url':mac['url'],'sha256':mac['sha256'],'dir':'llama-'+r.get('release','')}})
  self.assertFalse({'url','sha256','architecture'}&set(m['runtime']))
  margins=[row for a in m['ui']['reader']['addons'] for row in a.get('margins',[])]
  self.assertTrue(margins);self.assertEqual({row['id']:row['measure_em'] for row in margins},{row['id']:row['measure_em'] for a in self.current['ui']['reader']['addons'] for row in a.get('margins',[])})
  self.assertFalse(any('measure_rem' in row for row in margins))

 def test_v3_gains_user_cabinet_and_keeps_other_values(self):
  c=json.loads(json.dumps(self.current));c['config_version']=3
  c['ui'].pop('cabinet');c['ui'].pop('settings_sections',None)
  c['ui']['settings_sections']=[g for g in self.current['ui']['settings_sections'] if g['id']!='cabinet']
  self.write(c);before=json.loads(json.dumps(c));m=settings.config()
  self.assertEqual(m['config_version'],settings.CONFIG_VERSION)
  self.assertEqual(m['ui']['cabinet'],self.current['ui']['cabinet'])
  self.assertEqual(m['ui']['settings_sections'][0],{'id':'cabinet','label':'Кабинет','panels':[{'id':'cabinet'}]})
  self.assertEqual(m['providers'],before['providers']);self.assertEqual(m['translation'],before['translation'])

 def test_v4_gains_bookbridge_account_link_and_keeps_other_values(self):
  c=json.loads(json.dumps(self.current));c['config_version']=4
  c['ui']['cabinet'].pop('auth_url')
  c['ui']['cabinet']['rows']=[r for r in c['ui']['cabinet']['rows'] if r['id']!='bookbridge']
  c['ui']['cabinet']['hint']='Здесь только сводка: выберите строку, чтобы изменить настройку в её разделе.'
  self.write(c);before=json.loads(json.dumps(c));m=settings.config()
  self.assertEqual(m['config_version'],settings.CONFIG_VERSION)
  self.assertEqual(m['ui']['cabinet'],self.current['ui']['cabinet'])
  self.assertEqual(m['providers'],before['providers']);self.assertEqual(m['translation'],before['translation'])

if __name__=='__main__':unittest.main()
