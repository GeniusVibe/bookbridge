'use strict';
// DOM tests of the trainer screen (static/plugins/trainer.mjs) and of the reader capture addon (static/reader/trainer-capture.mjs) with its selection-menu hook.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require(process.env.BOOKBRIDGE_TEST_MODULES || path.resolve(__dirname, 'node_modules', 'jsdom'));

const ROOT = path.resolve(__dirname, '..');
const read = (file) => fs.readFileSync(path.join(ROOT, file), 'utf8');
const config = JSON.parse(read('config.json'));
const L = config.trainer.labels;
const addon = config.ui.reader.addons.find((a) => a.id === 'trainer');
const screenSource = read('static/plugins/trainer.mjs').replace(/^export function mount/m, 'window.mountTrainer = function mount');
// Objects built inside the jsdom window have another Object prototype, so compare plain JSON copies.
const same = (a, b, m) => assert.deepStrictEqual(JSON.parse(JSON.stringify(a)), JSON.parse(JSON.stringify(b)), m);
const tick = async (n = 6) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0)); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const fmt = (s, v) => s.replace(/\{(\w+)\}/g, (m, k) => (k in v ? v[k] : m));

// ---------------------------------------------------------------- the screen
const card = (n, extra = {}) => ({ id: String(n).repeat(32), term: 'term' + n, translation: 'перевод' + n, context: 'Context of term' + n + '.', book_id: 'b'.repeat(32), book_title: 'Book', lang: 'en', target: 'ru',
  mode: 'recognition', cloze: null, new: true, learned: false, due: Date.now() / 1000, ...extra });

function screen({ handlers = {}, voices, search = 1 } = {}) {
  const dom = new JSDOM('<!doctype html><body><section id="host" class="plugin-pane"></section></body>', { runScripts: 'outside-only', url: 'http://127.0.0.1:8765/' });
  const { window } = dom;
  window.BookBridgeUI = config.ui.copy;
  window.eval(read('static/app.js'));
  const spoken = [], listeners = {};
  if (voices) {
    window.speechSynthesis = { getVoices: () => voices.list, speak: (u) => spoken.push(u), cancel() {}, addEventListener: (type, fn) => { listeners[type] = fn; } };
    window.SpeechSynthesisUtterance = function (text) { this.text = text; };
  }
  window.eval(screenSource);
  const calls = [], toasts = [], opened = [], cfg = structuredClone(config);
  cfg.trainer.search_delay_ms = search; cfg.trainer.confirm_ms = 5000;
  const api = async (url, body) => {
    const u = new URL(url, 'http://x'), name = u.pathname.replace(/^\/api\/(trainer\/)?/, (m, t) => (t ? '' : 'root:'));
    calls.push({ name, body, query: Object.fromEntries(u.searchParams) });
    if (!handlers[name]) throw Error('unexpected request ' + name);
    return handlers[name](body, Object.fromEntries(u.searchParams));
  };
  const ctx = { api, toast: (m) => toasts.push(m), icon: (n, name, label) => window.BookBridge.icon(n, name, label), config: () => cfg, openBook: (b) => opened.push(b), refreshLibrary() {}, slot: () => null };
  const root = window.document.getElementById('host');
  return { window, document: window.document, root, ctx, calls, toasts, opened, spoken, listeners, cfg, mount: () => window.mountTrainer(root, ctx), q: (s) => root.querySelector(s), qa: (s) => [...root.querySelectorAll(s)], close: () => window.close() };
}
const counts = (due, fresh, learned = 0) => ({ due, new: fresh, learned, total: due + fresh + learned, new_total: fresh, reviewed_today: 0 });
const byText = (s, text) => s.qa('button').find((b) => b.textContent.trim() === text);

test('the screen shows the three counters, three tabs and a disabled start when nothing is due', async () => {
  const s = screen({ handlers: { overview: () => ({ counts: counts(0, 0, 4) }) } });
  try {
    const view = s.mount(); await view.show(); await tick();
    same(s.qa('.trainer-counts li').map((li) => li.textContent), ['0' + L.due, '0' + L.new, '4' + L.learned]);
    same(s.qa('.trainer-tab').map((b) => b.textContent), [L.tab_session, L.tab_cards, L.tab_suggest]);
    assert.equal(s.qa('.trainer-tab').filter((b) => b.getAttribute('aria-pressed') === 'true').length, 1);
    assert.equal(byText(s, L.start).disabled, true); assert.ok(s.root.textContent.includes(L.empty_session));
    assert.equal(s.document.head.querySelector('link[rel=stylesheet]').getAttribute('href'), '/plugins/trainer.css');
    same(s.qa('option').map((o) => o.textContent), config.trainer.modes.map((m) => m.label));
  } finally { s.close(); }
});

test('recognition: reveal, rate with the four buttons, counters follow, a card due soon comes back', async () => {
  const first = card(1), second = card(2);
  const s = screen({ handlers: {
    overview: () => ({ counts: counts(2, 0) }),
    session: (_, q) => ({ mode: q.mode, cards: [first, second], counts: counts(2, 0), requeue_s: 300 }),
    review: (body) => ({ card: { ...(body.id === first.id ? first : second), new: false, due: Date.now() / 1000 + (body.rating === 'again' ? 60 : 86400) }, counts: counts(1, 0) }),
  } });
  try {
    await s.mount().show(); await tick();
    byText(s, L.start).click(); await tick();
    assert.equal(s.calls.find((c) => c.name === 'session').query.mode, 'recognition');
    assert.equal(s.q('.trainer-term').textContent, 'term1'); assert.equal(s.q('.trainer-rate'), null); assert.ok(s.root.textContent.includes(fmt(L.progress, { done: 1, total: 2 })));
    s.q('.trainer-reveal').click();
    assert.equal(s.q('.trainer-translation').textContent, 'перевод1'); assert.ok(s.q('.trainer-context').textContent.includes('Context'));
    same(s.qa('.trainer-rate button').map((b) => b.textContent), [L.rate_again, L.rate_hard, L.rate_good, L.rate_easy]);
    s.q('[data-rating=again]').click(); await tick();
    same(s.calls.find((c) => c.name === 'review').body, { id: first.id, rating: 'again', mode: 'recognition' });
    assert.equal(s.q('.trainer-counts strong').textContent, '1'); assert.equal(s.q('.trainer-term').textContent, 'term2');
    s.q('.trainer-reveal').click(); s.q('[data-rating=good]').click(); await tick();
    assert.equal(s.q('.trainer-term').textContent, 'term1', 'a card answered "again" returns in the same session');
    s.q('.trainer-reveal').click(); s.q('[data-rating=easy]').click(); await tick();
    assert.ok(s.q('.trainer-done').textContent.includes(fmt(L.done, { count: 3 })));
    assert.equal(s.calls.filter((c) => c.name === 'review').length, 3);
  } finally { s.close(); }
});

test('typing mode checks the answer on the server and marks the suggested rating', async () => {
  const typed = card(1, { mode: 'typing' });
  const verdicts = [{ correct: true, exact: true, expected: 'перевод1' }, { correct: true, exact: false, expected: 'перевод1' }, { correct: false, exact: false, expected: 'перевод1' }];
  const s = screen({ handlers: {
    overview: () => ({ counts: counts(0, 1) }), session: () => ({ mode: 'typing', cards: [typed, { ...typed, id: '2'.repeat(32) }, { ...typed, id: '3'.repeat(32) }], counts: counts(0, 3), requeue_s: 0 }),
    check: () => verdicts.shift(), review: (b) => ({ card: { ...typed, due: Date.now() / 1000 + 86400 }, counts: counts(0, 0) }),
  } });
  try {
    await s.mount().show(); await tick();
    s.q('select').value = 'typing'; s.q('select').dispatchEvent(new s.window.Event('change'));
    byText(s, L.start).click(); await tick();
    assert.equal(s.calls.find((c) => c.name === 'session').query.mode, 'typing');
    const answer = () => s.q('input[type=text]');
    assert.equal(answer().getAttribute('aria-label'), L.answer); assert.equal(s.q('.trainer-reveal'), null);
    for (const [expectedClass, expectedText, suggested] of [['ok', L.correct, 'good'], ['ok', fmt(L.almost, { expected: 'перевод1' }), 'good'], ['bad', fmt(L.wrong, { expected: 'перевод1' }), 'again']]) {
      answer().value = 'перевод'; s.q('form').dispatchEvent(new s.window.Event('submit', { cancelable: true })); await tick();
      assert.equal(s.q('.trainer-verdict').className, 'trainer-verdict ' + expectedClass); assert.equal(s.q('.trainer-verdict').textContent, expectedText);
      assert.equal(s.q('.suggested').dataset.rating, suggested);
      s.q('[data-rating=good]').click(); await tick();
    }
    same(s.calls.find((c) => c.name === 'check').body, { id: typed.id, answer: 'перевод', mode: 'typing' });
  } finally { s.close(); }
});

test('gap mode shows the sentence with a blank and the translation as a hint', async () => {
  const gap = card(1, { mode: 'cloze', cloze: 'The White _____ ran away.' });
  const s = screen({ handlers: { overview: () => ({ counts: counts(0, 1) }), session: () => ({ mode: 'cloze', cards: [gap], counts: counts(0, 1), requeue_s: 0 }),
    check: () => ({ correct: false, exact: false, expected: 'term1' }) } });
  try {
    await s.mount().show(); await tick(); byText(s, L.start).click(); await tick();
    assert.equal(s.q('.trainer-term').textContent, 'The White _____ ran away.'); assert.equal(s.q('.trainer-hint').textContent, 'перевод1');
    s.q('input[type=text]').value = 'x'; s.q('form').dispatchEvent(new s.window.Event('submit', { cancelable: true })); await tick();
    assert.equal(s.calls.find((c) => c.name === 'check').body.mode, 'cloze'); assert.ok(s.q('.trainer-verdict').textContent.includes('term1'));
    byText(s, L.open_book).click(); same(s.opened, [{ id: gap.book_id }]);
  } finally { s.close(); }
});

test('gap mode never reads the answer aloud: the voice speaks the whole sentence only after the check', async () => {
  const gap = card(1, { mode: 'cloze', cloze: 'The White _____ ran away.', context: 'The White term1 ran away.' });
  const s = screen({ voices: { list: [{ lang: 'en-GB' }] }, handlers: { overview: () => ({ counts: counts(0, 1) }), session: () => ({ mode: 'cloze', cards: [gap], counts: counts(0, 1), requeue_s: 0 }),
    check: () => ({ correct: true, exact: true, expected: 'term1' }) } });
  try {
    await s.mount().show(); await tick(); byText(s, L.start).click(); await tick();
    assert.equal(s.qa('[aria-label="' + L.speak + '"]').length, 0, 'no voice button beside the blank');
    s.q('input[type=text]').value = 'term1'; s.q('form').dispatchEvent(new s.window.Event('submit', { cancelable: true })); await tick();
    const speakers = s.qa('[aria-label="' + L.speak + '"]'); assert.equal(speakers.length, 1); speakers[0].click();
    assert.equal(s.spoken[0].text, 'The White term1 ran away.'); assert.equal(s.spoken[0].lang, 'en');
  } finally { s.close(); }
});

test('keyboard: space reveals, digits rate; typing in a field is left alone', async () => {
  const s = screen({ handlers: { overview: () => ({ counts: counts(0, 1) }), session: () => ({ mode: 'recognition', cards: [card(1)], counts: counts(0, 1), requeue_s: 0 }),
    review: () => ({ card: card(1, { due: Date.now() / 1000 + 86400 }), counts: counts(0, 0) }) } });
  try {
    await s.mount().show(); await tick(); byText(s, L.start).click(); await tick();
    const key = (k, target = s.document) => target.dispatchEvent(new s.window.KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    key('3'); assert.equal(s.calls.filter((c) => c.name === 'review').length, 0);
    key(' '); assert.ok(s.q('.trainer-rate')); key('3'); await tick();
    assert.equal(s.calls.find((c) => c.name === 'review').body.rating, 'good');
  } finally { s.close(); }
});

test('pronunciation button exists only while the browser has a voice for the card language', async () => {
  const none = screen({ handlers: { overview: () => ({ counts: counts(0, 1) }), session: () => ({ mode: 'recognition', cards: [card(1)], counts: counts(0, 1), requeue_s: 0 }) } });
  try { await none.mount().show(); await tick(); byText(none, L.start).click(); await tick(); assert.ok(none.qa('[aria-label="' + L.speak + '"]').every((b) => b.hidden)); } finally { none.close(); }
  const voices = { list: [{ lang: 'ru-RU' }] };
  const s = screen({ voices, handlers: { overview: () => ({ counts: counts(0, 1) }), session: () => ({ mode: 'recognition', cards: [card(1)], counts: counts(0, 1), requeue_s: 0 }) } });
  try {
    await s.mount().show(); await tick(); byText(s, L.start).click(); await tick();
    const speaker = () => s.q('.trainer-prompt button'); assert.equal(speaker().hidden, true, 'only a Russian voice, card is English');
    voices.list = [{ lang: 'en-GB' }]; s.listeners.voiceschanged(); assert.equal(speaker().hidden, false);
    speaker().click(); assert.equal(s.spoken[0].text, 'term1'); assert.equal(s.spoken[0].lang, 'en');
    voices.list = []; s.listeners.voiceschanged(); assert.equal(speaker().hidden, true);
  } finally { s.close(); }
});

test('cards tab: list, search, create, edit, two-step delete, translate and export links', async () => {
  const cards = [card(1, { translation: '' }), card(2, { new: false, due: Date.now() / 1000 + 86400 })];
  const s = screen({ handlers: {
    overview: () => ({ counts: counts(0, 2) }),
    cards: (_, q) => ({ cards: q.q ? cards.filter((c) => c.term.includes(q.q)) : cards, total: q.q ? 1 : 2, offset: 0 }),
    'cards/update': (b) => ({ card: { ...cards[0], ...b } }), 'cards/delete': (b) => ({ deleted: b.id, counts: counts(0, 1) }),
    translate: () => ({ translation: 'новое' }),
  } });
  try {
    await s.mount().show(); await tick(); byText(s, L.tab_cards).click(); await tick();
    assert.equal(s.qa('.trainer-card').length, 2); assert.equal(s.qa('.trainer-card-translation.missing')[0].textContent, L.no_translation);
    assert.ok(s.root.textContent.includes(fmt(L.total, { count: 2 })));
    const links = s.qa('.trainer-tools a'); same(links.map((a) => a.getAttribute('href')), ['/api/trainer/export?format=csv', '/api/trainer/export?format=anki']); assert.ok(links.every((a) => a.hasAttribute('download')));
    const box = s.q('input[type=search]'); box.value = 'term2'; box.dispatchEvent(new s.window.Event('input')); await wait(30); await tick();
    assert.equal(s.calls.filter((c) => c.name === 'cards').at(-1).query.q, 'term2'); assert.equal(s.qa('.trainer-card').length, 1);
    box.value = ''; box.dispatchEvent(new s.window.Event('input')); await wait(30); await tick();
    // edit the first card, with a machine translation
    s.qa('.trainer-card')[0].querySelectorAll('button')[1].click();
    const form = s.q('.trainer-editor'); assert.equal(form.hidden, false); assert.equal(form.querySelector('input').value, 'term1');
    byText(s, L.translate).click(); await tick(); assert.equal(form.querySelectorAll('input')[1].value, 'новое');
    form.querySelector('textarea').value = 'Edited sentence.'; form.dispatchEvent(new s.window.Event('submit', { cancelable: true })); await tick();
    same(s.calls.find((c) => c.name === 'cards/update').body, { id: cards[0].id, term: 'term1', translation: 'новое', context: 'Edited sentence.' });
    assert.equal(form.hidden, true); assert.ok(s.toasts.includes(L.saved));
  } finally { s.close(); }
});

test('cards tab: create a card, delete only on the second press, empty list message', async () => {
  const state = { cards: [card(1)] };
  const s = screen({ handlers: {
    overview: () => ({ counts: counts(0, 1) }),
    cards: (body) => (body ? (state.cards.push(card(9, { term: body.term })), { card: state.cards.at(-1), created: true }) : { cards: state.cards, total: state.cards.length, offset: 0 }),
    'cards/delete': (b) => { state.cards = state.cards.filter((c) => c.id !== b.id); return { deleted: b.id, counts: counts(0, state.cards.length) }; },
  } });
  try {
    await s.mount().show(); await tick(); byText(s, L.tab_cards).click(); await tick();
    byText(s, L.add).click(); const form = s.q('.trainer-editor'); assert.equal(form.hidden, false); assert.equal(form.querySelector('input').value, '');
    form.querySelector('input').value = 'brand new'; form.dispatchEvent(new s.window.Event('submit', { cancelable: true })); await tick();
    same(s.calls.find((c) => c.name === 'cards' && c.body).body, { term: 'brand new', translation: '', context: '' });
    assert.equal(s.qa('.trainer-card').length, 2);
    const remove = () => byText(s, L.delete) || byText(s, L.confirm_delete);
    byText(s, L.delete).click(); await tick(); assert.equal(s.calls.filter((c) => c.name === 'cards/delete').length, 0); assert.ok(byText(s, L.confirm_delete));
    byText(s, L.confirm_delete).click(); await tick();
    assert.equal(s.calls.filter((c) => c.name === 'cards/delete').length, 1); assert.equal(s.qa('.trainer-card').length, 1); assert.equal(s.q('.trainer-counts strong').textContent, '0');
    assert.ok(s.root.textContent.includes(fmt(L.total, { count: 1 })), 'the list total follows the deletion'); assert.ok(!s.root.textContent.includes(fmt(L.total, { count: 2 })));
    assert.ok(remove());
    state.cards = []; byText(s, L.tab_session).click(); byText(s, L.tab_cards).click(); await tick();
    assert.equal(s.qa('.trainer-card').length, 0); assert.ok(s.root.textContent.includes(L.list_empty));
  } finally { s.close(); }
});

test('suggestions: the person ticks words, only ticked ones are added', async () => {
  const found = [{ term: 'jury', kind: 'word', count: 22, context: 'The jury sat.' }, { term: 'sat down', kind: 'phrase', count: 9, context: 'She sat down.' }, { term: 'hastily', kind: 'word', count: 16, context: 'She spoke hastily.' }];
  const s = screen({ handlers: { overview: () => ({ counts: counts(0, 0) }), 'root:library': () => ({ books: [{ id: 'a'.repeat(32), title: 'Alice', trashed: false, origin: 'source' }, { id: 'b'.repeat(32), title: 'Trash', trashed: true, origin: 'source' }, { id: 'c'.repeat(32), title: 'Перевод', trashed: false, origin: 'output' }] }),
    suggest: () => ({ suggestions: found }), add: (b) => ({ created: b.items.length, updated: 0, counts: counts(0, b.items.length) }) } });
  try {
    await s.mount().show(); await tick(); byText(s, L.tab_suggest).click(); await tick();
    same(s.qa('select option').map((o) => o.textContent).filter((t) => ['Alice', 'Trash', 'Перевод'].includes(t)), ['Alice']);
    assert.equal(s.q('input[type=number]').value, String(config.trainer.suggest.default_limit)); assert.equal(byText(s, L.suggest_add).hidden, true);
    byText(s, L.suggest_run).click(); await tick();
    same(s.calls.find((c) => c.name === 'suggest').body, { book_id: 'a'.repeat(32), limit: config.trainer.suggest.default_limit });
    assert.equal(s.qa('.trainer-found').length, 3); assert.equal(s.qa('.trainer-found input:checked').length, 0, 'nothing is added without a decision');
    assert.ok(s.qa('.trainer-kind').map((n) => n.textContent).includes(L.kind_phrase + ', ' + fmt(L.count_times, { count: 9 })));
    s.qa('.trainer-found input')[1].click(); s.qa('.trainer-found input')[2].click();
    byText(s, L.suggest_add).click(); await tick();
    same(s.calls.find((c) => c.name === 'add').body, { book_id: 'a'.repeat(32), items: [{ term: 'sat down', context: 'She sat down.' }, { term: 'hastily', context: 'She spoke hastily.' }] });
    assert.equal(s.qa('.trainer-found').length, 1); assert.ok(s.root.textContent.includes(fmt(L.suggest_added, { created: 2, updated: 0 })));
    byText(s, L.suggest_all).click(); assert.equal(s.qa('.trainer-found input:checked').length, 1);
  } finally { s.close(); }
});

test('suggestions: a failed request leaves no "busy" note behind and the button works again', async () => {
  const s = screen({ handlers: { overview: () => ({ counts: counts(0, 0) }), 'root:library': () => ({ books: [{ id: 'a'.repeat(32), title: 'Alice', trashed: false, origin: 'source' }] }),
    suggest: () => { throw Error('Файл сейчас недоступен.'); } } });
  try {
    await s.mount().show(); await tick(); byText(s, L.tab_suggest).click(); await tick();
    byText(s, L.suggest_run).click(); await tick();
    assert.ok(!s.root.textContent.includes(L.suggest_busy)); same(s.toasts, ['Файл сейчас недоступен.']); assert.equal(byText(s, L.suggest_run).disabled, false);
  } finally { s.close(); }
});

test('every label the screen reads exists in the configuration and the stylesheet follows the theme rules', () => {
  const source = read('static/plugins/trainer.mjs'), used = new Set([...source.matchAll(/\bL\.([a-z_]+)/g)].map((m) => m[1]));
  for (const [prefix, keys] of [['tab_', ['session', 'cards', 'suggest']], ['rate_', ['again', 'hard', 'good', 'easy']], ['kind_', ['word', 'phrase']]]) for (const k of keys) used.add(prefix + k);
  for (const name of used) assert.ok(typeof L[name] === 'string' && L[name].trim(), 'label ' + name);
  const css = read('static/plugins/trainer.css');
  assert.equal(css.match(/#[0-9a-fA-F]{3,8}\b/), null, 'no fixed colours');
  assert.match(css, /@media \(--regular\)/); assert.doesNotMatch(css, /font-size:\s*[0-9.]+px/);
  for (const rule of [/\.trainer-rate button\s*\{[^}]*min-height: calc\(var\(--control-height\)/, /\.trainer-big\s*\{[^}]*min-height: calc\(var\(--control-height\)/, /\.trainer-pick\s*\{[^}]*min-height: var\(--control-height\)/]) assert.match(css, rule);
  assert.ok(config.ui.theme.control_height >= 44, 'the theme control height is the 44px floor');
});

// ---------------------------------------------------------------- reader capture
const captureSource = read('static/reader/trainer-capture.mjs').replace('export function sentenceAround', 'function sentenceAround').replace('export async function install', 'window.installTrainer = async function install') + '\nwindow.sentenceAround = sentenceAround;';
const selectionSource = read('static/reader/selection.mjs').replace(/^import .*;$/gm, '').replace('export async function install', 'window.installSelection = async function install');
const selectionAddon = structuredClone(config.ui.reader.addons.find((a) => a.id === 'selection')); selectionAddon.annotations.enabled = false;
const BOOK = 'a'.repeat(32), CFI = { type: 'epub_cfi', value: 'epubcfi(/6/4!/4/2/2/1:0)' };

function reader({ response, installTrainerFirst = false } = {}) {
  const dom = new JSDOM(read('static/reader/index.html'), { runScripts: 'outside-only', url: 'http://127.0.0.1:8765/reader/' });
  const { window } = dom, { document } = window, requests = [];
  window.BookBridgeUI = config.ui.copy;
  window.eval(read('static/app.js'));
  window.eval(read('static/reader/anchors.mjs').replace(/^export /gm, ''));
  window.parent.postMessage = () => {};
  window.Range.prototype.getClientRects = () => [{ left: 25, top: 200, width: 150, height: 20 }];
  document.getElementById('viewerContainer').getBoundingClientRect = () => ({ left: 0, top: 0, width: 390, height: 720 });
  window.fetch = async (url, init) => {
    requests.push({ url, body: JSON.parse(init.body) });
    const value = typeof response === 'function' ? response(requests.at(-1).body) : response;
    if (value instanceof Error) throw value;
    return { ok: value.status === undefined, status: value.status || 200, json: async () => value.body || value };
  };
  window.eval(selectionSource); window.eval(captureSource);
  let sel = { anchorNode: null, focusNode: null, text: '', range: null, cleared: 0 };
  document.getSelection = () => ({ get anchorNode() { return sel.anchorNode; }, get focusNode() { return sel.focusNode; }, get rangeCount() { return sel.range ? 1 : 0; }, getRangeAt: () => sel.range, toString: () => sel.text, removeAllRanges() { sel.cleared++; sel.range = null; } });
  const page = document.getElementById('viewer').appendChild(document.createElement('div')); page.className = 'page'; page.dataset.pageNumber = '3';
  const layer = page.appendChild(document.createElement('div')); layer.className = 'textLayer';
  const paragraph = layer.appendChild(document.createElement('p'));
  const text = paragraph.appendChild(document.createTextNode('It was dark. Alice saw the White Rabbit run away, and she was curious about it! Nobody spoke.'));
  const select = (word) => {
    const start = text.data.indexOf(word), range = document.createRange(); range.setStart(text, start); range.setEnd(text, start + word.length);
    sel = { anchorNode: text, focusNode: text, text: word, range, cleared: sel.cleared }; document.dispatchEvent(new window.Event('selectionchange'));
  };
  const install = async (trainer = addon, kind = 'source') => {
    const run = [() => window.installSelection({ reader: {}, addon: selectionAddon, kind, id: BOOK, documentId: 'd'.repeat(32), selectionLimit: config.ui.quick_translation.max_chars }), () => window.installTrainer({ addon: trainer, kind, id: BOOK })];
    for (const f of installTrainerFirst ? run.reverse() : run) await f();
  };
  const button = () => document.querySelector('.selection-menu [data-action=trainer]'), message = () => document.getElementById('message').textContent;
  return { window, document, requests, select, install, button, message, text, sel: () => sel, close: () => window.close() };
}
const captured = { card: { term: 'curious', translation: 'любопытный' }, translated: true, error: '' };

test('sentenceAround returns the sentence around the selection and cuts long ones around it', () => {
  const r = reader();
  try {
    const t = 'First one. “Second, is it?” said he. Third word here! Last';
    const at = (w) => { const i = t.indexOf(w); return r.window.sentenceAround(t, i, i + w.length, 400); };
    assert.equal(at('First'), 'First one.'); assert.equal(at('it'), '“Second, is it?”', 'a closing quote ends the sentence'); assert.equal(at('said'), 'said he.'); assert.equal(at('word'), 'Third word here!'); assert.equal(at('Last'), 'Last');
    assert.equal(r.window.sentenceAround(t, t.indexOf('Third'), t.indexOf('here!') + 5, 400), 'Third word here!', 'a selection that ends with the full stop');
    assert.equal(r.window.sentenceAround('One\n\n  two   words  here.', 7, 10, 400), 'One two words here.');
    const long = 'Word '.repeat(100) + 'needle ' + 'word '.repeat(100) + '.', i = long.indexOf('needle'), cut = r.window.sentenceAround(long, i, i + 6, 80);
    assert.ok(cut.length <= 80); assert.ok(cut.includes('needle')); assert.ok(cut.startsWith('…') && cut.endsWith('…'));
  } finally { r.close(); }
});

test('the menu gets one «В тренер» action in either install order and it is skipped for disabled or non-source readers', async () => {
  for (const first of [false, true]) {
    const r = reader({ installTrainerFirst: first, response: captured });
    try {
      await r.install(); r.select('curious'); const b = r.button();
      assert.ok(b, 'button in the selection menu'); assert.equal(b.getAttribute('aria-label'), addon.labels.action); assert.equal(b.dataset.icon, 'cards');
      assert.equal(r.document.querySelectorAll('.selection-menu [data-action=trainer]').length, 1);
      r.select('Rabbit'); assert.equal(r.document.querySelectorAll('.selection-menu [data-action=trainer]').length, 1);
      assert.equal(r.document.querySelector('.selection-menu .selection-actions').lastElementChild.getAttribute('aria-label'), config.ui.copy.close, 'close stays last');
    } finally { r.close(); }
  }
  for (const [trainer, kind] of [[{ ...addon, enabled: false }, 'source'], [addon, 'output']]) {
    const r = reader({ response: captured });
    try { await r.install(trainer, kind); r.select('curious'); assert.equal(r.button(), null); assert.equal(r.window.BookBridge.selectionActions, undefined); } finally { r.close(); }
  }
  const r = reader();
  try { await assert.rejects(r.window.installTrainer({ addon: { ...addon, labels: { action: 'x' } }, kind: 'source', id: BOOK }), /labels/); await assert.rejects(r.window.installTrainer({ addon: { ...addon, capture: {} }, kind: 'source', id: BOOK }), /options/); } finally { r.close(); }
});

test('capture sends the term, the sentence and the page; the message says whether a translation arrived', async () => {
  const r = reader({ response: captured });
  try {
    await r.install(); r.select('curious'); r.button().click(); await tick();
    assert.equal(r.requests.length, 1); assert.equal(r.requests[0].url, '/api/trainer/capture');
    same(r.requests[0].body, { term: 'curious', context: 'Alice saw the White Rabbit run away, and she was curious about it!', book_id: BOOK, position: { type: 'pdf_page', value: 2 } });
    assert.equal(r.message(), fmt(addon.labels.saved, { term: 'curious', translation: 'любопытный' }));
    assert.equal(r.sel().cleared, 1, 'the selection is cleared'); assert.equal(r.document.querySelector('.selection-menu').hidden, true);
  } finally { r.close(); }
});

test('capture without a translation is visible, and a failed request reports the error', async () => {
  const none = reader({ response: { card: { term: 'curious', translation: '' }, translated: false, error: 'Модель не запущена.' } });
  try { await none.install(); none.select('curious'); none.button().click(); await tick(); assert.equal(none.message(), fmt(addon.labels.saved_no_translation, { term: 'curious', reason: 'Модель не запущена.' })); } finally { none.close(); }
  const bad = reader({ response: { status: 400, body: { error: 'Книга не найдена.' } } });
  try { await bad.install(); bad.select('curious'); bad.button().click(); await tick(); assert.equal(bad.message(), addon.labels.error + ': Книга не найдена.'); } finally { bad.close(); }
  const offline = reader({ response: new Error('network down') });
  try { await offline.install(); offline.select('curious'); offline.button().click(); await tick(); assert.ok(offline.message().startsWith(addon.labels.error)); } finally { offline.close(); }
});

test('EPUB selections use the last reported location and the nearest paragraph; long terms are refused', async () => {
  const r = reader({ response: captured });
  try {
    await r.install(); r.window.dispatchEvent(new r.window.CustomEvent(r.window.BookBridge.events.location, { detail: { location: CFI, caption: 'Раздел 1' } }));
    const body = r.document.body, first = body.appendChild(r.document.createElement('p')), node = first.appendChild(r.document.createTextNode('Before. The curious cat sat still. After.'));
    const range = r.document.createRange(); range.setStart(node, node.data.indexOf('curious')); range.setEnd(node, node.data.indexOf('curious') + 7);
    r.window.dispatchEvent(new r.window.CustomEvent(r.window.BookBridge.events.selectionLocal, { detail: { text: 'curious', range, root: body, scope: 'epub:4' } }));
    r.button().click(); await tick();
    same(r.requests[0].body, { term: 'curious', context: 'The curious cat sat still.', book_id: BOOK, position: CFI });
    const long = 'x'.repeat(addon.capture.term_max_chars + 1);
    r.window.dispatchEvent(new r.window.CustomEvent(r.window.BookBridge.events.selectionLocal, { detail: { text: long, range, root: body, scope: 'epub:4' } }));
    r.button().click(); await tick();
    assert.equal(r.requests.length, 1, 'nothing is sent for a too long selection'); assert.equal(r.message(), fmt(addon.labels.too_long, { count: addon.capture.term_max_chars }));
  } finally { r.close(); }
});

test('the message disappears after message_ms', async () => {
  const r = reader({ response: captured });
  try {
    await r.install({ ...addon, capture: { ...addon.capture, message_ms: 150 } }); r.select('curious'); r.button().click(); await tick();
    assert.notEqual(r.message(), ''); await wait(250); assert.equal(r.message(), '');
  } finally { r.close(); }
});
