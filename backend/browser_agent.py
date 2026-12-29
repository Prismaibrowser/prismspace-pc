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
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote, urlencode, urlparse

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


_SEARCH_CONFIG_LOCK = threading.RLock()
_SEARCH_RUNTIME_CONFIG: dict[str, Any] = {
    "default_engine": "duckduckgo",
    "alternative_engines": ["brave", "bing", "yahoo"],
    "auto_fallback": True,
    "multi_engine_enabled": True,
    "max_concurrent_searches": 3,
    "language": "en",
    "region": "us",
    "safe_search": "moderate",
    "result_limit": 10,
}

# Google Search domains consistently gate headless/automated browsers behind CAPTCHA.
# Agents never use Google Search; any legacy Google engine preference maps to CAPTCHA-free alternatives.
_DISALLOWED_AGENT_GOOGLE_MAP: dict[str, str] = {
    "google": "duckduckgo",
    "google_scholar": "duckduckgo",
    "google_news": "bing_news",
    "google_images": "brave",
    "google_videos": "youtube",
    "google_patents": "duckduckgo",
    "google_books": "duckduckgo",
}


def map_agent_search_engine(engine: Optional[str]) -> str:
    """Normalize an engine ID for agents, remapping disallowed Google Search engines."""
    eng = (engine or "").strip().lower()
    if not eng:
        return "duckduckgo"
    if eng in _DISALLOWED_AGENT_GOOGLE_MAP:
        return _DISALLOWED_AGENT_GOOGLE_MAP[eng]
    if eng.startswith("google_"):
        return "duckduckgo"
    return eng


def get_search_runtime_config() -> dict[str, Any]:
    with _SEARCH_CONFIG_LOCK:
        return dict(_SEARCH_RUNTIME_CONFIG)


def update_search_runtime_config(patch: dict[str, Any]) -> dict[str, Any]:
    valid_engines = {
        "duckduckgo", "brave", "bing", "yahoo", "yandex", "baidu", "startpage",
        "bing_news", "youtube", "serpapi",
    }
    with _SEARCH_CONFIG_LOCK:
        if isinstance(patch.get("default_engine"), str):
            eng = map_agent_search_engine(patch["default_engine"])
            if eng in valid_engines:
                _SEARCH_RUNTIME_CONFIG["default_engine"] = eng
        if isinstance(patch.get("alternative_engines"), list):
            alts: list[str] = []
            for raw in patch["alternative_engines"]:
                eng = map_agent_search_engine(str(raw))
                if eng in valid_engines and eng not in alts:
                    alts.append(eng)
            _SEARCH_RUNTIME_CONFIG["alternative_engines"] = alts
        if "auto_fallback" in patch:
            _SEARCH_RUNTIME_CONFIG["auto_fallback"] = bool(patch["auto_fallback"])
        if "multi_engine_enabled" in patch:
            _SEARCH_RUNTIME_CONFIG["multi_engine_enabled"] = bool(patch["multi_engine_enabled"])
        if "max_concurrent_searches" in patch:
            try:
                _SEARCH_RUNTIME_CONFIG["max_concurrent_searches"] = max(1, min(6, int(patch["max_concurrent_searches"])))
            except Exception:
                pass
        if isinstance(patch.get("language"), str) and patch["language"].strip():
            _SEARCH_RUNTIME_CONFIG["language"] = patch["language"].strip().lower()
        if isinstance(patch.get("region"), str):
            _SEARCH_RUNTIME_CONFIG["region"] = patch["region"].strip().lower()
        if patch.get("safe_search") in ("off", "moderate", "strict"):
            _SEARCH_RUNTIME_CONFIG["safe_search"] = patch["safe_search"]
        if "result_limit" in patch:
            try:
                _SEARCH_RUNTIME_CONFIG["result_limit"] = max(3, min(30, int(patch["result_limit"])))
            except Exception:
                pass
        return dict(_SEARCH_RUNTIME_CONFIG)


_TYPO_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:billionairs|billionars|billonaires?|billionares?)\b", re.I), "billionaires"),
    (re.compile(r"\b(?:millionairs|millonaires?|millionares?)\b", re.I), "millionaires"),
    (re.compile(r"\bpepole\b", re.I), "people"),
    (re.compile(r"\brichect\b", re.I), "richest"),
    (re.compile(r"\bdetials\b", re.I), "details"),
    (re.compile(r"\bstatistcs\b", re.I), "statistics"),
    (re.compile(r"\breserch\b", re.I), "research"),
    (re.compile(r"\bcomparision\b", re.I), "comparison"),
    (re.compile(r"\btech?nol+ogy\b|\btechonlogy\b", re.I), "technology"),
    (re.compile(r"\bperformence\b", re.I), "performance"),
    (re.compile(r"\bartifical\b", re.I), "artificial"),
    (re.compile(r"\binteligence\b|\bintelligance\b", re.I), "intelligence"),
    (re.compile(r"\bcompaines\b", re.I), "companies"),
    (re.compile(r"\bcountires\b|\bcoutries\b", re.I), "countries"),
    (re.compile(r"\binfomation\b|\binformaton\b", re.I), "information"),
)

_SEARCH_ACTION_PREFIX_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)?"
    r"(?:"
    r"(?:create|generate|make|build|write|produce|export|prepare|give\s+me|find\s+me|show\s+me|"
    r"search(?:\s+and\s+(?:open|play|watch))?(?:\s+the\s+web|\s+online|\s+google|\s+youtube|\s+internet)?\s*(?:for)?|"
    r"look\s+up)\s+"
    r"|"
    r"(?:open(?:\s+up)?|play|watch)\s+(?=(?:(?:an|a|the|some|me)\s+)?(?:[\w'&.-]+\s+){0,2}(?:video|videos|clip|clips|song|songs|music|track|tracks|audio|podcast|playlist|tutorial|tutorials|movie|youtube)\b)"
    r")"
    r"(?:(?:an|a|the)\b\s+)?(?:(?:detailed|comprehensive|professional|polished|complete|quick|good|best)\b\s+)?",
    re.I,
)

_ARTIFACT_WRAPPER_RE = re.compile(
    r"^(?:(?:excel|xlsx|pdf|csv|word|powerpoint)\s+)?"
    r"(?:sheets?|spreadsheets?|workbooks?|worksheets?|reports?|documents?|pdfs?|tables?|charts?|"
    r"dashboards?|presentations?|slides?|study\s+guides?|literature\s+reviews?|research\s+papers?|lists?|"
    r"videos?|clips?|songs?|music|tracks?|tutorials?)\s+"
    r"(?:for|of|on|about|with|regarding|explaining|showing|demonstrating)\s+",
    re.I,
)

_TRAILING_ARTIFACT_NOISE_RE = re.compile(
    r"\s*(?:list\s+)?(?:with\s+(?:their|all|full|complete)?\s*details|with\s+sources|"
    r"in\s+(?:an?\s+)?(?:excel|xlsx|pdf|sheet|spreadsheet|workbook|table|chart)(?:\s+format)?|"
    r"and\s+(?:all\s+)?(?:their\s+)?details|step\s+by\s+step)\s*$",
    re.I,
)


def optimize_search_query(raw_query: str) -> str:
    """
    Convert conversational prompts or artifact requests (e.g. 'sheets for billionairs',
    'Create an excel sheet with top richest people list with their details') into clean,
    typo-corrected, high-signal search keywords while preserving explicit queries verbatim.
    """
    text = re.sub(r"\s+", " ", (raw_query or "").strip())
    if not text:
        return ""
    if text.startswith(('"', "http://", "https://")) or any(
        op in text.lower() for op in ("site:", "filetype:", "intitle:", "inurl:")
    ):
        return text

    had_artifact_wrapper = False
    cleaned = text
    for _ in range(3):
        prev = cleaned
        after_action = _SEARCH_ACTION_PREFIX_RE.sub("", cleaned).strip(" .,:;-")
        if after_action != cleaned:
            had_artifact_wrapper = True
            cleaned = after_action
        after_art = _ARTIFACT_WRAPPER_RE.sub("", cleaned).strip(" .,:;-")
        if after_art != cleaned:
            had_artifact_wrapper = True
            cleaned = after_art
        after_tail = _TRAILING_ARTIFACT_NOISE_RE.sub("", cleaned).strip(" .,:;-")
        if after_tail != cleaned:
            had_artifact_wrapper = True
            cleaned = after_tail
        if cleaned == prev:
            break

    if not cleaned:
        cleaned = text

    for pat, repl in _TYPO_FIXES:
        cleaned = pat.sub(repl, cleaned)

    low = cleaned.lower()
    words = cleaned.split()
    if had_artifact_wrapper and len(words) <= 4:
        if re.search(r"\b(billionaires?|millionaires?|richest|wealthiest|net\s+worth)\b", low):
            if "net worth" not in low:
                cleaned = f"{cleaned} list net worth"
            elif "list" not in low and "ranking" not in low:
                cleaned = f"{cleaned} ranking list"
        elif re.search(r"\b(top|best|largest|biggest|highest|countries|companies|cities|ranked)\b", low) and "list" not in low and "ranking" not in low:
            cleaned = f"{cleaned} ranking list data"

    return cleaned


def unwrap_serp_url(raw_url: str) -> str:
    """Resolve search-engine redirect URLs (Bing /ck/a, DuckDuckGo /l/?uddg=, Google /url, Yahoo RU=)."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        url = f"https:{url}"
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        qs = parse_qs(parsed.query or "")

        if "bing.com" in host and path.startswith("/ck/a"):
            u_vals = qs.get("u") or []
            if u_vals:
                tok = u_vals[0]
                if tok.startswith("a1") and len(tok) > 2:
                    payload = tok[2:]
                    pad = "=" * ((4 - len(payload) % 4) % 4)
                    try:
                        decoded = base64.urlsafe_b64decode(payload + pad).decode("utf-8", errors="ignore")
                        if decoded.startswith(("http://", "https://")):
                            return decoded
                    except Exception:
                        pass

        if "duckduckgo.com" in host and path.startswith("/l/"):
            uddg = qs.get("uddg") or []
            if uddg and uddg[0].startswith(("http://", "https://")):
                return unquote(uddg[0])

        if "google." in host and path == "/url":
            for param in ("q", "url"):
                vals = qs.get(param) or []
                if vals and vals[0].startswith(("http://", "https://")):
                    return vals[0]

        if "search.yahoo.com" in host:
            m = re.search(r"/RU=([^/]+)/RK=", url)
            if m:
                decoded = unquote(m.group(1))
                if decoded.startswith(("http://", "https://")):
                    return decoded
    except Exception:
        pass
    return url


def build_search_engine_url(
    query: str,
    *,
    engine: Optional[str] = None,
    language: Optional[str] = None,
    region: Optional[str] = None,
    safe_search: Optional[str] = None,
    time_range: Optional[str] = None,
    result_limit: Optional[int] = None,
    page: int = 1,
) -> str:
    """Build a CAPTCHA-free search URL for the configured agent engine (DuckDuckGo by default)."""
    cfg = get_search_runtime_config()
    eng = map_agent_search_engine(engine or cfg.get("default_engine") or "duckduckgo")
    lang = (language or cfg.get("language") or "en").strip().lower()
    reg = (region if region is not None else cfg.get("region") or "us").strip().lower()
    safe = (safe_search or cfg.get("safe_search") or "moderate").strip().lower()
    limit = max(3, min(30, int(result_limit or cfg.get("result_limit") or 10)))
    q = (query or "").strip()
    start_offset = max(0, (max(1, page) - 1) * limit)

    if eng == "youtube":
        return f"https://www.youtube.com/results?{urlencode({'search_query': q})}"

    if eng == "brave":
        params = {"q": q, "source": "web"}
        if safe == "strict":
            params["safesearch"] = "strict"
        elif safe == "off":
            params["safesearch"] = "off"
        return f"https://search.brave.com/search?{urlencode(params)}"

    if eng == "duckduckgo":
        params = {"q": q}
        if reg and len(reg) == 2:
            params["kl"] = f"{reg}-{lang}"
        return f"https://html.duckduckgo.com/html/?{urlencode(params)}"

    if eng in ("bing", "bing_news"):
        params = {"q": q, "setlang": lang}
        if start_offset:
            params["first"] = str(start_offset + 1)
        path = "/news/search" if eng == "bing_news" else "/search"
        return f"https://www.bing.com{path}?{urlencode(params)}"

    if eng == "yahoo":
        return f"https://search.yahoo.com/search?{urlencode({'p': q})}"

    if eng == "yandex":
        return f"https://yandex.com/search/?{urlencode({'text': q, 'lang': lang})}"

    if eng == "baidu":
        return f"https://www.baidu.com/s?{urlencode({'wd': q})}"

    if eng == "startpage":
        return f"https://www.startpage.com/sp/search?{urlencode({'query': q, 'language': lang})}"

    params = {"q": q}
    if reg and len(reg) == 2:
        params["kl"] = f"{reg}-{lang}"
    return f"https://html.duckduckgo.com/html/?{urlencode(params)}"


def _normalize_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("URL is required for browser_navigate.")
    if url.startswith("search://"):
        q = optimize_search_query(url[len("search://"):].strip())
        return build_search_engine_url(q)
    if not url.startswith(("http://", "https://", "about:", "data:")):
        if " " in url or ("." not in url and not url.startswith("localhost")):
            return build_search_engine_url(optimize_search_query(url))
        url = f"https://{url}"

    # Block agent navigation to Google Search / Google Scholar / Google Patents (triggers CAPTCHA)
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        is_google_search_host = (
            re.match(r"^(?:www\.)?google\.", host)
            or host.startswith(("scholar.google.", "patents.google.", "news.google.", "books.google.", "images.google."))
        )
        if is_google_search_host and path in ("", "/", "/search", "/scholar", "/sorry/index", "/webhp", "/imghp", "/videohp"):
            qs = parse_qs(parsed.query)
            q_val = (qs.get("q") or [""])[0].strip()
            if q_val:
                target_eng = "bing_news" if (host.startswith("news.google.") or qs.get("tbm") == ["nws"]) else ("youtube" if qs.get("tbm") == ["vid"] else "duckduckgo")
                return build_search_engine_url(optimize_search_query(q_val) or q_val, engine=target_eng)
            return "https://html.duckduckgo.com/html/"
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
            "consent.google.",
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
        "before you continue to google",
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
            "before you continue to google",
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
        self._obscura_allow_private: bool = False

        self._pw: Any = None
        self._browser: Any = None
        self._browser_lock: Optional[asyncio.Lock] = None
        # (run_id, tab_key) -> {"context": BrowserContext, "page": Page, "cdp": CDPSession}
        self._pages: dict[tuple[str, str], dict[str, Any]] = {}

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._start_lock:
            if (
                self._thread
                and self._thread.is_alive()
                and self._loop is not None
                and not self._loop.is_closed()
            ):
                return self._loop
            self._ready_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="prism-obscura-worker",
                daemon=True,
            )
            self._thread.start()
        self._ready_event.wait(timeout=10.0)
        if self._loop is None or self._loop.is_closed():
            raise RuntimeError("Obscura asyncio worker loop failed to initialize")
        return self._loop

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._browser_lock = asyncio.Lock()
        self._ready_event.set()
        try:
            loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()
            finally:
                if self._loop is loop:
                    self._loop = None
                    self._browser_lock = None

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
        want_private = os.getenv("PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if (
            self._obscura_proc is not None
            and self._obscura_proc.poll() is None
            and self._cdp_ws_url
            and self._obscura_allow_private == want_private
        ):
            return self._cdp_ws_url

        self._stop_obscura_process()
        self._obscura_allow_private = want_private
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
        if self._browser_lock is None:
            self._browser_lock = asyncio.Lock()
        async with self._browser_lock:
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
        thread = self._thread
        loop = self._loop
        if thread and thread.is_alive() and loop and not loop.is_closed():
            try:
                self.submit(self._close_all, timeout=8.0)
            except Exception:
                self._stop_obscura_process()
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
            thread.join(timeout=3.0)
        else:
            self._stop_obscura_process()
        with self._start_lock:
            if self._thread is thread:
                self._thread = None
            if self._loop is loop:
                self._loop = None
                self._browser_lock = None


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


_STRUCTURED_EXTRACT_JS = """({ selector, includeLinks, selectors, maxTextChars }) => {
    let domHit = '';
    for (const sel of selectors) {
        if (document.querySelector(sel)) { domHit = sel; break; }
    }
    const cleanText = (s) => (s || '').replace(/\\s+/g, ' ').trim();
    const metaContent = (names) => {
        for (const name of names) {
            const el = document.querySelector(`meta[name="${name}"], meta[property="${name}"], meta[itemprop="${name}"]`);
            const val = el?.getAttribute('content');
            if (val && val.trim()) return val.trim();
        }
        return '';
    };
    const canonical = document.querySelector('link[rel="canonical"]')?.getAttribute('href') || '';
    const nextRel = document.querySelector('link[rel="next"]')?.getAttribute('href')
        || Array.from(document.querySelectorAll('a[href]')).find((a) => /^(next|older|page\\s*2|›|»)$/i.test(cleanText(a.innerText)))?.getAttribute('href')
        || '';
    const timeEl = document.querySelector('article time[datetime], time[datetime]');
    const metadata = {
        author: metaContent(['author', 'article:author', 'dc.creator', 'twitter:creator']),
        organization: metaContent(['og:site_name', 'publisher', 'application-name']),
        published_at: metaContent(['article:published_time', 'datePublished', 'publishdate', 'date', 'og:updated_time'])
            || timeEl?.getAttribute('datetime')
            || cleanText(timeEl?.innerText || '').slice(0, 60),
        description: metaContent(['description', 'og:description']),
        canonical_url: canonical,
        next_page_url: nextRel ? new URL(nextRel, location.href).href : '',
    };

    const host = location.hostname.toLowerCase();
    const path = location.pathname.toLowerCase();
    let serpEngine = null;
    if (!selector) {
        if (host.includes('scholar.google.')) serpEngine = 'google_scholar';
        else if (host.includes('youtube.com') && path.startsWith('/results')) serpEngine = 'youtube';
        else if (host.includes('google.') && path.startsWith('/search')) serpEngine = 'google';
        else if (host.includes('search.brave.com')) serpEngine = 'brave';
        else if (host.includes('duckduckgo.com') && location.search.includes('q=')) serpEngine = 'duckduckgo';
        else if (host.includes('bing.com') && (path.startsWith('/search') || path.startsWith('/news/search'))) serpEngine = 'bing';
        else if (host.includes('search.yahoo.com')) serpEngine = 'yahoo';
        else if (host.includes('yandex.')) serpEngine = 'yandex';
        else if (host.includes('baidu.com')) serpEngine = 'baidu';
        else if (host.includes('startpage.com')) serpEngine = 'startpage';
    }

    if (serpEngine) {
        let results = [];
        let answerBox = null;
        let knowledgeGraph = null;
        let relatedQuestions = [];
        let nextPageAvailable = Boolean(document.querySelector('#pnnext, a.sb_pagN, a[aria-label="Next page"], a.next'));

        const pushItem = (title, href, snippet, displayed, extra = {}) => {
            if (!href || href.startsWith('javascript:')) return;
            if (!title && !snippet) return;
            if (results.some(r => r.href === href)) return;
            results.push({
                position: results.length + 1,
                text: cleanText(title).slice(0, 160),
                href,
                displayed_link: cleanText(displayed || href).slice(0, 140),
                snippet: cleanText(snippet).slice(0, 320),
                ...extra,
            });
        };

        if (serpEngine === 'google') {
            for (const block of Array.from(document.querySelectorAll('#search div.g, #rso > div, #rso div.MjjYud, #rso div.N54PNb')).slice(0, 28)) {
                const h3 = block.querySelector('h3');
                const a = (h3 && h3.closest('a[href]')) || block.querySelector('a[jsname="UWckNb"][href]') || block.querySelector('a[href]');
                const href = a?.href || '';
                if (!href || href.includes('google.com/search') || href.includes('accounts.google.') || href.includes('support.google.')) continue;
                const sn = block.querySelector('.VwiC3b, [data-sncf], .IsZvec, .st, [style*="-webkit-line-clamp"]');
                const cite = block.querySelector('cite');
                pushItem(h3?.innerText || a?.innerText || '', href, sn?.innerText || '', cite?.innerText || '');
                if (results.length >= 12) break;
            }
            if (results.length === 0) {
                for (const h3 of Array.from(document.querySelectorAll('#search a[href] h3, #rso a[href] h3, main a[href] h3')).slice(0, 20)) {
                    const a = h3.closest('a[href]');
                    const href = a?.href || '';
                    if (!href || href.includes('google.com/search') || href.includes('accounts.google.') || href.includes('support.google.')) continue;
                    const card = h3.closest('div[data-hveid], div.g, div');
                    const sn = card?.parentElement?.querySelector('.VwiC3b, [data-sncf], .IsZvec, span');
                    pushItem(h3.innerText || a?.innerText || '', href, sn?.innerText || '', '');
                    if (results.length >= 12) break;
                }
            }
            const abEl = document.querySelector('[data-attrid="wa:/description"], .IZ6rdc, .hgKElc, .Z0LcW');
            if (abEl && cleanText(abEl.innerText)) {
                answerBox = { answer: cleanText(abEl.innerText).slice(0, 500) };
            }
            const kgTitle = document.querySelector('[data-attrid="title"], .kp-header h2, .qrShPb');
            if (kgTitle && cleanText(kgTitle.innerText)) {
                const kgDesc = document.querySelector('[data-attrid="description"] span, .kno-rdesc span');
                knowledgeGraph = {
                    title: cleanText(kgTitle.innerText).slice(0, 120),
                    description: cleanText(kgDesc?.innerText || '').slice(0, 360),
                };
            }
            for (const pq of Array.from(document.querySelectorAll('.related-question-pair, [jsname="yEVEwb"]')).slice(0, 6)) {
                const qText = cleanText(pq.querySelector('span, [role="button"]')?.innerText || pq.innerText || '');
                if (qText && qText.length > 8 && qText.length < 180) {
                    relatedQuestions.push({ question: qText });
                }
            }
        } else if (serpEngine === 'youtube') {
            for (const item of Array.from(document.querySelectorAll('ytd-video-renderer, ytd-reel-item-renderer')).slice(0, 12)) {
                const a = item.querySelector('a#video-title[href], a[href*="/watch?v="], a[href*="/shorts/"]');
                const href = a?.href || '';
                if (!href) continue;
                const ch = cleanText(item.querySelector('#channel-name, ytd-channel-name')?.innerText || '');
                pushItem(a?.innerText || a?.getAttribute('title') || '', href, ch, href, { source: ch || 'youtube.com' });
            }
            if (results.length === 0) {
                for (const a of Array.from(document.querySelectorAll('a[href*="/watch?v="]')).slice(0, 12)) {
                    const titleTxt = cleanText(a.getAttribute('title') || a.innerText || '');
                    if (titleTxt.length < 4) continue;
                    pushItem(titleTxt, a.href, '', a.href, { source: 'youtube.com' });
                }
            }
        } else if (serpEngine === 'google_scholar') {
            for (const item of Array.from(document.querySelectorAll('.gs_r.gs_or.gs_scl')).slice(0, 12)) {
                const a = item.querySelector('.gs_rt a[href]');
                const metaLine = cleanText(item.querySelector('.gs_a')?.innerText || '');
                const sn = cleanText(item.querySelector('.gs_rs')?.innerText || '');
                pushItem(a?.innerText || item.querySelector('.gs_rt')?.innerText || '', a?.href || '', sn, metaLine, { source: metaLine });
            }
        } else if (serpEngine === 'brave') {
            for (const item of Array.from(document.querySelectorAll('#results .snippet[data-type="web"], #results .fdb, #results .snippet')).slice(0, 16)) {
                const a = item.querySelector('a.result-header, a.heading-serpresult, a[href]');
                const sn = item.querySelector('.snippet-description, .snippet-content, .content');
                const cite = item.querySelector('cite, .netloc');
                pushItem(item.querySelector('.title, .snippet-title')?.innerText || a?.innerText || '', a?.href || '', sn?.innerText || '', cite?.innerText || '');
                if (results.length >= 12) break;
            }
        } else if (serpEngine === 'duckduckgo') {
            for (const item of Array.from(document.querySelectorAll('article[data-testid="result"], .result, .web-result')).slice(0, 16)) {
                const a = item.querySelector('a[data-testid="result-title-a"], a.result__a, h2 a[href]');
                const sn = item.querySelector('[data-result="snippet"], .result__snippet');
                pushItem(a?.innerText || '', a?.href || '', sn?.innerText || '', a?.href || '');
                if (results.length >= 12) break;
            }
        } else if (serpEngine === 'bing') {
            for (const li of Array.from(document.querySelectorAll('#b_results li.b_algo, .news-card')).slice(0, 16)) {
                const a = li.querySelector('h2 a[href], .b_title a[href], a.title[href]');
                const desc = li.querySelector('.b_caption p, p, .snippet');
                const cite = li.querySelector('cite, .b_attribution');
                pushItem(a?.innerText || '', a?.href || '', desc?.innerText || '', cite?.innerText || '');
                if (results.length >= 12) break;
            }
        } else if (serpEngine === 'yahoo') {
            for (const li of Array.from(document.querySelectorAll('#web ol li .algo, .dd.algo')).slice(0, 12)) {
                const a = li.querySelector('h3 a[href], a[href]');
                const sn = li.querySelector('.compText, p');
                pushItem(a?.innerText || '', a?.href || '', sn?.innerText || '', a?.href || '');
            }
        } else if (serpEngine === 'yandex') {
            for (const li of Array.from(document.querySelectorAll('li.serp-item')).slice(0, 12)) {
                const a = li.querySelector('a.OrganicTitle-Link, h2 a[href]');
                const sn = li.querySelector('.OrganicTextContentSpan, .text-container');
                pushItem(a?.innerText || '', a?.href || '', sn?.innerText || '', a?.href || '');
            }
        } else if (serpEngine === 'baidu') {
            for (const el of Array.from(document.querySelectorAll('#content_left .result, #content_left .c-container')).slice(0, 12)) {
                const a = el.querySelector('h3 a[href]');
                const sn = el.querySelector('.c-abstract, .content-right_8Zs40, p');
                pushItem(a?.innerText || '', a?.href || '', sn?.innerText || '', a?.href || '');
            }
        } else if (serpEngine === 'startpage') {
            for (const el of Array.from(document.querySelectorAll('.w-gl__result')).slice(0, 12)) {
                const a = el.querySelector('a.w-gl__result-title, a[href]');
                const sn = el.querySelector('.w-gl__description');
                pushItem(a?.innerText || '', a?.href || '', sn?.innerText || '', a?.href || '');
            }
        }

        const headings = results.map(r => `RESULT: ${r.text}`);
        const text = results.map((r, i) => `${i + 1}. ${r.text}\\n   URL: ${r.href}\\n   Snippet: ${r.snippet}`).join('\\n\\n').slice(0, maxTextChars || 5000);
        return {
            url: location.href,
            title: document.title,
            serp_engine: serpEngine,
            headings,
            text: text || cleanText(document.body?.innerText || '').slice(0, maxTextChars || 4000),
            links: includeLinks ? results.map(r => ({ text: r.text, href: r.href, snippet: r.snippet })) : [],
            search_results: results,
            answer_box: answerBox,
            knowledge_graph: knowledgeGraph,
            related_questions: relatedQuestions,
            next_page_available: nextPageAvailable,
            tables: [],
            paragraphs: [],
            sections: [],
            metadata,
            domHit,
        };
    }

    const extractTables = (rootEl) => {
        const tableEls = Array.from((rootEl || document).querySelectorAll('table')).slice(0, 8);
        const out = [];
        for (const tbl of tableEls) {
            const caption = cleanText(tbl.querySelector('caption')?.innerText || '');
            let headers = [];
            const rows = [];
            const trs = Array.from(tbl.querySelectorAll('tr')).slice(0, 40);
            for (let idx = 0; idx < trs.length; idx++) {
                const tr = trs[idx];
                const thCells = Array.from(tr.querySelectorAll('th'));
                const cells = Array.from(tr.querySelectorAll('th, td')).map(c => cleanText(c.innerText)).slice(0, 16);
                if (cells.length === 0 || cells.every(c => !c)) continue;
                if (idx === 0 && thCells.length >= Math.max(1, Math.floor(cells.length / 2)) && headers.length === 0) {
                    headers = cells;
                } else {
                    rows.push(cells);
                }
            }
            if (!headers.length && rows.length >= 2) {
                headers = rows.shift();
            }
            const tfoot = cleanText(tbl.querySelector('tfoot')?.innerText || '');
            if (headers.length || rows.length) {
                out.push({ caption, headers, rows: rows.slice(0, 35), footnote: tfoot });
            }
        }
        return out;
    };

    const chosenRoot = selector
        ? document.querySelector(selector)
        : (document.querySelector('article, main, [role="main"]') || document.body);

    const tables = extractTables(chosenRoot || document);

    let cleanParagraphs = [];
    let mainText = '';
    if (chosenRoot) {
        const clone = chosenRoot.cloneNode(true);
        for (const noise of clone.querySelectorAll('script, style, noscript, svg, nav, footer, aside, [role="navigation"], [aria-hidden="true"], .cookie-banner, #cookie-banner')) {
            noise.remove();
        }
        const blockNodes = Array.from(clone.querySelectorAll('p, li, pre, blockquote, h1, h2, h3, h4'));
        const seen = new Set();
        for (const node of blockNodes) {
            const t = cleanText(node.innerText);
            if (t.length < 20 || seen.has(t)) continue;
            seen.add(t);
            cleanParagraphs.push(t);
            if (cleanParagraphs.length >= 45) break;
        }
        mainText = cleanText(clone.innerText || '');
    }
    if (!mainText && document.body) {
        mainText = cleanText(document.body.innerText || '');
    }

    const headings = Array.from((chosenRoot || document).querySelectorAll('h1,h2,h3'))
      .slice(0, 16)
      .map(h => `${h.tagName}: ${cleanText(h.innerText)}`);
    const links = includeLinks
      ? Array.from((chosenRoot || document).querySelectorAll('a[href]'))
          .slice(0, 20)
          .map(a => ({ text: cleanText(a.innerText).slice(0, 80), href: a.href }))
          .filter(l => l.href && !l.href.startsWith('javascript:'))
      : [];

    return {
        url: location.href,
        title: document.title,
        headings,
        text: mainText.slice(0, maxTextChars || 6000),
        paragraphs: cleanParagraphs,
        tables,
        links,
        search_results: [],
        metadata,
        domHit,
    };
}"""


def _format_tables_preview(tables: list[dict[str, Any]], max_tables: int = 3) -> str:
    if not tables:
        return ""
    blocks: list[str] = ["Tables:"]
    for idx, tbl in enumerate(tables[:max_tables], 1):
        cap = tbl.get("caption")
        headers = tbl.get("headers") or []
        rows = tbl.get("rows") or []
        blocks.append(f"  Table {idx}" + (f" ({cap})" if cap else "") + ":")
        if headers:
            blocks.append("    | " + " | ".join(str(h) for h in headers) + " |")
        for row in rows[:10]:
            blocks.append("    | " + " | ".join(str(c) for c in row) + " |")
        if tbl.get("footnote"):
            blocks.append(f"    Footnote: {tbl['footnote']}")
    return "\n".join(blocks)


def execute_browser_extract_structured(
    args: dict[str, Any],
    *,
    run_id: str,
    worker: str = "Agent-A",
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> dict[str, Any]:
    """
    Navigate (if `url` provided) and extract structured research data (text, tables,
    links, metadata, pagination, challenge status) directly via Obscura CDP.
    """
    init_browser_session(run_id, max_agents=3)
    target_worker = str(args.get("worker") or worker or "Agent-A")
    raw_url = str(args.get("url") or "").strip()
    selector = str(args.get("selector") or "").strip()
    include_links = bool(args.get("include_links", True))
    max_text_chars = int(args.get("max_text_chars", 7000) or 7000)
    wait_until = str(args.get("wait_until") or "domcontentloaded")
    if wait_until not in ("load", "domcontentloaded", "networkidle", "commit"):
        wait_until = "domcontentloaded"

    def _emit(msg: str) -> None:
        if log_fn:
            log_fn(run_id, msg)

    async def _run_on_thread() -> dict[str, Any]:
        tab_key = get_worker_tab_id(run_id, target_worker)
        page = await _OBSCURA_THREAD.get_page(run_id, tab_key)
        page_entry = _OBSCURA_THREAD.get_page_entry(run_id, tab_key)
        action_started_at = time.monotonic()
        http_status: Optional[int] = None

        if raw_url:
            url = _normalize_url(raw_url)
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
                resp = await page.goto(url, wait_until=wait_until, timeout=14000)
                if resp is not None:
                    http_status = int(resp.status)
            except Exception as nav_exc:
                if "timeout" not in str(nav_exc).lower():
                    raise
            cur_low = (page.url or "").lower()
            if "bing.com/search" in cur_low:
                try:
                    await page.wait_for_selector("#b_results li.b_algo, #b_results", timeout=2500)
                except Exception:
                    pass
            elif "google." in cur_low and "/search" in cur_low:
                try:
                    await page.wait_for_selector("#search div.g, #search a h3, #rso a h3, #rso", timeout=2500)
                except Exception:
                    pass
            elif "youtube.com/results" in cur_low:
                try:
                    await page.wait_for_selector("ytd-video-renderer a#video-title, a[href*='/watch?v=']", timeout=2500)
                except Exception:
                    pass
            elif "search.brave.com" in cur_low:
                try:
                    await page.wait_for_selector("#results .snippet, #results .fdb", timeout=2500)
                except Exception:
                    pass
            elif "duckduckgo.com" in cur_low:
                try:
                    await page.wait_for_selector("article[data-testid='result'], .result, .web-result", timeout=2500)
                except Exception:
                    pass

        data = await page.evaluate(
            _STRUCTURED_EXTRACT_JS,
            {
                "selector": selector,
                "includeLinks": include_links,
                "selectors": list(_CHALLENGE_SELECTORS),
                "maxTextChars": max_text_chars,
            },
        )
        shot = await _capture_screenshot_data_url(
            page, entry=page_entry, action_started_at=action_started_at
        )
        update_worker_cursor(
            run_id,
            target_worker,
            "extract",
            str(data.get("url") or page.url),
            x=VIEWPORT_WIDTH * 0.5,
            y=VIEWPORT_HEIGHT * 0.42,
            url=page.url,
            title=str(data.get("title") or page.url),
            screenshot=shot,
            active=True,
            browser_used=True,
        )

        cur_url = str(data.get("url") or page.url)
        title = str(data.get("title") or cur_url)
        text = str(data.get("text") or "")
        dom_hit = str(data.get("domHit") or "")
        challenge_reason = _detect_bot_challenge(cur_url, title, text, dom_hit)
        inaccessible_reason = None
        if challenge_reason:
            inaccessible_reason = f"blocked_captcha:{challenge_reason}"
        elif http_status is not None and http_status >= 400:
            inaccessible_reason = f"http_{http_status}"
        elif not text.strip() and not data.get("tables") and not data.get("search_results"):
            inaccessible_reason = "empty_content"

        _emit(
            f"[BROWSER] {target_worker} extracted {cur_url} "
            f"(tables={len(data.get('tables') or [])}, status={inaccessible_reason or 'ok'})"
        )
        raw_sr = list(data.get("search_results") or [])
        cleaned_sr = []
        for sr in raw_sr:
            item = dict(sr)
            if item.get("href"):
                item["href"] = unwrap_serp_url(str(item["href"]))
            cleaned_sr.append(item)

        raw_links = list(data.get("links") or [])
        cleaned_links = []
        for lnk in raw_links:
            item = dict(lnk)
            if item.get("href"):
                item["href"] = unwrap_serp_url(str(item["href"]))
            cleaned_links.append(item)

        return {
            "ok": inaccessible_reason is None,
            "status": "blocked_captcha" if challenge_reason else ("inaccessible" if inaccessible_reason else "extracted"),
            "reason": inaccessible_reason,
            "http_status": http_status,
            "url": cur_url,
            "title": title,
            "headings": list(data.get("headings") or []),
            "text": text,
            "paragraphs": list(data.get("paragraphs") or []),
            "tables": list(data.get("tables") or []),
            "links": cleaned_links,
            "search_results": cleaned_sr,
            "serp_engine": data.get("serp_engine"),
            "answer_box": data.get("answer_box"),
            "knowledge_graph": data.get("knowledge_graph"),
            "related_questions": list(data.get("related_questions") or []),
            "next_page_available": bool(data.get("next_page_available", False)),
            "metadata": dict(data.get("metadata") or {}),
            "accessed_at": _now_iso(),
        }

    try:
        return _OBSCURA_THREAD.submit(_run_on_thread, timeout=45.0)
    except Exception as exc:
        update_worker_cursor(
            run_id,
            target_worker,
            "error",
            str(exc)[:100],
            active=False,
            browser_used=True,
        )
        _emit(f"[BROWSER] {target_worker} extract error on {raw_url or 'page'}: {exc}")
        return {
            "ok": False,
            "status": "timeout" if "timeout" in str(exc).lower() else "inaccessible",
            "reason": str(exc),
            "http_status": None,
            "url": raw_url or "",
            "title": raw_url or "Error",
            "headings": [],
            "text": "",
            "paragraphs": [],
            "tables": [],
            "links": [],
            "search_results": [],
            "metadata": {},
            "accessed_at": _now_iso(),
        }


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
            nav_low = (page.url or "").lower()
            if "bing.com/search" in nav_low:
                try:
                    await page.wait_for_selector("#b_results li.b_algo, #b_results", timeout=2000)
                except Exception:
                    pass
            elif "google." in nav_low and "/search" in nav_low:
                try:
                    await page.wait_for_selector("#search div.g, #search a h3, #rso a h3, #rso", timeout=2000)
                except Exception:
                    pass
            elif "duckduckgo.com" in nav_low:
                try:
                    await page.wait_for_selector("article[data-testid='result'], .result, .web-result", timeout=2000)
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
                _STRUCTURED_EXTRACT_JS,
                {
                    "selector": selector,
                    "includeLinks": include_links,
                    "selectors": list(_CHALLENGE_SELECTORS),
                    "maxTextChars": 5000,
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
            meta = data.get("metadata") or {}
            meta_parts = [
                f"{k}={meta[k]}"
                for k in ("author", "organization", "published_at", "next_page_url")
                if meta.get(k)
            ]
            tables_str = _format_tables_preview(data.get("tables") or [])
            return (
                f"URL: {data.get('url')}\n"
                f"Title: {data.get('title')}\n"
                + (f"Metadata: {', '.join(meta_parts)}\n" if meta_parts else "")
                + f"Headings:\n{headings_str or '  (none)'}\n\n"
                + (f"{tables_str}\n\n" if tables_str else "")
                + f"Links:\n{links_str or '  (none)'}\n\n"
                + f"Text:\n{data.get('text', '')}"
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
