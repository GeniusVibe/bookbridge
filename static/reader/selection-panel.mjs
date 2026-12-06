// Host-side UI of the selection addon. One dialog, one request, shared provider settings.
export function createSelectionPanel({request, getConfig, document=globalThis.document, clipboard=globalThis.navigator?.clipboard}) {
  const el=(tag,cls)=>Object.assign(document.createElement(tag),{className:cls||''});
  const {dialog,heading:title,content:body}=document.defaultView.BookBridge.dialog({className:'selection-panel'}), model=el('p','model');
  const direction=el('p','direction'), source=el('p','source'), result=el('textarea');
  const status=el('p','status'), actions=el('div','actions'), translate=el('button','primary'), copy=el('button');
  for(const b of [translate,copy])b.type='button';
  source.dir=result.dir='auto'; result.readOnly=true;
  status.setAttribute('role','status'); status.setAttribute('aria-live','polite');
  actions.append(translate,copy);
  body.append(model,direction,source,result,status,actions);
  let current=null,pending=null,previousFocus=null,destroyed=false;
  const live=item=>!destroyed&&dialog.open&&current?.key===item.key;
  const busy=()=>{translate.disabled=!!pending;copy.disabled=!!pending||!result.value;dialog.setAttribute('aria-busy',String(!!pending));};
  async function run(){
    if(pending||!current||destroyed||!dialog.open)return;
    const item=current,{cfg,text}=item,L=cfg.labels;
    if(!getConfig().enabled){close();return;}
    pending=item;result.value='';status.textContent=L.panel_busy;busy();
    try{
      const response=await request({text,provider:cfg.provider,model:cfg.model,source:cfg.source,target:cfg.target});
      if(!live(item))return;
      if(typeof response?.translation!=='string'||!response.translation.trim())throw Error(L.panel_empty);
      result.value=response.translation;
      model.textContent=response.model||cfg.providerLabel;
      status.textContent=response.warnings?.length?L.panel_warning:'';
    }catch(error){if(live(item))status.textContent=L.panel_error+': '+(error?.message||L.panel_empty);}
    finally{
      pending=null;
      if(!destroyed){busy();if(dialog.open&&current?.key!==item.key)status.textContent=current.cfg.labels.panel_ready;}
    }
  }
  function open(text){
    if(destroyed)return false;
    const cfg=getConfig(),L=cfg?.labels;
    if(!cfg?.enabled||!Number.isInteger(cfg.limit)||typeof text!=='string'||!text.trim()||text.length>cfg.limit)return false;
    if(!L||['panel_title','panel_source','panel_result','panel_translate','panel_copy','panel_busy','panel_waiting','panel_empty','panel_error','panel_copied','panel_copy_error','panel_warning','panel_ready'].some(k=>!L[k]))throw Error('Invalid selection panel labels');
    current={text,cfg:{...cfg,labels:{...L}},key:JSON.stringify([text,cfg.provider,cfg.model,cfg.source,cfg.target,cfg.documentId])};
    title.textContent=L.panel_title;
    translate.textContent=L.panel_translate;copy.textContent=L.panel_copy;
    source.textContent=text;source.setAttribute('aria-label',L.panel_source);result.setAttribute('aria-label',L.panel_result);
    result.value='';model.textContent=cfg.model||cfg.providerLabel;direction.textContent=cfg.source+' → '+cfg.target;
    if(!dialog.isConnected)document.body.append(dialog);
    if(!dialog.open){previousFocus=document.activeElement;dialog.showModal();}
    status.textContent=pending?(pending.key===current.key?L.panel_busy:L.panel_waiting):'';
    busy();if(!pending)void run();return true;
  }
  function close(){if(dialog.open)dialog.close();}
  translate.onclick=()=>void run();
  copy.onclick=async()=>{
    if(!result.value)return;
    const item=current,value=result.value;
    try{await clipboard.writeText(value);if(live(item))status.textContent=item.cfg.labels.panel_copied;}
    catch{if(live(item)){result.focus();result.select();status.textContent=item.cfg.labels.panel_copy_error;}}
  };
  dialog.addEventListener('close',()=>{if(!dialog.open&&previousFocus?.isConnected)previousFocus.focus();});
  return {open,close,destroy(){destroyed=true;close();dialog.remove();}};
}
