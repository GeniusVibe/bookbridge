// Anchor letters against the real EPUB.js 0.3.93 bundle: the CFI of one range must not depend on the display mode.
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const root=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.reader,addon=cfg.addons.find(a=>a.id==='anchors');
const bundle=fs.readFileSync(path.join(root,'static/reader/epubjs/dist/epub.min.js'),'utf8'),jszip=fs.readFileSync(path.join(root,'static/reader/jszip/dist/jszip.min.js'),'utf8');
const BASE='/6/4!',CLS=addon.class_name;
const CHAPTER=`<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Глава</title></head><body>
<h1 id="top">Заголовок главы</h1>
<p id="ru">Кириллица читается как обычно, что-то по-русски. <i>Курсив внутри</i> абзаца и <a href="#top">ссылка на верх</a> в конце.</p>
<p id="marks">Café naı̈ve Йӧж йод résumé d’Артаньян don't со­кра­ще­ние.</p>
<p id="digits">В 2024 году: A4, 3D, 7-й том, №12, 3.14 и 1984-й.</p>
<p id="rtl" dir="rtl">مرحبا بالعالم שלום עולם mixed слово</p>
<p id="note">До комментария<!-- пометка -->после комментария <b>жирный</b> хвост.</p>
<p id="emoji">Смайлик 😀 рядом 👩‍🚀 и 𝒳 символ.</p>
<pre id="code">const слово = 1;</pre>
<div><span id="own">Свой span книги</span> и текст <br/> после разрыва <img alt="x" src="x.png"/> картинки.</div>
<ul><li>Первый пункт</li><li><em>Второй</em> пункт списка</li></ul>
</body></html>`;

function world(url='http://127.0.0.1:8765/reader/index.html'){
 const dom=new JSDOM('<!doctype html><html><head></head><body></body></html>',{runScripts:'outside-only',url}),w=dom.window;
 w.setImmediate=setImmediate;w.eval(jszip);w.eval(bundle);return w; // JSZip's polyfill needs a postMessage source jsdom does not set
}
async function load(w){
 Object.assign(globalThis,{window:w,document:w.document,DOMParser:w.DOMParser,XMLSerializer:w.XMLSerializer});
 const m=await import('../static/reader/anchor-letters.mjs');return {...m,rules:m.anchorRules(addon)};
}
const html=text=>new JSDOM(text).window.document; // the iframe receives the serialized section through the HTML parser
const leaves=doc=>{const walker=doc.createTreeWalker(doc.body,4),out=[];while(walker.nextNode())out.push(walker.currentNode);return out;};
// lean=true keeps a boundary at the end of the left text node, the other half of the runs start the right one.
function pointAt(doc,offset,lean){let left=offset,last=null;for(const n of leaves(doc)){last=n;if(left<n.length||lean&&left===n.length)return [n,left];left-=n.length;}return [last,last.length];}
function rangeAt(doc,start,end,lean=false){const r=doc.createRange();r.setStart(...pointAt(doc,start,lean));r.setEnd(...pointAt(doc,end,lean));return r;}
const textOffset=(doc,container,offset)=>{const r=doc.createRange();r.setStart(doc.body,0);r.setEnd(container,offset);return r.toString().length;};
function random(seed){return ()=>(seed=(seed*1664525+1013904223)%4294967296)/4294967296;}
async function pair(w,rules,markedCopy,cfiSeam){
 cfiSeam(w.ePub.CFI,addon.class_name);
 const copy=await markedCopy(CHAPTER,rules,async()=>{});assert.ok(copy);
 return {plain:html(CHAPTER),live:html(copy),copy};
}

test('text is byte-identical, wrappers replace text nodes one to one, and only permitted runs change',async()=>{
 const w=world(),{rules,markedCopy,cfiSeam}=await load(w),{plain,live}=await pair(w,rules,markedCopy,cfiSeam);
 assert.equal(live.body.textContent,plain.body.textContent);
 for(const p of plain.querySelectorAll('[id]'))assert.equal(live.getElementById(p.id).textContent,p.textContent,p.id);
 for(const p of plain.querySelectorAll('p,li,div'))assert.ok(p.childNodes.length>=1);
 const same=(a,b)=>{assert.equal(a.childNodes.length,b.childNodes.length,a.nodeName);a.childNodes.forEach((n,i)=>{const m=b.childNodes[i];if(m.nodeType===1&&m.classList.contains(CLS)){assert.equal(n.nodeType,3);assert.equal(m.textContent,n.data);}else if(n.nodeType===1)same(n,m);else assert.equal(m.nodeValue,n.nodeValue);});};
 same(plain.body,live.body);
 assert.equal(live.querySelector('pre').querySelector('.'+CLS),null,'code keeps its text nodes');assert.equal(live.querySelector('h1 .'+CLS),null,'headings are bold already');
 assert.ok(live.getElementById('ru').querySelector('.'+CLS+' .'+CLS));
});

test('no cut lands inside a character: marks, joiners, surrogates, digits and RTL stay whole',async()=>{
 const w=world(),{rules,markDocument}=await load(w),strong=async text=>{const doc=new w.DOMParser().parseFromString(`<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><p>${text}</p></body></html>`,'application/xhtml+xml');await markDocument(doc,rules,async()=>{});return [...doc.querySelectorAll(`.${CLS} .${CLS}`)].map(n=>n.textContent);};
 assert.deepEqual(await strong('Привет'),['Привет'.slice(0,Math.ceil(6*addon.ratio))]);
 assert.deepEqual(await strong('йод'),['йо'],'a decomposed letter counts once and stays with its mark');
 assert.deepEqual(await strong('ééééé'),['éé']);
 assert.deepEqual(await strong('что-то'),['чт','т'],'a hyphen separates words and survives');
 assert.deepEqual(await strong('2024 №12 3.14'),[],'numbers are not words');
 assert.deepEqual(await strong('مرحبا שלום'),[],'cursive and RTL scripts are left alone');
 assert.deepEqual(await strong('😀 𝒳'),[]);
 assert.deepEqual(await strong('в и'),[],'single letters have nothing to anchor');
 assert.deepEqual(await strong('со­кра­ще­ние'),['со­кр'],'a soft hyphen stays inside its word and is not a letter');
 const long=await strong('Достопримечательность');assert.equal(long[0].length,addon.max_anchor_letters);
});

test('the same range yields the same CFI in both modes, in every way the engine asks for one',async()=>{
 const w=world(),{rules,markedCopy,cfiSeam}=await load(w),{plain,live}=await pair(w,rules,markedCopy,cfiSeam),CFI=w.ePub.CFI,Contents=w.ePub.Contents.prototype,next=random(12345);
 const total=plain.body.textContent.length;assert.equal(live.body.textContent.length,total);
 const emitted=[],fake={cfiBase:BASE,emit:(name,value)=>{if(name==='selected')emitted.push(value);}};
 for(let i=0;i<1500;i++){
  const a=Math.floor(next()*total),b=i%5?Math.min(total,a+Math.floor(next()*120)):a,lean=i%2===0;
  const off=rangeAt(plain,a,b,lean),on=rangeAt(live,a,b,lean),cfi=new CFI(off,BASE).toString();
  assert.equal(new CFI(on,BASE).toString(),cfi,`range ${a}-${b} lean=${lean}`);
  assert.equal(Contents.cfiFromRange.call(fake,on),cfi);
  if(a!==b){Contents.triggerSelectedEvent.call(fake,{rangeCount:1,getRangeAt:()=>on});assert.equal(emitted.at(-1),cfi,'the selected event builds its CFI without ignoreClass');}
 }
});

test('collapsed page locations, element boundaries and node CFIs match, as Mapping and bookmarks produce them',async()=>{
 const w=world(),{rules,markedCopy,cfiSeam}=await load(w),{plain,live}=await pair(w,rules,markedCopy,cfiSeam),CFI=w.ePub.CFI;
 for(let offset=0;offset<=plain.body.textContent.length;offset+=7){
  const off=rangeAt(plain,offset,offset,true),on=rangeAt(live,offset,offset,true);off.collapse(true);on.collapse(true);
  assert.equal(new CFI(on,BASE).toString(),new CFI(off,BASE).toString(),'collapsed '+offset);
 }
 for(const id of ['ru','marks','note','emoji','code','own']){
  const a=plain.getElementById(id),b=live.getElementById(id),cfi=doc=>new CFI(doc,BASE).toString();
  assert.equal(cfi(b),cfi(a),'node '+id);
  for(const make of [(r,n)=>r.selectNodeContents(n),(r,n)=>r.selectNode(n),(r,n)=>{r.setStart(n,0);r.setEnd(n,n.childNodes.length);},(r,n)=>{r.setStartBefore(n);r.setEndAfter(n);}]){
   const x=plain.createRange(),y=live.createRange();make(x,a);make(y,b);assert.equal(new CFI(y,BASE).toString(),new CFI(x,BASE).toString(),'element boundary '+id);
  }
 }
 const inner=live.querySelector(`#ru .${CLS} .${CLS}`),r=live.createRange();r.setStart(inner,0);r.setEnd(inner,1);const t=inner.firstChild,e=live.createRange();e.setStart(t,0);e.setEnd(t,t.length);
 assert.equal(new CFI(r,BASE).toString(),new CFI(e,BASE).toString(),'a boundary on a wrapper is the text it holds');
});

test('a saved CFI opens the same text in both modes and comes back unchanged',async()=>{
 const w=world(),{rules,markedCopy,cfiSeam}=await load(w),{plain,live}=await pair(w,rules,markedCopy,cfiSeam),CFI=w.ePub.CFI,Contents=w.ePub.Contents.prototype,next=random(777),total=plain.body.textContent.length;
 for(let i=0;i<1000;i++){
  const a=Math.floor(next()*total),b=i%4?Math.min(total,a+1+Math.floor(next()*90)):a,off=rangeAt(plain,a,b),cfi=new CFI(off,BASE).toString();
  const on=new CFI(cfi).toRange(live),again=Contents.range.call({document:live},cfi);
  assert.equal(on.toString(),off.toString(),cfi);assert.equal(again.toString(),off.toString());
  assert.equal(textOffset(live,on.startContainer,on.startOffset),a,'start '+cfi);assert.equal(textOffset(live,on.endContainer,on.endOffset),b,'end '+cfi);
  assert.equal(new CFI(on,BASE).toString(),cfi,'round trip '+cfi);
 }
 const miss=new CFI('epubcfi(/6/4!/4/400/1:0)').toRange(live);assert.equal(miss,null,'a CFI into nothing stays a miss');
});

test('annotations and selection anchors are the same text offsets in both modes',async()=>{
 const w=world(),{rules,markedCopy,cfiSeam}=await load(w),{plain,live}=await pair(w,rules,markedCopy,cfiSeam),{anchorRange,restoreRange}=await import('../static/reader/anchors.mjs'),next=random(99),total=plain.body.textContent.length;
 assert.equal(live.body.textContent,plain.body.textContent);
 for(let i=0;i<400;i++){
  const a=Math.floor(next()*total),b=Math.min(total,a+1+Math.floor(next()*80)),off=anchorRange(plain.body,rangeAt(plain,a,b,i%2===0),'epub:0'),on=anchorRange(live.body,rangeAt(live,a,b,i%2===0),'epub:0');
  assert.deepEqual(on,off);if(on)assert.equal(restoreRange(live.body,on).toString(),on.quote);
 }
});

test('the toggle lives in the appearance panel, starts off and asks for a reflow that keeps the place',async()=>{
 const dom=new JSDOM(fs.readFileSync(path.join(root,'static/reader/index.html'),'utf8'),{runScripts:'outside-only',url:'http://127.0.0.1:8765/reader/index.html'}),w=dom.window,d=w.document,look=cfg.addons.find(a=>a.id==='appearance'),posts=[],tick=()=>new Promise(r=>setTimeout(r));
 w.BookBridgeUI=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')).ui.copy;w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));w.matchMedia=()=>({matches:false,addEventListener(){}});
 w.BookBridge={...w.BookBridge,request:async(url,body)=>{if(body)posts.push(structuredClone(body));return {values:look.defaults,overrides:{},tokens:{}};}};
 d.documentElement.dataset.readerEngine='epub';Object.assign(globalThis,{window:w,document:d,CustomEvent:w.CustomEvent,getComputedStyle:w.getComputedStyle.bind(w)});
 await (await import('../static/reader/appearance.mjs')).install({addon:look,reader:cfg});
 const events=[];w.addEventListener(w.BookBridge.events.appearance,e=>events.push(e.detail));
 const box=[...d.querySelectorAll('#readerAppearance label.reader-check')].find(l=>l.textContent===addon.labels.toggle).querySelector('input');
 assert.equal(addon.default_enabled,false);assert.equal(box.checked,false);assert.equal(d.documentElement.dataset.readerAnchors,'false');assert.ok([...d.querySelectorAll('.reader-setting-hint')].some(n=>n.textContent===addon.labels.hint));
 box.checked=true;box.onchange();assert.equal(d.documentElement.dataset.readerAnchors,'true');assert.deepEqual(events.at(-1),{reflow:true},'the engine rebuilds from lastCfi, which is mode-neutral');await tick();assert.deepEqual(posts.at(-1),{overrides:{anchors:true}});
 box.checked=false;box.onchange();await tick();assert.deepEqual(posts.at(-1),{overrides:{}},'off is the default, so nothing is stored');
 box.checked=true;box.onchange();await tick();d.querySelector('#readerAppearance .quiet').click();assert.equal(box.checked,false);assert.equal(d.documentElement.dataset.readerAnchors,'false');
 dom.window.close();
});

test('why a seam: EPUB.js alone loses the position, with or without ignoreClass',async()=>{
 const w=world(),{rules,markedCopy}=await load(w),copy=await markedCopy(CHAPTER,rules,async()=>{}),plain=html(CHAPTER),live=html(copy),CFI=w.ePub.CFI;
 const at=plain.body.textContent.indexOf('абзаца и'),off=rangeAt(plain,at,at+6),on=rangeAt(live,at,at+6),cfi=new CFI(off,BASE).toString();
 assert.notEqual(new CFI(on,BASE).toString(),cfi,'Mapping and the selected event call this form');
 const element=live.createRange();element.selectNodeContents(live.getElementById('ru'));assert.throws(()=>new CFI(element,BASE,CLS),/text node/,'patchOffset refuses an element boundary');
 // The plainest wrapping EPUB.js was written for: one level, no nesting.
 const flat=html(`<p id="p">Hello wor<b>x</b> tail</p>`),split=html(`<p id="p"><span class="${CLS}">Hel</span>lo wor<b>x</b> tail</p>`),first=flat.getElementById('p').firstChild;
 const r=flat.createRange();r.setStart(first,1);r.setEnd(first,4);const text=new CFI(r,BASE).toString();assert.notEqual(new CFI(text).toRange(split,CLS).toString(),'ell','a small offset lands on the wrapper itself, not in its text');
 const node=new CFI(flat.querySelector('b'),BASE).toString();assert.notEqual(new CFI(node).toRange(split,CLS).startContainer.nodeName,'B','wrappers shift element indexes');
});

test('documents without wrappers keep the original code path',async()=>{
 const w=world(),{cfiSeam}=await load(w),plain=html(CHAPTER),CFI=w.ePub.CFI,before=new CFI(rangeAt(plain,40,60),BASE).toString();
 cfiSeam(CFI,addon.class_name);assert.equal(new CFI(rangeAt(plain,40,60),BASE).toString(),before);
 const again=html(CHAPTER);let scans=0;const query=again.querySelector.bind(again);again.querySelector=s=>{scans++;return query(s);};
 for(let i=0;i<50;i++)new CFI(rangeAt(again,i,i+9),BASE);assert.equal(scans,1,'one scan per document, never per location');
 const copy=new CFI(before).toRange(again);assert.equal(copy.toString(),rangeAt(plain,40,60).toString());
});

test('a long chapter is marked in portions with the page free in between',async()=>{
 const w=world(),{rules,markDocument}=await load(w),words=addon.chunk_words*3+17,text=Array.from({length:words},(_,i)=>'слово'+'а'.repeat(i%3)).join(' ');
 const doc=new w.DOMParser().parseFromString(`<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><p>${text}</p><p>Хвост главы</p></body></html>`,'application/xhtml+xml');
 let pauses=0,seen=[];const count=()=>doc.querySelectorAll('.'+CLS).length;
 const marked=await markDocument(doc,rules,async()=>{pauses++;seen.push(count());});
 assert.equal(marked,2);assert.equal(pauses,3);assert.equal(doc.querySelector('p').textContent,text);assert.deepEqual(seen,[0,0,0],'the live tree is only touched when a run is complete');
 const timers=[];const realSet=globalThis.setTimeout;globalThis.setTimeout=(fn,ms)=>{timers.push(ms);return realSet(fn,0);};
 try{const again=new w.DOMParser().parseFromString(`<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><p>${text}</p></body></html>`,'application/xhtml+xml');await markDocument(again,rules);}finally{globalThis.setTimeout=realSet;}
 assert.equal(timers.length,3,'each portion yields a real task');
});

function fakeBook({layout}={}){const hooks=[];return {hooks,package:{metadata:{layout}},spine:{hooks:{serialize:{register:fn=>hooks.push(fn)}}}};}
async function installed(w,book){
 const {install}=await load(w);w.BookBridge={};w.document.documentElement.dataset.readerAnchors='false';await install({addon});for(const fn of w.BookBridge.epubBook)fn(book);return w.document.documentElement;
}

test('the mode is opt-in per render, leaves section.document alone and ignores fixed layouts',async()=>{
 const w=world(),book=fakeBook(),root=await installed(w,book),section={output:CHAPTER,properties:[]},pristine=new w.DOMParser().parseFromString(CHAPTER,'application/xhtml+xml');section.document=pristine;const before=new w.XMLSerializer().serializeToString(pristine);
 assert.equal(book.hooks.length,1);await book.hooks[0](CHAPTER,section);assert.equal(section.output,CHAPTER,'off by default');
 root.dataset.readerAnchors='true';await book.hooks[0](CHAPTER,section);assert.ok(section.output.includes(`class="${CLS}"`));assert.equal(new w.XMLSerializer().serializeToString(section.document),before);
 const style=html(section.output).querySelector('head style');assert.equal(style.textContent,`.${CLS} .${CLS}{font-weight:${addon.font_weight};}`,'the rule survives the HTML parser');
 const fixedSection={output:CHAPTER,properties:['rendition:layout-pre-paginated']};await book.hooks[0](CHAPTER,fixedSection);assert.equal(fixedSection.output,CHAPTER,'a pre-paginated section keeps its geometry');
 const broken={output:'<html><p>not closed',properties:[]};await book.hooks[0](broken.output,broken);assert.equal(broken.output,'<html><p>not closed','unparsable output stays readable');
 const fixedBook=fakeBook({layout:'pre-paginated'}),w2=world();await installed(w2,fixedBook);assert.equal(fixedBook.hooks.length,0,'a fixed-layout book is never hooked');
});

test('a slower earlier render cannot overwrite a newer one after a toggle',async()=>{
 const w=world(),book=fakeBook(),root=await installed(w,book),section={output:CHAPTER,properties:[]};root.dataset.readerAnchors='true';
 const stale=book.hooks[0](CHAPTER,section);root.dataset.readerAnchors='false';await book.hooks[0](CHAPTER,section);await stale;assert.equal(section.output,CHAPTER);
});

test('the real engine renders the marked copy after asset substitution, and search stays on the pristine document',async()=>{
 const w=world(),{rules,cfiSeam,install}=await load(w);w.URL.createObjectURL=()=>'blob:http://127.0.0.1:8765/asset';w.URL.revokeObjectURL=()=>{};
 w.BookBridge={};w.document.documentElement.dataset.readerAnchors='true';await install({addon});
 const opf=`<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="u"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="u">x</dc:identifier><dc:title>T</dc:title></metadata><manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/><item id="p" href="x.png" media-type="image/png"/></manifest><spine><itemref idref="c"/></spine></package>`;
 const zip=new w.JSZip();zip.file('mimetype','application/epub+zip');zip.file('META-INF/container.xml','<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/p.opf" media-type="application/oebps-package+xml"/></rootfiles></container>');zip.file('OPS/p.opf',opf);zip.file('OPS/c.xhtml',CHAPTER);zip.file('OPS/x.png',new Uint8Array([137,80,78,71]));
 const book=w.ePub({replacements:'blobUrl',allowScriptedContent:false,allowPopups:false});await book.open(await zip.generateAsync({type:'arraybuffer'}),'binary');await book.ready;
 for(const prepare of w.BookBridge.epubBook)prepare(book);
 const section=book.spine.get(0),request=book.load.bind(book),output=await section.render(request);
 const live=html(output),plain=section.document;
 assert.equal(live.body.textContent.trim().replace(/\s+/g,' '),plain.querySelector('body').textContent.trim().replace(/\s+/g,' '));
 assert.ok(live.querySelector('.'+CLS),'the hook ran on the real pipeline');assert.equal(plain.querySelector('.'+CLS),null,'section.document stays pristine');
 assert.ok(live.querySelector('img').getAttribute('src').startsWith('blob:'),'the substituted asset URL survives');
 const found=section.find('ссылка на верх');assert.equal(found.length,1,'a phrase spanning split words is found');
 const range=new w.ePub.CFI(found[0].cfi).toRange(live);assert.equal(range.toString(),'ссылка на верх','a search hit opens the same words in the marked copy');
 w.document.documentElement.dataset.readerAnchors='false';const plainOutput=await section.render(request);assert.ok(!plainOutput.includes(CLS),'switching off renders the plain copy again');
 book.destroy();
});

test('a highlight over anchor letters is painted once: boxes of inline elements inside another box are dropped',async()=>{
 const w=world();Object.assign(globalThis,{window:w,document:w.document});const {projectedRects}=await import('../static/reader/anchors.mjs');
 // What a range reports over marked text: the run's box, the bold part's box and the text nodes inside both.
 const rect=(left,top,width,height=20)=>({left,top,width,height}),range=rects=>({getClientRects:()=>rects});
 assert.deepEqual(projectedRects(range([rect(10,50,100),rect(10,50,40),rect(10,50,40),rect(50,50,60)])),[rect(10,50,100)],'nested boxes on one line collapse to the outer one');
 assert.deepEqual(projectedRects(range([rect(10,50,90),rect(10,50,40),rect(10,80,70),rect(10,80,30)])),[rect(10,50,90),rect(10,80,70)],'every line keeps one box');
 assert.deepEqual(projectedRects(range([rect(10,50,40),rect(50,50,60)])),[rect(10,50,40),rect(50,50,60)],'neighbouring boxes are both kept');
 assert.deepEqual(projectedRects(range([rect(10,50,40),rect(10,50,40)])),[rect(10,50,40)],'identical boxes keep one');
 assert.deepEqual(projectedRects(range([rect(10,50,0),rect(10,50,40,0)])),[],'empty boxes are ignored');
});
