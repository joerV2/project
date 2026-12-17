// The native Windows build stores keys using DPAPI, not WebView localStorage.
export const normalizeEndpoint=(value:string)=>value.trim().replace(/\/+$/,'');
export const nativeApp=()=>('__TAURI_INTERNALS__' in window);
export async function loadApiKey(accountId:string,endpoint:string):Promise<string>{if(!nativeApp())return '';const {invoke}=await import('@tauri-apps/api/core');return invoke<string>('load_api_key',{accountId,endpoint:normalizeEndpoint(endpoint)});}
export async function saveApiKey(accountId:string,endpoint:string,key:string):Promise<void>{if(!nativeApp())return;const {invoke}=await import('@tauri-apps/api/core');await invoke('save_api_key',{accountId,endpoint:normalizeEndpoint(endpoint),key});}
