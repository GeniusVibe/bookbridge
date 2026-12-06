import {anchorRange,projectedRects,selectionMenuPosition} from './anchors.mjs';
import {createAnnotations} from './annotations.mjs';
import {createAnnotationManager} from './annotation-manager.mjs';
let installed=false;
export async function install({reader,addon,kind,id,documentId,selectionLimit}){
  if(installed||!addon?.enabled)return;
  if(!/^[a-f0-9]{32}$/.test(documentId||'')||!Number.isInteger(selectionLimit)||selectionLimit<=0)throw Error('Invalid selection configuration');
  const L=addon.labels||{};for(const k of ['action','error','too_long'])if(!L[k]?.trim())throw Error('Invalid selection labels');
  installed=true;
  const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
  const menu=make('div',null,'selection-menu');menu.hidden=true;menu.setAttribute('role','toolbar');menu.setAttribute('aria-label',L.menu||L.action);
  const action=(name,label)=>{const b=make('button',null,'icon-button');b.type='button';return window.BookBridge.icon(b,name,label);};
  const translate=action('translate',L.action);translate.id='translateSelection';translate.hidden=true;
  const copy=action('copy',L.copy),note=action('note',L.note),dismiss=action('close',window.BookBridge.message('close'));
  const actions=make('div',null,'selection-actions'),palette=make('div',null,'selection-palette');palette.hidden=true;palette.setAttribute('role','group');palette.setAttribute('aria-label',L.color);
  actions.append(translate,copy);menu.append(actions);document.body.append(menu);
  const message=document.getElementById('message'),host=window.frameElement?.ownerDocument.defaultView;let current=null,ownError='',manager,contentWindow=null;
  function trackContent(win){if(win===contentWindow)return;contentWindow?.removeEventListener('scroll',place,true);contentWindow=win;contentWindow?.addEventListener('scroll',place,true);}
  function error(text){ownError=text;if(message)message.textContent=text;}
  const enabled=kind==='source'&&addon.annotations?.enabled;
  const annotations=enabled?createAnnotations({id,options:{...addon.annotations,activation:reader.gestures},labels:L,onError:error,onActivate:(mark)=>{hide();manager.open(mark);}}):null;
  if(annotations){
    for(const c of addon.annotations.colors){
      const b=make('button',null,'annotation-color selection-color');b.type='button';b.dataset.color=c.id;b.setAttribute('aria-label',c.label);b.title=c.label;b.style.setProperty('--annotation-color',c.value);
      b.onclick=()=>{const snap=current;if(snap?.anchor){void annotations.save(snap.anchor,c.id,annotations.find(snap.anchor)?.note||'');clear(snap);}};
      palette.append(b);
    }
    actions.append(note);menu.append(palette);
  }
  actions.append(dismiss);
  // Shared extension point: other addons push {id,label,icon,run(detail)} into window.BookBridge.selectionActions; each gets a menu button.
  const extra=new Map();
  function syncActions(){
    for(const a of window.BookBridge.selectionActions||[]){
      if(extra.has(a.id))continue;
      const b=action(a.icon,a.label);b.dataset.action=a.id;extra.set(a.id,b);dismiss.before(b);
      b.onclick=()=>{const snap=current;if(!snap?.text)return;let job;try{job=a.run({...snap});}catch(e){error(e?.message||L.error);}Promise.resolve(job).catch(e=>error(e?.message||L.error));clear(snap);};
    }
  }
  function hide(){menu.hidden=true;translate.hidden=true;trackContent(null);}
  function clear(snap){snap?.range?.startContainer.ownerDocument.getSelection()?.removeAllRanges();hide();current=null;}
  function place(){
    if(menu.hidden)return;
    const vv=window.visualViewport,bounds={left:vv?.offsetLeft||0,top:vv?.offsetTop||0};
    bounds.right=bounds.left+(vv?.width||window.innerWidth);bounds.bottom=bounds.top+(vv?.height||window.innerHeight);
    const view=document.getElementById('viewerContainer')?.getBoundingClientRect();
    if(view?.width>0&&view.height>0){bounds.left=Math.max(bounds.left,view.left);bounds.top=Math.max(bounds.top,view.top);bounds.right=Math.min(bounds.right,view.left+view.width);bounds.bottom=Math.min(bounds.bottom,view.top+view.height);}
    if(host){const frame=window.frameElement.getBoundingClientRect(),vv=host.visualViewport,x=vv?.offsetLeft||0,y=vv?.offsetTop||0;
      bounds.left=Math.max(bounds.left,x-frame.left);bounds.top=Math.max(bounds.top,y-frame.top);bounds.right=Math.min(bounds.right,x+(vv?.width||host.innerWidth)-frame.left);bounds.bottom=Math.min(bounds.bottom,y+(vv?.height||host.innerHeight)-frame.top);}
    if(bounds.right<=bounds.left||bounds.bottom<=bounds.top){hide();return;}
    const gap=Math.max(0,parseFloat(window.getComputedStyle(menu).getPropertyValue('--space-2'))||0);
    menu.style.maxWidth=Math.max(0,bounds.right-bounds.left-2*gap)+'px';menu.style.maxHeight=Math.max(0,bounds.bottom-bounds.top-2*gap)+'px';
    const rects=current?.range?projectedRects(current.range,current.frame):[];
    const point=selectionMenuPosition(rects,menu.getBoundingClientRect(),bounds,gap);
    menu.style.left=point.left+'px';menu.style.top=point.top+'px';
  }
  function update(detail){
    const text=typeof detail?.text==='string'?detail.text.trim():'';
    if(!text){hide();current=null;if(message?.textContent===ownError)message.textContent='';return;}
    if(text.length>selectionLimit){hide();current=null;error(window.BookBridge.text(L,'too_long',{count:selectionLimit}));return;}
    current={...detail,text};current.anchor=detail.range&&detail.root?anchorRange(detail.root,detail.range,detail.scope):null;
    trackContent(current.frame?current.root?.ownerDocument.defaultView:null);
    if(annotations&&detail.root)annotations.register(detail);
    const color=current.anchor?annotations?.find(current.anchor)?.color:null;
    for(const b of palette.children){b.disabled=!current.anchor;b.setAttribute('aria-pressed',String(b.dataset.color===color));}
    note.disabled=!current.anchor;palette.hidden=!current.anchor;
    syncActions();menu.hidden=false;translate.hidden=false;
    if(message?.textContent===ownError)message.textContent='';place();
  }
  window.addEventListener(window.BookBridge.events.selectionLocal,e=>update(e.detail));
  window.addEventListener(window.BookBridge.events.contentReady,e=>annotations?.register(e.detail));
  document.addEventListener('selectionchange',()=>{
    const s=document.getSelection(),viewer=document.getElementById('viewer');
    if(!s||!viewer?.contains(s.anchorNode)||!viewer.contains(s.focusNode)){if(!current?.frame)update(null);return;}
    const range=s.rangeCount?s.getRangeAt(0).cloneRange():null;
    const root=(s.anchorNode.nodeType===1?s.anchorNode:s.anchorNode.parentElement)?.closest('.textLayer');
    update({text:String(s),range,root,scope:root?'pdf:'+root.closest('.page').dataset.pageNumber:null});
  });
  menu.addEventListener('mousedown',e=>e.preventDefault());
  menu.addEventListener('pointerdown',e=>e.preventDefault());
  window.addEventListener('resize',place);window.addEventListener('scroll',()=>{if(!menu.hidden)place();},true);
  for(const event of ['resize','scroll'])window.visualViewport?.addEventListener(event,place);
  function watchHost(enabled){const method=enabled?'addEventListener':'removeEventListener';host?.[method]('scroll',place,true);for(const event of ['resize','scroll'])host?.visualViewport?.[method](event,place);}
  watchHost(true);window.addEventListener('pagehide',e=>{if(!e.persisted){watchHost(false);trackContent(null);}});
  document.addEventListener('keydown',e=>{if(e.key==='Escape')hide();});dismiss.onclick=hide;
  translate.onclick=()=>{
    if(!current?.text)return;
    parent.postMessage({type:window.BookBridge.events.selection,kind,id:documentId,text:current.text},location.origin);hide();
  };
  copy.onclick=async()=>{try{await navigator.clipboard.writeText(current.text);hide();}catch{error(L.panel_copy_error||L.error);}};
  if(annotations){
    const request=(path,body)=>window.BookBridge.request(path,body,L.error);
    manager=createAnnotationManager({document,request,labels:L,options:addon.annotations,bookId:id,onChange:async()=>{await annotations.reload();clear(current);}});
    const refresh=()=>annotations.reload().catch(e=>error(e.message));
    window.addEventListener(window.BookBridge.events.annotations,refresh);
    window.addEventListener('pagehide',e=>{if(!e.persisted)window.removeEventListener(window.BookBridge.events.annotations,refresh);});
    const open=action('notes',L.notes);open.classList.remove('icon-button');open.classList.add('reader-tool');open.append(document.createTextNode(L.notes));open.onclick=()=>{document.getElementById('readerOptions').close();manager.open();};document.querySelector('#readerOptions .dialog-content').append(open);
    note.onclick=()=>{if(!current?.anchor)return;const mark=annotations.find(current.anchor)||{anchor:current.anchor,color:addon.annotations.colors[0].id,note:''};hide();manager.open(mark);};
  }
}
