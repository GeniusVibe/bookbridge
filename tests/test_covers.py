import base64
import contextlib
import copy
import hashlib
import http.cookiejar
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image

from bookbridge import covers, jobs, library, server, settings


def png_bytes(color, width=8, height=12):
    image = Image.new('RGB', (width, height), color)
    stream = io.BytesIO()
    image.save(stream, format='PNG')
    return stream.getvalue()


RED = png_bytes((255, 0, 0))
BLUE = png_bytes((0, 0, 255))

BASE_COVER = {
    'width': 240,
    'height': 360,
    'max_source_bytes': 10 ** 7,
    'max_image_bytes': 2 * 10 ** 6,
    'max_image_pixels': 10 ** 7,
    'max_zip_entries': 500,
}

CONTAINER = ('<?xml version="1.0"?>'
             '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
             '<rootfiles><rootfile full-path="content.opf" '
             'media-type="application/oebps-package+xml"/></rootfiles></container>')


def epub_opf(version, properties='', meta_cover=False, cover_href='blue.png'):
    manifest = ('<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
                '<item id="decoy" href="red.png" media-type="image/png"/>'
                f'<item id="cover-image" href="{cover_href}" media-type="image/png"{properties}/>')
    meta = '<meta name="cover" content="cover-image"/>' if meta_cover else ''
    return ('<?xml version="1.0"?>'
            f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="uid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:identifier id="uid">urn:uuid:cover-tests</dc:identifier>'
            '<dc:title>Обложка</dc:title><dc:language>ru</dc:language>' + meta + '</metadata>'
            '<manifest>' + manifest + '</manifest>'
            '<spine><itemref idref="chapter"/></spine></package>')


def epub_bytes(opf):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('mimetype', 'application/epub+zip')
        archive.writestr('META-INF/container.xml', CONTAINER)
        archive.writestr('content.opf', opf)
        archive.writestr('chapter.xhtml',
                         '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Глава</p></body></html>')
        archive.writestr('red.png', RED)
        archive.writestr('blue.png', BLUE)
    return buffer.getvalue()


def fb2_bytes(binaries):
    body = ''.join(f'<binary id="{bid}" content-type="image/png">{data}</binary>'
                   for bid, data in binaries)
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
            'xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<description><title-info><book-title>Тест</book-title>'
            '<coverpage><image xlink:href="#cover"/></coverpage></title-info></description>'
            '<body><section><p>Текст книги.</p></section></body>'
            + body + '</FictionBook>').encode('utf-8')


class CoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / 'files').mkdir()
        (self.root / 'outside').mkdir()
        (self.root / 'static').mkdir()
        (self.root / 'static' / 'index.html').write_text('<html>BookBridge</html>', encoding='utf-8')
        self.cfg = copy.deepcopy(settings.config())
        self.cfg.setdefault('ui', {}).setdefault('library', {})['cover'] = dict(BASE_COVER)
        (self.root / 'config.json').write_text(json.dumps(self.cfg, ensure_ascii=False),
                                               encoding='utf-8')
        self.patches = [
            patch.object(jobs, 'DATA', self.root),
            patch.object(jobs, 'DB', self.root / 'library.sqlite3'),
            patch.object(covers, 'DATA', self.root),
            patch.object(covers, 'config', lambda: self.cfg),
            patch.object(library, 'DATA', self.root),
            patch.object(library, 'config', lambda: {'ui': {'preview_page_size': 40}}),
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

    def make_book(self, ext, data, name):
        if isinstance(data, str):
            data = data.encode('utf-8')
        identity = uuid.uuid4().hex
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True)
        original = directory / f'original.{ext}'
        original.write_bytes(data)
        jobs.analyse(identity, original, name)
        canonical = library.register(identity)['id']
        return canonical, original

    def pdf_bytes(self):
        doc = fitz.open()
        try:
            first = doc.new_page()
            first.draw_rect(first.rect, color=None, fill=(1, 0, 0))
            second = doc.new_page()
            second.draw_rect(second.rect, color=None, fill=(0, 1, 0))
            second.insert_text((72, 72), 'Page two')
            return doc.tobytes()
        finally:
            doc.close()

    def assert_cover(self, data, color):
        self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
        with Image.open(io.BytesIO(data)) as image:
            self.assertLessEqual(image.width, self.cfg['ui']['library']['cover']['width'])
            self.assertLessEqual(image.height, self.cfg['ui']['library']['cover']['height'])
            pixel = image.convert('RGB').getpixel((0, 0))
        if color == 'blue':
            self.assertGreater(pixel[2], 200)
            self.assertLess(pixel[0], 50)
        else:
            self.assertGreater(pixel[0], 200)
            self.assertLess(pixel[2], 50)

    def sha(self, original):
        return hashlib.sha256(original.read_bytes()).hexdigest()

    def test_epub3_properties_cover_selected_blue(self):
        book, original = self.make_book(
            'epub', epub_bytes(epub_opf('3.0', properties=' properties="cover-image"')),
            'EPUB3 Книга.epub')
        before = self.sha(original)
        data = covers.thumbnail(book)
        self.assertIsNotNone(data)
        self.assert_cover(data, 'blue')
        self.assertEqual(self.sha(original), before)

    def test_epub2_meta_cover_selected_blue(self):
        book, original = self.make_book(
            'epub', epub_bytes(epub_opf('2.0', meta_cover=True)), 'EPUB2 Книга.epub')
        before = self.sha(original)
        data = covers.thumbnail(book)
        self.assertIsNotNone(data)
        self.assert_cover(data, 'blue')
        self.assertEqual(self.sha(original), before)

    def test_fb2_coverpage_binary_blue(self):
        data = fb2_bytes([('decoy', base64.b64encode(RED).decode()),
                          ('cover', base64.b64encode(BLUE).decode())])
        book, original = self.make_book('fb2', data, 'FB2 Книга.fb2')
        before = self.sha(original)
        cover = covers.thumbnail(book)
        self.assertIsNotNone(cover)
        self.assert_cover(cover, 'blue')
        self.assertEqual(self.sha(original), before)

    def test_pdf_first_page_red_and_bounded(self):
        book, original = self.make_book('pdf', self.pdf_bytes(), 'PDF Книга.pdf')
        before = self.sha(original)
        data = covers.thumbnail(book)
        self.assertIsNotNone(data)
        self.assert_cover(data, 'red')
        self.assertEqual(self.sha(original), before)

    def test_txt_without_cover_is_none(self):
        book, _ = self.make_book('txt', 'страница <html> текст\n\n' * 50, 'страница.html.txt')
        self.assertIsNone(covers.thumbnail(book))

    def test_epub_without_cover_marker_is_none(self):
        book, _ = self.make_book('epub', epub_bytes(epub_opf('3.0')), 'Без обложки.epub')
        self.assertIsNone(covers.thumbnail(book))

    def test_fb2_bad_base64_none_and_no_leak_in_cover_warning(self):
        data = fb2_bytes([('cover', '!!!not-base64-contents!!!')])
        book, original = self.make_book('fb2', data, 'Битая FB2.fb2')
        with self.assertLogs(level='WARNING') as logs:
            result = covers.thumbnail(book)
        self.assertIsNone(result)
        cover_lines = [line for line in logs.output if 'Cover failed' in line]
        self.assertTrue(cover_lines)
        joined = '\n'.join(cover_lines)
        self.assertNotIn(str(original), joined)
        self.assertNotIn('not-base64-contents', joined)

    def test_cache_hit_bypasses_render(self):
        book, _ = self.make_book('pdf', self.pdf_bytes(), 'Кэш PDF.pdf')
        first = covers.thumbnail(book)
        self.assertIsNotNone(first)
        with patch.object(covers, '_render_pdf',
                          side_effect=AssertionError('cache miss')):
            second = covers.thumbnail(book)
        self.assertEqual(first, second)

    def test_config_dimensions_change_renders_fresh(self):
        book, _ = self.make_book('pdf', self.pdf_bytes(), 'Размер PDF.pdf')
        first = covers.thumbnail(book)
        self.assertIsNotNone(first)
        self.cfg['ui']['library']['cover']['width'] = 100
        self.cfg['ui']['library']['cover']['height'] = 150
        calls = []
        real = covers._render_pdf

        def spy(path, cfg):
            calls.append(1)
            return real(path, cfg)

        with patch.object(covers, '_render_pdf', side_effect=spy):
            second = covers.thumbnail(book)
        self.assertTrue(calls)
        self.assertIsNotNone(second)
        with Image.open(io.BytesIO(second)) as image:
            self.assertLessEqual(image.width, 100)
            self.assertLessEqual(image.height, 150)
        self.assertNotEqual(first, second)

    def test_resource_bounds_reject_oversize_and_pixels(self):
        self.cfg['ui']['library']['cover']['max_image_bytes'] = 8
        book, _ = self.make_book(
            'epub', epub_bytes(epub_opf('3.0', properties=' properties="cover-image"')),
            'Тяжёлая.epub')
        self.assertIsNone(covers.thumbnail(book))
        self.cfg['ui']['library']['cover']['max_image_bytes'] = BASE_COVER['max_image_bytes']
        self.cfg['ui']['library']['cover']['max_image_pixels'] = 1
        book2, _ = self.make_book(
            'epub', epub_bytes(epub_opf('3.0', properties=' properties="cover-image"')),
            'Пиксели.epub')
        self.assertIsNone(covers.thumbnail(book2))

    def test_malicious_epub_cover_hrefs_return_none(self):
        for href in ['../secret.png', '/secret.png', '..%2Fsecret.png']:
            with self.subTest(href=href):
                outside_before = sorted(str(p) for p in (self.root / 'outside').rglob('*'))
                opf = epub_opf('3.0', properties=' properties="cover-image"', cover_href=href)
                book, original = self.make_book('epub', epub_bytes(opf), 'Злая.epub')
                before = self.sha(original)
                self.assertIsNone(covers.thumbnail(book))
                self.assertEqual(self.sha(original), before)
                outside_after = sorted(str(p) for p in (self.root / 'outside').rglob('*'))
                self.assertEqual(outside_before, outside_after)

    def test_cache_symlink_not_read_and_source_unchanged(self):
        book, original = self.make_book('pdf', self.pdf_bytes(), 'Симлинк PDF.pdf')
        first = covers.thumbnail(book)
        self.assertIsNotNone(first)
        directory = jobs.file_dir(book)
        cache = next(p for p in directory.iterdir()
                     if p.name.startswith(covers.CACHE_PREFIX) and p.name.endswith('.png'))
        outside = self.root / 'outside' / 'evil.png'
        outside.write_bytes(b'evil')
        cache.unlink()
        self.symlink(cache, outside)
        before = self.sha(original)
        second = covers.thumbnail(book)
        self.assertNotEqual(second, b'evil')
        self.assertEqual(outside.read_bytes(), b'evil')
        self.assertEqual(self.sha(original), before)

    def test_http_library_cover_api_real_server(self):
        epub_book, _ = self.make_book(
            'epub', epub_bytes(epub_opf('3.0', properties=' properties="cover-image"')),
            'HTTP EPUB.epub')
        txt_book, _ = self.make_book('txt', 'текст\n\n' * 50, 'HTTP TXT.txt')
        http_cfg = copy.deepcopy(self.cfg)
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        port = httpd.server_port
        http_cfg['app']['port'] = port
        http_cfg['app']['host'] = '127.0.0.1'
        config_patch = patch.object(server, 'config', lambda: http_cfg)
        root_patch = patch.object(server, 'ROOT', self.root)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        config_patch.start()
        root_patch.start()
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)
        self.addCleanup(root_patch.stop)
        self.addCleanup(config_patch.stop)
        base = f'http://127.0.0.1:{port}'
        client = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        client.open(base + '/').read()
        payload = client.open(base + '/api/library/cover?id=' + epub_book)
        self.assertEqual(payload.status, 200)
        self.assert_cover(payload.read(), 'blue')
        anonymous = urllib.request.build_opener()
        with self.assertRaises(urllib.error.HTTPError) as error:
            anonymous.open(base + '/api/library/cover?id=' + epub_book)
        self.assertIn(error.exception.code, (401, 403))
        error.exception.read()
        response = client.open(base + '/api/library/cover?id=' + txt_book)
        self.assertEqual(response.status, 204)
        self.assertEqual(response.read(), b'')
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.open(base + '/api/library/cover?id=' + 'f' * 32)
        self.assertEqual(error.exception.code, 400)
        error.exception.read()

    def test_save_config_rejects_invalid_and_keeps_bytes(self):
        config_patch = patch.object(settings, 'ROOT', self.root)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        config_path = self.root / 'config.json'
        before = config_path.read_bytes()
        invalid_ids = copy.deepcopy(settings.config())
        views = invalid_ids['ui']['library']['views']
        views[1]['id'] = views[0]['id']
        with self.assertRaises(ValueError):
            settings.save_config(invalid_ids)
        invalid_label = copy.deepcopy(settings.config())
        invalid_label['ui']['library']['views'][1]['label'] = 123
        with self.assertRaises(ValueError):
            settings.save_config(invalid_label)
        invalid_width = copy.deepcopy(settings.config())
        invalid_width['ui']['library']['cover']['width'] = True
        with self.assertRaises(ValueError):
            settings.save_config(invalid_width)
        invalid_view = copy.deepcopy(settings.config())
        invalid_view['ui']['library']['view'] = ['list']
        with self.assertRaises(ValueError):
            settings.save_config(invalid_view)
        invalid_row = copy.deepcopy(settings.config())
        invalid_row['ui']['library']['views'][0] = None
        with self.assertRaises(ValueError):
            settings.save_config(invalid_row)
        for section in ('app', 'runtime'):
            invalid_port = copy.deepcopy(settings.config())
            invalid_port[section]['port'] = str(invalid_port[section]['port'])
            with self.assertRaises(ValueError):
                settings.save_config(invalid_port)
        with patch.object(covers, 'config', lambda: invalid_width):
            with self.assertRaises(ValueError):
                covers._cover_config()
        self.assertEqual(config_path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
