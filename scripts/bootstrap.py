#!/usr/bin/env python3
"""Generate the private runtime from pinned, hash-verified artifacts."""
import argparse, hashlib, json, re, shutil, sys, urllib.request, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
LOCK = json.loads((ROOT / "scripts/python-lock.json").read_text(encoding="utf-8"))
CACHE, STAGING = ROOT / ".cache/bootstrap", ROOT / ".bootstrap-staging"
NAMES = ("python-runtime", "python-deps", "THIRD_PARTY_NOTICES")

def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""): digest.update(chunk)
    return digest.hexdigest()

def download(name: str, url: str, expected: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / name
    if target.exists() and sha256(target) == expected: print(f"cached  {name}"); return target
    temporary = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "tauri-python-mvp-bootstrap"})
    print(f"download {url}")
    with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as output:
        shutil.copyfileobj(response, output)
    actual = sha256(temporary)
    if actual != expected:
        temporary.unlink(missing_ok=True); raise RuntimeError(f"SHA-256 mismatch for {name}: expected {expected}, got {actual}")
    temporary.replace(target)
    return target

def extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True); root = destination.resolve()
    with zipfile.ZipFile(archive) as zipped:
        for member in zipped.infolist():
            if not (destination / member.filename).resolve().is_relative_to(root):
                raise RuntimeError(f"Unsafe ZIP member: {member.filename}")
        for member in zipped.infolist():
            path = Path(member.filename)
            if "__pycache__" not in path.parts and path.suffix.lower() != ".pyc": zipped.extract(member, destination)

def dist_info(wheel: dict) -> str:
    name = re.sub(r"[-_.]+", "_", wheel["name"])
    return f"{name}-{wheel['version']}.dist-info"

def copy_notices(runtime: Path, deps: Path, notices: Path) -> None:
    notices.mkdir()
    source = runtime / "LICENSE.txt"
    if not source.is_file(): raise RuntimeError("CPython LICENSE.txt is missing")
    shutil.copy2(source, notices / "CPython-LICENSE.txt")
    for info in deps.glob("*.dist-info"):
        files = [p for p in info.rglob("*") if p.is_file() and p.name.upper().startswith(("LICENSE", "COPYING", "NOTICE"))]
        if not files: raise RuntimeError(f"No license or notice files found in {info.name}")
        for path in files:
            target = notices / f"{info.name}-{path.relative_to(info)}"
            target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(path, target)

def check() -> None:
    runtime = ROOT / "python-runtime"
    required = [runtime / "python.exe", runtime / LOCK["runtime"]["stdlib_zip"],
                runtime / LOCK["runtime"]["pth_file"], ROOT / "python-src/main.py"]
    required += [ROOT / "python-deps" / dist_info(w) for w in LOCK["wheels"]]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing: raise RuntimeError("Bootstrap output is incomplete: " + ", ".join(missing))
    print("Bootstrap output is complete.")

def publish() -> None:
    backup = STAGING / ".previous"; backup.mkdir()
    existing = {name for name in NAMES if (ROOT / name).exists()}
    try:
        for name in NAMES:
            destination = ROOT / name
            if destination.exists(): shutil.move(destination, backup / name)
            shutil.move(STAGING / name, destination)
    except Exception:
        for name in NAMES:
            destination, saved = ROOT / name, backup / name
            if saved.exists():
                if destination.exists(): shutil.rmtree(destination)
                shutil.move(saved, destination)
            elif name not in existing and destination.exists(): shutil.rmtree(destination)
        raise
    shutil.rmtree(STAGING)

def bootstrap() -> None:
    if sys.platform != "win32": raise RuntimeError("This MVP currently supports Windows x64 only.")
    if STAGING.exists(): shutil.rmtree(STAGING)
    runtime, deps = STAGING / "python-runtime", STAGING / "python-deps"
    deps.mkdir(parents=True); item = LOCK["runtime"]
    extract(download(Path(item["url"]).name, item["url"], item["sha256"]), runtime)
    if not (runtime / "python.exe").is_file() or not (runtime / item["stdlib_zip"]).is_file():
        raise RuntimeError("The downloaded embeddable runtime is incomplete.")
    (runtime / item["pth_file"]).write_text(f"{item['stdlib_zip']}\n.\n..\\python-deps\n..\\python-src\nimport site\n", encoding="utf-8")
    for wheel in LOCK["wheels"]: extract(download(wheel["filename"], wheel["url"], wheel["sha256"]), deps)
    copy_notices(runtime, deps, STAGING / "THIRD_PARTY_NOTICES")
    publish()
    print(f"Ready: CPython {item['version']} + {len(LOCK['wheels'])} wheel(s)")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true"); args = parser.parse_args()
    try: check() if args.check else bootstrap()
    except Exception as error:
        print(f"bootstrap: {error}", file=sys.stderr); raise SystemExit(1) from error
