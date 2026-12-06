import contextlib
import hashlib
import http.cookiejar
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import fitz

from bookbridge import annotations, jobs, library, server
from bookbridge.settings import config


def make_text(count=105, marker='Текст'):
    return '\n\n'.join(f'{marker} абзаца {i}. Дополнительный текст.' for i in range(1, count + 1))


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / 'files').mkdir()
        self.patches = [
            patch.object(jobs, 'DATA', self.root),
            patch.object(jobs, 'DB', self.root / 'library.sqlite3'),
            patch.object(library, 'DATA', self.root),
            patch.object(library, 'config', lambda: {'ui': {'preview_page_size': 40, 'library': {'metadata_max_chars': 200}}}),
        ]
        for p in self.patches:
            p.start()
        jobs.init()
        library.init()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def symlink(self, link, target):
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('symbolic links are not supported')

    def create_book(self, identity=None, name=None, text=None):
        identity = identity or uuid.uuid4().hex
        name = name or 'книга.txt'
        if text is None:
            text = make_text(marker=name)
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True, exist_ok=True)
        original = directory / 'original.txt'
        original.write_text(text, encoding='utf-8', newline=chr(10))
        jobs.analyse(identity, original, name)
        return identity, original

    def create_pdf_book(self, identity=None, name='PDF Книга.pdf'):
        identity = identity or uuid.uuid4().hex
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True, exist_ok=True)
        original = directory / 'original.pdf'
        doc = fitz.open()
        try:
            for i in range(3):
                page = doc.new_page()
                page.insert_text((72, 72), f'Page {i + 1}')
            doc.save(str(original))
        finally:
            doc.close()
        jobs.analyse(identity, original, name)
        return identity, original

    def test_text_pages_position_hash_and_persistence(self):
        self.assertEqual(library.config()['ui']['preview_page_size'], 40)
        book, original = self.create_book(name='Основная книга.txt')
        meta = jobs.getfile(book)
        self.assertEqual(meta['state'], 'ready')
        self.assertEqual(meta['blocks'], 105)
        self.assertEqual(len(jobs.document(book)['blocks']), 105)
        public = library.register(book)
        self.assertEqual(public['id'], book)
        self.assertEqual(public['position'], 0)
        before = hashlib.sha256(original.read_bytes()).hexdigest()
        library.set_position(book, 2)
        after = hashlib.sha256(original.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertEqual(library.get_book(book)['position'], 2)
        with self.assertRaises(ValueError):
            library.set_position(book, 3)
        library.set_position(book, 1)
        library.init()
        with contextlib.closing(jobs.connection()) as c:
            row = c.execute('SELECT position FROM books WHERE file_id=?', (book,)).fetchone()
        self.assertEqual(row['position'], 1)
        self.assertEqual(library.get_book(book)['position'], 1)

    def test_cyrillic_casefold_and_like_literals(self):
        case_id, _ = self.create_book(name='ПРИВЕТ МИР.txt', text=make_text(marker='Привет Мир'))
        library.register(case_id)
        ids = [b['id'] for b in library.list_books('привет мир')['books']]
        self.assertIn(case_id, ids)
        percent_id, _ = self.create_book(name='100%.txt')
        underscore_id, _ = self.create_book(name='под_чёрк.txt')
        plain_id, _ = self.create_book(name='обычная книга.txt')
        for book_id in (percent_id, underscore_id, plain_id):
            library.register(book_id)
        self.assertEqual([b['id'] for b in library.list_books('%')['books']], [percent_id])
        self.assertEqual([b['id'] for b in library.list_books('_')['books']], [underscore_id])
        with self.assertRaises(ValueError):
            library.list_books('x' * 201)

    def test_duplicate_bytes_keep_first_book_and_sources(self):
        text = make_text(marker='Дубликат')
        first, original_first = self.create_book(name='Первая.txt', text=text)
        second, original_second = self.create_book(name='Вторая.txt', text=text)
        public_first = library.register(first)
        public_second = library.register(second)
        self.assertEqual(public_first['id'], first)
        self.assertEqual(public_second['id'], first)
        books = library.list_books()['books']
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]['id'], first)
        self.assertTrue(original_first.exists())
        self.assertTrue(original_second.exists())
        self.assertEqual(original_first.read_bytes(), text.encode('utf-8'))
        self.assertEqual(original_second.read_bytes(), text.encode('utf-8'))
        self.assertEqual(jobs.getfile(second)['name'], 'Вторая.txt')

    def test_pdf_pages_and_position_limits(self):
        book, _ = self.create_pdf_book()
        meta = jobs.getfile(book)
        self.assertEqual(meta['format'], 'pdf')
        self.assertEqual(meta['pages'], 3)
        public = library.register(book)
        self.assertEqual(public['pages'], 3)
        self.assertEqual(public['position'], 0)
        library.set_position(book, 2)
        self.assertEqual(library.get_book(book)['position'], 2)
        with self.assertRaises(ValueError):
            library.set_position(book, 3)

    def test_invalid_position_values_and_unknown_ids(self):
        book, _ = self.create_book(name='Границы.txt')
        library.register(book)
        for bad in (True, 1.0, -1):
            with self.assertRaises(ValueError):
                library.set_position(book, bad)
        with self.assertRaises(ValueError):
            library.get_book('x' * 32)
        with self.assertRaises(ValueError):
            library.get_book('../' * 10)
        with self.assertRaises(ValueError):
            library.set_position('f' * 32, 0)
        not_ready = '1' * 32
        directory = jobs.file_dir(not_ready)
        directory.mkdir(parents=True)
        (directory / 'meta.json').write_text(json.dumps({'id': not_ready, 'name': 'bad.txt', 'state': 'processing'}), encoding='utf-8')
        with self.assertRaises(ValueError):
            library.register(not_ready)
        missing_original = '2' * 32
        directory = jobs.file_dir(missing_original)
        directory.mkdir(parents=True)
        (directory / 'meta.json').write_text(json.dumps({'id': missing_original, 'name': 'missing.txt', 'state': 'ready', 'format': 'txt', 'pages': 0, 'characters': 0}), encoding='utf-8')
        (directory / 'document.json').write_text(json.dumps({'title': 'missing', 'blocks': []}), encoding='utf-8')
        with self.assertRaises(ValueError):
            library.register(missing_original)

    def test_symlink_directory_and_original_rejected(self):
        outside_dir = self.root / 'outside_dir'
        outside_dir.mkdir()
        linked_dir_id = '3' * 32
        link = jobs.file_dir(linked_dir_id)
        self.symlink(link, outside_dir)
        with self.assertRaises(ValueError):
            library.register(linked_dir_id)
        book, original = self.create_book(name='Ссылка файл.txt')
        outside_file = self.root / 'outside.txt'
        outside_file.write_text('вне', encoding='utf-8')
        original.unlink()
        self.symlink(original, outside_file)
        with self.assertRaises(ValueError):
            library.register(book)

    def test_backfill_ready_corrupt_document_and_other_book(self):
        valid_id = '4' * 32
        self.create_book(valid_id, name='Backfill Valid.txt')
        with contextlib.closing(jobs.connection()) as c:
            c.execute('DELETE FROM books WHERE file_id=?', (valid_id,))
            c.commit()
        corrupt_id = '5' * 32
        corrupt_dir = jobs.file_dir(corrupt_id)
        corrupt_dir.mkdir(parents=True)
        (corrupt_dir / 'meta.json').write_text(json.dumps({'id': corrupt_id, 'name': 'corrupt.txt', 'state': 'ready'}), encoding='utf-8')
        (corrupt_dir / 'document.json').write_text('{bad', encoding='utf-8')
        with self.assertLogs(level='WARNING') as logs:
            result = library.backfill()
        self.assertEqual(result['added'], 1)
        self.assertEqual(result['failed'], 1)
        self.assertTrue(any('Backfill failed' in line and 'JSONDecodeError' in line for line in logs.output))
        ids = [b['id'] for b in library.list_books()['books']]
        self.assertIn(valid_id, ids)
        self.assertNotIn(corrupt_id, ids)
        result = library.backfill()
        self.assertEqual(result['added'], 0)
        self.assertEqual(result['failed'], 1)
        self.assertEqual([b['id'] for b in library.list_books()['books']], ids)

    def test_duplicate_backfill_keeps_positions_and_order(self):
        first, _ = self.create_book(name='Порядок Один.txt')
        second, _ = self.create_book(name='Порядок Два.txt')
        library.register(first)
        library.register(second)
        library.set_position(first, 1)
        before = [(b['id'], b['position']) for b in library.list_books()['books']]
        first_result = library.backfill()
        second_result = library.backfill()
        self.assertEqual(first_result['added'], 0)
        self.assertEqual(first_result['failed'], 0)
        self.assertEqual(second_result['added'], 0)
        self.assertEqual(second_result['failed'], 0)
        after = [(b['id'], b['position']) for b in library.list_books()['books']]
        self.assertEqual(before, after)

    def test_upgrade_existing_library_table(self):
        with jobs.connection() as c:
            c.execute('DROP TABLE books')
            c.execute('CREATE TABLE books(file_id TEXT PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, title TEXT NOT NULL, name TEXT NOT NULL, format TEXT NOT NULL, pages INT, characters INT, added REAL, opened REAL, position INT NOT NULL DEFAULT 0, search TEXT NOT NULL)')
            c.execute('INSERT INTO books(file_id,sha256,title,name,format,search) VALUES(?,?,?,?,?,?)', ('a'*32, 'hash', 'Книга', 'book.txt', 'txt', 'книга'))
        library.init(); library.init()
        book = library.get_book('a'*32)
        self.assertEqual((book['title'], book['author'], book['trashed']), ('Книга', '', False))
        self.assertIsNone(book['location'])

    def test_details_trash_restore_preserve_original_and_backfill(self):
        book, original = self.create_book(name='Книга для проверки.txt')
        library.register(book)
        before = hashlib.sha256(original.read_bytes()).hexdigest()
        annotations.init()
        color = annotations.options()['colors'][0]['id']
        annotations.save_mark({'id': book, 'anchor': {'scope': 'epub:chapter', 'start': 0, 'end': 4, 'quote': 'Тест'}, 'color': color, 'note': 'Заметка'})
        updated = library.update_details(book, '  Название  ', '  Автор  ')
        self.assertEqual((updated['title'], updated['author']), ('Название', 'Автор'))
        self.assertEqual(library.list_books('автор')['books'][0]['id'], book)
        library.set_position(book, 1)
        library.set_trashed(book, True)
        self.assertEqual(library.list_books()['books'], [])
        self.assertEqual(library.list_books(trashed=True)['books'][0]['id'], book)
        self.assertTrue(library.register(book)['trashed'])
        library.backfill()
        library.init()
        self.assertTrue(library.get_book(book)['trashed'])
        self.assertFalse(library.set_trashed(book, False)['trashed'])
        self.assertEqual(library.get_book(book)['position'], 1)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), before)
        self.assertEqual(annotations.list_marks(book)['marks'][0]['note'], 'Заметка')
        for title, author in [('', ''), ('ok', 'x' * 201), ('😀' * 101, ''), ('bad\nname', ''), ('\ud800', ''), (None, '')]:
            with self.assertRaises(ValueError): library.update_details(book, title, author)
        for value in ('true', 1, None):
            with self.assertRaises(ValueError): library.set_trashed(book, value)

    def test_http_library_api_real_server(self):
        book, original = self.create_book(name='HTTP Книга.txt')
        digest = hashlib.sha256(original.read_bytes()).hexdigest()
        library.register(book)
        static = self.root / 'static'
        static.mkdir(exist_ok=True)
        (static / 'index.html').write_text('<html>BookBridge</html>', encoding='utf-8')
        root_patch = patch.object(server, 'ROOT', self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        base = f'http://127.0.0.1:{httpd.server_port}'
        client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        client.open(base + '/').read()
        url = base + '/api/library?q=' + urllib.parse.quote('http')
        payload = json.load(client.open(url))
        self.assertIn(book, [b['id'] for b in payload['books']])
        body = {'id': book, 'page': 1}
        request = urllib.request.Request(base + '/api/library/position', json.dumps(body).encode(), {'Origin': base, 'Content-Type': 'application/json'})
        response = json.load(client.open(request))
        self.assertEqual(response.get('id'), book)
        self.assertEqual(response.get('position'), 1)
        self.assertEqual(library.get_book(book)['position'], 1)
        def post(path, data):
            req = urllib.request.Request(base + path, json.dumps(data).encode(), {'Origin': base, 'Content-Type': 'application/json'})
            return json.load(client.open(req))
        self.assertEqual(post('/api/library/details', {'id': book, 'title': 'Новое', 'author': 'Автор'})['author'], 'Автор')
        self.assertTrue(post('/api/library/trash', {'id': book, 'trashed': True})['trashed'])
        self.assertEqual(json.load(client.open(base + '/api/library'))['books'], [])
        self.assertEqual(json.load(client.open(base + '/api/library?trash=1'))['books'][0]['id'], book)
        self.assertFalse(post('/api/library/trash', {'id': book, 'trashed': False})['trashed'])
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), digest)
        body = {'id': book, 'page': 3}
        request = urllib.request.Request(base + '/api/library/position', json.dumps(body).encode(), {'Origin': base, 'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.open(request)
        self.assertEqual(error.exception.code, 400)
        error.exception.read()
        self.assertEqual(library.get_book(book)['position'], 1)
        body = {'id': book, 'page': 0}
        request = urllib.request.Request(base + '/api/library/position', json.dumps(body).encode(), {'Origin': 'https://attacker.invalid', 'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.open(request)
        self.assertEqual(error.exception.code, 403)
        error.exception.read()
        self.assertEqual(library.get_book(book)['position'], 1)


if __name__ == '__main__':
    unittest.main()
