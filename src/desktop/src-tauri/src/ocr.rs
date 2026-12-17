use std::{path::PathBuf,process::Stdio,time::Duration};
use tauri::{AppHandle,Manager,State};
use tokio::io::AsyncWriteExt;
use tokio_util::sync::CancellationToken;
use crate::Requests;
fn runtime(app:&AppHandle)->Result<PathBuf,String>{
    let bundled=app.path().resource_dir().map_err(|e|e.to_string())?.join("ocr-runtime");
    if bundled.join("READY-v2").is_file(){return Ok(bundled);}
    #[cfg(debug_assertions)] {let local=PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("ocr-runtime");if local.join("READY-v2").is_file(){return Ok(local);}}
    Err("OCR не установлен. Выполните npm.cmd run ocr:prepare и перезапустите приложение.".into())
}
#[tauri::command]
pub async fn ocr_batch(app:AppHandle,id:String,images:Vec<String>,state:State<'_,Requests>)->Result<Vec<String>,String>{
    if images.is_empty()||images.len()>5||images.iter().map(|s|s.len()).sum::<usize>()>48*1024*1024{return Err("Недопустимый пакет OCR".into());}
    let dir=runtime(&app)?;
    let token=CancellationToken::new();
    {let mut m=state.0.lock().map_err(|_|"Lock error")?;if m.contains_key(&id)||m.len()>=4{return Err("Слишком много запросов".into());}m.insert(id.clone(),token.clone());}
    let work=async {
        let payload=serde_json::to_vec(&images).map_err(|e|e.to_string())?;
        let mut cmd=tokio::process::Command::new(dir.join("python.exe"));cmd.arg(dir.join("worker.py")).current_dir(&dir).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true).env("PYTHONIOENCODING","utf-8");
        #[cfg(target_os="windows")] {cmd.creation_flags(0x08000000);}
        let mut child=cmd.spawn().map_err(|e|format!("Не удалось запустить OCR: {e}"))?;
        let mut stdin=child.stdin.take().ok_or("OCR stdin")?;stdin.write_all(&payload).await.map_err(|e|e.to_string())?;drop(stdin);
        let out=child.wait_with_output().await.map_err(|e|e.to_string())?;
        // Diagnostics contain timings and backend only; never print recognized text.
        for line in String::from_utf8_lossy(&out.stderr).lines().filter(|l|l.starts_with("[OCR] Backend:")||l.starts_with("[OCR] Image ")||l.starts_with("[OCR] CPU threads:")||l.starts_with("[OCR] DirectML ")) { eprintln!("{line}"); }
        if !out.status.success(){return Err("Ошибка локального OCR. Проверьте подготовку OCR runtime (npm.cmd run ocr:prepare).".into());}
        let result:Vec<String>=serde_json::from_slice(&out.stdout).map_err(|_|"Некорректный ответ OCR")?;
        if result.len()!=images.len(){return Err("OCR вернул неполный ответ".into());}Ok(result)
    };
    let result=tokio::select!{_=token.cancelled()=>Err("Отменено".into()),r=tokio::time::timeout(Duration::from_secs(600),work)=>r.unwrap_or_else(|_|Err("Превышено время OCR".into()))};
    state.0.lock().map_err(|_|"Lock error")?.remove(&id);result
}
