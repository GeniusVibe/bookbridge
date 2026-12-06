import json,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from bookbridge import settings

class FileReplace(unittest.TestCase):
 def setUp(self):
  folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.path=Path(folder.name)/'meta.json';settings.atomic_json(self.path,{'state':'reading'})
 def test_a_reader_holding_the_file_only_delays_the_write(self):
  stream=self.path.open(encoding='utf-8');threading.Timer(.05,stream.close).start()
  settings.atomic_json(self.path,{'state':'ready'});self.assertEqual(settings.read_json(self.path),{'state':'ready'})
 def test_a_file_held_for_good_is_still_an_error(self):
  with patch('bookbridge.settings.os.replace',side_effect=PermissionError),patch('bookbridge.settings.time.sleep') as pause,self.assertRaises(PermissionError):settings.atomic_json(self.path,{'state':'ready'})
  self.assertEqual(pause.call_count,6)
 def test_polling_and_writing_the_same_file_never_refuse_each_other(self):
  failures=[];stop=threading.Event()
  def poll():
   while not stop.is_set():
    try:settings.read_json(self.path)
    except Exception as error:failures.append(error);return
  readers=[threading.Thread(target=poll) for _ in range(3)]
  for thread in readers:thread.start()
  end=time.time()+.5;count=0
  while time.time()<end:settings.atomic_json(self.path,{'count':count});count+=1
  stop.set()
  for thread in readers:thread.join()
  self.assertEqual(failures,[]);self.assertEqual(settings.read_json(self.path),{'count':count-1})

if __name__=='__main__':unittest.main()
