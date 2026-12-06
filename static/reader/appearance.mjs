// Optional reading appearance. Themes reach every engine through shared tokens;
// typography reaches only chapters of engines that declare themselves reflowable.
const installed=new WeakSet(),STYLE='bookbridge-appearance';
const KEEP=':not(code):not(pre):not(kbd):not(samp):not(tt)';

export function chapterCss({theme,font,spacing,align,hyphens,fixed=false}){
  const rules=[`html,body{background:${theme.surface}!important;color:${theme.ink}!important;}`];
  if(theme.dark)rules.push(`body *:not(img):not(svg):not(image){color:inherit!important;background-color:transparent!important;border-color:${theme.border}!important;}`,`a,a *{color:${theme.ink}!important;}`);
  if(fixed)return rules.join('\n');
  if(font.face)rules.push(font.face);
  rules.push(font.force?`body,body *${KEEP}{font-family:${font.stack}!important;}`:`body{font-family:${font.stack};}`);
  rules.push(`body,p,li,dd,dt,blockquote,div{line-height:${spacing.line_height}!important;}`);
  if(align.id!=='book')rules.push(`p,li,blockquote{text-align:${align.id}!important;}`);
  if(hyphens)rules.push('p,li,blockquote{-webkit-hyphens:auto;hyphens:auto;}');
  return rules.join('\n');
}

export async function install({addon,reader}){
  if(!addon?.enabled||installed.has(document))return;
  const L=addon.labels,root=document.documentElement,bridge=window.BookBridge;
  if(!L?.open?.trim()||!Array.isArray(addon.themes)||!addon.defaults||!addon.auto_themes)throw Error('Invalid appearance configuration');
  installed.add(document);
  const reflowable=reader.engines.find(e=>e.id===root.dataset.readerEngine)?.reflowable===true;
  const custom=reflowable?bridge.readerFonts:null,anchors=reflowable?reader.addons?.find(a=>a.id==='anchors'&&a.enabled):null;
  const catalog={theme:addon.themes,get font(){return [...addon.fonts,...(custom?.rows()||[])];},spacing:addon.spacings,margin:addon.margins,align:addon.aligns};
  const pick=(key,value)=>catalog[key].find(row=>row.id===value);
  const defaults={...addon.defaults,anchors:anchors?.default_enabled===true};
  const scheme=window.matchMedia?.('(prefers-color-scheme: dark)');
  let overrides={},values={...defaults},tokens={},failed=false;
  const control=new AbortController(),deadline=setTimeout(()=>control.abort(),reader.navigation.state_timeout_ms);
  try{
    const data=await bridge.request('/api/reader/appearance',undefined,L.error,{signal:control.signal});
    if(!data?.values||!data.overrides||!data.tokens)throw Error(L.error);
    ({overrides,values,tokens}=data);values={...defaults,...values};
  }catch(error){console.warn('Reader appearance load failed:',error.name);failed=true;}
  finally{clearTimeout(deadline);}
  try{await pick('font',values.font)?.prepare?.();}catch(error){console.warn('Reader font load failed:',error.name);failed=true;}

  const theme=()=>pick('theme',values.theme==='auto'?addon.auto_themes[scheme?.matches?'dark':'light']:values.theme);
  const chapters=new Map();
  function style(doc,fixed){
    let node=doc.getElementById(STYLE);
    if(!node){node=doc.createElement('style');node.id=STYLE;(doc.head||doc.documentElement).append(node);}
    node.textContent=chapterCss({theme:theme(),font:pick('font',values.font)||pick('font',defaults.font),spacing:pick('spacing',values.spacing),align:pick('align',values.align),hyphens:values.hyphens,fixed});
  }
  function paint(){
    const row=theme();
    for(const [name,value] of Object.entries(tokens[row.id]||{}))root.style.setProperty('--'+name,value);
    root.style.setProperty('--reader-page-filter',row.page_filter);root.style.setProperty('--reader-desk',row.desk);root.style.colorScheme=row.dark?'dark':'light';
    root.dataset.readerTheme=row.id;root.dataset.readerDark=String(row.dark);
    if(reflowable)root.dataset.readerMeasure=String(pick('margin',values.margin).measure_em);
    if(anchors)root.dataset.readerAnchors=String(values.anchors===true);
    for(const [doc,fixed] of chapters){if(doc.defaultView)style(doc,fixed);else chapters.delete(doc);}
  }
  paint();
  for(const name of [bridge.events.contentReady,bridge.events.contentStyle])window.addEventListener(name,e=>{const doc=e.detail?.root?.ownerDocument;if(doc){chapters.set(doc,e.detail.fixed===true);style(doc,e.detail.fixed===true);}});
  // reflow:false lets an engine repaint colours without losing its place or re-paginating.
  const announce=reflow=>window.dispatchEvent(new CustomEvent(bridge.events.appearance,{detail:{reflow}}));
  scheme?.addEventListener?.('change',()=>{if(values.theme==='auto'){paint();announce(false);sync();}});

  const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
  const icon=(name,label)=>{const n=make('button');n.type='button';return bridge.icon(n,name,label);};
  const {dialog,content:body}=bridge.dialog({title:L.open,className:'reader-dialog reader-appearance',id:'readerAppearance'});
  const status=make('p',failed?L.error:'');status.setAttribute('role','status');status.hidden=!failed;
  const groups=[];
  let sending=false,queued=false;
  async function save(){
    queued=true;if(sending)return;sending=true;
    try{while(queued){queued=false;await bridge.request('/api/reader/appearance',{overrides:{...overrides}},L.error);}status.hidden=true;}
    catch(error){console.warn('Reader appearance save failed:',error.name);status.textContent=L.error;status.hidden=false;}
    finally{sending=false;}
  }
  function change(key,value){
    if(values[key]===value)return;
    if(value===defaults[key])delete overrides[key];else overrides[key]=value;
    values={...values,[key]:value};paint();sync();announce(key!=='theme');save();
  }
  function sync(){for(const {key,node}of groups)for(const b of node.children)b.setAttribute('aria-pressed',String(b.dataset.value===values[key]));hyphens.checked=values.hyphens;anchorBox.checked=values.anchors===true;}
  function section(label,control){const row=make('div',null,'reader-setting');row.setAttribute('role','group');row.setAttribute('aria-label',label);row.append(make('span',label,'reader-setting-label'),control);return row;}
  function choices(key,label,decorate){
    const node=make('div',null,'reader-choices');
    const fill=()=>node.replaceChildren(...catalog[key].map(row=>{const b=make('button',row.label);b.type='button';b.dataset.value=row.id;decorate?.(b,row);b.onclick=()=>row.prepare?row.prepare().then(()=>change(key,row.id),()=>{status.textContent=L.error;status.hidden=false;}):change(key,row.id);return b;}));
    fill();groups.push({key,node,fill});return section(label,node);
  }
  const swatch=(b,row)=>{b.classList.add('reader-swatch');if(row.id!=='auto'){b.style.setProperty('--swatch-surface',row.surface);b.style.setProperty('--swatch-ink',row.ink);}};
  // Size stays owned by the engine: this row presses the same buttons as the book options dialog.
  const size=make('div',null,'reader-zoom'),value=make('output');
  const readSize=()=>{value.textContent=document.getElementById('zoom')?.selectedOptions?.[0]?.textContent||'';for(const [b,id]of steps)b.disabled=!!document.getElementById(id)?.disabled;};
  const steps=[['smaller','minus'],['larger','plus']].map(([id,name])=>{const b=icon(name,reader.labels[id]);b.onclick=()=>{document.getElementById(id)?.click();readSize();};return [b,id];});
  size.append(steps[0][0],value,steps[1][0]);
  const hyphens=make('input');hyphens.type='checkbox';hyphens.onchange=()=>change('hyphens',hyphens.checked);
  const hyphenRow=make('label',null,'reader-check');hyphenRow.append(hyphens,make('span',L.hyphens));
  const anchorBox=make('input');anchorBox.type='checkbox';anchorBox.onchange=()=>change('anchors',anchorBox.checked);
  const anchorRow=make('label',null,'reader-check');anchorRow.append(anchorBox,make('span',anchors?.labels.toggle));
  const reset=make('button',L.reset,'quiet');reset.type='button';
  reset.onclick=()=>{overrides={};values={...defaults};paint();sync();announce(true);save();};
  // The sheet format stays owned by the shared paper control: this row only presses it.
  const paperSelect=document.getElementById('paperFormat'),sheet=make('div',null,'reader-choices'),syncSheet=()=>{for(const b of sheet.children)b.setAttribute('aria-pressed',String(b.dataset.value===paperSelect?.value));};
  for(const row of reader.paper.formats.filter(p=>reflowable||!p.ratio)){const b=make('button',row.label);b.type='button';b.dataset.value=row.id;b.onclick=()=>{paperSelect.value=row.id;paperSelect.dispatchEvent(new Event('change'));syncSheet();};sheet.append(b);}
  body.append(status,choices('theme',L.theme,swatch),section(L.size,size),section(L.sheet,sheet));
  if(reflowable){
    body.append(choices('font',L.font));
    if(custom)body.append(custom.panel({select:id=>change('font',id??defaults.font),current:()=>values.font,refresh(){groups.find(g=>g.key==='font').fill();sync();}}));
    body.append(choices('spacing',L.spacing),choices('margin',L.margin),choices('align',L.align),hyphenRow);
    if(anchors)body.append(anchorRow,make('p',anchors.labels.hint,'reader-setting-hint'));
  }else body.append(make('p',L.fixed_hint,'reader-setting-hint'));
  body.append(reset);document.body.append(dialog);

  const open=icon('type',L.open);open.id='appearanceToggle';open.setAttribute('aria-haspopup','dialog');open.setAttribute('aria-controls','readerAppearance');
  open.onclick=()=>{sync();readSize();syncSheet();dialog.showModal();};
  document.querySelector('.reader-controls-gap')?.after(open);
  sync();
}
