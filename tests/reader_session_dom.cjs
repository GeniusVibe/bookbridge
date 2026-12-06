const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const ROOT=path.resolve(__dirname,'..'),reader=JSON.parse(fs.readFileSync(path.join(ROOT,'config.json'))).ui.reader;
const source=fs.readFileSync(path.join(ROOT,'static/reader/session.mjs'),'utf8').replace(/^export /gm,'');
const tick=ms=>new Promise(r=>setTimeout(r,ms));
async function fixture(run){const dom=new JSDOM('',{runScripts:'outside-only',url:'http://localhost/'}),w=dom.window;w.eval(fs.readFileSync(path.join(ROOT,'static/app.js'),'utf8'));w.eval(source+'\nwindow.testSession={openReaderSession,restoreReaderIndex};');try{await run(w,{...structuredClone(reader),save_delay_ms:10000});}finally{w.close();}}
const response=data=>({ok:true,json:async()=>structuredClone(data)});
const state=(changes={},extra={})=>({settings:{font_size:reader.epub.font_default,paper:reader.paper.default,zoom:1,...Object.fromEntries(Object.entries(changes).filter(([,v])=>v!==null))},overrides:[],writer:null,seq:0,...extra});
test('appearance restores and debounces only the newest value',()=>fixture(async(w,cfg)=>{
 const calls=[];w.fetch=async(url,o={})=>{calls.push([url,o]);if(!o.body)return response(state({font_size:24},{overrides:['font_size']}));const b=JSON.parse(o.body);return response(state(b.changes,{writer:b.writer,seq:b.seq}));};
 const errors=[],s=await w.testSession.openReaderSession({kind:'source',id:'a'.repeat(32),engine:'epub',reader:cfg,onError:e=>errors.push(e.message)});assert.equal(s.settings.font_size,24);assert.equal(s.has('font_size'),true);
 s.set('font_size',26);s.set('font_size',28);await s.flush();assert.equal(calls.length,2);assert.equal(JSON.parse(calls[1][1].body).changes.font_size,28);assert.ok(!calls[1][1].keepalive);assert.equal(s.pending,0);assert.deepEqual(errors,[]);
}));
test('pagehide sends newest dirty state while prior write pending; late error cannot revive older value',()=>fixture(async(w,cfg)=>{
 const pending=[],errors=[];let saves=0;w.fetch=async(url,o={})=>{if(!o.body)return response(state());const body=JSON.parse(o.body);return new Promise((resolve,reject)=>pending.push({body,o,resolve,reject}));};
 const s=await w.testSession.openReaderSession({kind:'source',id:'a'.repeat(32),engine:'epub',reader:cfg,onError:e=>errors.push(e.message),onSaved:()=>saves++});
 s.set('font_size',20);const older=s.flush();await tick(0);s.set('font_size',26);w.dispatchEvent(new w.Event('pagehide'));await tick(0);assert.equal(pending.length,2);assert.ok(pending[1].body.seq>pending[0].body.seq);assert.equal(pending[1].o.keepalive,true);
 const newer=pending[1];newer.resolve(response(state(newer.body.changes,{writer:newer.body.writer,seq:newer.body.seq})));await tick(0);pending[0].reject(Error('old failed'));await older;assert.equal(s.pending,0);assert.deepEqual(errors,[]);assert.equal(saves,1);await s.flush();assert.equal(pending.length,2);
}));
test('failed latest save stays dirty for explicit retry and reset removes the override',()=>fixture(async(w,cfg)=>{
 let fail=true;const calls=[],errors=[];w.fetch=async(url,o={})=>{if(!o.body)return response(state());const b=JSON.parse(o.body);calls.push(b);if(fail)throw Error('offline');return response(state({font_size:b.changes.font_size||18},{writer:b.writer,seq:b.seq,overrides:b.changes.font_size?['font_size']:[]}));};
 const s=await w.testSession.openReaderSession({kind:'source',id:'a'.repeat(32),engine:'epub',reader:cfg,onError:e=>errors.push(e.message)});s.set('font_size',28);await s.flush();assert.ok(s.pending>0);assert.deepEqual(errors,['offline']);fail=false;await s.flush();assert.equal(s.pending,0);assert.equal(calls[1].changes.font_size,28);
 s.set('font_size',null);assert.equal(s.has('font_size'),false);await s.flush();assert.equal(calls[2].changes.font_size,null);
}));
test('a later paper revision carries pending font overrides and per-field reset keeps the other field',()=>fixture(async(w,cfg)=>{
 const pending=[];w.fetch=async(url,o={})=>{if(!o.body)return response(state());const body=JSON.parse(o.body);return new Promise((resolve,reject)=>pending.push({body,resolve,reject}));};
 const s=await w.testSession.openReaderSession({kind:'source',id:'a'.repeat(32),engine:'epub',reader:cfg,onError:e=>{throw e;}});
 s.set('font_size',24);const older=s.flush();s.set('paper','a4');const latest=s.flush();
 assert.deepEqual(pending[1].body.changes,{font_size:24,paper:'a4',zoom:null});pending[1].resolve(response(state(pending[1].body.changes,{writer:pending[1].body.writer,seq:pending[1].body.seq})));await latest;pending[0].reject(Error('late failure'));await older;assert.equal(s.pending,0);
 s.set('font_size',null);const reset=s.flush();assert.deepEqual(pending[2].body.changes,{font_size:null,paper:'a4',zoom:null});pending[2].resolve(response(state({paper:'a4'},{writer:pending[2].body.writer,seq:pending[2].body.seq})));await reset;assert.equal(s.has('font_size'),false);assert.equal(s.has('paper'),true);assert.equal(s.settings.font_size,cfg.epub.font_default);
}));
test('slow state GET aborts within config budget and allows default reading',()=>fixture(async(w,cfg)=>{
 cfg.navigation.state_timeout_ms=25;const errors=[];w.fetch=(url,o)=>new Promise((resolve,reject)=>o.signal.addEventListener('abort',()=>{const e=Error('abort');e.name='AbortError';reject(e);}));
 const s=await w.testSession.openReaderSession({kind:'source',id:'a'.repeat(32),engine:'epub',reader:cfg,onError:e=>errors.push(e.message)});assert.deepEqual(JSON.parse(JSON.stringify(s.settings)),{paper:cfg.paper.default,zoom:1,font_size:cfg.epub.font_default});assert.deepEqual(errors,[cfg.labels.state_error]);
}));
test('cached native locations skip generation; invalid cache regenerates once without keepalive size quota',()=>fixture(async(w,cfg)=>{
 const valid=['epubcfi(/6/2)','epubcfi(/6/4)'],calls=[],errors=[];let cached=valid,generated=0,loaded;
 const book={locations:{load:a=>{loaded=a;},generate:async()=>{generated++;return valid;}}};w.fetch=async(url,o={})=>{calls.push([url,o]);return response(o.body?JSON.parse(o.body):{key:'c'.repeat(64),locations:cached});};
 const args={kind:'source',id:'a'.repeat(32),reader:cfg,book,active:()=>true,onError:e=>errors.push(e.message),validate:a=>a.every(v=>v.startsWith('epubcfi('))};assert.equal(await w.testSession.restoreReaderIndex(args),true);assert.equal(generated,0);assert.deepEqual([...loaded],valid);
 cached=['bad'];assert.equal(await w.testSession.restoreReaderIndex(args),true);assert.equal(generated,1);assert.equal(errors.length,1);const post=calls.find(c=>c[1].body);assert.ok(post);assert.notEqual(post[1].keepalive,true);
}));
test('zoom is a third EPUB field: saved, reset to 1, and an out-of-range value from the server is refused',()=>fixture(async(w,cfg)=>{
 const calls=[],errors=[];let zoom=1;w.fetch=async(url,o={})=>{if(!o.body)return response(state({zoom},{overrides:zoom===1?[]:['zoom']}));const b=JSON.parse(o.body);calls.push(b);return response(state(b.changes,{writer:b.writer,seq:b.seq,overrides:Object.keys(b.changes).filter(k=>b.changes[k]!==null)}));};
 const s=await w.testSession.openReaderSession({kind:'source',id:'a'.repeat(32),engine:'epub',reader:cfg,onError:e=>errors.push(e.message)});assert.equal(s.settings.zoom,1);assert.equal(s.has('zoom'),false);
 s.set('zoom',1.5);await s.flush();assert.equal(calls[0].changes.zoom,1.5);assert.equal(s.settings.zoom,1.5);assert.equal(s.has('zoom'),true);
 s.set('zoom',null);await s.flush();assert.equal(calls[1].changes.zoom,null);assert.equal(s.settings.zoom,1);assert.equal(s.has('zoom'),false);assert.deepEqual(errors,[]);
 for(const bad of [cfg.zoom.max+1,cfg.zoom.min/2,'big']){zoom=bad;const e=[],t=await w.testSession.openReaderSession({kind:'source',id:'b'.repeat(32),engine:'epub',reader:cfg,onError:x=>e.push(x.message)});assert.deepEqual(e,[cfg.labels.state_error],String(bad));assert.equal(t.settings.zoom,1,'refused state falls back to defaults');}
}));
test('PDF session has only scale and paper, starts on the fixed-layout paper and accepts a fit name or a bounded multiple',()=>fixture(async(w,cfg)=>{
 const N=cfg.navigation,fit=N.pdf_fit_by_mode[cfg.default_mode],pdf=(changes={},extra={})=>({settings:{scale:fit,paper:cfg.paper.default_fixed,...Object.fromEntries(Object.entries(changes).filter(([,v])=>v!==null))},overrides:[],writer:null,seq:0,...extra});
 let answer=null;const calls=[];w.fetch=async(url,o={})=>{if(!o.body)return response(answer||pdf());const b=JSON.parse(o.body);calls.push(b);return response(pdf(b.changes,{writer:b.writer,seq:b.seq,overrides:Object.keys(b.changes).filter(k=>b.changes[k]!==null)}));};
 const open=async(id='a')=>{const errors=[];const s=await w.testSession.openReaderSession({kind:'source',id:id.repeat(32),engine:'pdf',reader:cfg,onError:e=>errors.push(e.message)});return {s,errors};};
 const {s,errors}=await open();assert.equal(s.settings.paper,cfg.paper.default_fixed);assert.notEqual(cfg.paper.default_fixed,cfg.paper.default);assert.equal(s.settings.scale,fit);assert.deepEqual(errors,[]);
 s.set('scale',1.5);s.set('paper','a4');await s.flush();assert.deepEqual(calls[0].changes,{scale:1.5,paper:'a4'});assert.throws(()=>s.set('zoom',2),{message:cfg.labels.save_error});assert.throws(()=>s.set('font_size',20));
 for(const ok of ['page-width','page-fit',N.pdf_zoom_min,N.pdf_zoom_max,1]){answer=pdf({scale:ok});const r=await open('c');assert.deepEqual(r.errors,[],String(ok));assert.equal(r.s.settings.scale,ok);}
 for(const bad of [N.pdf_zoom_max+1,N.pdf_zoom_min/2,'auto']){answer=pdf({scale:bad});const r=await open('d');assert.deepEqual(r.errors,[cfg.labels.state_error],String(bad));assert.equal(r.s.settings.scale,fit);}
 answer={...pdf(),settings:{...pdf().settings,zoom:1}};const extra=await open('e');assert.deepEqual(extra.errors,[cfg.labels.state_error],'a PDF state with an EPUB-only field is refused');
 w.fetch=async()=>{throw Error('offline');};const offline=await open('f');assert.deepEqual(offline.errors,['offline']);assert.deepEqual(JSON.parse(JSON.stringify(offline.s.settings)),{paper:cfg.paper.default_fixed,scale:fit},'without the server a PDF still starts on the fixed-layout paper');
 offline.s.set('paper','a4');offline.s.set('paper',null);assert.equal(offline.s.settings.paper,cfg.paper.default_fixed,'reset returns to that paper, not to the reflowable one');
}));
