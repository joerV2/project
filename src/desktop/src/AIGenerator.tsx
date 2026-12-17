import React,{useEffect,useRef,useState} from 'react';
import type {Account} from './types';
import type {Pair} from './parser';
import {detailName,config,cloudStart,cloudContext,cloudPoll,cloudCancel,cloudFileStart,cloudFileClose,direct,directCancel,type Config,type Detail,type Provider,type Phase} from './llm';
import {materialBatches,recognize,recognizedUnits,isPhoto,canToggle,type Material,type SelectedFile} from './material';
import {cachedRecognition} from './ocrCache';
import {nextHistory,type HistoryTurn} from './batches';
import {materialGroups,groupNames,packetLabel} from './materialGroups';
import {adaptivePackets,packet,splitUnits,usableHistory,maxOutput,inputTokens,inputScale,learnInput,learn,learnedRatio,statsKey,contextFailure,type PreparedUnit,type Usage,type ContextProfile} from './contextBudget';
import {discoverContext,customProfile} from './modelContext';
import {Modal} from './Modal';
import {Icon} from './Icon';
import {ApiError} from './api';
import {loadApiKey,saveApiKey,nativeApp,normalizeEndpoint} from './secrets';
const labels:Record<Phase,string>={preparing:'Работает с инструментами / подготавливает материал',queued:'Ожидает в очереди',thinking:'Думает',generating:'Формирует карточки',done:'Готово',failed:'Ошибка генерации',cancelled:'Отменено'};
const wait=(ms:number)=>new Promise<void>(r=>setTimeout(r,ms));
export function AIGenerator({account,deck,onResult}:{account:Account|null;deck:string;onResult:(pairs:Pair[],deck:string,warning?:string)=>boolean}){
 const [open,setOpen]=useState(false),[provider,setProvider]=useState<Provider>(account?.subscription==='plus'||account?.subscription==='pro'?'cloud':'custom'),[model,setModel]=useState<'fast'|'smart'|'smart_long'>('fast'),[detail,setDetail]=useState<Detail>('balanced');
 const smartAllowed=account?.subscription==='pro'&&!!account.subscription_expires_at&&Date.parse(account.subscription_expires_at)>Date.now();
 const cloudAllowed=!!account&&['plus','pro'].includes(account.subscription||'free')&&!!account.subscription_expires_at&&Date.parse(account.subscription_expires_at)>Date.now();
 const prefsKey='bogush-direct-v1:'+account?.user_id;
 const [prefs]=useState<{endpoint?:string;modelId?:string;legacy?:boolean;context?:string}>(()=>{try{return JSON.parse(localStorage.getItem(prefsKey)||'{}')||{};}catch{return {};}});
 const [endpoint,setEndpoint]=useState(prefs.endpoint||'http://127.0.0.1:1234/v1'),[modelId,setModelId]=useState(prefs.modelId||''),[key,setKey]=useState(''),[prompt,setPrompt]=useState(''),[cfg,setCfg]=useState<Config|null>(null),[legacy,setLegacy]=useState(!!prefs.legacy);
 const [contextInput,setContextInput]=useState(prefs.context||'');
 const [keyLoading,setKeyLoading]=useState(false),[keyError,setKeyError]=useState('');const keyWrites=useRef(Promise.resolve()),keyEpoch=useRef(0);const fileInput=useRef<HTMLInputElement>(null);
 const [text,setText]=useState(''),[files,setFiles]=useState<SelectedFile[]>([]),[inputMode,setInputMode]=useState<'files'|'text'>('files'),[vision,setVision]=useState<'ocr'|'vlm'>('ocr');
 const [phase,setPhase]=useState<Phase|null>(null),[error,setError]=useState(''),[position,setPosition]=useState<number|null>(null),[progress,setProgress]=useState({batch:0,cards:0,label:''}),[pausedError,setPausedError]=useState('');
 const resultCallback=useRef(onResult);resultCallback.current=onResult;
 const task=useRef<{cancel:boolean;cloud?:string;direct?:string;file?:string;token?:string;resume?:(retry:boolean)=>void}|null>(null),mounted=useRef(true);const running=phase!==null&&!['done','failed','cancelled'].includes(phase);
 useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;const t=task.current;if(t){t.cancel=true;t.resume?.(false);if(t.cloud&&t.token)void cloudCancel(t.token,t.cloud).catch(()=>{});if(t.direct)void directCancel(t.direct).catch(()=>{});if(t.file&&t.token)void cloudFileClose(t.token,t.file).catch(()=>{});}};},[]);
 useEffect(()=>{localStorage.setItem(prefsKey,JSON.stringify({endpoint,modelId,legacy,context:contextInput}));},[prefsKey,endpoint,modelId,legacy,contextInput]);
 useEffect(()=>{if(!account)return;const epoch=++keyEpoch.current;setKeyLoading(true);setKey('');setKeyError('');const id=account.user_id;void keyWrites.current.then(()=>loadApiKey(id,endpoint)).then(value=>{if(mounted.current&&keyEpoch.current===epoch)setKey(value);}).catch(()=>{if(mounted.current&&keyEpoch.current===epoch)setKeyError('Не удалось восстановить сохранённый ключ. Введите его снова.');}).finally(()=>{if(mounted.current&&keyEpoch.current===epoch)setKeyLoading(false);});return()=>{keyEpoch.current++;};},[account?.user_id,endpoint]);
 function changeKey(value:string){setKey(value);setKeyError('');if(!account)return;const id=account.user_id,base=endpoint,epoch=keyEpoch.current;keyWrites.current=keyWrites.current.catch(()=>{}).then(()=>saveApiKey(id,base,value)).catch(()=>{if(mounted.current&&keyEpoch.current===epoch)setKeyError('Не удалось сохранить ключ. Проверьте права на профиль Windows.');});}
 async function openForm(){setOpen(true);if(!cfg){const c=await config();if(!mounted.current)return;setCfg(c);setPrompt(p=>p||c.prompt);}}
 useEffect(()=>{if(!cloudAllowed&&!task.current)setProvider('custom');},[cloudAllowed]);
 useEffect(()=>{if(!smartAllowed)setModel('fast');},[smartAllowed]);
 function changeProvider(p:Provider){setProvider(p==='cloud'&&!cloudAllowed?'custom':p);}
 async function run(){
  if(task.current)return;if(!deck){setError('Сначала выберите коллекцию');return;}if(provider==='cloud'&&!cloudAllowed){setError('Облачный ИИ доступен по подписке Plus или Pro');return;}if(provider!=='cloud'&&(!endpoint.trim()||!modelId.trim()||!prompt.trim())){setError('Заполните адрес, название модели и промпт');return;}
  if(inputMode==='text'?!text.trim():!files.length){setError('Добавьте конспект или файл');return;}
  const t:{cancel:boolean;cloud?:string;direct?:string;file?:string;token?:string;resume?:(retry:boolean)=>void}={cancel:false,token:account?.token};task.current=t;setError('');setPausedError('');setPosition(null);setPhase('preparing');
  const update=(p:Phase)=>{if(mounted.current&&!t.cancel)setPhase(p);};
  const all:Pair[]=[];
  try{
   const check=()=>{if(t.cancel)throw Error('Отменено');};let history:HistoryTurn[]=[];let batch=0;const batchId=crypto.randomUUID();setProgress({batch:0,cards:0,label:''});
   const c=provider==='cloud'?null:await config();
   const cloudModel=smartAllowed?model:'fast';
   const base=normalizeEndpoint(endpoint),id=modelId.trim();
   let directProfile:ContextProfile|undefined;
   if(provider!=='cloud'){
    const manual=contextInput.trim()?Number(contextInput):undefined;
    if(manual!==undefined&&(!Number.isInteger(manual)||manual<1024||manual>1048576))throw Error('Введите размер контекста от 1024 до 1048576 токенов.');
    const detected=await discoverContext(base,key,id);check();
    if(!detected&&!manual)throw Error('Не удалось определить размер контекста. Укажите его вручную.');
    directProfile=customProfile({context_length:manual!==undefined?Math.min(manual,detected?.context_length??manual):detected!.context_length,max_output:detected?.max_output},prompt,c!,legacy);
   }
   const groups=materialGroups(inputMode==='files'?files:[],inputMode==='text'?text:'');
   // Complete OCR for every selected group before any generation request.
   // Keep only prepared units (OCR text + VLM-sized images), not the raw OCR images.
   const preparedGroups:PreparedUnit[][]=[];
   const ocrCache=new Map<string,string>();
   let preparedCount=0;
   for(const group of groups){
    const cached:PreparedUnit[]=[];preparedGroups.push(cached);
    for await(const raw of materialBatches(group.files,group.text,check,vision)){
     check();update('preparing');setPosition(null);
     setProgress({batch:0,cards:0,label:`OCR: ${group.label} · обработано изображений: ${preparedCount}`});
     const images=raw.units.flatMap(u=>u.image?[u.image]:[]);
     const recognized=await cachedRecognition(images,ocrCache,async missing=>{
      check();t.direct=crypto.randomUUID();
      try{return await recognize(t.direct,missing);}finally{t.direct=undefined;}
     },check);
     check();preparedCount+=images.length;
     if(images.length&&vision==='ocr'&&!raw.units.some(u=>u.text.trim())&&!recognized.some(x=>x.trim()))throw Error('OCR не распознал текст. Попробуйте OCR + VLM.');
     cached.push(...recognizedUnits(raw,recognized,vision));
    }
   }
   ocrCache.clear();check();
   let quotaWarning='';
   for(const [index,group] of groups.entries()){
    check();let fileId:string|undefined;
    const photo=!!group.files[0]&&isPhoto(group.files[0].file);
    const visual=vision==='vlm'&&group.files.some(f=>isPhoto(f.file)||f.visual);
    if(!photo)history=[];
    setProgress({batch:batch+1,cards:all.length,label:group.label});update('preparing');
    if(provider==='cloud'){
     fileId=crypto.randomUUID();t.file=fileId;
     try{await cloudFileStart(account!.token,fileId,cloudModel);}
     catch(e){if(e instanceof ApiError&&e.status===402){t.file=undefined;quotaWarning='Дневной лимит токенов исчерпан. Генерация отменена для следующих файлов:\n'+groupNames(groups.slice(index)).join('\n');break;}throw e;}
    }
    try{
     const profile=provider==='cloud'?await cloudContext(account!.token,cloudModel,visual):directProfile!;check();
     const statKey=(m:{mode:string})=>statsKey(account?.user_id||'local',provider==='cloud'?'cloud:'+(profile.model||cloudModel):base+'|'+id,detail,m.mode);
     const ratio=(m:{mode:string})=>learnedRatio(statKey(m),detail);
     const inputKey=statKey({mode:'input'});profile.input_scale=inputScale(inputKey);
     const groupCache=preparedGroups[index];
     async function* preparedSource():AsyncGenerator<PreparedUnit>{
      for(const unit of groupCache){check();yield unit;}
     }
     const currentHistory=()=>photo?history:[];
     for await(const units of adaptivePackets(preparedSource(),profile,currentHistory,ratio)){
      const queue:PreparedUnit[][]=[units];
      while(queue.length){
       check();const groupUnits=queue.shift()!;const prepared=packet(groupUnits);
       const h=usableHistory(profile,prepared,currentHistory(),ratio(prepared));
       const material:Material={...prepared,history:h};
       const maximum=maxOutput(profile,prepared,h);
       let pairs:Pair[]|undefined;const usage:Usage={};
       const label=packetLabel(groupUnits,group.label);
       setProgress({batch:++batch,cards:all.length,label});
       for(;;){try{
        check();update('preparing');
        if(maximum<profile.reasoning_budget+512)throw Error('Недостаточно контекста модели (context_length_exceeded)');
        if(provider==='cloud'){
         let job;const until=Date.now()+300000;for(;;){check();try{job=await cloudStart(account!.token,{...material,model:cloudModel,detail,batch_id:batchId,file_id:fileId,adaptive:true,vision_required:visual,output_limit:maximum});break;}catch(e){if(!(e instanceof ApiError)||e.status!==429||Date.now()>until)throw e;update('queued');await wait(3000);}}
         t.cloud=job.id;if(t.cancel){await cloudCancel(account!.token,job.id);throw Error('Отменено');}let current=job;
         while(!['done','failed','cancelled'].includes(current.status)){update(current.status);if(mounted.current)setPosition(current.queue_position??null);await wait(1000);check();current=await cloudPoll(account!.token,job.id);}
         t.cloud=undefined;if(current.status!=='done'||!current.result)throw Error(current.error||'Генерация отменена');pairs=current.result.cards;
         Object.assign(usage,{output_tokens:current.output_tokens,prompt_tokens:current.prompt_tokens,reasoning_tokens:current.reasoning_tokens});
        }else{
         t.direct=crypto.randomUUID();pairs=await direct(t.direct,base,key,id,prompt,c!.schema,detail,material,legacy,update,()=>t.cancel,c!.addons,maximum,usage);t.direct=undefined;
        }
        break;
       }catch(e){
        check();if(t.cloud&&t.token){try{await cloudCancel(t.token,t.cloud);}catch{throw e;}t.cloud=undefined;}t.direct=undefined;check();
        if(contextFailure(e)){
         const parts=splitUnits(groupUnits);
         if(parts){queue.unshift(...parts);break;}
        }
        if(!mounted.current)throw e;setPosition(null);setPausedError(`Пакет №${batch}: ${e instanceof Error?e.message:String(e)}`);
        const retry=await new Promise<boolean>(resolve=>{t.resume=resolve;});t.resume=undefined;setPausedError('');check();if(!retry)throw e;update('preparing');
       }}
       if(!pairs)continue; // A context-limited attempt was replaced by smaller packets.
       check();if(pairs.length){learn(statKey(prepared),prepared,usage);learnInput(inputKey,inputTokens({...profile,input_scale:1},prepared,h),usage);profile.input_scale=inputScale(inputKey);}
       all.push(...pairs);setProgress({batch,cards:all.length,label});
       if(photo){history=nextHistory(history,`${detailName[detail]}\nКарточки предыдущего пакета: ${label}`,JSON.stringify({cards:pairs}));}
      }
     }
    }finally{
     preparedGroups[index]=[];
     if(fileId&&t.token){await cloudFileClose(t.token,fileId);t.file=undefined;}
    }
   }
   if(!t.cancel&&mounted.current){setFiles([]);setText('');setPhase(null);setOpen(false);resultCallback.current(all,deck,quotaWarning||undefined);}
  }catch(e){if(!mounted.current)return;if(all.length){setPhase(null);setOpen(false);resultCallback.current(all,deck,t.cancel?'Генерация остановлена. Доступны карточки завершённых пакетов.':'Генерация прервана. Доступны карточки завершённых пакетов.');}else if(t.cancel){setPhase('cancelled');}else{setError(e instanceof Error?e.message:String(e));setPhase('failed');}}
  finally{if(t.file&&t.token){try{await cloudFileClose(t.token,t.file);}catch{/* server expires abandoned file permissions */}t.file=undefined;}if(task.current===t)task.current=null;if(mounted.current)setPausedError('');}
 }
 async function cancel(){const t=task.current;if(!t)return;t.cancel=true;t.resume?.(false);setPausedError('');setError('');try{if(t.cloud&&t.token)await cloudCancel(t.token,t.cloud);if(t.direct)await directCancel(t.direct);}catch{if(mounted.current)setError('Запрос отмены не подтверждён сервером. Задание может ещё выполняться.');}}
 return <><button onClick={()=>void openForm()} disabled={!deck&&!phase} title="ИИ-карточки">{running&&!open&&<span className="spinner"/>}ИИ-карточки{phase==='done'&&!open?' ✓':phase==='failed'&&!open?' !':''}</button>{open&&<Modal title="ИИ-карточки" onClose={()=>setOpen(false)} wide>
 {running?<div className="job-state">{pausedError?<div className="error-box" role="alert">{pausedError}</div>:<><span className="spinner large"/><h3>{labels[phase!]}</h3></>}<p>{progress.batch?`Пакет №${progress.batch} · `:''}{progress.label}</p><p>Получено карточек: {progress.cards}</p>{position!==null&&phase==='queued'&&<p>Позиция в очереди: {position}</p>}<div className="actions study-controls">{pausedError&&<button className="primary" onClick={()=>task.current?.resume?.(true)}>Повторить пакет</button>}<button onClick={()=>setOpen(false)}>В фон</button><button className="danger" onClick={()=>void cancel()}>Отмена</button></div></div>:<>
 {error&&<div className="error-box" role="alert">{error}</div>}{phase==='cancelled'&&<p>Генерация отменена.</p>}
 <label>Источник ИИ<select value={provider} onChange={e=>changeProvider(e.target.value as Provider)}><option value="cloud" disabled={!cloudAllowed}>Облачный{!cloudAllowed?" (Plus / Pro)":""}</option><option value="custom">OpenAI-совместимый API</option></select></label>
 {provider==='cloud'?<><label>Модель<select value={model} onChange={e=>setModel(e.target.value as 'fast'|'smart'|'smart_long')}><option value="fast">Быстрая</option><option value="smart" disabled={!smartAllowed}>Умная{!smartAllowed?" (Pro)":""}</option><option value="smart_long" disabled={!smartAllowed}>Умная — Думать дольше{!smartAllowed?" (Pro)":""}</option></select></label><small className="muted">Материал передаётся на сервер проекта и подключённый ПК.</small></>:<><label>Адрес API (включая /v1)<input value={endpoint} onChange={e=>{setKey('');setKeyLoading(true);setEndpoint(e.target.value);setContextInput('');}} placeholder="http://127.0.0.1:1234/v1"/></label><small className="muted">LM Studio: http://127.0.0.1:1234/v1 · Ollama: http://127.0.0.1:11434/v1 · OpenAI: https://api.openai.com/v1</small><label>Название модели<input value={modelId} onChange={e=>{setModelId(e.target.value);setContextInput('');}} placeholder="Точный ID из /v1/models"/></label><label>Контекст (токены)<input type="number" min={1024} max={1048576} step={1} value={contextInput} onChange={e=>setContextInput(e.target.value)} placeholder="Автоматически"/></label><label>API-ключ<input type="password" autoComplete="off" value={key} disabled={keyLoading} onChange={e=>changeKey(e.target.value)} placeholder={keyLoading?'Восстановление ключа…':'Необязательно для локального сервера'}/></label>{keyError&&<small className="danger" role="alert">{keyError}</small>}{!nativeApp()&&<small className="muted">Для сохранения ключа используйте Desktop.</small>}<label>Системный промпт<textarea rows={6} value={prompt} onChange={e=>setPrompt(e.target.value)}/></label><button onClick={async()=>{const c=await config();setCfg(c);setPrompt(c.prompt);}}>Сбросить промпт по умолчанию</button><label className="inline-check"><input type="checkbox" checked={legacy} onChange={e=>setLegacy(e.target.checked)}/>Режим совместимости</label><p className="help-box">Выключен (рекомендуется): в запросе передаётся строгая JSON Schema через <code>response_format</code>. Включите режим, если сервер или модель не поддерживает эту опцию и отвечает ошибкой, например HTTP 400. Тогда формат задаётся только промптом. JSON всё равно проверяется, поэтому неправильный ответ не будет сохранён как карточки.</p></>}
 <label>Детализация<select value={detail} onChange={e=>setDetail(e.target.value as Detail)}><option value="short">Кратко</option><option value="balanced">Сбалансированно</option><option value="full">Подробно</option></select></label>
 <div><label className="field-caption">Источник материала</label><div className="segmented"><button type="button" className={inputMode==='files'?'active':''} aria-pressed={inputMode==='files'} onClick={()=>setInputMode('files')}>Файлы</button><button type="button" className={inputMode==='text'?'active':''} aria-pressed={inputMode==='text'} onClick={()=>setInputMode('text')}>Текст</button></div></div>
 {inputMode==='files'?<><input ref={fileInput} hidden type="file" multiple accept=".txt,.md,.markdown,.docx,.pdf,.pptx,.jpg,.jpeg,.png,.webp" onChange={e=>{const added=Array.from(e.target.files||[]);setFiles(old=>[...old,...added.filter(f=>!old.some(x=>x.file.name===f.name&&x.file.size===f.size&&x.file.lastModified===f.lastModified)).map(file=>({file,visual:false}))]);e.target.value='';}}/><button className="file-picker" type="button" onClick={()=>fileInput.current?.click()}><Icon name="file-earmark-arrow-down"/><span>Выбрать файлы<small>TXT, MD, DOCX, PDF, PPTX, изображения</small></span></button>{files.length>0&&<div className="file-chips">{files.map(({file:f,visual},i)=><div className="file-chip" key={`${f.name}-${i}`} title={f.name}><span>{Array.from(f.name).slice(0,10).join('')}{Array.from(f.name).length>10?'…':''}</span>{canToggle(f)&&<button className="icon-btn" type="button" aria-pressed={visual} title={visual?'Отключить чтение изображений':'Включить чтение изображений'} aria-label={visual?'Отключить чтение изображений':'Включить чтение изображений'} onClick={()=>setFiles(old=>old.map((x,j)=>j===i?{...x,visual:!x.visual}:x))}><Icon name={visual?'eye':'eye-slash'}/></button>}{isPhoto(f)&&<span title="Изображение читается автоматически"><Icon name="eye"/></span>}<button className="icon-btn" type="button" title={`Удалить ${f.name}`} aria-label={`Удалить ${f.name}`} onClick={()=>setFiles(old=>old.filter((_,j)=>j!==i))}><Icon name="x-lg"/></button></div>)}</div>}</>:<label>Текст конспекта<textarea rows={8} value={text} onChange={e=>setText(e.target.value)} placeholder="Вставьте текст для генерации карточек"/></label>}
 <div><label className="field-caption">Зрение</label><div className="segmented"><button type="button" className={vision==='ocr'?'active':''} aria-pressed={vision==='ocr'} onClick={()=>setVision('ocr')}>OCR</button><button type="button" className={vision==='vlm'?'active':''} aria-pressed={vision==='vlm'} onClick={()=>setVision('vlm')}>OCR + VLM</button></div></div>
 <div className="actions modal-actions"><button onClick={()=>setOpen(false)}>Закрыть</button><button className="primary" disabled={!!task.current||!deck||(provider!=='cloud'&&keyLoading)||(inputMode==='files'?!files.length:!text.trim())} onClick={()=>void run()}>{phase==='failed'?'Повторить генерацию':'Сгенерировать карточки'}</button></div></>}
 </Modal>}</>;
}
