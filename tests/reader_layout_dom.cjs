const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const root=path.resolve(__dirname,'..');
for(const desktop of [false,true])test(`reading takes the whole screen only with a reader frame; desktop=${desktop}`,()=>{
 const dom=new JSDOM('<body data-view="read" data-reader-frame="true"><header class="top"><a class="brand"><img><span>Book</span></a></header><nav class="view-tabs"><button>Library</button></nav><main><div class="reader"><div class="reader-toolbar">Title</div><div class="preview-body"></div></div></main></body>'),d=dom.window.document;
 try{
  const sheet=d.createElement('style');sheet.textContent=fs.readFileSync(path.join(root,'static/style.css'),'utf8');d.head.append(sheet);
  const flatten=rules=>[...rules].map(r=>r.media?(r.conditionText==='(--regular)'&&desktop||r.conditionText==='(--large)'&&desktop||r.conditionText==='(--compact)'&&!desktop?flatten(r.cssRules):''):r.cssText).join('\n');
  const active=flatten(sheet.sheet.cssRules);sheet.textContent=active;
  const css=node=>dom.window.getComputedStyle(d.querySelector(node));
  for(const node of ['.top','.view-tabs','.reader-toolbar'])assert.equal(css(node).display,'none',node);assert.equal(css('.reader').position,'fixed');assert.equal(css('.reader').height,'100dvh');
  delete d.body.dataset.readerFrame;assert.notEqual(css('.top').display,'none','a preview without a reader keeps the way back');
  d.body.dataset.readerFrame='true';d.body.dataset.view='translate';assert.equal(css('.reader-toolbar').display,'flex');assert.equal(css('.view-tabs').position,desktop?'sticky':'fixed');
 }finally{dom.window.close();}
});
