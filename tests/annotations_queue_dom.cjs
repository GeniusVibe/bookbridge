const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const c=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))),addon=c.ui.reader.addons.find(a=>a.id==='selection'),tick=()=>new Promise(r=>setImmediate(r));
async function fixture(){
 const dom=new JSDOM('<div id="viewerContainer"><div id="viewer"><p id="text">Hello reader</p></div></div>',{pretendToBeVisual:true,runScripts:'outside-only'}),w=dom.window,d=w.document,requests=[],errors=[];
 w.eval(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'));
 w.fetch=async(url,options)=>options?.body?new Promise(resolve=>requests.push({body:JSON.parse(options.body),resolve:marks=>resolve({ok:true,json:async()=>({marks})}),fail:()=>resolve({ok:false,json:async()=>({error:'Save failed'})})})):({ok:true,json:async()=>({marks:[]})});
 const names=['window','document','MutationObserver','ResizeObserver','requestAnimationFrame','CustomEvent'],saved=Object.fromEntries(names.map(k=>[k,global[k]]));
 Object.assign(global,{window:w,document:d,MutationObserver:w.MutationObserver,ResizeObserver:class{observe(){}disconnect(){}},requestAnimationFrame:w.requestAnimationFrame.bind(w),CustomEvent:w.CustomEvent});
 w.Range.prototype.getClientRects=()=>[{left:20,top:50,width:90,height:20}];d.getElementById('viewerContainer').getBoundingClientRect=()=>({left:0,top:0,width:390,height:800});
 const {createAnnotations}=await import('../static/reader/annotations.mjs');const annotations=createAnnotations({id:'a'.repeat(32),options:{...addon.annotations,activation:c.ui.reader.gestures},labels:addon.labels,onError:e=>errors.push(e)});
 const anchor={scope:'pdf:1',start:0,end:5,quote:'Hello'};await tick();annotations.register({scope:anchor.scope,root:d.getElementById('text')});
 return {d,w,annotations,anchor,requests,errors,frame:()=>new Promise(r=>w.requestAnimationFrame(r)),destroy(){annotations.destroy();dom.window.close();for(const k of names)if(saved[k]===undefined)delete global[k];else global[k]=saved[k];}};
}
test('highlight paints before a delayed save, then rolls back an unsuccessful write',async()=>{
 const f=await fixture();try{
  const saved=f.annotations.save(f.anchor,'blue');assert.equal(f.requests.length,1);await f.frame();
  const expected=f.d.createElement('span');expected.style.backgroundColor=addon.annotations.colors.find(x=>x.id==='blue').value;assert.equal(f.annotations.all()[0].color,'blue');assert.equal(f.d.querySelector('.annotation-layer span').style.backgroundColor,expected.style.backgroundColor);
  f.requests[0].fail();assert.equal(await saved,false);await f.frame();assert.equal(f.d.querySelectorAll('.annotation-layer span').length,0);assert.deepEqual(f.errors,['Save failed']);
 }finally{f.destroy();}
});
test('rapid colors are serialized without dropping the latest choice after an earlier failure',async()=>{
 const f=await fixture();try{
  const first=f.annotations.save(f.anchor,'yellow'),latest=f.annotations.save(f.anchor,'pink');assert.equal(f.requests.length,1);assert.equal(f.annotations.all()[0].color,'pink');
  f.requests[0].fail();assert.equal(await first,false);await tick();assert.equal(f.requests.length,2);assert.equal(f.annotations.all()[0].color,'pink');
  const mark={id:'b'.repeat(32),anchor:f.anchor,color:'pink',note:''};f.requests[1].resolve([mark]);assert.equal(await latest,true);assert.equal(f.annotations.find(f.anchor).id,mark.id);
  const remove=f.annotations.remove(mark.id);await f.frame();assert.equal(f.d.querySelectorAll('.annotation-layer span').length,0);f.requests[2].fail();assert.equal(await remove,false);await f.frame();assert.equal(f.annotations.all()[0].color,'pink');assert.equal(f.d.querySelectorAll('.annotation-layer span').length,1);
  const pending=f.annotations.save(f.anchor,'green'),queued=f.annotations.save(f.anchor,'blue');f.annotations.destroy();assert.equal(await pending,false);assert.equal(await queued,false);f.requests[3].resolve([mark]);await tick();assert.equal(f.d.querySelector('.annotation-layer'),null);assert.equal(f.requests.length,4);
 }finally{f.destroy();}
});
test('an old reload cannot overwrite a mutation confirmed while the reload was in flight',async()=>{
 const f=await fixture();try{
  const original=f.w.fetch;let release;
  f.w.fetch=(url,options)=>options?.body?original(url,options):new Promise(resolve=>{release=()=>resolve({ok:true,json:async()=>({marks:[]})});});
  const loading=f.annotations.reload(),saving=f.annotations.save(f.anchor,'green');
  const mark={id:'c'.repeat(32),anchor:f.anchor,color:'green',note:''};f.requests[0].resolve([mark]);await saving;release();await loading;
  assert.equal(f.annotations.find(f.anchor).id,mark.id);assert.equal(f.annotations.all()[0].color,'green');
 }finally{f.destroy();}
});
test('an external change during a pending save is refreshed after the write finishes',async()=>{
 const f=await fixture();try{
  const original=f.w.fetch;let reads=0;
  const mark={id:'d'.repeat(32),anchor:f.anchor,color:'blue',note:'changed in shared editor'};
  f.w.fetch=(url,options)=>options?.body?original(url,options):(reads++,Promise.resolve({ok:true,json:async()=>({marks:[mark]})}));
  const saving=f.annotations.save(f.anchor,'yellow');await f.annotations.reload();await f.annotations.reload();assert.equal(reads,0);
  f.requests[0].resolve([{...mark,color:'yellow',note:''}]);await saving;await tick();assert.equal(reads,1);assert.equal(f.annotations.find(f.anchor).note,mark.note);assert.equal(f.annotations.find(f.anchor).color,'blue');
 }finally{f.destroy();}
});
