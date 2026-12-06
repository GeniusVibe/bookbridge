import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from lxml import html
from bookbridge import settings,extensions,ui,plugins
from bookbridge.core_contract import FILES


class SSOTTests(unittest.TestCase):
    def setUp(self):self.c=settings.config()

    def test_complete_source_ownership(self):
        root=settings.ROOT;core=set(FILES);owners={}
        for row in self.c['plugins']['builtins']+self.c['plugins']['catalog']:
            for file in row.get('files',[]):
                if Path(file).suffix not in ('.py','.js','.mjs','.css','.html'):continue
                self.assertNotIn(file,owners,file);self.assertNotIn(file,core,file);owners[file]=row['id']
        own=set()
        for folder in ['bookbridge','static','extensions/text-tools']:
            for file in (root/folder).rglob('*'):
                relative=file.relative_to(root).as_posix()
                if any('/'+vendor+'/' in relative for vendor in ['pdfjs','epubjs','jszip','build']):continue
                if file.suffix in ('.py','.js','.mjs','.css','.html'):own.add(relative)
        self.assertEqual(own,core|set(owners))

    def test_manifest_cannot_claim_kernel_or_load_kernel_as_plugin(self):
        for bad in ['bookbridge/server.py','./bookbridge/server.py','../bookbridge/server.py','bookbridge/../bookbridge/server.py']:
            c=copy.deepcopy(self.c);c['plugins']['builtins'][0]['files']=[bad]
            with self.assertRaises(ValueError):extensions.validate(c)
        c=copy.deepcopy(self.c);c['plugins']['builtins'][0]['module']='settings'
        with self.assertRaises(ValueError):extensions.validate(c)
        c=copy.deepcopy(self.c);c['plugins']['builtins'][0]['frontend']='components.css'
        with self.assertRaises(ValueError):extensions.validate(c)
        c=copy.deepcopy(self.c);c['plugins']['builtins'][0]['module']='jobs'
        with self.assertRaises(ValueError):extensions.validate(c)

    def test_copy_and_field_contract_reject_missing_sources(self):
        for key in ['action_continue_chatgpt','status_queued','error_config_changed']:
            c=copy.deepcopy(self.c);del c['ui']['copy'][key]
            with self.assertRaises(ValueError):ui.validate(c)
        c=copy.deepcopy(self.c);del c['ui']['fields']['workers']
        with self.assertRaises(ValueError):ui.validate(c)

    def test_copy_is_escaped_and_bootstrap_contains_no_secrets(self):
        c=copy.deepcopy(self.c);c['ui']['copy']['action_continue_chatgpt']='</script><img src=x onerror=alert(1)>'
        template=(settings.ASSETS/c['plugins']['builtins'][0]['template']).read_text(encoding='utf-8')
        rendered=ui.render(template,c);doc=html.fromstring(rendered)
        self.assertEqual(doc.get_element_by_id('signIn').text,c['ui']['copy']['action_continue_chatgpt'])
        self.assertFalse(doc.xpath('//*[@onerror]'))
        c['secret_marker']='NEVER_EXPORT_THIS';script=ui.data_script(c)
        self.assertNotIn('</script>',script);self.assertNotIn('NEVER_EXPORT_THIS',script)

    def test_library_title_uses_shared_copy_catalog(self):
        c=copy.deepcopy(self.c);c['ui']['copy']['html_librarytitle_text']='Моя полка'
        template=(settings.ASSETS/c['plugins']['builtins'][0]['template']).read_text(encoding='utf-8')
        self.assertEqual(html.fromstring(ui.render(template,c)).get_element_by_id('libraryTitle').text,'Моя полка')
        self.assertNotIn('labels',c['ui']['library'])

    def test_brand_accessible_name_follows_configured_name(self):
        c=copy.deepcopy(self.c);c['app']['name']='Моя читалка'
        template=(settings.ASSETS/c['plugins']['builtins'][0]['template']).read_text(encoding='utf-8')
        brand=html.fromstring(ui.render(template,c)).xpath('//a[@class="brand"]')[0]
        self.assertIsNone(brand.get('aria-label'));self.assertIn(c['app']['name'],brand.text_content())

    def test_one_gesture_and_breakpoint_source(self):
        c=copy.deepcopy(self.c);c['ui']['breakpoints']['compact']=51.25
        self.assertEqual(ui.sheet_config(c)['breakpoint_rem'],51.25)
        self.assertIn('max-width: 51.25rem',ui.stylesheet('@media (--compact){}',c))
        self.assertIn('min-width: 51.251rem',ui.stylesheet('@media (--regular){}',c))
        self.assertNotIn('options',next(a for a in c['ui']['reader']['addons'] if a['id']=='navigation'))

    def test_field_limits_drive_server_and_form_metadata(self):
        c=copy.deepcopy(self.c);c['ui']['fields']['workers']['maximum']=3;c['translation']['workers']=4
        self.assertEqual(settings.field_rules(c)['workers']['maximum'],3)
        with self.assertRaises(ValueError):settings.validate_fields(c)
        c['translation']['workers']=3;settings.validate_fields(c)
        c['layout']['translation_size']=100
        with self.assertRaises(ValueError):settings.validate_fields(c)
        c['layout']['translation_size']=10;c['layout']['min_font_size']=30
        with self.assertRaises(ValueError):settings.validate_fields(c)

    def test_library_metadata_limit_rejected_before_save(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(settings,'ROOT',Path(tmp)):
            settings.atomic_json(settings.ROOT/'config.json',self.c)
            for value in (None, 0, 10001, True, '200'):
                c=copy.deepcopy(self.c);c['ui']['library']['metadata_max_chars']=value
                with self.assertRaises(ValueError):settings.save_config(c)
                self.assertEqual(settings.config()['ui']['library']['metadata_max_chars'],self.c['ui']['library']['metadata_max_chars'])
    def test_atomic_toggle_preserves_other_settings_and_required_modules(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(settings,'ROOT',Path(tmp)):
            settings.atomic_json(settings.ROOT/'config.json',self.c)
            before=settings.config();before['translation']['workers']=7;settings.save_config(before)
            extensions.toggle({'kind':'addon','id':'navigation','enabled':False})
            after=settings.config();self.assertEqual(after['translation']['workers'],7)
            with self.assertRaises(ValueError):extensions.toggle({'kind':'builtin','id':'workspace','enabled':False})
            with self.assertRaises(ValueError):extensions.toggle({'kind':'__proto__','id':'navigation','enabled':True})

    def test_disabled_service_is_not_called_through_old_import(self):
        c=copy.deepcopy(self.c);row=next(r for r in c['plugins']['builtins'] if r['id']=='jobs');row.update(required=False,enabled=False)
        with patch.object(extensions,'config',return_value=c):
            with self.assertRaises(ValueError):extensions.Context(SimpleNamespace(jobs=object())).jobs

    def test_context_validates_once_and_next_request_reloads_registry(self):
        c=copy.deepcopy(self.c);extensions._passed=''
        with patch.object(extensions,'config',side_effect=lambda:copy.deepcopy(c)) as read,patch.object(extensions,'validate',wraps=extensions.validate) as validate:
            context=extensions.Context(SimpleNamespace(marker='kernel'))
            self.assertIs(context.jobs,context.jobs)
            self.assertIsNotNone(context.providers);self.assertIsNotNone(context.workspace)
            self.assertEqual(context.marker,'kernel');self.assertEqual(read.call_count,1);self.assertEqual(validate.call_count,1)
            c['plugins']['builtins'][0]['files'].append('../outside.py')
            with self.assertRaises(ValueError):extensions.Context(SimpleNamespace())
            self.assertEqual(validate.call_count,2)

    def test_native_missing_trust_is_blocked(self):
        with patch.object(plugins,'catalog',return_value=[{'id':self.c['plugins']['catalog'][0]['id'],'label':'Test','enabled':False}]):
            row=next(r for r in extensions.catalog(self.c)['extensions'] if r['kind']=='native')
            self.assertFalse(row['installed']);self.assertTrue(row['blocked'])

    def test_plugin_dependency_and_asset_section_boundaries(self):
        c=copy.deepcopy(self.c);row=next(r for r in c['plugins']['builtins'] if r['id']=='jobs');row.update(required=False,enabled=False)
        with self.assertRaises(ValueError):extensions.validate(c)
        with self.assertRaises(ValueError):extensions.asset('settings.py','../bookbridge')

    def test_stale_config_write_is_rejected_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(settings,'ROOT',Path(tmp)):
            settings.atomic_json(settings.ROOT/'config.json',self.c);revision=settings.config_revision(self.c)
            fresh=copy.deepcopy(self.c);fresh['translation']['workers']=8;settings.save_config(fresh)
            with self.assertRaises(settings.ConfigConflict):settings.save_versioned(self.c,revision)
            self.assertEqual(settings.config()['translation']['workers'],8)
            current=settings.config();self.assertTrue(settings.save_versioned(current,settings.config_revision(current))['ok'])

    def test_archive_limits_use_one_guard_in_all_entry_points(self):
        from bookbridge import archives,reader_books,reader_settings
        valid=self.c['ui']['reader']['archive']
        invalid=[{},dict(valid,max_entries=True),dict(valid,max_entries=archives.MAX_LIMITS['max_entries']+1),dict(valid,max_member_bytes=valid['max_total_bytes']+1)]
        for bad in invalid:
            with self.subTest(bad=bad):
                c=copy.deepcopy(self.c);c['ui']['reader']['archive']=bad
                with self.assertRaises(ValueError):archives.validate_limits(bad)
                with patch.object(reader_books,'config',return_value=c):
                    with self.assertRaises(ValueError):reader_books.limits()
                with self.assertRaises(ValueError):reader_settings.validate_reader(c['ui']['reader'])
        result=archives.validate_limits(valid);result['max_entries']=1
        self.assertEqual(self.c['ui']['reader']['archive'],valid)

    def test_help_notes_render_from_the_copy_catalog_and_escape_markup(self):
        self.assertNotIn('help',self.c['ui'])
        c=copy.deepcopy(self.c);c['ui']['copy']['help_quality_check']='<img src=x onerror=alert(1)>'
        template=(settings.ASSETS/c['plugins']['builtins'][0]['template']).read_text(encoding='utf-8');doc=html.fromstring(ui.render(template,c))
        note=doc.xpath('//*[@data-copy="help_quality_check"]')[0]
        self.assertEqual(note.text_content(),c['ui']['copy']['help_quality_check']);self.assertFalse(doc.xpath('//*[@onerror]'))
        del c['ui']['copy']['help_quality_check']
        with self.assertRaises(ValueError):ui.validate(c)

    def test_font_registry_and_configured_names_cannot_diverge(self):
        from bookbridge import design
        c=copy.deepcopy(self.c);design.validate_theme(c['ui']['theme'])
        self.assertEqual(set(c['ui']['theme']['font_labels']),set(design.FONTS))
        del c['ui']['theme']['font_labels']['serif']
        with self.assertRaises(ValueError):design.validate_theme(c['ui']['theme'])
