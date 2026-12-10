# Tauri v2 + Embeddable Python

[中文说明](README.zh-CN.md) · [中文架构与修改导览](architecture-guide.html)

A working Windows x64 MVP: Tauri v2 controls an independent, official CPython embeddable runtime. No PyInstaller, system Python, or local HTTP server.

## Architecture

Runtime, binary wheels, and application sources stay separate and inspectable. Unlike PyInstaller onefile there is no temporary self-extraction step, but startup and antivirus behavior still depend on imports, disk I/O, scanning, and signing.

The directory strategy is inspired by [PyStand](https://github.com/skywind3000/PyStand); Tauri/Rust replaces its C++ launcher as host. This is not a PyStand fork and does not call Python's C API in Rust.

```text
PyStand:  C++ launcher → python3.dll / Py_Main → entry script

WebView UI ↔ invoke / events ↔ Rust process supervisor
                                   ↔ length-prefixed JSON over stdin/stdout
                              independent python.exe
```

A Python crash does not terminate the UI, but the child is not a security sandbox. Updates and hot-updatable Python sources are out of scope.

## Layout and runtime

`src/` is the WebView UI; `src-tauri/src/` contains commands, codec, and supervision; `python-src/` contains RPC and fitting code. Bootstrap generates `python-runtime/` (CPython 3.12.10), `python-deps/` (NumPy 2.2.6), and third-party notices. Locks and tests live in `scripts/` and `tests/`.

Generated `python312._pth` configures the stdlib ZIP, runtime, `python-deps`, and `python-src`; no `PYTHONHOME` or `PYTHONPATH` is needed. `python-deps/` is a private import root with a site-packages-like role, not the standard `Lib/site-packages` layout or a system pip environment. Interpreter, DLLs, stdlib, wheel ABI, and architecture must match.

## Run and build

Prerequisites: Windows x64, Rust stable/MSVC, Node.js with pnpm, WebView2, and Python 3.10+ for bootstrap and integration tests only.

```bash
pnpm install
pnpm python:bootstrap
pnpm dev
pnpm build                 # NSIS installer
```

Bootstrap checks the pinned URLs and SHA-256 values in `scripts/python-lock.json`, rejects unsafe ZIP paths, rolls back ordinary replacement failures, and creates runtime, dependencies, and third-party notices. Builds copy a clean `.package-resources/` staging directory without Python caches into Tauri's resource directory. Treat installed resources as immutable; write user data to an app-data directory instead.

## Protocol and lifecycle

Frames are `[4-byte little-endian length][UTF-8 JSON]`, limited to 1 MiB. Messages contain `v`, `request_id`, `type`, and `payload`. Binary stdout is reserved for flushed frames; stderr carries logs and tracebacks. Rust handles partial and coalesced input incrementally.

One worker supports `ready`, `fit`, `progress`, `result`, `error`, `cancel`, and `shutdown`, with one active fit. Cancellation is cooperative and cannot interrupt a blocking native NumPy call. Exit requests shutdown, then kills the process tree after a timeout. The frontend has no shell-spawn permission.

## Verification and limits

```bash
pnpm test:python
pnpm test:integration
pnpm test:resources
cargo test --manifest-path src-tauri/Cargo.toml --locked
cargo clippy --manifest-path src-tauri/Cargo.toml --all-targets --locked -- -D warnings
```

Tests cover Unicode, strict finite-number JSON, partial/coalesced and malformed frames, concurrent writes, fitting, cancellation, oversized requests, bootstrap rollback, and cache/license-free release resources. Rust tests launch real embedded Python and cover crash detection, restart, stale-generation isolation, and shutdown; the Python integration test uses a spaced Chinese path. Windows CI checks formatting, Clippy, built resources, installer hashes, and the NSIS build. Installed-app UI automation and clean-machine testing remain release checks.

Not included: automatic updates, multiple workers/job queues, macOS/Linux packaging, or sandboxing untrusted Python. Project, Rust/Tauri, CPython, and NumPy licenses are packaged. After changing `Cargo.lock`, install `cargo-about` with its `cli` feature and run `pnpm licenses:rust`. NSIS installers are unsigned unless a signing certificate is configured; publish the generated SHA-256 and sign production releases.
