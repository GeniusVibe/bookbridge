const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const c=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))),tick=()=>new Promise(r=>setImmediate(r));
const app=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
const pointer=(w,type,y,ts=0)=>{const e=new w.MouseEvent(type,{bubbles:true,cancelable:true,clientY:y,clientX:20});Object.defineProperty(e,'pointerId',{value:1});Object.defineProperty(e,'timeStamp',{value:ts});return e;};
test('a phone dialog gets one grabber that toggles between the configured heights',async()=>{
 const {installSheets}=await import('../static/sheets.mjs');const dom=new JSDOM('<dialog open><p>Book</p></dialog>',{pretendToBeVisual:true,runScripts:'outside-only'}),d=dom.window.document;let mobile=true;
 dom.window.eval(app);dom.window.matchMedia=()=>({matches:mobile});dom.window.HTMLDialogElement.prototype.close=function(){this.open=false;};
 const ui=installSheets({document:d,config:c.ui.sheets});await tick();const dialog=d.querySelector('dialog'),grab=dialog.querySelector('.sheet-grabber');
 assert.equal(dialog.dataset.sheet,'true');assert.equal(dialog.querySelectorAll('.sheet-grabber').length,1);assert.equal(grab.hidden,false);
 assert.equal(dialog.style.getPropertyValue('--sheet-height'),String(c.ui.sheets.heights.compact));
 assert.equal(grab.getAttribute('aria-label'),c.ui.sheets.labels.resize);assert.equal(grab.getAttribute('aria-expanded'),'false');
 grab.click();await tick();assert.equal(dialog.style.getPropertyValue('--sheet-height'),String(c.ui.sheets.heights.expanded));assert.equal(grab.getAttribute('aria-expanded'),'true');
 grab.click();await tick();assert.equal(dialog.style.getPropertyValue('--sheet-height'),String(c.ui.sheets.heights.compact));
 const another=d.createElement('dialog');d.body.append(another);await tick();assert.equal(d.querySelectorAll('.sheet-grabber').length,2);
 mobile=false;dom.window.dispatchEvent(new dom.window.Event('resize'));assert.equal(dialog.dataset.sheet,'false');assert.equal(grab.hidden,true);
 dialog.remove();another.remove();await tick();assert.equal(d.querySelectorAll('.sheet-grabber').length,0);
 ui.destroy();dom.window.close();
});
test('a drag snaps to the nearest height, a hard swipe down closes, a tap on the backdrop closes',async()=>{
 const {installSheets}=await import('../static/sheets.mjs');const dom=new JSDOM('<dialog open><header class="dialog-head"><h2>Notes</h2><button data-dialog-close>x</button></header><section class="dialog-content">Body</section></dialog>',{pretendToBeVisual:true,runScripts:'outside-only'}),w=dom.window,d=w.document;
 w.eval(app);w.matchMedia=()=>({matches:true});w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};w.innerHeight=1000;
 const ui=installSheets({document:d,config:c.ui.sheets}),dialog=d.querySelector('dialog'),grab=dialog.querySelector('.sheet-grabber'),{compact,expanded}=c.ui.sheets.heights,height=()=>dialog.style.getPropertyValue('--sheet-height'),unit=10;
 const drag=(target,from,to,step)=>{target.dispatchEvent(pointer(w,'pointerdown',from,0));d.dispatchEvent(pointer(w,'pointermove',(from+to)/2,step));d.dispatchEvent(pointer(w,'pointermove',to,2*step));return ts=>d.dispatchEvent(pointer(w,'pointerup',to,ts));};
 const slow=drag(grab,800,800-(expanded-compact)*unit,100);assert.equal(dialog.hasAttribute('data-dragging'),true);slow(500);assert.equal(dialog.hasAttribute('data-dragging'),false);assert.equal(height(),String(expanded));
 drag(dialog.querySelector('h2'),300,300+(expanded-compact)*unit,100)(500);assert.equal(height(),String(compact));assert.equal(dialog.open,true);
 drag(grab,300,300+3*unit,100)(500);assert.equal(height(),String(compact),'a short slow drag keeps the height');assert.equal(dialog.open,true);
 drag(grab,300,300+compact*unit,10)(30);assert.equal(dialog.open,false);
 dialog.open=true;dialog.dataset.sheet='true';
 dialog.querySelector('[data-dialog-close]').dispatchEvent(pointer(w,'pointerdown',100));assert.equal(dialog.hasAttribute('data-dragging'),false);
 dialog.getBoundingClientRect=()=>({left:0,right:400,top:500,bottom:1000});const tap=(down,up)=>{dialog.dispatchEvent(pointer(w,'pointerdown',down));dialog.dispatchEvent(new w.MouseEvent('click',{bubbles:true,clientX:20,clientY:up}));};
 tap(600,600);assert.equal(dialog.open,true);tap(600,-50);assert.equal(dialog.open,true,'a press inside that ends outside stays open');tap(-50,600);assert.equal(dialog.open,true);
 tap(-50,-50);assert.equal(dialog.open,false);
 ui.destroy();w.close();
});
test('library picker moves a single library and restores it on close',async()=>{
 const {createLibraryPicker}=await import('../static/library-picker.mjs');const dom=new JSDOM('<main><section class="history"><input id="search" value="Alice"></section></main>',{runScripts:'outside-only'});const d=dom.window.document;global.document=d;
 dom.window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};dom.window.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new dom.window.Event('close'));};
 dom.window.BookBridgeUI=c.ui.copy;dom.window.eval(app);const root=d.querySelector('.history');let loads=0;const picker=createLibraryPicker({root,load:async()=>loads++,config:()=>c.ui.library});await picker.open();assert.equal(d.querySelectorAll('.history').length,1);assert.ok(d.querySelector('dialog').contains(root));picker.close();assert.equal(root.parentElement.tagName,'MAIN');assert.equal(d.getElementById('search').value,'Alice');await picker.open();assert.equal(loads,2);picker.close();dom.window.close();delete global.document;
});
test('updated server sheet configuration controls breakpoint and label',async()=>{
 const {installSheets}=await import('../static/sheets.mjs');const dom=new JSDOM('<dialog open></dialog>',{runScripts:'outside-only'}),d=dom.window.document;let query='';
 dom.window.eval(app);dom.window.matchMedia=q=>{query=q;return {matches:true};};
 const config={...c.ui.sheets,breakpoint_rem:40};const controller=installSheets({document:d,config});
 const changed={...config,breakpoint_rem:51.25,labels:{...config.labels,resize:'Высота панели'}};
 d.dispatchEvent(new dom.window.CustomEvent('bookbridge:sheets-config',{detail:changed}));await tick();
 assert.equal(query,'(max-width: 51.25rem)');assert.equal(d.querySelector('.sheet-grabber').getAttribute('aria-label'),'Высота панели');
 controller.destroy();dom.window.close();
});
test('new default applies only to panels without a manual size choice',async()=>{
 const {installSheets}=await import('../static/sheets.mjs');const dom=new JSDOM('<dialog></dialog><dialog></dialog>',{runScripts:'outside-only'}),d=dom.window.document;
 dom.window.eval(app);dom.window.matchMedia=()=>({matches:true});const config={...c.ui.sheets,breakpoint_rem:40,default_state:'compact'},{compact,expanded}=c.ui.sheets.heights;
 const controller=installSheets({document:d,config});const [manual,automatic]=d.querySelectorAll('dialog'),height=x=>x.style.getPropertyValue('--sheet-height');
 manual.querySelector('.sheet-grabber').click();
 d.dispatchEvent(new dom.window.CustomEvent('bookbridge:sheets-config',{detail:{...config,default_state:'expanded'}}));
 assert.equal(height(manual),String(expanded));assert.equal(height(automatic),String(expanded));
 d.dispatchEvent(new dom.window.CustomEvent('bookbridge:sheets-config',{detail:{...config,default_state:'compact'}}));
 assert.equal(height(manual),String(expanded));assert.equal(height(automatic),String(compact));
 controller.destroy();dom.window.close();
});
test('the dialog header is never rebuilt: title and close stay where the markup put them',async()=>{
 const {installSheets}=await import('../static/sheets.mjs');const dom=new JSDOM('<dialog aria-labelledby="title"><header class="dialog-head"><h2 id="title">Notes</h2><button data-dialog-close>Close</button></header><section class="dialog-content">Body</section></dialog>',{runScripts:'outside-only'}),w=dom.window,d=w.document;let mobile=true;
 w.eval(app);w.matchMedia=()=>({matches:mobile});const controller=installSheets({document:d,config:c.ui.sheets}),dialog=d.querySelector('dialog'),title=d.getElementById('title'),head=dialog.querySelector('.dialog-head');
 const stable=()=>{assert.equal(title.parentElement,head);assert.equal(head.querySelectorAll('[data-dialog-close]').length,1);assert.equal(dialog.querySelectorAll('.sheet-grabber').length,1);};
 stable();mobile=false;w.dispatchEvent(new w.Event('resize'));stable();mobile=true;w.dispatchEvent(new w.Event('resize'));stable();
 d.dispatchEvent(new w.CustomEvent('bookbridge:sheets-config',{detail:{...c.ui.sheets,enabled:false}}));stable();assert.equal(dialog.dataset.sheet,'false');
 controller.destroy();assert.equal(dialog.querySelectorAll('.sheet-grabber').length,0);assert.equal(dialog.dataset.sheet,undefined);assert.equal(title.parentElement,head);w.close();
});
test('sheet grabber recovers after initial preferences failure',async()=>{
 const dom=new JSDOM('<dialog></dialog>',{runScripts:'outside-only'}),d=dom.window.document;global.document=d;global.window=dom.window;
 dom.window.eval(app);dom.window.matchMedia=()=>({matches:true});dom.window.console.warn=()=>{};
 dom.window.BookBridge={...dom.window.BookBridge,preferences:async()=>{throw new Error('offline');},currentSheets:()=>undefined};
 try{
  await import('../static/sheets-loader.mjs?retry-test');
  d.dispatchEvent(new dom.window.CustomEvent('bookbridge:sheets-config',{detail:{...c.ui.sheets,breakpoint_rem:40}}));await tick();
  assert.equal(d.querySelectorAll('.sheet-grabber').length,1);
 }finally{dom.window.close();delete global.document;delete global.window;}
});
