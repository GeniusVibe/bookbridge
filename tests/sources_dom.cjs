const {test,after}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const c=JSON.parse(fs.readFileSync(path.join(__dirname,'../config.json'))),app=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'),tick=async(n=8)=>{for(let i=0;i<n;i++)await new Promise(r=>setImmediate(r));},L=c.sources.labels;
const row=(over={})=>({id:'a'.repeat(12),type:'folder',kind:c.sources.adapters[0].label,label:'Книги',fields:{path:'C:\\Книги'},has_secret:false,status:{books:3,scanned:1800000000,missing:[{id:'b'.repeat(32),name:'Пропала.pdf'}],failed:[{path:'битая.epub',error:'Не читается'}],failed_total:1,error:'Папка недоступна',partial:true},...over});
const page='<!doctype html><head></head><body><section class="history"><div class="library-toolbar"><label class="library-search"></label><div class="library-actions"><button id="libraryAdd"></button><span data-plugin-slot="library-actions"></span></div></div><div id="libraryList"></div></section></body>';
const windows=[];after(()=>{for(const w of windows)w.close();});  // a failed test must not leave timers that hold the process open
const shelfOf={books:{['b'.repeat(32)]:['a'.repeat(12)]},total:3};
async function setup({state={running:false,changes:0,progress:null,connections:[row()]},replies={},stored}={}){
 const dom=new JSDOM(page,{url:'http://127.0.0.1/',pretendToBeVisual:true,runScripts:'outside-only'}),w=dom.window,d=w.document;
 windows.push(w);w.BookBridgeUI=c.ui.copy;w.eval(app);w.matchMedia=()=>({matches:true});w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;};
 if(stored)w.localStorage.setItem('bookbridge.library.scope',stored);
 const calls=[],toasts=[],opened=[];let refreshed=0,current=state;
 const api=async(url,body)=>{calls.push([url,body]);if(url==='/api/sources/state')return current;const reply=replies[url]??(url==='/api/sources/books'?shelfOf:undefined);if(reply instanceof Error)throw reply;return typeof reply==='function'?reply(body):reply??current;};
 const node=(tag,text,cls)=>{const el=d.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;};
 const ctx={api,node,toast:t=>toasts.push(t),copy:k=>k,icon:w.BookBridge.icon,dialog:w.BookBridge.dialog,config:()=>c,openBook:async b=>{opened.push(b);},refreshLibrary:async()=>{refreshed++;},slot:id=>d.querySelector(`[data-plugin-slot="${id}"]`)};
 const {install}=await import('../static/plugins/sources.mjs');install(ctx);await tick();
 const menu=async()=>{d.querySelector('.sources-switcher').click();await tick();return d.querySelector('.sources-menu');};
 const view=async label=>{const m=await menu();byText(m,label).click();await tick();return d.querySelector('.sources-dialog');};
 return {dom,w,d,calls,toasts,opened,ctx,menu,view,refreshes:()=>refreshed,setState:s=>{current=s;},open:()=>view(L.manage),form:async()=>{const dialog=await view(L.open_folder);dialog.querySelector('details').open=true;return dialog;}};
}
const byText=(root,text)=>[...root.querySelectorAll('button')].find(b=>b.textContent===text);
const fill=(root,name,value)=>{root.querySelector(`[name="${name}"]`).value=value;};
const folder=(over={})=>({path:'C:\\Users\\Я',crumbs:[{name:'C:\\',path:'C:\\'},{name:'Users',path:'C:\\Users'},{name:'Я',path:'C:\\Users\\Я'}],folders:[{name:'Книги',books:4,path:'C:\\Users\\Я\\Книги'},{name:'Пусто',books:0,path:'C:\\Users\\Я\\Пусто'}],books:2,more:false,connected:false,...over});
const start={path:'',crumbs:[],folders:[{name:'Домашняя папка',books:0,path:'C:\\Users\\Я'},{name:'C:\\',books:0,path:'C:\\'}],books:0,more:false,connected:false};

test('the switcher sits at the start of the toolbar and the stylesheet is linked once',async()=>{
 const t=await setup();const b=t.d.querySelector('.library-toolbar').firstElementChild;assert.ok(b.classList.contains('sources-switcher'));assert.equal(b.textContent,c.ui.copy.all_books);assert.equal(b.getAttribute('aria-haspopup'),'dialog');assert.equal(b.getAttribute('aria-label'),L.scope+': '+c.ui.copy.all_books);
 assert.equal(t.d.querySelector('.library-actions .sources-switcher'),null);assert.equal(t.d.querySelectorAll('link[href="/plugins/sources.css"]').length,1);assert.equal(t.d.querySelector('dialog'),null);
});
test('the menu lists all books, uploaded, every folder with its count, then the actions',async()=>{
 const t=await setup();const menu=await t.menu();assert.equal(menu.open,true);await tick();
 const rows=[...menu.querySelectorAll('.sources-row')].map(b=>[...b.children].map(x=>x.textContent));assert.deepEqual(rows,[[c.ui.copy.all_books,'3'],[L.scope_uploaded,'2'],['Книги','1']]);
 assert.deepEqual([...menu.querySelectorAll('.group:last-child button')].map(b=>b.textContent),[L.open_folder,L.find_books,L.manage]);assert.equal(menu.querySelector('[aria-current=true]').textContent,c.ui.copy.all_books+'3');
});
test('choosing a row narrows the shelf, remembers the device choice and refreshes the library',async()=>{
 const t=await setup(),shelf=t.d.querySelector('.history'),inside={id:'b'.repeat(32)},outside={id:'c'.repeat(32)};const menu=await t.menu();assert.equal(shelf.libraryScope,null);
 const before=t.refreshes();menu.querySelectorAll('.sources-row')[2].click();await tick();
 assert.equal(menu.open,false);assert.ok(t.refreshes()>before);assert.equal(t.w.localStorage.getItem('bookbridge.library.scope'),'a'.repeat(12));assert.equal(t.d.querySelector('.sources-switcher').textContent,'Книги');
 assert.equal(shelf.libraryScope.test(inside),true);assert.equal(shelf.libraryScope.test(outside),false);
 (await t.menu()).querySelectorAll('.sources-row')[1].click();await tick();assert.equal(shelf.libraryScope.test(inside),false);assert.equal(shelf.libraryScope.test(outside),true);
 (await t.menu()).querySelectorAll('.sources-row')[0].click();await tick();assert.equal(shelf.libraryScope,null);
});
test('a remembered folder comes back; a removed one falls back to all books',async()=>{
 const kept=await setup({stored:'a'.repeat(12)});await tick();assert.equal(kept.d.querySelector('.sources-switcher').textContent,'Книги');assert.ok(kept.d.querySelector('.history').libraryScope);
 const gone=await setup({stored:'d'.repeat(12)});await tick();assert.equal(gone.d.querySelector('.sources-switcher').textContent,c.ui.copy.all_books);assert.equal(gone.d.querySelector('.history').libraryScope,null);assert.equal(gone.w.localStorage.getItem('bookbridge.library.scope'),'all');
 const later=await setup({stored:'a'.repeat(12),replies:{'/api/sources/remove':{running:false,changes:0,progress:null,connections:[]}}});await tick();const dialog=await later.open(),item=dialog.querySelector('.sources-item');byText(item,L.disconnect).click();await tick();byText(item,L.disconnect).click();await tick();
 assert.equal(later.d.querySelector('.sources-switcher').textContent,c.ui.copy.all_books);assert.equal(later.d.querySelector('.history').libraryScope,null);
});
test('a browser without storage still works',async()=>{
 const dom=await setup();Object.defineProperty(dom.w,'localStorage',{get(){throw Error('blocked');}});const menu=await dom.menu();menu.querySelectorAll('.sources-row')[2].click();await tick();assert.equal(dom.d.querySelector('.sources-switcher').textContent,'Книги');assert.equal(dom.toasts.length,0);
});
test('folder picker: start, crumbs, counts and one primary action without typing a path',async()=>{
 const replies={'/api/sources/browse':b=>b.path?folder():start,'/api/sources/add':{running:true,changes:0,progress:null,connections:[row({id:'e'.repeat(12),label:'Я'})]}};const t=await setup({replies});const dialog=await t.view(L.open_folder);const foot=dialog.querySelector('.sources-foot');
 assert.equal(dialog.querySelector('.dialog-head h2').textContent,L.open_title);assert.equal(byText(foot,L.browse_open).hidden,true);assert.ok(foot.textContent.includes(L.browse_pick));assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/browse')[1],{});
 dialog.querySelector('.group .nav-row').click();await tick();assert.deepEqual(t.calls.filter(x=>x[0]==='/api/sources/browse').at(-1)[1],{path:'C:\\Users\\Я'});
 assert.deepEqual([...dialog.querySelectorAll('.sources-crumbs button')].map(b=>b.textContent),[L.browse_root,'C:\\','Users','Я']);assert.deepEqual([...dialog.querySelectorAll('.group .nav-row')].map(b=>[...b.children].map(x=>x.textContent)),[['Книги','4'],['Пусто','']]);
 assert.ok(foot.textContent.includes('Книг в этой папке: 2'));assert.equal(t.calls.some(x=>x[0]==='/api/sources/add'),false);
 byText(foot,L.browse_open).click();await tick();assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/add')[1],{type:'folder',fields:{path:'C:\\Users\\Я'}});assert.equal(dialog.open,false);assert.equal(t.w.localStorage.getItem('bookbridge.library.scope'),'e'.repeat(12));
});
test('picker: a connected folder is named as such; a server error stays visible',async()=>{
 const t=await setup({replies:{'/api/sources/browse':b=>{if(b.path==='C:\\Закрыто')throw Error('Папка недоступна.');return b.path?folder({connected:true,folders:[]}):{...start,folders:[{name:'Закрыто',books:0,path:'C:\\Закрыто'},...start.folders]};}}});const dialog=await t.view(L.open_folder),foot=dialog.querySelector('.sources-foot');
 dialog.querySelector('.group .nav-row').click();await tick();assert.ok(foot.textContent.includes('Папка недоступна.'));assert.ok(foot.querySelector('.sources-error'));
 dialog.querySelectorAll('.group .nav-row')[1].click();await tick();assert.ok(foot.textContent.includes(L.connected));assert.equal(byText(foot,L.browse_open).hidden,true);assert.ok(dialog.textContent.includes(L.browse_empty));
});
test('typed form stays a secondary option built from the config schema for every adapter',async()=>{
 const t=await setup({replies:{'/api/sources/browse':start}});const dialog=await t.form(),select=dialog.querySelector('.sources-section select');
 assert.equal(dialog.querySelector('details').querySelector('summary').textContent,L.other_ways);assert.deepEqual([...select.options].map(o=>o.value),c.sources.adapters.map(a=>a.id));
 for(const adapter of c.sources.adapters){
  select.value=adapter.id;select.dispatchEvent(new t.w.Event('change'));
  const names=[...dialog.querySelectorAll('.sources-fields [name]')];assert.deepEqual(names.map(i=>i.name),adapter.fields.map(f=>f.id));assert.ok(dialog.textContent.includes(adapter.hint));
  for(const f of adapter.fields){const input=dialog.querySelector(`.sources-fields [name="${f.id}"]`);assert.equal(input.required,!!f.required);if(f.secret&&f.type==='text')assert.equal(input.type,'password');if(f.default!==undefined)assert.equal(input.value,String(f.default));if(f.type==='select')assert.equal(input.tagName,'SELECT');}
 }
});
test('check shows the clear server error and keeps the form',async()=>{
 const t=await setup({replies:{'/api/sources/browse':start,'/api/sources/check':Error('Логин, пароль или ключ не подошли.')}});const dialog=await t.form(),select=dialog.querySelector('.sources-section select');
 select.value='sftp';select.dispatchEvent(new t.w.Event('change'));fill(dialog,'host','vps.example');fill(dialog,'password','secret');
 byText(dialog.querySelector('.sources-section'),L.check).click();await tick();
 const [url,body]=t.calls.find(x=>x[0]==='/api/sources/check');assert.equal(url,'/api/sources/check');assert.equal(body.type,'sftp');assert.equal(body.fields.password,'secret');
 assert.ok(dialog.textContent.includes('Логин, пароль или ключ не подошли.'));assert.ok(dialog.querySelector('.sources-section .sources-error'));assert.equal(dialog.querySelector('[name="host"]').value,'vps.example');
});
test('check success names the count and the server key',async()=>{
 const t=await setup({replies:{'/api/sources/browse':start,'/api/sources/check':{ok:true,files:7,host_key:'SHA256:abc'}}});const dialog=await t.form();fill(dialog,'path','C:\\Книги');
 byText(dialog.querySelector('.sources-section'),L.check).click();await tick();
 assert.ok(dialog.textContent.includes('Найдено файлов: 7'));assert.ok(dialog.textContent.includes('SHA256:abc'));
});
test('connect sends the form, forgets secrets and refreshes the library when the scan ends',async()=>{
 const idle={running:false,changes:1,progress:null,connections:[row()]},busy={...idle,running:true,progress:{done:1,total:5}};
 const t=await setup({replies:{'/api/sources/browse':start,'/api/sources/add':busy}});const dialog=await t.form(),select=dialog.querySelector('.sources-section select');
 select.value='webdav';select.dispatchEvent(new t.w.Event('change'));fill(dialog,'url','https://dav.example/books');fill(dialog,'password','secret');
 byText(dialog.querySelector('.sources-section'),L.connect).click();await tick();
 assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/add')[1],{type:'webdav',fields:{url:'https://dav.example/books',username:'',password:'secret'}});
 assert.equal(dialog.querySelector('[name="password"]').value,'');assert.ok(dialog.textContent.includes('Просматриваю: 1 из 5.'));
 const before=t.refreshes();t.setState(idle);await new Promise(r=>setTimeout(r,c.sources.ui_poll_ms+100));await tick();assert.ok(t.refreshes()>before);
});
test('manage: status, error, missing and unreadable files without secrets',async()=>{
 const t=await setup();const dialog=await t.open();assert.equal(dialog.open,true);assert.equal(dialog.getAttribute('aria-labelledby'),dialog.querySelector('h2').id);assert.equal(dialog.querySelector('.dialog-head h2').textContent,L.title);
 const text=dialog.querySelector('.dialog-content > section:not([hidden]) > .sources-list').textContent;for(const part of ['Книги','Книг: 3','Папка недоступна','Пропала.pdf','битая.epub: Не читается',L.status_partial])assert.ok(text.includes(part),part);
});
test('empty list explains itself',async()=>{const t=await setup({state:{running:false,changes:0,progress:null,connections:[]}});const dialog=await t.open();assert.ok(dialog.textContent.includes(L.empty));});
test('refresh, row check and disconnect with confirmation',async()=>{
 const t=await setup({replies:{'/api/sources/check':{ok:true,files:2},'/api/sources/remove':{running:false,changes:2,progress:null,connections:[]}}});const dialog=await t.open(),item=dialog.querySelector('.sources-item');
 byText(item,L.refresh).click();await tick();assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/scan')[1],{id:row().id});
 byText(dialog.querySelector('.sources-item'),L.check).click();await tick();assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/check')[1],{id:row().id});assert.ok(t.toasts[0].includes('Найдено файлов: 2'));
 const current=dialog.querySelector('.sources-item');byText(current,L.disconnect).click();await tick();
 assert.equal(t.calls.some(x=>x[0]==='/api/sources/remove'),false);assert.ok(current.textContent.includes(L.disconnect_confirm));
 byText(current,L.cancel).click();await tick();assert.equal(t.calls.some(x=>x[0]==='/api/sources/remove'),false);assert.ok(dialog.querySelector('.sources-item').textContent.includes(L.refresh));
 const again=dialog.querySelector('.sources-item');byText(again,L.disconnect).click();await tick();byText(again,L.disconnect).click();await tick();
 assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/remove')[1],{id:row().id});assert.ok(t.refreshes()>=1);assert.ok(dialog.textContent.includes(L.empty));
});
test('polling keeps an open question and open details',async()=>{
 const t=await setup({replies:{'/api/sources/scan':{running:true,changes:0,progress:{done:0,total:9},connections:[row()]}}});const dialog=await t.open(),item=dialog.querySelector('.sources-item');
 item.querySelector('details').open=true;t.setState({running:true,changes:0,progress:{done:4,total:9},connections:[row()]});byText(item,L.refresh).click();await tick();await new Promise(r=>setTimeout(r,c.sources.ui_poll_ms+100));await tick();
 assert.ok(dialog.textContent.includes('Просматриваю: 4 из 9.'));assert.equal(dialog.querySelector('.sources-item'),item);assert.equal(item.querySelector('details').open,true);
 byText(item,L.disconnect).click();await tick();t.setState({running:true,changes:0,progress:{done:5,total:9},connections:[row({label:'Другое'})]});await new Promise(r=>setTimeout(r,c.sources.ui_poll_ms+100));await tick();
 assert.ok(item.textContent.includes(L.disconnect_confirm));assert.ok(dialog.textContent.includes('Просматриваю: 5 из 9.'));
});
test('find: one click runs folder discovery; a person connects a chosen folder',async()=>{
 const t=await setup({replies:{'/api/sources/discover':{folders:[{path:'C:\\Книги',count:4,formats:{pdf:3,txt:1},connected:false},{path:'C:\\Старое',count:1,formats:{pdf:1},connected:true}]}}});
 const dialog=await t.view(L.find_books),section=[...dialog.querySelectorAll('.sources-section')].find(s=>s.querySelector('h3')?.textContent===L.find_title);
 assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/discover')[1],{});assert.equal(t.calls.some(x=>x[0]==='/api/sources/add'),false);assert.ok(section.textContent.includes('Файлов: 4 (pdf, txt)'));assert.ok(section.textContent.includes(L.connected));
 assert.equal([...section.querySelectorAll('.sources-item button')].length,1);
 byText(section.querySelector('.sources-item'),L.connect).click();await tick();assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/add')[1],{type:'folder',fields:{path:'C:\\Книги'}});assert.equal(section.querySelectorAll('.sources-item button').length,0);
});
const hit={path:'C:\\Загрузки\\Анна.epub',name:'Анна.epub',folder:'C:\\Загрузки',size:10};
const search=async(t,dialog,query)=>{dialog.querySelector('.sources-search input').value=query;dialog.querySelector('.sources-search').dispatchEvent(new t.w.Event('submit',{cancelable:true}));await tick();};
test('find by name: results get one action; a new file becomes a book and opens on demand',async()=>{
 const book={id:'f'.repeat(32),name:'Анна.epub'};const t=await setup({replies:{'/api/sources/discover':{folders:[]},'/api/sources/find':{files:[hit],total:1},'/api/sources/add-file':{book,duplicate:false}}});const dialog=await t.view(L.find_books);
 await search(t,dialog,'  анна ');assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/find')[1],{query:'анна'});const item=dialog.querySelector('.sources-section .sources-item');assert.ok(item.textContent.includes('C:\\Загрузки'));
 const before=t.refreshes();byText(item,L.add_file).click();await tick();assert.deepEqual(t.calls.find(x=>x[0]==='/api/sources/add-file')[1],{path:hit.path});assert.ok(t.refreshes()>before);assert.ok(item.textContent.includes(L.file_added));assert.equal(t.opened.length,0);
 byText(item,L.open_book).click();await tick();assert.deepEqual(t.opened,[book]);assert.equal(dialog.open,false);
});
test('find by name: a known file says so and opens',async()=>{
 const book={id:'f'.repeat(32),name:'Анна.epub'};const t=await setup({replies:{'/api/sources/discover':{folders:[]},'/api/sources/find':{files:[hit],total:7},'/api/sources/add-file':{book,duplicate:true}}});const dialog=await t.view(L.find_books);
 await search(t,dialog,'анна');assert.ok(dialog.textContent.includes('Показаны 1 из 7.'));byText(dialog.querySelector('.sources-section .sources-item'),L.add_file).click();await tick();
 assert.ok(t.toasts[0].includes('«Анна.epub» уже в библиотеке'));assert.deepEqual(t.opened,[book]);assert.equal(dialog.open,false);
});
test('find by name: nothing found and a server error are stated in place',async()=>{
 const t=await setup({replies:{'/api/sources/discover':{folders:[]},'/api/sources/find':q=>{if(q.query==='сбой')throw Error('Введите название книги.');return {files:[],total:0};}}});const dialog=await t.view(L.find_books);
 await search(t,dialog,'   ');assert.equal(t.calls.some(x=>x[0]==='/api/sources/find'),false);await search(t,dialog,'нет');assert.ok(dialog.textContent.includes(L.find_files_empty));await search(t,dialog,'сбой');assert.ok(dialog.querySelector('.sources-section .sources-error'));
});
const rendered=(t,detail)=>t.d.querySelector('.history').dispatchEvent(new t.w.CustomEvent('library-rendered',{detail}));
test('first run offers exactly three steps and steps aside when books exist',async()=>{
 const t=await setup({replies:{'/api/sources/browse':start,'/api/sources/discover':{folders:[]}}}),welcome=t.d.querySelector('.sources-welcome');assert.equal(welcome.hidden,true);assert.equal(welcome.nextElementSibling.id,'libraryList');
 rendered(t,{total:0,query:'',trash:false});assert.equal(welcome.hidden,false);assert.deepEqual([...welcome.querySelectorAll('button')].map(b=>b.textContent),[L.welcome_open,L.welcome_find,L.welcome_upload]);
 let picked=0;t.d.getElementById('libraryAdd').onclick=()=>picked++;byText(welcome,L.welcome_upload).click();await tick();assert.equal(picked,1);
 byText(welcome,L.welcome_open).click();await tick();assert.equal(t.d.querySelector('.sources-dialog').open,true);assert.equal(t.d.querySelector('.sources-dialog h2').textContent,L.open_title);
 t.d.querySelector('.sources-dialog').close();byText(welcome,L.welcome_find).click();await tick();assert.equal(t.d.querySelector('.sources-dialog h2').textContent,L.find_books_title);
 for(const detail of [{total:2,query:'',trash:false},{total:0,query:'нет такой',trash:false},{total:0,query:'',trash:true}]){rendered(t,detail);assert.equal(welcome.hidden,true);}
});
test('first run shows progress instead of buttons while a folder is being read',async()=>{
 const t=await setup({state:{running:true,changes:0,progress:{done:2,total:9},connections:[row()]}}),welcome=t.d.querySelector('.sources-welcome');rendered(t,{total:0,query:'',trash:false});
 assert.equal(welcome.querySelector('.sources-steps').hidden,true);assert.ok(welcome.textContent.includes('Просматриваю: 2 из 9.'));
});
test('on a phone the dialogs become the shared bottom sheet',async()=>{
 const {installSheets}=await import('../static/sheets.mjs');const t=await setup();const controller=installSheets({document:t.d,config:{...c.ui.sheets,breakpoint_rem:48}});
 const dialog=await t.open();await tick();assert.equal(dialog.dataset.sheet,'true');assert.equal(dialog.style.getPropertyValue('--sheet-height'),String(c.ui.sheets.heights[c.ui.sheets.default_state]));
 assert.equal(dialog.querySelectorAll('.sheet-grabber').length,1);assert.equal(dialog.querySelector('.dialog-head h2').textContent,L.title);assert.equal(t.d.querySelector('.sources-menu').dataset.sheet,'true');
 dialog.querySelector('[data-dialog-close]').click();assert.equal(dialog.open,false);controller.destroy();
});
test('a background scan that changed books refreshes the map and the library without opening anything',async()=>{
 const idle={running:false,changes:0,progress:null,connections:[]};const t=await setup({state:{...idle,running:true}});const start=t.refreshes(),maps=t.calls.filter(x=>x[0]==='/api/sources/books').length;
 t.setState({...idle,changes:3});await new Promise(r=>setTimeout(r,c.sources.ui_poll_ms+100));await tick();assert.equal(t.refreshes(),start+1);assert.equal(t.calls.filter(x=>x[0]==='/api/sources/books').length,maps+1);
});
// The real library controller with the plugin's hook and the drop summary.
const workspace=fs.readFileSync(path.join(__dirname,'../static',c.plugins.builtins.find(p=>p.id==='workspace').template),'utf8');
async function shelfDom({books,addFile=async()=>{},toast=()=>{}}){
 const dom=new JSDOM(workspace,{url:'http://127.0.0.1/',runScripts:'outside-only'}),w=dom.window,d=w.document;windows.push(w);w.BookBridgeUI=c.ui.copy;w.eval(app);
 const node=(tag,text,cls)=>{const el=d.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;};
 const root=d.querySelector('section.history'),{createLibrary}=await import('data:text/javascript;base64,'+Buffer.from(fs.readFileSync(path.join(__dirname,'../static/library.mjs'))).toString('base64'));
 let shelf=books;const api=async url=>({books:url.includes('trash=1')?[{id:'t',title:'В корзине',position:0}]:url.includes('q=&')||url.endsWith('q=')?shelf:shelf.filter(b=>b.title.includes(decodeURIComponent(url.split('q=')[1])))});
 const lib=createLibrary({root,api,node,config:()=>c.ui.library,open:async()=>{},onError:toast,addFile,saveView:async()=>{},saveSort:async()=>{}});return {d,w,root,lib,grow:b=>{shelf=[...shelf,b];}};
}
const titles=t=>[...t.d.querySelectorAll('#libraryList .library-book-title')].map(x=>x.textContent);
test('the scope narrows both views, search and the count; the trash ignores it',async()=>{
 const t=await shelfDom({books:[{id:'1',title:'Альфа',position:0},{id:'2',title:'Бета',position:0},{id:'3',title:'Альфа 2',position:0}]});await t.lib.load();assert.equal(titles(t).length,3);
 t.root.libraryScope={key:'k',test:b=>b.id!=='2'};await t.lib.load();assert.deepEqual(titles(t).sort(),['Альфа','Альфа 2']);assert.ok(t.d.getElementById('libraryStatus').textContent.endsWith(': 2'));
 for(const button of t.d.querySelectorAll('#libraryViews button')){button.click();await tick();assert.equal(titles(t).length,2);}
 const search=t.d.getElementById('librarySearch');search.value='Бета';await t.lib.load();assert.deepEqual(titles(t),[]);search.value='Альфа 2';await t.lib.load();assert.deepEqual(titles(t),['Альфа 2']);search.value='';
 t.root.libraryScope={key:'other',test:b=>b.id==='2'};await t.lib.load();assert.deepEqual(titles(t),['Бета']);
 [...t.root.querySelectorAll('.library-actions button')].find(b=>b.getAttribute('aria-label')===c.ui.library.show_trash).click();await tick();assert.deepEqual(titles(t),['В корзине']);
});
test('the library reports how many books exist before any scope',async()=>{
 const t=await shelfDom({books:[{id:'1',title:'Один',position:0}]}),seen=[];t.root.addEventListener('library-rendered',e=>seen.push(e.detail));t.root.libraryScope={key:'none',test:()=>false};await t.lib.load();assert.deepEqual(seen.at(-1),{total:1,query:'',trash:false});
});
const dropped=(t,names)=>{const e=new t.w.Event('drop',{bubbles:true,cancelable:true});e.dataTransfer={files:names.map(name=>({name}))};t.root.dispatchEvent(e);};
test('a drop of many files ends in one toast naming duplicates and refusals, with progress on the way',async()=>{
 const toasts=[],progress=[];let t;const seen={};
 const addFile=async f=>{progress.push(t.d.getElementById('libraryStatus').textContent);if(f.name.endsWith('.zip'))throw Error(f.name+': не тот формат');if(f.name.startsWith('старая'))return {id:'1'};if(f.name.startsWith('корзина'))return {id:'9',trashed:true};const id=seen[f.name.replace('копия ','')]??='n'+Object.keys(seen).length;t.grow({id,title:f.name,position:0});return {id};};
 t=await shelfDom({books:[{id:'1',title:'Старая',position:0}],addFile,toast:m=>toasts.push(m)});await t.lib.load();
 dropped(t,['новая.pdf','копия новая.pdf','старая.epub','корзина.txt','архив.zip','другая.fb2']);await new Promise(r=>setTimeout(r,20));await tick();
 assert.equal(toasts.length,1);for(const part of ['Добавлено книг: 2','Уже в библиотеке: копия новая.pdf, старая.epub, корзина.txt','Не добавлено: архив.zip: не тот формат'])assert.ok(toasts[0].includes(part),toasts[0]);
 assert.ok(progress[0].includes('1 из 6'));assert.ok(progress.at(-1).includes('6 из 6: другая.fb2'));assert.equal(t.d.getElementById('libraryAdd').disabled,false);
});
test('a long list of names is cut in the summary',async()=>{
 const toasts=[];const t=await shelfDom({books:[],addFile:async f=>{throw Error(f.name);},toast:m=>toasts.push(m)});await t.lib.load();dropped(t,['1.zip','2.zip','3.zip','4.zip','5.zip']);await new Promise(r=>setTimeout(r,20));await tick();
 assert.equal(toasts.length,1);assert.ok(toasts[0].endsWith('1.zip, 2.zip, 3.zip и ещё 2'),toasts[0]);
});
test('stylesheet uses tokens only',()=>{
 const css=fs.readFileSync(path.join(__dirname,'../static/plugins/sources.css'),'utf8');assert.equal(/#[0-9a-f]{3,8}\b|rgba?\(/i.test(css),false);assert.ok(css.includes('@media (--compact)'));
});
