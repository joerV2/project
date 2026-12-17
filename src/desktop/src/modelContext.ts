import {estimate,type ContextProfile} from './contextBudget';
import {composePrompt} from './generationPrompt';
import type {Config} from './llm';
const valid=(n:unknown):n is number=>typeof n==='number'&&Number.isInteger(n)&&n>=1024&&n<=1048576;
const validOutput=(n:unknown):n is number=>typeof n==='number'&&Number.isInteger(n)&&n>0&&n<=1048576;
export type Detected={context_length:number;max_output?:number};
const rowMatches=(row:any,id:string)=>[row?.id,row?.key,row?.model,row?.name,row?.selected_variant].includes(id)||row?.variants?.includes?.(id)||row?.loaded_instances?.some?.((x:any)=>x.id===id);
export function readContext(lm:any,ollama:any,props:any,models:any,id:string):Detected|null{
 const native=Array.isArray(lm?.models)?lm.models.find((m:any)=>rowMatches(m,id)):null;
 if(native){const instances=(native.loaded_instances||[]).filter((x:any)=>x.id===id||native.key===id||native.selected_variant===id);const active=instances.map((x:any)=>x.config?.context_length).filter(valid);return active.length?{context_length:Math.min(...active)}:null;}
 const running=Array.isArray(ollama?.models)?ollama.models.find((m:any)=>rowMatches(m,id)||rowMatches(m,id+':latest')):null;
 if(running&&valid(running.context_length))return {context_length:running.context_length};
 const row=Array.isArray(models?.data)?models.data.find((x:any)=>rowMatches(x,id)):null;
 const n=props?.default_generation_settings?.n_ctx??props?.default_generation_settings?.context_length;
 if(valid(n)&&(row||props?.model_alias===id||props?.model_path===id))return {context_length:n};
 if(row){const context=row.context_length??row.context_window??row.max_context_length??row.top_provider?.context_length;const max=row.max_output_tokens??row.max_completion_tokens??row.top_provider?.max_completion_tokens;if(valid(context))return {context_length:context,...(validOutput(max)?{max_output:max}:{})};}
 return null;
}
export async function discoverContext(base:string,key:string,id:string):Promise<Detected|null>{
 const {invoke}=await import('@tauri-apps/api/core');const url=new URL(base);const root=base.replace(/\/v1$/,'');const local=['127.0.0.1','localhost','[::1]'].includes(url.hostname);
 const fetch=(path:string)=>invoke<any>('llm_metadata',{url:path,key}).catch(()=>null);
 const [lm,ollama,props,models]=await Promise.all([local?fetch(root+'/api/v1/models'):null,local?fetch(root+'/api/ps'):null,local?fetch(root+'/props'):null,fetch(base+'/models')]);
 return readContext(lm,ollama,props,models,id);
}
export function customProfile(context:Detected,prompt:string,c:Config,legacy:boolean):ContextProfile{
 const overhead:Record<string,number>={};
 for(const mode of ['text','ocr','vlm'] as const)for(const h of [false,true]){
  const m={text:'',images:mode==='vlm'?['image']:[],mode,history:h?[{user:'',assistant:''}]:[]};
  overhead[mode+(h?'_history':'')]=estimate(composePrompt(prompt,m,c.addons))+(legacy?0:estimate(JSON.stringify(c.schema)))+256;
 }
 return {context_length:context.context_length,overhead,reasoning_budget:Math.min(2048,Math.floor(context.context_length/8),Math.floor((context.max_output??16384)/4)),max_output:Math.min(32768,context.max_output??16384)};
}
