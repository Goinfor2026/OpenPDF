from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _bundled_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", _runtime_root())).resolve()
    return _runtime_root()


def _ensure_runtime_configs(runtime_root: Path) -> None:
    source_root = _bundled_root() / "configs"
    target_root = runtime_root / "configs"
    if not source_root.exists():
        return
    target_root.mkdir(parents=True, exist_ok=True)
    for source in source_root.rglob("*"):
        if source.is_dir():
            continue
        relative = source.relative_to(source_root)
        target = target_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(source, target)


def _ensure_runtime_dirs(root: Path) -> None:
    for rel_path in (
        "runs/journal/inbox",
        "runs/journal/outputs",
        "runs/conference/inbox",
        "runs/conference/outputs",
        "runs/degree/inbox",
        "runs/degree/outputs",
        "runs/award/inbox",
        "runs/award/outputs",
        "runs/passport/inbox",
        "runs/passport/outputs",
        "runs/patent/inbox",
        "runs/patent/outputs",
        "runs/project/inbox",
        "runs/project/outputs",
        "runs/work_cert/inbox",
        "runs/work_cert/outputs",
        "runs/workspace",
    ):
        (root / rel_path).mkdir(parents=True, exist_ok=True)


def main() -> None:
    root = _runtime_root()
    _ensure_runtime_configs(root)
    os.chdir(root)
    _ensure_runtime_dirs(root)
    src = root / "src"
    if not getattr(sys, "frozen", False) and str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from openpdf.tk_ui import run

    run()


if __name__ == "__main__":
    main()
