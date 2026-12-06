// Wheel and pinch for both engines; each engine decides what a new scale means.
export function createReaderZoom({reader,min,max,current,apply,settle,reset,canWheel=()=>true}){
  const Z=reader.zoom,hud=document.getElementById('zoomHud'),pointers=new Map();let pinch=null,pinched=false,hideTimer,settleTimer;
  const show=()=>{hud.textContent=Math.round(current()*100)+'%';hud.hidden=false;clearTimeout(hideTimer);hideTimer=setTimeout(()=>{hud.hidden=true;},Z.hud_ms);};
  const change=(value,x,y)=>{apply(Math.min(max,Math.max(min,value)),x,y);show();clearTimeout(settleTimer);settleTimer=setTimeout(settle,Z.settle_ms);};
  hud.title=reader.labels.zoom_reset;hud.setAttribute('aria-label',reader.labels.zoom_reset);hud.onclick=()=>{reset();show();};
  const place=(e,frame)=>{const r=frame?.getBoundingClientRect(),k=frame?.offsetWidth?r.width/frame.offsetWidth:1;return {x:(r?.left||0)+e.clientX*k,y:(r?.top||0)+e.clientY*k};};
  const gap=()=>{const [a,b]=pointers.values();return Math.hypot(a.x-b.x,a.y-b.y);};
  return {
    get busy(){return pinched;},
    bind(target,frame){
      const handlers={
        wheel(e){
          if(!e.ctrlKey&&!(Z.wheel_plain&&canWheel()))return;
          e.preventDefault();const p=place(e,frame);change(current()*Math.exp(-e.deltaY*(e.deltaMode?Z.wheel_line_px:1)*Z.wheel_speed),p.x,p.y);
        },
        pointerdown(e){
          if(e.pointerType==='mouse')return;
          if(!pointers.size)pinched=false;
          pointers.set(e.pointerId,place(e,frame));
          if(pointers.size===2){pinch={gap:gap(),value:current()};pinched=true;}
        },
        pointermove(e){
          if(!pointers.has(e.pointerId))return;
          pointers.set(e.pointerId,place(e,frame));
          if(!pinch||pointers.size!==2)return;
          e.preventDefault();const [a,b]=pointers.values();change(pinch.value*gap()/pinch.gap,(a.x+b.x)/2,(a.y+b.y)/2);
        },
        pointerup(e){pointers.delete(e.pointerId);if(pointers.size<2)pinch=null;}
      };
      handlers.pointercancel=handlers.pointerup;
      for(const [name,run] of Object.entries(handlers))target.addEventListener(name,run,{passive:false});
      return ()=>{pointers.clear();pinch=null;for(const [name,run] of Object.entries(handlers))target.removeEventListener(name,run);};
    }
  };
}
