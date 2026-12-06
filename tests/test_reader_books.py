"""Tests for bookbridge.reader_books.prepare (native EPUB pipeline, unittest)."""
import base64
import copy
import http.cookiejar
import http.server
import io
import json
import os
import stat
import threading
import tempfile
import unittest
import uuid
import warnings
import zipfile
import contextlib
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from bookbridge import jobs, library, reader_books, server
from bookbridge import settings as real_settings

PNG_1PX = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)
LIMITS = {
    'max_entries': 10000,
    'max_total_bytes': 268435456,
    'max_member_bytes': 33554432,
    'max_compression_ratio': 300,
}

CONTAINER = (
    '<?xml version="1.0"?>'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
    '</container>'
)
OPF = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
    '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
    '<dc:identifier id="uid">urn:uuid:1234</dc:identifier><dc:title>Fixture</dc:title></metadata>'
    '<manifest>'
    '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="css" href="styles.css" media-type="text/css"/>'
    '<item id="img" href="../images/pic.png" media-type="image/png"/>'
    '</manifest>'
    '<spine><itemref idref="{ref}"/></spine>'
    '</package>'
)
NAV = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<!DOCTYPE html>'
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
    '<head><title>Nav</title></head>'
    '<body><nav epub:type="toc"><ol><li><a href="chapter.xhtml#s1">Chapter One</a></li></ol></nav></body>'
    '</html>'
)
CSS = 'body { color: #111; }\np { margin: 0; }\n'
CHAPTER = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<!DOCTYPE html>'
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
    '<head><title>C</title>'
    '<meta http-equiv="refresh" content="0;url=https://evil.example"/>'
    '<link rel="stylesheet" type="text/css" href="styles.css"/></head>'
    '<body onload="steal()"><h1 id="s1">Chapter One</h1>'
    '<p>Paragraph text for reading.</p>'
    '<img src="../images/pic.png" alt="pic"/>'
    '<script>alert(1)</script>'
    '<iframe src="https://evil.example"></iframe>'
    '<a href="#s1">top</a>'
    '</body></html>'
)


def epub_bytes(chapter=CHAPTER, opf=OPF.format(ref='chapter'), extra_members=(), manifest_items=None):
    if manifest_items is not None:
        opf = opf.replace('</manifest>', manifest_items + '</manifest>')
    members = [
        ('META-INF/container.xml', CONTAINER),
        ('OEBPS/content.opf', opf),
        ('OEBPS/nav.xhtml', NAV),
        ('OEBPS/chapter.xhtml', chapter),
        ('OEBPS/styles.css', CSS),
        ('images/pic.png', PNG_1PX),
    ]
    members.extend(extra_members)
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr(zipfile.ZipInfo('mimetype'), b'application/epub+zip', compress_type=zipfile.ZIP_STORED)
            for name, data in members:
                z.writestr(name, data)
    return buf.getvalue()


class ReaderBooksBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / 'files').mkdir()
        (self.root / 'jobs').mkdir()
        self.cfg = copy.deepcopy(real_settings.config())
        self.cfg['ui']['reader']['archive'] = dict(LIMITS)
        self.patches = [
            patch.object(jobs, 'DATA', self.root),
            patch.object(jobs, 'DB', self.root / 'library.sqlite3'),
            patch.object(library, 'DATA', self.root),
            patch.object(library, 'config', lambda: {'ui': {}}),
            patch.object(reader_books, 'DATA', self.root),
            patch.object(reader_books, 'config', lambda: self.cfg),
        ]
        for item in self.patches:
            item.start()
        jobs.init()
        library.init()
        real_files = real_settings.DATA / 'files'
        real_jobs = real_settings.DATA / 'jobs'
        self.real_snapshot = {
            'files': sorted(p.name for p in real_files.iterdir()) if real_files.exists() else [],
            'jobs': sorted(p.name for p in real_jobs.iterdir()) if real_jobs.exists() else [],
        }

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        real_files = real_settings.DATA / 'files'
        real_jobs = real_settings.DATA / 'jobs'
        self.assertEqual(
            sorted(p.name for p in real_files.iterdir()) if real_files.exists() else [],
            self.real_snapshot['files'],
            'test touched production DATA/files',
        )
        self.assertEqual(
            sorted(p.name for p in real_jobs.iterdir()) if real_jobs.exists() else [],
            self.real_snapshot['jobs'],
            'test touched production DATA/jobs',
        )
        self.tmp.cleanup()

    def stage_source(self, data, name='book.epub', fmt='epub', document=None):
        fid = uuid.uuid4().hex
        directory = jobs.file_dir(fid)
        directory.mkdir(parents=True)
        original = directory / name
        original.write_bytes(data)
        meta = {'id': fid, 'name': name, 'state': 'ready', 'format': fmt}
        (directory / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        if document is None:
            document = {'path': str(original)}
        (directory / 'document.json').write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
        return fid

    def stage_malicious(self, data, name='evil.epub'):
        return self.stage_source(data, name=name, fmt='epub')

    def cache_dir(self, fid):
        return self.root / 'files' / fid / 'reader' / 'epub'

    def assert_valid_epub(self, path):
        self.assertTrue(path.is_file())
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.infolist()[0].filename, 'mimetype')
            self.assertEqual(z.read('mimetype'), b'application/epub+zip')
        return path


class PrepareEpubSourceTests(ReaderBooksBase):
    def test_sanitization_retains_content_and_strips_threats(self):
        fid = self.stage_source(epub_bytes())
        original_sha = reader_books._sha256(jobs.file_dir(fid) / 'book.epub')
        out = reader_books.prepare(fid, 'source')
        self.assert_valid_epub(out)
        self.assertEqual(out.parent, self.cache_dir(fid))
        self.assertEqual(reader_books._sha256(jobs.file_dir(fid) / 'book.epub'), original_sha)
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertIn('OEBPS/chapter.xhtml', names)
            chapter = z.read('OEBPS/chapter.xhtml').decode('utf-8')
            self.assertIn('Paragraph text for reading.', chapter)
            self.assertIn('Chapter One', chapter)
            self.assertIn('id="s1"', chapter)
            self.assertIn('styles.css', chapter)
            self.assertIn('images/pic.png', chapter)
            self.assertNotIn('<script', chapter)
            self.assertNotIn('alert(1)', chapter)
            self.assertNotIn('onload', chapter)
            self.assertNotIn('iframe', chapter)
            self.assertNotIn('refresh', chapter)
            self.assertNotIn('url=https://evil.example', chapter)
            self.assertIn('Content-Security-Policy', chapter)
            self.assertIn("default-src 'none'", chapter)
            self.assertIn("script-src 'none'", chapter)
            self.assertEqual(z.read('images/pic.png'), PNG_1PX)
            self.assertEqual(z.read('OEBPS/styles.css').decode('utf-8'), CSS)
            nav = z.read('OEBPS/nav.xhtml').decode('utf-8')
            self.assertIn('chapter.xhtml#s1', nav)

    def test_cache_identity_hit_returns_same_path_without_rebuild(self):
        fid = self.stage_source(epub_bytes())
        first = reader_books.prepare(fid, 'source')
        self.assert_valid_epub(first)
        before = sorted(p.name for p in self.cache_dir(fid).iterdir())
        second = reader_books.prepare(fid, 'source')
        self.assertEqual(first, second)
        self.assertTrue(first.is_file())
        after = sorted(p.name for p in self.cache_dir(fid).iterdir())
        self.assertEqual(before, after)
        self.assertEqual(len(after), 1)

    def test_invalid_kind_rejected(self):
        fid = self.stage_source(epub_bytes())
        with self.assertRaises(ValueError):
            reader_books.prepare(fid, 'bogus')


class PrepareMaliciousArchiveTests(ReaderBooksBase):
    def expect_rejection(self, data, name='evil.epub'):
        fid = self.stage_malicious(data, name=name)
        with self.assertRaises(ValueError):
            reader_books.prepare(fid, 'source')
        escaped = [p.name for p in self.root.iterdir() if p.name not in ('files', 'jobs', 'library.sqlite3', 'library.sqlite3-wal', 'library.sqlite3-shm')]
        self.assertEqual(escaped, [])
        self.assertFalse((self.root / 'evil.txt').exists())

    def test_traversal_entry_rejected(self):
        self.expect_rejection(epub_bytes(extra_members=[('../evil.txt', b'pwned')]))

    def test_encoded_traversal_entry_regression(self):
        # Regression: _entry_name (reader_books.py:52-57) rejects %2f/%5c but not %2e%2e.
        # Expected behaviour: ValueError. Currently this member name passes the scan
        # (no filesystem escape occurs, members are copied under their literal name),
        # so this test documents the gap until the check is fixed.
        self.expect_rejection(epub_bytes(extra_members=[('%2e%2e/evil.txt', b'pwned')]))

    def test_symlink_entry_rejected(self):
        buf = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with zipfile.ZipFile(buf, 'w') as z:
                z.writestr(zipfile.ZipInfo('mimetype'), b'application/epub+zip', compress_type=zipfile.ZIP_STORED)
                zi = zipfile.ZipInfo('OEBPS/link.txt')
                zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(zi, '/etc/passwd')
        self.expect_rejection(buf.getvalue())

    def test_duplicate_entry_rejected(self):
        buf = io.BytesIO()
        with self.assertWarns(UserWarning):
            with zipfile.ZipFile(buf, 'w') as z:
                z.writestr(zipfile.ZipInfo('mimetype'), b'application/epub+zip', compress_type=zipfile.ZIP_STORED)
                z.writestr('META-INF/container.xml', CONTAINER)
                z.writestr('OEBPS/content.opf', OPF.format(ref='chapter'))
                z.writestr('OEBPS/chapter.xhtml', CHAPTER)
                z.writestr('OEBPS/chapter.xhtml', CHAPTER)
        self.expect_rejection(buf.getvalue())

    def test_encrypted_entry_rejected(self):
        buf = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with zipfile.ZipFile(buf, 'w') as z:
                z.writestr(zipfile.ZipInfo('mimetype'), b'application/epub+zip', compress_type=zipfile.ZIP_STORED)
                z.writestr('META-INF/container.xml', CONTAINER)
                z.writestr('OEBPS/content.opf', OPF.format(ref='chapter'))
                zi = zipfile.ZipInfo('OEBPS/chapter.xhtml')
                z.writestr(zi, CHAPTER)
                zi.flag_bits |= 1
        self.expect_rejection(buf.getvalue())

    def test_entity_declaration_rejected(self):
        evil_chapter = CHAPTER.replace(
            '<!DOCTYPE html>',
            '<!DOCTYPE html [<!ENTITY xxe "pwned">]>',
        ).replace('Paragraph text for reading.', '&xxe;')
        self.expect_rejection(epub_bytes(chapter=evil_chapter))

    def test_huge_compression_ratio_rejected(self):
        bomb = b'0' * (2 * 1024 * 1024)
        self.expect_rejection(epub_bytes(extra_members=[('OEBPS/blob.txt', bomb)]))

    def test_missing_spine_chapter_rejected(self):
        self.expect_rejection(epub_bytes(opf=OPF.format(ref='ghost')))

    def test_bad_container_opf_path_rejected(self):
        bad_container = CONTAINER.replace('OEBPS/content.opf', '../outside.opf')
        # rebuild with bad container
        buf = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with zipfile.ZipFile(buf, 'w') as z:
                z.writestr(zipfile.ZipInfo('mimetype'), b'application/epub+zip', compress_type=zipfile.ZIP_STORED)
                z.writestr('META-INF/container.xml', bad_container)
                z.writestr('OEBPS/content.opf', OPF.format(ref='chapter'))
                z.writestr('OEBPS/chapter.xhtml', CHAPTER)
        self.expect_rejection(buf.getvalue())


class PrepareOutputJobTests(ReaderBooksBase):
    def test_done_epub_job_output_prepared(self):
        jid = uuid.uuid4().hex
        directory = self.root / 'jobs' / jid
        directory.mkdir(parents=True)
        outfile = directory / 'BookBridge-convert.epub'
        outfile.write_bytes(epub_bytes())
        job = {'id': jid, 'state': 'done', 'format': 'epub', 'output': 'BookBridge-convert.epub'}
        with jobs.connection() as db:
            db.execute('INSERT INTO jobs VALUES(?,?)', (jid, json.dumps(job, ensure_ascii=False)))
        out = reader_books.prepare(jid, 'output')
        self.assert_valid_epub(out)
        self.assertEqual(out.parent, self.root / 'jobs' / jid / 'reader' / 'epub')

    def test_pdf_job_uses_pdf_engine(self):
        jid = uuid.uuid4().hex
        directory = self.root / 'jobs' / jid
        directory.mkdir(parents=True)
        (directory / 'BookBridge-convert.pdf').write_bytes(b'%PDF-1.4 fake')
        job = {'id': jid, 'state': 'done', 'format': 'pdf', 'output': 'BookBridge-convert.pdf'}
        with jobs.connection() as db:
            db.execute('INSERT INTO jobs VALUES(?,?)', (jid, json.dumps(job, ensure_ascii=False)))
        with self.assertRaises(ValueError):
            reader_books.prepare(jid, 'output')


@contextlib.contextmanager
def running_server():
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


class ReaderHttpBase(ReaderBooksBase):
    """Shared HTTP plumbing: opener with cookie jar, Host/Origin bound to the real port."""

    def setUp(self):
        super().setUp()
        self.patches.append(patch.object(server, 'config', lambda: self.cfg))
        for item in self.patches[6:]:
            item.start()
    def opener(self):
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def headers(self, port, origin=False, cookie=None):
        h = {'Host': f'127.0.0.1:{port}'}
        if origin:
            h['Origin'] = f'http://127.0.0.1:{port}'
        if cookie:
            h['Cookie'] = f'bb_session={server.TOKEN}'
        return h

    def session_opener(self, port):
        """GET / once to receive the session cookie, return opener bound to it."""
        op = self.opener()
        req = urllib.request.Request(f'http://127.0.0.1:{port}/', headers=self.headers(port))
        op.open(req).read()
        return op


class ReaderHttpTests(ReaderHttpBase):
    def test_reader_book_http_auth_mime_head_and_errors(self):
        fid = self.stage_source(epub_bytes())
        with running_server() as httpd:
            port = httpd.server_port
            url = f'http://127.0.0.1:{port}/api/reader/book?id={fid}&kind=source'
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.opener().open(urllib.request.Request(url, headers=self.headers(port))).read()
            self.assertEqual(ctx.exception.code, 403)
            op = self.session_opener(port)
            resp = op.open(urllib.request.Request(url, headers=self.headers(port)))
            body = resp.read()
            self.assertEqual(resp.headers['Content-Type'], 'application/epub+zip')
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                chapter = z.read('OEBPS/chapter.xhtml').decode('utf-8')
            self.assertIn('Content-Security-Policy', chapter)
            head = op.open(urllib.request.Request(url, headers=self.headers(port), method='HEAD'))
            self.assertEqual(head.read(), b'')
            self.assertEqual(int(head.headers['Content-Length']), len(body))
            for bad in (f'/api/reader/book?id={fid}&kind=bogus', f'/api/reader/book?id={"0"*32}'):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    op.open(urllib.request.Request(f'http://127.0.0.1:{port}{bad}', headers=self.headers(port))).read()
                self.assertEqual(ctx.exception.code, 400)


class ReaderLocationHttpTests(ReaderHttpBase):
    def test_post_location_via_http(self):
        fid = uuid.uuid4().hex
        directory = jobs.file_dir(fid)
        directory.mkdir(parents=True)
        original = directory / 'original.txt'
        original.write_text('\n\n'.join(f'P{n}. {fid}' for n in range(1, 106)), encoding='utf-8')
        jobs.analyse(fid, original, 'Http Loc.txt')
        library.register(fid)
        location = {'type': 'epub_cfi', 'value': 'epubcfi(/6/4)'}
        with running_server() as httpd:
            port = httpd.server_port
            op = self.session_opener(port)
            def post(body, cookie=True, origin=True):
                req = urllib.request.Request(
                    f'http://127.0.0.1:{port}/api/library/location',
                    data=json.dumps(body).encode(), method='POST',
                    headers={'Content-Type': 'application/json', **self.headers(port, origin, cookie)})
                return (op if cookie else self.opener()).open(req).read()
            returned = json.loads(post({'id': fid, 'location': location}))
            self.assertEqual(returned['location'], location)
            book = json.loads(op.open(urllib.request.Request(
                f'http://127.0.0.1:{port}/api/library/book?id={fid}', headers=self.headers(port))).read())
            self.assertEqual(book['location'], location)
            for bad_body, want in (({'id': fid, 'location': location, 'extra': 1}, 400),):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    post(bad_body)
                self.assertEqual(ctx.exception.code, want)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                req = urllib.request.Request(
                    f'http://127.0.0.1:{port}/api/library/location',
                    data=json.dumps({'id': fid, 'location': location}).encode(), method='POST',
                    headers={'Content-Type': 'application/json', 'Origin': 'http://evil.example',
                             **self.headers(port, cookie=True)})
                op.open(req).read()
            self.assertEqual(ctx.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post({'id': fid, 'location': location}, cookie=False)
            self.assertEqual(ctx.exception.code, 403)
        self.assertEqual(library.get_book(fid)['position'], 0)


class ReaderCspHeaderTests(ReaderHttpBase):
    @unittest.skipUnless((real_settings.ROOT / 'static' / 'reader' / 'index.html').is_file(),
                         'reader index.html not present in static assets')
    def test_reader_csp_header_differs_from_public_root(self):
        with running_server() as httpd:
            port = httpd.server_port
            op = self.session_opener(port)
            def csp(path):
                resp = op.open(urllib.request.Request(f'http://127.0.0.1:{port}{path}', headers=self.headers(port)))
                resp.read()
                return resp.headers['Content-Security-Policy']
            reader = csp('/reader/index.html')
            root = csp('/')
        self.assertIn("frame-src 'self' blob:", reader)
        self.assertIn("style-src 'self' 'unsafe-inline' blob:", reader)
        self.assertIn("style-src 'self'", root)
        self.assertNotIn('blob:', root.split('style-src', 1)[1].split(';')[0])
        self.assertNotIn('blob:', root.split('script-src', 1)[1].split(';')[0])
        self.assertNotIn('unsafe-eval', root)


class PrepareOutputTxtHttpTests(ReaderHttpBase):
    def test_done_txt_job_output_prepared(self):
        jid = uuid.uuid4().hex
        directory = self.root / 'jobs' / jid
        directory.mkdir(parents=True)
        outfile = directory / 'BookBridge-convert.txt'
        outfile.write_text('\n\n'.join(f'Paragraph {n}.' for n in range(1, 106)), encoding='utf-8')
        sha = reader_books._sha256(outfile)
        job = {'id': jid, 'state': 'done', 'format': 'txt', 'output': 'BookBridge-convert.txt'}
        with jobs.connection() as db:
            db.execute('INSERT INTO jobs VALUES(?,?)', (jid, json.dumps(job, ensure_ascii=False)))
        out = reader_books.prepare(jid, 'output')
        self.assert_valid_epub(out)
        self.assertEqual(out.parent, self.root / 'jobs' / jid / 'reader' / 'epub')
        with zipfile.ZipFile(out) as z:
            text = b'\n'.join(z.read(n) for n in z.namelist() if n.endswith(('.xhtml', '.html')))
        self.assertIn('Paragraph 105.'.encode('utf-8'), text)
        self.assertEqual(reader_books._sha256(outfile), sha)


class PrepareTxtPipelineTests(ReaderBooksBase):
    def test_txt_105_paragraphs_native_pipeline(self):
        fid = uuid.uuid4().hex
        directory = jobs.file_dir(fid)
        directory.mkdir(parents=True)
        original = directory / 'original.txt'
        original.write_text(
            '\n\n'.join(f'Paragraph {n}. {fid}' for n in range(1, 106)),
            encoding='utf-8',
        )
        jobs.analyse(fid, original, 'Reader Books.txt')
        meta = json.loads((directory / 'meta.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['state'], 'ready')
        self.assertEqual(meta['format'], 'txt')
        out = reader_books.prepare(fid, 'source')
        self.assert_valid_epub(out)
        with zipfile.ZipFile(out) as z:
            text = b'\n'.join(z.read(n) for n in z.namelist() if n.endswith(('.xhtml', '.html')))
        self.assertIn('Paragraph 1.'.encode('utf-8'), text)
        self.assertIn('Paragraph 105.'.encode('utf-8'), text)
        self.assertIn(b'Content-Security-Policy', text)


@unittest.skipUnless(
    os.environ.get('BOOKBRIDGE_ALICE_EPUB'),
    'set BOOKBRIDGE_ALICE_EPUB to a real illustrated Alice in Wonderland EPUB to run',
)
class RealClassicsSampleTests(ReaderBooksBase):
    def test_alice_sample_38_illustrations(self):
        source = Path(os.environ['BOOKBRIDGE_ALICE_EPUB'])
        fid = self.stage_source(source.read_bytes(), name='alice.epub')
        out = reader_books.prepare(fid, 'source')
        self.assert_valid_epub(out)
        images = []
        with zipfile.ZipFile(out) as z:
            for name in z.namelist():
                if name.lower().endswith(('.png', '.jpg', '.jpeg', '.gif')):
                    data = z.read(name)
                    self.assertTrue(
                        data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'\xff\xd8\xff' or data[:6] in (b'GIF87a', b'GIF89a'),
                        f'{name} is not a real image',
                    )
                    images.append(name)
        self.assertEqual(len(images), 38)


if __name__ == '__main__':
    unittest.main()

