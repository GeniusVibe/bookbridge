// Optional reading chrome: one bar in one document. Visibility never changes the engine's layout box.
const installed=new WeakSet();
export async function install({addon,reader}){
  if(!addon?.enabled||installed.has(document))return;
  const {hide_delay_ms:delay,leave_delay_ms:leave,reveal_delay_ms:reveal,reveal_zone_px:zone,hold_margin_px:margin,transition_ms:motion}=addon;
  if(!Number.isInteger(delay)||delay<500||!Number.isInteger(leave)||leave<0||!Number.isInteger(reveal)||reveal<0||!Number.isInteger(zone)||zone<8||!Number.isInteger(margin)||margin<0||!Number.isInteger(motion)||motion<0||typeof addon.auto_hide_reading!=='boolean'||typeof addon.keep_progress_visible!=='boolean'||!addon.labels?.reveal?.trim())throw Error('Invalid reading chrome configuration');
  installed.add(document);
  const root=document.documentElement,bar=document.getElementById('readerBar'),head=document.getElementById('readerHead'),nav=document.querySelector('.reader-controls'),footer=document.getElementById('readerProgress'),surface=document.getElementById('readingSurface');
  const autoHide=addon.auto_hide_reading,keepProgress=addon.keep_progress_visible;
  root.dataset.readerKeepProgress=keepProgress?'true':'false';root.style.setProperty('--reader-chrome-ms',motion+'ms');
  const skip=document.createElement('button');skip.type='button';skip.id='readerReveal';skip.className='visually-hidden';skip.textContent=addon.labels.reveal;document.body.append(skip);surface.tabIndex=-1;
  let frame=null,hostBody=null;
  try{frame=window.frameElement;hostBody=frame?.dataset.readerHost==='true'?frame.ownerDocument.body:null;}catch{frame=hostBody=null;}
  let timer,pending,shown=true,keyboard=false,selected=false,stopped=false,pointerHeld=false,barHover=false,footerHover=false,touchShown=false,wasActive=false;
  const removers=[],chapters=new Map(),observers=[];
  const fullscreen=()=>document.fullscreenElement===root;
  const embedded=()=>{try{return !!hostBody&&hostBody.dataset.view!=='read';}catch{return false;}};
  const active=()=>fullscreen()||autoHide&&!embedded();
  const modalHeld=()=>!!document.querySelector('dialog[open],.selection-menu:not([hidden])');
  const within=node=>!!node&&(bar.contains(node)||footer.contains(node)||!!node.closest?.('dialog'));
  const held=()=>pointerHeld||barHover||footerHover||touchShown||selected||!!document.getSelection()?.toString()||modalHeld()||within(document.activeElement)&&(keyboard||document.activeElement.matches('input,select,textarea'));
  function visible(value){
    if(!value&&within(document.activeElement))surface.focus({preventScroll:true});
    shown=value;root.dataset.readerChrome=value?'visible':'hidden';bar.inert=!value;footer.inert=!keepProgress&&!value;
    if(!value)touchShown=false;
  }
  function inactive(){clearTimeout(timer);clearTimeout(pending);shown=true;delete root.dataset.readerChrome;delete root.dataset.readerFocus;delete root.dataset.readerFullscreen;bar.inert=footer.inert=false;}
  function reflect(){
    const act=active();root.dataset.readerEmbedded=String(embedded());
    if(!act){if(wasActive)inactive();wasActive=false;return;}
    root.dataset.readerFocus='true';
    if(fullscreen())root.dataset.readerFullscreen='true';else delete root.dataset.readerFullscreen;
    if(!wasActive)visible(!autoHide);
    wasActive=true;
  }
  function arm(wait=delay){if(stopped)return;clearTimeout(timer);if(active()&&!held())timer=setTimeout(()=>{if(!stopped&&active()&&!held())visible(false);},wait);}
  function show(){if(stopped||!active())return;clearTimeout(pending);visible(true);arm();}
  // Reveal near the top edge; the bar plus a margin keeps it open, so moving onto it never flickers.
  function track(y){
    if(!active())return;
    const limit=shown?Math.max(zone,(head.getBoundingClientRect().bottom||bar.getBoundingClientRect().bottom)+margin):zone;
    if(y<=limit){
      if(pointerHeld)return;pointerHeld=true;clearTimeout(timer);
      if(!shown){clearTimeout(pending);if(reveal)pending=setTimeout(()=>{if(pointerHeld)visible(true);},reveal);else visible(true);}
    }else if(pointerHeld){pointerHeld=false;clearTimeout(pending);arm(leave);}
  }
  const listen=(target,type,fn,options)=>{if(!target)return;try{target.addEventListener(type,fn,options);}catch{return;}removers.push(()=>target.removeEventListener(type,fn,options));};
  function sync(){if(stopped)return;clearTimeout(timer);reflect();if(!stopped&&active())arm();}
  function bind(doc,frameDoc=null){
    if(chapters.has(doc))return;let down=null;const cleanups=[];
    const on=(type,fn)=>{doc.addEventListener(type,fn);cleanups.push(()=>doc.removeEventListener(type,fn));};
    on('pointermove',e=>{if(e.pointerType==='mouse')track((frameDoc?.getBoundingClientRect().top||0)+e.clientY);});
    on('pointerdown',e=>{keyboard=false;down=e.isPrimary!==false&&e.button===0&&e.pointerType!=='mouse'?{x:e.clientX,y:e.clientY,time:Date.now(),id:e.pointerId}:null;});
    on('pointercancel',()=>{down=null;});
    on('pointerup',e=>{
      const start=down;down=null;if(!start||start.id!==e.pointerId||!active())return;
      if(Date.now()-start.time>reader.gestures.max_tap_ms||Math.hypot(e.clientX-start.x,e.clientY-start.y)>reader.gestures.max_move_px||doc.getSelection()?.toString())return;
      if(e.target.closest?.('a,button,input,select,textarea,[contenteditable],dialog,.selection-menu'))return;
      if(!frameDoc&&!surface.contains(e.target))return;
      const sheet=document.getElementById('viewerContainer'),box=(sheet?.dataset.measure?sheet:surface).getBoundingClientRect(),x=e.clientX+(frameDoc?.getBoundingClientRect().left||0)-box.left,edge=reader.gestures.edge_fraction;
      if(x<=box.width*edge||x>=box.width*(1-edge))return;
      // A touch reveal stays until the next tap or page turn: there is no pointer to say the reader has finished.
      if(shown){touchShown=false;clearTimeout(timer);visible(false);}else if(!modalHeld()){visible(true);touchShown=true;}
    });
    on('keydown',e=>{if(e.key==='Tab'){keyboard=true;if(!modalHeld())show();}});
    on('selectionchange',()=>{selected=!!doc.getSelection()?.toString();arm();});
    const disposeDoc=()=>{cleanups.forEach(fn=>fn());chapters.delete(doc);};chapters.set(doc,disposeDoc);
    if(frameDoc){const gone=e=>{if(!e.persisted)disposeDoc();};
      for(const type of ['pagehide','unload']){doc.defaultView.addEventListener(type,gone);cleanups.push(()=>doc.defaultView.removeEventListener(type,gone));}
    }
  }
  listen(document,'fullscreenchange',sync);
  listen(skip,'click',()=>{keyboard=true;show();bar.querySelector('button:not([disabled]):not([hidden]),a[href],input,select')?.focus();});
  listen(bar,'pointerenter',e=>{if(e.pointerType==='mouse'){barHover=true;clearTimeout(timer);}});listen(bar,'pointerleave',e=>{if(e.pointerType==='mouse'){barHover=false;arm(leave);}});
  listen(nav,'pointerenter',e=>{if(e.pointerType==='mouse'){barHover=true;clearTimeout(timer);}});listen(nav,'pointerleave',e=>{if(e.pointerType==='mouse'){barHover=false;arm(leave);}});
  listen(footer,'pointerenter',()=>{footerHover=true;});listen(footer,'pointerleave',()=>{footerHover=false;arm(leave);});
  listen(root,'mouseleave',()=>{pointerHeld=false;clearTimeout(pending);arm(leave);});
  listen(document,'focusin',()=>{if(bar.contains(document.activeElement)||keyboard&&footer.contains(document.activeElement))show();});listen(document,'focusout',()=>queueMicrotask(arm));
  if(hostBody){
    const hostObserver=new MutationObserver(sync);
    try{hostObserver.observe(hostBody,{attributes:true,attributeFilter:['data-view']});observers.push(hostObserver);}catch{}
  }
  listen(window,window.BookBridge.events.contentReady,e=>{if(e.detail?.root)bind(e.detail.root.ownerDocument,e.detail.frame);});
  listen(window,window.BookBridge.events.selectionLocal,e=>{selected=!!e.detail?.text;arm();});
  listen(window,window.BookBridge.events.location,()=>{if(touchShown){touchShown=false;visible(false);}});
  const observer=new MutationObserver(()=>arm());
  observer.observe(document.body,{subtree:true,attributes:true,attributeFilter:['open','hidden']});observers.push(observer);
  bind(document);reflect();if(active())arm();
  function dispose(){
    if(stopped)return;stopped=true;clearTimeout(timer);clearTimeout(pending);
    for(const o of observers)o.disconnect();observers.length=0;
    removers.forEach(fn=>fn());removers.length=0;
    for(const remove of [...chapters.values()])remove();
    skip.remove();bar.inert=footer.inert=false;
    delete root.dataset.readerFullscreen;delete root.dataset.readerChrome;delete root.dataset.readerFocus;delete root.dataset.readerKeepProgress;delete root.dataset.readerEmbedded;
    installed.delete(document);
  }
  listen(window,'pagehide',e=>{if(!e.persisted)dispose();});
  return dispose;
}
