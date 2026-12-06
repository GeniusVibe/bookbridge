const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom')),root=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'))),source=fs.readFileSync(path.join(root,'static/reader/positions.mjs'),'utf8').replace(/^export /gm,'');
const location=n=>({type:'epub_cfi',value:`epubcfi(/6/${n})`}),tick=()=>new Promise(r=>setTimeout(r,10));
async function fixture(run){
 const dom=new JSDOM('<p id="message"></p>',{runScripts:'outside-only',url:'http://127.0.0.1:8765/'}),w=dom.window,d=w.document,api=w.eval('(function(){'+source+';return {createPositionWriter,install};})()'),queues=[];w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));w.console.warn=()=>{};
 const make=(options={})=>{const requests=[],errors=[],saved=[];const queue=api.createPositionWriter({id:'a'.repeat(32),initial:location(0).value,delay:10000,protocol:1,onError:e=>errors.push(e),onSaved:()=>saved.push(true),request:body=>new Promise((resolve,reject)=>requests.push({body,resolve,reject})),...options});queues.push(queue);return {queue,requests,errors,saved};};
 const receipt=(request,accepted=request.body)=>({location:accepted.location,write:{writer:request.body.writer,seq:accepted.seq,location:accepted.location,applied:true}});
 try{await run({w,d,api,make,receipt});}finally{queues.forEach(q=>q.close());w.close();}
}
test('final latest position is dispatched synchronously while an older write is pending',()=>fixture(async({make,receipt})=>{
 const {queue,requests,errors}=make();queue.update(location(1).value);const a=queue.flush();assert.equal(requests.length,1);queue.update(location(2).value);const b=queue.flush({final:true});assert.equal(requests.length,2);queue.close();assert.ok(requests[1].body.seq>requests[0].body.seq);assert.equal(requests[0].body.writer,requests[1].body.writer);
 requests[1].resolve(receipt(requests[1]));await b;requests[0].resolve(receipt(requests[0],requests[1].body));await a;assert.equal(queue.pending,0);assert.equal(errors.length,0);
}));
test('stale failure never replaces a newer successful save',()=>fixture(async({make,receipt})=>{
 const {queue,requests,errors}=make();queue.update(location(1).value);const a=queue.flush();queue.update(location(2).value);const b=queue.flush({final:true});requests[1].resolve(receipt(requests[1]));await b;requests[0].reject(Error('old failure'));await a;assert.equal(errors.length,0);assert.equal(queue.pending,0);
}));
test('legacy server receives only old fields and drains serially when callbacks survive closing',()=>fixture(async({make})=>{
 const {queue,requests}=make({protocol:undefined});queue.update(location(1).value);const a=queue.flush();queue.update(location(2).value);await queue.flush({final:true});queue.close();assert.equal(requests.length,1);assert.deepEqual(Object.keys(requests[0].body).sort(),['id','location']);requests[0].resolve({location:requests[0].body.location});await a;assert.equal(requests.length,2);requests[1].resolve({location:requests[1].body.location});await tick();assert.equal(queue.pending,0);
}));
test('empty/mismatched replies fail visibly and do not busy-retry',()=>fixture(async({make,receipt})=>{
 const {queue,requests,errors}=make();queue.update(location(1).value);const a=queue.flush();requests[0].resolve({});await a;await tick();assert.equal(errors.length,1);assert.equal(requests.length,1);const b=queue.flush();requests[1].resolve(receipt(requests[1]));await b;assert.equal(queue.pending,0);
}));
test('addon skips initial restore, disabled/output/unregistered books and survives bfcache',()=>fixture(async({w,d,api})=>{
 const addon=cfg.ui.reader.addons.find(a=>a.id==='positions'),calls=[];w.BookBridge={...w.BookBridge,request:async(path,body,_error,options)=>{calls.push({path,body,options});return {location:body.location,write:{writer:body.writer,seq:body.seq,location:body.location,applied:true}};}};
 await api.install({reader:cfg.ui.reader,addon:{...addon,enabled:false},kind:'source',id:'a'.repeat(32),locationProtocol:1});await api.install({reader:cfg.ui.reader,addon,kind:'output',id:'a'.repeat(32),locationProtocol:1});
 const ready=cap=>w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.documentReady,{detail:cap})),move=n=>w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.location,{detail:{location:location(n),persist:true}}));ready({unit:'section',canSave:true,currentLocation:()=>location(0)});move(1);assert.equal(calls.length,0);
 await api.install({reader:cfg.ui.reader,addon,kind:'source',id:'a'.repeat(32),locationProtocol:1});ready({unit:'section',canSave:false,currentLocation:()=>location(0)});move(1);assert.equal(calls.length,0);ready({unit:'section',canSave:true,currentLocation:()=>location(0)});assert.equal(calls.length,0);move(2);const cached=new w.Event('pagehide');cached.persisted=true;w.dispatchEvent(cached);assert.equal(calls.length,1);await tick();move(3);w.dispatchEvent(new w.Event('pagehide'));assert.equal(calls.length,2);await tick();move(4);await tick();assert.equal(calls.length,2);assert.ok(calls.every(c=>c.options.keepalive===true));
}));

test('reading saves with a plain request; closing repeats a write still in flight as keepalive',()=>fixture(async({make,receipt})=>{
 const leaving=[],{queue,requests}=make({request:(body,final)=>{leaving.push(final);return new Promise((resolve,reject)=>requests.push({body,resolve,reject}));}});
 queue.update(location(1).value);const a=queue.flush();const b=queue.flush({final:true});assert.deepEqual(leaving,[false,true]);assert.equal(requests[1].body.location.value,location(1).value);
 requests[1].resolve(receipt(requests[1]));await b;requests[0].resolve(receipt(requests[0],requests[1].body));await a;assert.equal(queue.pending,0);
}));

test('a book with counted pages keeps saving its place',()=>fixture(async({w,api})=>{
 const addon=cfg.ui.reader.addons.find(a=>a.id==='positions'),calls=[];w.BookBridge={...w.BookBridge,request:async(path,body)=>{calls.push(body);return {location:body.location,write:{writer:body.writer,seq:body.seq,location:body.location,applied:true}};}};
 await api.install({reader:cfg.ui.reader,addon,kind:'source',id:'a'.repeat(32),locationProtocol:1});w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.documentReady,{detail:{unit:'page',canSave:true,currentLocation:()=>location(0)}}));
 w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.location,{detail:{location:location(5),persist:true}}));w.dispatchEvent(new w.Event('pagehide'));assert.equal(calls.length,1);assert.equal(calls[0].location.value,location(5).value);await tick();
}));

test('late first EPUB location initializes without an initial write and still saves on close',()=>fixture(async({w,d,api})=>{
 const addon=cfg.ui.reader.addons.find(a=>a.id==='positions'),calls=[];w.BookBridge={...w.BookBridge,request:async(path,body)=>{calls.push(body);return {location:body.location,write:{writer:body.writer,seq:body.seq,location:body.location,applied:true}};}};
 await api.install({reader:cfg.ui.reader,addon,kind:'source',id:'a'.repeat(32),locationProtocol:1});w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.documentReady,{detail:{unit:'section',canSave:true,currentLocation:()=>null}}));assert.equal(d.getElementById('message').textContent,'');
 w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.location,{detail:{location:location(4),persist:true}}));assert.equal(calls.length,0);w.dispatchEvent(new w.Event('pagehide'));assert.equal(calls.length,1);assert.equal(calls[0].location.value,location(4).value);await tick();
}));
