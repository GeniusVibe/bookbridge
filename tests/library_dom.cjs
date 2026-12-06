// tests/library_dom.cjs — DOM-тесты createLibrary (static/library.mjs), Node 22 + jsdom
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
let JSDOM;
try { JSDOM = require('jsdom').JSDOM; }
catch { JSDOM = require(process.env.BOOKBRIDGE_TEST_MODULES || path.resolve(__dirname, '..', '..', '..', 'work', 'ui-test-tooling', 'node_modules', 'jsdom')).JSDOM; }

const rootDir = path.join(__dirname, '..');
const config = JSON.parse(fs.readFileSync(path.join(rootDir, 'config.json'), 'utf8'));
const source = fs.readFileSync(path.join(rootDir, 'static', 'library.mjs'), 'utf8');
const html = fs.readFileSync(path.join(rootDir,'static',JSON.parse(fs.readFileSync(path.join(rootDir,'config.json'),'utf8')).plugins.builtins.find(p=>p.id==='workspace').template), 'utf8');
const lib = config.ui.library;

async function importModule() {
  return import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
}

function makeDom() {
  const dom = new JSDOM(html, {runScripts:'outside-only'});
  dom.window.eval(fs.readFileSync(path.join(rootDir, 'static/app.js'), 'utf8'));dom.window.BookBridgeUI = JSON.parse(fs.readFileSync(path.join(rootDir, 'config.json'), 'utf8')).ui.copy;
  const document = dom.window.document;
  const node = (tag, text, cls) => {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  return { dom, document, node, root: document.querySelector('section.history') };
}

let createLibrary;

test('unchanged library refresh retains focused cards and skips loading-text flicker',async()=>{
 const {createLibrary}=await importModule(),ctx=makeDom();let release,hold=false;
 const books=[{id:'stable',title:'Stable book',format:'epub',position:0}];
 const instance=createLibrary({root:ctx.root,node:ctx.node,config:()=>lib,open:async()=>{},saveView:async()=>{},onError:e=>{throw Error(e);},api:async()=>hold?new Promise(r=>{release=()=>r({books});}):({books})});
 try{
  await instance.load();const card=ctx.document.querySelector('.library-book'),button=card;button.focus();const status=ctx.document.getElementById('libraryStatus').textContent;
  hold=true;const pending=instance.load();assert.equal(ctx.document.getElementById('libraryStatus').textContent,status);release();await pending;
  assert.equal(ctx.document.querySelector('.library-book'),card);assert.equal(ctx.document.activeElement,button);
 }finally{ctx.dom.window.close();}
});

function fixture(ctx, { api, open, ui, saveView: saveOpt } = {}) {
  const calls = { queries: [], errors: [], opened: [], savedViews: [] };
  const cfgUi = Object.assign(structuredClone(lib), { search_delay_ms: 1 }, ui || {});
  cfgUi.view = 'tiles'; // force tiles regardless of user-saved mode
  const saveView = saveOpt
    ? async (view) => { calls.savedViews.push(view); await saveOpt(view, cfgUi); }
    : async (view) => { calls.savedViews.push(view); cfgUi.view = view; };
  const inst = createLibrary({
    root: ctx.root,
    api: (url, body) => { calls.queries.push(url); return api(url, body); },
    node: ctx.node,
    config: () => cfgUi,
    open: async (book) => {
      if (open) await open(book);
      calls.opened.push(book.id);
    },
    saveView,
    onError: (msg) => { calls.errors.push(String(msg)); },
  });
  return { inst, calls, cfgUi };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const res = (books) => async () => ({ books });
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));

test('library DOM controller', async (t) => {
  ({ createLibrary } = await importModule());
  let passed = 0;

  await t.test('renders count and resume/open buttons', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, { api: res([{ id: 'a1', title: 'Т1', format: 'pdf', pages: 10, position: 5 }, { id: 'a2', name: 'Т2', format: 'epub', pages: 0, position: 0 }]) });
    try {
      await f.inst.load();
      const cards = ctx.document.querySelectorAll('.library-book');
      assert.strictEqual(cards.length, 2);
      assert.strictEqual(ctx.document.getElementById('libraryStatus').textContent, lib.count + ': 2');
      assert.strictEqual(cards[0].querySelector('.library-book-open').textContent, lib.resume);
      assert.strictEqual(cards[1].querySelector('.library-book-open').textContent, lib.open);
      assert.strictEqual(cards[1].querySelector('.library-book-title').textContent, 'Т2');
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('malicious title stays plain text (no img HTML)', async () => {
    const ctx = makeDom();
    const evil = '<img src=x onerror="alert(1)">';
    const f = fixture(ctx, { api: res([{ id: 'e1', title: evil, position: 0 }]) });
    try {
      await f.inst.load();
      const h = ctx.document.querySelector('.library-book-title');
      assert.strictEqual(h.textContent, evil);
      assert.strictEqual(h.querySelector('img'), null);
      assert.strictEqual(ctx.document.querySelector('.library-cover-placeholder').dataset.title, evil);
      assert.strictEqual(ctx.document.querySelector('.library-book-cover').getAttribute('aria-hidden'), 'true');
      assert.strictEqual(ctx.document.querySelectorAll('#libraryList img').length, 0);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('library load preserves the shared copy binding', async () => {
    const ctx = makeDom();
    ctx.document.getElementById('libraryTitle').textContent = 'Моя полка';
    const f = fixture(ctx, { api: res([]) });
    try {
      await f.inst.load();
      assert.strictEqual(ctx.document.getElementById('libraryTitle').textContent, 'Моя полка');
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('search query is URL-encoded', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, { api: res([]) });
    try {
      const input = ctx.document.getElementById('librarySearch');
      input.value = "O'Hara 100%; DROP TABLE books --";
      input.dispatchEvent(new ctx.dom.window.Event('input'));
      await tick();
      const q = f.calls.queries[0];
      assert.ok(q.startsWith('/api/library?q='));
      assert.strictEqual(decodeURIComponent(q.slice('/api/library?q='.length)), input.value);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('stale loads ignored: older success/error dropped, latest retained', async () => {
    const ctx = makeDom();
    const d1 = deferred(), d2 = deferred(), d3 = deferred(), d4 = deferred();
    const ds = [d1, d2, d3, d4];
    const f = fixture(ctx, { api: () => ds.shift().promise });
    try {
      const l1 = f.inst.load();
      const l2 = f.inst.load();
      d2.resolve({ books: [{ id: 'new', title: 'Новая', position: 0 }] });
      await l2;
      d1.resolve({ books: [{ id: 'old', title: 'Старая', position: 0 }] });
      await l1;
      assert.strictEqual(ctx.document.querySelector('.library-book-title').textContent, 'Новая');
      const errs = f.calls.errors.length;
      const l3 = f.inst.load();
      const l4 = f.inst.load();
      d3.reject(new Error('старый сбой'));
      await l3.catch(() => {});
      d4.resolve({ books: [] });
      await l4;
      assert.strictEqual(f.calls.errors.length, errs);
      assert.strictEqual(ctx.document.getElementById('libraryStatus').textContent, lib.empty);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('empty array shows empty state', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, { api: res([]) });
    try {
      await f.inst.load();
      assert.strictEqual(ctx.document.getElementById('libraryStatus').textContent, lib.empty);
      assert.strictEqual(ctx.document.querySelectorAll('.library-book').length, 0);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('malformed/non-array response -> onError non-blank string', async () => {
    for (const bad of [{}, { books: 'nope' }, null]) {
      const ctx = makeDom();
      const f = fixture(ctx, { api: async () => bad });
      try {
        await f.inst.load();
        assert.strictEqual(f.calls.errors.length, 1);
        assert.ok(f.calls.errors[0].length > 0);
      } finally { ctx.dom.window.close(); }
    }
    passed++;
  });

  await t.test('failed open re-enables button + onError; successful open passes id', async () => {
    const ctx = makeDom();
    let fail = true;
    const f = fixture(ctx, { api: res([{ id: 'x', title: 'X', position: 0 }]), open: async () => { if (fail) throw new Error('open failed'); } });
    try {
      await f.inst.load();
      const btn = ctx.document.querySelector('.library-book');
      btn.click();
      await tick();
      assert.strictEqual(f.calls.errors.pop(), 'open failed');
      assert.deepStrictEqual(f.calls.opened, []);
      assert.strictEqual(btn.disabled, false);
      fail = false;
      btn.click();
      await tick();
      assert.deepStrictEqual(f.calls.opened, ['x']);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('debounced input sends actual typed query (1ms fixture delay)', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, { api: res([{ id: 'q', title: 'Q', position: 0 }]) });
    try {
      const input = ctx.document.getElementById('librarySearch');
      input.value = 'Гарри Поттер';
      input.dispatchEvent(new ctx.dom.window.Event('input'));
      assert.strictEqual(f.calls.queries.length, 0);
      await tick();
      assert.strictEqual(f.calls.queries.length, 1);
      assert.strictEqual(decodeURIComponent(f.calls.queries[0].split('=')[1]), 'Гарри Поттер');
      assert.strictEqual(ctx.document.getElementById('libraryStatus').textContent, lib.count + ': 1');
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('view click switches to list without refetch or card rerender', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, { api: res([{ id: 'a1', title: 'Т1', format: 'pdf', position: 0 }]) });
    try {
      await f.inst.load();
      const card = ctx.document.querySelector('.library-book');
      const listBtn = ctx.document.getElementById('libraryView-list');
      assert.strictEqual(listBtn.getAttribute('aria-pressed'), 'false');
      assert.strictEqual(ctx.document.getElementById('libraryView-tiles').getAttribute('aria-pressed'), 'true');
      listBtn.click();
      await tick();
      assert.deepStrictEqual(f.calls.savedViews, ['list']);
      assert.strictEqual(f.calls.queries.length, 1); // no extra query on view switch
      assert.strictEqual(ctx.document.querySelectorAll('#libraryList').length, 1);
      assert.strictEqual(ctx.document.getElementById('libraryList').dataset.view, f.cfgUi.view);
      assert.strictEqual(ctx.document.querySelector('.library-book'), card); // same card node
      assert.strictEqual(listBtn.getAttribute('aria-pressed'), 'true');
      assert.strictEqual(ctx.document.getElementById('libraryView-tiles').getAttribute('aria-pressed'), 'false');
      await f.inst.load(); // repeated load: no control node / listener duplicates
      assert.strictEqual(f.calls.queries.length, 2);
      assert.strictEqual(ctx.document.querySelectorAll('.library-view-button').length, 2);
      assert.strictEqual(ctx.document.querySelectorAll('#libraryList .library-book').length, 1);
      ctx.document.getElementById('libraryView-tiles').click();
      await tick();
      assert.deepStrictEqual(f.calls.savedViews, ['list', 'tiles']); // exactly one listener per button
      assert.strictEqual(ctx.document.querySelectorAll('.library-view-button').length, 2);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('failing saveView keeps tiles view, re-enables buttons, keeps cards', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, {
      api: res([{ id: 'a1', title: 'Т1', format: 'pdf', position: 0 }]),
      saveView: async () => { throw new Error('save failed'); },
    });
    try {
      await f.inst.load();
      const card = ctx.document.querySelector('.library-book');
      const listBtn = ctx.document.getElementById('libraryView-list');
      listBtn.click();
      await tick();
      assert.strictEqual(f.calls.errors.pop(), 'save failed');
      assert.strictEqual(ctx.document.getElementById('libraryList').dataset.view, 'tiles');
      assert.strictEqual(listBtn.disabled, false);
      assert.strictEqual(ctx.document.getElementById('libraryView-tiles').disabled, false);
      assert.strictEqual(ctx.document.querySelector('.library-book'), card);
      assert.strictEqual(listBtn.getAttribute('aria-pressed'), 'false');
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('pending saveView disables both buttons; resolve applies view', async () => {
    const ctx = makeDom();
    const d = deferred();
    const f = fixture(ctx, {
      api: res([{ id: 'a1', title: 'Т1', position: 0 }]),
      saveView: async (view, ui) => { await d.promise; ui.view = view; },
    });
    try {
      await f.inst.load();
      const tilesBtn = ctx.document.getElementById('libraryView-tiles');
      const listBtn = ctx.document.getElementById('libraryView-list');
      listBtn.click();
      await tick();
      assert.strictEqual(listBtn.disabled, true);
      assert.strictEqual(tilesBtn.disabled, true);
      assert.deepStrictEqual(f.calls.savedViews, ['list']);
      listBtn.click(); // programmatic second click ignored while busy
      await tick();
      assert.deepStrictEqual(f.calls.savedViews, ['list']);
      await f.inst.load(); // refresh while pending preserves busy state
      assert.strictEqual(listBtn.disabled, true);
      assert.strictEqual(tilesBtn.disabled, true);
      d.resolve();
      await tick();
      assert.strictEqual(listBtn.disabled, false);
      assert.strictEqual(listBtn.getAttribute('aria-pressed'), 'true');
      assert.strictEqual(ctx.document.getElementById('libraryList').dataset.view, 'list');
      assert.strictEqual(ctx.document.querySelectorAll('#libraryList .library-book').length, 1);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('cover image from valid 32-hex id; load/error toggles placeholder in both modes', async () => {
    const ctx = makeDom();
    const id = '0123456789abcdef'.repeat(2);
    const f = fixture(ctx, { api: res([{ id, title: 'C', format: 'pdf', position: 0 }]) });
    try {
      await f.inst.load();
      const img = ctx.document.querySelector('#libraryList img.library-cover-image');
      assert.ok(img);
      assert.strictEqual(img.getAttribute('src'), '/api/library/cover?id=' + id);
      assert.ok(/^\/api\/library\/cover\?id=[a-f0-9]{32}$/.test(img.getAttribute('src')));
      assert.strictEqual(img.width, f.cfgUi.cover.width);
      assert.strictEqual(img.height, f.cfgUi.cover.height);
      assert.strictEqual(img.loading, 'lazy');
      const cover = img.parentElement;
      const ph = cover.querySelector('.library-cover-placeholder');
      assert.strictEqual(ph.textContent, ''); // the placeholder draws title and author; the format lives in the info row
      assert.strictEqual(cover.querySelector('.library-book-format'), null);
      const fmt = ctx.document.querySelector('.library-book-info .library-book-format');
      assert.strictEqual(fmt.textContent, 'pdf'); // format outside the cover
      img.dispatchEvent(new ctx.dom.window.Event('load'));
      assert.strictEqual(ph.hidden, true);
      img.dispatchEvent(new ctx.dom.window.Event('error'));
      assert.strictEqual(ph.hidden, false);
      assert.strictEqual(cover.querySelector('img'), null);
      // list mode keeps format markup
      ctx.document.getElementById('libraryView-list').click();
      await tick();
      assert.strictEqual(ctx.document.querySelector('.library-book-info .library-book-format').textContent, 'pdf');
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('invalid id renders no img even with malicious cover_url; text stays literal', async () => {
    const ctx = makeDom();
    const evil = '<img src=x onerror="alert(1)">';
    const f = fixture(ctx, {
      api: res([{ id: '../etc/passwd', cover_url: 'javascript:alert(1)', title: evil, format: evil, position: 0 }]),
    });
    try {
      await f.inst.load();
      assert.strictEqual(ctx.document.querySelectorAll('#libraryList img').length, 0);
      const ph = ctx.document.querySelector('.library-cover-placeholder');
      assert.strictEqual(ph.dataset.title, evil); assert.strictEqual(ph.children.length, 0);
      assert.strictEqual(ph.hidden, false);
      assert.strictEqual(ctx.document.querySelector('.library-book-title').textContent, evil);
      assert.strictEqual(ctx.document.querySelector('.library-book-format').textContent, evil);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('view label rename reflected on load, same buttons retained', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, { api: res([]) });
    try {
      await f.inst.load();
      const tilesBtn = ctx.document.getElementById('libraryView-tiles');
      const listBtn = ctx.document.getElementById('libraryView-list');
      const before = f.cfgUi.views.map((v) => v.label);
      assert.strictEqual(tilesBtn.getAttribute('aria-label'), before[0]);
      assert.ok(tilesBtn.querySelector('svg'));
      assert.strictEqual(listBtn.getAttribute('aria-label'), before[1]);
      assert.ok(listBtn.querySelector('svg'));
      f.cfgUi.views = [{ id: 'tiles', label: 'Сетка' }, { id: 'list', label: 'Перечень' }];
      await f.inst.load();
      assert.strictEqual(tilesBtn.textContent, 'Сетка');
      assert.strictEqual(listBtn.textContent, 'Перечень');
      assert.equal(listBtn.querySelector('svg'),null);assert.equal(listBtn.hasAttribute('aria-label'),false);
      assert.strictEqual(ctx.document.querySelectorAll('.library-view-button').length, 2);
      assert.strictEqual(ctx.document.getElementById('libraryViews').getAttribute('aria-label'), f.cfgUi.view_label);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('edits metadata and moves book to trash and restores it', async () => {
    const ctx = makeDom();
    const proto = ctx.dom.window.HTMLDialogElement.prototype;
    proto.showModal = function () { this.setAttribute('open', ''); };
    proto.close = function () { this.removeAttribute('open'); this.dispatchEvent(new ctx.dom.window.Event('close')); };
    const book = {id: 'a'.repeat(32), title: 'Старая', author: '', format: 'txt', trashed: false};
    const f = fixture(ctx, {api: async (url, body) => {
      if (url === '/api/library/details') Object.assign(book, {title: body.title, author: body.author});
      if (url === '/api/library/trash') book.trashed = body.trashed;
      return {books: book.trashed === url.includes('trash=1') ? [{...book}] : []};
    }});
    try {
      await f.inst.load();
      assert.strictEqual(ctx.document.querySelector('.library-manage').getAttribute('aria-label'), lib.manage + ': Старая');
      assert.strictEqual(ctx.document.querySelector('.library-manage').title, lib.manage);
      assert.strictEqual(ctx.document.querySelector('.library-manage').getAttribute('aria-haspopup'), 'dialog');
      ctx.document.querySelector('.library-manage').click();
      let dialog = ctx.document.querySelector('.library-editor');
      assert.strictEqual(dialog.getAttribute('aria-label'), lib.manage + ': Старая');
      const inputs = dialog.querySelectorAll('input'); inputs[0].value = 'Новое'; inputs[1].value = 'Автор';
      dialog.querySelector('form').dispatchEvent(new ctx.dom.window.Event('submit', {cancelable: true}));
      await tick(); assert.strictEqual(book.author, 'Автор');
      assert.strictEqual(ctx.document.querySelector('.library-book-title').textContent, 'Новое');
      ctx.document.querySelector('.library-manage').click();
      dialog = ctx.document.querySelector('.library-editor'); dialog.querySelector('button.secondary').click();
      await tick(); assert.strictEqual(book.trashed, true); assert.strictEqual(ctx.document.querySelector('.library-book'), null);
      [...ctx.document.querySelectorAll('button')].find(b => b.getAttribute('aria-label') === lib.show_trash).click();
      await tick(); ctx.document.querySelector('.library-manage').click();
      ctx.document.querySelector('.library-editor button.secondary').click();
      await tick(); assert.strictEqual(book.trashed, false);
      assert.strictEqual(ctx.document.querySelector('.library-book'), null);
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  await t.test('invalid metadata limit is reported before editing', async () => {
    const ctx = makeDom();
    const f = fixture(ctx, {api: res([]), ui: {metadata_max_chars: 0}});
    try {
      await f.inst.load();
      assert.ok(f.calls.errors.some(message => message.includes('metadata_max_chars')));
      passed++;
    } finally { ctx.dom.window.close(); }
  });

  assert.strictEqual(passed, 17);
  console.log('library_dom: PASS 17/17');
});

test('translated cards use shared labels and link the canonical original without duplicate UI',async()=>{
 const {createLibrary}=await importModule(),ctx=makeDom(),w=ctx.dom.window,d=ctx.document;w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
 const original='a'.repeat(32),output='b'.repeat(32),opened=[],book={id:output,title:'Same title',format:'pdf',position:0,origin:'output',outputs:[{mode:'full',source:'en',target:'ru',provider_label:'Provider',configured_model:'model-1',source_book_id:original,source_file_id:'c'.repeat(32),warnings:['<img src=x onerror=alert(1)>']}]};
 const ui={...lib,result_labels:config.ui.reader.labels,configured_model_label:config.ui.copy.label_configured_model,result_import_label:config.ui.copy.status_result_import,result_warning_label:config.ui.copy.label_result_warnings};
 const controller=createLibrary({root:ctx.root,node:ctx.node,config:()=>ui,api:async()=>({books:[book],result_sync:{running:true,done:1,total:4}}),open:async b=>opened.push(b.id),onError:e=>{throw Error(e);},saveView:async()=>{}});
 try{
  await controller.load();const format=d.querySelector('.library-book-format');assert.ok(format.textContent.includes(config.ui.reader.labels.preview_full));assert.ok(format.textContent.includes('ru'));assert.ok(format.title.includes(config.ui.copy.label_configured_model+': model-1'));
  assert.equal(d.querySelectorAll('.library-book').length,1);d.querySelector('.library-book').click();await new Promise(r=>setImmediate(r));assert.deepEqual(opened,[output]);
  d.querySelector('.library-manage').click();const editor=d.querySelector('.library-editor');assert.equal(editor.querySelectorAll('img[src=x]').length,0);assert.equal(editor.querySelector('details summary').textContent,config.ui.copy.label_result_warnings);const button=[...editor.querySelectorAll('button')].find(b=>b.textContent===config.ui.reader.labels.preview_source);assert.ok(button);button.click();await new Promise(r=>setImmediate(r));assert.deepEqual(opened,[output,original]);book.outputs[0].mode='convert';await controller.load();assert.ok(d.querySelector('.library-book-format').textContent.includes('en'));assert.equal(d.querySelector('.library-book-format').textContent.includes('ru'),false);assert.equal(d.querySelector('.library-book-format').title.includes('model-1'),false);
 }finally{w.close();}
});
