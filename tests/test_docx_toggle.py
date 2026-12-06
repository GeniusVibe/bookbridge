import tempfile,unittest,zipfile
from pathlib import Path
from lxml import etree
from bookbridge.documents import W,docx_toggle,extract

def paragraph(*runs):
 """runs: (text, properties) pairs; properties is the inside of <w:rPr>, or None for a run without any."""
 xml=''.join('<w:r>'+('' if props is None else '<w:rPr>'+props+'</w:rPr>')+'<w:t xml:space="preserve">'+text+'</w:t></w:r>' for text,props in runs)
 return etree.fromstring('<w:p xmlns:w="'+W+'">'+xml+'</w:p>')

class DocxToggleTests(unittest.TestCase):
 def bold(self,*runs,tag='b'):return docx_toggle(paragraph(*runs),tag)
 def test_a_bare_element_switches_the_toggle_on(self):
  self.assertTrue(self.bold(('Words','<w:b/>')))
  for value in ('1','true','on','True','ON'):
   with self.subTest(value=value):self.assertTrue(self.bold(('Words','<w:b w:val="'+value+'"/>')))
 def test_zero_false_and_off_switch_it_off_in_any_case(self):
  for value in ('0','false','off','False','OFF','Off'):
   with self.subTest(value=value):self.assertFalse(self.bold(('Words','<w:b w:val="'+value+'"/>')))
 def test_one_bold_run_does_not_make_the_whole_paragraph_bold(self):
  self.assertFalse(self.bold(('Bold ','<w:b/>'),('plain','<w:i/>')))
  self.assertFalse(self.bold(('Bold ','<w:b/>'),('no properties',None)))
  self.assertFalse(self.bold(('plain',None),('Bold','<w:b/>')))
  self.assertFalse(self.bold(('Bold ','<w:b/>'),('switched off','<w:b w:val="0"/>')))
 def test_all_runs_bold_makes_the_paragraph_bold(self):
  self.assertTrue(self.bold(('One ','<w:b/>'),('two ','<w:b w:val="true"/>'),('three','<w:i/><w:b/>')))
 def test_runs_without_text_do_not_vote(self):
  self.assertTrue(self.bold(('Bold','<w:b/>'),('   ',None),('','<w:i/>')))
  self.assertFalse(self.bold(('',None),('   ','<w:b/>')),'a paragraph with no visible text is not bold')
  self.assertFalse(docx_toggle(etree.fromstring('<w:p xmlns:w="'+W+'"/>'),'b'))
 def test_italic_is_judged_on_its_own(self):
  runs=(('Both','<w:b/><w:i/>'),('only bold','<w:b/>'))
  self.assertTrue(self.bold(*runs,tag='b'));self.assertFalse(self.bold(*runs,tag='i'))
  self.assertTrue(self.bold(('Slanted','<w:i/>'),tag='i'));self.assertFalse(self.bold(('Slanted','<w:i w:val="0"/>'),tag='i'))
 def test_runs_inside_a_link_count_and_a_run_property_elsewhere_does_not(self):
  bold='<w:r><w:rPr><w:b/></w:rPr><w:t>bold</w:t></w:r>'
  node=etree.fromstring('<w:p xmlns:w="'+W+'"><w:hyperlink>'+bold+'</w:hyperlink>'+bold+'</w:p>')
  self.assertTrue(docx_toggle(node,'b'),'a bold link and bold text around it make a bold paragraph')
  node=etree.fromstring('<w:p xmlns:w="'+W+'">'+bold+'<w:hyperlink><w:r><w:t>plain link</w:t></w:r></w:hyperlink></w:p>')
  self.assertFalse(docx_toggle(node,'b'),'a plain run inside a link still votes')
  node=etree.fromstring('<w:p xmlns:w="'+W+'"><w:pPr><w:rPr><w:b/></w:rPr></w:pPr><w:r><w:t>Paragraph mark only</w:t></w:r></w:p>')
  self.assertFalse(docx_toggle(node,'b'),'the bold of the paragraph mark is not the text')
 def test_extract_records_the_toggle_per_paragraph(self):
  body=''.join(f'<w:p>{runs}</w:p>' for runs in (
   '<w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t>Switched off</w:t></w:r>',
   '<w:r><w:rPr><w:b/><w:i/></w:rPr><w:t>Bold and slanted</w:t></w:r>',
   '<w:r><w:rPr><w:b/></w:rPr><w:t>One bold word </w:t></w:r><w:r><w:t>in plain text</w:t></w:r>',
   '<w:r><w:rPr><w:b w:val="false"/></w:rPr><w:t>False</w:t></w:r><w:r><w:rPr><w:b w:val="off"/></w:rPr><w:t> and off</w:t></w:r>',
   '<w:r><w:rPr><w:b w:val="1"/></w:rPr><w:t>All </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>bold</w:t></w:r>'))
  document='<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="'+W+'"><w:body>'+body+'</w:body></w:document>'
  types='<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
  core='<?xml version="1.0" encoding="UTF-8"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Toggle fixture</dc:title></cp:coreProperties>'
  with tempfile.TemporaryDirectory() as temp:
   path=Path(temp)/'toggle.docx'
   with zipfile.ZipFile(path,'w') as archive:archive.writestr('[Content_Types].xml',types);archive.writestr('word/document.xml',document);archive.writestr('docProps/core.xml',core)
   blocks=extract(path,Path(temp)/'work')['blocks']
  self.assertEqual([(b['text'],b['style']['bold'],b['style']['italic']) for b in blocks],[
   ('Switched off',False,False),('Bold and slanted',True,True),('One bold word in plain text',False,False),('False and off',False,False),('All bold',True,False)])

 def test_docx_without_heading_styles_finds_chapters_by_text_rules(self):
  import docx
  with tempfile.TemporaryDirectory() as temp:
   path=Path(temp)/'plain.docx';d=docx.Document()
   for n in ('I','II','III','IV'):d.add_paragraph('Глава '+n);d.add_paragraph('Текст главы без стиля заголовка, обычный абзац прозы. '*3)
   d.save(path);blocks=extract(path,Path(temp)/'work')['blocks']
  self.assertEqual([b['text'] for b in blocks if b.get('heading')],['Глава I','Глава II','Глава III','Глава IV'])
  self.assertEqual([b.get('chapter') for b in blocks if b.get('heading')],[0,1,2,3])

if __name__=='__main__':unittest.main()
