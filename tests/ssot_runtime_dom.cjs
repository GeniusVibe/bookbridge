const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||'jsdom');
const runtime=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
test('one runtime updates copy without replacing controls and shares preference requests',async()=>{
 const dom=new JSDOM('<button data-copy="action" data-copy-title="title"></button>',{runScripts:'outside-only'}),w=dom.window;let calls=0,release;
 w.fetch=async()=>{calls++;return new Promise(r=>release=r);};w.eval(runtime);
 const button=w.document.querySelector('button');let clicks=0;button.onclick=()=>clicks++;
 w.BookBridge.bind(w.document,{action:'First',title:'Help'});assert.equal(button.textContent,'First');
 w.BookBridge.bind(w.document,{action:'<img src=x>',title:'Changed'});button.click();
 assert.equal(clicks,1);assert.equal(button.title,'Changed');assert.equal(button.querySelector('img'),null);
 assert.throws(()=>w.BookBridge.text({},'missing'));
 const first=w.BookBridge.preferences(),second=w.BookBridge.preferences();assert.equal(first,second);assert.equal(calls,1);
 release({ok:true,json:async()=>({reader:{},sheets:{}})});await first;assert.equal(calls,1);dom.window.close();
});
test('request preserves config revision and rejects empty success with a warning',async()=>{
 const dom=new JSDOM('',{runScripts:'outside-only'}),w=dom.window;let options,warnings=0;
 w.console.warn=()=>warnings++;w.fetch=async(p,o)=>{options=o;return {ok:true,status:200,json:async()=>null};};w.eval(runtime);
 await assert.rejects(w.BookBridge.request('/api/config',{},'Failure',{revision:'version-one'}),/Failure/);
 assert.equal(options.headers['If-Match'],'version-one');assert.equal(warnings,1);dom.window.close();
});
test('dependent field limit follows the same schema and current draft',()=>{
 const dom=new JSDOM('<input id="size" type="number" value="12"><input id="minimum" type="number">',{runScripts:'outside-only'}),w=dom.window;w.eval(runtime);
 const rules={size:{minimum:6,maximum:36,step:.5},minimum:{minimum:6,maximum:36,step:.5,max_field:'size'}};
 w.BookBridge.applyFields(w.document,rules);assert.equal(w.document.getElementById('minimum').max,'12');
 w.document.getElementById('size').value=20;w.document.getElementById('size').dispatchEvent(new w.Event('input',{bubbles:true}));assert.equal(w.document.getElementById('minimum').max,'20');dom.window.close();
});
test('sheet configuration arriving before installation remains available',()=>{
 const dom=new JSDOM('',{runScripts:'outside-only'}),w=dom.window;w.eval(runtime);let delivered;
 w.document.addEventListener('bookbridge:sheets-config',e=>delivered=e.detail);
 const current={breakpoint_rem:51.25,enabled:true};w.BookBridge.updateSheets(current);
 assert.equal(delivered,current);assert.equal(w.BookBridge.currentSheets(),current);dom.window.close();
});
test('theme and breakpoint refresh updates all owned stylesheets',()=>{
 const dom=new JSDOM('<link rel="stylesheet" href="/theme.css"><link rel="stylesheet" href="/components.css"><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/other.css">',{runScripts:'outside-only'}),w=dom.window;w.eval(runtime);
 w.BookBridge.updateStyles(['/theme.css','/components.css','/style.css'],'новая версия');
 for(const path of ['/theme.css','/components.css','/style.css'])assert.equal(w.document.querySelector(`link[href^="${path}"]`).getAttribute('href'),path+'?v='+encodeURIComponent('новая версия'));
 assert.equal(w.document.querySelector('link[href^="/other.css"]').getAttribute('href'),'/other.css');dom.window.close();
});

test('one SVG catalog updates icons without replacing controls or duplicating markup',()=>{
 const dom=new JSDOM('<button data-icon="copy" data-copy-aria-label="copy"></button>',{runScripts:'outside-only'}),w=dom.window;w.eval(runtime);
 const button=w.document.querySelector('button');let clicks=0;button.onclick=()=>clicks++;
 w.BookBridge.bind(w.document,{copy:'Copy text'});w.BookBridge.bind(w.document,{copy:'Копировать'});
 assert.equal(button.querySelectorAll('svg').length,1);assert.equal(button.textContent,'');assert.equal(button.getAttribute('aria-label'),'Копировать');
 assert.equal(button.querySelector('svg').namespaceURI,'http://www.w3.org/2000/svg');assert.equal(button.querySelector('svg').getAttribute('aria-hidden'),'true');
 const oldPath=button.querySelector('path').getAttribute('d');w.BookBridge.icon(button,'translate','<img src=x>');button.click();
 assert.equal(clicks,1);assert.notEqual(button.querySelector('path').getAttribute('d'),oldPath);assert.equal(button.title,'<img src=x>');assert.equal(button.querySelector('img'),null);
 assert.throws(()=>w.BookBridge.icon(button,'unregistered'));dom.window.close();
});
