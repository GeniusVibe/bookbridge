import hashlib,re,tempfile,unittest
from pathlib import Path
import pymupdf as f
from bookbridge.documents import extract
from bookbridge.exporters import export
from bookbridge.settings import config

class PDFContinuationTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.c=config()
 def tearDown(self):self.tmp.cleanup()
 def fixture(self,pending=False,tiny=False):
  path=self.root/'source.pdf'
  with f.open() as pdf:
   p=pdf.new_page(width=70 if tiny else 420,height=70 if tiny else 600);p.draw_rect(p.rect,color=None,fill=(.8,.9,1));p.insert_text((10,20) if tiny else (60,80),'FIRST',fontsize=10 if tiny else 12)
   if not tiny:
    p.insert_text((60,180),'AFTER',fontsize=12);pix=f.Pixmap(f.csRGB,f.IRect(0,0,20,20),False);pix.set_rect(pix.irect,(30,180,90));p.insert_image(f.Rect(320,400,360,440),stream=pix.tobytes('png'))
    pdf.new_page(width=300,height=500).insert_text((40,75),'SECOND',fontsize=12);pdf[1].set_rotation(90);pdf[0].insert_link({'kind':f.LINK_GOTO,'from':f.Rect(320,20,400,40),'page':1,'to':f.Point(0,0)});pdf.set_toc([[1,'Second',2]])
   if pending:pdf[0].add_redact_annot(f.Rect(10,10,100,100))
   pdf.set_metadata({'title':'Original title','author':'Original author'});pdf.save(path)
  return path,extract(path,self.root/'parsed')
 def test_only_overflow_continues_and_every_token_stays_in_order(self):
  path,doc=self.fixture();before=hashlib.sha256(path.read_bytes()).hexdigest();translations={str(b['id']):b['text'] for b in doc['blocks'] if b['text']};long='Начало '+' '.join('слово'+str(n) for n in range(240))+' Конец'
  for b in doc['blocks']:
   if b['text'].strip()=='FIRST':translations[str(b['id'])]=long
   if b['text'].strip()=='SECOND':translations[str(b['id'])]='Вторая страница'
  output=self.root/'translated.pdf';report=export(doc,translations,'full','pdf',output,self.c);self.assertFalse(report['reflowed']);self.assertGreater(report['continuation_pages'],0)
  with f.open(path) as original,f.open(output) as result:
   mapping=report['original_page_map'];self.assertEqual(mapping[0],1);self.assertEqual(mapping[1],len(result))
   for n,index in enumerate(mapping):self.assertEqual(result[index-1].rect,original[n].rect);self.assertEqual(result[index-1].rotation,original[n].rotation)
   self.assertEqual(result.metadata['author'],original.metadata['author']);self.assertEqual(result.get_toc()[0][2],mapping[1]);self.assertEqual(result[0].get_links()[0]['page'],mapping[1]-1)
   self.assertEqual(result[0].get_image_info(hashes=True)[0]['digest'],original[0].get_image_info(hashes=True)[0]['digest']);self.assertEqual(result[0].get_drawings()[0]['fill'],original[0].get_drawings()[0]['fill'])
   actual=re.sub(r'\s','',''.join(p.get_text() for p in result));marks=re.findall(r'Продолжениестраницы(\d+)',actual);self.assertEqual(set(marks),{'1'});self.assertEqual(len(marks),report['continuation_pages'])
   self.assertEqual(re.sub(r'Продолжениестраницы\d+','',actual),re.sub(r'\s','',long+'AFTER'+'Вторая страница'))
   self.assertEqual(result[0].get_pixmap(clip=f.Rect(5,5,15,15)).samples,original[0].get_pixmap(clip=f.Rect(5,5,15,15)).samples)
  self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)
 def test_fitting_translation_keeps_original_page_count_and_geometry(self):
  path,doc=self.fixture();output=self.root/'fit.pdf';report=export(doc,{str(b['id']):'Да' for b in doc['blocks'] if b['text']},'full','pdf',output,self.c)
  self.assertEqual(report['continuation_pages'],0);self.assertEqual(report['original_page_map'],[1,2]);self.assertEqual(report['pages'],2)
 def test_configured_font_families_keep_sans_serif_and_combined_emphasis(self):
  from bookbridge.exporters import Typesetter
  layout=dict(self.c['layout']);layout.pop('font_bold_italic',None);ts=Typesetter(layout)
  self.assertEqual(ts.kind('Перевод',{'font':'Arial-ItalicMT','italic':True}),'sans_italic');self.assertEqual(ts.kind('Перевод',{'font':'TimesNewRomanPS-BoldItalicMT','bold':True,'italic':True}),'serif_bold_italic')
  self.assertEqual(ts.kind('Перевод',{'font':'CourierFinalDraft'}),'regular')
  layout['font_families']=[{**layout['font_families'][0],'italic':'/missing/face.ttf'}]
  with self.assertRaises(ValueError):Typesetter(layout)
 def test_font_candidates_resolve_per_os_and_typesetter_uses_the_same_answer(self):
  from bookbridge.exporters import Typesetter,font_file
  layout=self.c['layout'];chosen=font_file(layout['font_regular']);self.assertTrue(chosen,'нет ни одного кандидата шрифта для этой ОС')
  self.assertEqual(font_file(['/missing/face.ttf',chosen]),chosen);self.assertIsNone(font_file(['/missing/face.ttf']));self.assertIsNone(font_file(None))
  self.assertEqual(Typesetter(layout).fonts['regular'][0],chosen)
 def test_pending_redactions_and_impossible_continuation_fail_without_corrupting_input(self):
  for pending,tiny in ((True,False),(False,True)):
   with self.subTest(pending=pending,tiny=tiny):
    path,doc=self.fixture(pending,tiny);before=path.read_bytes();output=self.root/'blocked.pdf'
    with self.assertRaises(ValueError):export(doc,{str(b['id']):'Очень длинный перевод '*200 for b in doc['blocks'] if b['text']},'full','pdf',output,self.c)
    self.assertEqual(path.read_bytes(),before);self.assertFalse(output.exists())
