# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Non-destructive importer for databases from the pre-desktop backend."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

DATABASES = (
    "user_tokens.db",
    ".swarm_checkpoints.db",
    ".swarm_runs.db",
    ".orpo_memory.db",
    "hive_runs.db",
    "prismspace.db",
)


class MigrationError(ValueError):
    pass


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _open_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=15.0)


def _backup_existing(path: Path) -> Path:
    backup = path.with_name(f"{path.name}.pre-desktop-{time.time_ns()}.bak")
    if backup.exists():
        raise MigrationError(f"A migration backup already exists at {backup.name}.")
    source = sqlite3.connect(str(path), timeout=15.0)
    destination = sqlite3.connect(str(backup))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return backup


def _fernet_pair(old_key: str | None, new_key: str | None):
    if not old_key or not new_key:
        raise MigrationError(
            "The legacy token database needs its previous FERNET_KEY. Enter that key in the import dialog to migrate OAuth tokens."
        )
    try:
        from cryptography.fernet import Fernet

        return Fernet(old_key.encode()), Fernet(new_key.encode())
    except Exception as exc:
        raise MigrationError("The previous FERNET_KEY is invalid.") from exc


def _import_token_table(source: sqlite3.Connection, target: sqlite3.Connection, table: str, old_key: str | None, new_key: str | None) -> int:
    quoted = _identifier(table)
    source_columns = [row[1] for row in source.execute(f"PRAGMA legacy.table_info({quoted})")]
    target_columns = [row[1] for row in target.execute(f"PRAGMA main.table_info({quoted})")]
    common = [column for column in source_columns if column in target_columns]
    encrypted = [column for column in ("access_enc", "refresh_enc") if column in common]
    if not encrypted:
        return 0
    rows = source.execute(f"SELECT {', '.join(_identifier(c) for c in common)} FROM legacy.{quoted}").fetchall()
    if not rows:
        return 0
    needs_decryption = any(row[common.index(column)] for row in rows for column in encrypted)
    old_fernet, new_fernet = _fernet_pair(old_key, new_key) if needs_decryption else (None, None)
    inserted = 0
    placeholders = ",".join("?" for _ in common)
    insert = f"INSERT OR IGNORE INTO main.{quoted} ({', '.join(_identifier(c) for c in common)}) VALUES ({placeholders})"
    for row in rows:
        values = list(row)
        for column in encrypted:
            index = common.index(column)
            if values[index] and old_fernet and new_fernet:
                try:
                    values[index] = new_fernet.encrypt(old_fernet.decrypt(str(values[index]).encode())).decode()
                except Exception as exc:
                    raise MigrationError("A legacy OAuth token could not be decrypted. Check the previous FERNET_KEY.") from exc
        cursor = target.execute(insert, values)
        inserted += max(0, cursor.rowcount)
    return inserted


def import_database(source_path: Path, target_path: Path, old_key: str | None = None, new_key: str | None = None) -> dict[str, object]:
    source_path = source_path.resolve()
    target_path = target_path.resolve()
    if source_path == target_path:
        raise MigrationError("The selected database is already the active PrismSpace database.")
    if not source_path.is_file():
        raise MigrationError(f"Legacy database not found: {source_path.name}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    existed = target_path.exists()
    backup = _backup_existing(target_path) if existed else None
    target = sqlite3.connect(str(target_path), timeout=30.0)
    try:
        source_check = _open_readonly(source_path)
        try:
            check = source_check.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                raise MigrationError(f"Legacy database {source_path.name} failed SQLite integrity validation.")
        finally:
            source_check.close()

        target.execute("ATTACH DATABASE ? AS legacy", (str(source_path),))
        target.execute("BEGIN IMMEDIATE")
        copied = 0
        for name, create_sql in target.execute(
            "SELECT name, sql FROM legacy.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall():
            if name in {"oauth_state", "oauth_results"}:
                continue
            quoted = _identifier(name)
            exists = target.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()
            if not exists:
                if not create_sql:
                    continue
                target.execute(create_sql)
            if name in {"user_tokens", "github_tokens"}:
                copied += _import_token_table(target, target, name, old_key, new_key)
                continue

            source_columns = [row[1] for row in target.execute(f"PRAGMA legacy.table_info({quoted})")]
            target_columns = [row[1] for row in target.execute(f"PRAGMA main.table_info({quoted})")]
            common = [column for column in source_columns if column in target_columns]
            if not common:
                continue
            columns = ", ".join(_identifier(column) for column in common)
            before = target.total_changes
            target.execute(
                f"INSERT OR IGNORE INTO main.{quoted} ({columns}) SELECT {columns} FROM legacy.{quoted}"
            )
            copied += target.total_changes - before
        target.commit()
        integrity = target.execute("PRAGMA quick_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise MigrationError(f"Imported database {target_path.name} failed SQLite integrity validation.")
        return {"database": source_path.name, "rowsImported": copied, "backup": backup.name if backup else None}
    except Exception:
        target.rollback()
        if not existed:
            target.close()
            try:
                target_path.unlink()
            except OSError:
                pass
        raise
    finally:
        try:
            target.execute("DETACH DATABASE legacy")
        except sqlite3.Error:
            pass
        target.close()


def import_legacy_directory(source_root: Path, destination_root: Path, old_key: str | None = None, new_key: str | None = None) -> list[dict[str, object]]:
    source_root = source_root.expanduser().resolve()
    if (source_root / "backend").is_dir():
        source_root = source_root / "backend"
    if not source_root.is_dir():
        raise MigrationError("Select the old PrismSpace backend folder or project folder.")
    results = []
    for filename in DATABASES:
        source = source_root / filename
        if source.is_file():
            results.append(import_database(source, destination_root / filename, old_key, new_key))
    if not results:
        raise MigrationError("No supported PrismSpace SQLite databases were found in that folder.")
    return results
