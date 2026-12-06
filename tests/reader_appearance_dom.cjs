const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const root=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.reader,addon=cfg.addons.find(a=>a.id==='appearance');
const pick=(rows,id)=>rows.find(r=>r.id===id),night=pick(addon.themes,'night'),paper=pick(addon.themes,'paper');
const tick=()=>new Promise(r=>setTimeout(r));
function server({fail=false,saved={}}={}){
 const posts=[],tokens=Object.fromEntries(addon.themes.filter(t=>t.id!=='auto').map(t=>[t.id,{'color-surface':t.surface,'color-ink':t.ink}]));
 const request=async(url,body,error)=>{assert.equal(url,'/api/reader/appearance');if(body===undefined&&fail)throw Error(error);if(body){posts.push(structuredClone(body));if(fail)throw Error(error);}return {values:{...addon.defaults,...saved},overrides:saved,tokens};};
 return {posts,request};
}
async function open({engine='epub',prefersDark=false,...options}={}){
 const dom=new JSDOM(fs.readFileSync(path.join(root,'static/reader/index.html'),'utf8'),{runScripts:'outside-only',url:'http://127.0.0.1:8765/reader/index.html'}),w=dom.window,d=w.document;
 w.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.copy;w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));
 const api=server(options);w.BookBridge={...w.BookBridge,request:api.request};
 w.matchMedia=()=>({matches:prefersDark,addEventListener(){}});
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
 d.documentElement.dataset.readerEngine=engine;
 Object.assign(globalThis,{window:w,document:d,CustomEvent:w.CustomEvent,getComputedStyle:w.getComputedStyle.bind(w)});
 const {install}=await import('../static/reader/appearance.mjs');await install({addon,reader:cfg});
 const events=[];w.addEventListener(w.BookBridge.events.appearance,e=>events.push(e.detail));
 const button=(group,value)=>d.querySelector(`#readerAppearance [aria-label="${addon.labels[group]}"] [data-value="${value}"]`);
 return {w,d,api,events,button,root:d.documentElement,close(){dom.window.close();for(const k of ['window','document','CustomEvent','getComputedStyle'])delete globalThis[k];}};
}
test('chapter rules keep the publisher font by default, protect code and fixed layouts',async()=>{
 const {chapterCss}=await import('../static/reader/appearance.mjs');
 const base={theme:paper,font:pick(addon.fonts,'book'),spacing:pick(addon.spacings,'normal'),align:pick(addon.aligns,'book'),hyphens:true};
 const css=chapterCss(base);assert.ok(css.includes('body{font-family:'+base.font.stack+';}'),'book fonts win over the fallback');assert.ok(!css.includes('text-align'));assert.ok(css.includes('hyphens:auto'));assert.ok(!css.includes('color:inherit'));
 const forced=chapterCss({...base,font:pick(addon.fonts,'sans'),align:pick(addon.aligns,'justify'),hyphens:false});assert.ok(forced.includes(':not(code):not(pre)'));assert.ok(forced.includes('text-align:justify!important'));assert.ok(!forced.includes('hyphens:auto'));
 const dark=chapterCss({...base,theme:night});assert.ok(dark.includes('color:inherit!important'),'hard-coded black text stays readable on a dark page');assert.ok(dark.includes(':not(img)'));
 const fixed=chapterCss({...base,theme:night,fixed:true});assert.ok(fixed.includes(night.surface));assert.ok(!fixed.includes('line-height')&&!fixed.includes('font-family'),'fixed layout keeps its own geometry');
});
test('tokens reach every engine; only reflowable engines get typography and a measure',async()=>{
 const epub=await open();try{
  assert.equal(epub.root.dataset.readerTheme,addon.auto_themes.light);assert.equal(epub.root.style.getPropertyValue('--color-surface'),paper.surface);assert.equal(epub.root.dataset.readerDark,'false');
  assert.ok(Number(epub.root.dataset.readerMeasure)>0);assert.ok(epub.button('font','serif'));
  assert.equal(epub.d.getElementById('appearanceToggle').nextElementSibling.id,'tocToggle');
 }finally{epub.close();}
 const pdf=await open({engine:'pdf',prefersDark:true});try{
  assert.equal(pdf.root.dataset.readerTheme,addon.auto_themes.dark);assert.equal(pdf.root.style.getPropertyValue('--reader-page-filter'),night.page_filter);assert.equal(pdf.root.dataset.readerMeasure,undefined);
  assert.equal(pdf.button('font','serif'),null);assert.ok(pdf.button('theme','night'));assert.equal(pdf.d.querySelector('.reader-setting-hint').textContent,addon.labels.fixed_hint);
 }finally{pdf.close();}
});
test('a theme repaints in place, layout choices reflow, defaults are not stored, reset clears',async()=>{
 const f=await open();try{
  f.button('theme','night').click();await tick();assert.deepEqual(f.events,[{reflow:false}]);assert.deepEqual(f.api.posts.at(-1),{overrides:{theme:'night'}});assert.equal(f.root.dataset.readerDark,'true');
  assert.equal(f.button('theme','night').getAttribute('aria-pressed'),'true');assert.equal(f.button('theme','paper').getAttribute('aria-pressed'),'false');
  const before=Number(f.root.dataset.readerMeasure);f.button('margin','wide').click();await tick();assert.deepEqual(f.events.at(-1),{reflow:true});assert.ok(Number(f.root.dataset.readerMeasure)<before);
  f.button('margin',addon.defaults.margin).click();await tick();assert.deepEqual(f.api.posts.at(-1),{overrides:{theme:'night'}},'returning to a default drops the override');
  const count=f.events.length;f.button('theme','night').click();await tick();assert.equal(f.events.length,count,'an unchanged value does nothing');
  f.d.querySelector('#readerAppearance .quiet').click();await tick();assert.deepEqual(f.api.posts.at(-1),{overrides:{}});assert.equal(f.root.dataset.readerDark,'false');assert.deepEqual(f.events.at(-1),{reflow:true});
 }finally{f.close();}
});
test('chapters receive one live style element and follow later changes',async()=>{
 const f=await open({saved:{theme:'sepia'}});try{
  const chapter=new JSDOM('<html><head></head><body><p>Text</p></body></html>').window.document;
  const ready=detail=>f.w.dispatchEvent(new f.w.CustomEvent(f.w.BookBridge.events.contentReady,{detail}));
  ready({root:chapter.body});ready({root:chapter.body});assert.equal(chapter.querySelectorAll('#bookbridge-appearance').length,1);
  const style=chapter.getElementById('bookbridge-appearance');assert.ok(style.textContent.includes(pick(addon.themes,'sepia').surface));
  f.button('theme','night').click();await tick();assert.ok(style.textContent.includes(night.surface));
  const fixed=new JSDOM('<html><head></head><body></body></html>').window.document;ready({root:fixed.body,fixed:true});assert.ok(!fixed.getElementById('bookbridge-appearance').textContent.includes('line-height'));
  f.button('spacing','loose').click();await tick();assert.ok(!fixed.getElementById('bookbridge-appearance').textContent.includes('line-height'),'fixed stays fixed after a change');
 }finally{f.close();}
});
test('size row presses the engine buttons instead of keeping a second font state',async()=>{
 const f=await open();try{
  let pressed=0;f.d.getElementById('larger').disabled=false;f.d.getElementById('larger').onclick=()=>pressed++;
  const zoom=f.d.getElementById('zoom');zoom.innerHTML='<option selected>18 px</option>';f.d.getElementById('appearanceToggle').click();
  const dialog=f.d.getElementById('readerAppearance');assert.equal(dialog.open,true);assert.equal(dialog.querySelector('.reader-zoom output').textContent,'18 px');
  dialog.querySelector(`.reader-zoom [aria-label="${cfg.labels.larger}"]`).click();assert.equal(pressed,1);
 }finally{f.close();}
});
test('a failed load or save leaves the book readable and reports it in the panel',async()=>{
 const f=await open({fail:true});try{
  const status=f.d.querySelector('#readerAppearance [role=status]');assert.equal(status.hidden,false);assert.equal(status.textContent,addon.labels.error);assert.ok(f.d.getElementById('appearanceToggle'));
  f.button('spacing','loose').click();await tick();await tick();assert.equal(f.events.length,1);assert.equal(status.hidden,false);
 }finally{f.close();}
});
test('measure narrows only the screen format and scales with spread columns',async()=>{
 const {readerPaperBox}=await import('../static/reader/paper.mjs'),screen=cfg.paper.formats.find(p=>p.id==='screen'),a4=cfg.paper.formats.find(p=>p.id==='a4');
 assert.deepEqual(readerPaperBox(screen,1280,800,cfg.paper.inset,1,672),{width:672,height:800-2*cfg.paper.inset,scale:1,left:304,top:cfg.paper.inset},'the sheet rests on the desk with an even gap');
 assert.equal(readerPaperBox(screen,1280,800,cfg.paper.inset,2,672).width,1280-2*cfg.paper.inset);
 assert.deepEqual(readerPaperBox(screen,390,740,cfg.paper.inset,1,672),{width:390,height:740,scale:1,left:0,top:0},'a phone keeps its full width');
 assert.deepEqual(readerPaperBox(a4,1280,800,cfg.paper.inset,1,672),readerPaperBox(a4,1280,800,cfg.paper.inset),'a sheet keeps its physical size');
});
