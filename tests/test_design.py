import copy
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bookbridge import design, settings


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.c = settings.config()

    def test_one_primary_color_drives_controls_states_and_icon(self):
        before = design.tokens(self.c)
        self.c['ui']['theme']['colors']['primary'] = '#087463'
        after = design.tokens(self.c)
        for key in ('color-primary', 'color-primary-hover', 'color-primary-soft', 'color-workspace'):
            self.assertNotEqual(before[key], after[key], key)
        self.assertIn('#087463', design.icon(self.c))
        self.assertIn('--color-primary: #087463;', design.stylesheet(self.c))

    def test_light_primary_uses_dark_foreground(self):
        self.c['ui']['theme']['colors']['primary'] = '#ffffcc'
        tokens = design.tokens(self.c)
        self.assertEqual(tokens['color-on-primary'], self.c['ui']['theme']['colors']['ink'])
        self.assertGreater(design.contrast(tokens['color-primary'], tokens['color-on-primary']), 4.5)

    def test_configured_primary_remains_readable_on_buttons_and_surfaces(self):
        for primary in ('#ff2600', '#087463', '#ffffcc', '#666666'):
            with self.subTest(primary=primary):
                self.c['ui']['theme']['colors']['primary'] = primary
                colors = design.tokens(self.c)
                for fg, bg in (('color-on-primary', 'color-primary'),
                               ('color-on-primary-hover', 'color-primary-hover'),
                               ('color-primary-text', 'color-surface'),
                               ('color-primary-text', 'color-primary-soft'),
                               ('color-primary-text', 'color-surface-subtle'),
                               ('color-primary-text', 'color-background')):
                    self.assertGreaterEqual(design.contrast(colors[fg], colors[bg]), 4.5, (fg, bg))

    def test_invalid_theme_is_rejected_before_saving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = copy.deepcopy(self.c)
            settings.atomic_json(root / 'config.json', original)
            with patch.object(settings, 'ROOT', root):
                for value in ('red; } body { display:none', [], None):
                    bad = copy.deepcopy(original)
                    bad['ui']['theme']['colors'] = value if not isinstance(value, str) else {**original['ui']['theme']['colors'], 'primary': value}
                    with self.assertRaises(ValueError):
                        settings.save_config(bad)
                    self.assertEqual(settings.config(), original)

    def test_appearance_save_preserves_models_and_other_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings.atomic_json(root / 'config.json', self.c)
            providers = copy.deepcopy(self.c['providers'])
            self.c['ui']['theme']['radius'] = 16
            with patch.object(settings, 'ROOT', root):
                settings.save_config(self.c)
                self.assertEqual(settings.config()['providers'], providers)
                self.assertEqual(settings.config()['ui']['theme']['radius'], 16)

    def test_controls_and_both_screens_share_theme_without_fixed_colors(self):
        root = settings.ROOT / 'static'
        for name in ('components.css', 'style.css', 'reader/reader.css'):
            self.assertIsNone(re.search(r'#[0-9a-fA-F]{3,8}\b', (root / name).read_text(encoding='utf-8')), name)
        for name in (self.c['plugins']['builtins'][0]['template'], 'reader/index.html'):
            text = (root / name).read_text(encoding='utf-8')
            self.assertIn('href="/theme.css"', text)
            self.assertIn('href="/components.css"', text)
        css = (root / 'components.css').read_text(encoding='utf-8')
        self.assertIn('min-height: var(--control-height)', css)
        self.assertGreaterEqual(self.c['ui']['theme']['control_height'], 44)

    def test_every_ui_variable_has_a_theme_or_runtime_source(self):
        from bookbridge.core_contract import FILES
        paths=set(FILES)
        for entry in self.c['plugins']['builtins']+self.c['plugins']['catalog']:
            paths.update(entry.get('files',[]))
        defined=set(design.tokens(self.c));referenced=set()
        for path in paths:
            if not path.endswith(('.css','.js','.mjs')):continue
            text=(settings.ROOT/path).read_text(encoding='utf-8')
            if path.endswith('.css'):
                referenced.update(re.findall(r'var\(--([a-z0-9-]+)',text))
                defined.update(re.findall(r'--([a-z0-9-]+)\s*:',text))
            else:defined.update(re.findall(r'''setProperty\(['"]--([a-z0-9-]+)''',text))
        self.assertEqual(referenced-defined,set())

    def test_reader_dialogs_and_initial_labels_use_shared_contract(self):
        from lxml import html
        from bookbridge import ui
        source=(settings.ROOT/'static/reader/index.html').read_text(encoding='utf-8')
        doc=html.fromstring(ui.render(source,self.c))
        for name in ('previous','next','smaller','larger'):
            self.assertEqual(doc.get_element_by_id(name).get('aria-label'),self.c['ui']['reader']['labels'][name])
        for name in ('readerOptions','tocPanel'):
            dialog=doc.get_element_by_id(name)
            self.assertEqual(len(dialog.xpath('./*[@class="dialog-head"]//*[@data-dialog-close]')),1)
            self.assertEqual(len(dialog.xpath('./*[@class="dialog-content"]')),1)
            self.assertIsNotNone(dialog.get('aria-labelledby'))

    def test_first_markup_selects_configured_screen_before_network_state(self):
        from lxml import html
        from bookbridge import ui
        source=(settings.ASSETS/self.c['plugins']['builtins'][0]['template']).read_text(encoding='utf-8')
        for view,mode in [('documents','document'),('translate','text')]:
            self.c['ui'].update(default_view=view,default_input=mode)
            doc=html.fromstring(ui.render(source,self.c));body=doc.xpath('//body')[0]
            self.assertEqual(body.get('data-view'),view);self.assertEqual(body.get('data-input'),mode)
            self.assertEqual(doc.get_element_by_id('sectionTitle').text,next(r['label'] for r in self.c['ui']['navigation'] if r['id']==view))
        self.c['ui']['default_view']='invalid'
        with self.assertRaises(ValueError):ui.validate(self.c)

    def test_old_snapshot_gains_new_fields_without_changing_saved_choices(self):
        old = {'translation': {'source': 'fr'}, 'quality': {'enabled': False}}
        merged = settings.fill_missing(old, self.c)
        self.assertEqual(merged['translation']['source'], 'fr')
        self.assertFalse(merged['quality']['enabled'])
        self.assertEqual(merged['quality']['rules'], self.c['quality']['rules'])
        self.assertNotIn('rules', old['quality'])


if __name__ == '__main__':
    unittest.main()
