// Move the existing library component into a dialog; never clone its IDs, controls or state.
export function createLibraryPicker({root,load,config}){
  const marker=document.createComment('library home');root.before(marker);
  const {dialog,heading,content}=document.defaultView.BookBridge.dialog({className:'library-picker'});document.body.append(dialog);
  dialog.addEventListener('close',()=>{if(!dialog.open)marker.after(root);});
  return {async open(){heading.textContent=config().picker_title;content.append(root);if(!dialog.open)dialog.showModal();await load();},close(){if(dialog.open)dialog.close();}};
}
