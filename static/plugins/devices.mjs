// Phone access: this computer turns it on, shows the address and a one-time code.
export async function install({api,node,toast,config,icon,dialog,slot}){
  const state=await api('/api/devices/status');if(!state.local)return;
  const L=config().ui.devices,open=icon(node('button',undefined,'quiet'),'phone',L.open),{dialog:frame,content:body}=dialog({title:L.title,className:'devices-dialog'});
  open.type='button';open.setAttribute('aria-haspopup','dialog');slot('top-actions').append(open);document.body.append(frame);
  let code='';
  const act=async work=>{try{await work();}catch(error){toast(error.message);}};
  const button=(text,run,cls='secondary')=>{const b=node('button',text,cls);b.type='button';b.onclick=()=>act(run);return b;};
  async function render(){
    const now=await api('/api/devices/status');
    const rows=[node('p',L.intro,'hint'),button(now.enabled?L.disable:L.enable,async()=>{await api('/api/devices/enabled',{enabled:!now.enabled});code='';await render();},now.enabled?'secondary':'primary')];
    if(now.enabled){
      rows.push(node('h3',L.address),...now.urls.map(url=>node('p',url,'devices-url')));
      rows.push(node('h3',L.code));
      if(code)rows.push(node('p',code,'devices-code'),node('p',L.code_help,'hint'));
      rows.push(button(L.new_code,async()=>{code=(await api('/api/devices/code',{})).code;await render();}));
      rows.push(node('p',L.warning,'hint'));
    }
    rows.push(node('h3',L.devices));
    if(!now.devices.length)rows.push(node('p',L.empty,'state'));
    for(const row of now.devices){const line=node('div',undefined,'devices-row');line.append(node('span',row.label||row.id),button(L.revoke,async()=>{await api('/api/devices/revoke',{id:row.id});await render();},'quiet'));rows.push(line);}
    body.replaceChildren(...rows);
  }
  open.onclick=()=>act(async()=>{await render();frame.showModal();});
  if(!document.getElementById('devicesStyle')){const link=node('link');link.id='devicesStyle';link.rel='stylesheet';link.href='/plugins/devices.css';document.head.append(link);}
}
