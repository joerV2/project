import {describe,it,expect} from 'vitest';
import {cachedRecognition} from './ocrCache';
describe('job OCR cache',()=>{
 it('deduplicates within and across batches, preserves order and empty results',async()=>{
  const cache=new Map<string,string>(),calls:string[][]=[];
  const recognize=async (images:string[])=>{calls.push(images);return images.map(x=>x==='blank'?'':x.toUpperCase());};
  expect(await cachedRecognition(['a','blank','a'],cache,recognize,()=>{})).toEqual(['A','','A']);
  expect(await cachedRecognition(['blank','b','a'],cache,recognize,()=>{})).toEqual(['','B','A']);
  expect(calls).toEqual([['a','blank'],['b']]);
 });
 it('rejects partial results without caching them',async()=>{
  const cache=new Map<string,string>();await expect(cachedRecognition(['a','b'],cache,async()=>['A'],()=>{})).rejects.toThrow();expect(cache.size).toBe(0);
 });
 it('does not invoke OCR for an empty batch',async()=>{expect(await cachedRecognition([],new Map(),async()=>{throw Error('unexpected');},()=>{})).toEqual([]);});
});
