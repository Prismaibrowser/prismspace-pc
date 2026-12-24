# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Per-user GitHub OAuth store for PrismSpace Hive Bridge.
- One GitHub OAuth App (yours), many users (their GitHub repos/issues/code).
- Tokens encrypted with FERNET_KEY, persisted in backend/user_tokens.db
- Handles login URL, code exchange, status, disconnect.
"""
from __future__ import annotations

import os
import sqlite3
import time
import urllib.parse
from pathlib import Path

import httpx
from cryptography.fernet import Fernet, InvalidToken
from oauth_state import consume_state, create_state
from runtime_paths import data_dir

DB_PATH = data_dir() / "user_tokens.db"

SCOPES = "repo read:user user:email"
AUTH_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"
DEVICE_CODE_URL = "https://github.com/login/device/code"


def _fernet() -> Fernet:
    key = os.environ.get("FERNET_KEY", "").strip()
    if not key:
        raise RuntimeError("FERNET_KEY not set in backend/.env")
    return Fernet(key.encode())


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(str(DB_PATH))
    con.execute(
        """CREATE TABLE IF NOT EXISTS github_tokens(
          user_id TEXT PRIMARY KEY, login TEXT,
          access_enc TEXT, updated_at INTEGER)"""
    )
    return con


def enc(v: str) -> str:
    return _fernet().encrypt(v.encode()).decode()


def dec(v: str) -> str:
    try:
        return _fernet().decrypt(v.encode()).decode()
    except InvalidToken:
        raise RuntimeError("FERNET_KEY mismatch — cannot decrypt stored GitHub token")


def _github_client_id() -> str:
    return (
        os.environ.get("PRISM_GITHUB_OAUTH_CLIENT_ID")
        or os.environ.get("GITHUB_CLIENT_ID")
        or ""
    ).strip()


def _github_client_secret() -> str:
    return (
        os.environ.get("PRISM_GITHUB_OAUTH_CLIENT_SECRET")
        or os.environ.get("GITHUB_CLIENT_SECRET")
        or ""
    ).strip()


def _github_redirect_uri() -> str:
    return (
        os.environ.get("PRISM_GITHUB_OAUTH_REDIRECT_URI")
        or os.environ.get("GITHUB_REDIRECT_URI")
        or ""
    ).strip()


def build_login_url() -> str:
    cid = _github_client_id()
    redir = _github_redirect_uri()
    if not cid or not redir:
        raise RuntimeError("PRISM_GITHUB_OAUTH_CLIENT_ID / PRISM_GITHUB_OAUTH_REDIRECT_URI not set in backend/.env")
    state = create_state(DB_PATH, "github")
    q = urllib.parse.urlencode({
        "client_id": cid,
        "redirect_uri": redir,
        "scope": SCOPES,
        "state": state,
    })
    return f"{AUTH_URL}?{q}"


def exchange_code(code: str, state: str) -> dict:
    """Exchange OAuth code -> fetch GitHub login -> store encrypted token."""
    if not consume_state(DB_PATH, "github", state):
        raise RuntimeError("OAuth state is invalid, expired, or already used")
    r = httpx.post(
        TOKEN_URL,
        headers={"Accept": "application/json"},
        data={
            "client_id": _github_client_id(),
            "client_secret": _github_client_secret(),
            "code": code,
            "redirect_uri": _github_redirect_uri(),
        },
        timeout=20.0,
    )
    data = r.json()
    access = data.get("access_token", "")
    if r.status_code != 200 or not access:
        raise RuntimeError(f"GitHub token exchange failed: {data}")

    u = httpx.get(
        USER_URL,
        headers={
            "Authorization": f"Bearer {access}",
            "Accept": "application/vnd.github+json",
        },
        timeout=15.0,
    ).json()
    user_id = str(u.get("id", "")).strip()
    login = str(u.get("login", "")).strip()
    if not user_id:
        raise RuntimeError(f"GitHub user lookup failed: {u}")

    return _store_access_token(access, u)


def _store_access_token(access: str, user: dict) -> dict:
    user_id = str(user.get("id", "")).strip()
    login = str(user.get("login", "")).strip()
    if not user_id:
        raise RuntimeError("GitHub user lookup failed")

    con = _db()
    try:
        con.execute(
            "INSERT OR REPLACE INTO github_tokens VALUES(?,?,?,?)",
            (user_id, login, enc(access), int(time.time())),
        )
        con.commit()
    finally:
        con.close()
    return {"user_id": user_id, "login": login}


def begin_device_flow() -> dict:
    client_id = _github_client_id()
    if not client_id:
        raise RuntimeError("PRISM_GITHUB_OAUTH_CLIENT_ID is not configured")
    response = httpx.post(
        DEVICE_CODE_URL,
        headers={"Accept": "application/json"},
        data={"client_id": client_id, "scope": SCOPES},
        timeout=20.0,
    )
    data = response.json()
    if response.status_code != 200 or not data.get("device_code"):
        raise RuntimeError("GitHub device authorization could not be started")
    return {
        "device_code": data["device_code"],
        "user_code": data["user_code"],
        "verification_uri": data["verification_uri"],
        "interval": int(data.get("interval", 5)),
        "expires_in": int(data.get("expires_in", 900)),
    }


def poll_device_flow(device_code: str) -> dict:
    client_id = _github_client_id()
    if not client_id or not device_code:
        raise RuntimeError("Invalid GitHub device authorization session")
    response = httpx.post(
        TOKEN_URL,
        headers={"Accept": "application/json"},
        data={
            "client_id": client_id,
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
        timeout=20.0,
    )
    data = response.json()
    access = data.get("access_token", "")
    if access:
        user_response = httpx.get(
            USER_URL,
            headers={"Authorization": f"Bearer {access}", "Accept": "application/vnd.github+json"},
            timeout=15.0,
        )
        user_response.raise_for_status()
        return {"pending": False, **_store_access_token(access, user_response.json())}
    error = data.get("error", "")
    if error in {"authorization_pending", "slow_down"}:
        return {"pending": True, "slow_down": error == "slow_down"}
    if error == "expired_token":
        raise RuntimeError("GitHub device code expired; start the connection again")
    if error == "access_denied":
        raise RuntimeError("GitHub access was denied")
    raise RuntimeError("GitHub device authorization failed")


def get_valid_access_token(user_id: str) -> str | None:
    """Return decrypted GitHub OAuth access token for user_id, or None if not connected."""
    if not user_id:
        return None
    con = _db()
    try:
        row = con.execute(
            "SELECT access_enc FROM github_tokens WHERE user_id=?",
            (str(user_id),),
        ).fetchone()
    finally:
        con.close()
    if not row:
        return None
    return dec(row[0])


def get_status(user_id: str) -> dict:
    con = _db()
    try:
        row = con.execute(
            "SELECT login FROM github_tokens WHERE user_id=?",
            (str(user_id),),
        ).fetchone()
    finally:
        con.close()
    if not row:
        return {"connected": False}
    return {"connected": True, "login": row[0]}


def disconnect(user_id: str) -> None:
    con = _db()
    try:
        con.execute("DELETE FROM github_tokens WHERE user_id=?", (str(user_id),))
        con.commit()
    finally:
        con.close()
