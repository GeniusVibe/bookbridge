// Архив библиотеки: кнопка «Архив» с меню в панели библиотеки и диалог (на телефоне его делает нижней панелью общий sheets.mjs).
const ROUTE='/api/library_archive/';
export function install(ctx){
  const {node,icon,api}=ctx,A=ctx.config().library_archive,L=A.labels,slot=ctx.slot('library-actions');
  if(!slot)throw Error(L.no_slot);
  const doc=slot.ownerDocument,win=doc.defaultView,fmt=(text,values)=>text.replace(/\{(\w+)\}/g,(m,key)=>key in values?String(values[key]):m);
  const mb=n=>win.BookBridge.size(n),sleep=ms=>new Promise(done=>win.setTimeout(done,ms));
  if(!doc.getElementById('libraryArchiveStyle')){const link=node('link');link.id='libraryArchiveStyle';link.rel='stylesheet';link.href='/plugins/library-archive.css';doc.head.append(link);}
  const button=(text,cls,run)=>{const b=node('button',text,cls);b.type='button';if(run)b.onclick=run;return b;};

  // Длинная операция идёт на сервере; здесь только опрос состояния.
  async function watch(out){
    for(;;){
      const s=await api(ROUTE+'status');
      if(s.state==='running'){out.textContent=s.total?fmt(L.progress,{done:s.done,total:s.total,title:s.message}):L.running;await sleep(A.poll_ms);continue;}
      if(s.state==='error')throw Error(s.error);
      return s.result;
    }
  }
  async function run(locks,out,work,format){
    for(const c of locks)c.disabled=true;
    out.className='hint archive-result';out.textContent=L.running;
    try{out.textContent=format(await work());}catch(error){out.className='notice error archive-result';out.textContent=error.message;}
    finally{for(const c of locks)c.disabled=false;}
  }
  const summary=r=>[fmt(L.import_done,r),r.invalid_marks?fmt(L.import_invalid,r):'',r.skipped_count?fmt(L.import_skipped,{count:r.skipped_count}):'',...(r.skipped||[]).map(s=>s.title+': '+s.reason)].filter(Boolean).join('\n');

  const panels={
    async export(){
      const box=node('div',undefined,'archive-panel'),state={kind:A.kinds[0].id,id:''},fieldset=node('fieldset'),pick=node('label',undefined,'field'),select=node('select'),link=node('a',L.download,'download');
      fieldset.append(node('legend',L.kind));
      const sync=()=>{link.href=ROUTE+'export?kind='+encodeURIComponent(state.kind)+(state.id?'&id='+encodeURIComponent(state.id):'');};
      for(const kind of A.kinds){
        const row=node('label',undefined,'archive-choice'),input=node('input'),text=node('span');
        input.type='radio';input.name='archiveKind';input.value=kind.id;input.checked=kind.id===state.kind;input.onchange=()=>{state.kind=kind.id;sync();};
        text.append(node('b',kind.label),node('small',kind.hint,'hint'));row.append(input,text);fieldset.append(row);
      }
      const all=node('option',L.scope_library);all.value='';select.append(all);select.onchange=()=>{state.id=select.value;sync();};pick.append(node('span',L.scope),select);
      sync();box.append(fieldset,pick,node('p',fmt(L.limits_hint,{member:mb(A.limits.max_member_bytes),total:mb(A.limits.max_total_bytes)}),'hint'),link);
      for(const book of (await api('/api/library')).books){const option=node('option',book.title+(book.author?' — '+book.author:''));option.value=book.id;select.append(option);}
      return box;
    },
    async import(){
      const box=node('div',undefined,'archive-panel'),input=node('input'),go=button(L.import_start,'primary'),out=node('p',undefined,'hint archive-result'),pick=node('label',undefined,'field');
      let checked='';
      input.type='file';input.accept='.zip,application/zip';go.disabled=true;out.setAttribute('role','status');pick.append(node('span',L.import_file),input);
      input.onchange=()=>{go.disabled=!input.files.length;out.className='hint archive-result';out.textContent='';};
      go.onclick=()=>run([go,input],out,async()=>{
        const file=input.files[0];
        if(file.size>A.max_upload_bytes)throw Error(fmt(L.import_too_large,{limit:mb(A.max_upload_bytes)}));
        const response=await win.fetch(ROUTE+'import',{method:'POST',headers:{'Content-Type':'application/zip'},body:file}),data=await response.json().catch(()=>({}));
        if(!response.ok)throw Error(data.error||L.error);
        checked=data.summary?fmt(L.import_checked,data.summary):'';
        return watch(out);
      },result=>{ctx.refreshLibrary();return [checked,summary(result)].filter(Boolean).join('\n');});
      box.append(node('p',L.import_hint,'hint'),pick,go,out);return box;
    },
    async backup(){
      const box=node('div',undefined,'archive-panel'),now=button(L.backup_now,'primary'),out=node('p',undefined,'hint archive-result'),list=node('ul',undefined,'archive-list'),B=A.backup;
      out.setAttribute('role','status');
      async function refresh(){
        const data=await api(ROUTE+'state');list.replaceChildren();
        if(!data.backups.length)list.append(node('li',L.backup_none,'hint'));
        for(const row of data.backups){
          const item=node('li'),info=node('span'),download=node('a',L.backup_download,'secondary'),restore=button(L.backup_restore,'secondary');
          info.append(node('b',row.name),node('small',win.BookBridge.date(row.created)+' · '+mb(row.size)+(row.books==null?'':' · '+fmt(L.backup_books,row)),'hint'));
          download.href=ROUTE+'backup?name='+encodeURIComponent(row.name);download.hidden=Boolean(row.error);restore.disabled=Boolean(row.error);
          restore.onclick=()=>run([now,...list.querySelectorAll('button')],out,async()=>{await api(ROUTE+'restore',{name:row.name});return watch(out);},result=>{ctx.refreshLibrary();return summary(result);});
          item.append(info,download,restore);list.append(item);
        }
      }
      now.onclick=async()=>{await run([now,...list.querySelectorAll('button')],out,async()=>{await api(ROUTE+'backup',{});return watch(out);},r=>fmt(L.backup_done,r));await refresh().catch(error=>ctx.toast(error.message));};
      box.append(node('p',B.every_days?fmt(L.backup_schedule,{days:B.every_days,keep:B.keep}):L.backup_schedule_off,'hint'),node('p',L.backup_hint,'hint'),now,out,list);
      await refresh();return box;
    }
  };

  // Окно книги: оригинал, заметки и копия с пометками — три отдельных файла. Что доступно и как файл называется, решает сервер.
  const shelf=slot.closest('.history'),sendable=row=>{try{return Boolean(win.navigator.canShare?.({files:[new win.File([''],row.name,{type:row.type})]}));}catch{return false;}};
  async function share(row,control){
    control.disabled=true;
    try{
      const response=await win.fetch(row.href);if(!response.ok)throw Error((await response.json().catch(()=>({}))).error||L.error);
      const blob=await response.blob();await win.navigator.share({files:[new win.File([blob],row.name,{type:row.type})]});
    }catch(error){if(error.name!=='AbortError')ctx.toast(error.name==='Error'?error.message:L.book_share_error);}
    finally{control.disabled=false;}
  }
  function bookRow(row){
    const line=node('div',undefined,'row'),text=node('span',L['book_'+row.id]),link=node('a',L.book_download,'download'),send=button(L.book_share,'secondary',()=>share(row,send));
    text.append(node('small',row.off||L['book_'+row.id+'_hint']));line.append(text,link,send);send.hidden=Boolean(row.off)||!sendable(row);
    if(row.off)link.setAttribute('aria-disabled','true');else{link.href=row.href;link.download=row.name;}
    return line;
  }
  async function bookDialog({detail:{book,form}}){
    const box=node('div',undefined,'stack archive-book'),group=node('div',undefined,'group');
    group.append(node('p',win.BookBridge.message('loading'),'hint'));box.append(node('h3',L.book_group),group);form.append(box);form.closest('dialog').dataset.sheetState='expanded';
    try{group.replaceChildren(...(await api(ROUTE+'book?id='+encodeURIComponent(book.id))).rows.map(bookRow));}catch(error){group.replaceChildren(node('p',error.message,'notice error'));}
  }
  shelf?.addEventListener('library-book-dialog',bookDialog);

  // Кнопка и меню.
  const wrap=node('span',undefined,'archive-menu'),toggle=icon(node('button'),'folder',L.menu_label),menu=node('div',undefined,'archive-popover'),items=[['export','download'],['import','upload'],['backup','refresh']];
  toggle.classList.remove('icon-button');toggle.classList.add('archive-toggle');toggle.type='button';toggle.append(node('span',L.menu));toggle.setAttribute('aria-haspopup','menu');toggle.setAttribute('aria-expanded','false');
  menu.setAttribute('role','menu');menu.hidden=true;
  const setMenu=open=>{menu.hidden=!open;toggle.setAttribute('aria-expanded',String(open));};
  const onDocument=event=>{if(!wrap.contains(event.target))setMenu(false);},onKey=event=>{if(event.key==='Escape'&&!menu.hidden){setMenu(false);toggle.focus();}};

  // Диалог: .dialog-head и .dialog-content, как у остальных диалогов, поэтому на телефоне это нижняя панель.
  const dialog=node('dialog',undefined,'archive-dialog'),head=node('div',undefined,'dialog-head'),title=node('h2'),close=icon(node('button',undefined,'quiet'),'close',win.BookBridge.message('close')),body=node('div',undefined,'dialog-content');
  title.id='libraryArchiveTitle';dialog.setAttribute('aria-labelledby',title.id);close.type='button';close.setAttribute('data-dialog-close','');close.onclick=()=>dialog.close();
  head.append(title,close);dialog.append(head,body);doc.body.append(dialog);
  async function open(id){
    setMenu(false);title.textContent=L['dialog_'+id];body.replaceChildren(node('p',win.BookBridge.message('loading'),'hint'));
    if(!dialog.open)dialog.showModal();
    try{body.replaceChildren(await panels[id]());}catch(error){body.replaceChildren(node('p',error.message,'notice error'));}
  }
  for(const [id,name] of items){const item=icon(node('button',undefined,'archive-item'),name);item.classList.remove('icon-button');item.type='button';item.setAttribute('role','menuitem');item.append(node('span',L[id]));item.onclick=()=>open(id);menu.append(item);}
  toggle.onclick=()=>setMenu(menu.hidden);doc.addEventListener('click',onDocument);doc.addEventListener('keydown',onKey);
  wrap.append(toggle,menu);slot.append(wrap);
  return {destroy(){doc.removeEventListener('click',onDocument);doc.removeEventListener('keydown',onKey);shelf?.removeEventListener('library-book-dialog',bookDialog);wrap.remove();dialog.remove();}};
}
