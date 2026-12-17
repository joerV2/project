import {type Account,type LocalRecord,type RecordData,type Snapshot} from './types';
import {read,update} from './store';
import {sortPending} from './syncOrder';
export const base=(import.meta.env.VITE_API_URL || 'https://bogushproject.punchcollective.xyz/api').replace(/\/$/,'');
export class ApiError extends Error {constructor(public status:number,message:string){super(message);}}
export class AuthExpiredError extends Error {constructor(){super('Требуется повторный вход');}}
export async function post<T>(path:string, body:unknown, token?:string):Promise<T>{
  const resp=await fetch(base+path,{method:'POST',headers:{'Content-Type':'application/json',...(token?{Authorization:`Bearer ${token}`}:{})},body:JSON.stringify(body),signal:AbortSignal.timeout(30000)});
  if(!resp.ok){if(resp.status===401&&token)throw new AuthExpiredError();const data=await resp.json().catch(()=>({})); throw new ApiError(resp.status,typeof data.detail==='string'?data.detail:`Ошибка API (${resp.status})`);}
  return resp.json();
}
export function authenticate(email:string,password:string,register:boolean,invite:string){return post<Account>(register?'/auth/register':'/auth/login',{email,password,invite,device:"Windows · Desktop"});}
interface SyncResult {cursor:number; results:{id:string;status:'ok'|'conflict';record:RecordData|null;reason?:string;code?:string}[];updates:RecordData[]}
function clean(r:RecordData):LocalRecord{return {...r,dirty:false,stamp:crypto.randomUUID()};}
export async function synchronize(account:Account):Promise<Snapshot>{
  // Avoid concurrent sync requests for same profile in multiple web tabs where Web Locks are supported.
  const work=async()=>{
    let result=await read(account.user_id);
    for(let i=0;i<100;i++){
      const before=result, batch=sortPending(before).slice(0,100);
      const changes=batch.map(({id,kind,version,deleted,name,parent_id,deck_id,front,back,updated_at})=>({id,kind,version,deleted,name,parent_id,deck_id,front,back,edited_at:updated_at}));
      const response=await post<SyncResult>('/sync',{cursor:before.cursor,changes},account.token);
      result=await update(account.user_id,current=>{
        if(current.cursor!==before.cursor) return current; // Another tab advanced; fetch again next iteration.
        const map=new Map(current.records.map(r=>[r.id,r]));
        const sent=new Map(batch.map(r=>[r.id,r]));
        const acknowledged=new Set<string>();
        for(const ans of response.results){
          const local=map.get(ans.id); const original=sent.get(ans.id);
          if(!local||!original)continue;
          acknowledged.add(ans.id);
          if(ans.status==='ok'&&ans.record){
            // Preserve a newer local edit made while the request was in flight.
            if(local.stamp===original.stamp) map.set(ans.id,clean(ans.record));
            else map.set(ans.id,{...local,version:ans.record.version,revision:ans.record.revision,dirty:true});
          } else if(ans.code==='stale'&&ans.record){if(local.stamp===original.stamp||Date.parse(local.updated_at)<=Date.parse(ans.record.updated_at))map.set(ans.id,clean(ans.record));else map.set(ans.id,{...local,version:ans.record.version,revision:ans.record.revision,conflict:undefined,dirty:true});} else map.set(ans.id,{...local,conflict:{reason:ans.reason||'Конфликт',record:ans.record}});
        }
        for(const remote of response.updates){
          if(acknowledged.has(remote.id))continue;
          const local=map.get(remote.id);
          if(local?.dirty && local.version!==remote.version&&!local.conflict){if(Date.parse(local.updated_at)<=Date.parse(remote.updated_at))map.set(remote.id,clean(remote));else map.set(remote.id,{...local,version:remote.version,revision:remote.revision});}
          else if(!local?.dirty)map.set(remote.id,clean(remote));
        }
        return {cursor:response.cursor,records:[...map.values()]};
      });
      if(!sortPending(result).length)return result;
      if(!batch.length && result.cursor===before.cursor) return result;
    }
    return result;
  };
  return navigator.locks ? navigator.locks.request('bogush-sync-'+account.user_id,work):work();
}

export async function get<T>(path:string,token?:string):Promise<T>{const r=await fetch(base+path,{headers:token?{Authorization:`Bearer ${token}`}:{},signal:AbortSignal.timeout(15000),cache:'no-store'});if(!r.ok){if(r.status===401&&token)throw new AuthExpiredError();const d=await r.json().catch(()=>({}));throw new ApiError(r.status,typeof d.detail==='string'?d.detail:`Ошибка API (${r.status})`);}return r.json();}
