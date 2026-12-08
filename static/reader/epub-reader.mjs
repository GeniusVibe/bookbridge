import {openReaderSession,restoreReaderIndex} from './session.mjs';
import {configureReaderPaper} from './paper.mjs';
import {createReaderZoom} from './zoom.mjs';
import {createPagePreview,shown} from './page-preview.mjs';
import {liftBackdrops} from './backdrops.mjs';
import {setupReaderUI,createReaderInput,persistReaderPreferences,renderReaderToc,createReaderProgress,configureReaderZoom} from './ui.mjs';
// static/reader/epub-reader.mjs — EPUB reader controller (EPUB.js v0.3.93 + JSZip preloaded by trusted loader).
// Shared UI (index.html); iframe sandbox stays allow-same-origin without allow-scripts; allowScriptedContent:false.
// The first `limit` characters after a place in a chapter, without walking the rest of it.
function textFrom(range,body,limit){
  const walk=body.ownerDocument.createTreeWalker(body,4),start=range.startContainer,offset=range.startOffset;
  // The index cuts every so many characters: a page starts at the next whole word.
  let text=start.nodeType===3?start.data.slice(offset).replace(offset&&/\S/.test(start.data[offset-1])?/^\S+\s*/:'',''):'';
  walk.currentNode=start;while(text.length<limit&&walk.nextNode())text+=' '+walk.currentNode.data;
  return text;
}
const $ = id => document.getElementById(id);

let L = null,tornDown=false;
try {
  const params = new URLSearchParams(location.search), kind = params.get('kind'), id = params.get('id');
  if (!['source', 'output'].includes(kind) || !/^[a-f0-9]{32}$/.test(id || '')) throw Error(window.BookBridge.message('error_invalid_document_address'));

  const bookId=params.get('book')||id;
  if(!/^[a-f0-9]{32}$/.test(bookId))throw Error(window.BookBridge.message('error_invalid_book_address'));
  // Original document download endpoints (not the reader derivative).
  $('download').href = kind === 'source' ? `/api/source?id=${id}` : `/api/download?id=${id}`;

  const result=await window.BookBridge.preferences();
  const cfg = result && typeof result === 'object' ? result.reader : null;
  if (!cfg || typeof cfg !== 'object') throw Error(window.BookBridge.message('error_bad_server_response'));
  L = cfg.labels;
  // EPUB-specific labels are required configuration — no hardcoded fallbacks.
  const REQ = ['section', 'search_empty', 'searching', 'position_reset'];
  if (REQ.some(k => typeof L[k] !== 'string' || !L[k].trim())) throw Error(window.BookBridge.message('error_bad_server_response'));

  const EP = cfg.epub && typeof cfg.epub === 'object' ? cfg.epub : null;
  const isNum = v => typeof v === 'number' && Number.isFinite(v);
  if (!EP || !isNum(EP.font_min) || !isNum(EP.font_max) || !isNum(EP.font_step) || !isNum(EP.font_default) ||
      EP.font_min < 1 || EP.font_step <= 0 || EP.font_default < EP.font_min || EP.font_default > EP.font_max ||
      !Number.isInteger(EP.search_limit) || EP.search_limit < 1 ||
      !Number.isInteger(EP.open_timeout_ms) || EP.open_timeout_ms < 1) throw Error(window.BookBridge.message('error_bad_server_response'));

  const modeIds = (Array.isArray(cfg.modes) ? cfg.modes : []).map(m => m && m.id);
  if (!modeIds.includes(result.mode) || !spreadsOk()) throw Error(window.BookBridge.message('error_bad_server_response'));
  function spreadsOk() {return (Array.isArray(cfg.spreads) ? cfg.spreads : []).some(s => s && s.id === result.spread);}
  let curMode = result.mode, curSpread = result.spread, savedM = curMode, savedS = curSpread;

  const {mSel,sSel,tocPanel,tocItems,vc,footnoteItems,footnotesSection,footnotesTitle}=setupReaderUI({labels:L,modes:cfg.modes,spreads:cfg.spreads,mode:curMode,spread:curSpread,pageLabel:L.section,hostActions:cfg.host_actions,onError:showErr});

  // Single search results container inside the existing options dialog.
  const searchResults = document.createElement('div');
  searchResults.id = 'searchResults';
  $('readerOptions').querySelector('.dialog-content').append(searchResults);

  function showErr(err) {if(!tornDown)$('message').textContent = L.error + ((err && err.message) || String(err));}
  function notice(text) {if(!tornDown)$('message').textContent = text;}
  function noticeOnce(text) {
    // Do not clear a standing notice (e.g. position_reset) with transient empty messages.
    if (!tornDown&&$('message').textContent === L.opening) notice(text);
  }

  let appearanceWarning='';const sessionPromise=openReaderSession({kind,id:kind==='source'?bookId:id,engine:'epub',reader:cfg,onError:e=>{appearanceWarning=e.message;showErr(e);},onSaved:()=>{if($('message').textContent===L.error+appearanceWarning)notice('');appearanceWarning='';}});

  // Fetch the sanitized EPUB as binary; never open by URL.
  const br = await fetch(`/api/reader/book?id=${id}&kind=${kind}`, {credentials: 'same-origin'});
  if (!br.ok) throw Error('HTTP ' + br.status);
  const buf = await br.arrayBuffer();
  // Explicit open: the ePub(buf) constructor swallows open failures and book.ready can hang.
  const book = window.ePub({replacements: 'blobUrl', allowScriptedContent: false, allowPopups: false});
  {
    let openTimer;
    try {
      await Promise.race([
        (async () => {await book.open(buf, 'binary'); await book.ready;})(),
        new Promise((_, rej) => {openTimer = setTimeout(() => rej(Error(window.BookBridge.message('error_open_timeout'))), EP.open_timeout_ms);})
      ]);
    } finally {clearTimeout(openTimer);}
  }
  const spineCount = book.spine.spineItems.length, fixedLayout = book.package?.metadata?.layout === 'pre-paginated';
  // Addons reach the open book here, before anything renders.
  for (const prepare of window.BookBridge.epubBook || []) prepare(book);

  // Saved position (source documents only); failures are visible, not silent.
  let savedCfi = null, saveBlocked = false;
  if (kind === 'source') {
    const lr = await fetch(`/api/library/book?id=${bookId}`, {credentials: 'same-origin'});
    if (lr.ok) {
      const d = await lr.json();
      if (d && d.location && d.location.type === 'epub_cfi' && typeof d.location.value === 'string' && d.location.value) savedCfi = d.location.value;
    } else if (lr.status === 404 || lr.status === 400) {
      // Book not registered: do not auto-write a position later in this session.
      saveBlocked = true;
      notice(L.error + 'HTTP ' + lr.status);
    } else {
      throw Error('HTTP ' + lr.status);
    }
  }

  const session=await sessionPromise;let font = session.settings.font_size??EP.font_default;
  const clampFont = v => Math.min(EP.font_max, Math.max(EP.font_min, v));

  const MODES = {
    pages: {manager: 'default', flow: 'paginated'},
    vertical: {manager: 'continuous', flow: 'scrolled-doc'},
    horizontal: {manager: 'continuous', flow: 'paginated'}
  };
  if (!MODES[curMode]) throw Error(window.BookBridge.message('error_bad_server_response'));

  let rendition = null, gen = 0, lastCfi = null, restored = false,paper=null;
  let wide = innerWidth >= cfg.spread_min_width;
  let selText = '';
  let rebuilding = null, rebuildQueue = false, building = false;
  let indexed=false,lastLocation=null,screenRate=0,sectionLocations=null;
  // Until the text index is ready the scrubber walks chapters, so it never waits.
  const scrubTarget=value=>indexed?book.locations.cfiFromPercentage(value/cfg.navigation.progress_steps):book.spine.spineItems[value]?.href;
  const preview=()=>pagePreview??=createPagePreview({book,host:progress.surface,limit:{width:cfg.navigation.preview_width,height:cfg.navigation.preview_height},prepare:view=>{
    view.hooks.content.register(contents=>{stripFrameTitle(contents);window.dispatchEvent(new CustomEvent(window.BookBridge.events.contentStyle,{detail:{root:contents.document.body,fixed:fixedLayout}}));if(!fixedLayout)return liftBackdrops(contents.document);});applyTheme(view);
  },layout:()=>{const pane=vc,inner=$('viewer');return {outer:{width:pane.offsetWidth,height:pane.offsetHeight},inner:{left:inner.offsetLeft,top:inner.offsetTop,width:inner.offsetWidth,height:inner.offsetHeight},spread:paper?.columns===2?'always':'none',theme:document.documentElement.dataset.readerTheme,font};}});
  let pagePreview=null;
  const progress=createReaderProgress({reader:cfg,onError:showErr,navigate:value=>{lastCfi=null;return rendition.display(scrubTarget(value));},
    preview:async(value,signal)=>{
      await preview().show(scrubTarget(value));if(signal.aborted)throw new DOMException('Aborted','AbortError');
      const location=indexed?L.progress_percent.replace('{percent}',Math.round(value/cfg.navigation.progress_steps*100)):window.BookBridge.text(L,'position',{unit:L.section,current:value+1,total:spineCount});
      return {live:true,caption:location};
    }});
  // EPUB.js paginates one chapter at a time, so the book's size on this screen comes from the longest chapter seen so far.
  function screenTotal(start){
    if(!indexed||!start.displayed?.total)return 0;
    sectionLocations??=book.locations.save&&JSON.parse(book.locations.save()).reduce((rows,cfi)=>{const n=new window.ePub.CFI(cfi).spinePos;rows[n]=(rows[n]||0)+1;return rows;},{});
    const count=sectionLocations?.[start.index]||0;
    if(count>=cfg.navigation.screen_rate_min_locations)screenRate=Math.max(screenRate,start.displayed.total/count);
    return Math.round(screenRate*book.locations.length());
  }
  function syncProgress(){
    const start=lastLocation?.start;if(!start)return;
    const displayed=start.displayed,detail=displayed?.total?window.BookBridge.text(L,'position',{unit:L.page,current:displayed.page,total:displayed.total}):'';
    const percent=indexed?Math.max(0,book.locations.percentageFromCfi(start.cfi)):start.index/spineCount,total=screenTotal(start),text=(key,values)=>window.BookBridge.text(L,key,values);
    const views={percent:text('progress_percent',{percent:Math.round(percent*100)})};
    if(total)views.screen=text('progress_screen',{current:Math.min(total,Math.max(1,Math.round(percent*total))),total});
    if(book.pageList?.pages?.length&&start.page)views.book=text('progress_book',{current:start.page,total:book.pageList.lastPage});
    if(displayed?.total)views.chapter=text('progress_chapter',{section:start.index+1,current:displayed.page,total:displayed.total});
    progress.update({page:start.index+1,total:spineCount,unit:L.section,detail,percent:percent*100,views,value:indexed?Math.round(percent*cfg.navigation.progress_steps):start.index,max:indexed?cfg.navigation.progress_steps:spineCount-1});
  }
  const touch=()=>(paper?.zoom||1)>1?'pan-x pan-y':'pan-y';
  // The zoomed flag and the chapters' touch-action must follow every change of zoom, including a reset.
  const syncTouch=()=>{vc.dataset.zoomed=String((paper?.zoom||1)>1);for(const c of rendition?.getContents()||[])c.document.documentElement.style.touchAction=touch();};
  const zoom=createReaderZoom({reader:cfg,min:cfg.zoom.min,max:cfg.zoom.max,current:()=>paper?.zoom||1,canWheel:()=>curMode==='pages',
    apply:(value,x,y)=>{if(!paper?.sheet)return;paper.zoomTo(value,x,y);syncTouch();},
    settle:()=>session.set('zoom',Math.round(paper.zoom*100)/100),
    reset:()=>{const box=vc.getBoundingClientRect();paper.zoomTo(1,box.left,box.top);session.set('zoom',null);syncTouch();}});
  zoom.bind($('readingSurface'));
  const resetView=()=>{setFont(EP.font_default);session.set('font_size',null);session.set('zoom',null);paper?.reset();syncTouch();};
  const syncZoom=configureReaderZoom({label:L.font_size,choices:Array.from({length:Math.floor((EP.font_max-EP.font_min)/EP.font_step)+1},(_,i)=>{const n=EP.font_min+i*EP.font_step;return [String(n),n+' '+L.pixels];}),value:font,format:n=>n+' '+L.pixels,change:value=>setFont(Number(value)),resetLabel:L.reset_view,reset:resetView,onError:showErr});
  function setFont(value){const next=clampFont(value);if(next!==font){font=next;if(rendition)rendition.themes.fontSize(font*(paper?.scale||1)+'px');session.set('font_size',font);paper?.refresh(true);}syncFontControls();}
  function syncFontControls(){syncZoom(font);$('smaller').disabled=font<=EP.font_min;$('larger').disabled=font>=EP.font_max;}
  syncFontControls();

  function themeColors() {
    const cs = getComputedStyle(document.documentElement);
    return {
      surface: cs.getPropertyValue('--color-surface').trim(),
      ink: cs.getPropertyValue('--color-ink').trim()
    };
  }

  function applyTheme(target=rendition) {
    if (!target) return;
    const c = themeColors();
    if (!c.surface || !c.ink) throw Error(window.BookBridge.message('error_missing_theme'));
    // A block drawn for a wider page would otherwise spill over the column edge, onto the text of the next page.
    target.themes.default({body: {background: c.surface, color: c.ink, 'overflow-wrap': 'break-word'}, ...(fixedLayout ? {} : {'body *': {'max-width': '100%'}, 'table img': {'max-width': '100%!important'}, pre: {'white-space': 'pre-wrap'}})});
    target.themes.fontSize(font*(paper?.scale||1) + 'px');
  }

  $('themeStylesheet').addEventListener('load', () => {if (rendition) try {applyTheme();} catch (err) {showErr(err);}});
  window.addEventListener(window.BookBridge.events.appearance, e => {
    if (!rendition) return;
    try {if (e.detail?.reflow) rebuild(); else applyTheme();} catch (err) {showErr(err);}
  });

  function announceLocation(){if(!tornDown&&lastCfi)window.dispatchEvent(new CustomEvent(window.BookBridge.events.location,{detail:{location:{type:'epub_cfi',value:lastCfi},caption:L.section+' '+$('page').value,persist:kind==='source'&&!saveBlocked&&restored&&building}}));}
  window.addEventListener(window.BookBridge.events.navigate,e=>{const l=e.detail?.location;if(l?.type==='epub_cfi'&&typeof l.value==='string'&&l.value.startsWith('epubcfi(')&&rendition)rendition.display(l.value).catch(showErr);});

  // --- Input handlers, registered both outside and inside the sandboxed chapter document ---
  // (events inside the chapter iframe do not bubble to the outer document).
  function step(dir) {
    const p = dir < 0 ? rendition.prev() : rendition.next();
    if (p && typeof p.catch === 'function') p.catch(showErr);
  }
  const bindInput=createReaderInput({gestures:cfg.gestures,canTurn:()=>!!rendition,canSwipe:()=>curMode!=='vertical'&&!!rendition&&!zoom.busy&&(paper?.zoom||1)<=1,canWheel:()=>curMode==='horizontal'&&!!rendition&&(paper?.zoom||1)<=1,hasSelection:()=>!!selText,step,zoomIn:()=>setFont(clampFont(font+EP.font_step)),zoomOut:()=>setFont(clampFont(font-EP.font_step)),zoomReset:resetView});
  bindInput($('readingSurface'),['pointerdown','pointercancel','pointerup','wheel']);
  bindInput(document,['keydown']);

  function selectionDetail(contents) {
    const selection=contents.window.getSelection?.();
    const range=selection?.rangeCount?selection.getRangeAt(0).cloneRange():null;
    return {text:String(selection||''),range,root:contents.document?.body,scope:'epub:'+contents.sectionIndex,frame:contents.window.frameElement};
  }
  // Content hook: attach guarded handlers inside each sandboxed chapter document; detach on unload.
  // EPUB.js titles its chapter iframes "EPUB.js"; browsers show that as a
  // tooltip over open drawers. The name has no descriptive value, so drop it.
  function stripFrameTitle(contents){contents.window?.frameElement?.removeAttribute?.('title');}
  function hookContent(contents) {
    const win = contents.window, doc = contents.document;
    stripFrameTitle(contents);
    window.dispatchEvent(new CustomEvent(window.BookBridge.events.contentReady,{detail:{...selectionDetail(contents),fixed:fixedLayout}}));
    const unbindInput=bindInput(doc),unbindZoom=zoom.bind(doc,win.frameElement);doc.documentElement.style.touchAction=touch();
    const onSelect = () => {
      const t = String(win.getSelection?.() || '');
      selText = t;
      window.dispatchEvent(new CustomEvent(window.BookBridge.events.selectionLocal,{detail:selectionDetail(contents)}));
    };
    doc.addEventListener('selectionchange', onSelect);
    win.addEventListener('mouseup', onSelect);
    win.addEventListener('touchend', onSelect);
    contents.on('unload', () => {
      unbindInput();unbindZoom();
      doc.removeEventListener('selectionchange', onSelect);
      win.removeEventListener('mouseup', onSelect);
      win.removeEventListener('touchend', onSelect);
    });
    return fixedLayout?undefined:liftBackdrops(doc);
  }

  function buildRendition() {
    paper?.refresh();
    gen++;
    if (rendition) {
      try {rendition.destroy();} catch (err) {showErr(err);}
      rendition = null;
    }
    selText = '';
    window.dispatchEvent(new CustomEvent(window.BookBridge.events.selectionLocal,{detail:{text:''}}));
    const m = MODES[curMode];
    rendition = book.renderTo('viewer', {
      manager: m.manager,
      flow: m.flow,
      width: '100%',
      height: '100%',
      spread: paper?.active?(paper.columns===2?'always':'none'):(curSpread === 'single' || !wide) ? 'none' : 'auto',
      minSpreadWidth: paper?.active?0:cfg.spread_min_width,
      allowScriptedContent: false,
      allowPopups: false
    });
    applyTheme();
    rendition.hooks.content.register(hookContent);
    const g = gen;
    delete vc.dataset.columns;
    rendition.on('layout',layout=>{if(g===gen)vc.dataset.columns=String(layout.divisor===2?2:1);});
    rendition.on('relocated', location => {
      if (g !== gen || !location || !location.start) return;
      lastCfi = location.start.cfi;
      noticeOnce('');
      lastLocation=location;syncProgress();
      $('page').value = location.start.index + 1;
      if(restored&&building)announceLocation();
    });
    rendition.on('selected', (cfi, contents) => {
      if (g !== gen || !contents || !contents.window) return;
      const t = String(contents.window.getSelection?.() || '');
      selText = t;
      window.dispatchEvent(new CustomEvent(window.BookBridge.events.selectionLocal,{detail:selectionDetail(contents)}));
    });
  }

  async function openRendition() {
    building = false; // suspend position writes until initial restore completes
    buildRendition();
    const target = lastCfi || savedCfi;
    if (target) {
      try {
        await shown(rendition,target);
      } catch (err) {
        lastCfi = null;
        notice(L.position_reset);
        try {await shown(rendition);}
        catch (err2) {showErr(err2);}
      }
    } else {
      try {await shown(rendition);}
      catch (err) {showErr(err);}
    }
    building = true;
    restored = true;
    announceLocation();
    if(rebuildQueue)rebuild();
  }

  function rebuild() {
    if(tornDown)return Promise.resolve();
    rebuildQueue=true;
    // A layout change during the first open waits for it: destroying the rendition would strand its display().
    if(!restored)return Promise.resolve();
    if(rebuilding)return rebuilding;
    rebuilding=Promise.resolve().then(async()=>{
      while(rebuildQueue&&!tornDown){
        rebuildQueue=false;building=false;
        const target=lastCfi||savedCfi;
        buildRendition();vc.dataset.readingMode=curMode;
        const current=rendition,g=gen;screenRate=0;pagePreview?.close();
        try{await shown(current,target||undefined);}
        catch(err){
          if(tornDown)break;
          if(target){notice(L.position_reset);try{await shown(current);}catch(error){showErr(error);}}
          else showErr(err);
        }
        building=!tornDown&&g===gen&&!rebuildQueue;
        if(building)announceLocation();
      }
    }).catch(showErr).finally(()=>{rebuilding=null;if(rebuildQueue&&!tornDown)return rebuild();});
    return rebuilding;
  }

  async function savePrefs() {
    mSel.disabled = sSel.disabled = true;
    const payload = {mode: curMode, spread: curSpread};
    try {
      const data = await persistReaderPreferences(payload);
      if(tornDown)return;
      savedM = data.mode; savedS = data.spread;
      noticeOnce('');
    } catch (err) {
      if(tornDown)return;
      curMode = savedM; curSpread = savedS;
      mSel.value = savedM; sSel.value = savedS;
      await rebuild();
      showErr(err);
    } finally {if(!tornDown)mSel.disabled = sSel.disabled = false;}
  }

  mSel.onchange = () => {curMode = mSel.value;return Promise.all([rebuild(),savePrefs()]);};
  sSel.onchange = () => {curSpread = sSel.value;return Promise.all([rebuild(),savePrefs()]);};

  $('pages').textContent = '/ ' + spineCount;
  $('page').max = spineCount;
  $('previous').onclick = () => {if (rendition) step(-1);};
  $('next').onclick = () => {if (rendition) step(1);};
  $('page').onchange = () => {
    const n = Number($('page').value);
    const sec = Number.isInteger(n) && n >= 1 && n <= spineCount ? book.spine.spineItems[n - 1] : null;
    if (sec && rendition) {lastCfi = null; rendition.display(sec.href).catch(showErr);}
    else $('page').value = rendition && rendition.location && rendition.location.start ? rendition.location.start.index + 1 : '';
  };
  $('smaller').onclick = () => {try{setFont(font-EP.font_step);}catch(err){showErr(err);}};
  $('larger').onclick = () => {try{setFont(font+EP.font_step);}catch(err){showErr(err);}};

  // Sequential search over spine sections with generation guard; a section currently rendered stays loaded.
  let searchGen = 0;
  async function runSearch(query) {
    const g = ++searchGen;
    let firstMatch = false;
    searchResults.textContent = L.searching;
    let count = 0;
    try {
      for (const sec of book.spine.spineItems) {
        if (g !== searchGen || tornDown) return;
        await sec.load(book.load.bind(book));
        let found = [];
        found = sec.find(query); // keep loaded: cannot reliably detect sections currently rendered, unloading risks the active view
        for (const res of found) {
          if (g !== searchGen || tornDown) return;
          if (count >= EP.search_limit) break;
          count++;
          if (!firstMatch) {searchResults.textContent = ''; firstMatch = true;}
          const b = document.createElement('button');
          b.type = 'button';
          b.textContent = (res && typeof res.excerpt === 'string' && res.excerpt) ? res.excerpt : String(res && res.cfi ? res.cfi : '');
          b.onclick = () => {
            $('readerOptions').close();
            if (res && res.cfi && rendition) {lastCfi = res.cfi; rendition.display(res.cfi).catch(showErr);}
          };
          searchResults.append(b);
        }
        if (count >= EP.search_limit) break;
      }
      if (g !== searchGen || tornDown) return;
      if (!count) searchResults.textContent = L.search_empty;
    } catch (err) {
      if (g === searchGen && !tornDown) showErr(err);
    }
  }
  function find() {
    const q = $('search').value.trim();
    if (!q) return;
    runSearch(q);
  }
  $('find').onclick = find;
  $('search').onkeydown = e => {if (e.key === 'Enter') find();};

  addEventListener('resize', () => {
    const w = innerWidth >= cfg.spread_min_width;
    if (w !== wide) {wide = w;rebuild();}
  });

  // TOC from book.loaded.navigation; buttons only, textContent; local hrefs only (fragments preserved).
  function safeHref(h) {
    if (typeof h !== 'string' || !h) return null;
    let s = h;
    try {s = decodeURIComponent(h);} catch {}
    for (const v of [h, s]) {
      if (!v || /[\u0000-\u001f]/.test(v)) return null;
      if (/^[a-z][a-z0-9+.-]*:/i.test(v)) return null;   // any scheme (http:, javascript:, ...)
      if (v.startsWith('//') || v.includes('\\') || v.startsWith('/')) return null; // netloc / absolute path
    }
    return h; // relative path, optionally with #fragment; also a pure "#anchor"
  }
  try {
    const nav = await book.loaded.navigation;
    const items = nav && Array.isArray(nav.toc) ? nav.toc : [];
    if (!items.length) tocItems.textContent = L.empty_toc;
    else renderReaderToc(items,tocItems,{
      label:it=>(it&&typeof it.label==='string'&&it.label.trim())||(it&&typeof it.title==='string'&&it.title)||'—',
      target:it=>safeHref(it&&it.href),children:it=>it&&it.subitems,
      navigate:async href=>{lastCfi=null;await rendition.display(href);tocPanel.close();},onError:showErr
    });
  } catch (err) {
    tocItems.textContent = L.toc + ': ' + ((err && err.message) || String(err));
  }
  try {
    const fr = await fetch(`/api/reader/footnotes?id=${encodeURIComponent(bookId)}&kind=source`);
    if (fr.ok) {
      const notes = (await fr.json()).footnotes || [];
      if (notes.length && footnoteItems) {
        footnotesSection.hidden = false;
        footnotesTitle.textContent = L.footnotes;
        renderReaderToc(notes, footnoteItems, {
          label: n => n.text || n.id,
          target: n => n.href,
          children: () => [],
          navigate: async href => { lastCfi = null; await rendition.display(book.spine.getCfiFromHref(href)); tocPanel.close(); },
          onError: showErr
        });
      }
    }
  } catch { /* footnotes are optional enrichment; the drawer stays TOC-only */ }

  vc.dataset.readingMode = curMode;
  paper=configureReaderPaper({reader:cfg,session,getSpread:()=>curSpread,reflow:!fixedLayout,measure:()=>fixedLayout?0:(Number(document.documentElement.dataset.readerMeasure)||0)*font,onChange:()=>rendition&&!tornDown?rebuild():undefined,onError:showErr});
  vc.dataset.zoomed=String(paper.zoom>1);
  await openRendition();
  // The overview shows pages of the text index once it exists, and the chapters until then: a reflowing book has no other pages that stay the same on every screen.
  const pages=()=>indexed&&book.locations.length()>1,pageCfi=n=>{const cfi=book.locations.cfiFromLocation(n);if(typeof cfi!=='string')throw Error(L.preview_error);return cfi;};
  let opened=null;
  const sectionDoc=async(section,signal)=>{
    const doc=opened?.url===section.url?opened.doc:await book.load(section.url);if(signal.aborted)throw new DOMException('Aborted','AbortError');
    if(!doc?.querySelector('body'))throw Error(L.preview_error);opened={url:section.url,doc};return doc;
  };
  const overview={get unit(){return pages()?'page':'section';},get total(){return pages()?book.locations.length():spineCount;},canSave:kind==='source'&&!saveBlocked,currentLocation:()=>lastCfi?{type:'epub_cfi',value:lastCfi}:null,
    current:()=>pages()&&lastCfi?Math.max(0,Math.min(book.locations.length()-1,book.locations.locationFromCfi(lastCfi))):lastLocation?.start?.index||0,
    preview:async(n,signal)=>{
      const cfi=pages()?pageCfi(n):null,section=cfi?book.spine.get(cfi):book.spine.spineItems[n];if(!section)throw Error(L.preview_error);
      const doc=await sectionDoc(section,signal),limit=cfg.navigation.preview_chars,caption=window.BookBridge.text(L,'position',{unit:cfi?L.page:L.section,current:n+1,total:overview.total});
      return {text:(cfi?textFrom(new window.ePub.CFI(cfi).toRange(doc),doc.body,limit):doc.body.textContent).replace(/\s+/g,' ').trim().slice(0,limit)||L.preview_scan,caption};
    },navigate:async n=>{const target=pages()?pageCfi(n):book.spine.spineItems[n]?.href;if(!target||!rendition||tornDown)throw Error(L.navigation_unavailable);lastCfi=null;await rendition.display(target);}
  };
  window.dispatchEvent(new CustomEvent(window.BookBridge.events.documentReady,{detail:overview}));
  noticeOnce('');
  // Native text-location index runs after the first page; it never delays opening/rendering.
  setTimeout(async()=>{
    if(tornDown||!cfg.navigation.enabled||!book.locations?.generate)return;
    try{indexed=await restoreReaderIndex({kind,id,reader:cfg,book,active:()=>!tornDown,onError:showErr});if(!tornDown){syncProgress();if(!indexed)console.warn('Reader text index is empty');}}
    catch(err){if(!tornDown)showErr(err);}
  },cfg.navigation.index_delay_ms);

  // Teardown: keepalive save always; destroy only on a real unload (not bfcache restores).
  addEventListener('pagehide', event => {
    if (tornDown) return;
    if (event.persisted) return; // Safari back/forward cache: keep book and rendition alive
    tornDown = true;
    rebuildQueue=false;building=false;gen++;
    pagePreview?.close();
    if (rendition) {try {rendition.destroy();} catch {} rendition = null;}
    try {book.destroy();} catch {}
  });
} catch (err) {
  $('message').textContent = (L ? L.error : window.BookBridge.message('error_open_book_prefix')) + ((err && err.message) || String(err));
}

