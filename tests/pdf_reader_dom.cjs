// tests/pdf_reader_dom.cjs — DOM-тесты контроллера static/reader/reader.mjs, Node 22 + jsdom
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
let JSDOM;
try { JSDOM = require('jsdom').JSDOM; }
catch { JSDOM = require(process.env.BOOKBRIDGE_TEST_MODULES || path.resolve(__dirname, '..', '..', '..', 'work', 'ui-test-tooling', 'node_modules', 'jsdom')).JSDOM; }

const rootDir = process.env.BOOKBRIDGE_READER_TEST_ROOT || path.join(__dirname, '..');
const src = fs.readFileSync(path.join(rootDir, 'static', 'reader', 'reader.mjs'), 'utf8').replace(/^import .*;$/gm,'');
const sharedUI=fs.readFileSync(path.join(rootDir,'static','reader','ui.mjs'),'utf8').replace(/^export /gm,'');
const sessionSource=fs.readFileSync(path.join(rootDir,'static','reader','session.mjs'),'utf8').replace(/^export /gm,'');
const paperSource=fs.readFileSync(path.join(rootDir,'static','reader','paper.mjs'),'utf8').replace(/^export /gm,'');
const zoomSource=fs.readFileSync(path.join(rootDir,'static','reader','zoom.mjs'),'utf8').replace(/^export /gm,'');
const HTML = fs.readFileSync(path.join(rootDir, 'static', 'reader', 'index.html'), 'utf8');
const CFG = JSON.parse(fs.readFileSync(path.join(rootDir, 'config.json'), 'utf8')).ui.reader;
const ID = 'a'.repeat(32);
const PAGE_URL = 'http://127.0.0.1:8765/reader/index.html?kind=source&id=' + ID + '&page=3';
const ScrollMode = { VERTICAL: 0, HORIZONTAL: 1, PAGE: 3 };
const SpreadMode = { NONE: 0, ODD: 1 };
const modeOf=scroll=>({[ScrollMode.VERTICAL]:'vertical',[ScrollMode.HORIZONTAL]:'horizontal',[ScrollMode.PAGE]:'pages'})[scroll];
const tick = (ms = 5) => new Promise((r) => setTimeout(r, ms));

function makeDom({ getOutline = [], failGet = false, postGate = null, innerWidth = 1024, appearance = null } = {}) {
  const cfg = structuredClone(CFG);
  const dom = new JSDOM(HTML, { url: PAGE_URL, runScripts: 'outside-only' });
  const win = dom.window, doc = win.document;
  win.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  win.HTMLDialogElement.prototype.close = function () { this.open = false; };
  win.ResizeObserver = class { observe() {} disconnect() {} };
  const posts = [];
  win.postMessage = (data, origin) => posts.push([data, origin]); // parent === window in jsdom
  let now = 1000, selLen = 0;
  win.Date.now = () => now;
  win.getSelection = () => ({ length: selLen, toString: () => 'x'.repeat(selLen) });
  Object.defineProperty(win, 'innerWidth', { value: innerWidth, configurable: true });

  let ls = null, viewer = null;
  const dispatched = [];
  class EventBus {
    constructor() { this.h = {}; }
    on(t, fn) { (this.h[t] ||= []).push(fn); }
    dispatch(t, e) { dispatched.push([t,e]); (this.h[t] || []).forEach((fn) => fn(e)); }
  }
  class LinkService { constructor() { this.calls = []; ls = this; } setViewer() {} setDocument() {} async goToDestination(d) { this.calls.push(d); } }
  class PDFFindController {}
  // Scale model of pdf.js: a preset resolves to the fitted factor of the moment, a number sets it, updateScale multiplies and rounds to 0.01.
  const fits = { 'page-fit': 0.6, 'page-width': 1.2 }, scaleLog = [];
  class PDFViewer {
    constructor(o) { this.eventBus = o.eventBus; this.pagesCount = 0; this._page = 0; this._scale = 1; this._value = 'auto'; this.currentPageNumber = 1; this.calls = []; this.updates = []; viewer = this; }
    get currentPageNumber() { return this._page; }
    set currentPageNumber(n) { this._page = n; this.eventBus.dispatch('pagechanging', { pageNumber: n }); }
    #apply(scale, value) { this._scale = scale; this._value = String(value); scaleLog.push(value); this.eventBus.dispatch('scalechanging', { scale }); }
    get currentScale() { return this._scale; }
    set currentScale(n) { if (isNaN(n)) throw Error('Invalid numeric scale.'); this.#apply(n, n); }
    get currentScaleValue() { return this._value; }
    set currentScaleValue(v) { if (parseFloat(v) > 0) this.#apply(parseFloat(v), v); else if (fits[v]) this.#apply(fits[v], v); else throw Error('Invalid scale ' + v); }
    updateScale(o) { this.updates.push(o); this.currentScale = Math.round(this._scale * o.scaleFactor * 100) / 100; }
    setDocument(d) { this.doc = d; this.pagesCount = d.numPages; queueMicrotask(() => this.eventBus.dispatch('pagesinit', {})); }
    nextPage() { this.calls.push('next'); if (this._page < this.pagesCount) this.currentPageNumber = this._page + 1; }
    previousPage() { this.calls.push('prev'); if (this._page > 1) this.currentPageNumber = this._page - 1; }
    decreaseScale() { this.calls.push('smaller'); this.currentScale = Math.round(this._scale / 1.1 * 100) / 100; }
    increaseScale() { this.calls.push('larger'); this.currentScale = Math.round(this._scale * 1.1 * 100) / 100; }
  }
  const docMock = { numPages: 12, getOutline: async () => getOutline };
  const getDocOpts = [], fetches = [];
  win.pdfjs = {
    GlobalWorkerOptions: {},
    getDocument: (o) => { getDocOpts.push(o); return { promise: Promise.resolve(docMock) }; },
  };
  Object.assign(win, { EventBus, PDFLinkService: LinkService, PDFFindController, PDFViewer, ScrollMode, SpreadMode });
  win.fetch = async (url, opts = {}) => {
    fetches.push([url, opts]);
    if(url.startsWith('/api/reader/state')){const data=opts.body?JSON.parse(opts.body):null;return {ok:true,json:async()=>({settings:{scale:data?.changes?.scale||appearance?.scale||'page-fit',paper:data?.changes?.paper||appearance?.paper||cfg.paper.default_fixed},overrides:(data||appearance)?['scale']:[],writer:data?.writer||null,seq:data?.seq||0})};}
    if (url === '/api/reader/preferences' && !opts.method) {
      if (failGet) return { ok: false, status: 503 };
      return { ok: true, status: 200, json: async () => ({ reader: cfg, mode: modeOf(ScrollMode.PAGE), spread: 'auto' }) };
    }
    const body = JSON.parse(opts.body);
    return { ok: true, status: 200, json: async () => { if (postGate) await postGate.promise; return body; } };
  };

  win.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(rootDir,'config.json'),'utf8')).ui.copy;
  win.eval(fs.readFileSync(path.join(rootDir,'static','app.js'),'utf8'));
  const capabilities=[];win.addEventListener(win.BookBridge.events.documentReady,e=>capabilities.push(e.detail));
  let fail;
  const completed=win.eval('(async()=>{\n' + sharedUI + '\n' + sessionSource + '\n' + paperSource + '\n' + zoomSource + '\n' + src +'\n})();').catch((e) => { fail = e; });
  const ready = async () => { await completed; if (fail) throw fail; await tick(); };
  const $ = (id) => doc.getElementById(id);
  return {
    dom, win, doc, $, cfg, posts, dispatched, ls: () => ls, viewer: () => viewer, getDocOpts, fetches, ready,
    fits, scaleLog, setNow: (v) => { now = v; }, setSelLen: (v) => { selLen = v; }, capabilities,engineDocument:docMock,
  };
}

const pointer = (win, type, init) => {
  const e = new win.Event(type, { bubbles: true });
  Object.defineProperties(e, {
    pointerType: { value: init.pointerType }, pointerId: { value: init.pointerId },
    isPrimary: { value: init.isPrimary }, clientX: { value: init.clientX }, clientY: { value: init.clientY },
  });
  return e;
};

test('reader DOM controller', async (t) => {
  let passed = 0;

  await t.test('restores page 3, pages mode + page-fit, wide spread, no transient post', async () => {
    const f = makeDom();
    await f.ready();
    const v = f.viewer();
    assert.strictEqual(v.currentPageNumber, 3);
    assert.strictEqual(v.currentScaleValue, 'page-fit');
    assert.strictEqual(v.spreadMode, SpreadMode.ODD); // 1024 >= 900, spread auto
    assert.deepStrictEqual(f.posts, []); // ready=false during restore
    assert.strictEqual(f.$('page').value, '3');
    assert.strictEqual(f.$('pages').textContent, '/ 12');
    assert.strictEqual(f.$('message').textContent, '');
    assert.ok(f.getDocOpts[0].url.includes('id=' + ID) && f.getDocOpts[0].enableXfa === false);
    assert.strictEqual(f.win.pdfjs.GlobalWorkerOptions.workerSrc, '/reader/pdfjs/legacy/build/pdf.worker.mjs');
    passed++;
    f.dom.window.close();
  });

  await t.test('mode change POSTs exact body, disabled while pending, re-enabled after', async () => {
    const gate = { promise: null };
    let res;
    gate.promise = new Promise((r) => { res = r; });
    const f = makeDom({ postGate: gate });
    await f.ready();
    const sel = f.$('readingMode');
    sel.value = modeOf(ScrollMode.HORIZONTAL);
    sel.dispatchEvent(new f.win.Event('change'));
    const [, opts] = f.fetches.find(([url,opts])=>url==='/api/reader/preferences'&&opts.method==='POST');
    assert.strictEqual(opts.method, 'POST');
    assert.strictEqual(opts.headers['Content-Type'], 'application/json');
    assert.strictEqual(opts.body, JSON.stringify({ mode: modeOf(ScrollMode.HORIZONTAL), spread: 'auto' }));
    assert.strictEqual(sel.disabled, true);
    assert.strictEqual(f.$('spreadMode').disabled, true);
    res();
    await tick();
    assert.strictEqual(sel.disabled, false);
    passed++;
    f.dom.window.close();
  });

  await t.test('failed save rolls back to saved pair and shows message', async () => {
    const f = makeDom();
    let failPost = true;
    f.win.fetch = async (url, opts = {}) => {
      f.fetches.push([url, opts]);
      if (url === '/api/reader/preferences' && opts.method) return { ok: false, status: 500 };
      return { ok: true, status: 200, json: async () => ({ reader: f.cfg, mode: modeOf(ScrollMode.PAGE), spread: 'auto' }) };
    };
    await f.ready();
    const sel = f.$('readingMode');
    sel.value = modeOf(ScrollMode.HORIZONTAL);
    sel.dispatchEvent(new f.win.Event('change'));
    await tick();
    assert.strictEqual(sel.value, modeOf(ScrollMode.PAGE));
    assert.strictEqual(f.viewer().currentScaleValue, 'page-fit');
    assert.ok(f.$('message').textContent.includes('HTTP 500'));
    assert.strictEqual(sel.disabled, false);
    passed++;
    f.dom.window.close();
  });

  await t.test('resize preserves page; narrow viewport applies single spread', async () => {
    const f = makeDom();
    await f.ready();
    Object.defineProperty(f.win, 'innerWidth', { value: f.cfg.spread_min_width - 1, configurable: true });
    f.win.dispatchEvent(new f.win.Event('resize'));
    assert.strictEqual(f.viewer().currentPageNumber, 3);
    assert.strictEqual(f.viewer().spreadMode, SpreadMode.NONE);
    passed++;
    f.dom.window.close();
  });

  await t.test('keyboard: arrows turn in the scrolling mode too, as in the text engine', async () => {
    const f = makeDom();
    await f.ready();
    f.$('readingMode').value = 'vertical'; f.$('readingMode').dispatchEvent(new f.win.Event('change')); await tick();
    const before = f.viewer().currentPageNumber;
    f.doc.body.dispatchEvent(new f.win.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
    assert.strictEqual(f.viewer().currentPageNumber, before + 1);
  });

  await t.test('keyboard: input/meta ignored natively, arrows turn, End clamps + posts', async () => {
    const f = makeDom();
    await f.ready();
    const fire = (init, target) => target.dispatchEvent(new f.win.KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
    fire({ key: 'ArrowRight' }, f.$('search'));
    fire({ key: 'ArrowRight', metaKey: true }, f.doc.body);
    assert.strictEqual(f.viewer().currentPageNumber, 3);
    assert.strictEqual(fire({ key: 'ArrowRight' }, f.doc.body),false);
    assert.strictEqual(f.viewer().currentPageNumber, 4);
    fire({ key: 'End' }, f.doc.body);
    assert.strictEqual(f.viewer().currentPageNumber, 12);
    assert.strictEqual(f.$('page').value, '12');
    assert.deepStrictEqual(JSON.parse(JSON.stringify(f.posts)).map(([d,o])=>[d.page,o]), [[3,'http://127.0.0.1:8765'],[11,'http://127.0.0.1:8765']]);
    passed++;
    f.dom.window.close();
  });

  await t.test('touch: horizontal swipe turns, vertical/diagonal/selection/multitouch/cancel ignored', async () => {
    const f = makeDom();
    await f.ready();
    const vc = f.$('viewerContainer');
    const down = (init) => vc.dispatchEvent(pointer(f.win, 'pointerdown', { pointerType: 'touch', isPrimary: true, pointerId: 1, clientX: 200, clientY: 100, ...init }));
    const up = (init) => vc.dispatchEvent(pointer(f.win, 'pointerup', { pointerType: 'touch', pointerId: 1, clientX: 80, clientY: 100, ...init }));
    down({}); up({}); // left => next
    assert.strictEqual(f.viewer().currentPageNumber, 4);
    down({ clientX: 80 }); up({ clientX: 200 }); // right => prev
    assert.strictEqual(f.viewer().currentPageNumber, 3);
    down({}); up({ clientY: 250 }); // diagonal: |dx|<=|dy|*1.5
    down({}); f.setNow(1000 + f.cfg.gestures.swipe_max_ms + 1); up({}); // too slow
    down({}); f.setSelLen(3); up({}); f.setSelLen(0); // selection
    down({}); up({ pointerId: 2 }); // multitouch mismatch
    down({}); vc.dispatchEvent(pointer(f.win, 'pointercancel', { pointerId: 1 })); up({}); // cancel
    assert.strictEqual(f.viewer().currentPageNumber, 3);
    passed++;
    f.dom.window.close();
  });

  await t.test('theme only from same origin parent; find dispatches typed query', async () => {
    const f = makeDom();
    await f.ready();
    const msg = (origin) => f.win.dispatchEvent(new f.win.MessageEvent('message', { origin, source: f.win.parent, data: { type: 'bookbridge:theme', version: 'v2' } }));
    msg('https://evil.example');
    assert.strictEqual(f.$('themeStylesheet').getAttribute('href'), '/theme.css');
    msg('http://127.0.0.1:8765');
    assert.strictEqual(f.$('themeStylesheet').getAttribute('href'), '/theme.css?v=v2');
    assert.strictEqual(f.win.document.querySelector('link[href^="/components.css"]').getAttribute('href'), '/components.css?v=v2');
    assert.strictEqual(f.win.document.querySelector('link[href^="/reader/reader.css"]').getAttribute('href'), '/reader/reader.css?v=v2');
    f.$('search').value = 'Гарри';
    f.$('find').click();
    const evs = f.dispatched.filter(([type])=>type==='find');
    assert.strictEqual(evs.at(-1)[1].query,'Гарри');
    assert.strictEqual(evs.at(-1)[1].type,'again');
    // capture the dispatch the controller made through its EventBus
    // re-run find via Enter to capture through bus of the running controller
    f.$('search').dispatchEvent(new f.win.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    passed++;
    f.dom.window.close();
  });

  await t.test('TOC: empty label; dest button uses linkService, literal title, closes panel; options dialog', async () => {
    const f0 = makeDom();
    await f0.ready();
    assert.strictEqual(f0.$('tocItems').textContent, f0.cfg.labels.empty_toc);
    f0.dom.window.close();
    const f = makeDom({ getOutline: [{ title: '<b>Гл.1</b>', dest: 'd1' }, { title: 'Без dest', dest: null }] });
    await f.ready();
    const [b1, b2] = f.$('tocItems').querySelectorAll('button');
    assert.strictEqual(b1.textContent, '<b>Гл.1</b>');
    assert.strictEqual(b2.disabled, true);
    f.$('optionsToggle').click();
    assert.strictEqual(f.$('readerOptions').open, true);
    f.$('optionsClose').click();
    assert.strictEqual(f.$('readerOptions').open, false);
    f.$('tocToggle').click();
    assert.strictEqual(f.$('tocPanel').open, true);
    b1.click();
    await tick();
    assert.deepStrictEqual(f.ls().calls, ['d1']);
    assert.strictEqual(f.$('tocPanel').open, false);
    passed++;
    f.dom.window.close();
  });

  await t.test('page jump invalid restores; fullscreen disabled; GET prefs error blocks load', async () => {
    const f = makeDom();
    await f.ready();
    assert.strictEqual(f.$('fullscreen').hidden, true); // jsdom: no fullscreen API
    f.$('page').value = '99';
    f.$('page').dispatchEvent(new f.win.Event('change'));
    assert.strictEqual(f.viewer().currentPageNumber, 3);
    f.$('page').value = '0';
    f.$('page').dispatchEvent(new f.win.Event('change'));
    assert.strictEqual(f.viewer().currentPageNumber, 3);
    f.dom.window.close();
    const bad = makeDom({ failGet: true });
    await bad.ready();
    assert.ok(bad.$('message').textContent.includes('503'));
    assert.deepStrictEqual(bad.getDocOpts, []); // no fake PDF load
    passed++;
    bad.dom.window.close();
  });

  assert.strictEqual(passed, 9);
  console.log('pdf_reader_dom: PASS 9/9');
});

const near=(a,b)=>Math.abs(a-b)<1e-9,saves=f=>f.fetches.filter(([u,o])=>u.startsWith('/api/reader/state')&&o.body).map(([,o])=>JSON.parse(o.body)),flush=async f=>{f.win.dispatchEvent(new f.win.Event('pagehide'));await tick();};
test('PDF restores saved zoom as a multiple of the fitted page and reset returns to configured mode defaults',async()=>{
 const f=makeDom({appearance:{scale:1.5}});try{await f.ready();const v=f.viewer(),fit=f.fits['page-fit'];assert.ok(near(v.currentScale,fit*1.5),'1.5 means one and a half fitted pages, not 150%');assert.notEqual(v.currentScale,1.5);assert.equal(f.$('zoom').value,v.currentScaleValue);assert.equal(f.$('zoom').querySelector('[data-current]').textContent,Math.round(fit*150)+'%');
 f.$('resetAppearance').click();assert.equal(v.currentScaleValue,'page-fit');assert.equal(v.currentScale,fit);await flush(f);const post=saves(f).at(-1);assert.ok(post);assert.equal(post.changes.scale,null);assert.equal(f.fetches.filter(([u,o])=>u.startsWith('/api/reader/state')&&o.body).at(-1)[1].keepalive,true);}finally{f.dom.window.close();}
});

test('PDF exposes real page overview callbacks and uses one cancellable proportional preview renderer',async()=>{
 const f=makeDom();try{
  await f.ready();assert.equal(f.capabilities.length,1);const cap=f.capabilities[0];assert.equal(cap.unit,'page');assert.equal(cap.total,12);assert.equal(cap.current(),2);cap.navigate(11);assert.equal(f.viewer().currentPageNumber,12);assert.throws(()=>cap.navigate(12));
  let dimensions,cancelled=false,reject;f.win.HTMLCanvasElement.prototype.getContext=()=>({});f.win.HTMLCanvasElement.prototype.toDataURL=function(){dimensions=[this.width,this.height];return 'data:image/png;base64,AAAA';};
  f.engineDocument.getPage=async()=>({getViewport:({scale})=>({width:600*scale,height:800*scale}),render:()=>({promise:Promise.resolve(),cancel:()=>{cancelled=true;}})});
  const data=await cap.preview(0,new f.win.AbortController().signal,160);assert.deepEqual(dimensions,[120,160]);assert.ok(data.caption.includes('12'));assert.ok(data.image.startsWith('data:image/png'));
  await assert.rejects(cap.preview(-1,new f.win.AbortController().signal,160));const controller=new f.win.AbortController();f.engineDocument.getPage=async()=>({getViewport:({scale})=>({width:600*scale,height:800*scale}),render:()=>({promise:new Promise((_,r)=>{reject=r;}),cancel:()=>{cancelled=true;reject(new f.win.DOMException('Aborted','AbortError'));}})});
  const pending=cap.preview(0,controller.signal,160);await tick();assert.equal(typeof reject,'function');controller.abort();await assert.rejects(pending,e=>e.name==='AbortError');assert.equal(cancelled,true);
 }finally{f.dom.window.close();}
});

test('PDF fit policy is configured once; carousel fits the whole page and an explicit zoom stays a multiple of whatever the mode fits',async()=>{
 const f=makeDom(),explicit=makeDom({appearance:{scale:1.5}});try{
  await f.ready();for(const mode of ['horizontal','vertical','pages']){f.$('readingMode').value=mode;f.$('readingMode').dispatchEvent(new f.win.Event('change'));await tick();assert.equal(f.viewer().currentScaleValue,f.cfg.navigation.pdf_fit_by_mode[mode]);}
  f.cfg.navigation.pdf_fit_by_mode.horizontal='page-width';f.$('readingMode').value='horizontal';f.$('readingMode').dispatchEvent(new f.win.Event('change'));await tick();assert.equal(f.viewer().currentScaleValue,'page-width');assert.equal(f.viewer().currentScale,f.fits['page-width']);
  await explicit.ready();assert.ok(near(explicit.viewer().currentScale,explicit.fits['page-fit']*1.5));explicit.cfg.navigation.pdf_fit_by_mode.horizontal='page-width';explicit.$('readingMode').value='horizontal';explicit.$('readingMode').dispatchEvent(new explicit.win.Event('change'));await tick();assert.ok(near(explicit.viewer().currentScale,explicit.fits['page-width']*1.5),'the saved multiple rides on the fit of the new mode');
 }finally{f.dom.window.close();explicit.dom.window.close();}
});

test('paper preview keeps PDF page and native scale while buttons remain usable',async()=>{
 const f=makeDom();try{
  await f.ready();f.$('readingSurface').getBoundingClientRect=()=>({width:1280,height:720});const v=f.viewer(),page=v.currentPageNumber;
  f.$('paperFormat').value='a5';f.$('paperFormat').dispatchEvent(new f.win.Event('change'));await tick();assert.equal(v.currentPageNumber,page);assert.equal(v.currentScaleValue,'page-fit');assert.equal(f.$('viewerContainer').dataset.paper,'a5');
  f.$('next').click();assert.equal(v.currentPageNumber,page+1);f.$('previous').click();assert.equal(v.currentPageNumber,page);
  f.win.dispatchEvent(new f.win.Event('pagehide'));await tick();const post=f.fetches.filter(([url,o])=>url.startsWith('/api/reader/state')&&o.body).at(-1);assert.equal(JSON.parse(post[1].body).changes.paper,'a5');
 }finally{f.dom.window.close();}
});

test('PDF: a saved multiple follows the screen, buttons and the selector store a multiple or a fit name',async()=>{
 const f=makeDom({appearance:{scale:1.5}});try{
  await f.ready();const v=f.viewer();f.fits['page-fit']=0.4;f.win.dispatchEvent(new f.win.Event('resize'));assert.ok(near(v.currentScale,0.4*1.5),'a smaller screen refits and the same multiple applies');
  f.$('larger').click();assert.deepEqual(v.calls.slice(-1),['larger']);assert.ok(near(v.currentScale,0.66));await flush(f);assert.ok(near(saves(f).at(-1).changes.scale,0.66/0.4),'stored relative to the fitted page, not absolute');
  f.$('smaller').click();f.$('smaller').click();await flush(f);assert.ok(near(saves(f).at(-1).changes.scale,v.currentScale/0.4));
  const zoom=f.$('zoom');zoom.value='page-width';zoom.dispatchEvent(new f.win.Event('change'));assert.equal(v.currentScaleValue,'page-width');await flush(f);assert.equal(saves(f).at(-1).changes.scale,'page-width','a fit name is stored as itself');
  zoom.value='2';zoom.dispatchEvent(new f.win.Event('change'));assert.equal(v.currentScale,2,'a listed percentage is absolute on screen');await flush(f);assert.ok(near(saves(f).at(-1).changes.scale,2/0.4),'and a multiple on disk');
  f.fits['page-fit']=0.8;f.win.dispatchEvent(new f.win.Event('resize'));assert.ok(near(v.currentScale,0.8*5),'the same multiple on a bigger screen');
 }finally{f.dom.window.close();}
});
test('PDF opens documents with system-font fallback disabled',async()=>{
 const f=makeDom();try{await f.ready();assert.equal(f.getDocOpts[0].disableFontFace,true);assert.equal(f.getDocOpts[0].isEvalSupported,false);}finally{f.dom.window.close();}
});
test('PDF wheel zoom: ctrl always, plain only in pages mode, anchored at the cursor, saved once settled and reset from the HUD',async()=>{
 const f=makeDom();f.cfg.zoom.settle_ms=20;try{
  await f.ready();const v=f.viewer(),surface=f.$('readingSurface'),hud=f.$('zoomHud'),wheel=(init)=>{const e=new f.win.WheelEvent('wheel',{bubbles:true,cancelable:true,clientX:300,clientY:200,...init});surface.dispatchEvent(e);return e;};
  const Z=f.cfg.zoom,fit=f.fits['page-fit'];assert.equal(hud.hidden,true);
  let e=wheel({deltaY:-100,ctrlKey:true});assert.equal(e.defaultPrevented,true);assert.equal(v.updates.length,1);assert.ok(near(v.updates[0].scaleFactor,Math.exp(100*Z.wheel_speed)));assert.deepEqual(v.updates[0].origin,[300,200]);assert.equal(v.updates[0].drawingDelay,Z.settle_ms);
  const after=Math.round(fit*Math.exp(100*Z.wheel_speed)*100)/100;assert.equal(v.currentScale,after);assert.equal(hud.hidden,false);assert.equal(hud.textContent,Math.round(after*100)+'%');
  await tick(60);await flush(f);assert.ok(near(saves(f).at(-1).changes.scale,after/fit),'the settled zoom is stored as a multiple of the fitted page');
  e=wheel({deltaY:50});assert.equal(e.defaultPrevented,true,'a plain wheel zooms the single-page view');assert.equal(v.updates.length,2);assert.ok(v.currentScale<after);
  e=wheel({deltaY:1e6,ctrlKey:true});assert.equal(v.currentScale,f.cfg.navigation.pdf_zoom_min,'never below the configured limit');e=wheel({deltaY:-1e6,ctrlKey:true});assert.equal(v.currentScale,f.cfg.navigation.pdf_zoom_max);
  f.$('readingMode').value='vertical';f.$('readingMode').dispatchEvent(new f.win.Event('change'));await tick();const n=v.updates.length;
  e=wheel({deltaY:-100});assert.equal(e.defaultPrevented,false,'a plain wheel scrolls a continuous document');assert.equal(v.updates.length,n);e=wheel({deltaY:-100,ctrlKey:true});assert.equal(e.defaultPrevented,true);assert.equal(v.updates.length,n+1);
  await tick(60);hud.click();assert.equal(v.currentScaleValue,'page-fit');assert.equal(v.currentScale,fit);assert.equal(hud.textContent,Math.round(fit*100)+'%');await flush(f);assert.equal(saves(f).at(-1).changes.scale,null,'HUD reset drops the saved zoom');
 }finally{f.dom.window.close();}
});
