# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Per-user Google Workspace OAuth store for PrismSpace Hive Bridge.
- One Google OAuth client (yours), many users (their Gmail, Drive, Docs, Sheets, Calendar).
- Tokens encrypted with FERNET_KEY, persisted in backend/user_tokens.db
- Handles login URL, code exchange, auto-refresh, status, disconnect.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sqlite3
import time
import urllib.parse
from pathlib import Path

import httpx
from cryptography.fernet import Fernet, InvalidToken
from oauth_state import consume_state_record, create_state
from runtime_paths import data_dir

DB_PATH = data_dir() / "user_tokens.db"

SCOPES = " ".join([
    "openid",
    "email",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/calendar",
])
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


def _fernet() -> Fernet:
    key = os.environ.get("FERNET_KEY", "").strip()
    if not key:
        raise RuntimeError("FERNET_KEY not set in backend/.env")
    return Fernet(key.encode())


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(str(DB_PATH))
    con.execute(
        """CREATE TABLE IF NOT EXISTS user_tokens(
          user_id TEXT PRIMARY KEY, email TEXT,
          access_enc TEXT, refresh_enc TEXT, expiry INTEGER)"""
    )
    return con


def enc(v: str) -> str:
    return _fernet().encrypt(v.encode()).decode()


def dec(v: str) -> str:
    try:
        return _fernet().decrypt(v.encode()).decode()
    except InvalidToken:
        raise RuntimeError("FERNET_KEY mismatch — cannot decrypt stored token")


def build_login_url() -> str:
    cid = os.environ.get("GOOGLE_CLIENT_ID", "")
    redir = os.environ.get("GOOGLE_REDIRECT_URI", "")
    if not cid or not redir:
        raise RuntimeError("GOOGLE_CLIENT_ID / GOOGLE_REDIRECT_URI not set")
    desktop_mode = os.environ.get("PRISM_DESKTOP_MODE") == "1"
    verifier = secrets.token_urlsafe(64) if desktop_mode else None
    state = create_state(DB_PATH, "google", verifier)
    params = {
        "client_id": cid, "redirect_uri": redir, "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent",
        "state": state,
    }
    if verifier:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"
    q = urllib.parse.urlencode(params)
    return f"{AUTH_URL}?{q}"


def exchange_code(code: str, state: str) -> dict:
    """Exchange OAuth code -> verify -> store. Returns {user_id, email}."""
    state_record = consume_state_record(DB_PATH, "google", state)
    if state_record is None:
        raise RuntimeError("OAuth state is invalid, expired, or already used")
    token_request = {
        "code": code,
        "client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
        "redirect_uri": os.environ.get("GOOGLE_REDIRECT_URI", ""),
        "grant_type": "authorization_code",
    }
    if state_record["verifier"]:
        token_request["code_verifier"] = state_record["verifier"]
    if os.environ.get("PRISM_DESKTOP_MODE") != "1":
        token_request["client_secret"] = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    r = httpx.post(TOKEN_URL, data=token_request, timeout=20.0)
    data = r.json()
    if r.status_code != 200 or "access_token" not in data:
        raise RuntimeError(f"Token exchange failed: {data}")
    access, refresh, expires_in = data["access_token"], data.get("refresh_token", ""), data.get("expires_in", 3600)
    u = httpx.get(USERINFO_URL, headers={"Authorization": f"Bearer {access}"}, timeout=15.0).json()
    user_id, email = u.get("id", ""), u.get("email", "")
    if not user_id:
        raise RuntimeError(f"Userinfo failed: {u}")
    con = _db()
    try:
        cur = con.execute("SELECT refresh_enc FROM user_tokens WHERE user_id=?", (user_id,))
        row = cur.fetchone()
        # Keep old refresh token if Google didn't return a new one
        if not refresh and row:
            refresh_enc = row[0]
        else:
            refresh_enc = enc(refresh) if refresh else (row[0] if row else "")
        con.execute(
            "INSERT OR REPLACE INTO user_tokens VALUES(?,?,?,?,?)",
            (user_id, email, enc(access), refresh_enc, int(time.time()) + int(expires_in)),
        )
        con.commit()
    finally:
        con.close()
    return {"user_id": user_id, "email": email}


def get_valid_access_token(user_id: str) -> str | None:
    """Return fresh access token, auto-refreshing if expired. None if not connected."""
    if not user_id:
        return None
    con = _db()
    try:
        row = con.execute(
            "SELECT access_enc, refresh_enc, expiry FROM user_tokens WHERE user_id=?", (user_id,)
        ).fetchone()
    finally:
        con.close()
    if not row:
        return None
    access = dec(row[0])
    if int(row[2] or 0) - 60 > time.time():
        return access
    # Refresh
    try:
        refresh = dec(row[1]) if row[1] else ""
    except RuntimeError:
        return None
    if not refresh:
        return access  # no refresh token; use as-is until it 401s
    r = httpx.post(TOKEN_URL, data={
        "refresh_token": refresh,
        "client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
        "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        "grant_type": "refresh_token",
    }, timeout=20.0)
    data = r.json()
    if r.status_code != 200 or "access_token" not in data:
        return None
    new_access, expiry = data["access_token"], int(time.time()) + int(data.get("expires_in", 3600))
    con = _db()
    try:
        con.execute("UPDATE user_tokens SET access_enc=?, expiry=? WHERE user_id=?",
                    (enc(new_access), expiry, user_id))
        con.commit()
    finally:
        con.close()
    return new_access


def get_status(user_id: str) -> dict:
    con = _db()
    try:
        row = con.execute(
            "SELECT email, expiry FROM user_tokens WHERE user_id=?", (user_id,)
        ).fetchone()
    finally:
        con.close()
    if not row:
        return {"connected": False}
    return {"connected": True, "email": row[0], "expired": int(row[1] or 0) < time.time()}


def disconnect(user_id: str) -> None:
    con = _db()
    try:
        con.execute("DELETE FROM user_tokens WHERE user_id=?", (user_id,))
        con.commit()
    finally:
        con.close()
