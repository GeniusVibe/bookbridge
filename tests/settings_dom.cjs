// tests/settings_dom.cjs — DOM behavior unit tests for the settings dialog.
// Node 22, CommonJS, jsdom 26.1.0 (no new package.json deps). No network: fetch is faked.
'use strict';
const fs = require('fs');
const path = require('path');
const { createRequire } = require('module');
const assert = require('assert/strict');

const ROOT = path.resolve(__dirname, '..');
const MODULE = process.env.BOOKBRIDGE_TEST_MODULES
  || path.resolve(ROOT, '..', '..', 'work', 'ui-test-tooling', 'node_modules', 'jsdom');
let jsdom;
try { jsdom = require(MODULE); }
catch { jsdom = require(createRequire(path.join(ROOT, 'package.json')).resolve('jsdom')); }

const manifest=JSON.parse(fs.readFileSync(path.join(ROOT,'config.json'),'utf8')).plugins.builtins.find(p=>p.id==='workspace');
const html=fs.readFileSync(path.join(ROOT,'static',manifest.template),'utf8');
const coreSource=fs.readFileSync(path.join(ROOT,'static','app.js'),'utf8');
const appSource=fs.readFileSync(path.join(ROOT,'static',manifest.frontend),'utf8');
const fileConfig = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));

const clone = (v) => (globalThis.structuredClone || ((o) => JSON.parse(JSON.stringify(o))))(v);
const jsonEq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const flush = () => new Promise((r) => setImmediate(r));

// Normalize: a grouped row stays; a legacy flat row becomes a single-panel group.
const groupsOf = (sections) => sections.map((s) => (s.panels ? s : { ...s, panels: [{ id: s.id }] }));
// Legacy flat catalog derived by flattening the actual grouped catalog (no second copy of the mapping).
const flatOf = (sections) => groupsOf(sections).flatMap((g) => g.panels.map((p) => ({ id: p.id, label: p.label ?? g.label })));

async function main() {
  let passed = 0;
  const pass = () => { passed++; };

  // Persisted server-side fixture state: successful POST /api/config replaces the config;
  // failed POST persists nothing. /api/state always serves the current persisted body.
  const originalGroups = clone(fileConfig.ui.settings_sections);
  const persisted = { config: clone(fileConfig) };
  persisted.config.ui.settings_sections = flatOf(originalGroups); // boot in legacy-flat mode first
  persisted.config.plugins = persisted.config.plugins || { catalog: [] };
  for (const entry of [{ id: 'py-sample', enabled: true }, { id: 'py-broken', enabled: false }]) {
    if (!persisted.config.plugins.catalog.some((x) => x.id === entry.id)) persisted.config.plugins.catalog.push(entry);
  }
  persisted.config.ui.reader.addons = [
    { id: 'addon-notes', label: 'Сноски EPUB', module: 'notes.mjs', enabled: true },
    { id: 'addon-ocr', label: 'PDF OCR', module: 'ocr.mjs', enabled: false },
  ];
  const pluginRows = () => [
    { id: 'py-sample', label: 'Плагин примеров', installed: true, trusted_native: true, message: 'Готов.',
      enabled: !!persisted.config.plugins.catalog.find((x) => x.id === 'py-sample')?.enabled },
    { id: 'py-broken', label: 'Недоступный плагин', installed: false, trusted_native: false, message: 'Не установлен.',
      enabled: !!persisted.config.plugins.catalog.find((x) => x.id === 'py-broken')?.enabled },
  ];

  const configPosts = [];
  const BOOK_ID = 'c'.repeat(32);
  const positionPosts = [];
  let failNext = false;
  let failPluginsNext = false;
  let configHold = false, configRelease = null;
  const respond = (ok, obj) => ({ ok, status: ok ? 200 : 500, json: async () => obj });
  let holdState=false,releaseState,fixtureJobs=[];let submittedJob;const localCalls=[];let localModels=[],localFailure=false,localReads=0,holdLocal=false,releaseLocal,localReadFailure=false,stateExtra={};const requestCounts={};
  const fakeFetch = async (input, init = {}) => {
    const p = new URL(String(input), 'http://127.0.0.1:8765').pathname;requestCounts[p]=(requestCounts[p]||0)+1;
    if (p === '/api/state') {
      const c = clone(persisted.config);
      const response=respond(true, {
        config: c, jobs: clone(fixtureJobs), accounts: [], offline: [], installation: { state: 'idle', message: '' },
        keys: {}, active_account: null, auth_status: {}, busy: false,
        capabilities: { theme_fonts:Object.keys(c.ui.theme.font_labels), fields: Object.fromEntries(Object.entries(c.ui.fields).map(([id,r])=>[id,r.theme_range?{...r,minimum:14,maximum:60}:r])), djvu: false, theme_ranges: { font_size: [14, 20], control_height: [44, 60], radius: [4, 24] } },
        provider_status: c.providers.map((pr) => ({ id: pr.id, state: 'stopped', connection: pr.type, local: !!pr.local, model_name: pr.model || pr.label, message: '' })),...clone(stateExtra),
      });
      if(holdState){holdState=false;return new Promise(resolve=>{releaseState=()=>resolve(response);});}
      return response;
    }
    if (p === '/api/local') {localReads++;const response=respond(!localReadFailure,localReadFailure?{error:'Local read failed'}:{hardware:{architecture:'x86_64',ram_gb:8,macos:'13'},models:clone(localModels),runtime_installed:true,starting:false,running:false,loaded:null});if(holdLocal){holdLocal=false;return new Promise(resolve=>{releaseLocal=()=>resolve(response);});}return response;}
    if (p.startsWith('/api/local/')) {localCalls.push([p,JSON.parse(init.body||'{}')]);return respond(!localFailure,localFailure?{error:'Model action failed'}:{ok:true});}
    if (p === '/api/jobs') {submittedJob=JSON.parse(init.body);return respond(true,{id:'fixture-job',name:'Fixture.txt',state:'queued',format:'txt',target:'ru',source:'en'});}
    if (p === '/api/models') return respond(true, { models: [] });
    if (p === '/api/queue') return respond(true, { text: '' });
    if (p === '/api/plugins') {
      if (failPluginsNext) { failPluginsNext = false; return respond(false, { error: 'Имитация сбоя списка плагинов.' }); }
      return respond(true,{groups:clone(persisted.config.plugins.groups),extensions:[...pluginRows().map(r=>({...r,kind:'native',required:false,blocked:!r.installed||!r.trusted_native})),...persisted.config.ui.reader.addons.map(r=>({...r,kind:'addon',blocked:false})),...persisted.config.ui.reader.engines.map(r=>({...r,kind:'engine',blocked:false}))]});
    }
    if(p==='/api/extensions/toggle'){const b=JSON.parse(init.body),next=clone(persisted.config);const rows=b.kind==='native'?next.plugins.catalog:next.ui.reader[b.kind==='addon'?'addons':'engines'];rows.find(r=>r.id===b.id).enabled=b.enabled;configPosts.push(next);if(configHold)await new Promise(r=>{configRelease=r;});if(failNext)return respond(false,{error:'Имитация сбоя сохранения.'});persisted.config=next;return respond(true,{ok:true});}
    if (p === '/api/config') {
      const body = JSON.parse(init.body);
      configPosts.push(body);
      if (configHold) await new Promise((r) => { configRelease = r; });
      if (failNext) return respond(false, { error: 'Имитация сбоя сохранения.' });
      persisted.config = clone(body);
      return respond(true, { ok: true });
    }
    if (p === '/api/library/book') return respond(true, { id: BOOK_ID, position: 2, pages: 3 });
    if (p === '/api/file') return respond(true, { id: BOOK_ID, state: 'ready', format: 'pdf', name: 'Book.pdf', pages: 3, characters: 100 });
    if (p === '/api/library/position') { positionPosts.push(JSON.parse(init.body)); return respond(true, { ok: true }); }
    throw new Error('Unexpected fetch: ' + p);
  };

  const dom = new jsdom.JSDOM(html, { runScripts: 'outside-only', url: 'http://127.0.0.1:8765/', pretendToBeVisual: true });
  const w = dom.window, d = w.document;
  try {
    w.fetch = fakeFetch;
    w.structuredClone = clone;
    w.matchMedia = w.matchMedia || (() => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }));
    w.HTMLElement.prototype.scrollIntoView = function () {};
    w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
    w.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
    w.setInterval = () => 0; // avoid poll timers
    let topChanged; d.querySelector('.top').getBoundingClientRect = () => ({height: 96});
    w.ResizeObserver = class { constructor(callback) { topChanged = callback; } observe() { topChanged(); } };

    // Single eval: app.js plus a test-only export sharing its lexical scope.
    w.BookBridgeUI=persisted.config.ui.copy;w.eval(coreSource);
    w.eval(appSource + '\n;window.__test = { refresh: (...a) => refresh(...a), applyTheme, renderSettingsSections, selectSettingsSection, getState: () => state, numericFields, loadMainModels, api, setFile: f => { file=f; }, loadLocalModels, openLibraryBook, getPreview: () => preview, loadPlugins: (...a) => loadPlugins(...a) };');
    assert.equal(d.documentElement.style.getPropertyValue('--top-bar-height'), '96px');
    const t = w.__test;
    assert.ok(t && typeof t.renderSettingsSections === 'function' && typeof t.selectSettingsSection === 'function');
    pass();

    await t.refresh(true);
    await flush();
    assert.ok(d.querySelector('.app-layout > .view-tabs'));
    assert.ok(d.querySelector('.app-layout > main'));
    assert.equal(d.querySelectorAll('#openLibraryPicker svg').length, 1);
    assert.equal(d.getElementById('openLibraryPicker').getAttribute('aria-label'), persisted.config.ui.library.picker_open);
    assert.equal(d.getElementById('openAllAnnotations').hidden, true);
    assert.equal(d.querySelectorAll('.library-toolbar .library-actions').length, 1);
    const oldStyle = d.querySelector('link[href^="/style.css"]').getAttribute('href');assert.equal(oldStyle,'/style.css','initial state must not reload server styles');
    const changed = clone(persisted.config); changed.ui.breakpoints.compact += 1;
    t.applyTheme(changed);
    assert.notEqual(d.querySelector('link[href^="/style.css"]').getAttribute('href'), oldStyle);
    assert.ok(d.querySelector('link[href^="/components.css"]').getAttribute('href').includes('?v='));

    const panelIds = [...d.querySelectorAll('[data-panel]')].map((n) => n.dataset.panel).sort();
    const noDupIds = () => { const ids = [...d.querySelectorAll('[id]')].map((n) => n.id); assert.equal(new Set(ids).size, ids.length); };
    const visibleGroups = () => [...d.querySelectorAll('[data-settings-group]')].filter((g) => !g.classList.contains('hidden'));
    const eachPanelCoveredOnce = () => {
      for (const id of panelIds) {
        const nodes = [...d.querySelectorAll(`[data-panel="${id}"]`)];
        assert.equal(nodes.length, 1, id);
        assert.equal(nodes[0].closest('[data-settings-group]') !== null, true, id);
      }
    };

    // --- Legacy flat catalog (derived from the real grouped one) normalizes to one panel per group ---
    let sections = t.getState().config.ui.settings_sections;
    assert.ok(jsonEq(sections.map((s) => s.id), flatOf(originalGroups).map((s) => s.id)));
    let groups = groupsOf(sections);
    assert.equal(d.querySelectorAll('.settings-nav [data-tab]').length, groups.length);
    assert.equal(visibleGroups().length, 1);
    eachPanelCoveredOnce();
    noDupIds();
    pass();

    // --- Restore the original grouped catalog from config.json and re-render ---
    persisted.config.ui.settings_sections = clone(originalGroups);
    await t.refresh(true);
    await flush();
    sections = t.getState().config.ui.settings_sections;
    assert.ok(jsonEq(sections, originalGroups));
    groups = groupsOf(sections);
    assert.equal(groups.length, originalGroups.length);
    assert.equal(d.querySelectorAll('.settings-nav [data-tab]').length, groups.length);
    assert.equal(visibleGroups().length, 1);
    eachPanelCoveredOnce();
    noDupIds();
    // Collapsed members start closed.
    for (const g of groups) for (const m of g.panels) {
      const det = d.querySelector(`[data-panel="${m.id}"]`).closest('details');
      if (m.collapsed) { assert.notEqual(det, null, m.id); assert.equal(det.open, false, m.id); }
    }
    pass();

    // Open the dialog (real handler) and type unsaved values.
    d.getElementById('settingsButton').click();
    await flush();
    assert.equal(d.getElementById('settings').open, true);
    // One markup for both sizes: opening shows the section list; a row drills in, the back button returns.
    {
      const dialog = d.getElementById('settings'), rows = [...dialog.querySelectorAll('.settings-nav [data-tab]')];
      assert.equal(dialog.dataset.view, 'list');
      assert.equal(dialog.querySelectorAll('.dialog-head > [data-dialog-close]').length, 1);
      assert.equal(d.getElementById('settingsSection'), null);
      rows[1].click();
      assert.equal(dialog.dataset.view, 'detail');
      assert.equal(dialog.querySelectorAll('.settings-nav [aria-current]').length, 1);
      assert.equal(dialog.querySelector('.settings-nav [aria-current]').dataset.tab, rows[1].dataset.tab);
      assert.equal(dialog.querySelectorAll('[data-settings-group]:not(.hidden)').length, 1);
      d.getElementById('settingsBack').click();
      assert.equal(dialog.dataset.view, 'list');
    }
    d.getElementById('glossary').value = 'Morpheus = Морфеус';
    d.getElementById('apiKey').value = 'sk-test-unsaved';
    const fontSizeNode = d.getElementById('fontSize');
    pass();

    // Navigate all groups, then legacy member aliases: owning group visible + its details open.
    for (const g of groups) t.selectSettingsSection(g.id);
    for (const alias of ['models', 'offline', 'plan']) {
      t.selectSettingsSection(alias);
      const panel = d.querySelector(`[data-panel="${alias}"]`);
      const group = panel.closest('[data-settings-group]');
      assert.equal(group.classList.contains('hidden'), false, alias);
      const det = panel.closest('details');
      if (det) assert.equal(det.open, true, alias);
    }
    pass();

    // Repeated renders: no growth, no duplicate IDs, typed values and node identity preserved.
    const groupCount = d.querySelectorAll('[data-settings-group]').length;
    const detailsCount = d.querySelectorAll('[data-settings-group] details').length;
    for (let i = 0; i < 3; i++) {
      t.renderSettingsSections();
      assert.equal(d.querySelectorAll('[data-settings-group]').length, groupCount);
      assert.equal(d.querySelectorAll('[data-settings-group] details').length, detailsCount);
      noDupIds();
      assert.equal(d.getElementById('glossary').value, 'Morpheus = Морфеус');
      assert.equal(d.getElementById('apiKey').value, 'sk-test-unsaved');
      assert.equal(d.getElementById('fontSize') === fontSizeNode, true);
    }
    assert.equal(visibleGroups().length, 1);
    pass();

    // Select collapsed offline member: owning local-model group visible, details open.
    t.selectSettingsSection(groups[0].id);
    t.selectSettingsSection('models');
    assert.equal(d.querySelector('[data-panel="models"]').closest('[data-settings-group]').classList.contains('hidden'), false);
    t.selectSettingsSection('offline');
    assert.equal(d.querySelector('[data-panel="offline"]').closest('details').open, true);
    pass();

    // configJson is read-only inspection.
    t.selectSettingsSection('config');
    assert.equal(d.getElementById('configJson').readOnly, true);
    pass();

    // Config-driven label rename propagates to the section list, then is reverted.
    const renamed = t.getState().config.ui.settings_sections[0];
    const oldLabel = renamed.label;
    renamed.label = 'Проверка связей';
    t.renderSettingsSections();
    const tab = [...d.querySelectorAll('[data-tab]')].find((b) => b.dataset.tab === renamed.id);
    assert.equal(tab.textContent, 'Проверка связей');
    renamed.label = oldLabel;
    t.renderSettingsSections();
    pass();

    // saveLayout: failed POST must NOT mutate state.config; success sends a changed clone and persists.
    const cfgBefore = clone(t.getState().config);
    d.getElementById('fontSize').value = '12';
    d.getElementById('glossary').value = 'Morpheus = Морфеус';
    failNext = true;
    await d.getElementById('saveLayout').onclick();
    assert.ok(jsonEq(t.getState().config, cfgBefore));
    pass();
    failNext = false;
    await d.getElementById('saveLayout').onclick();
    const sent = configPosts[configPosts.length - 1];
    assert.equal(sent.layout.font_size, 12);
    assert.deepEqual(sent.translation.glossary, { Morpheus: 'Морфеус' });
    // Consolidation persisted server-side: next /api/state reflects it.
    await t.refresh();
    assert.equal(t.getState().config.layout.font_size, 12);
    pass();

    // saveConfig: ignores the read-only JSON text, uses workers/batchChars fields, preserves providers.
    d.getElementById('workers').value = '5';
    d.getElementById('batchChars').value = '7000';
    d.getElementById('configJson').value = d.getElementById('configJson').value.replace('"BookBridge"', '"TAMPERED"');
    await d.getElementById('saveConfig').onclick();
    await flush();
    const sentCfg = configPosts[configPosts.length - 1];
    assert.equal(sentCfg.app.name, fileConfig.app.name);
    assert.equal(sentCfg.translation.workers, 5);
    assert.equal(sentCfg.translation.batch_chars, 7000);
    assert.equal(sentCfg.providers.length, fileConfig.providers.length);
    assert.ok(jsonEq(t.getState().config.ui.settings_sections, originalGroups)); // grouped catalog survived refresh(true)
    pass();

    // --- Reader addons: data-driven rows from ui.reader.addons, correct labels/enabled state. ---
    await t.loadPlugins();
    await flush();
    const addonCheckbox = (id) => d.querySelector(`#pluginList [data-addon-id="${id}"] input[type="checkbox"]`);
    assert.equal(addonCheckbox('addon-notes').checked, true, 'addon-notes enabled from config');
    assert.equal(addonCheckbox('addon-ocr').checked, false, 'addon-ocr disabled from config');
    assert.equal(d.querySelector('#pluginList [data-addon-id="addon-notes"] strong').textContent, 'Сноски EPUB');
    assert.equal(d.querySelector('#pluginList [data-addon-id="addon-ocr"] strong').textContent, 'PDF OCR');
    pass();

    // off -> on: saves a clone of the freshest config with only the matching addon.enabled flipped.
    const beforeOn = clone(t.getState().config);
    assert.equal(beforeOn.translation.workers, 5); // persisted by the earlier saveConfig scenario
    addonCheckbox('addon-ocr').click();
    await flush();
    const sentOn = configPosts[configPosts.length - 1];
    const expectedOn = clone(beforeOn);
    expectedOn.ui.reader.addons.find((a) => a.id === 'addon-ocr').enabled = true;
    assert.ok(jsonEq(sentOn, expectedOn));
    assert.ok(jsonEq(t.getState().config, expectedOn));
    pass();

    // on -> off: symmetric, unrelated values (workers, settings_sections) survive.
    addonCheckbox('addon-notes').click();
    await flush();
    const sentOff = configPosts[configPosts.length - 1];
    const expectedOff = clone(expectedOn);
    expectedOff.ui.reader.addons.find((a) => a.id === 'addon-notes').enabled = false;
    assert.ok(jsonEq(sentOff, expectedOff));
    assert.ok(jsonEq(t.getState().config, expectedOff));
    assert.ok(jsonEq(sentOff.ui.settings_sections, originalGroups));
    pass();

    // Pending save blocks another toggle: no second POST until the first settles.
    configHold = true;
    addonCheckbox('addon-ocr').click(); // true -> false, request held in flight
    await flush();
    const postsAtHold = configPosts.length;
    const blocked = addonCheckbox('addon-notes');
    assert.equal(blocked.disabled, true, 'addon controls disabled while a config save is pending');
    blocked.click();
    await flush();
    assert.equal(configPosts.length, postsAtHold, 'no double submit while pending');
    configHold = false;
    assert.equal(typeof configRelease, 'function', 'held POST actually reached the mock');
    { const release = configRelease; configRelease = null; release(); }
    await flush(); await flush();
    assert.equal(configPosts.length, postsAtHold, 'blocked toggle was not submitted later');
    assert.equal(addonCheckbox('addon-notes').disabled, false, 'controls re-enabled after pending save');
    assert.equal(addonCheckbox('addon-notes').checked, false, 'blocked toggle did not change state');
    pass();

    // Failed save restores the visible checkbox and state.config.
    const beforeFail = clone(t.getState().config);
    assert.equal(beforeFail.ui.reader.addons.find((a) => a.id === 'addon-ocr').enabled, false);
    failNext = true;
    addonCheckbox('addon-ocr').click(); // false -> true, save fails, restores previous state
    await flush();
    failNext = false;
    assert.equal(addonCheckbox('addon-ocr').checked, beforeFail.ui.reader.addons.find((a) => a.id === 'addon-ocr').enabled, 'visible checkbox restored after failed save');
    assert.ok(jsonEq(t.getState().config, beforeFail));
    assert.equal(addonCheckbox('addon-notes').disabled, false, 'controls re-enabled after failed save');
    pass();

    // Existing Python plugin installed/trusted guards still hold.
    const cardOf = (label) => [...d.querySelectorAll('#pluginList article')].find((c) => c.querySelector('strong').textContent === label);
    const toggleOf=label=>cardOf(label).querySelector('input[type=checkbox]');
    assert.equal(toggleOf('Плагин примеров').disabled, false, 'installed trusted plugin can be toggled');
    assert.equal(toggleOf('Недоступный плагин').disabled, true, 'unavailable plugin toggle is guarded');
    // Toggling the installed/trusted Python plugin uses the same serialized save path:
    // exactly one POST, only the matching catalog flag flips, controls stay usable.
    const beforePy = clone(t.getState().config);
    assert.equal(beforePy.plugins.catalog.find((x) => x.id === 'py-sample').enabled, true);
    const postsBeforePy = configPosts.length;
    toggleOf('Плагин примеров').click();
    await flush();
    assert.equal(configPosts.length, postsBeforePy + 1, 'exactly one config POST');
    const postsAfterPy = configPosts.length;
    await flush();
    assert.equal(configPosts.length, postsAfterPy, 'still exactly one config POST');
    const expectedPy = clone(beforePy);
    expectedPy.plugins.catalog.find((x) => x.id === 'py-sample').enabled = false;
    const sentPy = configPosts[configPosts.length - 1];
    assert.ok(jsonEq(sentPy, expectedPy));
    assert.ok(jsonEq(t.getState().config, expectedPy));
    assert.equal(toggleOf('Плагин примеров').disabled, false, 'controls usable after python toggle');
    assert.equal(toggleOf('Недоступный плагин').disabled, true, 'unavailable plugin remains disabled');
    pass();

    // Save succeeds, follow-up /api/plugins read fails: the committed toggle must NOT be
    // rolled back in state/config or on the actual checkbox (no false rollback).
    const beforeReadFail = clone(t.getState().config);
    assert.equal(beforeReadFail.ui.reader.addons.find((a) => a.id === 'addon-ocr').enabled, false);
    const ocrBox = addonCheckbox('addon-ocr');
    assert.equal(ocrBox.checked, false);
    const postsBeforeReadFail = configPosts.length;
    failPluginsNext = true;
    ocrBox.click(); // false -> true; POST /api/config and refresh succeed, nested loadPlugins GET fails
    await flush();
    failPluginsNext = false;
    assert.equal(configPosts.length, postsBeforeReadFail + 1, 'config save went through');
    const expectedReadFail = clone(beforeReadFail);
    expectedReadFail.ui.reader.addons.find((a) => a.id === 'addon-ocr').enabled = true;
    assert.ok(jsonEq(t.getState().config, expectedReadFail), 'state.config keeps committed toggle');
    assert.ok(jsonEq(persisted.config, expectedReadFail), 'persisted config keeps committed toggle');
    assert.equal(addonCheckbox('addon-ocr').checked, true, 'actual checkbox keeps committed value (no false rollback)');
    assert.equal(addonCheckbox('addon-ocr').disabled, false, 'controls usable after read failure');
    // Explicit successful reload restores the normal list from persisted state.
    await t.loadPlugins();
    await flush();
    assert.equal(addonCheckbox('addon-ocr').checked, true, 'checkbox matches persisted flag after reload');
    assert.equal(addonCheckbox('addon-ocr').disabled, false, 'checkbox remains usable after reload');
    pass();

    // --- Reading integration: opening a library book routes a fresh-position PDF reader and
    // persists scroll position only from trusted same-origin reader messages (security contract). ---
    t.getState().config.ui.library.position_delay_ms = 1;
    await t.openLibraryBook({ id: BOOK_ID, position: 0 }); // stale argument; fresh API metadata wins
    assert.equal(d.body.dataset.view, 'read');
    const frame = d.querySelector('#previewBody iframe.pdf-reader');
    await t.openLibraryBook({id:BOOK_ID});assert.equal(d.querySelector('#previewBody iframe.pdf-reader'),frame,'reopening live book retains its reader and current position');
    const src = new URL(frame.src, 'http://127.0.0.1:8765');
    assert.equal(src.searchParams.get('page'), '3'); // position 2 from /api/library/book → page+1
    const readerMessage = (over = {}) => new w.MessageEvent('message', {
      origin: over.origin ?? 'http://127.0.0.1:8765',
      source: over.source ?? frame.contentWindow,
      data: { type: 'bookbridge:position', kind: 'source', id: BOOK_ID, page: 1, ...over.data },
    });
    const rejected = [
      { origin: 'https://evil.example' },   // wrong origin
      { source: w },                        // wrong source window
      { data: { id: 'x'.repeat(32) } },     // wrong book id
      { data: { kind: 'output' } },         // wrong preview kind
      { data: { page: 1.5 } },              // non-integer page
    ];
    for (const over of rejected) w.dispatchEvent(readerMessage(over));
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(positionPosts.length, 0);
    w.dispatchEvent(readerMessage());
    await new Promise((r) => setTimeout(r, 10)); // > position_delay_ms
    assert.deepEqual(positionPosts, [{ id: BOOK_ID, page: 1 }]);
    assert.equal(t.getPreview().page, 1);
    t.getPreview().kind = 'output';
    w.dispatchEvent(readerMessage());
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(positionPosts.length, 1); // unchanged
    pass();

    // Real rendering and handlers against explicit model-state API fixtures.
    const model={id:'fixture-ready',name:'Fixture model',installed:true,loaded:false,size:1e9,recommended_ram_gb:4,license:'Apache-2.0',source_url:'https://example.org/model'};
    localModels=[model,{...model,id:'fixture-running',loaded:true},{...model,id:'fixture-new',installed:false},{...model,id:'fixture-partial',installed:false,partial_bytes:500000},{...model,id:'fixture-busy',installed:false,download:{state:'downloading',bytes:5,total:10,message:'Downloading 50%'}},{...model,id:'fixture-large',recommended_ram_gb:32}];
    await t.loadLocalModels();
    const card=id=>[...d.querySelectorAll('#localModels article')].find(e=>e.dataset.model===id);
    const action=(id,key)=>card(id).querySelector('[data-model-action="'+key+'"]');
    assert.equal(card(model.id).querySelector('details').open,false);
    assert.ok(card(model.id).querySelector('details a'));assert.equal(card(model.id).querySelector('a').closest('details').open,false);
    const disclosure=card(model.id).querySelector('details');disclosure.open=true;disclosure.querySelector('summary').focus();await t.loadLocalModels();
    assert.equal(card(model.id).querySelector('details').open,true);assert.equal(d.activeElement,card(model.id).querySelector('summary'));
    action(model.id,'action_delete_model_file').focus();await t.loadLocalModels();assert.equal(d.activeElement,action(model.id,'action_delete_model_file'));
    assert.equal(action(model.id,'action_delete_model_file').textContent,'');assert.equal(action(model.id,'action_delete_model_file').getAttribute('aria-label'),fileConfig.ui.copy.action_delete_model_file);
    assert.ok(card('fixture-busy').querySelector('progress'));assert.ok(card('fixture-busy').textContent.includes('Downloading 50%'));
    assert.equal(action('fixture-large','action_launch_and_select').disabled,true);
    const routes=[['fixture-new','action_download','download'],['fixture-partial','action_resume_download','download'],['fixture-busy','action_pause_download','cancel'],['fixture-running','action_stop','stop'],[model.id,'action_launch_and_select','start'],[model.id,'action_delete_model_file','delete']];
    for(const [id,key,route] of routes){action(id,key).click();for(let i=0;i<15;i++)await flush();assert.equal(localCalls.at(-1)[0],'/api/local/'+route);if(route!=='stop')assert.equal(localCalls.at(-1)[1].id,id);}
    assert.equal(t.getState().config.providers.find(p=>p.managed).model,model.id);
    localFailure=true;action(model.id,'action_delete_model_file').click();for(let i=0;i<15;i++)await flush();
    assert.equal(d.getElementById('settingsMessage').textContent,'Model action failed');assert.equal(action(model.id,'action_delete_model_file').disabled,false);pass();
    // The numeric schema is the only mapping between controls and config paths.
    const rules=t.getState().capabilities.fields,originalWorkers=rules.workers;rules.workers={...originalWorkers,path:['fixture','value']};
    const isolated={fixture:{value:3}},root=d.querySelector('[data-panel=config]');
    const other=rules.batchChars;delete rules.batchChars;t.numericFields(isolated,root);assert.equal(d.getElementById('workers').value,'3');
    d.getElementById('workers').value='7';t.numericFields(isolated,root,true);assert.equal(isolated.fixture.value,7);rules.workers=originalWorkers;rules.batchChars=other;pass();
    assert.equal(d.querySelectorAll('#checkQuality').length,1);assert.equal(d.getElementById('checkQuality').closest('[data-panel]').dataset.panel,'quality');
    d.getElementById('checkQuality').checked=false;d.getElementById('saveReview').click();for(let i=0;i<15;i++)await flush();assert.equal(t.getState().config.quality.enabled,false);
    d.getElementById('checkQuality').checked=true; // unsaved form must not alter a job
    t.setFile({id:'d'.repeat(32),state:'ready'});d.getElementById('startButton').disabled=false;d.getElementById('startButton').click();for(let i=0;i<15;i++)await flush();assert.equal(submittedJob.check_quality,false);pass();
    assert.deepEqual([...d.getElementById('themeFont').options].map(o=>o.value),Object.keys(fileConfig.ui.theme.font_labels));
    assert.equal(d.querySelectorAll('[data-copy="font_serif"]').length,0);
    {const copyText=t.getState().config.ui.copy,hints=[...d.querySelectorAll('.hint[data-copy^="help_"]')];assert.ok(hints.length>=12);for(const hint of hints)assert.equal(hint.textContent,copyText[hint.dataset.copy]);assert.equal(d.querySelectorAll('details.help,[data-help]').length,0);}pass();
    const apiProvider=t.getState().config.providers.find(p=>!p.managed&&!['chatgpt','argos'].includes(p.type));
    if(apiProvider){d.getElementById('provider').value=apiProvider.id;d.getElementById('provider').dispatchEvent(new w.Event('change'));await flush();assert.equal(d.getElementById('connectionEditor').hidden,false);assert.equal(d.getElementById('connectionEditor').open,false);}
    d.getElementById('provider').value='__new__';d.getElementById('provider').dispatchEvent(new w.Event('change'));await flush();assert.equal(d.getElementById('connectionEditor').open,true);pass();
    fixtureJobs=[{id:'history-fixture',name:'Example',state:'queued',format:'pdf',source:'en',target:'ru',provider_label:'Local',mode:'full'}];
    await t.refresh();const history=d.querySelector('#historyList .history-row');history.querySelector('button').focus();await t.refresh();assert.equal(d.querySelector('#historyList .history-row'),history);assert.equal(d.activeElement,history.querySelector('button'));
    fixtureJobs=[];await t.refresh();assert.equal(d.getElementById('historyList').children.length,0);pass();
    holdState=true;const stale=t.refresh();await flush();const originalName=persisted.config.app.name;persisted.config.app.name=originalName+' updated';await t.refresh();releaseState();await stale;assert.equal(t.getState().config.app.name,persisted.config.app.name);persisted.config.app.name=originalName;await t.refresh();pass();
    // Unchanged polls preserve real nodes and focused controls; updated data/copy still render.
    stateExtra={accounts:[{id:'a',email:'Reader',enabled:true}],active_account:null,offline:[{name:'English → Russian'}]};await t.refresh();
    const account=d.querySelector('#accounts .account'),language=d.querySelector('#installedLanguages p'),status=d.querySelector('#modelStatus strong');account.querySelector('button').focus();
    await t.refresh();assert.equal(d.querySelector('#accounts .account'),account);assert.equal(d.querySelector('#installedLanguages p'),language);assert.equal(d.querySelector('#modelStatus strong'),status);assert.equal(d.activeElement,account.querySelector('button'));
    stateExtra.accounts[0].email='Updated reader';stateExtra.offline[0].name='Russian → English';await t.refresh();assert.ok(d.querySelector('#accounts').textContent.includes('Updated reader'));assert.equal(d.querySelector('#installedLanguages p').textContent,'Russian → English');
    const oldSelect=persisted.config.ui.copy.action_select;persisted.config.ui.copy.action_select='Select fixture';await t.refresh();assert.equal(d.querySelector('#accounts .account button').textContent,'Select fixture');persisted.config.ui.copy.action_select=oldSelect;stateExtra={};await t.refresh();pass();
    // User cabinet: config-driven summary rows from existing state, one row per configured setting, no second editors.
    {
      persisted.config.translation.provider=persisted.config.providers[0].id;await t.refresh();await flush();
      const cabinet=t.getState().config.ui.cabinet;
      assert.ok(cabinet && cabinet.rows.length>=4);
      t.selectSettingsSection('cabinet');
      const rows=[...d.querySelectorAll('#cabinetList .cabinet-row')];
      assert.equal(rows.length,cabinet.rows.length);
      for(const row of cabinet.rows){
        const button=rows.find(b=>b.dataset.cabinet===row.id);
        assert.ok(button,row.id);assert.ok(button.textContent.includes(row.label),row.id);
        if(row.id==='bookbridge'){
          // External row: a plain link to the Worker cabinet from config, never a section switch.
          assert.equal(button.tagName,'A');assert.equal(button.href,cabinet.auth_url);assert.equal(button.target,'_blank');assert.ok(button.rel.includes('noopener'));
          assert.equal(button.onclick,null);
          assert.ok(button.getAttribute('aria-label').startsWith(row.label+': '));
          assert.equal(button.title,cabinet.auth_url);
        } else {
          assert.equal(button.getAttribute('aria-label'),row.label+': '+button.title);
          assert.ok(button.title.length>0,row.id);
        }
      }
      const account=d.querySelector('#cabinetList [data-cabinet="account"]');
      assert.equal(account.querySelector('.value').textContent,persisted.config.ui.copy.status_needs_login);
      const lockedProvider=t.getState().config.providers.find(p=>p.id===t.getState().config.translation.provider);
      const translator=d.querySelector('#cabinetList [data-cabinet="translator"]');
      assert.ok(translator.title.startsWith(lockedProvider.model||lockedProvider.label),translator.title);
      assert.ok(translator.title.includes(','),translator.title);
      const languages=d.querySelector('#cabinetList [data-cabinet="languages"]');
      assert.ok(languages.title.includes('→'),languages.title);
      const appearance=d.querySelector('#cabinetList [data-cabinet="appearance"]');
      assert.ok(appearance.title.includes(','),appearance.title);
      assert.equal(d.getElementById('cabinetHint').textContent,cabinet.hint);
      // Unchanged poll preserves cabinet nodes and focus; a changed account email re-renders only the value.
      account.focus();await t.refresh();assert.equal(d.querySelector('#cabinetList [data-cabinet="account"]'),account);assert.equal(d.activeElement,account);
      stateExtra={accounts:[{id:'cabinet-active',email:'cabinet@example.invalid',enabled:true}],active_account:'cabinet-active'};
      await t.refresh();
      assert.equal(d.querySelector('#cabinetList [data-cabinet="account"] .value').textContent,'cabinet@example.invalid');
      stateExtra={};await t.refresh();
      // A row opens the owning section (single editor), including member panels inside closed disclosures.
      appearance.click();assert.equal(d.querySelector('[data-panel="appearance"]').closest('[data-settings-group]').classList.contains('hidden'),false);
      t.selectSettingsSection('cabinet');
      d.querySelector('#cabinetList [data-cabinet="languages"]').click();
      assert.equal(d.querySelector('[data-panel="offline"]').closest('details').open,true);
      t.selectSettingsSection('cabinet');
      d.querySelector('#cabinetList [data-cabinet="translator"]').click();
      assert.equal(d.querySelector('[data-panel="connections"]').closest('[data-settings-group]').classList.contains('hidden'),false);
      pass();
    }
    // Hidden settings do not fetch a plugin catalog; opening that section still does.
    d.getElementById('settings').close();const pluginsBefore=requestCounts['/api/plugins'];t.selectSettingsSection('plugins');await flush();assert.equal(requestCounts['/api/plugins'],pluginsBefore);
    d.getElementById('settingsButton').click();for(let i=0;i<10;i++)await flush();assert.ok(requestCounts['/api/plugins']>pluginsBefore);pass();
    // Two overlapping consumers share only the pending read; failure never sticks.
    localFailure=false;d.getElementById('provider').value=t.getState().config.providers.find(p=>p.managed).id;
    holdLocal=true;let reads=localReads;const pendingModels=t.loadLocalModels(),pendingMain=t.loadMainModels();await flush();assert.equal(localReads,reads+1);releaseLocal();await Promise.all([pendingModels,pendingMain]);
    localReadFailure=true;await assert.rejects(t.loadLocalModels(),/Local read failed/);localReadFailure=false;reads=localReads;await t.loadLocalModels();assert.equal(localReads,reads+1);pass();
    // A response preceding a model mutation cannot replace the refreshed list.
    holdLocal=true;const staleModels=t.loadLocalModels();await flush();await t.api('/api/local/stop',{});localModels=[{...model,name:'Fresh model state'}];await t.loadLocalModels();releaseLocal();await staleModels;assert.ok(d.getElementById('localModels').textContent.includes('Fresh model state'));pass();
    console.log('PASS ' + passed);
  } finally {
    w.close();
  }
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
