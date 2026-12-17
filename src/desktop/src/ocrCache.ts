// Job-local exact-image cache. Hash compressed OCR input, never store source images as keys.
export async function cachedRecognition(images:string[],cache:Map<string,string>,recognize:(images:string[])=>Promise<string[]>,check:()=>void):Promise<string[]>{
 if(!images.length)return [];
 // Some WebViews lack SubtleCrypto on insecure origins; OCR must still work.
 if(!globalThis.crypto?.subtle){const result=await recognize(images);check();if(result.length!==images.length)throw Error('OCR вернул неполный результат');return result;}
 const keys:string[]=[];const missing=new Map<string,string>();
 for(const image of images){check();const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(image));check();const key=Array.from(new Uint8Array(digest),x=>x.toString(16).padStart(2,'0')).join('');keys.push(key);if(!cache.has(key)&&!missing.has(key))missing.set(key,image);}
 if(missing.size){const values=await recognize([...missing.values()]);check();if(values.length!==missing.size)throw Error('OCR вернул неполный результат');let i=0;for(const key of missing.keys())cache.set(key,values[i++]);}
 return keys.map(key=>cache.get(key)!);
}
