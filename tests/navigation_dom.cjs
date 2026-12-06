const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const reader=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))).ui.reader,addon=reader.addons.find(a=>a.id==='navigation');
const wait=()=>new Promise(r=>setTimeout(r,reader.gestures.double_click_ms+30));
test('tap zones navigate; center, selection, links, drags and double clicks do not',async()=>{
 const dom=new JSDOM('<nav></nav><button id="previous"></button><button id="next"></button><main id="readingSurface"><div id="viewerContainer"><p id="text">Hello reader</p><a href="#" id="link">Link</a></div></main>',{runScripts:'outside-only'});const w=dom.window,d=w.document;w.eval(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'));
 Object.assign(global,{window:w,document:d,parent:w,location:w.location});
 let prev=0,next=0;d.getElementById('previous').onclick=()=>prev++;d.getElementById('next').onclick=()=>next++;
 d.getElementById('readingSurface').getBoundingClientRect=()=>({left:0,width:400});
 const {install}=await import('../static/reader/navigation.mjs');await install({addon,reader,kind:'source',documentId:'a'.repeat(32)});
 const target=d.getElementById('text');function event(type,x,node=target){node.dispatchEvent(new w.MouseEvent(type,{bubbles:true,clientX:x,clientY:100,button:0}));}
 event('pointerdown',380);event('pointerup',380);await wait();assert.equal(next,1);
 event('pointerdown',20);event('pointerup',20);await wait();assert.equal(prev,1);
 event('pointerdown',200);event('pointerup',200);event('pointerdown',380,d.getElementById('link'));event('pointerup',380,d.getElementById('link'));event('pointerdown',380);event('pointerup',330);await wait();assert.equal(next,1);
 event('pointerdown',380);event('pointerup',380);event('dblclick',380);await wait();assert.equal(next,1);
 event('pointerdown',380);event('pointerup',380);d.dispatchEvent(new w.Event('bookbridge:annotation-activate'));await wait();assert.equal(next,1,'annotation action cancels pending page turn');
 const range=d.createRange();range.selectNodeContents(target);d.getSelection().addRange(range);event('pointerdown',380);event('pointerup',380);await wait();assert.equal(next,1);
 d.getSelection().removeAllRanges();const {readerPaperBox}=await import('../static/reader/paper.mjs');
 for(const format of reader.paper.formats.filter(f=>f.id!=='screen')){
  const box=readerPaperBox(format,390,740,reader.paper.inset);d.getElementById('readingSurface').getBoundingClientRect=()=>({left:0,width:390});
  const before=next;event('pointerdown',box.left+box.width-2);event('pointerup',box.left+box.width-2);await wait();assert.equal(next,before+1);
  d.getElementById('previous').click();assert.ok(prev>1);
  const margin=d.getElementById('readingSurface');event('pointerdown',388,margin);event('pointerup',388,margin);await wait();assert.equal(next,before+2,'the margin beside a narrowed column still turns the page');next--;
  const frame=d.createElement('iframe');d.getElementById('viewerContainer').append(frame);frame.getBoundingClientRect=()=>({left:box.left+8,width:box.width-16});const inside=frame.contentDocument;inside.body.textContent='Paper chapter';
  w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.contentReady,{detail:{root:inside.body,frame}}));
  const press=type=>inside.body.dispatchEvent(new frame.contentWindow.MouseEvent(type,{bubbles:true,clientX:box.width-17,clientY:100,button:0}));press('pointerdown');press('pointerup');await wait();assert.equal(next,before+2);frame.remove();
 }
 dom.window.close();for(const k of ['window','document','parent','location'])delete global[k];
});
