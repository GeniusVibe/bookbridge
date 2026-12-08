'use strict';
const copy=BookBridge.message;
const $=id=>document.getElementById(id);let state=null,file=null,currentJob=null,preview={kind:'demo',id:null,page:0,total:0},reading=false,toastTimer,refreshSequence=0,historyVersion='';
const topBar=document.querySelector('.top');if(topBar&&window.ResizeObserver)new ResizeObserver(()=>document.documentElement.style.setProperty('--top-bar-height',topBar.getBoundingClientRect().height+'px')).observe(topBar);
const labels=new Proxy({},{get:(_,key)=>{const name=state?.config.ui.job_status_labels[key];return name?copy(name):undefined;}});
const downloadName=job=>job.name.replace(/\.[^.]+$/,'')+'-'+job.target+'.'+job.format;
function node(tag,text,cls){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;}
let localRequest=null,localModelsSequence=0,localModelsVersion='',accountsVersion='',offlineVersion='',statusVersion='',cabinetVersion='';
const api=async(path,body)=>{try{return await BookBridge.request(path,body,()=>copy('error_request_failed'),{revision:path==='/api/config'?state?.config_revision:undefined});}finally{if(body!==undefined&&path.startsWith('/api/local/')){localRequest=null;localModelsSequence++;}}};
function localSnapshot(){if(!localRequest){const pending=api('/api/local').finally(()=>{if(localRequest===pending)localRequest=null;});localRequest=pending;}return localRequest;}
function toast(text){$('toast').textContent=text;$('toast').classList.remove('hidden');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').classList.add('hidden'),state?.config.ui.toast_ms);}
function settingsMessage(text,bad=false){$('settingsMessage').textContent=text;$('settingsMessage').classList.toggle('error',bad);}
function options(select,rows,value){select.replaceChildren();for(const [val,label]of rows){const el=node('option',label);el.value=val;select.append(el);}if(value!==undefined)select.value=value;}
function timeText(seconds){if(!Number.isFinite(seconds))return '';return seconds<60?copy("template_seconds_short",{v0:seconds}):copy("template_minutes_seconds",{v0:Math.floor(seconds/60),v1:seconds%60});}
async function refresh(initial=false){const sequence=++refreshSequence;initial=initial||!state;try{const next=await api('/api/state'+(state?'?source='+encodeURIComponent($('source').value)+'&target='+encodeURIComponent($('target').value):''));if(sequence!==refreshSequence)return;state=next;$('connectionAlert').classList.add('hidden');applyTheme(state.config);syncUiConfig();if(initial){const c=state.config;providerOptions(c.translation.provider);options($('outputFormat'),c.formats.output.map(x=>[x,x.toUpperCase()]),c.ui.default_output);$('source').value=c.translation.source;$('target').value=c.translation.target;fillLanguageOptions(c);providerHint();}
renderHistory();if(document.body.dataset.view==='documents')loadLibrary().catch(e=>toast(e.message));renderOffline();renderAccounts();renderCabinet();renderModelStatus();if(currentJob){const latest=state.jobs.find(j=>j.id===currentJob.id);if(latest)showJob(latest,false);}if(file?.state==='reading')await checkFile();if(initial)maybeAutoOpenAuth();}catch(error){if(sequence!==refreshSequence)return;$('connectionError').textContent=copy("error_connection_lost_prefix")+error.message;$('connectionAlert').classList.remove('hidden');if(initial)toast(error.message);}}
function providerHint(){
 if(!state)return;renderModelStatus();const p=state.config.providers.find(x=>x.id===$('provider').value);if(!p)return;
 $('providerHint').textContent=p.help||state.config.ui.provider_help[p.managed?'managed':p.type]||'';
 const model=state.config.model_catalog.find(m=>m.id===p.model||m.aliases?.includes(p.model));$('selectedModelHelp').textContent=model?.usage_note||state.config.ui.generic_model_note;
}
const sendFile=async chosen=>{const response=await fetch('/api/upload',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Filename':encodeURIComponent(chosen.name)},body:chosen}),result=await response.json();if(!response.ok)throw Error(result.error);return result;};
async function upload(chosen){if(!chosen)return;if(!state.config.formats.input.includes(chosen.name.split('.').pop().toLowerCase())){toast(copy("error_format_not_supported"));return;}$('fileError').classList.add('hidden');$('fileName').textContent=chosen.name;$('fileDescription').textContent=copy("status_uploading_checking_document");$('startButton').disabled=true;file=null;const uploadSequence=++openSequence;clearTimeout(bookmarkTimer);try{const result=await sendFile(chosen);if(uploadSequence!==openSequence)return;file={...result,state:'reading'};await checkFile();}catch(error){if(uploadSequence===openSequence)fileError(error.message);}}
function fileError(message){$('fileError').textContent=message;$('fileError').classList.remove('hidden');$('fileDescription').textContent=copy("error_choose_another_file_or_fix");$('startButton').disabled=true;}
function presentFile(result){$('fileName').textContent=result.name;$('fileDescription').textContent=(result.pages?copy("template_pages_count_suffix",{v0:result.pages}):'')+copy("template_characters_count",{v0:BookBridge.number(result.characters)});$('startButton').disabled=false;}
async function checkFile(){if(!file||reading)return;reading=true;const fileId=file.id;try{let result=await api('/api/file?id='+fileId);if(file?.id!==fileId)return;const uiLib=state.config.ui.library,pollMs=uiLib?.add_poll_ms??state.config.ui.poll_ms??400,deadline=Date.now()+(uiLib?.add_timeout_ms??pollMs*300);while(result.state==='reading'&&Date.now()<deadline){await new Promise(done=>setTimeout(done,pollMs));result=await api('/api/file?id='+fileId);if(file?.id!==fileId)return;}file=result;if(result.state==='error')fileError(result.error);else if(result.state==='ready'){presentFile(result);if(preview.id!==fileId){preview={kind:'source',id:fileId,page:0,total:file.pages};if(state.config.ui.library){try{const added=await api('/api/library/add',{id:fileId});if(file?.id!==fileId||preview.id!==fileId||preview.kind!=='source')return;preview.bookId=added.id;if(added.trashed)toast(copy("library_duplicate_trashed"));}catch(error){toast(error.message);}}if(file?.id!==fileId||preview.id!==fileId||preview.kind!=='source')return;await showPreview();if(file?.id!==fileId)return;}}}catch(error){if(file?.id===fileId)fileError(error.message);}finally{reading=false;}}
let previewSequence=0,progressTimer;
function updatePreviewCaption(){
 $('previewLabel').title=$('previewLabel').textContent=preview.title||(preview.kind==='output'?copy('label_ready_document'):file?.name||copy('label_source_document'));
 const mode=preview.origin==='output'?preview.outputMode:preview.kind==='output'?(currentJob?.mode||'full'):file?.translation_available===false?'scan':'source';
 $('previewMeta').textContent=state.config.ui.reader.labels['preview_'+mode]||copy('label_ready_document');
}
async function showPreview(){
 if(selectionPanel)selectionPanel.close();
 selectionSequence++;
 const sequence=++previewSequence,requested={id:preview.id,kind:preview.kind,page:preview.page},container=$('previewBody');
 updatePreviewCaption();
 const fmt=preview.kind==='output'?currentJob?.format:file?.format;
 const engine=(state.config.ui.reader.engines||[]).find(e=>e.enabled&&e.formats.includes(fmt));
 if(engine){
  $('pageControls').classList.add('hidden');
  const frame=node('iframe',undefined,'pdf-reader');frame.title=engine.label;frame.allowFullscreen=true;frame.dataset.readerConfig=JSON.stringify(state.config.ui.reader);
  frame.dataset.readerHost='true';frame.dataset.readerTitle=$('previewLabel').textContent;frame.dataset.readerMeta=$('previewMeta').textContent;document.body.dataset.readerFrame='true';
  frame.addEventListener('load',()=>{if(document.body.dataset.view==='read')frame.focus();});
  frame.src=`/reader/index.html?kind=${preview.kind==='output'?'output':'source'}&id=${encodeURIComponent(preview.id)}&page=${preview.page+1}&engine=${encodeURIComponent(engine.id)}&book=${encodeURIComponent(preview.bookId||preview.id)}`;
  container.replaceChildren(frame);return;
 }
 delete document.body.dataset.readerFrame;
 if(requested.kind==='output'){
  $('pageControls').classList.add('hidden');
  const box=node('div',undefined,'text-preview');
  box.append(node('p',copy("notice_preview_unavailable_download_instead"),'image-note'));
  const link=node('a',copy("action_download_ready_document"),'download');
  link.href='/api/download?id='+encodeURIComponent(requested.id);
  if(currentJob)link.download=downloadName(currentJob);
  box.append(link);container.replaceChildren(box);return;
 }
 try{
  const result=await api('/api/preview?id='+encodeURIComponent(requested.id)+'&page='+requested.page);
  if(sequence!==previewSequence)return;
  preview.page=result.page;preview.total=result.total_pages;
  const sheet=node('div',undefined,'text-preview');
  for(const block of result.blocks){const p=node('p',block.kind==='image'?copy("label_image_from_original_document"):block.text,block.kind==='image'?'image-note':undefined);if(block.bold)p.style.fontWeight='bold';sheet.append(p);}
  container.replaceChildren(sheet);
  $('pageControls').classList.toggle('hidden',!(preview.total>1));
  $('previousPage').disabled=preview.page===0;
  $('nextPage').disabled=preview.page>=preview.total-1;
  $('pageLabel').textContent=`${preview.page+1} / ${preview.total}`;
  if(preview.kind==='source'&&preview.bookId)scheduleBookmark(preview.page);
 }catch(error){
  if(sequence!==previewSequence)return;
  container.replaceChildren(node('p',copy("error_load_fragment_failed_prefix")+error.message,'image-note'));
 }
}
$('previousPage').onclick=()=>{if(preview.page>0){preview.page--;showPreview().catch(e=>toast(e.message));}};
$('nextPage').onclick=()=>{if(preview.total>0&&preview.page>=preview.total-1)return;preview.page++;showPreview().catch(e=>toast(e.message));};
$('fileInput').onchange=e=>upload(e.target.files[0]);for(const name of ['dragenter','dragover'])$('dropzone').addEventListener(name,e=>{e.preventDefault();$('dropzone').classList.add('dragover');});for(const name of ['dragleave','drop'])$('dropzone').addEventListener(name,e=>{e.preventDefault();$('dropzone').classList.remove('dragover');if(name==='drop')upload(e.dataTransfer.files[0]);});
$('startButton').onclick=async()=>{if(!file||file.state!=='ready')return;const mode=document.querySelector('input[name="mode"]:checked').value;try{$('startButton').disabled=true;const j=await api('/api/jobs',{file_id:file.id,mode,format:$('outputFormat').value,provider:state.config.translation.provider,source:$('source').value.trim(),target:$('target').value.trim(),use_memory:$('useMemory').checked,check_quality:state.config.quality.enabled});showJob(j);toast(copy("notice_document_accepted_leave_tab_open"));await refresh();}catch(error){toast(error.message);}finally{$('startButton').disabled=false;}};
function showJob(job,scroll=false){currentJob=job;$('jobPanel').classList.remove('hidden');$('jobTitle').textContent=job.state==='done'?copy("status_document_ready"):job.name;$('progress').value=job.progress||0;$('progressText').textContent=`${job.progress||0}%`;$('jobMessage').textContent=job.error||job.message;$('jobTime').textContent=[job.elapsed!==undefined?copy("template_elapsed_time",{v0:timeText(job.elapsed)}):'',job.eta>0?copy("template_eta_remaining",{v0:timeText(job.eta)}):'',job.cached?copy("template_cached_reused",{v0:job.cached}):''].filter(Boolean).join(' · ');$('cancelButton').classList.toggle('hidden',!['queued','running','exporting'].includes(job.state));$('resumeButton').classList.toggle('hidden',!['paused','error'].includes(job.state));$('downloadButton').classList.toggle('hidden',job.state!=='done');$('downloadButton').href='/api/download?id='+job.id;$('downloadButton').download=downloadName(job);$('saveLocalButton').classList.toggle('hidden',job.state!=='done');$('qualityDownload').classList.toggle('hidden',!job.report?.quality);$('qualityDownload').href='/api/quality?id='+job.id;$('report').replaceChildren();for(const text of job.report?.warnings||[])$('report').append(node('p',text));if(job.report?.quality)$('report').append(node('p',copy("template_quality_report_summary",{v0:job.report.quality.checked_segments,v1:job.report.quality.back_translated_segments,v2:job.report.quality.issue_count})));if(job.report?.pages)$('report').prepend(node('p',copy("template_result_pages_count",{v0:job.report.pages})));if(scroll)$('jobPanel').scrollIntoView({behavior:'smooth',block:'nearest'});}
$('cancelButton').onclick=async()=>{try{await api('/api/cancel',{id:currentJob.id});await refresh();}catch(e){toast(e.message);}};$('resumeButton').onclick=async()=>{try{await api('/api/resume',{id:currentJob.id});await refresh();}catch(e){toast(e.message);}};
function renderHistory(){const version=JSON.stringify([state.jobs,state.config.ui.copy,state.config.ui.job_status_labels,state.config.ui.reader.engines]);if(version===historyVersion)return;historyVersion=version;const list=$('historyList');list.replaceChildren();const engines=state.config.ui.reader.engines||[];for(const job of state.jobs){const row=node('div',undefined,'history-row');row.append(node('span',job.format.toUpperCase(),'history-icon'));const info=node('div',undefined,'history-info');info.append(node('strong',job.name),node('small',`${job.mode==='bilingual'?copy("label_two_languages"):job.mode==='convert'?copy("label_format_change"):copy("label_full_translation")} · ${job.source} → ${job.target} · ${job.provider_label}`));row.append(info,node('span',labels[job.state]||job.state,'history-state'));const supported=engines.some(e=>e.enabled&&e.formats.includes(job.format));const open=node('button',job.state==='done'&&supported?copy("action_view"):copy("action_details"),'quiet');open.onclick=async()=>{switchView('translate');switchInput('document');showJob(job,true);if(job.state==='done'&&supported){preview={kind:'output',id:job.id,page:0,total:job.report?.pages||0};await showPreview();switchView('read');}};row.append(open);if(job.state==='done'){if(state.config.plugins.builtins.some(p=>p.id==='library_results'&&p.enabled)){const add=node('button',undefined,'quiet');BookBridge.icon(add,'library',job.library_book_id?copy('action_view'):copy('action_add_result'));add.onclick=async()=>{add.disabled=true;try{if(job.library_book_id)await openLibraryBook({id:job.library_book_id});else{await api('/api/library/result',{id:job.id});await refresh();}}catch(e){toast(e.message);}finally{add.disabled=false;}};row.append(add);}const download=node('a',copy("action_download"),'download');download.href='/api/download?id='+job.id;download.download=downloadName(job);row.append(download);const save=node('button',copy("action_save_to_mac"),'quiet');save.onclick=()=>saveLocal(job.id);row.append(save);const again=node('button',copy("label_other_format"),'quiet');again.onclick=async()=>{switchView('translate');switchInput('document');try{const j=await api('/api/export-again',{id:job.id,format:$('outputFormat').value,mode:document.querySelector('input[name="mode"]:checked').value});showJob(j,true);await refresh();}catch(e){toast(e.message);}};row.append(again);}list.append(row);}}
$('settingsButton').onclick=()=>{fillSettings();$('settings').dataset.view='list';$('settings').showModal();selectSettingsSection(settingsSection,false);};$('closeSettings').onclick=()=>$('settings').close();
$('settingsBack').onclick=()=>{$('settings').dataset.view='list';document.querySelector('.settings-nav [aria-current]')?.focus();};
function numericFields(config,root,save=false){
 for(const [id,rule] of Object.entries(state.capabilities.fields)){
  const field=root.querySelector('#'+id);if(!field)continue;let target=config;
  for(const key of rule.path.slice(0,-1))target=target[key];const key=rule.path.at(-1);
  if(save)target[key]=field.valueAsNumber;else field.value=target[key];
 }
}
function fillSettings(){settingsMessage('');$('checkQuality').checked=state.config.quality.enabled;fillAppearance();options($('reviewProvider'),[['same',copy("label_same_model")],...state.config.providers.map(p=>[p.id,p.label])],state.config.quality?.provider||'same');loadLocalModels().catch(e=>settingsMessage(e.message,true));numericFields(state.config,$('settings'));$('instruction').value=state.config.translation.instruction;$('glossary').value=Object.entries(state.config.translation.glossary).map(([k,v])=>`${k} = ${v}`).join('\n');$('configJson').value=JSON.stringify(state.config,null,2);$('offlineSource').value=$('source').value;$('offlineTarget').value=$('target').value;providerOptions(state.config.translation.provider);connectionFields();loadMainModels();$('probeText').value=state.config.ui.probe_text;renderOffline();BookBridge.applyFields(document,state.capabilities.fields);}
function connectionFields(){
 const p=state.config.providers.find(x=>x.id===$('provider').value),adding=!p,type=p?.type||$('connectionType').value;
 $('connectionEditor').hidden=!adding&&(!p||p.managed||type==='argos'||type==='chatgpt');$('connectionEditor').open=adding;$('newConnectionFields').classList.toggle('hidden',!adding);$('apiFields').classList.toggle('hidden',!!p?.managed||type==='argos'||type==='chatgpt');$('chatgptFields').classList.toggle('hidden',type!=='chatgpt'||adding);
 $('managedConnectionFields').classList.toggle('hidden',!p?.managed);$('offlineConnectionFields').classList.toggle('hidden',type!=='argos');$('modelPicker').classList.toggle('hidden',adding||type==='argos');$('saveConnection').classList.toggle('hidden',!!p?.managed||type==='argos'||(!adding&&type==='chatgpt'));
 $('baseUrl').value=p?.base_url||'';$('localProvider').checked=!!p?.local;$('apiKey').value='';$('apiKey').placeholder=p&&state.keys[p.id]?copy("notice_key_saved_empty_preserves"):copy("placeholder_enter_key_if_needed");$('usageLink').href=state.config.oauth.usage_url;$('manualModel').value=p?.model||'';$('manualModelField').classList.add('hidden');$('saveModel').classList.add('hidden');providerHint();
}
async function saveConnection(){
 const c=structuredClone(state.config);let p=c.providers.find(x=>x.id===$('provider').value);
 if(!p){p={id:'api-'+crypto.randomUUID().slice(0,8),label:$('connectionName').value.trim()||copy("label_my_api"),type:$('connectionType').value,model:'',local:false};c.providers.push(p);}
 if(!p.managed&&p.type!=='argos'&&p.type!=='chatgpt'){p.base_url=$('baseUrl').value.trim().replace(/\/$/,'');p.local=$('localProvider').checked;}
 if(p.type==='chatgpt')p.base_url=c.oauth.resource;
 c.translation.provider=p.id;await api('/api/config',c);if($('apiKey').value&&p.type!=='chatgpt')await api('/api/key',{provider:p.id,key:$('apiKey').value});$('apiKey').value='';await refresh();providerOptions(p.id);connectionFields();settingsMessage(copy("notice_connection_saved"));return p.id;
}

let lastHandledAuthTime=null;
function maybeAutoOpenAuth(){const s=state.auth_status;if(!s||!['connected','missing_grant','error'].includes(s.state))return;if(lastHandledAuthTime===s.time)return;if($('settings').open)return;lastHandledAuthTime=s.time;$('settingsButton').click();selectSettingsSection('connections');}
function renderAccounts(){const version=JSON.stringify([state.accounts,state.active_account,state.auth_status,state.config.ui.copy,state.config.ui.auth]);if(version===accountsVersion)return;accountsVersion=version;$('addAccount').classList.toggle('hidden',!state.accounts.length);const box=$('accounts');box.replaceChildren();for(const account of state.accounts){const row=node('div',undefined,'row account');const span=node('span',account.email);span.append(node('small',account.needs_login?state.config.ui.auth.reauth_label:(account.enabled?copy("label_plan_usage_allowed"):copy("label_plan_usage_not_allowed"))));row.append(span);if(account.id!==state.active_account){const select=node('button',copy("action_select"),'quiet');select.onclick=async()=>{try{await api('/api/auth/select',{id:account.id});await refresh();await loadMainModels();}catch(e){settingsMessage(e.message,true);}};row.append(select);}else row.append(node('small',copy("status_selected")));const logout=node('button',copy("action_disable"),'quiet');logout.onclick=async()=>{try{const result=await api('/api/auth/signout',{id:account.id});settingsMessage(result.message,!result.revoked);await refresh();await loadMainModels();}catch(e){settingsMessage(e.message,true);}};row.append(logout);box.append(row);}const status=state.auth_status;if(status?.message){const hint=node('p',undefined,'hint');hint.role='status';let text=status.message;if(status.stage)text+=' · '+status.stage;if(status.http>0)text+=' (HTTP '+status.http+')';hint.textContent=text;box.append(hint);}if(status?.state==='error'&&!state.accounts.length){const label=copy("action_start_new_login");const btn=node('button',label,'quiet');btn.title=state.config.ui.auth?.fresh_help||'';btn.onclick=()=>signIn(null,true);box.append(btn);}}
function cabinetValue(id){
 if(id==='account'){
  const active=state.accounts.find(a=>a.id===state.active_account);
  if(!active)return copy('status_needs_login');
  if(active.needs_login)return state.config.ui.auth?.reauth_label||copy('status_needs_login');
  return active.enabled?active.email||copy('status_needs_login'):copy('label_plan_usage_not_allowed');
 }
 if(id==='translator'){
  const p=state.config.providers.find(x=>x.id===state.config.translation.provider),status=state.provider_status?.find(x=>x.id===p?.id);
  if(!p)return state.config.translation.provider||'';
  return status?`${status.model_name}, ${providerStatusText(status.state)}`:p.label;
 }
 if(id==='languages'){
  const names=state.config.languages||{};
  return `${names[state.config.translation.source]||state.config.translation.source} → ${names[state.config.translation.target]||state.config.translation.target}`;
 }
 if(id==='appearance'){
  const theme=state.config.ui.theme;
  return `${theme.font_labels?.[theme.font]||theme.font}, ${BookBridge.number(theme.font_size)}`;
 }
 return undefined;
}
// Cabinet: a config-driven summary only. Each row opens the section that owns the setting; the BookBridge account row links to the full cabinet on the sync server (ui.cabinet.auth_url). No second editor lives here.
function renderCabinet(){
 if(!state)return;
 const cabinet=state.config.ui.cabinet,list=$('cabinetList');
 if(!cabinet||!list)return;
 const version=JSON.stringify([cabinet,state.accounts,state.active_account,state.provider_status,state.config.translation,state.config.providers,state.config.languages,state.config.ui.theme,state.config.ui.copy,state.config.ui.auth]);
 if(version===cabinetVersion)return;cabinetVersion=version;
 $('cabinetHint').textContent=cabinet.hint||'';
 list.replaceChildren();
 for(const row of cabinet.rows||[]){
  if(row.id==='bookbridge'){
   if(!cabinet.auth_url)continue;
   const link=node('a',undefined,'nav-row cabinet-row');link.dataset.cabinet=row.id;link.href=cabinet.auth_url;link.target='_blank';link.rel='noopener noreferrer';
   let host=cabinet.auth_url;
   try{host=new URL(cabinet.auth_url).host;}catch(e){/* keep the configured value as the visible text */}
   link.setAttribute('aria-label',`${row.label}: ${host}`);link.title=cabinet.auth_url;
   link.append(node('span',row.label),node('span',host,'value'));
   list.append(link);
   continue;
  }
  const value=cabinetValue(row.id);
  if(value===undefined){console.warn('Unknown cabinet row: '+row.id);continue;}
  const button=node('button',undefined,'nav-row cabinet-row');button.type='button';button.dataset.cabinet=row.id;
  button.setAttribute('aria-label',`${row.label}: ${value}`);button.title=value;
  button.append(node('span',row.label),node('span',value,'value'));
  button.onclick=()=>selectSettingsSection(row.section);
  list.append(button);
 }
}
function renderOffline(){if(!state)return;providerHint();const version=JSON.stringify([state.offline,state.installation,state.capabilities.djvu,state.config.ui.copy]);if(version===offlineVersion)return;offlineVersion=version;const list=$('installedLanguages');list.replaceChildren();for(const row of state.offline)list.append(node('p',row.name||`${row.source} → ${row.target}`));if(!state.offline.length)list.append(node('p',copy("notice_packages_not_installed"),'state'));$('installationMessage').textContent=state.installation.message;$('installLanguage').disabled=state.installation.state==='running';$('djvuStatus').textContent=state.capabilities.djvu?copy("notice_djvulibre_installed"):copy("error_djvulibre_not_found");}
$('installLanguage').onclick=async()=>{try{await api('/api/offline/install',{source:$('offlineSource').value.trim(),target:$('offlineTarget').value.trim()});await refresh();}catch(e){settingsMessage(e.message,true);}};
$('saveLayout').onclick=async()=>{try{const c=structuredClone(state.config);numericFields(c,document.querySelector('[data-panel=layout]'),true);c.translation.instruction=$('instruction').value;const glossary={};for(const line of $('glossary').value.split('\n')){if(!line.trim())continue;const i=line.indexOf('=');if(i<1)throw Error(copy("hint_dictionary_format"));glossary[line.slice(0,i).trim()]=line.slice(i+1).trim();}c.translation.glossary=glossary;await api('/api/config',c);await refresh();settingsMessage(copy("notice_style_and_dictionary_saved"));}catch(e){settingsMessage(e.message,true);}};
$('saveConfig').onclick=async()=>{try{const c=structuredClone(state.config);numericFields(c,document.querySelector('[data-panel=config]'),true);await api('/api/config',c);await refresh(true);fillSettings();settingsMessage(copy("notice_settings_applied_restart_required"));}catch(e){settingsMessage(e.message,true);}};
$('exportConfig').onclick=()=>{const blob=new Blob([JSON.stringify(state.config,null,2)],{type:'application/json'});const a=node('a');a.href=URL.createObjectURL(blob);a.download='bookbridge-config.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);};
$('memoryInput').onchange=async e=>{try{const data=JSON.parse(await e.target.files[0].text());const result=await api('/api/memory/import',data);settingsMessage(copy("template_translation_pairs_imported",{v0:result.count}));}catch(error){settingsMessage(error.message,true);}e.target.value='';};
refresh(true).catch(e=>toast(e.message));
let modelActionBusy=false;
function modelButton(actions,key,action,disabled=false,icon){const label=copy(key),b=node('button',icon?undefined:label,icon?'icon-button destructive':'secondary');b.type='button';b.dataset.modelAction=key;if(icon)BookBridge.icon(b,icon,label);b.disabled=disabled;b.onclick=async()=>{modelActionBusy=true;b.disabled=true;settingsMessage(copy("status_performing_action"));try{await action();await refresh(true);settingsMessage(copy("status_done_with_period"));}catch(e){settingsMessage(e.message,true);}finally{modelActionBusy=false;localModelsVersion='';await loadLocalModels();}};actions.append(b);}
async function loadLocalModels(){
 if(modelActionBusy)return;
 const sequence=++localModelsSequence,data=await localSnapshot();if(sequence!==localModelsSequence||modelActionBusy)return;const version=JSON.stringify([data,state.busy,state.config.ui.copy]);if(version===localModelsVersion)return;localModelsVersion=version;const hw=data.hardware;
 $('hardwareInfo').textContent=copy("template_hardware_info",{v0:hw.architecture,v1:hw.ram_gb,v2:hw.os});
 $('runtimeStatus').textContent=data.starting?copy("status_loading_model_into_memory"):data.running?copy("template_running_model_name",{v0:data.models.find(x=>x.id===data.loaded)?.name||data.loaded}):data.runtime_installed?copy("notice_engine_installed_select_model"):copy(data.runtime_available?"notice_engine_not_installed_see_docs":"notice_engine_unavailable_here");
 $('runtimeActions').replaceChildren();if(data.runtime_available&&!data.runtime_installed)modelButton($('runtimeActions'),'action_install_engine',()=>{settingsMessage(copy("status_installing_engine"));return api('/api/local/runtime',{});},state.busy);
 const box=$('localModels'),expanded=new Set([...box.querySelectorAll('details[open]')].map(e=>e.dataset.modelDetails)),focused=document.activeElement,focusKey=box.contains(focused)?[focused.closest('[data-model]')?.dataset.model,focused.dataset.modelAction]:null;box.replaceChildren();
 for(const m of data.models){
  const card=node('article',undefined,'model-card');card.dataset.model=m.id;const head=node('div',undefined,'model-card-head');head.append(node('strong',m.name));card.append(head);
  const details=node('details',undefined,'model-details');details.dataset.modelDetails=m.id;details.open=expanded.has(m.id);details.append(node('summary',copy('action_details')));
  details.append(node('p',copy("template_model_size_ram_license",{v0:m.size?BookBridge.size(m.size)+copy("label_size_separator"):'',v1:m.recommended_ram_gb,v2:m.license}),'hint'),node('p',copy(m.recommended_ram_gb<=hw.ram_gb?'label_fits_in_memory':'status_insufficient_memory'),'hint'));
  const link=node('a',copy("label_source_and_license"));link.href=m.source_url;link.target='_blank';link.rel='noopener';details.append(link);if(m.installed)details.append(node('p',copy('status_downloaded_sha256_verified'),'hint'));
  const d=m.download,status=m.loaded?copy("status_model_running"):m.installed?copy("status_model_downloaded"):m.external_only?copy("label_connection_via_api"):m.partial_bytes?copy("template_partial_download",{v0:BookBridge.size(m.partial_bytes)}):copy("status_not_downloaded_yet");
  head.append(node('span',status,'model-status-line'));if(d?.message)card.append(node('p',d.message,'model-status-line'));
  if(d?.state==='downloading'){const progress=node('progress');progress.max=d.total||1;progress.value=d.bytes;card.append(progress,node('small',`${Math.round(d.bytes/Math.max(d.total,1)*100)}%`));}
  const actions=node('div',undefined,'model-actions');
  const button=(...args)=>modelButton(actions,...args);
  if(d?.state==='downloading')button('action_pause_download',()=>api('/api/local/cancel',{id:m.id}));
  else if(!m.installed&&!m.external_only)button(m.partial_bytes?'action_resume_download':'action_download',()=>api('/api/local/download',{id:m.id}));
  if(m.installed&&!m.loaded)button('action_launch_and_select',async()=>{settingsMessage(copy("status_loading_model_may_take_minutes"));await api('/api/local/start',{id:m.id});const c=structuredClone(state.config);const p=c.providers.find(x=>x.managed);p.model=m.id;c.translation.provider=p.id;await api('/api/config',c);},data.starting||state.busy||m.recommended_ram_gb>hw.ram_gb);
  if(m.loaded)button('action_stop',()=>api('/api/local/stop',{}),state.busy);
  if((m.installed||m.partial_bytes)&&!m.loaded&&d?.state!=='downloading')button('action_delete_model_file',()=>api('/api/local/delete',{id:m.id}),state.busy,'trash');
  card.append(actions,details);box.append(card);
 }
 if(focusKey&&document.activeElement===document.body){const card=[...box.children].find(e=>e.dataset.model===focusKey[0]);const target=focusKey[1]?[...card?.querySelectorAll('button')||[]].find(e=>e.dataset.modelAction===focusKey[1]):card?.querySelector('summary');target?.focus({preventScroll:true});}
}
$('probeButton').onclick=async()=>{const b=$('probeButton');b.disabled=true;$('probeResult').textContent=copy("status_performing_real_translation");try{const p=state.config.providers.find(p=>p.id===$('provider').value);if(p.type!=='argos')await saveConnection(p.type==='chatgpt');const r=await api('/api/probe',{provider:p.id,source:$('source').value.trim(),target:$('target').value.trim(),text:$('probeText').value});$('probeResult').textContent=copy("template_translation_result_report",{v0:r.translation,v1:r.seconds,v2:r.characters_per_second,v3:r.model||copy("label_language_pack"),v4:r.warnings.length?copy("label_possible_error_signs_prefix")+r.warnings.join(', '):copy("notice_no_automatic_error_signs"),v5:r.note});}catch(e){$('probeResult').textContent=e.message;}finally{b.disabled=false;}};
$('saveReview').onclick=async()=>{try{const c=structuredClone(state.config);c.quality={...(c.quality||{}),provider:$('reviewProvider').value,enabled:$('checkQuality').checked};await api('/api/config',c);await refresh();settingsMessage(copy("notice_validation_settings_saved"));}catch(e){settingsMessage(e.message,true);}};


async function saveLocal(id){try{const r=await api('/api/save-local',{id});$('savedPath').textContent=copy("notice_file_saved_prefix")+r.path;toast(copy("notice_saved_to_finished_documents_folder"));}catch(e){toast(e.message);}}
$('saveLocalButton').onclick=()=>saveLocal(currentJob.id);

function providerStatusText(code){
 const labels={unverified:copy("status_not_checked"),not_configured:copy("status_needs_connection"),not_signed_in:copy("status_needs_login"),not_installed:copy("status_needs_installation"),external_only:copy("label_external_api"),insufficient_memory:copy("status_insufficient_memory"),stopped:copy("status_stopped_feminine"),starting:copy("status_loading_feminine"),ready:copy("status_ready_feminine"),working:copy("status_working"),error:copy("status_error")};
 return labels[code]||code;
}
function renderModelStatus(){
 if(!state)return;const p=state.provider_status?.find(x=>x.id===state.config.translation.provider);if(!p)return;updateMainModelButton(p);const version=JSON.stringify([p,state.config.ui.copy]);if(version===statusVersion)return;statusVersion=version;
 $('selectedTranslator').textContent=p.model_name+' · '+providerStatusText(p.state);$('translatorOptions').dataset.state=p.state;const box=$('modelStatus'),word=node('span',undefined,'value'),head=node('div',undefined,'row');box.dataset.state=p.state;word.append(node('i',undefined,'status-dot'),providerStatusText(p.state));head.append(node('strong',p.model_name),word);
 box.replaceChildren(head,node('p',p.message,'hint'));
 if(p.last_request)box.append(node('p',copy("template_last_request_time",{v0:BookBridge.date(p.last_request,{timeStyle:'medium'}),v1:p.last_seconds!==undefined?' · '+p.last_seconds+copy("label_seconds_suffix"):''}),'hint'));
}
let mainModelsSequence=0;
function mainMessage(text){$('mainConnectionMessage').textContent=text;}
function providerOptions(selected){
 const select=$('provider');select.replaceChildren();
 const groups=[[copy("status_ready_to_work"),p=>state.provider_status?.find(s=>s.id===p.id)?.state==='ready'],[copy("label_configured_connections"),p=>!!state.keys[p.id]||(p.type==='chatgpt'&&state.accounts.length>0)],[copy("action_add_or_configure"),()=>true]];
 const used=new Set();
 for(const [label,test] of groups){const group=node('optgroup');group.label=label;for(const p of state.config.providers){if(used.has(p.id)||!test(p))continue;used.add(p.id);const s=state.provider_status?.find(x=>x.id===p.id);const op=node('option',p.label);op.value=p.id;group.append(op);}if(group.children.length)select.append(group);}
 const add=node('option',copy("action_add_api_or_account"));add.value='__add__';select.append(add);select.value=selected;
}
async function loadMainModels(){
 if(!state)return;const id=$('provider').value,p=state.config.providers.find(x=>x.id===id);if(!p)return;
 const seq=++mainModelsSequence;mainMessage(copy("status_fetching_models"));$('mainModel').disabled=true;
 try{let rows;if(p.type==='argos')rows=[{id:'',name:'Argos'}];else if(p.managed){const data=await localSnapshot();rows=data.models.map(m=>({id:m.id,name:m.name+(m.loaded?copy("label_suffix_working"):m.installed?copy("label_suffix_installed"):copy("label_suffix_not_downloaded"))}));}else rows=(await api('/api/models?provider='+encodeURIComponent(id))).models;
 if(seq!==mainModelsSequence)return;showModelChoices(rows,p);mainMessage(rows.length?'':copy("notice_service_returned_no_models_manual_id"));
 }catch(e){if(seq!==mainModelsSequence)return;showModelChoices([],p);mainMessage(e.message);}
}


api('/api/queue').then(r=>renderQueue(r.text)).catch(()=>{$('queueText').textContent=copy("notice_plan_location");});

function renderQueue(text){const box=$('queueText');box.replaceChildren();for(const line of text.split('\n')){if(/^## /.test(line)){box.append(node('h3',line.slice(3)));continue;}const item=line.match(/^- \[([ xX])\] (.*)/);if(item){const label=node('label',undefined,'queue-item');const check=node('input');check.type='checkbox';check.checked=item[1].toLowerCase()==='x';check.disabled=true;label.append(check,node('span',item[2]));box.append(label);}}}
$('translateQuickText').onclick=async()=>{const button=$('translateQuickText');if(!$('quickText').value.trim()){toast(copy("placeholder_enter_text_for_translation"));return;}button.disabled=true;$('quickTextTiming').textContent=copy("status_translating_ellipsis");try{const r=await api('/api/probe',{provider:state.config.translation.provider,source:$('source').value.trim(),target:$('target').value.trim(),text:$('quickText').value});$('quickTranslation').value=r.translation;$('copyQuickTranslation').disabled=false;$('quickTextTiming').textContent=copy("template_translation_inline_result",{v0:r.seconds,v1:r.model||'Argos / CTranslate2',v2:r.warnings.length?copy("label_suffix_has_possible_errors"):''});await refresh();}catch(e){$('quickTextTiming').textContent=e.message;}finally{button.disabled=false;}};
$('quickText').onkeydown=e=>{if((e.metaKey||e.ctrlKey)&&e.key==='Enter'){e.preventDefault();$('translateQuickText').click();}};
$('copyQuickTranslation').onclick=async()=>{try{await navigator.clipboard.writeText($('quickTranslation').value);toast(copy("notice_translation_copied"));}catch(e){$('quickTranslation').focus();$('quickTranslation').select();toast(copy("notice_selected_translation_copy_manually"));}};

let themeVersion='',mainModelBusy=false;
function applyTheme(c){
 const version=JSON.stringify([c.ui.theme,c.ui.breakpoints]);if(version===themeVersion)return;const initialized=!!themeVersion;themeVersion=version;
 document.querySelector('meta[name="theme-color"]').content=c.ui.theme.colors.primary;if(!initialized)return;
 const query='?v='+encodeURIComponent(version);
 BookBridge.updateStyles(['/theme.css','/components.css','/style.css'],version);
 document.querySelector('link[rel="icon"]').href='/icon.svg'+query;
 document.querySelector('.brand img').src='/icon.svg'+query;
 document.querySelector('.pdf-reader')?.contentWindow?.postMessage({type:window.BookBridge.events.theme,version},location.origin);
 
}
function fillAppearance(){const t=state.config.ui.theme;$('themePrimary').value=t.colors.primary;options($('themeFont'),state.capabilities.theme_fonts.map(id=>[id,t.font_labels[id]]),t.font);}
$('saveAppearance').onclick=async()=>{try{const c=structuredClone(state.config),t=c.ui.theme;t.colors.primary=$('themePrimary').value;t.font=$('themeFont').value;numericFields(c,document.querySelector('[data-panel=appearance]'),true);await api('/api/config',c);await refresh();settingsMessage(copy("notice_view_updated_everywhere"));}catch(e){settingsMessage(e.message,true);}};
function updateMainModelButton(status){
 const p=state.config.providers.find(x=>x.id===state.config.translation.provider),b=$('toggleMainModel');b.classList.toggle('hidden',!p?.managed);if(!p?.managed)return;
 const running=['ready','working'].includes(status.state);b.textContent=mainModelBusy?copy("status_please_wait"):running?copy("action_stop_model"):copy("action_start_model");b.dataset.running=running?'yes':'no';b.disabled=mainModelBusy||state.busy||['starting','not_installed','external_only','insufficient_memory'].includes(status.state);
}
function switchView(view){if(view==='documents')libraryPickerPromise?.then(p=>p.close()).catch(()=>{});document.body.dataset.view=view;const pluginItem=navigationRows().find(x=>x.id===view&&x.module);if(pluginItem){document.body.dataset.pluginView=view;showPluginView(pluginItem);}else delete document.body.dataset.pluginView;if(view==='read')$('previewBody').querySelector('iframe.pdf-reader')?.focus();for(const b of document.querySelectorAll('button[data-view]'))b.setAttribute('aria-pressed',String(b.dataset.view===view));$('sectionTitle').textContent=state.config.ui.navigation.find(x=>x.id===view)?.label||'';updatePreviewCaption();if(view==='documents')loadLibrary().catch(e=>toast(e.message));}
for(const b of document.querySelectorAll('button[data-view]'))b.onclick=()=>switchView(b.dataset.view);

let uiVersion='',refreshTimer,modelTimer;
function syncUiConfig(){
 const ui=state.config.ui,version=JSON.stringify([ui,state.config.app.name]);if(version===uiVersion)return;uiVersion=version;window.BookBridgeUI=ui.copy;BookBridge.bind(document,ui.copy);
clearInterval(refreshTimer);clearInterval(modelTimer);refreshTimer=setInterval(()=>refresh(),ui.poll_ms);modelTimer=setInterval(()=>{const mp=document.querySelector('[data-panel="models"]');if($('settings').open&&mp&&!mp.closest('.hidden')&&(!mp.closest('details')||mp.closest('details').open))loadLocalModels().catch(e=>settingsMessage(e.message,true));},ui.model_poll_ms);
 const notesAddon=state.config.ui.reader.addons.find(a=>a.id==='selection'),notesLabel=notesAddon?.labels?.notes;$('openAllAnnotations').setAttribute('aria-label',notesLabel||'');$('openAllAnnotations').title=notesLabel||'';$('openAllAnnotations').hidden=!notesAddon?.enabled||!notesAddon?.annotations?.enabled||!notesLabel;if(notesAddon?.enabled&&notesAddon?.annotations?.enabled&&!notesLabel)console.warn('Missing selection notes label');
 $('quickText').maxLength=ui.quick_translation.max_chars;$('fileInput').accept=state.config.formats.input.map(x=>'.'+x).join(',');$('formatList').textContent=state.config.formats.input.map(x=>x.toUpperCase()).join(', ');
 options($('connectionType'),Object.entries(ui.connection_types),$('connectionType').value||'chat');
 BookBridge.applyFields(document,state.capabilities.fields);
 renderNavigation();renderSettingsSections();BookBridge.updateSheets(state.sheet_config);
 document.title=state.config.app.name+copy("label_app_subtitle_book_translation");document.querySelector('.brand span').textContent=state.config.app.name;
}

async function loadPlugins(){
 const data=await api('/api/plugins'),box=$('pluginList');box.replaceChildren();
 const setBusy=busy=>{loadPlugins.saving=busy;for(const el of box.querySelectorAll('[data-plugin-toggle]'))el.disabled=busy||el.dataset.blocked==='1';};
 const save=async(row,enabled)=>{
  if(loadPlugins.saving)return false;let committed=false;setBusy(true);
  try{await api('/api/extensions/toggle',{kind:row.kind,id:row.id,enabled});committed=true;await refresh();await loadPlugins();return true;}
  catch(e){settingsMessage(e.message,true);return committed;}finally{setBusy(false);}
 };
 for(const group of data.groups){
  const section=node(group.collapsed?'details':'section',undefined,group.collapsed?'settings-disclosure':'stack'),list=node('div',undefined,'group');
  section.append(node(group.collapsed?'summary':'h3',group.label),list);box.append(section);
  for(const row of data.extensions.filter(r=>r.kind===group.id)){
   const card=node('article',undefined,'row'),check=node('input'),name=node('label');
   card.dataset.extensionId=row.kind+':'+row.id;if(row.kind==='addon')card.dataset.addonId=row.id;
   check.type='checkbox';check.id=row.kind+'-'+row.id;check.checked=row.enabled;check.dataset.pluginToggle='1';check.dataset.blocked=String(Number(row.required||!row.enabled&&row.blocked));check.disabled=loadPlugins.saving||check.dataset.blocked==='1';check.setAttribute('aria-label',row.label);
   name.htmlFor=check.id;name.append(node('strong',row.label));card.append(name);
   check.onchange=async()=>{const old=!check.checked;if(!await save(row,check.checked)&&document.contains(check))check.checked=old;};
   if(row.message)name.append(node('small',row.message));
   if(row.runtime_error)name.append(node('small',copy('error_extension_failed')));
   if(row.source_url){try{const url=new URL(row.source_url,location.origin);if(url.protocol==='https:'){const link=node('a',state.config.ui.reader.labels.project_link);link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';name.append(link);}}catch{console.warn('Invalid extension source link');}}
   if(row.kind==='native'){
    const run=node('button',copy('action_check_on_entered_text'),'quiet');run.disabled=!row.enabled||!row.installed;
    run.onclick=async()=>{run.disabled=true;$('pluginResult').textContent=copy('status_executing');try{const result=await api('/api/plugins/run',{id:row.id,text:$('quickText').value,language:$('source').value.trim()});$('pluginResult').textContent=JSON.stringify(result.result,null,2)+'\n'+result.seconds+copy('label_seconds_suffix');}catch(e){$('pluginResult').textContent=e.message;}finally{run.disabled=!row.enabled||!row.installed;}};card.append(run);
   }
   card.append(check);list.append(card);
  }
 }
 const hint=state.config.ui.reader.labels.addons_apply_hint;if(hint)box.append(node('p',hint,'hint'));
}

function fillLanguageOptions(c){const rows=Object.entries(c.languages).map(([id,name])=>[id,name+' · '+id]);for(const [id,key] of Object.entries({source:'source',target:'target',offlineSource:'source',offlineTarget:'target'})){const value=c.translation[key],available=rows.some(x=>x[0]===value)?rows:[...rows,[value,value]];options($(id),available,value);}}
function pluginContext(){return {api,node,toast,copy,icon:BookBridge.icon,dialog:BookBridge.dialog,config:()=>state.config,openBook:openLibraryBook,refreshLibrary:loadLibrary,slot:id=>document.querySelector('[data-plugin-slot="'+id+'"]')};}
// A navigation row with a module is a plugin screen: mounted once, then only shown and hidden.
const pluginViews=new Map();
async function showPluginView(item){
 if(!pluginViews.has(item.id)){const box=node('section',undefined,'plugin-pane');box.dataset.plugin=item.id;$('pluginView').append(box);pluginViews.set(item.id,import('/'+item.module).then(m=>m.mount(box,pluginContext())));}
 for(const pane of $('pluginView').children)pane.hidden=pane.dataset.plugin!==item.id;
 try{(await pluginViews.get(item.id))?.show?.();}catch(error){pluginViews.delete(item.id);$('pluginView').querySelector('[data-plugin="'+item.id+'"]')?.remove();toast(error.message);}
}
let pluginsBooted=false;
function bootPlugins(){if(pluginsBooted)return;pluginsBooted=true;for(const row of state.config.plugins.builtins)if(row.enabled&&row.boot)import('/'+row.boot).then(m=>m.install(pluginContext())).catch(e=>toast(e.message));}
const navigationRows=()=>state.config.ui.navigation.filter(item=>!item.plugin||state.config.plugins.builtins.some(p=>p.id===item.plugin&&p.enabled));
function renderNavigation(){bootPlugins();const nav=document.querySelector('.view-tabs');nav.replaceChildren();for(const item of navigationRows()){const button=BookBridge.icon(node('button'),item.icon,item.label);button.classList.remove('icon-button');button.append(node('span',item.label));button.dataset.view=item.id;button.onclick=()=>switchView(item.id);nav.append(button);}$('openLibraryPicker').hidden=false;$('openLibraryPicker').setAttribute('aria-label',state.config.ui.library.picker_open);$('openLibraryPicker').title=state.config.ui.library.picker_open;$('pickFromLibrary').textContent=state.config.ui.library.picker_open;switchView(document.body.dataset.view||state.config.ui.default_view||'translate');const inputs=$('inputTabs');inputs.replaceChildren();for(const item of state.config.ui.input_modes){const button=node('button',item.label);button.dataset.input=item.id;button.onclick=()=>switchInput(item.id);inputs.append(button);}switchInput(document.body.dataset.input||state.config.ui.default_input);}
function switchInput(id){document.body.dataset.input=id;for(const button of document.querySelectorAll('button[data-input]'))button.setAttribute('aria-pressed',String(button.dataset.input===id));}
function normalizedSettings(sections){return (sections||[]).map(r=>({id:r.id,label:r.label,panels:(r.panels||[{id:r.id,label:r.label,collapsed:false}]).map(p=>({id:p.id,label:p.label===undefined?r.label:p.label,collapsed:!!p.collapsed}))}));}

function resolveGroupIfNeeded(groups,id){if(groups.some(g=>g.id===id))return id;const g=groups.find(g=>g.panels.some(p=>p.id===id));return g?g.id:null;}

let settingsSection='';
// Sections are rows of one list. On a phone the list and a section's content take turns (data-view); wide screens show both.
function renderSettingsSections(){
 const groups=normalizedSettings(state.config.ui.settings_sections),current=resolveGroupIfNeeded(groups,settingsSection)||groups[0].id,dialog=$('settings');
 const list=node('div',undefined,'group');
 for(const g of groups){const b=node('button',g.label,'nav-row');b.type='button';b.dataset.tab=g.id;b.onclick=()=>selectSettingsSection(g.id);list.append(b);}
 dialog.querySelector('.settings-nav').replaceChildren(list);
 const snap=new Map();document.querySelectorAll('[data-panel]').forEach(el=>snap.set(el.dataset.panel,{panel:el,details:el.closest('details.settings-disclosure')}));
 const host=dialog.querySelector('.dialog-content');host.querySelectorAll('[data-settings-group]').forEach(s=>s.remove());
 for(const g of groups){const sec=node('section',undefined,'stack');sec.dataset.settingsGroup=g.id;sec.append(node('h3',g.label,'settings-heading'));
  for(const p of g.panels){const e=snap.get(p.id);if(!e){throw new Error(copy("error_settings_panel_not_found_in_dom")+p.id);}snap.delete(p.id);
   if(p.collapsed){const d=e.details||node('details');d.className='settings-disclosure';if(!e.details)d.replaceChildren(node('summary',p.label));else{const sm=d.querySelector('summary');if(sm)sm.textContent=p.label;}d.append(e.panel);sec.append(d);}
   else{e.panel.classList.remove('hidden');sec.append(e.panel);}}
  host.append(sec);}
 for(const e of snap.values()){e.panel.classList.add('hidden');host.append(e.panel);}
 selectSettingsSection(current,false);
}

function selectSettingsSection(id,drill=true){
 const groups=normalizedSettings(state.config.ui.settings_sections),gid=resolveGroupIfNeeded(groups,id);
 if(!gid)return;
 const g=groups.find(x=>x.id===gid),member=id!==gid?g.panels.find(p=>p.id===id):null,dialog=$('settings');
 settingsSection=gid;if(drill)dialog.dataset.view='detail';
 for(const b of document.querySelectorAll('[data-tab]')){if(b.dataset.tab===gid)b.setAttribute('aria-current','true');else b.removeAttribute('aria-current');}
 let sec=null;
 for(const s of document.querySelectorAll('[data-settings-group]')){const on=s.dataset.settingsGroup===gid;s.classList.toggle('hidden',!on);if(on){sec=s;for(const el of s.querySelectorAll('[data-panel]'))el.classList.remove('hidden');}}
 settingsMessage('');
 if(drill){dialog.querySelector('.dialog-content').scrollTop=0;const heading=sec?.querySelector('.settings-heading');if(heading&&!document.activeElement?.offsetParent){heading.tabIndex=-1;heading.focus();}}
 if(member&&sec){const el=[...sec.querySelectorAll('[data-panel]')].find(x=>x.dataset.panel===member.id);if(el){const d=el.closest('details');if(d)d.open=true;if(el.scrollIntoView)el.scrollIntoView({block:'nearest'});}}
 if(dialog.open&&(gid==='models'||(member&&member.id==='models')))loadLocalModels().catch(e=>settingsMessage(e.message,true));
 if(dialog.open&&g.panels.some(p=>p.id==='plugins'))loadPlugins().catch(e=>settingsMessage(e.message,true));
 if(g.panels.some(p=>p.id==='config')){$('configJson').readOnly=true;$('configJson').value=JSON.stringify(state.config,null,2);}
}
$('browserInfo').textContent=navigator.userAgent;
document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key===','){e.preventDefault();$('settingsButton').click();}});

function showModelChoices(rows,p){const choices=rows.map(x=>[x.id,x.name]);if(p.model&&!choices.some(x=>x[0]===p.model))choices.unshift([p.model,p.model]);if(!p.model&&p.type!=='argos')choices.unshift(['',copy("placeholder_select_model")]);if(!p.managed&&p.type!=='argos')choices.push(['__manual__',copy("action_specify_id_manually")]);options($('mainModel'),choices,p.model||'');$('mainModel').disabled=p.type==='argos';}
$('provider').onchange=async()=>{try{connectionFields();if($('provider').value==='__add__'){mainMessage(copy("placeholder_enter_address_and_save"));return;}const c=structuredClone(state.config);c.translation.provider=$('provider').value;await api('/api/config',c);await refresh();providerHint();await loadMainModels();}catch(e){settingsMessage(e.message,true);}};
$('source').onchange=$('target').onchange=()=>{providerHint();refresh();};
$('connectionType').onchange=connectionFields;
$('saveConnection').onclick=()=>saveConnection().then(loadMainModels).catch(e=>settingsMessage(e.message,true));
$('mainModel').onchange=()=>{const manual=$('mainModel').value==='__manual__';$('manualModelField').classList.toggle('hidden',!manual);$('saveModel').classList.toggle('hidden',!manual);if(!manual&&$('mainModel').value)saveSelectedModel().catch(e=>settingsMessage(e.message,true));};
async function saveSelectedModel(){const c=structuredClone(state.config),p=c.providers.find(x=>x.id===$('provider').value);if(!p)return;const model=$('mainModel').value==='__manual__'?$('manualModel').value.trim():$('mainModel').value;if(!model)throw Error(copy("placeholder_enter_model_id"));p.model=model;c.translation.provider=p.id;await api('/api/config',c);await refresh();providerHint();mainMessage(copy("notice_model_saved"));}
$('saveModel').onclick=()=>saveSelectedModel().catch(e=>settingsMessage(e.message,true));
$('reloadMainModels').onclick=async()=>{try{const p=state.config.providers.find(x=>x.id===$('provider').value);if(p&&!p.managed&&!['argos','chatgpt'].includes(p.type))await saveConnection();await loadMainModels();}catch(e){settingsMessage(e.message,true);}};
async function signIn(profile,fresh=false){try{const data=await api('/api/auth/start',{profile,fresh});location.assign(data.url);}catch(e){settingsMessage(e.message,true);}}
$('signIn').onclick=()=>signIn(state.active_account||null);$('addAccount').onclick=()=>signIn(null,true);
$('manageModels').onclick=()=>selectSettingsSection('models');$('manageLanguages').onclick=()=>selectSettingsSection('offline');
$('openConnections').onclick=()=>{$('settingsButton').click();selectSettingsSection('connections');};
$('toggleMainModel').onclick=async()=>{const b=$('toggleMainModel'),p=state.config.providers.find(x=>x.id===state.config.translation.provider);if(!p?.managed)return;mainModelBusy=true;b.disabled=true;try{await api(b.dataset.running==='yes'?'/api/local/stop':'/api/local/start',b.dataset.running==='yes'?{}:{id:p.model});await refresh();}catch(e){toast(e.message);}finally{mainModelBusy=false;renderModelStatus();}};

let openSequence=0,bookmarkTimer,libraryPromise,libraryPickerPromise,annotationManagerPromise;
async function openLibraryPicker(){
 if(!libraryPickerPromise)libraryPickerPromise=import('/library-picker.mjs').then(m=>m.createLibraryPicker({root:document.querySelector('.history'),load:loadLibrary,config:()=>state.config.ui.library})).catch(e=>{libraryPickerPromise=null;throw e;});
 try{await (await libraryPickerPromise).open();}catch(e){toast(e.message);}
}
$('openLibraryPicker').onclick=openLibraryPicker;
$('pickFromLibrary').onclick=async()=>{preview.pickForTranslate=true;await openLibraryPicker();document.querySelector('dialog.library-picker')?.addEventListener('close',()=>{preview.pickForTranslate=false;},{once:true});};
$('openAllAnnotations').onclick=async()=>{try{const a=selectionAddon();if(!a?.enabled||!a.annotations?.enabled)return;if(!annotationManagerPromise)annotationManagerPromise=import('/reader/annotation-manager.mjs').then(m=>m.createAnnotationManager({document,request:api,labels:a.labels,options:a.annotations,onChange:data=>{const frame=$('previewBody').querySelector('iframe');if(preview.kind==='source'&&(preview.bookId||preview.id)===data.book_id&&frame?.contentWindow)frame.contentWindow.dispatchEvent(new frame.contentWindow.CustomEvent(BookBridge.events.annotations));},openBook:openLibraryBook,getConfig:()=>({labels:selectionAddon().labels,options:selectionAddon().annotations})})).catch(e=>{annotationManagerPromise=null;throw e;});await (await annotationManagerPromise).open();}catch(e){toast(e.message);}};
let selectionPanel=null,selectionPanelPromise=null,selectionSequence=0;
function selectionAddon(){return state?.config.ui.reader.addons?.find(x=>x.id==='selection');}
function selectionConfig(){
 const addon=selectionAddon(),providerId=state.config.translation.provider;
 const p=state.config.providers.find(x=>x.id===providerId);
 return {enabled:!!addon?.enabled,labels:addon?.labels||{},limit:state.config.ui.quick_translation.max_chars,
  documentId:preview.id,provider:providerId,model:p?.model||'',providerLabel:p?.label||'',
  source:$('source').value.trim(),target:$('target').value.trim()};
}
async function openSelectionPanel(d,frame){
 if(!selectionAddon()?.enabled)return;
 const sequence=++selectionSequence;
 try{
  if(!selectionPanelPromise)selectionPanelPromise=import('/reader/selection-panel.mjs')
   .then(m=>selectionPanel=m.createSelectionPanel({request:payload=>api('/api/probe',payload),getConfig:selectionConfig}))
   .catch(error=>{selectionPanelPromise=null;throw error;});
  await selectionPanelPromise;
  if(sequence!==selectionSequence||$('previewBody').querySelector('iframe')!==frame)return;
  if(!selectionAddon()?.enabled||d.kind!==preview.kind||d.id!==preview.id)return;
  selectionPanel.open(d.text);
 }catch(error){
  if(sequence===selectionSequence)toast(selectionAddon()?.labels.error||error.message);
 }
}
async function saveLibrary(key,value){const c=structuredClone(state.config);c.ui.library[key]=value;await api('/api/config',c);state.config=c;}
async function addToLibrary(chosen){
 const ui=state.config.ui.library;if(!state.config.formats.input.includes(chosen.name.split('.').pop().toLowerCase()))throw Error(chosen.name+': '+copy("error_format_not_supported"));
 const result=await sendFile(chosen).catch(error=>{throw Error(chosen.name+': '+error.message);});
 for(const limit=Date.now()+ui.add_timeout_ms;Date.now()<limit;await new Promise(done=>setTimeout(done,ui.add_poll_ms))){const meta=await api('/api/file?id='+result.id);if(meta.state==='error')throw Error(chosen.name+': '+meta.error);if(meta.state==='ready')return api('/api/library/add',{id:result.id});}
 throw Error(chosen.name+': '+copy("error_document_unavailable"));
}
function loadLibrary(){
 if(!state.config.ui.library)return Promise.resolve();
 if(!libraryPromise)libraryPromise=import('/library.mjs')
  .then(m=>m.createLibrary({root:document.querySelector('.history'),api,node,config:()=>({...state.config.ui.library,result_labels:state.config.ui.reader.labels,configured_model_label:copy('label_configured_model'),result_import_label:copy('status_result_import'),result_warning_label:copy('label_result_warnings'),result_adding_label:copy('status_result_adding')}),open:openLibraryBook,onError:toast,addFile:addToLibrary,saveView:view=>saveLibrary('view',view),saveSort:sort=>saveLibrary('sort',sort)}))
  .catch(error=>{libraryPromise=null;throw error;});
 return libraryPromise.then(lib=>lib.load()).catch(error=>{libraryPromise=null;throw error;});
}
async function openLibraryBook(book){
 if(preview.pickForTranslate){preview.pickForTranslate=false;const pickSequence=++openSequence;if(libraryPickerPromise)(await libraryPickerPromise).close();$('fileError').classList.add('hidden');$('fileName').textContent=book.title||book.name;$('fileDescription').textContent=copy("status_uploading_checking_document");$('startButton').disabled=true;file={id:book.id,state:'reading'};clearTimeout(bookmarkTimer);await checkFile();if(pickSequence!==openSequence)return;return;}
 const sequence=++openSequence;
 try{
  const [meta,f]=await Promise.all([api('/api/library/book?id='+encodeURIComponent(book.id)),api('/api/file?id='+encodeURIComponent(book.id))]);
  if(sequence!==openSequence)return;
  const details={title:meta.title,origin:meta.origin,outputMode:meta.outputs?.[0]?.mode},live=$('previewBody').querySelector('iframe.pdf-reader');
  if(preview.kind==='source'&&preview.bookId===book.id&&live?.dataset.readerConfig===JSON.stringify(state.config.ui.reader)&&!live.contentDocument?.getElementById('message')?.textContent){if(libraryPickerPromise)(await libraryPickerPromise).close();if(sequence!==openSequence)return;Object.assign(preview,details);updatePreviewCaption();switchView('read');return;}
  if(f.state!=='ready'){fileError(f.error||copy("error_document_unavailable"));return;}
  if(libraryPickerPromise)(await libraryPickerPromise).close();
  if(sequence!==openSequence)return;
  file=f;currentJob=null;$('jobPanel').classList.add('hidden');
  presentFile(f);
  preview={kind:'source',id:meta.id,page:meta.position||0,bookId:meta.id,total:meta.pages??f.pages,...details};
  await showPreview();
  if(sequence===openSequence)switchView('read');
 }catch(error){if(sequence===openSequence)toast(error.message);}
}
function scheduleBookmark(page){
 if(preview.kind!=='source'||!preview.bookId)return;
 const id=preview.bookId;
 clearTimeout(bookmarkTimer);
 bookmarkTimer=setTimeout(()=>{api('/api/library/position',{id,page}).catch(error=>toast(error.message));},state.config.ui.library.position_delay_ms);
}
window.addEventListener('message',event=>{
 if(event.origin!==location.origin)return;
 const frame=$('previewBody').querySelector('iframe');
 if(!frame||event.source!==frame.contentWindow)return;
 const d=event.data;
 if(!d)return;
 if(d.type===window.BookBridge.events.position){
  if(preview.kind!=='source'||!preview.bookId)return;
  if(d.kind!=='source'||d.id!==preview.id||!Number.isInteger(d.page)||d.page<0)return;
  preview.page=d.page;
  scheduleBookmark(d.page);
  return;
 }
 if(d.type===window.BookBridge.events.host){({back:()=>switchView('documents'),library:openLibraryPicker,notes:()=>$('openAllAnnotations').click(),settings:()=>$('settingsButton').click()})[d.action]?.();return;}
 if(d.type===window.BookBridge.events.progress){if(preview.kind==='source'&&preview.bookId&&Number.isFinite(d.value)){const id=preview.bookId;clearTimeout(progressTimer);progressTimer=setTimeout(()=>api('/api/library/progress',{id,progress:d.value}).catch(e=>console.warn('Progress save failed:',e.message)),state.config.ui.library.position_delay_ms);}return;}
 if(d.type===window.BookBridge.events.selection){
  if(d.kind!==preview.kind||d.id!==preview.id)return;
  if(typeof d.text!=='string'||!d.text.trim()||d.text.length>state.config.ui.quick_translation.max_chars)return;
  openSelectionPanel(d,frame);
 }
});

