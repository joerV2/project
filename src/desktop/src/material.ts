import {extractText} from './importExport';
import {MAX_IMAGES,type RawBatch,type SourceUnit,type HistoryTurn} from './batches';
import {extOf,isPhoto} from './materialGroups';
import {vlmSize,MAX_VLM_IMAGE_BYTES,MAX_OCR_IMAGE_PIXELS,MAX_OCR_EDGE,MAX_OCR_BATCH_BYTES} from './imageSizing';
export {extOf,isPhoto} from './materialGroups';
import type {PreparedUnit} from './contextBudget';
export type Material={text:string;images:string[];ocr_text?:string;mode?:'text'|'ocr'|'vlm';history?:HistoryTurn[]};
export type SelectedFile={file:File;visual:boolean};
export const canToggle=(f:File)=>['pdf','docx','pptx'].includes(extOf(f));
const check=()=>{};
function dataUrl(blob:Blob):Promise<string>{return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(Error('Не удалось прочитать изображение'));reader.readAsDataURL(blob);});}
function validateOCRSize(w:number,h:number){if(w<1||h<1||w*h>MAX_OCR_IMAGE_PIXELS||Math.max(w,h)>MAX_OCR_EDGE)throw Error('Разрешение изображения превышает предел локального OCR (40 Мп / 16384 px).');}
function vlmJPEG(source:CanvasImageSource,w:number,h:number){
 const size=vlmSize(w,h),c=document.createElement('canvas');c.width=size.width;c.height=size.height;
 const ctx=c.getContext('2d')!;ctx.fillStyle='white';ctx.fillRect(0,0,c.width,c.height);ctx.imageSmoothingEnabled=true;ctx.imageSmoothingQuality='high';ctx.drawImage(source,0,0,c.width,c.height);
 // Keep the selected resolution; reduce JPEG quality only if transport requires it.
 let result='';for(const quality of [.92,.86,.78,.68,.56,.44,.32,.2,.1]){result=c.toDataURL('image/jpeg',quality);if(result.length<=MAX_VLM_IMAGE_BYTES)break;}
 c.width=c.height=1;if(result.length>MAX_VLM_IMAGE_BYTES||!result.startsWith('data:image/jpeg;base64,'))throw Error('Не удалось подготовить изображение для VLM');return result;
}
async function rasterMime(blob:Blob){const b=new Uint8Array(await blob.slice(0,12).arrayBuffer());if(b[0]===255&&b[1]===216)return 'image/jpeg';if(b[0]===137&&b[1]===80&&b[2]===78&&b[3]===71)return 'image/png';if(String.fromCharCode(...b.slice(0,4))==='RIFF'&&String.fromCharCode(...b.slice(8,12))==='WEBP')return 'image/webp';throw Error('Неподдерживаемый формат изображения');}
async function photo(blob:Blob,vision:'ocr'|'vlm'){
 const mime=await rasterMime(blob),bitmap=await createImageBitmap(blob);try{
  validateOCRSize(bitmap.width,bitmap.height);
  // Original compressed bytes for OCR; small images are enlarged by the native OCR worker.
  const image=await dataUrl(new Blob([blob],{type:mime}));
  return {image,vlmImage:vision==='vlm'?vlmJPEG(bitmap,bitmap.width,bitmap.height):undefined};
 }finally{bitmap.close();}
}
async function* fileUnits(f:File,visual:boolean,stop:()=>void,vision:'ocr'|'vlm'):AsyncGenerator<SourceUnit>{
 if(f.size>35*1024*1024)throw Error(`${f.name}: файл больше 35 МБ`);const ext=extOf(f);stop();
 if(isPhoto(f)){yield {text:'',...await photo(f,vision),label:f.name};return;}
 if(ext==='pdf'){
  const pdfjs=await import('pdfjs-dist');const worker=await import('pdfjs-dist/build/pdf.worker.min.mjs?url');pdfjs.GlobalWorkerOptions.workerSrc=worker.default;
  const pdf=await pdfjs.getDocument({data:new Uint8Array(await f.arrayBuffer()),isEvalSupported:false}).promise;let found=false;
  try{for(let i=1;i<=pdf.numPages;i++){stop();const p=await pdf.getPage(i);try{const t=await p.getTextContent();const text=t.items.map(x=>'str' in x?x.str+(x.hasEOL?'\n':' '):'').join('').trim();let image:string|undefined,vlmImage:string|undefined;
   if(visual){const base=p.getViewport({scale:1});const scale=Math.min(300/72,Math.sqrt((MAX_OCR_IMAGE_PIXELS-100000)/(base.width*base.height)),(MAX_OCR_EDGE-1)/Math.max(base.width,base.height));const vp=p.getViewport({scale});const c=document.createElement('canvas');c.width=Math.ceil(vp.width);c.height=Math.ceil(vp.height);validateOCRSize(c.width,c.height);await p.render({canvasContext:c.getContext('2d')!,viewport:vp}).promise;
    try{image=c.toDataURL('image/jpeg',.97);if(!image.startsWith('data:image/jpeg;base64,'))throw Error('Не удалось отрисовать страницу PDF');if(vision==='vlm')vlmImage=vlmJPEG(c,c.width,c.height);}finally{c.width=c.height=1;}}
   if(text||image){found=true;yield {text:text?`[Страница ${i}]\n${text}`:'',image,vlmImage,label:`${f.name}, страница ${i}`};}
  }finally{p.cleanup();}}if(!found)throw Error(`${f.name}: нет текстового слоя. Включите глазик для OCR страниц.`);}finally{await pdf.destroy();}return;
 }
 if(ext==='docx'&&!visual){
  // Use the pre-0.3.0 Word extractor for normal text-only documents.
  const mammoth=await import('mammoth');const result=await mammoth.extractRawText({arrayBuffer:await f.arrayBuffer()});
  if(!result.value.trim())throw Error(`${f.name}: нет текста. Включите глазик для OCR изображений.`);
  yield {text:result.value};return;
 }
 if(ext==='docx'||ext==='pptx'){
  const {default:JSZip}=await import('jszip');const zip=await JSZip.loadAsync(await f.arrayBuffer());let found=false;
  if(Object.keys(zip.files).length>10000)throw Error('Слишком много объектов в документе');
  const paths=ext==='pptx'?Object.keys(zip.files).filter(p=>/^ppt\/slides\/slide\d+\.xml$/.test(p)).sort((a,b)=>Number(a.match(/(\d+)\.xml/)![1])-Number(b.match(/(\d+)\.xml/)![1])):['word/document.xml'];
  const parser=new DOMParser();
  const REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships';
  const strictREL='http://purl.oclc.org/ooxml/officeDocument/relationships';
  const normalize=(base:string,target:string)=>{const parts=(target.startsWith('/')?target.slice(1):base+'/'+target).split('/');const stack:string[]=[];for(const p of parts){if(p==='..')stack.pop();else if(p&&p!=='.')stack.push(p);}return stack.join('/');};
  for(const path of paths){stop();const entry=zip.files[path];if(!entry)continue;
   const xml=parser.parseFromString(await entry.async('string'),'application/xml');const folder=path.slice(0,path.lastIndexOf('/')),name=path.split('/').pop()!;
   const relEntry=zip.files[folder+'/_rels/'+name+'.rels'];const rels=new Map<string,string>();
   if(visual&&relEntry){const rx=parser.parseFromString(await relEntry.async('string'),'application/xml');for(const r of Array.from(rx.getElementsByTagNameNS('*','Relationship'))){const target=r.getAttribute('Target'),id=r.getAttribute('Id');if(target&&id&&r.getAttribute('TargetMode')!=='External'&&r.getAttribute('Type')?.endsWith('/image'))rels.set(id,normalize(folder,target));}}
   const seen=new Set<string>();const paragraphs=Array.from(xml.getElementsByTagNameNS('*','p'));
   const groups=ext==='docx'?paragraphs:[xml.documentElement];
   for(const g of groups){stop();const text=ext==='docx'?Array.from(g.getElementsByTagNameNS('*','t')).map(x=>x.textContent||'').join(''):paragraphs.map(p=>Array.from(p.getElementsByTagNameNS('*','t')).map(x=>x.textContent||'').join('')).filter(Boolean).join('\n');
    const sourceLabel=ext==='pptx'?`${f.name}, слайд ${name.match(/(\d+)/)?.[1]||''}`:f.name;
    if(text.trim()){found=true;yield {text:`[${sourceLabel}]\n${text}`};}
    if(visual){const nodes=[...Array.from(g.getElementsByTagNameNS('*','blip')),...Array.from(g.getElementsByTagNameNS('*','imagedata'))];for(const n of nodes){stop();const id=n.getAttributeNS(REL,'embed')||n.getAttributeNS(REL,'id')||n.getAttributeNS(strictREL,'embed')||n.getAttribute('r:embed')||n.getAttribute('r:id');const target=id&&rels.get(id);if(!target||seen.has(target)||!/^((word|ppt)\/media)\/[^/]+\.(jpg|jpeg|png|webp)$/i.test(target)||!zip.files[target])continue;seen.add(target);const blob=await zip.files[target].async('blob');if(blob.size>35*1024*1024)throw Error('Встроенное изображение слишком большое');found=true;yield {text:'',...await photo(blob,vision),label:`${sourceLabel}: ${target.split('/').pop()}`};}}
   }
  }
  // Some producers store pictures outside paragraph/shape nodes; include remaining embedded raster assets.
  if(visual&&!found){for(const path of Object.keys(zip.files).filter(p=>/^(word|ppt)\/media\/[^/]+\.(jpg|jpeg|png|webp)$/i.test(p)).sort()){stop();const blob=await zip.files[path].async('blob');if(blob.size>35*1024*1024)throw Error('Встроенное изображение слишком большое');found=true;yield {text:'',...await photo(blob,vision),label:`${f.name}: ${path.split('/').pop()}`};}}
  if(!found)throw Error(`${f.name}: нет поддерживаемого материала`);return;
 }
 yield {text:`[${f.name}]\n${await extractText(f)}`};
}
// OCR is streamed in groups of at most five images; generation packing is independent.
export async function* materialBatches(files:SelectedFile[],text:string,stop:()=>void=check,vision:'ocr'|'vlm'='ocr'):AsyncGenerator<RawBatch>{
 if(text.trim()){yield {units:[{text:text.trim(),sourceName:'Текст'}],photo:false,label:'Текст'};return;}
 // This buffer is only for local OCR calls, not for LLM requests.
 // It can cross adjacent standalone images, but never document boundaries.
 let buf:SourceUnit[]=[],bytes=0,count=0,chars=0,label='',standalone=false;
 const flush=()=>{const out={units:buf,photo:standalone,label};buf=[];bytes=count=chars=0;return out;};
 for(const {file,visual} of files){
  const nextPhoto=isPhoto(file);if(buf.length&&(!standalone||!nextPhoto))yield flush();
  standalone=nextPhoto;label=file.name;
  for await(const u of fileUnits(file,visual,stop,vision)){
   stop();const n=u.image?.length||0;if(n>MAX_OCR_BATCH_BYTES)throw Error(`${file.name}: изображение слишком большое для локального OCR`);
   if(buf.length&&(count+Number(!!u.image)>MAX_IMAGES||bytes+n>MAX_OCR_BATCH_BYTES||chars+u.text.length>180000))yield flush();
   buf.push({...u,sourceName:file.name});bytes+=n;count+=Number(!!u.image);chars+=u.text.length;
  }
  if(!standalone&&buf.length)yield flush();
 }
 if(buf.length)yield flush();
}
export function recognizedUnits(raw:RawBatch,recognized:string[],vision:'ocr'|'vlm'):PreparedUnit[]{
 let i=0;
 return raw.units.map(u=>{
  const r=u.image?recognized[i++]||'':'';
  if(u.image&&vision==='vlm'&&!u.vlmImage)throw Error('Не подготовлено изображение для VLM');
  if(raw.photo&&u.image&&vision==='ocr'&&!r.trim()&&!u.text.trim())throw Error(`${u.sourceName||u.label||raw.label}: OCR не распознал текст. Попробуйте OCR + VLM.`);
  return {text:u.text,ocr_text:u.image&&(r.trim()||vision==='vlm')?`[${(u.label||raw.label).slice(0,512)}]\n${r.trim()?r:'[текст не распознан]'}`:'',image:vision==='vlm'?u.vlmImage:undefined,recognized:!!u.image,sourceName:u.sourceName};
 }).filter(u=>u.text.trim()||u.ocr_text.trim()||u.image);
}
export async function recognize(id:string,images:string[]):Promise<string[]>{if(!images.length)return [];const {invoke}=await import('@tauri-apps/api/core');return invoke<string[]>('ocr_batch',{id,images});}
