const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{pathToFileURL}=require('node:url');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const moduleURL=pathToFileURL(path.join(__dirname,'../static/reader/ui.mjs')).href;

test('reader and host share one immutable event contract without duplicate string declarations',()=>{
 const root=path.resolve(__dirname,'..'),dom=new JSDOM('',{runScripts:'outside-only'}),w=dom.window;
 try{
  w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));const events=w.BookBridge.events;
  assert.equal(Object.isFrozen(events),true);assert.equal(new Set(Object.values(events)).size,Object.keys(events).length);
  assert.deepEqual(Object.keys(events).sort(),['annotations','annotationActivate','appearance','contentReady','contentStyle','documentReady','host','location','navigate','position','progress','selection','selectionLocal','sheets','theme'].sort());
  const cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'))),owned=['static/sheets.mjs','static/sheets-loader.mjs',...cfg.plugins.builtins.flatMap(p=>p.files)];
  for(const file of new Set(owned.filter(f=>/\.(mjs|js)$/.test(f)&&f!=='static/app.js')))assert.equal(/['"]bookbridge:[a-z-]+['"]/.test(fs.readFileSync(path.join(root,file),'utf8')),false,file);
 }finally{w.close();}
});

test('shared navigation preserves editing, boundary keys and chapter cleanup',async()=>{
 const {createReaderInput}=await import(moduleURL),dom=new JSDOM('<input><div contenteditable></div>'),w=dom.window,d=w.document,turns=[];
 let enabled=true;
 const bind=createReaderInput({gestures:{},canTurn:()=>enabled,canSwipe:()=>false,hasSelection:()=>false,step:n=>turns.push(n),first:()=>turns.push('first'),last:()=>turns.push('last')});
 const remove=bind(d,['keydown']),key=(name,target=d.body,extra={})=>target.dispatchEvent(new w.KeyboardEvent('keydown',{key:name,bubbles:true,cancelable:true,...extra}));
 assert.equal(key('ArrowRight'),false);key('Home');key('End');key('ArrowLeft',d.querySelector('input'));key('PageDown',d.body,{metaKey:true});key('constructor');
 const editable=d.querySelector('div');Object.defineProperty(editable,'isContentEditable',{value:true});key('PageDown',editable);
 enabled=false;key('PageUp');assert.deepEqual(turns,[1,'first','last']);
 enabled=true;const spaceButton=d.createElement('button');d.body.append(spaceButton);key(' ');key(' ',d.body,{shiftKey:true});key(' ',spaceButton);spaceButton.remove();assert.deepEqual(turns.splice(3),[1,-1]);
 const dialog=d.createElement('dialog'),button=d.createElement('button');dialog.append(button);d.body.append(dialog);dialog.setAttribute('open','');key('ArrowRight',button);key('Home',button);assert.deepEqual(turns,[1,'first','last']);dialog.remove();
 enabled=true;remove();key('ArrowRight');assert.deepEqual(turns,[1,'first','last']);dom.window.close();
});

test('wheel turns one page per gesture along the stronger axis, only where the mode allows it',async()=>{
 const {createReaderInput}=await import(moduleURL),dom=new JSDOM('<main></main>'),w=dom.window,target=w.document.querySelector('main'),turns=[],real=Date.now;
 let enabled=true,now=1000;Date.now=()=>now;
 try{
  const remove=createReaderInput({gestures:{wheel_turn_ms:120},canTurn:()=>true,canSwipe:()=>false,canWheel:()=>enabled,hasSelection:()=>false,step:n=>turns.push(n)})(target,['wheel']);
  const wheel=(deltaY,deltaX=0,extra={})=>target.dispatchEvent(new w.WheelEvent('wheel',{deltaY,deltaX,bubbles:true,cancelable:true,...extra}));
  assert.equal(wheel(40),false);now+=16;wheel(30);now+=16;wheel(5);assert.deepEqual(turns,[1],'the inertia of one gesture');
  now+=500;wheel(-40);now+=500;wheel(4,-30);assert.deepEqual(turns,[1,-1,-1]);
  now+=500;assert.equal(wheel(40,0,{ctrlKey:true}),true);enabled=false;assert.equal(wheel(40),true);assert.deepEqual(turns,[1,-1,-1]);
  enabled=true;remove();now+=500;wheel(40);assert.deepEqual(turns,[1,-1,-1]);
 }finally{Date.now=real;w.close();}
});

test('swipe threshold comes from shared configuration and cleanup cancels pending gesture',async()=>{
 const {createReaderInput}=await import(moduleURL),dom=new JSDOM('<main></main>'),target=dom.window.document.querySelector('main'),turns=[];
 let selected=false;
 const gestures={swipe_min_px:100,swipe_axis_ratio:2,swipe_max_ms:10000};
 const bind=createReaderInput({gestures,canTurn:()=>true,canSwipe:()=>true,hasSelection:()=>selected,step:n=>turns.push(n)});
 const pointer=(type,x)=>{const e=new dom.window.Event(type);Object.assign(e,{pointerType:'touch',pointerId:1,isPrimary:true,clientX:x,clientY:0});target.dispatchEvent(e);};
 let remove=bind(target);pointer('pointerdown',120);pointer('pointerup',50);assert.deepEqual(turns,[]);
 gestures.swipe_min_px=40;pointer('pointerdown',120);pointer('pointerup',50);assert.deepEqual(turns,[1]);
 selected=true;pointer('pointerdown',120);pointer('pointerup',50);assert.deepEqual(turns,[1]);
 selected=false;pointer('pointerdown',120);remove();remove=bind(target);pointer('pointerup',50);assert.deepEqual(turns,[1]);remove();dom.window.close();
});

test('shared TOC keeps markup inert, disabled branches and rejected navigation visible',async()=>{
 const {renderReaderToc}=await import(moduleURL),dom=new JSDOM('<ul></ul>'),root=dom.window.document.querySelector('ul'),errors=[];
 renderReaderToc([{name:'<img src=x>',to:'chapter',items:[{name:'Unavailable',to:null}]}],root,{
  label:x=>x.name,target:x=>x.to,children:x=>x.items,navigate:async()=>{throw Error('Unavailable chapter');},onError:e=>errors.push(e.message)
 });
 assert.equal(root.querySelector('img'),null);assert.equal(root.querySelector('button').textContent,'<img src=x>');assert.equal(root.querySelector('ul').querySelector('button').disabled,true);
 await root.querySelector('button').onclick();assert.deepEqual(errors,['Unavailable chapter']);dom.window.close();
});

test('shared preference save rejects empty, mismatched and failed server responses',async()=>{
 const {persistReaderPreferences}=await import(moduleURL),dom=new JSDOM('',{runScripts:'outside-only'}),previous=global.window,w=dom.window;
 w.eval(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'));w.BookBridgeUI={error_bad_server_response:'Invalid response'};w.console.warn=()=>{};
 global.window=w;
 try{
  const payload={mode:'pages',spread:'single'};let sent;
  w.fetch=async(url,options)=>{sent={url,...options};return {ok:true,json:async()=>({...payload})};};
  assert.deepEqual(await persistReaderPreferences(payload),payload);assert.equal(sent.url,'/api/reader/preferences');assert.equal(sent.method,'POST');assert.deepEqual(JSON.parse(sent.body),payload);
  for(const data of [null,{}, {...payload,mode:'vertical'}]){w.fetch=async()=>({ok:true,json:async()=>data});await assert.rejects(persistReaderPreferences(payload));}
  w.fetch=async()=>({ok:false,json:async()=>({error:'Connection failed'})});await assert.rejects(persistReaderPreferences(payload),/Connection failed/);
 }finally{if(previous===undefined)delete global.window;else global.window=previous;dom.window.close();}
});
