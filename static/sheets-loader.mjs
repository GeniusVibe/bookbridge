import {installSheets} from './sheets.mjs';
try{
  const data=await window.BookBridge.preferences();installSheets({document,config:window.BookBridge.currentSheets()||data.sheets});
}catch(e){console.warn('Mobile dialog controls could not initialize:',e.name);const current=window.BookBridge.currentSheets();if(current)installSheets({document,config:current});else document.addEventListener(window.BookBridge.events.sheets,event=>installSheets({document,config:event.detail}),{once:true});}
