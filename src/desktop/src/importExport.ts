import type {Pair} from './parser';
export async function extractText(file:File){
  if(file.size>5*1024*1024)throw new Error('Файл больше 5 МБ');
  const ext=file.name.split('.').pop()?.toLowerCase();
  let content:string;
  if(ext==='txt'||ext==='md'||ext==='markdown'){
    try{content=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}catch{throw new Error('Текстовый файл должен иметь кодировку UTF-8');}
  }else if(ext==='docx'){
    const mammoth=await import('mammoth');
    const result=await mammoth.extractRawText({arrayBuffer:await file.arrayBuffer()});content=result.value;
  }else throw new Error('Поддерживаются TXT, Markdown и DOCX');
  if(!content.trim())throw new Error('Файл пуст');
  return content;
}
// Keep Word extraction for AI generation, not structured card import.
export {type ExportFormat} from './fileFormats';
import {parseCardFile,parseTable,formatCardExport} from './fileFormats';
export function parseCSV(raw:string):Pair[]{return parseTable(raw,'csv').pairs;}
export async function readNotes(file:File){const ext=file.name.split('.').pop()?.toLowerCase()||'';if(!['txt','md','markdown','csv','tsv','json'].includes(ext))throw Error('Импорт готовых карточек: TXT, MD, CSV, TSV, JSON. Документы Word используйте в генерации через ИИ.');if(file.size>5*1024*1024)throw Error('Файл больше 5 МБ');let raw:string;try{raw=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}catch{throw Error('Текстовый файл должен иметь кодировку UTF-8');}return parseCardFile(raw,ext);}
export const exportCards=formatCardExport;
export async function download(data:string,mime:string,name:string){if('__TAURI_INTERNALS__' in window){const {invoke}=await import('@tauri-apps/api/core');await invoke('save_export',{name,data});return;}const url=URL.createObjectURL(new Blob([data],{type:mime+';charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);}
