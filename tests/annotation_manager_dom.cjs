const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const a=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))).ui.reader.addons.find(a=>a.id==='selection'),L=a.labels;
const tick=()=>new Promise(r=>setImmediate(r));
test('single manager supports all books, filtering, create, update and delete',async()=>{
 const {createAnnotationManager}=await import('../static/reader/annotation-manager.mjs');const dom=new JSDOM('',{runScripts:'outside-only'}),d=dom.window.document;
 dom.window.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))).ui.copy;dom.window.eval(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'));dom.window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};dom.window.HTMLDialogElement.prototype.close=function(){this.open=false;};
 const anchor={scope:'epub:0',start:0,end:5,quote:'Hello'};let marks=[{id:'1',book_id:'a',book_title:'Alice',anchor,color:'yellow',note:'First'},{id:'2',book_id:'b',book_title:'Book B',anchor,color:'blue',note:'Second'}],changes=0;
 const request=async(path,body)=>{
   if(path.endsWith('/remove'))marks=marks.filter(m=>m.id!==body.mark_id);
   else if(body){let m=marks.find(m=>m.book_id===body.id&&m.anchor.start===body.anchor.start);if(!m){m={id:'3',book_id:body.id,book_title:'Alice',anchor:body.anchor};marks.push(m);}Object.assign(m,{color:body.color,note:body.note});}
   return {marks:structuredClone(marks)};
 };
 const manager=createAnnotationManager({document:d,request,labels:L,options:a.annotations,onChange:()=>changes++});const button=t=>[...d.querySelectorAll('button')].find(b=>b.textContent===t||b.getAttribute('aria-label')===t);
 await manager.open();assert.equal(d.querySelectorAll('.annotation-card').length,2);
 const filter=d.querySelector('select');filter.value='b';filter.dispatchEvent(new dom.window.Event('change'));assert.equal(d.querySelectorAll('.annotation-card').length,1);
 button(L.edit).click();d.querySelector('textarea').value='Changed';d.querySelector('.annotation-color[aria-label="Розовый"]').click();button(dom.window.BookBridgeUI.save).click();await tick();await tick();assert.equal(marks[1].note,'Changed');assert.equal(marks[1].color,'pink');
 button(L.edit).click();button(L.remove).click();await tick();await tick();assert.equal(marks.length,1);
 await manager.open({book_id:'a',anchor:{...anchor,start:7,end:12},color:'green',note:''});d.querySelector('textarea').value='New';button(dom.window.BookBridgeUI.save).click();await tick();await tick();assert.equal(marks.length,2);assert.equal(changes,3);
 assert.equal(d.querySelectorAll('dialog').length,1);manager.destroy();dom.window.close();
});
