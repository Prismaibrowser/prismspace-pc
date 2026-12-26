# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Optional setup utility for installing LAYA (`laya==0.6.0`, Apache-2.0) and
downloading a local checkpoint outside `.desktop-python` so default desktop
installers (`.exe`, `.deb`, `.rpm`) remain small and LAYA-free.

Usage:
    python scripts/setup-typed-decision.py [--checkpoint convaiinnovations/laya-typed-decisions]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECISION_VENV = ROOT / ".typed-decision-venv"
CKPT_ROOT = ROOT / ".typed-decision-checkpoints"
DEFAULT_CHECKPOINT = "convaiinnovations/laya-typed-decisions"


def _find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "uv"
    return str(candidate) if candidate.is_file() else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Install isolated optional LAYA runtime & local checkpoint.")
    parser.add_argument("--checkpoint", default=DEFAULT_CHECKPOINT)
    parser.add_argument("--skip-checkpoint", action="store_true")
    args = parser.parse_args()

    uv = _find_uv()
    py_exe = sys.executable

    if not DECISION_VENV.exists():
        print(f"Creating isolated optional environment at {DECISION_VENV}...")
        if uv:
            subprocess.run([uv, "venv", "--seed", "--python", "3.11", str(DECISION_VENV)], check=True)
        else:
            subprocess.run([py_exe, "-m", "venv", str(DECISION_VENV)], check=True)

    venv_py = (
        DECISION_VENV / "Scripts" / "python.exe"
        if sys.platform == "win32"
        else DECISION_VENV / "bin" / "python"
    )

    print("Installing CPU-only PyTorch runtime...")
    if uv:
        subprocess.run(
            [
                uv, "pip", "install", "--python", str(venv_py),
                "--index-url", "https://download.pytorch.org/whl/cpu",
                "torch>=2.0.0",
            ],
            check=True,
        )
        print("Installing backend + optional LAYA dependencies...")
        subprocess.run(
            [
                uv, "pip", "install", "--python", str(venv_py),
                "--index-url", "https://download.pytorch.org/whl/cpu",
                "--extra-index-url", "https://pypi.org/simple",
                "--index-strategy", "unsafe-best-match",
                "-r", str(ROOT / "backend" / "requirements.txt"),
                "-r", str(ROOT / "backend" / "requirements-typed-decision.txt"),
            ],
            check=True,
        )
    else:
        subprocess.run(
            [
                str(venv_py), "-m", "pip", "install",
                "--index-url", "https://download.pytorch.org/whl/cpu",
                "torch>=2.0.0",
            ],
            check=True,
        )
        print("Installing backend + optional LAYA dependencies...")
        subprocess.run(
            [
                str(venv_py), "-m", "pip", "install",
                "-r", str(ROOT / "backend" / "requirements.txt"),
                "-r", str(ROOT / "backend" / "requirements-typed-decision.txt"),
            ],
            check=True,
        )

    if args.skip_checkpoint:
        print("Skipped checkpoint download (--skip-checkpoint).")
        return 0

    CKPT_ROOT.mkdir(parents=True, exist_ok=True)
    slug = args.checkpoint.split("/")[-1].replace("laya-", "") or "typed-decisions"
    dest = CKPT_ROOT / slug
    print(f"Downloading {args.checkpoint} into {dest} ...")
    code = (
        "from huggingface_hub import snapshot_download; "
        f"path = snapshot_download(repo_id={args.checkpoint!r}, local_dir={str(dest)!r}); "
        "print('Downloaded checkpoint to:', path)"
    )
    subprocess.run([str(venv_py), "-c", code], check=True)
    print(f"\nReady! Set `laya_checkpoint_path` to: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
