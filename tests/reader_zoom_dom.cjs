const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{pathToFileURL}=require('node:url');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const ROOT=path.resolve(__dirname,'..'),reader=JSON.parse(fs.readFileSync(path.join(ROOT,'config.json'))).ui.reader;
const tick=ms=>new Promise(r=>setTimeout(r,ms)),load=name=>import(pathToFileURL(path.join(ROOT,'static/reader',name)).href),near=(a,b)=>Math.abs(a-b)<1e-9;
async function fixture(run,html='<button id="zoomHud" type="button" hidden></button><div id="target"></div>'){
 const dom=new JSDOM(html,{url:'http://localhost/',runScripts:'outside-only'}),w=dom.window,previous={window:global.window,document:global.document};Object.assign(global,{window:w,document:w.document});
 try{await run({w,d:w.document});}finally{for(const [k,v] of Object.entries(previous))if(v===undefined)delete global[k];else global[k]=v;w.close();}
}
// jsdom has no PointerEvent: a mouse event carries the pointer fields.
const pointer=(w,type,props)=>{const e=new w.MouseEvent(type,{bubbles:true,cancelable:true,...props});Object.defineProperties(e,{pointerType:{value:props.pointerType||'touch'},pointerId:{value:props.pointerId||1}});return e;};
const wheel=(w,target,init)=>{const e=new w.WheelEvent('wheel',{bubbles:true,cancelable:true,clientX:10,clientY:20,...init});target.dispatchEvent(e);return e;};
// A stand-in for an engine: it keeps one scale and records what it was asked for.
function engine(extra={}){
 const cfg={...structuredClone(reader),zoom:{...reader.zoom,hud_ms:120,settle_ms:60,...extra.zoom}},log={apply:[],settle:0,reset:0};let value=1;
 return {cfg,log,set value(v){value=v;},get value(){return value},options:{reader:cfg,min:.5,max:3,current:()=>value,apply:(v,x,y)=>{value=v;log.apply.push([v,x,y]);},settle:()=>{log.settle++;},reset:()=>{log.reset++;value=1;},...extra.options}};
}

test('zoom: ctrl+wheel always zooms around the cursor, scaled by speed, clamped, and shows a self-hiding percentage',()=>fixture(async({w,d})=>{
 const {createReaderZoom}=await load('zoom.mjs'),e=engine({options:{canWheel:()=>false}}),zoom=createReaderZoom(e.options),target=d.getElementById('target'),hud=d.getElementById('zoomHud'),Z=e.cfg.zoom;zoom.bind(target);
 assert.equal(hud.hidden,true);const ev=wheel(w,target,{deltaY:-100,ctrlKey:true});
 assert.equal(ev.defaultPrevented,true,'the browser must not zoom the whole page');assert.equal(e.log.apply.length,1);assert.ok(near(e.log.apply[0][0],Math.exp(100*Z.wheel_speed)));assert.deepEqual(e.log.apply[0].slice(1),[10,20]);
 assert.equal(hud.hidden,false);assert.equal(hud.textContent,Math.round(e.value*100)+'%');
 wheel(w,target,{deltaY:100,ctrlKey:true});assert.ok(near(e.value,1),'the opposite turn comes back to where it started');
 wheel(w,target,{deltaY:-1e6,ctrlKey:true});assert.equal(e.value,3,'never above max');assert.equal(hud.textContent,'300%');wheel(w,target,{deltaY:1e6,ctrlKey:true});assert.equal(e.value,.5,'never below min');
 wheel(w,target,{deltaY:-3,deltaMode:1,ctrlKey:true});assert.ok(near(e.value,.5*Math.exp(3*Z.wheel_line_px*Z.wheel_speed)),'line-based wheels count in configured pixels per line');
 await tick(Z.hud_ms+80);assert.equal(hud.hidden,true);
}));
test('zoom: a plain wheel zooms only when the config allows it and the engine says the view can take it',()=>fixture(async({w,d})=>{
 const {createReaderZoom}=await load('zoom.mjs'),hud=d.getElementById('zoomHud'),fresh=()=>{const t=d.createElement('div');d.body.append(t);hud.hidden=true;return t;};
 for(const [plain,can,zooms] of [[true,true,true],[true,false,false],[false,true,false],[false,false,false]]){
  const e=engine({zoom:{wheel_plain:plain},options:{canWheel:()=>can}}),target=fresh();createReaderZoom(e.options).bind(target);
  const ev=wheel(w,target,{deltaY:-100});assert.equal(ev.defaultPrevented,zooms,'plain='+plain+' can='+can);assert.equal(e.log.apply.length,zooms?1:0);assert.equal(hud.hidden,!zooms);
  wheel(w,target,{deltaY:-100,ctrlKey:true});assert.equal(e.log.apply.length,zooms?2:1,'ctrl does not depend on either');
 }
 // canWheel is read on every wheel, so a mode switch takes effect at once.
 let pages=true;const e=engine({options:{canWheel:()=>pages}}),target=fresh();createReaderZoom(e.options).bind(target);wheel(w,target,{deltaY:-100});pages=false;assert.equal(wheel(w,target,{deltaY:-100}).defaultPrevented,false);assert.equal(e.log.apply.length,1);
 const open=engine(),spare=fresh();createReaderZoom(open.options).bind(spare);assert.equal(wheel(w,spare,{deltaY:-100}).defaultPrevented,true,'without canWheel the view always accepts the wheel');
}));
test('zoom: changes are settled once after the gesture goes quiet, and again after the next one',()=>fixture(async({w,d})=>{
 const {createReaderZoom}=await load('zoom.mjs'),e=engine(),Z=e.cfg.zoom,target=d.getElementById('target');createReaderZoom(e.options).bind(target);
 for(let i=0;i<4;i++){wheel(w,target,{deltaY:-40,ctrlKey:true});await tick(Z.settle_ms/3);}assert.equal(e.log.settle,0,'not while the wheel is still turning');assert.equal(e.log.apply.length,4);
 await tick(Z.settle_ms+80);assert.equal(e.log.settle,1,'exactly once');await tick(Z.settle_ms+40);assert.equal(e.log.settle,1);
 wheel(w,target,{deltaY:-40,ctrlKey:true});await tick(Z.settle_ms+80);assert.equal(e.log.settle,2);
}));
test('zoom: two touch pointers pinch around their midpoint; one finger, a mouse, a third finger and a lifted finger do not',()=>fixture(async({w,d})=>{
 const {createReaderZoom}=await load('zoom.mjs'),e=engine(),zoom=createReaderZoom(e.options),target=d.getElementById('target'),at=(type,id,x,y,extra={})=>{const p=pointer(w,type,{pointerId:id,clientX:x,clientY:y,...extra});target.dispatchEvent(p);return p;};zoom.bind(target);
 assert.equal(zoom.busy,false);at('pointerdown',1,100,100);at('pointermove',1,150,100);assert.equal(e.log.apply.length,0,'one finger is a pan or a swipe');assert.equal(zoom.busy,false);at('pointermove',1,100,100);
 at('pointerdown',9,500,500,{pointerType:'mouse'});at('pointermove',9,600,500,{pointerType:'mouse'});assert.equal(e.log.apply.length,0,'a mouse never pinches');
 at('pointerdown',2,200,100);assert.equal(zoom.busy,true,'a pinch has begun, so swipes must stand down');
 at('pointermove',1,100,100);const move=at('pointermove',2,300,100);assert.equal(move.defaultPrevented,true);assert.ok(near(e.value,2),'a gap of 100 growing to 200 doubles the scale');assert.deepEqual(e.log.apply.at(-1).slice(1),[200,100],'around the midpoint');
 at('pointermove',2,250,100);assert.ok(near(e.value,1.5),'it follows the fingers back, from the scale at the start of the pinch');
 at('pointermove',2,1000,100);assert.equal(e.value,3,'clamped to max');
 at('pointerdown',3,0,0);const count=e.log.apply.length;at('pointermove',2,400,100);assert.equal(e.log.apply.length,count,'a third finger ends the two-finger gesture');
 at('pointerup',3,0,0);at('pointermove',2,450,100);assert.equal(e.log.apply.length,count+1,'back to two fingers, the pinch resumes from its start');
 at('pointerup',2,450,100);at('pointermove',1,0,100);assert.equal(e.log.apply.length,count+1,'a lifted finger ends the pinch');assert.equal(zoom.busy,true,'and it stays busy until the next touch so the lifting finger does not swipe');
 at('pointerup',1,0,100);at('pointerdown',4,10,10);assert.equal(zoom.busy,false,'a new touch clears it');
 assert.equal(d.getElementById('zoomHud').hidden,false,'a pinch shows the percentage too');assert.equal(e.log.settle,0);await tick(e.cfg.zoom.settle_ms+80);assert.equal(e.log.settle,1,'and settles once, not once per move');
}));
test('zoom: pointercancel ends a pinch, a frame maps iframe coordinates to the page, and unbinding removes every handler',()=>fixture(async({w,d})=>{
 const {createReaderZoom}=await load('zoom.mjs'),e=engine(),zoom=createReaderZoom(e.options),target=d.getElementById('target'),frame={offsetWidth:400,getBoundingClientRect:()=>({left:100,top:50,width:800,height:600})};
 const at=(type,id,x,y)=>target.dispatchEvent(pointer(w,type,{pointerId:id,clientX:x,clientY:y}));const unbind=zoom.bind(target,frame);
 at('pointerdown',1,10,10);at('pointerdown',2,60,10);at('pointermove',2,110,10);assert.deepEqual(e.log.apply.at(-1).slice(1),[100+2*60,50+2*10],'the midpoint is scaled by 800/400 and shifted by the frame');assert.ok(near(e.value,2));
 at('pointercancel',2,110,10);at('pointermove',1,50,10);assert.equal(e.log.apply.length,1);
 wheel(w,target,{deltaY:-100,ctrlKey:true,clientX:30,clientY:40});assert.deepEqual(e.log.apply.at(-1).slice(1),[100+60,50+80]);
 const seen=e.log.apply.length;unbind();wheel(w,target,{deltaY:-100,ctrlKey:true});at('pointerdown',1,0,0);at('pointerdown',2,50,0);at('pointermove',2,100,0);assert.equal(e.log.apply.length,seen);
 const again=zoom.bind(target);at('pointerdown',1,0,0);at('pointerdown',2,50,0);at('pointermove',2,100,0);assert.equal(e.log.apply.length,seen+1,'pointers from the old binding were forgotten, so a new pinch starts clean');again();
}));
test('zoom: the percentage button is labelled, resets through the engine and shows the new value',()=>fixture(async({w,d})=>{
 const {createReaderZoom}=await load('zoom.mjs'),e=engine(),hud=d.getElementById('zoomHud'),zoom=createReaderZoom(e.options),target=d.getElementById('target');zoom.bind(target);
 assert.equal(hud.title,e.cfg.labels.zoom_reset);assert.equal(hud.getAttribute('aria-label'),e.cfg.labels.zoom_reset);
 wheel(w,target,{deltaY:-300,ctrlKey:true});assert.notEqual(hud.textContent,'100%');hud.click();assert.equal(e.log.reset,1);assert.equal(e.value,1);assert.equal(hud.textContent,'100%');assert.equal(hud.hidden,false);
 // Each change restarts the hide timer, so the button does not vanish under a finger that is still zooming.
 await tick(e.cfg.zoom.hud_ms*.6);wheel(w,target,{deltaY:-30,ctrlKey:true});await tick(e.cfg.zoom.hud_ms*.6);assert.equal(hud.hidden,false);await tick(e.cfg.zoom.hud_ms+80);assert.equal(hud.hidden,true);
}));

test('backdrops: only elements with both text and a url() background are lifted; picture-only, text-only and gradient ones are left alone',()=>fixture(async({w,d})=>{
 const {liftBackdrops}=await load('backdrops.mjs'),sizes={'wide.png':[400,200],'square.png':[100,100]};
 Object.defineProperty(w.HTMLImageElement.prototype,'decode',{value:async function(){return;},configurable:true});
 for(const k of ['naturalWidth','naturalHeight'])Object.defineProperty(w.HTMLImageElement.prototype,k,{get(){const s=Object.entries(sizes).find(([n])=>this.src.endsWith(n));return s?s[1][k==='naturalWidth'?0:1]:0;},configurable:true});
 d.body.innerHTML=`<div id="both" style="background-image:url(wide.png)"><p>Text over a picture</p></div>
  <section id="cell" style="background-image:url('square.png')">Chapter <b>one</b></section>
  <div id="picture" style="background-image:url(wide.png)"></div><div id="blank" style="background-image:url(wide.png)">  </div>
  <div id="text">Only text</div><div id="gradient" style="background-image:linear-gradient(red,blue)">Text on gradient</div><span id="span" style="background-image:url(wide.png)">Text</span>
  <figure id="figure" style="background:url(wide.png) center no-repeat"><figcaption>Caption</figcaption></figure><table id="table"><tbody><tr><td id="td" style="background-image:url(wide.png)">Cell</td></tr></tbody></table>`;
 const body=d.body.cloneNode(true),text=d.body.textContent,count=d.body.querySelectorAll('*').length,lifted=()=>[...d.querySelectorAll('.reader-backdrop')].map(n=>n.id);
 assert.equal(d.getElementById('reader-backdrops'),null);const result=await liftBackdrops(d);assert.equal(result,undefined);
 assert.deepEqual(lifted(),['both','cell','figure','td']);
 for(const id of ['picture','blank','text','gradient','span','table'])assert.equal(d.getElementById(id).classList.contains('reader-backdrop'),false,id+' stays as authored');
 const both=d.getElementById('both');assert.ok(both.style.getPropertyValue('--reader-backdrop').includes('wide.png'));assert.equal(both.style.getPropertyValue('--reader-backdrop-ratio'),'2');
 assert.equal(d.getElementById('cell').style.getPropertyValue('--reader-backdrop-ratio'),'1');assert.ok(d.getElementById('cell').style.getPropertyValue('--reader-backdrop').includes('square.png'));
 for(const id of ['picture','blank','text','gradient','span'])assert.equal(d.getElementById(id).style.getPropertyValue('--reader-backdrop'),'');
 assert.equal(d.body.textContent,text,'text is untouched');assert.equal(d.body.querySelectorAll('*').length,count,'no node is added, moved or removed in the chapter, so every EPUB CFI keeps pointing at the same place');
 assert.equal(d.getElementById('both').children.length,body.querySelector('#both').children.length);assert.equal(d.getElementById('both').style.backgroundImage,body.querySelector('#both').style.backgroundImage,'the original background is hidden by the class, not removed');
 const style=d.getElementById('reader-backdrops');assert.equal(style.parentNode,d.head);assert.ok(style.textContent.includes('.reader-backdrop::before'));assert.ok(style.textContent.includes('var(--reader-backdrop-ratio)'));assert.ok(style.textContent.includes('background-image:none!important'));
 await liftBackdrops(d);assert.equal(d.querySelectorAll('#reader-backdrops').length,1,'the style sheet is added once');assert.equal(d.querySelectorAll('style#reader-backdrops').length,1);
}));
test('backdrops: nothing to lift adds nothing; an image that will not decode is still lifted at ratio 1',()=>fixture(async({w,d})=>{
 const {liftBackdrops}=await load('backdrops.mjs');d.body.innerHTML='<div>No pictures here</div><div style="background-image:url(missing.png)"></div>';
 await liftBackdrops(d);assert.equal(d.getElementById('reader-backdrops'),null,'a chapter without backdrops stays free of injected style');
 Object.defineProperty(w.HTMLImageElement.prototype,'decode',{value:async function(){throw new Error('broken image');},configurable:true});
 d.body.innerHTML='<div id="n" style="background-image:url(missing.png)">Words</div>';await liftBackdrops(d);const node=d.getElementById('n');
 assert.equal(node.classList.contains('reader-backdrop'),true);assert.equal(node.style.getPropertyValue('--reader-backdrop-ratio'),'1');assert.ok(d.getElementById('reader-backdrops'));
}));

test('page preview: shown resolves on relocated, on display() and rejects on displayerror or a failing display()',async()=>{
 const {shown}=await load('page-preview.mjs');
 const fake=(display)=>{const once={};return {once,display,rendition:{once:(ev,fn)=>{once[ev]=fn;},display}};};
 let f=fake(()=>new Promise(()=>{}));const a=shown(f.rendition,'epubcfi(/6/2)');assert.equal(typeof f.once.relocated,'function');assert.equal(typeof f.once.displayerror,'function');f.once.relocated({start:{index:1}});assert.deepEqual(await a,{start:{index:1}},'EPUB.js can leave display() pending, the relocated page is the answer');
 const targets=[];f=fake(t=>{targets.push(t);return Promise.resolve('displayed');});assert.equal(await shown(f.rendition,'section1.xhtml'),'displayed');assert.deepEqual(targets,['section1.xhtml']);
 f=fake(t=>{targets.push(t);return Promise.resolve();});await shown(f.rendition);assert.deepEqual(targets.slice(1),[undefined],'no target means the start of the book');
 f=fake(()=>new Promise(()=>{}));const b=shown(f.rendition,'x');f.once.displayerror(Error('chapter failed'));await assert.rejects(b,{message:'chapter failed'});
 f=fake(()=>Promise.reject(Error('display failed')));await assert.rejects(shown(f.rendition,'x'),{message:'display failed'});
 let late;f=fake(()=>new Promise(r=>{late=r;}));const c=shown(f.rendition,'x');f.once.relocated('first');late('second');assert.equal(await c,'first','the first answer wins');
});
function previewRig(extra={}){
 let sheetRef=null;const sheetLog=[],views=[],opts=[],main={name:'main'},host=document.createElement('div'),prepared=[],book={rendition:main,renderTo(el,o){sheetRef=el.parentNode;opts.push([el,o]);const view={destroyed:false,displays:[],once(){},display(target){const sheet=sheetRef;sheetLog.push({target,transform:sheet.style.transform,visibility:sheet.style.visibility,host:{width:host.style.width,height:host.style.height}});this.displays.push(target);return extra.display?extra.display(target,this):Promise.resolve();},destroy(){this.destroyed=true;if(extra.destroyThrows)throw Error('gone');}};views.push(view);book.rendition=view;return view;}};
 let box={outer:{width:800,height:600},inner:{left:50,top:40,width:700,height:500},spread:'none',theme:'light',font:18};
 return {host,book,main,views,opts,sheetLog,prepared,setBox:b=>{box=b;},make:async()=>{const {createPagePreview}=await load('page-preview.mjs');return createPagePreview({book,host,limit:{width:200,height:300},layout:()=>box,prepare:v=>prepared.push(v)});}};
}
test('page preview: one hidden rendition per layout; the sheet is scaled only after the first page is shown and reused afterwards',()=>fixture(async({w,d})=>{
 const rig=previewRig(),p=await rig.make(),{host,book,views,opts,sheetLog}=rig;
 const first=await p.show('a');const sheet=host.querySelector('.reader-preview-sheet');assert.equal(first,sheet);assert.equal(views.length,1);assert.equal(book.rendition,rig.main,'the book keeps its own open rendition; the preview one is not left registered');
 assert.equal(sheetLog[0].transform,'none','EPUB.js measures with getBoundingClientRect, so the sheet is full size while the first page is laid out');assert.equal(sheetLog[0].visibility,'hidden');
 assert.equal(sheet.style.transform,'scale(0.25)','then it shrinks to fit the preview box');assert.equal(sheet.style.visibility,'');assert.equal(host.style.width,'200px');assert.equal(host.style.height,'150px');assert.equal(sheet.style.width,'800px');assert.equal(sheet.style.height,'600px');
 const [pageEl,o]=opts[0];assert.equal(pageEl,sheet.firstChild);assert.deepEqual({...o},{manager:'default',flow:'paginated',width:700,height:500,spread:'none',minSpreadWidth:0,allowScriptedContent:false,allowPopups:false});
 assert.deepEqual([pageEl.style.left,pageEl.style.top,pageEl.style.width,pageEl.style.height],['50px','40px','700px','500px']);assert.equal(rig.prepared[0],views[0]);
 assert.equal(sheetLog[0].host.width,'200px','the box is sized before the page is requested');
 assert.equal(await p.show('b'),sheet);assert.equal(views.length,1,'the same layout reuses the rendition');assert.deepEqual(views[0].displays,['a','b']);assert.equal(sheet.style.transform,'scale(0.25)');assert.equal(opts.length,1);
 rig.setBox({outer:{width:400,height:900},inner:{left:0,top:0,width:380,height:880},spread:'always',theme:'dark',font:18});assert.equal(await p.show('c'),sheet,'the same sheet element is used again');
 assert.equal(views.length,2);assert.equal(views[0].destroyed,true,'a changed layout drops the old rendition first');assert.equal(host.querySelectorAll('.reader-preview-sheet').length,1);const k=Math.min(200/400,300/900);assert.equal(sheet.style.transform,`scale(${k})`);assert.ok(Math.abs(parseFloat(host.style.width)-400*k)<1e-6&&Math.abs(parseFloat(host.style.height)-900*k)<1e-6);assert.equal(opts[1][1].spread,'always');
 assert.equal(sheetLog.at(-1).transform,'none');p.close();assert.equal(views[1].destroyed,true);await p.show('d');assert.equal(views.length,3,'after close the next show builds a fresh rendition');
}));
test('page preview: close tolerates a failing destroy; a failed first page does not leave a hidden sheet behind',()=>fixture(async()=>{
 let fail=true;const rig=previewRig({destroyThrows:true,display:()=>fail?Promise.reject(Error('chapter failed')):Promise.resolve()}),p=await rig.make();
 await assert.rejects(p.show('bad'),{message:'chapter failed'});fail=false;
 await p.show('good');const sheet=rig.host.querySelector('.reader-preview-sheet');assert.equal(sheet.style.visibility,'','a later successful page is visible');assert.equal(sheet.style.transform,'scale(0.25)');
 p.close();p.close();
}));
test('page preview: when the host content was replaced (error text, an image) the next show puts the sheet back',()=>fixture(async()=>{
 const rig=previewRig(),p=await rig.make();await p.show('a');rig.host.textContent='Preview unavailable';assert.equal(rig.host.querySelector('.reader-preview-sheet'),null);
 const sheet=await p.show('b');assert.equal(rig.host.contains(sheet),true,'a sheet outside the box cannot be seen');assert.equal(rig.host.querySelectorAll('.reader-preview-sheet').length,1);assert.deepEqual(rig.views[0].displays,['a','b']);assert.equal(rig.views.length,1,'the rendition itself is kept');
}));
