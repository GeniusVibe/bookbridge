const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const root=path.resolve(__dirname,'..'),config=JSON.parse(fs.readFileSync(path.join(root,'config.json'))),source=fs.readFileSync(path.join(root,'static/reader/chrome.mjs'),'utf8').replace(/^export /gm,'');
async function fixture(run,overrides={}){
 const dom=new JSDOM(fs.readFileSync(path.join(root,'static/reader/index.html'),'utf8'),{runScripts:'outside-only',url:'http://127.0.0.1:8765/reader/index.html'}),w=dom.window,d=w.document,cfg=structuredClone(config.ui.reader),addon=cfg.addons.find(a=>a.id==='chrome'),timers=new Map();let sequence=0,fsElement=null;
 Object.assign(addon,{auto_hide_reading:false},overrides);
 w.BookBridgeUI=config.ui.copy;w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));
 w.setTimeout=(fn,delay)=>{assert.ok([addon.hide_delay_ms,addon.leave_delay_ms,addon.reveal_delay_ms].includes(delay));timers.set(++sequence,fn);return sequence;};w.clearTimeout=id=>timers.delete(id);
 Object.defineProperty(d,'fullscreenElement',{get:()=>fsElement});const fullscreen=element=>{fsElement=element===false?null:element||d.documentElement;d.dispatchEvent(new w.Event('fullscreenchange'));};
 const surface=d.getElementById('readingSurface');surface.getBoundingClientRect=()=>({left:0,top:0,width:390,height:740});
 const pointer=(target,type,x,y=100,pointerType='touch')=>{const e=new target.ownerDocument.defaultView.Event(type,{bubbles:true});Object.assign(e,{clientX:x,clientY:y,button:0,pointerId:1,isPrimary:true,pointerType});target.dispatchEvent(e);};
 const expire=()=>{const todo=[...timers.values()];timers.clear();todo.forEach(fn=>fn());};
 const install=w.eval('(function(){'+source+';return install;})()');let cleanup;
 try{cleanup=await install({addon,reader:cfg});await run({w,d,cfg,addon,surface,pointer,expire,fullscreen,timers,install,cleanup});}
 finally{cleanup?.();w.close();}
}
test('fullscreen chrome has stable geometry, native exit and quick controls without duplicate editors',()=>fixture(async({d,surface,fullscreen,expire})=>{
 const html=d.documentElement,nav=d.getElementById('readerBar'),footer=d.getElementById('readerProgress');assert.equal(html.dataset.readerFullscreen,undefined);
 assert.equal(d.querySelectorAll('#fullscreen').length,1);assert.ok(nav.contains(d.getElementById('fullscreen')));assert.equal(d.querySelectorAll('#readingMode').length,1);assert.equal(d.querySelectorAll('#spreadMode').length,1);
 fullscreen();assert.equal(html.dataset.readerFullscreen,'true');assert.equal(html.dataset.readerChrome,'visible');const before=surface.getAttribute('style');expire();assert.equal(html.dataset.readerChrome,'hidden');assert.equal(nav.inert,true);assert.equal(footer.inert,false);assert.equal(surface.getAttribute('style'),before);
 fullscreen(false);assert.equal(html.dataset.readerFullscreen,undefined);assert.equal(html.dataset.readerChrome,undefined);assert.equal(nav.inert,false);assert.equal(footer.inert,false);
 const css=fs.readFileSync(path.join(root,'static/reader/reader.css'),'utf8');assert.match(css,/\[data-reader-chrome=hidden\] \.reader-bar \{ transform: translateY\(-100%\); opacity: 0; visibility: hidden/);assert.doesNotMatch(css,/\[data-reader-chrome=hidden\][^{]*#readingSurface/);
}));
test('mouse top zone and keyboard reveal; focused editing and menus prevent autohide',()=>fixture(async({w,d,fullscreen,expire,pointer,surface,addon})=>{
 const html=d.documentElement;fullscreen();expire();pointer(surface,'pointermove',200,addon.reveal_zone_px+1,'mouse');assert.equal(html.dataset.readerChrome,'hidden');pointer(surface,'pointermove',200,addon.reveal_zone_px,'mouse');assert.equal(html.dataset.readerChrome,'visible');expire();assert.equal(html.dataset.readerChrome,'visible','the pointer inside the zone holds the bar');pointer(surface,'pointermove',200,addon.reveal_zone_px+200,'mouse');expire();assert.equal(html.dataset.readerChrome,'hidden');
 pointer(surface,'pointermove',200,1,'mouse');pointer(surface,'pointermove',200,addon.reveal_zone_px+1,'mouse');assert.equal(html.dataset.readerChrome,'visible');pointer(surface,'pointermove',200,addon.reveal_zone_px+200,'mouse');expire();
 d.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Tab',bubbles:true}));const page=d.getElementById('page');page.focus();expire();assert.equal(html.dataset.readerChrome,'visible');
 surface.focus();await Promise.resolve();expire();assert.equal(html.dataset.readerChrome,'hidden');
 pointer(surface,'pointermove',200,1,'mouse');const dialog=d.getElementById('readerOptions');dialog.setAttribute('open','');await Promise.resolve();expire();assert.equal(html.dataset.readerChrome,'visible');dialog.removeAttribute('open');pointer(surface,'pointermove',200,addon.reveal_zone_px+200,'mouse');await Promise.resolve();expire();assert.equal(html.dataset.readerChrome,'hidden');
 const key=new w.KeyboardEvent('keydown',{key:'Escape',cancelable:true});d.dispatchEvent(key);assert.equal(key.defaultPrevented,false);
}));
test('center tap toggles while edge taps, drags, links and selected text retain their behavior',()=>fixture(async({w,d,fullscreen,expire,pointer,surface})=>{
 const html=d.documentElement,tap=(x,target=surface)=>{pointer(target,'pointerdown',x);pointer(target,'pointerup',x);};fullscreen();expire();tap(195);assert.equal(html.dataset.readerChrome,'visible');tap(195);assert.equal(html.dataset.readerChrome,'hidden');
 tap(10);tap(380);assert.equal(html.dataset.readerChrome,'hidden');pointer(surface,'pointerdown',195);pointer(surface,'pointerup',240);assert.equal(html.dataset.readerChrome,'hidden');
 const link=d.createElement('a');link.href='#';surface.append(link);tap(195,link);assert.equal(html.dataset.readerChrome,'hidden');link.remove();
 surface.append('Selected words');const range=d.createRange();range.selectNodeContents(surface);d.getSelection().addRange(range);d.dispatchEvent(new w.Event('selectionchange'));tap(195);expire();assert.equal(html.dataset.readerChrome,'hidden');pointer(surface,'pointermove',195,1,'mouse');expire();assert.equal(html.dataset.readerChrome,'visible');d.getSelection().removeAllRanges();d.dispatchEvent(new w.Event('selectionchange'));pointer(surface,'pointermove',195,400,'mouse');expire();assert.equal(html.dataset.readerChrome,'hidden');
}));
test('chapter input is bridged once and cleanup respects back/forward cache',()=>fixture(async({w,d,fullscreen,expire,pointer,surface,cleanup})=>{
 const frame=d.createElement('iframe');surface.append(frame);const cd=frame.contentDocument;frame.getBoundingClientRect=()=>({top:30,left:0});fullscreen();expire();
 const event=()=>w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.contentReady,{detail:{root:cd.body,frame}}));event();event();pointer(cd.body,'pointerdown',195);pointer(cd.body,'pointerup',195);assert.equal(d.documentElement.dataset.readerChrome,'visible','one binding toggles once');pointer(cd.body,'pointerdown',195);pointer(cd.body,'pointerup',195);assert.equal(d.documentElement.dataset.readerChrome,'hidden');
 const cached=new w.Event('pagehide');cached.persisted=true;w.dispatchEvent(cached);d.getElementById('readerReveal').click();assert.equal(d.documentElement.dataset.readerChrome,'visible');surface.focus();await Promise.resolve();expire();const childCached=new frame.contentWindow.Event('pagehide');childCached.persisted=true;frame.contentWindow.dispatchEvent(childCached);pointer(cd.body,'pointerdown',195);pointer(cd.body,'pointerup',195);assert.equal(d.documentElement.dataset.readerChrome,'visible');pointer(cd.body,'pointerdown',195);pointer(cd.body,'pointerup',195);assert.equal(d.documentElement.dataset.readerChrome,'hidden');
 frame.contentWindow.dispatchEvent(new frame.contentWindow.Event('unload'));pointer(cd.body,'pointerdown',195);pointer(cd.body,'pointerup',195);assert.equal(d.documentElement.dataset.readerChrome,'hidden');
 cleanup();assert.equal(d.getElementById('readerReveal'),null);assert.equal(d.getElementById('readerBar').inert,false);assert.equal(d.documentElement.dataset.readerChrome,undefined);
}));
test('disabled addon leaves no chrome state; malformed knobs fail loudly',()=>fixture(async({d,cfg,addon,install,cleanup})=>{
 cleanup();await install({addon:{...addon,enabled:false},reader:cfg});assert.equal(d.getElementById('readerReveal'),null);assert.equal(d.documentElement.dataset.readerFullscreen,undefined);
 await assert.rejects(install({addon:{...addon,hide_delay_ms:1},reader:cfg}),/configuration/);assert.equal(d.getElementById('readerReveal'),null);
}));
test('ordinary standalone reading starts quiet and keeps an accessible persistent footer',()=>fixture(async({w,d,pointer,surface,expire})=>{
 const root=d.documentElement,footer=d.getElementById('readerProgress');assert.equal(root.dataset.readerFocus,'true');assert.equal(root.dataset.readerChrome,'hidden');assert.equal(footer.inert,false);assert.equal(d.getElementById('readerReveal').querySelector('svg'),null);assert.ok(d.getElementById('readerReveal').classList.contains('visually-hidden'));
 footer.dispatchEvent(new w.Event('pointerenter'));expire();assert.equal(root.dataset.readerChrome,'hidden');footer.dispatchEvent(new w.Event('pointerleave'));
 pointer(surface,'pointermove',195,1,'mouse');assert.equal(root.dataset.readerChrome,'visible');pointer(surface,'pointermove',195,500,'mouse');expire();assert.equal(root.dataset.readerChrome,'hidden');
 pointer(surface,'pointerdown',195);pointer(surface,'pointerup',195);assert.equal(root.dataset.readerChrome,'visible');pointer(surface,'pointerdown',195);pointer(surface,'pointerup',195);assert.equal(root.dataset.readerChrome,'hidden');
 d.getElementById('readerReveal').click();expire();assert.equal(root.dataset.readerChrome,'visible');assert.ok(d.getElementById('readerBar').contains(d.activeElement));
},{auto_hide_reading:true}));
test('a touch reveal holds the bar until the next tap or page turn, and the bar has no timer of its own',()=>fixture(async({w,pointer,surface,expire,d})=>{
 const root=d.documentElement,tap=()=>{pointer(surface,'pointerdown',195);pointer(surface,'pointerup',195);};tap();expire();assert.equal(root.dataset.readerChrome,'visible');w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.location,{detail:{}}));assert.equal(root.dataset.readerChrome,'hidden');tap();assert.equal(root.dataset.readerChrome,'visible');tap();assert.equal(root.dataset.readerChrome,'hidden');
},{auto_hide_reading:true}));
test('leaving the zone uses the short grace delay and the bar itself holds a moving pointer',()=>fixture(async({w,d,pointer,surface,addon,timers,expire})=>{
 const root=d.documentElement,bar=d.getElementById('readerBar');pointer(surface,'pointermove',195,1,'mouse');bar.dispatchEvent(Object.assign(new w.Event('pointerenter'),{pointerType:'mouse'}));pointer(surface,'pointermove',195,500,'mouse');expire();assert.equal(root.dataset.readerChrome,'visible');bar.dispatchEvent(Object.assign(new w.Event('pointerleave'),{pointerType:'mouse'}));assert.equal(timers.size,1);expire();assert.equal(root.dataset.readerChrome,'hidden');
},{auto_hide_reading:true}));
test('explicit legacy footer option remains reversible',()=>fixture(async({d,fullscreen,expire})=>{
 fullscreen();expire();assert.equal(d.getElementById('readerProgress').inert,true);fullscreen(false);assert.equal(d.getElementById('readerProgress').inert,false);
},{keep_progress_visible:false}));
