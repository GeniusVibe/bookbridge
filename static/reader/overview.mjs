// Virtual overview. Engines own pages/sections; this addon owns only their presentation.
const installed=new WeakSet();
export function overviewGeometry({total,width,height,size,gap,caption,view,offset=0,overscan=1,scrollSpan=Infinity}){
  const columns=view==='strip'?total:Math.max(1,Math.floor((width+gap)/(size+gap))),cellWidth=view==='strip'?size:(width-gap*(columns-1))/columns,cellHeight=size+caption;
  const stride=view==='strip'?cellWidth+gap:cellHeight+gap,rows=view==='strip'?1:Math.ceil(total/columns),bands=view==='strip'?total:rows;
  const extent=view==='strip'?width:height,length=bands*stride-gap,span=Math.max(extent,Math.min(length,scrollSpan)),ratio=length>span?(length-extent)/Math.max(1,span-extent):1,logicalOffset=offset*ratio;
  const first=Math.max(0,Math.min(bands-1,Math.floor(logicalOffset/stride)-overscan)),last=Math.min(bands,Math.ceil((logicalOffset+extent)/stride)+overscan),position=index=>(view==='strip'?index:Math.floor(index/columns))*stride;
  return {columns,cellWidth,cellHeight,stride,first:view==='strip'?first:first*columns,last:view==='strip'?last:Math.min(total,last*columns),width:view==='strip'?span:width,height:view==='strip'?cellHeight:span,
    scroll:index=>Math.max(0,Math.min(span-extent,position(index)/ratio)),point:index=>view==='strip'?{x:position(index)-logicalOffset+offset,y:0}:{x:index%columns*(cellWidth+gap),y:position(index)-logicalOffset+offset}};
}
export async function install({reader,addon}){
  if(!addon?.enabled||installed.has(document))return;
  const L=addon.labels;
  if(!L||['open','pages','sections','view','jump','error','retry'].some(k=>!L[k]?.trim())||!Number.isInteger(addon.preview_size)||addon.preview_size<64||!Number.isInteger(addon.concurrency)||addon.concurrency<1||!Number.isInteger(addon.cache_size)||addon.cache_size<2||!Array.isArray(addon.views)||!addon.views.some(v=>v.id===addon.default_view))throw Error('Invalid overview configuration');
  installed.add(document);
  const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
  const icon=(name,label)=>{const n=make('button');n.type='button';return window.BookBridge.icon(n,name,label);};
  const open=icon('grid',L.open);open.id='overviewToggle';open.disabled=true;open.classList.remove('icon-button');open.classList.add('reader-tool');open.append(document.createTextNode(L.open));open.setAttribute('aria-haspopup','dialog');open.setAttribute('aria-controls','pageOverview');
  const dialog=make('dialog',null,'reader-dialog page-overview-dialog');dialog.id='pageOverview';dialog.setAttribute('aria-labelledby','pageOverviewTitle');
  const head=make('header',null,'dialog-head'),title=make('h2',L.open);title.id='pageOverviewTitle';const close=icon('close',window.BookBridge.message('close'));close.setAttribute('data-dialog-close','');head.append(title,close);
  const body=make('div',null,'dialog-content page-overview-content'),tools=make('div',null,'page-overview-tools'),views=make('div');views.setAttribute('role','group');views.setAttribute('aria-label',L.view);
  let view=addon.default_view,cap=null,known=0,focusIndex=0,raf=0,generation=0,active=0,stopped=false;const entries=new Map(),cache=new Map(),jobs=new Set();
  for(const row of addon.views){const b=icon(row.icon,row.label);b.dataset.view=row.id;b.onclick=()=>{view=row.id;syncView();jumpTo(focusIndex,false);};views.append(b);}
  const jump=make('input');jump.id='overviewPage';jump.type='number';jump.min=1;jump.setAttribute('aria-label',L.jump);const status=make('output');status.setAttribute('role','status');
  const viewport=make('div',null,'page-overview');viewport.tabIndex=0;const items=make('div',null,'page-overview-items');items.setAttribute('role','list');viewport.append(items);tools.append(views,jump);body.append(tools,status,viewport);dialog.append(head,body);document.body.append(dialog);document.querySelector('#readerOptions .dialog-content').prepend(open);
  function syncView(){viewport.dataset.view=view;for(const b of views.children)b.setAttribute('aria-pressed',String(b.dataset.view===view));}
  const label=index=>window.BookBridge.text(reader.labels,'position',{unit:cap.unit==='page'?reader.labels.page:reader.labels.section,current:index+1,total:cap.total});
  function clearEntry(entry){entry.removed=true;entry.controller?.abort();if(entry.root.contains(document.activeElement))viewport.focus({preventScroll:true});entry.root.remove();entries.delete(entry.index);}
  function clear(){generation++;cancelAnimationFrame(raf);raf=0;for(const job of jobs)job.abort();for(const entry of [...entries.values()])clearEntry(entry);items.style.height=items.style.width='';}
  function geometry(){
    const rect={width:viewport.clientWidth,height:viewport.clientHeight},style=getComputedStyle(document.documentElement),gap=parseFloat(style.getPropertyValue('--space-4')),caption=parseFloat(style.getPropertyValue('--control-height'));
    if(!rect.width||!rect.height)return null;
    if(!Number.isFinite(gap)||!Number.isFinite(caption))throw Error(L.error);
    return overviewGeometry({total:cap.total,width:rect.width,height:rect.height,size:addon.preview_size,gap,caption,view,offset:view==='strip'?viewport.scrollLeft:viewport.scrollTop,overscan:addon.overscan,scrollSpan:addon.scroll_span_px});
  }
  function showPreview(entry,data){
    entry.preview.replaceChildren();
    if(data.image){const image=make('img');image.alt='';image.onerror=()=>{if(!entry.removed){cache.delete(entry.index);previewFailed(entry);}};image.src=data.image;entry.preview.append(image);}
    else entry.preview.append(make('span',data.text,'page-tile-text'));
    entry.preview.title=data.caption;entry.loaded=true;entry.button.removeAttribute('aria-busy');entry.retry.hidden=true;
  }
  function previewFailed(entry){entry.failed=true;entry.loaded=false;entry.button.removeAttribute('aria-busy');entry.preview.replaceChildren(make('span',L.error,'page-tile-text'));entry.retry.hidden=false;status.textContent=L.error;}
  function pump(){
    if(stopped||!dialog.open||!cap)return;
    const available=e=>e&&!e.removed&&!e.pending&&!e.failed&&!e.loaded;
    while(active<addon.concurrency){
      const entry=available(entries.get(focusIndex)||{})?entries.get(focusIndex):[...entries.values()].find(available);if(!entry)break;
      const source=cap,version=generation,controller=new AbortController();entry.pending=true;entry.controller=controller;entry.button.setAttribute('aria-busy','true');jobs.add(controller);active++;
      Promise.resolve().then(()=>source.preview(entry.index,controller.signal,addon.preview_size)).then(data=>{
        if(controller.signal.aborted||entry.removed||source!==cap||version!==generation)return;
        const png=typeof data?.image==='string'&&/^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(data.image);
        if(!data||typeof data.caption!=='string'||!data.caption.trim()||data.image!==undefined&&!png||!png&&!(typeof data.text==='string'&&data.text.trim()))throw Error(L.error);
        const safe=data.image?{image:data.image,caption:data.caption}:{text:data.text,caption:data.caption};cache.delete(entry.index);cache.set(entry.index,safe);while(cache.size>addon.cache_size)cache.delete(cache.keys().next().value);showPreview(entry,safe);
      }).catch(()=>{if(!controller.signal.aborted&&!entry.removed&&source===cap&&version===generation)previewFailed(entry);})
      .finally(()=>{entry.pending=false;jobs.delete(controller);active--;pump();});
    }
  }
  function create(index){
    const root=make('div',null,'page-tile');root.setAttribute('role','listitem');root.setAttribute('aria-posinset',String(index+1));root.setAttribute('aria-setsize',String(cap.total));
    const button=make('button');button.type='button';button.setAttribute('aria-label',label(index));button.dataset.index=index;const preview=make('div',null,'page-tile-preview'),caption=make('span',String(index+1),'page-tile-caption');button.append(preview,caption);
    const retry=icon('refresh',L.retry);retry.classList.add('page-tile-retry');retry.hidden=true;root.append(button,retry);items.append(root);
    const entry={root,button,preview,retry,index,loaded:false,pending:false,failed:false,removed:false};entries.set(index,entry);
    retry.onclick=()=>{entry.failed=false;retry.hidden=true;pump();};
    button.onclick=async()=>{const source=cap;button.disabled=true;try{await source.navigate(index);if(cap===source)dialog.close();}catch{if(cap===source&&!entry.removed&&dialog.open)status.textContent=L.error;}finally{button.disabled=false;}};
    button.onfocus=()=>{focusIndex=index;jump.value=index+1;for(const e of entries.values())e.button.tabIndex=e.index===index?0:-1;};
    const cached=cache.get(index);if(cached){cache.delete(index);cache.set(index,cached);showPreview(entry,cached);}return entry;
  }
  function render(){
    raf=0;if(!dialog.open||!cap||stopped)return;const g=geometry();if(!g)return;
    items.style.width=g.width+'px';items.style.height=g.height+'px';
    for(const entry of [...entries.values()])if(entry.index<g.first||entry.index>=g.last)clearEntry(entry);
    for(let index=g.first;index<g.last;index++){
      const entry=entries.get(index)||create(index),point=g.point(index);entry.root.style.cssText=`width:${g.cellWidth}px;height:${g.cellHeight}px;transform:translate(${point.x}px,${point.y}px)`;entry.button.tabIndex=index===focusIndex?0:-1;
      if(index===cap.current())entry.button.setAttribute('aria-current',cap.unit==='page'?'page':'location');else entry.button.removeAttribute('aria-current');
    }
    pump();
  }
  function schedule(){if(!raf&&dialog.open)raf=requestAnimationFrame(()=>{try{render();}catch{status.textContent=L.error;}});}
  function jumpTo(index,focus){
    if(!cap)return;focusIndex=Math.max(0,Math.min(cap.total-1,index));jump.value=focusIndex+1;status.textContent=label(focusIndex);
    const g=geometry();if(!g){schedule();return;}items.style.width=g.width+'px';items.style.height=g.height+'px';const offset=g.scroll(focusIndex);viewport.scrollLeft=view==='strip'?offset:0;viewport.scrollTop=view==='strip'?0:offset;render();if(focus)entries.get(focusIndex)?.button.focus({preventScroll:true});
  }
  const keydown=e=>{
    if(!cap||e.target!==viewport&&!e.target.closest?.('.page-tile'))return;
    const g=geometry();if(!g)return;const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:view==='strip'?-1:-g.columns,ArrowDown:view==='strip'?1:g.columns}[e.key];
    if(delta!==undefined||e.key==='Home'||e.key==='End'){e.preventDefault();e.stopPropagation();jumpTo(e.key==='Home'?0:e.key==='End'?cap.total-1:focusIndex+delta,true);}
  };
  // A text book gains its pages after the first screen, so unit and size are read again on every opening.
  function sync(){if(known!==cap.total){known=cap.total;clear();cache.clear();}title.textContent=cap.unit==='page'?L.pages:L.sections;viewport.setAttribute('aria-label',title.textContent);jump.max=cap.total;}
  const documentReady=e=>{
    if(e.detail===cap)return;clear();cache.clear();cap=null;open.disabled=true;
    const value=e.detail;let current;try{current=value?.current();}catch{}
    if(!value||!['page','section'].includes(value.unit)||!Number.isSafeInteger(value.total)||value.total<1||!Number.isInteger(current)||current<0||current>=value.total||['preview','navigate','current'].some(k=>typeof value[k]!=='function')){if(dialog.open)dialog.close();document.getElementById('message').textContent=L.error;return;}
    cap=value;sync();open.disabled=false;if(dialog.open)jumpTo(cap.current(),true);
  };
  open.onclick=()=>{document.getElementById('readerOptions').close();sync();dialog.showModal();jumpTo(cap.current(),true);};close.onclick=()=>dialog.close();
  const closed=()=>{clear();document.getElementById('optionsToggle').focus({preventScroll:true});};dialog.addEventListener('close',closed);dialog.addEventListener('keydown',keydown);viewport.addEventListener('scroll',schedule,{passive:true});
  jump.onchange=()=>{if(!cap)return;const n=Number(jump.value);if(Number.isInteger(n)&&n>=1&&n<=cap.total)jumpTo(n-1,true);else jump.value=focusIndex+1;};
  const observer=new ResizeObserver(()=>{if(dialog.open)jumpTo(focusIndex,false);});observer.observe(viewport);window.addEventListener(window.BookBridge.events.documentReady,documentReady);
  function dispose(){if(stopped)return;stopped=true;clear();cap=null;observer.disconnect();window.removeEventListener(window.BookBridge.events.documentReady,documentReady);window.removeEventListener('pagehide',leave);dialog.removeEventListener('close',closed);dialog.removeEventListener('keydown',keydown);viewport.removeEventListener('scroll',schedule);dialog.remove();open.remove();cache.clear();installed.delete(document);}
  const leave=e=>{if(!e.persisted)dispose();};window.addEventListener('pagehide',leave);syncView();return dispose;
}
