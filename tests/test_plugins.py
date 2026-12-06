import copy
import contextlib
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from bookbridge import plugins
from bookbridge.settings import config


@contextlib.contextmanager
def _worker(source):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / 'bookbridge'
        p.mkdir()
        (p / 'plugin_worker.py').write_text(source, encoding='utf-8')
        yield Path(d)


_OK = "import json,sys;print(json.dumps({'ok':True}))"
_INF = "import sys\nwhile True:sys.stdout.write('x'*4096)"
_FLOOD = "import sys,json;sys.stderr.write('E'*99999);print(json.dumps({'ok':True}))"
_BADJSON = "import sys;sys.stdout.write('{bad_marker_xyz')"
_BADUTF8 = "import sys;sys.stdout.buffer.write(b'\\xff_marker_abc');sys.stdout.flush()"
_EMPTY = "import json;print(json.dumps({}))"
_EXIT1 = "import sys;sys.exit(1)"
_ENVCHK = "import json,sys,os;p=json.loads(sys.stdin.read());print(json.dumps({'k':'OPENAI_API_KEY' in os.environ,'s':'sk-fake-sentinel-xyz' in json.dumps(p)}))"


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.c = config()

    def test_real_language_plugin_via_installed_entry_point(self):
        r = plugins.run('language', 'Каждая книга открывает дверь в другой мир. Поезд отправляется вечером.', 'en')
        self.assertEqual(r['result']['language'], 'ru')

    def test_real_hyphenation_plugin(self):
        r = plugins.run('hyphenation', 'переводчик библиотека синхронизация', 'ru')
        words = r['result']['words']
        self.assertTrue(any('-' in word['hyphenated'] for word in words))
        self.assertTrue(all(word['original'] == word['hyphenated'].replace('-', '') for word in words))

    def test_disabled_plugin_is_never_loaded_or_executed(self):
        self.c['plugins']['catalog'][0]['enabled'] = False
        with patch.object(plugins, 'config', return_value=self.c), patch.object(plugins, 'entry') as ep:
            with self.assertRaises(ValueError):
                plugins.run('language', 'Long enough source text for a plugin.', 'en')
            ep.assert_not_called()

    def test_untrusted_native_plugin_cannot_be_enabled(self):
        self.c['plugins']['catalog'][0]['trusted_native'] = False
        with self.assertRaises(ValueError):
            plugins.validate(self.c)

    def test_version_mismatch_is_rejected(self):
        row = copy.deepcopy(self.c['plugins']['catalog'][0])
        row['version'] = '999.0'
        with self.assertRaises(ValueError):
            plugins.entry(row)

    def test_duplicate_entry_points_are_not_loaded(self):
        row = self.c['plugins']['catalog'][0]
        fake = SimpleNamespace(name=row['entry_point'])
        with patch.object(plugins.metadata, 'entry_points', return_value=[fake, fake]):
            with self.assertRaises(ValueError):
                plugins.entry(row)

    def _cfg(self):
        c = copy.deepcopy(self.c)
        c['plugins']['catalog'] = [copy.deepcopy(c['plugins']['catalog'][0])]
        r = c['plugins']['catalog'][0]
        r.update(id='test', enabled=True, trusted_native=True, options={})
        return c, r

    def _run(self, src, text='hello world', lang='en', timeout=None):
        c, r = self._cfg()
        if timeout is not None:
            c['plugins']['timeout'] = timeout
        with _worker(src) as root, \
             patch.object(plugins, 'ROOT', root), \
             patch.object(plugins, 'config', return_value=c), \
             patch.object(plugins, 'entry'):
            return plugins.run('test', text, lang)

    def test_valid_json(self):
        self.assertTrue(self._run(_OK)['result']['ok'])

    def test_exact_65536_bytes_accepted(self):
        body = b'{"d":"' + b'a' * 65527 + b'"}\n'
        self.assertEqual(len(body), 65536)
        src = f"import sys;sys.stdout.buffer.write({body!r})"
        self.assertIn('d', self._run(src)['result'])

    def test_over_65536_bytes_rejected(self):
        body = b'{"d":"' + b'a' * 65530 + b'"}\n'
        self.assertGreater(len(body), 65536)
        src = f"import sys;sys.stdout.buffer.write({body!r})"
        with self.assertRaises(ValueError):
            self._run(src)

    def test_utf8_multibyte_overflow_rejected(self):
        body = b'{"d":"' + '\u00e9'.encode() * 32768 + b'"}\n'
        self.assertGreater(len(body), 65536)
        src = f"import sys;sys.stdout.buffer.write({body!r})"
        with self.assertRaises(ValueError):
            self._run(src)

    def test_infinite_output_bounded_promptly(self):
        t0 = time.monotonic()
        with self.assertRaises(ValueError) as cx:
            self._run(_INF, timeout=1)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertIn('\u0441\u043b\u0438\u0448\u043a\u043e\u043c \u0431\u043e\u043b\u044c\u0448\u043e\u0439', str(cx.exception))

    def test_stderr_flooding_no_deadlock(self):
        self.assertTrue(self._run(_FLOOD)['result']['ok'])

    def test_malformed_json_safe_error(self):
        with self.assertLogs() as logs, self.assertRaises(ValueError) as cx:
            self._run(_BADJSON)
        self.assertNotIn('bad_marker_xyz', str(cx.exception))
        self.assertNotIn('bad_marker_xyz', '\n'.join(logs.output))

    def test_invalid_utf8_safe_error(self):
        with self.assertLogs() as logs, self.assertRaises(ValueError) as cx:
            self._run(_BADUTF8)
        self.assertNotIn('_marker_abc', str(cx.exception))
        self.assertNotIn('codec', str(cx.exception))
        self.assertNotIn('_marker_abc', '\n'.join(logs.output))

    def test_empty_dict_rejected(self):
        with self.assertRaises(ValueError):
            self._run(_EMPTY)

    def test_nonzero_exit_rejected(self):
        with self.assertRaises(ValueError):
            self._run(_EXIT1)

    def test_timeout_kills_descendant_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as td:
            ready = os.path.join(td, 'r')
            marker = os.path.join(td, 'm')
            child = (
                f"import time,os\n"
                f"open({ready!r},'w').close()\n"
                f"time.sleep(1.5)\n"
                f"open({marker!r},'w').close()\n"
            )
            src = (
                "import subprocess,sys,time\n"
                f"subprocess.Popen([sys.executable,'-c',{child!r}])\n"
                "time.sleep(5)\n"
            )
            with self.assertRaises(ValueError) as cx:
                self._run(src, timeout=1)
            self.assertTrue(os.path.exists(ready))
            self.assertIn('\u0418\u0441\u0442\u0435\u043a\u043b\u043e', str(cx.exception))
            time.sleep(2)
            self.assertFalse(os.path.exists(marker))
            self.assertFalse(plugins.RUN_LOCK.locked())
            self.assertTrue(self._run(_OK)['result']['ok'])

    def test_devnull_descendant_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            ready = os.path.join(td, 'r')
            marker = os.path.join(td, 'm')
            child = (
                f"import time,os\n"
                f"open({ready!r},'w').close()\n"
                f"time.sleep(1.5)\n"
                f"open({marker!r},'w').close()\n"
            )
            src = (
                "import subprocess,sys,json,os,time\n"
                f"subprocess.Popen([sys.executable,'-c',{child!r}],"
                "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
                "for _ in range(40):\n"
                f"    if os.path.exists({ready!r}):break\n"
                "    time.sleep(0.05)\n"
                "print(json.dumps({'ok':True}))\n"
            )
            self.assertTrue(self._run(src)['result']['ok'])
            self.assertTrue(os.path.exists(ready))
            time.sleep(1.8)
            self.assertFalse(os.path.exists(marker))

    def test_env_and_input_no_leak(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-fake-sentinel-xyz'}):
            r = self._run(_ENVCHK, text='probe')
        self.assertFalse(r['result']['k'])
        self.assertFalse(r['result']['s'])


if __name__ == '__main__':
    unittest.main()
