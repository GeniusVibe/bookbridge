// Uploaded fonts for book text only. Chapter CSP allows fonts from blob: and data: alone, so the bytes are fetched here
// and reach the chapter as a blob URL; the interface document never receives a @font-face.
const installed=new WeakSet(),ID=/^[a-f0-9]{64}$/;

const faceCss=(family,url,css)=>`@font-face{font-family:"${family}";src:url("${url}") format("${css}");font-display:swap;}`;

export async function install({addon}){
  if(!addon?.enabled||installed.has(document))return;
  installed.add(document);
  const L=addon.labels,bridge=window.BookBridge,urls=new Map();
  let fonts=[],rows=[],rendered=()=>{},failed=false;
  const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
  function toRow(font){
    const family=addon.family_prefix+font.id,row={id:addon.id_prefix+font.id,label:[font.name,font.style].filter(Boolean).join(' '),stack:`"${family}", ${addon.fallback_stack}`,force:true,face:null,source:font,async prepare(){
      if(row.face)return;
      let url=urls.get(font.id);
      if(!url){
        const response=await fetch('/api/reader_fonts/file?id='+font.id,{credentials:'same-origin'});
        if(!response.ok)throw Error(L.error);
        url=URL.createObjectURL(await response.blob());urls.set(font.id,url);
      }
      row.face=faceCss(family,url,font.css);
    }};
    return row;
  }
  function accept(list){
    if(!Array.isArray(list))throw Error(L.error);
    fonts=list.filter(font=>ID.test(font?.id));
    rows=fonts.map(font=>rows.find(row=>row.source.id===font.id)||toRow(font));
    for(const [id,url] of urls)if(!fonts.some(font=>font.id===id)){URL.revokeObjectURL(url);urls.delete(id);}
    rendered();
  }
  try{accept((await bridge.request('/api/reader_fonts/list',undefined,L.error)).fonts);}
  catch(error){console.warn('Reader fonts load failed:',error.name);failed=true;}

  function panel({select,refresh,current}){
    const box=make('div',null,'reader-setting'),input=make('input'),add=make('button',L.upload,'quiet'),list=make('div',null,'reader-setting'),hint=make('p',L.hint,'reader-setting-hint'),status=make('p');
    input.type='file';input.hidden=true;input.accept=addon.formats.flatMap(f=>[f.ext,f.mime]).join(',');add.type='button';add.onclick=()=>input.click();
    status.setAttribute('role','status');status.hidden=true;
    const say=text=>{status.textContent=text;status.hidden=!text;};
    const fail=error=>{console.warn('Reader font action failed:',error.name);say(error.message||L.error);};
    async function upload(file){
      if(file.size>addon.max_bytes)return say(bridge.text(L,'too_large',{limit:Math.floor(addon.max_bytes/1048576)}));
      add.disabled=true;say(L.uploading);
      try{
        const response=await fetch('/api/reader_fonts/upload',{method:'POST',body:file,credentials:'same-origin',headers:{'Content-Type':'application/octet-stream'}});
        let data=null;try{data=await response.json();}catch{}
        if(!response.ok||!data?.font)throw Error(data?.error||L.error);
        accept(data.fonts);refresh();
        const row=rows.find(r=>r.source.id===data.font.id);await row.prepare();select(row.id);say(data.duplicate?L.duplicate:L.uploaded);
      }catch(error){fail(error);}
      finally{add.disabled=false;input.value='';}
    }
    async function remove(row){
      try{
        const data=await bridge.request('/api/reader_fonts/remove',{id:row.source.id},L.error);
        if(current()===row.id)select(null);
        accept(data.fonts);refresh();say('');
      }catch(error){fail(error);}
    }
    input.onchange=()=>{if(input.files?.[0])upload(input.files[0]);};
    rendered=()=>list.replaceChildren(...rows.map(row=>{
      const line=make('div',null,'reader-choices'),b=make('button');b.type='button';bridge.icon(b,'trash',bridge.text(L,'remove',{name:row.label}));b.onclick=()=>remove(row);
      line.append(make('span',row.label,'reader-setting-label'),b);return line;
    }));
    rendered();if(failed)say(L.error);box.append(input,add,list,hint,status);return box;
  }
  bridge.readerFonts={rows:()=>rows,panel};
  window.addEventListener('pagehide',e=>{if(!e.persisted){for(const url of urls.values())URL.revokeObjectURL(url);urls.clear();for(const row of rows)row.face=null;}});
}
