// Меню читалки: ссылка на файл книги называется оригиналом, рядом отдельно заметки и копия с пометками. Что доступно, решает сервер.
export async function install({reader,addon,kind,id}){
  const link=document.getElementById('download'),group=link?.parentElement;
  if(kind!=='source'||!group||!/^[a-f0-9]{32}$/.test(id||''))return;
  const hint=document.createElement('p');hint.className='hint';group.after(hint);
  const row=item=>{
    const el=document.createElement(item.off?'button':'a');el.textContent=addon.labels[item.id];
    if(item.off){el.type='button';el.disabled=true;}else{el.href=item.href;el.download=item.name;}
    return el;
  };
  async function refresh(){
    link.textContent=reader.labels.download_original;  // движок пишет сюда общую подпись при запуске, поэтому после него
    try{
      const items=(await window.BookBridge.request('/api/library_archive/book?id='+id)).rows.filter(item=>item.id!=='original');
      group.replaceChildren(link,...items.map(row));hint.textContent=[...new Set(items.map(item=>item.off).filter(Boolean))].join(' ');
    }catch{group.replaceChildren(link);hint.textContent='';}
  }
  window.addEventListener(window.BookBridge.events.documentReady,refresh);
  document.getElementById('optionsToggle')?.addEventListener('click',refresh);
}
