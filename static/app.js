// Shared browser primitives. No feature state or duplicate settings live here.
(()=>{
  function text(catalog,key,values={}){
    const template=catalog?.[key];
    if(typeof template!=='string')throw Error('Missing UI copy: '+key);
    return template.replace(/\{(\w+)\}/g,(match,name)=>Object.hasOwn(values,name)?String(values[name]):match);
  }
  function bind(root,catalog){
    for(const node of root.querySelectorAll('[data-copy]'))node.textContent=text(catalog,node.dataset.copy);
    for(const attr of ['title','aria-label','placeholder','alt']){
      for(const node of root.querySelectorAll('[data-copy-'+attr+']'))node.setAttribute(attr,text(catalog,node.getAttribute('data-copy-'+attr)));
    }
    for(const node of root.querySelectorAll('[data-icon],[data-dialog-close]'))icon(node,node.dataset.icon||'close');
  }
  const icons={
    translate:'M3 5h12M9 3v2M5 5c0 6 6 10 10 10M13 5c0 6-5 10-10 12M14 21l4-10 4 10M15.5 18h5',copy:'M8 8h12v13H8ZM16 4V2H3v15h2',
    highlight:'m5 15 8-8 5 5-8 8H5Zm6-6 5 5M3 22h12M14 6l2-2 5 5-2 2',note:'M12 4H4v16h16v-8M10 14l1-4 9-9 3 3-9 9Z',
    grid:'M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z',toc:'M8 6h13M8 12h13M8 18h13M3 6h1M3 12h1M3 18h1',download:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',refresh:'M20 7a8 8 0 1 0 1 8M20 3v5h-5',
    fullscreen:'M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6',restore:'M9 3v6H3M15 3v6h6M21 15h-6v6M3 15h6v6',type:'m2 19 5-14 5 14M4 14h6M15 10h5v9M20 14h-3a2.5 2.5 0 0 0 0 5h3',
    previous:'m14 6-6 6 6 6',next:'m10 6 6 6-6 6',close:'m6 6 12 12M6 18 18 6',
    library:'M3 4c4-1 7 0 9 2 2-2 5-3 9-2v15c-4-1-7 0-9 2-2-2-5-3-9-2ZM12 6v15',bookmark:'M6 3h12v18l-6-4-6 4Z',undo:'m9 7-5 5 5 5M4 12h10a6 6 0 0 1 6 6',notes:'M5 3h14v18H5ZM8 7h8M8 11h8M8 15h5',settings:'M4 6h16M4 12h16M4 18h16M9 4v4M15 10v4M8 16v4',
    cards:'M4 8h13v12H4ZM8 4h12v12M8 11h5M8 15h3',plus:'M12 5v14M5 12h14',minus:'M5 12h14',folder:'M3 6h6l2 2h10v11H3Z',sort:'M4 7h10M4 12h7M4 17h4M17 6v12m-3-3 3 3 3-3',speaker:'M4 10v4h4l5 4V6l-5 4ZM16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11',check:'m5 12 5 5 9-10',phone:'M7 2h10v20H7ZM11 18h2',trash:'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6',upload:'M12 21V9m-5 5 5-5 5 5M4 8V3h16v5'
  };
  function icon(node,name,label){
    if(!Object.hasOwn(icons,name))throw Error('Unknown UI icon: '+name);
    if(node.dataset.icon!==name||!node.querySelector('.ui-icon')){const doc=node.ownerDocument,svg=doc.createElementNS('http://www.w3.org/2000/svg','svg'),path=doc.createElementNS(svg.namespaceURI,'path');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('class','ui-icon');svg.setAttribute('aria-hidden','true');svg.setAttribute('focusable','false');path.setAttribute('d',icons[name]);svg.append(path);node.replaceChildren(svg);node.dataset.icon=name;}
    node.classList.add('icon-button');if(label!==undefined){node.setAttribute('aria-label',label);node.title=label;}return node;
  }
  async function request(path,body,error,options={}){
    const headers={'Content-Type':'application/json'};if(options.revision)headers['If-Match']=options.revision;
    const init=body===undefined?{}:{method:'POST',headers,body:JSON.stringify(body),...(options.keepalive?{keepalive:true}:{})};
    if(options.signal)init.signal=options.signal;
    const response=await fetch(path,init);
    let data;
    try{data=await response.json();}catch{throw Error((typeof error==='function'?error():error)||'HTTP '+response.status);}
    if(!response.ok)throw Error(data.error||(typeof error==='function'?error():error)||'HTTP '+response.status);
    if(data===null){console.warn('Empty API response');throw Error((typeof error==='function'?error():error)||'Empty API response');}
    return data;
  }
  const message=(key,values)=>text(window.BookBridgeUI,key,values),locale=()=>message('locale');
  // One formatter each for dates, plain numbers and byte sizes; the locale is ui.copy.locale.
  const date=(seconds,options={dateStyle:'short',timeStyle:'medium'})=>new Intl.DateTimeFormat(locale(),options).format(seconds*1000);
  const number=value=>value.toLocaleString(locale());
  const size=bytes=>{const step=Math.min(Math.floor(Math.log2(Math.max(bytes,1))/10),3);return new Intl.NumberFormat(locale(),{style:'unit',unit:['byte','kilobyte','megabyte','gigabyte'][step],maximumFractionDigits:step>2?2:1}).format(bytes/1024**step);};
  // The one dialog frame: dialog > .dialog-head (h2 + [data-dialog-close]) + .dialog-content. Callers only fill it.
  let dialogs=0;
  function dialog({title='',className='',id}={}){
    const make=(tag,cls)=>{const n=document.createElement(tag);if(cls)n.className=cls;return n;},frame=make('dialog',className),head=make('div','dialog-head'),heading=make('h2'),content=make('div','dialog-content'),close=make('button');
    if(id)frame.id=id;heading.id='dialog-title-'+ ++dialogs;heading.textContent=title;frame.setAttribute('aria-labelledby',heading.id);
    close.type='button';close.setAttribute('data-dialog-close','');close.onclick=()=>frame.close();icon(close,'close',message('close'));
    head.append(heading,close);frame.append(head,content);return {dialog:frame,head,heading,content,close};
  }
  let preferencesPromise;
  const preferences=()=>preferencesPromise||(preferencesPromise=request('/api/reader/preferences').catch(e=>{preferencesPromise=null;throw e;}));
  let sheets;
  const updateSheets=config=>{sheets=config;document.dispatchEvent(new CustomEvent(events.sheets,{detail:config}));};
  const updateStyles=(paths,version)=>{for(const path of paths){const link=document.querySelector('link[rel="stylesheet"][href^="'+path+'"]');if(link)link.href=path+'?v='+encodeURIComponent(version);}};
  const forms=new WeakMap();
  function applyFields(root,rules){
    let form=forms.get(root);
    if(!form){form={};forms.set(root,form);root.addEventListener('input',()=>applyFields(root,form.rules));}
    form.rules=rules;
    for(const [id,rule] of Object.entries(rules)){
      const field=root.getElementById(id);if(!field)continue;
      const reference=rule.max_field?root.getElementById(rule.max_field)?.valueAsNumber:NaN;
      field.min=rule.minimum;field.max=Number.isFinite(reference)?Math.min(rule.maximum,reference):rule.maximum;field.step=rule.step;
    }
  }
  // Shared internal protocol identifiers; payload validation stays at each boundary.
  const events=Object.freeze({annotations:'bookbridge:annotations-changed',sheets:'bookbridge:sheets-config',theme:'bookbridge:theme',position:'bookbridge:position',host:'bookbridge:host',progress:'bookbridge:progress',selection:'bookbridge:selection',annotationActivate:'bookbridge:annotation-activate',contentReady:'bookbridge:content-ready',contentStyle:'bookbridge:content-style',documentReady:'bookbridge:document-ready',location:'bookbridge:location',navigate:'bookbridge:navigate',selectionLocal:'bookbridge:selection-local',appearance:'bookbridge:appearance'});
  window.BookBridge={events,text,bind,icon,request,preferences,applyFields,updateSheets,updateStyles,currentSheets:()=>sheets,message,dialog,date,number,size};
})();
