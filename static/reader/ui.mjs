// Both reader engines share the same controls; document layout remains engine-specific.
function setupReaderHead({labels:L,actions=[]}){
  const $=id=>document.getElementById(id),frame=window.frameElement,host=window.parent!==window;
  const send=action=>window.parent.postMessage({type:window.BookBridge.events.host,action},location.origin);
  $('readerTitle').textContent=frame?.dataset.readerTitle||document.title;$('readerTitle').title=$('readerTitle').textContent;$('readerMeta').textContent=frame?.dataset.readerMeta||'';
  window.BookBridge.icon($('readerBack'),'previous',L.back);$('readerBack').hidden=!host;$('readerBack').onclick=()=>send('back');
  if(host)$('readerHost').replaceChildren(...actions.map(row=>{const b=document.createElement('button');b.type='button';b.id='readerHost-'+row.id;window.BookBridge.icon(b,row.icon,row.label);b.onclick=()=>send(row.id);return b;}));
}

export function setupReaderUI({labels:L,modes,spreads,mode,spread,pageLabel=L.page,hostActions,onError}){
  const $=id=>document.getElementById(id);
  setupReaderHead({labels:L,actions:hostActions});
  // The bar and head swap boxes between desktop and phone layouts, so only a real box reports a height.
  const measure=target=>{const height=target.getBoundingClientRect().height;if(!height)return;
    if(target.id==='readerProgress')document.documentElement.style.setProperty('--reader-progress-height',height+'px');
    else document.documentElement.style.setProperty('--reader-toolbar-height',height+'px');
  };
  const sizes=new ResizeObserver(entries=>{for(const {target} of entries)measure(target);});
  // Measured now as well: the sheet is laid out once, before the observer's first delivery.
  for(const id of ['readerBar','readerHead','readerProgress']){measure($(id));sizes.observe($(id));}
  window.addEventListener('message',e=>{
    if(e.origin===location.origin&&e.source===parent&&e.data?.type===window.BookBridge.events.theme)window.BookBridge.updateStyles(['/theme.css','/components.css','/reader/reader.css'],e.data.version);
  });
  for(const key of ['previous','next','smaller','larger'])$(key).setAttribute('aria-label',L[key]);
  for(const key of ['previous','next'])window.BookBridge.icon($(key),key,L[key]);
  $('page').setAttribute('aria-label',pageLabel);$('search').placeholder=L.search;$('search').setAttribute('aria-label',L.search);
  $('find').textContent=L.find;$('download').textContent=L.download;$('message').textContent=L.opening;
  const mSel=$('readingMode'),sSel=$('spreadMode'),tocPanel=$('tocPanel'),tocItems=$('tocItems'),vc=$('viewerContainer');
  for(const [select,rows,value,label] of [[mSel,modes,mode,L.mode],[sSel,spreads,spread,L.spread]]){
    select.setAttribute('aria-label',label);select.replaceChildren();
    for(const row of rows){const option=document.createElement('option');option.value=row.id;option.textContent=row.label;select.append(option);}
    select.value=value;
  }
  const fs=$('fullscreen'),updateFullscreen=()=>{window.BookBridge.icon(fs,document.fullscreenElement?'restore':'fullscreen',document.fullscreenElement?L.exit_fullscreen:L.fullscreen);fs.append(document.createTextNode(document.fullscreenElement?L.exit_fullscreen:L.fullscreen));};
  fs.hidden=!document.fullscreenEnabled||typeof document.documentElement.requestFullscreen!=='function';updateFullscreen();
  fs.onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();updateFullscreen();}catch(e){onError(e);}};
  document.addEventListener('fullscreenchange',updateFullscreen);
  // Fullscreen lives with the other view actions in the options drawer,
  // keeping the reading bar to page turns + appearance + contents.
  document.querySelector('#readerOptions .dialog-content').prepend(fs);
  fs.classList.remove('icon-button');
  for(const [id,label,target] of [['optionsToggle',L.options,'readerOptions'],['tocToggle',L.toc,'tocPanel']]){
    window.BookBridge.icon($(id),id==='optionsToggle'?'grid':'toc',label);$(id).onclick=()=>{const host=$(id).closest('dialog');if(host?.open)host.close();$(target).showModal();};
  }
  for(const [id,target] of [['optionsClose','readerOptions'],['tocClose','tocPanel']]){
    window.BookBridge.icon($(id),'close',window.BookBridge.message('close'));$(id).onclick=()=>$(target).close();
  }
  $('tocTitle').textContent=L.toc;$('readingModeLabel').textContent=L.mode;$('spreadModeLabel').textContent=L.spread;
  return {mSel,sSel,tocPanel,tocItems,vc,footnoteItems:document.getElementById('footnoteItems'),footnotesSection:document.getElementById('footnotesSection'),footnotesTitle:document.getElementById('footnotesTitle')};
}

// Engine callbacks supply locations/previews; this component owns scrub state, the preview panel and the bounded cache.
const PROGRESS_VIEW='bookbridge-progress-view';
export function createReaderProgress({reader,navigate,preview,onError}){
  const $=id=>document.getElementById(id),range=$('progress'),panel=$('progressPreview'),content=panel.querySelector('div'),caption=panel.querySelector('output'),status=$('progressStatus'),L=reader.labels,N=reader.navigation;
  $('readerProgress').hidden=false;range.hidden=!N.enabled;
  document.documentElement.style.setProperty('--reader-preview-width',N.preview_width+'px');document.documentElement.style.setProperty('--reader-preview-height',N.preview_height+'px');
  const cache=new Map();let timer,controller,generation=0,scrubbing=false,current=0,views={},view='';
  try{view=localStorage.getItem(PROGRESS_VIEW)||'';}catch{}
  range.setAttribute('aria-label',L.progress);
  const share=value=>Math.max(0,Math.min(1,(value-Number(range.min))/Math.max(1,Number(range.max)-Number(range.min))));
  const paint=(value=Number(range.value))=>{range.style.setProperty('--reader-progress-position',share(value)*100+'%');};
  const hide=()=>{clearTimeout(timer);controller?.abort();generation++;delete panel.dataset.open;scrubbing=false;};
  // The panel follows the thumb and stays inside the bar.
  const place=value=>{
    const box=range.getBoundingClientRect(),host=$('readerProgress').getBoundingClientRect(),width=panel.offsetWidth;
    panel.style.left=Math.max(0,Math.min(host.width-width,box.left-host.left+box.width*share(value)-width/2))+'px';
  };
  function show(value){
    clearTimeout(timer);controller?.abort();const sequence=++generation;
    panel.dataset.open='';caption.textContent=Math.round(share(value)*100)+'%';place(value);
    timer=setTimeout(async()=>{
      controller=new AbortController();const signal=controller.signal;
      try{
        let data=cache.get(value);if(!data){data=await preview(value,signal);if(signal.aborted||sequence!==generation)return;if(!data.live){cache.set(value,data);while(cache.size>N.preview_cache)cache.delete(cache.keys().next().value);}}
        if(signal.aborted||sequence!==generation)return;
        if(data.image){const img=document.createElement('img');img.src=data.image;img.alt=data.caption||'';content.style.width=content.style.height='';content.replaceChildren(img);}else if(!data.live){content.style.width=content.style.height='';content.textContent=data.text||'';}
        if(data.caption)caption.textContent=data.caption;place(value);
      }catch(e){if(!signal.aborted&&sequence===generation){content.textContent=L.preview_error;console.warn('Reader preview failed:',e.name);}}
    },N.preview_delay_ms);
  }
  range.oninput=()=>{scrubbing=true;const value=Number(range.value);paint(value);show(value);};
  range.onchange=async()=>{const value=Number(range.value);hide();try{await navigate(value);}catch(e){range.value=current;paint();onError(e);}};
  range.addEventListener('pointermove',e=>{
    if(e.pointerType!=='mouse'||e.buttons||range.disabled)return;
    const box=range.getBoundingClientRect(),min=Number(range.min),max=Number(range.max);show(Math.round(min+Math.max(0,Math.min(1,(e.clientX-box.left)/box.width))*(max-min)));
  });
  range.addEventListener('pointerleave',()=>{if(!scrubbing)hide();});
  range.addEventListener('pointercancel',()=>{hide();range.value=current;paint();});range.onblur=hide;window.addEventListener('pagehide',hide);
  const ids=()=>reader.progress_views.filter(row=>views[row.id]);
  function renderStatus(){
    const rows=ids(),row=rows.find(r=>r.id===view)||rows[0];if(!row)return;
    status.textContent=views[row.id];status.title=row.label;status.setAttribute('aria-label',row.label+': '+views[row.id]);status.disabled=rows.length<2;
  }
  status.onclick=()=>{const rows=ids(),next=rows[(Math.max(0,rows.findIndex(r=>r.id===view))+1)%rows.length];view=next.id;try{localStorage.setItem(PROGRESS_VIEW,view);}catch{}renderStatus();};
  return {surface:content,update({page,total,unit=L.page,value=page-1,max=total-1,detail='',enabled=true,percent,views:rows}){
    $('page').value=page;$('page').max=total;$('page').title=unit;$('page').setAttribute('aria-label',unit);$('pages').textContent='/ '+total;
    const label=window.BookBridge.text(L,'position',{unit,current:page,total});$('pages').title=label;
    current=value;range.min=0;range.max=Math.max(1,max);range.disabled=!N.enabled||!enabled||max<1;
    if(!scrubbing)range.value=value;
    paint();
    range.setAttribute('aria-valuetext',label+(detail?' · '+detail:''));
    if(enabled&&max>=1&&window.parent!==window)window.parent.postMessage({type:window.BookBridge.events.progress,value:Math.min(1,Math.max(0,value/max))},location.origin);
    const done=Math.round(Number.isFinite(percent)?percent:share(value)*100);
    views=rows||{percent:window.BookBridge.text(L,'progress_percent',{percent:done}),book:window.BookBridge.text(L,'progress_book',{current:page,total})};
    renderStatus();
  }};
}

export function configureReaderZoom({label,choices,value,change,onError,format=String,reset,resetLabel}){
  const select=document.getElementById('zoom');select.disabled=false;document.getElementById('zoomLabel').textContent=label;select.setAttribute('aria-label',label);select.replaceChildren();
  for(const [id,text] of choices){const option=document.createElement('option');option.value=id;option.textContent=text;select.append(option);}
  const update=value=>{value=String(value);if(![...select.options].some(o=>o.value===value)){select.querySelector('[data-current]')?.remove();const option=document.createElement('option');option.dataset.current='';option.value=value;option.textContent=format(value);select.append(option);}select.value=value;};update(value);
  const resetButton=document.getElementById('resetAppearance');resetButton.hidden=!reset;resetButton.disabled=false;if(reset){resetButton.textContent=resetLabel;resetButton.onclick=()=>{try{reset();}catch(e){onError(e);}};}
  select.onchange=()=>{try{change(select.value);}catch(e){onError(e);}};return update;
}

// One input policy for PDF, the EPUB viewport and sandboxed chapter documents.
export function createReaderInput({gestures,canTurn,canSwipe,canWheel=()=>false,hasSelection,step,first,last,zoomIn,zoomOut,zoomReset}){
  let start=null,wheeled=0;
  const handlers={
    keydown(e){
      const t=e.target;
      if(e.ctrlKey||e.metaKey||e.altKey||t?.matches?.('input,select,textarea')||t?.isContentEditable||t?.ownerDocument?.querySelector('dialog[open]')||t?.closest?.('.selection-menu')||!canTurn())return;
      // Space and Shift+Space turn pages as in Apple Books: a MacBook keyboard has no PageUp/PageDown. A focused button keeps Space for itself.
      if(e.key===' '&&t?.closest?.('button,a,summary,[role="button"]'))return;
      // Layout-independent WASD + arrows: W/↑/+ zooms in, S/↓/− out, 0 resets; A/D turn pages.
      if(zoomIn&&(e.key==='ArrowUp'||e.code==='KeyW'||e.key==='+'||e.key==='=')){e.preventDefault();zoomIn();return;}
      if(zoomOut&&(e.key==='ArrowDown'||e.code==='KeyS'||e.key==='-')){e.preventDefault();zoomOut();return;}
      if(zoomReset&&e.code==='Digit0'){e.preventDefault();zoomReset();return;}
      const direction=['ArrowLeft','PageUp'].includes(e.key)||e.code==='KeyA'||e.key===' '&&e.shiftKey?-1:['ArrowRight','PageDown',' '].includes(e.key)||e.code==='KeyD'?1:0;
      const action=direction?()=>step(direction):e.key==='Home'?first:e.key==='End'?last:null;
      if(action){e.preventDefault();action();}
    },
    pointerdown(e){
      if(e.pointerType!=='touch'||!e.isPrimary||!canSwipe()||start){start=null;return;}
      start={id:e.pointerId,x:e.clientX,y:e.clientY,time:Date.now()};
    },
    // One gesture turns one page, however long its inertia lasts: only a pause ends it.
    wheel(e){
      if(e.ctrlKey||!canWheel())return;
      e.preventDefault();const now=Date.now(),rested=now-wheeled>gestures.wheel_turn_ms,delta=Math.abs(e.deltaX)>Math.abs(e.deltaY)?e.deltaX:e.deltaY;wheeled=now;
      if(rested&&delta)step(delta<0?-1:1);
    },
    pointercancel(){start=null;},
    pointerup(e){
      const previous=start;start=null;
      if(!previous||e.pointerId!==previous.id||e.pointerType!=='touch'||!canSwipe()||hasSelection())return;
      const dx=e.clientX-previous.x,dy=e.clientY-previous.y;
      if(Math.abs(dx)<gestures.swipe_min_px||Math.abs(dx)<=Math.abs(dy)*gestures.swipe_axis_ratio||Date.now()-previous.time>gestures.swipe_max_ms)return;
      step(dx<0?1:-1);
    }
  };
  return (target,events=Object.keys(handlers))=>{
    for(const name of events)target.addEventListener(name,handlers[name],{passive:false});
    return ()=>{start=null;for(const name of events)target.removeEventListener(name,handlers[name]);};
  };
}

export async function persistReaderPreferences(payload){
  const data=await window.BookBridge.request('/api/reader/preferences',payload);
  if(!data||data.mode!==payload.mode||data.spread!==payload.spread)throw Error(window.BookBridge.message('error_bad_server_response'));
  return data;
}

export function renderReaderToc(items,parent,{label,target,children,navigate,onError}){
  const doc=parent.ownerDocument;
  for(const item of items){
    const button=doc.createElement('button'),destination=target(item);
    button.type='button';button.textContent=label(item);
    if(destination===null||destination===undefined||destination===false)button.disabled=true;
    else button.onclick=async()=>{try{await navigate(destination);}catch(err){onError(err);}};
    parent.append(button);
    const nested=children(item);
    if(Array.isArray(nested)&&nested.length){const list=doc.createElement('ul');renderReaderToc(nested,list,{label,target,children,navigate,onError});parent.append(list);}
  }
}
