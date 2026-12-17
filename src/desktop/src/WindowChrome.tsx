import React,{useEffect,useState} from 'react';
import {getCurrentWindow} from '@tauri-apps/api/window';
import {Logo} from './Settings';
import {nativeApp} from './secrets';

type Direction=Parameters<ReturnType<typeof getCurrentWindow>['startResizeDragging']>[0];
const directions=['North','South','West','East','NorthWest','NorthEast','SouthWest','SouthEast'] as const satisfies readonly Direction[];

function WindowGlyph({kind}:{kind:'minimize'|'maximize'|'restore'|'close'}){
 return <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.25" aria-hidden="true" focusable="false">
  {kind==='minimize'?<path d="M3 8h10"/>:kind==='maximize'?<rect x="3" y="3" width="10" height="10" rx=".5"/>:kind==='restore'?<><path d="M6 4V2.5h7.5V10H12"/><rect x="2.5" y="5.5" width="8" height="8" rx=".5"/></>:<path d="m3.5 3.5 9 9m0-9-9 9"/>}
 </svg>;
}

export function WindowChrome({welcome=false,children}:{welcome?:boolean;children?:React.ReactNode}){
 const native=nativeApp();
 const [maximized,setMaximized]=useState(false),[error,setError]=useState('');
 useEffect(()=>{
  if(!native)return;
  const w=getCurrentWindow();let disposed=false,request=0;let unlisten:(()=>void)|undefined;
  const refresh=async()=>{const id=++request;try{const value=await w.isMaximized();if(!disposed&&id===request)setMaximized(value);}catch(e){if(!disposed)console.error('Window state:',e);}};
  void w.onResized(()=>void refresh()).then(stop=>{if(disposed)stop();else{unlisten=stop;void refresh();}}).catch(e=>console.error('Window resize listener:',e));
  void refresh();
  return()=>{disposed=true;unlisten?.();};
 },[native]);
 useEffect(()=>{if(!error)return;const t=window.setTimeout(()=>setError(''),5000);return()=>window.clearTimeout(t);},[error]);
 const brand=<div className="brand"><span className="brand-icon"><Logo/></span><div><h1>Конспект → Карточки</h1><p className="muted">Учебные коллекции</p></div></div>;
 if(!native)return welcome?null:<header>{brand}{children}</header>;
 const run=async(action:()=>Promise<void>)=>{try{await action();}catch(e){console.error('Window action:',e);setError('Не удалось выполнить действие с окном');}};
 const toggle=async()=>{const w=getCurrentWindow();await w.toggleMaximize();setMaximized(await w.isMaximized());};
 const maxLabel=maximized?'Восстановить размер':'Развернуть';
 return <>
  <header className={`window-titlebar${welcome?' welcome-titlebar':''}`} data-tauri-drag-region>
   <div className="window-drag" data-tauri-drag-region>{!welcome&&brand}</div>
   <div className="window-right" data-tauri-drag-region>
   {!welcome&&children}
   </div>
  </header>
   <div className="window-controls" role="group" aria-label="Управление окном">
    <button type="button" title="Свернуть" aria-label="Свернуть" onClick={()=>void run(()=>getCurrentWindow().minimize())}><WindowGlyph kind="minimize"/></button>
    <button type="button" title={maxLabel} aria-label={maxLabel} onClick={()=>void run(toggle)}><WindowGlyph kind={maximized?'restore':'maximize'}/></button>
    <button type="button" className="window-close" title="Закрыть приложение" aria-label="Закрыть приложение" onClick={()=>void run(()=>getCurrentWindow().close())}><WindowGlyph kind="close"/></button>
   </div>

  {!maximized&&<div className="window-frame" aria-hidden="true">{directions.map(direction=><div key={direction} className={`window-resize resize-${direction}`} onMouseDown={event=>{if(event.button!==0)return;event.preventDefault();void run(()=>getCurrentWindow().startResizeDragging(direction));}}/>)}</div>}
  {error&&<div className="notice window-error" role="alert">{error}</div>}
 </>;
}
