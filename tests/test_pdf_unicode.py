import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import pymupdf as f
from bookbridge.exporters import Typesetter
from bookbridge.settings import config

class PDFUnicodeTests(unittest.TestCase):
 def test_only_used_faces_are_attached_and_reused_after_more_draws(self):
  ts=Typesetter(config()['layout'])
  with f.open() as doc:
   p=doc.new_page();ts.register(p);self.assertEqual({r[4] for r in p.get_fonts()},{ts.alias+'regular'})
   style={'font':'TimesNewRomanPS-BoldItalicMT','bold':True,'italic':True}
   for n in range(4):ts.draw(p,'Перевод - ;',40,40+n*24,450,12,style)
   self.assertEqual({r[4] for r in p.get_fonts()},{ts.alias+'regular',ts.alias+'serif_bold_italic',ts.alias+'serif_bold_italic_ascii'})
   self.assertEqual(p.get_text().count('Перевод - ;'),4)
 def test_a_pdf_made_here_keeps_cyrillic_when_it_is_drawn_on_again(self):
  # The first export names its subset font; the next one must not inherit that name from the source page.
  first,second=Typesetter(config()['layout']),Typesetter(config()['layout']);self.assertNotEqual(first.alias,second.alias)
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'made-here.pdf'
   with f.open() as doc:
    first.draw(doc.new_page(),'latin only',40,40,450,12);doc.subset_fonts();doc.save(path)
   with f.open(path) as doc:
    second.draw(doc[0],'Русский текст',40,120,450,12);self.assertIn('Русский текст',doc[0].get_text())
 def test_bilingual_original_span_without_embedded_font_keeps_cjk_fallback(self):
  from bookbridge.documents import extract
  from bookbridge.exporters import export
  c=config();ts=Typesetter(c['layout']);text='中文原文'
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);source=root/'source.pdf';output=root/'copy.pdf'
   with f.open() as doc:
    p=doc.new_page();p.insert_font(fontname='original',fontfile=ts.fonts['unicode'][0]);p.insert_text((60,90),text,fontname='original',fontsize=14,color=(.8,.1,.2));doc.save(source)
   original=source.read_bytes();parsed=extract(source,root/'parsed');parsed['fonts']={}
   original_color=next(s['color'] for b in parsed['blocks'] for s in b.get('spans',[]) if text in s['text'])
   export(parsed,{str(b['id']):'Перевод' for b in parsed['blocks'] if b['text']},'bilingual','pdf',output,c)
   with f.open(output) as result:
    content=''.join(p.get_text() for p in result);self.assertIn(text,content);self.assertIn('Перевод',content)
    colors=[s['color'] for p in result for b in p.get_text('dict')['blocks'] for line in b.get('lines',[]) for s in line['spans'] if text in s['text']];self.assertEqual(colors,[original_color])
   self.assertEqual(source.read_bytes(),original)
 def test_ascii_and_real_unicode_aliases_extract_exactly_for_every_configured_face(self):
  ts=Typesetter(config()['layout']);text='ASCII - ; soft\u00ad Greek\u037e NBSP:\u00a0END Русский текст'
  with tempfile.TemporaryDirectory() as tmp,f.open() as doc:
   for kind,(path,font) in ts.fonts.items():
    with self.subTest(face=kind):
     self.assertTrue(all(font.has_glyph(ord(c)) for c in text if not c.isspace()));page=doc.new_page(width=900,height=180);ts.register(page)
     with patch.object(ts,'kind',return_value=kind):ts.draw(page,text,30,40,840,12,lines=[text])
   doc.subset_fonts();output=Path(tmp)/'faces.pdf';doc.save(output,garbage=4,deflate=True)
   with f.open(output) as result:
    for page,kind in zip(result,ts.fonts):
     with self.subTest(face=kind):
      # Font boundaries can make the extractor infer an extra space before NBSP.
      self.assertEqual(page.get_text(flags=f.TEXTFLAGS_TEXT|f.TEXT_INHIBIT_SPACES).rstrip('\n'),text)
      self.assertEqual(''.join(chr(c[0]) for span in page.get_texttrace() for c in span['chars']),text)
 def test_multiline_empty_line_and_cjk_fallback_keep_layout_and_one_content_stream(self):
  ts=Typesetter(config()['layout']);lines=['Первая строка - ;','','第二行 test - ;'];text='\n'.join(lines)
  with f.open() as doc:
   p=doc.new_page();ts.register(p);before=p.get_contents();height=ts.draw(p,text,50,50,450,14,lines=lines)
   self.assertEqual(len(p.get_contents()),len(before)+1);self.assertEqual(height,ts.height(lines,14,ts.kind(text)));self.assertEqual(len(ts.audit),1)
   extracted=p.get_text();self.assertIn(lines[0],extracted);self.assertIn(lines[2],extracted);self.assertLessEqual(ts.audit[0]['rect'][2],500)
