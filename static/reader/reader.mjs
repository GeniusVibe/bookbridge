import {openReaderSession} from './session.mjs';
import {configureReaderPaper} from './paper.mjs';
import {createReaderZoom} from './zoom.mjs';
import * as pdfjs from './pdfjs/legacy/build/pdf.mjs';
import {EventBus,PDFLinkService,PDFFindController,PDFViewer,ScrollMode,SpreadMode} from './pdfjs/legacy/web/pdf_viewer.mjs';
import {setupReaderUI,createReaderInput,persistReaderPreferences,renderReaderToc,createReaderProgress,configureReaderZoom} from './ui.mjs';
const $=id=>document.getElementById(id);
let L=null;
try{
 const params=new URLSearchParams(location.search),kind=params.get('kind'),id=params.get('id');
 if(!['source','output'].includes(kind)||!/^[a-f0-9]{32}$/.test(id||''))throw Error(window.BookBridge.message('error_invalid_document_address'));
 const url=`/api/${kind==='source'?'source':'download'}?id=${id}&inline=1`;
 $('download').href=url.replace('&inline=1','');
 const result=await window.BookBridge.preferences();
 const cfg=result&&typeof result==='object'?result.reader:null;
 if(!cfg||typeof cfg!=='object')throw Error(window.BookBridge.message('error_bad_server_response'));
 L=cfg.labels;
 let session,paper=null,appearanceWarning='';const sessionPromise=openReaderSession({kind,id:kind==='source'?(params.get('book')||id):id,engine:'pdf',reader:cfg,onError:e=>{appearanceWarning=e.message;$('message').textContent=e.message;},onSaved:()=>{if($('message').textContent===appearanceWarning)$('message').textContent='';appearanceWarning='';}});
 const pdfModes={vertical:ScrollMode.VERTICAL,horizontal:ScrollMode.HORIZONTAL,pages:ScrollMode.PAGE},modes=cfg.modes.filter(m=>Object.hasOwn(pdfModes,m.id)),spreads=cfg.spreads;
 if(!modes.length||!spreads.length)throw Error(window.BookBridge.message('error_bad_server_response'));
 let curMode=result.mode,curSpread=result.spread;
 const hasSpread=spreads.some(s=>s.id===curSpread);
 if(!modes.some(m=>m.id===curMode)||!hasSpread)throw Error(window.BookBridge.message('error_bad_server_response'));
 let savedM=curMode,savedS=curSpread;
 const {mSel,sSel,tocPanel,tocItems,vc}=setupReaderUI({labels:L,modes,spreads,mode:curMode,spread:curSpread,hostActions:cfg.host_actions,onError:err=>{$('message').textContent=err.message||String(err);}});
 pdfjs.GlobalWorkerOptions.workerSrc='/reader/pdfjs/legacy/build/pdf.worker.mjs';
 const eventBus=new EventBus(),linkService=new PDFLinkService({eventBus});
 const findController=new PDFFindController({eventBus,linkService});
 const viewer=new PDFViewer({container:$('viewerContainer'),viewer:$('viewer'),eventBus,linkService,findController,removePageBorders:true});
 linkService.setViewer(viewer);
 const previewPage=async(n,signal,width=cfg.navigation.preview_width)=>{
  if(!Number.isInteger(n)||n<0||n>=doc.numPages)throw Error(L.preview_error);
  const page=await doc.getPage(n+1);if(signal.aborted)throw new DOMException('Aborted','AbortError');
  const size=page.getViewport({scale:1}),viewport=page.getViewport({scale:width/Math.max(size.width,size.height)}),canvas=document.createElement('canvas');canvas.width=Math.ceil(viewport.width);canvas.height=Math.ceil(viewport.height);
  const task=page.render({canvasContext:canvas.getContext('2d'),viewport}),cancel=()=>task.cancel();signal.addEventListener('abort',cancel,{once:true});
  try{await task.promise;return {image:canvas.toDataURL('image/png'),caption:window.BookBridge.text(L,'position',{unit:L.page,current:n+1,total:doc.numPages})};}finally{signal.removeEventListener('abort',cancel);canvas.width=canvas.height=0;}
 };
 const navigatePage=n=>{if(!Number.isInteger(n)||n<0||n>=doc.numPages)throw Error(L.navigation_unavailable);viewer.currentPageNumber=n+1;};
 const progress=createReaderProgress({reader:cfg,navigate:navigatePage,onError:err=>{$('message').textContent=err.message;},preview:previewPage});
 const syncProgress=()=>{if(viewer.pagesCount)progress.update({page:viewer.currentPageNumber,total:viewer.pagesCount});};
 let syncZoom=()=>{};
 eventBus.on('scalechanging',e=>syncZoom(viewer.currentScaleValue||String(e.scale)));
 let ready=false,applying=false,fitted=1;
 const fitScale=()=>paper?.active?'page-fit':cfg.navigation.pdf_fit_by_mode[curMode];
 function applyMode(){
  const m=modes.find(x=>x.id===curMode);
  if(!m||applying)return;
  applying=true;
  try{
   const page=viewer.currentPageNumber||1;
   paper?.refresh();
   vc.dataset.readingMode=curMode;
   viewer.scrollMode=pdfModes[curMode];
   const wide=innerWidth>=cfg.spread_min_width;
   viewer.spreadMode=(paper?.active?paper.columns===2:wide&&curSpread!=='single')?SpreadMode.ODD:SpreadMode.NONE;
   // A saved number is a multiple of the fitted page, so one value suits a phone and a monitor alike.
   const saved=session?.has('scale')?session.settings.scale:fitScale();
   viewer.currentScaleValue=typeof saved==='number'?fitScale():saved;fitted=viewer.currentScale;
   if(typeof saved==='number')viewer.currentScale=fitted*saved;
   syncZoom(viewer.currentScaleValue);
   if(ready&&page>=1&&page<=viewer.pagesCount)viewer.currentPageNumber=page;
  }finally{applying=false;}
 }
 async function savePrefs(){
  mSel.disabled=sSel.disabled=true;
  const payload={mode:curMode,spread:curSpread};
  try{
   const data=await persistReaderPreferences(payload);
   savedM=data.mode;savedS=data.spread;if(!appearanceWarning)$('message').textContent='';
  }catch(err){
   curMode=savedM;curSpread=savedS;
   mSel.value=savedM;sSel.value=savedS;
   applyMode();
   $('message').textContent=(err&&err.message)||String(err);
  }finally{mSel.disabled=sSel.disabled=false;}
 }
 mSel.onchange=()=>{curMode=mSel.value;applyMode();savePrefs();};
 sSel.onchange=()=>{curSpread=sSel.value;applyMode();savePrefs();};
 eventBus.on('pagesinit',()=>{
  const p=Number(params.get('page'));
  if(Number.isInteger(p)&&p>=1)viewer.currentPageNumber=Math.min(p,viewer.pagesCount);
  applyMode();
  ready=true;
  window.dispatchEvent(new CustomEvent(window.BookBridge.events.documentReady,{detail:{unit:'page',total:doc.numPages,current:()=>viewer.currentPageNumber-1,preview:previewPage,navigate:navigatePage}}));
  syncProgress();
  $('message').textContent=appearanceWarning;
  window.dispatchEvent(new CustomEvent(window.BookBridge.events.location,{detail:{location:{type:'pdf_page',value:viewer.currentPageNumber-1},caption:L.page+' '+viewer.currentPageNumber}}));
 });
 eventBus.on('pagechanging',e=>{
  $('page').value=e.pageNumber;
  syncProgress();
  if(ready&&!applying)window.dispatchEvent(new CustomEvent(window.BookBridge.events.location,{detail:{location:{type:'pdf_page',value:e.pageNumber-1},caption:L.page+' '+e.pageNumber}}));
  if(kind==='source'&&ready&&!applying)parent.postMessage({type:window.BookBridge.events.position,kind,id,page:e.pageNumber-1},location.origin);
 });
 const [doc,loadedSession]=await Promise.all([pdfjs.getDocument({url,disableFontFace:true,cMapUrl:'/reader/pdfjs/cmaps/',cMapPacked:true,standardFontDataUrl:'/reader/pdfjs/standard_fonts/',wasmUrl:'/reader/pdfjs/wasm/',isEvalSupported:false,enableXfa:false}).promise,sessionPromise]);session=loadedSession;
 paper=configureReaderPaper({reader:cfg,session,getSpread:()=>curSpread,onChange:()=>{if(ready)applyMode();},onError:err=>{$('message').textContent=err.message;}});
 syncZoom=configureReaderZoom({label:L.zoom,choices:[['page-fit',L.fit_page],['page-width',L.fit_width],...cfg.navigation.pdf_scales.map(n=>[String(n),Math.round(n*100)+'%'])],value:fitScale(),format:n=>Math.round(Number(n)*100)+'%',change:v=>{viewer.currentScaleValue=v;rememberScale();},resetLabel:L.reset_view,reset:()=>{session.set('scale',null);paper.reset();applyMode();},onError:err=>{$('message').textContent=err.message;}});

 viewer.setDocument(doc);linkService.setDocument(doc);$('pages').textContent='/ '+doc.numPages;$('page').max=doc.numPages;
 window.addEventListener(window.BookBridge.events.navigate,e=>{const l=e.detail?.location;if(l?.type==='pdf_page'&&Number.isInteger(l.value)&&l.value>=0&&l.value<doc.numPages)viewer.currentPageNumber=l.value+1;});
 $('previous').onclick=()=>viewer.previousPage();$('next').onclick=()=>viewer.nextPage();
 $('page').onchange=()=>{const n=Number($('page').value);if(Number.isInteger(n)&&n>=1&&n<=doc.numPages)viewer.currentPageNumber=n;else $('page').value=viewer.currentPageNumber;};
 function rememberScale(){const fit=['page-fit','page-width'].includes(viewer.currentScaleValue),limit=n=>Math.max(cfg.navigation.pdf_zoom_min,Math.min(cfg.navigation.pdf_zoom_max,Number(n)));if(!fit)viewer.currentScaleValue=limit(viewer.currentScaleValue);session.set('scale',fit?viewer.currentScaleValue:limit(viewer.currentScale/fitted));syncZoom(viewer.currentScaleValue);}
 $('smaller').disabled=$('larger').disabled=false;
 $('smaller').onclick=()=>{viewer.decreaseScale();rememberScale();};$('larger').onclick=()=>{viewer.increaseScale();rememberScale();};
 function find(){eventBus.dispatch('find',{source:window,type:'again',query:$('search').value,phraseSearch:true,caseSensitive:false,entireWord:false,highlightAll:true,findPrevious:false});}
 $('find').onclick=find;$('search').onkeydown=e=>{if(e.key==='Enter')find();};
 window.addEventListener('resize',()=>applyMode());
 const bindInput=createReaderInput({gestures:cfg.gestures,canTurn:()=>true,canSwipe:()=>curMode==='pages'&&!zoom.busy,canWheel:()=>curMode==='horizontal'&&viewer.currentScale<=fitted,hasSelection:()=>String(getSelection()||'').length>0,
  step:dir=>dir<0?viewer.previousPage():viewer.nextPage(),first:()=>{viewer.currentPageNumber=1;},last:()=>{viewer.currentPageNumber=doc.numPages;},zoomIn:()=>{viewer.increaseScale();rememberScale();},zoomOut:()=>{viewer.decreaseScale();rememberScale();},zoomReset:()=>{session.set('scale',null);applyMode();}});
 bindInput(document,['keydown']);bindInput($('readingSurface'),['pointerdown','pointercancel','pointerup','wheel']);
 const zoom=createReaderZoom({reader:cfg,min:cfg.navigation.pdf_zoom_min,max:cfg.navigation.pdf_zoom_max,current:()=>viewer.currentScale,canWheel:()=>curMode==='pages',
  apply:(value,x,y)=>viewer.updateScale({scaleFactor:value/viewer.currentScale,drawingDelay:cfg.zoom.settle_ms,origin:[x,y]}),settle:rememberScale,reset:()=>{session.set('scale',null);applyMode();}});
 zoom.bind($('readingSurface'));
 try{
  const outline=await doc.getOutline();
  if(!outline||!outline.length)tocItems.textContent=L.empty_toc;
  else renderReaderToc(outline,tocItems,{label:it=>it.title,target:it=>it.dest||null,children:it=>it.items,
   navigate:async dest=>{await linkService.goToDestination(dest);tocPanel.close();},onError:err=>{$('message').textContent=err.message||String(err);}});
 }catch(err){tocItems.textContent=L.toc+': '+((err&&err.message)||String(err));}
}catch(err){$('message').textContent=(L?L.error:window.BookBridge.message('error_open_book_prefix'))+((err&&err.message)||String(err));}
