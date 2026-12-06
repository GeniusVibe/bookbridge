// Text offsets are verified against the quote before a saved highlight is painted.
export function anchorRange(root,range,scope){
  if(!root?.contains(range.startContainer)||!root.contains(range.endContainer))return null;
  const before=root.ownerDocument.createRange();before.selectNodeContents(root);before.setEnd(range.startContainer,range.startOffset);
  const quote=range.toString(),start=before.toString().length;
  return quote.trim()?{scope,start,end:start+quote.length,quote}:null;
}
export function restoreRange(root,anchor){
  if(root.textContent.slice(anchor.start,anchor.end)!==anchor.quote)return null;
  const doc=root.ownerDocument,walk=doc.createTreeWalker(root,4),range=doc.createRange();
  let n,offset=0,started=false;
  while((n=walk.nextNode())){
    const end=offset+n.length;
    if(!started&&anchor.start<end){range.setStart(n,anchor.start-offset);started=true;}
    if(started&&anchor.end<=end){range.setEnd(n,anchor.end-offset);return range;}
    offset=end;
  }
  return null;
}
export function projectedRects(range,frame){
  const offset=frame?.getBoundingClientRect?.()||{left:0,top:0},k=frame?.offsetWidth&&offset.width?offset.width/frame.offsetWidth:1;
  const rects=Array.from(range.getClientRects()).filter(r=>r.width&&r.height).map(r=>({left:r.left*k+offset.left,top:r.top*k+offset.top,width:r.width*k,height:r.height*k}));
  // A range lists the box of every inline element inside it besides its text (bold, italic, anchor letters): a box lying in another one would paint a translucent highlight twice.
  const inside=(a,b)=>a.left>=b.left-.5&&a.top>=b.top-.5&&a.left+a.width<=b.left+b.width+.5&&a.top+a.height<=b.top+b.height+.5;
  return rects.filter((r,i)=>!rects.some((o,j)=>j!==i&&inside(r,o)&&(!inside(o,r)||j<i)));
}
// Prefer free space around every selected line; bounded fallback when none fits.
export function selectionMenuPosition(rects,size,bounds,gap=0){
  const clamp=(n,min,max)=>Math.max(min,Math.min(n,max));
  const left=bounds.left+gap,top=bounds.top+gap,right=Math.max(left,bounds.right-gap-size.width),bottom=Math.max(top,bounds.bottom-gap-size.height);
  const visible=rects.map(r=>({left:Math.max(r.left,bounds.left),top:Math.max(r.top,bounds.top),right:Math.min(r.left+r.width,bounds.right),bottom:Math.min(r.top+r.height,bounds.bottom)})).filter(r=>r.right>r.left&&r.bottom>r.top);
  if(!visible.length)return {left:clamp((bounds.left+bounds.right-size.width)/2,left,right),top:bottom};
  const box={...visible[0]};
  for(const r of visible){box.left=Math.min(box.left,r.left);box.top=Math.min(box.top,r.top);box.right=Math.max(box.right,r.right);box.bottom=Math.max(box.bottom,r.bottom);}
  const x=(box.left+box.right-size.width)/2,y=(box.top+box.bottom-size.height)/2;
  const candidates=[[x,box.top-gap-size.height],[x,box.bottom+gap],[box.left-gap-size.width,y],[box.right+gap,y],[left,top],[right,top],[left,bottom],[right,bottom]];
  let best,least=Infinity;
  for(const [x,y] of candidates){
    const point={left:clamp(x,left,right),top:clamp(y,top,bottom)};
    const overlap=visible.reduce((sum,r)=>sum+Math.max(0,Math.min(point.left+size.width,r.right)-Math.max(point.left,r.left))*Math.max(0,Math.min(point.top+size.height,r.bottom)-Math.max(point.top,r.top)),0);
    if(overlap<least){least=overlap;best=point;}if(!overlap)break;
  }
  return best;
}
