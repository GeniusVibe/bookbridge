"""Tests for bookbridge.documents.extract archive preflight (unittest)."""
import copy
import io
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch, MagicMock

from bookbridge import documents, settings as real_settings
from tests.test_reader_books import epub_bytes, CHAPTER
from bookbridge.archives import scan, read_member

LIMITS = {
    'max_entries': 10000,
    'max_total_bytes': 268435456,
    'max_member_bytes': 1024,
    'max_compression_ratio': 300,
}


def _docx_bytes(xml_body):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('word/document.xml', xml_body)
    return buf.getvalue()


class ExtractPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name) / 'work'
        self.cfg = copy.deepcopy(real_settings.config())
        self.cfg['ui']['reader']['archive'] = dict(LIMITS)
        self.config_patch = patch.object(real_settings, 'config', lambda: self.cfg)
        self.config_patch.start()

    def tearDown(self):
        self.config_patch.stop()
        self.tmp.cleanup()

    def test_epub_oversized_member_raises_before_open(self):
        big = CHAPTER.replace('</p>', 'X' * 5000 + '</p>')
        data = epub_bytes(chapter=big)
        src = Path(self.tmp.name) / 'big.epub'
        src.write_bytes(data)
        with patch('bookbridge.documents.zipfile.ZipFile.open', side_effect=AssertionError('open called')):
            with self.assertRaises(ValueError):
                documents.extract(src, self.work)

    def test_docx_oversized_member_raises_before_open(self):
        xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' \
              '<w:p><w:r><w:t>' + 'A' * 5000 + '</w:t></w:r></w:p></w:body></w:document>'
        data = _docx_bytes(xml)
        src = Path(self.tmp.name) / 'big.docx'
        src.write_bytes(data)
        with patch('bookbridge.documents.zipfile.ZipFile.open', side_effect=AssertionError('open called')):
            with self.assertRaises(ValueError):
                documents.extract(src, self.work)

    def test_source_size_cap_rejects_before_constructor(self):
        self.cfg['ui']['reader']['archive']['max_total_bytes'] = 8
        data = epub_bytes()
        src = Path(self.tmp.name) / 'cap.epub'
        src.write_bytes(data)
        original = src.read_bytes()
        with patch('bookbridge.documents.zipfile.ZipFile', side_effect=AssertionError('ctor called')):
            with self.assertRaises(ValueError):
                documents.extract(src, self.work)
        self.assertEqual(src.read_bytes(), original)

    def test_read_member_enforces_cap_plus_one(self):
        sizes=[]
        class TrackingBytes(io.BytesIO):
            def read(self,n=-1):sizes.append(n);return super().read(n)
        fake_member = TrackingBytes(b'B' * 1024)
        fake_zip = MagicMock()
        fake_zip.open.return_value.__enter__ = lambda s: fake_member
        fake_zip.open.return_value.__exit__ = lambda s, *a: False
        with self.assertRaises(ValueError):
            read_member(fake_zip, 'name', 64)
        self.assertEqual(sizes,[65])

    def test_entry_name_accepts_valid_and_rejects_traversal_symlink(self):
        from bookbridge.archives import entry_name
        self.assertEqual(entry_name('word/document.xml'), 'word/document.xml')
        self.assertEqual(entry_name('OEBPS/chapter.xhtml'), 'OEBPS/chapter.xhtml')
        for bad in ('../etc/passwd', 'foo%2fbar', 'a\\b', '%2e%2e/x'):
            with self.assertRaises(ValueError):
                entry_name(bad)
        infos, names = scan(
            type('Z', (), {'infolist': lambda self: [
                type('I', (), {'filename': 'ok.txt', 'external_attr': 0, 'flag_bits': 0,
                               'file_size': 1, 'compress_size': 1})(),
            ]})(),
            LIMITS,
        )
        self.assertIn('ok.txt', names)
        sym = type('I', (), {'filename': 'link', 'external_attr': (stat.S_IFLNK | 0o777) << 16,
                             'flag_bits': 0, 'file_size': 0, 'compress_size': 0})()
        with self.assertRaises(ValueError):
            scan(type('Z', (), {'infolist': lambda self: [sym]})(), LIMITS)

    def test_source_hash_unchanged_after_extract_failure(self):
        import hashlib
        data = epub_bytes()
        src = Path(self.tmp.name) / 'hash.epub'
        src.write_bytes(data)
        before = hashlib.sha256(data).hexdigest()
        try:
            documents.extract(src, self.work)
        except ValueError:
            pass
        after = hashlib.sha256(src.read_bytes()).hexdigest()
        self.assertEqual(before, after)

