// tests/selection_dom.cjs
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const assert = require('node:assert');

const MODULES = process.env.BOOKBRIDGE_TEST_MODULES
  || 'jsdom';
const ROOT = process.env.BOOKBRIDGE_READER_TEST_ROOT
  || path.resolve(__dirname,'..');
const { JSDOM } = require(MODULES);

const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));
const addonCfg = cfg.ui.reader.addons.find((a) => a.id === 'selection');
addonCfg.annotations.enabled=false;
assert.ok(addonCfg && addonCfg.enabled, 'selection addon present and enabled in config');
const html = fs.readFileSync(path.join(ROOT, 'static/reader/index.html'), 'utf8');
const rawSrc = fs.readFileSync(path.join(ROOT, 'static/reader/selection.mjs'), 'utf8');
const LIMIT = cfg.ui.quick_translation.max_chars;
assert.ok(Number.isInteger(LIMIT) && LIMIT > 0);

const DOC_ID = 'a'.repeat(32);      // document (file) id sent on the wire
const CANON_ID = 'b'.repeat(32);    // canonical id — must NEVER be sent
const SRC = rawSrc.replace(/^import .*;$/gm,'')
  .replace('export async function install', 'window.installSelection = async function install');
assert.notEqual(SRC, rawSrc, 'install export was rewritten');

function makeWindow() {
  const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://127.0.0.1:8765/reader/' });
  const { window } = dom;
  window.BookBridgeUI = cfg.ui.copy;
  window.eval(fs.readFileSync(path.join(ROOT, "static/app.js"), "utf8"));
  window.eval(fs.readFileSync(path.join(ROOT,'static/reader/anchors.mjs'),'utf8').replace(/^export /gm,''));
  const posted = [];
  window.parent.postMessage = (msg, origin) => posted.push({ msg, origin });
  window.fetch = () => { throw new Error('fetch must never be called'); };
  const viewer = window.document.getElementById('viewer');
  assert.ok(viewer, 'index.html has #viewer');
  const textNode = viewer.appendChild(window.document.createTextNode(
    'Word '.repeat(Math.ceil((LIMIT * 2) / 5))));
  let sel = { anchorNode: null, focusNode: null, text: '' };
  window.document.getSelection = () => ({
    get anchorNode() { return sel.anchorNode; },
    get focusNode() { return sel.focusNode; },
    toString() { return sel.text; },
  });
  const setSelection = (text, inside = true) => {
    sel = inside
      ? { anchorNode: textNode, focusNode: textNode, text }
      : { anchorNode: window.document.body, focusNode: window.document.body, text };
    window.document.dispatchEvent(new window.Event('selectionchange'));
  };
  const install = async (addon, kind) => {
    if(!window.installSelection)window.eval(SRC);
    await window.installSelection({
      reader: {}, addon, kind,
      id: CANON_ID, documentId: DOC_ID, selectionLimit: LIMIT,
    });
  };
  const btn = () => window.document.getElementById('translateSelection');
  return { dom, window, posted, setSelection, install, btn, textNode };
}

test('disabled addon does nothing', async () => {
  const w = makeWindow();
  try {
    await w.install({ ...addonCfg, enabled: false }, 'source');
    assert.equal(w.btn(), null);
    assert.equal(w.posted.length, 0);
  } finally { w.dom.window.close(); }
});

test('singleton: repeated install creates exactly one button', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    await w.install(addonCfg, 'source');
    assert.equal(w.window.document.querySelectorAll('#translateSelection').length, 1);
    assert.equal(w.btn().getAttribute('aria-label'), addonCfg.labels.action);
    assert.equal(w.btn().textContent, '');
    assert.ok(w.btn().querySelector('svg[aria-hidden="true"]'));
  } finally { w.dom.window.close(); }
});

test('PDF selection reveals action and sends DOCUMENT id on explicit click', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    const text = 'Hello reader selection';
    w.setSelection(text);
    assert.equal(w.btn().hidden, false);
    w.btn().dispatchEvent(new w.window.MouseEvent('click', { bubbles: true }));
    assert.equal(w.posted.length, 1);
    const { msg, origin } = w.posted[0];
    assert.equal(msg.type, 'bookbridge:selection');
    assert.equal(msg.id, DOC_ID);                 // not CANON_ID
    assert.notEqual(msg.id, CANON_ID);
    assert.equal(msg.kind, 'source');
    assert.equal(msg.text, text);
    assert.equal(origin, 'http://127.0.0.1:8765');
  } finally { w.dom.window.close(); }
});

test('EPUB local event follows same flow, kind preserved', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'output');
    w.window.dispatchEvent(new w.window.CustomEvent('bookbridge:selection-local', {
      detail: { text: 'Epub fragment' },
    }));
    assert.equal(w.btn().hidden, false);
    w.btn().dispatchEvent(new w.window.MouseEvent('click', { bubbles: true }));
    assert.equal(w.posted.length, 1);
    assert.equal(w.posted[0].msg.kind, 'output');
    assert.equal(w.posted[0].msg.id, DOC_ID);
    assert.equal(w.posted[0].msg.text, 'Epub fragment');
  } finally { w.dom.window.close(); }
});

test('empty selection or selection outside viewer clears the action', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    w.setSelection('Some text');
    assert.equal(w.btn().hidden, false);
    w.setSelection('');
    assert.equal(w.btn().hidden, true);
    w.setSelection('Back again');
    assert.equal(w.btn().hidden, false);
    w.setSelection('Outside text', false);
    assert.equal(w.btn().hidden, true);
    w.btn().dispatchEvent(new w.window.MouseEvent('click', { bubbles: true }));
    assert.equal(w.posted.length, 0);
  } finally { w.dom.window.close(); }
});

test('over-limit selection: correct max count shown, never sends', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    w.setSelection('x'.repeat(LIMIT + 1));
    assert.equal(w.btn().hidden, true);
    const msgEl = w.window.document.getElementById('message');
    assert.equal(msgEl.textContent, addonCfg.labels.too_long.replace('{count}', LIMIT));
    w.btn().dispatchEvent(new w.window.MouseEvent('click', { bubbles: true }));
    assert.equal(w.posted.length, 0);
    // shrinking back below the limit clears the error and re-reveals the button
    w.setSelection('ok size');
    assert.equal(msgEl.textContent, '');
    assert.equal(w.btn().hidden, false);
  } finally { w.dom.window.close(); }
});

test('unrelated reader error survives own-error clearing', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    const msgEl = w.window.document.getElementById('message');
    w.setSelection('x'.repeat(LIMIT + 1));          // show own error
    assert.equal(msgEl.textContent, addonCfg.labels.too_long.replace('{count}', LIMIT));
    const foreign = 'Не удалось открыть книгу: bad.pdf';
    msgEl.textContent = foreign;                    // reader takes over the element
    w.setSelection('');                             // addon clears only its own message
    assert.equal(msgEl.textContent, foreign);
    w.setSelection('valid');
    assert.equal(msgEl.textContent, foreign);       // still untouched
    w.btn().dispatchEvent(new w.window.MouseEvent('click', { bubbles: true }));
    assert.equal(w.posted.length, 1);
  } finally { w.dom.window.close(); }
});

test('mousedown on button preventDefaults to preserve focus (Safari)', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    w.setSelection('Text');
    let prevented = false;
    const ev = new w.window.MouseEvent('mousedown', { bubbles: true, cancelable: true });
    ev.preventDefault = () => { prevented = true; };
    w.btn().dispatchEvent(ev);
    assert.equal(prevented, true);
  } finally { w.dom.window.close(); }
});

test('no source text in errors, no automatic API calls, nothing posted without click', async () => {
  const w = makeWindow();
  try {
    await w.install(addonCfg, 'source');
    const secret = 'secret-source-text-should-never-leak';
    w.setSelection(secret);
    w.setSelection('x'.repeat(LIMIT + 1));
    const msgEl = w.window.document.getElementById('message');
    assert.ok(!msgEl.textContent.includes(secret), 'error must not contain source text');
    assert.equal(w.posted.length, 0, 'no postMessage without explicit click');
  } finally { w.dom.window.close(); }
});


test('compact copy action uses current text; dismissal and Escape keep actions closed', async () => {
  const w=makeWindow();let copied='';
  Object.defineProperty(w.window.navigator,'clipboard',{value:{writeText:async text=>{copied=text;}}});
  try {
    await w.install(addonCfg,'source');w.setSelection('Selected passage');
    const menu=w.window.document.querySelector('.selection-menu');
    const copy=menu.querySelector('[data-icon=copy]');assert.equal(copy.textContent,'');assert.equal(copy.title,addonCfg.labels.copy);
    copy.click();await new Promise(r=>setImmediate(r));assert.equal(copied,'Selected passage');assert.equal(menu.hidden,true);assert.equal(w.posted.length,0);
    w.setSelection('Another passage');menu.querySelector('[data-icon=close]').click();assert.equal(menu.hidden,true);
    w.setSelection('Keyboard dismissal');w.window.document.dispatchEvent(new w.window.KeyboardEvent('keydown',{key:'Escape'}));assert.equal(menu.hidden,true);
  } finally { w.dom.window.close(); }
});
