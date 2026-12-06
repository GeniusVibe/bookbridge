// tests/library_archive_dom.cjs — DOM-тесты static/plugins/library-archive.mjs (Node 22 + jsdom).
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
let JSDOM;
try{JSDOM=require('jsdom').JSDOM;}catch{JSDOM=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'..','..','..','work','ui-test-tooling','node_modules','jsdom')).JSDOM;}
const root=path.join(__dirname,'..'),config=JSON.parse(fs.readFileSync(path.join(root,'config.json'),'utf8')),A=config.library_archive;
const read=name=>fs.readFileSync(path.join(root,name),'utf8'),source=read('static/plugins/library-archive.mjs'),css=read('static/plugins/library-archive.css');
const template=read('static/'+config.plugins.builtins.find(p=>p.id==='workspace').template);
const importModule=()=>import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
const until=async(check,what)=>{for(let i=0;i<400;i++){if(check())return;await new Promise(r=>setTimeout(r,5));}assert.fail('timeout: '+what);};
const ID='a'.repeat(32);

// Настоящая разметка рабочей области (в ней есть место library-actions), общие значки из app.js и подставные запросы.
async function make({handlers={},backup,withSlot=true}={}){
  const dom=new JSDOM(template,{runScripts:'outside-only',pretendToBeVisual:true}),w=dom.window,d=w.document,log={api:[],fetch:[],toasts:[],refreshed:0};
  w.eval(read('static/app.js'));w.BookBridgeUI=JSON.parse(read('config.json')).ui.copy;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
  const cfg=structuredClone(config);cfg.library_archive.poll_ms=5;if(backup)Object.assign(cfg.library_archive.backup,backup);
  const node=(tag,text,cls)=>{const el=d.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;};
  const ctx={node,icon:(n,name,label)=>w.BookBridge.icon(n,name,label),config:()=>cfg,toast:m=>log.toasts.push(m),refreshLibrary:()=>{log.refreshed++;},
    slot:id=>withSlot?d.querySelector('[data-plugin-slot="'+id+'"]'):null,
    api:async(url,body)=>{log.api.push([url,body]);const h=handlers[url];if(!h)throw Error('no handler '+url);return typeof h==='function'?h(body):h;}};
  w.fetch=async(url,init)=>{log.fetch.push([url,init]);return handlers.fetch(url,init);};
  const {install}=await importModule();
  return {dom,w,d,log,ctx,install,cfg,open:id=>{const item=[...d.querySelectorAll('.archive-item')][['export','import','backup'].indexOf(id)];d.querySelector('.archive-toggle').click();item.click();return d.querySelector('dialog.archive-dialog');}};
}

test('the Archive button with its menu lives in the library-actions slot and closes like a menu',async()=>{
  const t=await make(),instance=t.install(t.ctx),slot=t.d.querySelector('[data-plugin-slot="library-actions"]');
  try{
    const toggle=slot.querySelector('.archive-toggle'),menu=slot.querySelector('.archive-popover');
    assert.equal(slot.querySelectorAll('.archive-toggle').length,1);
    assert.equal(toggle.textContent,A.labels.menu);assert.equal(toggle.getAttribute('aria-haspopup'),'menu');assert.equal(toggle.getAttribute('aria-expanded'),'false');assert.equal(menu.hidden,true);
    assert.ok(toggle.querySelector('svg'),'icon from shared set');
    toggle.click();assert.equal(menu.hidden,false);assert.equal(toggle.getAttribute('aria-expanded'),'true');
    assert.deepEqual([...menu.querySelectorAll('[role=menuitem]')].map(x=>x.textContent),[A.labels.export,A.labels.import,A.labels.backup]);
    t.d.dispatchEvent(new t.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));assert.equal(menu.hidden,true);
    toggle.click();t.d.body.click();assert.equal(menu.hidden,true);
    instance.destroy();assert.equal(slot.children.length,0);assert.equal(t.d.querySelector('dialog.archive-dialog'),null);
  }finally{t.w.close();}
});

test('without the slot the plugin says so instead of failing silently',async()=>{
  const t=await make({withSlot:false});
  try{assert.throws(()=>t.install(t.ctx),{message:A.labels.no_slot});}finally{t.w.close();}
});

test('export is a plain GET link built from the chosen kind and book, with no fetch',async()=>{
  const t=await make({handlers:{'/api/library':{books:[{id:ID,title:'Алиса',author:'Кэрролл'}]}}});t.install(t.ctx);
  try{
    const dialog=t.open('export');assert.equal(dialog.open,true);
    await until(()=>dialog.querySelector('select option:nth-child(2)'),'books loaded');
    assert.equal(dialog.querySelector('h2').textContent,A.labels.dialog_export);
    assert.deepEqual([...dialog.querySelectorAll('.archive-choice b')].map(x=>x.textContent),A.kinds.map(k=>k.label));
    const link=dialog.querySelector('a.download');assert.equal(link.getAttribute('href'),'/api/library_archive/export?kind=originals');
    const radios=[...dialog.querySelectorAll('input[type=radio]')];radios[1].checked=true;radios[1].dispatchEvent(new t.w.Event('change'));
    assert.equal(link.getAttribute('href'),'/api/library_archive/export?kind=marks');
    const select=dialog.querySelector('select');select.value=ID;select.dispatchEvent(new t.w.Event('change'));
    assert.equal(link.getAttribute('href'),'/api/library_archive/export?kind=marks&id='+ID);
    assert.match(dialog.textContent,/Алиса — Кэрролл/);assert.equal(t.log.fetch.length,0);
    assert.ok(!/token|csrf/i.test(link.outerHTML),'cookie session is enough');
  }finally{t.w.close();}
});

test('import sends the chosen file as a raw ZIP body, follows the server status and refreshes the library',async()=>{
  let polls=0;
  const t=await make({handlers:{
    fetch:async()=>({ok:true,json:async()=>({started:true,summary:{kind:'books_marks',books:2,files:2,marks:4}})}),
    '/api/library_archive/status':()=>++polls<3?{state:'running',done:1,total:2,message:'Алиса'}:{state:'done',result:{added:2,duplicates:1,annotations:3,bookmarks:1,invalid_marks:0,skipped_count:0,skipped:[]}}}});
  t.install(t.ctx);
  try{
    const dialog=t.open('import');await until(()=>dialog.querySelector('input[type=file]'),'panel');
    const input=dialog.querySelector('input[type=file]'),go=[...dialog.querySelectorAll('button.primary')][0],out=dialog.querySelector('.archive-result');
    assert.equal(go.disabled,true);assert.equal(input.accept.includes('zip'),true);
    const file=new t.w.File(['PK'],'библиотека.zip',{type:'application/zip'});Object.defineProperty(input,'files',{value:[file]});input.dispatchEvent(new t.w.Event('change'));
    assert.equal(go.disabled,false);go.click();
    await until(()=>/Добавлено книг: 2/.test(out.textContent),'summary');
    assert.equal(out.textContent,'Архив проверен: книг 2, файлов 2, пометок 4.\nГотово. Добавлено книг: 2, уже были: 1, новых пометок: 3, закладок: 1.','the checked archive contents stay visible beside the result');
    const [url,init]=t.log.fetch[0];assert.equal(url,'/api/library_archive/import');assert.equal(init.method,'POST');assert.equal(init.body,file);
    assert.equal(init.headers['Content-Type'],'application/zip');assert.deepEqual(Object.keys(init.headers),['Content-Type']);
    assert.equal(t.log.refreshed,1);assert.equal(go.disabled,false);assert.ok(polls>=3);
  }finally{t.w.close();}
});

test('a rejected archive shows the server message as an error and leaves the library list alone',async()=>{
  const t=await make({handlers:{fetch:async()=>({ok:false,json:async()=>({error:'Контрольная сумма не совпала: архив повреждён или изменён.'})})}});t.install(t.ctx);
  try{
    const dialog=t.open('import');await until(()=>dialog.querySelector('input[type=file]'),'panel');
    const input=dialog.querySelector('input[type=file]');Object.defineProperty(input,'files',{value:[new t.w.File(['x'],'bad.zip')]});input.dispatchEvent(new t.w.Event('change'));
    dialog.querySelector('button.primary').click();const out=dialog.querySelector('.archive-result');
    await until(()=>out.classList.contains('error'),'error');
    assert.match(out.textContent,/Контрольная сумма/);assert.equal(t.log.refreshed,0);assert.equal(dialog.querySelector('button.primary').disabled,false);
  }finally{t.w.close();}
});

test('a file above the upload limit is refused in the dialog before anything is sent',async()=>{
  const t=await make({handlers:{fetch:async()=>assert.fail('must not upload')}});t.install(t.ctx);
  try{
    const dialog=t.open('import');await until(()=>dialog.querySelector('input[type=file]'),'panel');
    const big=new t.w.File(['x'],'big.zip');Object.defineProperty(big,'size',{value:A.max_upload_bytes+1});
    const input=dialog.querySelector('input[type=file]');Object.defineProperty(input,'files',{value:[big]});input.dispatchEvent(new t.w.Event('change'));
    dialog.querySelector('button.primary').click();const out=dialog.querySelector('.archive-result');
    await until(()=>out.classList.contains('error'),'error');
    assert.match(out.textContent,/больше допустимого размера/);assert.equal(t.log.fetch.length,0);
  }finally{t.w.close();}
});

test('backup panel shows the schedule from config, creates a copy, lists copies and restores through the server',async()=>{
  const row={name:'bookbridge-backup-20261105-120000-000001.zip',size:3145728,created:1793880000,books:4,metadata_only:1};let listed=[],restored=null;
  const t=await make({backup:{every_days:7,keep:3},handlers:{
    '/api/library_archive/state':()=>({status:{state:'idle'},backups:listed,next:null}),
    '/api/library_archive/backup':()=>{listed=[row];return {started:true};},
    '/api/library_archive/restore':body=>{restored=body;return {started:true};},
    '/api/library_archive/status':()=>({state:'done',result:restored?{added:0,duplicates:4,annotations:0,bookmarks:0,invalid_marks:0,skipped_count:0,skipped:[]}:{name:row.name,books:4,metadata_only:1}})}});
  t.install(t.ctx);
  try{
    const dialog=t.open('backup');await until(()=>dialog.querySelector('.archive-list'),'panel');
    assert.equal(dialog.querySelector('h2').textContent,A.labels.dialog_backup);
    assert.match(dialog.textContent,/Автоматически раз в 7 дн\., хранится последних копий: 3\./);assert.match(dialog.textContent,/Копий пока нет\./);
    const now=[...dialog.querySelectorAll('button.primary')][0],out=dialog.querySelector('.archive-result');now.click();
    await until(()=>dialog.querySelectorAll('.archive-list li b').length===1,'listed');
    assert.match(out.textContent,/Копия создана: bookbridge-backup-20261105-120000-000001\.zip\. Книг: 4, без файла: 1\./);
    assert.equal(dialog.querySelector('.archive-list a').getAttribute('href'),'/api/library_archive/backup?name='+row.name);
    [...dialog.querySelectorAll('.archive-list button')].find(b=>b.textContent===A.labels.backup_restore).click();
    await until(()=>restored&&/Добавлено книг: 0, уже были: 4/.test(out.textContent),'restore');
    assert.deepEqual(restored,{name:row.name});assert.equal(t.log.refreshed,1);
  }finally{t.w.close();}
});

test('backup schedule text says it is off when every_days is 0',async()=>{
  const t=await make({backup:{every_days:0},handlers:{'/api/library_archive/state':{status:{state:'idle'},backups:[],next:null}}});t.install(t.ctx);
  try{const dialog=t.open('backup');await until(()=>dialog.querySelector('.archive-list'),'panel');assert.match(dialog.textContent,/Автоматические копии выключены/);}finally{t.w.close();}
});

test('the dialog uses the shared dialog structure, so sheets.mjs turns it into a bottom sheet on a phone',async()=>{
  const {installSheets}=await import('../static/sheets.mjs'),t=await make({handlers:{'/api/library':{books:[]}}});t.install(t.ctx);t.w.matchMedia=()=>({matches:true});
  const sheets=installSheets({document:t.d,config:config.ui.sheets});
  try{
    const dialog=t.open('export');await until(()=>dialog.dataset.sheet==='true','sheet');
    assert.equal(dialog.querySelectorAll('.sheet-grabber').length,1);assert.equal(dialog.querySelector(':scope > .dialog-head h2').textContent,A.labels.dialog_export);
    assert.ok(dialog.querySelector(':scope > .dialog-content'));assert.ok(dialog.querySelector('[data-dialog-close]'));assert.equal(dialog.getAttribute('aria-labelledby'),dialog.querySelector('h2').id);
  }finally{sheets.destroy();t.w.close();}
});

// Окно книги: то же событие, что шлёт library.mjs. Ответ сервера подставной, настоящий проверяет tests/test_annotated_copy.py.
const OFFER=off=>({rows:[{id:'original',href:'/api/source?id='+ID,name:'Алиса.epub',type:'application/epub+zip',off:''},
  {id:'notes',href:'/api/library_archive/notes?id='+ID,name:'Алиса (заметки).md',type:'text/markdown',off:off||''},
  {id:'copy',href:'/api/library_archive/annotated?id='+ID,name:'Алиса (с пометками).epub',type:'application/epub+zip',off:off||''}]});
const BOOK_URL='/api/library_archive/book?id='+ID;
function openBook(t){
  const dialog=t.d.createElement('dialog'),form=t.d.createElement('form');dialog.append(form);t.d.body.append(dialog);
  t.d.querySelector('.history').dispatchEvent(new t.w.CustomEvent('library-book-dialog',{detail:{book:{id:ID},form}}));
  return {dialog,form};
}
const bookRows=async t=>{const {dialog,form}=openBook(t);await until(()=>form.querySelectorAll('.group > .row').length===3,'rows');return {dialog,form,rows:[...form.querySelectorAll('.group > .row')]};};

test('the book window offers three separate files with their own names, hints and links',async()=>{
  const t=await make({handlers:{[BOOK_URL]:OFFER()}});t.install(t.ctx);
  try{
    const {dialog,form,rows}=await bookRows(t);
    assert.equal(form.querySelector('.archive-book h3').textContent,A.labels.book_group);assert.equal(dialog.dataset.sheetState,'expanded');
    assert.deepEqual(rows.map(r=>r.querySelector('small').textContent),[A.labels.book_original_hint,A.labels.book_notes_hint,A.labels.book_copy_hint]);
    assert.deepEqual(rows.map(r=>r.querySelector('span').firstChild.textContent),[A.labels.book_original,A.labels.book_notes,A.labels.book_copy]);
    assert.deepEqual(rows.map(r=>r.querySelector('a.download').getAttribute('href')),OFFER().rows.map(r=>r.href));
    assert.deepEqual(rows.map(r=>r.querySelector('a.download').download),OFFER().rows.map(r=>r.name));
    assert.ok(rows.every(r=>r.querySelector('a.download').textContent===A.labels.book_download&&!r.querySelector('a.download').hasAttribute('aria-disabled')));
    assert.ok(rows.every(r=>r.querySelector('button').hidden),'no share button where the browser cannot share files');
  }finally{t.w.close();}
});

test('without marks the notes and the copy stay visible but switched off, and the original still downloads',async()=>{
  const t=await make({handlers:{[BOOK_URL]:OFFER(A.labels.book_empty)}});t.install(t.ctx);
  try{
    const {rows:[original,...off]}=await bookRows(t);
    assert.equal(original.querySelector('a').getAttribute('href'),OFFER().rows[0].href);assert.equal(original.querySelector('a').hasAttribute('aria-disabled'),false);
    for(const row of off){const link=row.querySelector('a');assert.equal(link.getAttribute('aria-disabled'),'true');assert.equal(link.hasAttribute('href'),false);assert.equal(row.querySelector('small').textContent,A.labels.book_empty);assert.equal(row.querySelector('button').hidden,true);}
  }finally{t.w.close();}
});

test('a failed answer is shown in the book window and the plugin stops listening after destroy',async()=>{
  const t=await make({handlers:{[BOOK_URL]:()=>{throw Error('Книга не найдена.');}}}),instance=t.install(t.ctx);
  try{
    const {form}=openBook(t);await until(()=>form.querySelector('.notice.error'),'error');assert.equal(form.querySelector('.notice.error').textContent,'Книга не найдена.');
    instance.destroy();assert.equal(openBook(t).form.children.length,0);
  }finally{t.w.close();}
});

test('share sends the real file under its own name and stays quiet when the person cancels',async()=>{
  const sent=[];let answer=async()=>({ok:true,blob:async()=>new Blob(['# Заметки'])}),refuse=null;
  const t=await make({handlers:{[BOOK_URL]:OFFER(),fetch:url=>answer(url)}});
  Object.assign(t.w.navigator,{canShare:({files})=>files[0].name.endsWith('.md')||files[0].name.endsWith('.epub'),share:async data=>{if(refuse)throw refuse;sent.push(data);}});
  t.install(t.ctx);
  try{
    const {rows}=await bookRows(t),notes=rows[1].querySelector('button');assert.ok(rows.every(r=>!r.querySelector('button').hidden));assert.equal(notes.textContent,A.labels.book_share);
    notes.click();await until(()=>sent.length===1,'shared');await until(()=>!notes.disabled,'enabled again');
    assert.equal(t.log.fetch[0][0],OFFER().rows[1].href);assert.equal(sent[0].files[0].name,'Алиса (заметки).md');assert.equal(sent[0].files[0].type,'text/markdown');
    refuse=Object.assign(new Error('x'),{name:'AbortError'});notes.click();await until(()=>t.log.fetch.length===2&&!notes.disabled,'cancelled');assert.deepEqual(t.log.toasts,[]);
    refuse=Object.assign(new Error('x'),{name:'NotAllowedError'});notes.click();await until(()=>t.log.toasts.length===1,'refused');assert.deepEqual(t.log.toasts,[A.labels.book_share_error]);
    answer=async()=>({ok:false,json:async()=>({error:'Пометок нет.'})});await until(()=>!notes.disabled,'ready');notes.click();await until(()=>t.log.toasts.length===2,'server said no');assert.equal(t.log.toasts[1],'Пометок нет.');
  }finally{t.w.close();}
});

// Настоящее меню читалки: дополнение подключается к нему так же, как loader.mjs.
async function readerMenu({kind='source',id=ID,answer=OFFER()}={}){
  const dom=new JSDOM(read('static/reader/index.html')),w=dom.window,row=config.ui.reader.addons.find(a=>a.id==='book_export'),asked=[];
  w.BookBridge={events:{documentReady:'ready'},request:async url=>{asked.push(url);if(answer instanceof Error)throw answer;return answer;}};
  Object.assign(globalThis,{window:w,document:w.document});
  const {install}=await import('data:text/javascript;base64,'+Buffer.from(read('static/reader/book-export.mjs')).toString('base64'));
  await install({reader:config.ui.reader,addon:row,kind,id});
  const link=w.document.getElementById('download');link.textContent=config.ui.reader.labels.download;w.dispatchEvent(new w.Event('ready'));
  return {w,link,group:link.parentElement,asked,row,done:()=>{w.close();delete globalThis.window;delete globalThis.document;}};
}

test('the reader menu calls the file the original and puts the notes and the copy next to it',async()=>{
  const t=await readerMenu();
  try{
    await until(()=>t.group.children.length===3,'links');assert.equal(t.link.textContent,config.ui.reader.labels.download_original);assert.equal(t.asked[0],BOOK_URL);
    assert.deepEqual([...t.group.children].slice(1).map(x=>[x.tagName,x.textContent,x.getAttribute('href'),x.download]),[['A',t.row.labels.notes,OFFER().rows[1].href,OFFER().rows[1].name],['A',t.row.labels.copy,OFFER().rows[2].href,OFFER().rows[2].name]]);
    t.w.document.getElementById('optionsToggle').click();await until(()=>t.asked.length===2,'asks again when the menu opens');assert.equal(t.group.children.length,3);
  }finally{t.done();}
});

test('the reader menu switches the links off without marks and leaves other files alone',async()=>{
  let t=await readerMenu({answer:OFFER(A.labels.book_empty)});
  try{
    await until(()=>t.group.children.length===3,'buttons');assert.ok([...t.group.children].slice(1).every(x=>x.tagName==='BUTTON'&&x.disabled));assert.equal(t.group.nextElementSibling.textContent,A.labels.book_empty);
  }finally{t.done();}
  t=await readerMenu({kind:'output'});
  try{assert.equal(t.link.textContent,config.ui.reader.labels.download);assert.equal(t.group.children.length,1);assert.deepEqual(t.asked,[]);}finally{t.done();}
  t=await readerMenu({answer:Error('нет связи')});
  try{await until(()=>t.link.textContent===config.ui.reader.labels.download_original&&t.asked.length===1,'kept');await new Promise(r=>setTimeout(r,5));assert.equal(t.group.children.length,1);}finally{t.done();}
});

test('library.mjs raises the event on the library section, as docs/PLUGIN-BRIEF.md says',()=>{
  assert.match(read('static/library.mjs'),/root\.dispatchEvent\(new doc\.defaultView\.CustomEvent\('library-book-dialog', \{ detail: \{ book, form \} \}\)\)/);
  assert.match(read('docs/PLUGIN-BRIEF.md'),/library-book-dialog/);
});

test('every label the module reads exists in config and the stylesheet uses only theme tokens',()=>{
  const used=new Set([...source.matchAll(/\bL\.(\w+)/g)].map(m=>m[1]));
  for(const id of ['export','import','backup'])used.add('dialog_'+id);
  for(const id of ['original','notes','copy'])used.add('book_'+id).add('book_'+id+'_hint');
  for(const key of used)assert.equal(typeof A.labels[key],'string',key);
  const placeholders=[...Object.values(A.labels).join(' ').matchAll(/\{(\w+)\}/g)].map(m=>m[1]);
  assert.ok(placeholders.every(name=>['done','total','title','member','total','limit','added','duplicates','annotations','bookmarks','invalid_marks','count','books','days','keep','name','metadata_only','files','marks','n','quote'].includes(name)),placeholders.join());
  assert.equal(/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/.test(css),false);
  for(const [,name] of css.matchAll(/var\(--([a-z0-9-]+)/g))assert.match(name,/^(color|space|radius|shadow|font-size)-|^control-height$/,name);
  assert.match(css,/@media \(--compact\)/);
  assert.equal(/['"]bookbridge:/.test(source),false,'shared events are not redeclared');
  const row=config.plugins.builtins.find(p=>p.id==='library_archive');
  assert.deepEqual(row.files.filter(f=>f.startsWith('static/')).sort(),['static/plugins/library-archive.css','static/plugins/library-archive.mjs','static/reader/book-export.mjs']);
  assert.equal(row.boot,'plugins/library-archive.mjs');
});
