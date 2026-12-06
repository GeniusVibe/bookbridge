import ast,copy,re,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from bookbridge import extensions,jobs,library,server,settings
from bookbridge.core_contract import FILES

ROOT=Path(settings.__file__).resolve().parent.parent

class SingleSource(unittest.TestCase):
 def test_every_input_format_has_a_mime_type(self):
  c=settings.config();self.assertEqual({'.'+f for f in c['formats']['input']}-set(server.MIME),set())

 def test_reader_formats_come_from_config_engines(self):
  c=settings.config();pages=settings.reader_formats(c,False);flow=settings.reader_formats(c,True)
  self.assertEqual(set(pages)|set(flow),set(settings.reader_formats(c)));self.assertFalse(set(pages)&set(flow))
  c['ui']['reader']['engines'][0]['formats']=['pdf'];self.assertEqual(settings.reader_formats(c,False),('pdf',))
  self.assertFalse(hasattr(library,'LOCATION_FORMATS'))

 def test_fresh_start_with_an_empty_data_folder_creates_the_tables(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   with patch.object(jobs,'DATA',root),patch.object(jobs,'DB',root/'library.sqlite3'),patch.object(library,'DATA',root):
    jobs.init()  # jobs creates its own tables when imported; the hooks below build the rest
    for plugin in ('jobs','library','bookmarks','annotations'):extensions.notify('startup',plugin=plugin)
    with jobs.connection() as db:names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
   self.assertGreaterEqual(names,{'books','reader_bookmarks','reader_annotations'})

 def test_a_required_plugin_cannot_depend_on_an_optional_one(self):
  c=settings.config();extensions.validate(c)
  bad=copy.deepcopy(c);next(r for r in bad['plugins']['builtins'] if r['id']=='jobs')['requires']=['sources']
  with self.assertRaisesRegex(ValueError,'не может зависеть'):extensions.validate(bad)

 def test_required_plugins_work_with_every_optional_plugin_off(self):
  c=settings.config()
  for row in c['plugins']['builtins']:
   if not row['required']:row['enabled']=False
  extensions.validate(c)

 def test_requires_match_real_imports(self):
  c=settings.config();rows={r['id']:r for r in c['plugins']['builtins']};owner={}
  for r in rows.values():
   for f in r.get('files',[]):
    if f.endswith('.py'):owner[Path(f).stem]=r['id']
  core={Path(f).stem for f in FILES if f.endswith('.py')}
  for pid,r in rows.items():
   hard=set()
   for f in [f for f in r.get('files',[]) if f.endswith('.py')]:
    for node in ast.walk(ast.parse((ROOT/f).read_text(encoding='utf-8'))):
     if isinstance(node,ast.ImportFrom) and node.level==1:
      for name in ([node.module.split('.')[0]] if node.module else [a.name for a in node.names]):
       if name not in core and owner.get(name) not in (None,pid):hard.add(owner[name])
     elif isinstance(node,ast.Attribute) and isinstance(node.value,ast.Name) and node.value.id=='services' and node.attr in rows and rows[node.attr]['required']:hard.add(node.attr)
   with self.subTest(plugin=pid):self.assertEqual(hard,set(r.get('requires',[])))

 def test_translation_messages_match_the_code(self):
  c=settings.config();text=''.join((ROOT/'bookbridge'/f).read_text(encoding='utf-8') for f in ('jobs.py','providers.py'))
  used=set(re.findall(r"say\('([a-z_]+)'",text))|set(re.findall(r"say\('([a-z_]+)' if",text))|set(re.findall(r"'(job_[a-z_]+)'",text))|set(re.findall(r"texts\['(status_[a-z_]+)'",text))|set(re.findall(r"'(status_[a-z_]+)'",text))|{'status_starting','status_ready','status_stopped'}
  self.assertEqual(set(c['translation']['messages'])-used,set())
  self.assertEqual(used-set(c['translation']['messages']),set())

 def test_one_id_helper(self):
  self.assertTrue(settings.is_id('a'*32));self.assertFalse(settings.is_id('A'*32));self.assertFalse(settings.is_id(None))

if __name__=='__main__':unittest.main()
