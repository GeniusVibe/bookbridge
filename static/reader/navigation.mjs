// Optional tap-zone navigation. Engines keep ownership of page layout and position.
let installed=false;
export async function install({addon,reader}){
  if(installed||!addon.enabled)return;installed=true;
  const {edge_fraction:edge,max_move_px:maxMove,max_tap_ms:maxTime,double_click_ms:delay}=reader.gestures;
  const viewport=document.getElementById('readingSurface');let timer,down=null;
  document.addEventListener(window.BookBridge.events.annotationActivate,()=>{clearTimeout(timer);down=null;});
  function bind(doc,frame){
    const cancel=()=>{clearTimeout(timer);down=null;};
    const press=e=>{clearTimeout(timer);down=e.button===0?{x:e.clientX,y:e.clientY,t:Date.now()}:null;};
    const release=e=>{
      const start=down;down=null;
      if(!start||e.button!==0||Date.now()-start.t>maxTime||Math.hypot(e.clientX-start.x,e.clientY-start.y)>maxMove)return;
      if(e.target.closest?.('a,button,input,textarea,select,[contenteditable],dialog,.selection-menu'))return;
      if(doc.getSelection()?.toString()||document.querySelector('dialog[open]'))return;
      if(!frame&&!viewport.contains(e.target))return;
      const offset=frame?.getBoundingClientRect().left||0,sheet=document.getElementById('viewerContainer'),r=(sheet?.dataset.measure?sheet:viewport).getBoundingClientRect(),x=e.clientX+offset-r.left;
      const direction=x<r.width*edge?-1:x>r.width*(1-edge)?1:0;
      if(!direction)return;
      clearTimeout(timer);timer=setTimeout(()=>{
        if(doc.getSelection()?.toString()||document.querySelector('dialog[open]'))return;
        (document.getElementById(direction<0?'previous':'next')).click();
      },delay);
    };
    doc.addEventListener('pointerdown',press);doc.addEventListener('pointerup',release);doc.addEventListener('pointercancel',cancel);doc.addEventListener('dblclick',cancel);doc.addEventListener('selectionchange',()=>{if(doc.getSelection()?.toString())cancel();});
  }
  bind(document,null);
  window.addEventListener(window.BookBridge.events.contentReady,e=>bind(e.detail.root.ownerDocument,e.detail.frame));
}
