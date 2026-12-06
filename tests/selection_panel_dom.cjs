const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const root=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'))),labels=cfg.ui.reader.addons.find(a=>a.id==='selection').labels;
const tick=()=>new Promise(r=>setImmediate(r));
async function fixture(){
 const dom=new JSDOM('<button id="focus">Read</button><iframe id="book"></iframe>',{pretendToBeVisual:true,runScripts:'outside-only'}),d=dom.window.document;
 dom.window.BookBridgeUI=cfg.ui.copy;dom.window.eval(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'));dom.window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
 dom.window.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new dom.window.Event('close'));};
 let config={enabled:true,labels,limit:5000,provider:'offline',providerLabel:'Local',model:'',source:'en',target:'ru',documentId:'a'};
 const calls=[],copies=[];let resolve,reject;
 const {createSelectionPanel}=await import('../static/reader/selection-panel.mjs');
 const panel=createSelectionPanel({document:d,getConfig:()=>config,request:p=>{calls.push(p);return new Promise((a,b)=>{resolve=a;reject=b;});},clipboard:{writeText:async t=>copies.push(t)}});
 return {dom,d,panel,calls,copies,config,done:async value=>{resolve(value);await tick();},fail:async()=>{reject(Error('offline'));await tick();},status:()=>d.querySelector('[role=status]').textContent,button:text=>[...d.querySelectorAll('dialog button')].find(x=>x.textContent===text),result:()=>d.querySelector('textarea')};
}
test('one dialog, explicit translation, copy and reader position retained',async()=>{
 const f=await fixture();try{const frame=f.d.getElementById('book');frame.dataset.page='37';f.d.getElementById('focus').focus();
 f.panel.open('<img src=x> Hello');assert.equal(f.calls.length,1);assert.equal(f.d.querySelector('dialog img'),null);f.button(labels.panel_translate).click();assert.equal(f.calls.length,1);
 await f.done({translation:'Привет',model:'Actual model',warnings:[]});assert.equal(f.result().value,'Привет');assert.match(f.d.querySelector('.model').textContent,/Actual/);
 f.button(labels.panel_copy).click();await tick();assert.deepEqual(f.copies,['Привет']);f.panel.close();assert.equal(f.d.activeElement.id,'focus');assert.equal(frame.dataset.page,'37');
 f.panel.open('Again');assert.equal(f.d.querySelectorAll('dialog').length,1);await f.done({translation:'Снова'});
 }finally{f.panel.destroy();f.dom.window.close();}
});
test('close/reopen keeps pending lock; stale response never replaces new selection',async()=>{
 const f=await fixture();try{f.panel.open('First');f.panel.close();f.panel.open('First');assert.equal(f.calls.length,1);f.panel.close();f.panel.open('Second');assert.equal(f.calls.length,1);
 await f.done({translation:'Первый'});assert.equal(f.result().value,'');assert.equal(f.button(labels.panel_translate).disabled,false);f.button(labels.panel_translate).click();assert.equal(f.calls[1].text,'Second');await f.done({translation:'Второй'});assert.equal(f.result().value,'Второй');
 }finally{f.panel.destroy();f.dom.window.close();}
});
test('empty/error responses remain retryable and directions are snapshotted',async()=>{
 const f=await fixture();try{f.config.source='ru';f.config.target='en';f.panel.open('Книга');f.config.target='de';assert.equal(f.calls[0].target,'en');await f.done({translation:'  '});assert.match(f.status(),/пустой/);f.button(labels.panel_translate).click();await f.fail();assert.match(f.status(),/offline/);f.button(labels.panel_translate).click();await f.done({translation:'Book',warnings:['check']});assert.equal(f.status(),labels.panel_warning);
 }finally{f.panel.destroy();f.dom.window.close();}
});
test('disabled, too long, destroy during request',async()=>{
 const f=await fixture();try{f.config.enabled=false;assert.equal(f.panel.open('Hello'),false);f.config.enabled=true;assert.equal(f.panel.open('x'.repeat(5001)),false);assert.equal(f.calls.length,0);f.panel.open('Hello');f.panel.destroy();await f.done({translation:'Привет'});assert.equal(f.d.querySelector('dialog'),null);
 }finally{f.dom.window.close();}
});
test('text anchors span inline markup, preserve UTF16 and reject changed content',async()=>{
 const {anchorRange,restoreRange}=await import('../static/reader/anchors.mjs');const dom=new JSDOM('<p>Hi <b>📚 reader</b>, hello.</p>'),d=dom.window.document,p=d.querySelector('p'),r=d.createRange();
 r.setStart(p.firstChild,1);r.setEnd(p.querySelector('b').firstChild,4);const a=anchorRange(p,r,'epub:0');assert.equal(a.quote,'i 📚 r');assert.equal(restoreRange(p,a).toString(),a.quote);p.firstChild.textContent='Changed';assert.equal(restoreRange(p,a),null);dom.window.close();
});
