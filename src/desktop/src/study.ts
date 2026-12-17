// Each session contains a fixed, unique snapshot, shuffled once before truncation.
export function makeStudySession<T extends {id:string;created_at:string}>(cards:readonly T[],random:boolean,limit:number,rng:()=>number=Math.random):T[]{
  const ordered=[...new Map(cards.map(c=>[c.id,c])).values()].sort((a,b)=>a.created_at.localeCompare(b.created_at)||a.id.localeCompare(b.id));
  if(random)for(let i=ordered.length-1;i>0;i--){const j=Math.floor(rng()*(i+1));[ordered[i],ordered[j]]=[ordered[j],ordered[i]];}
  return ordered.slice(0,Math.max(0,Math.min(ordered.length,Math.floor(limit)))).map(c=>({...c}));
}
