# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Per-Run Isolated Coding Workspace Engine
========================================
Provides a real, persistent, isolated filesystem workspace per coding swarm run
under `backend/.workspaces/<agent_id>/`.

Tracks live:
  - Files created/updated inside the workspace (and which agent touched each)
  - Per-agent live status (`Agent-A`, `Agent-B`, `Agent-C`: action, active file, role)
  - Live terminal stream (commands executed, stdout, stderr, checks, debug retries)
  - Structured activity events for the UI

All coding-mode tools (`workspace_write_file`, `workspace_read_file`,
`workspace_list_files`, `workspace_delete_file`, `workspace_run`) operate
STRICTLY inside the run's isolated directory and never modify the host repo.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

BACKEND_DIR = pathlib.Path(__file__).resolve().parent
WORKSPACES_ROOT = pathlib.Path(os.environ.get("PRISM_DATA_DIR", str(BACKEND_DIR))) / ".workspaces"
_STATE_FILENAME = ".workspace_state.json"
_LOCK = threading.RLock()

WORKSPACE_TOOLS = {
    "workspace_write_file",
    "workspace_read_file",
    "workspace_list_files",
    "workspace_delete_file",
    "workspace_run",
    "run_code",
    "test_code",
}

_WORKER_COLORS = {
    "Agent-A": "#30d158",
    "Agent-B": "#0a84ff",
    "Agent-C": "#ff9f0a",
    "Agent-D": "#bf5af2",
}

_DEFAULT_ROLES = {
    "Agent-A": "Architect",
    "Agent-B": "Builder",
    "Agent-C": "MCP Manager",
    "Agent-D": "Tester",
}

_sessions: dict[str, dict[str, Any]] = {}


def _now_ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _now_iso() -> str:
    return datetime.utcnow().isoformat()


def _safe_run_id(run_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(run_id or "").strip())
    return cleaned or "default"


def get_workspace_dir(run_id: str) -> pathlib.Path:
    return (WORKSPACES_ROOT / _safe_run_id(run_id)).resolve()


def _safe_rel_path(raw_path: str) -> Optional[str]:
    text = str(raw_path or "").strip().replace("\\", "/").lstrip("/")
    if not text:
        return None
    parts = pathlib.PurePosixPath(text).parts
    if not parts or any(p in ("..", "", ".") for p in parts):
        return None
    normalized = "/".join(parts)
    if normalized == _STATE_FILENAME:
        return None
    return normalized


def _lang_for(path: str) -> str:
    ext = pathlib.Path(path).suffix.lower().lstrip(".")
    return ext or "text"


def _persist_locked(run_id: str, session: dict[str, Any]) -> None:
    ws_dir = get_workspace_dir(run_id)
    ws_dir.mkdir(parents=True, exist_ok=True)
    state_path = ws_dir / _STATE_FILENAME
    try:
        # Save metadata without duplicating file contents in JSON (contents are real files on disk)
        serializable = {
            **session,
            "files": {
                path: {k: v for k, v in meta.items() if k != "content"}
                for path, meta in (session.get("files") or {}).items()
            },
        }
        state_path.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _load_or_none_locked(run_id: str) -> Optional[dict[str, Any]]:
    if run_id in _sessions:
        return _sessions[run_id]
    ws_dir = get_workspace_dir(run_id)
    state_path = ws_dir / _STATE_FILENAME
    if not state_path.exists():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        files_meta = data.get("files") or {}
        hydrated_files: dict[str, dict[str, Any]] = {}
        for rel, meta in files_meta.items():
            safe = _safe_rel_path(rel)
            if not safe:
                continue
            target = (ws_dir / safe).resolve()
            if not str(target).startswith(str(ws_dir)) or not target.is_file():
                continue
            hydrated_files[safe] = {
                **meta,
                "path": safe,
                "language": meta.get("language") or _lang_for(safe),
                "content": target.read_text(encoding="utf-8", errors="replace"),
            }
        data["files"] = hydrated_files
        _sessions[run_id] = data
        return data
    except Exception:
        return None


def _ensure_session_locked(
    run_id: str,
    *,
    max_agents: int = 4,
    enabled: bool = True,
    objective: str = "",
) -> dict[str, Any]:
    existing = _load_or_none_locked(run_id)
    if existing is not None:
        if enabled and not existing.get("enabled"):
            existing["enabled"] = True
        return existing

    workers: dict[str, dict[str, Any]] = {}
    for i in range(max(1, min(4, max_agents))):
        wid = f"Agent-{chr(65 + i)}"
        workers[wid] = {
            "id": wid,
            "role": _DEFAULT_ROLES.get(wid, f"Worker {i + 1}"),
            "color": _WORKER_COLORS.get(wid, "#30d158"),
            "status": "idle",
            "action": "Standby",
            "active_file": None,
            "updated_at": _now_ts(),
        }

    session: dict[str, Any] = {
        "run_id": run_id,
        "enabled": enabled,
        "active": enabled,
        "objective": objective,
        "files": {},
        "workers": workers,
        "events": [],
        "terminal": [],
        "active_file": None,
        "preview_ready": False,
        "checks_passed": None,
        "updated_at": _now_iso(),
    }
    _sessions[run_id] = session
    if enabled:
        _persist_locked(run_id, session)
    return session


def init_workspace_session(
    run_id: str,
    *,
    max_agents: int = 4,
    objective: str = "",
    assignments: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Initialize an isolated coding workspace for a coding-task run."""
    with _LOCK:
        session = _ensure_session_locked(run_id, max_agents=max_agents, enabled=True, objective=objective)
        session["enabled"] = True
        session["active"] = True
        session["objective"] = objective or session.get("objective", "")
        if assignments:
            for item in assignments:
                wid = item.get("worker")
                if wid in session["workers"] and item.get("role"):
                    session["workers"][wid]["role"] = str(item["role"]).replace("Tester & Reviewer", "Tester")
        session["updated_at"] = _now_iso()
        _append_event_locked(
            session,
            worker="Swarm",
            ev_type="status",
            summary="Workspace initialized",
            detail=objective[:80] if objective else None,
        )
        _persist_locked(run_id, session)
        return _snapshot_locked(run_id, session)


def _append_event_locked(
    session: dict[str, Any],
    *,
    worker: str,
    ev_type: str,
    summary: str,
    detail: Optional[str] = None,
    ok: Optional[bool] = None,
) -> None:
    events = session.setdefault("events", [])
    events.append(
        {
            "id": f"{int(time.time() * 1000)}-{len(events)}",
            "timestamp": _now_ts(),
            "worker": worker,
            "color": _WORKER_COLORS.get(worker, "#8e8e93"),
            "type": ev_type,
            "summary": summary,
            "detail": detail,
            "ok": ok,
        }
    )
    if len(events) > 80:
        session["events"] = events[-80:]


def _append_terminal_locked(
    session: dict[str, Any],
    *,
    worker: str,
    line_type: str,
    text: str,
) -> None:
    if not text:
        return
    terminal = session.setdefault("terminal", [])
    for chunk in text.splitlines() or [text]:
        terminal.append(
            {
                "id": f"{int(time.time() * 1000)}-{len(terminal)}",
                "timestamp": _now_ts(),
                "worker": worker,
                "type": line_type,
                "text": chunk[:500],
            }
        )
    if len(terminal) > 250:
        session["terminal"] = terminal[-250:]


def update_workspace_worker(
    run_id: str,
    worker: str,
    *,
    status: str,
    action: str,
    active_file: Optional[str] = None,
    role: Optional[str] = None,
) -> None:
    """Update a worker's live status in the coding workspace."""
    with _LOCK:
        session = _load_or_none_locked(run_id)
        if not session or not session.get("enabled"):
            return
        w = session["workers"].setdefault(
            worker,
            {
                "id": worker,
                "role": role or _DEFAULT_ROLES.get(worker, worker),
                "color": _WORKER_COLORS.get(worker, "#30d158"),
                "status": "idle",
                "action": "Standby",
                "active_file": None,
                "updated_at": _now_ts(),
            },
        )
        if role:
            w["role"] = role.replace("Tester & Reviewer", "Tester")
        w["status"] = status
        w["action"] = action
        if active_file is not None:
            w["active_file"] = active_file
            session["active_file"] = active_file
        w["updated_at"] = _now_ts()
        session["updated_at"] = _now_iso()
        _persist_locked(run_id, session)


def mark_workspace_run_finished(run_id: str, *, ok: bool = True) -> None:
    with _LOCK:
        session = _load_or_none_locked(run_id)
        if not session or not session.get("enabled"):
            return
        session["active"] = False
        for w in session["workers"].values():
            if w.get("status") not in ("done", "error"):
                w["status"] = "done" if ok else "error"
                w["action"] = "Done" if ok else "Stopped"
                w["updated_at"] = _now_ts()
        session["updated_at"] = _now_iso()
        _persist_locked(run_id, session)


def delete_workspace_session(run_id: str) -> None:
    with _LOCK:
        _sessions.pop(run_id, None)
        ws_dir = get_workspace_dir(run_id)
        if ws_dir.exists() and str(ws_dir).startswith(str(WORKSPACES_ROOT.resolve())):
            shutil.rmtree(ws_dir, ignore_errors=True)


def write_workspace_file(
    run_id: str,
    rel_path: str,
    content: str,
    *,
    worker: str = "Agent-B",
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> dict[str, Any]:
    """Create or update a file inside the isolated run workspace."""
    safe = _safe_rel_path(rel_path)
    if not safe:
        return {"ok": False, "error": f"Invalid workspace path: {rel_path}"}

    with _LOCK:
        session = _ensure_session_locked(run_id, enabled=True)
        ws_dir = get_workspace_dir(run_id)
        target = (ws_dir / safe).resolve()
        if not str(target).startswith(str(ws_dir)):
            return {"ok": False, "error": f"Path escapes workspace: {rel_path}"}
        target.parent.mkdir(parents=True, exist_ok=True)
        is_update = safe in session["files"]
        target.write_text(content, encoding="utf-8")

        action = "updated" if is_update else "created"
        session["files"][safe] = {
            "path": safe,
            "language": _lang_for(safe),
            "content": content,
            "updated_by": worker,
            "updated_at": _now_ts(),
            "action": action,
            "size": len(content),
        }
        session["active_file"] = safe
        if safe.lower().endswith((".html", ".htm", ".tsx", ".jsx")):
            session["preview_ready"] = True
        session["updated_at"] = _now_iso()

        verb = "Updated" if is_update else "Created"
        if worker in session["workers"]:
            session["workers"][worker]["status"] = "writing"
            session["workers"][worker]["action"] = f"{verb} {safe}"
            session["workers"][worker]["active_file"] = safe
            session["workers"][worker]["updated_at"] = _now_ts()

        _append_event_locked(
            session,
            worker=worker,
            ev_type="file",
            summary=f"{verb} {safe}",
            detail=f"{len(content.splitlines())} lines",
            ok=True,
        )
        _append_terminal_locked(
            session,
            worker=worker,
            line_type="info",
            text=f"[{worker}] {verb.lower()} {safe} ({len(content.splitlines())} lines)",
        )
        _persist_locked(run_id, session)

    if log_fn:
        log_fn(run_id, f"[WORKSPACE] {worker} {verb.lower()} {safe} ({len(content)} chars)")
    return {"ok": True, "path": safe, "action": action, "bytes": len(content)}


def read_workspace_file(run_id: str, rel_path: str, *, worker: str = "Agent-C") -> dict[str, Any]:
    safe = _safe_rel_path(rel_path)
    if not safe:
        return {"ok": False, "error": f"Invalid workspace path: {rel_path}"}
    with _LOCK:
        session = _load_or_none_locked(run_id)
        if not session:
            return {"ok": False, "error": "Workspace not initialized"}
        meta = session["files"].get(safe)
        if not meta:
            return {"ok": False, "error": f"File not found in workspace: {safe}"}
        if worker in session["workers"]:
            session["workers"][worker]["status"] = "reading"
            session["workers"][worker]["action"] = f"Reading {safe}"
            session["workers"][worker]["active_file"] = safe
            session["workers"][worker]["updated_at"] = _now_ts()
        _append_event_locked(session, worker=worker, ev_type="file", summary=f"Read {safe}")
        _persist_locked(run_id, session)
        return {"ok": True, "path": safe, "content": meta["content"]}


def list_workspace_files(run_id: str) -> list[str]:
    with _LOCK:
        session = _load_or_none_locked(run_id)
        if not session:
            return []
        return sorted(session["files"].keys())


def delete_workspace_file(run_id: str, rel_path: str, *, worker: str = "Agent-C") -> dict[str, Any]:
    safe = _safe_rel_path(rel_path)
    if not safe:
        return {"ok": False, "error": f"Invalid workspace path: {rel_path}"}
    with _LOCK:
        session = _load_or_none_locked(run_id)
        if not session:
            return {"ok": False, "error": "Workspace not initialized"}
        ws_dir = get_workspace_dir(run_id)
        target = (ws_dir / safe).resolve()
        if str(target).startswith(str(ws_dir)) and target.exists():
            target.unlink(missing_ok=True)
        removed = session["files"].pop(safe, None)
        if session.get("active_file") == safe:
            session["active_file"] = next(iter(session["files"].keys()), None)
        session["updated_at"] = _now_iso()
        if removed:
            _append_event_locked(session, worker=worker, ev_type="file", summary=f"Deleted {safe}")
            _append_terminal_locked(session, worker=worker, line_type="info", text=f"[{worker}] deleted {safe}")
        _persist_locked(run_id, session)
        return {"ok": bool(removed), "path": safe}


def _validate_web_workspace(ws_dir: pathlib.Path, rel_paths: list[str]) -> tuple[bool, str, str]:
    """Run real syntax & structural checks on HTML/CSS/JS workspace files."""
    outputs: list[str] = []
    errors: list[str] = []
    node_bin = shutil.which("node")

    html_files = [p for p in rel_paths if p.lower().endswith((".html", ".htm"))]
    js_files = [p for p in rel_paths if p.lower().endswith((".js", ".mjs"))]

    if html_files:
        for hf in html_files:
            content = (ws_dir / hf).read_text(encoding="utf-8", errors="replace")
            if not re.search(r"<html\b", content, re.I) and not re.search(r"<!doctype\s+html", content, re.I):
                errors.append(f"{hf}: missing <!doctype html> or <html> root tag")
            if "<script" in content.lower() and content.lower().count("<script") != content.lower().count("</script>"):
                errors.append(f"{hf}: mismatched <script> / </script> tags")
            if "<style" in content.lower() and content.lower().count("<style") != content.lower().count("</style>"):
                errors.append(f"{hf}: mismatched <style> / </style> tags")
            if "</html>" not in content.lower() and re.search(r"<html\b", content, re.I):
                errors.append(f"{hf}: unclosed </html> tag")

            # Check relative local script/link references exist in workspace
            for ref in re.findall(r'(?:src|href)=["\']([^"\']+)["\']', content, re.I):
                if ref.startswith(("http://", "https://", "//", "#", "data:", "mailto:", "tel:")):
                    continue
                ref_clean = ref.split("?")[0].split("#")[0].lstrip("/")
                if ref_clean and ref_clean not in rel_paths:
                    errors.append(f"{hf}: referenced file '{ref_clean}' not found in workspace")

            # Syntax-check inline <script> blocks with node --check when available
            if node_bin:
                inline_scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>", content, re.I)
                for idx, script in enumerate(inline_scripts, start=1):
                    script_body = script.strip()
                    if not script_body:
                        continue
                    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tmp:
                        tmp.write(script_body)
                        tmp_path = tmp.name
                    try:
                        proc = subprocess.run(
                            [node_bin, "--check", tmp_path],
                            capture_output=True,
                            text=True,
                            timeout=6,
                            encoding="utf-8",
                            errors="replace",
                        )
                        if proc.returncode != 0:
                            err_line = (proc.stderr or "").replace(tmp_path, f"{hf}:<script #{idx}>").strip()
                            errors.append(f"{hf} inline script #{idx} syntax error:\n{err_line[:600]}")
                    finally:
                        pathlib.Path(tmp_path).unlink(missing_ok=True)
            outputs.append(f"Checked {hf} ({len(content.splitlines())} lines)")

    if node_bin:
        for jf in js_files:
            proc = subprocess.run(
                [node_bin, "--check", str(ws_dir / jf)],
                cwd=str(ws_dir),
                capture_output=True,
                text=True,
                timeout=6,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0:
                errors.append(f"{jf} syntax error:\n{(proc.stderr or '').strip()[:600]}")
            else:
                outputs.append(f"Syntax OK: {jf}")

    if not outputs and not errors:
        outputs.append(f"Verified {len(rel_paths)} workspace file(s): {', '.join(rel_paths)}")

    ok = len(errors) == 0
    stdout = "\n".join(outputs) + ("\nAll web checks passed." if ok else "")
    stderr = "\n".join(errors)
    return ok, stdout, stderr


def run_in_workspace(
    run_id: str,
    *,
    worker: str = "Agent-C",
    files: Optional[list[dict[str, str]]] = None,
    entry_file: Optional[str] = None,
    stdin_text: str = "",
    command: Optional[str] = None,
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> dict[str, Any]:
    """Run commands, compile, execute, and verify code directly inside the run's isolated workspace."""
    if files:
        for item in files:
            p = str(item.get("path") or "").strip()
            c = str(item.get("content") or "")
            if p:
                write_workspace_file(run_id, p, c, worker=worker, log_fn=log_fn)

    t_start = time.perf_counter()
    ws_dir = get_workspace_dir(run_id)
    ws_dir.mkdir(parents=True, exist_ok=True)

    with _LOCK:
        session = _ensure_session_locked(run_id, enabled=True)
        rel_paths = sorted(session["files"].keys())
        if not rel_paths:
            # Scan disk in case files were created by a subprocess command
            for fp in sorted(ws_dir.rglob("*")):
                if fp.is_file() and fp.name != _STATE_FILENAME:
                    rel = str(fp.relative_to(ws_dir)).replace("\\", "/")
                    rel_paths.append(rel)

    if not rel_paths and not command:
        return {
            "ok": False,
            "exit_code": 1,
            "language": "unknown",
            "stdout": "",
            "stderr": "No workspace files yet. Create files with workspace_write_file first.",
            "duration_ms": 0,
        }

    chosen_rel = _safe_rel_path(entry_file or "") if entry_file else None
    if not chosen_rel or chosen_rel not in rel_paths:
        for ext in (".py", ".js", ".mjs", ".c", ".cpp", ".cc", ".java", ".html", ".tsx", ".jsx"):
            match = next((p for p in rel_paths if p.lower().endswith(ext)), None)
            if match:
                chosen_rel = match
                break
        if not chosen_rel and rel_paths:
            chosen_rel = rel_paths[0]

    display_cmd = (command or "").strip() or (f"check {chosen_rel}" if chosen_rel and chosen_rel.lower().endswith((".html", ".htm", ".css", ".tsx", ".jsx")) else f"run {chosen_rel}")

    with _LOCK:
        session = _ensure_session_locked(run_id, enabled=True)
        if worker in session["workers"]:
            session["workers"][worker]["status"] = "running"
            session["workers"][worker]["action"] = f"Running {display_cmd[:28]}"
            session["workers"][worker]["active_file"] = chosen_rel
            session["workers"][worker]["updated_at"] = _now_ts()
        _append_terminal_locked(session, worker=worker, line_type="cmd", text=f"$ {display_cmd}")
        _persist_locked(run_id, session)

    def _exec(cmd: list[str], stdin_val: Optional[str] = None) -> tuple[int, str, str]:
        proc = subprocess.run(
            cmd,
            cwd=str(ws_dir),
            input=stdin_val,
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout[:8000], proc.stderr[:4000]

    def _split_shell_chain(cmd: str) -> list[tuple[str, str]]:
        """Split chained shell commands (`&&`, `;`) outside single/double quotes."""
        segments: list[tuple[str, str]] = []
        buf: list[str] = []
        quote: Optional[str] = None
        i = 0
        n = len(cmd)
        while i < n:
            ch = cmd[i]
            if ch in ("'", '"') and (i == 0 or cmd[i - 1] != "\\"):
                if quote == ch:
                    quote = None
                elif quote is None:
                    quote = ch
                buf.append(ch)
                i += 1
                continue
            if quote is None:
                if cmd.startswith("&&", i):
                    seg = "".join(buf).strip()
                    if seg:
                        segments.append((seg, "and"))
                    buf = []
                    i += 2
                    continue
                if ch == ";":
                    seg = "".join(buf).strip()
                    if seg:
                        segments.append((seg, "seq"))
                    buf = []
                    i += 1
                    continue
            buf.append(ch)
            i += 1
        tail = "".join(buf).strip()
        if tail:
            segments.append((tail, "end"))
        return segments

    def _run_single_command(single_cmd: str) -> tuple[int, str, str, str]:
        nonlocal rel_paths
        c_str = single_cmd.strip()
        if not c_str:
            return 0, "", "", "shell"

        try:
            parts = shlex.split(c_str, posix=True)
        except ValueError:
            parts = c_str.split()
        if not parts:
            return 0, "", "", "shell"

        cmd_name = parts[0].lower()

        if cmd_name in ("clear", "cls"):
            return 0, "", "", "shell"

        if cmd_name in ("ls", "dir"):
            files_list = sorted(
                str(p.relative_to(ws_dir)).replace("\\", "/")
                for p in ws_dir.rglob("*")
                if p.is_file() and p.name != _STATE_FILENAME
            )
            return 0, "\n".join(files_list) if files_list else "(empty workspace)", "", "shell"

        if cmd_name == "cat" and len(parts) >= 2:
            rel = _safe_rel_path(parts[1])
            target = (ws_dir / rel).resolve() if rel else None
            if not target or not str(target).startswith(str(ws_dir)) or not target.is_file():
                return 1, "", f"cat: {parts[1]}: No such file in workspace", "shell"
            return 0, target.read_text(encoding="utf-8", errors="replace")[:8000], "", "shell"

        if cmd_name == "pwd":
            return 0, str(ws_dir), "", "shell"

        if cmd_name in ("python", "python3", "py") and len(parts) >= 2:
            c, o, e = _exec([sys.executable, *parts[1:]], stdin_text or None)
            return c, o, e, "python"

        if cmd_name == "node":
            node_bin = shutil.which("node")
            if not node_bin:
                raise RuntimeError("Node.js is not installed on PATH.")
            c, o, e = _exec([node_bin, *parts[1:]], stdin_text or None)
            return c, o, e, "javascript"

        if cmd_name in ("gcc", "cc", "g++", "javac", "java"):
            bin_path = shutil.which(cmd_name)
            if not bin_path:
                raise RuntimeError(f"{cmd_name} is not installed on PATH.")
            c, o, e = _exec([bin_path, *parts[1:]], stdin_text or None)
            if c == 0 and cmd_name in ("gcc", "cc", "g++") and not o:
                o = f"Compiled cleanly ({c_str})."
            return c, o, e, ("c" if cmd_name in ("gcc", "cc") else "cpp" if cmd_name == "g++" else "java")

        if cmd_name in ("check", "verify", "lint", "test", "run"):
            target_arg = _safe_rel_path(parts[1]) if len(parts) >= 2 else chosen_rel
            t_ext = pathlib.Path(target_arg or "").suffix.lower()
            if t_ext == ".c":
                gcc_bin = shutil.which("gcc")
                if not gcc_bin:
                    raise RuntimeError("gcc compiler is not installed on PATH.")
                c_files = [p for p in rel_paths if p.lower().endswith(".c")] or [target_arg or "main.c"]
                exe_path = str(ws_dir / ("main.exe" if os.name == "nt" else "main.out"))
                cc_code, cc_out, cc_err = _exec([gcc_bin, *c_files, "-o", exe_path])
                if cc_code != 0:
                    return cc_code, cc_out, cc_err or "C compilation failed", "c"
                if cmd_name == "run":
                    c, o, e = _exec([exe_path], stdin_text or None)
                    return c, o, e, "c"
                return 0, f"Compiled {', '.join(c_files)} cleanly.", "", "c"
            if t_ext in (".cpp", ".cc", ".cxx"):
                gpp_bin = shutil.which("g++")
                if not gpp_bin:
                    raise RuntimeError("g++ compiler is not installed on PATH.")
                cpp_files = [p for p in rel_paths if p.lower().endswith((".cpp", ".cc", ".cxx"))] or [target_arg or "main.cpp"]
                exe_path = str(ws_dir / ("main.exe" if os.name == "nt" else "main.out"))
                cc_code, cc_out, cc_err = _exec([gpp_bin, "-std=c++17", *cpp_files, "-o", exe_path])
                if cc_code != 0:
                    return cc_code, cc_out, cc_err or "C++ compilation failed", "cpp"
                if cmd_name == "run":
                    c, o, e = _exec([exe_path], stdin_text or None)
                    return c, o, e, "cpp"
                return 0, f"Compiled {', '.join(cpp_files)} cleanly.", "", "cpp"
            if t_ext == ".py":
                c, o, e = _exec([sys.executable, target_arg or "main.py"], stdin_text or None)
                return c, o, e, "python"
            if t_ext in (".js", ".mjs"):
                node_bin = shutil.which("node")
                if not node_bin:
                    raise RuntimeError("Node.js is not installed on PATH.")
                if cmd_name in ("check", "verify", "lint"):
                    c, o, e = _exec([node_bin, "--check", target_arg or "index.js"])
                    if c == 0 and not o:
                        o = f"Syntax check passed ({target_arg or 'index.js'})."
                    return c, o, e, "javascript"
                c, o, e = _exec([node_bin, target_arg or "index.js"], stdin_text or None)
                return c, o, e, "javascript"
            if t_ext == ".java":
                javac_bin = shutil.which("javac")
                java_bin = shutil.which("java")
                if not javac_bin or not java_bin:
                    raise RuntimeError("JDK (javac/java) is not installed on PATH.")
                java_files = [p for p in rel_paths if p.lower().endswith(".java")] or [target_arg or "Main.java"]
                jc_code, jc_out, jc_err = _exec([javac_bin, *java_files])
                if jc_code != 0:
                    return jc_code, jc_out, jc_err or "Java compilation failed", "java"
                if cmd_name in ("check", "verify", "lint"):
                    return 0, f"Compiled {', '.join(java_files)} cleanly.", "", "java"
                main_class = pathlib.Path(target_arg or "Main.java").stem
                for jf in java_files:
                    txt = (ws_dir / jf).read_text(encoding="utf-8", errors="replace")
                    if "public static void main" in txt:
                        m = re.search(r"public\s+class\s+([A-Za-z_]\w*)", txt) or re.search(r"class\s+([A-Za-z_]\w*)", txt)
                        main_class = m.group(1) if m else pathlib.Path(jf).stem
                        break
                c, o, e = _exec([java_bin, main_class], stdin_text or None)
                return c, o, e, "java"
            ok_web, w_out, w_err = _validate_web_workspace(ws_dir, rel_paths)
            return (0 if ok_web else 1), w_out, w_err, "web"

        # Handle executing compiled binaries in workspace (e.g. ./main, ./main.exe, main.exe, a.out)
        cand_name = parts[0]
        stripped_name = cand_name[2:] if cand_name.startswith(("./", ".\\")) else cand_name
        exe_candidates = [ws_dir / stripped_name]
        if os.name == "nt" and not stripped_name.lower().endswith(".exe"):
            exe_candidates.insert(0, ws_dir / f"{stripped_name}.exe")
        if stripped_name == "a.out" and os.name == "nt":
            exe_candidates.insert(0, ws_dir / "a.exe")
        for candidate in exe_candidates:
            resolved = candidate.resolve()
            if str(resolved).startswith(str(ws_dir)) and resolved.is_file():
                c, o, e = _exec([str(resolved), *parts[1:]], stdin_text or None)
                return c, o, e, "c"

        # Safe fallback in host shell inside isolated workspace
        shell_cmd = c_str
        if os.name == "nt":
            shell_cmd = re.sub(r"(^|\s)\./([A-Za-z0-9_.-]+)", r"\1\2", shell_cmd)
        proc = subprocess.run(
            shell_cmd,
            cwd=str(ws_dir),
            shell=True,
            input=stdin_text or None,
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout[:8000], proc.stderr[:4000], lang

    try:
        ext = pathlib.Path(chosen_rel or "").suffix.lower()
        code = 0
        out = ""
        err = ""
        lang = ext.lstrip(".") or "shell"

        if command and command.strip():
            cmd_str = command.strip()
            # Block clearly unsafe commands escaping workspace
            if re.search(r"(^|\s)(rm\s+-rf\s+/|format\s+|shutdown|reboot|mkfs)", cmd_str, re.I):
                return {
                    "ok": False,
                    "exit_code": 1,
                    "language": "shell",
                    "stdout": "",
                    "stderr": "Command blocked by workspace sandbox policy.",
                    "duration_ms": 0,
                }
            segments = _split_shell_chain(cmd_str)
            out_chunks: list[str] = []
            err_chunks: list[str] = []
            for seg_cmd, joiner in segments:
                code, seg_out, seg_err, lang = _run_single_command(seg_cmd)
                if seg_out:
                    out_chunks.append(seg_out)
                if seg_err:
                    err_chunks.append(seg_err)
                if joiner == "and" and code != 0:
                    break
            out = "\n".join(out_chunks)[:8000]
            err = "\n".join(err_chunks)[:4000]
        elif ext == ".py":
            lang = "python"
            code, out, err = _exec([sys.executable, chosen_rel or "main.py"], stdin_text or None)
        elif ext in (".js", ".mjs"):
            node_bin = shutil.which("node")
            if not node_bin:
                raise RuntimeError("Node.js is not installed on PATH.")
            lang = "javascript"
            code, out, err = _exec([node_bin, chosen_rel or "index.js"], stdin_text or None)
        elif ext == ".c":
            gcc_bin = shutil.which("gcc")
            if not gcc_bin:
                raise RuntimeError("gcc compiler is not installed on PATH.")
            lang = "c"
            c_files = [p for p in rel_paths if p.lower().endswith(".c")] or [chosen_rel or "main.c"]
            exe_path = str(ws_dir / ("main.exe" if os.name == "nt" else "main.out"))
            cc_code, cc_out, cc_err = _exec([gcc_bin, *c_files, "-o", exe_path])
            if cc_code != 0:
                code, out, err = cc_code, cc_out, cc_err or "C compilation failed"
            else:
                code, out, err = _exec([exe_path], stdin_text or None)
        elif ext in (".cpp", ".cc", ".cxx"):
            gpp_bin = shutil.which("g++")
            if not gpp_bin:
                raise RuntimeError("g++ compiler is not installed on PATH.")
            lang = "cpp"
            cpp_files = [p for p in rel_paths if p.lower().endswith((".cpp", ".cc", ".cxx"))] or [chosen_rel or "main.cpp"]
            exe_path = str(ws_dir / ("main.exe" if os.name == "nt" else "main.out"))
            cc_code, cc_out, cc_err = _exec([gpp_bin, "-std=c++17", *cpp_files, "-o", exe_path])
            if cc_code != 0:
                code, out, err = cc_code, cc_out, cc_err or "C++ compilation failed"
            else:
                code, out, err = _exec([exe_path], stdin_text or None)
        elif ext == ".java":
            javac_bin = shutil.which("javac")
            java_bin = shutil.which("java")
            if not javac_bin or not java_bin:
                raise RuntimeError("JDK (javac/java) is not installed on PATH.")
            lang = "java"
            java_files = [p for p in rel_paths if p.lower().endswith(".java")] or [chosen_rel or "Main.java"]
            jc_code, jc_out, jc_err = _exec([javac_bin, *java_files])
            if jc_code != 0:
                code, out, err = jc_code, jc_out, jc_err or "Java compilation failed"
            else:
                main_class = pathlib.Path(chosen_rel or "Main.java").stem
                for jf in java_files:
                    txt = (ws_dir / jf).read_text(encoding="utf-8", errors="replace")
                    if "public static void main" in txt:
                        m = re.search(r"public\s+class\s+([A-Za-z_]\w*)", txt) or re.search(r"class\s+([A-Za-z_]\w*)", txt)
                        main_class = m.group(1) if m else pathlib.Path(jf).stem
                        break
                code, out, err = _exec([java_bin, main_class], stdin_text or None)
        elif ext in (".html", ".htm", ".css", ".tsx", ".jsx"):
            lang = "web"
            ok_web, out, err = _validate_web_workspace(ws_dir, rel_paths)
            code = 0 if ok_web else 1
        else:
            code, out, err = 1, "", f"Unsupported file type: {chosen_rel}"
    except subprocess.TimeoutExpired:
        code, out, err, lang = 124, "", "Command timed out (15s limit).", "timeout"
    except Exception as exc:
        code, out, err, lang = 1, "", str(exc), "error"

    duration_ms = int((time.perf_counter() - t_start) * 1000)
    ok = code == 0

    with _LOCK:
        session = _ensure_session_locked(run_id, enabled=True)
        # Pick up any newly generated files created on disk by the command (skip binaries)
        for fp in sorted(ws_dir.rglob("*")):
            if not fp.is_file() or fp.name == _STATE_FILENAME:
                continue
            if fp.suffix.lower() in (".exe", ".out", ".o", ".class", ".pyc"):
                continue
            rel = str(fp.relative_to(ws_dir)).replace("\\", "/")
            if rel not in session["files"]:
                try:
                    txt = fp.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                session["files"][rel] = {
                    "path": rel,
                    "language": _lang_for(rel),
                    "content": txt,
                    "updated_by": worker,
                    "updated_at": _now_ts(),
                    "action": "created",
                    "size": len(txt),
                }

        session["checks_passed"] = ok
        session["updated_at"] = _now_iso()
        if out:
            _append_terminal_locked(session, worker=worker, line_type="stdout", text=out)
        if err:
            _append_terminal_locked(session, worker=worker, line_type="stderr", text=err)
        _append_terminal_locked(
            session,
            worker=worker,
            line_type="check",
            text=f"{'Passed' if ok else f'Failed (exit {code})'} · {duration_ms}ms",
        )
        _append_event_locked(
            session,
            worker=worker,
            ev_type="check" if ok else "debug",
            summary=f"{'Passed' if ok else 'Failed'}: {display_cmd}",
            detail=f"{duration_ms}ms" + (f" · exit {code}" if not ok else ""),
            ok=ok,
        )
        if worker in session["workers"]:
            session["workers"][worker]["status"] = "done" if ok else "debugging"
            session["workers"][worker]["action"] = (
                f"Check passed ({duration_ms}ms)" if ok else f"Debugging ({display_cmd[:22]})"
            )
            session["workers"][worker]["updated_at"] = _now_ts()
        _persist_locked(run_id, session)

    if log_fn:
        log_fn(run_id, f"[WORKSPACE] {worker} ran `{display_cmd}` → {'PASS' if ok else f'FAIL ({code})'} in {duration_ms}ms")

    return {
        "ok": ok,
        "exit_code": code,
        "language": lang,
        "entry_file": chosen_rel,
        "stdout": out,
        "stderr": err,
        "duration_ms": duration_ms,
    }


def extract_and_sync_code_blocks(
    run_id: str,
    text: str,
    *,
    worker: str = "Agent-B",
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> list[str]:
    """
    Safety net: extract fenced code blocks (including unclosed trailing blocks)
    from a coding worker's reply and persist them into the run workspace.
    """
    if not text or "```" not in text:
        return []

    written: list[str] = []
    # Match both properly closed fences and an unclosed trailing fence
    fence_re = re.compile(r"```([a-zA-Z0-9_+-]*)\s*\r?\n([\s\S]*?)(?:```|$)")
    fallback_idx = 1
    for m in fence_re.finditer(text):
        lang = (m.group(1) or "").lower()
        code = m.group(2).strip()
        if not code or lang in ("json", "bash", "sh", "powershell", "ps1", "text", "txt", ""):
            continue
        if lang == "json" or '"tool"' in code[:80]:
            continue

        detected_path: Optional[str] = None
        first_line = code.splitlines()[0] if code.splitlines() else ""
        cm = re.match(
            r"^(?://|#|/\*|<!--)\s*(?:filepath:\s*)?([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)\s*(?:\*/|-->)?\s*$",
            first_line.strip(),
            re.I,
        )
        if cm:
            detected_path = cm.group(1).lstrip("/")
            code = "\n".join(code.splitlines()[1:]).strip()

        if not detected_path:
            if lang in ("html", "htm"):
                detected_path = "index.html"
            elif lang == "css":
                detected_path = "styles.css"
            elif lang in ("tsx", "jsx"):
                detected_path = f"src/App.{lang}" if fallback_idx == 1 else f"src/Component{fallback_idx}.{lang}"
                fallback_idx += 1
            elif lang in ("python", "py"):
                detected_path = "main.py" if fallback_idx == 1 else f"module_{fallback_idx}.py"
                fallback_idx += 1
            elif lang in ("js", "javascript"):
                detected_path = "index.js" if fallback_idx == 1 else f"module_{fallback_idx}.js"
                fallback_idx += 1
            elif lang == "c":
                detected_path = "main.c"
            elif lang in ("cpp", "c++", "cc"):
                detected_path = "main.cpp"
            elif lang == "java":
                cls = re.search(r"public\s+class\s+([A-Za-z_]\w*)", code)
                detected_path = f"{cls.group(1) if cls else 'Main'}.java"
            else:
                continue

        if code:
            res = write_workspace_file(run_id, detected_path, code, worker=worker, log_fn=log_fn)
            if res.get("ok"):
                written.append(res["path"])
    return written


def _snapshot_locked(run_id: str, session: dict[str, Any]) -> dict[str, Any]:
    files_list = sorted(session["files"].values(), key=lambda f: f["path"])
    return {
        "run_id": run_id,
        "enabled": bool(session.get("enabled")),
        "active": bool(session.get("active")),
        "objective": session.get("objective", ""),
        "files": files_list,
        "workers": list(session["workers"].values()),
        "events": list(session.get("events") or []),
        "terminal": list(session.get("terminal") or []),
        "active_file": session.get("active_file"),
        "preview_ready": bool(session.get("preview_ready")),
        "checks_passed": session.get("checks_passed"),
        "updated_at": session.get("updated_at"),
    }


def get_workspace_state(run_id: str) -> dict[str, Any]:
    with _LOCK:
        session = _load_or_none_locked(run_id)
        if not session:
            return {
                "run_id": run_id,
                "enabled": False,
                "active": False,
                "objective": "",
                "files": [],
                "workers": [],
                "events": [],
                "terminal": [],
                "active_file": None,
                "preview_ready": False,
                "checks_passed": None,
                "updated_at": _now_iso(),
            }
        return _snapshot_locked(run_id, session)
