const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),test=require('node:test'),vm=require('node:vm');
const root=path.resolve(__dirname,'..'),source=fs.readFileSync(path.join(root,'static/plugins/pwa-sw.js'),'utf8');
const rules={cache:'c1',cache_paths:['/','/api/library','/api/state'],cache_prefixes:['/reader/','/api/reader/'],book_prefix:'/api/reader/book',max_books:2,timeout_ms:50,retry_ms:1000,settle_ms:0,state_path:'/api/state',state_private:['accounts','keys','active_account']};

function worker({fetcher,broken=false,settle=0}={}){
  const store=new Map(),listeners={},posted=[],key=r=>typeof r==='string'?new URL(r,'http://x').href:r.url;
  const cache={put:async(r,v)=>{store.set(key(r),v);},keys:async()=>[...store.keys()].map(url=>({url})),delete:async r=>store.delete(key(r))};
  const caches={open:async()=>{if(broken)throw Error('broken');return cache;},keys:async()=>['old','c1'],delete:async name=>{caches.deleted=name;},
    match:async(r,o={})=>{if(broken)throw Error('broken');const url=key(r);if(store.has(url))return store.get(url);if(o.ignoreSearch)for(const [k,v] of store)if(k.split('?')[0]===url.split('?')[0])return v;}};
  const self={addEventListener:(name,fn)=>{listeners[name]=fn;},skipWaiting(){self.skipped=true;},clients:{claim:async()=>{self.claimed=true;},matchAll:async()=>[{postMessage:m=>posted.push(m)}]}};
  const context={self,caches,fetch:fetcher,URL,Response,console:{warn(){}},setTimeout,clearTimeout,Promise,Date,JSON,Array,Error,Math,location:{origin:'http://x'}};
  vm.runInNewContext(source.replace('/*CONFIG*/{}',JSON.stringify({...rules,settle_ms:settle})),context);
  const request=(url,extra={})=>({url:'http://x'+url,method:'GET',mode:'cors',headers:new Headers(),...extra});
  const fire=async req=>{let answer,waits=[];listeners.fetch({request:req,respondWith:p=>{answer=p;},waitUntil:p=>waits.push(p)});if(!answer)return undefined;const value=await answer;await Promise.all(waits);return value;};
  return {store,listeners,posted,request,fire,caches,self};
}
const ok=(body='x')=>new Response(body,{status:200});
const refused=async()=>{throw Error('refused');};

test('online answers come from the computer and are stored',async()=>{
  const w=worker({fetcher:async()=>ok('fresh')}),r=await w.fire(w.request('/reader/ui.mjs'));
  assert.equal(await r.text(),'fresh');assert.ok(w.store.has('http://x/reader/ui.mjs'));
});
test('anything off the list, POST and byte ranges never reach the cache',async()=>{
  const w=worker({fetcher:async()=>ok()});
  assert.equal(await w.fire(w.request('/api/config')),undefined);assert.equal(await w.fire(w.request('/api/key')),undefined);
  assert.equal(await w.fire(w.request('/reader/a.js',{method:'POST'})),undefined);
  assert.equal(await w.fire(w.request('/api/source',{headers:new Headers({range:'bytes=0-1'})})),undefined);
  assert.equal(await w.fire({...w.request('/x'),url:'http://other/reader/a.js'}),undefined);assert.equal(w.store.size,0);
});
test('a failed response is passed on and not stored',async()=>{
  const w=worker({fetcher:async()=>new Response('no',{status:403})}),r=await w.fire(w.request('/api/library'));
  assert.equal(r.status,403);assert.equal(w.store.size,0);
});
test('offline: the saved copy answers, the page is told, and later files skip the network',async()=>{
  let up=true,calls=0;const w=worker({fetcher:async()=>{calls++;if(!up)throw Error('refused');return ok('saved');}});
  await w.fire(w.request('/reader/a.mjs'));await w.fire(w.request('/reader/b.mjs'));up=false;calls=0;
  assert.equal(await (await w.fire(w.request('/reader/a.mjs'))).text(),'saved');assert.deepEqual(w.posted,['offline']);assert.equal(calls,1);
  assert.equal(await (await w.fire(w.request('/reader/b.mjs'))).text(),'saved');assert.equal(calls,1);
});
test('a page load after a failure asks the computer again and brings the app back online',async()=>{
  let up=true,calls=0;const w=worker({fetcher:async()=>{calls++;if(!up)throw Error('refused');return ok('new');}});
  await w.fire(w.request('/',{mode:'navigate'}));await w.fire(w.request('/reader/a.mjs'));up=false;await w.fire(w.request('/reader/a.mjs'));up=true;calls=0;
  assert.equal(await (await w.fire(w.request('/',{mode:'navigate'}))).text(),'new');assert.equal(calls,1);
  await w.fire(w.request('/reader/a.mjs'));assert.equal(calls,2);
});
test('offline navigation finds the page whatever the query',async()=>{
  let up=true;const w=worker({fetcher:async()=>{if(!up)throw Error('refused');return ok('page');}});
  await w.fire(w.request('/reader/index.html?id=1',{mode:'navigate'}));up=false;
  assert.equal(await (await w.fire(w.request('/reader/index.html?id=2',{mode:'navigate'}))).text(),'page');
  await assert.rejects(w.fire(w.request('/reader/other.mjs?id=2')));
});
test('a slow computer: the copy answers at once, and without a copy the app waits for the real answer',async()=>{
  const slow=()=>new Promise(r=>setTimeout(()=>r(ok('late')),120));
  const fresh=worker({fetcher:slow});assert.equal(await (await fresh.fire(fresh.request('/reader/y.mjs'))).text(),'late');
  let calls=0;const w=worker({fetcher:()=>calls++?slow():Promise.resolve(ok('saved'))});await w.fire(w.request('/reader/x.mjs'));
  assert.equal(await (await w.fire(w.request('/reader/x.mjs'))).text(),'saved');assert.deepEqual(w.posted,['offline']);
  assert.equal(await w.store.get('http://x/reader/x.mjs').text(),'late');
});
test('a request the page dropped says nothing about the computer',async()=>{
  let calls=0;const w=worker({fetcher:async()=>{if(!calls++)throw Object.assign(Error('dropped'),{name:'AbortError'});return ok('fresh');}});
  await assert.rejects(w.fire(w.request('/reader/a.mjs')),/dropped/);assert.equal(await (await w.fire(w.request('/reader/a.mjs'))).text(),'fresh');assert.deepEqual(w.posted,[]);
});
test('the offline app state keeps no accounts or key status',async()=>{
  let up=true;const body={config:{a:1},accounts:[{email:'a@b'}],keys:{openai:true},active_account:'a@b'};
  const w=worker({fetcher:async()=>{if(!up)throw Error('refused');return ok(JSON.stringify(body));}});
  await w.fire(w.request('/api/state?source=en'));up=false;
  const saved=await (await w.fire(w.request('/api/state?source=ru'))).json();
  assert.deepEqual(saved,{config:{a:1},accounts:[],keys:{},active_account:null});
  assert.equal(JSON.stringify([...w.store.keys()]).includes('source=en'),false);
});
test('only the newest books stay',async()=>{
  const w=worker({fetcher:async()=>ok()});for(const id of [1,2,3])await w.fire(w.request('/api/reader/book?id='+id));
  assert.deepEqual([...w.store.keys()].map(k=>k.split('=')[1]),['2','3']);
});
test('a broken cache never costs a working answer',async()=>{
  const w=worker({fetcher:async()=>ok('net'),broken:true});assert.equal(await (await w.fire(w.request('/reader/a.mjs'))).text(),'net');
  const dead=worker({fetcher:refused,broken:true});await assert.rejects(dead.fire(dead.request('/reader/a.mjs')));
});
test('a new version takes over and clears older caches',async()=>{
  const w=worker({fetcher:async()=>ok()});w.listeners.install({});assert.ok(w.self.skipped);
  let wait;w.listeners.activate({waitUntil:p=>{wait=p;}});await wait;assert.equal(w.caches.deleted,'old');assert.ok(w.self.claimed);
});

test('right after activation the page talks to the computer itself; the next start of the worker answers as usual',async()=>{
 let calls=0;const fetcher=async()=>{calls++;return new Response('x');},first=worker({fetcher,settle:60000});
 await new Promise(done=>first.listeners.activate({waitUntil:work=>work.then(done)}));
 assert.equal(await first.fire(first.request('/reader/a.mjs')),undefined);assert.equal(calls,0);
 const next=worker({fetcher,settle:60000});assert.ok(await next.fire(next.request('/reader/a.mjs')));assert.equal(calls,1);
});
