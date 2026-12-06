import copy
import unittest
from unittest.mock import patch
import test_bookmarks as fixtures
from bookbridge import annotations,settings,reader_settings

class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.BookmarkTests();self.fixture.setUp();annotations.init()
        self.id=self.fixture.create_txt_book()
        self.body={'id':self.id,'anchor':{'scope':'epub:0','start':0,'end':5,'quote':'Hello'},'color':'yellow','note':'Test'}
    def tearDown(self):self.fixture.tearDown()
    def test_persistence_update_delete_and_ownership(self):
        mark=annotations.save_mark(self.body)['marks'][0]
        self.body.update(color='blue',note='Заметка');again=annotations.save_mark(self.body)['marks']
        self.assertEqual(len(again),1);self.assertEqual(again[0]['id'],mark['id']);self.assertEqual(again[0]['note'],'Заметка')
        other=self.fixture.create_txt_book()
        with self.assertRaises(ValueError):annotations.remove_mark({'id':other,'mark_id':mark['id']})
        self.assertEqual(len(annotations.list_marks(self.id)['marks']),1)
        self.assertEqual(annotations.remove_mark({'id':self.id,'mark_id':mark['id']})['marks'],[])
    def test_anchor_validation_and_emoji_offsets(self):
        for changes in [{'scope':'pdf:1'},{'start':True},{'end':6},{'quote':''},{'quote':'\ud800'}]:
            bad=copy.deepcopy(self.body);bad['anchor'].update(changes)
            with self.assertRaises(ValueError):annotations.save_mark(bad)
        self.body['anchor'].update(quote='📚',end=2)
        self.assertEqual(annotations.save_mark(self.body)['marks'][0]['anchor']['quote'],'📚')
    def test_invalid_colors_notes_and_disabled_plugin(self):
        for changes in [{'color':'url(javascript:1)'},{'note':'x'*2001},{'id':'../file'}]:
            with self.assertRaises(ValueError):annotations.save_mark({**self.body,**changes})
        c=settings.config();next(a for a in c['ui']['reader']['addons'] if a['id']=='selection')['enabled']=False
        with patch.object(annotations,'config',return_value=c):
            with self.assertRaises(ValueError):annotations.save_mark(self.body)
    def test_config_rejects_invalid_palette_and_gestures(self):
        r=settings.config()['ui']['reader'];r=copy.deepcopy(r)
        next(a for a in r['addons'] if a['id']=='selection')['annotations']['colors'][0]['value']='red;display:none'
        with self.assertRaises(ValueError):reader_settings.validate_reader(r)
        r=settings.config()['ui']['reader'];r['gestures']['edge_fraction']=.9
        with self.assertRaises(ValueError):reader_settings.validate_reader(r)
    def test_all_books_view_contains_book_context(self):
        annotations.save_mark(self.body)
        other=self.fixture.create_txt_book();annotations.save_mark({**self.body,'id':other,'note':'Other book'})
        marks=annotations.list_marks()['marks']
        self.assertEqual({m['book_id'] for m in marks},{self.id,other})
        self.assertTrue(all(m['book_title'] for m in marks))
    def test_delete_restore_retains_identity_and_rehighlight_is_safe(self):
        mark=annotations.save_mark(self.body)['marks'][0];payload={'id':self.id,'mark_id':mark['id']}
        annotations.remove_mark(payload);self.assertEqual(annotations.list_marks(self.id)['marks'],[])
        restored=annotations.restore_mark(payload)['marks'][0];self.assertEqual(restored,mark)
        annotations.remove_mark(payload);new={**self.body,'note':'new note','color':'blue'};saved=annotations.save_mark(new)['marks'][0]
        self.assertEqual(saved['id'],mark['id']);again=annotations.restore_mark(payload)['marks'][0];self.assertEqual(again['note'],'new note');self.assertEqual(again['color'],'blue')
        other=self.fixture.create_txt_book()
        with self.assertRaises(ValueError):annotations.restore_mark({'id':other,'mark_id':mark['id']})
    def test_export_preserves_unicode_and_scope_without_runtime_secrets(self):
        import json
        from bookbridge import jobs
        annotations.save_mark({**self.body,'note':'Привет 📚 <script> safe JSON'});result=annotations.export_marks(self.id)
        self.assertEqual(result['filename'],'BookBridge-notes.json');data=result['data'];self.assertEqual(data['version'],1);self.assertEqual(data['marks'][0]['note'],'Привет 📚 <script> safe JSON')
        self.assertEqual(len(data['books']),1)
        with jobs.connection() as db:sha=db.execute('SELECT sha256 FROM books WHERE file_id=?',(self.id,)).fetchone()[0]
        self.assertEqual(data['books'][0]['sha256'],sha);self.assertEqual(set(data),{'type','version','books','marks'})
        self.assertNotIn('provider',json.dumps(data));self.assertNotIn('secrets',json.dumps(data))
        mark=data['marks'][0];annotations.remove_mark({'id':self.id,'mark_id':mark['id']});self.assertEqual(annotations.export_marks(self.id)['data']['marks'],[])
    def test_legacy_annotations_schema_migrates_without_losing_rows(self):
        from bookbridge import jobs
        annotations.save_mark(self.body)
        with jobs.connection() as db:
            db.execute('ALTER TABLE reader_annotations RENAME TO legacy_annotations')
            db.execute('CREATE TABLE reader_annotations(id TEXT PRIMARY KEY,book_id TEXT NOT NULL,anchor TEXT NOT NULL,color TEXT NOT NULL,note TEXT NOT NULL,created REAL NOT NULL,UNIQUE(book_id,anchor))')
            db.execute('INSERT INTO reader_annotations SELECT id,book_id,anchor,color,note,created FROM legacy_annotations');db.execute('DROP TABLE legacy_annotations')
        annotations.init();self.assertEqual(annotations.list_marks(self.id)['marks'][0]['note'],self.body['note'])
