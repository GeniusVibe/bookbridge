import base64
import copy
import http.cookiejar
import io
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import fitz
import paramiko

from bookbridge import annotations, covers, jobs, library, reader_books, server, settings, sources
from bookbridge.source_adapters import ADAPTERS, Folder, SourceError

ROOT = Path(__file__).resolve().parent.parent
logging.getLogger('paramiko').setLevel(logging.CRITICAL)  # the test server drops clients on purpose


def text_book(marker, paragraphs=6):
    return '\n\n'.join(f'{marker}: абзац {i}. Дополнительный текст книги.' for i in range(paragraphs)).encode('utf-8')


def make_pdf(path, marker):
    doc = fitz.open()
    for i in range(2):
        doc.new_page().insert_text((72, 72), f'{marker} page {i + 1}')
    doc.save(str(path))
    doc.close()


def shot(path):
    return path.read_bytes(), path.stat().st_mtime_ns


# --- Local SFTP server on paramiko -----------------------------------------------------------
class SftpAuth(paramiko.ServerInterface):
    public = None

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ('reader', 's3cret-pass') else paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        return paramiko.AUTH_SUCCESSFUL if username == 'reader' and key == self.public else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return 'password,publickey'

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


class SftpHandle(paramiko.SFTPHandle):
    def stat(self):
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))


class SftpFiles(paramiko.SFTPServerInterface):
    root = None

    def real(self, path):
        return os.path.join(self.root, self.canonicalize(path).lstrip('/'))

    def list_folder(self, path):
        rows = []
        for name in os.listdir(self.real(path)):
            row = paramiko.SFTPAttributes.from_stat(os.lstat(os.path.join(self.real(path), name)))
            row.filename = name
            rows.append(row)
        return rows

    def stat(self, path):
        return paramiko.SFTPAttributes.from_stat(os.stat(self.real(path)))

    lstat = stat

    def open(self, path, flags, attr):
        handle = SftpHandle(flags)
        handle.filename = path
        handle.readfile = open(self.real(path), 'rb')
        return handle


class SftpServer:
    key = paramiko.RSAKey.generate(2048)

    def __init__(self, root):
        SftpFiles.root = str(root)
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.transports = []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            transport = paramiko.Transport(sock)
            self.transports.append(transport)
            transport.add_server_key(self.key)
            transport.set_subsystem_handler('sftp', paramiko.SFTPServer, SftpFiles)
            try:
                transport.start_server(server=SftpAuth())
            except (OSError, EOFError, paramiko.SSHException):
                pass  # a client that refuses the server key simply leaves

    def close(self):
        self.listener.close()
        for transport in self.transports:
            transport.close()


# --- Local WebDAV server on http.server ------------------------------------------------------
class Dav(BaseHTTPRequestHandler):
    root = None
    credentials = 'Basic ' + base64.b64encode('reader:s3cret-pass'.encode()).decode()
    gets = []

    def log_message(self, *args):
        pass

    def local(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        if not path.startswith('/dav/'):
            return None
        return self.root.joinpath(*[p for p in path[5:].split('/') if p])

    def allowed(self):
        if self.headers.get('Authorization') == self.credentials:
            return True
        self.send_response(401)
        self.send_header('WWW-Authenticate', 'Basic realm="dav"')
        self.send_header('Content-Length', '0')
        self.end_headers()
        return False

    def row(self, path):
        href = '/dav/' + urllib.parse.quote(path.relative_to(self.root).as_posix() if path != self.root else '')
        kind = '<D:resourcetype><D:collection/></D:resourcetype>' if path.is_dir() else '<D:resourcetype/>'
        length = '' if path.is_dir() else f'<D:getcontentlength>{path.stat().st_size}</D:getcontentlength>'
        date = time.strftime('%a, %d %b %Y %H:%M:%S GMT', time.gmtime(path.stat().st_mtime))
        href += '/' if path.is_dir() and href != '/dav/' else ''
        return f'<D:response><D:href>{href}</D:href><D:propstat><D:prop>{kind}{length}<D:getlastmodified>{date}</D:getlastmodified></D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>'

    def do_PROPFIND(self):
        if not self.allowed():
            return
        path = self.local()
        if path is None or not path.exists():
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        rows = [path] + (sorted(path.iterdir()) if path.is_dir() else [])
        body = ('<?xml version="1.0"?><D:multistatus xmlns:D="DAV:">' + ''.join(self.row(p) for p in rows) + '</D:multistatus>').encode()
        self.send_response(207)
        self.send_header('Content-Type', 'application/xml; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return
        self.gets.append(self.path)
        path = self.local()
        if path is None or not path.is_file():
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


# --- Fake Google export server ---------------------------------------------------------------
class Export(BaseHTTPRequestHandler):
    documents = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == '/signin':
            body = b'<html>Sign in</html>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        identity = url.path.split('/')[3]
        if identity == 'PRIVATE':
            self.send_response(302)
            self.send_header('Location', '/signin')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        body = self.documents.get(identity)
        if body is None:
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Disposition', "attachment; filename=\"doc.txt\"; filename*=UTF-8''%D0%9C%D0%BE%D0%B9%20%D0%B4%D0%BE%D0%BA%D1%83%D0%BC%D0%B5%D0%BD%D1%82.txt")
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def http_server(handler):
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


class SourceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name).resolve()
        self.data = base / 'data'
        self.books = base / 'Мои книги'
        self.other = base / 'Другая папка'
        for folder in (self.data / 'files', self.books, self.other):
            folder.mkdir(parents=True)
        self.cfg = copy.deepcopy(settings.config())
        self.cfg['sources'].update(connections=[], scan_minutes=60)
        self.saved_config = self.cfg
        patches = [patch.object(jobs, 'DATA', self.data), patch.object(jobs, 'DB', self.data / 'library.sqlite3'),
                   patch.object(library, 'DATA', self.data), patch.object(settings, 'DATA', self.data),
                   patch.object(reader_books, 'DATA', self.data), patch.object(covers, 'DATA', self.data),
                   patch.object(sources, 'config', lambda: copy.deepcopy(self.cfg)),
                   patch.object(sources, 'save_config', self.save)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.idle)
        jobs.init()
        library.init()
        annotations.init()
        sources.init()

    def save(self, c):
        self.cfg = c

    def idle(self):
        for thread in threading.enumerate():
            if thread.name.startswith('sources') and thread is not threading.current_thread():
                thread.join(30)

    def add(self, kind, **fields):
        result = sources.add({'type': kind, 'fields': fields})
        self.idle()
        self.assertTrue(result['running'])
        return self.cfg['sources']['connections'][-1]['id']

    def scan(self):
        self.assertTrue(sources.scan())

    def status(self, source):
        return next(r for r in sources.state()['connections'] if r['id'] == source)['status']

    def titles(self):
        return sorted(book['name'] for book in library.list_books()['books'])

    def only_book(self):
        rows = library.list_books()['books']
        self.assertEqual(len(rows), 1, rows)
        return rows[0]['id']

    def locations(self, identity):
        return sorted(x['path'] for x in sources.read_link(identity)['locations'])

    def note(self, identity):
        body = {'id': identity, 'anchor': {'scope': 'epub:0', 'start': 0, 'end': 5, 'quote': 'Hello'}, 'color': 'yellow', 'note': 'Моя заметка'}
        return annotations.save_mark(body)['marks'][0]['id']


class FolderTests(SourceCase):
    def test_folder_appears_without_copy_and_original_stays_byte_for_byte(self):
        pdf = self.books / 'Война и мир — том 1.pdf'
        make_pdf(pdf, 'War')
        txt = self.books / 'глава' / 'Текст «ёлка».TXT'
        txt.parent.mkdir()
        txt.write_bytes(text_book('Ёлка'))
        before = {p: shot(p) for p in (pdf, txt)}
        self.add('folder', path=str(self.books))
        self.assertEqual(self.titles(), ['Война и мир — том 1.pdf', 'Текст «ёлка».TXT'])
        for book in library.list_books()['books']:
            directory = jobs.file_dir(book['id'])
            self.assertEqual(sorted(p.name for p in directory.iterdir() if p.is_file()), ['document.json', 'link.json', 'meta.json'])
            real = pdf if book['format'] == 'pdf' else txt
            self.assertEqual(jobs.original(book['id']), real)
            self.assertEqual(jobs.document(book['id'])['path'], str(real))
        for file in self.data.rglob('*'):
            if file.is_file():
                self.assertNotIn(file.read_bytes(), [before[pdf][0], before[txt][0]], file)
        text = next(b for b in library.list_books()['books'] if b['format'] == 'txt')
        self.assertTrue(reader_books.prepare(text['id']).is_file())
        self.assertEqual({p: shot(p) for p in (pdf, txt)}, before)
        self.assertEqual(self.status(self.cfg['sources']['connections'][0]['id'])['books'], 2)

    def test_duplicate_in_two_folders_is_one_book_with_two_places(self):
        data = text_book('Дубль')
        (self.books / 'Копия.txt').write_bytes(data)
        (self.other / 'Копия 2.txt').write_bytes(data)
        first = self.add('folder', path=str(self.books))
        second = self.add('folder', path=str(self.other))
        book = self.only_book()
        self.assertEqual(self.locations(book), ['Копия 2.txt', 'Копия.txt'])
        (self.books / 'Копия.txt').unlink()
        self.scan()
        self.assertEqual(self.locations(book), ['Копия 2.txt'])
        self.assertEqual(jobs.original(book), self.other / 'Копия 2.txt')
        self.assertEqual((self.status(first)['books'], self.status(second)['books']), (0, 1))

    def test_duplicate_of_uploaded_book_keeps_its_own_original(self):
        data = text_book('Загружено')
        identity = 'a' * 32
        directory = jobs.file_dir(identity)
        directory.mkdir()
        (directory / 'original.txt').write_bytes(data)
        jobs.analyse(identity, directory / 'original.txt', 'Загружено.txt')
        (self.books / 'Там же.txt').write_bytes(data)
        self.add('folder', path=str(self.books))
        self.assertEqual(self.only_book(), identity)
        self.assertEqual(jobs.original(identity), directory / 'original.txt')
        (self.books / 'Там же.txt').unlink()
        self.scan()
        self.assertFalse(sources.read_link(identity)['missing'])
        self.assertEqual(jobs.original(identity), directory / 'original.txt')

    def test_moved_file_keeps_book_progress_and_notes(self):
        file = self.books / 'Перенос.txt'
        file.write_bytes(text_book('Перенос'))
        self.add('folder', path=str(self.books))
        book = self.only_book()
        library.set_progress(book, .4)
        mark = self.note(book)
        target = self.books / 'новая папка' / 'Другое имя.txt'
        target.parent.mkdir()
        shutil.move(file, target)
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertEqual(self.locations(book), ['новая папка/Другое имя.txt'])
        self.assertEqual(jobs.original(book), target)
        self.assertEqual(jobs.document(book)['path'], str(target))
        self.assertEqual(library.get_book(book)['progress'], .4)
        self.assertEqual(annotations.list_marks(book)['marks'][0]['id'], mark)

    def test_move_between_two_sources_keeps_the_book(self):
        file = self.books / 'Между.txt'
        file.write_bytes(text_book('Между'))
        self.add('folder', path=str(self.books))
        self.add('folder', path=str(self.other))
        book = self.only_book()
        shutil.move(file, self.other / 'Между.txt')
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertFalse(sources.read_link(book)['missing'])
        self.assertEqual(jobs.original(book), self.other / 'Между.txt')

    def test_missing_file_is_soft_and_opening_explains(self):
        file = self.books / 'Пропажа.txt'
        data = text_book('Пропажа')
        file.write_bytes(data)
        source = self.add('folder', path=str(self.books))
        book = self.only_book()
        mark = self.note(book)
        file.unlink()
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertTrue(sources.read_link(book)['missing'])
        self.assertEqual(self.status(source)['missing'], [{'id': book, 'name': 'Пропажа.txt'}])
        for action in (lambda: jobs.original(book), lambda: jobs.document(book), lambda: reader_books.prepare(book)):
            with self.assertRaisesRegex(ValueError, 'Пропажа.txt.*недоступен'):
                action()
        self.assertEqual(annotations.list_marks(book)['marks'][0]['id'], mark)
        (self.books / 'вернулась').mkdir()
        (self.books / 'вернулась' / 'Пропажа.txt').write_bytes(data)
        self.scan()
        self.assertFalse(sources.read_link(book)['missing'])
        self.assertEqual(self.status(source)['missing'], [])
        self.assertEqual(jobs.original(book), self.books / 'вернулась' / 'Пропажа.txt')

    def test_changed_file_updates_the_same_book_in_place(self):
        file = self.books / 'Правка.txt'
        file.write_bytes(text_book('Старый'))
        self.add('folder', path=str(self.books))
        book = self.only_book()
        library.set_progress(book, .25)
        mark = self.note(book)
        stale = jobs.file_dir(book) / '.cover-old.png'
        stale.write_bytes(b'x')
        reader_books.prepare(book)
        file.write_bytes(text_book('Новый вариант', 9))
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertIn('Новый вариант', jobs.document(book)['blocks'][0]['text'])
        self.assertEqual(jobs.getfile(book)['blocks'], 9)
        self.assertEqual(sources.read_link(book)['sha256'], settings.file_sha256(file))
        self.assertEqual(library.get_book(book)['progress'], .25)
        self.assertEqual(annotations.list_marks(book)['marks'][0]['id'], mark)
        self.assertFalse(stale.exists())
        self.assertFalse((jobs.file_dir(book) / 'reader').exists())
        self.assertIn('Новый вариант', str(reader_books.prepare(book).stat().st_size) + jobs.document(book)['blocks'][0]['text'])

    def test_changed_copy_forks_while_the_other_copy_keeps_the_book(self):
        data = text_book('Общая')
        (self.books / 'Общая.txt').write_bytes(data)
        (self.other / 'Общая.txt').write_bytes(data)
        self.add('folder', path=str(self.books))
        self.add('folder', path=str(self.other))
        book = self.only_book()
        (self.books / 'Общая.txt').write_bytes(text_book('Своя правка'))
        self.scan()
        self.assertEqual(len(library.list_books()['books']), 2)
        self.assertEqual(jobs.original(book), self.other / 'Общая.txt')

    def test_broken_file_does_not_stop_the_others_and_is_not_reread(self):
        (self.books / 'А-битый.epub').write_bytes(b'not a zip at all')
        (self.books / 'Б-битый.pdf').write_bytes(b'%PDF-1.7 broken')
        (self.books / 'В-хороший.txt').write_bytes(text_book('Хороший'))
        source = self.add('folder', path=str(self.books))
        self.assertEqual(self.titles(), ['В-хороший.txt'])
        status = self.status(source)
        self.assertEqual((status['failed_total'], status['books'], status['error']), (2, 1, None))
        self.assertEqual(sorted(row['path'] for row in status['failed']), ['А-битый.epub', 'Б-битый.pdf'])
        self.assertEqual(len([p for p in (self.data / 'files').iterdir()]), 1)
        with patch.object(jobs, 'analyse', side_effect=AssertionError('reread')):
            self.scan()
        self.assertEqual(self.status(source)['failed_total'], 2)
        with patch.object(jobs, 'analyse', wraps=jobs.analyse) as analyse:
            sources.request_scan({'id': source})
            self.idle()
        self.assertEqual(analyse.call_count, 2)
        (self.books / 'Б-битый.pdf').unlink()
        make_pdf(self.books / 'Б-битый.pdf', 'Fixed')
        self.scan()
        self.assertEqual(self.titles(), ['Б-битый.pdf', 'В-хороший.txt'])

    def test_hash_cache_skips_unchanged_files_and_is_disposable(self):
        (self.books / 'Кэш.txt').write_bytes(text_book('Кэш'))
        self.add('folder', path=str(self.books))
        book = self.only_book()
        with patch.object(sources, 'file_sha256', side_effect=AssertionError('read again')):
            self.scan()
        with jobs.connection() as db:
            db.execute('DELETE FROM source_files')
        self.scan()
        self.assertEqual(self.only_book(), book)

    def test_lost_links_are_rebuilt_from_the_hash(self):
        (self.books / 'Ссылка.txt').write_bytes(text_book('Ссылка'))
        self.add('folder', path=str(self.books))
        book = self.only_book()
        mark = self.note(book)
        (jobs.file_dir(book) / 'link.json').unlink()
        with jobs.connection() as db:
            db.execute('DELETE FROM source_files')
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertEqual(jobs.original(book), self.books / 'Ссылка.txt')
        self.assertEqual(annotations.list_marks(book)['marks'][0]['id'], mark)

    def test_interrupted_first_read_leaves_no_trace(self):
        (self.books / 'Обрыв.txt').write_bytes(text_book('Обрыв'))
        source = self.add('folder', path=str(self.books))
        left = jobs.file_dir('b' * 32)
        left.mkdir()
        (left / 'link.json').write_text(json.dumps({'version': 1, 'sha256': 'f' * 64, 'name': 'x.txt', 'locations': [{'source': source, 'path': 'x.txt', 'size': 1, 'mtime': 1.0}], 'missing': False}), encoding='utf-8')
        self.scan()
        self.assertFalse(left.exists())

    def test_closed_subfolder_is_skipped_without_a_partial_walk(self):
        (self.books / 'Открытая.txt').write_bytes(text_book('Открытая'))
        (self.books / 'закрытая').mkdir()
        real = Folder.children

        def closed(adapter, folder):
            if folder:
                raise PermissionError(folder)
            return real(adapter, folder)
        with patch.object(Folder, 'children', closed):
            source = self.add('folder', path=str(self.books))
        self.assertFalse(self.status(source)['partial'])
        self.assertEqual(self.titles(), ['Открытая.txt'])

    def test_limits_mark_partial_walk_and_nothing_is_called_missing(self):
        for name in ('1.txt', '2.txt', '3.txt'):
            (self.books / name).write_bytes(text_book(name))
        source = self.add('folder', path=str(self.books))
        self.assertEqual(len(library.list_books()['books']), 3)
        self.cfg['sources']['max_files'] = 2
        self.scan()
        status = self.status(source)
        self.assertTrue(status['partial'])
        self.assertEqual(status['missing'], [])
        self.assertEqual(status['books'], 3)

    def test_depth_limit_hidden_and_foreign_formats_are_skipped(self):
        deep = self.books / 'a' / 'b' / 'c'
        deep.mkdir(parents=True)
        (deep / 'Глубоко.txt').write_bytes(text_book('Глубоко'))
        (self.books / 'a' / 'Рядом.txt').write_bytes(text_book('Рядом'))
        (self.books / '.скрытая.txt').write_bytes(text_book('Скрытая'))
        (self.books / '~$временный.docx').write_bytes(b'lock')
        (self.books / 'картинка.png').write_bytes(b'png')
        self.cfg['sources']['max_depth'] = 2
        self.add('folder', path=str(self.books))
        self.assertEqual(self.titles(), ['Рядом.txt'])

    def test_junction_outside_root_is_not_followed(self):
        (self.other / 'Снаружи.txt').write_bytes(text_book('Снаружи'))
        (self.books / 'Внутри.txt').write_bytes(text_book('Внутри'))
        link = self.books / 'связка'
        made = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(self.other)], capture_output=True) if os.name == 'nt' else None
        if made is None or made.returncode:
            self.skipTest('junctions are not available')
        self.add('folder', path=str(self.books))
        self.assertEqual(self.titles(), ['Внутри.txt'])

    def test_symlink_outside_root_is_not_counted(self):
        (self.other / 'Снаружи.txt').write_bytes(text_book('Снаружи'))
        try:
            (self.books / 'ссылка.txt').symlink_to(self.other / 'Снаружи.txt')
        except OSError:
            self.skipTest('symbolic links are not supported')
        self.add('folder', path=str(self.books))
        self.assertEqual(self.titles(), [])

    def test_unavailable_root_reports_error_and_marks_nothing_missing(self):
        (self.books / 'Диск.txt').write_bytes(text_book('Диск'))
        source = self.add('folder', path=str(self.books))
        book = self.only_book()
        away = self.books.with_name('Диск отключён')
        self.books.rename(away)
        self.scan()
        status = self.status(source)
        self.assertIn('недоступна', status['error'])
        self.assertFalse(sources.read_link(book)['missing'])
        self.assertEqual(self.locations(book), ['Диск.txt'])
        with self.assertRaisesRegex(ValueError, 'недоступен'):
            jobs.original(book)
        away.rename(self.books)
        self.scan()
        self.assertIsNone(self.status(source)['error'])
        self.assertEqual(jobs.original(book), self.books / 'Диск.txt')

    def test_disconnect_keeps_files_and_notes_and_reconnect_restores(self):
        file = self.books / 'Отключение.txt'
        file.write_bytes(text_book('Отключение'))
        before = shot(file)
        source = self.add('folder', path=str(self.books))
        book = self.only_book()
        library.set_progress(book, .7)
        mark = self.note(book)
        result = sources.remove({'id': source})
        self.assertEqual(result['connections'], [])
        self.assertEqual(shot(file), before)
        self.assertEqual(self.cfg['sources']['connections'], [])
        self.assertEqual(library.list_books()['books'], [])
        self.assertEqual(sources.read_link(book)['locations'], [])
        self.assertEqual(annotations.list_marks(book)['marks'][0]['id'], mark)
        with self.assertRaisesRegex(ValueError, 'недоступен'):
            jobs.original(book)
        self.add('folder', path=str(self.books))
        self.assertEqual(self.only_book(), book)
        self.assertEqual(library.get_book(book)['progress'], .7)
        self.assertEqual(annotations.list_marks(book)['marks'][0]['id'], mark)

    def test_disconnect_does_not_restore_a_book_the_person_trashed(self):
        (self.books / 'Корзина.txt').write_bytes(text_book('Корзина'))
        source = self.add('folder', path=str(self.books))
        book = self.only_book()
        library.set_trashed(book, True)
        sources.remove({'id': source})
        self.add('folder', path=str(self.books))
        self.assertTrue(library.get_book(book)['trashed'])

    def test_second_copy_survives_disconnect_of_the_first(self):
        data = text_book('Две')
        (self.books / 'Две.txt').write_bytes(data)
        (self.other / 'Две.txt').write_bytes(data)
        source = self.add('folder', path=str(self.books))
        self.add('folder', path=str(self.other))
        book = self.only_book()
        sources.remove({'id': source})
        self.assertEqual(self.only_book(), book)
        self.assertEqual(jobs.original(book), self.other / 'Две.txt')

    def test_discovery_suggests_folders_and_connects_nothing(self):
        (self.books / 'Полка').mkdir()
        (self.books / 'Полка' / 'Раз.txt').write_bytes(text_book('Раз'))
        make_pdf(self.books / 'Полка' / 'Два.pdf', 'Two')
        (self.other / 'заметка.png').write_bytes(b'png')
        self.cfg['sources']['discovery']['roots'] = [str(self.books.parent)]
        found = sources.discover({})['folders']
        self.assertEqual([(f['path'], f['count']) for f in found], [(str(self.books / 'Полка'), 2)])
        self.assertEqual(found[0]['formats'], {'pdf': 1, 'txt': 1})
        self.assertEqual(self.cfg['sources']['connections'], [])
        self.assertEqual(library.list_books()['books'], [])
        self.add('folder', path=str(self.books))
        self.assertTrue(sources.discover({})['folders'][0]['connected'])

    def test_background_poll_picks_up_new_files_and_stops_with_the_plugin(self):
        source = self.add('folder', path=str(self.books))
        self.cfg['sources']['scan_minutes'] = .001
        sources.start()
        self.addCleanup(sources._WAKE.set)
        (self.books / 'Новая.txt').write_bytes(text_book('Новая'))
        limit = time.monotonic() + 20
        while not self.status(source).get('books') and time.monotonic() < limit:
            time.sleep(.05)
        self.assertEqual(self.titles(), ['Новая.txt'])
        next(r for r in self.cfg['plugins']['builtins'] if r['id'] == 'sources')['enabled'] = False
        sources._WAKE.set()
        thread = sources._THREAD
        if thread:
            thread.join(10)
            self.assertFalse(thread.is_alive())

    def test_form_is_built_from_schema_and_rejects_bad_input(self):
        self.assertEqual({row['id'] for row in self.cfg['sources']['adapters']}, set(ADAPTERS))
        for body in ({'type': 'nope', 'fields': {}}, {'type': 'folder', 'fields': {'path': str(self.books), 'extra': '1'}}, {'type': 'folder', 'fields': {}}, {'type': 'folder', 'fields': {'path': 'relative/path'}}, {'type': 'folder', 'fields': {'path': str(self.books / 'нет такой')}}, {'type': 'folder', 'fields': {'path': str(self.data / 'files')}}, []):
            with self.assertRaises(ValueError):
                sources.check(body)
        self.assertEqual(sources.check({'type': 'folder', 'fields': {'path': str(self.books)}})['files'], 0)
        self.add('folder', path=str(self.books))
        with self.assertRaisesRegex(ValueError, 'уже подключён'):
            sources.add({'type': 'folder', 'fields': {'path': str(self.books)}})
        with self.assertRaisesRegex(ValueError, 'Источник не найден'):
            sources.remove({'id': '0' * 12})

    def test_fetch_guard_never_moves_a_local_file(self):
        file = self.books / 'Неприкосновенный.txt'
        file.write_bytes(b'data')
        adapter = Folder({'path': str(self.books)}, {}, sources._limits(self.cfg), None)
        with self.assertRaises(ValueError):
            sources._fetch(adapter, file.name, 4, self.cfg)
        self.assertEqual(file.read_bytes(), b'data')

    def test_path_outside_root_is_refused(self):
        adapter = Folder({'path': str(self.books)}, {}, sources._limits(self.cfg), None)
        for bad in ('../x.txt', 'a/../../x.txt', '/etc/passwd', 'a\\b.txt', ''):
            with self.assertRaises(SourceError):
                adapter.local_path(bad)

    def test_config_contract(self):
        c = copy.deepcopy(settings.config())
        sources.validate(c)
        row = next(r for r in c['plugins']['builtins'] if r['id'] == 'sources')
        self.assertEqual((row['routes'], row['boot'], row['hooks'], row['required']), ('/api/sources/', 'plugins/sources.mjs', {'startup': 'start'}, False))
        python = (ROOT / 'bookbridge/sources.py').read_text(encoding='utf-8') + (ROOT / 'bookbridge/source_adapters.py').read_text(encoding='utf-8')
        used = set(re.findall(r"\b_?say\((?:self\.c,|c,)?'([a-z_]+)'", python)) | set(re.findall(r"\['messages'\]\['([a-z_]+)'\]", python))
        self.assertEqual(used - set(c['sources']['messages']), set())
        self.assertEqual(set(c['sources']['messages']) - used, set())
        script = (ROOT / 'static/plugins/sources.mjs').read_text(encoding='utf-8')
        labels = set(re.findall(r"say\('([a-z_]+)'", script))
        self.assertEqual(labels ^ set(c['sources']['labels']), set())
        for key, value in (('scan_minutes', 0), ('cache_mb', 1), ('formats', ['mobi']), ('gdoc_export_url', 'http://x/{id}{format}'), ('adapters', [])):
            bad = copy.deepcopy(c)
            bad['sources'][key] = value
            with self.assertRaises(ValueError):
                sources.validate(bad)


class ShelfTests(SourceCase):
    """Switcher map, folder picker, name search and one-file import."""

    def junction(self, link, target):
        made = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)], capture_output=True) if os.name == 'nt' else None
        if made is None or made.returncode:
            self.skipTest('junctions are not available')

    def test_map_says_which_connections_hold_each_book(self):
        shared = text_book('Общая')
        (self.books / 'Общая.txt').write_bytes(shared)
        (self.other / 'Копия.txt').write_bytes(shared)
        (self.books / 'Своя.txt').write_bytes(text_book('Своя'))
        first = self.add('folder', path=str(self.books))
        second = self.add('folder', path=str(self.other))
        names = {b['name']: b['id'] for b in library.list_books()['books']}
        kept = self.data.parent / 'Отдельно.txt'
        kept.write_bytes(text_book('Загруженная'))
        uploaded = sources.add_file({'path': str(kept)})['book']['id']
        shelf = sources.books()
        self.assertEqual(shelf['total'], 3)
        self.assertEqual(shelf['books'][names['Общая.txt']], sorted([first, second]))
        self.assertEqual(shelf['books'][names['Своя.txt']], [first])
        self.assertNotIn(uploaded, shelf['books'])
        (self.books / 'Своя.txt').unlink()
        self.scan()
        shelf = sources.books()  # a file gone from its folder leaves every shelf and comes back with its notes
        self.assertEqual((shelf['missing'], shelf['total']), ([names['Своя.txt']], 2))
        self.assertNotIn(names['Своя.txt'], shelf['books'])
        library.set_trashed(names['Своя.txt'], True)
        self.assertNotIn(names['Своя.txt'], sources.books()['books'])
        self.assertEqual(sources.books()['total'], 2)

    def test_picker_shows_subfolders_with_direct_counts_and_a_breadcrumb(self):
        shelf = self.books / 'Классика'
        (shelf / 'Глубже').mkdir(parents=True)
        (shelf / 'Раз.txt').write_bytes(b'one')
        (shelf / 'Два.EPUB').write_bytes(b'two')
        (shelf / 'картинка.png').write_bytes(b'png')
        (shelf / 'Глубже' / 'Три.txt').write_bytes(b'three')
        (self.books / 'Прямо здесь.pdf').write_bytes(b'pdf')
        (self.books / '.скрытая').mkdir()
        (self.books / '$Системная').mkdir()
        view = sources.browse({'path': str(self.books)})
        self.assertEqual(view['path'], str(self.books))
        self.assertEqual(view['books'], 1)
        self.assertEqual(view['folders'], [{'name': 'Классика', 'books': 2, 'path': str(shelf)}])
        self.assertFalse(view['more'])
        self.assertFalse(view['connected'])
        self.assertEqual(view['crumbs'][-1], {'name': self.books.name, 'path': str(self.books)})
        self.assertEqual(view['crumbs'][0]['path'], self.books.anchor)
        self.assertEqual(self.cfg['sources']['connections'], [])
        self.assertEqual(library.list_books()['books'], [])
        self.add('folder', path=str(self.books))
        self.assertTrue(sources.browse({'path': str(shelf)})['connected'])
        self.assertFalse(sources.browse({'path': str(self.other)})['connected'])

    def test_picker_starts_from_home_and_drives(self):
        self.cfg['sources']['browse']['start'] = [{'path': str(self.books), 'label': 'Дом'}, {'path': str(self.books / 'нет'), 'label': 'Нет'}]
        (self.books / 'Раз.txt').write_bytes(b'one')
        view = sources.browse({})
        self.assertEqual(view['path'], '')
        self.assertEqual(view['crumbs'], [])
        self.assertEqual(view['folders'][0], {'name': 'Дом', 'path': str(self.books), 'books': 1})
        self.assertNotIn('Нет', [row['name'] for row in view['folders']])
        if os.name == 'nt':
            self.assertIn(self.books.anchor.upper(), [row['path'].upper() for row in view['folders']])

    def test_picker_never_enters_links_data_or_a_typed_nonsense(self):
        (self.books / 'Настоящая').mkdir()
        self.junction(self.books / 'Прыжок', self.other)
        self.assertEqual([f['name'] for f in sources.browse({'path': str(self.books)})['folders']], ['Настоящая'])
        with self.assertRaises(SourceError):
            sources.browse({'path': str(self.books / 'Прыжок')})
        for bad in (str(self.data), str(self.data / 'files'), 'Мои книги', str(self.books / 'нет'), 7):
            with self.assertRaises(ValueError):
                sources.browse({'path': bad})

    def test_picker_skips_windows_hidden_folders_and_stops_at_the_limit(self):
        if os.name != 'nt':
            self.skipTest('the hidden attribute exists on Windows')
        for n in range(4):
            (self.books / f'Папка {n}').mkdir()
        hidden = self.books / 'Служебная'
        hidden.mkdir()
        subprocess.run(['attrib', '+h', str(hidden)], check=True)
        self.cfg['sources']['browse']['max_folders'] = 3
        view = sources.browse({'path': str(self.books)})
        self.assertEqual([f['name'] for f in view['folders']], ['Папка 0', 'Папка 1', 'Папка 2'])
        self.assertTrue(view['more'])

    def test_name_search_is_bounded_and_touches_nothing(self):
        self.cfg['sources']['discovery'].update(roots=[str(self.books), str(self.books / 'нет')], max_depth=1, max_results=2)
        deep = self.books / 'Один' / 'Два'
        deep.mkdir(parents=True)
        (self.books / 'Анна Каренина.txt').write_bytes(text_book('Анна'))
        (self.books / 'Один' / 'КАРЕНИНА анна том 2.pdf').write_bytes(b'pdf')
        (self.books / 'Один' / 'Анна.png').write_bytes(b'png')
        (deep / 'Анна Каренина глубоко.txt').write_bytes(b'deep')
        before = shot(self.books / 'Анна Каренина.txt')
        found = sources.find({'query': '  каренина АННА '})
        self.assertEqual(sorted(f['name'] for f in found['files']), ['Анна Каренина.txt', 'КАРЕНИНА анна том 2.pdf'])
        self.assertEqual(found['total'], 2)
        self.assertEqual(found['files'][0]['folder'], str(self.books))
        self.cfg['sources']['discovery'].update(max_depth=4, max_results=1)
        found = sources.find({'query': 'каренина'})
        self.assertEqual((len(found['files']), found['total']), (1, 3))
        self.assertEqual(sources.find({'query': 'Война'})['files'], [])
        (self.books / 'Ёжик.txt').write_bytes(b'x')
        self.assertEqual([f['name'] for f in sources.find({'query': 'ежик'})['files']], ['Ёжик.txt'])
        for bad in ({'query': '   '}, {'query': 5}, {}):
            with self.assertRaises(SourceError):
                sources.find(bad)
        self.assertEqual(library.list_books()['books'], [])
        self.assertEqual(self.cfg['sources']['connections'], [])
        self.assertEqual(shot(self.books / 'Анна Каренина.txt'), before)

    def test_one_file_is_copied_as_an_upload_and_the_source_stays(self):
        file = self.books / 'Книга «Один».txt'
        file.write_bytes(text_book('Один'))
        before = shot(file)
        answer = sources.add_file({'path': str(file)})
        book = answer['book']
        self.assertFalse(answer['duplicate'])
        self.assertEqual(book['name'], file.name)
        self.assertEqual(shot(file), before)
        copy_of = jobs.original(book['id'])
        self.assertEqual(copy_of.name, 'original.txt')
        self.assertEqual(copy_of.parent, jobs.file_dir(book['id']))
        self.assertEqual(copy_of.read_bytes(), before[0])
        file.unlink()
        self.assertTrue(reader_books.prepare(book['id']).is_file())  # a copy lives on its own
        self.assertFalse((jobs.file_dir(book['id']) / jobs.LINK_FILE).exists())

    def test_a_known_file_is_reported_and_leaves_nothing_behind(self):
        file = self.books / 'Раз.txt'
        same = self.other / 'Другое имя.txt'
        file.write_bytes(text_book('Раз'))
        same.write_bytes(text_book('Раз'))
        book = sources.add_file({'path': str(file)})['book']['id']
        folders = sorted(p.name for p in (self.data / 'files').iterdir())
        answer = sources.add_file({'path': str(same)})
        self.assertTrue(answer['duplicate'])
        self.assertEqual(answer['book']['id'], book)
        self.assertEqual(sorted(p.name for p in (self.data / 'files').iterdir()), folders)
        library.set_trashed(book, True)
        answer = sources.add_file({'path': str(same)})
        self.assertTrue(answer['duplicate'])
        self.assertFalse(answer['book']['trashed'])
        linked = self.other / 'Связанная.txt'
        linked.write_bytes(text_book('Связанная'))
        self.add('folder', path=str(self.other))
        owner = next(b['id'] for b in library.list_books()['books'] if b['name'] == 'Связанная.txt')
        twin = self.books / 'Близнец.txt'
        twin.write_bytes(linked.read_bytes())
        self.assertEqual(sources.add_file({'path': str(twin)})['book']['id'], owner)

    def test_a_broken_or_foreign_file_is_refused_cleanly(self):
        broken = self.books / 'битая.epub'
        broken.write_bytes(b'broken')
        before = shot(broken)
        with self.assertRaises(ValueError):
            sources.add_file({'path': str(broken)})
        self.assertEqual(shot(broken), before)
        self.assertEqual(list((self.data / 'files').iterdir()), [])
        self.assertEqual(library.list_books()['books'], [])
        (self.books / 'картинка.png').write_bytes(b'png')
        stored = self.data / 'files' / 'свой.txt'
        stored.write_bytes(text_book('Внутри'))
        for bad in (str(self.books / 'картинка.png'), str(self.books / 'нет.txt'), 'относительный.txt', str(self.books), str(stored), None, 5):
            with self.assertRaises(ValueError):
                sources.add_file({'path': bad})

    def test_a_symlink_is_not_added(self):
        (self.other / 'Цель.txt').write_bytes(text_book('Цель'))
        try:
            (self.books / 'Ссылка.txt').symlink_to(self.other / 'Цель.txt')
        except OSError:
            self.skipTest('symlinks are not available')
        with self.assertRaises(SourceError):
            sources.add_file({'path': str(self.books / 'Ссылка.txt')})

    def test_config_is_validated(self):
        for change in ({'browse': None}, {'browse': {'start': [], 'max_folders': 0}}, {'browse': {'start': [{'path': '~'}], 'max_folders': 5}}):
            cfg = copy.deepcopy(self.cfg)
            cfg['sources'].update(change)
            with self.assertRaises(ValueError):
                sources.validate(cfg)
        sources.validate(self.cfg)


class SecretTests(SourceCase):
    def test_password_never_reaches_config_or_answers(self):
        files = self.other
        (files / 'Удалённая.txt').write_bytes(text_book('Секрет'))
        httpd = http_server(type('D', (Dav,), {'root': files, 'gets': []}))
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        url = f'http://127.0.0.1:{httpd.server_port}/dav/'
        checked = sources.check({'type': 'webdav', 'fields': {'url': url, 'username': 'reader', 'password': 's3cret-pass'}})
        self.assertNotIn('s3cret-pass', json.dumps(checked))
        answer = sources.add({'type': 'webdav', 'fields': {'url': url, 'username': 'reader', 'password': 's3cret-pass'}})
        self.idle()
        row = self.cfg['sources']['connections'][0]
        self.assertEqual(row['fields'], {'url': url, 'username': 'reader'})
        for text in (json.dumps(self.cfg, ensure_ascii=False), json.dumps(answer, ensure_ascii=False), json.dumps(sources.state(), ensure_ascii=False), (self.data / 'sources' / 'status.json').read_text(encoding='utf-8')):
            self.assertNotIn('s3cret-pass', text)
        self.assertEqual(settings.secrets()['source:' + row['id']], {'password': 's3cret-pass'})
        self.assertTrue(sources.state()['connections'][0]['has_secret'])
        self.only_book()
        sources.remove({'id': row['id']})
        self.assertNotIn('source:' + row['id'], settings.secrets())

    def test_validator_refuses_secret_in_config(self):
        c = copy.deepcopy(settings.config())
        c['sources']['connections'] = [{'id': 'a' * 12, 'type': 'webdav', 'label': 'x', 'fields': {'url': 'https://x/', 'password': 'oops'}}]
        with self.assertRaisesRegex(ValueError, 'Пароль'):
            sources.validate(c)
        c['sources']['connections'][0]['fields'] = {'url': 'https://x/', 'username': 'reader'}
        sources.validate(c)

    def test_plain_http_refuses_password_for_remote_hosts(self):
        with self.assertRaisesRegex(ValueError, 'https'):
            sources.check({'type': 'webdav', 'fields': {'url': 'http://example.com/dav/', 'username': 'u', 'password': 'p'}})
        with self.assertRaisesRegex(ValueError, 'WebDAV'):
            sources.check({'type': 'webdav', 'fields': {'url': 'ftp://example.com/dav/'}})


class SftpTests(SourceCase):
    def setUp(self):
        super().setUp()
        self.remote = self.other
        self.server = SftpServer(self.remote)
        self.addCleanup(self.server.close)
        self.fields = {'host': '127.0.0.1', 'port': self.server.port, 'username': 'reader', 'path': '/', 'password': 's3cret-pass'}

    def test_browse_comes_free_with_children(self):
        (self.remote / 'Полка').mkdir()
        (self.remote / 'Полка' / 'Книга.txt').write_bytes(b'text')
        limits = sources._limits(self.cfg)
        with ADAPTERS['sftp']({**self.fields, 'port': str(self.server.port)}, {'password': 's3cret-pass'}, limits, self.data) as adapter:
            self.assertEqual(adapter.browse(), {'folders': [{'name': 'Полка', 'books': 1}], 'books': 0, 'more': False})

    def test_remote_folder_lists_caches_and_opens(self):
        (self.remote / 'Полка').mkdir()
        file = self.remote / 'Полка' / 'Удалённая книга.txt'
        file.write_bytes(text_book('SFTP'))
        before = shot(file)
        source = self.add('sftp', **self.fields)
        book = self.only_book()
        self.assertEqual(library.get_book(book)['name'], 'Удалённая книга.txt')
        self.assertEqual(self.locations(book), ['Полка/Удалённая книга.txt'])
        self.assertTrue(self.cfg['sources']['connections'][0]['fields']['host_key'].startswith('SHA256:'))
        path = jobs.original(book)
        self.assertEqual(path.parent, self.data / 'sources' / 'cache')
        self.assertEqual(path.read_bytes(), before[0])
        self.assertTrue(reader_books.prepare(book).is_file())
        self.assertEqual(sorted(p.name for p in jobs.file_dir(book).iterdir() if p.is_file()), ['document.json', 'link.json', 'meta.json'])
        path.unlink()
        self.assertEqual(jobs.original(book).read_bytes(), before[0])
        self.assertEqual(shot(file), before)
        file.write_bytes(text_book('SFTP новая версия'))
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertIn('SFTP новая версия', jobs.document(book)['blocks'][0]['text'])
        file.unlink()
        self.scan()
        self.assertTrue(sources.read_link(book)['missing'])
        self.assertEqual(self.status(source)['missing'][0]['id'], book)

    def test_duplicate_between_local_folder_and_server_prefers_local(self):
        data = text_book('Рядом')
        (self.remote / 'Сервер.txt').write_bytes(data)
        (self.books / 'Локально.txt').write_bytes(data)
        self.add('sftp', **self.fields)
        self.add('folder', path=str(self.books))
        book = self.only_book()
        self.assertEqual(jobs.original(book), self.books / 'Локально.txt')

    def test_private_key_login(self):
        key = paramiko.RSAKey.generate(2048)
        stream = io.StringIO()
        key.write_private_key(stream)
        (self.remote / 'Ключ.txt').write_bytes(text_book('Ключ'))
        with patch.object(SftpAuth, 'public', key):
            fields = {k: v for k, v in self.fields.items() if k != 'password'}
            self.assertEqual(sources.check({'type': 'sftp', 'fields': {**fields, 'private_key': stream.getvalue()}})['files'], 1)
            with self.assertRaisesRegex(ValueError, 'ключ'):
                sources.check({'type': 'sftp', 'fields': {**fields, 'private_key': 'not a key'}})

    def test_clear_errors(self):
        with self.assertRaisesRegex(ValueError, 'не подошли') as caught:
            sources.check({'type': 'sftp', 'fields': {**self.fields, 'password': 'wrong-pass'}})
        self.assertNotIn('wrong-pass', str(caught.exception))
        with self.assertRaisesRegex(ValueError, 'Папка.*на сервере недоступна'):
            sources.check({'type': 'sftp', 'fields': {**self.fields, 'path': '/нет/такой'}})
        with self.assertRaisesRegex(ValueError, 'Ключ сервера не совпал'):
            sources.check({'type': 'sftp', 'fields': {**self.fields, 'host_key': 'SHA256:AAAA'}})
        with self.assertRaisesRegex(ValueError, 'Нет связи'):
            closed = socket.socket()
            closed.bind(('127.0.0.1', 0))
            port = closed.getsockname()[1]
            closed.close()
            sources.check({'type': 'sftp', 'fields': {**self.fields, 'port': port}})
        with self.assertRaisesRegex(ValueError, 'пароль или закрытый ключ'):
            sources.check({'type': 'sftp', 'fields': {k: v for k, v in self.fields.items() if k != 'password'}})

    def test_changed_server_key_stops_the_scan_and_keeps_books(self):
        (self.remote / 'Сервер.txt').write_bytes(text_book('Сервер'))
        source = self.add('sftp', **self.fields)
        book = self.only_book()
        self.cfg['sources']['connections'][0]['fields']['host_key'] = 'SHA256:other'
        self.scan()
        self.assertIn('Ключ сервера', self.status(source)['error'])
        self.assertFalse(sources.read_link(book)['missing'])

    def test_unreachable_server_keeps_books_and_explains_on_open(self):
        (self.remote / 'Связь.txt').write_bytes(text_book('Связь'))
        source = self.add('sftp', **self.fields)
        book = self.only_book()
        jobs.original(book).unlink()
        self.server.close()
        self.cfg['sources']['connections'][0]['fields']['port'] = '1'
        self.scan()
        self.assertIn('Нет связи', self.status(source)['error'])
        self.assertFalse(sources.read_link(book)['missing'])
        with self.assertRaisesRegex(ValueError, 'Нет связи'):
            jobs.original(book)


class WebDavTests(SourceCase):
    def setUp(self):
        super().setUp()
        self.handler = type('D', (Dav,), {'root': self.other, 'gets': []})
        self.httpd = http_server(self.handler)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.fields = {'url': f'http://127.0.0.1:{self.httpd.server_port}/dav', 'username': 'reader', 'password': 's3cret-pass'}

    def test_browse_comes_free_with_children(self):
        (self.other / 'Полка 1').mkdir()
        (self.other / 'Полка 1' / 'Книга.txt').write_bytes(b'text')
        fields = ADAPTERS['webdav'].clean(self.fields, {'password': 's3cret-pass'}, sources._limits(self.cfg))
        with ADAPTERS['webdav'](fields, {'password': 's3cret-pass'}, sources._limits(self.cfg), self.data) as adapter:
            self.assertEqual(adapter.browse(), {'folders': [{'name': 'Полка 1', 'books': 1}], 'books': 0, 'more': False})

    def test_lists_nested_non_ascii_files_and_reuses_hashes(self):
        (self.other / 'Полка 1').mkdir()
        file = self.other / 'Полка 1' / 'Книга №1.txt'
        file.write_bytes(text_book('DAV'))
        self.add('webdav', **self.fields)
        book = self.only_book()
        self.assertEqual(self.locations(book), ['Полка 1/Книга №1.txt'])
        self.assertEqual(jobs.original(book).read_bytes(), file.read_bytes())
        self.handler.gets.clear()
        self.scan()
        self.assertEqual(self.handler.gets, [])
        future = time.time() + 5
        file.write_bytes(text_book('DAV новая'))
        os.utime(file, (future, future))
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertIn('DAV новая', jobs.document(book)['blocks'][0]['text'])
        file.unlink()
        self.scan()
        self.assertTrue(sources.read_link(book)['missing'])

    def test_wrong_password_and_wrong_address(self):
        with self.assertRaisesRegex(ValueError, 'HTTP 401') as caught:
            sources.check({'type': 'webdav', 'fields': {**self.fields, 'password': 'wrong-pass'}})
        self.assertNotIn('wrong-pass', str(caught.exception))
        with self.assertRaisesRegex(ValueError, 'HTTP 404'):
            sources.check({'type': 'webdav', 'fields': {**self.fields, 'url': self.fields['url'] + '/нет'}})

    def test_cache_limit_evicts_oldest_and_refetches(self):
        files = [self.other / f'{n}.txt' for n in 'abc']
        for file in files:
            file.write_bytes(text_book(file.name))
        size = files[0].stat().st_size
        self.cfg['sources']['cache_mb'] = (size * 2 + 10) / 1048576
        self.add('webdav', **self.fields)
        self.assertEqual(len(library.list_books()['books']), 3)
        cache = self.data / 'sources' / 'cache'
        kept = [p for p in cache.iterdir() if not p.name.startswith('.')]
        self.assertEqual(len(kept), 2)
        self.assertLessEqual(sum(p.stat().st_size for p in kept), self.cfg['sources']['cache_mb'] * 1048576)
        for book in library.list_books()['books']:
            self.assertTrue(jobs.original(book['id']).is_file())
        self.assertLessEqual(len([p for p in cache.iterdir() if not p.name.startswith('.')]), 2)

    def test_file_larger_than_cache_is_reported_and_others_continue(self):
        (self.other / 'Большая.txt').write_bytes(text_book('Большая', 400))
        (self.other / 'Малая.txt').write_bytes(b'small text body')
        self.cfg['sources']['cache_mb'] = 2048 / 1048576
        source = self.add('webdav', **self.fields)
        self.assertEqual(self.titles(), ['Малая.txt'])
        self.assertIn('лимита кэша', self.status(source)['failed'][0]['error'])


class GoogleDocTests(SourceCase):
    def setUp(self):
        super().setUp()
        self.handler = type('E', (Export,), {'documents': {'DOC1': text_book('Гугл')}})
        self.httpd = http_server(self.handler)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.cfg['sources']['gdoc_export_url'] = f'http://127.0.0.1:{self.httpd.server_port}/document/d/{{id}}/export?format={{format}}'

    def link(self, identity):
        return {'url': f'https://docs.google.com/document/d/{identity}/edit?usp=sharing', 'format': 'txt'}

    def test_export_appears_updates_and_goes_missing(self):
        source = self.add('gdoc', **self.link('DOC1'))
        book = self.only_book()
        self.assertEqual(library.get_book(book)['name'], 'Мой документ.txt')
        self.assertEqual(self.cfg['sources']['connections'][0]['fields'], {'url': 'https://docs.google.com/document/d/DOC1/edit', 'format': 'txt'})
        self.assertEqual(jobs.original(book).read_bytes(), self.handler.documents['DOC1'])
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.handler.documents['DOC1'] = text_book('Гугл правка')
        self.scan()
        self.assertEqual(self.only_book(), book)
        self.assertIn('Гугл правка', jobs.document(book)['blocks'][0]['text'])
        self.assertEqual(self.status(source)['books'], 1)
        leftovers = [p.name for p in (self.data / 'sources' / 'cache').iterdir() if p.name.startswith('.')]
        self.assertEqual(leftovers, [])

    def test_private_or_absent_document_says_what_to_do(self):
        for identity in ('PRIVATE', 'ABSENT'):
            with self.assertRaisesRegex(ValueError, 'Документ закрыт.*OAuth.*Google Drive для компьютера'):
                sources.check({'type': 'gdoc', 'fields': self.link(identity)})

    def test_only_google_document_links_are_accepted(self):
        for url in ('https://example.com/document/d/DOC1/edit', 'https://docs.google.com/spreadsheets/d/DOC1/edit', 'not a link'):
            with self.assertRaisesRegex(ValueError, 'docs.google.com'):
                sources.check({'type': 'gdoc', 'fields': {'url': url, 'format': 'txt'}})


class ApiTests(SourceCase):
    def setUp(self):
        super().setUp()
        root_patch = patch.object(server, 'ROOT', self.data.parent)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f'http://127.0.0.1:{self.httpd.server_port}'
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.client.open(self.base + '/').read()

    def post(self, path, data):
        return json.load(self.client.open(urllib.request.Request(self.base + path, json.dumps(data).encode(), {'Origin': self.base, 'Content-Type': 'application/json'})))

    def get(self, path):
        return self.client.open(self.base + path).read()

    def wait(self):
        limit = time.monotonic() + 30
        while json.loads(self.get('/api/sources/state'))['running'] and time.monotonic() < limit:
            time.sleep(.05)
        self.idle()

    def test_routes_from_connect_to_reading(self):
        (self.books / 'Книга «Ёж».txt').write_bytes(text_book('Ёж'))
        self.assertEqual(self.post('/api/sources/check', {'type': 'folder', 'fields': {'path': str(self.books)}})['files'], 1)
        answer = self.post('/api/sources/add', {'type': 'folder', 'fields': {'path': str(self.books)}})
        self.assertTrue(answer['running'])
        self.wait()
        state = json.loads(self.get('/api/sources/state'))
        self.assertEqual(state['connections'][0]['status']['books'], 1)
        book = json.loads(self.get('/api/library'))['books'][0]
        self.assertEqual(book['name'], 'Книга «Ёж».txt')
        self.assertTrue(self.get('/api/reader/book?id=' + book['id']).startswith(b'PK'))
        self.assertIn('Ёж', json.loads(self.get('/api/preview?id=' + book['id']))['blocks'][0]['text'])
        self.post('/api/sources/scan', {'id': state['connections'][0]['id']})
        self.wait()
        self.cfg['sources']['discovery']['roots'] = [str(self.books)]
        self.assertEqual(self.post('/api/sources/discover', {})['folders'][0]['count'], 1)
        (self.books / 'Книга «Ёж».txt').unlink()
        self.post('/api/sources/scan', {})
        self.wait()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get('/api/reader/book?id=' + book['id'])
        self.assertIn('недоступен', json.load(caught.exception)['error'])
        self.assertEqual(self.post('/api/sources/remove', {'id': state['connections'][0]['id']})['connections'], [])

    def test_shelf_routes_share_the_rights_of_connecting(self):
        (self.books / 'Полка').mkdir()
        file = self.books / 'Полка' / 'Анна.txt'
        file.write_bytes(text_book('Анна'))
        self.cfg['sources']['discovery']['roots'] = [str(self.books)]
        self.assertEqual(self.post('/api/sources/browse', {'path': str(self.books)})['folders'][0]['books'], 1)
        hit = self.post('/api/sources/find', {'query': 'анна'})['files'][0]
        self.assertEqual(hit['path'], str(file))
        book = self.post('/api/sources/add-file', {'path': hit['path']})
        self.assertFalse(book['duplicate'])
        self.assertTrue(self.post('/api/sources/add-file', {'path': hit['path']})['duplicate'])
        self.assertEqual(json.loads(self.get('/api/sources/books')), {'books': {}, 'total': 1, 'missing': []})
        stranger = urllib.request.build_opener()
        for action in (lambda: stranger.open(self.base + '/api/sources/books'),
                       lambda: stranger.open(urllib.request.Request(self.base + '/api/sources/browse', b'{}', {'Origin': self.base})),
                       lambda: self.client.open(urllib.request.Request(self.base + '/api/sources/add-file', json.dumps({'path': str(file)}).encode(), {'Origin': 'http://evil.example'}))):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                action()
            self.assertEqual(caught.exception.code, 403)

    def test_errors_are_human_and_unknown_paths_are_404(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post('/api/sources/check', {'type': 'folder', 'fields': {'path': str(self.books / 'нет')}})
        self.assertEqual(caught.exception.code, 400)
        self.assertIn('недоступна', json.load(caught.exception)['error'])
        for action in (lambda: self.get('/api/sources/none'), lambda: self.post('/api/sources/none', {})):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                action()
            self.assertEqual(caught.exception.code, 404)

    def test_pdf_with_ascii_name_is_served_through_the_link(self):
        pdf = self.books / 'book.pdf'
        make_pdf(pdf, 'Served')
        self.add('folder', path=str(self.books))
        book = self.only_book()
        for query in ('', '&inline=1'):
            self.assertEqual(self.get('/api/source?id=' + book + query), pdf.read_bytes())
        self.assertTrue(self.get('/api/source-preview?id=' + book).startswith(b'\x89PNG'))

    def test_pdf_with_non_ascii_name_is_served_through_the_link(self):
        pdf = self.books / 'Книга.pdf'
        make_pdf(pdf, 'Served')
        self.add('folder', path=str(self.books))
        book = self.only_book()
        for query in ('', '&inline=1'):
            self.assertEqual(self.get('/api/source?id=' + book + query), pdf.read_bytes())


if __name__ == '__main__':
    unittest.main()
