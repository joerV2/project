import type {Snapshot,LocalRecord} from './types';
export function sortPending(s:Snapshot){
  const map=new Map(s.records.map(r=>[r.id,r]));
  function depth(r:LocalRecord){let n=0,p=r.parent_id;const seen=new Set<string>();while(p&&!seen.has(p)){seen.add(p);n++;p=map.get(p)?.parent_id||null;}return n;}
  return s.records.filter(r=>r.dirty&&!r.conflict).sort((a,b)=>{
    const group=(r:LocalRecord)=>r.kind==='deck'?(r.deleted?2:0):1;
    return group(a)-group(b)||(a.deleted?depth(b)-depth(a):depth(a)-depth(b));
  });
}
