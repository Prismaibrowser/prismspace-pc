"""One-time, short-lived OAuth state storage shared by provider modules."""

from __future__ import annotations

import secrets
import json
import sqlite3
import time
from pathlib import Path

STATE_TTL_SECONDS = 600


def _connect(database: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(database), timeout=10.0)
    con.execute(
        """CREATE TABLE IF NOT EXISTS oauth_states(
          provider TEXT NOT NULL,
          state TEXT NOT NULL,
          expires_at INTEGER NOT NULL,
          PRIMARY KEY(provider, state))"""
    )
    columns = {row[1] for row in con.execute("PRAGMA table_info(oauth_states)")}
    if "verifier" not in columns:
        con.execute("ALTER TABLE oauth_states ADD COLUMN verifier TEXT")
    con.execute(
        """CREATE TABLE IF NOT EXISTS oauth_results(
          provider TEXT NOT NULL,
          state TEXT NOT NULL,
          payload TEXT NOT NULL,
          expires_at INTEGER NOT NULL,
          PRIMARY KEY(provider, state))"""
    )
    return con


def create_state(database: Path, provider: str, verifier: str | None = None) -> str:
    state = secrets.token_urlsafe(32)
    now = int(time.time())
    con = _connect(database)
    try:
        con.execute("DELETE FROM oauth_states WHERE expires_at < ?", (now,))
        con.execute(
            "INSERT INTO oauth_states(provider, state, expires_at, verifier) VALUES(?,?,?,?)",
            (provider, state, now + STATE_TTL_SECONDS, verifier),
        )
        con.commit()
    finally:
        con.close()
    return state


def consume_state(database: Path, provider: str, state: str) -> bool:
    return consume_state_record(database, provider, state) is not None


def consume_state_record(database: Path, provider: str, state: str) -> dict | None:
    if not state:
        return None
    now = int(time.time())
    con = _connect(database)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM oauth_states WHERE expires_at < ?", (now,))
        row = con.execute(
            "SELECT verifier FROM oauth_states WHERE provider=? AND state=? AND expires_at>=?",
            (provider, state, now),
        ).fetchone()
        if row is None:
            con.commit()
            return None
        con.execute("DELETE FROM oauth_states WHERE provider=? AND state=?", (provider, state))
        con.commit()
        return {"verifier": row[0]}
    finally:
        con.close()


def store_result(database: Path, provider: str, state: str, payload: dict) -> None:
    now = int(time.time())
    con = _connect(database)
    try:
        con.execute("DELETE FROM oauth_results WHERE expires_at < ?", (now,))
        con.execute(
            "INSERT OR REPLACE INTO oauth_results(provider, state, payload, expires_at) VALUES(?,?,?,?)",
            (provider, state, json.dumps(payload), now + 300),
        )
        con.commit()
    finally:
        con.close()


def consume_result(database: Path, provider: str, state: str) -> dict | None:
    if not state:
        return None
    now = int(time.time())
    con = _connect(database)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM oauth_results WHERE expires_at < ?", (now,))
        row = con.execute(
            "SELECT payload FROM oauth_results WHERE provider=? AND state=? AND expires_at>=?",
            (provider, state, now),
        ).fetchone()
        if row is None:
            con.commit()
            return None
        con.execute("DELETE FROM oauth_results WHERE provider=? AND state=?", (provider, state))
        con.commit()
        return json.loads(row[0])
    finally:
        con.close()
