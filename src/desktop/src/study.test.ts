import {describe,it,expect} from 'vitest';
import {makeStudySession} from './study';
const cards=Array.from({length:100},(_,i)=>({id:String(i).padStart(3,'0'),created_at:'2026-01-01',front:`Q${i}`}));
describe('study session',()=>{
 it('contains every ID once for 200 shuffles',()=>{for(let i=0;i<200;i++){const out=makeStudySession(cards,true,100);expect(out.length).toBe(100);expect(new Set(out.map(c=>c.id)).size).toBe(100);}});
 it('limits after shuffling and deduplicates IDs',()=>{const out=makeStudySession([...cards,cards[0]],true,20);expect(out.length).toBe(20);expect(new Set(out.map(c=>c.id)).size).toBe(20);});
 it('keeps sequential order and isolates the snapshot',()=>{const c=[{...cards[2]},{...cards[0]},{...cards[1]}];const out=makeStudySession(c,false,2);c[1].front='changed';expect(out.map(x=>x.id)).toEqual(['000','001']);expect(out[0].front).toBe('Q0');});
});
