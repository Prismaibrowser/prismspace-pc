# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
PrismSpace Agent Media Playback, Browser Handoff & OS Control
=============================================================
Routes agent & user media requests safely:
- YouTube & DRM / commercial streaming sites -> opens in the user's system browser.
- Local audio/video files & direct media streams / non-DRM embeds -> plays in-app
  inside PrismSpace's built-in MediaPlayerDock (with HTTP byte-range streaming for
  seeking local files and a one-click "Open in Browser" escape hatch).
- OS media keys -> controls active in-app playback or OS media sessions (playerctl /
  PulseAudio on Linux; Win32 media virtual keys on Windows).
"""

from __future__ import annotations

import asyncio
import mimetypes
import os
import pathlib
import platform
import re
import shutil
import subprocess
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse

MEDIA_TOOLS = frozenset({"play_media", "open_in_browser", "media_control"})

AUDIO_EXTENSIONS: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".m4a": "audio/mp4",
}

VIDEO_EXTENSIONS: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".ogv": "video/ogg",
    ".mkv": "video/x-matroska",
}

DRM_OR_SYSTEM_BROWSER_HOSTS: frozenset[str] = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "youtu.be",
    "open.spotify.com",
    "spotify.com",
    "music.apple.com",
    "tv.apple.com",
    "netflix.com",
    "www.netflix.com",
    "primevideo.com",
    "www.primevideo.com",
    "disneyplus.com",
    "www.disneyplus.com",
    "hulu.com",
    "www.hulu.com",
    "max.com",
    "play.max.com",
    "hbomax.com",
    "www.hbomax.com",
    "tidal.com",
    "listen.tidal.com",
    "deezer.com",
    "www.deezer.com",
    "soundcloud.com",
    "m.soundcloud.com",
    "twitch.tv",
    "www.twitch.tv",
    "pandora.com",
    "www.pandora.com",
    "crunchyroll.com",
    "www.crunchyroll.com",
    "peacocktv.com",
    "www.peacocktv.com",
    "paramountplus.com",
    "www.paramountplus.com",
    "hotstar.com",
    "www.hotstar.com",
    "jiocinema.com",
    "www.jiocinema.com",
    "vimeo.com",
    "player.vimeo.com",
    "dailymotion.com",
    "www.dailymotion.com",
    "bilibili.com",
    "www.bilibili.com",
})

_MEDIA_PLAYBACK_OBJECTIVE_RE = re.compile(
    r"(?:"
    r"\b(?:play|open|find|search(?:\s+and\s+(?:open|play|watch))?|watch|stream|show|put\s+on)\s+"
    r"(?:[\w'&.,-]+\s+){0,5}"
    r"(?:video|videos|song|songs|music|track|tracks|audio|playlist|youtube|clip|movie|podcast|mp3|mp4|wav|webm|flac)\b|"
    r"\blisten\s+to\b|"
    r"\bon\s+(?:youtube|spotify|netflix|soundcloud|twitch|vimeo|dailymotion)\b|"
    r"\b(?:pause|resume)\s+(?:music|song|video|playback|media)\b|"
    r"\b(?:next|previous)\s+(?:song|track)\b|"
    r"\b(?:mute|unmute)\b|"
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be|vimeo\.com|open\.spotify\.com|archive\.org)/"
    r")",
    re.IGNORECASE,
)

_MEDIA_CODING_EXCLUDE_RE = re.compile(
    r"\b(?:build|implement|code|program|develop|create|write)\s+(?:a|an|the)?\s*"
    r"(?:video|audio|music|media)\s+(?:player|app|website|component|editor|streamer|api)\b",
    re.IGNORECASE,
)


def is_media_request_objective(objective: str) -> bool:
    """Return True when the user wants to search/open/play/control video or audio."""
    text = (objective or "").strip()
    if not text or _MEDIA_CODING_EXCLUDE_RE.search(text):
        return False
    return bool(_MEDIA_PLAYBACK_OBJECTIVE_RE.search(text))


_URL_EXTRACT_RE = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)


def extract_best_media_url(text: str) -> Optional[str]:
    """
    Pick the highest-priority real playable/watch URL from text/tool outputs,
    prioritizing YouTube watch links and direct video/audio streams while ignoring search SERP URLs.
    """
    candidates: list[tuple[int, str]] = []
    seen: set[str] = set()
    for raw in _URL_EXTRACT_RE.findall(text or ""):
        url = raw.rstrip(".,;:!?`'\"")
        if url in seen:
            continue
        seen.add(url)
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        # Skip SERP / non-target URLs
        if (
            ("google." in host and path.startswith("/search"))
            or ("bing.com" in host and path.startswith("/search"))
            or ("duckduckgo.com" in host and ("q=" in parsed.query or path.startswith("/html")))
            or ("youtube.com" in host and path.startswith("/results"))
        ):
            continue
        if ("youtube.com" in host and ("/watch" in path or "/shorts/" in path or "/live/" in path)) or "youtu.be" in host:
            candidates.append((100, url))
        elif any(path.endswith(ext) for ext in (*VIDEO_EXTENSIONS, *AUDIO_EXTENSIONS, ".m3u8")):
            candidates.append((95, url))
        elif "archive.org" in host and ("/details/" in path or "/embed/" in path):
            candidates.append((90, url))
        elif host in DRM_OR_SYSTEM_BROWSER_HOSTS:
            candidates.append((80, url))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]

_LOCK = threading.RLock()
_EVENTS: deque[dict[str, Any]] = deque(maxlen=120)
_EVENT_SEQ = 0
_MEDIA_TICKETS: dict[str, dict[str, Any]] = {}
_MAX_TICKETS = 128
_SUBSCRIBERS: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _notify_subscribers_locked() -> None:
    alive: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
    for loop, ev in _SUBSCRIBERS:
        if loop.is_closed():
            continue
        try:
            loop.call_soon_threadsafe(ev.set)
            alive.append((loop, ev))
        except RuntimeError:
            pass
    _SUBSCRIBERS[:] = alive


def subscribe_media_events() -> tuple[asyncio.AbstractEventLoop, asyncio.Event]:
    loop = asyncio.get_running_loop()
    ev = asyncio.Event()
    with _LOCK:
        _SUBSCRIBERS.append((loop, ev))
    return loop, ev


def unsubscribe_media_events(token: tuple[asyncio.AbstractEventLoop, asyncio.Event]) -> None:
    with _LOCK:
        _SUBSCRIBERS[:] = [item for item in _SUBSCRIBERS if item is not token]


def enqueue_media_event(payload: dict[str, Any]) -> dict[str, Any]:
    global _EVENT_SEQ
    with _LOCK:
        _EVENT_SEQ += 1
        event = {
            "seq": _EVENT_SEQ,
            "action_id": f"media-{uuid.uuid4().hex[:10]}",
            "created_at": _now_iso(),
            **payload,
        }
        _EVENTS.append(event)
        _notify_subscribers_locked()
        return dict(event)


def list_media_events(after_seq: int = 0) -> dict[str, Any]:
    with _LOCK:
        items = [dict(ev) for ev in _EVENTS if int(ev.get("seq") or 0) > after_seq]
        return {
            "latest_seq": _EVENT_SEQ,
            "events": items,
        }


def register_local_media_file(path: pathlib.Path) -> tuple[str, str, str]:
    """Issue a bounded opaque ticket for an existing audio/video file."""
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Media file does not exist: {path}")
    ext = resolved.suffix.lower()
    if ext in AUDIO_EXTENSIONS:
        media_type = "audio"
        mime = AUDIO_EXTENSIONS[ext]
    elif ext in VIDEO_EXTENSIONS:
        media_type = "video"
        mime = VIDEO_EXTENSIONS[ext]
    else:
        raise ValueError(
            f"Unsupported local media extension '{ext or '(none)'}'. Supported: {', '.join(sorted({**AUDIO_EXTENSIONS, **VIDEO_EXTENSIONS}))}"
        )

    ticket = uuid.uuid4().hex
    with _LOCK:
        while len(_MEDIA_TICKETS) >= _MAX_TICKETS:
            oldest_key = next(iter(_MEDIA_TICKETS))
            _MEDIA_TICKETS.pop(oldest_key, None)
        _MEDIA_TICKETS[ticket] = {
            "path": str(resolved),
            "mime_type": mime,
            "media_type": media_type,
            "filename": resolved.name,
        }
    return ticket, mime, media_type


def resolve_media_ticket(ticket: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        entry = _MEDIA_TICKETS.get(ticket)
        return dict(entry) if entry else None


def is_drm_or_system_browser_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if host in DRM_OR_SYSTEM_BROWSER_HOSTS:
        return True
    if any(host.endswith(f".{domain}") for domain in ("youtube.com", "spotify.com", "netflix.com", "disneyplus.com", "primevideo.com")):
        return True
    if "amazon." in host and ("/gp/video" in parsed.path.lower() or "/video/" in parsed.path.lower()):
        return True
    return False


def _resolve_candidate_local_path(raw: str, workspace_root: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.lower().startswith("file://"):
        cleaned = cleaned[7:]
        if os.name == "nt" and cleaned.startswith("/") and len(cleaned) > 2 and cleaned[2] == ":":
            cleaned = cleaned[1:]
    p = pathlib.Path(cleaned).expanduser()
    candidates: list[pathlib.Path] = []
    if p.is_absolute():
        candidates.append(p)
    else:
        if workspace_root:
            candidates.append(workspace_root / p)
        home = pathlib.Path.home()
        for sub in ("", "Music", "Videos", "Downloads", "Desktop"):
            base = home / sub if sub else home
            candidates.append(base / p)
    for cand in candidates:
        try:
            if cand.is_file():
                return cand.resolve()
        except OSError:
            continue
    return None


def classify_media_source(
    source: str,
    *,
    title: str = "",
    media_type_hint: Optional[str] = None,
    open_externally: bool = False,
    workspace_root: Optional[pathlib.Path] = None,
) -> dict[str, Any]:
    """
    Decide whether `source` should open in the user's system browser or play in-app.
    """
    raw = (source or "").strip()
    if not raw:
        raise ValueError("Missing media source (URL or file path).")

    lower = raw.lower()
    if lower.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid media URL: {raw}")

        # Upgrade known HTTPS platforms so Tauri's strict https:// check never rejects http:// search links
        if parsed.scheme == "http" and (
            is_drm_or_system_browser_url(raw) or (parsed.hostname or "").lower() == "archive.org"
        ):
            raw = "https://" + raw[len("http://"):]
            parsed = urlparse(raw)

        if open_externally or is_drm_or_system_browser_url(raw):
            return {
                "mode": "external_browser",
                "action": "open_external",
                "external_url": raw,
                "url": raw,
                "media_type": media_type_hint or "external",
                "title": title.strip() or (parsed.hostname or raw),
                "reason": "YouTube and DRM/streaming platforms open in the user's system browser.",
            }

        path_ext = pathlib.PurePosixPath(parsed.path).suffix.lower()
        if path_ext in AUDIO_EXTENSIONS:
            return {
                "mode": "in_app",
                "action": "play",
                "stream_url": raw,
                "external_url": raw,
                "media_type": "audio",
                "mime_type": AUDIO_EXTENSIONS[path_ext],
                "title": title.strip() or pathlib.PurePosixPath(parsed.path).name or raw,
                "source_label": "Direct Audio",
            }
        if path_ext in VIDEO_EXTENSIONS or path_ext == ".m3u8":
            mime = VIDEO_EXTENSIONS.get(path_ext, "application/vnd.apple.mpegurl")
            return {
                "mode": "in_app",
                "action": "play",
                "stream_url": raw,
                "external_url": raw,
                "media_type": "video",
                "mime_type": mime,
                "title": title.strip() or pathlib.PurePosixPath(parsed.path).name or raw,
                "source_label": "Direct Video",
            }

        host = (parsed.hostname or "").lower()
        if host == "archive.org":
            embed_url = raw
            if "/details/" in parsed.path:
                item_id = parsed.path.split("/details/", 1)[1].strip("/")
                if item_id:
                    embed_url = f"https://archive.org/embed/{item_id}"
            return {
                "mode": "in_app",
                "action": "play",
                "stream_url": embed_url,
                "external_url": raw,
                "media_type": "embed",
                "mime_type": "text/html",
                "title": title.strip() or "Internet Archive Media",
                "source_label": "Embed",
            }

        if media_type_hint in ("audio", "video"):
            guessed_mime, _ = mimetypes.guess_type(raw)
            return {
                "mode": "in_app",
                "action": "play",
                "stream_url": raw,
                "external_url": raw,
                "media_type": media_type_hint,
                "mime_type": guessed_mime or (
                    "audio/mpeg" if media_type_hint == "audio" else "video/mp4"
                ),
                "title": title.strip() or (parsed.hostname or raw),
                "source_label": "Web Media",
            }

        return {
            "mode": "external_browser",
            "action": "open_external",
            "external_url": raw,
            "url": raw,
            "media_type": "external",
            "title": title.strip() or (parsed.hostname or raw),
            "reason": "Opening interactive web page in the system browser.",
        }

    local_file = _resolve_candidate_local_path(raw, workspace_root=workspace_root)
    if not local_file:
        raise FileNotFoundError(
            f"Local media file not found: '{raw}'. Pass a valid local audio/video file path or a web URL."
        )

    ticket, mime, detected_type = register_local_media_file(local_file)
    stream_url = f"/api/agent-swarm/media/stream?ticket={ticket}"
    return {
        "mode": "in_app",
        "action": "play",
        "ticket": ticket,
        "stream_url": stream_url,
        "local_path": str(local_file),
        "media_type": detected_type,
        "mime_type": mime,
        "title": title.strip() or local_file.name,
        "source_label": "Local File",
    }


def execute_os_media_control(command: str) -> dict[str, Any]:
    """Execute cross-platform OS-level media transport / volume keys."""
    cmd = (command or "").strip().lower().replace("-", "_")
    valid = {
        "play_pause",
        "play",
        "pause",
        "next",
        "previous",
        "stop",
        "volume_up",
        "volume_down",
        "mute",
    }
    if cmd not in valid:
        raise ValueError(f"Unsupported media command '{command}'. Allowed: {', '.join(sorted(valid))}")

    system = platform.system()
    if system == "Windows":
        vk_map = {
            "play_pause": 0xB3,
            "play": 0xB3,
            "pause": 0xB3,
            "next": 0xB0,
            "previous": 0xB1,
            "stop": 0xB2,
            "volume_up": 0xAF,
            "volume_down": 0xAE,
            "mute": 0xAD,
        }
        vk = vk_map[cmd]
        ps_script = (
            "Add-Type -MemberDefinition '[DllImport(\"user32.dll\")] "
            "public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);' "
            "-Name 'WinMediaKeys' -Namespace 'Prism'; "
            f"[Prism.WinMediaKeys]::keybd_event({vk}, 0, 0, [UIntPtr]::Zero); "
            f"[Prism.WinMediaKeys]::keybd_event({vk}, 0, 2, [UIntPtr]::Zero);"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "Windows media key dispatch failed")
        return {"ok": True, "backend": "windows_vk", "command": cmd}

    if system == "Linux":
        if cmd in ("play_pause", "play", "pause", "next", "previous", "stop"):
            playerctl = shutil.which("playerctl")
            if playerctl:
                sub = "play-pause" if cmd == "play_pause" else cmd
                proc = subprocess.run([playerctl, sub], capture_output=True, text=True, timeout=5)
                if proc.returncode == 0:
                    return {"ok": True, "backend": "playerctl", "command": cmd}
                err = (proc.stderr or proc.stdout or "").strip()
                return {
                    "ok": False,
                    "backend": "playerctl",
                    "command": cmd,
                    "message": err or "No active MPRIS media player found.",
                }
            return {
                "ok": False,
                "backend": "none",
                "command": cmd,
                "message": "playerctl is not installed on this Linux system; in-app media controls still apply inside PrismSpace.",
            }

        wpctl = shutil.which("wpctl")
        if wpctl:
            wp_args = {
                "volume_up": [wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", "5%+"],
                "volume_down": [wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"],
                "mute": [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
            }[cmd]
            proc = subprocess.run(wp_args, capture_output=True, text=True, timeout=5)
            if proc.returncode == 0:
                return {"ok": True, "backend": "wpctl", "command": cmd}

        pactl = shutil.which("pactl")
        if pactl:
            pa_args = {
                "volume_up": [pactl, "set-sink-volume", "@DEFAULT_SINK@", "+5%"],
                "volume_down": [pactl, "set-sink-volume", "@DEFAULT_SINK@", "-5%"],
                "mute": [pactl, "set-sink-mute", "@DEFAULT_SINK@", "toggle"],
            }[cmd]
            proc = subprocess.run(pa_args, capture_output=True, text=True, timeout=5)
            if proc.returncode == 0:
                return {"ok": True, "backend": "pactl", "command": cmd}

        return {
            "ok": False,
            "backend": "none",
            "command": cmd,
            "message": "No supported Linux audio mixer CLI (wpctl/pactl) available.",
        }

    return {"ok": False, "backend": system.lower(), "command": cmd, "message": "Unsupported OS for system media keys."}
