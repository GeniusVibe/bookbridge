// Partial bold for the displayed copy of a reflowable EPUB section. The serialized section is marked before it reaches
// the iframe: section.document stays pristine for search and the location index, and pages are laid out only once.
const installed=new WeakSet(),patched=new WeakSet(),XHTML='http://www.w3.org/1999/xhtml';
const pauseTask=()=>new Promise(resolve=>setTimeout(resolve));

export function anchorRules(addon){
  const letters=addon.scripts.map(name=>`\\p{Script=${name}}`).join(''),joiners=addon.word_joiners.map(code=>`\\u{${code}}`).join('');
  return {...addon,word:new RegExp(`[${letters}][${letters}\\p{M}${joiners}]*`,'gu'),letter:/\p{L}[\p{M}\p{Cf}]*/gu,skip:addon.skip_tags.join(',')};
}

// Counts letters with their marks, so a decomposed "й" is one unit and a cut never lands inside a character.
function anchorEnd(word,rules){
  const letters=[...word.matchAll(rules.letter)];
  if(letters.length<rules.min_word_letters)return 0;
  const last=letters[Math.min(rules.max_anchor_letters,Math.ceil(letters.length*rules.ratio))-1];
  return last.index+last[0].length;
}

// One wrapper replaces one text node, so the parent keeps its child count, and one text role keeps the run a single
// stop for VoiceOver: a screen reader meets the words whole. The wrapper adds no text and hides none.
export async function markDocument(doc,rules,pause=pauseTask){
  const root=doc.querySelector('body');if(!root)return 0;
  const walker=doc.createTreeWalker(root,4),nodes=[];
  while(walker.nextNode())nodes.push(walker.currentNode);
  const span=()=>{const n=doc.createElementNS(XHTML,'span');n.setAttribute('class',rules.class_name);return n;};
  let marked=0,words=0;
  for(const node of nodes){
    const parent=node.parentElement;
    if(parent.namespaceURI!==XHTML||parent.closest(rules.skip))continue;
    const text=node.data;let last=0,run=null;
    for(const match of text.matchAll(rules.word)){
      const end=anchorEnd(match[0],rules);
      if(end){
        if(!run){run=span();run.setAttribute('role',rules.text_role);}
        if(match.index>last)run.append(text.slice(last,match.index));
        const strong=span();last=match.index+end;strong.textContent=text.slice(match.index,last);run.append(strong);
      }
      if(++words>=rules.chunk_words){words=0;await pause();}
    }
    if(run){if(last<text.length)run.append(text.slice(last));node.replaceWith(run);marked++;}
  }
  return marked;
}

export async function markedCopy(html,rules,pause=pauseTask){
  const doc=new DOMParser().parseFromString(html,'application/xhtml+xml');
  if(doc.querySelector('parsererror')||!await markDocument(doc,rules,pause))return null;
  // No ">" here: the iframe receives the text through the HTML parser, where an escaped combinator stays escaped.
  const style=doc.createElementNS(XHTML,'style');style.textContent=`.${rules.class_name} .${rules.class_name}{font-weight:${rules.font_weight};}`;
  (doc.querySelector('head')||doc.documentElement).append(style);
  return new XMLSerializer().serializeToString(doc);
}

// EPUB.js 0.3.93 cannot carry this through ignoreClass: Mapping and the selected event build a CFI without it, rendition
// passes it only to locationOf, and toRange then indexes wrappers as text and elements. So the class itself learns that
// a wrapper stands for the text node it replaced, for every caller; documents without wrappers keep the original code.
export function cfiSeam(CFI,className){
  const P=CFI.prototype;if(patched.has(P))return;patched.add(P);
  const {fromRange,step,position,toRange}=P,seen=new WeakMap();
  const marked=doc=>{let value=seen.get(doc);if(value===undefined)seen.set(doc,value=!!doc.querySelector('.'+className));return value;};
  const wrapper=node=>node?.nodeType===1&&node.classList.contains(className);
  const outer=node=>{let n=node.nodeType===3?node.parentNode:node,top=null;while(wrapper(n)){top=n;n=n.parentNode;}return top;};
  const text=node=>node.nodeType===3||wrapper(node);
  const point=(container,offset)=>{
    const head=outer(container);if(!head)return [container,offset];
    const before=head.ownerDocument.createRange();before.setStart(head,0);before.setEnd(container,offset);
    let first=head;while(first.nodeType!==3)first=first.firstChild;
    return [first,before.toString().length];
  };
  P.fromRange=function(range,base,ignore){
    if(!marked(range.startContainer.ownerDocument||range.startContainer))return fromRange.call(this,range,base,ignore);
    const [startContainer,startOffset]=point(range.startContainer,range.startOffset),[endContainer,endOffset]=point(range.endContainer,range.endOffset);
    return fromRange.call(this,{startContainer,startOffset,endContainer,endOffset,collapsed:startContainer===endContainer&&startOffset===endOffset},base);
  };
  P.step=function(node){return marked(node.ownerDocument)&&wrapper(node)?undefined:step.call(this,node);};
  P.position=function(node){
    if(!marked(node.ownerDocument))return position.call(this,node);
    const head=outer(node)||node,peers=[...head.parentNode.childNodes];
    return (head===node&&node.nodeType===1?peers.filter(n=>n.nodeType===1&&!wrapper(n)):peers.filter(text)).indexOf(head);
  };
  const walk=(steps,doc)=>{
    let node=doc.documentElement;
    for(const s of steps){
      node=s.type==='text'?[...node.childNodes].filter(text)[s.index]:s.id?doc.getElementById(s.id):[...node.children].filter(n=>!wrapper(n))[s.index];
      if(!node)return null;
    }
    return node;
  };
  // A start belongs to the character after the boundary, an end to the one before it, as in the unsplit text node.
  const locate=(node,offset,end)=>{
    if(!wrapper(node))return [node,Math.min(offset,node.nodeType===3?node.length:node.childNodes.length)];
    const leaves=node.ownerDocument.createTreeWalker(node,4);let left=offset,leaf=null;
    while(leaves.nextNode()){leaf=leaves.currentNode;if(left<leaf.length||end&&left===leaf.length)return [leaf,left];left-=leaf.length;}
    return [leaf,leaf.length];
  };
  P.toRange=function(doc,ignore){
    const target=doc||document;
    if(!marked(target))return toRange.call(this,doc,ignore);
    const start=this.range?this.start:this.path,steps=segment=>this.range?this.path.steps.concat(segment.steps):segment.steps,head=walk(steps(start),target);
    if(!head)return null;
    const range=target.createRange();range.setStart(...locate(head,start.terminal.offset??0,false));
    const tail=this.range?walk(steps(this.end),target):null;
    if(tail)range.setEnd(...locate(tail,this.end.terminal.offset??0,true));
    return range;
  };
}

export async function install({addon}){
  if(!addon?.enabled||installed.has(document))return;
  installed.add(document);
  const rules=anchorRules(addon),runs=new WeakMap(),root=document.documentElement,bridge=window.BookBridge;
  cfiSeam(window.ePub.CFI,addon.class_name);
  (bridge.epubBook??=[]).push(book=>{
    if(book.package?.metadata?.layout==='pre-paginated')return;
    book.spine.hooks.serialize.register((output,section)=>{
      const run=(runs.get(section)||0)+1;runs.set(section,run);
      if(root.dataset.readerAnchors!=='true'||section.properties?.includes('rendition:layout-pre-paginated'))return;
      // A later render of this section owns section.output; a failure leaves the plain copy readable.
      return markedCopy(section.output,rules).then(html=>{if(html&&runs.get(section)===run)section.output=html;}).catch(error=>console.warn('Anchor letters failed:',error?.name));
    });
  });
}
