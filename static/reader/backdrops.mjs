// A picture set behind text only fits the size it was drawn for, so it moves above the text.
// A class and a pseudo-element leave the DOM, and with it every EPUB CFI, untouched.
const STYLE='reader-backdrops',LIFTED='reader-backdrop';
const CSS=`.${LIFTED}{display:block;width:auto!important;height:auto!important;background-image:none!important}
.${LIFTED}::before{content:'';display:block;width:100%;max-height:90vh;aspect-ratio:var(--reader-backdrop-ratio);margin-bottom:1em;background:var(--reader-backdrop) center/contain no-repeat;break-inside:avoid}
.${LIFTED} :is(tbody,tr,td,th){display:block;width:auto!important;height:auto!important}
.${LIFTED} :is(td,th)>br{display:none}
.${LIFTED} *{margin-inline:0!important;padding-inline:0!important;max-width:none!important}`;
export async function liftBackdrops(doc){
  const win=doc.defaultView,rows=[...doc.querySelectorAll('table,td,th,div,section,figure')].filter(node=>node.textContent.trim()&&/^url\(/.test(win.getComputedStyle(node).backgroundImage));
  if(!rows.length)return;
  await Promise.all(rows.map(async node=>{
    const image=win.getComputedStyle(node).backgroundImage,picture=new win.Image();picture.src=image.slice(5,-2);
    await picture.decode().catch(()=>{});
    node.style.setProperty('--reader-backdrop',image);node.style.setProperty('--reader-backdrop-ratio',String(picture.naturalWidth/picture.naturalHeight||1));node.classList.add(LIFTED);
  }));
  if(!doc.getElementById(STYLE)){const style=doc.createElement('style');style.id=STYLE;style.textContent=CSS;doc.head.append(style);}
}
