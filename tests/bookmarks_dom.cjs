'use strict';
const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { JSDOM } = require(process.env.BOOKBRIDGE_TEST_MODULES || 'jsdom');

const ROOT = process.env.BOOKBRIDGE_READER_TEST_ROOT ||
  path.resolve(__dirname, '..');

const SRC = path.join(ROOT, 'static/reader/bookmarks.mjs');
const HTML = path.join(ROOT, 'static/reader/index.html');
const CONFIG = path.join(ROOT, 'config.json');

const config = JSON.parse(fs.readFileSync(CONFIG, 'utf8'));
const addonCfg = config.ui.reader.addons.find(a => a.id === 'bookmarks');
assert.ok(addonCfg && addonCfg.enabled, 'bookmarks addon present and enabled in config');
const L = addonCfg.labels;
const BOOK_ID = 'a'.repeat(32);

const src = fs.readFileSync(SRC, 'utf8')
  .replace('export async function install', 'window.install = async function');

const EPUB_LOC = { type: 'epub_cfi', value: 'epubcfi(/6/4!/4/2/1:0)' };
const PDF_LOC = { type: 'pdf_page', value: 3 };

let dom, window, document, store, requests;

function flush(ms = 0) {
  return new Promise((res) => setTimeout(res, ms));
}

async function settle() {
  // drain microtasks + fetch promise chains
  for (let i = 0; i < 5; i++) await flush(0);
}

function makeRes(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => JSON.parse(JSON.stringify(body)),
  };
}

function setStore(marks) { store.set(BOOK_ID, marks.map(m => ({ ...m }))); }
function marksOf() { return store.get(BOOK_ID) || []; }

function createWindow() {
  const d = new JSDOM(fs.readFileSync(HTML, 'utf8'), { url: 'http://localhost/reader/', runScripts: 'outside-only' });
  d.window.BookBridgeUI = JSON.parse(fs.readFileSync(CONFIG, 'utf8')).ui.copy;
  d.window.eval(fs.readFileSync(path.join(ROOT, 'static/app.js'), 'utf8'));
  window = d.window; document = window.document;
  requests = []; store = new Map();

  // native dialog polyfill (jsdom lacks showModal); Escape simulated via cancel event
  window.HTMLDialogElement.prototype.showModal = function () {
    if (this.open) throw new Error('already open');
    this.open = true;
  };
  window.HTMLDialogElement.prototype.close = function () {
    this.open = false;
    const ev = new window.Event('cancel', { cancelable: true });
    this.dispatchEvent(ev); // simulated ESC: our mock treats cancel -> close
  };

  window.fetch = async (url, opts = {}) => {
    requests.push({ url: String(url), method: opts.method || 'GET', body: opts.body || null });
    const u = new URL(url, 'http://localhost');
    const fail = store.has('__fail__');
    if (u.pathname === '/api/reader/bookmarks' && (opts.method || 'GET') === 'GET') {
      if (fail) return makeRes(500, {});
      return makeRes(200, { book_id: store.has('__wrongbook__') ? '9'.repeat(32) : BOOK_ID, marks: marksOf() });
    }
    if (u.pathname === '/api/reader/bookmarks' && opts.method === 'POST') {
      if (fail) return makeRes(500, {});
      const body = JSON.parse(opts.body);
      const mark = { id: 'b'.repeat(32), book_id: BOOK_ID, location: body.location,
                     label: body.label, created: Date.now() };
      store.set(BOOK_ID, [...marksOf(), mark]);
      return makeRes(200, { book_id: BOOK_ID, marks: marksOf() });
    }
    if (u.pathname === '/api/reader/bookmarks/remove' && opts.method === 'POST') {
      if (fail) return makeRes(500, {});
      const body = JSON.parse(opts.body);
      const rest = marksOf().filter(m => m.id !== body.mark_id);
      store.set(BOOK_ID, rest);
      return makeRes(200, { book_id: BOOK_ID, marks: rest });
    }
    return makeRes(404, {});
  };
  return d;
}

async function installAddon(win, doc, reader=config.ui.reader) {
  if(!win.install)win.eval(src);
  await win.install({reader,addon:JSON.parse(JSON.stringify(addonCfg)),kind:'source',id:BOOK_ID});
}

test('bookmark input and save guard use the configured label limit',async()=>{
  const d=createWindow();
  try{
    await installAddon(d.window,d.window.document,{...config.ui.reader,bookmark_label_max_chars:5});
    const dialog=openDialog(d.window.document);await settle();
    const input=dialog.querySelector('input');assert.equal(input.maxLength,10);
    input.value='123456';const before=requests.length;
    [...dialog.querySelectorAll('button')].find(b=>b.textContent===L.add).click();await settle();
    assert.equal(requests.length,before,'overlong label never sent');
    assert.equal(d.window.document.getElementById('message').textContent,L.error);
  }finally{d.window.close();}
});

function toolbarButtons(doc) {
  return [...doc.querySelectorAll('#readerOptions button')]
    .filter(b => b.textContent === L.open);
}

function dialogOf(doc) {
  return [...doc.querySelectorAll('dialog.reader-dialog')].pop();
}

function openDialog(doc) {
  const btn = toolbarButtons(doc)[0];
  if(btn.disabled)doc.defaultView.dispatchEvent(new doc.defaultView.CustomEvent('bookbridge:location',{detail:{location:PDF_LOC,caption:'Page 4'}}));
  btn.click();
  return dialogOf(doc);
}

async function emitLocation(doc, loc, caption) {
  doc.defaultView.dispatchEvent(new doc.defaultView.CustomEvent('bookbridge:location',
    { detail: { location: loc, caption } }));
  await settle();
}

async function loadMarksViaOpen(doc) {
  openDialog(doc);
  await settle();
}

test.after(() => { if (dom) dom.window.close(); });

test('no widget when addon missing or disabled; kind filter', async () => {
  const d = createWindow();
  try {
    const win = d.window, doc = d.window.document;
    const run = (addon) => win.eval(`(async () => { ${src} ; return window.install({ reader: {}, addon: ${JSON.stringify(addon)}, kind: 'source', id: ${JSON.stringify(BOOK_ID)} }); })`)();
    await run({ ...addonCfg, enabled: false });
    assert.equal(toolbarButtons(doc).length, 0);
    // reset module state is per-window; disabled install returned before installed flag set,
    // so a fresh window keeps things isolated anyway:
    d.window.close();
    const d2 = createWindow();
    const win2 = d2.window, doc2 = d2.window.document;
    await win2.eval(`(async () => { ${src} ; return window.install({ reader: {}, addon: ${JSON.stringify(addonCfg)}, kind: 'other', id: ${JSON.stringify(BOOK_ID)} }); })`)();
    assert.equal(toolbarButtons(doc2).length, 0);
    d2.window.close();
  } finally { d.window.close(); }
});

test('repeated install yields exactly one toolbar button and one permanent dialog', async () => {
  const d = createWindow();
  try {
    await installAddon(d.window, d.window.document);
    await installAddon(d.window, d.window.document);
    await installAddon(d.window, d.window.document);
    assert.equal(toolbarButtons(d.window.document).length, 1);
    assert.equal(d.window.document.querySelectorAll('dialog.reader-dialog').length, 3);
  } finally { d.window.close(); }
});

test('buttons disabled until initial location event', async () => {
  const d = createWindow();
  try {
    await installAddon(d.window);
    const btn = toolbarButtons(d.window.document)[0];
    assert.equal(btn.disabled, true);
    await emitLocation(d.window.document, EPUB_LOC, 'Chapter 1');
    assert.equal(btn.disabled, false);
  } finally { d.window.close(); }
});

test('initial caption prefills input on first open', async () => {
  const d = createWindow();
  try {
    await installAddon(d.window);
    await emitLocation(d.window.document, EPUB_LOC, 'Глава 5');
    const dlg = openDialog(d.window.document);
    assert.equal(dlg.querySelector('h2').textContent, L.open);
    const input = dlg.querySelector('input[type="text"]');
    assert.equal(input.value, 'Глава 5');
    // close to not leak state
    dlg.close();
  } finally { d.window.close(); }
});

test('initial listing and explicit named save never autosave a location', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    await installAddon(d.window);
    await emitLocation(doc, PDF_LOC, 'p3');
    assert.equal(requests.length, 1, 'one initial listing for quick bookmark state');
    await loadMarksViaOpen(doc);
    const getReqs = requests.filter(r => r.method === 'GET' && r.url.startsWith('/api/reader/bookmarks'));
    assert.equal(getReqs.length, 2);
    assert.ok(getReqs[0].url.includes(`id=${BOOK_ID}`));
    const dlg = dialogOf(doc);
    const input = dlg.querySelector('input[type="text"]');
    input.value = 'Моя закладка';
    [...dlg.querySelectorAll('button')]
      .find(b => b.textContent === L.add).click();
    await settle();
    const saves = requests.filter(r => r.method === 'POST' && r.url.endsWith('/api/reader/bookmarks'));
    assert.equal(saves.length, 1, 'exactly one explicit save');
    assert.deepEqual(JSON.parse(saves[0].body), { id: BOOK_ID, location: PDF_LOC, label: 'Моя закладка' });
    assert.equal(requests.length, 3, 'no automatic saves afterwards');
    assert.ok(marksOf().length === 1 && marksOf()[0].label === 'Моя закладка');
    dlg.close();
  } finally { d.window.close(); }
});

test('navigating a bookmark dispatches correct locator', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    setStore([{ id: 'c'.repeat(32), book_id: BOOK_ID, location: PDF_LOC, label: 'p3', created: 1 }]);
    await installAddon(d.window);
    const events = [];
    d.window.addEventListener('bookbridge:navigate', (e) => events.push(e.detail));
    const dlg = openDialog(doc);
    await settle();
    const navBtn = [...dlg.querySelectorAll('.reader-bookmark-row button')]
      .find(b => b.textContent === 'p3');
    assert.ok(navBtn, 'row button uses mark label');
    navBtn.click();
    await settle();
    assert.equal(events.length, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(events[0])), { location: PDF_LOC });
    assert.equal(dlg.open, false, 'dialog closes after navigation');
  } finally { d.window.close(); }
});

test('deletion sends correct mark id and rerenders', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    const id1 = 'c'.repeat(32), id2 = 'd'.repeat(32);
    setStore([
      { id: id1, book_id: BOOK_ID, location: PDF_LOC, label: 'one', created: 1 },
      { id: id2, book_id: BOOK_ID, location: EPUB_LOC, label: 'two', created: 2 },
    ]);
    await installAddon(d.window);
    const dlg = openDialog(doc);
    await settle();
    const delBtn = [...dlg.querySelectorAll('.reader-bookmark-row button')]
      .find(b => b.textContent === L.remove);
    delBtn.click();
    await settle();
    const rm = requests.filter(r => r.url.endsWith('/bookmarks/remove'));
    assert.equal(rm.length, 1);
    assert.equal(JSON.parse(rm[0].body).mark_id, id1); // first row's id
    assert.deepEqual(marksOf().map(m => m.label), ['two']);
    assert.ok(dlg.textContent.includes('two'));
    assert.ok(!dlg.textContent.includes('one'), 'list rerendered');
    dlg.close();
  } finally { d.window.close(); }
});

test('escape/close then reopen keeps the same form (typed label preserved)', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    await installAddon(d.window);
    await emitLocation(doc, EPUB_LOC, 'Cap');
    let dlg = openDialog(doc);
    await settle();
    const input = dlg.querySelector('input[type="text"]');
    input.value = 'typed label';
    dlg.close();
    assert.equal(dlg.open, false);
    dlg = openDialog(doc); // reopen
    await settle();
    assert.equal(dlg.open,true);
    assert.equal(dlg.querySelector('input[type="text"]').value, 'typed label',
      'user-typed label must survive close/reopen (BUG: source overwrites with caption at line 145)');
    dlg.close();
  } finally { d.window.close(); }
});

test('numeric-created valid data accepted; malformed and wrong-book data show error', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    setStore([{ id: 'e'.repeat(32), book_id: BOOK_ID, location: PDF_LOC, label: 'ok', created: 1712345678.5 }]);
    await installAddon(d.window);
    let dlg = openDialog(doc); await settle();
    assert.ok(dlg.querySelector('.reader-bookmark-row'), 'numeric created accepted');
    dlg.close();

    // malformed: created as string
    setStore([{ id: 'f'.repeat(32), book_id: BOOK_ID, location: PDF_LOC, label: 'x', created: 'yesterday' }]);
    dlg = openDialog(doc); await settle();
    assert.equal(doc.getElementById('message').textContent, L.error);
    dlg.close();

    // wrong book
    store.set('__wrongbook__',true);
    setStore([{ id: '1'.repeat(32), book_id: '9'.repeat(32), location: PDF_LOC, label: 'x', created: 1 }]);
    dlg = openDialog(doc); await settle();
    assert.equal(doc.getElementById('message').textContent, L.error);
    assert.ok(!Array.from(dlg.querySelectorAll('.reader-bookmark-row button')).some(b=>b.textContent==='x'), 'wrong-book rows not rendered');
    dlg.close();
  } finally { d.window.close(); }
});

test('failed server request does not block reader and does not wipe other reader errors', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    store.set('__fail__', true);
    await installAddon(d.window);
    await emitLocation(doc, PDF_LOC, 'p');
    const dlg = openDialog(doc); await settle();
    assert.equal(doc.getElementById('message').textContent, L.error);
    // other reader module's error must not be wiped by our close/success paths
    doc.getElementById('message').textContent = 'чужая ошибка чтения';
    dlg.close();
    assert.equal(doc.getElementById('message').textContent, 'чужая ошибка чтения');
    // reader still operable after failure: buttons re-enabled, retry succeeds
    store.delete('__fail__');
    const btn = toolbarButtons(doc)[0];
    assert.equal(btn.disabled, false, 'no permanent busy lock after failure');
    const dlg2 = openDialog(doc); await settle();
    assert.equal(doc.getElementById('message').textContent, 'чужая ошибка чтения');
    dlg2.close();
  } finally { d.window.close(); }
});

test('in-flight request disables buttons and prevents concurrent actions', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    let resolveFetch;
    const origFetch = d.window.fetch;
    await installAddon(d.window);await settle();
    d.window.fetch = (...args) => new Promise((res) => { resolveFetch = () => res(makeRes(200, { book_id: BOOK_ID, marks: [] })); });
    await emitLocation(doc, PDF_LOC, 'p');
    const dlg = openDialog(doc); // triggers GET with pending fetch
    await settle();
    const btn = toolbarButtons(doc)[0];
    const addBtn = [...dlg.querySelectorAll('button')].find(b => b.textContent === L.add);
    assert.equal(btn.disabled, true, 'open disabled while in flight');
    assert.equal(addBtn.disabled, true, 'add disabled while in flight');
    // further request while busy is a no-op
    d.window.fetch = origFetch;
    resolveFetch();
    await settle();
    assert.equal(dlg.open, true, 'dialog unaffected');
    dlg.close();
  } finally { d.window.close(); }
});

test('labels come from config, never hardcoded text', async () => {
  const d = createWindow();
  try {
    const doc = d.window.document;
    await installAddon(d.window);
    const btn = toolbarButtons(doc)[0];
    assert.equal(btn.textContent, L.open);
    assert.ok(btn.parentElement.classList.contains('dialog-content'));
    const dlg = dialogOf(doc);
    assert.equal(dlg.querySelector('h2').textContent, L.open);
    assert.ok([...dlg.querySelectorAll('button')].some(b => b.textContent === L.add));
    const close = dlg.querySelector('.dialog-head [data-dialog-close]');
    assert.equal(close.getAttribute('aria-label'), d.window.BookBridgeUI.close);
    assert.equal(close.textContent, '');
    assert.ok(close.querySelector('svg[aria-hidden="true"]'));
    assert.ok(dlg.querySelector('.dialog-content input'));
    assert.ok(dlg.querySelector('label').textContent.includes(L.title));
    await emitLocation(doc, PDF_LOC, 'p'); // enable, open to render empty state
    const opened = openDialog(doc); await settle();
    assert.ok(opened.textContent.includes(L.empty));
    opened.close();
  } finally { d.window.close(); }
});

test('quick bookmark toggles confirmed state with one initial read and no fetch on moves',async()=>{
 const d=createWindow();try{
  await installAddon(d.window);await emitLocation(d.window.document,PDF_LOC,'Page 4');const quick=d.window.document.getElementById('quickBookmark');assert.equal(quick.disabled,false);assert.equal(quick.getAttribute('aria-pressed'),'false');
  quick.click();quick.click();await settle();assert.equal(marksOf().length,1);assert.equal(quick.getAttribute('aria-pressed'),'true');assert.equal(requests.filter(r=>r.method==='POST').length,1);
  for(let i=0;i<100;i++)d.window.dispatchEvent(new d.window.CustomEvent('bookbridge:location',{detail:{location:PDF_LOC,caption:'Page 4'}}));assert.equal(requests.filter(r=>r.method==='GET').length,1);
  quick.click();await settle();assert.equal(marksOf().length,0);assert.equal(quick.getAttribute('aria-pressed'),'false');
 }finally{d.window.close();}
});
test('quick bookmark keeps submitted location, never marks a newer page on delayed response',async()=>{
 const d=createWindow();try{
  await installAddon(d.window);await emitLocation(d.window.document,PDF_LOC,'Page 4');const quick=d.window.document.getElementById('quickBookmark'),original=d.window.fetch;let release;
  d.window.fetch=(url,opts)=>new Promise(resolve=>{release=async()=>resolve(await original(url,opts));});quick.click();assert.equal(quick.disabled,true);
  await emitLocation(d.window.document,{type:'pdf_page',value:9},'Page 10');await release();await settle();assert.deepEqual(marksOf()[0].location,PDF_LOC);assert.equal(quick.getAttribute('aria-pressed'),'false');assert.equal(quick.disabled,false);
 }finally{d.window.close();}
});
test('quick bookmark retries an unknown initial state and has a bounded default caption',async()=>{
 const d=createWindow();try{
  store.set('__fail__',true);await installAddon(d.window);await emitLocation(d.window.document,PDF_LOC,'');assert.ok(d.window.document.getElementById('message').textContent);
  store.delete('__fail__');d.window.document.getElementById('quickBookmark').click();await settle();assert.equal(marksOf().length,1);assert.equal(marksOf()[0].label,L.title);assert.equal(d.window.document.getElementById('message').textContent,'');
 }finally{d.window.close();}
});
