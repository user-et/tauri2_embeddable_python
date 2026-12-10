const { invoke } = window.__TAURI__.core, { listen } = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const ui = Object.fromEntries([
  "state-pill", "state-label", "start-button", "stop-button", "fit-button", "cancel-button", "python-version", "numpy-version",
  "process-id", "points-input", "progress", "progress-label", "progress-value", "rmse", "coefficients", "fit-line", "plot-placeholder", "log",
].map((id) => [id.replace(/-(\w)/g, (_, c) => c.toUpperCase()), $(id)]));
let snapshot = { phase: "stopped" }, activeFitId = null;
function log(source, message) {
  const time = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  ui.log.textContent = `${ui.log.textContent}\n[${time}] [${source}] ${message}`.split("\n").slice(-160).join("\n");
  ui.log.scrollTop = ui.log.scrollHeight;
}
function renderState(next) {
  snapshot = next;
  ui.statePill.dataset.state = next.phase; ui.stateLabel.textContent = next.phase.toUpperCase();
  if (["stopped", "failed"].includes(next.phase)) ui.processId.textContent = "—";
  ui.startButton.disabled = ["starting", "busy", "stopping"].includes(next.phase);
  ui.stopButton.disabled = ["stopped", "stopping"].includes(next.phase);
  ui.fitButton.disabled = next.phase !== "ready";
  ui.cancelButton.disabled = next.phase !== "busy" || !activeFitId;
  ui.pointsInput.disabled = next.phase === "busy";
  if (next.phase === "failed" && next.lastError) log("rust", next.lastError);
  if (["stopped", "failed", "starting"].includes(next.phase)) activeFitId = null;
}
function progress(completed, total) {
  const percent = total ? Math.round(completed / total * 100) : 0;
  ui.progress.value = percent; ui.progressValue.textContent = `${percent}%`;
  ui.progressLabel.textContent = `拟合进度 ${completed} / ${total}`;
}
function plot(sample) {
  if (!sample?.x?.length || sample.x.length !== sample.y.length) return;
  const [xMin, xMax, yMin, yMax] = [Math.min(...sample.x), Math.max(...sample.x), Math.min(...sample.y), Math.max(...sample.y)];
  const [xr, yr] = [xMax - xMin || 1, yMax - yMin || 1];
  ui.fitLine.setAttribute("points", sample.x.map((x, i) => {
    const px = 12 + (x - xMin) / xr * 576, py = 168 - (sample.y[i] - yMin) / yr * 156;
    return `${px.toFixed(1)},${py.toFixed(1)}`;
  }).join(" "));
  ui.plotPlaceholder.hidden = true;
}
async function call(command, args) { try { return await invoke(command, args); } catch (error) { log("invoke", String(error)); } }
async function start() { await call("python_start"); }
const FIT_STEPS = 30;
async function fit() {
  progress(0, FIT_STEPS); ui.progressLabel.textContent = "任务已提交";
  ui.rmse.textContent = ui.coefficients.textContent = "—";
  activeFitId = await call("python_fit", { payload: { points: Number(ui.pointsInput.value), steps: FIT_STEPS, step_ms: 100 } });
  if (activeFitId) { log("rust", `fit accepted: ${activeFitId}`); renderState({ ...snapshot, phase: "busy" }); }
}
async function cancel() { const id = activeFitId; if (!id) return; if (await call("python_cancel", { targetRequestId: id }) !== undefined) log("rust", `cancel sent: ${id}`); }
function finish(id) { if (id === activeFitId) activeFitId = null; }
function validResult(p) {
  const numbers = (value) => Array.isArray(value) && value.length > 0 && value.every(Number.isFinite);
  return Number.isFinite(p?.rmse) && numbers(p?.coefficients) && numbers(p?.sample?.x) && numbers(p?.sample?.y) && p.sample.x.length === p.sample.y.length;
}
function message({ type, request_id: id, payload }) {
  if (type === "ready") {
    ui.pythonVersion.textContent = payload.python; ui.numpyVersion.textContent = payload.numpy; ui.processId.textContent = payload.pid;
    ui.progressLabel.textContent = "Python ready，可以开始拟合";
    log("python", `ready · Python ${payload.python} · NumPy ${payload.numpy}`);
  } else if (type === "progress") { progress(payload.completed, payload.total);
  } else if (type === "result") {
    if (!validResult(payload)) { log("error", `Malformed result · ${id}`); finish(id); return; }
    ui.rmse.textContent = payload.rmse.toFixed(5);
    ui.coefficients.textContent = `[${payload.coefficients.map((n) => n.toFixed(3)).join(", ")}]`;
    ui.coefficients.title = payload.coefficients.join(", "); plot(payload.sample);
    ui.progressLabel.textContent = "拟合完成"; log("python", `result · ${id}`); finish(id);
  } else if (type === "cancelled") {
    ui.progressLabel.textContent = "任务已取消（协作式）"; log("python", `cancelled · ${id}`); finish(id);
  } else if (type === "error") {
    log("error", `${payload.code}: ${payload.message}`); finish(id);
  }
}
async function init() {
  await listen("python://state", (event) => renderState(event.payload));
  await listen("python://message", (event) => message(event.payload));
  await listen("python://stderr", (event) => log("stderr", event.payload.trimEnd()));
  await start();
}
ui.startButton.onclick = start; ui.stopButton.onclick = () => call("python_shutdown");
ui.fitButton.onclick = fit; ui.cancelButton.onclick = cancel;
$("clear-button").onclick = () => { ui.log.textContent = "[ui] 日志已清空"; };
init().catch((error) => log("fatal", String(error)));
