#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod secrets;
mod ocr;
use std::{collections::HashMap, sync::Mutex, time::Duration};
use tauri::{ipc::Channel, State};
use tokio_util::sync::CancellationToken;
#[derive(Default)]
struct Requests(Mutex<HashMap<String,CancellationToken>>);
#[tauri::command]
async fn save_export(name: String, data: String) -> Result<(), String> {
    if data.len() > 200 * 1024 * 1024 { return Err("Файл слишком большой".into()); }
    let path = rfd::AsyncFileDialog::new().set_file_name(&name).save_file().await;
    if let Some(file) = path { std::fs::write(file.path(), data.as_bytes()).map_err(|e| e.to_string())?; }
    Ok(())
}
#[tauri::command]
fn cancel_llm(id:String, state:State<'_,Requests>) -> Result<(),String>{
    if let Some(t)=state.0.lock().map_err(|_|"Lock error")?.get(&id){t.cancel();} Ok(())
}
fn llm_url(url:&str)->Result<reqwest::Url,String>{
    let u=reqwest::Url::parse(url).map_err(|_|"Некорректный адрес API".to_string())?;
    let local=matches!(u.host_str(),Some("localhost"|"127.0.0.1"|"[::1]"));
    if u.host_str().is_none() || !u.username().is_empty() || u.password().is_some() || u.query().is_some() || u.fragment().is_some() || !(u.scheme()=="https" || (u.scheme()=="http" && local)) {return Err("Используйте HTTPS или локальный HTTP (127.0.0.1).".into());}
    Ok(u)
}
#[tauri::command]
async fn llm_metadata(url:String,key:String)->Result<serde_json::Value,String>{
    let u=llm_url(&url)?;
    let client=reqwest::Client::builder().redirect(reqwest::redirect::Policy::none()).connect_timeout(Duration::from_secs(4)).timeout(Duration::from_secs(8)).build().map_err(|e|e.to_string())?;
    let mut req=client.get(u);if !key.is_empty(){req=req.bearer_auth(key);}
    let mut res=req.send().await.map_err(|_|"Не удалось получить параметры модели".to_string())?;
    if !res.status().is_success(){return Err("Метаданные модели недоступны".into());}
    let mut data=Vec::new();while let Some(chunk)=res.chunk().await.map_err(|_|"Метаданные модели недоступны".to_string())?{if data.len()+chunk.len()>4_000_000{return Err("Метаданные слишком большие".into());}data.extend_from_slice(&chunk);}
    serde_json::from_slice(&data).map_err(|_|"Некорректные метаданные модели".into())
}
#[tauri::command]
async fn llm_request(id:String, url:String, key:String, payload:serde_json::Value, channel:Channel<Vec<u8>>, state:State<'_,Requests>)->Result<(),String>{
    let u=llm_url(&url)?;
    let token=CancellationToken::new();
    {let mut m=state.0.lock().map_err(|_|"Lock error")?;if m.contains_key(&id)||m.len()>=4{return Err("Слишком много запросов".into());}m.insert(id.clone(),token.clone());}
    let work=async {
        let client=reqwest::Client::builder().redirect(reqwest::redirect::Policy::none()).connect_timeout(Duration::from_secs(15)).timeout(Duration::from_secs(7200)).build().map_err(|e|e.to_string())?;
        let mut req=client.post(u).json(&payload);if !key.is_empty(){req=req.bearer_auth(key);}
        let mut res=req.send().await.map_err(|_|"Не удалось подключиться к LLM".to_string())?;
        if !res.status().is_success(){
            let status=res.status().as_u16();let mut data=Vec::new();
            while let Ok(Some(chunk))=res.chunk().await{let left=8192usize.saturating_sub(data.len());data.extend_from_slice(&chunk[..left.min(chunk.len())]);if data.len()>=8192{break;}}
            let msg=String::from_utf8_lossy(&data).to_lowercase();
            if ["context_length_exceeded","context window","context length","context size","context overflow","n_ctx","too many tokens","prompt is too long"].iter().any(|x|msg.contains(*x)){return Err("Недостаточно контекста модели (context_length_exceeded)".into());}
            if [400,422].contains(&status)&&msg.contains("stream_options"){return Err("unsupported_stream_options".into());}
            return Err(format!("LLM HTTP {}. Проверьте адрес, ключ, модель и поддержку JSON Schema.",status));
        }
        let mut total=0usize;
        while let Some(chunk)=res.chunk().await.map_err(|_|"Соединение с моделью оборвалось".to_string())?{total+=chunk.len();if total>16_000_000{return Err("Ответ модели слишком большой".into());}channel.send(chunk.to_vec()).map_err(|_|"Клиент отключён".to_string())?;}
        Ok(())
    };
    let result=tokio::select!{ _=token.cancelled()=>Err("Отменено".into()), r=work=>r };
    state.0.lock().map_err(|_|"Lock error")?.remove(&id); result
}
#[tauri::command]
fn open_project_site() -> Result<(),String>{
    const URL:&str="https://bogushproject.punchcollective.xyz/";
    #[cfg(target_os="windows")]
    let mut cmd=std::process::Command::new("explorer.exe");
    #[cfg(target_os="macos")]
    let mut cmd=std::process::Command::new("open");
    #[cfg(all(unix,not(target_os="macos")))]
    let mut cmd=std::process::Command::new("xdg-open");
    cmd.arg(URL).spawn().map(|_|()).map_err(|e|e.to_string())
}
fn main(){tauri::Builder::default().manage(Requests::default()).invoke_handler(tauri::generate_handler![open_project_site,save_export,llm_request,llm_metadata,cancel_llm,secrets::load_api_key,secrets::save_api_key,ocr::ocr_batch]).run(tauri::generate_context!()).expect("Failed to start Tauri");}
