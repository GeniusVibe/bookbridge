const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const root=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(root,'config.json'))).ui.reader,source=fs.readFileSync(path.join(root,'static/reader/chrome.mjs'),'utf8').replace(/^export /gm,'');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function fixture(run,optin=true){
 const dom=new JSDOM('<body data-view="read"><div id="previewBody"><iframe></iframe></div></body>',{runScripts:'outside-only',url:'http://127.0.0.1:8765/'}),pd=dom.window.document,frame=pd.querySelector('iframe');if(optin)frame.dataset.readerHost='true';
 const w=frame.contentWindow,d=w.document;d.open();d.write(fs.readFileSync(path.join(root,'static/reader/index.html'),'utf8'));d.close();w.BookBridgeUI={};w.eval(fs.readFileSync(path.join(root,'static/app.js'),'utf8'));
 const reader=structuredClone(cfg),addon=reader.addons.find(a=>a.id==='chrome');addon.auto_hide_reading=true;addon.keep_progress_visible=true;
 const install=w.eval('(function(){'+source+';return install;})()');let cleanup;
 try{cleanup=await install({reader,addon});await run({w,d,pd,frame,cleanup});}
 finally{cleanup?.();dom.window.close();}
}
test('the host view alone decides whether the bar auto-hides, and the host document stays untouched',()=>fixture(async({d,pd})=>{
 const root=d.documentElement;assert.equal(root.dataset.readerChrome,'hidden');assert.equal(root.dataset.readerEmbedded,'false');assert.equal(pd.body.dataset.readerChrome,undefined);assert.equal(pd.body.getAttribute('style'),null);
 pd.body.dataset.view='translate';await tick();assert.equal(root.dataset.readerFocus,undefined);assert.equal(root.dataset.readerChrome,undefined);assert.equal(root.dataset.readerEmbedded,'true');assert.equal(d.getElementById('readerBar').inert,false);
 pd.body.dataset.view='read';await tick();assert.equal(root.dataset.readerFocus,'true');assert.equal(root.dataset.readerChrome,'hidden');assert.equal(root.dataset.readerEmbedded,'false');
}));
test('embedding requires explicit host opt-in',()=>fixture(async({d,pd})=>{
 pd.body.dataset.view='translate';await tick();assert.equal(d.documentElement.dataset.readerFocus,'true');assert.equal(d.documentElement.dataset.readerEmbedded,'false');
},false));
test('owned cleanup stops following the host and removes reader state',()=>fixture(async({d,pd,cleanup})=>{
 cleanup();assert.equal(d.documentElement.dataset.readerEmbedded,undefined);pd.body.dataset.view='translate';await tick();assert.equal(d.documentElement.dataset.readerEmbedded,undefined);assert.equal(d.documentElement.dataset.readerChrome,undefined);
}));
