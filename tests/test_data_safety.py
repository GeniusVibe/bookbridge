"""Сценарии потери данных: перенос папки, сбой на середине, копия и восстановление, отказ диска, чужой адрес и телефон."""
import http.server
import json
import shutil
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
from lxml import etree

from bookbridge import documents, jobs, library, reader_books, server, settings
from bookbridge import library_archive as la
from tests.test_library_archive import activate, add_book, mark


class Library(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name); self.addCleanup(activate(self.root))

    def backups(self, keep):
        c = settings.config(); c['library_archive']['backup'].update(keep=keep)
        for target in (la, settings):
            stop = patch.object(target, 'config', return_value=c); stop.start(); self.addCleanup(stop.stop)
        self.folder = self.root / 'backups'
        stop = patch.object(la, '_folder', return_value=self.folder); stop.start(); self.addCleanup(stop.stop)

    def test_a_moved_folder_keeps_the_book_and_its_pictures(self):
        book = add_book('alice.en.epub'); folder = jobs.file_dir(book); card = folder / 'document.json'
        doc = json.loads(card.read_text(encoding='utf-8')); old = 'D:\\\\old place\\\\data\\\\files\\\\' + book
        raw = card.read_text(encoding='utf-8').replace(json.dumps(str(folder))[1:-1], old); self.assertIn('old place', raw); card.write_text(raw, encoding='utf-8')
        moved = jobs.document(book)
        self.assertEqual(Path(moved['path']), jobs.original(book)); self.assertTrue(Path(moved['path']).is_file()); self.assertEqual(moved['blocks'], doc['blocks'])

    def test_a_reading_cut_off_by_a_crash_starts_again(self):
        book = add_book('alice.en.txt')
        with jobs.connection() as db: db.execute('DELETE FROM books')
        settings.atomic_json(jobs.file_dir(book) / 'meta.json', {'id': book, 'name': 'alice.en.txt', 'state': 'reading'})
        library.backfill()
        for _ in range(200):
            if jobs.getfile(book)['state'] == 'ready' and library.list_books()['books']: break
            time.sleep(.05)
        self.assertEqual([row['id'] for row in library.list_books()['books']], [book])

    def test_the_same_bytes_bring_a_book_back_from_the_trash_and_repair_it(self):
        book = add_book('alice.en.txt'); kept = jobs.original(book); good = kept.read_bytes(); library.set_trashed(book, True); kept.write_bytes(b'')
        fresh = self.root / 'upload'; fresh.mkdir(); incoming = fresh / 'original.txt'; incoming.write_bytes(good)
        with jobs.connection() as db: db.execute('UPDATE books SET sha256=? WHERE file_id=?', (settings.file_sha256(incoming), book))
        self.assertEqual(library.known(incoming), book); library.take_back(book, incoming)
        self.assertEqual(jobs.original(book).read_bytes(), good); self.assertFalse(library.get_book(book)['trashed'])

    def test_rotation_never_drops_the_last_copy_that_holds_the_books(self):
        self.backups(2); book = add_book('alice.en.txt'); kept = jobs.original(book)
        full = la.make_backup()['name']; kept.unlink()
        for _ in range(4): self.assertEqual(la.make_backup()['files'], 0); time.sleep(.01)
        names = [path.name for path in la._backups()]
        self.assertIn(full, names); self.assertEqual(len(names), 3)

    def test_a_strange_name_and_a_repeating_file_leave_the_copy_restorable(self):
        self.backups(5); book = add_book('alice.en.txt'); original = jobs.original(book); original.write_bytes(b'a' * 12_000_000)
        with jobs.connection() as db: db.execute("UPDATE books SET name=?,sha256=? WHERE file_id=?", ('bad\nna\\me.txt', settings.file_sha256(original), book))
        made = la.make_backup(); self.assertEqual(made['files'], 1)
        report = la.check(self.folder / made['name']); self.assertEqual(report['summary']['files'], 1)

    def test_restoring_returns_a_lost_original_and_a_record_rebuilt_after_a_lost_database(self):
        self.backups(5); book = add_book('alice.en.txt'); library.update_details(book, 'Моя Алиса', 'Кэрролл'); library.set_progress(book, .4); mark(book, 0, 'Alice', 'заметка')
        name = la.make_backup()['name']; good = jobs.original(book).read_bytes(); jobs.original(book).unlink()
        with jobs.connection() as db: db.execute('UPDATE books SET title=?,author=?,progress=0,location=NULL WHERE file_id=?', ('alice', '', book))
        la.import_file(self.folder / name)
        self.assertEqual(jobs.original(book).read_bytes(), good)
        row = library.get_book(book); self.assertEqual((row['title'], row['author'], row['progress']), ('Моя Алиса', 'Кэрролл', .4))


class Disk(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup); self.path = Path(folder.name) / 'secrets.json'

    def test_a_file_the_disk_lost_gives_way_to_its_spare_copy(self):
        settings.atomic_json(self.path, {'key': 1}, True, keep_spare=True); self.path.write_bytes(b'\0' * 64)
        self.assertEqual(settings.read_kept(self.path)[1], {'key': 1})

    def test_with_both_copies_gone_the_error_names_the_file(self):
        settings.atomic_json(self.path, {'key': 1}, True, keep_spare=True); self.path.write_bytes(b''); settings.spare(self.path).write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'secrets.json'): settings.read_kept(self.path)

    def test_a_deleted_key_stays_in_no_copy(self):
        settings.atomic_json(self.path, {'key': 1}, True, keep_spare=True); settings.atomic_json(self.path, {}, True, keep_spare=True)
        self.assertEqual(json.loads(settings.spare(self.path).read_text(encoding='utf-8')), {})


class Credentials(unittest.TestCase):
    def serve(self, handler):
        http_server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler); threading.Thread(target=http_server.serve_forever, daemon=True).start()
        self.addCleanup(http_server.server_close); self.addCleanup(http_server.shutdown); return http_server.server_port

    def test_a_redirect_to_another_address_goes_on_without_the_key(self):
        seen = []
        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get('Authorization')); self.send_response(200); self.send_header('Content-Length', '2'); self.end_headers(); self.wfile.write(b'{}')
            def log_message(self, *args): pass
        port = self.serve(Target)
        class Hop(Target):
            def do_GET(self):
                seen.append(self.headers.get('Authorization')); self.send_response(302); self.send_header('Location', f'http://127.0.0.1:{port}/x'); self.send_header('Content-Length', '0'); self.end_headers()
        settings.request(f'http://127.0.0.1:{self.serve(Hop)}/', headers={'Authorization': 'Bearer TEST-ONLY'})
        self.assertEqual(seen, ['Bearer TEST-ONLY', None])

    def test_a_phone_cannot_reach_the_settings_keys_or_folders_of_the_computer(self):
        phone = SimpleNamespace(remote=lambda: True)
        for path in ('/api/config', '/api/key', '/api/models', '/api/sources/browse', '/api/sources/add-file', '/api/extensions/toggle'):
            with self.assertRaises(PermissionError): server.Handler.local_only(phone, path)
        server.Handler.local_only(phone, '/api/library'); server.Handler.local_only(phone, '/api/sources/books'); server.Handler.local_only(SimpleNamespace(remote=lambda: False), '/api/config')


class Files(unittest.TestCase):
    def test_a_picture_repeated_on_every_page_is_stored_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False); pixmap.clear_with(120); picture = root / 'p.png'; pixmap.save(picture)
            pdf = pymupdf.open()
            for _ in range(6): pdf.new_page().insert_image(pymupdf.Rect(10, 10, 90, 90), filename=picture)
            source = root / 'book.pdf'; pdf.save(source); pdf.close()
            documents.extract(source, root / 'parsed'); self.assertEqual(len(list((root / 'parsed').rglob('image-*'))), 1)

    def test_instructions_and_upper_case_names_do_not_survive_the_book_cleaner(self):
        page = b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title><?x ><img src=evil>?><meta HTTP-EQUIV="refresh" content="0"/></head><body><!-- c --><p>one<?y z?> two</p><img SRC="http://evil.test/a.png"/></body></html>'
        clean = reader_books._sanitize(page, True, 'OEBPS/a.xhtml', set(), False).decode()
        self.assertNotIn('<?x >', clean); self.assertNotIn('evil', clean); self.assertNotIn('HTTP-EQUIV="refresh"', clean); self.assertNotIn('<!--', clean); self.assertIn('one two', clean)


if __name__ == '__main__':
    unittest.main()
