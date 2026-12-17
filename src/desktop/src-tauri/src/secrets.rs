use std::{collections::BTreeMap, fs, path::{Path,PathBuf}, sync::Mutex};
use tauri::{AppHandle, Manager};
static LOCK: Mutex<()> = Mutex::new(());
fn key_file(app:&AppHandle, account_id:&str)->Result<PathBuf,String>{
    if account_id.len()!=36 || !account_id.bytes().all(|b| b.is_ascii_hexdigit()||b==b'-') {return Err("Некорректный ID аккаунта".into());}
    let dir=app.path().app_local_data_dir().map_err(|e|e.to_string())?.join("llm-keys");
    fs::create_dir_all(&dir).map_err(|e|e.to_string())?;
    Ok(dir.join(format!("{}.bin",account_id)))
}
#[cfg(target_os="windows")]
mod dpapi {
    use std::{ffi::c_void, ptr, slice};
    #[repr(C)] struct Blob { len:u32, data:*mut u8 }
    #[link(name="Crypt32")]
    extern "system" {
        fn CryptProtectData(input:*const Blob, description:*const u16, entropy:*const Blob, reserved:*mut c_void, prompt:*mut c_void, flags:u32, output:*mut Blob)->i32;
        fn CryptUnprotectData(input:*const Blob, description:*mut *mut u16, entropy:*const Blob, reserved:*mut c_void, prompt:*mut c_void, flags:u32, output:*mut Blob)->i32;
    }
    #[link(name="Kernel32")]
    extern "system" { fn LocalFree(handle:*mut c_void)->*mut c_void; }
    pub fn transform(input:&[u8], encrypt:bool)->Result<Vec<u8>,String>{
        let len=u32::try_from(input.len()).map_err(|_|"Слишком длинный ключ")?;
        let src=Blob{len,data:input.as_ptr() as *mut u8};let mut dest=Blob{len:0,data:ptr::null_mut()};
        // CRYPTPROTECT_UI_FORBIDDEN: use current Windows account without interactive prompts.
        unsafe {
            let ok=if encrypt{CryptProtectData(&src,ptr::null(),ptr::null(),ptr::null_mut(),ptr::null_mut(),1,&mut dest)}else{CryptUnprotectData(&src,ptr::null_mut(),ptr::null(),ptr::null_mut(),ptr::null_mut(),1,&mut dest)};
            if ok==0 {return Err("Windows DPAPI: не удалось обработать ключ".into());}
            let value=if dest.len==0{Vec::new()}else if dest.data.is_null(){return Err("Windows DPAPI: пустой результат".into());}else{slice::from_raw_parts(dest.data,dest.len as usize).to_vec()};
            if !dest.data.is_null(){LocalFree(dest.data.cast());} Ok(value)
        }
    }
}
#[cfg(not(target_os="windows"))]
mod dpapi {pub fn transform(_: &[u8],_:bool)->Result<Vec<u8>,String>{Err("Сохранение ключей через DPAPI доступно в Windows".into())}}
fn read_keys(path:&Path)->Result<BTreeMap<String,String>,String>{
    let cipher=match fs::read(path){Ok(b)=>b,Err(e) if e.kind()==std::io::ErrorKind::NotFound=>return Ok(BTreeMap::new()),Err(e)=>return Err(e.to_string())};
    if cipher.len()>1_000_000{return Err("Некорректный файл ключей".into());}
    serde_json::from_slice(&dpapi::transform(&cipher,false)?).map_err(|_|"Некорректное хранилище ключей".into())
}
#[tauri::command]
pub fn load_api_key(app:AppHandle,account_id:String,endpoint:String)->Result<String,String>{
    let _guard=LOCK.lock().map_err(|_|"Ошибка блокировки хранилища")?;
    let path=key_file(&app,&account_id)?;
    Ok(read_keys(&path)?.remove(&endpoint).unwrap_or_default())
}
#[tauri::command]
pub fn save_api_key(app:AppHandle,account_id:String,endpoint:String,key:String)->Result<(),String>{
    let _guard=LOCK.lock().map_err(|_|"Ошибка блокировки хранилища")?;
    if endpoint.len()>8192||key.len()>65536{return Err("Слишком длинный адрес или ключ".into());}
    let path=key_file(&app,&account_id)?;
    let mut keys=read_keys(&path)?;
    if key.is_empty(){keys.remove(&endpoint);}else{keys.insert(endpoint,key);}
    if keys.is_empty(){return match fs::remove_file(path){Ok(())=>Ok(()),Err(e) if e.kind()==std::io::ErrorKind::NotFound=>Ok(()),Err(e)=>Err(e.to_string())};}
    let payload=serde_json::to_vec(&keys).map_err(|_|"Не удалось сохранить ключ")?;
    if payload.len()>900_000{return Err("Хранилище ключей переполнено".into());}
    let cipher=dpapi::transform(&payload,true)?;
    let temp=path.with_extension("tmp");fs::write(&temp,cipher).map_err(|e|e.to_string())?;
    fs::rename(&temp,&path).map_err(|e|e.to_string())?;Ok(())
}
