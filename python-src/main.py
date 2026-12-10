"""Persistent worker; binary stdout is reserved for protocol frames."""
import os, platform, sys, threading, traceback
from typing import Any
binary_stdout = sys.stdout.buffer
sys.stdout = open(os.devnull, "w", encoding="utf-8")  # Imports and print() must not corrupt RPC.
import numpy as np
from demo_fit import FitCancelled, run_fit
from protocol import ProtocolError, ThreadSafeWriter, read_frame

class Worker:
    def __init__(self) -> None:
        if sys.stderr is not None:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        self.writer = ThreadSafeWriter(binary_stdout)
        self.cancelled = threading.Event()
        self.job: threading.Thread | None = None
        self.fit_id: str | None = None
    def error(self, request_id: str | None, code: str, message: str) -> None:
        self.writer.send("error", request_id, {"code": code, "message": message[:4096]})
    def start_fit(self, request_id: str, payload: dict[str, Any]) -> None:
        if self.job is not None and self.job.is_alive():
            self.error(request_id, "busy", "A fitting job is already running")
            return
        self.cancelled = threading.Event()
        self.fit_id = request_id
        self.job = threading.Thread(target=self.work, args=(request_id, payload), daemon=True)
        self.job.start()
    def work(self, request_id: str, payload: dict[str, Any]) -> None:
        try:
            result = run_fit(
                payload, self.cancelled,
                lambda done, total: self.writer.send("progress", request_id, {"completed": done, "total": total}),
            )
            self.writer.send("result", request_id, result)
        except FitCancelled:
            self.writer.send("cancelled", request_id, {})
        except ValueError as error:
            self.error(request_id, "invalid_request", str(error))
        except Exception as error:
            traceback.print_exc()
            self.error(request_id, "fit_failed", str(error))
    def cancel(self, request_id: str, payload: dict[str, Any]) -> None:
        target = payload.get("target_request_id")
        if self.job is None or not self.job.is_alive() or target != self.fit_id:
            self.error(request_id, "not_active", "The requested fitting job is not active")
        else:
            self.cancelled.set()
    def run(self) -> int:
        self.writer.send("ready", None, {
            "python": platform.python_version(), "numpy": np.__version__, "protocol": 1, "pid": os.getpid(),
        })
        try:
            while True:
                message = read_frame(sys.stdin.buffer)
                kind, request_id, payload = message.get("type"), message.get("request_id"), message.get("payload", {})
                if message.get("v") != 1 or not isinstance(kind, str) or not isinstance(request_id, str):
                    raise ProtocolError("v, type and request_id are invalid")
                if not isinstance(payload, dict):
                    raise ProtocolError("payload must be an object")
                if kind == "shutdown":
                    break
                if kind == "fit":
                    self.start_fit(request_id, payload)
                elif kind == "cancel":
                    self.cancel(request_id, payload)
                else:
                    self.error(request_id, "unknown_type", f"Unknown request type: {kind}")
        except EOFError:
            pass
        except ProtocolError as error:
            print(f"protocol error: {error}", file=sys.stderr)
            self.error(None, "protocol_error", str(error))
            return 2
        except Exception:
            traceback.print_exc()
            return 3
        finally:
            self.cancelled.set()
            if self.job is not None and self.job.is_alive():
                self.job.join(timeout=2)
        return 0

if __name__ == "__main__": raise SystemExit(Worker().run())
