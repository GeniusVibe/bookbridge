// Install button and service worker. The app works without them: a phone on a plain http address has no service worker.
export function install({node,toast,config,icon,dialog,slot}){
  const L=config().pwa.labels;let told=false,prompt=null;
  if('serviceWorker' in navigator&&isSecureContext){
    navigator.serviceWorker.addEventListener('message',event=>{if(event.data==='offline'&&!told){told=true;toast(L.offline);}});
    navigator.serviceWorker.register('/sw.js').catch(error=>console.warn('Service worker failed:',error.name));
  }
  if(matchMedia('(display-mode: standalone)').matches||navigator.standalone===true)return;
  const iphone=/iP(hone|ad|od)/.test(navigator.userAgent)||navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1,android=/Android/.test(navigator.userAgent);
  const open=icon(node('button',undefined,'quiet'),'download',L.install);open.type='button';open.hidden=!iphone&&!android;slot('top-actions')?.append(open);
  addEventListener('beforeinstallprompt',event=>{event.preventDefault();prompt=event;open.hidden=false;});
  addEventListener('appinstalled',()=>{prompt=null;open.hidden=true;});
  function guide(){
    const {dialog:frame,content:body}=dialog({title:L.title});
    const steps=(title,rows)=>{const list=node('ol');for(const row of rows)list.append(node('li',row));body.append(node('h3',title),list);};
    body.append(node('p',L.intro,'hint'));
    if(iphone)steps(L.iphone_title,L.iphone_steps);else if(android)steps(L.android_title,L.android_steps);else steps(L.computer_title,L.computer_steps);
    if(!isSecureContext)body.append(node('p',L.plain_http,'hint'));
    frame.onclose=()=>frame.remove();document.body.append(frame);frame.showModal();
  }
  open.onclick=async()=>{if(!prompt)return guide();const event=prompt;prompt=null;await event.prompt();};
}
