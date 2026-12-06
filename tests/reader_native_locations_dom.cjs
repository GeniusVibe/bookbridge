// Actual vendored EPUB.js/JSZip parsing and CFI indexing; no browser layout claim.
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require(process.env.BOOKBRIDGE_TEST_MODULES||path.resolve(__dirname,'../../../work/ui-test-tooling/node_modules/jsdom'));
const ROOT=path.resolve(__dirname,'..'),cfg=JSON.parse(fs.readFileSync(path.join(ROOT,'config.json'))).ui.reader;
async function verify(realFile){
 const dom=new JSDOM('',{runScripts:'outside-only',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
 w.setImmediate=setImmediate;w.clearImmediate=clearImmediate;w.eval(fs.readFileSync(path.join(ROOT,'static/reader/jszip/dist/jszip.min.js'),'utf8'));w.eval(fs.readFileSync(path.join(ROOT,'static/reader/epubjs/dist/epub.min.js'),'utf8'));
 const book=w.ePub({replacements:'none',allowScriptedContent:false});
 try{
  let binary;
  if(realFile)binary=new w.Uint8Array(fs.readFileSync(realFile)).buffer;
  else{
   const zip=new w.JSZip(),ids=[0,1,2];zip.file('mimetype','application/epub+zip');zip.file('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>');
   zip.file('book.opf','<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">fixture</dc:identifier><dc:title>Native locations</dc:title><dc:language>en</dc:language></metadata><manifest>'+ids.map(i=>'<item id="s'+i+'" href="s'+i+'.xhtml" media-type="application/xhtml+xml"/>').join('')+'</manifest><spine>'+ids.map(i=>'<itemref idref="s'+i+'"/>').join('')+'</spine></package>');
   for(const i of ids)zip.file('s'+i+'.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Section '+i+'</title></head><body><p>'+('Chapter '+i+' — English Русский 日本語. ').repeat(200)+'</p></body></html>');
   binary=await zip.generateAsync({type:'arraybuffer'});
  }
  let openTimer;const loaded=[];for(const [key,promise] of Object.entries(book.loaded))promise.then(()=>loaded.push(key));try{await Promise.race([(async()=>{await book.open(binary,'binary');await book.ready;})(),new Promise((_,reject)=>{openTimer=setTimeout(()=>reject(Error('Native open timeout; loaded='+loaded.join(','))),5000);})]);}finally{clearTimeout(openTimer);}let cached=null,writes=0,generations=0;const nativeGenerate=book.locations.generate.bind(book.locations);book.locations.generate=async chars=>{generations++;return nativeGenerate(chars);};
  w.BookBridge={request:async(url,body)=>{if(body){cached=JSON.parse(JSON.stringify(body.locations));writes++;}return {key:'c'.repeat(64),locations:cached};}};
  w.eval(fs.readFileSync(path.join(ROOT,'static/reader/session.mjs'),'utf8').replace(/^export /gm,'')+'\nwindow.restoreIndex=restoreReaderIndex;');
  const errors=[],args={kind:'source',id:'a'.repeat(32),reader:cfg,book,active:()=>true,onError:e=>errors.push(e.message)};
  assert.equal(await w.restoreIndex(args),true);const locations=JSON.parse(book.locations.save());assert.ok(locations.length>2);assert.equal(generations,1);assert.equal(writes,1);book.locations.load([]);
  assert.equal(await w.restoreIndex(args),true);assert.equal(generations,1);assert.equal(writes,1);assert.deepEqual(errors,[]);
  for(const percent of [0,.25,.5,.75,1]){
   const cfi=book.locations.cfiFromPercentage(percent),range=await book.getRange(cfi);assert.match(cfi,/^epubcfi\(/);assert.ok(range.startContainer.textContent);const actual=book.locations.percentageFromCfi(cfi);assert.ok(actual>=0&&actual<=1);assert.ok(book.spine.get(cfi));
  }
  return {sections:book.spine.spineItems.length,locations:locations.length};
 }finally{book.destroy();w.close();}
}
test('native EPUB text index supports Unicode and 0–100% jumps without rendering every page',async()=>{assert.equal((await verify()).sections,3);});
if(process.env.BOOKBRIDGE_NATIVE_EPUB)test('native EPUB index resolves the real prepared book',async()=>{const result=await verify(process.env.BOOKBRIDGE_NATIVE_EPUB);assert.ok(result.sections>0);console.log('Real prepared EPUB:',JSON.stringify(result));});
