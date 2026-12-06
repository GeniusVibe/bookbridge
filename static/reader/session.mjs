async function readReaderData(url,reader,message){
  const control=new AbortController(),deadline=setTimeout(()=>control.abort(),reader.navigation.state_timeout_ms);
  try{return await window.BookBridge.request(url,undefined,message,{signal:control.signal});}finally{clearTimeout(deadline);}
}

// One per-document persistence queue for both engines; server state is authoritative.
export async function openReaderSession({kind,id,engine,reader,onError,onSaved=()=>{}}){
  const writer=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  const scope={kind,id,engine},url='/api/reader/state',L=reader.labels,key=engine==='epub'?'font_size':'scale',keys=engine==='epub'?[key,'paper','zoom']:[key,'paper'];
  const defaults={paper:engine==='epub'?reader.paper.default:reader.paper.default_fixed,...(engine==='epub'?{zoom:1}:{}),[key]:engine==='epub'?reader.epub.font_default:reader.navigation.pdf_fit_by_mode[reader.default_mode]};
  let settings={},dirty={},seq=0,timer,inflight=0,applied=0,version=0,overrides=new Set();
  const valid=data=>{
    if(!data||!data.settings||typeof data.settings!=='object'||Array.isArray(data.settings)||!Number.isSafeInteger(data.seq)||data.seq<0||!Array.isArray(data.overrides)||data.overrides.some(k=>!keys.includes(k))||!(data.seq===0&&data.writer===null||typeof data.writer==='string'&&/^[a-f0-9]{32}$/.test(data.writer)))throw Error(L.state_error);
    const v=data.settings;if(Object.keys(v).length!==keys.length||Object.keys(v).some(k=>!keys.includes(k))||!reader.paper.formats.some(p=>p.id===v.paper))throw Error(L.state_error);
    if(engine==='epub'&&(!Number.isInteger(v.font_size)||v.font_size<reader.epub.font_min||v.font_size>reader.epub.font_max||!(v.zoom>=reader.zoom.min&&v.zoom<=reader.zoom.max)))throw Error(L.state_error);
    if(engine==='pdf'&&!(['page-fit','page-width'].includes(v.scale)||Number.isFinite(v.scale)&&v.scale>=reader.navigation.pdf_zoom_min&&v.scale<=reader.navigation.pdf_zoom_max))throw Error(L.state_error);
    return data;
  };settings={...defaults};
  try{const data=valid(await readReaderData(url+'?'+new URLSearchParams(scope),reader,L.state_error));settings=data.settings;overrides=new Set(data.overrides||[]);if(data.warning)onError(Error(L.state_error));}catch(e){console.warn('Reader state load failed:',e.name);onError(e.name==='AbortError'?Error(L.state_error):e);}
  async function flush(leaving){
    clearTimeout(timer);if(!Object.keys(dirty).length)return;
    // Each revision carries the full override snapshot: reordered multi-field writes cannot lose a field.
    const changes=Object.fromEntries(keys.map(k=>[k,overrides.has(k)?settings[k]:null])),changed=version;dirty={};const sent=++seq;inflight++;
    try{
      const data=valid(await window.BookBridge.request(url,{...scope,writer,seq:sent,changes},L.save_error,{keepalive:leaving===true}));
      if(data.writer!==writer||data.seq<sent)throw Error(L.save_error);
      if(data.seq>applied)applied=data.seq;if(changed===version)onSaved();
    }catch(e){console.warn('Reader state save failed:',e.name);if(sent>applied&&changed===version){dirty={...changes,...dirty};onError(e);}}
    finally{inflight--;}
  }
  const hide=()=>{clearTimeout(timer);flush(true);};window.addEventListener('pagehide',hide);
  return {get settings(){return settings;},has:key=>overrides.has(key),set(name,value){if(!keys.includes(name))throw Error(L.save_error);if(value===null)overrides.delete(name);else overrides.add(name);version++;settings={...settings,[name]:value===null?defaults[name]:value};dirty[name]=value;clearTimeout(timer);timer=setTimeout(flush,reader.save_delay_ms);},flush,get pending(){return inflight+Object.keys(dirty).length;}};
}

function validReaderLocations(book,locations){
  const CFI=window.ePub?.CFI;if(typeof CFI!=='function')return false;
  const parsed=locations.map(c=>new CFI(c));
  return parsed.every((c,i)=>book.spine.get(locations[i])&&(i===0||c.compare(parsed[i-1],c)<=0));
}

// A disposable native index is read only after first display; cache failures never block reading.
export async function restoreReaderIndex({kind,id,reader,book,active,onError,validate=locations=>validReaderLocations(book,locations)}){
  const url='/api/reader/index',L=reader.labels;let key=null;
  try{
    const data=await readReaderData(url+'?'+new URLSearchParams({kind,id}),reader,L.index_cache_error);
    if(!active())return false;
    if(!data||!(/^[a-f0-9]{64}$/).test(data.key))throw Error(L.index_cache_error);key=data.key;
    if(data.locations!==null){if(!Array.isArray(data.locations)||!data.locations.length||!validate(data.locations))throw Error(L.index_cache_error);book.locations.load(data.locations);return true;}
  }catch(e){if(!active())return false;console.warn('Reader index load failed:',e.name);onError(e);}
  if(!active())return false;
  book.locations.load([]);const locations=await book.locations.generate(reader.navigation.location_chars);
  if(!active()||!locations.length)return false;
  if(key&&new Blob([JSON.stringify({key,locations},null,2)]).size<=reader.navigation.index_cache_max_bytes){
    try{await window.BookBridge.request(url,{kind,id,key,locations},L.index_cache_error);}catch(e){if(active()){console.warn('Reader index save failed:',e.name);onError(e);}}
  }
  return active();
}
