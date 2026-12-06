import copy,hashlib,http.client,io,json,struct,tempfile,threading,unittest,uuid,zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from bookbridge import extensions,jobs,library,reader_anchors,reader_books,reader_fonts,reader_settings,reader_state,server,settings


def _outline(pen):
    pen.moveTo((0,0));pen.lineTo((500,0));pen.lineTo((500,700));pen.closePath()


def font_bytes(kind='ttf',fs_type=0,name='Тестовый Шрифт',drop=()):
    cff=kind=='otf';fb=FontBuilder(1000,isTTF=not cff);order=['.notdef','space','A'];fb.setupGlyphOrder(order);fb.setupCharacterMap({32:'space',65:'A'})
    if cff:
        charstrings={}
        for glyph in order:
            pen=T2CharStringPen(500,None);_outline(pen);charstrings[glyph]=pen.getCharString()
        fb.setupCFF('BookBridgeTest',{'FullName':'BookBridgeTest'},charstrings,{})
    else:
        pen=TTGlyphPen(None);_outline(pen);glyph=pen.glyph();fb.setupGlyf({g:glyph for g in order})
    fb.setupHorizontalMetrics({g:(500,0) for g in order});fb.setupHorizontalHeader(ascent=800,descent=-200)
    fb.setupNameTable({'familyName':name,'styleName':'Regular'});fb.setupOS2(fsType=fs_type);fb.setupPost()
    for tag in drop:del fb.font[tag]
    if kind=='woff2':fb.font.flavor='woff2'
    out=io.BytesIO();fb.font.save(out);return out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve();self.c=copy.deepcopy(settings.config());self.row=reader_fonts._row(self.c)
        for target,name,value in [(reader_fonts,'DATA',self.root),(reader_fonts,'config',lambda:self.c)]:
            item=patch.object(target,name,value);item.start();self.addCleanup(item.stop)
        self.addCleanup(self.temp.cleanup);self.L=self.row['labels']
    def rejects(self,data,label):
        with self.assertRaises(ValueError) as caught:reader_fonts.store(data)
        self.assertEqual(str(caught.exception),self.L[label])
        self.assertEqual([p for p in (self.root/'fonts').glob('*')] if (self.root/'fonts').exists() else [],[])


class ValidationTests(Base):
    def test_every_supported_format_is_parsed_and_named_from_the_font(self):
        for kind,mime,ext in [('ttf','font/ttf','.ttf'),('otf','font/otf','.otf'),('woff2','font/woff2','.woff2')]:
            with self.subTest(kind=kind):
                data=font_bytes(kind);saved=reader_fonts.store(data);identity=hashlib.sha256(data).hexdigest()
                self.assertFalse(saved['duplicate']);self.assertEqual(saved['font']['id'],identity);self.assertEqual(saved['font']['format'],kind);self.assertEqual(saved['font']['name'],'Тестовый Шрифт')
                self.assertTrue((self.root/'fonts'/(identity+ext)).is_file());self.assertEqual((self.root/'fonts'/(identity+ext)).read_bytes(),data)
                self.assertEqual(reader_fonts.content(identity),(data,mime))

    def test_signature_comes_before_any_parsing(self):
        for data in [b'',b'%PDF-1.7 not a font',b'PK\x03\x04zip',b'wOFFold format',b'ttcf collection',b'<svg></svg>']:
            with self.subTest(data=data[:6]):self.rejects(data,'bad_format')

    def test_valid_signature_with_garbage_or_truncation_is_a_broken_font(self):
        good=font_bytes('ttf')
        for data in [b'\x00\x01\x00\x00'+b'\xff'*200,b'OTTO'+b'\x00'*50,b'wOF2'+b'\x00'*60,good[:len(good)//2],good[:40]]:
            with self.subTest(size=len(data)),self.assertLogs(level='WARNING'):self.rejects(data,'broken')

    def test_required_tables_are_enforced(self):
        with self.assertLogs(level='WARNING'):self.rejects(font_bytes('ttf',drop=('cmap',)),'broken')

    def test_restricted_license_is_refused_with_a_clear_label(self):
        for bits in (0x0002,0x0202,0x0200):
            with self.subTest(bits=bits):self.rejects(font_bytes('ttf',fs_type=bits),'restricted')
        self.assertIn('Restricted License',self.L['restricted'])
        self.assertEqual(reader_fonts.store(font_bytes('ttf',fs_type=0x0004))['font']['format'],'ttf')
        self.assertEqual(reader_fonts.store(font_bytes('ttf',fs_type=0x0008))['duplicate'],False)

    def test_font_without_os2_cannot_prove_its_license(self):
        self.rejects(font_bytes('ttf',drop=('OS/2',)),'no_license')

    def test_restricted_woff2_is_checked_after_decoding(self):
        self.rejects(font_bytes('woff2',fs_type=2),'restricted')

    def test_woff2_cannot_inflate_past_the_limit(self):
        self.row['max_decoded_bytes']=1024
        with self.assertLogs(level='WARNING') as logs:self.rejects(font_bytes('woff2',name='x'*2000),'broken')
        self.assertIn('ValueError',''.join(logs.output))

    def test_inflation_stops_at_the_limit_instead_of_allocating_the_bomb(self):
        import brotli
        bomb=brotli.compress(b'\0'*20_000_000);self.assertLess(len(bomb),200);self.row['max_decoded_bytes']=65536
        with self.assertRaises(ValueError):reader_fonts._inflate(bomb)
        self.assertEqual(reader_fonts._inflate(brotli.compress(b'font')),b'font')
        with self.assertRaises(brotli.error):reader_fonts._inflate(b'not brotli at all')

    def test_control_characters_in_font_names_never_reach_the_list(self):
        saved=reader_fonts.store(font_bytes('ttf',name='Имя\x01\x7fшрифта'+'я'*200))['font']['name']
        self.assertEqual(saved,'Имяшрифта'+'я'*(self.row['name_max_chars']-9))

    def test_a_real_system_font_passes_without_being_touched(self):
        file=Path(r'C:\Windows\Fonts\arial.ttf')
        if not file.is_file():self.skipTest('Нет системного шрифта Arial')
        data=file.read_bytes();fs=TTFont(io.BytesIO(data),lazy=True)['OS/2'].fsType
        if fs&2:self.rejects(data,'restricted')
        else:self.assertEqual(reader_fonts.store(data)['font']['format'],'ttf')


class StoreTests(Base):
    def test_same_bytes_are_stored_once_and_listing_is_stable(self):
        data=font_bytes('ttf');first=reader_fonts.store(data);second=reader_fonts.store(data)
        self.assertTrue(second['duplicate']);self.assertEqual(first['font'],second['font']);self.assertEqual(len(reader_fonts.listing()),1)
        self.assertEqual(sorted(p.suffix for p in (self.root/'fonts').iterdir()),['.json','.ttf'])

    def test_limit_counts_fonts_and_a_duplicate_is_still_accepted(self):
        self.row['max_fonts']=1;data=font_bytes('ttf');reader_fonts.store(data);self.assertTrue(reader_fonts.store(data)['duplicate'])
        with self.assertRaises(ValueError) as caught:reader_fonts.store(font_bytes('ttf',name='Другой'))
        self.assertEqual(str(caught.exception),self.L['too_many'])

    def test_removal_deletes_both_files_and_only_valid_identities_resolve(self):
        data=font_bytes('otf');identity=reader_fonts.store(data)['font']['id'];self.assertEqual(reader_fonts.remove(identity)['fonts'],[]);self.assertEqual(list((self.root/'fonts').iterdir()),[])
        for bad in [identity,'../../config','..\\secrets','a'*63,'A'*64,None,1,['x'],'a'*64+'.ttf']:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):reader_fonts.remove(bad)
                with self.assertRaises(ValueError):reader_fonts.content(bad)

    def test_corrupt_sidecar_hides_the_font_instead_of_failing_the_list(self):
        data=font_bytes('ttf');identity=reader_fonts.store(data)['font']['id'];(self.root/'fonts'/(identity+'.json')).write_text('{broken',encoding='utf-8')
        with self.assertLogs(level='WARNING'):self.assertEqual(reader_fonts.listing(),[])

    def test_font_folder_replaced_by_a_file_is_refused(self):
        (self.root/'fonts').write_text('x',encoding='utf-8')
        with self.assertRaises(ValueError):reader_fonts.listing()


class ConfigTests(unittest.TestCase):
    def setUp(self):self.c=copy.deepcopy(settings.config())
    def fonts(self,change):
        c=copy.deepcopy(self.c);change(reader_fonts._row(c))
        with self.assertRaises(ValueError):reader_fonts.validate(c)
    def anchors(self,change):
        c=copy.deepcopy(self.c);change(next(a for a in c['ui']['reader']['addons'] if a['id']=='anchors'))
        with self.assertRaises(ValueError):reader_anchors.validate(c)

    def test_shipped_configuration_is_valid_and_owned_by_plugins(self):
        reader_fonts.validate(self.c);reader_anchors.validate(self.c);reader_settings.validate_reader(self.c['ui']['reader']);extensions.validate(self.c)
        files={f for r in self.c['plugins']['builtins'] for f in r.get('files',[])}
        self.assertLessEqual({'bookbridge/reader_fonts.py','bookbridge/reader_anchors.py','static/reader/reader-fonts.mjs','static/reader/anchor-letters.mjs'},files)

    def test_font_limits_formats_and_labels_are_validated(self):
        for key,value in [('max_bytes',1),('max_decoded_bytes',65536),('max_fonts',0),('name_max_chars','80'),('forbidden_embedding_bits',[]),('forbidden_embedding_bits',[16]),('forbidden_embedding_bits',[1,1]),('id_prefix','custom'),('family_prefix','1 x'),('fallback_stack','x;}body{color:red'),('formats',[]),('labels',{})]:
            with self.subTest(key=key,value=value):self.fonts(lambda a:a.update({key:value}))
        for key,value in [('mime','text/html'),('ext','ttf'),('signatures',['zz']),('css','a b')]:
            with self.subTest(key=key):self.fonts(lambda a:a['formats'][0].update({key:value}))
        self.fonts(lambda a:a['formats'][1].update(signatures=a['formats'][0]['signatures']))
        self.fonts(lambda a:a['labels'].pop('restricted'))
        c=copy.deepcopy(self.c);rows=c['ui']['reader']['addons'];rows.append(rows.pop(next(i for i,a in enumerate(rows) if a['id']=='fonts')))
        with self.assertRaises(ValueError):reader_fonts.validate(c)
        c=copy.deepcopy(self.c);c['ui']['reader']['addons']=[a for a in c['ui']['reader']['addons'] if a['id']!='fonts']
        with self.assertRaises(ValueError):reader_fonts.validate(c)

    def test_anchor_contract_is_validated_and_off_by_default(self):
        row=next(a for a in self.c['ui']['reader']['addons'] if a['id']=='anchors');self.assertIs(row['default_enabled'],False);self.assertEqual(row['engines'],['epub'])
        for key,value in [('engines',['epub','pdf']),('default_enabled','no'),('font_weight',100),('ratio',.9),('min_word_letters',0),('chunk_words',1),('class_name','a b'),('text_role','<x>'),('scripts',['Arabic']),('scripts',['Hebrew']),('scripts',[]),('word_joiners','x'),('word_joiners',['zz']),('skip_tags',['a,b']),('skip_tags',[]),('labels',{})]:
            with self.subTest(key=key,value=value):self.anchors(lambda a:a.update({key:value}))

    def test_labels_promise_nothing_and_use_no_trademark(self):
        text=json.dumps(next(a for a in self.c['ui']['reader']['addons'] if a['id']=='anchors'),ensure_ascii=False).lower()
        for word in ('bionic','бионич','быстр','скорост','ускор'):self.assertNotIn(word,text)

    def test_pinned_dependencies_are_declared(self):
        lines=(settings.ROOT/'requirements.txt').read_text(encoding='utf-8').split()
        self.assertTrue(any(l.startswith('fonttools==') for l in lines));self.assertTrue(any(l.startswith('brotli==') for l in lines))


class AppearanceTests(Base):
    def setUp(self):
        super().setUp()
        for target,name,value in [(jobs,'DATA',self.root),(jobs,'DB',self.root/'books.sqlite3'),(reader_state,'config',lambda:copy.deepcopy(self.c))]:
            item=patch.object(target,name,value);item.start();self.addCleanup(item.stop)
        jobs.init()

    def test_a_stored_font_is_a_valid_choice_until_it_is_removed(self):
        identity=reader_fonts.store(font_bytes('ttf'))['font']['id'];choice=self.row['id_prefix']+identity
        self.assertEqual(reader_state.save_appearance({'overrides':{'font':choice,'anchors':True}})['values']['font'],choice)
        self.assertTrue(reader_state.get_appearance()['values']['anchors'])
        reader_fonts.remove(identity);data=reader_state.get_appearance();appearance=next(a for a in self.c['ui']['reader']['addons'] if a['id']=='appearance')
        self.assertEqual(data['values']['font'],appearance['defaults']['font']);self.assertEqual(data['overrides'],{'anchors':True})

    def test_unknown_or_malformed_choices_are_refused(self):
        for body in [{'font':'custom:'+'a'*64},{'font':'custom:../../x'},{'font':'custom:'},{'anchors':'yes'},{'anchors':1}]:
            with self.subTest(body=body),self.assertRaises(ValueError):reader_state.save_appearance({'overrides':body})


class HttpTests(Base):
    def setUp(self):
        super().setUp()
        self.httpd=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);self.httpd.daemon_threads=True;self.port=self.httpd.server_port
        self.thread=threading.Thread(target=self.httpd.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
    def close(self):self.httpd.shutdown();self.httpd.server_close();self.thread.join(5)
    def call(self,method,path,body=None,headers=None,cookie=True):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=20);self.addCleanup(conn.close)
        conn.request(method,path,body,{'Host':f'127.0.0.1:{self.port}',**({'Cookie':f'bb_session={server.TOKEN}'} if cookie else {}),**(headers or {})})
        response=conn.getresponse();return response.status,response.read(),response.headers

    def test_upload_list_serve_remove_through_the_real_handler(self):
        data=font_bytes('woff2');status,body,_=self.call('POST','/api/reader_fonts/upload',data);saved=json.loads(body);self.assertEqual(status,200,body);identity=saved['font']['id']
        status,body,_=self.call('GET','/api/reader_fonts/list');self.assertEqual([f['id'] for f in json.loads(body)['fonts']],[identity])
        status,body,headers=self.call('GET','/api/reader_fonts/file?id='+identity)
        self.assertEqual((status,body,headers['Content-Type'],headers['X-Content-Type-Options']),(200,data,'font/woff2','nosniff'))
        status,_,_=self.call('POST','/api/reader_fonts/remove',json.dumps({'id':identity}),{'Content-Type':'application/json'});self.assertEqual(status,200)
        self.assertEqual(self.call('GET','/api/reader_fonts/file?id='+identity)[0],400)

    def test_request_file_name_is_never_a_path(self):
        data=font_bytes('ttf');hostile='..%2F..%2Fconfig.json'
        status,body,_=self.call('POST','/api/reader_fonts/upload?name=../../evil.ttf',data,{'X-Filename':hostile,'X-File-Name':hostile,'Content-Disposition':'attachment; filename="../../evil.ttf"'});self.assertEqual(status,200,body)
        self.assertEqual({p.name for p in (self.root/'fonts').iterdir()},{hashlib.sha256(data).hexdigest()+s for s in ('.ttf','.json')})
        self.assertEqual({p.name for p in self.root.iterdir()},{'fonts'})
        for bad in ['..%2F..%2Fconfig.json','..%5C..%5Cconfig.json','C:%5CWindows%5Cwin.ini','a'*64+'%2F..%2F..']:
            with self.subTest(bad=bad):self.assertEqual(self.call('GET','/api/reader_fonts/file?id='+bad)[0],400)

    def test_oversized_upload_is_refused_before_reading_and_the_message_is_from_config(self):
        self.row['max_bytes']=70000;data=b'\x00\x01\x00\x00'+b'x'*70000
        status,body,_=self.call('POST','/api/reader_fonts/upload',data);self.assertEqual(status,400)
        self.assertEqual(json.loads(body)['error'],self.L['too_large'].replace('{limit}','0'));self.assertFalse((self.root/'fonts').exists() and list((self.root/'fonts').iterdir()))

    def test_routes_need_a_session_and_same_origin(self):
        self.assertEqual(self.call('GET','/api/reader_fonts/list',cookie=False)[0],403)
        self.assertEqual(self.call('POST','/api/reader_fonts/upload',font_bytes('ttf'),cookie=False)[0],403)
        self.assertEqual(self.call('POST','/api/reader_fonts/upload',font_bytes('ttf'),{'Origin':'http://evil.example'})[0],403)
        self.assertEqual(self.call('GET','/api/reader_fonts/nothing')[0],404)

    def test_reader_page_allows_blob_fonts(self):
        csp=self.call('GET','/reader/index.html')[2]['Content-Security-Policy'];self.assertIn('blob:',csp.split('font-src',1)[1].split(';')[0])


class PrivacyTests(Base):
    def test_fonts_stay_out_of_secrets_configuration_and_the_library_archive(self):
        before_secrets=json.dumps(settings.secrets(),sort_keys=True);before_config=json.dumps(self.c,sort_keys=True,ensure_ascii=False)
        identity=reader_fonts.store(font_bytes('ttf'))['font']['id']
        self.assertEqual(json.dumps(settings.secrets(),sort_keys=True),before_secrets);self.assertEqual(json.dumps(self.c,sort_keys=True,ensure_ascii=False),before_config);self.assertNotIn(identity,before_secrets)
        source=(settings.ROOT/'bookbridge'/'library_archive.py').read_text(encoding='utf-8');self.assertNotIn('fonts',source)
        memory=(settings.ROOT/'bookbridge'/'jobs.py').read_text(encoding='utf-8');self.assertNotIn('fonts',memory.split('def export_memory',1)[1].split('\ndef ',1)[0])


class ChapterCspTests(unittest.TestCase):
    """Every converted format reaches the reader as EPUB chapters whose policy allows blob: fonts and no others."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve();(self.root/'files').mkdir();(self.root/'jobs').mkdir();self.c=copy.deepcopy(settings.config())
        for target,name,value in [(jobs,'DATA',self.root),(jobs,'DB',self.root/'library.sqlite3'),(library,'DATA',self.root),(library,'config',lambda:{'ui':{}}),(reader_books,'DATA',self.root),(reader_books,'config',lambda:self.c)]:
            item=patch.object(target,name,value);item.start();self.addCleanup(item.stop)
        self.addCleanup(self.temp.cleanup);jobs.init();library.init()

    def prepared(self,name,write):
        fid=uuid.uuid4().hex;directory=jobs.file_dir(fid);directory.mkdir(parents=True);file=directory/('original'+Path(name).suffix);write(file);jobs.analyse(fid,file,name);return reader_books.prepare(fid,'source')

    def test_policy_of_converted_chapters(self):
        from docx import Document
        def docx(file):
            d=Document();d.add_paragraph('Абзац документа.');d.save(file)
        cases={'book.txt':lambda f:f.write_text('Первый абзац.\n\nВторой абзац.',encoding='utf-8'),
               'book.fb2':lambda f:f.write_text('<?xml version="1.0" encoding="utf-8"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"><description><title-info><book-title>Т</book-title></title-info></description><body><section><p>Текст книги.</p></section></body></FictionBook>',encoding='utf-8'),
               'book.docx':docx}
        for name,write in cases.items():
            with self.subTest(name=name):
                with zipfile.ZipFile(self.prepared(name,write)) as z:
                    chapters=[z.read(n).decode('utf-8') for n in z.namelist() if n.endswith(('.xhtml','.html')) and b'Content-Security-Policy' in z.read(n)]
                self.assertTrue(chapters)
                for chapter in chapters:
                    policy=chapter.split('font-src',1)[1].split(';')[0];self.assertIn('blob:',policy);self.assertNotIn("'self'",policy)


if __name__=='__main__':unittest.main()
