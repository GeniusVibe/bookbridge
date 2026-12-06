const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const root=path.resolve(__dirname,'..'),config=JSON.parse(fs.readFileSync(path.join(root,'config.json'))),source=fs.readFileSync(path.join(root,'static/reader/overview.mjs'),'utf8').replace(/^export /gm,'');
const png='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0L0AAAAASUVORK5CYII=',tick=()=>new Promise(r=>setTimeout(r,25));
async function fixture(run){
 const dom=new JSDOM(fs.readFileSync(path.join(root,'static/reader/index.html'),'utf8'),{runScripts:'outside-only',pretendToBeVisual:true,url:'http://127.0.0.1:8765/reader/index.html'}),w=dom.window,d=w.document,cfg=structuredClone(config.ui.reader),addon=cfg.addons.find(a=>a.id==='overview');
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};let disconnected=false,resize;
 w.ResizeObserver=class{constructor(fn){resize=fn;}observe(){}disconnect(){disconnected=true;}};
 d.documentElement.style.setProperty('--space-4','16px');d.documentElement.style.setProperty('--control-height','44px');w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));w.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.copy;
 const mod=w.eval('(function(){'+source+';return {install,overviewGeometry};})()'),cleanup=await mod.install({reader:cfg,addon}),dialog=d.getElementById('pageOverview'),viewport=d.querySelector('.page-overview');let bounds={width:390,height:500};for(const [k,v] of [['clientWidth','width'],['clientHeight','height']])Object.defineProperty(viewport,k,{get:()=>bounds[v]});
 const ready=cap=>w.dispatchEvent(new w.CustomEvent(w.BookBridge.events.documentReady,{detail:cap})),open=()=>d.getElementById('overviewToggle').click();
 const capability=(extra={})=>({unit:'page',total:600,current:()=>100,preview:async index=>({image:png,caption:'Page '+(index+1)}),navigate:async()=>{},...extra});
 try{await run({w,d,cfg,addon,dialog,viewport,ready,open,capability,install:mod.install,geometry:mod.overviewGeometry,cleanup,resize:()=>resize(),bounds:value=>{bounds=value;},disconnected:()=>disconnected});}
 finally{cleanup();w.close();}
}
test('overview is lazy and bounded; last real page is selectable without changing book while browsing',()=>fixture(async({d,dialog,ready,open,capability})=>{
 const previews=[],moves=[];ready(capability({preview:async index=>{previews.push(index);return {image:png,caption:'Page'};},navigate:async index=>moves.push(index)}));assert.equal(previews.length,0);assert.equal(d.getElementById('overviewToggle').disabled,false);open();await tick();
 assert.ok(d.querySelectorAll('.page-tile').length<=16);assert.ok(previews.length<=16);assert.equal(d.querySelector('[aria-current=page]').dataset.index,'100');assert.deepEqual(moves,[]);
 const jump=d.getElementById('overviewPage');jump.value=600;jump.dispatchEvent(new d.defaultView.Event('change'));await tick();assert.ok(d.querySelector('[data-index="599"]'));assert.deepEqual(moves,[]);d.querySelector('[data-index="599"]').click();await tick();assert.deepEqual(moves,[599]);assert.equal(dialog.open,false);assert.equal(d.activeElement.id,'optionsToggle');
}));
test('virtual scroll compression keeps million-page destinations reachable in grid and strip',()=>fixture(async({geometry,addon})=>{
 for(const view of ['grid','strip'])for(const total of [1,600,100000,1000000])for(const width of [360,768,1280]){
  const options={total,width,height:500,size:addon.preview_size,gap:16,caption:44,view,overscan:1,scrollSpan:addon.scroll_span_px},g=geometry(options);
  for(const index of [0,Math.floor(total/2),total-1]){const next=geometry({...options,offset:g.scroll(index)}),p=next.point(index);assert.ok(next.first<=index&&next.last>index,JSON.stringify({view,total,width,index,first:next.first,last:next.last}));assert.ok(next.last-next.first<=70);assert.ok((view==='strip'?p.x-g.scroll(index):p.y-g.scroll(index))>=-1);}
  assert.ok(g.width<=addon.scroll_span_px&&g.height<=addon.scroll_span_px);
 }
}));
test('view switch, keyboard, number jump and resize keep all pages with bounded DOM',()=>fixture(async({w,d,ready,open,capability,resize,bounds})=>{
 const moves=[];ready(capability({total:100000,navigate:async index=>moves.push(index)}));open();await tick();
 let button=d.querySelector('[data-index="100"]');button.dispatchEvent(new w.KeyboardEvent('keydown',{key:'End',bubbles:true,cancelable:true}));await tick();assert.equal(d.activeElement.dataset.index,'99999');assert.equal(d.querySelectorAll('.page-tile').length<20,true);
 d.querySelector('[data-view=strip]').click();await tick();assert.ok(d.querySelector('[data-index="99999"]'));assert.equal(d.querySelector('[data-view=strip]').getAttribute('aria-pressed'),'true');assert.equal(d.querySelectorAll('.page-tile').length<10,true);
 button=d.querySelector('[data-index="99999"]');button.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Home',bubbles:true,cancelable:true}));await tick();assert.equal(d.activeElement.dataset.index,'0');
 bounds({width:768,height:400});resize();await tick();assert.ok(d.querySelector('[data-index="0"]'));assert.deepEqual(moves,[]);
}));
test('preview concurrency is bounded across close/reopen and late results never paint',()=>fixture(async({w,d,ready,open,capability,dialog,addon})=>{
 const pending=[];ready(capability({current:()=>0,preview:(index,signal)=>new Promise(resolve=>pending.push({index,signal,resolve}))}));open();await tick();assert.equal(pending.length,addon.concurrency);dialog.close();assert.ok(pending.every(p=>p.signal.aborted));open();await tick();assert.equal(pending.length,addon.concurrency,'old work still owns its slots');
 pending.slice().forEach(p=>p.resolve({text:'STALE',caption:'Old'}));await tick();assert.equal(pending.length,addon.concurrency*2);assert.equal(d.querySelector('.page-overview').textContent.includes('STALE'),false);const cached=new w.Event('pagehide');cached.persisted=true;w.dispatchEvent(cached);assert.ok(d.getElementById('pageOverview'));
}));
test('empty/unsafe previews are visible failures with explicit retry; page navigation remains available',()=>fixture(async({w,d,addon,ready,open,capability})=>{
 let valid=false;const cap=capability({current:()=>0,preview:async()=>valid?{text:'<img src=x onerror=alert(1)>',caption:'Text'}:{image:'https://example.invalid/leak',text:'Must not bypass URL validation',caption:'Wrong'}});ready(cap);open();await tick();assert.equal(d.querySelector('.page-overview img'),null);assert.ok(d.querySelector('.page-overview-content output').textContent.includes(addon.labels.error));
 const retry=d.querySelector('.page-tile-retry:not([hidden])');assert.ok(retry);valid=true;retry.click();await tick();assert.equal(d.querySelectorAll('.page-overview img').length,0);assert.ok(d.querySelector('.page-overview').textContent.includes('<img src=x'));assert.equal(d.querySelector('.page-tile-preview').querySelector('img'),null);
 cap.navigate=async()=>{throw Error('Must not expose details');};d.querySelector('[data-index="0"]').click();await tick();assert.equal(d.getElementById('pageOverview').open,true);assert.equal(d.querySelector('.page-overview-content output').textContent,addon.labels.error);assert.equal(d.querySelector('[data-index="0"]').disabled,false);
}));
test('new engine invalidates old work, malformed packet warns and final disposal releases controls',()=>fixture(async({w,d,ready,open,capability,cleanup,disconnected})=>{
 let release;ready(capability({current:()=>0,preview:()=>new Promise(r=>{release=r;})}));open();await tick();ready(capability({unit:'section',total:3,current:()=>2,preview:async()=>({text:'Chapter',caption:'Section'})}));release({text:'OLD BOOK',caption:'Old'});await tick();assert.equal(d.getElementById('pageOverviewTitle').textContent,'Разделы');assert.equal(d.querySelector('.page-overview').textContent.includes('OLD BOOK'),false);
 ready({unit:'page',total:0});assert.equal(d.getElementById('overviewToggle').disabled,true);assert.ok(d.getElementById('message').textContent);assert.equal(d.getElementById('pageOverview').open,false);cleanup();assert.equal(disconnected(),true);assert.equal(d.getElementById('overviewToggle'),null);assert.equal(d.getElementById('pageOverview'),null);
}));

test('bounded cache evicts old previews and corrupt decoded images offer one explicit retry',()=>fixture(async({w,d,addon,ready,open,capability})=>{
 addon.cache_size=2;const calls=new Map(),cap=capability({current:()=>0,preview:async index=>{calls.set(index,(calls.get(index)||0)+1);return {image:png,caption:'Preview'};}});ready(cap);open();await tick();const initial=calls.get(0);ready(cap);await tick();assert.equal(calls.get(0),initial,'identical capability is idempotent');
 const jump=d.getElementById('overviewPage');jump.value=100;jump.dispatchEvent(new w.Event('change'));await tick();jump.value=1;jump.dispatchEvent(new w.Event('change'));await tick();assert.ok(calls.get(0)>initial,'old entry did not remain cached without bound');
 const tile=d.querySelector('[data-index="0"]').closest('.page-tile'),count=calls.get(0);tile.querySelector('img').dispatchEvent(new w.Event('error'));await tick();assert.equal(calls.get(0),count,'decode failure must not busy-retry');assert.equal(tile.querySelector('.page-tile-retry').hidden,false);tile.querySelector('.page-tile-retry').click();await tick();assert.equal(calls.get(0),count+1);assert.equal(tile.querySelector('.page-tile-retry').hidden,true);
}));

test('late navigation failure from the previous document cannot replace the new status',()=>fixture(async({d,addon,ready,open,capability})=>{
 let reject;ready(capability({current:()=>0,navigate:()=>new Promise((_,r)=>{reject=r;})}));open();await tick();d.querySelector('[data-index="0"]').click();ready(capability({total:3,current:()=>2}));await tick();const output=d.querySelector('.page-overview-content output'),before=output.textContent;reject(Error('Old document navigation failed'));await tick();assert.equal(output.textContent,before);assert.notEqual(output.textContent,addon.labels.error);
}));

test('overview uses the common sheet grabber and both sizes; disabling creates no controls',()=>fixture(async({w,d,cfg,addon,ready,open,capability,cleanup,install})=>{
 w.matchMedia=()=>({matches:true});const {installSheets}=await import('../static/sheets.mjs'),sheets=installSheets({document:d,config:{...config.ui.sheets,breakpoint_rem:config.ui.breakpoints.compact}});
 try{ready(capability());open();await tick();const dialog=d.getElementById('pageOverview'),grab=dialog.querySelector('.sheet-grabber');assert.equal(dialog.querySelectorAll('.sheet-grabber').length,1);assert.equal(dialog.querySelectorAll('#pageOverviewTitle').length,1);assert.equal(grab.getAttribute('aria-label'),config.ui.sheets.labels.resize);grab.click();await tick();assert.equal(dialog.style.getPropertyValue('--sheet-height'),String(config.ui.sheets.heights.expanded));dialog.querySelector('[data-dialog-close]').click();await tick();assert.equal(dialog.open,false);}
 finally{sheets.destroy();}
 cleanup();await install({reader:cfg,addon:{...addon,enabled:false}});assert.equal(d.getElementById('overviewToggle'),null);assert.equal(d.getElementById('pageOverview'),null);
}));
