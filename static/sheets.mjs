// One dialog component. Narrow screens dock it as a bottom sheet: a grabber, dragging between the
// ui.sheets.heights, a swipe down to close. Wide screens keep it a centred dialog; CSS does the rest.
export function installSheets({document,config}){
  const win=document.defaultView,records=new Map();let cfg=config,down=false;
  const stops=()=>Object.entries(cfg.heights).sort((a,b)=>a[1]-b[1]);
  const initial=dialog=>dialog.dataset.sheetState||cfg.default_state;  // a long dialog asks for its own opening height
  const height=(dialog,item)=>dialog.style.setProperty('--sheet-height',String(cfg.heights[item.state]));
  const outside=e=>{const r=e.target.getBoundingClientRect();return e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom;};
  function choose(dialog,item,state){item.touched=true;item.state=state;height(dialog,item);scan();}
  function decorate(dialog){
    const grab=document.createElement('button');grab.type='button';grab.className='sheet-grabber';
    const item={grab,state:initial(dialog),touched:false,moved:false};records.set(dialog,item);
    grab.onclick=()=>{if(!item.moved)choose(dialog,item,stops().find(s=>s[0]!==item.state)[0]);};
    dialog.append(grab);return item;
  }
  function scan(){
    for(const [dialog,item] of records)if(!dialog.isConnected){item.grab.remove();records.delete(dialog);}
    const compact=!!cfg?.enabled&&win.matchMedia(`(max-width: ${cfg.breakpoint_rem}rem)`).matches;
    for(const dialog of document.querySelectorAll('dialog')){
      const item=records.get(dialog)||decorate(dialog);
      dialog.dataset.sheet=String(compact);item.grab.hidden=!compact;height(dialog,item);
      item.grab.setAttribute('aria-label',cfg.labels.resize);item.grab.title=cfg.labels.resize;item.grab.setAttribute('aria-expanded',String(item.state===stops().at(-1)[0]));
    }
  }
  function drag(e){
    const dialog=e.target.closest?.('dialog'),item=records.get(dialog);
    if(!item||dialog.dataset.sheet!=='true'||e.button||!e.target.closest('.sheet-grabber,.dialog-head')||e.target.closest('.dialog-head :is(button,a,input,select)'))return;
    const unit=win.innerHeight/100,start=cfg.heights[item.state];let y=e.clientY,t=e.timeStamp,speed=0,now=start;
    item.moved=false;dialog.setPointerCapture?.(e.pointerId);dialog.dataset.dragging='';
    const move=ev=>{
      speed=(ev.clientY-y)/Math.max(ev.timeStamp-t,1);y=ev.clientY;t=ev.timeStamp;now=Math.min(Math.max(start-(ev.clientY-e.clientY)/unit,0),stops().at(-1)[1]);
      if(Math.abs(ev.clientY-e.clientY)>cfg.drag_px)item.moved=true;dialog.style.setProperty('--sheet-height',String(now));
    };
    const end=ev=>{
      for(const [name,fn] of [['pointermove',move],['pointerup',end],['pointercancel',end]])document.removeEventListener(name,fn);
      delete dialog.dataset.dragging;if(!item.moved)return height(dialog,item);
      const goal=now-(ev.timeStamp-t>100?0:speed)*cfg.glide_ms/unit;  // momentum added on release; a pause before release cancels it
      if(goal<stops()[0][1]*cfg.dismiss)dialog.close();  // below this share of the lowest height the sheet closes
      else choose(dialog,item,stops().reduce((a,b)=>Math.abs(b[1]-goal)<Math.abs(a[1]-goal)?b:a)[0]);
    };
    document.addEventListener('pointermove',move);document.addEventListener('pointerup',end);document.addEventListener('pointercancel',end);
  }
  // A tap on the dimmed backdrop closes the dialog; a press that began inside it and ended outside does not.
  const press=e=>{down=e.target.localName==='dialog'&&outside(e);drag(e);};
  const click=e=>{if(down&&e.target.localName==='dialog'&&outside(e))e.target.close();down=false;};
  const closed=e=>{const item=records.get(e.target);if(item){item.touched=item.moved=false;item.state=initial(e.target);scan();}};
  const update=e=>{cfg=e.detail;for(const [dialog,item] of records)if(!item.touched)item.state=initial(dialog);scan();};
  const observer=new win.MutationObserver(scan);observer.observe(document.body,{childList:true,subtree:true});
  document.addEventListener('pointerdown',press,true);document.addEventListener('click',click);document.addEventListener('close',closed,true);
  document.addEventListener(win.BookBridge.events.sheets,update);win.addEventListener('resize',scan);scan();
  return {destroy(){
    observer.disconnect();document.removeEventListener('pointerdown',press,true);document.removeEventListener('click',click);document.removeEventListener('close',closed,true);
    document.removeEventListener(win.BookBridge.events.sheets,update);win.removeEventListener('resize',scan);
    for(const [dialog,item] of records){item.grab.remove();delete dialog.dataset.sheet;dialog.style.removeProperty('--sheet-height');}records.clear();
  }};
}
