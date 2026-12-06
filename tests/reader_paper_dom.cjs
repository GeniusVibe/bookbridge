const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const cfg=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))).ui.reader;
const book=cfg.paper.formats.find(p=>p.id==='book'),physical=cfg.paper.formats.filter(p=>!p.ratio);
test('configured A4/A5 sheets keep physical ratio, fit mobile and desktop without upscaling',async()=>{
 const {readerPaperBox}=await import('../static/reader/paper.mjs');
 assert.ok(book&&physical.some(p=>p.id==='a4')&&physical.some(p=>p.id==='screen'));
 for(const [width,height] of [[360,480],[390,740],[768,900],[1280,720],[2000,1800],[20,20]])for(const p of physical){
  const b=readerPaperBox(p,width,height,cfg.paper.inset);assert.ok(b.scale>0&&b.scale<=1);assert.ok(b.width<=width&&b.height<=height);assert.ok(b.left>=0&&b.top>=0);
  if(p.id!=='screen'){assert.ok(Math.abs(b.width/b.height-p.width_mm/p.height_mm)<1e-12);assert.ok(Math.abs(b.width/b.scale-p.width_mm*96/25.4)<1e-9);}
  else assert.deepEqual(b,{width,height,scale:1,left:0,top:0});
 }
 const [a4,a5]=['a4','a5'].map(id=>readerPaperBox(cfg.paper.formats.find(p=>p.id===id),390,740,cfg.paper.inset));assert.ok(a4.scale<a5.scale,'paper preview preserves the difference in text density');
 const format=cfg.paper.formats.find(p=>p.id==='a4'),spread=readerPaperBox(format,2000,1600,cfg.paper.inset,2);assert.ok(Math.abs(spread.width/spread.height-2*format.width_mm/format.height_mm)<1e-12);assert.equal(spread.scale,1);
});
test('one selector applies config labels, restores paper, updates geometry and keeps bfcache handlers',async()=>{
 const {configureReaderPaper}=await import('../static/reader/paper.mjs'),dom=new JSDOM('<main id="readingSurface"><div id="viewerContainer"></div></main><span id="paperLabel"></span><select id="paperFormat"></select>'),w=dom.window,d=w.document;
 const saved={window:global.window,document:global.document,ResizeObserver:global.ResizeObserver};let bounds={width:0,height:0},resize,disconnected=false,changes=0;const errors=[],writes=[];
 Object.assign(global,{window:w,document:d,ResizeObserver:class{constructor(fn){resize=fn;}observe(){}disconnect(){disconnected=true;}}});
 d.getElementById('readingSurface').getBoundingClientRect=()=>bounds;
 const session={settings:{paper:'a5'},set(k,v){writes.push([k,v]);this.settings[k]=v===null?cfg.paper.default_fixed:v;}};
 try{
  const paper=configureReaderPaper({reader:cfg,session,onChange:()=>changes++,onError:e=>errors.push(e.message)}),select=d.getElementById('paperFormat');
  assert.equal(select.options.length,physical.length);assert.ok(![...select.options].some(o=>o.value==='book'),'a fixed-layout document has no reflowable book sheet');assert.equal(select.title,cfg.labels.paper_help);
  bounds={width:390,height:740};resize();await Promise.resolve();assert.equal(select.value,'a5');assert.equal(changes,1);assert.ok(paper.scale<1);assert.equal(d.getElementById('viewerContainer').dataset.paper,'a5');
  select.value='a4';select.dispatchEvent(new w.Event('change'));await Promise.resolve();assert.deepEqual(writes,[['paper','a4']]);assert.equal(changes,2);
  paper.reset();await Promise.resolve();assert.equal(select.value,cfg.paper.default_fixed);assert.equal(paper.scale,1);assert.equal(changes,3);
  bounds={width:360,height:640};resize();await Promise.resolve();assert.equal(changes,3,'screen mode keeps native responsive resize');
  const cached=new w.Event('pagehide');cached.persisted=true;w.dispatchEvent(cached);assert.equal(disconnected,false);
  select.value='a5';select.dispatchEvent(new w.Event('change'));await Promise.resolve();assert.equal(changes,4);
  w.dispatchEvent(new w.Event('pagehide'));assert.equal(disconnected,true);resize();await Promise.resolve();assert.equal(changes,4);assert.deepEqual(errors,[]);
 }finally{w.close();for(const [k,v] of Object.entries(saved))if(v===undefined)delete global[k];else global[k]=v;}
});
test('book sheet: ratio page fits height or column width, two columns widen it, below min_page_px the sheet goes compact',async()=>{
 const {readerPaperBox}=await import('../static/reader/paper.mjs'),I=cfg.paper.inset,one=readerPaperBox(book,1280,720,I),page=(720-2*I)*book.ratio;
 assert.ok(Math.abs(one.width-page)<1e-9&&Math.abs(one.height-page/book.ratio)<1e-9&&one.height<=720-2*I+1e-9);assert.equal(one.scale,1);assert.equal(one.compact,undefined);assert.ok(Math.abs(one.left-(1280-page)/2)<1e-9);
 const two=readerPaperBox(book,1280,720,I,2);assert.ok(Math.abs(two.width-2*page)<1e-9&&Math.abs(two.height-one.height)<1e-9);
 const narrow=readerPaperBox(book,1000,2000,I);assert.ok(Math.abs(narrow.width-(1000-2*I))<1e-9,'width-bound when the screen is taller than the book');assert.ok(Math.abs(narrow.height-narrow.width/book.ratio)<1e-9);
 const edge=book.min_page_px+2*I,ok=readerPaperBox(book,edge,3000,I),small=readerPaperBox(book,edge-1,3000,I);assert.equal(ok.compact,undefined);assert.equal(ok.width,book.min_page_px);
 assert.deepEqual(small,{width:edge-1-2*book.inset_compact,height:3000-2*book.inset_compact,scale:1,left:book.inset_compact,top:book.inset_compact,compact:true});
 assert.equal(readerPaperBox(book,390,740,I,2).compact,true,'two columns that cannot reach the minimum also fall back');
 assert.ok(book.inset_compact<I&&book.min_page_px>0&&book.margin>0&&book.margin<.5);
});
async function fixture(run,{reflow=true,settings={paper:'book'},spread='auto'}={}){
 const {configureReaderPaper}=await import('../static/reader/paper.mjs'),dom=new JSDOM('<main id="readingSurface"><div id="viewerContainer"></div></main><span id="paperLabel"></span><select id="paperFormat"></select>'),w=dom.window,d=w.document;
 const saved={window:global.window,document:global.document,ResizeObserver:global.ResizeObserver},surface=d.getElementById('readingSurface'),pane=d.getElementById('viewerContainer');let resize,bounds={width:0,height:0},changes=0;const writes=[],errors=[];
 Object.assign(global,{window:w,document:d,ResizeObserver:class{constructor(fn){resize=fn;}observe(){}disconnect(){}}});
 Object.defineProperty(surface,'scrollLeft',{value:0,writable:true});Object.defineProperty(surface,'scrollTop',{value:0,writable:true});surface.getBoundingClientRect=()=>bounds;
 // The pane is laid out from the variables the module sets, so zoomTo is checked against a real arrangement.
 const css=n=>parseFloat(pane.style.getPropertyValue(n))||0;
 pane.getBoundingClientRect=()=>({left:css('--paper-left')-surface.scrollLeft,top:css('--paper-top')-surface.scrollTop,width:css('--paper-width')*css('--paper-zoom'),height:css('--paper-height')*css('--paper-zoom')});
 const session={settings:{...settings},set(k,v){writes.push([k,v]);this.settings[k]=v===null?(k==='zoom'?1:cfg.paper[reflow?'default':'default_fixed']):v;}};
 try{
  const paper=configureReaderPaper({reader:cfg,session,reflow,getSpread:()=>spread,onChange:()=>changes++,onError:e=>errors.push(e.message)});
  await run({paper,session,d,w,pane,surface,select:d.getElementById('paperFormat'),css,writes,errors,get changes(){return changes;},size:async(width,height)=>{bounds={width,height};resize();await Promise.resolve();}});
 }finally{w.close();for(const [k,v] of Object.entries(saved))if(v===undefined)delete global[k];else global[k]=v;}
}
test('EPUB selector lists the book sheet first and lays it out as a ratio page on a monitor',()=>fixture(async f=>{
 const {paper,select,pane,css,errors}=f;assert.deepEqual([...select.options].map(o=>o.value),cfg.paper.formats.map(p=>p.id));assert.equal(select.value,'book');
 await f.size(1280,720);const page=(720-2*cfg.paper.inset)*book.ratio;
 assert.equal(pane.dataset.paper,'book');assert.equal(paper.active,true);assert.equal(paper.sheet,true);assert.equal(paper.columns,2);assert.equal(paper.scale,1);assert.equal(f.changes,1);
 assert.ok(Math.abs(css('--paper-width')-2*page)<1e-6&&Math.abs(css('--paper-height')-page/book.ratio)<1e-6);
 assert.equal(css('--sheet-padding'),Math.min(cfg.paper.sheet_padding_px,Math.round(page*book.margin)),'padding follows the page width, capped by config');
 assert.equal(css('--sheet-padding-block'),cfg.paper.sheet_padding_block_px);assert.deepEqual(errors,[]);
}));
test('EPUB book sheet on a phone is compact: one column even when double is asked for, compact padding, edge to edge',()=>fixture(async f=>{
 const {paper,pane,css}=f;await f.size(390,740);
 assert.equal(paper.columns,1);assert.equal(paper.sheet,true);assert.equal(paper.scale,1);assert.equal(css('--paper-width'),390-2*book.inset_compact);assert.equal(css('--paper-height'),740-2*book.inset_compact);
 assert.equal(css('--sheet-padding'),cfg.paper.sheet_padding_compact_px);assert.equal(css('--sheet-padding-block'),cfg.paper.sheet_padding_block_compact_px);assert.equal(pane.dataset.paper,'book');
 assert.equal(f.changes,1);await f.size(1280,720);assert.equal(paper.columns,2,'double was requested, a regular screen gives two columns');assert.equal(f.changes,2,'crossing the compact limit re-lays out the text once');
},{spread:'double'}));
test('a book sheet is refused for a fixed-layout document: the selector has no such option and a saved book falls back to screen',()=>fixture(async f=>{
 const {select,pane,paper}=f;assert.ok(![...select.options].some(o=>o.value==='book'));await f.size(1280,720);assert.equal(select.value,'screen');assert.equal(pane.dataset.paper,'screen');assert.equal(paper.active,false);assert.equal(paper.columns,2);
},{reflow:false}));
test('zoomTo keeps the point under the cursor fixed, centres while the sheet fits and scrolls from its corner once it does not; reset returns to 1',()=>fixture(async f=>{
 const {paper,pane,surface,css,writes}=f;await f.size(1280,720);const box=pane.getBoundingClientRect(),W=css('--paper-width'),H=css('--paper-height');
 assert.equal(paper.zoom,1);assert.equal(css('--paper-zoom'),1);assert.ok(Math.abs(css('--paper-left')-(1280-W)/2)<1e-6,'a fitting sheet is centred');
 const x=box.left+W*.25,y=box.top+H*.75;paper.zoomTo(2,x,y);
 assert.equal(paper.zoom,2);assert.equal(css('--paper-zoom'),2);assert.equal(css('--paper-left'),Math.min(cfg.paper.inset,box.left),'a sheet wider than the pane starts at its corner');
 let now=pane.getBoundingClientRect();assert.ok(Math.abs(now.left+.25*now.width-x)<1e-6&&Math.abs(now.top+.75*now.height-y)<1e-6,'the same page point stays under the cursor');
 assert.ok(surface.scrollLeft!==0||surface.scrollTop!==0);
 paper.zoomTo(1,x,y);now=pane.getBoundingClientRect();assert.ok(Math.abs(now.left+.25*now.width-x)<1e-6,'zooming back out anchors to the same point');assert.ok(Math.abs(css('--paper-left')-(1280-W)/2)<1e-6);
 paper.zoomTo(3,x,y);paper.reset();await Promise.resolve();assert.equal(paper.zoom,1);assert.equal(css('--paper-zoom'),1);assert.deepEqual(writes.at(-1),['paper',null]);assert.equal(f.select.value,'book');
}));
test('saved zoom is applied on first layout; a screen sheet has no fixed box',()=>fixture(async f=>{
 const {paper,css}=f;assert.equal(paper.zoom,1.5);await f.size(1280,720);assert.equal(css('--paper-zoom'),1.5);
},{settings:{paper:'book',zoom:1.5}}).then(()=>fixture(async f=>{await f.size(1280,720);assert.equal(f.paper.sheet,false);assert.equal(f.paper.active,false);assert.equal(f.paper.zoom,1);},{reflow:false,settings:{paper:'screen'}})));
