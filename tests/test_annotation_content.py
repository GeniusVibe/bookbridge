import copy,json,unittest
from unittest.mock import patch
from bookbridge import annotations

class AnnotationContentTests(unittest.TestCase):
 def setUp(self):
  self.meta={'format':'epub','pages':1};self.anchor={'scope':'epub:chapter.xhtml','start':0,'end':3,'quote':'A😀'};self.opts={'colors':[{'id':'yellow'}],'note_max_chars':64}
 def test_archive_can_validate_unicode_content_without_any_io_or_enabled_gate(self):
  denied=AssertionError('Pure validation must not access runtime services')
  with patch.object(annotations,'config',side_effect=denied),patch.object(annotations,'options',side_effect=denied),patch.object(annotations.jobs,'connection',side_effect=denied),patch.object(annotations.library,'get_book',side_effect=denied):
   value=annotations.validate_content(self.anchor,'yellow','Заметка',self.meta,self.opts,16)
  self.assertEqual(json.loads(value),self.anchor)
 def test_same_content_rules_cover_bad_utf16_offsets_scopes_colors_and_limits(self):
  cases=[({'end':2},'yellow','ok',self.meta,16),({'scope':'pdf:1'},'yellow','ok',self.meta,16),({},'unknown','ok',self.meta,16),({},'yellow','x'*65,self.meta,16),({},'yellow','ok',self.meta,1),({'start':True},'yellow','ok',self.meta,16),({'scope':'pdf:2'},'yellow','ok',{'format':'pdf','pages':1},16)]
  for delta,color,note,meta,limit in cases:
   with self.subTest(delta=delta,color=color,note_length=len(note),limit=limit):
    anchor={**copy.deepcopy(self.anchor),**delta}
    with self.assertRaises(ValueError):annotations.validate_content(anchor,color,note,meta,self.opts,limit)
