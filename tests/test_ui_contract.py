import copy
import json
import collections
import tempfile
import re
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from lxml import html
from bookbridge import auth
import bookbridge.settings as settings
from bookbridge.settings import ROOT, config


class UIContracts(unittest.TestCase):
    def test_no_missing_or_duplicate_dom_controls_after_form_consolidation(self):
        doc = html.fromstring((ROOT / 'static' / config()['plugins']['builtins'][0]['template']).read_text(encoding='utf-8'))
        ids = doc.xpath('//@id')
        references = set(re.findall(r"\$\('([^']+)'\)", (ROOT / 'static' / config()['plugins']['builtins'][0]['frontend']).read_text(encoding='utf-8')))
        self.assertEqual(references - set(ids), set())
        self.assertEqual([key for key, count in collections.Counter(ids).items() if count > 1], [])

    def test_settings_catalog_matches_real_panels(self):
        c = config()
        doc = html.fromstring((ROOT / 'static' / config()['plugins']['builtins'][0]['template']).read_text(encoding='utf-8'))
        panels = [p for s in c['ui']['settings_sections'] for p in s.get('panels', [s])]
        ids = [p['id'] for p in panels]
        self.assertEqual(set(ids), set(doc.xpath('//*[@data-panel]/@data-panel')))
        self.assertEqual(len(ids), len(set(ids)))
        self.assertFalse(doc.xpath('//*[@data-help]'));self.assertNotIn('help', c['ui'])

    def test_user_cabinet_rows_point_to_existing_sections(self):
        c = config()
        cabinet = c['ui']['cabinet']
        sections = c['ui']['settings_sections']
        self.assertEqual(sections[0]['id'], 'cabinet')
        targets = {g['id'] for g in sections} | {p['id'] for g in sections for p in g.get('panels', [g])}
        ids = [row['id'] for row in cabinet['rows']]
        self.assertTrue(ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids[0], 'bookbridge')
        self.assertTrue(cabinet['auth_url'].startswith('https://'))
        self.assertTrue(cabinet['auth_url'].endswith('/cabinet'))
        for row in cabinet['rows']:
            if row['id'] == 'bookbridge':
                self.assertNotIn('section', row)
            else:
                self.assertIn(row['section'], targets)
            self.assertTrue(row['label'].strip())

    def test_returning_chatgpt_login_reuses_exact_account_registration(self):
        c = config()
        saved = {'host_id': 'test-host', 'chatgpt_accounts': {'account': {'client_id': 'registered-client', 'id_token': 'fake-id-token', 'email': 'user@example.invalid'}}}
        with patch.object(auth, 'config', return_value=c), patch.object(auth, 'secrets', return_value=saved):
            params = parse_qs(urlsplit(auth.begin(19876, 'account')).query)
        self.assertEqual(params['client_id'], ['registered-client'])
        self.assertEqual(params['id_token_hint'], ['fake-id-token'])
        self.assertEqual(params['redirect_uri'], ['http://127.0.0.1:19876/auth/callback'])
        self.assertEqual(params['code_challenge_method'], ['S256'])
        self.assertIn(c['oauth']['required_scope'], params['scope'][0])

    def test_unknown_account_cannot_silently_start_different_registration(self):
        with patch.object(auth, 'secrets', return_value={'host_id': 'test-host'}):
            with self.assertRaises(ValueError):
                auth.begin(19876, 'missing')

    def test_invalid_group_catalogs_raise_and_leave_saved_config_unchanged(self):
        base = config()
        groups = copy.deepcopy(base['ui']['settings_sections'])
        def mutate(fn):
            c = copy.deepcopy(base)
            fn(c['ui']['settings_sections'])
            return c
        cases = [
            lambda s: s.clear(),
            lambda s: s[1]['panels'].append(copy.deepcopy(s[0]['panels'][0])),
            lambda s: s[0]['panels'].pop(),
            lambda s: s[0]['panels'][0].__setitem__('collapsed', 'yes'),
            lambda s: s[0].__setitem__('id', ''),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = settings.Path(tmp)
            (root / 'config.json').write_text(json.dumps(base, ensure_ascii=False), encoding='utf-8')
            for case in cases:
                with self.subTest():
                    before = (root / 'config.json').read_bytes()
                    with patch.object(settings, 'ROOT', root), self.assertRaises(ValueError):
                        settings.save_config(mutate(case))
                    self.assertEqual((root / 'config.json').read_bytes(), before)

    def test_legacy_flat_catalog_saves_and_preserves_providers_and_model(self):
        base = config()
        flat = copy.deepcopy(base)
        flat['ui']['settings_sections'] = [
            {'id': p['id'], 'label': p.get('label', g['label'])}
            for g in base['ui']['settings_sections'] for p in g.get('panels', [g])]
        with tempfile.TemporaryDirectory() as tmp:
            root = settings.Path(tmp)
            (root / 'config.json').write_text(json.dumps(base, ensure_ascii=False), encoding='utf-8')
            with patch.object(settings, 'ROOT', root):
                settings.save_config(flat)
                settings.save_config(copy.deepcopy(base))
            saved = json.loads((root / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['providers'], base['providers'])
        self.assertEqual(saved['translation']['provider'], base['translation']['provider'])


if __name__ == '__main__':
    unittest.main()
