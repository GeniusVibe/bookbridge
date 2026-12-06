import re
import collections,copy,hashlib,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import pymupdf as f
from bookbridge.documents import extract
from bookbridge.exporters import export,validate_pdf_preservation
from bookbridge.settings import config

class PDFEdgeTests(unittest.TestCase):
 def fixture(self,root):
  path=root/'original.pdf'
  with f.open() as doc:
   for n in range(3):
    p=doc.new_page(width=420,height=600)
    for point,text in [((100,100),'OPEN'),((160,220),'FOLLOWING'),((80,380),'BODY REPEAT'),((160,552),'UNIQUE EDGE '+str(n)),((70,25),'REPEATED HEADER'),((70,580),'REPEATED FOOTER'),((350,25),str(n+1))]:p.insert_text(point,text,fontsize=12)
   doc.save(path)
  data=extract(path,root/'parsed');translations={str(b['id']):b['text'].replace('REPEATED HEADER','HEADER TRANSLATED').replace('REPEATED FOOTER','FOOTER TRANSLATED') for b in data['blocks'] if b['text']}
  for b in data['blocks']:
   if b.get('page')==0 and b['text'].strip()=='OPEN':translations[str(b['id'])]='Начало '+' '.join('слово'+str(n) for n in range(140))+' Конец'
  return path,data,translations
 def test_repeated_late_edges_stay_and_continuations_keep_column_indents(self):
  c=config()
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);path,doc,translations=self.fixture(root);sha=hashlib.sha256(path.read_bytes()).hexdigest();out=root/'result.pdf';report=export(doc,translations,'full','pdf',out,c)
   with f.open(out) as pdf:
    mapping=set(report['original_page_map']);extra=[p for p in pdf if p.number+1 not in mapping];self.assertTrue(extra)
    for index in mapping:
     text=' '.join(pdf[index-1].get_text().split());self.assertIn('HEADER TRANSLATED',text);self.assertIn('FOOTER TRANSLATED',text)
    for p in extra:self.assertNotIn('HEADER TRANSLATED',' '.join(p.get_text().split()));self.assertNotIn('FOOTER TRANSLATED',' '.join(p.get_text().split()))
    self.assertIn('1',pdf[0].get_text());first=[w for w in extra[0].get_text('words') if w[1]>40][0];self.assertAlmostEqual(first[0],100,delta=.2);self.assertIn('Продолжение страницы',' '.join(extra[0].get_text().split()))
    following=[s for p in extra for b in p.get_text('dict')['blocks'] for line in b.get('lines',[]) for s in line['spans'] if 'FOLLOWING' in s['text']];self.assertEqual(len(following),1);self.assertAlmostEqual(following[0]['origin'][0],160,delta=.2)
    self.assertTrue(any('UNIQUE EDGE 0' in p.get_text() for p in extra));self.assertTrue(any('BODY REPEAT' in p.get_text() for p in extra))
    expected=''.join(translations[str(b['id'])] for b in doc['blocks'] if b['text']);actual=re.sub(r'Продолжение\s+страницы\s+\d+','',''.join(p.get_text(flags=f.TEXTFLAGS_TEXT|f.TEXT_INHIBIT_SPACES) for p in pdf));inventory=lambda s:collections.Counter(ch for ch in s if not ch.isspace());self.assertEqual(inventory(actual),inventory(expected))
   self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),sha)
 def test_policies_can_restore_old_edge_and_indent_behaviour(self):
  c=config();c['layout']['pdf_preservation'].update(keep_page_edges=False,preserve_continuation_indents=False)
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);path,doc,translations=self.fixture(root);original=path.read_bytes();out=root/'legacy.pdf';report=export(doc,translations,'full','pdf',out,c)
   with f.open(out) as pdf:
    extra=[p for p in pdf if p.number+1 not in report['original_page_map']];self.assertTrue(any('HEADER TRANSLATED' in p.get_text() for p in extra));self.assertAlmostEqual([w for w in extra[0].get_text('words') if w[1]>40][0][0],c['layout']['margin'],delta=.2)
   self.assertEqual(path.read_bytes(),original)
 def test_malformed_policies_rejected_without_boolean_numeric_coercion(self):
  c=config()['layout'];self.assertEqual(validate_pdf_preservation(c),c['pdf_preservation'])
  for key,value in [('keep_page_edges',1),('preserve_continuation_indents','yes'),('edge_band_ratio',True),('edge_band_ratio',float('nan')),('edge_band_ratio',0),('edge_min_pages',True),('edge_min_pages',1),('edge_min_pages',3.0),('edge_position_tolerance',float('inf')),('edge_position_tolerance',1e-300),('continuation_gap',-1),('continuation_gap',True),('continuation_gap',10**1000),('extra',1)]:
   with self.subTest(key=key,value=repr(value)[:30]):
    bad=copy.deepcopy(c);bad['pdf_preservation'][key]=value
    with self.assertRaises(ValueError):validate_pdf_preservation(bad)
 def test_invalid_preservation_config_never_changes_saved_file(self):
  from bookbridge import settings
  c=config();bad=copy.deepcopy(c);bad['layout']['pdf_preservation']['edge_band_ratio']=0
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);settings.atomic_json(root/'config.json',c);before=(root/'config.json').read_bytes()
   with patch.object(settings,'ROOT',root):
    with self.assertRaises(ValueError):settings.save_config(bad)
   self.assertEqual((root/'config.json').read_bytes(),before)
