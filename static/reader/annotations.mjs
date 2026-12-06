import {restoreRange,projectedRects} from './anchors.mjs';
export function createAnnotations({id,options,labels,onError,onActivate}){
  const scopes=new Map(),layer=document.createElement('div');layer.className='annotation-layer';layer.setAttribute('aria-hidden','true');document.body.append(layer);
  let marks=[],confirmed=[],scheduled=false,busy=false,hits=[],revision=0,destroyed=false,reloadWanted=false;
  const pending=[];
  const documents=new Map();
  function bind(doc,frame){
    if(documents.has(doc))return;
    let down=null;
    const press=e=>{down=e.button===0?{x:e.clientX,y:e.clientY,time:Date.now()}:null;};
    const cancel=()=>{down=null;};
    const release=e=>{
      const start=down;down=null;
      if(busy||!start||e.button!==0||Date.now()-start.time>options.activation.max_tap_ms||Math.hypot(e.clientX-start.x,e.clientY-start.y)>options.activation.max_move_px)return;
      if(doc.getSelection()?.toString()||document.querySelector('dialog[open]')||e.target.closest?.('a,button,input,textarea,select,[contenteditable],dialog,.selection-menu'))return;
      const offset=frame?.getBoundingClientRect(),k=frame?.offsetWidth&&offset?.width?offset.width/frame.offsetWidth:1,x=e.clientX*k+(offset?.left||0),y=e.clientY*k+(offset?.top||0);
      const hit=hits.find(h=>h.detail.root.ownerDocument===doc&&x>=h.rect.left&&x<=h.rect.left+h.rect.width&&y>=h.rect.top&&y<=h.rect.top+h.rect.height);
      if(!hit)return;
      e.stopPropagation();document.dispatchEvent(new CustomEvent(window.BookBridge.events.annotationActivate));onActivate?.(hit.mark,hit.detail);
    };
    doc.addEventListener('pointerdown',press,true);doc.addEventListener('pointerup',release,true);doc.addEventListener('pointercancel',cancel,true);
    const dispose=()=>{doc.removeEventListener('pointerdown',press,true);doc.removeEventListener('pointerup',release,true);doc.removeEventListener('pointercancel',cancel,true);documents.delete(doc);};
    documents.set(doc,dispose);
  }
  bind(document,null);
  const api=(path,body)=>window.BookBridge.request(path,body,labels.error);
  function paint(){
    scheduled=false;if(destroyed)return;layer.replaceChildren();hits=[];const view=document.getElementById('viewerContainer').getBoundingClientRect();
    layer.style.left=view.left+'px';layer.style.top=view.top+'px';layer.style.width=view.width+'px';layer.style.height=view.height+'px';
    for(const [key,scope] of scopes){if(!scope.root.isConnected||(scope.frame&&!scope.frame.isConnected)){scope.dispose();scopes.delete(key);}}
    for(const [doc,dispose] of documents)if(doc!==document&&![...scopes.values()].some(s=>s.root.ownerDocument===doc))dispose();
    for(const mark of marks){
      const scope=scopes.get(mark.anchor.scope);if(!scope?.root.isConnected)continue;
      const range=restoreRange(scope.root,mark.anchor);if(!range)continue;
      const color=options.colors.find(c=>c.id===mark.color);if(!color)continue;
      for(const rect of projectedRects(range,scope.frame)){
        if(rect.width<=0||rect.height<=0||rect.left+rect.width<view.left||rect.left>view.left+view.width||rect.top+rect.height<view.top||rect.top>view.top+view.height)continue;
        hits.push({mark,rect,detail:{...scope,range,text:mark.anchor.quote}});
        const box=document.createElement('span');box.style.cssText=`left:${rect.left-view.left}px;top:${rect.top-view.top}px;width:${rect.width}px;height:${rect.height}px;`;
        box.style.backgroundColor=color.value;layer.append(box);
      }
    }
  }
  function schedule(){if(!scheduled&&!destroyed){scheduled=true;requestAnimationFrame(paint);}}
  function register(scope){
    const previous=scopes.get(scope.scope);if(previous?.root===scope.root){schedule();return;}
    previous?.dispose();scopes.set(scope.scope,scope);
    const win=scope.root.ownerDocument.defaultView,observer=new MutationObserver(schedule);
    bind(scope.root.ownerDocument,scope.frame);
    observer.observe(scope.root,{childList:true,subtree:true,characterData:true});win.addEventListener('scroll',schedule,true);win.addEventListener('resize',schedule);
    scope.dispose=()=>{observer.disconnect();win.removeEventListener('scroll',schedule,true);win.removeEventListener('resize',schedule);};schedule();
  }
  function replay(){marks=pending.reduce((value,op)=>op.apply(value),confirmed);schedule();}
  async function drain(){
    if(busy)return;busy=true;
    try{while(pending.length&&!destroyed){
      const op=pending[0];let ok=false;
      try{const result=await api(op.path,op.body);if(!Array.isArray(result?.marks))throw Error(labels.error);confirmed=result.marks;ok=true;}
      catch(e){if(!destroyed)onError(e.message);}
      pending.shift();++revision;if(!destroyed)replay();op.resolve(ok);
    }}finally{busy=false;if(reloadWanted&&!destroyed){reloadWanted=false;reload().catch(e=>onError(e.message));}}
  }
  function mutate(path,body,apply){
    if(destroyed)return Promise.resolve(false);++revision;
    const result=new Promise(resolve=>pending.push({path,body,apply,resolve}));replay();void drain();return result;
  }
  window.addEventListener('scroll',schedule,true);window.addEventListener('resize',schedule);
  const viewport=new ResizeObserver(schedule);viewport.observe(document.getElementById('viewerContainer'));
  const pageObserver=new MutationObserver(()=>{
    for(const root of document.querySelectorAll('.page[data-page-number] .textLayer'))register({scope:'pdf:'+root.closest('.page').dataset.pageNumber,root});
    schedule();
  });pageObserver.observe(document.getElementById('viewer'),{childList:true,subtree:true});
  const reload=async()=>{if(destroyed)return;if(pending.length){reloadWanted=true;return;}const seq=++revision,result=await api('/api/reader/annotations?id='+encodeURIComponent(id));if(seq===revision&&!pending.length&&!destroyed){if(!Array.isArray(result?.marks))throw Error(labels.error);confirmed=result.marks;replay();}};
  reload().catch(e=>onError(e.message));
  return {register,reload,all:()=>marks,find:anchor=>marks.find(m=>JSON.stringify(m.anchor)===JSON.stringify(anchor)||m.anchor.scope===anchor.scope&&m.anchor.start===anchor.start&&m.anchor.end===anchor.end&&m.anchor.quote===anchor.quote),
    save:(anchor,color,note='')=>mutate('/api/reader/annotations',{id,anchor,color,note},value=>[...value.filter(m=>m.anchor.scope!==anchor.scope||m.anchor.start!==anchor.start||m.anchor.end!==anchor.end),{anchor,color,note}]),
    remove:mark_id=>mutate('/api/reader/annotations/remove',{id,mark_id},value=>value.filter(m=>m.id!==mark_id)),
    destroy(){destroyed=true;for(const op of pending)op.resolve(false);pending.length=0;pageObserver.disconnect();viewport.disconnect();for(const s of scopes.values())s.dispose();for(const dispose of [...documents.values()])dispose();window.removeEventListener('scroll',schedule,true);window.removeEventListener('resize',schedule);layer.remove();}
  };
}
