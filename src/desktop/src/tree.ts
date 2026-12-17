import {edit,type LocalRecord} from './types';
export const MAX_SUBLEVEL=5;
export const liveDecks=(records:LocalRecord[])=>records.filter(r=>r.kind==='deck'&&!r.deleted);
export function treeRows(decks:LocalRecord[]){
 const map=new Map(decks.map(d=>[d.id,d])), children=new Map<string|null,LocalRecord[]>();
 for(const d of decks){const parent=d.parent_id&&map.has(d.parent_id)?d.parent_id:null;const list=children.get(parent)||[];list.push(d);children.set(parent,list);}
 for(const list of children.values())list.sort((a,b)=>a.name.localeCompare(b.name,'ru')||a.id.localeCompare(b.id));
 const seen=new Set<string>(),out:{deck:LocalRecord;depth:number}[]=[];
 function walk(d:LocalRecord,depth:number){if(seen.has(d.id))return;seen.add(d.id);out.push({deck:d,depth});for(const c of children.get(d.id)||[])walk(c,depth+1);}
 for(const d of children.get(null)||[])walk(d,0);
 for(const d of decks)walk(d,0); // Keep malformed legacy data visible rather than hiding it.
 return out;
}
export function branchIds(decks:LocalRecord[],id:string){const result=new Set<string>(),queue=[id];while(queue.length){const p=queue.pop()!;if(result.has(p))continue;result.add(p);for(const d of decks)if(d.parent_id===p)queue.push(d.id);}return result;}
export function depthOf(decks:LocalRecord[],id:string|null){let depth=-1,p=id;const seen=new Set<string>();while(p){if(seen.has(p))return Infinity;seen.add(p);const d=decks.find(r=>r.id===p);if(!d)return Infinity;depth++;p=d.parent_id;}return depth;}
export function branchHeight(decks:LocalRecord[],id:string){const seen=new Set<string>();function walk(p:string,level:number):number{if(seen.has(p))return Infinity;seen.add(p);return Math.max(level,...decks.filter(d=>d.parent_id===p).map(d=>walk(d.id,level+1)));}return walk(id,0);}
export function canMove(decks:LocalRecord[],id:string,parent:string|null){if(parent&&branchIds(decks,id).has(parent))return false;return depthOf(decks,parent)+1+branchHeight(decks,id)<=MAX_SUBLEVEL;}
export function deckPath(decks:LocalRecord[],d:LocalRecord){const parts=[d.name],seen=new Set([d.id]);let p=d.parent_id;while(p&&!seen.has(p)){seen.add(p);const parent=decks.find(r=>r.id===p);if(!parent)break;parts.unshift(parent.name);p=parent.parent_id;}return parts.join(' / ');}
export function branchRecords(records:LocalRecord[],id:string){const ids=branchIds(liveDecks(records),id);return records.filter(r=>!r.deleted&&(r.kind==='deck'?ids.has(r.id):!!r.deck_id&&ids.has(r.deck_id)));}
export function branchFingerprint(records:LocalRecord[]){return JSON.stringify(records.map(r=>[r.id,r.stamp,r.version]).sort((a,b)=>String(a[0]).localeCompare(String(b[0]))));}
export function toggleBranch(decks:LocalRecord[],chosen:Set<string>,id:string,checked:boolean){const next=new Set(chosen);for(const k of branchIds(decks,id)){if(checked)next.add(k);else next.delete(k);}return next;}

export function applyConfirmedDeletion(records:LocalRecord[],target:LocalRecord,fingerprint:string){
 const list=target.kind==='deck'?branchRecords(records,target.id):records.filter(r=>r.id===target.id&&!r.deleted);
 if(!list.length||branchFingerprint(list)!==fingerprint)throw Error('Содержимое изменилось. Откройте подтверждение удаления заново.');
 const ids=new Set(list.map(r=>r.id));return records.map(r=>ids.has(r.id)?edit(r,{deleted:true}):r);
}
export const secondsLeft=(until:number,now=Date.now())=>Math.max(0,Math.ceil((until-now)/1000));
