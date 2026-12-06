import copy
import hashlib
import io
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from bookbridge import jobs, library, providers
from bookbridge.settings import config


class ScanReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / 'files').mkdir()
        self.cfg = copy.deepcopy(config())
        for p in self.cfg.get('providers', []):
            if p.get('type') == 'argos':
                self.cfg['translation']['provider'] = p['id']
                break
        else:
            self.fail('no argos provider configured')
        self.cfg['translation']['source'] = 'en'
        self.cfg['translation']['target'] = 'ru'
        self.patches = [
            patch.object(jobs, 'DATA', self.root),
            patch.object(jobs, 'DB', self.root / 'library.sqlite3'),
            patch.object(library, 'DATA', self.root),
            patch.object(jobs, 'config', lambda: copy.deepcopy(self.cfg)),
        ]
        for p in self.patches:
            p.start()
        jobs.init()
        library.init()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def sha(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def add_file(self, pdf, name='scan.pdf'):
        identity = uuid.uuid4().hex
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True)
        original = directory / ('original.' + name.rsplit('.', 1)[-1])
        original.write_bytes(pdf)
        return identity, original

    def make_scan_pdf(self, pages=2):
        doc = fitz.open()
        try:
            for color in ((255, 0, 0), (0, 0, 255))[:pages]:
                page = doc.new_page()
                buf = io.BytesIO()
                Image.new('RGB', (200, 200), color).save(buf, format='PNG')
                page.insert_image(page.rect, stream=buf.getvalue(), keep_proportion=False)
            data = doc.tobytes()
        finally:
            doc.close()
        return data

    def analyse_scan(self, pages=2):
        identity, original = self.add_file(self.make_scan_pdf(pages))
        jobs.analyse(identity, original, 'scan.pdf')
        return identity, original

    def test_scan_pdf_analysis(self):
        identity, original = self.add_file(self.make_scan_pdf())
        before = self.sha(original)
        jobs.analyse(identity, original, 'scan.pdf')
        meta = jobs.getfile(identity)
        self.assertEqual(meta['state'], 'ready')
        self.assertEqual(meta['pages'], 2)
        self.assertEqual(meta['characters'], 0)
        self.assertFalse(meta['translation_available'])
        self.assertTrue(any('OCR' in w for w in meta['warnings']))
        self.assertTrue(library.get_book(identity)['id'] == identity)
        self.assertEqual(self.sha(original), before)
        doc = jobs.document(identity)
        self.assertTrue(doc['scan'])
        with fitz.open(doc['path']) as pdf:
            self.assertEqual(len(pdf), 2)

    def test_text_pdf_analysis(self):
        doc_pdf = fitz.open()
        try:
            page = doc_pdf.new_page()
            page.insert_text((72, 72), 'A plain paragraph of readable English text.')
            data = doc_pdf.tobytes()
        finally:
            doc_pdf.close()
        identity, original = self.add_file(data, 'text.pdf')
        jobs.analyse(identity, original, 'text.pdf')
        meta = jobs.getfile(identity)
        self.assertEqual(meta['state'], 'ready')
        self.assertGreater(meta['characters'], 0)
        self.assertTrue(meta['translation_available'])
        self.assertFalse(any('OCR' in w for w in meta['warnings']))

    def test_legacy_getfile_defaults_translation_available(self):
        identity = uuid.uuid4().hex
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True)
        (directory / 'meta.json').write_text('{"state":"ready","characters":42}', encoding='utf-8')
        meta = jobs.getfile(identity)
        self.assertTrue(meta['translation_available'])

    def test_create_scan_rejected_without_translation(self):
        identity, _ = self.analyse_scan(1)
        for mode in ('full', 'bilingual'):
            with self.subTest(mode=mode):
                with patch.object(providers, 'ready') as ready:
                    with self.assertRaises(ValueError) as exc:
                        jobs.create(identity, {'mode': mode, 'format': 'pdf'})
                ready.assert_not_called()
                self.assertIn('OCR', str(exc.exception))
        with jobs.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 0)
        self.assertTrue(not (self.root / 'jobs').exists() or not any((self.root / 'jobs').iterdir()))

    def test_convert_run_done(self):
        identity, original = self.analyse_scan()
        before = self.sha(original)
        with patch.object(jobs, 'start', lambda i: None), \
                patch.object(providers, 'translate') as translate:
            translate.side_effect = AssertionError('translate must never run')
            job = jobs.create(identity, {'mode': 'convert', 'format': 'pdf'})
            jobs.run(job['id'], threading.Event())
        value = jobs.getjob(job['id'])
        self.assertEqual(value['state'], 'done', value.get('error'))
        outfile = jobs.job_dir(job['id']) / value['output']
        self.assertTrue(outfile.exists())
        self.assertEqual(outfile.suffix, '.pdf')
        with fitz.open(outfile) as pdf:
            self.assertEqual(len(pdf), 2)
        self.assertEqual(self.sha(original), before)

    def test_legacy_queued_scan_run_errors(self):
        identity, _ = self.analyse_scan(1)
        with patch.object(jobs, 'start', lambda i: None):
            job = jobs.create(identity, {'mode': 'convert', 'format': 'pdf'})
        jobs.update(job['id'], mode='full', source='en', target='ru')
        jobs.run(job['id'], threading.Event())
        value = jobs.getjob(job['id'])
        self.assertEqual(value['state'], 'error')
        self.assertIn('OCR', value['error'])


if __name__ == '__main__':
    unittest.main()
