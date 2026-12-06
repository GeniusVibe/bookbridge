let installed = false;

export async function install({ reader, addon, kind, id }) {
  if (kind !== 'source') return;
  if (!addon || addon.enabled!==true) return;
  const labels = addon.labels;
  for (const k of ['open', 'add', 'title', 'empty', 'remove', 'error']) {
    if (typeof labels[k] !== 'string') throw new Error(`Missing label: ${k}`);
  }
  if (!/^[a-f0-9]{32}$/.test(id)) throw new Error('Invalid book id');
  const labelLimit=reader.bookmark_label_max_chars;
  if(!Number.isInteger(labelLimit)||labelLimit<1)throw new Error(labels.error);
  if (installed) return;
  installed = true;

  let currentLoc = null;
  let currentCaption = '';
  let lastError = '';
  let busy = false;
  let marks=[],known=false;
  const sameLoc=(a,b)=>a?.type===b?.type&&a?.value===b?.value;
  const currentMark=()=>marks.find(m=>sameLoc(m.location,currentLoc));
  const quick=document.createElement('button');quick.id='quickBookmark';quick.type='button';quick.disabled=true;
  const syncQuick=()=>{const marked=!!currentMark();quick.setAttribute('aria-pressed',String(marked));document.defaultView.BookBridge.icon(quick,'bookmark',marked?labels.remove:labels.add);};
  syncQuick();document.querySelector('nav')?.append(quick);

  const msgEl = document.getElementById('message');
  const showError = (text) => { lastError = text; if (msgEl) msgEl.textContent = text; };
  const clearOwnError = () => {
    if (msgEl && msgEl.textContent === lastError) msgEl.textContent = '';
    lastError = '';
  };

  const validLoc = (loc) => {
    if (!loc || typeof loc !== 'object') return false;
    if (loc.type === 'pdf_page') return Number.isInteger(loc.value) && loc.value >= 0;
    if (loc.type === 'epub_cfi') return typeof loc.value === 'string' &&
      loc.value.startsWith('epubcfi(') && loc.value.endsWith(')') && loc.value.length > 9 && loc.value.length <= 2048 &&
      !/[\x00-\x1f]/.test(loc.value);
    return false;
  };

  const validate = (data) => {
    if (!data || data.book_id !== id || !Array.isArray(data.marks)) throw new Error(labels.error);
    for (const m of data.marks) {
      if (!m || typeof m.id !== 'string' || !/^[a-f0-9]{32}$/.test(m.id)) throw new Error(labels.error);
      if (!validLoc(m.location)) throw new Error(labels.error);
      if (typeof m.label !== 'string') throw new Error(labels.error);
      if (typeof m.created !== 'number' || !Number.isFinite(m.created)) throw new Error(labels.error);
    }
    return data.marks;
  };

  const { dialog, content } = document.defaultView.BookBridge.dialog({ title: labels.open, className: 'reader-dialog reader-bookmarks' });
  const listUrl = '/api/reader/bookmarks?id=' + id;

  const lbl = document.createElement('label'), name = document.createElement('span'), form = document.createElement('div');
  lbl.className = 'row'; form.className = 'group'; name.textContent = labels.title;
  const input = document.createElement('input');
  input.type = 'text';
  input.maxLength = 2*labelLimit;
  lbl.append(name, input);
  form.appendChild(lbl);
  content.appendChild(form);

  const addBtn = document.createElement('button');
  addBtn.type = 'button';
  addBtn.textContent = labels.add;
  content.appendChild(addBtn);

  const listEl = document.createElement('div');
  listEl.className = 'group';
  content.appendChild(listEl);

  document.body.appendChild(dialog);

  const setBusy = (state) => {
    busy = state;
    quick.disabled=state||!currentLoc;
    openButton.disabled = state || !currentLoc;
    addBtn.disabled = state || !currentLoc;
    for (const b of listEl.querySelectorAll('button')) b.disabled = state;
  };

  const renderList = (marks) => {
    listEl.textContent = '';
    if (!marks.length) {
      const empty = document.createElement('p');
      empty.className = 'state'; empty.textContent = labels.empty;
      listEl.appendChild(empty);
      return;
    }
    for (const mark of marks) {
      const row = document.createElement('div');
      row.className = 'reader-bookmark-row';
      const nav = document.createElement('button');
      nav.type = 'button';
      nav.textContent = mark.label;
      nav.addEventListener('click', () => {
        window.dispatchEvent(new CustomEvent(window.BookBridge.events.navigate, { detail: { location: mark.location } }));
        dialog.close();
      });
      const del = document.createElement('button');
      del.type = 'button';
      del.textContent = labels.remove;
      del.addEventListener('click', () => request('/api/reader/bookmarks/remove', { id, mark_id: mark.id }));
      row.appendChild(nav);
      row.appendChild(del);
      listEl.appendChild(row);
    }
  };

  const request = async (path, body) => {
    if (busy) return false;
    setBusy(true);
    try {
      marks = validate(await window.BookBridge.request(path, body, labels.error));known=true;
      renderList(marks);
      syncQuick();
      clearOwnError();
      return true;
    } catch (e) {
      showError(e.message || labels.error);
      return false;
    } finally {
      setBusy(false);
    }
  };

  quick.onclick=async()=>{
    if(busy||!currentLoc)return;
    const submitted={...currentLoc},caption=currentCaption;
    if(!known&&!await request(listUrl))return;
    const existing=marks.find(m=>sameLoc(m.location,submitted));
    const label=Array.from(String(caption||labels.title).trim()).slice(0,labelLimit).join('')||labels.title.trim().slice(0,labelLimit);
    await request(existing?'/api/reader/bookmarks/remove':'/api/reader/bookmarks',existing?{id,mark_id:existing.id}:{id,location:submitted,label});
  };
  addBtn.addEventListener('click', () => {
    if (busy || !currentLoc) return;
    const label = input.value.trim();
    if (!label || Array.from(label).length > labelLimit) { showError(labels.error); return; }
    request('/api/reader/bookmarks', { id, location: currentLoc, label });
  });

  const openButton = document.createElement('button');
  openButton.type = 'button';
  document.defaultView.BookBridge.icon(openButton, 'bookmark', labels.open);
  openButton.classList.remove('icon-button');
  openButton.classList.add('reader-tool');
  openButton.append(document.createTextNode(labels.open));
  openButton.disabled = true;
  openButton.addEventListener('click', () => {
    if (!input.value.trim() && currentCaption) input.value = currentCaption;
    dialog.showModal();
    request(listUrl);
  });
  const nav = document.getElementById('readerOptions');
  if (nav) (nav.querySelector('.dialog-content') || nav).appendChild(openButton);

  window.addEventListener(window.BookBridge.events.location, (e) => {
    const d = e.detail;
    if (!d || !validLoc(d.location)) return;
    currentLoc = d.location;
    currentCaption = d.caption || '';
    if (document.activeElement !== input) input.value = currentCaption;
    if (!busy) {quick.disabled=false;addBtn.disabled = false; openButton.disabled = false;}
    syncQuick();
  });
  request(listUrl);
}

