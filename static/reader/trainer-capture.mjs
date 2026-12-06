// Reader addon: «В тренер» in the selection menu. The sentence and the place come from the open book; the translation is asked of the server.
let installed=false;
const BLOCK='p,li,blockquote,dd,dt,td,th,h1,h2,h3,h4,h5,h6,div',END=/[.!?…]["'”’)\]]*(?=\s|$)/,START=/[.!?…]["'”’)\]]*\s+/g;
// The sentence around text[start,end], cut to a window of `limit` characters centred on the selection when it is longer.
export function sentenceAround(text,start,end,limit){
  let from=0,to=text.length;
  for(const m of text.slice(0,start).matchAll(START))from=m.index+m[0].length;
  const tail=END.exec(text.slice(Math.max(start,end-1)));if(tail)to=Math.max(start,end-1)+tail.index+tail[0].length;
  let s=text.slice(from,to);
  if(s.length>limit){const at=Math.max(0,start-from-Math.floor((limit-(end-start))/2)),stop=at+limit-2;s=(at?'…':'')+s.slice(at,stop)+(stop<s.length?'…':'');}
  return s.replace(/\s+/g,' ').trim();
}
function contextOf({range,root},limit){
  if(!range||!root?.contains(range.startContainer))return '';
  const node=range.startContainer,found=(node.nodeType===1?node:node.parentElement)?.closest(BLOCK),block=found&&root.contains(found)?found:root;
  const before=range.cloneRange();before.selectNodeContents(block);before.setEnd(range.startContainer,range.startOffset);
  const start=before.toString().length;
  return sentenceAround(block.textContent,start,start+range.toString().length,limit);
}
export async function install({addon,kind,id}){
  if(installed||!addon?.enabled||kind!=='source')return;
  const L=addon.labels||{},o=addon.capture||{},B=window.BookBridge;
  for(const k of ['action','saving','saved','saved_no_translation','error','too_long'])if(!L[k]?.trim())throw Error('Invalid trainer labels');
  for(const k of ['term_max_chars','context_max_chars','message_ms'])if(!Number.isInteger(o[k])||o[k]<=0)throw Error('Invalid trainer options');
  installed=true;
  let place=null,timer;const note=document.getElementById('message');
  window.addEventListener(B.events.location,e=>{place=e.detail?.location||place;});
  const say=text=>{if(!note)return;note.textContent=text;clearTimeout(timer);timer=setTimeout(()=>{if(note.textContent===text)note.textContent='';},o.message_ms);};
  async function run(detail){
    const term=String(detail.text||'').replace(/\s+/g,' ').trim();
    if(!term)return;
    if(term.length>o.term_max_chars){say(B.text(L,'too_long',{count:o.term_max_chars}));return;}
    const context=contextOf(detail,o.context_max_chars),page=/^pdf:(\d+)$/.exec(detail.scope||''),position=page?{type:'pdf_page',value:Number(page[1])-1}:place&&{...place};
    say(L.saving);
    try{
      const r=await B.request('/api/trainer/capture',{term,context,book_id:id,position},L.error);
      say(r.translated?B.text(L,'saved',{term:r.card.term,translation:r.card.translation}):B.text(L,'saved_no_translation',{term:r.card.term,reason:r.error||''}));
    }catch(e){say(L.error+(e?.message&&e.message!==L.error?': '+e.message:''));}
  }
  B.selectionActions=B.selectionActions||[];B.selectionActions.push({id:'trainer',label:L.action,icon:'cards',run});
}
