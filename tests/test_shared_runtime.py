import copy
import hashlib
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from bookbridge import library, model_manager, providers, reader_books, settings


class SharedRuntimeTests(unittest.TestCase):
    def test_hashes_empty_and_multibuffer_original_without_changes(self):
        self.assertIs(library._stream_sha256, settings.file_sha256)
        self.assertIs(reader_books._sha256, settings.file_sha256)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'original.bin'
            for data in (b'', bytes(range(256)) * 50000):
                path.write_bytes(data)
                self.assertEqual(settings.file_sha256(path), hashlib.sha256(data).hexdigest())
                self.assertEqual(path.read_bytes(), data)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                settings.file_sha256(path)

    def test_model_magic_hash_and_marker_use_same_original(self):
        data = b'GGUF' + bytes(range(256)) * 5000
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'model.gguf'
            path.write_bytes(data)
            with patch.object(model_manager, 'model_path', return_value=path), patch.object(model_manager, 'entry', return_value={'sha256': hashlib.sha256(data).hexdigest()}):
                model_manager.verify_file('test')
                self.assertEqual(path.read_bytes(), data)
                marker = path.with_suffix('.verified.json')
                self.assertTrue(marker.exists())
                path.write_bytes(data + b'corrupt')
                with self.assertRaisesRegex(ValueError, 'сумма'):
                    model_manager.verify_file('test')
                path.write_bytes(b'WRONG')
                with self.assertRaisesRegex(ValueError, 'GGUF'):
                    model_manager.verify_file('test')

    def test_overlapping_inference_counts_and_failure_release(self):
        p = {'id': 'test-runtime', 'model': 'test', 'base_url': 'http://invalid'}
        key = settings.digest([p['id'], p['model'], p['base_url']])
        entered = threading.Barrier(3)
        release = threading.Event()
        def call(*args):
            entered.wait(timeout=5)
            if not release.wait(timeout=5):
                raise TimeoutError('test gate')
            return 'Translated text'
        with patch.dict(providers.INFER_STATE, {}, clear=True), patch.object(providers, '_infer', side_effect=call), ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(providers.infer, p, 'private text', 1) for _ in range(2)]
            try:
                entered.wait(timeout=5)
                with providers.INFER_LOCK:
                    self.assertEqual(providers.INFER_STATE[key]['in_flight'], 2)
            finally:
                release.set()
            self.assertEqual([r.result(timeout=5) for r in requests], ['Translated text'] * 2)
            self.assertEqual(providers.INFER_STATE[key]['in_flight'], 0)
            self.assertEqual(providers.INFER_STATE[key]['last_status'], 'ok')
        with patch.dict(providers.INFER_STATE, {}, clear=True), patch.object(providers, '_infer', return_value=' '), self.assertLogs(level='WARNING') as logs:
            with self.assertRaises(ValueError):
                providers.infer(p, 'secret prompt', 1)
            self.assertEqual(providers.INFER_STATE[key]['in_flight'], 0)
            self.assertEqual(providers.INFER_STATE[key]['last_status'], 'error')
            self.assertNotIn('secret prompt', str(logs.output))

    def test_offline_activity_retains_pair_and_rejects_partial_answer(self):
        c = copy.deepcopy(settings.config())
        c['translation'].update(provider='test-offline', source='en', target='ru')
        p = {'id': 'test-offline', 'type': 'argos'}
        key = settings.digest([p['id'], None, None, 'en', 'ru'])
        with patch.dict(providers.INFER_STATE, {}, clear=True), patch.object(providers, 'provider', return_value=p), patch.object(providers, 'offline_translate', return_value=['Перевод']):
            self.assertEqual(providers.translate(['Original'], c), ['Перевод'])
            self.assertEqual(providers.INFER_STATE[key]['last_status'], 'ok')
            with self.assertLogs(level='WARNING'), self.assertRaises(ValueError):
                providers.translate(['One', 'Two'], c)
            self.assertEqual(providers.INFER_STATE[key]['in_flight'], 0)
            self.assertEqual(providers.INFER_STATE[key]['last_status'], 'error')
