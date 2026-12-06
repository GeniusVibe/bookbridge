// Ordered writes; the server owns the accepted location, this queue only pending work.
// Only the write sent as the page closes is keepalive: a page a new service worker has just claimed can leave keepalive requests hanging.
export function createPositionWriter({id,initial,delay,protocol,request,onError,onSaved=()=>{}}){
  const writer=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join(''),ordered=protocol===1;
  let latest=initial,saved=initial,seq=0,applied=0,active=0,timer,closed=false,lastValue,lastPromise;
  const valid=value=>typeof value==='string'&&/^epubcfi\(.+\)$/.test(value)&&!/[\x00-\x1f\x7f]/.test(value);
  if(!/^[a-f0-9]{32}$/.test(id||'')||!valid(initial)||!Number.isInteger(delay)||delay<0)throw Error('Invalid position writer configuration');
  function flush({final=false}={}){
    clearTimeout(timer);timer=null;
    if(closed&&!final||latest===saved&&!active&&!final)return Promise.resolve();
    if(active&&lastValue===latest&&!final)return lastPromise;
    if(active&&(!ordered||!final))return Promise.resolve();
    const value=latest,sent=++seq,location={type:'epub_cfi',value},body={id,location,...(ordered?{writer,seq:sent}:{})};active++;lastValue=value;
    let operation;try{operation=request(body,final);}catch(error){operation=Promise.reject(error);}
    lastPromise=Promise.resolve(operation).then(data=>{
      const receipt=ordered?data?.write:null,accepted=ordered?receipt?.location:data?.location;
      if(!accepted||accepted.type!=='epub_cfi'||!valid(accepted.value)||ordered&&(!receipt||typeof receipt.applied!=='boolean'||receipt.writer!==writer||!Number.isSafeInteger(receipt.seq)||receipt.seq<sent||receipt.seq===sent&&accepted.value!==value)||!ordered&&accepted.value!==value)throw Error('Invalid location receipt');
      const revision=ordered?receipt.seq:sent;if(revision>=applied){applied=revision;saved=accepted.value;if(!closed&&saved===latest)onSaved();}
    }).catch(error=>{console.warn('Reader position write failed:',error.name);if(!closed&&sent===seq)onError(error);})
    .finally(()=>{active--;if(latest!==value&&latest!==saved&&(!closed||!ordered))flush({final:closed});});
    return lastPromise;
  }
  return {update(value){if(closed)return;if(!valid(value))throw Error('Invalid location');latest=value;clearTimeout(timer);timer=setTimeout(flush,delay);},flush,close(){closed=true;clearTimeout(timer);},get pending(){return active+Number(latest!==saved);}};
}

const installed=new WeakSet();
export async function install({reader,addon,kind,id,locationProtocol}){
  if(kind!=='source'||!addon?.enabled||installed.has(document))return;
  if(!/^[a-f0-9]{32}$/.test(id||''))throw Error('Invalid book id');installed.add(document);
  const L=addon.labels,message=document.getElementById('message');let queue=null,capability=null,ownError='',stopped=false;
  const error=err=>{if(stopped)return;ownError=L.error+(err.message?.startsWith('HTTP ')?' · '+err.message:'');message.textContent=ownError;};
  const saved=()=>{if(!stopped&&message.textContent===ownError)message.textContent='';ownError='';};
  function start(value){
    queue=createPositionWriter({id,initial:value,delay:reader.save_delay_ms,protocol:locationProtocol,onError:error,onSaved:saved,request:(body,leaving)=>window.BookBridge.request('/api/library/location',body,L.error,{keepalive:leaving})});
    if(locationProtocol!==1){ownError=L.upgrade;message.textContent=ownError;}
  }
  const ready=e=>{
    if(queue)return;capability=null;const cap=e.detail;
    if(cap?.canSave!==true||typeof cap.currentLocation!=='function')return;
    capability=cap;
    try{const current=cap.currentLocation();if(current===null)return;if(current?.type!=='epub_cfi')throw Error('Invalid location');start(current.value);}catch(err){error(err);}
  };
  const location=e=>{if(!capability||!e.detail?.persist||e.detail.location?.type!=='epub_cfi')return;try{if(queue)queue.update(e.detail.location.value);else start(e.detail.location.value);}catch(err){error(err);}};
  const hide=e=>{queue?.flush({final:true});if(!e.persisted){stopped=true;queue?.close();window.removeEventListener(window.BookBridge.events.documentReady,ready);window.removeEventListener(window.BookBridge.events.location,location);window.removeEventListener('pagehide',hide);installed.delete(document);}};
  window.addEventListener(window.BookBridge.events.documentReady,ready);window.addEventListener(window.BookBridge.events.location,location);window.addEventListener('pagehide',hide);
}
