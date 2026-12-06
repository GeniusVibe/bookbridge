import tempfile,unittest,zipfile
from pathlib import Path
from lxml import etree
from bookbridge.documents import chapter_rules,extract,native_export,unwrap
from bookbridge.settings import config

FB2='''<?xml version="1.0" encoding="utf-8"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"><description><title-info><book-title>Книга</book-title><lang>ru</lang></title-info></description><body><section><p>Первый абзац.</p></section></body></FictionBook>'''
OPF='''<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">x</dc:identifier><dc:title>Book</dc:title><dc:language>en</dc:language></metadata><manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>'''
XHTML='''<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en"><head><title>t</title></head><body><p>First paragraph.</p></body></html>'''

class TranslatedLanguage(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
 def translate(self,doc):return {str(b['id']):'Перевод' for b in doc['blocks'] if b['text']}
 def test_full_fb2_declares_the_target_language_and_bilingual_keeps_the_source(self):
  path=self.root/'book.fb2';path.write_text(FB2,encoding='utf-8');doc=extract(path,self.root/'parsed');rows=self.translate(doc)
  full=self.root/'full.fb2';native_export(doc,rows,'full',full,'en');self.assertIn(b'<lang>en</lang>',full.read_bytes())
  both=self.root/'both.fb2';native_export(doc,rows,'bilingual',both);self.assertIn(b'<lang>ru</lang>',both.read_bytes())
 def test_full_epub_declares_the_target_language_in_package_and_chapters(self):
  path=self.root/'book.epub'
  with zipfile.ZipFile(path,'w') as z:
   z.writestr('mimetype','application/epub+zip');z.writestr('META-INF/container.xml','<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
   z.writestr('content.opf',OPF);z.writestr('c.xhtml',XHTML)
  doc=extract(path,self.root/'parsed');out=self.root/'out.epub';native_export(doc,self.translate(doc),'full',out,'ru')
  with zipfile.ZipFile(out) as z:
   self.assertIn('ru',etree.fromstring(z.read('content.opf')).xpath('//*[local-name()="language"]/text()'))
   root=etree.fromstring(z.read('c.xhtml'));self.assertEqual((root.get('lang'),root.get('{http://www.w3.org/XML/1998/namespace}lang')),('ru','ru'));self.assertEqual(z.namelist()[0],'mimetype')

class HardWrappedText(unittest.TestCase):
 def setUp(self):self.rules=chapter_rules(config())
 def test_prose_lines_join_so_a_sentence_is_never_cut(self):
  self.assertEqual(unwrap('Alice was beginning to get very tired of sitting by her sister on the\nbank, and of having nothing to do: once or twice she had peeped\ninto the book.',self.rules),'Alice was beginning to get very tired of sitting by her sister on the bank, and of having nothing to do: once or twice she had peeped into the book.')
 def test_verse_short_lines_and_single_lines_stay(self):
  for text in ('How doth the little crocodile\nImprove his shining tail,\nAnd pour the waters of the Nile\nOn every golden scale!','Глава первая\nНачало','Одна строка'):self.assertEqual(unwrap(text,self.rules),text)
 def test_uneven_lines_are_not_prose(self):
  text='This line is long enough to be treated as the widest line here\nShort\nAnother line that is also quite long but follows a short one';self.assertEqual(unwrap(text,self.rules),text)

if __name__=='__main__':unittest.main()
