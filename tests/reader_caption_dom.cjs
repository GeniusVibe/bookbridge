const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const ROOT=path.resolve(__dirname,'..'),c=JSON.parse(fs.readFileSync(path.join(ROOT,'config.json'))),source=fs.readFileSync(path.join(ROOT,'static/plugins/workspace.js'),'utf8');
const caption=source.slice(source.indexOf('function updatePreviewCaption(){'),source.indexOf('\nasync function showPreview(){'));
const open=source.slice(source.indexOf('async function openLibraryBook(book){'),source.indexOf('\nfunction scheduleBookmark('));
function context(preview,file={name:'book-ru.pdf',format:'pdf',state:'ready'}){
 const brand={textContent:c.app.name,parentElement:{}},elements={brand,sectionTitle:{},previewLabel:{},previewMeta:{},previewBody:{querySelector:()=>null},jobPanel:{classList:{add:()=>{}}}},ctx={document:{body:{dataset:{view:'read'}},querySelector:()=>brand,querySelectorAll:()=>[]},preview,file,currentJob:null,state:{config:c},copy:key=>c.ui.copy[key],$:id=>elements[id],openSequence:0,libraryPickerPromise:null,switchView:()=>{},presentFile:()=>{},showPreview:()=>{},toast:assert.fail,fileError:assert.fail};vm.createContext(ctx);vm.runInContext(caption+'\n'+open,ctx);return {ctx,elements};
}
test('caption uses actual library origin/mode/title rather than filename or storage kind',()=>{
 for(const mode of ['full','bilingual','convert',undefined]){
  const {ctx,elements}=context({kind:'source',origin:'output',outputMode:mode,title:'Library title'});ctx.updatePreviewCaption();assert.equal(elements.previewLabel.textContent,'Library title');assert.equal(elements.previewMeta.textContent,mode?c.ui.reader.labels['preview_'+mode]:c.ui.copy.label_ready_document);
 }
 const {ctx,elements}=context({kind:'source',origin:'source'});ctx.updatePreviewCaption();assert.equal(elements.previewMeta.textContent,c.ui.reader.labels.preview_source);ctx.file.translation_available=false;ctx.updatePreviewCaption();assert.equal(elements.previewMeta.textContent,c.ui.reader.labels.preview_scan);
});
test('reopening current book refreshes metadata without recreating the reader iframe',async()=>{
 const id='1'.repeat(32),{ctx,elements}=context({kind:'source',bookId:id,id}),frame={dataset:{readerConfig:JSON.stringify(c.ui.reader)},contentDocument:{getElementById:()=>({textContent:''})}};elements.previewBody.querySelector=()=>frame;let renders=0,views=[];ctx.showPreview=()=>renders++;ctx.switchView=value=>views.push(value);ctx.api=async url=>url.startsWith('/api/library/book')?{id,title:'Edited title',origin:'output',outputs:[{mode:'full'}]}:{id,format:'pdf',name:'source.pdf',state:'ready'};
 await ctx.openLibraryBook({id});assert.equal(renders,0);assert.equal(elements.previewBody.querySelector(),frame);assert.equal(elements.previewLabel.textContent,'Edited title');assert.equal(elements.previewMeta.textContent,c.ui.reader.labels.preview_full);assert.deepEqual(views,['read']);
});
test('stale book responses do not overwrite a newer choice',async()=>{
 const a='1'.repeat(32),b='2'.repeat(32),{ctx}=context({kind:'source',id:null}),pending=new Map(),renders=[];ctx.showPreview=()=>renders.push(ctx.preview.id);ctx.api=url=>new Promise(resolve=>pending.set(url,resolve));
 const first=ctx.openLibraryBook({id:a}),second=ctx.openLibraryBook({id:b});
 function resolve(id){pending.get('/api/library/book?id='+id)({id,title:id,origin:'source',pages:10,outputs:[]});pending.get('/api/file?id='+id)({id,name:id+'.pdf',state:'ready',format:'pdf',pages:10});}
 resolve(b);await second;resolve(a);await first;assert.equal(ctx.preview.id,b);assert.deepEqual(renders,[b]);
});

test('view changes refresh the shared caption without recreating a book',()=>{
 const {ctx,elements}=context({kind:'source',title:'Book'}),start=source.indexOf('function switchView(view){'),end=source.indexOf('\n',start);ctx.loadLibrary=()=>Promise.resolve();ctx.navigationRows=()=>[];vm.runInContext(source.slice(start,end),ctx);ctx.switchView('read');assert.equal(elements.previewLabel.textContent,'Book');assert.equal(elements.brand.textContent,c.app.name,'the application name is never replaced: the reader bar shows the title');
});
