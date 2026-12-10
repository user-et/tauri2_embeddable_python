mod codec;
mod worker;

use serde_json::{Map, Value};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use tauri::{Manager, RunEvent, State};
use worker::WorkerHandle;

#[tauri::command]
fn python_start(worker: State<'_, WorkerHandle>) -> Result<(), String> {
    worker.start()
}

#[tauri::command]
fn python_fit(payload: Map<String, Value>, worker: State<'_, WorkerHandle>) -> Result<String, String> {
    worker.fit(payload)
}

#[tauri::command]
fn python_cancel(target_request_id: String, worker: State<'_, WorkerHandle>) -> Result<(), String> {
    worker.cancel(target_request_id)
}

#[tauri::command]
async fn python_shutdown(worker: State<'_, WorkerHandle>) -> Result<(), String> {
    worker.shutdown().await;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let clean_exit = Arc::new(AtomicBool::new(false));
    let exit_flag = clean_exit.clone();
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .setup(|app| {
            app.manage(WorkerHandle::spawn(app.handle().clone()));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![python_start, python_fit, python_cancel, python_shutdown])
        .build(tauri::generate_context!())
        .expect("error while building the Tauri application")
        .run(move |app, event| {
            if let RunEvent::ExitRequested { code, api, .. } = event {
                if exit_flag.swap(true, Ordering::SeqCst) {
                    return;
                }
                api.prevent_exit();
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    app.state::<WorkerHandle>().shutdown().await;
                    app.exit(code.unwrap_or(0));
                });
            }
        });
}
