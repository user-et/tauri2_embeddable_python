#!/usr/bin/env python3
"""Create clean Tauri resources and enforce release license/cache checks."""
import shutil
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / ".package-resources"
NAMES = ("python-runtime", "python-deps", "python-src", "THIRD_PARTY_NOTICES")

def verify(root: Path) -> None:
    cached = [path for path in root.rglob("*") if path.suffix.lower() == ".pyc" or "__pycache__" in path.parts]
    if cached: raise RuntimeError("Python cache files entered release resources: " + ", ".join(map(str, cached)))
    required = [root / "THIRD_PARTY_NOTICES" / name for name in ("Project-LICENSE.txt", "Rust-THIRD_PARTY.txt", "CPython-LICENSE.txt")]
    missing = [str(path) for path in required if not path.is_file()]
    if missing: raise RuntimeError("Release licenses are missing: " + ", ".join(missing))
    print(f"Release resources clean: {sum(1 for path in root.rglob('*') if path.is_file())} files, licenses present, no .pyc/__pycache__")

def prepare() -> None:
    if STAGING.exists(): shutil.rmtree(STAGING)
    for name in NAMES:
        built = ROOT / "src-tauri/target/release" / name
        if built.exists(): shutil.rmtree(built)
        shutil.copytree(ROOT / name, STAGING / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for source, target in ((ROOT / "LICENSE", "Project-LICENSE.txt"),
                           (ROOT / "legal/Rust-THIRD_PARTY.txt", "Rust-THIRD_PARTY.txt")):
        if not source.is_file(): raise RuntimeError(f"Required release license is missing: {source.relative_to(ROOT)}")
        shutil.copy2(source, STAGING / "THIRD_PARTY_NOTICES" / target)
    verify(STAGING)

if __name__ == "__main__":
    prepare() if len(sys.argv) == 1 else verify(Path(sys.argv[1]))
