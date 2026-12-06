// One paper-preview geometry for both engines; all measurements are actual CSS pixels.
export function readerPaperBox(format,width,height,inset,columns=1,measure=0){
  if(format.ratio){
    const page=Math.min((height-2*inset)*format.ratio,(width-2*inset)/columns),edge=format.inset_compact;
    // A phone is taller than any book: the sheet takes the whole screen and keeps its edges.
    if(page<format.min_page_px)return {width:width-2*edge,height:height-2*edge,scale:1,left:edge,top:edge,compact:true};
    return {width:page*columns,height:page/format.ratio,scale:1,left:(width-page*columns)/2,top:(height-page/format.ratio)/2};
  }
  if(format.id==='screen'){
    if(!measure||width<measure+2*inset)return {width,height,scale:1,left:0,top:0};
    const w=Math.min(width-2*inset,measure*columns);return {width:w,height:height-2*inset,scale:1,left:(width-w)/2,top:inset};
  }
  const w=format.width_mm*96/25.4*columns,h=format.height_mm*96/25.4;
  const gap=Math.min(inset,width/4,height/4),scale=Math.max(0,Math.min(1,(width-2*gap)/w,(height-2*gap)/h));
  return {width:w*scale,height:h*scale,scale,left:(width-w*scale)/2,top:(height-h*scale)/2};
}

export function configureReaderPaper({reader,session,getSpread=()=>reader.default_spread,measure=()=>0,reflow=false,onChange,onError}){
  const surface=document.getElementById('readingSurface'),pane=document.getElementById('viewerContainer'),select=document.getElementById('paperFormat');
  const config=reader.paper,formats=config.formats.filter(p=>reflow||!p.ratio);let box=null,previousId=null,columns=1,stopped=false,zoom=session.settings.zoom||1;
  document.getElementById('paperLabel').textContent=reader.labels.paper;select.setAttribute('aria-label',reader.labels.paper);select.title=reader.labels.paper_help;
  select.replaceChildren(...formats.map(p=>{const o=document.createElement('option');o.value=p.id;o.textContent=p.label;return o;}));select.disabled=false;
  // A zoomed sheet stays centred while it fits and scrolls from its corner once it does not.
  function place(){
    const bounds=surface.getBoundingClientRect(),w=box.width*zoom,h=box.height*zoom,edge=Math.min(config.inset,box.left,box.top);
    pane.style.setProperty('--paper-left',(w+2*edge<=bounds.width?(bounds.width-w)/2:edge)+'px');pane.style.setProperty('--paper-top',(h+2*edge<=bounds.height?(bounds.height-h)/2:edge)+'px');
    pane.style.setProperty('--paper-zoom',String(zoom));
  }
  function update(notify=true){
    if(stopped)return;
    const id=formats.some(p=>p.id===session.settings.paper)?session.settings.paper:'screen',format=formats.find(p=>p.id===id);
    if(!format)throw Error(reader.labels.state_error);
    if(select.value!==id)select.value=id;if(pane.dataset.paper!==id)pane.dataset.paper=id;
    const bounds=surface.getBoundingClientRect();if(!bounds.width||!bounds.height)return;
    columns=getSpread()==='double'||getSpread()==='auto'&&bounds.width>=reader.spread_min_width?2:1;
    const shaped=format.ratio&&readerPaperBox(format,bounds.width,bounds.height,config.inset,columns);if(shaped?.compact)columns=1;
    const compact=shaped?shaped.compact:bounds.width<measure()+2*config.sheet_padding_px+2*config.inset;
    const padding=compact?config.sheet_padding_compact_px:shaped?Math.min(config.sheet_padding_px,Math.round(shaped.width/columns*format.margin)):config.sheet_padding_px;
    pane.style.setProperty('--sheet-padding',padding+'px');pane.style.setProperty('--sheet-padding-block',(compact?config.sheet_padding_block_compact_px:config.sheet_padding_block_px)+'px');
    const next=shaped||readerPaperBox(format,bounds.width,bounds.height,config.inset,columns,measure()&&measure()+2*padding);
    if(!next.scale)return;
    const narrowed=id==='screen'&&next.width<bounds.width;
    const changed=!box||previousId!==id||(id!=='screen'||narrowed||box.width<bounds.width)&&(Math.abs(next.width-box.width)>.5||Math.abs(next.height-box.height)>.5||next.scale!==box.scale);
    if(narrowed)pane.dataset.measure='true';else delete pane.dataset.measure;
    box=next;previousId=id;
    if(changed&&(id!=='screen'||narrowed)){
      pane.style.setProperty('--paper-width',next.width+'px');pane.style.setProperty('--paper-height',next.height+'px');place();
    }
    if(notify&&changed)Promise.resolve().then(onChange).catch(onError);
  }
  select.onchange=()=>{session.set('paper',select.value);update();};
  const observer=new ResizeObserver(()=>{try{update();}catch(e){onError(e);}});observer.observe(surface);update(false);
  window.addEventListener('pagehide',e=>{if(!e.persisted){stopped=true;observer.disconnect();}});
  return {get scale(){return box?.scale||1;},get columns(){return columns;},get active(){return pane.dataset.paper!=='screen';},get sheet(){return pane.dataset.paper!=='screen'||!!pane.dataset.measure;},get zoom(){return zoom;},refresh:(notify=false)=>update(notify),
    zoomTo(value,x,y){
      const before=pane.getBoundingClientRect(),fx=(x-before.left)/before.width,fy=(y-before.top)/before.height;zoom=value;place();
      const after=pane.getBoundingClientRect();surface.scrollLeft+=after.left+fx*after.width-x;surface.scrollTop+=after.top+fy*after.height-y;
    },
    reset(){session.set('paper',null);zoom=1;update();if(box)place();}};
}
