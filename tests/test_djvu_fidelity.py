import unittest, tempfile, subprocess, hashlib, io
from pathlib import Path
from unittest.mock import patch
import pymupdf
from PIL import Image
from bookbridge.documents import extract, tool

C44 = tool('c44')
DJVM = tool('djvm')
DDJVU = tool('ddjvu')
DJVUSED = tool('djvused')
DJVUTXT = tool('djvutxt')
TOOLS_OK = all([C44, DJVM, DDJVU, DJVUSED, DJVUTXT])


def _make_ppm(path: Path, w: int, h: int, rgb: tuple):
    with open(path, 'wb') as f:
        f.write(f'P6\n{w} {h}\n255\n'.encode())
        f.write(bytes(rgb) * w * h)


def _build_fixture(td: Path):
    p1, p2 = td / 'p1.ppm', td / 'p2.ppm'
    d1, d2 = td / 'p1.djvu', td / 'p2.djvu'
    combined = td / 'combined.djvu'
    _make_ppm(p1, 96, 48, (255, 0, 0))
    _make_ppm(p2, 150, 100, (0, 0, 255))
    subprocess.run([C44, '-dpi', '96', str(p1), str(d1)], check=True)
    subprocess.run([C44, '-dpi', '300', str(p2), str(d2)], check=True)
    subprocess.run([DJVM, '-c', str(combined), str(d1), str(d2)], check=True)
    return combined, p1, p2


@unittest.skipUnless(TOOLS_OK, 'DjVuLibre tools missing')
class TestDjvuFidelity(unittest.TestCase):

    def test_geometry_and_native_pixels(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            combined, p1, p2 = _build_fixture(td)
            orig_hash = hashlib.sha256(combined.read_bytes()).hexdigest()
            result = extract(str(combined), str(td / 'work'))
            pdf_path = Path(result['path'])
            self.assertTrue(pdf_path.exists())
            with pymupdf.open(str(pdf_path)) as doc:
                self.assertEqual(len(doc), 2)
                pg0 = doc[0]
                self.assertAlmostEqual(pg0.rect.width, 96 * 72 / 96, places=1)
                self.assertAlmostEqual(pg0.rect.height, 48 * 72 / 96, places=1)
                pg1 = doc[1]
                self.assertAlmostEqual(pg1.rect.width, 150 * 72 / 300, places=1)
                self.assertAlmostEqual(pg1.rect.height, 100 * 72 / 300, places=1)
                for pn, ppm_src in enumerate([p1, p2], start=1):
                    xrefs = doc.get_page_images(pn - 1)
                    self.assertTrue(xrefs)
                    xref = xrefs[0][0]
                    info = doc.extract_image(xref)
                    with Image.open(io.BytesIO(info['image'])) as img:
                        pdf_img = img.convert('RGB')
                        subprocess.run(
                            [DDJVU, '-format=ppm', '-subsample=1',
                             '-page=' + str(pn), str(combined), str(td / 'ref.ppm')],
                            check=True)
                        with Image.open(str(td / 'ref.ppm')) as ref:
                            ref_rgb = ref.convert('RGB')
                            self.assertEqual(pdf_img.size, ref_rgb.size)
                            self.assertEqual(pdf_img.tobytes(), ref_rgb.tobytes())
            self.assertEqual(hashlib.sha256(combined.read_bytes()).hexdigest(), orig_hash)

    def test_pages_not_blank(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            combined, _, _ = _build_fixture(td)
            result = extract(str(combined), str(td / 'work'))
            with pymupdf.open(result['path']) as doc:
                for page in doc:
                    pix = page.get_pixmap()
                    self.assertGreater(len(set(pix.samples)), 1)

    def test_zero_page_count_raises(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            djvu = td / 'fake.djvu'
            djvu.write_bytes(b'\x00')
            with patch('bookbridge.documents.subprocess.check_output', return_value=b'0'):
                with self.assertRaises(ValueError) as ctx:
                    extract(str(djvu), str(td / 'work'))
                self.assertIn('\u0441\u0442\u0440\u0430\u043d\u0438\u0446', str(ctx.exception).lower())

    def test_malformed_page_count_raises(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            djvu = td / 'bad.djvu'
            djvu.write_bytes(b'\x00')
            with patch('bookbridge.documents.subprocess.check_output', return_value=b'NOT-A-COUNT'):
                with self.assertRaises(ValueError):
                    extract(str(djvu), str(td / 'work'))

    def test_missing_djvused_raises(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            djvu = td / 'x.djvu'
            djvu.write_bytes(b'\x00')
            with patch('bookbridge.documents.tool', side_effect=lambda n: '' if n == 'djvused' else '/bin/true'):
                with self.assertRaises(ValueError):
                    extract(str(djvu), str(td / 'work'))

    def test_cleanup_on_decode_failure(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            combined, _, _ = _build_fixture(td)
            work = td / 'work'
            with patch('PIL.Image.open', side_effect=ValueError('forced')):
                with self.assertRaises(ValueError):
                    extract(str(combined), str(work))
            leftover = work / 'djvu-page.ppm'
            self.assertFalse(leftover.exists(), 'temp PPM not cleaned up after failure')

    def test_malformed_dpi_raises(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            djvu = td / 'fake.djvu'
            djvu.write_bytes(b'\x00')
            for dpi in (b'BAD', b'0'):
                with self.subTest(dpi=dpi):
                    dump = b'INFO [10] DjVu 96x48, v24, ' + dpi + b' dpi'
                    with patch('bookbridge.documents.subprocess.check_output', side_effect=[b'1', dump]):
                        with self.assertRaises(ValueError):
                            extract(str(djvu), str(td / 'work'))
                    self.assertFalse((td / 'work' / 'djvu-page.ppm').exists())


if __name__ == '__main__':
    unittest.main()
