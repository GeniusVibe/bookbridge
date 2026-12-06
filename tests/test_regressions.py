import json,tempfile,unittest,zipfile,threading,copy
from pathlib import Path
from unittest.mock import patch
import pymupdf as f
from lxml import etree as E
from bookbridge import jobs
from bookbridge.documents import extract
from bookbridge.exporters import export
from bookbridge.settings import config,atomic_json

class RegressionTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.c=config()
 def tearDown(self):self.tmp.cleanup()
 def test_large_pdf_translation_never_clips_and_keeps_vector_fill(self):
  path=self.root/'source.pdf';pdf=f.open();page=pdf.new_page();page.insert_text((72,72),'Short line.');page.draw_rect(f.Rect(72,140,250,220),color=(1,0,0),fill=(.4,.7,.9));pdf.save(path);pdf.close();d=extract(path,self.root/'parsed')
  text=' '.join(['слово']*1000);tr={str(b['id']):text for b in d['blocks'] if b['text']}
  for mode in ('full','bilingual'):
   out=self.root/(mode+'.pdf');report=export(d,tr,mode,'pdf',out,self.c)
   with f.open(out) as result:
    content=' '.join(p.get_text() for p in result);self.assertEqual(content.count('слово'),1000);self.assertTrue(any(g.get('fill') for p in result for g in p.get_drawings()));self.assertGreater(len(result),1)
 def test_pdf_conversion_to_pdf_preserves_original_bytes(self):
  path=self.root/'source.pdf';pdf=f.open();pdf.new_page().insert_text((72,72),'Keep every original element.');pdf.save(path);pdf.close();d=extract(path,self.root/'parsed');out=self.root/'copy.pdf';export(d,{},'convert','pdf',out,self.c);self.assertEqual(out.read_bytes(),path.read_bytes())
 def epub(self):
  path=self.root/'source.epub'
  with zipfile.ZipFile(path,'w') as z:
   z.writestr('mimetype','application/epub+zip');z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>');z.writestr('book.opf','<package><manifest><item id="c" href="chapter.xhtml"/></manifest><spine><itemref idref="c"/></spine></package>')
   z.writestr('chapter.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><body><ul><li>BEFORE<p>INNER</p>AFTER</li></ul><p>A<strong>B<em>C</em>D</strong>E</p></body></html>')
  return path
 def test_epub_mixed_parent_text_and_nested_inline_order(self):
  d=extract(self.epub(),self.root/'parsed');self.assertEqual([b['text'] for b in d['blocks']],['BEFORE','INNER','AFTER','ABCDE'])
  values={'BEFORE':'ДО','INNER':'ВНУТРИ','AFTER':'ПОСЛЕ','ABCDE':'АБВГД'};tr={str(b['id']):values[b['text']] for b in d['blocks']}
  for mode in ('full','bilingual'):
   out=self.root/(mode+'.epub');export(d,tr,mode,'epub',out,self.c)
   with zipfile.ZipFile(out) as z:tree=E.fromstring(z.read('chapter.xhtml'));text=''.join(tree.itertext())
   for word in values.values():self.assertEqual(text.count(word),1)
   if mode=='full':
    for word in values:self.assertNotIn(word,text)
   else:
    for word in values:self.assertIn(word,text)
   again=extract(out,self.root/(mode+'-read'));self.assertIn('ПОСЛЕ',' '.join(b['text'] for b in again['blocks']))
 def test_cancel_during_export_is_paused_after_current_stage(self):
  with patch.object(jobs,'DATA',self.root),patch.object(jobs,'DB',self.root/'library.sqlite3'):
   jobs.init();fid='c'*32;jid='d'*32;fd=jobs.file_dir(fid);fd.mkdir(parents=True);atomic_json(fd/'document.json',{'blocks':[{'id':0,'text':'source'}]});directory=jobs.job_dir(jid);directory.mkdir(parents=True);atomic_json(directory/'translations.json',{'0':'source'})
   c=copy.deepcopy(self.c);v={'id':jid,'settings':c,'file_id':fid,'use_memory':False,'source':'en','target':'ru','mode':'convert','format':'txt'}
   with jobs.connection() as db:db.execute('INSERT INTO jobs VALUES(?,?)',(jid,json.dumps(v)))
   event=threading.Event()
   def slow_export(*args):event.set();return {'pages':1}
   with patch.object(jobs,'export',side_effect=slow_export):jobs.run(jid,event)
   self.assertEqual(jobs.getjob(jid)['state'],'paused')
 def test_parallel_success_is_saved_even_when_another_request_fails(self):
  from bookbridge import providers
  from bookbridge.settings import RemoteError
  with patch.object(jobs,'DATA',self.root),patch.object(jobs,'DB',self.root/'library.sqlite3'):
   jobs.init();fid='e'*32;jid='f'*32;fd=jobs.file_dir(fid);fd.mkdir(parents=True);atomic_json(fd/'document.json',{'title':'test','blocks':[{'id':0,'text':'A'*300},{'id':1,'text':'B'*300}]});jobs.job_dir(jid).mkdir(parents=True)
   c=copy.deepcopy(self.c);c['translation'].update(provider='compatible',batch_chars=500,workers=2);c['quality']['enabled']=False
   p=next(p for p in c['providers'] if p['id']=='compatible');p.update(model='test-model',base_url='http://127.0.0.1:1/v1')
   v={'id':jid,'settings':c,'file_id':fid,'use_memory':False,'source':'en','target':'ru','mode':'full','format':'txt'}
   with jobs.connection() as db:db.execute('INSERT INTO jobs VALUES(?,?)',(jid,json.dumps(v)))
   barrier=threading.Barrier(2)
   def responses(texts,c):
    barrier.wait(timeout=5)
    if texts[0].startswith('B'):raise RemoteError(503,'Сервис временно недоступен.')
    return ['Перевод.' for text in texts]
   with patch.object(providers,'translate',side_effect=responses):jobs.run(jid,threading.Event())
   self.assertEqual(jobs.getjob(jid)['state'],'error')
   saved=json.loads((jobs.job_dir(jid)/'translations.json').read_text(encoding='utf-8'));self.assertIn('0',saved)
   with jobs.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM cache').fetchone()[0],2)

if __name__=='__main__':unittest.main()
