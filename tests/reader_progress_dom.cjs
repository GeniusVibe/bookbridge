const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{pathToFileURL}=require('node:url');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const ROOT=path.resolve(__dirname,'..'),reader=JSON.parse(fs.readFileSync(path.join(ROOT,'config.json'))).ui.reader,KEY='bookbridge-progress-view';
const tick=ms=>new Promise(r=>setTimeout(r,ms));
async function fixture(run,store=new Map()){
 const dom=new JSDOM(fs.readFileSync(path.join(ROOT,'static/reader/index.html'),'utf8'),{runScripts:'outside-only'}),w=dom.window,d=w.document,previous={window:global.window,document:global.document,localStorage:global.localStorage};
 w.eval(fs.readFileSync(path.join(ROOT,'static/app.js'),'utf8'));Object.assign(global,{window:w,document:d,localStorage:{getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v))}});
 try{await run({w,d,store,ui:await import(pathToFileURL(path.join(ROOT,'static/reader/ui.mjs')).href),cfg:{...structuredClone(reader),navigation:{...reader.navigation,preview_delay_ms:0,preview_cache:1}}});}
 finally{for(const [k,v] of Object.entries(previous))if(v===undefined)delete global[k];else global[k]=v;w.close();}
}
// jsdom has no PointerEvent: a mouse event carries the pointer fields.
const pointer=(w,type,props)=>{const e=new w.MouseEvent(type,{buttons:0,...props});Object.defineProperty(e,'pointerType',{value:props.pointerType||'mouse'});return e;};
const open=d=>d.getElementById('progressPreview').hasAttribute('data-open');
test('scrubbing previews only, preserves counters, commits once and uses a bounded cache',()=>fixture(async({w,d,ui,cfg})=>{
 const previews=[],moves=[],errors=[],panel=d.getElementById('progressPreview');const p=ui.createReaderProgress({reader:cfg,navigate:n=>moves.push(n),preview:async n=>{previews.push(n);return {text:'Preview '+n};},onError:e=>errors.push(e)}),range=d.getElementById('progress'),status=d.getElementById('progressStatus');
 p.update({page:3,total:1200});assert.equal(d.getElementById('pages').textContent,'/ 1200');assert.equal(status.textContent,'0%','the first configured view is the percentage');status.click();assert.equal(status.textContent,'3 / 1200','the book view keeps the full total');
 const input=async n=>{range.value=n;range.dispatchEvent(new w.Event('input'));await tick(15);};
 assert.equal(open(d),false);await input(10);assert.equal(moves.length,0);assert.equal(previews.length,1);assert.equal(open(d),true);assert.equal(panel.hidden,false,'the panel opens through data-open, never hidden');assert.equal(panel.querySelector('div').textContent,'Preview 10');
 p.update({page:4,total:1200});assert.equal(range.value,'10');
 await input(10);assert.equal(previews.length,1);await input(11);await input(10);assert.deepEqual(previews,[10,11,10]);
 range.dispatchEvent(new w.Event('change'));await tick(0);assert.deepEqual(moves,[10]);assert.equal(open(d),false);assert.equal(panel.hidden,false);assert.equal(errors.length,0);
}));
test('stale preview is cancelled, errors retry, cancelled scrub never navigates',()=>fixture(async({w,d,ui,cfg})=>{
 let release,firstSignal,fail=false,calls=0;const moves=[],errors=[];
 const p=ui.createReaderProgress({reader:cfg,navigate:async()=>{throw Error('move failed');},preview:(n,signal)=>{calls++;if(n===1){firstSignal=signal;return new Promise(r=>{release=()=>r({text:'Old'});});}if(fail)throw Error('preview failed');return {text:'Current'};},onError:e=>errors.push(e.message)}),range=d.getElementById('progress');p.update({page:1,total:20});
 range.value=1;range.dispatchEvent(new w.Event('input'));await tick(15);range.value=2;range.dispatchEvent(new w.Event('input'));await tick(15);assert.ok(firstSignal.aborted);release();await tick(0);assert.equal(d.querySelector('#progressPreview div').textContent,'Current');
 fail=true;range.value=3;range.dispatchEvent(new w.Event('input'));await tick(15);assert.equal(d.querySelector('#progressPreview div').textContent,cfg.labels.preview_error);fail=false;range.dispatchEvent(new w.Event('input'));await tick(15);assert.equal(d.querySelector('#progressPreview div').textContent,'Current');
 assert.equal(open(d),true);range.dispatchEvent(new w.Event('pointercancel'));assert.equal(range.value,'0');assert.equal(open(d),false);
 range.value=5;range.dispatchEvent(new w.Event('change'));await tick(0);assert.deepEqual(errors,['move failed']);assert.equal(range.value,'0');assert.ok(calls>=4);assert.equal(moves.length,0);
}));
test('preview result shapes: image with alt and caption, text, and live content that stays under the engine and is never cached',()=>fixture(async({w,d,ui,cfg})=>{
 const answers={1:{image:'data:image/png;base64,AAAA',caption:'Страница 2 из 9'},2:{text:'Только текст'},3:{live:true,caption:'33%'}},calls=[];
 const p=ui.createReaderProgress({reader:cfg,navigate:()=>{},preview:async n=>{calls.push(n);return answers[n];},onError:assert.fail}),range=d.getElementById('progress'),content=d.querySelector('#progressPreview div'),caption=d.querySelector('#progressPreview output');p.update({page:1,total:10});
 const input=async n=>{range.value=n;range.dispatchEvent(new w.Event('input'));await tick(15);};
 assert.equal(p.surface,content,'surface is the content box that live renditions draw into');
 await input(1);const img=content.querySelector('img');assert.equal(img.getAttribute('src'),answers[1].image);assert.equal(img.alt,answers[1].caption);assert.equal(caption.textContent,answers[1].caption);
 await input(2);assert.equal(content.querySelector('img'),null);assert.equal(content.textContent,'Только текст');assert.equal(caption.textContent,Math.round(2/9*100)+'%','without a caption the output keeps the percentage');
 content.replaceChildren(Object.assign(d.createElement('canvas'),{id:'live'}));await input(3);assert.ok(content.querySelector('#live'),'a live preview leaves what the engine drew');assert.equal(caption.textContent,'33%');
 await input(3);assert.deepEqual(calls,[1,2,3,3],'live previews are asked for again each time');
}));
test('mouse hover over the bar shows a preview that follows the thumb and stays inside the bar; touch, drag and a disabled bar do not',()=>fixture(async({w,d,ui,cfg})=>{
 const previews=[],moves=[],panel=d.getElementById('progressPreview'),range=d.getElementById('progress'),bar=d.getElementById('readerProgress'),rect=(left,width)=>({left,width,top:0,height:10,right:left+width,bottom:10});
 let barBox=rect(0,400);range.getBoundingClientRect=()=>rect(100,200);bar.getBoundingClientRect=()=>barBox;Object.defineProperty(panel,'offsetWidth',{value:60});
 const p=ui.createReaderProgress({reader:cfg,navigate:n=>moves.push(n),preview:async n=>{previews.push(n);return {text:'At '+n};},onError:assert.fail});p.update({page:1,total:101});
 const hover=async(x,props={})=>{range.dispatchEvent(pointer(w,'pointermove',{clientX:x,...props}));await tick(15);};
 await hover(200);assert.deepEqual(previews,[50]);assert.equal(open(d),true);assert.equal(panel.style.left,'170px','centred on the pointer position along the bar');assert.equal(panel.querySelector('div').textContent,'At 50');
 await hover(300);assert.equal(panel.style.left,'270px');barBox=rect(0,250);await hover(300);assert.equal(panel.style.left,'190px','never past the right edge of the bar');
 range.getBoundingClientRect=()=>rect(10,200);barBox=rect(0,400);await hover(10);assert.equal(panel.style.left,'0px','never past the left edge');assert.equal(previews.at(-1),0);
 range.dispatchEvent(pointer(w,'pointerleave',{clientX:0}));assert.equal(open(d),false,'leaving the bar closes the preview');
 const seen=previews.length;await hover(100,{pointerType:'touch'});await hover(100,{buttons:1});assert.equal(previews.length,seen,'touch and a pressed button are handled by the slider itself');
 p.update({page:1,total:101,enabled:false});assert.equal(range.disabled,true);await hover(100);assert.equal(previews.length,seen);assert.equal(open(d),false);assert.deepEqual(moves,[],'hovering never navigates');
 range.getBoundingClientRect=()=>rect(100,200);p.update({page:1,total:101});range.value=20;range.dispatchEvent(new w.Event('input'));range.dispatchEvent(pointer(w,'pointerleave',{clientX:0}));assert.equal(open(d),true,'leaving while dragging keeps the preview');
 range.onblur();assert.equal(open(d),false);
}));
test('zoom selector and step buttons can share one current value without rebuilding book',()=>fixture(async({w,d,ui,cfg})=>{
 const values=[];const update=ui.configureReaderZoom({label:cfg.labels.zoom,choices:[['page-fit',cfg.labels.fit_page],['1','100%']],value:'page-fit',format:n=>Math.round(n*100)+'%',change:v=>values.push(v),onError:()=>{}});
 update(1.1);assert.equal(d.getElementById('zoom').value,'1.1');assert.equal(d.querySelector('[data-current]').textContent,'110%');update(1.2);assert.equal(d.querySelectorAll('[data-current]').length,1);
 d.getElementById('zoom').value='page-fit';d.getElementById('zoom').dispatchEvent(new w.Event('change'));assert.deepEqual(values,['page-fit']);
}));

test('disabled progress retains page counts without exposing a scrubber',()=>fixture(async({d,ui,cfg})=>{
 cfg.navigation.enabled=false;const p=ui.createReaderProgress({reader:cfg,navigate:()=>assert.fail('no navigation'),preview:()=>assert.fail('no preview'),onError:()=>{}}),status=d.getElementById('progressStatus');p.update({page:1,total:600});assert.equal(d.getElementById('pages').textContent,'/ 600');assert.equal(d.getElementById('readerProgress').hidden,false);assert.equal(d.getElementById('progress').hidden,true);assert.equal(d.getElementById('progress').disabled,true);
 assert.equal(status.textContent,'0%');status.click();assert.equal(status.textContent,'1 / 600','the counters stay reachable without a scrubber');
}));
test('progress views: the status button cycles the views the engine supplied, in configured order, and remembers the choice',()=>fixture(async({d,ui,cfg,store})=>{
 const p=ui.createReaderProgress({reader:cfg,navigate:()=>{},preview:()=>({text:''}),onError:assert.fail}),range=d.getElementById('progress'),status=d.getElementById('progressStatus'),ids=cfg.progress_views.map(r=>r.id);
 assert.deepEqual(ids,['percent','screen','book','chapter']);
 const views={chapter:'§4 · 3 / 17',book:'4 / 368',screen:'≈ 3 / 17',percent:'4%',unknown:'ignored'};
 p.update({page:4,total:368,unit:cfg.labels.section,value:40,max:1000,views,detail:'Страница 3 из 17'});
 assert.equal(status.tagName,'BUTTON');assert.equal(status.type,'button');assert.equal(status.disabled,false);
 const seen=[];for(let i=0;i<ids.length+1;i++){seen.push([status.textContent,status.title,status.getAttribute('aria-label')]);status.click();}
 assert.deepEqual(seen.map(r=>r[0]),['4%','≈ 3 / 17','4 / 368','§4 · 3 / 17','4%'],'order comes from config, not from the object');
 assert.deepEqual(seen.slice(0,4).map(r=>r[1]),cfg.progress_views.map(r=>r.label));assert.deepEqual(seen.slice(0,4).map(r=>r[2]),cfg.progress_views.map((r,i)=>r.label+': '+seen[i][0]));
 assert.equal(store.get(KEY),'screen');status.click();assert.equal(store.get(KEY),'book');assert.equal(status.textContent,'4 / 368');
 p.update({page:5,total:368,unit:cfg.labels.section,value:50,max:1000,views:{...views,book:'5 / 368'}});assert.equal(status.textContent,'5 / 368','a new position keeps the chosen view');
 assert.equal(range.getAttribute('aria-valuetext'),cfg.labels.position.replace('{unit}',cfg.labels.section).replace('{current}',5).replace('{total}',368));
 p.update({page:4,total:368,unit:cfg.labels.section,value:40,max:1000,views,detail:'Страница 3 из 17'});assert.ok(range.getAttribute('aria-valuetext').endsWith(' · Страница 3 из 17'),'detail goes to the slider text');
 assert.equal(d.getElementById('page').getAttribute('aria-label'),cfg.labels.section);assert.equal(d.getElementById('page').title,cfg.labels.section);assert.equal(d.getElementById('pages').title,cfg.labels.position.replace('{unit}',cfg.labels.section).replace('{current}',4).replace('{total}',368));
}));
test('progress views: choice survives a new reader, a view that vanished falls back to the first one, one view disables the button',()=>fixture(async({d,ui,cfg,store})=>{
 store.set(KEY,'chapter');const make=()=>ui.createReaderProgress({reader:cfg,navigate:()=>{},preview:()=>({text:''}),onError:assert.fail}),status=d.getElementById('progressStatus');
 const p=make();p.update({page:2,total:30,views:{percent:'7%',chapter:'§2 · 1 / 9'}});assert.equal(status.textContent,'§2 · 1 / 9','the saved view comes back after reopening');
 p.update({page:2,total:30,views:{percent:'7%',book:'2 / 30'}});assert.equal(status.textContent,'7%','a view the document does not offer falls back to the first available one');assert.equal(store.get(KEY),'chapter','without overwriting the saved choice');
 status.click();assert.equal(status.textContent,'2 / 30');assert.equal(store.get(KEY),'book');
 p.update({page:2,total:30,views:{percent:'7%'}});assert.equal(status.disabled,true);assert.equal(status.textContent,'7%');status.click();assert.equal(store.get(KEY),'book','a lone view has nothing to cycle to');
 store.set(KEY,'no-such-view');const q=make();q.update({page:1,total:30});assert.equal(status.textContent,'0%');
 const defaults=['0%','1 / 30'];status.click();assert.equal(status.textContent,defaults[1],'without views the reader offers percent and book');status.click();assert.equal(status.textContent,defaults[0]);
}));
test('progress views: unavailable or throwing storage never breaks reading',()=>fixture(async({w,d,ui,cfg})=>{
 global.localStorage={getItem(){throw new w.DOMException('denied','SecurityError');},setItem(){throw new w.DOMException('denied','SecurityError');}};
 const p=ui.createReaderProgress({reader:cfg,navigate:()=>{},preview:()=>({text:''}),onError:assert.fail}),status=d.getElementById('progressStatus');p.update({page:2,total:30});assert.equal(status.textContent,'3%');
 status.click();assert.equal(status.textContent,'2 / 30','the choice still applies for this session');
}));
test('compact counters keep the full accessible scope and precise progress',()=>fixture(async({d,ui,cfg})=>{
 const p=ui.createReaderProgress({reader:cfg,navigate:()=>{},preview:()=>({text:''}),onError:assert.fail}),range=d.getElementById('progress'),status=d.getElementById('progressStatus');
 p.update({page:2,total:188,detail:'Подробности'});assert.equal(status.textContent,'1%');assert.equal(status.getAttribute('aria-label'),cfg.progress_views[0].label+': 1%');assert.ok(range.getAttribute('aria-valuetext').includes('188'));assert.ok(range.getAttribute('aria-valuetext').includes('Подробности'));assert.ok(Math.abs(parseFloat(range.style.getPropertyValue('--reader-progress-position'))-100/187)<1e-8);
 p.update({page:4,total:368,unit:cfg.labels.section,value:40,max:1000,percent:3.6});assert.equal(status.textContent,'4%','an engine percentage wins over the slider share');assert.equal(d.getElementById('page').getAttribute('aria-label'),cfg.labels.section);assert.ok(range.getAttribute('aria-valuetext').startsWith(cfg.labels.section));assert.ok(range.getAttribute('aria-valuetext').includes('368'));
 assert.equal(range.max,'1000');assert.equal(range.value,'40');assert.ok(Math.abs(parseFloat(range.style.getPropertyValue('--reader-progress-position'))-4)<1e-8);
}));
