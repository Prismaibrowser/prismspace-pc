# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Encrypted user integration secrets using the OS-protected desktop key."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

from runtime_paths import data_dir

DATABASE = data_dir() / "secure_settings.db"


def _fernet():
    from cryptography.fernet import Fernet

    key = os.environ.get("FERNET_KEY", "").strip()
    if not key:
        raise RuntimeError("Secure credential storage is unavailable. Enable the OS credential store and restart PrismSpace.")
    return Fernet(key.encode())


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(str(DATABASE), timeout=10.0)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS user_secrets (key TEXT PRIMARY KEY, value_enc TEXT NOT NULL)"
    )
    return connection


def set_secret(key: str, value: str) -> None:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", key):
        raise ValueError("Invalid environment variable name")
    encrypted = _fernet().encrypt(value.encode()).decode()
    connection = _connect()
    try:
        connection.execute(
            "INSERT INTO user_secrets(key, value_enc) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value_enc=excluded.value_enc",
            (key, encrypted),
        )
        connection.commit()
    finally:
        connection.close()


def delete_secret(key: str) -> None:
    connection = _connect()
    try:
        connection.execute("DELETE FROM user_secrets WHERE key=?", (key,))
        connection.commit()
    finally:
        connection.close()


def load_secrets() -> dict[str, str]:
    if not DATABASE.is_file():
        return {}
    fernet = _fernet()
    connection = _connect()
    try:
        rows = connection.execute("SELECT key, value_enc FROM user_secrets").fetchall()
    finally:
        connection.close()
    result = {}
    for key, value in rows:
        result[key] = fernet.decrypt(value.encode()).decode()
    return result


def import_env_file(path: Path) -> int:
    if not path.is_file():
        return 0
    parsed: dict[str, str] = {}
    with path.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().upper()
            value = value.strip().strip("\"'")
            if re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", key) and value:
                parsed[key] = value
    for key, value in parsed.items():
        set_secret(key, value)
    return len(parsed)
