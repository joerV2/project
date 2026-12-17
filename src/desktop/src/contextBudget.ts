import type {HistoryTurn,PreparedBatch} from './batches';
export const MAX_IMAGE_BYTES=11_500_000, MAX_GENERATION_IMAGES=5, MAX_CHARS=180000, IMAGE_TOKENS=2048;
export type ContextProfile={context_length:number;overhead:Record<string,number>;reasoning_budget:number;max_output:number;model?:string;input_scale?:number};
export type DetailMode='short'|'balanced'|'full';
export type Usage={output_tokens?:number|null;prompt_tokens?:number|null;reasoning_tokens?:number|null};
export type PreparedUnit={text:string;ocr_text:string;image?:string;recognized:boolean;sourceName?:string};
export const estimate=(text:string)=>Math.max(Math.ceil(Array.from(text).length/3),Math.ceil(new TextEncoder().encode(text).length/5),(text.match(/[\p{L}\p{N}]+|[^\s\p{L}\p{N}]/gu)||[]).length);
export const safety=(context:number)=>Math.max(512,Math.min(2048,Math.ceil(context*.0625)));
export function materialTokens(m:PreparedBatch){return estimate(m.text)+estimate(m.ocr_text)+IMAGE_TOKENS*m.images.length;}
export function inputTokens(p:ContextProfile,m:PreparedBatch,h:HistoryTurn[]){return Math.ceil((materialTokens(m)+(p.overhead[m.mode+(h.length?'_history':'')]??0)+h.reduce((n,t)=>n+estimate(t.user)+estimate(t.assistant)+32,0))*Math.max(1,p.input_scale??1));}
export const defaultRatio=(d:DetailMode)=>d==='short'?.6:d==='balanced'?1:1.5;
export function reserve(p:ContextProfile,m:PreparedBatch,ratio:number){return Math.max(Math.min(4096,Math.floor(p.context_length*.25)),p.reasoning_budget+512,Math.ceil(materialTokens(m)*ratio*1.2)+p.reasoning_budget);}
export function maxOutput(p:ContextProfile,m:PreparedBatch,h:HistoryTurn[]){return Math.min(p.max_output,p.context_length-inputTokens(p,m,h)-safety(p.context_length));}
export function fits(p:ContextProfile,m:PreparedBatch,h:HistoryTurn[],ratio:number){return m.text.length<=MAX_CHARS&&m.ocr_text.length<=MAX_CHARS&&m.images.length<=MAX_GENERATION_IMAGES&&m.images.reduce((n,x)=>n+x.length,0)<=MAX_IMAGE_BYTES&&maxOutput(p,m,h)>=reserve(p,m,ratio);}
export function packet(units:PreparedUnit[]):PreparedBatch{
 const images=units.flatMap(u=>u.image?[u.image]:[]),ocr_text=units.map(u=>u.ocr_text).filter(Boolean).join('\n\n');
 return {text:units.map(u=>u.text).filter(Boolean).join('\n\n'),ocr_text,images,mode:images.length?'vlm':units.some(u=>u.recognized)?'ocr':'text'};
}
function cut(s:string):[string,string]{if(s.length<2)return [s,''];let n=Math.floor(s.length/2);const line=s.lastIndexOf('\n',n),space=s.lastIndexOf(' ',n);if(line>n*.65)n=line+1;else if(space>n*.65)n=space+1;if(/[\uD800-\uDBFF]/.test(s[n-1]))n--;if(n===0)return [s,''];return [s.slice(0,n),s.slice(n)];}
// Keep each VLM image and its full OCR together. Split native text separately if needed.
export function splitUnits(units:PreparedUnit[]):[PreparedUnit[],PreparedUnit[]]|null{
 if(units.length>1){let at=Math.ceil(units.length/2);return [units.slice(0,at),units.slice(at)];}
 const u=units[0];if(!u)return null;
 if(u.image){
  if(!u.text)return null; // Image + OCR are indivisible; never silently drop their pairing.
  return [[{...u,text:''}],[{...u,image:undefined,ocr_text:'',recognized:false}]];
 }
 const [a,b]=cut(u.text),[c,d]=cut(u.ocr_text);
 if(!b&&!d)return null;
 return [[{...u,text:a,ocr_text:c}],[{...u,text:b,ocr_text:d}]];
}
export function usableHistory(p:ContextProfile,m:PreparedBatch,h:HistoryTurn[],ratio:number){let result=h.slice();while(result.length&&!fits(p,m,result,ratio))result.shift();return result;}
export async function* adaptivePackets(source:AsyncIterable<PreparedUnit>,p:ContextProfile,history:()=>HistoryTurn[],ratio:(m:PreparedBatch)=>number):AsyncGenerator<PreparedUnit[]>{
 let buf:PreparedUnit[]=[];
 for await(const u of source){
  const pending=[u];while(pending.length){const next=pending.shift()!;const candidate=[...buf,next],m=packet(candidate),r=ratio(m);
   if(fits(p,m,usableHistory(p,m,history(),r),r)){buf=candidate;continue;}
   if(buf.length){const out=buf;buf=[];yield out;pending.unshift(next);continue;}
   const parts=splitUnits([next]);if(!parts)throw Error(next.image?'Недостаточно контекста для изображения вместе с его OCR. Увеличьте контекст или выберите режим OCR.':'Недостаточно контекста для обработки материала.');pending.unshift(...parts[0],...parts[1]);
  }
 }
 if(buf.length)yield buf;
}
// Bounded, per account/model/detail/mode statistics. No source text is stored.
export function statsKey(account:string,model:string,detail:DetailMode,mode:string){return 'cards-context-v1:'+JSON.stringify([account,model,detail,mode]);}
function samples(key:string):number[]{try{const v=JSON.parse(localStorage.getItem(key)||'[]');return Array.isArray(v)?v.filter(x=>typeof x==='number'&&Number.isFinite(x)&&x>=0&&x<=100).slice(-50):[];}catch{return [];}}
export function learnedRatio(key:string,d:DetailMode){const a=samples(key).sort((a,b)=>a-b);return a.length<5?defaultRatio(d):Math.max(.15,Math.min(4,a[Math.ceil(a.length*.9)-1]));}
export function learn(key:string,m:PreparedBatch,usage:Usage){const n=materialTokens(m);if(n<128||typeof usage.output_tokens!=='number'||!Number.isInteger(usage.output_tokens)||usage.output_tokens<=0)return;const thinking=Number.isInteger(usage.reasoning_tokens)&&usage.reasoning_tokens!>=0&&usage.reasoning_tokens!<=usage.output_tokens?usage.reasoning_tokens!:0;const r=(usage.output_tokens-thinking)/n;if(!Number.isFinite(r)||r>100)return;try{localStorage.setItem(key,JSON.stringify([...samples(key),r].slice(-50)));}catch{}}
export function inputScale(key:string){const a=samples(key+':input').sort((a,b)=>a-b);return a.length?Math.max(1,Math.min(3,a[Math.ceil(a.length*.9)-1])):1;}
export function learnInput(key:string,estimated:number,usage:Usage){if(estimated<128||typeof usage.prompt_tokens!=='number'||!Number.isInteger(usage.prompt_tokens)||usage.prompt_tokens<=0)return;const r=usage.prompt_tokens/estimated;if(!Number.isFinite(r)||r>100)return;try{localStorage.setItem(key+':input',JSON.stringify([...samples(key+':input'),r].slice(-50)));}catch{}}
export const contextFailure=(err:unknown)=>/context_length_exceeded|finish_reason\s*=\s*length|context window|context length|context overflow|context size|n_ctx|too many tokens|prompt is too long|maximum context length/i.test(err instanceof Error?err.message:String(err));
