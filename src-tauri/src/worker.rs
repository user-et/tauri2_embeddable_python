use crate::codec::{Envelope, FrameDecoder};
use serde::Serialize;
use serde_json::{Map, Value};
use std::{
    path::PathBuf,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex, MutexGuard,
    },
    time::Duration,
};
#[cfg(not(debug_assertions))]
use tauri::Manager;
use tauri::{AppHandle, Emitter, Runtime};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};
use tokio::sync::{mpsc, watch};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(30);
const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(4);
static IDS: AtomicU64 = AtomicU64::new(1);

#[derive(Debug, Clone, Copy, Default, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum WorkerPhase {
    #[default]
    Stopped,
    Starting,
    Ready,
    Busy,
    Stopping,
    Failed,
}

#[derive(Debug, Clone, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkerSnapshot {
    pub phase: WorkerPhase,
    pub last_error: Option<String>,
}

#[derive(Default)]
struct State {
    child: Option<CommandChild>,
    snapshot: WorkerSnapshot,
    active: Option<String>,
    generation: u64,
}

struct Inner<R: Runtime> {
    app: AppHandle<R>,
    state: Mutex<State>,
    exits: watch::Sender<u64>,
}

#[derive(Clone)]
pub struct WorkerHandle<R: Runtime = tauri::Wry>(Arc<Inner<R>>);

impl<R: Runtime> WorkerHandle<R> {
    pub fn spawn(app: AppHandle<R>) -> Self {
        Self(Arc::new(Inner { app, state: Mutex::new(State::default()), exits: watch::channel(0).0 }))
    }

    pub fn start(&self) -> Result<(), String> {
        let mut state = lock(&self.0.state);
        if state.child.is_some() {
            emit_state(&self.0, &state);
            return Ok(());
        }
        let (runtime, python, script) = python_paths(&self.0.app)?;
        let (events, child) =
            self.0.app.shell().command(python).arg("-B").arg(script).current_dir(runtime).set_raw_out(true).set_process_group(true).kill_on_drop(true).spawn().map_err(|e| e.to_string())?;
        state.snapshot = WorkerSnapshot { phase: WorkerPhase::Starting, last_error: None };
        state.child = Some(child);
        state.generation += 1;
        let generation = state.generation;
        emit_state(&self.0, &state);
        drop(state);
        let inner = self.0.clone();
        tauri::async_runtime::spawn(read_events(inner, generation, events));
        let inner = self.0.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(STARTUP_TIMEOUT).await;
            stop(&inner, generation, Some("Python did not become ready within 30 seconds".into()), Some(WorkerPhase::Starting));
        });
        Ok(())
    }

    pub fn fit(&self, payload: Map<String, Value>) -> Result<String, String> {
        let id = format!("fit-{}", IDS.fetch_add(1, Ordering::Relaxed));
        let bytes = Envelope::new("fit", Some(id.clone()), payload).encode()?;
        let mut state = lock(&self.0.state);
        if state.snapshot.phase != WorkerPhase::Ready {
            return Err(format!("Python is not ready (state: {:?})", state.snapshot.phase));
        }
        state.snapshot.phase = WorkerPhase::Busy;
        state.active = Some(id.clone());
        emit_state(&self.0, &state);
        drop(state);
        self.write_bytes(&bytes)?;
        Ok(id)
    }

    pub fn cancel(&self, target: String) -> Result<(), String> {
        {
            let state = lock(&self.0.state);
            if state.snapshot.phase != WorkerPhase::Busy || state.active.as_deref() != Some(&target) {
                return Err("The requested fitting job is not active".into());
            }
        }
        let id = Some(format!("cancel-{}", IDS.fetch_add(1, Ordering::Relaxed)));
        let payload = Map::from_iter([("target_request_id".into(), Value::String(target))]);
        self.write(Envelope::new("cancel", id, payload))
    }

    pub async fn shutdown(&self) {
        let mut exits = self.0.exits.subscribe();
        let generation = {
            let mut state = lock(&self.0.state);
            if state.child.is_none() {
                state.snapshot.phase = WorkerPhase::Stopped;
                emit_state(&self.0, &state);
                return;
            }
            state.snapshot.phase = WorkerPhase::Stopping;
            state.active = None;
            emit_state(&self.0, &state);
            state.generation
        };
        let id = Some(format!("shutdown-{}", IDS.fetch_add(1, Ordering::Relaxed)));
        let _ = self.write(Envelope::new("shutdown", id, Map::new()));
        if tokio::time::timeout(SHUTDOWN_TIMEOUT, exits.changed()).await.is_err() {
            stop(&self.0, generation, Some("Python was killed after the shutdown timeout".into()), Some(WorkerPhase::Stopping));
        }
    }

    fn write(&self, message: Envelope) -> Result<(), String> {
        self.write_bytes(&message.encode()?)
    }

    fn write_bytes(&self, bytes: &[u8]) -> Result<(), String> {
        let (result, generation) = {
            let mut state = lock(&self.0.state);
            let generation = state.generation;
            let result = state.child.as_mut().ok_or_else(|| "Python is unavailable".to_string()).and_then(|child| child.write(bytes).map_err(|e| e.to_string()));
            (result, generation)
        };
        if let Err(error) = &result {
            stop(&self.0, generation, Some(error.clone()), None);
        }
        result
    }
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|e| e.into_inner())
}

fn emit_state<R: Runtime>(inner: &Inner<R>, state: &State) {
    let _ = inner.app.emit("python://state", state.snapshot.clone());
}

fn python_paths<R: Runtime>(_app: &AppHandle<R>) -> Result<(PathBuf, PathBuf, PathBuf), String> {
    #[cfg(debug_assertions)]
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf();
    #[cfg(not(debug_assertions))]
    let root = _app.path().resource_dir().map_err(|e| e.to_string())?;
    let runtime = root.join("python-runtime");
    let python = runtime.join("python.exe");
    let script = root.join("python-src/main.py");
    if !python.is_file() || !script.is_file() {
        return Err(format!("Python resources missing under {}. Run pnpm python:bootstrap.", root.display()));
    }
    Ok((runtime, python, script))
}

async fn read_events<R: Runtime>(inner: Arc<Inner<R>>, generation: u64, mut events: mpsc::Receiver<CommandEvent>) {
    let mut decoder = FrameDecoder::default();
    while let Some(event) = events.recv().await {
        if lock(&inner.state).generation != generation {
            return;
        }
        match event {
            CommandEvent::Stdout(bytes) => match decoder.push(&bytes) {
                Ok(messages) => messages.into_iter().for_each(|m| on_message(&inner, generation, m)),
                Err(error) => {
                    stop(&inner, generation, Some(error), None);
                    return;
                }
            },
            CommandEvent::Stderr(bytes) => {
                let state = lock(&inner.state);
                if state.generation != generation {
                    return;
                }
                let text = String::from_utf8_lossy(&bytes).chars().take(8192).collect::<String>();
                let _ = inner.app.emit("python://stderr", text);
            }
            CommandEvent::Terminated(payload) => {
                let phase = lock(&inner.state).snapshot.phase;
                let expected = matches!(phase, WorkerPhase::Stopping | WorkerPhase::Stopped | WorkerPhase::Failed);
                stop(&inner, generation, (!expected).then(|| format!("Python exited: {:?}", payload.code)), None);
                return;
            }
            CommandEvent::Error(error) => {
                stop(&inner, generation, Some(error), None);
                return;
            }
            _ => {}
        }
    }
    stop(&inner, generation, Some("Python event stream closed unexpectedly".into()), None);
}

fn on_message<R: Runtime>(inner: &Inner<R>, generation: u64, message: Envelope) {
    let mut state = lock(&inner.state);
    if state.generation != generation || state.child.is_none() {
        return;
    }
    match message.kind.as_str() {
        "ready" => {
            let s = &mut state.snapshot;
            if s.phase == WorkerPhase::Starting {
                s.phase = WorkerPhase::Ready;
                s.last_error = None;
            }
        }
        "result" | "error" | "cancelled" if state.snapshot.phase == WorkerPhase::Busy && state.active == message.request_id => {
            state.snapshot.phase = WorkerPhase::Ready;
            state.active = None;
        }
        _ => {}
    }
    emit_state(inner, &state);
    let _ = inner.app.emit("python://message", message);
}

fn stop<R: Runtime>(inner: &Inner<R>, generation: u64, error: Option<String>, expected: Option<WorkerPhase>) {
    let mut state = lock(&inner.state);
    if state.generation != generation || state.child.is_none() || expected.is_some_and(|phase| state.snapshot.phase != phase) {
        return;
    }
    let stopped = matches!(state.snapshot.phase, WorkerPhase::Stopping | WorkerPhase::Stopped);
    if let Some(child) = state.child.take() {
        let _ = child.kill();
    }
    state.snapshot.phase = if stopped { WorkerPhase::Stopped } else { WorkerPhase::Failed };
    if let Some(message) = &error {
        state.snapshot.last_error = Some(message.clone());
    }
    state.active = None;
    emit_state(inner, &state);
    if let Some(message) = error {
        let _ = inner.app.emit("python://message", Envelope::error(None, "worker_stopped", &message));
    }
    drop(state);
    inner.exits.send_modify(|count| *count += 1);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::codec::MAX_FRAME_SIZE;
    use tauri::{
        test::{mock_builder, mock_context, noop_assets, MockRuntime},
        App,
    };

    fn fixture() -> (App<MockRuntime>, WorkerHandle<MockRuntime>) {
        let app = mock_builder().plugin(tauri_plugin_shell::init()).build(mock_context(noop_assets())).unwrap();
        let worker = WorkerHandle::spawn(app.handle().clone());
        (app, worker)
    }

    async fn wait_phase(worker: &WorkerHandle<MockRuntime>, expected: WorkerPhase) {
        tokio::time::timeout(Duration::from_secs(10), async {
            loop {
                let snapshot = lock(&worker.0.state).snapshot.clone();
                if snapshot.phase == expected {
                    return;
                }
                if snapshot.phase == WorkerPhase::Failed && expected != WorkerPhase::Failed {
                    panic!("Worker failed while waiting for {expected:?}: {snapshot:?}");
                }
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .unwrap();
    }

    #[tokio::test]
    async fn lifecycle_rejects_oversize_and_supports_cancel() {
        let (_app, worker) = fixture();
        worker.start().unwrap();
        wait_phase(&worker, WorkerPhase::Ready).await;
        let oversized = Map::from_iter([("blob".into(), Value::String("x".repeat(MAX_FRAME_SIZE)))]);
        assert!(worker.fit(oversized).unwrap_err().contains("outgoing frame size"));
        assert_eq!(lock(&worker.0.state).snapshot.phase, WorkerPhase::Ready);
        let long_job = Map::from_iter([("steps".into(), 100.into()), ("step_ms".into(), 20.into())]);
        let id = worker.fit(long_job).unwrap();
        worker.cancel(id).unwrap();
        wait_phase(&worker, WorkerPhase::Ready).await;
        let short_job = Map::from_iter([("steps".into(), 1.into()), ("step_ms".into(), 0.into())]);
        worker.fit(short_job).unwrap();
        wait_phase(&worker, WorkerPhase::Ready).await;
        assert!(lock(&worker.0.state).active.is_none());
        worker.shutdown().await;
        assert_eq!(lock(&worker.0.state).snapshot.phase, WorkerPhase::Stopped);
    }

    #[tokio::test]
    async fn crash_and_stale_generation_are_supervised() {
        let (_app, worker) = fixture();
        worker.start().unwrap();
        wait_phase(&worker, WorkerPhase::Ready).await;
        let (old_generation, pid) = {
            let state = lock(&worker.0.state);
            (state.generation, state.child.as_ref().unwrap().pid())
        };
        let status = std::process::Command::new("taskkill").arg("/PID").arg(pid.to_string()).args(["/T", "/F"]).output().unwrap().status;
        assert!(status.success());
        wait_phase(&worker, WorkerPhase::Failed).await;
        worker.start().unwrap();
        let generation = lock(&worker.0.state).generation;
        stop(&worker.0, old_generation, Some("stale event".into()), None);
        {
            let state = lock(&worker.0.state);
            assert_eq!(state.generation, generation);
            assert!(state.child.is_some());
            assert_ne!(state.snapshot.phase, WorkerPhase::Failed);
        }
        wait_phase(&worker, WorkerPhase::Ready).await;
        worker.shutdown().await;
    }
}
