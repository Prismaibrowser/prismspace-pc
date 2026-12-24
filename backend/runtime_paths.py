"""Resolve persistent and bundled PrismSpace paths across web and desktop runs."""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def data_dir() -> Path:
    """Return the writable per-user runtime directory, or legacy dev location."""
    configured = os.environ.get("PRISM_DATA_DIR", "").strip()
    path = Path(configured).expanduser() if configured else BACKEND_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def resource_dir() -> Path:
    """Return bundled read-only resources, with the repository as dev fallback."""
    configured = os.environ.get("PRISM_RESOURCE_DIR", "").strip()
    return Path(configured).expanduser() if configured else BACKEND_DIR.parent
