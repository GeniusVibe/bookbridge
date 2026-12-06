// Trainer screen: today's session, card list with editor and export, suggestions from a book. Texts and limits come from config.trainer.
const RATES=['again','hard','good','easy'];
export function mount(root,ctx){
  const doc=root.ownerDocument,win=doc.defaultView,C=ctx.config(),T=C.trainer,L=T.labels,cap=C.ui.reader.addons.find(a=>a.id==='trainer')?.capture||{};
  const el=(tag,cls,text)=>{const n=doc.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
  const btn=(text,cls,on)=>{const b=el('button',cls,text);b.type='button';if(on)b.onclick=on;return b;};
  const field=(text,control)=>{const l=el('label','field');l.append(el('span',null,text),control);return l;};
  const rows=(...pairs)=>{const g=el('div','group');for(const [text,control] of pairs){const l=el('label','row');l.append(el('span',null,text),control);g.append(l);}return g;};
  const say=(key,values)=>win.BookBridge.text(L,key,values);
  const run=fn=>async(...a)=>{try{return await fn(...a);}catch(e){ctx.toast(e.message||L.error);}};
  const api=(path,body)=>ctx.api('/api/trainer/'+path,body);
  const input=(type,label,max)=>{const i=el('input');i.type=type;i.setAttribute('aria-label',label);i.autocomplete='off';if(max)i.maxLength=max;return i;};
  const link=el('link');link.rel='stylesheet';link.href='/plugins/trainer.css';doc.head.append(link);
  root.classList.add('trainer');
  // Pronunciation: the button exists only while the browser has a voice for the card language.
  const synth=win.speechSynthesis,base=lang=>String(lang).toLowerCase().split(/[-_]/)[0],voice=lang=>synth?.getVoices?.().find(v=>base(v.lang)===base(lang));
  const speakers=new Set();
  const speaker=(text,lang)=>{
    const b=ctx.icon(btn('','quiet'),'speaker',L.speak);b.dataset.lang=lang;b.hidden=!voice(lang);speakers.add(b);
    b.onclick=()=>{const u=new win.SpeechSynthesisUtterance(text);u.lang=lang;u.voice=voice(lang);synth.cancel();synth.speak(u);};return b;
  };
  synth?.addEventListener?.('voiceschanged',()=>{for(const b of speakers){if(b.isConnected)b.hidden=!voice(b.dataset.lang);else speakers.delete(b);}});

  const numbers={},counters=el('ul','trainer-counts');let counts={due:0,new:0,learned:0},tab='session';
  for(const k of ['due','new','learned']){const li=el('li'),n=el('strong','0');numbers[k]=n;li.append(n,el('span',null,L[k]));counters.append(li);}
  const setCounts=c=>{counts=c;for(const k in numbers)numbers[k].textContent=c[k];};
  const panes={session:el('section','trainer-pane'),cards:el('section','trainer-pane'),suggest:el('section','trainer-pane')},tabs=el('div','trainer-tabs segmented');
  const open=name=>{tab=name;for(const [id,pane] of Object.entries(panes))pane.hidden=id!==name;for(const b of tabs.children)b.setAttribute('aria-pressed',String(b.dataset.tab===name));};
  for(const id of Object.keys(panes)){const b=btn(L['tab_'+id],'trainer-tab',run(async()=>{open(id);if(id==='cards')await loadCards(true);if(id==='suggest')await loadBooks();}));b.dataset.tab=id;tabs.append(b);}
  root.append(el('h2','visually-hidden',L.title),counters,tabs,...Object.values(panes));

  // Session: due cards first, then new ones; a card that comes back within requeue_s stays in this session.
  const stage=el('div','trainer-stage');panes.session.append(stage);
  let mode=T.default_mode,queue=[],done=0,active=false,requeue=0;
  function idle(){
    active=false;const pick=el('select');pick.setAttribute('aria-label',L.mode);
    for(const m of T.modes){const o=el('option',null,m.label);o.value=m.id;pick.append(o);}pick.value=mode;pick.onchange=()=>{mode=pick.value;};
    const go=btn(L.start,'primary trainer-big',run(begin));go.disabled=!(counts.due+counts.new);
    stage.replaceChildren(el('p','hint',go.disabled?L.empty_session:say('plan',counts)),rows([L.mode,pick]),go);
  }
  async function begin(){
    const r=await api('session?mode='+encodeURIComponent(mode));setCounts(r.counts);queue=r.cards;requeue=r.requeue_s;done=0;
    if(queue.length){active=true;next();}else idle();
  }
  function next(){const card=queue.shift();if(card)present(card);else finish();}
  function finish(){
    active=false;const more=btn(L.more,'primary trainer-big',run(begin));more.disabled=true;
    stage.replaceChildren(el('p','trainer-done',say('done',{count:done})),more);
    api('overview').then(r=>{setCounts(r.counts);more.disabled=!(counts.due+counts.new);}).catch(e=>ctx.toast(e.message));
  }
  function present(card){
    const gap=card.mode==='cloze',prompt=el('p','trainer-term',gap?card.cloze:card.term),row=el('div','trainer-prompt'),body=el('div','trainer-body');
    // In gap mode the term is the answer: the voice reads the full sentence only after the check.
    prompt.lang=card.lang;row.append(prompt);if(!gap)row.append(speaker(card.term,card.lang));
    const bar=el('progress','trainer-progress');bar.max=done+1+queue.length;bar.value=done;
    stage.replaceChildren(bar,el('p','hint',say('progress',{done:done+1,total:done+1+queue.length})),row,body);
    if(gap&&card.translation)body.append(el('p','trainer-hint',card.translation));
    function reveal(verdict){
      body.replaceChildren();
      if(verdict)body.append(el('p','trainer-verdict '+(verdict.correct?'ok':'bad'),verdict.correct?(verdict.exact?L.correct:say('almost',verdict)):say('wrong',verdict)));
      body.append(el('p',card.translation?'trainer-translation':'trainer-translation missing',card.translation||L.no_translation));
      if(card.context)body.append(el('p','trainer-context',card.context));
      if(gap&&card.context){const line=el('div','trainer-prompt');line.append(speaker(card.context,card.lang));body.append(line);}
      if(card.book_id)body.append(btn(L.open_book,'quiet',()=>ctx.openBook({id:card.book_id})));
      const bar=el('div','trainer-rate');
      for(const r of RATES){const b=btn(L['rate_'+r],'trainer-rate-'+r,run(()=>rate(card,r)));b.dataset.rating=r;if(verdict&&r===(verdict.correct?'good':'again'))b.classList.add('suggested');bar.append(b);}
      body.append(bar);
    }
    if(card.mode==='recognition'){body.append(btn(L.show,'primary trainer-big trainer-reveal',()=>reveal()));return;}
    const form=el('form','trainer-form'),answer=input('text',L.answer);answer.placeholder=L.answer;answer.autocapitalize='off';answer.spellcheck=false;
    const go=btn(L.check,'primary trainer-big');go.type='submit';form.append(answer,go);body.append(form);
    form.onsubmit=run(async e=>{e.preventDefault();go.disabled=true;try{reveal(await api('check',{id:card.id,answer:answer.value,mode:card.mode}));}catch(error){go.disabled=false;throw error;}});
    answer.focus();
  }
  async function rate(card,rating){
    const buttons=[...stage.querySelectorAll('button')];for(const b of buttons)b.disabled=true;
    try{
      const r=await api('review',{id:card.id,rating,mode:card.mode});setCounts(r.counts);done++;
      if(r.card.due*1000-Date.now()<requeue*1000)queue.push({...r.card,mode:card.mode});
      next();
    }catch(e){for(const b of buttons)b.disabled=false;throw e;}
  }
  doc.addEventListener('keydown',e=>{
    if(!active||tab!=='session'||root.closest('[hidden]')||e.ctrlKey||e.metaKey||e.altKey||e.target.closest?.('input,textarea,select,button'))return;
    const n=['1','2','3','4'].indexOf(e.key),target=n>=0?stage.querySelector('[data-rating="'+RATES[n]+'"]'):e.key===' '||e.key==='Enter'?stage.querySelector('.trainer-reveal'):null;
    if(target&&!target.disabled){e.preventDefault();target.click();}
  });

  // Cards: search, create, edit, delete, export.
  const search=input('search',L.search,200),list=el('ul','trainer-list'),total=el('p','hint'),more=btn(L.list_more,'secondary',run(()=>loadCards(false)));
  let offset=0,timer,listTotal=0;search.placeholder=L.search;
  const showTotal=()=>{more.hidden=offset>=listTotal;total.textContent=listTotal?say('total',{count:listTotal}):L.list_empty;};
  async function loadCards(reset){
    if(reset){offset=0;list.replaceChildren();}
    const r=await api('cards?q='+encodeURIComponent(search.value)+'&offset='+offset+'&limit='+T.list_page_size);
    for(const c of r.cards)list.append(item(c));
    offset+=r.cards.length;listTotal=r.total;showTotal();
  }
  search.oninput=()=>{clearTimeout(timer);timer=setTimeout(run(()=>loadCards(true)),T.search_delay_ms);};
  function item(c){
    const li=el('li','trainer-card'),main=el('div','trainer-card-main'),term=el('p','trainer-card-term',c.term),actions=el('div','trainer-card-actions');
    li.dataset.id=c.id;term.lang=c.lang;
    main.append(term,el('p',c.translation?'trainer-card-translation':'trainer-card-translation missing',c.translation||L.no_translation));
    if(c.context)main.append(el('p','hint',c.context));
    main.append(el('p','hint',[c.book_title,c.new?L.state_new:say('state_due',{when:win.BookBridge.date(c.due,{dateStyle:'short'})})].filter(Boolean).join(' · ')));
    let armed=false,reset;
    const del=btn(L.delete,'quiet destructive',run(async()=>{
      if(!armed){armed=true;del.textContent=L.confirm_delete;reset=setTimeout(()=>{armed=false;del.textContent=L.delete;},T.confirm_ms);return;}
      clearTimeout(reset);const r=await api('cards/delete',{id:c.id});setCounts(r.counts);li.remove();offset--;listTotal--;showTotal();
    }));
    actions.append(speaker(c.term,c.lang),btn(L.edit,'quiet',()=>edit(c)),del);li.append(main,actions);return li;
  }
  const form=el('form','trainer-editor'),fTerm=input('text',L.term,cap.term_max_chars),fTranslation=input('text',L.translation,T.translation_max_chars),fContext=el('textarea');
  let editing=null;form.hidden=true;fContext.setAttribute('aria-label',L.context);fContext.maxLength=cap.context_max_chars||0;fContext.rows=3;
  const translate=btn(L.translate,'secondary',run(async()=>{translate.disabled=true;translate.textContent=L.translating;try{fTranslation.value=(await api('translate',{text:fTerm.value})).translation;}finally{translate.disabled=false;translate.textContent=L.translate;}}));
  const save=btn(win.BookBridge.message('save'),'primary');save.type='submit';
  form.append(field(L.term,fTerm),field(L.translation,fTranslation),translate,field(L.context,fContext),save,btn(L.cancel,'quiet',()=>{form.hidden=true;}));
  function edit(c){editing=c;fTerm.value=c?.term||'';fTranslation.value=c?.translation||'';fContext.value=c?.context||'';form.hidden=false;fTerm.focus();}
  form.onsubmit=run(async e=>{
    e.preventDefault();const body={term:fTerm.value,translation:fTranslation.value,context:fContext.value};
    if(editing)await api('cards/update',{id:editing.id,...body});else await api('cards',body);
    form.hidden=true;editing=null;await Promise.all([loadCards(true),refresh()]);ctx.toast(L.saved);
  });
  const tools=el('div','trainer-tools');
  for(const [format,label] of [['csv',L.export_csv],['anki',L.export_anki]]){const a=el('a','secondary',label);a.href='/api/trainer/export?format='+format;a.download='';tools.append(a);}
  const head=el('div','trainer-head');head.append(search,btn(L.add,'primary',()=>edit(null)));
  panes.cards.append(head,form,total,list,more,tools);

  // Suggestions: the person ticks what to keep; nothing is added automatically.
  const books=el('select'),limit=input('number',L.suggest_limit),found=el('ul','trainer-list'),note=el('p','hint'),pick=btn(L.suggest_add,'primary',null),all=btn(L.suggest_all,'secondary',null),go=btn(L.suggest_run,'primary',null);
  let booksLoaded=false,bookId='';
  limit.min=1;limit.max=T.suggest.max_limit;limit.value=T.suggest.default_limit;books.setAttribute('aria-label',L.suggest_book);pick.hidden=all.hidden=true;
  async function loadBooks(){
    if(booksLoaded)return;const r=await ctx.api('/api/library');booksLoaded=true;books.replaceChildren();
    for(const b of r.books.filter(b=>!b.trashed&&b.origin!=='output')){const o=el('option',null,b.title);o.value=b.id;books.append(o);}
    go.disabled=!books.options.length;
  }
  go.onclick=run(async()=>{
    go.disabled=true;note.textContent=L.suggest_busy;found.replaceChildren();pick.hidden=all.hidden=true;bookId=books.value;
    try{
      const r=await api('suggest',{book_id:bookId,limit:Number(limit.value)});note.textContent=r.suggestions.length?'':L.suggest_empty;
      for(const s of r.suggestions){
        const li=el('li','trainer-found'),box=el('input');box.type='checkbox';box.dataset.term=s.term;box.dataset.context=s.context;
        const label=el('label','trainer-pick');label.append(box,el('strong',null,s.term),el('span','trainer-kind',L['kind_'+s.kind]+', '+say('count_times',{count:s.count})),el('span','hint',s.context));li.append(label);found.append(li);
      }
      pick.hidden=all.hidden=!r.suggestions.length;
    }catch(e){note.textContent='';throw e;}finally{go.disabled=false;}
  });
  all.onclick=()=>{const boxes=[...found.querySelectorAll('input')];const on=boxes.some(b=>!b.checked);for(const b of boxes)b.checked=on;};
  pick.onclick=run(async()=>{
    const boxes=[...found.querySelectorAll('input:checked')];if(!boxes.length)return;
    const r=await api('add',{book_id:bookId,items:boxes.map(b=>({term:b.dataset.term,context:b.dataset.context}))});
    setCounts(r.counts);for(const b of boxes)b.closest('li').remove();note.textContent=say('suggest_added',r);
  });
  panes.suggest.append(rows([L.suggest_book,books],[L.suggest_limit,limit]),go,note,all,found,pick);

  const refresh=run(async()=>{setCounts((await api('overview')).counts);if(!active)idle();});
  open('session');
  return {show(){open(tab);return refresh();}};
}
