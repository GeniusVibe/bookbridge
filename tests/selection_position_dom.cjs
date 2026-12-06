const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const bounds={left:0,top:50,right:390,bottom:600},size={width:184,height:100},gap=8;
const overlap=(p,r,s=size)=>Math.max(0,Math.min(p.left+s.width,r.left+r.width)-Math.max(p.left,r.left))*Math.max(0,Math.min(p.top+s.height,r.top+r.height)-Math.max(p.top,r.top));
test('menu avoids all selected lines, including lines before the final rectangle',async()=>{
 const {selectionMenuPosition:place}=await import('../static/reader/anchors.mjs');
 const lines=[{left:20,top:180,width:340,height:20},{left:20,top:210,width:280,height:20}];
 const above=place(lines,size,bounds,gap);assert.ok(above.top+size.height<=180-gap);assert.ok(lines.every(r=>overlap(above,r)===0));
 const nearTop=lines.map(r=>({...r,top:r.top-120})),below=place(nearTop,size,bounds,gap);assert.ok(below.top>=110+gap);assert.ok(nearTop.every(r=>overlap(below,r)===0));
});
test('side placement, clipped lines and nonzero viewport offsets stay inside available space',async()=>{
 const {selectionMenuPosition:place}=await import('../static/reader/anchors.mjs');
 const lines=[{left:20,top:50,width:60,height:550}],side=place(lines,size,bounds,gap);assert.equal(overlap(side,lines[0]),0);assert.ok(side.left>=80);
 const viewport={left:30,top:100,right:350,bottom:420},visible={left:40,top:250,width:290,height:20};
 const point=place([{left:40,top:-200,width:290,height:20},visible],size,viewport,gap);assert.equal(overlap(point,visible),0);assert.ok(point.left>=38&&point.left+size.width<=342);assert.ok(point.top>=108&&point.top+size.height<=412);
});
test('full-screen selection uses bounded fallback, and no rectangles use bottom center',async()=>{
 const {selectionMenuPosition:place}=await import('../static/reader/anchors.mjs');
 for(const rects of [[{left:0,top:0,width:390,height:900}],[]]){
  const p=place(rects,size,bounds,gap);assert.ok(p.left>=gap&&p.left+size.width<=bounds.right-gap);assert.ok(p.top>=bounds.top+gap&&p.top+size.height<=bounds.bottom-gap);
 }
 assert.deepEqual(place([],size,bounds,gap),{left:103,top:492});
});
test('actual menu accounts for chapter offsets, scrolling and the visual viewport',async()=>{
 const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
 const dom=new JSDOM('<nav></nav><p id="message"></p><div id="viewerContainer"><div id="viewer"><div class="textLayer">Hello reader</div></div><iframe></iframe></div>',{runScripts:'outside-only'}),w=dom.window,d=w.document;
 const names=['window','document','parent','location'],saved=Object.fromEntries(names.map(k=>[k,global[k]]));Object.assign(global,{window:w,document:d,parent:w,location:w.location});
 const c=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))),addon=structuredClone(c.ui.reader.addons.find(a=>a.id==='selection'));addon.annotations.enabled=false;
 try{
  w.BookBridgeUI=c.ui.copy;w.eval(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'));Object.defineProperty(w,'innerWidth',{value:390});Object.defineProperty(w,'innerHeight',{value:600});
  const host=new w.EventTarget();Object.assign(host,{innerWidth:390,innerHeight:600,visualViewport:new w.EventTarget()});Object.assign(host.visualViewport,{width:390,height:600,offsetLeft:0,offsetTop:0});Object.defineProperty(w,'frameElement',{value:{ownerDocument:{defaultView:host},getBoundingClientRect:()=>({left:0,top:100})}});
  const vv=new w.EventTarget();Object.assign(vv,{offsetLeft:0,offsetTop:0,width:390,height:600});Object.defineProperty(w,'visualViewport',{value:vv});
  d.getElementById('viewerContainer').getBoundingClientRect=()=>({left:0,top:50,width:390,height:550});
  const {install}=await import('../static/reader/selection.mjs?position-tests');await install({reader:c.ui.reader,addon,kind:'source',id:'a'.repeat(32),documentId:'a'.repeat(32),selectionLimit:5000});
  const menu=d.querySelector('.selection-menu');menu.style.setProperty('--space-2','8px');menu.getBoundingClientRect=()=>size;
  let rects=[{left:20,top:180,width:340,height:20},{left:20,top:210,width:280,height:20}];w.Range.prototype.getClientRects=()=>rects;
  const root=d.querySelector('.textLayer'),range=d.createRange();range.selectNodeContents(root);
  const select=detail=>w.dispatchEvent(new w.CustomEvent('bookbridge:selection-local',{detail:{text:'Hello reader',...detail}}));
  select({root,range,scope:'pdf:1'});assert.equal(menu.style.top,'72px');
  const frame=d.querySelector('iframe'),chapter=frame.contentDocument;chapter.body.textContent='Hello reader';frame.getBoundingClientRect=()=>({left:30,top:100});chapter.defaultView.Range.prototype.getClientRects=()=>rects;
  const chapterRange=chapter.createRange();chapterRange.selectNodeContents(chapter.body);rects=[{left:0,top:10,width:250,height:20}];select({root:chapter.body,range:chapterRange,scope:'epub:0',frame});assert.equal(menu.style.top,'138px');
  rects=[{left:0,top:-5,width:250,height:20}];chapter.defaultView.dispatchEvent(new chapter.defaultView.Event('scroll'));assert.equal(menu.style.top,'123px');
  Object.assign(vv,{offsetLeft:15,offsetTop:20,width:320,height:300});vv.dispatchEvent(new w.Event('resize'));assert.equal(menu.style.maxWidth,'304px');assert.ok(parseFloat(menu.style.left)>=23&&parseFloat(menu.style.left)+size.width<=327);assert.ok(parseFloat(menu.style.top)+size.height<=312);
  host.visualViewport.height=300;host.dispatchEvent(new w.Event('scroll'));assert.ok(parseFloat(menu.style.top)+size.height<=192,'menu remains inside visible part of host iframe');
  menu.querySelector('[data-icon=close]').click();const top=menu.style.top;rects=[{left:0,top:80,width:250,height:20}];chapter.defaultView.dispatchEvent(new chapter.defaultView.Event('scroll'));assert.equal(menu.style.top,top);assert.equal(menu.hidden,true);
  select({root:chapter.body,range:chapterRange,scope:'epub:0',frame});const activeTop=menu.style.top;w.dispatchEvent(new w.PageTransitionEvent('pagehide',{persisted:true}));host.visualViewport.offsetTop=180;host.dispatchEvent(new w.Event('scroll'));assert.notEqual(menu.style.top,activeTop,'bfcache keeps host scroll handlers');
  w.dispatchEvent(new w.PageTransitionEvent('pagehide',{persisted:false}));const closedTop=menu.style.top;host.visualViewport.offsetTop=0;host.visualViewport.height=600;host.dispatchEvent(new w.Event('scroll'));assert.equal(menu.style.top,closedTop,'discarding reader releases host scroll handlers');
 }finally{dom.window.close();for(const k of names)if(saved[k]===undefined)delete global[k];else global[k]=saved[k];}
});
