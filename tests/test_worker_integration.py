"""Black-box smoke test for the real embeddable python.exe worker."""
import queue, subprocess, sys, tempfile, threading
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python-src"))
from protocol import read_frame, write_frame
sys.path.insert(0, str(ROOT / "scripts"))
import bootstrap

def test_bootstrap_rollback() -> None:
    assert bootstrap.dist_info({"name": "my-package.name", "version": "1.0"}) == "my_package_name-1.0.dist-info"
    original_root, original_staging, original_move = bootstrap.ROOT, bootstrap.STAGING, bootstrap.shutil.move
    with tempfile.TemporaryDirectory(prefix=".bootstrap-test ", dir=ROOT) as temporary:
        root = Path(temporary); bootstrap.ROOT, bootstrap.STAGING = root, root / "staging"
        for name in bootstrap.NAMES:
            (root / name).mkdir(); (root / name / "old").write_text("old")
            (bootstrap.STAGING / name).mkdir(parents=True); (bootstrap.STAGING / name / "new").write_text("new")
        def fail_on_deps(source, destination):
            if Path(source) == bootstrap.STAGING / "python-deps": raise RuntimeError("simulated move failure")
            return original_move(source, destination)
        bootstrap.shutil.move = fail_on_deps
        try:
            try: bootstrap.publish()
            except RuntimeError as error: assert str(error) == "simulated move failure"
            else: raise AssertionError("publish should fail")
        finally:
            bootstrap.ROOT, bootstrap.STAGING, bootstrap.shutil.move = original_root, original_staging, original_move
        assert all((root / name / "old").is_file() and not (root / name / "new").exists() for name in bootstrap.NAMES)
    print("bootstrap rollback and dist-info normalization: OK")

class WorkerProcess:
    def __init__(self, root: Path):
        self.stderr = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [str(root / "python-runtime/python.exe"), str(root / "python-src/main.py")],
            cwd=root / "python-runtime", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.stderr, creationflags=subprocess.CREATE_NO_WINDOW)
        self.messages = queue.Queue()
        self.reader = threading.Thread(target=self.read_messages, daemon=True); self.reader.start()
    def read_messages(self) -> None:
        try:
            while True: self.messages.put(read_frame(self.process.stdout))
        except (EOFError, ValueError) as error: self.messages.put(error)
    def send(self, kind: str, request_id: str, payload: dict | None = None) -> None:
        write_frame(self.process.stdin, {"v": 1, "request_id": request_id, "type": kind, "payload": payload or {}})
    def receive(self, kind: str, request_id: str | None = None) -> dict:
        while True:
            message = self.messages.get(timeout=15)
            if isinstance(message, Exception): raise AssertionError(f"Worker stream ended waiting for {kind}: {message}")
            if message["type"] == kind and (request_id is None or message.get("request_id") == request_id): return message
    def close(self) -> None:
        try:
            self.send("shutdown", "shutdown-test")
            assert self.process.wait(timeout=8) == 0
            self.reader.join(timeout=2); self.stderr.seek(0)
            assert not (errors := self.stderr.read().decode(errors="replace")), errors
        finally:
            if self.process.poll() is None: self.process.kill(); self.process.wait(timeout=5)
            self.stderr.close()

def main() -> None:
    test_bootstrap_rollback()
    with tempfile.TemporaryDirectory(prefix=".worker 路径 ", dir=ROOT) as temporary:
        root = Path(temporary)
        for name in ("python-runtime", "python-deps", "python-src"):
            subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(root / name), str(ROOT / name)],
                           check=True, capture_output=True)
        worker = WorkerProcess(root)
        try:
            ready = worker.receive("ready")
            assert ready["payload"]["python"] == "3.12.10" and ready["payload"]["numpy"] == "2.2.6"
            worker.send("fit", "fit-success", {"points": 40, "steps": 5, "step_ms": 0})
            result = worker.receive("result", "fit-success")
            assert abs(result["payload"]["coefficients"][0] - 0.8) < 0.03
            worker.send("fit", "fit-cancel", {"steps": 100, "step_ms": 100}); worker.receive("progress")
            worker.send("cancel", "cancel-test", {"target_request_id": "fit-cancel"})
            worker.receive("cancelled", "fit-cancel")
        finally: worker.close()
        print("ready, fit/result, cancel, shutdown: OK")

if __name__ == "__main__": main()
