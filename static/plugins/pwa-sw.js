// Network first: next to the computer the app is always current, and the cache answers only when the computer cannot.
const CONFIG=/*CONFIG*/{};
const cacheable=url=>url.origin===location.origin&&(CONFIG.cache_paths.includes(url.pathname)||CONFIG.cache_prefixes.some(prefix=>url.pathname.startsWith(prefix)));

// Chrome stops a just-activated worker about 3 s later and fails whatever it is still answering,
// so for these first seconds the page talks to the computer itself. The next start of the worker has no such pause.
let settled=0;

self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',event=>{settled=Date.now()+CONFIG.settle_ms;event.waitUntil((async()=>{
  for(const name of await caches.keys())if(name!==CONFIG.cache)await caches.delete(name);
  await self.clients.claim();
})());});

// The offline copy of the app state keeps what the screens need and drops accounts and key status.
async function blank(response){
  const body=await response.json();for(const key of CONFIG.state_private)if(key in body)body[key]=Array.isArray(body[key])?[]:body[key]&&typeof body[key]==='object'?{}:null;
  return new Response(JSON.stringify(body),{headers:{'Content-Type':'application/json'}});
}

async function store(request,response){
  const cache=await caches.open(CONFIG.cache),path=new URL(request.url).pathname;
  await cache.put(path===CONFIG.state_path?path:request,path===CONFIG.state_path?await blank(response):response);
  if(!path.startsWith(CONFIG.book_prefix))return;
  const books=(await cache.keys()).filter(row=>new URL(row.url).pathname.startsWith(CONFIG.book_prefix));
  for(const row of books.slice(0,Math.max(0,books.length-CONFIG.max_books)))await cache.delete(row);
}

async function tell(){for(const client of await self.clients.matchAll())client.postMessage('offline');}

// After a failure the computer is left alone for a while: otherwise every file of the app waits out its own timeout.
// A page load still asks it: only that answer carries the session cookie of a computer that has just come back.
let resting=0;

async function answer(event){
  const {request}=event,path=new URL(request.url).pathname;let timer;
  const copy=()=>caches.match(request,{cacheName:CONFIG.cache,ignoreSearch:request.mode==='navigate'||path===CONFIG.state_path}).catch(()=>undefined);
  if(request.mode!=='navigate'&&Date.now()<resting){const saved=await copy();if(saved)return saved;}
  const network=fetch(request);
  // A broken or full cache must never cost a working answer, and a late answer still refreshes the copy.
  event.waitUntil(network.then(response=>{resting=0;if(response.status===200)return store(request,response.clone()).catch(error=>console.warn('Cache write failed:',error.name));},()=>{}));
  try{
    const response=await Promise.race([network,new Promise((_,reject)=>{timer=setTimeout(reject,CONFIG.timeout_ms,Error('timeout'));})]);clearTimeout(timer);
    return response;
  }catch(error){
    clearTimeout(timer);if(error.name==='AbortError')throw error;  // the page dropped this request: the computer is fine
    resting=Date.now()+CONFIG.retry_ms;
    const saved=await copy();if(!saved)return network;  // nothing saved: a slow computer still beats no answer
    event.waitUntil(tell());return saved;
  }
}

self.addEventListener('fetch',event=>{
  if(Date.now()<settled)return;
  // PDF.js asks for byte ranges, and a partial response cannot be stored.
  if(event.request.method==='GET'&&!event.request.headers.has('range')&&cacheable(new URL(event.request.url)))event.respondWith(answer(event));
});
