// Custom fonts in the appearance panel: book text only, blob: only, honest about PDF.
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const root=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.reader;
const addon=cfg.addons.find(a=>a.id==='appearance'),fonts=cfg.addons.find(a=>a.id==='fonts'),L=fonts.labels;
const tick=()=>new Promise(r=>setTimeout(r)),settle=async()=>{for(let i=0;i<4;i++)await tick();},ID='a'.repeat(64),OTHER='b'.repeat(64);
const row=(id=ID,name='Литера',css='woff2')=>({id,name,style:'Regular',format:'woff2',bytes:1000,css,mime:'font/woff2',ext:'.woff2'});

async function open({engine='epub',stored=[row()],saved={},failFile=false,failList=false,upload=null}={}){
 const dom=new JSDOM(fs.readFileSync(path.join(root,'static/reader/index.html'),'utf8'),{runScripts:'outside-only',url:'http://127.0.0.1:8765/reader/index.html'}),w=dom.window,d=w.document;
 w.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.copy;w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));
 const state={stored:[...stored],posts:[],fetches:[],revoked:[]},tokens=Object.fromEntries(addon.themes.filter(t=>t.id!=='auto').map(t=>[t.id,{'color-surface':t.surface,'color-ink':t.ink}]));
 const request=async(url,body,error)=>{
  if(url==='/api/reader_fonts/list'){if(failList)throw Error(error);return {fonts:state.stored};}
  if(url==='/api/reader_fonts/remove'){state.stored=state.stored.filter(f=>f.id!==body.id);return {fonts:state.stored};}
  if(body)state.posts.push(structuredClone(body));
  return {values:{...addon.defaults,...saved},overrides:saved,tokens};
 };
 w.BookBridge={...w.BookBridge,request};w.matchMedia=()=>({matches:false,addEventListener(){}});
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
 d.documentElement.dataset.readerEngine=engine;
 const real={fetch:globalThis.fetch,create:URL.createObjectURL,revoke:URL.revokeObjectURL};let made=0;
 URL.createObjectURL=()=>'blob:http://127.0.0.1:8765/font-'+(++made);URL.revokeObjectURL=url=>state.revoked.push(url);
 globalThis.fetch=async(url,init={})=>{
  state.fetches.push({url,init});
  if(url.startsWith('/api/reader_fonts/file'))return failFile?{ok:false,status:400}:{ok:true,blob:async()=>new Blob(['font'])};
  if(url==='/api/reader_fonts/upload'){const reply=upload?.(state);return {ok:!reply?.error,json:async()=>reply};}
  throw Error('unexpected fetch '+url);
 };
 Object.assign(globalThis,{window:w,document:d,CustomEvent:w.CustomEvent,getComputedStyle:w.getComputedStyle.bind(w)});
 // Same order and engine filter as loader.mjs, which is what the panel relies on.
 for(const a of cfg.addons.filter(a=>a.enabled&&['fonts','appearance'].includes(a.id)&&(!a.engines||a.engines.includes(engine))))await (await import('../static/reader/'+a.module)).install({addon:a,reader:cfg});
 const button=value=>d.querySelector(`#readerAppearance [aria-label="${addon.labels.font}"] [data-value="${value}"]`);
 const chapter=()=>{const doc=new JSDOM('<html><head></head><body><p>Текст</p><code>x</code></body></html>').window.document;w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.contentReady,{detail:{root:doc.body}}));return doc;};
 const css=doc=>doc.getElementById('bookbridge-appearance').textContent;
 const input=d.querySelector('#readerAppearance input[type=file]'),status=d.querySelector('#readerAppearance .reader-setting [role=status]');
 const choose=file=>{Object.defineProperty(input,'files',{value:[file],configurable:true});input.onchange();};
 return {w,d,state,button,chapter,css,input,status,choose,close(){Object.assign(URL,{createObjectURL:real.create,revokeObjectURL:real.revoke});globalThis.fetch=real.fetch;dom.window.close();for(const k of ['window','document','CustomEvent','getComputedStyle'])delete globalThis[k];}};
}

test('a saved font reaches the chapter as a blob: face and never the interface',async()=>{
 const f=await open({saved:{font:fonts.id_prefix+ID}});try{
  const css=f.css(f.chapter()),family=fonts.family_prefix+ID;
  assert.ok(css.includes(`@font-face{font-family:"${family}";src:url("blob:http://127.0.0.1:8765/font-1") format("woff2")`),css);
  assert.ok(css.includes(`font-family:"${family}", ${fonts.fallback_stack}!important`));assert.ok(css.includes(':not(code):not(pre)'),'code keeps its own font');
  assert.ok(!css.includes('/api/'),'the chapter CSP has no self source, so a server URL would be blocked');
  assert.equal([...f.d.querySelectorAll('style')].some(n=>n.textContent.includes('@font-face')),false,'the interface document receives no face');
  assert.equal(f.d.documentElement.style.fontFamily,'');assert.equal(f.state.fetches.length,1,'bytes are fetched once');
 }finally{f.close();}
});

test('catalog fonts keep working and custom ones join the same single choice',async()=>{
 const f=await open();try{
  assert.ok(f.button('book'));assert.equal(f.button(fonts.id_prefix+ID).textContent,'Литера Regular');assert.equal(f.state.fetches.length,0,'nothing downloads until the font is chosen');
  f.button(fonts.id_prefix+ID).click();await settle();
  assert.deepEqual(f.state.posts.at(-1),{overrides:{font:fonts.id_prefix+ID}});assert.equal(f.button(fonts.id_prefix+ID).getAttribute('aria-pressed'),'true');
  const doc=f.chapter();assert.ok(f.css(doc).includes('@font-face'));
  f.button('sans').click();await tick();assert.ok(!f.css(doc).includes('@font-face'),'the live chapter drops the face with the choice');
 }finally{f.close();}
});

test('upload posts the raw file, adds the font, selects it and reports it',async()=>{
 const added=row(OTHER,'Новая'),f=await open({stored:[],upload:s=>{s.stored.push(added);return {font:added,duplicate:false,fonts:s.stored};}});try{
  assert.equal(f.input.hidden,true);for(const format of fonts.formats)assert.ok(f.input.accept.includes(format.ext));
  const file=new Blob(['bytes']);f.choose(file);await settle();
  const call=f.state.fetches.find(c=>c.url==='/api/reader_fonts/upload');assert.equal(call.init.method,'POST');assert.equal(call.init.body,file);assert.equal(Object.keys(call.init.headers).some(k=>/name/i.test(k)),false,'the file name is not sent');
  assert.equal(f.status.textContent,L.uploaded);assert.equal(f.button(fonts.id_prefix+OTHER).getAttribute('aria-pressed'),'true');assert.deepEqual(f.state.posts.at(-1),{overrides:{font:fonts.id_prefix+OTHER}});
 }finally{f.close();}
});

test('a duplicate selects the existing font and says so',async()=>{
 const f=await open({upload:s=>({font:s.stored[0],duplicate:true,fonts:s.stored})});try{
  f.choose(new Blob(['x']));await settle();assert.equal(f.status.textContent,L.duplicate);assert.equal(f.d.querySelectorAll(`[data-value="${fonts.id_prefix+ID}"]`).length,1);
 }finally{f.close();}
});

test('refusals show the server message; an oversized file never leaves the browser',async()=>{
 const f=await open({upload:()=>({error:L.restricted})});try{
  f.choose(new Blob(['x']));await settle();assert.equal(f.status.textContent,L.restricted);assert.equal(f.status.hidden,false);
  const before=f.state.fetches.length;f.choose({size:fonts.max_bytes+1});await tick();assert.equal(f.state.fetches.length,before);assert.equal(f.status.textContent,L.too_large.replace('{limit}',String(Math.floor(fonts.max_bytes/1048576))));
 }finally{f.close();}
});

test('removing the chosen font falls back, revokes its URL and forgets the choice',async()=>{
 const f=await open({saved:{font:fonts.id_prefix+ID}});try{
  const doc=f.chapter(),remove=f.d.querySelector(`#readerAppearance [aria-label="${L.remove.replace('{name}','Литера Regular')}"]`);assert.ok(remove);remove.click();await settle();
  assert.deepEqual(f.state.posts.at(-1),{overrides:{}});assert.equal(f.button(fonts.id_prefix+ID),null);assert.deepEqual(f.state.revoked,['blob:http://127.0.0.1:8765/font-1']);assert.ok(!f.css(doc).includes('@font-face'));assert.equal(f.button(addon.defaults.font).getAttribute('aria-pressed'),'true');
 }finally{f.close();}
});

test('failures leave the book readable and visible in the panel',async()=>{
 const f=await open({saved:{font:fonts.id_prefix+ID},failFile:true});try{
  const css=f.css(f.chapter());assert.ok(!css.includes('@font-face'));assert.ok(css.includes(fonts.fallback_stack));
  assert.equal(f.d.querySelector('#readerAppearance [role=status]').textContent,addon.labels.error);
 }finally{f.close();}
 const g=await open({saved:{font:fonts.id_prefix+ID},failList:true});try{
  assert.ok(g.css(g.chapter()).includes(addon.fonts.find(x=>x.id===addon.defaults.font).stack),'an unknown stored font falls back to the default');assert.equal(g.status.textContent,L.error);
 }finally{g.close();}
});

test('a row with a malformed identity is dropped before it can reach CSS',async()=>{
 const f=await open({stored:[row('x"}body{color:red}'),row(OTHER,'Хорошая')]});try{
  assert.deepEqual([...f.d.querySelectorAll(`#readerAppearance [aria-label="${addon.labels.font}"] button`)].map(b=>b.dataset.value).filter(v=>v.startsWith(fonts.id_prefix)),[fonts.id_prefix+OTHER]);
 }finally{f.close();}
});

test('PDF neither loads the addon nor pretends: the panel says it plainly',async()=>{
 const f=await open({engine:'pdf'});try{
  assert.equal(f.w.BookBridge.readerFonts,undefined);assert.equal(f.input,null);assert.equal(f.button('book'),null);
  const hint=f.d.querySelector('#readerAppearance .reader-setting-hint').textContent;assert.equal(hint,addon.labels.fixed_hint);assert.match(hint,/Свои шрифты/);assert.match(hint,/опорные буквы/);
 }finally{f.close();}
});

test('every converted format shares the EPUB engine, so one addon covers them all',()=>{
 const epub=cfg.engines.find(e=>e.id==='epub');for(const format of ['epub','fb2','docx','txt'])assert.ok(epub.formats.includes(format),format);
 assert.deepEqual(fonts.engines,['epub']);assert.match(L.hint,/EPUB, FB2, DOCX и TXT/);assert.match(L.hint,/PDF/);
 assert.ok(cfg.addons.findIndex(a=>a.id==='fonts')<cfg.addons.findIndex(a=>a.id==='appearance'),'the panel reads the rows during its own install');
});
