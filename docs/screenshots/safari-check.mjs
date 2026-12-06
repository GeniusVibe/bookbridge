// Safari engine (WebKit) pass over BookBridge: Mac and iPhone/iPad sizes, every reader format.
import { webkit, devices } from 'playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
const [base = 'http://127.0.0.1:8765', out = 'shots'] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const books = { epub: '7ce7fa207b2e434198c1cb256095c8cb', fb2: '19437f858c4c45fcab109dc99d3e20c6', docx: '54a1f63ce2a44bc3853a40ba63ce8b4f', pdf: '0d9d44c961e24443a84da514c5983d92', txt: '1f8adc0bc8514004aaa937e591129b27' };
const engine = (k) => (k === 'pdf' ? 'pdf' : 'epub');
const pages = [['library', '/'], ...Object.entries(books).map(([k, id]) => [k, `/reader/index.html?kind=source&id=${id}&page=1&engine=${engine(k)}&book=${id}`])];
const profiles = {
  'macbook-air-1440': { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 },
  'macbook-1280': { viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 },
  'ipad': devices['iPad (gen 7)'],
  'iphone': devices['iPhone 15'],
};
const AUDIT = () => {
  const d = document, W = d.documentElement.clientWidth, s = d.getElementById('readingSurface'), pane = d.getElementById('viewerContainer');
  const frame = d.querySelector('#viewer iframe');
  let text = 0; try { text = (frame?.contentDocument?.body?.innerText || d.querySelector('.textLayer, .pdfViewer')?.innerText || d.body.innerText).trim().length; } catch { }
  const r = pane?.getBoundingClientRect(), sr = s?.getBoundingClientRect();
  return { scrollX: d.documentElement.scrollWidth - W, surfaceOverflowY: s ? s.scrollHeight - s.clientHeight : null,
    sheet: r && sr ? { w: Math.round(r.width), h: Math.round(r.height), fitsY: r.bottom <= sr.bottom + 1 && r.top >= sr.top - 1, share: +(r.width / W).toFixed(2) } : null,
    text, font: getComputedStyle(d.body).fontFamily.slice(0, 60), canvases: d.querySelectorAll('canvas').length };
};
const rows = [];
const browser = await webkit.launch();
for (const [pname, profile] of Object.entries(profiles)) {
  const ctx = await browser.newContext({ ...profile, locale: 'ru-RU' });
  for (const [name, path] of pages) {
    const page = await ctx.newPage(), errors = [];
    page.on('pageerror', (e) => errors.push(String(e.message).slice(0, 120)));
    page.on('console', (m) => m.type() === 'error' && errors.push(m.text().slice(0, 120)));
    const t0 = Date.now();
    try { await page.goto(base + path, { waitUntil: 'load', timeout: 30000 }); } catch (e) { errors.push('goto ' + e.message.slice(0, 80)); }
    await page.waitForTimeout(name === 'library' ? 3500 : 4500);
    const audit = await page.evaluate(AUDIT).catch((e) => ({ error: e.message }));
    await page.screenshot({ path: `${out}/${pname}-${name}.png` });
    rows.push({ profile: pname, page: name, ms: Date.now() - t0, errors: errors.slice(0, 3), ...audit });
    console.log(JSON.stringify(rows.at(-1)));
    await page.close();
  }
  await ctx.close();
}
await browser.close();
writeFileSync(`${out}/report.json`, JSON.stringify(rows, null, 1));
