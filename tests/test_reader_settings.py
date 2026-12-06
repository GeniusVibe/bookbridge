# tests/test_reader_settings.py
import json,tempfile,threading,unittest,urllib.request,urllib.error,http.client
from pathlib import Path
from bookbridge import settings,reader_settings
from bookbridge import server as bb_server

PAIRS=[('vertical','single'),('horizontal','double')]

class Base(unittest.TestCase):
    def setUp(self):
        real=settings.ROOT
        self.tmp=Path(tempfile.mkdtemp())
        (self.tmp/'config.json').write_bytes((real/'config.json').read_bytes())
        self._root=settings.ROOT;settings.ROOT=self.tmp
        self.addCleanup(setattr,settings,'ROOT',self._root)
        self.addCleanup(self._cleanup)
    def _cleanup(self):
        import shutil;shutil.rmtree(self.tmp,ignore_errors=True)
    def snap(self):return (settings.ROOT/'config.json').read_bytes()
    def disk(self):return json.loads(self.snap())

class TestCatalog(Base):
    def test_navigation_and_addon_labels_are_validated(self):
        import copy
        valid=self.disk()['ui']['reader']
        for key,value in [('preview_cache',0),('preview_delay_ms',-1),('index_delay_ms',6000),('pdf_scales',[1,1]),('progress_steps',float('nan')),('pdf_fit_by_mode',{}),('pdf_fit_by_mode',{'pages':'unknown','vertical':'page-width','horizontal':'page-fit'})]:
            r=copy.deepcopy(valid);r['navigation'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):reader_settings.validate_reader(r)
        for aid,key in [('selection','copy'),('selection','notes'),('bookmarks','add'),('chrome','reveal'),('overview','pages'),('positions','upgrade')]:
            r=copy.deepcopy(valid);next(a for a in r['addons'] if a['id']==aid)['labels'].pop(key)
            with self.subTest(addon=aid,key=key),self.assertRaises(ValueError):reader_settings.validate_reader(r)
        for key,value in [('hide_delay_ms',0),('hide_delay_ms',True),('reveal_zone_px',161)]:
            r=copy.deepcopy(valid);next(a for a in r['addons'] if a['id']=='chrome')[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):reader_settings.validate_reader(r)
        for key,value in [('concurrency',0),('overscan',True),('scroll_span_px',1),('default_view','unknown'),('views',[])]:
            r=copy.deepcopy(valid);next(a for a in r['addons'] if a['id']=='overview')[key]=value
            with self.subTest(overview=key),self.assertRaises(ValueError):reader_settings.validate_reader(r)
        for value in ([],[{}],['unknown'],['epub','epub']):
            r=copy.deepcopy(valid);next(a for a in r['addons'] if a['id']=='positions')['engines']=value
            with self.subTest(engines=value),self.assertRaises(ValueError):reader_settings.validate_reader(r)
    def test_preferences_returns_full_catalog(self):
        p=reader_settings.preferences()
        self.assertEqual(set(p),{'reader','mode','spread','selection_limit','sheets','location_protocol'})
        self.assertEqual(p['location_protocol'],1)
        r=p['reader']
        self.assertEqual({m['id'] for m in r['modes']},{'pages','vertical','horizontal'})
        self.assertEqual({s['id'] for s in r['spreads']},{'auto','single','double'})
        self.assertEqual(p['mode'],r['default_mode']);self.assertEqual(p['spread'],r['default_spread'])
        reader_settings.validate_reader(r)

class TestSavePreferences(Base):
    def test_save_changes_defaults_and_persists_without_cache(self):
        before=self.disk()
        sentinels={k:before[k] for k in ('providers',)};sentinel_theme=before['ui']['theme']
        out=reader_settings.save_preferences({'mode':'vertical','spread':'double'})
        self.assertEqual((out['mode'],out['spread']),('vertical','double'))
        after=self.disk()
        self.assertEqual(after['ui']['reader']['default_mode'],'vertical')
        self.assertEqual(after['ui']['reader']['default_spread'],'double')
        self.assertEqual(after['providers'],sentinels['providers'])
        self.assertEqual(after['ui']['theme'],sentinel_theme)
        self.assertEqual(after['app']['port'],before['app']['port'])
        # no module cache: a fresh read after simulated reopen sees the same bytes
        fresh=json.loads((settings.ROOT/'config.json').read_text(encoding='utf-8'))
        self.assertEqual(fresh['ui']['reader']['default_mode'],'vertical')

    def test_invalid_bodies_raise_and_config_unchanged(self):
        bad=[None,[],{},'x',{'mode':'vertical'},{'mode':'vertical','spread':'double','provider':'p'},
             {'mode':'vertical','spread':'double','glossary':{}},{'mode':True,'spread':'double'},
             {'mode':{'a':1},'spread':'double'},{'mode':'nope','spread':'double'},
             {'mode':'vertical','spread':'nope'}]
        for body in bad:
            with self.subTest(body=body),settings.LOCK:
                snap=self.snap()
                with self.assertRaises(ValueError):reader_settings.save_preferences(body)
                self.assertEqual(self.snap(),snap)

class TestValidate(Base):
    def reader(self):return json.loads(self.snap())['ui']['reader']
    def test_validate_reader_bounds(self):
        base=self.reader()
        cases={'bool_threshold':{**base,'spread_min_width':True},
               'unknown_mode_id':{**base,'modes':[{**m,'id':'unknown'} if m['id']=='pages' else m for m in base['modes']]},
               'missing_label':{**base,'labels':{k:v for k,v in base['labels'].items() if k!='mode'}},
               'duplicated_mode_id':{**base,'modes':[dict(base['modes'][0]),base['modes'][1],dict(base['modes'][0])]},
               'wrong_default':{**base,'default_mode':'nope'},
               'zero_threshold':{**base,'gestures':{**base['gestures'],'swipe_min_px':0}},
               'out_of_bounds_threshold':{**base,'gestures':{**base['gestures'],'swipe_max_ms':5000}},
               'wheel_pause_too_long':{**base,'gestures':{**base['gestures'],'wheel_turn_ms':5000}}}
        for name,r in cases.items():
            with self.subTest(name=name),settings.LOCK:
                with self.assertRaises(ValueError):reader_settings.validate_reader(r)
    def test_paper_zoom_and_progress_view_catalogs_are_validated(self):
        import copy
        base=self.reader();book=lambda r:next(p for p in r['paper']['formats'] if p['id']=='book')
        edits={'ratio too small':lambda r:book(r).update(ratio=.3),'ratio not a float':lambda r:book(r).update(ratio=1),'ratio sheet without margin':lambda r:book(r).pop('margin'),'ratio sheet with millimetres':lambda r:book(r).update(width_mm=148),
               'min page too small':lambda r:book(r).update(min_page_px=100),'compact inset not an int':lambda r:book(r).update(inset_compact=8.5),
               'fixed default is a ratio sheet':lambda r:r['paper'].update(default_fixed='book'),'fixed default unknown':lambda r:r['paper'].update(default_fixed='missing'),
               'zoom min not below 1':lambda r:r['zoom'].update(min=1),'zoom max too high':lambda r:r['zoom'].update(max=9),'wheel_plain not a bool':lambda r:r['zoom'].update(wheel_plain='yes'),'wheel_speed not a float':lambda r:r['zoom'].update(wheel_speed=1),'hud_ms zero':lambda r:r['zoom'].update(hud_ms=0),'zoom extra key':lambda r:r['zoom'].update(extra=1),'zoom missing':lambda r:r.pop('zoom'),
               'no views':lambda r:r.update(progress_views=[]),'unknown view':lambda r:r['progress_views'].append({'id':'bogus','label':'x'}),'duplicate view':lambda r:r['progress_views'].append(dict(r['progress_views'][0])),'blank view label':lambda r:r['progress_views'][0].update(label=' '),'view without label':lambda r:r['progress_views'][0].pop('label')}
        for name,edit in edits.items():
            r=copy.deepcopy(base);edit(r)
            with self.subTest(name=name),settings.LOCK:
                with self.assertRaises(ValueError):reader_settings.validate_reader(r)
        for views in (base['progress_views'][::-1],[v for v in base['progress_views'] if v['id'] in ('percent','book')]):
            with self.subTest(views=[v['id'] for v in views]),settings.LOCK:reader_settings.validate_reader({**base,'progress_views':views})
    def test_save_config_rejects_invalid_reader(self):
        with settings.LOCK:
            snap=self.snap();c=self.disk()
            c['ui']['reader']['default_mode']='nope'
            with self.assertRaises(ValueError):settings.save_config(c)
            self.assertEqual(self.snap(),snap)

class TestParallel(Base):
    def test_parallel_read_modify_write_no_lost_fields(self):
        base=self.disk();n_providers=len(base['providers']);n_threads=6;errors=[]
        def prefs(pairs):
            try:
                for _ in range(10):
                    for mode,spread in pairs:
                        reader_settings.save_preferences({'mode':mode,'spread':spread})
            except Exception as e:errors.append(e)
        def unrelated():
            try:
                for _ in range(10):
                    with settings.LOCK:
                        c=settings.config();c['app']['slow_job_seconds']=2;settings.save_config(c)
            except Exception as e:errors.append(e)
        threads=[threading.Thread(target=prefs,args=([p],)) for p in PAIRS for _ in range(3)]
        threads.append(threading.Thread(target=unrelated))
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(errors,[])
        final=self.disk()
        json.loads(self.snap())  # full file is valid JSON
        reader_settings.validate_reader(final['ui']['reader'])
        self.assertEqual(final['providers'],base['providers'])
        self.assertEqual(final['app']['slow_job_seconds'],2)
        self.assertIn((final['ui']['reader']['default_mode'],final['ui']['reader']['default_spread']),PAIRS)

class TestHTTP(Base):
    def setUp(self):
        real=settings.ROOT
        self.tmp=Path(tempfile.mkdtemp())
        (self.tmp/'config.json').write_bytes((real/'config.json').read_bytes())
        (self.tmp/'static').mkdir();(self.tmp/'static'/'index.html').write_text('<!doctype html><title>BookBridge</title>', encoding='utf-8')
        self._root=settings.ROOT;self._sroot=bb_server.ROOT
        settings.ROOT=self.tmp;bb_server.ROOT=self.tmp
        from bookbridge.server import Handler
        import http.server
        self.srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.port=self.srv.server_port
        self.thread=threading.Thread(target=self.srv.serve_forever,daemon=True);self.thread.start()
        self.cookie={'Cookie':f'bb_session={bb_server.TOKEN}','Host':f'127.0.0.1:{self.port}'}
    def tearDown(self):
        self.srv.shutdown();self.srv.server_close();self.thread.join()
        settings.ROOT=self._root;bb_server.ROOT=self._sroot
        import shutil;shutil.rmtree(self.tmp,ignore_errors=True)
    def request(self,method,path,headers,body=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=10)
        data=json.dumps(body).encode() if body is not None else None
        h=dict(headers)
        if data is not None:h['Content-Type']='application/json';h['Content-Length']=str(len(data))
        conn.request(method,path,body=data,headers=h)
        r=conn.getresponse();raw=r.read();conn.close()
        return r.status,raw
    def test_reader_preferences_http(self):
        snap=self.snap()
        st,raw=self.request('GET','/api/reader/preferences',self.cookie)
        self.assertEqual(st,200);self.assertEqual(json.loads(raw)['mode'],json.loads(snap)['ui']['reader']['default_mode'])
        st,_=self.request('GET','/api/reader/preferences',{'Host':self.cookie['Host']})
        self.assertEqual(st,403)
        base=f'http://127.0.0.1:{self.port}'
        st,raw=self.request('POST','/api/reader/preferences',{**self.cookie,'Origin':base},{'mode':'vertical','spread':'double'})
        self.assertEqual(st,200)
        self.assertEqual(json.loads(self.snap())['ui']['reader']['default_spread'],'double')
        snap=self.snap()
        st,_=self.request('POST','/api/reader/preferences',{**self.cookie,'Origin':'http://evil.example'},{'mode':'vertical','spread':'double'})
        self.assertEqual(st,403);self.assertEqual(self.snap(),snap)
        st,_=self.request('POST','/api/reader/preferences',{**self.cookie,'Origin':base},{'mode':'nope','spread':'double'})
        self.assertEqual(st,400);self.assertEqual(self.snap(),snap)

if __name__=='__main__':unittest.main()
