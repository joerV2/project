import {empty, type Snapshot} from './types';
const dbPromise = new Promise<IDBDatabase>((resolve,reject)=>{
  const req=indexedDB.open('bogush-cards-local-v1',1);
  req.onupgradeneeded=()=>req.result.createObjectStore('profiles');
  req.onsuccess=()=>resolve(req.result);
  req.onerror=()=>reject(req.error);
});
export async function read(scope: string): Promise<Snapshot> {
  const db=await dbPromise;
  return new Promise((resolve,reject)=>{
    const req=db.transaction('profiles','readonly').objectStore('profiles').get(scope);
    req.onsuccess=()=>resolve(req.result || empty()); req.onerror=()=>reject(req.error);
  });
}
// All changes are transactional read-modify-write, not writes of a stale React state.
export async function update(scope: string, fn: (s: Snapshot)=>Snapshot): Promise<Snapshot> {
  const db=await dbPromise;
  return new Promise((resolve,reject)=>{
    const tx=db.transaction('profiles','readwrite'); const store=tx.objectStore('profiles');
    const req=store.get(scope); let result:Snapshot;
    req.onsuccess=()=>{try{result=fn(req.result||empty());store.put(result,scope);}catch(e){reject(e);tx.abort();}};
    tx.oncomplete=()=>resolve(result);tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error('Локальная транзакция отменена'));
  });
}
