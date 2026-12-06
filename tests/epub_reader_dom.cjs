// tests/epub_reader_dom.cjs — DOM-тесты контроллера static/reader/epub-reader.mjs, Node 22 + jsdom
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
let JSDOM;
try { JSDOM = require('jsdom').JSDOM; }
catch { JSDOM = require(process.env.BOOKBRIDGE_TEST_MODULES || path.resolve(__dirname, '..', '..', '..', 'work', 'ui-test-tooling', 'node_modules', 'jsdom')).JSDOM; }

const rootDir = process.env.BOOKBRIDGE_READER_TEST_ROOT || path.join(__dirname, '..');
const src = fs.readFileSync(path.join(rootDir, 'static', 'reader', 'epub-reader.mjs'), 'utf8').replace(/^import .*;$/gm,'');
const sharedUI=fs.readFileSync(path.join(rootDir,'static','reader','ui.mjs'),'utf8').replace(/^export /gm,'');
const sessionSource=fs.readFileSync(path.join(rootDir,'static','reader','session.mjs'),'utf8').replace(/^export /gm,'');
const paperSource=fs.readFileSync(path.join(rootDir,'static','reader','paper.mjs'),'utf8').replace(/^export /gm,'');
const prelude=[sharedUI,sessionSource,paperSource,...['zoom','page-preview','backdrops'].map(n=>fs.readFileSync(path.join(rootDir,'static','reader',n+'.mjs'),'utf8').replace(/^export /gm,''))].join('\n');
const HTML = fs.readFileSync(path.join(rootDir, 'static', 'reader', 'index.html'), 'utf8');
const CFG = JSON.parse(fs.readFileSync(path.join(rootDir, 'config.json'), 'utf8')).ui.reader;
const ID = 'a'.repeat(32);
const selectionSource=fs.readFileSync(path.join(rootDir,'static','reader','selection.mjs'),'utf8').replace(/^import .*;$/gm,'').replace('export async function install','window.installSelection=async function');
const selectionAddon=JSON.parse(fs.readFileSync(path.join(rootDir,'config.json'),'utf8')).ui.reader.addons.find(a=>a.id==='selection');
selectionAddon.annotations.enabled=false;
const PAGE_URL = 'http://127.0.0.1:8765/reader/index.html?kind=source&id=' + ID;
const tick = (ms = 5) => new Promise((r) => setTimeout(r, ms));

function makeDom({
  canonicalId = null,
  failPrefs = false,
  failBook = false,
  failLocationGet = false,
  locationValue = null,
  navToc = [],
  spineCount = 3,
  innerWidth = 1024,
  postLocationGate = null,
  postLocationFailOnce = false,
  searchMatches = {}, indexDelay = null, emptyIndex = false, appearance = null, locationProtocol=1,
  bounds = null, layout = null, pageList = null, sectionCfis = null, previewDelay = null, settleMs = null, saveDelay = null
} = {}) {
  const cfg = structuredClone(CFG);if(indexDelay!==null)cfg.navigation.index_delay_ms=indexDelay;if(previewDelay!==null)cfg.navigation.preview_delay_ms=previewDelay;if(settleMs!==null)cfg.zoom.settle_ms=settleMs;if(saveDelay!==null)cfg.save_delay_ms=saveDelay;
  const dom = new JSDOM(HTML, { url: PAGE_URL+(canonicalId?'&book='+canonicalId:''), runScripts: 'outside-only' });
  const win = dom.window, doc = win.document;
  win.BookBridgeUI = JSON.parse(fs.readFileSync(path.join(rootDir, 'config.json'), 'utf8')).ui.copy;
  win.eval(fs.readFileSync(path.join(rootDir, 'static/app.js'), 'utf8'));
  const capabilities=[];win.addEventListener(win.BookBridge.events.documentReady,e=>capabilities.push(e.detail));
  doc.documentElement.style.setProperty('--color-surface','#fff');
  doc.documentElement.style.setProperty('--color-ink','#111');
  win.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  win.HTMLDialogElement.prototype.close = function () { this.open = false; };
  const observers = [];
  win.ResizeObserver = class { constructor(fn) { observers.push(fn); } observe() {} disconnect() {} };
  // With bounds the sheet is laid out from real numbers: the pane is arranged from the variables the paper sets, as the browser would.
  const surface = doc.getElementById('readingSurface'), pane = doc.getElementById('viewerContainer'), size = { ...bounds };
  if (bounds) {
    const css = (n) => parseFloat(pane.style.getPropertyValue(n)) || 0;
    Object.defineProperty(surface, 'scrollLeft', { value: 0, writable: true }); Object.defineProperty(surface, 'scrollTop', { value: 0, writable: true });
    surface.getBoundingClientRect = () => ({ ...size, left: 0, top: 0 });
    pane.getBoundingClientRect = () => ({ left: css('--paper-left') - surface.scrollLeft, top: css('--paper-top') - surface.scrollTop, width: css('--paper-width') * (css('--paper-zoom') || 1), height: css('--paper-height') * (css('--paper-zoom') || 1) });
  }
  Object.defineProperty(win, 'innerWidth', { value: innerWidth, configurable: true });
  win.getSelection = () => ({ toString: () => '' });

  const fetches = [], stored = { ...appearance };
  let locationPostCount = 0;
  let locationFailNext = postLocationFailOnce;
  const posts = [];
  win.parent = win;
  win.postMessage = (data, origin) => posts.push([data, origin]);
  win.eval('(function(){'+fs.readFileSync(path.join(rootDir,'static/reader/anchors.mjs'),'utf8').replace(/^export /gm,'')+selectionSource+'})()');
  win.installSelection({reader:cfg,addon:selectionAddon,kind:'source',id:ID,documentId:ID,selectionLimit:5000});

  const renditionHandlers = { relocated: [], selected: [], layout: [] }, renderOptions = [];
  const contentHooks = [];
  let displayCalls = [];
  let destroyed = false,displayGate=null;
  let themeDefault = null;
  let fontSize = null,indexCalls=0,renderCount=0;
  const contentsList = [];

  const bookMock = {
    ready: Promise.resolve(),
    open: async () => {},
    load: async () => {},
    spine: { spineItems: Array.from({ length: spineCount }, (_, i) => ({
      index: i,
      href: `section${i}.xhtml`,url: `section${i}.xhtml`,
      load: async () => {},
      unload: () => {},
      find: (q) => searchMatches[i] ? searchMatches[i](q) : []
    })) },
    loaded: { navigation: Promise.resolve({ toc: navToc }) },
    renderTo: (el, o) => {renderCount++;renderOptions.push([el, o]);
      const r = {
        hooks: { content: { register: (fn) => contentHooks.push(fn) } },
        themes: {
          default: (o) => { themeDefault = o; },
          fontSize: (v) => { fontSize = v; }
        },
        on: (ev, fn) => { if (renditionHandlers[ev]) renditionHandlers[ev].push(fn); },
        once: (ev, fn) => { (r.waiting[ev] ||= []).push(fn); }, waiting: {},
        display: async (target) => {
          displayCalls.push(target);
          if(displayGate)await displayGate;
          const idx = typeof target === 'string' && target.startsWith('section')
            ? parseInt(target.replace(/[^0-9]/g, ''), 10)
            : 0;
          const cfi = typeof target==='string'&&target.startsWith('epubcfi(')?target:`epubcfi(/6/${idx})`;
          const loc = { start: { cfi, index: Number.isFinite(idx) ? idx : 0,displayed:{page:2,total:9} } };
          await tick();
          renditionHandlers.relocated.forEach((fn) => fn(loc));
          for (const fn of r.waiting.relocated?.splice(0) || []) fn(loc);
          return loc;
        },
        prev: async () => { await r.display(displayCalls.length ? undefined : undefined); },
        next: async () => { await r.display(displayCalls.length ? undefined : undefined); },
        getContents: () => contentsList,
        destroy: () => { destroyed = true; },
        location: { start: { index: 0, cfi: 'epubcfi(/6/0)' } }
      };
      return r;
    },
    destroy: () => {}
  };

  bookMock.locations={generate:async()=>{indexCalls++;return emptyIndex?[]:['epubcfi(/6/0)','epubcfi(/6/2)'];},load:()=>{},length:()=>emptyIndex?0:spineCount*2,cfiFromPercentage:p=>'epubcfi(/6/'+Math.round(p*(spineCount-1))+')',percentageFromCfi:()=>0.5};
  if (layout) bookMock.package = { metadata: { layout } };
  if (pageList) bookMock.pageList = pageList;
  if (sectionCfis) bookMock.locations.save = () => JSON.stringify(sectionCfis);
  win.ePub = () => bookMock;
  win.ePub.CFI = class { constructor(c) { this.spinePos = Number(/[/]6[/](\d+)/.exec(c)[1]); } };

  win.fetch = async (url, opts = {}) => {
    fetches.push([url, opts]);
    if(url.startsWith('/api/reader/state')){const data=opts.body?JSON.parse(opts.body):null;if(data)for(const [k,v] of Object.entries(data.changes))if(v===null)delete stored[k];else stored[k]=v;return {ok:true,json:async()=>({settings:{font_size:cfg.epub.font_default,paper:cfg.paper.default,zoom:1,...stored},overrides:Object.keys(stored),writer:data?.writer||null,seq:data?.seq||0})};}
    if(url.startsWith('/api/reader/index'))return {ok:true,json:async()=>opts.body?JSON.parse(opts.body):({key:'c'.repeat(64),locations:null})};
    if (url === '/api/reader/preferences' && !opts.method) {
      if (failPrefs) return { ok: false, status: 503 };
      return { ok: true, status: 200, json: async () => ({ reader: cfg, mode: 'pages', spread: 'auto',location_protocol:locationProtocol }) };
    }
    if (url.startsWith('/api/reader/book')) {
      if (failBook) return { ok: false, status: 500 };
      return { ok: true, status: 200, arrayBuffer: async () => new ArrayBuffer(8) };
    }
    if (url.startsWith('/api/library/book')) {
      if (failLocationGet) return { ok: false, status: 404 };
      if (locationValue !== null) return { ok: true, status: 200, json: async () => ({ location: { type: 'epub_cfi', value: locationValue } }) };
      return { ok: true, status: 200, json: async () => ({}) };
    }
    if (url === '/api/library/location' && opts.method === 'POST') {
      locationPostCount++;
      if (locationFailNext) { locationFailNext = false; return { ok: false, status: 500 }; }
      if (postLocationGate) await postLocationGate.promise;
      const body = JSON.parse(opts.body);
      return { ok: true, status: 200, json: async () => ({ location: body.location,...(body.writer?{write:{writer:body.writer,seq:body.seq,location:body.location,applied:true}}:{}) }) };
    }
    if (url === '/api/reader/preferences' && opts.method === 'POST') {
      const body = JSON.parse(opts.body);
      return { ok: true, status: 200, json: async () => body };
    }
    return { ok: false, status: 404 };
  };

  win.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(rootDir,'config.json'),'utf8')).ui.copy;
  win.eval(fs.readFileSync(path.join(rootDir,'static','app.js'),'utf8'));
  const positionsSource=fs.readFileSync(path.join(rootDir,'static/reader/positions.mjs'),'utf8').replace(/^export /gm,'');
  const installPositions=win.eval('(function(){'+positionsSource+';return install;})()');installPositions({reader:cfg,addon:cfg.addons.find(a=>a.id==='positions'),kind:'source',id:canonicalId||ID,locationProtocol});
  let fail;
  const completed=win.eval('(async()=>{\n' + prelude + '\n' + src + '\n})();').catch((e) => { fail = e; });
  const ready = async () => { await completed; if (fail) throw fail; await tick(); };
  const $ = (id) => doc.getElementById(id);
  return {
    dom, win, doc, $, cfg, fetches, posts, ready, bookMock,capabilities, renderOptions, stored, size, pane, surface, resize: () => observers.forEach((fn) => fn([])),
    renditionHandlers, contentHooks, displayCalls, destroyed,setDisplayGate:gate=>{displayGate=gate;},
    themeDefault, themeRules:()=>themeDefault, fontSize, getFont:()=>fontSize,indexCalls:()=>indexCalls,renderCount:()=>renderCount,contentsList, locationPostCount: () => locationPostCount
  };
}

test('epub reader DOM controller', async (t) => {
  let passed = 0;

  await t.test('restores saved CFI before autosave writes', async () => {
    const f = makeDom({ locationValue: 'epubcfi(/6/2)', spineCount: 3 });
    await f.ready();
    for(const id of ['optionsToggle','fullscreen','optionsClose','tocClose']){assert.equal(f.$(id).textContent,'');assert.ok(f.$(id).querySelector('svg'));assert.ok(f.$(id).getAttribute('aria-label'));}
    assert.equal(f.$('tocToggle').textContent,'');assert.ok(f.$('tocToggle').closest('.reader-controls'));
    assert.strictEqual(f.displayCalls[0], 'epubcfi(/6/2)');
    assert.strictEqual(f.locationPostCount(), 0);
    f.dom.window.close();
    passed++;
  });

  await t.test('switch mode then relocated still saves after default changes', async () => {
    const f = makeDom({ locationValue: null, spineCount: 3 });
    await f.ready();
    f.$('readingMode').value = 'vertical';
    f.$('readingMode').dispatchEvent(new f.win.Event('change'));
    await tick(20);
    const countBefore = f.locationPostCount();
    f.renditionHandlers.relocated.forEach((fn) => fn({ start: { cfi: 'epubcfi(/6/1)', index: 1 } }));
    await tick(f.cfg.save_delay_ms + 20);
    assert.ok(f.locationPostCount() > countBefore);
    f.dom.window.close();
    passed++;
  });

  await t.test('failed location write does not infinite loop nor overwrite newer queued CFI', async () => {
    let release;
    const gate = { promise: new Promise(resolve => { release = resolve; }) };
    const f = makeDom({ locationValue: null, spineCount: 3, postLocationFailOnce: true, postLocationGate: gate });
    await f.ready();
    f.renditionHandlers.relocated.forEach((fn) => fn({ start: { cfi: 'epubcfi(/6/1)', index: 1 } }));
    await tick(f.cfg.save_delay_ms + 20);
    assert.strictEqual(f.locationPostCount(), 1);
    f.renditionHandlers.relocated.forEach((fn) => fn({ start: { cfi: 'epubcfi(/6/2)', index: 2 } }));
    await tick(f.cfg.save_delay_ms + 20);
    assert.strictEqual(f.locationPostCount(), 2);
    release();
    await tick(f.cfg.save_delay_ms + 40);
    assert.ok(f.locationPostCount() <= 3);
    const bodies = f.fetches.filter(([u, o]) => u === '/api/library/location' && o.method === 'POST').map(([, o]) => JSON.parse(o.body).location.value);
    assert.strictEqual(bodies.at(-1), 'epubcfi(/6/2)');
    f.dom.window.close();
    passed++;
  });

  await t.test('keyboard in chapter doc respects ctrl/meta/input ignores', async () => {
    const f = makeDom({ spineCount: 3 });
    await f.ready();
    const hook = f.contentHooks[0];
    assert.ok(hook);
    const mockContents = { window: f.win, document: f.doc, on: () => {} };
    hook(mockContents);
    const fire = (init, target=f.doc) => target.dispatchEvent(new f.win.KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
    const before = f.displayCalls.length;
    fire({ key: 'ArrowRight', ctrlKey: true });
    fire({ key: 'ArrowRight', metaKey: true });
    const input = f.doc.createElement('input');
    f.doc.body.appendChild(input);
    input.focus();
    fire({ key: 'ArrowRight' }, input);
    assert.strictEqual(f.displayCalls.length, before);
    input.blur();
    fire({ key: 'ArrowRight' });
    assert.ok(f.displayCalls.length > before);
    await tick(20);
    f.dom.window.close();
    passed++;
  });

  await t.test('TOC retains #anchor and disables malicious href', async () => {
    const f = makeDom({
      navToc: [
        { label: 'Ch1', href: 'section0.xhtml#para' },
        { label: 'Evil', href: 'javascript:alert(1)' },
        { label: 'Net', href: '//evil.example/x' }
      ],
      spineCount: 3
    });
    await f.ready();
    const buttons = Array.from(f.$('tocItems').querySelectorAll('button'));
    assert.strictEqual(buttons.length, 3);
    assert.ok(!buttons[0].disabled);
    buttons[0].click();
    await tick();
    assert.strictEqual(f.displayCalls.at(-1), 'section0.xhtml#para');
    assert.strictEqual(buttons[1].disabled, true);
    assert.strictEqual(buttons[2].disabled, true);
    f.dom.window.close();
    passed++;
  });

  await t.test('search reaches last spine chapter and clears searching and old results', async () => {
    const matches = {
      0: (q) => [{ excerpt: q + '-0', cfi: 'epubcfi(/6/0)' }],
      2: (q) => [{ excerpt: q + '-2', cfi: 'epubcfi(/6/2)' }]
    };
    const f = makeDom({ spineCount: 3, searchMatches: matches });
    await f.ready();
    f.$('search').value = 'alpha';
    f.$('find').click();
    await tick(50);
    assert.ok(f.$('searchResults').textContent.includes('alpha-2'));
    assert.ok(!f.$('searchResults').textContent.includes(f.cfg.labels.searching));
    f.$('search').value = 'beta';
    f.$('find').click();
    await tick(50);
    assert.ok(!f.$('searchResults').textContent.includes('alpha'));
    f.dom.window.close();
    passed++;
  });

  await t.test('selected text button only explicit post valid text no autofetch probe', async () => {
    const f = makeDom({ spineCount: 3 });
    await f.ready();
    assert.strictEqual(f.$('translateSelection').hidden, true);
    f.renditionHandlers.selected.forEach((fn) => fn(null, { window: { getSelection: () => ({ toString: () => 'hello' }) } }));
    assert.strictEqual(f.$('translateSelection').hidden, false);
    f.$('translateSelection').click();
    assert.strictEqual(f.posts.length, 1);
    assert.strictEqual(f.posts[0][0].text, 'hello');
    assert.strictEqual(f.$('translateSelection').hidden, true);
    assert.ok(f.fetches.every(([u]) => !u.includes('/api/probe')));
    f.dom.window.close();
    passed++;
  });

  await t.test('changed mode preferences failure visible rollback and position retained', async () => {
    const f = makeDom({ spineCount: 3 });
    await f.ready();
    const origFetch = f.win.fetch;
    f.win.fetch = async (url, opts = {}) => {
      if (url === '/api/reader/preferences' && opts.method === 'POST') return { ok: false, status: 500 };
      return origFetch(url, opts);
    };
    f.renditionHandlers.relocated.forEach((fn) => fn({ start: { cfi: 'epubcfi(/6/1)', index: 1 } }));
    f.$('readingMode').value = 'vertical';
    await f.$('readingMode').onchange();
    assert.strictEqual(f.$('readingMode').value, 'pages');
    assert.ok(f.$('message').textContent.includes('HTTP 500'));
    f.dom.window.close();
    passed++;
  });

  await t.test('output never location write', async () => {
    const outUrl = 'http://127.0.0.1:8765/reader/index.html?kind=output&id=' + ID;
    const dom = new JSDOM(HTML, { url: outUrl, runScripts: 'outside-only' });
    const win = dom.window;
    win.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    win.HTMLDialogElement.prototype.close = function () { this.open = false; };
    win.ResizeObserver = class { observe() {} disconnect() {} };
    win.document.documentElement.style.setProperty('--color-surface','#fff');
    win.document.documentElement.style.setProperty('--color-ink','#111');
    win.ePub = () => ({
      ready: Promise.resolve(),
    open: async () => {},
    load: async () => {},
      spine: { spineItems: [{ index: 0, href: 's0.xhtml', load: async () => {}, unload: () => {}, find: () => [] }] },
      loaded: { navigation: Promise.resolve({ toc: [] }) },
      renderTo: () => ({
        hooks: { content: { register: () => {} } },
        themes: { default: () => {}, fontSize: () => {} },
        on: () => {},
        display: async () => {},
        destroy: () => {}
      }),
      destroy: () => {}
    });
    const fetches = [];
    win.fetch = async (url, opts = {}) => {
      fetches.push([url, opts]);
      if (url === '/api/reader/preferences' && !opts.method) return { ok: true, status: 200, json: async () => ({ reader: structuredClone(CFG), mode: 'pages', spread: 'auto' }) };
      if (url.startsWith('/api/reader/book')) return { ok: true, status: 200, arrayBuffer: async () => new ArrayBuffer(8) };
      return { ok: true, status: 200, json: async () => ({}) };
    };
    win.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(rootDir,'config.json'),'utf8')).ui.copy;win.eval(fs.readFileSync(path.join(rootDir,'static','app.js'),'utf8'));
    win.eval('(async()=>{\n' + prelude + '\n' + src + '\n})();');
    await tick(40);
    assert.ok(fetches.every(([u]) => !u.includes('/api/library/location')));
    dom.window.close();
    passed++;
  });

  await t.test('HTTP book error visible', async () => {
    const f = makeDom({ failBook: true });
    await f.ready();
    assert.ok(f.$('message').textContent.includes('HTTP 500'));
    f.dom.window.close();
    passed++;
  });

  await t.test('duplicate upload uses canonical book ID for progress, original document ID for content', async () => {
    const canonical='b'.repeat(32),f=makeDom({canonicalId:canonical});
    await f.ready();
    assert.ok(f.fetches.some(([u])=>u==='/api/library/book?id='+canonical));
    assert.ok(f.fetches.some(([u])=>u.includes('/api/reader/book?id='+ID)));
    f.renditionHandlers.relocated.forEach(fn=>fn({start:{cfi:'epubcfi(/6/4)',index:1}}));
    await tick(f.cfg.save_delay_ms+25);
    const post=f.fetches.find(([u,o])=>u==='/api/library/location'&&o.method==='POST');
    assert.ok(post);assert.strictEqual(JSON.parse(post[1].body).id,canonical);
    f.dom.window.close();passed++;
  });
  assert.strictEqual(passed, 11);
  console.log('epub_reader_dom: PASS 11/11');
});


test('EPUB shared progress navigates stable text locations after non-blocking index; font choice keeps rendition',async()=>{
 const f=makeDom({indexDelay:0});try{await f.ready();await tick(20);assert.equal(f.indexCalls(),1);const range=f.$('progress'),status=f.$('progressStatus');assert.equal(range.disabled,false);assert.equal(range.max,String(CFG.navigation.progress_steps));assert.equal(range.value,'500');assert.equal(status.textContent,'50%');assert.equal(status.tagName,'BUTTON');
 const text=range.getAttribute('aria-valuetext');assert.ok(text.includes(CFG.labels.section));assert.ok(text.includes(CFG.labels.page+' 2'),'the page inside the chapter is the slider detail');assert.equal(f.$('pages').textContent,'/ 3');
 const renders=f.renderCount();f.$('zoom').value='24';f.$('zoom').dispatchEvent(new f.win.Event('change'));assert.equal(f.getFont(),'24px');assert.equal(f.renderCount(),renders);
 range.value=CFG.navigation.progress_steps;range.dispatchEvent(new f.win.Event('change'));await tick(15);assert.equal(f.displayCalls.at(-1),'epubcfi(/6/2)');assert.equal(f.renderCount(),renders);
 }finally{f.dom.window.close();}
});

test('empty EPUB text index leaves the slider on chapters: enabled, one step per chapter, scrubbing opens the chapter, the book stays open',async()=>{
 const f=makeDom({indexDelay:0,emptyIndex:true,spineCount:3});try{await f.ready();await tick(15);const range=f.$('progress'),status=f.$('progressStatus');
  assert.equal(range.disabled,false,'without an index the slider walks chapters instead of going dead');assert.equal(range.min,'0');assert.equal(range.max,'2');assert.equal(range.value,'0');assert.equal(f.indexCalls(),1);
  assert.equal(status.textContent,'0%');status.click();assert.equal(status.textContent,'§1 · 2 / 9','only the views that exist without an index are offered: percent and chapter');status.click();assert.equal(status.textContent,'0%');
  range.value=2;range.dispatchEvent(new f.win.Event('change'));await tick(15);assert.equal(f.displayCalls.at(-1),'section2.xhtml');assert.equal(range.value,'2','the thumb follows the chapter it opened');assert.equal(status.textContent,'67%');
  assert.equal(f.$('message').textContent,'');
 }finally{f.dom.window.close();}
 const one=makeDom({indexDelay:0,emptyIndex:true,spineCount:1});try{await one.ready();await tick(15);assert.equal(one.$('progress').disabled,true,'a single chapter has nowhere to scrub to');assert.equal(one.$('progress').max,'1');}finally{one.dom.window.close();}
});

test('a table or a wide block stays inside its column, so it cannot cover the text of the next page',async()=>{
 const f=makeDom();try{await f.ready();const rules=f.themeRules();assert.equal(rules['body *']['max-width'],'100%');assert.equal(rules['table img']['max-width'],'100%!important');assert.equal(rules.pre['white-space'],'pre-wrap');}finally{f.dom.window.close();}
});
test('EPUB restores saved text size and reset does not rebuild rendition',async()=>{
 const f=makeDom({appearance:{font_size:26}});try{await f.ready();assert.equal(f.getFont(),'26px');assert.equal(f.$('zoom').value,'26');const renders=f.renderCount();f.$('resetAppearance').click();assert.equal(f.getFont(),CFG.epub.font_default+'px');assert.equal(f.renderCount(),renders);f.win.dispatchEvent(new f.win.Event('pagehide'));await tick();const post=f.fetches.filter(([u,o])=>u.startsWith('/api/reader/state')&&o.body).at(-1);assert.ok(post);assert.equal(JSON.parse(post[1].body).changes.font_size,null);}finally{f.dom.window.close();}
});

test('paper preview reflows EPUB at the saved CFI and keeps navigation buttons usable',async()=>{
 const target='epubcfi(/6/2)',f=makeDom({locationValue:target});try{
  await f.ready();f.renditionHandlers.relocated.forEach(fn=>fn({start:{cfi:target,index:1}}));f.$('readingSurface').getBoundingClientRect=()=>({width:390,height:740});const initial=f.renderCount();
  f.$('paperFormat').value='a4';f.$('paperFormat').dispatchEvent(new f.win.Event('change'));await tick(15);
  assert.ok(f.renderCount()>initial);assert.equal(f.displayCalls.at(-1),target);assert.equal(f.$('viewerContainer').dataset.paper,'a4');assert.ok(parseFloat(f.getFont())<CFG.epub.font_default);assert.equal(f.$('paperFormat').options.length,CFG.paper.formats.length);
  const old=f.displayCalls.length;f.$('next').click();f.$('previous').click();assert.ok(f.displayCalls.length>=old);
  f.win.dispatchEvent(new f.win.Event('pagehide'));await tick();const post=f.fetches.filter(([url,o])=>url.startsWith('/api/reader/state')&&o.body).at(-1);assert.equal(JSON.parse(post[1].body).changes.paper,'a4');
 }finally{f.dom.window.close();}
});

test('spread divider follows actual EPUB layout and ignores events from destroyed renditions',async()=>{
 const f=makeDom();try{
  await f.ready();const old=f.renditionHandlers.layout[0];old({divisor:2});assert.equal(f.$('viewerContainer').dataset.columns,'2');old({divisor:1});assert.equal(f.$('viewerContainer').dataset.columns,'1');
  f.$('readingMode').value='vertical';f.$('readingMode').dispatchEvent(new f.win.Event('change'));await tick(20);assert.equal(f.$('viewerContainer').dataset.columns,undefined);old({divisor:2});assert.equal(f.$('viewerContainer').dataset.columns,undefined);f.renditionHandlers.layout.at(-1)({divisor:1});assert.equal(f.$('viewerContainer').dataset.columns,'1');
 }finally{f.dom.window.close();}
});

test('EPUB overview identifies sections and loads a temporary document without changing active content',async()=>{
 const f=makeDom();try{
  await f.ready();assert.equal(f.capabilities.length,1);const cap=f.capabilities[0];assert.equal(cap.unit,'section');assert.equal(cap.total,3);const calls=[];f.bookMock.load=async path=>{calls.push(path);return new f.win.DOMParser().parseFromString('<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><p> English   Русский </p></body></html>','application/xhtml+xml');};
  const renders=f.renderCount(),displays=f.displayCalls.length,data=await cap.preview(2,new f.win.AbortController().signal,144);assert.equal(data.text,'English Русский');assert.deepEqual(calls,['section2.xhtml']);assert.equal(f.renderCount(),renders);assert.equal(f.displayCalls.length,displays);assert.ok(data.caption.includes(f.cfg.labels.section));
  await cap.navigate(2);assert.equal(f.displayCalls.at(-1),'section2.xhtml');await assert.rejects(cap.navigate(3));await assert.rejects(cap.preview(3,new f.win.AbortController().signal,144));const cancelled=new f.win.AbortController();cancelled.abort();await assert.rejects(cap.preview(0,cancelled.signal,144),e=>e.name==='AbortError');
 }finally{f.dom.window.close();}
});

test('EPUB overview offers the pages of the text index once it is ready, and chapters before that',async()=>{
 const f=makeDom({indexDelay:0});try{
  await f.ready();await tick(20);const cap=f.capabilities[0];assert.equal(cap.unit,'page');assert.equal(cap.total,6);
  const doc=new f.win.DOMParser().parseFromString('<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><p>Skip this.</p><p>Start <b>of the</b> page</p><p>and the next line</p></body></html>','application/xhtml+xml'),loads=[];
  f.bookMock.locations.cfiFromLocation=n=>n<6?'epubcfi(/6/'+n+')':-1;f.bookMock.locations.locationFromCfi=()=>4;f.bookMock.spine.get=()=>({url:'section1.xhtml'});f.bookMock.load=async path=>{loads.push(path);return doc;};
  f.win.ePub.CFI=class{toRange(d){const r=d.createRange(),text=d.querySelectorAll('p')[1].firstChild;r.setStart(text,0);r.collapse(true);return r;}};
  const signal=new f.win.AbortController().signal,data=await cap.preview(2,signal,144);assert.equal(data.text,'Start of the page and the next line');assert.ok(data.caption.includes(CFG.labels.page));assert.ok(data.caption.includes('6'));
  await cap.preview(3,signal,144);assert.deepEqual(loads,['section1.xhtml'],'neighbouring pages share the opened chapter');
  f.win.ePub.CFI=class{toRange(d){const r=d.createRange();r.setStart(d.querySelectorAll('p')[1].firstChild,2);r.collapse(true);return r;}};
  assert.equal((await cap.preview(2,signal,144)).text,'of the page and the next line','a cut inside a word starts at the next whole one');
  await cap.navigate(4);assert.equal(f.displayCalls.at(-1),'epubcfi(/6/4)');await assert.rejects(cap.navigate(6));await assert.rejects(cap.preview(6,signal,144));
 }finally{f.dom.window.close();}
});

test('failed preference rollback awaits the actual queued rendition without losing position',async()=>{
 const f=makeDom({locationValue:'epubcfi(/6/2)'});try{
  await f.ready();let release;f.setDisplayGate(new Promise(r=>{release=r;}));const native=f.win.fetch;f.win.fetch=async(url,options={})=>url==='/api/reader/preferences'&&options.method==='POST'?{ok:false,status:500}:native(url,options);
  const initial=f.renderCount();f.$('readingMode').value='vertical';let finished=false;const work=f.$('readingMode').onchange().then(()=>{finished=true;});await tick();assert.equal(finished,false);release();await work;assert.equal(f.$('readingMode').value,'pages');assert.equal(f.renderCount(),initial+2);assert.equal(f.displayCalls.at(-1),'epubcfi(/6/2)');assert.ok(f.$('message').textContent.includes('HTTP 500'));
 }finally{f.dom.window.close();}
});

test('closing EPUB during a rebuild cancels pending UI work and transient position announcements',async()=>{
 const f=makeDom();try{
  await f.ready();let release;f.setDisplayGate(new Promise(r=>{release=r;}));const locations=[];f.win.addEventListener(f.win.BookBridge.events.location,e=>locations.push(e.detail));f.$('readingMode').value='vertical';const work=f.$('readingMode').onchange();await tick();const renders=f.renderCount();f.win.dispatchEvent(new f.win.Event('pagehide'));release();await work;await tick();assert.equal(f.renderCount(),renders);assert.equal(locations.length,0);
 }finally{f.dom.window.close();}
});

const state=f=>f.fetches.filter(([u,o])=>u.startsWith('/api/reader/state')&&o.body).map(([,o])=>JSON.parse(o.body)),flush=async f=>{f.win.dispatchEvent(new f.win.Event('pagehide'));await tick();};
const wheel=(f,init,target=f.$('readingSurface'))=>{const e=new f.win.WheelEvent('wheel',{bubbles:true,cancelable:true,clientX:640,clientY:360,...init});target.dispatchEvent(e);return e;};
const near=(a,b)=>Math.abs(a-b)<1e-9,BOX={width:1280,height:720};

test('EPUB offers percent, screen, book and chapter progress views when the document can tell them',async()=>{
 // Three locations in the first chapter and nine screen pages there: the screen is a third of a chapter, so 18 screens in a 6-location book.
 const f=makeDom({indexDelay:0,pageList:{pages:[1,2,3],lastPage:310},sectionCfis:['epubcfi(/6/0)','epubcfi(/6/0)','epubcfi(/6/0)']});try{
  await f.ready();await tick(20);const status=f.$('progressStatus'),cycle=()=>{const seen=[];for(let i=0;i<3;i++){seen.push(status.textContent);status.click();}return seen;};
  assert.deepEqual(cycle(),['50%','≈ 9 / 18','§1 · 2 / 9'],'no printed page numbers yet: percent, screen and chapter');
  f.renditionHandlers.relocated.forEach(fn=>fn({start:{cfi:'epubcfi(/6/0)',index:0,page:12,displayed:{page:3,total:8}}}));
  const seen=[];for(let i=0;i<5;i++){seen.push([status.textContent,status.title]);status.click();}
  assert.deepEqual(seen.map(r=>r[0]),['50%','≈ 9 / 18','12 / 310','§1 · 3 / 8','50%'],'the screen estimate keeps the longest chapter seen so far');assert.deepEqual(seen.slice(0,4).map(r=>r[1]),CFG.progress_views.map(r=>r.label));
  assert.equal(f.win.localStorage.getItem('bookbridge-progress-view'),'screen','the choice is remembered');
 }finally{f.dom.window.close();}
 const few=makeDom({indexDelay:0,sectionCfis:['epubcfi(/6/0)','epubcfi(/6/0)']});try{await few.ready();await tick(20);const status=few.$('progressStatus');status.click();assert.equal(status.textContent,'§1 · 2 / 9','a chapter with too few locations cannot size a screen');status.click();assert.equal(status.textContent,'50%');}finally{few.dom.window.close();}
});

test('EPUB scrub preview draws the target page in one reusable hidden rendition and leaves the open book alone',async()=>{
 const f=makeDom({indexDelay:0,previewDelay:0});try{
  await f.ready();await tick(20);const pane=f.$('viewerContainer'),inner=f.$('viewer'),host=f.$('progressPreview').querySelector('div'),caption=f.$('progressPreview').querySelector('output'),range=f.$('progress');
  for(const [el,v] of [[pane,{offsetWidth:800,offsetHeight:600}],[inner,{offsetLeft:50,offsetTop:40,offsetWidth:700,offsetHeight:500}]])for(const [k,x] of Object.entries(v))Object.defineProperty(el,k,{value:x,configurable:true});
  const scrub=async n=>{range.value=n;range.dispatchEvent(new f.win.Event('input'));await tick(40);},base=f.renderCount();
  await scrub(250);const [target,opts]=f.renderOptions.at(-1),sheet=host.querySelector('.reader-preview-sheet');
  assert.equal(f.renderCount(),base+1);assert.ok(sheet,'the rendition lives in a sheet inside the preview box');assert.deepEqual({...opts},{manager:'default',flow:'paginated',width:700,height:500,spread:'none',minSpreadWidth:0,allowScriptedContent:false,allowPopups:false});
  assert.equal(target.style.left,'50px');assert.equal(target.style.top,'40px');assert.equal(sheet.style.width,'800px');assert.equal(sheet.style.transform,'scale(0.25)');assert.equal(host.style.width,'200px');assert.equal(host.style.height,'150px');
  assert.equal(f.displayCalls.at(-1),'epubcfi(/6/1)');assert.equal(caption.textContent,'25%');assert.equal(f.$('progressPreview').hasAttribute('data-open'),true);
  await scrub(750);assert.equal(f.renderCount(),base+1,'the same layout reuses the hidden rendition');assert.equal(host.querySelector('.reader-preview-sheet'),sheet);assert.equal(f.displayCalls.at(-1),'epubcfi(/6/2)');assert.equal(caption.textContent,'75%');
  f.$('zoom').value='24';f.$('zoom').dispatchEvent(new f.win.Event('change'));await scrub(100);assert.equal(f.renderCount(),base+2,'a different text size needs a new preview rendition');
  range.dispatchEvent(new f.win.Event('change'));await tick(40);assert.equal(f.renderCount(),base+2,'committing the move navigates the main rendition and builds nothing');
 }finally{f.dom.window.close();}
 const chapters=makeDom({indexDelay:0,emptyIndex:true,previewDelay:0});try{
  await chapters.ready();await tick(15);for(const [el,v] of [[chapters.$('viewerContainer'),{offsetWidth:800,offsetHeight:600}],[chapters.$('viewer'),{offsetWidth:700,offsetHeight:500}]])for(const [k,x] of Object.entries(v))Object.defineProperty(el,k,{value:x,configurable:true});
  const range=chapters.$('progress');range.value=1;range.dispatchEvent(new chapters.win.Event('input'));await tick(40);assert.equal(chapters.displayCalls.at(-1),'section1.xhtml');assert.equal(chapters.$('progressPreview').querySelector('output').textContent,CFG.labels.position.replace('{unit}',CFG.labels.section).replace('{current}',2).replace('{total}',3),'without an index the preview names the chapter');
 }finally{chapters.dom.window.close();}
});

test('EPUB hands the paper to the rendition: a ratio sheet fixes spread to its columns, screen keeps the configured breakpoint',async()=>{
 const run=async(opts,pick=f=>f.renderOptions[0][1])=>{const f=makeDom(opts);try{await f.ready();return {o:{...pick(f)},paper:f.pane.dataset.paper};}finally{f.dom.window.close();}};
 let r=await run({bounds:BOX});assert.equal(r.paper,'book');assert.equal(r.o.spread,'always');assert.equal(r.o.minSpreadWidth,0,'the sheet decides the columns, not the window width');
 r=await run({bounds:{width:390,height:740}});assert.equal(r.o.spread,'none','a phone-sized sheet is one compact column');assert.equal(r.o.minSpreadWidth,0);
 r=await run({bounds:BOX,appearance:{paper:'screen'}});assert.equal(r.paper,'screen');assert.equal(r.o.spread,'auto');assert.equal(r.o.minSpreadWidth,CFG.spread_min_width);
 r=await run({bounds:BOX,appearance:{paper:'screen'},innerWidth:CFG.spread_min_width-1});assert.equal(r.o.spread,'none');assert.equal(r.o.minSpreadWidth,CFG.spread_min_width);
 r=await run({bounds:BOX,appearance:{paper:'a4'}});assert.equal(r.paper,'a4');assert.equal(r.o.minSpreadWidth,0);assert.equal(r.o.spread,'always');
});

test('fixed-layout EPUB has no book sheet: only physical formats, a saved book falls back to screen and chapter styles skip backdrops',async()=>{
 const physical=CFG.paper.formats.filter(p=>!p.ratio).map(p=>p.id),reflowable=makeDom({bounds:BOX,previewDelay:0}),fixed=makeDom({bounds:BOX,layout:'pre-paginated',previewDelay:0});try{
  await reflowable.ready();await fixed.ready();const options=f=>[...f.$('paperFormat').options].map(o=>o.value);
  assert.deepEqual(options(reflowable),CFG.paper.formats.map(p=>p.id));assert.deepEqual(options(fixed),physical);assert.ok(!options(fixed).includes('book'));
  assert.equal(fixed.$('paperFormat').value,'screen');assert.equal(fixed.pane.dataset.paper,'screen');assert.equal(fixed.renderOptions[0][1].minSpreadWidth,CFG.spread_min_width);
  // A picture set behind text is lifted only in reflowable books; a fixed page is drawn as the publisher placed it.
  const content=f=>{const d=f.doc.createElement('div');d.style.backgroundImage='url(page.png)';d.textContent='text';f.doc.body.append(d);f.win.Image.prototype.decode=async()=>{};return d;};
  const a=content(reflowable),b=content(fixed);await reflowable.contentHooks[0]({window:reflowable.win,document:reflowable.doc,on:()=>{},sectionIndex:0});const result=fixed.contentHooks[0]({window:fixed.win,document:fixed.doc,on:()=>{},sectionIndex:0});
  assert.equal(a.classList.contains('reader-backdrop'),true);assert.equal(result,undefined);assert.equal(b.classList.contains('reader-backdrop'),false);
  // The scrubber's hidden rendition gets the same chapter styling and the same rule.
  const peek=async f=>{const seen=[];f.win.addEventListener(f.win.BookBridge.events.contentStyle,e=>seen.push(e.detail));for(const [el,v] of [[f.$('viewerContainer'),{offsetWidth:800,offsetHeight:600}],[f.$('viewer'),{offsetWidth:700,offsetHeight:500}]])for(const [k,x] of Object.entries(v))Object.defineProperty(el,k,{value:x,configurable:true});
   const before=f.contentHooks.length,range=f.$('progress');range.value=1;range.dispatchEvent(new f.win.Event('input'));await tick(40);assert.equal(f.contentHooks.length,before+1,'the preview rendition registers its own content hook');
   const result=f.contentHooks.at(-1)({document:f.doc});return {seen,result};};
  const [pa,pb]=[await peek(reflowable),await peek(fixed)];assert.equal(pa.seen.at(-1).root,reflowable.doc.body);assert.equal(pa.seen.at(-1).fixed,false);assert.equal(typeof pa.result?.then,'function');
  assert.equal(pb.seen.at(-1).fixed,true);assert.equal(pb.result,undefined,'no backdrop lifting in the preview of a fixed page either');
 }finally{reflowable.dom.window.close();fixed.dom.window.close();}
});

test('EPUB wheel zoom scales the sheet around the cursor without reflowing, flags touch panning, clamps, saves the settled value and resets from the HUD',async()=>{
 const f=makeDom({bounds:BOX,settleMs:20,saveDelay:20});try{
  await f.ready();const pane=f.pane,hud=f.$('zoomHud'),css=n=>parseFloat(pane.style.getPropertyValue(n)),Z=f.cfg.zoom,page={document:{documentElement:{style:{}}}},renders=f.renderCount();f.contentsList.push(page);
  assert.equal(css('--paper-zoom'),1);assert.equal(pane.dataset.zoomed,'false');assert.equal(hud.hidden,true);
  const before=pane.getBoundingClientRect(),fx=(640-before.left)/before.width,fy=(360-before.top)/before.height,z=Math.exp(200*Z.wheel_speed);
  const e=wheel(f,{deltaY:-200,ctrlKey:true});assert.equal(e.defaultPrevented,true);assert.ok(near(css('--paper-zoom'),z));assert.equal(pane.dataset.zoomed,'true');assert.equal(page.document.documentElement.style.touchAction,'pan-x pan-y','a zoomed page pans in both directions');
  const after=pane.getBoundingClientRect();assert.ok(Math.abs(after.left+fx*after.width-640)<1e-6&&Math.abs(after.top+fy*after.height-360)<1e-6,'the point under the cursor stays put');
  assert.equal(hud.hidden,false);assert.equal(hud.textContent,Math.round(z*100)+'%');assert.equal(f.renderCount(),renders,'zoom is a scale of the laid-out sheet, never a re-layout');
  await tick(120);assert.equal(state(f).at(-1).changes.zoom,Math.round(z*100)/100,'only the settled value is written');assert.equal(state(f).filter(b=>b.changes.zoom!==null).length,1);
  assert.equal(wheel(f,{deltaY:100}).defaultPrevented,true,'a plain wheel zooms the one-page view');assert.ok(css('--paper-zoom')<z);
  wheel(f,{deltaY:-1e6,ctrlKey:true});assert.equal(css('--paper-zoom'),Z.max);wheel(f,{deltaY:1e6,ctrlKey:true});assert.equal(css('--paper-zoom'),Z.min);assert.equal(pane.dataset.zoomed,'false','zoomed out is not zoomed in');assert.equal(page.document.documentElement.style.touchAction,'pan-y');
  wheel(f,{deltaY:-800,ctrlKey:true});assert.ok(css('--paper-zoom')>1);f.$('readingMode').value='vertical';f.$('readingMode').dispatchEvent(new f.win.Event('change'));await tick(30);const kept=css('--paper-zoom');
  assert.equal(wheel(f,{deltaY:100}).defaultPrevented,false,'a plain wheel scrolls a continuous column');assert.equal(css('--paper-zoom'),kept);
  await tick(60);assert.equal(page.document.documentElement.style.touchAction,'pan-x pan-y');hud.click();assert.equal(css('--paper-zoom'),1);assert.equal(pane.dataset.zoomed,'false');assert.equal(page.document.documentElement.style.touchAction,'pan-y','back to one-finger page turning');await tick(120);assert.equal(state(f).at(-1).changes.zoom,null);
 }finally{f.dom.window.close();}
});

test('EPUB wheel inside a chapter document is mapped through its frame; a screen sheet and a plain wheel on it do not zoom',async()=>{
 const f=makeDom({bounds:BOX});try{
  await f.ready();const frame={offsetWidth:400,getBoundingClientRect:()=>({left:100,top:50,width:800,height:600})},css=n=>parseFloat(f.pane.style.getPropertyValue(n)),doc=f.doc,unbound=[];
  f.contentHooks[0]({window:{frameElement:frame,addEventListener(){},removeEventListener(){},getSelection:()=>({toString:()=>''})},document:doc,on:(ev,fn)=>unbound.push(fn),sectionIndex:0});
  const before=f.pane.getBoundingClientRect();wheel(f,{deltaY:-200,ctrlKey:true,clientX:100,clientY:60},doc);
  const z=Math.exp(200*f.cfg.zoom.wheel_speed),after=f.pane.getBoundingClientRect(),x=100+100*2,y=50+60*2;assert.ok(near(css('--paper-zoom'),z));assert.ok(Math.abs((after.left+(x-before.left)/before.width*after.width)-x)<1e-6,'frame scale 2 puts the cursor at 300,170 on the page');
  unbound.at(-1)();assert.equal(wheel(f,{deltaY:-200,ctrlKey:true},doc).defaultPrevented,false,'a closed chapter no longer reacts');
 }finally{f.dom.window.close();}
 const screen=makeDom({bounds:BOX,appearance:{paper:'screen'}});try{
  await screen.ready();wheel(screen,{deltaY:-200,ctrlKey:true});assert.equal(screen.pane.style.getPropertyValue('--paper-zoom'),'');assert.equal(screen.pane.dataset.zoomed,'false','the screen layout has no sheet to scale');
 }finally{screen.dom.window.close();}
 const column=makeDom({bounds:BOX,appearance:{paper:'screen'}});column.doc.documentElement.dataset.readerMeasure='30';try{
  await column.ready();assert.equal(column.pane.dataset.measure,'true');wheel(column,{deltaY:-200,ctrlKey:true});assert.ok(near(parseFloat(column.pane.style.getPropertyValue('--paper-zoom')),Math.exp(200*column.cfg.zoom.wheel_speed)),'a narrowed text column is a sheet');
 }finally{column.dom.window.close();}
});

test('EPUB restores a saved zoom and reset-view returns text size, sheet and zoom together, including the zoomed state',async()=>{
 const f=makeDom({bounds:BOX,appearance:{font_size:26,zoom:1.5}});try{
  await f.ready();const css=n=>parseFloat(f.pane.style.getPropertyValue(n)),page=f.doc.documentElement;
  assert.equal(css('--paper-zoom'),1.5);assert.equal(f.pane.dataset.zoomed,'true');assert.equal(f.getFont(),'26px');f.contentHooks[0]({window:f.win,document:f.doc,on:()=>{},sectionIndex:0});assert.equal(page.style.touchAction,'pan-x pan-y','a chapter opened while zoomed starts with two-way panning');
  const renders=f.renderCount();f.contentsList.push({document:f.doc});f.$('resetAppearance').click();
  assert.equal(f.getFont(),CFG.epub.font_default+'px');assert.equal(css('--paper-zoom'),1);assert.equal(f.pane.dataset.zoomed,'false');assert.equal(page.style.touchAction,'pan-y');assert.equal(f.renderCount(),renders);
  await flush(f);const changes=state(f).at(-1).changes;assert.equal(changes.zoom,null);assert.equal(changes.font_size,null);
 }finally{f.dom.window.close();}
});
