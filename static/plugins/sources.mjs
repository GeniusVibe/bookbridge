// Library switcher, folder picker and book finder. Logic lives on the server; here only dialogs from config.sources.
const SCOPE_KEY='bookbridge.library.scope',ALL='all',UPLOADED='uploaded';
export function install(ctx){
  const slot=ctx.slot('library-actions'),shelf=slot?.closest('.history'),toolbar=slot?.closest('.library-toolbar');if(!toolbar)return;
  const doc=slot.ownerDocument,win=doc.defaultView,{api,node,toast}=ctx,cfg=()=>ctx.config().sources;
  const say=(key,values)=>win.BookBridge.text(cfg().labels,key,values),all=()=>win.BookBridge.message('all_books');
  const css=doc.createElement('link');css.rel='stylesheet';css.href='/plugins/sources.css';doc.head.append(css);
  let dialog,heading,views,foot,list,status,timer,seenChanges,wasRunning=false,form={},found,drawn,confirming=false,picker={path:''},menu,menuRows,empty=false,map={},gone=new Set(),total=0,last={connections:[]};
  let scope=remembered();

  function remembered(){try{return win.localStorage.getItem(SCOPE_KEY)||ALL;}catch{return ALL;}}
  function remember(){try{win.localStorage.setItem(SCOPE_KEY,scope);}catch{}}  // per device: a private window simply starts from all books
  const act=(label,run,cls='secondary')=>{const b=node('button',label,cls);b.type='button';b.onclick=async()=>{b.disabled=true;try{await run();}catch(e){toast(e.message);}finally{b.disabled=false;}};return b;};

  // --- The switcher: which part of the library is on the shelf -----------------------------------
  const switcher=node('button',undefined,'sources-switcher'),current=node('span',all());switcher.type='button';switcher.setAttribute('aria-haspopup','dialog');switcher.append(current);toolbar.prepend(switcher);
  const shelves=()=>[[ALL,all(),total],[UPLOADED,say('scope_uploaded'),total-Object.keys(map).length],...last.connections.map(c=>[c.id,c.label,Object.values(map).filter(v=>v.includes(c.id)).length])];
  function narrow(){
    const row=shelves().find(r=>r[0]===scope);if(!row){scope=ALL;remember();}
    const held=scope===ALL?()=>true:scope===UPLOADED?b=>!map[b.id]:b=>!!map[b.id]?.includes(scope);
    shelf.libraryScope=scope===ALL&&!gone.size?null:{key:scope+JSON.stringify(map)+[...gone],test:b=>!gone.has(b.id)&&held(b)};
    current.textContent=row?row[1]:all();switcher.setAttribute('aria-label',say('scope')+': '+current.textContent);
  }
  async function shelfMap(){const data=await api('/api/sources/books');map=data.books;total=data.total;gone=new Set(data.missing);}
  async function sync(){await shelfMap();narrow();await ctx.refreshLibrary();}
  function choose(id){scope=id;remember();narrow();menu?.close();return ctx.refreshLibrary();}
  function drawMenu(){
    menuRows.replaceChildren(...shelves().map(([id,label,count])=>{const b=act('',()=>choose(id),'sources-row');b.setAttribute('aria-current',String(id===scope));b.append(node('span',label),node('span',String(count),'value'));return b;}));
  }
  function buildMenu(){
    const frame=ctx.dialog({title:say('scope'),className:'sources-menu'}),more=node('div',undefined,'group');menu=frame.dialog;menuRows=node('div',undefined,'group');
    const go=view=>async()=>{menu.close();await show(view);};
    more.append(act(say('open_folder'),go('open'),''),act(say('find_books'),go('find'),''),act(say('manage'),go('manage'),''));
    frame.content.append(menuRows,more);doc.body.append(menu);
  }
  switcher.onclick=async()=>{
    if(!menu)buildMenu();const r=switcher.getBoundingClientRect();menu.style.setProperty('--sources-menu-top',r.bottom+'px');menu.style.setProperty('--sources-menu-left',r.left+'px');
    drawMenu();if(!menu.open)menu.showModal();try{await shelfMap();drawMenu();}catch(e){toast(e.message);}
  };

  // --- First run ---------------------------------------------------------------------------------
  const welcome=node('section',undefined,'sources-welcome'),firstSteps=node('div',undefined,'sources-steps'),progress=node('p','','hint');welcome.hidden=true;progress.setAttribute('role','status');
  firstSteps.append(act(say('welcome_open'),()=>show('open'),'primary'),act(say('welcome_find'),()=>show('find')),act(say('welcome_upload'),()=>doc.getElementById('libraryAdd').click()));
  welcome.append(node('h3',say('welcome_title')),firstSteps,progress);doc.getElementById('libraryList').before(welcome);
  function drawWelcome(){welcome.hidden=!empty;firstSteps.hidden=!!last.running;progress.textContent=last.running?say('running',{done:last.progress?.done??0,total:last.progress?.total??0}):'';}
  shelf.addEventListener('library-rendered',e=>{const {total:books,query,trash}=e.detail;empty=!books&&!query&&!trash;drawWelcome();});

  // --- Connections: status and manual form --------------------------------------------------------
  function line(row){
    const s=row.status,facts=[];
    if(s.books!==undefined)facts.push(say('status_books',{count:s.books}));
    facts.push(s.scanned?say('status_scanned',{time:win.BookBridge.date(s.scanned)}):say('status_never'));
    if(s.missing?.length)facts.push(say('status_missing',{count:s.missing.length}));
    if(s.failed_total)facts.push(say('status_failed',{count:s.failed_total}));
    if(s.partial)facts.push(say('status_partial'));
    return facts.join(' · ');
  }
  function details(title,rows,text){
    const box=node('details',undefined,'sources-details');box.append(node('summary',title));
    const ul=node('ul');for(const row of rows)ul.append(node('li',text(row)));box.append(ul);return box;
  }
  function item(row){
    const li=node('li',undefined,'sources-item'),head=node('div',undefined,'sources-head');
    head.append(node('strong',row.label),node('span',row.kind,'hint'));
    li.append(head,node('p',line(row),'hint'));
    if(row.status.error)li.append(node('p',row.status.error,'sources-error'));
    if(row.status.missing?.length)li.append(details(say('status_missing',{count:row.status.missing.length}),row.status.missing,m=>m.name));
    if(row.status.failed?.length)li.append(details(say('status_failed',{count:row.status.failed_total}),row.status.failed,f=>f.path+': '+f.error));
    const actions=node('div',undefined,'sources-actions');
    const ask=act(say('disconnect'),async()=>{
      const note=node('p',say('disconnect_confirm'),'hint'),yes=act(say('disconnect'),async()=>{const data=await api('/api/sources/remove',{id:row.id});confirming=false;apply(data);},'primary'),no=act(say('cancel'),async()=>{confirming=false;drawn=null;render(last);});
      confirming=true;actions.replaceChildren(yes,no);actions.before(note);
    },'quiet');
    actions.append(
      act(say('refresh'),async()=>apply(await api('/api/sources/scan',{id:row.id}))),
      act(say('check'),async()=>{const r=await api('/api/sources/check',{id:row.id});toast(say('check_ok',{count:r.files}));}),
      ask);
    li.append(actions);return li;
  }
  function render(data){
    last=data;drawWelcome();if(!dialog)return;
    status.textContent=data.running?say('running',{done:data.progress?.done??0,total:data.progress?.total??0}):'';
    const key=JSON.stringify(data.connections);if(confirming||key===drawn)return;drawn=key;  // polling must not close a question or open details
    list.replaceChildren(...data.connections.map(item));
    if(!data.connections.length)list.append(node('li',say('empty'),'hint'));
  }
  function apply(data){
    render(data);const first=seenChanges===undefined,finished=wasRunning&&!data.running,changed=!first&&data.changes!==seenChanges,lost=!shelves().some(r=>r[0]===scope);
    seenChanges=data.changes;wasRunning=data.running;
    if(first||finished||changed||lost)sync().catch(e=>toast(e.message));
    schedule(data.running?cfg().ui_poll_ms:cfg().idle_poll_ms);
  }
  function schedule(ms){win.clearTimeout(timer);timer=win.setTimeout(()=>api('/api/sources/state').then(apply).catch(()=>schedule(cfg().idle_poll_ms)),ms);}

  function control(row){
    const box=node('label',undefined,'field');box.append(node('span',row.label));let input;
    if(row.type==='select'){input=node('select');for(const o of row.options){const option=node('option',o.label);option.value=o.id;input.append(option);}}
    else if(row.type==='textarea')input=node('textarea');
    else{input=node('input');input.type=row.secret?'password':row.type==='number'?'number':'text';}
    input.name=row.id;input.required=!!row.required;input.autocomplete='off';
    if(row.placeholder)input.placeholder=row.placeholder;
    if(row.default!==undefined)input.value=String(row.default);
    box.append(input);if(row.help)box.append(node('small',row.help,'hint'));
    return box;
  }
  function draw(type){
    const schema=cfg().adapters.find(a=>a.id===type);form.type=type;form.hint.textContent=schema.hint;
    form.fields.replaceChildren(...schema.fields.map(control));form.result.textContent='';form.result.classList.remove('sources-error');
  }
  const values=()=>({type:form.type,fields:Object.fromEntries([...form.fields.querySelectorAll('[name]')].map(i=>[i.name,i.value]))});
  const result=(text,bad=false)=>{form.result.textContent=text;form.result.classList.toggle('sources-error',bad);};
  async function submit(path,done){try{result(say('wait'));done(await api(path,values()));}catch(e){result(e.message,true);}}
  function clearSecrets(){for(const input of form.fields.querySelectorAll('[name]'))if(input.type==='password'||input.tagName==='TEXTAREA')input.value='';}

  function adder(){
    const box=node('section',undefined,'sources-section');
    const label=node('label',undefined,'field'),select=node('select');label.append(node('span',say('type')),select);
    for(const a of cfg().adapters){const option=node('option',a.label);option.value=a.id;select.append(option);}
    form={hint:node('p','','hint'),fields:node('div',undefined,'sources-fields'),result:node('p','','hint')};form.result.setAttribute('role','status');
    select.onchange=()=>draw(select.value);
    const actions=node('div',undefined,'sources-actions');
    actions.append(
      act(say('check'),()=>submit('/api/sources/check',r=>{result(say('check_ok',{count:r.files})+(r.host_key?' '+say('host_key',{key:r.host_key}):''));})),
      act(say('connect'),()=>submit('/api/sources/add',r=>{clearSecrets();draw(form.type);result(say('added'));apply(r);}),'primary'));
    box.append(label,form.hint,form.fields,actions,form.result);draw(select.value);return box;
  }

  // --- Open a folder without typing a path --------------------------------------------------------
  function opener(){
    const box=node('section'),crumbs=node('nav',undefined,'sources-crumbs'),rows=node('div',undefined,'group'),note=node('p','','hint'),here=node('p','','hint sources-here'),other=node('details',undefined,'sources-details');
    crumbs.setAttribute('aria-label',say('open_title'));here.setAttribute('role','status');other.append(node('summary',say('other_ways')),adder());box.append(crumbs,rows,note,other);
    async function open(){
      const r=await api('/api/sources/add',{type:'folder',fields:{path:picker.path}});dialog.close();apply(r);await choose(r.connections.at(-1).id);
    }
    const pick=act(say('browse_open'),()=>open().catch(e=>{here.textContent=e.message;here.classList.add('sources-error');}),'primary');pick.hidden=true;foot.append(here,pick);
    function drawFolder(v){
      picker=v;here.classList.remove('sources-error');here.textContent=v.path?(v.connected?say('connected'):say('browse_here',{count:v.books})):say('browse_pick');pick.hidden=!v.path||v.connected;
      crumbs.replaceChildren(...[{name:say('browse_root'),path:''},...v.crumbs].map(c=>act(c.name,()=>go(c.path),'quiet')));crumbs.scrollLeft=crumbs.scrollWidth;
      rows.replaceChildren(...v.folders.map(f=>{const b=act('',()=>go(f.path),'nav-row');b.append(node('span',f.name),node('span',f.books?String(f.books):'','value'));return b;}));
      note.textContent=v.more?say('browse_more',{count:v.folders.length}):v.folders.length?'':say('browse_empty');
    }
    async function go(path){pick.hidden=true;try{drawFolder(await api('/api/sources/browse',path?{path}:{}));}catch(e){here.textContent=e.message;here.classList.add('sources-error');}}
    box.go=go;return box;
  }

  // --- Find books on this device ------------------------------------------------------------------
  function seeker(){
    const box=node('section'),search=node('form',undefined,'sources-search'),input=node('input'),files=node('ul',undefined,'sources-list'),note=node('p','','hint'),hint=node('p','','hint');
    note.setAttribute('role','status');hint.setAttribute('role','status');input.type='search';input.placeholder=say('find_name_hint');input.setAttribute('aria-label',say('find_name_title'));input.autocomplete='off';
    const submitButton=node('button',say('find_name'),'secondary');submitButton.type='submit';search.append(input,submitButton);found=node('ul',undefined,'sources-list');
    function fileRow(f){
      const li=node('li',undefined,'sources-item'),actions=node('div',undefined,'sources-actions'),add=act(say('add_file'),async()=>{
        const r=await api('/api/sources/add-file',{path:f.path});await ctx.refreshLibrary();
        if(r.duplicate){dialog.close();toast(say('file_known',{name:f.name}));return ctx.openBook(r.book);}
        actions.replaceChildren(node('span',say('file_added'),'hint'),act(say('open_book'),async()=>{dialog.close();await ctx.openBook(r.book);}));
      });
      actions.append(add);li.append(node('strong',f.name),node('p',f.folder,'hint'),actions);return li;
    }
    search.onsubmit=async e=>{
      e.preventDefault();const query=input.value.trim();if(!query)return;submitButton.disabled=true;note.classList.remove('sources-error');note.textContent=say('searching');files.replaceChildren();
      try{const r=await api('/api/sources/find',{query});files.replaceChildren(...r.files.map(fileRow));note.textContent=!r.total?say('find_files_empty'):r.total>r.files.length?say('find_files_more',{shown:r.files.length,total:r.total}):'';}
      catch(error){note.textContent=error.message;note.classList.add('sources-error');}finally{submitButton.disabled=false;}
    };
    box.seek=async()=>{
      hint.textContent=say('searching');found.replaceChildren();
      try{
        const {folders}=await api('/api/sources/discover',{});hint.textContent=folders.length?say('find_hint'):say('find_empty');
        found.replaceChildren(...folders.map(f=>{
          const li=node('li',undefined,'sources-item'),actions=node('div',undefined,'sources-actions'),done=()=>actions.replaceChildren(node('span',say('connected'),'hint'));li.append(node('strong',f.path.split(/[\\/]/).filter(Boolean).pop()||f.path),node('p',f.path,'hint'),node('p',say('found',{count:f.count,formats:Object.keys(f.formats).join(', ')}),'hint'),actions);
          if(f.connected)done();else actions.append(act(say('connect'),async()=>{apply(await api('/api/sources/add',{type:'folder',fields:{path:f.path}}));done();}));
          return li;
        }));
      }catch(e){hint.textContent=e.message;}
    };
    const names=node('section',undefined,'sources-section'),places=node('section',undefined,'sources-section');
    names.append(node('h3',say('find_name_title')),search,note,files);places.append(node('h3',say('find_title')),hint,found);box.append(names,places);return box;
  }

  function build(){
    const frame=ctx.dialog({title:say('title'),className:'sources-dialog'}),manage=node('section');({dialog,heading}=frame);foot=node('footer',undefined,'sources-foot');
    status=node('p','','hint');status.setAttribute('role','status');list=node('ul',undefined,'sources-list');
    manage.append(status,list,act(say('refresh_all'),async()=>apply(await api('/api/sources/scan',{}))));
    views={open:opener(),find:seeker(),manage};frame.content.append(...Object.values(views));dialog.append(foot);doc.body.append(dialog);
  }
  async function show(view){
    if(!dialog)build();heading.textContent={open:say('open_title'),find:say('find_books_title'),manage:say('title')}[view];foot.hidden=view!=='open';
    for(const [name,box] of Object.entries(views))box.hidden=name!==view;
    if(!dialog.open)dialog.showModal();
    if(view==='open')await views.open.go(picker?.path||'');
    if(view==='find')await views.find.seek();
    if(view==='manage'){drawn=null;apply(await api('/api/sources/state'));}
  }
  api('/api/sources/state').then(apply).catch(()=>schedule(cfg().idle_poll_ms));
}
