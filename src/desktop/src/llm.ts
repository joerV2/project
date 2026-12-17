import {generationMessages,type PromptAddons} from './generationPrompt';
import type {Material} from './material';
import {get,post} from './api';
import type {Pair} from './parser';
import defaultPrompt from './defaults/promptbonsai.txt?raw';
import defaultSchema from './defaults/jsonform.txt?raw';
import defaultOcr from './defaults/promptocr.txt?raw';
import defaultVlm from './defaults/promptvlm.txt?raw';
import {parseCards} from './cardResponse';
import type {ContextProfile,Usage} from './contextBudget';
import {contextFailure} from './contextBudget';
export {parseCards,invalid} from './cardResponse';
export type Phase='preparing'|'queued'|'thinking'|'generating'|'done'|'failed'|'cancelled';
export type Detail='short'|'balanced'|'full';
export type Provider='cloud'|'local'|'custom';
export type Job=Usage&{id:string;status:Phase;error?:string;result?:{cards:Pair[]};queue_position?:number};
export type Config={prompt:string;schema:Record<string,unknown>;addons:PromptAddons};
const fallback:Config={prompt:defaultPrompt,schema:JSON.parse(defaultSchema),addons:{ocr:defaultOcr.trim(),vlm:defaultVlm.trim()}};
function normalizeConfig(c:Partial<Config>|null):Config{
 return {prompt:typeof c?.prompt==='string'&&c.prompt.trim()?c.prompt:fallback.prompt,schema:c?.schema||fallback.schema,addons:{ocr:typeof c?.addons?.ocr==='string'&&c.addons.ocr.trim()?c.addons.ocr:fallback.addons.ocr,vlm:typeof c?.addons?.vlm==='string'&&c.addons.vlm.trim()?c.addons.vlm:fallback.addons.vlm}};
}
export async function config():Promise<Config>{try{const c=normalizeConfig(await get<Config>('/llm/config'));localStorage.setItem('bogush-llm-defaults',JSON.stringify(c));return c;}catch{try{return normalizeConfig(JSON.parse(localStorage.getItem('bogush-llm-defaults')||'null'));}catch{return fallback;}}}
export const detailName={short:'Кратко',balanced:'Сбалансированно',full:'Подробно'};
export async function cloudFileStart(token:string,id:string,model:'fast'|'smart'|'smart_long'){return post<{id:string}>('/llm/files',{id,model},token);}
export async function cloudFileClose(token:string,id:string){return post<{closed:boolean}>('/llm/files/'+id+'/close',{},token);}
export async function cloudContext(token:string,model:'fast'|'smart'|'smart_long',vision:boolean){return get<ContextProfile>(`/llm/context?model=${model}&vision=${vision}`,token);}
export async function cloudStart(token:string,body:Material&{model:'fast'|'smart'|'smart_long';detail:Detail;batch_id?:string;file_id?:string;adaptive?:boolean;vision_required?:boolean;output_limit?:number}){return post<Job>('/llm/jobs',body,token);}
export async function cloudPoll(token:string,id:string){return get<Job>('/llm/jobs/'+id,token);}
export async function cloudCancel(token:string,id:string){return post<Job>('/llm/jobs/'+id+'/cancel',{},token);}
export async function direct(id:string,base:string,key:string,model:string,prompt:string,schema:Record<string,unknown>,detail:Detail,material:Material,legacy:boolean,phase:(p:Phase)=>void,shouldCancel:()=>boolean=()=>false,addons:PromptAddons=fallback.addons,maxTokens?:number,usage?:Usage,requestUsage=true):Promise<Pair[]>{
  const url=base.replace(/\/$/,'')+'/chat/completions';
  const payload={model,messages:generationMessages(prompt,detailName[detail],material,addons),temperature:0.3,max_tokens:maxTokens??(material.images.length||material.history?.length||material.mode==='ocr'||material.mode==='vlm'||material.ocr_text?8192:16384),stream:true,...(requestUsage?{stream_options:{include_usage:true}}:{}),...(legacy?{}:{response_format:{type:'json_schema',json_schema:{name:'flashcards',strict:true,schema}}})};
  let buffer='',raw='',finish='',tool=false,streamError='',head='',mode:Phase='generating';let isSse=false;const decoder=new TextDecoder();
  function consume(obj:any){if(obj.error){streamError=contextFailure(JSON.stringify(obj.error))?'Недостаточно контекста модели (context_length_exceeded)':'LLM вернула ошибку потока';return;}if(usage&&obj.usage){if(Number.isInteger(obj.usage.completion_tokens))usage.output_tokens=obj.usage.completion_tokens;if(Number.isInteger(obj.usage.prompt_tokens))usage.prompt_tokens=obj.usage.prompt_tokens;if(Number.isInteger(obj.usage.completion_tokens_details?.reasoning_tokens))usage.reasoning_tokens=obj.usage.completion_tokens_details.reasoning_tokens;}const ch=obj.choices?.[0];if(!ch)return;const d=ch.delta||ch.message||{};finish=ch.finish_reason||finish;if(d.tool_calls||d.function_call){tool=true;phase('preparing');}if(d.reasoning||d.reasoning_content||d.thinking)phase('thinking');let text=d.content||'';if(Array.isArray(text))text=text.filter((x:any)=>['text','output_text'].includes(x.type)).map((x:any)=>x.text||'').join('');if(typeof text==='string'&&text){raw+=text;head=(head+text).slice(-256);if(/<(think|analysis|reasoning)>|<\|channel>thought|<\|channel\|>analysis/i.test(head)&&!/<\/(think|analysis|reasoning)>|<channel\|>|<\|channel\|>final/i.test(head))mode='thinking';if(/<\/(think|analysis|reasoning)>|<channel\|>|<\|channel\|>final/i.test(head))mode='generating';phase(mode);}}
  function chunk(b:Uint8Array){buffer+=decoder.decode(b,{stream:true});if(buffer.trimStart().startsWith('data:')||buffer.trimStart().startsWith('event:')||buffer.trimStart().startsWith(':'))isSse=true;if(!isSse)return;const lines=buffer.split(/\r?\n/);buffer=lines.pop()||'';for(const line of lines){if(!line.startsWith('data:'))continue;const s=line.slice(5).trim();if(s&&s!=='[DONE]')try{consume(JSON.parse(s));}catch{streamError='Некорректный поток LLM';}}}
  phase('preparing');
  if('__TAURI_INTERNALS__' in window){const {invoke,Channel}=await import('@tauri-apps/api/core');if(shouldCancel())throw Error('Отменено');const channel=new Channel<number[]>();channel.onmessage=b=>chunk(new Uint8Array(b));try{await invoke('llm_request',{id,url,key,payload,channel});}catch(e){if(requestUsage&&!raw&&String(e).includes('unsupported_stream_options')&&!shouldCancel())return direct(id,base,key,model,prompt,schema,detail,material,legacy,phase,shouldCancel,addons,maxTokens,usage,false);throw e;}}
  else throw Error('Для локальной или собственной LLM запустите Windows-приложение Tauri.');
  buffer+=decoder.decode();if(isSse&&buffer.trim().startsWith('data:')){const s=buffer.trim().slice(5).trim();if(s&&s!=='[DONE]')consume(JSON.parse(s));}else if(!isSse)consume(JSON.parse(buffer));
  if(streamError)throw Error(streamError);if(finish==='length')throw Error('Модель достигла лимита генерации (finish_reason=length).');if(tool||['tool_calls','function_call','content_filter'].includes(finish)||!finish)throw Error('Модель не завершила ответ (finish_reason='+ (finish||'отсутствует')+').');return parseCards(raw);
}
export async function directCancel(id:string){if('__TAURI_INTERNALS__' in window){const {invoke}=await import('@tauri-apps/api/core');await invoke('cancel_llm',{id});}}
