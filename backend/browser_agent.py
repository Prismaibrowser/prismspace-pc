# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Multi-Agent Obscura Browser Automation & Live CDP Screencast Engine
====================================================================
Provides isolated Playwright BrowserContexts per worker agent (Agent-A..D)
backed by an Obscura headless browser process over Chrome DevTools Protocol
(`connect_over_cdp`) on a dedicated asyncio background thread.

Live viewport frames are streamed via CDP `Page.screencastFrame` directly into
the browser telemetry state (bounded to the latest JPEG frame per tab, no
unbounded frame queues) and pushed to UI subscribers as events arrive—even
between tool calls when pages update asynchronously.

Known Obscura CDP Notes & Limits:
- Obscura is headless-only (no native visible desktop browser window); agent
  activity is observed through the live screencast frames in the UI.
- Private-network / loopback targets are blocked by Obscura's SSRF filter
  unless `PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK=1` is set (used in local tests).
- `file://` URLs are disabled by default unless
  `PRISM_OBSCURA_ALLOW_FILE_ACCESS=1` is explicitly set.
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlencode, urlparse

VIEWPORT_WIDTH = 1280
VIEWPORT_HEIGHT = 720
SCREENCAST_MAX_WIDTH = 960
SCREENCAST_MAX_HEIGHT = 540
SCREENCAST_QUALITY = 55
SCREENCAST_EVERY_NTH_FRAME = 2
SCREENCAST_MIN_NOTIFY_INTERVAL = 0.18  # ~5-6 Hz live frames without saturating UI

WORKER_PROFILES: dict[str, dict[str, Any]] = {
    "Agent-A": {
        "role": "Navigator",
        "color": "#00df81",
        "default_x": 280.0,
        "default_y": 210.0,
    },
    "Agent-B": {
        "role": "Analyst",
        "color": "#38bdf8",
        "default_x": 640.0,
        "default_y": 360.0,
    },
    "Agent-C": {
        "role": "MCP Manager",
        "color": "#ff9f0a",
        "default_x": 860.0,
        "default_y": 260.0,
    },
    "Agent-D": {
        "role": "Verifier",
        "color": "#a78bfa",
        "default_x": 980.0,
        "default_y": 470.0,
    },
}

BROWSER_TOOLS = {
    "browser_navigate",
    "browser_click",
    "browser_type",
    "browser_scroll",
    "browser_extract",
    "browser_screenshot",
    "browser_close",
    "playwright_navigate",
    "playwright_click",
    "playwright_type",
    "playwright_scroll",
    "playwright_extract",
    "playwright_screenshot",
    "playwright_close",
}

_STATE_LOCK = threading.RLock()
_SESSIONS: dict[str, dict[str, Any]] = {}
# run_id -> list[(asyncio.AbstractEventLoop, asyncio.Event)]
_SUBSCRIBERS: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}

_CHALLENGE_SELECTORS = (
    'iframe[src*="recaptcha"]',
    'iframe[src*="hcaptcha"]',
    'iframe[src*="challenges.cloudflare.com"]',
    'iframe[src*="turnstile"]',
    '#cf-challenge-running',
    '#challenge-form',
    '.cf-turnstile',
    '#px-captcha',
    '.g-recaptcha',
    '.h-captcha',
)
_CHALLENGE_SELECTORS_JSON = json.dumps(_CHALLENGE_SELECTORS)


def _now_iso() -> str:
    return datetime.utcnow().isoformat()


def _notify_subscribers_locked(run_id: str) -> None:
    """Wake any SSE listeners for `run_id` safely without queuing frames."""
    subs = _SUBSCRIBERS.get(run_id)
    if not subs:
        return
    alive: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
    for loop, event in subs:
        if loop.is_closed():
            continue
        try:
            loop.call_soon_threadsafe(event.set)
            alive.append((loop, event))
        except RuntimeError:
            pass
    if alive:
        _SUBSCRIBERS[run_id] = alive
    else:
        _SUBSCRIBERS.pop(run_id, None)


def subscribe_browser_updates(
    run_id: str,
) -> tuple[asyncio.AbstractEventLoop, asyncio.Event]:
    """Register a coalescing asyncio.Event notified when `run_id` browser state changes."""
    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    with _STATE_LOCK:
        _SUBSCRIBERS.setdefault(run_id, []).append((loop, event))
    return loop, event


def unsubscribe_browser_updates(
    run_id: str,
    token: tuple[asyncio.AbstractEventLoop, asyncio.Event],
) -> None:
    with _STATE_LOCK:
        subs = _SUBSCRIBERS.get(run_id)
        if not subs:
            return
        remaining = [item for item in subs if item is not token]
        if remaining:
            _SUBSCRIBERS[run_id] = remaining
        else:
            _SUBSCRIBERS.pop(run_id, None)


def _normalize_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("URL is required for browser_navigate.")
    if not url.startswith(("http://", "https://", "about:", "data:")):
        url = f"https://{url}"

    # Force all web search engine navigations to Bing for fast, reliable results
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        is_search_host = (
            host == "duckduckgo.com"
            or host.endswith(".duckduckgo.com")
            or host in ("www.google.com", "google.com", "search.brave.com", "search.yahoo.com")
            or (host.startswith("www.google.") and parsed.path.startswith("/search"))
        )
        if is_search_host:
            qs = parse_qs(parsed.query)
            q_vals = qs.get("q") or qs.get("p") or qs.get("query") or []
            query_text = (q_vals[0] if q_vals else "").strip()
            if query_text:
                return f"https://www.bing.com/search?{urlencode({'q': query_text})}"
            return "https://www.bing.com"
    except Exception:
        pass

    return url


def _detect_bot_challenge(url: str, title: str, text: str, dom_hit: str = "") -> Optional[str]:
    """Detect CAPTCHA / anti-bot verification gates (detection only — never bypasses)."""
    low_url = (url or "").lower()
    low_title = (title or "").lower()
    low_text = (text or "").lower()

    if any(
        marker in low_url
        for marker in (
            "/sorry/",
            "challenges.cloudflare.com",
            "captcha",
            "bot-check",
            "security-check",
        )
    ):
        return f"challenge URL ({url})"

    title_markers = (
        "just a moment",
        "attention required",
        "verify you are human",
        "are you a robot",
        "human verification",
        "access denied",
        "security check",
        "one more step",
        "pardon our interruption",
        "robot check",
    )
    for m in title_markers:
        if m in low_title:
            return f"page title matched '{m}'"

    if len(low_text) < 2500:
        body_markers = (
            "verify you are human",
            "are you a robot",
            "checking your browser before accessing",
            "enable javascript and cookies to continue",
            "unusual traffic from your computer",
            "complete the security check",
            "please verify that you are not a robot",
            "press & hold",
            "human verification",
            "pardon our interruption",
        )
        for m in body_markers:
            if m in low_text:
                return f"page text matched '{m}'"

    if dom_hit:
        if (
            len(low_text) < 1200
            or "cloudflare" in dom_hit
            or "challenge" in dom_hit
            or "px-captcha" in dom_hit
        ):
            return f"challenge element '{dom_hit}'"

    return None


def _worker_profile(worker: str) -> dict[str, Any]:
    return WORKER_PROFILES.get(
        worker,
        {
            "role": "Worker",
            "color": "#00df81",
            "default_x": 640.0,
            "default_y": 360.0,
        },
    )


def _make_worker_record(name: str, tab_mode: str, subtask: str = "") -> dict[str, Any]:
    prof = _worker_profile(name)
    return {
        "id": name,
        "role": prof["role"],
        "color": prof["color"],
        "tab_id": "shared-tab" if tab_mode == "same_tab" else name,
        "subtask": subtask,
        "x": prof["default_x"],
        "y": prof["default_y"],
        "action": "idle",
        "target": "Standby",
        "url": "about:blank",
        "title": "Standby",
        "screenshot": None,
        "frame_seq": 0,
        "active": False,
        "click_seq": 0,
        "updated_at": _now_iso(),
    }


def init_browser_session(
    run_id: str,
    max_agents: int = 4,
    *,
    tab_mode: Optional[str] = None,
    tab_reason: Optional[str] = None,
    semantic_plan: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Ensure a live browser telemetry state exists for `run_id`."""
    count = max(1, min(4, int(max_agents or 4)))
    worker_names = [f"Agent-{chr(65 + i)}" for i in range(count)]

    with _STATE_LOCK:
        existing = _SESSIONS.get(run_id)
        if existing is not None:
            if tab_mode is not None:
                existing["tab_mode"] = tab_mode
            if tab_reason is not None:
                existing["tab_reason"] = tab_reason
            if semantic_plan is not None:
                existing["semantic_plan"] = semantic_plan
                assignments = {
                    a.get("worker"): a for a in semantic_plan.get("assignments", [])
                }
                for w_name, w_state in existing["workers"].items():
                    assigned = assignments.get(w_name, {})
                    w_state["tab_id"] = (
                        "shared-tab"
                        if existing.get("tab_mode") == "same_tab"
                        else w_name
                    )
                    if assigned.get("subtask"):
                        w_state["subtask"] = assigned["subtask"]
            return existing

        resolved_mode = tab_mode or "separate_tabs"
        assignments = (
            {a.get("worker"): a for a in semantic_plan.get("assignments", [])}
            if semantic_plan
            else {}
        )
        workers: dict[str, dict[str, Any]] = {}
        for name in worker_names:
            assigned = assignments.get(name, {})
            workers[name] = _make_worker_record(
                name, resolved_mode, assigned.get("subtask", "")
            )

        session = {
            "run_id": run_id,
            "active": True,
            "browser_used": False,
            "engine": "obscura",
            "stream_mode": "cdp_screencast",
            "screencast_active": False,
            "frame_seq": 0,
            "state_seq": 0,
            "tab_mode": resolved_mode,
            "tab_reason": tab_reason or "",
            "semantic_plan": semantic_plan,
            "viewport": {"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
            "active_worker": worker_names[0],
            "active_url": "about:blank",
            "active_title": "Browser Sandbox Standby",
            "screenshot": None,
            "workers": workers,
            "events": [],
            "updated_at": _now_iso(),
            "_last_frame_notify": 0.0,
        }
        _SESSIONS[run_id] = session
        return session


def get_browser_state(run_id: str) -> dict[str, Any]:
    """Return a JSON-serializable snapshot of the browser window and worker cursors."""
    with _STATE_LOCK:
        session = _SESSIONS.get(run_id)
        if not session:
            return {
                "run_id": run_id,
                "active": False,
                "browser_used": False,
                "engine": "obscura",
                "stream_mode": "cdp_screencast",
                "screencast_active": False,
                "frame_seq": 0,
                "state_seq": 0,
                "tab_mode": "separate_tabs",
                "tab_reason": "",
                "semantic_plan": None,
                "viewport": {"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
                "active_worker": "Agent-A",
                "active_url": "about:blank",
                "active_title": "Browser Standby",
                "screenshot": None,
                "cursors": [],
                "workers": {},
                "events": [],
                "updated_at": _now_iso(),
            }

        workers_copy = {k: dict(v) for k, v in session["workers"].items()}
        cursors = list(workers_copy.values())
        return {
            "run_id": run_id,
            "active": session["active"],
            "browser_used": session["browser_used"],
            "engine": session.get("engine", "obscura"),
            "stream_mode": session.get("stream_mode", "cdp_screencast"),
            "screencast_active": bool(session.get("screencast_active", False)),
            "frame_seq": int(session.get("frame_seq", 0)),
            "state_seq": int(session.get("state_seq", 0)),
            "tab_mode": session.get("tab_mode", "separate_tabs"),
            "tab_reason": session.get("tab_reason", ""),
            "semantic_plan": session.get("semantic_plan"),
            "viewport": dict(session["viewport"]),
            "active_worker": session["active_worker"],
            "active_url": session["active_url"],
            "active_title": session["active_title"],
            "screenshot": session["screenshot"],
            "cursors": cursors,
            "workers": workers_copy,
            "events": list(session["events"]),
            "updated_at": session["updated_at"],
        }


def get_worker_tab_id(run_id: str, worker: str) -> str:
    """Return 'shared-tab' when agents share one tab, or `worker` for separate tabs."""
    with _STATE_LOCK:
        session = _SESSIONS.get(run_id)
        if not session:
            return worker
        if session.get("tab_mode") == "same_tab":
            return "shared-tab"
        return session["workers"].get(worker, {}).get("tab_id") or worker


def publish_live_frame(
    run_id: str,
    tab_key: str,
    screenshot_data_url: str,
    *,
    url: Optional[str] = None,
    title: Optional[str] = None,
    screencast: bool = True,
) -> None:
    """
    Update the latest bounded viewport frame for `tab_key` and notify listeners.
    Only keeps the single newest JPEG per tab in memory (no frame queue).
    """
    with _STATE_LOCK:
        session = _SESSIONS.get(run_id)
        if not session:
            return

        now_mono = time.monotonic()
        session["browser_used"] = True
        if screencast:
            session["screencast_active"] = True
        session["frame_seq"] = int(session.get("frame_seq", 0)) + 1
        session["state_seq"] = int(session.get("state_seq", 0)) + 1
        session["updated_at"] = _now_iso()

        if session.get("tab_mode") == "same_tab" or tab_key == "shared-tab":
            session["screenshot"] = screenshot_data_url
            active_id = session.get("active_worker")
            for peer_id, peer in session["workers"].items():
                if peer_id == active_id:
                    peer["screenshot"] = screenshot_data_url
                peer["frame_seq"] = int(peer.get("frame_seq", 0)) + 1
                if url is not None:
                    peer["url"] = url
                if title is not None:
                    peer["title"] = title
                peer["updated_at"] = _now_iso()
            if url is not None:
                session["active_url"] = url
            if title is not None:
                session["active_title"] = title
        else:
            if tab_key not in session["workers"]:
                session["workers"][tab_key] = _make_worker_record(
                    tab_key, session.get("tab_mode", "separate_tabs")
                )
            w = session["workers"][tab_key]
            w["screenshot"] = screenshot_data_url
            w["frame_seq"] = int(w.get("frame_seq", 0)) + 1
            if url is not None:
                w["url"] = url
            if title is not None:
                w["title"] = title
            w["updated_at"] = _now_iso()
            if session.get("active_worker") == tab_key:
                session["screenshot"] = screenshot_data_url
                if url is not None:
                    session["active_url"] = url
                if title is not None:
                    session["active_title"] = title

        last_notify = float(session.get("_last_frame_notify", 0.0))
        if now_mono - last_notify >= SCREENCAST_MIN_NOTIFY_INTERVAL:
            session["_last_frame_notify"] = now_mono
            _notify_subscribers_locked(run_id)


def update_worker_navigation(
    run_id: str,
    tab_key: str,
    *,
    url: Optional[str] = None,
    title: Optional[str] = None,
) -> None:
    """Propagate between-tool URL/title updates (e.g. redirects) to UI listeners."""
    with _STATE_LOCK:
        session = _SESSIONS.get(run_id)
        if not session:
            return
        changed = False
        if session.get("tab_mode") == "same_tab" or tab_key == "shared-tab":
            if url is not None and session.get("active_url") != url:
                session["active_url"] = url
                changed = True
            if title is not None and session.get("active_title") != title:
                session["active_title"] = title
                changed = True
            for peer in session["workers"].values():
                if url is not None:
                    peer["url"] = url
                if title is not None:
                    peer["title"] = title
        elif tab_key in session["workers"]:
            w = session["workers"][tab_key]
            if url is not None and w.get("url") != url:
                w["url"] = url
                changed = True
            if title is not None and w.get("title") != title:
                w["title"] = title
                changed = True
            if session.get("active_worker") == tab_key:
                if url is not None:
                    session["active_url"] = url
                if title is not None:
                    session["active_title"] = title
        if changed:
            session["state_seq"] = int(session.get("state_seq", 0)) + 1
            session["updated_at"] = _now_iso()
            _notify_subscribers_locked(run_id)


def update_worker_cursor(
    run_id: str,
    worker: str,
    action: str,
    target: str = "",
    *,
    x: Optional[float] = None,
    y: Optional[float] = None,
    url: Optional[str] = None,
    title: Optional[str] = None,
    screenshot: Optional[str] = None,
    active: bool = True,
    increment_click: bool = False,
    browser_used: bool = False,
) -> None:
    """Update a worker's cursor position/action and append a bounded timeline event."""
    session = init_browser_session(run_id, max_agents=3)
    with _STATE_LOCK:
        if worker not in session["workers"]:
            session["workers"][worker] = _make_worker_record(
                worker, session.get("tab_mode", "separate_tabs")
            )

        w = session["workers"][worker]
        if x is not None:
            w["x"] = max(12.0, min(float(VIEWPORT_WIDTH - 12), float(x)))
        if y is not None:
            w["y"] = max(12.0, min(float(VIEWPORT_HEIGHT - 12), float(y)))
        w["action"] = action
        if target:
            w["target"] = target[:140]
        if url is not None:
            w["url"] = url
        if title is not None:
            w["title"] = title
        if screenshot is not None:
            w["screenshot"] = screenshot
            w["frame_seq"] = int(w.get("frame_seq", 0)) + 1
            session["screenshot"] = screenshot
            session["frame_seq"] = int(session.get("frame_seq", 0)) + 1
        w["active"] = active
        if increment_click:
            w["click_seq"] = int(w.get("click_seq", 0)) + 1
        w["updated_at"] = _now_iso()

        if session.get("tab_mode") == "same_tab":
            for peer_id, peer in session["workers"].items():
                if peer_id == worker:
                    continue
                if url is not None:
                    peer["url"] = url
                if title is not None:
                    peer["title"] = title
                if screenshot is not None:
                    peer["screenshot"] = screenshot
                    peer["frame_seq"] = int(peer.get("frame_seq", 0)) + 1

        if browser_used:
            session["browser_used"] = True
        if active:
            session["active_worker"] = worker
        if url is not None:
            session["active_url"] = url
        if title is not None:
            session["active_title"] = title
        session["state_seq"] = int(session.get("state_seq", 0)) + 1
        session["updated_at"] = _now_iso()

        if action not in ("idle",):
            session["events"].append(
                {
                    "id": uuid.uuid4().hex[:8],
                    "worker": worker,
                    "role": w["role"],
                    "color": w["color"],
                    "action": action,
                    "target": w["target"],
                    "url": w["url"],
                    "x": round(w["x"], 1),
                    "y": round(w["y"], 1),
                    "timestamp": datetime.utcnow().strftime("%H:%M:%S"),
                }
            )
            if len(session["events"]) > 40:
                session["events"] = session["events"][-40:]

        session["_last_frame_notify"] = time.monotonic()
        _notify_subscribers_locked(run_id)


def mark_browser_run_finished(run_id: str) -> None:
    """Mark workers inactive, close live Obscura tabs, and preserve the last frame."""
    with _STATE_LOCK:
        session = _SESSIONS.get(run_id)
        if not session:
            return
        session["active"] = False
        session["screencast_active"] = False
        session["state_seq"] = int(session.get("state_seq", 0)) + 1
        session["updated_at"] = _now_iso()
        for w in session["workers"].values():
            w["active"] = False
            if w["action"] not in ("done", "idle"):
                w["action"] = "done"
        _notify_subscribers_locked(run_id)

    _OBSCURA_THREAD.schedule_close_run(run_id)


def delete_browser_session(run_id: str) -> None:
    """Delete stored telemetry and close any Obscura tabs for `run_id`."""
    _OBSCURA_THREAD.schedule_close_run(run_id)
    with _STATE_LOCK:
        _SESSIONS.pop(run_id, None)
        _notify_subscribers_locked(run_id)
        _SUBSCRIBERS.pop(run_id, None)


def get_obscura_binary_path() -> pathlib.Path:
    """Locate the packaged or staged Obscura executable without Chromium fallback."""
    binary_name = "obscura.exe" if sys.platform == "win32" else "obscura"
    candidates: list[pathlib.Path] = []

    configured = os.environ.get("PRISM_OBSCURA_BIN", "").strip()
    if configured:
        conf_path = pathlib.Path(configured).expanduser()
        if conf_path.is_dir():
            candidates.append(conf_path / binary_name)
        else:
            candidates.append(conf_path)

    resource_dir = os.environ.get("PRISM_RESOURCE_DIR", "").strip()
    if resource_dir:
        candidates.append(pathlib.Path(resource_dir) / "obscura" / binary_name)

    exe_path = pathlib.Path(sys.executable).resolve()
    candidates.append(exe_path.parent / "obscura" / binary_name)
    if len(exe_path.parents) >= 3:
        candidates.append(exe_path.parents[2] / "desktop" / "obscura" / binary_name)

    repo_root = pathlib.Path(__file__).resolve().parents[1]
    candidates.append(repo_root / "desktop" / "obscura" / binary_name)

    which_path = shutil.which(binary_name)
    if which_path:
        candidates.append(pathlib.Path(which_path))

    checked: list[str] = []
    for candidate in candidates:
        resolved = str(candidate)
        if resolved in checked:
            continue
        checked.append(resolved)
        if candidate.is_file():
            return candidate

    raise RuntimeError(
        "Obscura browser binary was not found. "
        "Run `python scripts/install_obscura.py` or set `PRISM_OBSCURA_BIN`. "
        f"Checked: {', '.join(checked)}"
    )


class _ObscuraWorkerThread:
    """
    Owns the single Obscura CDP server process and a continuously running
    asyncio Playwright `connect_over_cdp` client on a daemon thread so CDP
    screencast frames stream between tool calls without polling.
    """

    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready_event = threading.Event()
        self._start_lock = threading.Lock()

        self._obscura_proc: Optional[subprocess.Popen[bytes]] = None
        self._obscura_runtime_dir: Optional[tempfile.TemporaryDirectory[str]] = None
        self._obscura_log_handle: Any = None
        self._cdp_ws_url: Optional[str] = None

        self._pw: Any = None
        self._browser: Any = None
        # (run_id, tab_key) -> {"context": BrowserContext, "page": Page, "cdp": CDPSession}
        self._pages: dict[tuple[str, str], dict[str, Any]] = {}

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._start_lock:
            if self._thread and self._thread.is_alive() and self._loop is not None:
                return self._loop
            self._ready_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="prism-obscura-worker",
                daemon=True,
            )
            self._thread.start()
        self._ready_event.wait(timeout=10.0)
        if self._loop is None:
            raise RuntimeError("Obscura asyncio worker loop failed to initialize")
        return self._loop

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready_event.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def _read_obscura_log_tail(self, log_path: pathlib.Path, max_chars: int = 1200) -> str:
        try:
            if log_path.is_file():
                text = log_path.read_text(encoding="utf-8", errors="replace").strip()
                return text[-max_chars:] if len(text) > max_chars else text
        except Exception:
            pass
        return ""

    def _stop_obscura_process(self) -> None:
        proc = self._obscura_proc
        self._obscura_proc = None
        self._cdp_ws_url = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=3.0)
                except Exception:
                    pass
            except Exception:
                pass
        if self._obscura_log_handle is not None:
            try:
                self._obscura_log_handle.close()
            except Exception:
                pass
            self._obscura_log_handle = None
        if self._obscura_runtime_dir is not None:
            try:
                self._obscura_runtime_dir.cleanup()
            except Exception:
                pass
            self._obscura_runtime_dir = None

    async def _ensure_obscura_server(self) -> str:
        if (
            self._obscura_proc is not None
            and self._obscura_proc.poll() is None
            and self._cdp_ws_url
        ):
            return self._cdp_ws_url

        self._stop_obscura_process()
        obscura_bin = get_obscura_binary_path()
        runtime_dir = tempfile.TemporaryDirectory(prefix="prism-obscura-")
        runtime_path = pathlib.Path(runtime_dir.name)
        ready_file = runtime_path / "ready.json"
        storage_dir = runtime_path / "storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        log_path = runtime_path / "obscura.log"

        cmd = [
            str(obscura_bin),
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--workers",
            "1",
            "--ready-file",
            str(ready_file),
            "--storage-dir",
            str(storage_dir),
            "--quiet",
        ]
        if os.getenv("PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK", "").strip().lower() in (
            "1",
            "true",
            "yes",
        ):
            cmd.append("--allow-private-network")
        if os.getenv("PRISM_OBSCURA_ALLOW_FILE_ACCESS", "").strip().lower() in (
            "1",
            "true",
            "yes",
        ):
            cmd.append("--allow-file-access")

        popen_kwargs: dict[str, Any] = {
            "cwd": str(obscura_bin.parent),
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        else:
            popen_kwargs["start_new_session"] = True

        log_handle = open(log_path, "wb")
        popen_kwargs["stdout"] = log_handle
        popen_kwargs["stderr"] = subprocess.STDOUT

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except Exception as exc:
            log_handle.close()
            runtime_dir.cleanup()
            raise RuntimeError(f"Failed to start Obscura ({obscura_bin}): {exc}") from exc

        self._obscura_runtime_dir = runtime_dir
        self._obscura_log_handle = log_handle
        self._obscura_proc = proc

        deadline = time.monotonic() + 15.0
        ready_data: Optional[dict[str, Any]] = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                tail = self._read_obscura_log_tail(log_path)
                rc = proc.returncode
                self._stop_obscura_process()
                raise RuntimeError(
                    f"Obscura exited before becoming ready (code {rc})"
                    + (f": {tail}" if tail else "")
                )
            if ready_file.is_file():
                try:
                    raw = ready_file.read_text(encoding="utf-8").strip()
                    if raw:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict) and parsed.get("port"):
                            ready_data = parsed
                            break
                except Exception:
                    pass
            await asyncio.sleep(0.05)

        if not ready_data:
            tail = self._read_obscura_log_tail(log_path)
            self._stop_obscura_process()
            raise RuntimeError(
                "Obscura did not publish CDP readiness file within 15s"
                + (f": {tail}" if tail else "")
            )

        host = str(ready_data.get("host") or "127.0.0.1")
        port = int(ready_data["port"])
        ws_path = str(ready_data.get("websocket_path") or "/devtools/browser")
        if not ws_path.startswith("/"):
            ws_path = f"/{ws_path}"
        self._cdp_ws_url = f"ws://{host}:{port}{ws_path}"
        return self._cdp_ws_url

    async def _ensure_browser(self) -> Any:
        proc_alive = self._obscura_proc is not None and self._obscura_proc.poll() is None
        if proc_alive and self._browser is not None and self._browser.is_connected():
            return self._browser

        # Reset stale references if Obscura exited or disconnected
        await self._close_browser_only()
        ws_url = await self._ensure_obscura_server()

        from playwright.async_api import async_playwright

        if self._pw is None:
            self._pw = await async_playwright().start()

        try:
            self._browser = await self._pw.chromium.connect_over_cdp(ws_url, timeout=15000)
            return self._browser
        except Exception as exc:
            self._stop_obscura_process()
            raise RuntimeError(
                f"Unable to connect Playwright over CDP to Obscura at {ws_url}: {exc}"
            ) from exc

    async def _start_screencast(
        self, run_id: str, tab_key: str, context: Any, page: Any
    ) -> Any:
        """Attach a CDP session on `page` and stream live frames into `_SESSIONS`."""
        try:
            cdp = await context.new_cdp_session(page)
        except Exception:
            return None

        async def _ack_frame(session_id: Any) -> None:
            try:
                await cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
            except Exception:
                pass

        def _on_screencast_frame(params: dict[str, Any]) -> None:
            b64 = params.get("data")
            session_id = params.get("sessionId")
            if b64:
                data_url = f"data:image/jpeg;base64,{b64}"
                cur_url = None
                try:
                    cur_url = page.url or None
                except Exception:
                    cur_url = None
                entry_ref = self._pages.get((run_id, tab_key))
                if entry_ref is not None:
                    entry_ref["last_screencast_at"] = time.monotonic()
                    entry_ref["last_frame"] = data_url
                publish_live_frame(run_id, tab_key, data_url, url=cur_url, screencast=True)
            if session_id is not None and self._loop is not None and not self._loop.is_closed():
                self._loop.create_task(_ack_frame(session_id))

        def _on_frame_navigated(frame: Any) -> None:
            try:
                if frame == page.main_frame:
                    update_worker_navigation(run_id, tab_key, url=frame.url)
            except Exception:
                pass

        async def _sync_title() -> None:
            try:
                title = await page.title()
                update_worker_navigation(run_id, tab_key, url=page.url, title=title or page.url)
            except Exception:
                pass

        def _on_load(_: Any) -> None:
            if self._loop is not None and not self._loop.is_closed():
                self._loop.create_task(_sync_title())

        cdp.on("Page.screencastFrame", _on_screencast_frame)
        page.on("framenavigated", _on_frame_navigated)
        page.on("load", _on_load)

        try:
            await cdp.send("Page.enable")
            await cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": SCREENCAST_QUALITY,
                    "maxWidth": SCREENCAST_MAX_WIDTH,
                    "maxHeight": SCREENCAST_MAX_HEIGHT,
                    "everyNthFrame": SCREENCAST_EVERY_NTH_FRAME,
                },
            )
            with _STATE_LOCK:
                if run_id in _SESSIONS:
                    _SESSIONS[run_id]["screencast_active"] = True
        except Exception:
            try:
                await cdp.detach()
            except Exception:
                pass
            return None
        return cdp

    async def _close_page_entry(self, entry: dict[str, Any]) -> None:
        cdp = entry.get("cdp")
        if cdp is not None:
            try:
                await cdp.send("Page.stopScreencast")
            except Exception:
                pass
            try:
                await cdp.detach()
            except Exception:
                pass
        ctx = entry.get("context")
        if ctx is not None:
            try:
                await ctx.close()
            except Exception:
                pass

    async def get_page(self, run_id: str, worker: str) -> Any:
        key = (run_id, worker)
        entry = self._pages.get(key)
        if entry is not None:
            page = entry["page"]
            if (
                not page.is_closed()
                and self._obscura_proc is not None
                and self._obscura_proc.poll() is None
                and self._browser is not None
                and self._browser.is_connected()
            ):
                return page
            await self._close_page_entry(self._pages.pop(key, {}))

        browser = await self._ensure_browser()
        context = await browser.new_context(
            viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
            locale="en-US",
            extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()
        page.set_default_timeout(10000)
        entry: dict[str, Any] = {
            "context": context,
            "page": page,
            "cdp": None,
            "last_screencast_at": 0.0,
            "last_frame": None,
        }
        self._pages[key] = entry
        entry["cdp"] = await self._start_screencast(run_id, worker, context, page)
        return page

    def get_page_entry(self, run_id: str, worker: str) -> Optional[dict[str, Any]]:
        return self._pages.get((run_id, worker))

    async def close_worker(self, run_id: str, worker: Optional[str] = None) -> int:
        closed = 0
        keys = [
            k
            for k in list(self._pages.keys())
            if k[0] == run_id and (worker is None or k[1] == worker)
        ]
        for key in keys:
            entry = self._pages.pop(key, None)
            if entry:
                await self._close_page_entry(entry)
                closed += 1
        return closed

    def schedule_close_run(self, run_id: str) -> None:
        """Schedule non-blocking cleanup of Obscura contexts for a finished run."""
        if not self._thread or not self._thread.is_alive() or self._loop is None or self._loop.is_closed():
            return
        if not any(k[0] == run_id for k in list(self._pages.keys())):
            return
        try:
            asyncio.run_coroutine_threadsafe(self.close_worker(run_id, None), self._loop)
        except RuntimeError:
            pass

    async def _close_browser_only(self) -> None:
        for key in list(self._pages.keys()):
            entry = self._pages.pop(key, None)
            if entry:
                await self._close_page_entry(entry)
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None

    async def _close_all(self) -> None:
        await self._close_browser_only()
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._stop_obscura_process()

    def submit(
        self, coro_fn: Callable[[], Any], timeout: float = 45.0
    ) -> Any:
        loop = self._ensure_loop()
        if threading.current_thread() is self._thread:
            raise RuntimeError("Cannot blockingly submit onto Obscura worker thread from itself")
        fut = asyncio.run_coroutine_threadsafe(coro_fn(), loop)
        return fut.result(timeout=timeout)

    def shutdown(self) -> None:
        if self._thread and self._thread.is_alive() and self._loop and not self._loop.is_closed():
            try:
                self.submit(self._close_all, timeout=8.0)
            except Exception:
                self._stop_obscura_process()
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
            self._thread.join(timeout=3.0)
        else:
            self._stop_obscura_process()


_OBSCURA_THREAD = _ObscuraWorkerThread()


def shutdown_browser_engine() -> None:
    """Cleanly close any active Playwright CDP contexts and stop Obscura."""
    _OBSCURA_THREAD.shutdown()


atexit.register(shutdown_browser_engine)


async def _capture_screenshot_data_url(
    page: Any,
    full_page: bool = False,
    *,
    entry: Optional[dict[str, Any]] = None,
    action_started_at: Optional[float] = None,
) -> Optional[str]:
    if not full_page and entry is not None and action_started_at is not None:
        if float(entry.get("last_screencast_at", 0.0)) >= action_started_at and entry.get("last_frame"):
            # CDP screencast already captured a fresh frame for this action; skip duplicate raster.
            return None
    raw = await page.screenshot(type="jpeg", quality=60, full_page=full_page)
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


async def _locate_target(page: Any, selector: str = "", text: str = "") -> tuple[Any, float, float]:
    """Resolve a Playwright locator and return (locator, center_x, center_y)."""
    locator = None
    if selector:
        locator = page.locator(selector).first
    elif text:
        locator = page.get_by_text(text, exact=False).first

    if locator is None:
        return None, VIEWPORT_WIDTH / 2.0, VIEWPORT_HEIGHT / 2.0

    try:
        await locator.scroll_into_view_if_needed(timeout=1500)
    except Exception:
        pass

    box = None
    try:
        box = await locator.bounding_box(timeout=1500)
    except Exception:
        box = None

    if box:
        cx = box["x"] + box["width"] / 2.0
        cy = box["y"] + box["height"] / 2.0
        return locator, cx, cy
    return locator, VIEWPORT_WIDTH / 2.0, VIEWPORT_HEIGHT / 2.0


def execute_browser_tool(
    tool: str,
    args: dict[str, Any],
    *,
    run_id: str,
    worker: str = "Agent-A",
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> str:
    """Execute a browser MCP tool via Obscura CDP on the dedicated worker thread."""
    normalized_tool = tool.lower().replace("playwright_", "browser_")
    target_worker = str(args.get("worker") or worker or "Agent-A")
    init_browser_session(run_id, max_agents=3)

    def _emit(msg: str) -> None:
        if log_fn:
            log_fn(run_id, msg)

    async def _run_on_thread() -> str:
        if normalized_tool == "browser_close":
            target = args.get("worker")
            close_key = get_worker_tab_id(run_id, str(target)) if target else None
            closed = await _OBSCURA_THREAD.close_worker(run_id, close_key)
            update_worker_cursor(
                run_id,
                target_worker,
                "done",
                "Closed browser context",
                active=False,
                browser_used=True,
            )
            _emit(f"[BROWSER] {target_worker} closed {closed} Obscura context(s)")
            return f"Closed {closed} browser context(s)."

        tab_key = get_worker_tab_id(run_id, target_worker)
        page = await _OBSCURA_THREAD.get_page(run_id, tab_key)
        page_entry = _OBSCURA_THREAD.get_page_entry(run_id, tab_key)

        if normalized_tool == "browser_navigate":
            url = _normalize_url(str(args.get("url", "")))
            wait_until = str(args.get("wait_until", "domcontentloaded"))
            if wait_until not in ("load", "domcontentloaded", "networkidle", "commit"):
                wait_until = "domcontentloaded"

            action_started_at = time.monotonic()
            update_worker_cursor(
                run_id,
                target_worker,
                "navigate",
                url,
                x=VIEWPORT_WIDTH * 0.45,
                y=56.0,
                url=url,
                active=True,
                increment_click=True,
                browser_used=True,
            )
            try:
                await page.goto(url, wait_until=wait_until, timeout=12000)
            except Exception as nav_exc:
                if "timeout" not in str(nav_exc).lower():
                    raise
            if "bing.com/search" in (page.url or "").lower():
                try:
                    await page.wait_for_selector("#b_results li.b_algo, #b_results", timeout=2000)
                except Exception:
                    pass

            nav_data = await page.evaluate(
                """(selectors) => {
                    let domHit = '';
                    for (const sel of selectors) {
                        if (document.querySelector(sel)) { domHit = sel; break; }
                    }
                    const isBing = location.hostname.includes('bing.com') && location.pathname.startsWith('/search');
                    if (isBing) {
                        const items = Array.from(document.querySelectorAll('#b_results li.b_algo')).slice(0, 10);
                        const results = items.map(li => {
                            const a = li.querySelector('h2 a[href]');
                            const desc = li.querySelector('.b_caption p, p');
                            return {
                                text: (a?.innerText || '').trim().slice(0, 120),
                                href: a?.href || '',
                                snippet: (desc?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 220),
                            };
                        }).filter(r => r.href);
                        if (results.length > 0) {
                            const text = results.map((r, i) => `${i + 1}. ${r.text}\\n   URL: ${r.href}\\n   ${r.snippet}`).join('\\n\\n').slice(0, 2400);
                            return { title: document.title || location.href, snippet: text, domHit };
                        }
                    }
                    const snippet = (document.body?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 2200);
                    return { title: document.title || location.href, snippet, domHit };
                }""",
                list(_CHALLENGE_SELECTORS),
            )
            title = str(nav_data.get("title") or page.url)
            snippet = str(nav_data.get("snippet") or "")
            dom_hit = str(nav_data.get("domHit") or "")
            shot = await _capture_screenshot_data_url(
                page, entry=page_entry, action_started_at=action_started_at
            )
            update_worker_cursor(
                run_id,
                target_worker,
                "navigate",
                page.url,
                x=VIEWPORT_WIDTH * 0.5,
                y=VIEWPORT_HEIGHT * 0.35,
                url=page.url,
                title=title,
                screenshot=shot,
                active=True,
                browser_used=True,
            )
            _emit(f"[BROWSER] {target_worker} navigated to {page.url} (title: {title[:60]})")

            challenge_reason = _detect_bot_challenge(page.url, title, snippet, dom_hit)
            if challenge_reason:
                _emit(
                    f"[BROWSER] {target_worker} blocked by CAPTCHA/verification gate on {page.url} ({challenge_reason}) — switching to fallback source"
                )
                return (
                    f"[BLOCKED_BY_CAPTCHA] {page.url} is gated by a CAPTCHA or anti-bot verification challenge ({challenge_reason}).\n"
                    f"Do NOT attempt to solve, click through, wait out, or bypass it.\n"
                    f"Immediately navigate to a different accessible search result or open source (e.g., official manufacturer spec pages, Wikipedia, GSMArena, or another Bing search query)."
                )
            return (
                f"Navigated {target_worker} to {page.url}\n"
                f"Title: {title}\n"
                f"Viewport: {VIEWPORT_WIDTH}x{VIEWPORT_HEIGHT}\n"
                f"Text Preview:\n{snippet}"
            )

        if normalized_tool == "browser_click":
            selector = str(args.get("selector", "")).strip()
            text = str(args.get("text", "")).strip()
            explicit_x = args.get("x")
            explicit_y = args.get("y")
            action_started_at = time.monotonic()

            if explicit_x is not None and explicit_y is not None:
                cx, cy = float(explicit_x), float(explicit_y)
                await page.mouse.move(cx, cy)
                await page.mouse.click(cx, cy)
                target_desc = f"({int(cx)}, {int(cy)})"
            else:
                if not selector and not text:
                    return "Error: browser_click requires `selector`, `text`, or `x` & `y`."
                locator, cx, cy = await _locate_target(page, selector=selector, text=text)
                await page.mouse.move(cx, cy)
                if locator is not None:
                    await locator.click(timeout=6000)
                else:
                    await page.mouse.click(cx, cy)
                target_desc = selector or f'text="{text}"'

            await asyncio.sleep(0.05)
            title = await page.title() or page.url
            shot = await _capture_screenshot_data_url(
                page, entry=page_entry, action_started_at=action_started_at
            )
            update_worker_cursor(
                run_id,
                target_worker,
                "click",
                target_desc,
                x=cx,
                y=cy,
                url=page.url,
                title=title,
                screenshot=shot,
                active=True,
                increment_click=True,
                browser_used=True,
            )
            _emit(f"[BROWSER] {target_worker} clicked {target_desc} at ({int(cx)}, {int(cy)})")
            return f"{target_worker} clicked {target_desc} at ({int(cx)}, {int(cy)}). Current URL: {page.url} (Title: {title})"

        if normalized_tool == "browser_type":
            selector = str(args.get("selector", "")).strip()
            text_val = str(args.get("text", ""))
            submit = bool(args.get("submit", False))
            if not selector:
                return "Error: browser_type requires `selector`."
            action_started_at = time.monotonic()

            locator, cx, cy = await _locate_target(page, selector=selector)
            await page.mouse.move(cx, cy)
            if locator is not None:
                await locator.click(timeout=6000)
                await locator.fill(text_val, timeout=6000)
                if submit:
                    await locator.press("Enter")
                    await asyncio.sleep(0.15)
            await asyncio.sleep(0.05)
            title = await page.title() or page.url
            shot = await _capture_screenshot_data_url(
                page, entry=page_entry, action_started_at=action_started_at
            )
            update_worker_cursor(
                run_id,
                target_worker,
                "type",
                f'{selector} <- "{text_val[:30]}"',
                x=cx,
                y=cy,
                url=page.url,
                title=title,
                screenshot=shot,
                active=True,
                increment_click=True,
                browser_used=True,
            )
            _emit(f'[BROWSER] {target_worker} typed into {selector} at ({int(cx)}, {int(cy)})')
            return f'{target_worker} typed "{text_val}" into {selector} (submit={submit}). URL: {page.url}'

        if normalized_tool == "browser_scroll":
            direction = str(args.get("direction", "down")).lower()
            amount = int(args.get("amount", 480))
            delta_y = -abs(amount) if direction == "up" else abs(amount)
            cx, cy = VIEWPORT_WIDTH * 0.5, VIEWPORT_HEIGHT * 0.5
            action_started_at = time.monotonic()
            await page.mouse.move(cx, cy)
            await page.mouse.wheel(0, delta_y)
            await asyncio.sleep(0.05)
            title = await page.title() or page.url
            shot = await _capture_screenshot_data_url(
                page, entry=page_entry, action_started_at=action_started_at
            )
            update_worker_cursor(
                run_id,
                target_worker,
                "scroll",
                f"{direction} {abs(amount)}px",
                x=cx,
                y=cy + (90 if delta_y > 0 else -90),
                url=page.url,
                title=title,
                screenshot=shot,
                active=True,
                browser_used=True,
            )
            _emit(f"[BROWSER] {target_worker} scrolled {direction} by {abs(amount)}px")
            return f"{target_worker} scrolled {direction} by {abs(amount)}px on {page.url}"

        if normalized_tool == "browser_extract":
            selector = str(args.get("selector", "")).strip()
            include_links = bool(args.get("include_links", True))
            cx, cy = VIEWPORT_WIDTH * 0.5, VIEWPORT_HEIGHT * 0.45
            action_started_at = time.monotonic()

            if selector:
                _, cx, cy = await _locate_target(page, selector=selector)

            data = await page.evaluate(
                """({ selector, includeLinks, selectors }) => {
                    let domHit = '';
                    for (const sel of selectors) {
                        if (document.querySelector(sel)) { domHit = sel; break; }
                    }
                    const isBingSearch = location.hostname.includes('bing.com') && location.pathname.startsWith('/search');
                    if (isBingSearch && !selector) {
                        const items = Array.from(document.querySelectorAll('#b_results li.b_algo')).slice(0, 12);
                        const results = items.map(li => {
                            const a = li.querySelector('h2 a[href]');
                            const desc = li.querySelector('.b_caption p, p');
                            return {
                                text: (a?.innerText || '').trim().slice(0, 120),
                                href: a?.href || '',
                                snippet: (desc?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 260),
                            };
                        }).filter(r => r.href);
                        const headings = results.map(r => `RESULT: ${r.text}`);
                        const text = results.map((r, i) => `${i + 1}. ${r.text}\\n   URL: ${r.href}\\n   Snippet: ${r.snippet}`).join('\\n\\n').slice(0, 4000);
                        return {
                            url: location.href,
                            title: document.title,
                            headings,
                            text: text || (document.body?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 4000),
                            links: includeLinks ? results.map(r => ({ text: r.text, href: r.href })) : [],
                            domHit,
                        };
                    }
                    const root = selector ? document.querySelector(selector) : document.body;
                    const text = (root?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 4000);
                    const headings = Array.from(document.querySelectorAll('h1,h2,h3'))
                      .slice(0, 12)
                      .map(h => `${h.tagName}: ${(h.innerText || '').trim()}`);
                    const links = includeLinks
                      ? Array.from(document.querySelectorAll('a[href]'))
                          .slice(0, 15)
                          .map(a => ({ text: (a.innerText || '').trim().slice(0, 80), href: a.href }))
                      : [];
                    return { url: location.href, title: document.title, headings, text, links, domHit };
                }""",
                {
                    "selector": selector,
                    "includeLinks": include_links,
                    "selectors": list(_CHALLENGE_SELECTORS),
                },
            )
            shot = await _capture_screenshot_data_url(
                page, entry=page_entry, action_started_at=action_started_at
            )
            update_worker_cursor(
                run_id,
                target_worker,
                "extract",
                selector or "DOM content",
                x=cx,
                y=cy,
                url=page.url,
                title=data.get("title") or page.url,
                screenshot=shot,
                active=True,
                browser_used=True,
            )
            _emit(f"[BROWSER] {target_worker} extracted DOM content from {page.url}")

            dom_hit = str(data.get("domHit") or "")
            challenge_reason = _detect_bot_challenge(
                str(data.get("url") or page.url),
                str(data.get("title") or ""),
                str(data.get("text") or ""),
                dom_hit,
            )
            if challenge_reason:
                _emit(
                    f"[BROWSER] {target_worker} detected CAPTCHA/verification gate on {page.url} ({challenge_reason}) — skipping"
                )
                return (
                    f"[BLOCKED_BY_CAPTCHA] {data.get('url') or page.url} is gated by a CAPTCHA or anti-bot verification challenge ({challenge_reason}).\n"
                    f"Do NOT attempt to solve, click through, wait out, or bypass it.\n"
                    f"Immediately move to another accessible search result or open source (e.g., official spec pages, Wikipedia, GSMArena, or Bing search snippets)."
                )

            headings_str = "\n".join(f"  - {h}" for h in data.get("headings", []))
            links_str = "\n".join(
                f"  - {l.get('text') or '(link)'}: {l.get('href')}"
                for l in data.get("links", [])
            )
            return (
                f"URL: {data.get('url')}\n"
                f"Title: {data.get('title')}\n"
                f"Headings:\n{headings_str or '  (none)'}\n\n"
                f"Links:\n{links_str or '  (none)'}\n\n"
                f"Text:\n{data.get('text', '')}"
            )

        if normalized_tool == "browser_screenshot":
            full_page = bool(args.get("full_page", False))
            title = await page.title() or page.url
            shot = await _capture_screenshot_data_url(page, full_page=full_page)
            update_worker_cursor(
                run_id,
                target_worker,
                "screenshot",
                page.url,
                url=page.url,
                title=title,
                screenshot=shot,
                active=True,
                browser_used=True,
            )
            _emit(f"[BROWSER] {target_worker} captured viewport screenshot of {page.url}")
            return f"Captured live screenshot for {target_worker} at {page.url} ({VIEWPORT_WIDTH}x{VIEWPORT_HEIGHT})."

        return f"Unsupported browser tool: {tool}"

    try:
        return _OBSCURA_THREAD.submit(_run_on_thread, timeout=45.0)
    except Exception as exc:  # noqa: BLE001
        update_worker_cursor(
            run_id,
            target_worker,
            "error",
            str(exc)[:100],
            active=False,
            browser_used=True,
        )
        _emit(f"[BROWSER] {target_worker} error: {exc}")
        return f"Browser tool `{tool}` error: {exc}"
