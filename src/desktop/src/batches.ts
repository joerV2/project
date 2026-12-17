export const MAX_IMAGES=5, MAX_IMAGE_BYTES=11_500_000, MAX_TEXT=16000, MAX_PLAIN_TEXT=180000;
export type SourceUnit={text:string;image?:string;vlmImage?:string;label?:string;sourceName?:string};
export type RawBatch={units:SourceUnit[];photo:boolean;label:string};
export type HistoryTurn={user:string;assistant:string};
// Split without dropping any characters; prefer paragraph/word boundaries.
export function splitText(text:string,max=MAX_TEXT):string[]{
 const result:string[]=[];let rest=text;
 while(rest.length>max){let cut=rest.lastIndexOf('\n',max);if(cut<max/2)cut=rest.lastIndexOf(' ',max);if(cut<max/2)cut=max;if(/[\uD800-\uDBFF]/.test(rest[cut-1]))cut--;result.push(rest.slice(0,cut));rest=rest.slice(cut);}
 if(rest.length)result.push(rest);return result;
}
// Keep ordinary documents intact up to the original API character limit.
// This is a transport limit, not a guarantee of fitting a model's context.
export function* packPlainText(text:string,label:string):Generator<RawBatch>{
 for(const part of splitText(text,MAX_PLAIN_TEXT))yield {units:[{text:part}],photo:false,label};
}
export function* pack(units:Iterable<SourceUnit>,label:string,photo=false):Generator<RawBatch>{
 let buf:SourceUnit[]=[],chars=0,images=0,bytes=0;
 for(const unit of units){for(const [i,t] of (unit.text?splitText(unit.text):['']).entries()){
  const u={...unit,text:t,image:i===0?unit.image:undefined};const n=u.image?.length||0;
  if(n>MAX_IMAGE_BYTES)throw Error('Изображение слишком большое для одного запроса');
  if(buf.length&&(chars+t.length>MAX_TEXT||images+Number(!!u.image)>MAX_IMAGES||bytes+n>MAX_IMAGE_BYTES)){yield {units:buf,photo,label};buf=[];chars=images=bytes=0;}
  buf.push(u);chars+=t.length;images+=Number(!!u.image);bytes+=n;
 }}if(buf.length)yield {units:buf,photo,label};
}
export function nextHistory(old:HistoryTurn[],user:string,assistant:string):HistoryTurn[]{
 // Keep complete JSON turns; if too large, retain only whole cards from the tail.
 let cards:unknown[]=[];try{cards=JSON.parse(assistant).cards||[];}catch{}
 const kept:unknown[]=[];let size=12;for(const c of cards){const n=JSON.stringify(c).length+1;if(size+n>6000)break;kept.push(c);size+=n;}
 const turn={user:user.slice(0,5000),assistant:JSON.stringify({cards:kept})};const next=[...old,turn];while(next.length>2||next.reduce((n,x)=>n+x.user.length+x.assistant.length,0)>12000)next.shift();return next;
}

export type PreparedBatch={text:string;images:string[];ocr_text:string;mode:'text'|'ocr'|'vlm'};
// OCR adds text after the initial split. Budget it separately to avoid oversized requests.
export function* packRecognized(raw:RawBatch,recognized:string[],vision:'ocr'|'vlm'):Generator<PreparedBatch>{
 if(!raw.units.some(u=>u.image)){
  for(const text of splitText(raw.units.map(u=>u.text).filter(Boolean).join('\n\n'),MAX_PLAIN_TEXT))yield {text,images:[],ocr_text:'',mode:'text'};
  return;
 }
 let texts:string[]=[],ocr:string[]=[],images:string[]=[],size=0,imageCount=0,bytes=0;
 let at=0;
 const flush=():PreparedBatch|null=>{if(!texts.length&&!ocr.length&&!images.length)return null;const item:PreparedBatch={text:texts.join('\n\n'),ocr_text:ocr.join('\n\n'),images,mode:imageCount?vision:'text'};texts=[];ocr=[];images=[];size=imageCount=bytes=0;return item;};
 for(const unit of raw.units){
  const recognizedText=unit.image?(recognized[at++]||''):'';
  const ts=splitText(unit.text,6500),rs=splitText(recognizedText,6500);
  const n=Math.max(1,ts.length,rs.length);
  for(let i=0;i<n;i++){
   const t=ts[i]||'',r=unit.image?`[${(unit.label||raw.label).slice(0,512)}]\n${rs[i]||(!recognizedText?'[текст не распознан]':'[см. предыдущую часть OCR]')}`:'';
   const img=unit.image&&vision==='vlm'?unit.image:undefined;
   const k=t.length+r.length+4,b=img?.length||0;
   if((texts.length||ocr.length||images.length)&&(size+k>15000||imageCount+Number(!!unit.image)>MAX_IMAGES||bytes+b>MAX_IMAGE_BYTES)){const prev=flush();if(prev)yield prev;}
   if(t)texts.push(t);if(r)ocr.push(r);if(img)images.push(img);size+=k;imageCount+=Number(!!unit.image);bytes+=b;
  }
 }
 const end=flush();if(end)yield end;
}
