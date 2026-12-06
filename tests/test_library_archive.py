"""Тесты плагина library_archive: настоящий круговой экспорт и импорт во временных библиотеках на файлах samples/ (только чтение)."""
import copy
import hashlib
import http.cookiejar
import io
import json
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from bookbridge import annotations, archives, bookmarks, extensions, jobs, library, server, settings
from bookbridge import library_archive as la
from bookbridge.settings import config

SAMPLES = Path(__file__).resolve().parent.parent / 'samples' / 'classics'
if not SAMPLES.is_dir(): raise unittest.SkipTest('real sample books are kept outside the repository')
NAMES = ('alice.en.txt', 'alice.en.epub', 'captains-daughter.ru.fb2', 'captains-daughter.ru.converted.docx')
SECRET = 'SECRET-SENTINEL-sk-live-0123456789'
ALLOWED = re.compile(r'manifest\.json|books/[a-f0-9]{32}/(original\.[a-z0-9]+|marks\.json)')


def activate(root):
    """Подменяет каталог данных и базу, как tests/test_library.py; возвращает функцию отката."""
    (root / 'files').mkdir(exist_ok=True)
    patches = [patch.object(jobs, 'DATA', root), patch.object(jobs, 'DB', root / 'library.sqlite3'), patch.object(library, 'DATA', root)]
    for p in patches:
        p.start()
    jobs.init(); library.init(); annotations.init(); bookmarks.init()
    return lambda: [p.stop() for p in reversed(patches)]


def add_book(name):
    ident = __import__('uuid').uuid4().hex
    directory = jobs.file_dir(ident); directory.mkdir(parents=True)
    target = directory / ('original' + Path(name).suffix.lower())
    target.write_bytes((SAMPLES / name).read_bytes())
    jobs.analyse(ident, target, name)
    assert jobs.getfile(ident)['state'] == 'ready', name
    return ident


def mark(book, start=0, text='Alice', note='заметка'):
    annotations.save_mark({'id': book, 'anchor': {'scope': 'epub:chapter-1', 'start': start, 'end': start + len(text), 'quote': text}, 'color': 'yellow', 'note': note})


def bookmark(book, value='epubcfi(/6/4!/4/2)', label='Глава'):
    bookmarks.save_mark({'id': book, 'location': {'type': 'epub_cfi', 'value': value}, 'label': label})


def snapshot():
    with jobs.connection() as db:
        data = {'books': sorted(r[0] for r in db.execute('SELECT sha256 FROM books')),
                'annotations': sorted(r[0] for r in db.execute('SELECT id FROM reader_annotations WHERE deleted=0')),
                'bookmarks': sorted(r[0] for r in db.execute('SELECT id FROM reader_bookmarks'))}
    data['dirs'] = sorted(p.name for p in (jobs.DATA / 'files').iterdir())
    data['tmp'] = sorted(p.name for p in (jobs.DATA / 'tmp').iterdir()) if (jobs.DATA / 'tmp').exists() else []
    return data


def read_zip(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


def build_zip(members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, data in members.items():
            info = zipfile.ZipInfo('x'); info.filename = name; info.compress_type = zipfile.ZIP_DEFLATED; info.external_attr = 0o600 << 16
            z.writestr(info, data)
    return out.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); base = Path(cls.tmp.name).resolve()
        (base / 'a').mkdir(); stop = activate(base / 'a')
        try:
            cls.ids = {n: add_book(n) for n in NAMES}
            epub, txt, fb2 = cls.ids['alice.en.epub'], cls.ids['alice.en.txt'], cls.ids['captains-daughter.ru.fb2']
            mark(epub, 0, 'Alice', 'первая'); mark(epub, 10, '0123456789', 'вторая'); bookmark(epub)
            mark(txt, 0, 'Alice', 'в тексте'); bookmark(txt, 'epubcfi(/6/8)', 'Текст')
            bookmark(fb2, 'epubcfi(/6/2)', 'Только закладка'); library.update_details(fb2, 'Капитанская дочка', 'Пушкин')
            cls.sha = {n: sha((SAMPLES / n).read_bytes()) for n in NAMES}
            cls.archives = {}
            for kind in ('originals', 'marks', 'books_marks'):
                path = base / (kind + '.zip')
                with open(path, 'wb') as out:
                    la.write_zip(out, la.plan(kind))
                cls.archives[kind] = path
            cls.marks_epub = annotations.list_marks(epub)['marks']
        finally:
            stop()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.stack = []
        self.use()

    def use(self):
        """Новая пустая библиотека вместо текущей; рядом папка work для вспомогательных файлов."""
        if self.stack:
            self.stack.pop()()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve(); self.root = self.top / 'lib'; self.root.mkdir(); (self.top / 'work').mkdir()
        self.stack.append(activate(self.root))
        self.addCleanup(lambda: self.stack and self.stack.pop()())

    def blob(self, kind):
        return self.archives[kind].read_bytes()

    def write(self, name, data):
        path = self.top / 'work' / name; path.write_bytes(data)
        return path

    def by_sha(self):
        with jobs.connection() as db:
            return {r['sha256']: r['file_id'] for r in db.execute('SELECT file_id,sha256 FROM books')}

    # ---------- формат ----------
    def test_manifest_has_version_files_and_sha256_and_originals_are_not_reencoded(self):
        members = read_zip(self.blob('books_marks')); manifest = json.loads(members['manifest.json'])
        self.assertEqual((manifest['type'], manifest['format_version'], manifest['kind']), (la.TYPE, 1, 'books_marks'))
        self.assertEqual(set(members), {f['path'] for f in manifest['files']} | {'manifest.json'})
        for f in manifest['files']:
            self.assertEqual((f['size'], f['sha256']), (len(members[f['path']]), sha(members[f['path']])), f['path'])
        for name in NAMES:
            ident = self.ids[name]; ext = Path(name).suffix.lower()
            self.assertEqual(members[f'books/{ident}/original{ext}'], (SAMPLES / name).read_bytes(), name)
        self.assertEqual(sum(1 for f in manifest['files'] if f['role'] == 'marks'), 3)
        self.assertTrue(all(ALLOWED.fullmatch(n) for n in members))

    def test_three_kinds_from_config_have_the_right_contents(self):
        self.assertEqual([k['id'] for k in config()['library_archive']['kinds']], ['originals', 'marks', 'books_marks'])
        originals, marks = read_zip(self.blob('originals')), read_zip(self.blob('marks'))
        self.assertEqual(len([n for n in originals if '/original.' in n]), 4)
        self.assertFalse([n for n in originals if n.endswith('marks.json')])
        self.assertFalse([n for n in marks if '/original.' in n])
        self.assertEqual(len([n for n in marks if n.endswith('marks.json')]), 3)
        self.assertEqual(len(json.loads(marks['manifest.json'])['books']), 3)

    def test_export_is_streamed_in_small_chunks_to_an_unseekable_stream(self):
        class Sink:
            def __init__(self): self.parts = []; self.largest = 0
            def write(self, data): self.largest = max(self.largest, len(data)); self.parts.append(bytes(data)); return len(data)
            def flush(self): pass
        c = copy.deepcopy(config()); c['library_archive']['chunk_bytes'] = 4096; sink = Sink()
        for n in ('alice.en.epub', 'war-and-peace.en.epub'):
            add_book(n)
        with patch.object(la, 'config', lambda: c):
            la.write_zip(sink, la.plan('books_marks'))
        self.assertGreater((SAMPLES / 'war-and-peace.en.epub').stat().st_size, 400000)
        self.assertLess(sink.largest, 65536)
        path = self.write('stream.zip', b''.join(sink.parts))
        self.assertEqual(la.check(path)['summary']['books'], 2)

    def test_uses_ready_zip_preflight_from_archives_module(self):
        self.assertIs(la.scan, archives.scan)
        self.assertIs(la.read_member, archives.read_member)
        self.assertIs(la.validate_limits, archives.validate_limits)

    # ---------- круговой экспорт и импорт ----------
    def test_round_trip_restores_books_byte_for_byte_with_marks(self):
        result = la.import_file(self.archives['books_marks'])
        self.assertEqual((result['added'], result['duplicates'], result['skipped_count']), (4, 0, 0))
        self.assertEqual((result['annotations'], result['bookmarks']), (3, 3))
        by = self.by_sha()
        self.assertEqual(set(by), set(self.sha.values()))
        for name in NAMES:
            ident = by[self.sha[name]]
            self.assertEqual(ident, self.ids[name])
            self.assertEqual(sha(jobs.original(ident).read_bytes()), self.sha[name], name)
        fb2 = library.get_book(self.ids['captains-daughter.ru.fb2'])
        self.assertEqual((fb2['title'], fb2['author']), ('Капитанская дочка', 'Пушкин'))
        epub = self.ids['alice.en.epub']
        self.assertEqual([(m['anchor']['quote'], m['note']) for m in annotations.list_marks(epub)['marks']], [(m['anchor']['quote'], m['note']) for m in self.marks_epub])
        self.assertEqual([m['label'] for m in bookmarks.list_marks(epub)['marks']], ['Глава'])

    def test_second_import_creates_no_duplicates(self):
        la.import_file(self.archives['books_marks']); first = snapshot()
        with patch.object(jobs, 'analyse', side_effect=AssertionError('known book must not be read again')):
            again = la.import_file(self.archives['books_marks'])
        self.assertEqual((again['added'], again['duplicates'], again['annotations'], again['bookmarks']), (0, 4, 0, 0))
        self.assertEqual(snapshot(), first)
        la.import_file(self.archives['originals']); la.import_file(self.archives['marks'])
        self.assertEqual(snapshot(), first)

    def test_existing_book_with_another_id_is_matched_by_sha256(self):
        epub = add_book('alice.en.epub')
        result = la.import_file(self.archives['books_marks'])
        self.assertEqual((result['added'], result['duplicates']), (3, 1))
        self.assertEqual(sum(1 for v in self.by_sha().values() if v == epub), 1)
        self.assertEqual(len(annotations.list_marks(epub)['marks']), 2)

    def test_marks_only_archive_merges_into_existing_books_and_skips_unknown(self):
        result = la.import_file(self.archives['marks'])
        self.assertEqual((result['added'], result['skipped_count']), (0, 3))
        self.assertEqual(snapshot()['dirs'], [])
        la.import_file(self.archives['originals'])
        self.assertEqual(snapshot()['annotations'], [])
        merged = la.import_file(self.archives['marks'])
        self.assertEqual((merged['added'], merged['annotations'], merged['bookmarks']), (0, 3, 3))

    def test_marks_merge_keeps_local_and_adds_only_new(self):
        la.import_file(self.archives['originals'])
        epub = self.ids['alice.en.epub']
        mark(epub, 0, 'Alice', 'моя заметка'); mark(epub, 30, 'abcde', 'только у меня'); bookmark(epub, 'epubcfi(/6/99)', 'Своя')
        result = la.import_file(self.archives['books_marks'])
        self.assertEqual((result['added'], result['duplicates']), (0, 4))
        notes = sorted(m['note'] for m in annotations.list_marks(epub)['marks'])
        self.assertEqual(notes, sorted(['моя заметка', 'вторая', 'только у меня']))
        self.assertEqual(sorted(m['label'] for m in bookmarks.list_marks(epub)['marks']), ['Глава', 'Своя'])

    def test_removed_annotation_is_restored_from_archive_once(self):
        la.import_file(self.archives['books_marks'])
        epub = self.ids['alice.en.epub']; victim = annotations.list_marks(epub)['marks'][0]
        annotations.remove_mark({'id': epub, 'mark_id': victim['id']})
        self.assertEqual(len(annotations.list_marks(epub)['marks']), 1)
        self.assertEqual(la.import_file(self.archives['books_marks'])['annotations'], 1)
        self.assertEqual(len(annotations.list_marks(epub)['marks']), 2)
        self.assertEqual(la.import_file(self.archives['books_marks'])['annotations'], 0)

    # ---------- повреждения ----------
    def assert_rejected(self, data, fragment=None):
        before = snapshot(); path = self.write('bad.zip', data)
        with self.assertRaises(ValueError) as error:
            la.import_file(path)
        if fragment:
            self.assertIn(fragment, str(error.exception))
        self.assertEqual(snapshot(), before)
        self.assertFalse(list(self.top.rglob('evil*')))
        return error.exception

    def test_damaged_zip_is_rejected_whole_and_changes_nothing(self):
        blob = self.blob('books_marks'); middle = len(blob) // 2
        flipped = bytearray(blob); flipped[middle] ^= 0xFF
        for label, data in (('not a zip', b'plain text, not a zip'), ('truncated', blob[:middle]), ('flipped byte', bytes(flipped)), ('empty', b'')):
            with self.subTest(label):
                self.assert_rejected(data)

    def test_forged_checksum_is_rejected(self):
        members = read_zip(self.blob('books_marks')); manifest = json.loads(members['manifest.json'])
        victim = next(f for f in manifest['files'] if f['role'] == 'original'); fake = '0' * 64
        # 1. Подменена только сумма файла: манифест противоречит сам себе.
        one = copy.deepcopy(manifest); next(f for f in one['files'] if f['path'] == victim['path'])['sha256'] = fake
        self.assert_rejected(build_zip({**members, 'manifest.json': json.dumps(one).encode()}))
        # 2. Согласованно подменены суммы файла и книги: расходятся с настоящими байтами.
        two = copy.deepcopy(manifest); next(f for f in two['files'] if f['path'] == victim['path'])['sha256'] = fake
        next(b for b in two['books'] if f"books/{b['id']}/" in victim['path'])['sha256'] = fake
        self.assert_rejected(build_zip({**members, 'manifest.json': json.dumps(two).encode()}), 'Контрольная сумма')
        # 3. Подменено содержимое файла при целой структуре ZIP.
        self.assert_rejected(build_zip({**members, victim['path']: members[victim['path']] + b'tail'}))
        self.assert_rejected(build_zip({**members, victim['path']: members[victim['path']][:-1] + b'X'}), 'Контрольная сумма')

    def test_paths_leaving_the_directory_and_foreign_files_are_rejected(self):
        members = read_zip(self.blob('books_marks')); manifest = json.loads(members['manifest.json'])
        for name in ('../evil.txt', 'books/../../evil.txt', '/evil.txt', 'a\\evil.txt', 'books/%2e%2e/evil.txt', 'books/a//evil.txt', 'evil\x01.txt'):
            with self.subTest(name):
                self.assert_rejected(build_zip({**members, name: b'boom'}))
        # Корректное имя, перечисленное в манифесте, но не из разрешённого набора books/<id>/...
        forged = copy.deepcopy(manifest); forged['files'].append({'path': 'secrets.json', 'size': 4, 'sha256': sha(b'boom'), 'role': 'original'})
        self.assert_rejected(build_zip({**members, 'secrets.json': b'boom', 'manifest.json': json.dumps(forged).encode()}), 'Манифест')
        # Лишний файл, которого нет в манифесте.
        self.assert_rejected(build_zip({**members, 'books/' + 'a' * 32 + '/marks.json': b'{}'}), 'не совпадает')

    def test_missing_manifest_and_wrong_format_version(self):
        members = read_zip(self.blob('books_marks'))
        self.assert_rejected(build_zip({k: v for k, v in members.items() if k != 'manifest.json'}), 'манифеста')
        manifest = json.loads(members['manifest.json']); manifest['format_version'] = 99
        self.assert_rejected(build_zip({**members, 'manifest.json': json.dumps(manifest).encode()}), 'Версия формата')
        manifest['format_version'] = 1; manifest['type'] = 'something.else'
        self.assert_rejected(build_zip({**members, 'manifest.json': json.dumps(manifest).encode()}), 'не архив')

    def test_size_entry_count_and_zip_bomb_limits(self):
        blob = self.blob('books_marks'); c = copy.deepcopy(config())
        for key, value in (('max_member_bytes', 1024), ('max_entries', 3), ('max_total_bytes', 4096)):
            limits = dict(c['library_archive']['limits']); limits[key] = value; limits['max_member_bytes'] = min(limits['max_member_bytes'], limits['max_total_bytes'])
            d = copy.deepcopy(c); d['library_archive']['limits'] = limits
            with self.subTest(key), patch.object(la, 'config', lambda d=d: d):
                self.assert_rejected(blob)
        bomb = {'manifest.json': b'{}', 'books/' + 'a' * 32 + '/original.txt': b'\0' * 40_000_000}
        self.assert_rejected(build_zip(bomb), 'сжат')

    def test_unreadable_book_is_skipped_and_cleaned_up_while_others_import(self):
        members = read_zip(self.blob('originals')); manifest = json.loads(members['manifest.json'])
        broken = b'this is not an epub'; entry = next(b for b in manifest['books'] if b['ext'] == 'epub')
        path = f"books/{entry['id']}/original.epub"
        file = next(f for f in manifest['files'] if f['path'] == path)
        file.update(size=len(broken), sha256=sha(broken)); entry['sha256'] = sha(broken)
        result = la.import_file(self.write('mixed.zip', build_zip({**members, path: broken, 'manifest.json': json.dumps(manifest).encode()})))
        self.assertEqual((result['added'], result['skipped_count']), (3, 1))
        self.assertNotIn(entry['id'], snapshot()['dirs'])
        self.assertNotIn(sha(broken), snapshot()['books'])

    def test_unexpected_failure_rolls_everything_back(self):
        before = snapshot(); original = jobs.analyse; calls = []

        def flaky(*args):
            calls.append(args[0])
            if len(calls) == 3:
                raise RuntimeError('disk exploded')
            return original(*args)
        with patch.object(jobs, 'analyse', flaky), self.assertRaises(RuntimeError):
            la.import_file(self.archives['books_marks'])
        self.assertEqual(len(calls), 3)
        self.assertEqual(snapshot(), before)

    # ---------- секреты ----------
    def test_secrets_tokens_and_connection_settings_never_enter_an_archive(self):
        with patch.object(settings, 'DATA', self.root):
            settings.put_secret('key:openai', SECRET); settings.put_secret('chatgpt_active', SECRET)
        (self.root / 'config.json').write_text(json.dumps({'providers': [{'api_key': SECRET}]}), encoding='utf-8')
        book = add_book('alice.en.txt'); mark(book, 0, 'Alice', 'обычная заметка'); bookmark(book)
        (jobs.file_dir(book) / 'token.txt').write_text(SECRET, encoding='utf-8'); (jobs.file_dir(book) / 'oauth.json').write_text(json.dumps({'access_token': SECRET}), encoding='utf-8')
        (self.root / 'backups').mkdir(); (self.root / 'backups' / 'old.zip').write_bytes(SECRET.encode())
        self.assertTrue((self.root / 'secrets.json').exists())
        blobs = []
        for kind in ('originals', 'marks', 'books_marks'):
            out = io.BytesIO(); la.write_zip(out, la.plan(kind)); blobs.append(out.getvalue())
        for blob in blobs:
            members = read_zip(blob)
            self.assertTrue(all(ALLOWED.fullmatch(n) for n in members), list(members))
            self.assertNotIn(SECRET.encode(), blob + b''.join(members.values()))
            for word in ('api_key', 'access_token', 'secrets', 'providers', 'oauth'):
                self.assertNotIn(word.encode(), members['manifest.json'], word)
        made = la.make_backup()
        members = read_zip((self.root / 'backups' / made['name']).read_bytes())
        self.assertTrue(all(ALLOWED.fullmatch(n) for n in members))
        self.assertNotIn(SECRET.encode(), b''.join(members.values()))

    def test_linked_book_is_kept_as_metadata_and_marks_without_the_big_file(self):
        book = add_book('alice.en.epub'); mark(book, 0, 'Alice', 'пометка к книге из папки'); bookmark(book)
        directory = jobs.file_dir(book); jobs.original(book).unlink()
        (directory / 'link.json').write_text(json.dumps({'path': 'D:/Books/alice.epub', 'token': SECRET}), encoding='utf-8')
        p = la.plan('books_marks'); out = io.BytesIO(); stats = la.write_zip(out, p); members = read_zip(out.getvalue())
        manifest = json.loads(members['manifest.json']); entry = manifest['books'][0]
        self.assertEqual((entry['stored'], entry['linked'], entry['reason'], entry['ext']), ('metadata', True, 'linked', None))
        self.assertEqual(entry['sha256'], self.sha['alice.en.epub'])
        self.assertEqual(stats['metadata_only'], 1)
        self.assertFalse([n for n in members if '/original.' in n]); self.assertIn(f'books/{book}/marks.json', members)
        self.assertNotIn(SECRET.encode(), out.getvalue())
        blob = self.write('linked.zip', out.getvalue())
        # Та же книга есть в библиотеке (по SHA-256): пометки сливаются.
        self.use(); epub = add_book('alice.en.epub')
        merged = la.import_file(blob)
        self.assertEqual((merged['added'], merged['duplicates'], merged['annotations'], merged['bookmarks']), (0, 1, 1, 1))
        self.assertEqual(len(annotations.list_marks(epub)['marks']), 1)
        # В пустую библиотеку файл взять неоткуда: честный отказ для этой книги, ничего не создано.
        self.use(); empty = la.import_file(blob)
        self.assertEqual((empty['added'], empty['skipped_count']), (0, 1)); self.assertIn('папк', empty['skipped'][0]['reason'])
        self.assertEqual(snapshot()['dirs'], [])

    def test_oversized_originals_are_listed_in_manifest_as_metadata(self):
        add_book('alice.en.txt'); add_book('alice.en.epub')
        c = copy.deepcopy(config()); c['library_archive']['limits']['max_member_bytes'] = 180000
        with patch.object(la, 'config', lambda: c):
            out = io.BytesIO(); stats = la.write_zip(out, la.plan('originals'))
        manifest = json.loads(read_zip(out.getvalue())['manifest.json'])
        self.assertEqual(sorted(b['reason'] or 'file' for b in manifest['books']), sorted(['too_large' if (SAMPLES / b['name']).stat().st_size > 180000 else 'file' for b in manifest['books']]))
        self.assertEqual(stats['reasons'], {'too_large': 1})
        self.assertEqual(stats['metadata_only'], 1)

    # ---------- резервные копии ----------
    def backup_config(self, **backup):
        c = copy.deepcopy(config()); c['library_archive']['backup'].update(backup)
        p = patch.object(la, 'config', lambda: c); p.start(); self.addCleanup(p.stop)
        return c

    def test_backup_keeps_last_k_copies_and_restores_through_import(self):
        self.backup_config(keep=2)
        for n in NAMES[:2]:
            add_book(n)
        epub = next(r['id'] for r in library.list_books()['books'] if r['format'] == 'epub'); mark(epub, 0, 'Alice', 'в копию'); bookmark(epub)
        names = []
        for _ in range(3):
            made = la.make_backup(); names.append(made['name']); time.sleep(0.01)
        folder = self.root / 'backups'
        self.assertEqual(sorted(p.name for p in folder.glob('*.zip')), sorted(names[1:]))
        self.assertFalse(list(folder.glob('*.part')))
        rows = la.list_backups()
        self.assertEqual([r['name'] for r in rows], names[:0:-1])
        self.assertEqual((rows[0]['books'], rows[0]['metadata_only']), (2, 0))
        # Копию переносят в новую пустую библиотеку и восстанавливают тем же импортом.
        blob = (folder / names[2]).read_bytes()
        self.use(); (self.root / 'backups').mkdir(); (self.root / 'backups' / names[2]).write_bytes(blob)
        result = la.restore(names[2])
        self.assertEqual((result['added'], result['annotations'], result['bookmarks']), (2, 1, 1))
        by = self.by_sha()
        for n in NAMES[:2]:
            self.assertEqual(sha(jobs.original(by[self.sha[n]]).read_bytes()), self.sha[n])
        for bad in ('../x.zip', 'nope.zip', names[2] + '/..', 'bookbridge-backup-1.zip'):
            with self.assertRaises(ValueError):
                la.restore(bad)

    def test_schedule_every_n_days_zero_disables(self):
        add_book('alice.en.txt'); self.backup_config(every_days=0)
        self.assertFalse(la.due()); self.assertFalse(la.tick())
        self.backup_config(every_days=2)
        self.assertTrue(la.due())
        self.assertTrue(la.tick()); self.assertEqual(la.status()['state'], 'done'); self.assertEqual(len(la.list_backups()), 1)
        self.assertFalse(la.due()); self.assertFalse(la.tick()); self.assertEqual(len(la.list_backups()), 1)
        newest = (self.root / 'backups').glob('*.zip'); newest = next(newest).stat().st_mtime
        self.assertFalse(la.due(newest + 2 * 86400 - 5)); self.assertTrue(la.due(newest + 2 * 86400))
        self.assertTrue(la.state()['next'] > newest)
        la._BUSY.acquire()
        try:
            self.assertFalse(la.tick())
        finally:
            la._BUSY.release()

    def test_scheduler_thread_starts_once(self):
        gate = threading.Event(); started = []
        self.addCleanup(lambda: (gate.set(), la._SCHED.update(thread=None)))
        with patch.object(la, '_loop', lambda: (started.append(1), gate.wait(5))):
            la.start_scheduler(); la.start_scheduler(); time.sleep(0.1)
        self.assertEqual(len(started), 1)

    # ---------- настройки ----------
    def test_validator_accepts_shipped_config_and_rejects_bad_values(self):
        c = config(); la.validate(c); extensions.validate(c)
        row = next(r for r in c['plugins']['builtins'] if r['id'] == 'library_archive')
        self.assertEqual((row['routes'], row['boot'], row['hooks']), ('/api/library_archive/', 'plugins/library-archive.mjs', {'startup': 'start_scheduler'}))
        for path, value in ((('labels', 'menu'), ''), (('kinds',), []), (('backup', 'keep'), 0), (('backup', 'every_days'), -1), (('backup', 'kind'), 'nope'), (('backup', 'folder'), '../x'),
                            (('limits', 'max_total_bytes'), 2 ** 40), (('chunk_bytes',), 1), (('opds', 'page_size'), 0), (('stored_formats',), 'pdf')):
            bad = copy.deepcopy(c); target = bad['library_archive']
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path), self.assertRaises(ValueError):
                la.validate(bad)
        missing = copy.deepcopy(c); del missing['library_archive']
        with self.assertRaises(ValueError):
            la.validate(missing)


class HttpTests(unittest.TestCase):
    """Настоящий сервер на свободном порту с временными данными: доступ по куки, потоковое скачивание, загрузка, OPDS."""
    def setUp(self):
        self.stop = []
        self.use()
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        self.base = f'http://127.0.0.1:{httpd.server_port}'
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.client.open(self.base + '/').read()

    def use(self):
        if self.stop:
            self.stop.pop()()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(); self.stop.append(activate(self.root))
        self.addCleanup(lambda: self.stop and self.stop.pop()())

    def get(self, path, client=None):
        return (client or self.client).open(self.base + path)

    def post(self, path, data, kind='application/json'):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        return self.client.open(urllib.request.Request(self.base + path, body, {'Origin': self.base, 'Content-Type': kind}))

    def error(self, call):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            call()
        body = caught.exception.read()
        return caught.exception.code, json.loads(body) if body.startswith(b'{') else body

    def finish(self):
        for _ in range(400):
            state = json.load(self.get('/api/library_archive/status'))
            if state['state'] != 'running':
                return state
            time.sleep(0.05)
        self.fail('операция не завершилась')

    def test_every_route_requires_the_session_cookie(self):
        plain = urllib.request.build_opener()
        for path in ('/api/library_archive/export?kind=originals', '/api/library_archive/opds', '/api/library_archive/state', '/api/library_archive/status', '/api/library_archive/backup?name=x.zip'):
            with self.subTest(path):
                self.assertEqual(self.error(lambda: self.get(path, plain))[0], 403)
        request = urllib.request.Request(self.base + '/api/library_archive/import', b'PK', {'Origin': self.base})
        self.assertEqual(self.error(lambda: plain.open(request))[0], 403)
        self.assertEqual(self.error(lambda: plain.open(urllib.request.Request(self.base + '/api/library_archive/backup', b'{}', {'Origin': 'https://evil.invalid'})))[0], 403)

    def test_export_over_http_import_into_other_library_and_opds(self):
        ids = {n: add_book(n) for n in NAMES[:3]}
        mark(ids['alice.en.epub'], 0, 'Alice', 'по сети'); bookmark(ids['alice.en.epub'])
        response = self.get('/api/library_archive/export?kind=books_marks')
        self.assertEqual(response.headers['Content-Type'], 'application/zip'); self.assertIn('attachment; filename="bookbridge-books_marks-library-', response.headers['Content-Disposition'])
        blob = response.read()
        self.assertEqual(len(json.loads(read_zip(blob)['manifest.json'])['books']), 3)
        single = self.get('/api/library_archive/export?kind=originals&id=' + ids['alice.en.txt']).read()
        self.assertEqual([b['id'] for b in json.loads(read_zip(single)['manifest.json'])['books']], [ids['alice.en.txt']])
        self.assertEqual(self.error(lambda: self.get('/api/library_archive/export?kind=nope'))[0], 400)
        self.assertEqual(self.error(lambda: self.get('/api/library_archive/export?kind=marks&id=' + '0' * 32))[0], 400)
        # OPDS: Atom, название, автор, ссылка на файл и обложка; файл скачивается по ссылке.
        library.update_details(ids['alice.en.txt'], 'Alice в сети', 'Кэрролл')
        feed = self.get('/api/library_archive/opds'); self.assertIn('application/atom+xml', feed.headers['Content-Type'])
        ns = {'a': 'http://www.w3.org/2005/Atom'}; root = ET.fromstring(feed.read())
        entries = root.findall('a:entry', ns); self.assertEqual(len(entries), 3)
        row = next(e for e in entries if e.find('a:title', ns).text == 'Alice в сети')
        self.assertEqual(row.find('a:author/a:name', ns).text, 'Кэрролл')
        links = {l.get('rel'): l.get('href') for l in row.findall('a:link', ns)}
        self.assertEqual(links['http://opds-spec.org/acquisition'], '/api/source?id=' + ids['alice.en.txt'])
        self.assertIn('/api/library/cover?id=', links['http://opds-spec.org/image'])
        self.assertEqual(self.get(links['http://opds-spec.org/acquisition']).read(), (SAMPLES / 'alice.en.txt').read_bytes())
        found = ET.fromstring(self.get('/api/library_archive/opds?q=%D0%BA%D1%8D%D1%80%D1%80%D0%BE%D0%BB%D0%BB').read()).findall('a:entry', ns)
        self.assertEqual([e.find('a:title', ns).text for e in found], ['Alice в сети'])
        self.assertIn(b'OpenSearchDescription', self.get('/api/library_archive/opds/search.xml').read())
        # Импорт в другую пустую библиотеку: тот же сервер, новые данные.
        self.use()
        started = json.load(self.post('/api/library_archive/import', blob, 'application/zip'))
        self.assertEqual((started['started'], started['summary']['books']), (True, 3))
        done = self.finish(); self.assertEqual(done['state'], 'done')
        self.assertEqual((done['result']['added'], done['result']['annotations'], done['result']['bookmarks']), (3, 1, 1))
        for name in NAMES[:3]:
            self.assertEqual(sha(jobs.original(ids[name]).read_bytes()), sha((SAMPLES / name).read_bytes()))
        self.assertEqual(snapshot()['tmp'], [])
        again = json.load(self.post('/api/library_archive/import', blob, 'application/zip')); self.assertTrue(again['started'])
        self.assertEqual(self.finish()['result']['duplicates'], 3)

    def test_damaged_upload_is_a_400_and_nothing_changes(self):
        add_book('alice.en.txt'); out = io.BytesIO(); la.write_zip(out, la.plan('books_marks'))
        data = out.getvalue(); self.use(); before = snapshot()
        for label, payload in (('garbage', b'garbage' * 10), ('truncated', data[:len(data) // 2]), ('empty', b'')):
            with self.subTest(label):
                code, body = self.error(lambda payload=payload: self.post('/api/library_archive/import', payload, 'application/zip'))
                self.assertEqual(code, 400); self.assertTrue(re.search('[А-Яа-я]', body['error']), body)
                self.assertEqual(snapshot(), before); self.assertEqual(self.finish()['state'], 'idle')
                self.assertTrue(la._BUSY.acquire(blocking=False)); la._BUSY.release()

    def test_second_operation_is_refused_while_one_runs(self):
        la._BUSY.acquire()
        try:
            code, body = self.error(lambda: self.post('/api/library_archive/backup', {}))
            self.assertEqual(code, 400); self.assertIn('Дождитесь', body['error'])
            code, body = self.error(lambda: self.post('/api/library_archive/import', b'PK', 'application/zip'))
            self.assertEqual(code, 400)
        finally:
            la._BUSY.release()

    def test_backup_button_download_and_restore_over_http(self):
        for n in NAMES[:2]:
            add_book(n)
        self.assertTrue(json.load(self.post('/api/library_archive/backup', {}))['started'])
        done = self.finish(); self.assertEqual((done['state'], done['result']['books']), ('done', 2))
        self.assertTrue(la._BUSY.acquire(blocking=False)); la._BUSY.release()
        state = json.load(self.get('/api/library_archive/state')); self.assertEqual(len(state['backups']), 1)
        name = state['backups'][0]['name']
        blob = self.get('/api/library_archive/backup?name=' + name).read()
        self.assertEqual(blob, (self.root / 'backups' / name).read_bytes())
        self.assertEqual(self.error(lambda: self.get('/api/library_archive/backup?name=../config.json'))[0], 400)
        self.assertEqual(self.error(lambda: self.post('/api/library_archive/restore', {'name': 'nope.zip'}))[0], 400)
        self.assertTrue(json.load(self.post('/api/library_archive/restore', {'name': name}))['started'])
        again = self.finish(); self.assertEqual((again['state'], again['result']['added'], again['result']['duplicates']), ('done', 0, 2))
        self.assertEqual(len(snapshot()['books']), 2)


if __name__ == '__main__':
    unittest.main()
