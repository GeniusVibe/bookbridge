import json,unittest,urllib.error
from unittest.mock import patch
from bookbridge import jobs,server
from bookbridge.settings import config,atomic_json
try:from . import test_server
except ImportError:import test_server

class PreviewTests(unittest.TestCase):
 def setUp(self):
  test_server.ServerTests.setUp(self)
  c=config();c['ui']['preview_page_size']=40
  p=patch.object(server,'config',return_value=c)
  p.start();self.patches.append(p)
  self.write_document(105)
 def tearDown(self):
  test_server.ServerTests.tearDown(self)
 def write_document(self,count):
  blocks=[{'id':i,'text':f'Блок {i}','kind':'paragraph','style':{'bold':i==count-1},'rawstyle':'x','html':'<b>'+str(i)+'</b>'} for i in range(count)]
  atomic_json(jobs.file_dir(self.fileid)/'document.json',{'title':'Тестовая книга','path':str(jobs.job_dir(self.id)/'BookBridge.pdf'),'blocks':blocks})
 def preview(self,page=None):
  url=self.base+'/api/preview?id='+self.fileid+('' if page is None else '&page='+str(page))
  try:r=self.client.open(url)
  except urllib.error.HTTPError as e:return e.code,json.loads(e.read())
  with r:return r.status,json.load(r)
 def test_pages_cover_document_once_with_metadata(self):
  responses=[self.preview(n) for n in range(3)]
  self.assertEqual([status for status,_ in responses],[200,200,200])
  bodies=[body for _,body in responses]
  self.assertEqual([(b['title'],b['page'],b['total_pages'],b['total_blocks'],b['page_size']) for b in bodies],[('Тестовая книга',n,3,105,40) for n in range(3)])
  self.assertEqual([len(b['blocks']) for b in bodies],[40,40,25])
  blocks=[block for b in bodies for block in b['blocks']]
  self.assertEqual([block['id'] for block in blocks],list(range(105)))
  self.assertEqual(len({block['text'] for block in blocks}),105)
  self.assertEqual(blocks[-1]['text'],'Блок 104')
  self.assertTrue(blocks[104]['bold'])
  self.assertFalse(any(block['bold'] for block in blocks[:104]))
  for block in blocks:self.assertEqual(set(block),{'id','text','kind','bold'})
 def test_out_of_range_page_rejected(self):
  status,body=self.preview(3)
  self.assertEqual(status,400);self.assertIn('не найдена',body['error'])
 def test_invalid_page_values_rejected(self):
  for page in ('-1','abc','1.2'):
   status,body=self.preview(page)
   self.assertEqual(status,400);self.assertIn('страниц',body['error'])
 def test_missing_page_defaults_to_first(self):
  status,body=self.preview()
  self.assertEqual((status,body['page'],len(body['blocks'])),(200,0,40))
 def test_empty_document_has_no_second_page(self):
  self.write_document(0)
  self.assertEqual(self.preview(1)[0],400)
  status,body=self.preview(0)
  self.assertEqual((status,body['total_blocks'],body['total_pages'],body['blocks']),(200,0,1,[]))
 def test_configured_page_size_splits_document(self):
  c=config();c['ui']['preview_page_size']=7
  with patch.object(server,'config',return_value=c):
   status,body=self.preview()
   self.assertEqual((status,body['total_pages'],body['page_size']),(200,15,7))
   status,last=self.preview(14)
   self.assertEqual((last['page'],len(last['blocks']),last['blocks'][-1]['text']),(14,7,'Блок 104'))
   self.assertEqual(self.preview(15)[0],400)
 def test_invalid_page_size_rejected(self):
  for size in (0,201,True):
   c=config();c['ui']['preview_page_size']=size
   with patch.object(server,'config',return_value=c):
    status,body=self.preview()
    self.assertEqual(status,400);self.assertIn('размер',body['error'])
