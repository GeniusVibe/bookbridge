// static/library.mjs — library/history section controller (plain DOM, no imports)
export function createLibrary({ root, api, node, config, open, onError, saveView, saveSort, addFile }) {
  if (!root || root.nodeType !== 1) throw new Error('library: root element required');
  const byId = (id) => {
    const el = root.ownerDocument.getElementById(id);
    return el && root.contains(el) ? el : null;
  };
  const title = byId('libraryTitle');
  const subtitle = byId('librarySubtitle');
  const searchLabel = byId('librarySearchLabel');
  const search = byId('librarySearch');
  const status = byId('libraryStatus');
  const list = byId('libraryList');
  const historyTitle = byId('translationHistoryTitle');
  const viewsGroup = byId('libraryViews');
  const sortSelect = byId('librarySort');
  const sortLabel = byId('librarySortLabel');
  const chips = byId('libraryChips');
  const addButton = byId('libraryAdd');
  const filesInput = byId('libraryFiles');
  const continueBox = byId('libraryContinue');
  const continueTitle = byId('libraryContinueTitle');
  const continueList = byId('libraryContinueList');
  for (const [name, el] of Object.entries({ title, subtitle, searchLabel, search, status, list, historyTitle, viewsGroup, sortSelect, sortLabel, chips, addButton, filesInput, continueBox, continueTitle, continueList })) {
    if (!el) throw new Error('library: missing required node #' + name);
  }

  const noop = () => {};
  const save = typeof saveView === 'function' ? saveView : noop;

  const VIEW_IDS = ['tiles', 'list'];
  let currentView = null;
  let viewButtons = [];
  let viewBusy = false;

  let sequence = 0;
  let debounceTimer = 0;
  let showingTrash = false;
  let currentSort = null;
  let currentFilter = null;
  let lastBooks = null;
  const trashToggle = node('button', '', 'quiet');
  trashToggle.type = 'button'; trashToggle.classList.add('hidden');
  trashToggle.addEventListener('click', () => { showingTrash = !showingTrash; load(); });
  viewsGroup.after(trashToggle);

  function cfg() {
    const ui = config();
    if (!ui || typeof ui !== 'object') throw new Error('library: invalid config ui.library');
    for (const key of ['loading', 'empty', 'count', 'open', 'resume', 'page']) {
      if (typeof ui[key] !== 'string') throw new Error('library: missing config string ' + key);
    }
    if (typeof ui.search_delay_ms !== 'number') throw new Error('library: missing config search_delay_ms');
    if (!Number.isInteger(ui.metadata_max_chars) || ui.metadata_max_chars < 1 || ui.metadata_max_chars > 10000) throw new Error('library: invalid metadata_max_chars');
    // views config
    if (typeof ui.view_label !== 'string') throw new Error('library: missing config string view_label');
    if (!Array.isArray(ui.views) || ui.views.length !== 2) throw new Error('library: invalid config views');
    const ids = [];
    for (const v of ui.views) {
      if (!v || typeof v.id !== 'string' || !VIEW_IDS.includes(v.id) || ids.includes(v.id)) {
        throw new Error('library: invalid config view id');
      }
      if (typeof v.label !== 'string' || v.label.trim() === '') {
        throw new Error('library: invalid config view label');
      }
      ids.push(v.id);
    }
    if (typeof ui.view !== 'string' || !ids.includes(ui.view)) {
      throw new Error('library: invalid config view');
    }
    if (!Array.isArray(ui.sorts) || !ui.sorts.some((s) => s.id === ui.sort) || !Array.isArray(ui.filters) || !ui.filters.some((f) => f.id === ui.filter)) throw new Error('library: invalid config sorts or filters');
    if (!Array.isArray(ui.cover_palette) || !ui.cover_palette.length) throw new Error('library: invalid config cover_palette');
    return ui;
  }

  // Creates the two buttons once; subsequent calls only refresh labels/aria from current config.
  function renderViews(ui) {
    viewsGroup.setAttribute('role', 'group');
    viewsGroup.setAttribute('aria-label', ui.view_label);
    if (viewButtons.length === 0) {
      viewButtons = ui.views.map((v) => {
        const btn = node('button', v.label, 'library-view-button');
        btn.type = 'button';
        btn.id = 'libraryView-' + v.id;
        btn.dataset.view = v.id;
        btn.addEventListener('click', () => { selectView(v.id); });
        return btn;
      });
      viewsGroup.replaceChildren(...viewButtons);
    }
    for (const btn of viewButtons) {
      const v=ui.views.find(x=>x.id===btn.dataset.view);if(!v)continue;
      if(v.icon)root.ownerDocument.defaultView.BookBridge.icon(btn,v.icon,v.label);
      else{btn.textContent=v.label;btn.classList.remove('icon-button');delete btn.dataset.icon;btn.removeAttribute('aria-label');btn.title=v.label;}
    }
    applyViewButtons();
  }

  // Sorting and filtering stay on the client: the catalogue already holds every field they need.
  function renderControls(ui) {
    const doc = root.ownerDocument;
    sortLabel.textContent = ui.sort_label;
    sortSelect.title = ui.sort_label;
    if (sortSelect.options.length !== ui.sorts.length) sortSelect.replaceChildren(...ui.sorts.map((s) => { const o = node('option', s.label); o.value = s.id; return o; }));
    currentSort ??= ui.sort;
    sortSelect.value = currentSort;
    currentFilter ??= ui.filter;
    chips.setAttribute('role', 'group');
    chips.setAttribute('aria-label', ui.filter_label);
    if (chips.children.length !== ui.filters.length) chips.replaceChildren(...ui.filters.map((f) => {
      const b = node('button', f.label, 'library-chip');
      b.type = 'button';
      b.dataset.filter = f.id;
      b.addEventListener('click', () => { currentFilter = f.id; renderControls(cfg()); if (lastBooks) render(lastBooks, cfg()); });
      return b;
    }));
    for (const b of chips.children) b.setAttribute('aria-pressed', String(b.dataset.filter === currentFilter));
    doc.defaultView.BookBridge.icon(addButton, 'plus', ui.add);
    addButton.classList.remove('icon-button');
    if (!addButton.querySelector('span')) addButton.append(node('span', ui.add));
    root.style.setProperty('--library-tile', ui.tile_rem + 'rem');
    root.style.setProperty('--library-cover-ink', ui.cover_ink);
    root.style.setProperty('--library-tile-compact', ui.tile_compact_rem + 'rem');
  }

  const started = (book, ui) => book.position > 0 || book.progress > 0 && book.progress < ui.finished_at;
  const finished = (book, ui) => book.progress >= ui.finished_at;
  const name = (book) => (book.title || book.name || '').toLocaleLowerCase();
  const orders = {
    recent: (a, b) => (b.opened || 0) - (a.opened || 0),
    added: (a, b) => (b.added || 0) - (a.added || 0),
    title: (a, b) => name(a).localeCompare(name(b)),
    author: (a, b) => (a.author || '\uffff').localeCompare(b.author || '\uffff') || name(a).localeCompare(name(b)),
    progress: (a, b) => (b.progress || 0) - (a.progress || 0),
  };
  // A plugin may narrow the shelf with root.libraryScope = {key, test}; the trash always shows everything.
  const scoped = (book) => showingTrash || !root.libraryScope || root.libraryScope.test(book);
  function visible(books, ui) {
    const tests = {
      all: () => true,
      reading: (b) => started(b, ui) && !finished(b, ui),
      unread: (b) => !started(b, ui) && !finished(b, ui),
      finished: (b) => finished(b, ui),
      translations: (b) => b.origin === 'output',
    };
    return books.filter(scoped).filter(tests[currentFilter] || tests.all).sort(orders[currentSort] || orders.recent);
  }

  function coverColor(book, ui) {
    let hash = 0;
    for (const ch of book.title || book.name || '') hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
    return ui.cover_palette[hash % ui.cover_palette.length];
  }

  function progressBar(book) {
    const bar = node('span', undefined, 'library-progress');
    bar.style.setProperty('--library-progress', Math.round(Math.min(1, book.progress || 0) * 100) + '%');
    return bar;
  }

  // One cover for the shelf and the "continue" row: the image, with a typographic cover under it.
  function bookCover(book, ui) {
    const cover = node('span', undefined, 'library-book-cover'), label = book.title || book.name || '';
    cover.setAttribute('aria-hidden', 'true');
    cover.style.setProperty('--library-cover-ratio', `${ui.cover.width} / ${ui.cover.height}`);
    if (typeof book.id === 'string' && /^[a-f0-9]{32}$/.test(book.id)) cover.appendChild(coverImage(book, ui));
    const placeholder = node('span', undefined, 'library-cover-placeholder');
    placeholder.dataset.title = label;
    placeholder.dataset.author = book.author || '';
    placeholder.dataset.initial = ([...label.trim()][0] || '').toLocaleUpperCase();
    placeholder.style.setProperty('--library-cover-color', coverColor(book, ui));
    placeholder.style.setProperty('--library-cover-word', Math.max(1, ...label.split(/[\s-]+/).map((word) => [...word].length)));
    cover.appendChild(placeholder);
    return cover;
  }

  function continueCard(book, ui) {
    const el = node('button', undefined, 'library-next');
    el.type = 'button';
    const cover = bookCover(book, ui);
    const info = node('span', undefined, 'library-next-info');
    info.append(node('span', book.title || book.name || '', 'library-book-title'));
    if (book.author) info.append(node('span', book.author, 'library-book-author'));
    info.append(node('span', Math.round((book.progress || 0) * 100) + '% ' + ui.percent_label, 'library-book-format'), progressBar(book));
    el.append(cover, info);
    el.addEventListener('click', async () => {
      el.disabled = true;
      try { await open(book); } catch (err) { onError(String((err && err.message) || err)); } finally { el.disabled = false; }
    });
    return el;
  }

  // One summary toast for the whole drop: a toast per file would only replace the previous one.
  async function addFiles(files) {
    const ui = cfg(), text = root.ownerDocument.defaultView.BookBridge.text, known = new Set(), duplicates = [], failed = [];
    const names = (rows) => rows.slice(0, ui.add_names_shown).join(', ') + (rows.length > ui.add_names_shown ? ' ' + text(ui, 'add_more', { count: rows.length - ui.add_names_shown }) : '');
    let added = 0;
    addButton.disabled = true;
    try {
      for (const book of (await api('/api/library?q=')).books) known.add(book.id);
      for (const [index, file] of files.entries()) {
        status.textContent = text({ progress: ui.add_progress }, 'progress', { current: index + 1, total: files.length, name: file.name });
        try {
          const book = await addFile(file);
          if (book.trashed || known.has(book.id)) duplicates.push(file.name);
          else { known.add(book.id); added++; }
        } catch (err) { failed.push(String((err && err.message) || err)); }
      }
    } finally {
      addButton.disabled = false;
      filesInput.value = '';
    }
    await load();
    const done = added ? text({ done: ui.add_done }, 'done', { count: added }) : '';
    if (done) status.textContent = done;
    const summary = [done, duplicates.length && text(ui, 'add_duplicates', { names: names(duplicates) }), failed.length && text(ui, 'add_failed', { names: names(failed) })].filter(Boolean).join('. ');
    if (summary) onError(summary);
  }

  function applyViewButtons() {
    for (const btn of viewButtons) {
      btn.setAttribute('aria-pressed', String(btn.dataset.view === currentView));
    }
  }

  async function selectView(next) {
    if (viewBusy || next === currentView) return;
    viewBusy = true;
    for (const btn of viewButtons) btn.disabled = true;
    try {
      await save(next);
      const ui = cfg();
      currentView = ui.view;
      applyViewButtons();
      applyListMode();
    } catch (err) {
      onError(String((err && err.message) || err));
    } finally {
      viewBusy = false;
      for (const btn of viewButtons) btn.disabled = false;
    }
  }

  function applyListMode() {
    if (currentView !== null) list.dataset.view = currentView;
  }

  function coverImage(book, ui) {
    const img = node('img', undefined, 'library-cover-image');
    img.loading = 'lazy';
    img.decoding = 'async';
    img.alt = '';
    img.width = ui.cover.width;
    img.height = ui.cover.height;
    img.src = '/api/library/cover?id=' + encodeURIComponent(book.id);
    img.addEventListener('error', () => {
      const ph = img.parentElement && img.parentElement.querySelector('.library-cover-placeholder');
      if (ph) ph.hidden = false;
      img.remove();
    });
    img.addEventListener('load', () => {
      const ph = img.parentElement && img.parentElement.querySelector('.library-cover-placeholder');
      if (ph) ph.hidden = true;
    });
    return img;
  }

  function resultDetails(book,ui){
    const output=book.origin==='output'?book.outputs?.at(-1):null,label=output?ui.result_labels?.['preview_'+output.mode]:null;
    const language=output?(output.mode==='convert'?output.source:output.mode==='bilingual'?[...new Set([output.source,output.target])].join('/'):output.target):'';
    const pair=output?(output.mode==='convert'?output.source:output.source+' → '+output.target):'';
    const summary=output?[label,pair,output.mode==='convert'?'':output.provider_label,output.mode!=='convert'&&output.configured_model?ui.configured_model_label+': '+output.configured_model:''].filter(Boolean).join(' · '):'';
    return {output,label,language,summary};
  }

  function card(book, ui) {
    const container = node('div', undefined, 'library-card');
    const el = node('button', undefined, 'library-book');
    el.type='button';
    const cover = bookCover(book, ui);
    if (book.progress > 0) cover.appendChild(progressBar(book));
    el.appendChild(cover);
    const info = node('span', undefined, 'library-book-info');
    info.appendChild(node('span', book.title || book.name || '', 'library-book-title'));
    if (book.author) info.appendChild(node('span', book.author, 'library-book-author'));
    const {label,language,summary}=resultDetails(book,ui);
    const format=node('span',undefined,'library-book-format');format.title=summary;format.append(node('span',book.format||'','library-badge'),[label,language].filter(Boolean).join(' · '));
    info.appendChild(format);
    if (book.pages > 0) info.appendChild(node('span', ui.page + ' ' + book.pages, 'library-book-pages'));
    const btn = node('span', book.position > 0 ? ui.resume : ui.open, 'library-book-open');
    el.addEventListener('click', async () => {
      el.disabled = true;
      try { if (showingTrash) edit(book, ui); else await open(book); }
      catch (err) { onError(String((err && err.message) || err)); }
      finally { el.disabled = false; }
    });
    info.appendChild(btn);
    el.appendChild(info);
    const manage = node('button', '⋯', 'quiet library-manage');
    manage.type = 'button';
    manage.title = ui.manage;
    manage.setAttribute('aria-haspopup', 'dialog');
    manage.setAttribute('aria-label', ui.manage + ': ' + (book.title || book.name || ''));
    manage.addEventListener('click', () => edit(book, ui));
    container.append(el, manage);
    return container;
  }

  function edit(book, ui) {
    const doc = root.ownerDocument;
    const dialog = node('dialog', undefined, 'library-editor');
    dialog.setAttribute('aria-label', ui.manage + ': ' + (book.title || book.name || ''));
    const header = node('div', undefined, 'dialog-head');
    const heading = node('h2', ui.manage);
    const close = node('button', undefined, 'quiet');
    close.type = 'button'; doc.defaultView.BookBridge.icon(close, 'close', doc.defaultView.BookBridge.message('close'));
    close.setAttribute('data-dialog-close', ''); close.onclick = () => dialog.close();
    header.append(heading, close); dialog.append(header);
    const form = node('form', undefined, 'dialog-content');
    const details=resultDetails(book,ui);
    if(details.output){form.append(node('p',details.summary,'hint'));if(details.output.warnings?.length){const notes=node('details');notes.append(node('summary',ui.result_warning_label),...details.output.warnings.map(w=>node('p',w,'hint')));form.append(notes);}if(details.output.source_book_id){const original=node('button',ui.result_labels?.preview_source,'quiet');original.type='button';original.onclick=async()=>{try{await open({id:details.output.source_book_id});dialog.close();}catch(e){onError(e.message);}};form.append(original);}}
    const field = (label, value) => {
      const wrap = node('label', undefined, 'field');
      const input = node('input'); input.value = value || ''; input.maxLength = ui.metadata_max_chars;
      wrap.append(node('span', label), input); form.append(wrap); return input;
    };
    const title = field(ui.edit_title, book.title); title.required = true;
    const author = field(ui.edit_author, book.author);
    form.append(node('p', ui.trash_help, 'hint'));
    const save = node('button', doc.defaultView.BookBridge.message('save'), 'primary'); save.type = 'submit';
    const trash = node('button', book.trashed ? ui.restore : ui.trash, 'secondary'); trash.type = 'button';
    form.append(save, trash); dialog.append(form); doc.body.append(dialog);
    dialog.addEventListener('close', () => dialog.remove());
    const run = async (url, data) => {
      save.disabled = trash.disabled = true;
      try { await api(url, data); dialog.close(); await load(); }
      catch (err) { onError(String((err && err.message) || err)); }
      finally { save.disabled = trash.disabled = false; }
    };
    form.addEventListener('submit', event => { event.preventDefault(); run('/api/library/details', {id: book.id, title: title.value, author: author.value}); });
    trash.addEventListener('click', () => run('/api/library/trash', {id: book.id, trashed: !book.trashed}));
    root.dispatchEvent(new doc.defaultView.CustomEvent('library-book-dialog', { detail: { book, form } }));
    dialog.showModal();
  }

  let renderVersion='';
  function render(books, ui) {
    lastBooks = books;
    const shown = visible([...books], ui), query = search.value.trim();
    const next = showingTrash || query || currentFilter !== 'all' ? [] : books.filter(scoped).filter((b) => started(b, ui) && !finished(b, ui)).sort(orders.recent).slice(0, ui.continue_count);
    const version=JSON.stringify([books,ui,showingTrash,currentSort,currentFilter,query,root.libraryScope?.key]);
    if(version!==renderVersion){list.replaceChildren(...shown.map((b) => card(b, ui)));continueList.replaceChildren(...next.map((b) => continueCard(b, ui)));renderVersion=version;}
    continueBox.hidden = next.length === 0;
    continueTitle.textContent = ui.continue_title;
    status.textContent = shown.length === 0 ? (showingTrash ? ui.empty_trash : books.length || query ? ui.no_match : ui.empty) : ui.count + ': ' + shown.length;
    root.dispatchEvent(new root.ownerDocument.defaultView.CustomEvent('library-rendered', { detail: { total: books.length, query, trash: showingTrash } }));
  }

  async function load() {
    const seq = ++sequence;
    let ui, books,sync;
    try {
      ui = cfg();
      root.ownerDocument.defaultView.BookBridge.icon(trashToggle, showingTrash ? 'library' : 'trash', showingTrash ? root.ownerDocument.defaultView.BookBridge.message('all_books') : ui.show_trash);
      trashToggle.classList.remove('hidden');
      trashToggle.setAttribute('aria-pressed', String(showingTrash));
      currentView = ui.view;
      renderViews(ui);
      renderControls(ui);
      applyListMode();
      if(!renderVersion)status.textContent = ui.loading;
      const result = await api('/api/library?q=' + encodeURIComponent(search.value.trim()) + (showingTrash ? '&trash=1' : ''));
      if (seq !== sequence) return;
      books = result && result.books;
      sync=result?.result_sync;
      if (!Array.isArray(books)) throw new Error('library: invalid response');
    } catch (err) {
      if (seq !== sequence) return; // stale: ignore entirely
      status.textContent = String((err && err.message) || err);
      onError(String((err && err.message) || err));
      return;
    }
    if (seq !== sequence) return;
    render(books, ui);
    if(showingTrash)return;  // the shelf's import status says nothing about the trash
    if(sync?.running)status.textContent+=' · '+(sync.total>sync.done?root.ownerDocument.defaultView.BookBridge.text({progress:ui.result_import_label},'progress',sync):ui.result_adding_label);
    else if(sync?.error)status.textContent+=' · '+sync.error;
  }

  search.addEventListener('input', () => {
    clearTimeout(debounceTimer);
    try {
      const delay = cfg().search_delay_ms;
      debounceTimer = setTimeout(() => { load().catch((e) => onError(String((e && e.message) || e))); }, delay);
    } catch (err) {
      onError(String((err && err.message) || err));
    }
  });

  sortSelect.addEventListener('change', async () => {
    currentSort = sortSelect.value;
    try { if (lastBooks) render(lastBooks, cfg()); await saveSort?.(currentSort); }
    catch (err) { onError(String((err && err.message) || err)); }
  });
  addButton.addEventListener('click', () => filesInput.click());
  filesInput.addEventListener('change', () => { addFiles([...filesInput.files]).catch((err) => onError(String((err && err.message) || err))); });
  root.addEventListener('dragover', (event) => { if ([...event.dataTransfer.types].includes('Files')) { event.preventDefault(); root.classList.add('dragover'); } });
  root.addEventListener('dragleave', (event) => { if (!root.contains(event.relatedTarget)) root.classList.remove('dragover'); });
  root.addEventListener('drop', (event) => {
    root.classList.remove('dragover');
    if (!event.dataTransfer.files.length) return;
    event.preventDefault();
    addFiles([...event.dataTransfer.files]).catch((err) => onError(String((err && err.message) || err)));
  });

  try {
    renderViews(cfg());
    renderControls(cfg());
  } catch (err) {
    onError(String((err && err.message) || err));
  }

  return { load };
}
