// EPUB.js leaves display() pending when a resize replaces the view or a chapter fails, so the shown page is the answer.
export const shown=(rendition,target)=>new Promise((resolve,reject)=>{rendition.once('relocated',resolve);rendition.once('displayerror',reject);rendition.display(target).then(resolve,reject);});

// One hidden rendition with the visible page's size, spread and theme: the scrubber shows it scaled down.
export function createPagePreview({book,host,limit,layout,prepare}){
  const sheet=document.createElement('div'),page=document.createElement('div');sheet.className='reader-preview-sheet';sheet.append(page);
  let view=null,key='';
  const close=()=>{try{view?.destroy();}catch{}view=null;key='';};
  return {close,async show(target){
    const box=layout(),next=JSON.stringify(box);
    if(next!==key){
      close();key=next;
      const scale=Math.min(limit.width/box.outer.width,limit.height/box.outer.height);
      Object.assign(host.style,{width:box.outer.width*scale+'px',height:box.outer.height*scale+'px'});
      // EPUB.js measures with getBoundingClientRect, so the sheet shrinks only after the first page is laid out.
      Object.assign(sheet.style,{width:box.outer.width+'px',height:box.outer.height+'px',transform:'none',visibility:'hidden'});
      Object.assign(page.style,{left:box.inner.left+'px',top:box.inner.top+'px',width:box.inner.width+'px',height:box.inner.height+'px'});
      if(!sheet.isConnected)host.replaceChildren(sheet);
      const main=book.rendition;view=book.renderTo(page,{manager:'default',flow:'paginated',width:box.inner.width,height:box.inner.height,spread:box.spread,minSpreadWidth:0,allowScriptedContent:false,allowPopups:false});book.rendition=main;prepare(view);
      // A first page that fails leaves no half-built rendition behind, or the sheet would stay hidden for this layout.
      try{await shown(view,target);}catch(error){close();throw error;}
      Object.assign(sheet.style,{transform:`scale(${scale})`,visibility:''});return sheet;
    }
    // The scrubber replaces the box's content on an error or an image, so the sheet is put back when it is missing.
    if(!sheet.isConnected)host.replaceChildren(sheet);
    await shown(view,target);return sheet;
  }};
}
