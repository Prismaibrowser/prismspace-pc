# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Hive Multi-Agent Backend Bridge
================================
A FastAPI server that sits between the PrismSpace Next.js frontend and the
aden-hive/hive Python runtime. Exposes a clean REST + SSE API so the
browser dashboard can control and observe Hive agent runs.

Run with:
    python muliti-agent.py          # development (auto-reload)
    uvicorn muliti-agent:app        # production

Requires: fastapi, uvicorn, hive (from aden-hive/hive clone)
"""

from __future__ import annotations

import asyncio
import contextvars
import glob
import hmac
import httpx
import json
import os
import pathlib
import re
import shlex
import sqlite3
import subprocess
import time
import uuid
import shutil
import stat
from urllib.parse import parse_qs, urlparse
from datetime import datetime
from typing import AsyncGenerator, Optional

from dotenv import load_dotenv
from execution_plan import (
    build_initial_execution_plan,
    finalize_plan_steps,
    merge_followup_execution_plan,
    update_plan_step,
)
from langgraph_swarm import (
    append_run_log,
    delete_run_record,
    list_checkpoints,
    load_persisted_state,
    run_or_resume_swarm_graph,
    save_run_record,
)
from fastapi import FastAPI, HTTPException, BackgroundTasks, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from os_tools import DESTRUCTIVE_OS_TOOLS, execute_os_tool
from observability import install_metrics
from ollama_provider import (
    DEFAULT_OLLAMA_BASE_URL,
    OllamaError,
    cancel_ollama_pull,
    fetch_ollama_status,
    get_ollama_pull_job,
    call_ollama_chat,
    start_ollama_pull,
)
from voice_service import (
    VoiceError,
    VoiceModelMissingError,
    VoiceRuntimeUnavailableError,
    cancel_voice_model_install,
    check_personaplex_status,
    classify_prism_voice_route,
    delete_voice_model,
    get_turn_recorder,
    get_voice_install_job,
    get_voice_status,
    get_wake_word_service,
    list_audio_input_devices,
    play_wav_native,
    start_voice_model_install,
    stop_wav_native,
    synthesize_speech_wav,
    transcribe_audio_bytes,
    unload_voice_models,
)
from browser_agent import (
    BROWSER_TOOLS,
    delete_browser_session,
    execute_browser_tool,
    get_browser_state,
    get_search_runtime_config,
    init_browser_session,
    mark_browser_run_finished,
    optimize_search_query,
    shutdown_browser_engine,
    subscribe_browser_updates,
    unsubscribe_browser_updates,
    update_search_runtime_config,
    update_worker_cursor,
)
from search_adapter import (
    SearchRequest,
    execute_multi_engine_search,
    execute_structured_search,
    extract_structured_page,
    get_search_provider_status,
)
from workspace_agent import (
    WORKSPACE_TOOLS,
    delete_workspace_file,
    delete_workspace_session,
    extract_and_sync_code_blocks,
    get_workspace_state,
    init_workspace_session,
    list_workspace_files,
    mark_workspace_run_finished,
    read_workspace_file,
    run_in_workspace,
    update_workspace_worker,
    write_workspace_file,
)
from oauth_state import consume_result, store_result
from runtime_paths import data_dir, resource_dir
from desktop_scraper import ScrapeError, scrape_docs as scrape_desktop_docs, scrape_result_to_csv
from desktop_mcp_config import normalize_desktop_mcp_servers
from legacy_data_migration import MigrationError, import_legacy_directory
from media_tools import (
    MEDIA_TOOLS,
    classify_media_source,
    enqueue_media_event,
    execute_os_media_control,
    extract_best_media_url,
    is_media_request_objective,
    list_media_events,
    resolve_media_ticket,
    subscribe_media_events,
    unsubscribe_media_events,
)
from document_pipeline import (
    DOCUMENT_TOOLS,
    detect_document_generation_type,
    get_document_state,
    regenerate_document_artifact,
    run_document_pipeline,
    subscribe_document_updates,
    unsubscribe_document_updates,
)
from research_engine import (
    assemble_research_dossier,
    build_research_plan,
    extract_uploaded_file_to_source,
    format_dossier_for_llm,
    recover_json_object,
    run_obscura_research,
)
import user_secrets

# ML Model Inference
try:
    from model_inference import (
        analyze_request as _ml_analyze,
        get_status as _ml_status,
        plan_swarm_tasks as _plan_swarm_tasks,
        get_orpo_status as _orpo_status,
        score_agent_output as _orpo_score,
        get_orpo_avoidance_context as _orpo_avoidance,
        record_orpo_mistake as _orpo_record_mistake,
        record_orpo_run_outcome as _orpo_record_outcome,
        record_orpo_feedback as _orpo_record_feedback,
        list_orpo_mistakes as _orpo_list_mistakes,
        list_orpo_preferences as _orpo_list_preferences,
        redact_orpo_text as _orpo_redact,
        record_orpo_trace_event as _orpo_record_trace,
        get_orpo_run_trace as _orpo_get_trace,
        list_orpo_traced_runs as _orpo_list_traced_runs,
        evaluate_orpo_run as _orpo_evaluate_run,
        run_orpo_replay as _orpo_run_replay,
        propose_orpo_candidate as _orpo_propose_candidate,
        promote_orpo_candidate as _orpo_promote_candidate,
        reject_orpo_candidate as _orpo_reject_candidate,
        run_orpo_dry_run_training as _orpo_dry_run_training,
        get_orpo_dashboard as _orpo_dashboard,
        evaluate_typed_decision as _evaluate_typed_decision,
        get_decision_engine_status as _get_decision_engine_status,
    )
    from decision_engine import classify_execution_failure as _classify_failure
    from distilled_decision_model import reset_active_distilled_weights as _reset_active_distilled_weights
    from typed_decision_adapter import (
        cancel_laya_download_job as _cancel_laya_download_job,
        delete_laya_model as _delete_laya_model,
        get_laya_download_job as _get_laya_download_job,
        import_laya_weights as _import_laya_weights,
        import_laya_weights_bytes as _import_laya_weights_bytes,
        list_laya_models as _list_laya_models,
        start_laya_model_download as _start_laya_model_download,
    )
    _ML_AVAILABLE = True
except ImportError:
    _ML_AVAILABLE = False
    def _evaluate_typed_decision(objective, **kwargs): return None
    def _get_decision_engine_status(config=None): return {"config": {"enabled": False}, "laya": {"status": "not_installed"}, "stats": {}}
    def _classify_failure(err_text, *, remaining_retries=1, provider=""):
        return type("RetryFallback", (), {"should_retry": remaining_retries > 0, "retry_recommendation": "retry_corrected_plan" if remaining_retries > 0 else "no_retry", "failure_class": "unknown", "reason": str(err_text)[:120]})()
    def _ml_analyze(text): return None
    def _ml_status(): return {"loaded": False, "models_count": 0, "models": []}
    def _orpo_status(): return {"active_mode": "unavailable", "stats": {}}
    def _orpo_score(objective, response, **kwargs):
        return {"score": None, "passed": True, "mode": "unavailable", "issues": [], "feedback": "", "matched_mistakes": []}
    def _orpo_avoidance(objective, **kwargs): return {"matches": [], "guidance_text": "", "count": 0}
    def _orpo_record_mistake(prompt, error_summary, **kwargs): return -1
    def _orpo_record_outcome(run_id, objective, status, result, **kwargs): return {"mistake_id": None, "preference_pairs_created": 0}
    def _orpo_record_feedback(prompt, rating, **kwargs): return {"ok": False, "error": "ORPO unavailable"}
    def _orpo_list_mistakes(query=None, limit=20): return []
    def _orpo_list_preferences(limit=20, **kwargs): return []
    def _orpo_redact(text, **kwargs): return "" if text is None else str(text)
    def _orpo_record_trace(run_id, event_type, **kwargs): return {"run_id": run_id, "event_type": event_type, "error": "ORPO unavailable"}
    def _orpo_get_trace(run_id): return {"run_id": run_id, "summary": None, "steps": [], "step_count": 0, "evaluations": [], "error": "ORPO unavailable"}
    def _orpo_list_traced_runs(limit=25): return []
    def _orpo_evaluate_run(run_id, **kwargs): return {"ok": False, "error": "ORPO unavailable"}
    def _orpo_run_replay(**kwargs): raise RuntimeError("ORPO unavailable")
    def _orpo_propose_candidate(**kwargs): raise RuntimeError("ORPO unavailable")
    def _orpo_promote_candidate(candidate_id, **kwargs): raise RuntimeError("ORPO unavailable")
    def _orpo_reject_candidate(candidate_id, **kwargs): raise RuntimeError("ORPO unavailable")
    def _orpo_dry_run_training(**kwargs): raise RuntimeError("ORPO unavailable")
    def _orpo_dashboard(**kwargs): return {"lifecycle": {"lifecycle_state": "insufficient_data", "splits": {}}, "capabilities": {"live_lora_inference": False}, "status": _orpo_status(), "runs": [], "mistakes": [], "preferences": [], "candidates": [], "training_jobs": []}
    def _plan_swarm_tasks(objective, max_agents=4):
        return {
            "tab_mode": "separate_tabs" if max_agents >= 2 else "same_tab",
            "reason": "Semantic planner unavailable; using default worker layout.",
            "urls": [],
            "clauses": [objective],
            "assignments": [
                {"worker": f"Agent-{chr(65 + i)}", "role": ["Navigator", "Analyst", "MCP Manager", "Verifier"][i], "subtask": objective, "target_url": None, "tab_id": "shared-tab" if max_agents == 1 else f"Agent-{chr(65 + i)}", "tab_label": "Shared Tab" if max_agents == 1 else f"Tab {i + 1}"}
                for i in range(max(1, min(4, max_agents)))
            ],
            "semantic_model": {"backend": "fallback", "index_vectors": 0},
        }

# Per-user Gmail / Google Workspace OAuth (multi-user MCP)
try:
    import google_oauth as _gmail_oauth
    _GMAIL_OAUTH_AVAILABLE = True
except ImportError:
    _GMAIL_OAUTH_AVAILABLE = False
    _gmail_oauth = None  # type: ignore

# Per-user GitHub OAuth (multi-user MCP)
from agent_skills import (
    build_skill_prompt_section,
    delete_custom_skill,
    list_skills,
    read_skill_content,
    save_custom_skill,
)
try:
    import github_oauth as _github_oauth
    _GITHUB_OAUTH_AVAILABLE = True
except ImportError:
    _GITHUB_OAUTH_AVAILABLE = False
    _github_oauth = None  # type: ignore

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

load_dotenv()  # Load API keys from .env


def _allowed_origins() -> list[str]:
    raw = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:3001")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]

app = FastAPI(
    title="Hive Bridge API",
    description="Multi-Agent Harness for PrismSpace – powered by aden-hive/hive",
    version="0.1.2",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def require_desktop_session_token(request: Request, call_next):
    """Protect a packaged loopback API with the token supplied by its launcher."""
    expected_token = os.environ.get("HIVE_DESKTOP_TOKEN", "").strip()
    is_desktop_oauth_callback = (
        os.environ.get("PRISM_DESKTOP_MODE") == "1"
        and request.method == "GET"
        and request.url.path == "/api/auth/google/callback"
    )
    is_valid_media_stream = (
        request.method == "GET"
        and request.url.path == "/api/media/stream"
        and bool(resolve_media_ticket(request.query_params.get("ticket", "")))
    )
    if (
        expected_token
        and request.method != "OPTIONS"
        and request.url.path.startswith("/api/")
        and not is_desktop_oauth_callback
        and not is_valid_media_stream
    ):
        supplied_token = request.headers.get("authorization", "")
        if not supplied_token.startswith("Bearer ") or not hmac.compare_digest(
            supplied_token[7:], expected_token
        ):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)

install_metrics(app)

# ---------------------------------------------------------------------------
# Persistent SQLite store + in-memory cache (restored from LangGraph DB on boot)
# ---------------------------------------------------------------------------

# agent_id -> agent dict
# agent_id -> list of log lines
# agent_id -> sanitized CreateAgentRequest dict
_agents, _logs, _saved_requests = load_persisted_state()
_run_requests: dict[str, "CreateAgentRequest"] = {}

# Per-agent approval and cancellation state. These are intentionally kept out
# of the JSON agent object so API responses remain serializable.
_tool_approval_events: dict[str, asyncio.Event] = {}
_tool_approval_decisions: dict[str, bool] = {}
_tool_approval_locks: dict[str, asyncio.Lock] = {}
_active_operations: dict[str, subprocess.Popen] = {}
_cancelled_operations: set[str] = set()
_active_run_tasks: dict[str, asyncio.Task] = {}
_cancelled_runs: set[str] = set()
_run_generations: dict[str, int] = {}


def _start_agent_task(agent_id: str, coro) -> asyncio.Task:
    """Schedule an agent run task and track it so operators can stop or steer it cleanly."""
    _cancelled_runs.discard(agent_id)
    _cancelled_operations.discard(agent_id)
    _run_generations[agent_id] = _run_generations.get(agent_id, 0) + 1
    existing = _active_run_tasks.get(agent_id)
    if existing and not existing.done():
        existing.cancel()
    task = asyncio.create_task(coro)
    _active_run_tasks[agent_id] = task

    def _cleanup(done_task: asyncio.Task) -> None:
        if _active_run_tasks.get(agent_id) is done_task:
            _active_run_tasks.pop(agent_id, None)
        try:
            done_task.exception()
        except (asyncio.CancelledError, Exception):
            pass

    task.add_done_callback(_cleanup)
    return task

_LEGACY_TOOLS_DIR = os.path.join(os.path.dirname(__file__), "hive", "tools")
TOOLS_DIR = os.environ.get(
    "PRISM_TOOLS_DIR",
    str(data_dir() / "tools") if os.environ.get("PRISM_DATA_DIR") else _LEGACY_TOOLS_DIR,
)
MCP_SERVERS_PATH = os.path.join(TOOLS_DIR, "mcp_servers.json")
TOOLS_ENV_PATH = os.path.join(TOOLS_DIR, ".env")
_MCP_SERVERS_TEMPLATE = resource_dir() / "backend" / "hive" / "tools" / "mcp_servers.json"
if not os.path.exists(MCP_SERVERS_PATH) and _MCP_SERVERS_TEMPLATE.is_file():
    os.makedirs(TOOLS_DIR, exist_ok=True)
    shutil.copy2(_MCP_SERVERS_TEMPLATE, MCP_SERVERS_PATH)

# Workspace root: parent of the backend directory (i.e. prismspace-web/)
WORKSPACE_ROOT = os.environ.get(
    "PRISM_WORKSPACE_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
RUNTIME_EVENTS_PATH = data_dir() / "datasets" / "prismspace_runtime_events.jsonl"

# Hive backend directory (where most filesystem operations should happen by default)
HIVE_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))


_ACTIVE_TELEMETRY_AGENT_ID: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "active_telemetry_agent_id", default=None
)


def _record_provider_usage(
    *,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    increment_calls: bool = False,
) -> None:
    aid = _ACTIVE_TELEMETRY_AGENT_ID.get()
    if not aid:
        return
    a = _agents.get(aid)
    if not a:
        return
    if increment_calls:
        a["provider_calls"] = int(a.get("provider_calls") or 0) + 1
    if isinstance(input_tokens, (int, float)) and input_tokens >= 0:
        prev_in = a.get("tokens_input")
        a["tokens_input"] = (int(prev_in) if isinstance(prev_in, (int, float)) else 0) + int(input_tokens)
    if isinstance(output_tokens, (int, float)) and output_tokens >= 0:
        prev_out = a.get("tokens_output")
        a["tokens_output"] = (int(prev_out) if isinstance(prev_out, (int, float)) else 0) + int(output_tokens)


def _extract_usage_counts(response: Any) -> tuple[Optional[int], Optional[int]]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None, None
    in_tok = getattr(usage, "prompt_tokens", None)
    if in_tok is None:
        in_tok = getattr(usage, "input_tokens", None)
    out_tok = getattr(usage, "completion_tokens", None)
    if out_tok is None:
        out_tok = getattr(usage, "output_tokens", None)
    return (
        int(in_tok) if isinstance(in_tok, (int, float)) else None,
        int(out_tok) if isinstance(out_tok, (int, float)) else None,
    )


def _record_runtime_event(agent: dict, request: "CreateAgentRequest", started: float) -> None:
    """Append a privacy-bounded, redacted training record for a completed PrismSpace run."""
    clean_obj = _orpo_redact(request.objective, max_chars=2000)
    result = _orpo_redact(str(agent.get("result") or ""), max_chars=20_000)
    intelligence = agent.get("intelligence") or {}
    event = {
        "text": clean_obj,
        "objective": clean_obj,
        "selected_agents": intelligence.get("recommended_agent", "general"),
        "provider": request.provider,
        "recommended_provider": intelligence.get("recommended_provider", ""),
        "provider_confidence": intelligence.get("provider_confidence", ""),
        "model": request.model,
        "success": agent.get("status") == "completed",
        "status": agent.get("status"),
        "approval_required": request.human_in_loop,
        "approval_model_prediction": intelligence.get("approval_required", ""),
        "approval_confidence": intelligence.get("approval_confidence", ""),
        "success_prediction": intelligence.get("success_prediction", ""),
        "success_confidence": intelligence.get("success_confidence", ""),
        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        "tokens_input": agent.get("tokens_input"),
        "tokens_output": agent.get("tokens_output"),
        "provider_calls": int(agent.get("provider_calls") or 0),
        "cost_usd": None,
        "retries": int(agent.get("retry_count") or 0),
        "tool_failures": int(agent.get("tool_errors") or 0),
        "reward_score": agent.get("reward_score"),
        "orpo_mode": agent.get("orpo_mode"),
        "workflow_dag": agent.get("selected_agents", []),
        "accepted": result if agent.get("status") == "completed" else "",
        "rejected": result if agent.get("status") != "completed" else "",
        "_source": "prismspace_runtime",
        "recorded_at": datetime.utcnow().isoformat(),
    }
    try:
        RUNTIME_EVENTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with RUNTIME_EVENTS_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        # Telemetry must never make an agent run fail.
        _log(agent.get("id", "runtime"), f"[WARN] Could not persist runtime telemetry: {exc}")

# ---------------------------------------------------------------------------
# Helper: Smart path resolution
# ---------------------------------------------------------------------------

def _resolve_path(raw_path: str, prefer_backend: bool = True) -> pathlib.Path:
    """
    Intelligently resolve a path provided by the LLM.
    Maps virtual `/workspace/...` prefixes to WORKSPACE_ROOT cleanly.
    """
    cleaned = str(raw_path or "").strip()
    ws_norm = cleaned.replace("\\", "/")
    if ws_norm == "/workspace" or ws_norm.startswith("/workspace/"):
        rel = ws_norm[len("/workspace"):].lstrip("/")
        return pathlib.Path(WORKSPACE_ROOT) / rel if rel else pathlib.Path(WORKSPACE_ROOT)

    p = pathlib.Path(cleaned)

    # Already absolute - use as-is
    if p.is_absolute():
        return p

    # Path explicitly mentions backend
    if "backend" in cleaned:
        clean_path = cleaned.replace("backend/", "").replace("backend\\", "")
        return pathlib.Path(HIVE_BACKEND_DIR) / clean_path

    # Common backend-relative paths
    backend_indicators = ["test_", "hive/", ".env", "requirements.txt", "muliti-agent"]
    if any(indicator in cleaned for indicator in backend_indicators):
        return pathlib.Path(HIVE_BACKEND_DIR) / cleaned

    # Default behavior
    if prefer_backend:
        return pathlib.Path(HIVE_BACKEND_DIR) / cleaned
    return pathlib.Path(WORKSPACE_ROOT) / cleaned

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class ChatContextMessage(BaseModel):
    role: str
    content: str


class AttachmentPayload(BaseModel):
    name: str
    mime_type: str = "application/octet-stream"
    size: int = 0
    kind: str = "text"  # "image" | "text" | "binary"
    data_url: Optional[str] = None
    text_content: Optional[str] = None
    base64: Optional[str] = None


class CreateAgentRequest(BaseModel):
    objective: str
    model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"  # NVIDIA NIM
    provider: str = "nvidia"           # nvidia | groq | openai | anthropic | google | openrouter | deepseek | ollama
    api_key: Optional[str] = None      # BYOK user key (never used for ollama)
    ollama_base_url: Optional[str] = None
    max_agents: int = 4
    worker_mode: str = "manual"
    human_in_loop: bool = False
    chat_history: list[ChatContextMessage] = Field(default_factory=list)
    user_id: Optional[str] = None  # per-user Google Workspace MCP owner (Google sub)
    github_user_id: Optional[str] = None  # per-user GitHub MCP owner (GitHub id)
    worker_models: list[dict[str, str]] = Field(default_factory=list)
    selected_skills: list[str] = Field(default_factory=list)
    decision_config: Optional[dict] = None
    search_config: Optional[dict] = None
    attachments: list[AttachmentPayload] = Field(default_factory=list)
    document_template: Optional[str] = None


class ApproveAgentRequest(BaseModel):
    approved: bool
    message: Optional[str] = None


class ReplyAgentRequest(BaseModel):
    message: str = ""
    attachments: list[AttachmentPayload] = Field(default_factory=list)
    api_key: Optional[str] = None
    worker_models: list[dict[str, str]] = Field(default_factory=list)


class ResumeAgentRequest(BaseModel):
    checkpoint_id: Optional[str] = None
    api_key: Optional[str] = None
    worker_models: list[dict[str, str]] = Field(default_factory=list)


class McpTokenRequest(BaseModel):
    server_name: Optional[str] = None
    env_key: str
    token: str


class McpTokenRemoveRequest(BaseModel):
    server_name: Optional[str] = None
    env_key: str


# ---------------------------------------------------------------------------
# Helper: emit a log line to the in-memory log ring
# ---------------------------------------------------------------------------

def _log(agent_id: str, message: str) -> None:
    timestamp = datetime.utcnow().strftime("%H:%M:%S")
    entry = f"[{timestamp}] {message}"
    _logs.setdefault(agent_id, []).append(entry)
    try:
        append_run_log(agent_id, entry)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# LLM API call helpers
# ---------------------------------------------------------------------------

def _load_tools_env() -> dict:
    """Load environment variables from the tools .env file."""
    if os.environ.get("PRISM_DESKTOP_MODE") == "1":
        try:
            return user_secrets.load_secrets()
        except Exception:
            return {}
    env_vars: dict = {}
    try:
        with open(TOOLS_ENV_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                env_vars[key.strip()] = val.strip()
    except FileNotFoundError:
        pass
    return env_vars


def _mask_token(value: str) -> str:
    if len(value) <= 8:
        return "••••"
    return f"{value[:4]}...{value[-4:]}"


DEFAULT_MCP_SERVERS = {
    "google_drive": {
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-gdrive"],
        "description": "Search, read, create, and manage Google Docs, Sheets, Slides, and Drive folder structures.",
        "env": {"GOOGLE_DRIVE_CREDENTIALS": "${GOOGLE_DRIVE_CREDENTIALS}"},
    },
    "gmail": {
        "transport": "stdio",
        "command": "python",
        "args": ["google_oauth.py"],
        "description": "Read, draft, search, and send emails, process incoming notifications, and manage threads via Google OAuth.",
        "env": {"GMAIL_CLIENT_SECRET": "${GMAIL_CLIENT_SECRET}"},
    },
    "github": {
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "description": "Access repositories, code trees, pull requests, issues, commits, branches, and code reviews.",
        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_PERSONAL_ACCESS_TOKEN}"},
    },
    "filesystem": {
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
        "description": "Local sandboxed workspace filesystem access: search, read, write, edit, and inspect directory trees.",
        "env": {"ALLOWED_DIRECTORIES": "${ALLOWED_DIRECTORIES}"},
    },
    "terminal": {
        "transport": "in-process",
        "command": "internal",
        "args": [],
        "description": "Run approved shell commands in the local workspace for search, builds, scripts, and file operations.",
        "env": {},
    },
    "sqlite": {
        "transport": "in-process",
        "command": "internal",
        "args": [],
        "description": "Structured local relational storage for persistence, telemetry, and fast queryable tables.",
        "env": {"SQLITE_DB_PATH": "${SQLITE_DB_PATH}"},
    },
    "memory": {
        "transport": "in-process",
        "command": "internal",
        "args": [],
        "description": "Cross-session key-value memory store for persisting facts, user preferences, and intermediate results.",
        "env": {},
    },
    "browser": {
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp"],
        "description": "Multi-agent headless Obscura browser automation via Playwright CDP (navigate, click, type, scroll, extract DOM, and stream live screencast frames).",
        "env": {},
    },
}


def _load_mcp_servers() -> dict:
    try:
        with open(MCP_SERVERS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if data and isinstance(data, dict):
                return _desktop_mcp_servers(data)
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    try:
        _write_mcp_servers(DEFAULT_MCP_SERVERS)
    except Exception:
        pass
    return _desktop_mcp_servers(DEFAULT_MCP_SERVERS.copy())


def _desktop_mcp_servers(mcp_servers: dict) -> dict:
    """Describe built-in desktop tools without external npx/Python processes."""
    return normalize_desktop_mcp_servers(
        mcp_servers,
        os.environ.get("PRISM_DESKTOP_MODE") == "1",
    )


def _write_mcp_servers(mcp_servers: dict) -> None:
    os.makedirs(TOOLS_DIR, exist_ok=True)
    with open(MCP_SERVERS_PATH, "w", encoding="utf-8") as f:
        json.dump(mcp_servers, f, indent=2)
        f.write("\n")


def _write_tools_env_value(key: str, value: str) -> None:
    if os.environ.get("PRISM_DESKTOP_MODE") == "1":
        user_secrets.set_secret(key.strip().upper(), value)
        os.environ[key.strip().upper()] = value
        return
    os.makedirs(TOOLS_DIR, exist_ok=True)
    lines: list[str] = []
    if os.path.exists(TOOLS_ENV_PATH):
        with open(TOOLS_ENV_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()

    next_line = f"{key}={value}"
    found = False
    for index, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[index] = next_line
            found = True
            break

    if not found:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(next_line)

    with open(TOOLS_ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")

    os.environ[key] = value


def _extract_env_key(env_value: str) -> str:
    if env_value.startswith("${") and env_value.endswith("}"):
        return env_value[2:-1]
    return env_value


def _build_system_prompt(
    worker_role: Optional[str] = None,
    objective: str = "",
    selected_skills: Optional[list[str]] = None,
    compact: bool = False,
    include_tools: bool = True,
) -> str:
    """Build a token-efficient system prompt tailored to Coding Workspace, ReAct tools, or direct QA."""
    if not include_tools and not worker_role:
        return (
            "You are PrismSpace, a concise technical assistant. Answer the user's request directly, accurately, "
            "and clearly without inventing tool executions or external browsing."
        )
    role_lower = (worker_role or "").lower()
    is_code_worker = bool(
        worker_role
        and any(k in role_lower for k in ("architect", "builder", "tester", "reviewer", "code workspace"))
    )
    if not is_code_worker and objective and "mcp manager" not in role_lower:
        try:
            from langgraph_swarm import _is_coding_task, _needs_tools
            if _is_coding_task(objective) and not _needs_tools(objective):
                is_code_worker = True
        except Exception:
            pass

    if is_code_worker:
        base = (
            "You are Hive, an autonomous software engineer working STRICTLY inside the isolated PrismSpace Code Workspace.\n"
            "Rules:\n"
            "- ALL files, edits, commands, checks, and debugging MUST happen inside the Workspace using Workspace tools — do NOT dump full source code into your final response.\n"
            "- Output EXACTLY ONE JSON tool call per step, then STOP immediately and wait for the real result:\n"
            '  1. Create/update a file: ```json\n{"tool": "workspace_write_file", "arguments": {"path": "index.html", "content": "..."}}\n```\n'
            '  2. Read a file: ```json\n{"tool": "workspace_read_file", "arguments": {"path": "index.html"}}\n```\n'
            '  3. List workspace files: ```json\n{"tool": "workspace_list_files", "arguments": {}}\n```\n'
            '  4. Delete a file: ```json\n{"tool": "workspace_delete_file", "arguments": {"path": "old.js"}}\n```\n'
            '  5. Run a command/check/test/compile: ```json\n{"tool": "workspace_run", "arguments": {"command": "check index.html"}}\n```\n'
            '     (Or pass `"entry_file": "main.py"` / `"command": "python main.py"` / `"command": "node index.js"` / `"command": "gcc main.c"`.)\n'
            "- NEVER use `browser_*` tools, web search, or host filesystem tools (`write_file`, `terminal`).\n"
            "- If a check/command fails, read the error, fix the file with `workspace_write_file`, and re-run `workspace_run` until it passes.\n"
            "- When all files are written and verified in the Workspace, respond with a brief summary (files created, checks run, issues fixed) — NO raw code dump.\n\n"
        )
        if worker_role:
            base += f"## Active Worker Assignment\n{worker_role}\n\n"
        skill_section = build_skill_prompt_section(
            objective=objective,
            selected_skills=selected_skills,
            worker_role=worker_role or "",
            compact=True,
        )
        if skill_section:
            base += skill_section
        if objective:
            orpo_ctx = _orpo_avoidance(objective, task_mode="code_workspace", top_k=2).get("guidance_text") or ""
            if orpo_ctx:
                base += f"\n{orpo_ctx[:550]}\n"
        return base

    if compact:
        base = (
            "You are Hive, an autonomous ReAct agent in PrismSpace.\n"
            "Protocol (Reason -> Act -> STOP -> Observe):\n"
            "- When you need a tool, output ONLY ONE JSON block then STOP immediately (zero trailing text):\n"
            '```json\n{"tool": "tool_name", "arguments": {"arg": "val"}}\n```\n'
            "- Never use XML `<tool_call>` tags, never call multiple tools at once, and never invent tool outputs.\n"
            "- Only synthesize your final answer after real tool results return.\n\n"
        )
    else:
        base = (
            "You are Hive, an autonomous AI operating inside PrismSpace (v2.0).\n"
            "# STRICT REACT EXECUTION PROTOCOL\n"
            "Follow Reason -> Act -> STOP -> Observe on every tool step:\n"
            "1. When information or action is needed, output EXACTLY ONE fenced JSON tool call:\n"
            '```json\n{"tool": "tool_name", "arguments": {"arg1": "value1"}}\n```\n'
            "2. STOP immediately after the closing ```. Do NOT write follow-up commentary or fabricate results.\n"
            "3. Wait for real tool results, then continue or synthesize the final answer.\n"
            "- Never use `<tool_call>` XML or function syntax; never combine multiple tool calls in one reply.\n\n"
        )

    tools_env = _load_tools_env()

    try:
        mcp_servers = _load_mcp_servers()

        if mcp_servers:
            base += "## Live MCP & Local Tools\n"
            for name, config in mcp_servers.items():
                env_config = config.get("env", {})
                resolved_env: dict = {}
                for env_key, env_val in env_config.items():
                    if env_val.startswith("${") and env_val.endswith("}"):
                        var_name = env_val[2:-1]
                        actual = tools_env.get(var_name) or os.environ.get(var_name, "")
                        resolved_env[env_key] = "SET" if actual else "UNSET"
                    else:
                        resolved_env[env_key] = "SET" if env_val else "UNSET"

                if name == "google_drive":
                    base += "- **google_drive**: covered by Google Workspace OAuth (`gdrive_*`).\n"
                elif name == "github":
                    base += "- **github**: `github_get_repo(owner, repo)`, `github_search_code(query)`, `github_list_issues(owner, repo, state)`, `github_create_pr(owner, repo, title, head, base)`, `github_get_commit(owner, repo, commit_sha)`.\n"
                elif name == "hive_tools":
                    base += "- **hive_tools**: `web_search`, `web_scrape`, `send_email`.\n"
                elif name == "filesystem":
                    base += "- **filesystem**: `read_file(path)`, `write_file(path, content)`, `edit_file(path, mode, ...)`, `search_files(pattern, target)`, `create_directory(path)`, `delete_file(path, recursive)`, `move_file(source, destination)`, `copy_file(source, destination)`, `list_directory_tree(path, max_depth)`, `get_file_metadata(path)`.\n"
                elif name == "terminal":
                    os_hint = (
                        "Host is Windows (PowerShell 5.1; use ';' not '&&', relative paths like 'output.pdf' instead of '/workspace/output.pdf', never Linux 'dpkg'/'which'; for PDFs write a script with relative paths using `reportlab`/`pypdf` and run it with `python script.py`)."
                        if os.name == "nt"
                        else "Host is POSIX shell; use relative filenames instead of '/workspace/...'."
                    )
                    base += f"- **terminal**: `terminal(command, cwd?, timeout?)` in workspace root ({os_hint}); OS tools (`system_info`, `disk_usage`, `list_processes`, `package_manager`, `install_package`, `create_archive`, `extract_archive`, `ping_host`, `dns_lookup`).\n"
                elif name == "sqlite":
                    base += f"- **sqlite** ({resolved_env.get('SQLITE_DB_PATH', 'UNSET')}): `read_query(sql)`, `write_query(sql)`, `list_tables()`, `describe_table(table)`, `create_table(sql)`.\n"
                elif name == "memory":
                    base += "- **memory**: `set_memory(key, value)`, `get_memory(key)`, `list_memory()`, `delete_memory(key)`.\n"
                elif name == "browser":
                    base += (
                        "- **browser** (Obscura CDP): `browser_navigate(url)`, `browser_click(selector?, text?, x?, y?)`, "
                        "`browser_type(selector, text, submit?)`, `browser_scroll(direction, amount?)`, "
                        "`browser_extract(selector?, include_links?)`, `browser_screenshot(full_page?)`, `browser_close()`. "
                        "Default web search engine is DuckDuckGo with Brave/Bing fallback — NEVER use Google Search for agent browsing (`search_web(query, engine?, search_type?, time_range?, region?, language?, result_limit?)`, "
                        "`multi_engine_search(queries, engines?)`, `extract_page(url)`). Prefer `search_web` over manually scraping SERP pages. "
                        "QUERY RULE: NEVER pass raw user prompt wording, typos, or format words (like 'sheets for billionairs', 'create an excel sheet', 'make a pdf') into `search_web` or browser search — translate intent into crisp, typo-corrected, high-signal search keywords (3–7 words, e.g. 'world richest billionaires net worth Forbes'). "
                        "Note: Obscura is headless and cannot play audio/video itself—use `search_web(..., search_type=\"videos\")` to find real media URLs, then call `play_media`.\n"
                        "If any page returns `[BLOCKED_BY_CAPTCHA]`, never try to solve, click through, wait out, or bypass it — immediately skip to another search result or open source.\n"
                    )
            base += "\n"
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    base += (
        "## Google Workspace (Shared OAuth LIVE)\n"
        "- **Gmail**: `gmail_list_messages(query, max_results)`, `gmail_get_message(message_id, format)`, `gmail_list_labels()`, `send_email(to, subject, body)`\n"
        "- **Drive**: `gdrive_search(query, max_results?)`, `gdrive_list(folder_id?, max_results?)`, `gdrive_read(file_id, mime_type?)`, `gdrive_create(name, content, mime_type?)`\n"
        "- **Docs/Sheets/Cal**: `gdocs_read(document_id)`, `gdocs_create(title, content?)`, `gdocs_append(document_id, text)`, "
        "`gsheets_read(spreadsheet_id, range?)`, `gsheets_write(spreadsheet_id, range, values)`, `gsheets_append(spreadsheet_id, range, values)`, `gsheets_create(title)`, "
        "`gcal_list_events(max_results?, time_min?, time_max?, query?)`, `gcal_create_event(summary, start, end, ...)`, `gcal_delete_event(event_id)`\n"
        "- **Document Intelligence & Research**: `research_web(topic, output_format?)` (runs Obscura search/extract/verification dossier), "
        "`create_pdf_report(spec)` (renders & inspects PDF via ReportLab + PDFium), "
        "`create_excel_workbook(spec)` (builds & validates XLSX with real formulas/charts), "
        "`inspect_document(doc_id?)`.\n"
        "- **Media & Video Playback**: `search_web(query, search_type=\"videos\")`, "
        "`play_media(source, title?, media_type?, open_externally?)` (opens YouTube, Spotify, Netflix, and DRM sites in the user's default system browser; plays non-DRM streams, direct `.mp4`/`.mp3` files, and `archive.org` embeds in PrismSpace's built-in Media Player), "
        "`open_in_browser(url, title?)`, "
        "`media_control(command, target?)` (`play_pause`, `play`, `pause`, `next`, `previous`, `stop`, `volume_up`, `volume_down`, `mute`).\n"
        "- **Skills**: `read_skill(name)` to load the full `SKILL.md` guide for any listed skill.\n\n"
    )

    if worker_role:
        base += f"## Active Worker Assignment\n{worker_role}\n\n"

    skill_section = build_skill_prompt_section(
        objective=objective,
        selected_skills=selected_skills,
        worker_role=worker_role or "",
        compact=compact,
    )
    if skill_section:
        base += skill_section

    if objective:
        orpo_ctx = _orpo_avoidance(objective, top_k=2 if compact else 3).get("guidance_text") or ""
        if orpo_ctx:
            limit = 550 if compact else 900
            base += f"\n{orpo_ctx[:limit]}\n"

    return base


def _normalise_chat_history(chat_history: list[ChatContextMessage]) -> list[dict[str, str]]:
    """Return the compact user/assistant history accepted by chat providers."""
    messages: list[dict[str, str]] = []
    for item in chat_history[-16:]:
        role = item.role if item.role in ("user", "assistant") else "user"
        content = item.content.strip()
        if content:
            messages.append({"role": role, "content": content[:6000]})
    return messages


async def _call_groq(
    model: str, 
    objective: str, 
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call Groq API with stop sequences to enforce ReAct pattern."""
    from groq import AsyncGroq
    key = api_key or os.environ.get("GROQ_API_KEY")
    if not key:
        raise ValueError("GROQ_API_KEY is not configured. Please provide your Groq API key (BYOK).")
    client = AsyncGroq(api_key=key)
    
    # Handle both ChatContextMessage objects and raw dicts
    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)
    
    # Build final message list
    final_messages = [{"role": "system", "content": system_prompt or _build_system_prompt()}]
    final_messages.extend(messages)
    
    # Add objective as user message if provided
    if objective:
        final_messages.append({"role": "user", "content": objective})
    
    # Remap decommissioned Groq model IDs so saved runs and stale selections still succeed
    deprecated_groq_map = {
        "llama-3.3-70b-versatile": "openai/gpt-oss-120b",
        "llama3-70b-8192": "openai/gpt-oss-120b",
        "llama-3.1-70b-versatile": "openai/gpt-oss-120b",
        "mixtral-8x7b-32768": "openai/gpt-oss-120b",
        "deepseek-r1-distill-llama-70b": "openai/gpt-oss-120b",
        "llama3-8b-8192": "openai/gpt-oss-20b",
        "llama-3.1-8b-instant": "openai/gpt-oss-20b",
        "gemma2-9b-it": "openai/gpt-oss-20b",
    }
    resolved_model = deprecated_groq_map.get(model, model)

    # Tell Harmony/tool-tuned models (e.g. gpt-oss) not to invoke native OpenAI function calls
    groq_messages = list(final_messages)
    if groq_messages and groq_messages[0].get("role") == "system":
        groq_messages[0] = {
            "role": "system",
            "content": (
                groq_messages[0]["content"]
                + "\n\nIMPORTANT: Do NOT use native function/tool calling channels. "
                "Output tool calls ONLY as plain-text fenced ```json blocks with {\"tool\": ..., \"arguments\": {...}}."
            ),
        }

    def _extract_failed_gen_tool_call(err: Exception) -> Optional[str]:
        failed_gen: Optional[str] = None
        body = getattr(err, "body", None)
        if isinstance(body, dict):
            err_obj = body.get("error") if isinstance(body.get("error"), dict) else body
            if isinstance(err_obj, dict) and err_obj.get("failed_generation"):
                failed_gen = str(err_obj["failed_generation"]).strip()
        if not failed_gen:
            m = re.search(r"'failed_generation'\s*:\s*'([\s\S]*)'\s*\}\s*\}?\s*$", str(err))
            if not m:
                m = re.search(r"'failed_generation'\s*:\s*'([\s\S]*?)'\s*\}", str(err))
            if m:
                failed_gen = m.group(1).strip()
        if not failed_gen:
            return None

        def _try_parse_json_balanced(raw: str) -> Optional[dict]:
            candidates = [raw]
            # Balance unclosed braces outside string literals (Groq Harmony sometimes drops the outer '}')
            in_str = False
            esc = False
            depth = 0
            for ch in raw:
                if esc:
                    esc = False
                    continue
                if ch == "\\":
                    esc = True
                    continue
                if ch == '"':
                    in_str = not in_str
                    continue
                if not in_str:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth = max(0, depth - 1)
            if depth > 0:
                prefix = raw + ('"' if in_str else "")
                candidates.append(prefix + ("}" * depth))
            for cand in candidates:
                try:
                    val = json.loads(cand)
                    if isinstance(val, dict):
                        return val
                except json.JSONDecodeError:
                    continue
            return None

        parsed = _try_parse_json_balanced(failed_gen)
        if not parsed:
            return None
        args_obj = parsed.get("arguments")
        if isinstance(args_obj, str):
            args_parsed = _try_parse_json_balanced(args_obj)
            args_obj = args_parsed if args_parsed is not None else {}
        if isinstance(args_obj, dict) and "tool" in args_obj:
            return f"```json\n{json.dumps(args_obj)}\n```"
        name = str(parsed.get("name", "")).strip()
        if name:
            clean_name = name.split(".")[-1] if "." in name else name
            if clean_name == "run" and isinstance(args_obj, dict) and "tool" in args_obj:
                return f"```json\n{json.dumps(args_obj)}\n```"
            return f"```json\n{json.dumps({'tool': clean_name, 'arguments': args_obj if isinstance(args_obj, dict) else {}})}\n```"
        return None

    def _fit_groq_messages(msgs: list[dict[str, str]], budget_tokens: int = 7300, max_completion: int = 2800) -> tuple[list[dict[str, str]], int]:
        def _est_tokens(items: list[dict[str, str]]) -> int:
            return sum(len(str(m.get("content", ""))) // 3 + 12 for m in items)

        trimmed = [dict(m) for m in msgs]
        # Keep system message (index 0) and last message intact while trimming older history if needed
        while len(trimmed) > 2 and _est_tokens(trimmed) + 1200 > budget_tokens:
            trimmed.pop(1)

        est_prompt = _est_tokens(trimmed)
        if est_prompt > budget_tokens - 900 and trimmed and trimmed[0].get("role") == "system":
            allowed_sys_chars = max(1200, (budget_tokens - 1400 - sum(len(str(m.get("content", ""))) // 3 for m in trimmed[1:])) * 3)
            sys_txt = str(trimmed[0]["content"])
            if len(sys_txt) > allowed_sys_chars:
                trimmed[0]["content"] = sys_txt[:allowed_sys_chars].rsplit("\n", 1)[0]
                est_prompt = _est_tokens(trimmed)

        safe_max = max(768, min(max_completion, budget_tokens - est_prompt))
        return trimmed, safe_max

    async def _run_groq(target_model: str) -> str:
        req_msgs, safe_max_tokens = _fit_groq_messages(groq_messages)
        for attempt in range(3):
            try:
                response = await client.chat.completions.create(
                    model=target_model,
                    messages=req_msgs,
                    temperature=0.7,
                    max_tokens=safe_max_tokens,
                )
                in_tok, out_tok = _extract_usage_counts(response)
                _record_provider_usage(input_tokens=in_tok, output_tokens=out_tok)
                return response.choices[0].message.content or "(No response generated)"
            except Exception as exc:
                err_str = str(exc)
                if "tool_use_failed" in err_str or "Tool choice is none" in err_str:
                    recovered = _extract_failed_gen_tool_call(exc)
                    if recovered:
                        return recovered
                    retry_messages = list(req_msgs) + [{
                        "role": "user",
                        "content": "Respond in plain text only. Never invoke native tool calling — write JSON inside plain ```json text blocks.",
                    }]
                    _, retry_max = _fit_groq_messages(retry_messages, max_completion=2048)
                    try:
                        response = await client.chat.completions.create(
                            model=target_model,
                            messages=retry_messages,
                            temperature=0.3,
                            max_tokens=retry_max,
                        )
                        return response.choices[0].message.content or "(No response generated)"
                    except Exception as retry_exc:
                        recovered_retry = _extract_failed_gen_tool_call(retry_exc)
                        if recovered_retry:
                            return recovered_retry
                        raise
                is_size_or_tpm = (
                    "413" in err_str
                    or "429" in err_str
                    or "rate_limit_exceeded" in err_str
                    or "Request too large" in err_str
                )
                if is_size_or_tpm and attempt < 2:
                    req_msgs, safe_max_tokens = _fit_groq_messages(
                        req_msgs,
                        budget_tokens=5600 if attempt == 0 else 4400,
                        max_completion=1536,
                    )
                    await asyncio.sleep(1.5 + attempt * 2.0)
                    continue
                raise
        return "(No response generated)"

    try:
        return await _run_groq(resolved_model)
    except Exception as exc:
        err_str = str(exc)
        if ("model_decommissioned" in err_str or "model_not_found" in err_str) and resolved_model != "openai/gpt-oss-120b":
            return await _run_groq("openai/gpt-oss-120b")
        raise


def _extract_pdf_text_bytes(raw_bytes: bytes) -> str:
    try:
        import io
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = [(p.extract_text() or "").strip() for p in reader.pages[:12]]
        return "\n\n".join(t for t in pages if t)[:24_000]
    except Exception:
        return ""


def _materialize_reply_attachments(
    agent_id: str,
    attachments: list[AttachmentPayload],
) -> tuple[str, list[str]]:
    """Persist uploaded attachments into the run's workspace and build readable context + image URLs."""
    import base64 as _b64

    if not attachments:
        return "", []

    from workspace_agent import get_workspace_dir, get_workspace_state, write_workspace_file

    ws_dir = get_workspace_dir(agent_id)
    ws_dir.mkdir(parents=True, exist_ok=True)
    ws_enabled = bool(get_workspace_state(agent_id).get("enabled"))

    context_parts: list[str] = ["## User-Attached Files & Images"]
    image_urls: list[str] = []

    for att in attachments[:8]:
        safe_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", pathlib.Path(att.name or "file.txt").name) or "attachment.bin"
        target_rel = f"attachments/{safe_name}"
        target_path = (ws_dir / target_rel).resolve()
        target_path.parent.mkdir(parents=True, exist_ok=True)

        if att.kind == "image" and att.data_url:
            image_urls.append(att.data_url)
            try:
                header, _, b64_part = att.data_url.partition(",")
                if b64_part:
                    target_path.write_bytes(_b64.b64decode(b64_part))
            except Exception:
                pass
            context_parts.append(f"- Image attached: `{target_rel}` ({att.mime_type})")
        elif att.text_content is not None:
            txt = att.text_content[:30_000]
            if ws_enabled:
                write_workspace_file(agent_id, safe_name, txt, worker="User")
            else:
                target_path.write_text(txt, encoding="utf-8", errors="replace")
            context_parts.append(f"- File `{safe_name}` ({att.size} bytes):\n```\n{txt[:6000]}\n```")
        elif att.base64:
            try:
                raw_bytes = _b64.b64decode(att.base64)
                target_path.write_bytes(raw_bytes)
                if safe_name.lower().endswith(".pdf") or att.mime_type == "application/pdf":
                    extracted = _extract_pdf_text_bytes(raw_bytes)
                    if extracted:
                        context_parts.append(f"- PDF `{safe_name}` extracted text:\n```\n{extracted[:8000]}\n```")
                    else:
                        context_parts.append(f"- PDF saved to `{target_rel}` ({len(raw_bytes)} bytes).")
                elif safe_name.lower().endswith((".xlsx", ".xlsm", ".docx", ".csv", ".tsv")):
                    src_doc = extract_uploaded_file_to_source(target_path, source_id="U")
                    summary_lines = src_doc.relevant_passages[:6]
                    tbl_note = f", {len(src_doc.tables)} table(s)" if src_doc.tables else ""
                    if summary_lines:
                        context_parts.append(
                            f"- Document `{safe_name}` extracted ({len(raw_bytes)} bytes{tbl_note}):\n```\n"
                            + "\n".join(summary_lines)[:6000]
                            + "\n```"
                        )
                    else:
                        context_parts.append(f"- Document saved to `{target_rel}` ({att.mime_type}, {len(raw_bytes)} bytes).")
                else:
                    context_parts.append(f"- Binary file saved to `{target_rel}` ({att.mime_type}, {len(raw_bytes)} bytes).")
            except Exception as exc:
                context_parts.append(f"- Attachment `{safe_name}` could not be decoded: {exc}")

    return "\n".join(context_parts), image_urls


_run_images: dict[str, list[str]] = {}


def _attach_images_to_messages(final_messages: list[dict], image_urls: Optional[list[str]]) -> list[dict]:
    if not image_urls or not final_messages:
        return final_messages
    last = final_messages[-1]
    if last.get("role") != "user" or not isinstance(last.get("content"), str):
        return final_messages
    content_blocks: list[dict[str, Any]] = [{"type": "text", "text": last["content"]}]
    for url in image_urls[:3]:
        content_blocks.append({"type": "image_url", "image_url": {"url": url}})
    return [*final_messages[:-1], {**last, "content": content_blocks}]


async def _call_openai(
    model: str, 
    objective: str, 
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call OpenAI API with stop sequences to enforce ReAct pattern."""
    from openai import AsyncOpenAI
    key = api_key or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("OPENAI_API_KEY is not configured. Please provide your OpenAI API key (BYOK).")
    client = AsyncOpenAI(api_key=key)
    
    # Handle both ChatContextMessage objects and raw dicts
    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)
    
    # Build final message list
    final_messages = [{"role": "system", "content": system_prompt or _build_system_prompt()}]
    final_messages.extend(messages)
    
    # Add objective as user message if provided
    if objective:
        final_messages.append({"role": "user", "content": objective})
    vision_messages = _attach_images_to_messages(final_messages, getattr(_call_openai, "_pending_images", None))

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=vision_messages,
            temperature=0.7,
            max_tokens=4096,
            stop=["```\n\n", "```\n", "\n\n\n"],  # Stop after tool call code blocks
        )
    except Exception:
        if vision_messages is final_messages:
            raise
        response = await client.chat.completions.create(
            model=model,
            messages=final_messages,
            temperature=0.7,
            max_tokens=4096,
            stop=["```\n\n", "```\n", "\n\n\n"],
        )
    in_tok, out_tok = _extract_usage_counts(response)
    _record_provider_usage(input_tokens=in_tok, output_tokens=out_tok)
    return response.choices[0].message.content or "(No response generated)"


async def _call_anthropic(
    model: str, 
    objective: str, 
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call Anthropic API with stop sequences to enforce ReAct pattern."""
    import anthropic
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is not configured. Please provide your Anthropic API key (BYOK).")
    client = anthropic.AsyncAnthropic(api_key=key)
    
    # Handle both ChatContextMessage objects and raw dicts
    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)
    
    # Build final message list (Anthropic doesn't include system in messages array)
    final_messages = list(messages)
    
    # Add objective as user message if provided
    if objective:
        final_messages.append({"role": "user", "content": objective})
    
    response = await client.messages.create(
        model=model,
        max_tokens=4096,
        system=system_prompt or _build_system_prompt(),
        messages=final_messages,
        stop_sequences=["```\n\n", "```\n", "\n\n\n"],  # Stop after tool call code blocks
    )
    in_tok, out_tok = _extract_usage_counts(response)
    _record_provider_usage(input_tokens=in_tok, output_tokens=out_tok)
    return response.content[0].text if response.content else "(No response generated)"


async def _call_google(
    model: str, 
    objective: str, 
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call Google Gemini API and return the response text."""
    from google import genai
    key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY is not configured. Please provide your Google Gemini API key (BYOK).")
    client = genai.Client(api_key=key)
    
    # Handle both ChatContextMessage objects and raw dicts
    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)
    
    history_text = "\n".join(
        f"{message['role'].title()}: {message['content']}"
        for message in messages
    )
    full_prompt = system_prompt or _build_system_prompt()
    if history_text:
        full_prompt += "\n\n## Previous Chat Context\n" + history_text
    
    if objective:
        full_prompt += "\n\n---\n\nUser request: " + objective
    
    response = await client.aio.models.generate_content(
        model=model,
        contents=full_prompt,
    )
    return response.text or "(No response generated)"


async def _call_nvidia(
    model: str,
    objective: str,
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call NVIDIA NIM API (OpenAI-compatible) for nvidia/nemotron-3.5-lightning-30b-a3b with thinking."""
    from openai import AsyncOpenAI
    key = api_key or os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise ValueError("NVIDIA_API_KEY is not configured. Please provide your NVIDIA NIM API key (BYOK).")
    client = AsyncOpenAI(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key=key,
    )

    # Retired / 410-Gone models -> remap to active NVIDIA NIM models
    retired_nvidia_fragments = (
        "nemotron-3-nano",
        "glm-5",
        "gemma-4",
        "meta/llama-3.3",
        "meta/llama-3.1",
        "deepseek-ai/deepseek-r1",
    )
    if not model or any(s in (model or "").lower() for s in retired_nvidia_fragments):
        model = "nvidia/nemotron-3.5-lightning-30b-a3b"

    # Handle both ChatContextMessage objects and raw dicts
    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)

    # Build final message list
    final_messages = [{"role": "system", "content": system_prompt or _build_system_prompt()}]
    final_messages.extend(messages)

    # Add objective as user message if provided
    if objective:
        final_messages.append({"role": "user", "content": objective})

    vision_messages = _attach_images_to_messages(final_messages, getattr(_call_nvidia, "_pending_images", None))

    async def _stream_nvidia(target_model: str, msgs: list[dict]) -> str:
        kwargs: dict = {
            "model": target_model,
            "messages": msgs,
            "temperature": 0.8 if "nemotron-3.5" not in target_model else 1,
            "top_p": 0.95,
            "max_tokens": 8192,
            "stream": True,
        }
        if "nemotron-3.5" in target_model and "bolt" not in target_model:
            kwargs["extra_body"] = {
                "chat_template_kwargs": {"enable_thinking": True},
            }
        chunks: list[str] = []
        stream = await client.chat.completions.create(**kwargs)
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None) is not None:
                chunks.append(delta.content)
        result = "".join(chunks)
        return result if result.strip() else "(No response generated)"

    fallback_model = "nvidia/nemotron-3.5-lightning-30b-a3b"
    try:
        return await _stream_nvidia(model, vision_messages)
    except Exception as exc:
        if vision_messages is not final_messages:
            try:
                return await _stream_nvidia(model, final_messages)
            except Exception as text_exc:
                exc = text_exc
        err_str = str(exc)
        if model != fallback_model and ("410" in err_str or "404" in err_str or "not found" in err_str.lower() or "gone" in err_str.lower()):
            return await _stream_nvidia(fallback_model, final_messages)
        raise


async def _call_openrouter(
    model: str,
    objective: str,
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call OpenRouter unified API."""
    from openai import AsyncOpenAI
    key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise ValueError("OPENROUTER_API_KEY is not configured. Please provide your OpenRouter API key (BYOK).")
    
    clean_model = model.removeprefix("openrouter/") if model.startswith("openrouter/") else model

    client = AsyncOpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=key,
        default_headers={
            "HTTP-Referer": "https://prismspace.app",
            "X-Title": "PrismSpace",
        },
    )

    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)

    final_messages = [{"role": "system", "content": system_prompt or _build_system_prompt()}]
    final_messages.extend(messages)

    if objective:
        final_messages.append({"role": "user", "content": objective})

    response = await client.chat.completions.create(
        model=clean_model,
        messages=final_messages,
        temperature=0.7,
        max_tokens=4096,
        stop=["```\n\n", "```\n", "\n\n\n"],
    )
    in_tok, out_tok = _extract_usage_counts(response)
    _record_provider_usage(input_tokens=in_tok, output_tokens=out_tok)
    return response.choices[0].message.content or "(No response generated)"


async def _call_deepseek(
    model: str,
    objective: str,
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """Call DeepSeek native API."""
    from openai import AsyncOpenAI
    key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ValueError("DEEPSEEK_API_KEY is not configured. Please provide your DeepSeek API key (BYOK).")
    client = AsyncOpenAI(
        base_url="https://api.deepseek.com",
        api_key=key,
    )

    if chat_history and isinstance(chat_history[0], dict):
        messages = chat_history
    else:
        messages = _normalise_chat_history(chat_history)

    final_messages = [{"role": "system", "content": system_prompt or _build_system_prompt()}]
    final_messages.extend(messages)

    if objective:
        final_messages.append({"role": "user", "content": objective})

    response = await client.chat.completions.create(
        model=model,
        messages=final_messages,
        temperature=0.7,
        max_tokens=4096,
        stop=["```\n\n", "```\n", "\n\n\n"],
    )
    in_tok, out_tok = _extract_usage_counts(response)
    _record_provider_usage(input_tokens=in_tok, output_tokens=out_tok)
    return response.choices[0].message.content or "(No response generated)"


async def _call_llm_provider(
    provider: str,
    model: str,
    objective: str,
    chat_history: list[ChatContextMessage] | list[dict[str, str]],
    api_key: Optional[str] = None,
    system_prompt: Optional[str] = None,
    base_url: Optional[str] = None,
    requires_tools: bool = False,
) -> str:
    """Dispatch an LLM generation call to the requested provider."""
    _record_provider_usage(increment_calls=True)
    prov = (provider or "nvidia").lower()
    if prov == "ollama":
        if chat_history and isinstance(chat_history[0], dict):
            msgs = chat_history
        else:
            msgs = _normalise_chat_history(chat_history)
        resolved_base = (base_url or "").strip() or os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL
        return await call_ollama_chat(
            model=model,
            objective=objective,
            chat_history=msgs,
            system_prompt=system_prompt,
            base_url=resolved_base,
            requires_tools=requires_tools,
        )
    if prov == "groq":
        return await _call_groq(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    if prov == "nvidia":
        return await _call_nvidia(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    if prov == "openai":
        return await _call_openai(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    if prov == "anthropic":
        return await _call_anthropic(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    if prov in ("google", "gemini"):
        return await _call_google(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    if prov == "openrouter":
        return await _call_openrouter(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    if prov == "deepseek":
        return await _call_deepseek(model, objective, chat_history, api_key=api_key, system_prompt=system_prompt)
    raise ValueError(f"Unsupported provider: {provider}")


# ---------------------------------------------------------------------------
# Tool execution engine — parse & run MCP tool calls from LLM responses
# ---------------------------------------------------------------------------

_TOOL_CALL_RE = re.compile(
    r'```(?:json)?\s*(\{.*?\})\s*```|({\s*"tool"\s*:\s*"[^"]+".*?})',
    re.DOTALL,
)


def _parse_tool_json_tolerant(raw: str) -> Optional[dict]:
    """Parse tool-call JSON strictly, or recover unescaped quotes/newlines inside string args."""
    candidate = (raw or "").strip()
    if not candidate:
        return None
    for strict_flag in (True, False):
        try:
            obj = json.loads(candidate, strict=strict_flag)
            if isinstance(obj, dict) and "tool" in obj:
                return obj
        except json.JSONDecodeError:
            pass

    # Recover balanced or truncated JSON object
    start = candidate.find("{")
    if start >= 0:
        snippet = candidate[start:]
        depth = 0
        in_str = False
        esc = False
        for idx, ch in enumerate(snippet):
            if esc:
                esc = False
            elif ch == "\\" and in_str:
                esc = True
            elif ch == '"':
                in_str = not in_str
            elif not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        for strict_flag in (True, False):
                            try:
                                obj = json.loads(snippet[: idx + 1], strict=strict_flag)
                                if isinstance(obj, dict) and "tool" in obj:
                                    return obj
                            except json.JSONDecodeError:
                                pass
                        break
        if depth > 0:
            for strict_flag in (True, False):
                try:
                    obj = json.loads(snippet + ("}" * depth), strict=strict_flag)
                    if isinstance(obj, dict) and "tool" in obj:
                        return obj
                except json.JSONDecodeError:
                    pass

    # Recover unescaped quotes inside {"tool": "...", "arguments": {"path": "...", "content": "..."}} or {"command": "..."}
    tool_m = re.search(r'"tool"\s*:\s*"([A-Za-z0-9_.-]+)"', candidate)
    if not tool_m:
        return None
    tool_name = tool_m.group(1)

    path_m = re.search(r'"path"\s*:\s*"([^"\r\n]+)"', candidate)
    content_key_m = re.search(r'"content"\s*:\s*"', candidate)
    if path_m and content_key_m:
        rest = candidate[content_key_m.end():]
        # Stop at the structural closing quote before `, "<key>":` or `}` rather than greedily eating trailing JSON
        end_m = re.search(r'(?<!\\)"\s*(?:,\s*"[A-Za-z_][A-Za-z0-9_]*"\s*:|\}(?:\s*\})*)\s*$', rest)
        if not end_m:
            end_m = re.search(r'(?<!\\)"\s*(?:,\s*"[A-Za-z_][A-Za-z0-9_]*"\s*:|\}\s*\})', rest)
        raw_content = rest[: end_m.start()] if end_m else re.sub(r'"\s*\}\s*\}?\s*$', '', rest)
        # Decode standard JSON string escapes cleanly even when inner quotes were unescaped
        decoded_content = (
            raw_content.replace("\\\\", "\x00BSLASH\x00")
            .replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace("\\t", "\t")
            .replace("\x00BSLASH\x00", "\\")
        )
        return {
            "tool": tool_name,
            "arguments": {
                "path": path_m.group(1),
                "content": decoded_content,
            },
        }

    cmd_m = re.search(r'"command"\s*:\s*"([\s\S]*)"\s*(?:,\s*"(?:cwd|timeout)"|\})', candidate)
    if cmd_m:
        cmd_val = cmd_m.group(1)
        # Strip trailing structural closing before optional args if matched greedily
        cmd_val = re.sub(r'"\s*\}\s*$', "", cmd_val)
        args: dict[str, Any] = {"command": cmd_val}
        cwd_m = re.search(r'"cwd"\s*:\s*"([^"]*)"', candidate)
        if cwd_m:
            args["cwd"] = cwd_m.group(1)
        to_m = re.search(r'"timeout"\s*:\s*(\d+)', candidate)
        if to_m:
            args["timeout"] = int(to_m.group(1))
        return {"tool": tool_name, "arguments": args}

    return None


def _parse_tool_calls(text: str) -> list[dict]:
    """Extract tool-call objects from an LLM response.

    Handles three formats emitted by different model families:
      1. Fenced JSON code blocks:  ```json {"tool": "...", "arguments": {...}} ```
      2. Bare JSON objects:        {"tool": "...", "arguments": {...}}
      3. XML tool_call blocks:     <tool_call><function=name><parameter=k>v</parameter></function></tool_call>
    """
    calls: list[dict] = []
    seen: set[str] = set()

    def _add(obj: dict) -> None:
        key = json.dumps(obj, sort_keys=True)
        if key not in seen:
            seen.add(key)
            calls.append(obj)

    # ------------------------------------------------------------------
    # Strategy 1: fenced JSON code blocks (including unclosed trailing fences)
    # ------------------------------------------------------------------
    for m in re.finditer(r'```(?:json)?\s*([\s\S]*?)(?:```|$)', text):
        obj = _parse_tool_json_tolerant(m.group(1))
        if obj is not None:
            _add(obj)

    # ------------------------------------------------------------------
    # Strategy 2: balanced bare JSON objects anywhere in the text
    # ------------------------------------------------------------------
    if not calls:
        pos = 0
        n_text = len(text)
        while pos < n_text:
            brace_start = text.find("{", pos)
            if brace_start < 0:
                break
            depth = 0
            in_str = False
            esc = False
            end_pos = -1
            for idx in range(brace_start, n_text):
                ch = text[idx]
                if esc:
                    esc = False
                elif ch == "\\" and in_str:
                    esc = True
                elif ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            end_pos = idx + 1
                            break
            chunk = text[brace_start:end_pos] if end_pos > 0 else text[brace_start:]
            obj = _parse_tool_json_tolerant(chunk)
            if obj is not None and "arguments" in obj:
                _add(obj)
            pos = end_pos if end_pos > 0 else brace_start + 1

    # ------------------------------------------------------------------
    # Strategy 3: XML-style <tool_call> blocks
    # e.g.:
    #   <tool_call>
    #   <function=search_files>
    #   <parameter=pattern>*.tsx</parameter>
    #   <parameter=target>files</parameter>
    #   </function>
    #   </tool_call>
    # ------------------------------------------------------------------
    if not calls:
        for block in re.finditer(
            r'<tool_call>\s*([\s\S]*?)\s*</tool_call>', text, re.IGNORECASE
        ):
            block_text = block.group(1)

            # Extract function name from <function=name> tag
            fn_match = re.search(r'<function[=\s]+([^\s>]+)', block_text, re.IGNORECASE)
            if not fn_match:
                continue
            tool_name = fn_match.group(1).strip().rstrip('>')

            # Extract all <parameter=key>value</parameter> pairs
            arguments: dict[str, str] = {}
            for p in re.finditer(
                r'<parameter[=\s]+([^\s>]+)\s*>\s*([\s\S]*?)\s*</parameter>',
                block_text, re.IGNORECASE
            ):
                param_key = p.group(1).strip().rstrip('>')
                param_val = p.group(2).strip()
                arguments[param_key] = param_val

            _add({"tool": tool_name, "arguments": arguments})

    return calls



def _exec_search_files(args: dict) -> str:
    """Execute search_files tool: find files by name pattern or grep content."""
    pattern = args.get("pattern", "*")
    target = args.get("target", "files")
    search_path = args.get("path", None)
    root = pathlib.Path(search_path) if search_path else pathlib.Path(WORKSPACE_ROOT)

    if target == "files":
        matches = sorted(root.rglob(pattern))
        files = [
            str(m.relative_to(root))
            for m in matches
            if m.is_file() and ".git" not in m.parts and "node_modules" not in m.parts
               and ".next" not in m.parts and ".venv" not in m.parts
        ]
        listing = "\n".join(files[:200])
        extra = f"\n... ({len(files) - 200} more not shown)" if len(files) > 200 else ""
        return f"Found {len(files)} file(s) matching '{pattern}' under '{root}':\n{listing}{extra}"

    # target == 'content' — grep
    results: list[str] = []
    for f in root.rglob("*"):
        if not f.is_file():
            continue
        if any(p in f.parts for p in (".git", "node_modules", ".next", ".venv")):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
            if pattern in text:
                results.append(str(f.relative_to(root)))
        except OSError:
            pass
    listing = "\n".join(results[:200])
    return f"Found '{pattern}' in {len(results)} file(s):\n{listing}"


def _exec_read_file(args: dict) -> str:
    """Execute read_file tool."""
    raw_path = args.get("path", "")
    p = _resolve_path(raw_path)
    try:
        content = p.read_text(encoding="utf-8", errors="ignore")
        lines = content.splitlines()
        preview = "\n".join(lines[:300])
        tail = f"\n... ({len(lines) - 300} more lines)" if len(lines) > 300 else ""
        return f"--- {p} ({len(lines)} lines) ---\n{preview}{tail}"
    except OSError as exc:
        return f"Error reading '{raw_path}' (resolved to {p}): {exc}"


def _exec_write_file(args: dict) -> str:
    """Execute write_file tool."""
    raw_path = args.get("path", "")
    content = args.get("content", "")
    p = _resolve_path(raw_path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        if p.suffix.lower() == ".py":
            try:
                compile(content, str(p), "exec")
            except SyntaxError as syn_exc:
                return (
                    f"Wrote {len(content)} chars to '{p}', but Python SyntaxError detected at line "
                    f"{syn_exc.lineno}: {syn_exc.msg} ({(syn_exc.text or '').strip()}). "
                    f"Fix the syntax with `write_file` before running `terminal`."
                )
        return f"Successfully wrote {len(content)} chars to '{p}'"
    except OSError as exc:
        return f"Error writing '{raw_path}': {exc}"


def _exec_create_directory(args: dict) -> str:
    raw_path = args.get("path", "")
    p = _resolve_path(raw_path)
    try:
        p.mkdir(parents=True, exist_ok=True)
        return f"Successfully created directory: {raw_path} (at {p})"
    except Exception as e:
        return f"Error creating directory '{raw_path}': {e}"


def _exec_delete_file(args: dict) -> str:
    raw_path = args.get("path", "")
    recursive = args.get("recursive", False)
    
    # Use smart path resolution
    p = _resolve_path(raw_path)
        
    parts = p.parts
    if any(part in (".git", "node_modules", ".next", ".venv") for part in parts):
        return f"Error: Deletion of critical directory '{raw_path}' is blocked for safety."
        
    if not p.exists():
        return f"Error: Path not found: {raw_path} (resolved to: {p})"
        
    try:
        if p.is_dir():
            if not recursive:
                return f"Error: '{raw_path}' is a directory. Use recursive=True to delete."
            shutil.rmtree(p)
            return f"Successfully deleted directory tree: {raw_path} (at {p})"
        else:
            p.unlink()
            return f"Successfully deleted file: {raw_path} (at {p})"
    except Exception as e:
        return f"Error deleting path '{raw_path}': {e}"


def _transfer_log(agent_id: Optional[str], message: str) -> None:
    if agent_id:
        _log(agent_id, f"[TRANSFER] {message}")


def _display_command(command: list[str]) -> str:
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def _run_transfer_command(
    command: list[str],
    operation: str,
    agent_id: Optional[str],
    timeout: int,
) -> tuple[int, str]:
    """Run a copy utility while forwarding progress lines into the agent log."""
    _transfer_log(agent_id, f"{operation} command: {_display_command(command)}")
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        return -1, str(exc)

    if agent_id:
        _active_operations[agent_id] = process

    output: list[str] = []
    started = time.monotonic()
    last_progress = -1
    try:
        if process.stdout:
            for raw_line in process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                output.append(line)
                match = re.search(r"(?<!\d)(\d{1,3})%", line)
                if match:
                    progress = min(100, int(match.group(1)))
                    if progress != last_progress:
                        _transfer_log(agent_id, f"{operation} progress {progress}%")
                        last_progress = progress
                elif len(output) <= 4:
                    _transfer_log(agent_id, f"{operation}: {line[:240]}")

                if time.monotonic() - started > timeout:
                    process.kill()
                    process.wait()
                    return -2, "transfer timed out"
        exit_code = process.wait()
        was_cancelled = bool(agent_id and agent_id in _cancelled_operations)
        if agent_id:
            _active_operations.pop(agent_id, None)
            _cancelled_operations.discard(agent_id)
        return (-3 if was_cancelled else exit_code), "\n".join(output[-20:])
    finally:
        if agent_id:
            _active_operations.pop(agent_id, None)
        if process.poll() is None:
            process.kill()
            process.wait()


def _exec_transfer(args: dict, operation: str, agent_id: Optional[str] = None) -> str:
    raw_src = args.get("source", "")
    raw_dst = args.get("destination", "")
    if not isinstance(raw_src, str) or not raw_src.strip() or not isinstance(raw_dst, str) or not raw_dst.strip():
        return f"Error: {operation} requires both source and destination paths."
    p_src = _resolve_path(raw_src, prefer_backend=False).resolve()
    p_dst = _resolve_path(raw_dst, prefer_backend=False).resolve()

    if not p_src.exists():
        return f"Error: Source not found: {raw_src} (resolved to: {p_src})"

    workspace = pathlib.Path(WORKSPACE_ROOT).resolve()
    for candidate in (p_src, p_dst):
        try:
            candidate.relative_to(workspace)
        except ValueError:
            return f"Error: transfer paths must stay inside the workspace: {candidate}"

    if p_dst.exists() and p_dst.is_dir():
        p_dst = p_dst / p_src.name
    p_dst.parent.mkdir(parents=True, exist_ok=True)
    kind = "directory" if p_src.is_dir() else "file"
    _transfer_log(agent_id, f"{operation} started: {raw_src} -> {raw_dst} ({kind})")

    try:
        timeout = max(30, min(int(args.get("timeout", 1800)), 3600))
    except (TypeError, ValueError):
        timeout = 1800
    is_move = operation == "move"
    command_name = ""
    exit_code = -1
    output = ""

    if os.name == "nt" and shutil.which("robocopy"):
        command_name = "robocopy"
        if p_src.is_dir():
            command = ["robocopy", str(p_src), str(p_dst), "/E", "/J", "/R:1", "/W:1", "/ETA"]
            if is_move:
                command.insert(3, "/MOVE")
        else:
            command = ["robocopy", str(p_src.parent), str(p_dst.parent), p_src.name, "/J", "/R:1", "/W:1", "/ETA"]
            if is_move:
                command.insert(4, "/MOV")
        exit_code, output = _run_transfer_command(command, operation, agent_id, timeout)
        success = 0 <= exit_code <= 7
        if success and p_src.is_file() and p_src.name != p_dst.name:
            copied = p_dst.parent / p_src.name
            if copied.exists():
                if is_move:
                    copied.replace(p_dst)
                else:
                    shutil.copy2(copied, p_dst)
    elif os.name != "nt" and shutil.which("rsync"):
        command_name = "rsync"
        if p_src.is_dir():
            command = ["rsync", "-a", "--info=progress2", f"{p_src}{os.sep}", f"{p_dst}{os.sep}"]
            exit_code, output = _run_transfer_command(command, operation, agent_id, timeout)
            success = exit_code == 0
            if success and is_move:
                shutil.rmtree(p_src)
        else:
            command = ["rsync", "-a", "--info=progress2", str(p_src), str(p_dst)]
            if is_move:
                command.insert(3, "--remove-source-files")
            exit_code, output = _run_transfer_command(command, operation, agent_id, timeout)
            success = exit_code == 0
    else:
        command_name = "cp"
        _transfer_log(agent_id, f"{operation} fallback command: {_display_command(['cp', '-a', str(p_src), str(p_dst)])}")
        try:
            if p_src.is_dir():
                shutil.copytree(p_src, p_dst, dirs_exist_ok=True)
                if is_move:
                    shutil.rmtree(p_src)
            else:
                shutil.copy2(p_src, p_dst)
                if is_move:
                    p_src.unlink()
            exit_code = 0
            success = True
            _transfer_log(agent_id, f"{operation} progress 100%")
        except OSError as exc:
            output = str(exc)
            success = False

    if exit_code == -3:
        _transfer_log(agent_id, f"{operation} cancelled by operator")
        return f"The {operation} operation was cancelled by the operator."

    if not success:
        _transfer_log(agent_id, f"{operation} failed via {command_name} (exit {exit_code})")
        return f"Error: {operation} failed via {command_name} (exit code {exit_code}).\n{output}"

    _transfer_log(agent_id, f"{operation} progress 100%")
    _transfer_log(agent_id, f"{operation} complete via {command_name}: {p_dst}")
    verb = "copied" if operation == "copy" else "moved"
    return f"Successfully {verb} '{raw_src}' to '{raw_dst}' via {command_name} (exit code {exit_code})."


def _exec_copy_file(args: dict, agent_id: Optional[str] = None) -> str:
    return _exec_transfer(args, "copy", agent_id)


def _exec_move_file(args: dict, agent_id: Optional[str] = None) -> str:
    return _exec_transfer(args, "move", agent_id)


def _exec_list_directory_tree(args: dict) -> str:
    raw_path = args.get("path", "")
    max_depth = int(args.get("max_depth", 3))
    p = _resolve_path(raw_path)
        
    if not p.is_dir():
        return f"Error: Not a directory: {raw_path} (resolved to: {p})"
        
    def _build_tree(dir_path: pathlib.Path, current_depth: int = 0) -> list[str]:
        if current_depth > max_depth:
            return ["  " * current_depth + "... (max depth reached)"]
            
        lines = []
        try:
            entries = sorted(list(dir_path.iterdir()), key=lambda x: (not x.is_dir(), x.name))
            for entry in entries:
                if entry.name in (".git", "node_modules", ".next", ".venv"):
                    lines.append("  " * current_depth + f"📂 {entry.name}/ (skipped)")
                    continue
                if entry.is_dir():
                    lines.append("  " * current_depth + f"📂 {entry.name}/")
                    lines.extend(_build_tree(entry, current_depth + 1))
                else:
                    lines.append("  " * current_depth + f"📄 {entry.name}")
        except Exception as e:
            lines.append("  " * current_depth + f"! Error reading: {e}")
        return lines

    tree = _build_tree(p)
    return f"Directory Tree for {raw_path} (max depth {max_depth}):\n" + "\n".join(tree[:2000])


def _exec_get_file_metadata(args: dict) -> str:
    raw_path = args.get("path", "")
    p = _resolve_path(raw_path)
        
    if not p.exists():
        return f"Error: Path not found: {raw_path} (resolved to: {p})"
        
    try:
        stat_info = p.stat()
        is_dir = p.is_dir()
        
        size = stat_info.st_size
        created = datetime.fromtimestamp(stat_info.st_ctime).isoformat()
        modified = datetime.fromtimestamp(stat_info.st_mtime).isoformat()
        permissions = stat.filemode(stat_info.st_mode)
        
        return (
            f"Metadata for {raw_path}:\n"
            f"- Type: {'Directory' if is_dir else 'File'}\n"
            f"- Size: {size:,} bytes\n"
            f"- Created: {created}\n"
            f"- Modified: {modified}\n"
            f"- Permissions: {permissions}"
        )
    except Exception as e:
        return f"Error reading metadata: {e}"


def _adapt_powershell_command(cmd: str) -> str:
    """Adapt common POSIX-isms in LLM commands so PowerShell 5.1 runs cleanly on Windows."""
    adapted = cmd.strip()
    adapted = re.sub(r"\bpython3\b", "python", adapted)
    adapted = adapted.replace("2>/dev/null", "2>$null")
    adapted = re.sub(r"/workspace(?=[\\/\s'\"`]|$)", ".", adapted)

    # Replace unquoted `&&` with PowerShell exit-code checked `;`
    out: list[str] = []
    quote: Optional[str] = None
    i = 0
    n = len(adapted)
    while i < n:
        ch = adapted[i]
        if ch in ("'", '"') and (i == 0 or adapted[i - 1] != "\\"):
            quote = None if quote == ch else (ch if quote is None else quote)
            out.append(ch)
            i += 1
            continue
        if quote is None and adapted.startswith("&&", i):
            out.append(" ; if ($?) { ")
            # Close brace at next chain or end by using exit-on-fail pattern instead
            out.pop()
            out.append("; if (-not $?) { exit 1 }; ")
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _exec_terminal(args: dict) -> str:
    """Run a shell command from the workspace with bounded runtime and output."""
    command = args.get("command", "")
    if not isinstance(command, str) or not command.strip():
        return "Error: terminal requires a non-empty command."

    raw_cwd = args.get("cwd", "")
    cwd = _resolve_path(raw_cwd, prefer_backend=False) if raw_cwd else pathlib.Path(WORKSPACE_ROOT)
    try:
        cwd = cwd.resolve()
    except OSError as exc:
        return f"Error resolving terminal cwd '{raw_cwd}': {exc}"

    workspace = pathlib.Path(WORKSPACE_ROOT).resolve()
    try:
        cwd.relative_to(workspace)
    except ValueError:
        return f"Error: terminal cwd must stay inside the workspace: {cwd}"
    if not cwd.is_dir():
        return f"Error: terminal cwd is not a directory: {cwd}"

    try:
        timeout = max(1, min(int(args.get("timeout", 30)), 120))
    except (TypeError, ValueError):
        timeout = 30

    # Match the host's normal shell on Windows so agents can use commands such
    # as Get-ChildItem, Select-String, and Move-Item consistently.
    if os.name == "nt":
        ps_command = _adapt_powershell_command(command)
        shell_command: str | list[str] = [
            os.environ.get("HIVE_TERMINAL_SHELL", "powershell.exe"),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            ps_command,
        ]
        use_shell = False
    else:
        shell_command = command
        use_shell = True

    try:
        completed = subprocess.run(
            shell_command,
            cwd=str(cwd),
            shell=use_shell,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or "")[-20_000:]
        stderr = (exc.stderr or "")[-20_000:]
        return (
            f"Terminal command timed out after {timeout}s (cwd: {cwd}).\n"
            f"stdout:\n{stdout}\n\nstderr:\n{stderr}"
        )
    except OSError as exc:
        return f"Error starting terminal command in '{cwd}': {exc}"

    stdout = (completed.stdout or "")[-20_000:]
    stderr = (completed.stderr or "")[-20_000:]
    return (
        f"Terminal result (exit code {completed.returncode}, cwd: {cwd}):\n"
        f"stdout:\n{stdout or '(empty)'}\n\nstderr:\n{stderr or '(empty)'}"
    )


def _exec_sqlite(args: dict, operation: str) -> str:
    """Execute sqlite read_query / write_query / list_tables / describe_table / create_table."""
    tools_env = _load_tools_env()
    db_path = tools_env.get("SQLITE_DB_PATH") or os.environ.get("SQLITE_DB_PATH", "./prismspace.db")
    if not pathlib.Path(db_path).is_absolute():
        db_path = str(pathlib.Path(WORKSPACE_ROOT) / db_path)

    try:
        con = sqlite3.connect(db_path)
        cur = con.cursor()

        if operation == "list_tables":
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            tables = [row[0] for row in cur.fetchall()]
            return f"Tables in '{db_path}':\n" + ("\n".join(tables) if tables else "(empty database)")

        if operation == "describe_table":
            table = args.get("table", "")
            cur.execute(f"PRAGMA table_info({table})")
            rows = cur.fetchall()
            header = "cid | name | type | notnull | dflt_value | pk"
            body = "\n".join(" | ".join(str(c) for c in row) for row in rows)
            return f"Schema for '{table}':\n{header}\n{body}"

        sql = args.get("sql", args.get("query", ""))
        if not sql:
            return "Error: no SQL provided"

        cur.execute(sql)
        if operation in ("write_query", "create_table"):
            con.commit()
            return f"OK — {cur.rowcount} row(s) affected."

        # read_query
        rows = cur.fetchall()
        if not rows:
            return "Query returned 0 rows."
        cols = [d[0] for d in (cur.description or [])]
        records = [dict(zip(cols, row)) for row in rows[:100]]
        extra = f"\n... ({len(rows) - 100} more rows)" if len(rows) > 100 else ""
        return json.dumps(records, indent=2, default=str) + extra

    except sqlite3.Error as exc:
        return f"SQLite error: {exc}"
    finally:
        try:
            con.close()
        except Exception:
            pass


# Simple in-process memory store (persists for the lifetime of the backend process)
_memory_store: dict[str, str] = {}


def _exec_memory(args: dict, operation: str) -> str:
    """Execute memory set/get/list/delete operations."""
    if operation == "set_memory":
        key = args.get("key", "")
        value = args.get("value", "")
        _memory_store[key] = str(value)
        return f"Memory set: '{key}' = '{value}'"
    elif operation == "get_memory":
        key = args.get("key", "")
        val = _memory_store.get(key)
        return f"Memory '{key}': {val}" if val is not None else f"Key '{key}' not found in memory."
    elif operation == "list_memory":
        if not _memory_store:
            return "Memory store is empty."
        return "Memory store keys:\n" + "\n".join(f"  {k}: {v}" for k, v in _memory_store.items())
    elif operation == "delete_memory":
        key = args.get("key", "")
        removed = _memory_store.pop(key, None)
        return f"Deleted '{key}'." if removed is not None else f"Key '{key}' not found."
    return f"Unknown memory operation: {operation}"


def _gmail_msg_text(msg: dict) -> str:
    """Extract readable plain text from a Gmail message dict (recursive payload)."""
    import base64 as _b64
    parts: list[tuple[str, str]] = []

    def _walk(p: dict) -> None:
        body = p.get("body") or {}
        data = body.get("data") or ""
        if data:
            parts.append((str(p.get("mimeType", "") or ""), data))
        for sub in (p.get("parts") or []):
            _walk(sub)

    _walk(msg.get("payload") or {})
    text = ""
    for mime, data in parts:
        try:
            content = _b64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        except Exception:
            continue
        if not content or not content.strip():
            continue
        if mime == "text/plain":
            text = content
            break
        if mime == "text/html":
            html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", content)
            html = re.sub(r"(?i)<br\s*/?>", "\n", html)
            html = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", html)
            text = re.sub(r"(?s)<[^>]+>", " ", html)
            break
    return re.sub(r"[ \t\r\n\f\v]+", " ", text).strip()


def _gmail_headers(msg: dict) -> dict:
    hdrs: dict[str, str] = {}
    for h in ((msg.get("payload") or {}).get("headers") or []):
        name = str(h.get("name", "")).lower()
        hdrs[name] = str(h.get("value", ""))
    return hdrs


def _exec_gmail(tool: str, args: dict, user_id: Optional[str] = None) -> str:
    """Per-user Gmail executor. Uses the calling user's OAuth token, never the shared .env."""
    import httpx as _httpx
    import concurrent.futures as _cf
    token: Optional[str] = None
    if _GMAIL_OAUTH_AVAILABLE and user_id:
        try:
            token = _gmail_oauth.get_valid_access_token(user_id)  # type: ignore
        except Exception as exc:
            return f"Gmail auth error for user {user_id}: {exc}"
    if not token:  # admin fallback (single-user dev)
        token = os.environ.get("GOOGLE_ACCESS_TOKEN", "")
    if not token:
        return ("Gmail not connected. User must click 'Connect Gmail' "
                "(GET /api/auth/google/login) and complete OAuth first.")
    base = "https://gmail.googleapis.com/gmail/v1/users/me"
    hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _fails(r) -> str:
        if r.status_code == 401:
            return "Gmail token expired. Reconnect via Connect Gmail."
        return f"Gmail API error ({r.status_code}): {r.text[:300]}"

    try:
        if tool == "gmail_list_messages":
            r = _httpx.get(f"{base}/messages", headers=hdr,
                           params={"q": args.get("query", "is:unread"),
                                   "maxResults": max(1, min(500, int(args.get("max_results", 10))))},
                           timeout=20.0)
            if r.status_code != 200:
                return _fails(r)
            mids = [m.get("id") for m in (r.json().get("messages") or []) if m.get("id")]
            if not mids:
                return f"No messages match query: {args.get('query', 'is:unread')}"

            def _row(mid: str) -> dict:
                rr = _httpx.get(f"{base}/messages/{mid}", headers=hdr,
                                params={"format": "metadata"}, timeout=20.0)
                if rr.status_code != 200:
                    return {"id": mid, "error": str(rr.status_code)}
                m = rr.json()
                h = _gmail_headers(m)
                return {
                    "id": mid,
                    "from": h.get("from", ""),
                    "subject": h.get("subject", "(no subject)"),
                    "date": h.get("date", ""),
                    "snippet": (m.get("snippet") or "")[:160],
                }

            fetch = mids[:20]
            with _cf.ThreadPoolExecutor(max_workers=8) as pool:
                rows = [row for row in pool.map(_row, fetch) if "error" not in row]
            lines = [
                f"[{i}] {row['subject']}\n    From: {row['from']}\n    Date: {row['date']}\n"
                f"    id={row['id']}\n    Snippet: {row['snippet']}"
                for i, row in enumerate(rows, 1)
            ]
            if len(mids) > len(fetch):
                lines.append(f"... {len(mids) - len(fetch)} more match(es): {', '.join(mids[len(fetch):])}")
            return "\n\n".join(lines)[:8000]
        elif tool == "gmail_get_message":
            mid = str(args.get("message_id", ""))
            if not mid or "/" in mid or ".." in mid:
                return "Error: valid message_id is required"
            r = _httpx.get(f"{base}/messages/{mid}", headers=hdr,
                           params={"format": args.get("format", "full")}, timeout=20.0)
            if r.status_code != 200:
                return _fails(r)
            m = r.json()
            h = _gmail_headers(m)
            body = _gmail_msg_text(m) or "(no text body)"
            head = (
                f"Subject: {h.get('subject', '(no subject)')}\n"
                f"From: {h.get('from', '')}\n"
                f"To: {h.get('to', '')}\n"
                f"Date: {h.get('date', '')}\n"
                f"id: {m.get('id')}"
            )
            return f"{head}\n\n{body}"[:8000]
        elif tool == "gmail_list_labels":
            r = _httpx.get(f"{base}/labels", headers=hdr, timeout=20.0)
            if r.status_code != 200:
                return _fails(r)
            labels = r.json().get("labels") or []
            return "\n".join(
                f"- {l.get('name')}  (id={l.get('id')}, type={l.get('type')})" for l in labels
            )[:8000]
        elif tool in ("gmail_send_message", "gmail_send_email", "send_email"):
            import base64 as _b64
            from email.mime.text import MIMEText as _MIMEText
            to = str(args.get("to", "") or args.get("recipient", "") or args.get("to_email", "")).strip()
            subject = str(args.get("subject", "") or "(no subject)")
            body = str(args.get("body", "") or args.get("html", "") or args.get("content", "") or args.get("text", ""))
            if not to or "@" not in to:
                return "Error: valid 'to' email address is required"
            if not body:
                return "Error: email 'body' is required"
            msg = _MIMEText(body, "plain", "utf-8")
            msg["To"] = to
            msg["Subject"] = subject
            raw = _b64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            r = _httpx.post(f"{base}/messages/send", headers=hdr, json={"raw": raw}, timeout=20.0)
            if r.status_code != 200:
                return _fails(r)
            res = r.json()
            return f"Email sent to {to}. id={res.get('id')}, thread_id={res.get('threadId')}"
        else:
            return f"Gmail tool '{tool}' needs approval — supported: list/get/labels/send."
    except Exception as exc:
        return f"Gmail request failed: {exc}"


def _exec_github(tool: str, args: dict, github_user_id: Optional[str] = None) -> str:
    """Execute GitHub MCP tools using per-user GitHub OAuth token (or env PAT fallback)."""
    import httpx as _httpx
    oauth_token: Optional[str] = None
    if _GITHUB_OAUTH_AVAILABLE and github_user_id:
        try:
            oauth_token = _github_oauth.get_valid_access_token(github_user_id)  # type: ignore
        except Exception as exc:
            return f"GitHub auth error for user {github_user_id}: {exc}"
    tools_env = _load_tools_env()
    token = (
        oauth_token
        or tools_env.get("GITHUB_PERSONAL_ACCESS_TOKEN")
        or os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN")
        or tools_env.get("GITHUB_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
    )
    headers = {"Accept": "application/vnd.github.v3+json", "User-Agent": "PrismSpace-AgentSwarm"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        if tool in ("github_get_repo", "get_repo"):
            owner = str(args.get("owner", "")).strip()
            repo = str(args.get("repo", "")).strip()
            if not owner or not repo:
                return "Error: 'owner' and 'repo' are required."
            r = _httpx.get(f"https://api.github.com/repos/{owner}/{repo}", headers=headers, timeout=20.0)
            if r.status_code == 200:
                data = r.json()
                return json.dumps({
                    "full_name": data.get("full_name"),
                    "description": data.get("description"),
                    "stars": data.get("stargazers_count"),
                    "forks": data.get("forks_count"),
                    "default_branch": data.get("default_branch"),
                    "open_issues": data.get("open_issues_count"),
                }, indent=2)
            return f"GitHub API error ({r.status_code}): {r.text[:300]}"
        elif tool in ("github_search_code", "search_code"):
            query = str(args.get("query", "")).strip()
            if not query:
                return "Error: 'query' parameter is required."
            r = _httpx.get(
                "https://api.github.com/search/code",
                headers=headers,
                params={"q": query, "per_page": 5},
                timeout=20.0,
            )
            return r.text[:4000] if r.status_code == 200 else f"GitHub Search error ({r.status_code}): {r.text[:300]}"
        elif tool in ("github_list_issues", "list_issues"):
            owner = str(args.get("owner", "")).strip()
            repo = str(args.get("repo", "")).strip()
            state = args.get("state", "open")
            if not owner or not repo:
                return "Error: 'owner' and 'repo' are required."
            r = _httpx.get(
                f"https://api.github.com/repos/{owner}/{repo}/issues",
                headers=headers,
                params={"state": state, "per_page": 10},
                timeout=20.0,
            )
            return r.text[:5000] if r.status_code == 200 else f"GitHub Issues error ({r.status_code}): {r.text[:300]}"
        return f"GitHub tool '{tool}' executed."
    except Exception as exc:
        return f"GitHub request failed: {exc}"


def _get_google_oauth_token(user_id: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """Return (access_token, error_message) for the calling user's shared Google OAuth session."""
    if _GMAIL_OAUTH_AVAILABLE and user_id:
        try:
            tok = _gmail_oauth.get_valid_access_token(user_id)  # type: ignore
            if tok:
                return tok, None
        except Exception as exc:
            return None, f"Google OAuth error for user {user_id}: {exc}"
    env_tok = os.environ.get("GOOGLE_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok, None
    return None, None


def _google_api_err(service: str, r) -> str:
    if r.status_code == 401:
        return f"{service} token expired or invalid. Reconnect Google Workspace in Swarm Settings."
    if r.status_code == 403:
        return (
            f"{service} permission denied (403). Make sure the {service} API is enabled in Google Cloud, "
            f"its scope is added in Data access, and reconnect Google Workspace. Details: {r.text[:250]}"
        )
    return f"{service} API error ({r.status_code}): {r.text[:300]}"


def _exec_google_drive(tool: str, args: dict, user_id: Optional[str] = None) -> str:
    """Execute Google Drive MCP operations using shared per-user OAuth token (or env fallback)."""
    import httpx as _httpx
    import json as _json

    oauth_token, oauth_err = _get_google_oauth_token(user_id)
    if oauth_err:
        return oauth_err

    tools_env = _load_tools_env()
    token = (
        oauth_token
        or tools_env.get("GOOGLE_DRIVE_CREDENTIALS")
        or os.environ.get("GOOGLE_DRIVE_CREDENTIALS")
        or tools_env.get("GDRIVE_API_KEY")
        or os.environ.get("GDRIVE_API_KEY")
    )
    if not token:
        return (
            "Google Drive not connected. Click 'Connect' under Google Workspace in Agent Swarm "
            "(or save GOOGLE_DRIVE_CREDENTIALS / GDRIVE_API_KEY in Swarm Settings > MCP Tokens)."
        )

    is_api_key = str(token).startswith("AIza")
    headers = {} if is_api_key else {"Authorization": f"Bearer {token}"}
    base = "https://www.googleapis.com/drive/v3/files"

    try:
        if tool in ("gdrive_read", "read_doc"):
            file_id = str(args.get("file_id", "")).strip()
            if not file_id:
                return "gdrive_read requires file_id"
            meta_params: dict = {"fields": "id,name,mimeType,webViewLink"}
            if is_api_key:
                meta_params["key"] = token
            mr = _httpx.get(f"{base}/{file_id}", headers=headers, params=meta_params, timeout=20.0)
            if mr.status_code != 200:
                return _google_api_err("Google Drive", mr)
            meta = mr.json()
            mime = meta.get("mimeType", "")
            export_mime = args.get("mime_type") or (
                "text/plain" if mime == "application/vnd.google-apps.document"
                else "text/csv" if mime == "application/vnd.google-apps.spreadsheet"
                else "text/plain" if mime == "application/vnd.google-apps.presentation"
                else None
            )
            if export_mime:
                ep: dict = {"mimeType": export_mime}
                if is_api_key:
                    ep["key"] = token
                cr = _httpx.get(f"{base}/{file_id}/export", headers=headers, params=ep, timeout=20.0)
            else:
                cp: dict = {"alt": "media"}
                if is_api_key:
                    cp["key"] = token
                cr = _httpx.get(f"{base}/{file_id}", headers=headers, params=cp, timeout=20.0)
            if cr.status_code != 200:
                return _google_api_err("Google Drive", cr)
            return f"File: {meta.get('name')} ({mime})\n\n{cr.text[:6000]}"

        if tool in ("gdrive_create", "create_drive_file"):
            if is_api_key:
                return "Creating Drive files requires Google OAuth (not a read-only API key)."
            name = str(args.get("name", "Untitled.txt")).strip()
            content = str(args.get("content", ""))
            mime_type = str(args.get("mime_type", "text/plain"))
            boundary = "prismspace_drive_boundary"
            metadata: dict = {"name": name, "mimeType": mime_type}
            if args.get("folder_id"):
                metadata["parents"] = [str(args["folder_id"])]
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{_json.dumps(metadata)}\r\n"
                f"--{boundary}\r\n"
                f"Content-Type: {mime_type}; charset=UTF-8\r\n\r\n"
                f"{content}\r\n"
                f"--{boundary}--"
            ).encode("utf-8")
            up_headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            }
            r = _httpx.post(
                "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,mimeType,webViewLink",
                headers=up_headers,
                content=body,
                timeout=30.0,
            )
            return r.text[:2000] if r.status_code in (200, 201) else _google_api_err("Google Drive", r)

        # gdrive_search / gdrive_list
        if tool == "gdrive_list":
            folder_id = str(args.get("folder_id", "")).strip()
            query = f"'{folder_id}' in parents and trashed = false" if folder_id else "trashed = false"
        else:
            raw_q = str(args.get("query", "")).strip()
            if not raw_q:
                query = "trashed = false"
            elif any(op in raw_q for op in ("contains", "=", " in ", "trashed")):
                query = raw_q
            else:
                escaped = raw_q.replace("'", "\\'")
                query = f"name contains '{escaped}' and trashed = false"

        page_size = max(1, min(50, int(args.get("max_results", 10))))
        params: dict = {
            "q": query,
            "pageSize": page_size,
            "fields": "files(id, name, mimeType, webViewLink, modifiedTime)",
            "orderBy": "modifiedTime desc",
        }
        if is_api_key:
            params["key"] = token
        r = _httpx.get(base, headers=headers, params=params, timeout=20.0)
        return r.text[:5000] if r.status_code == 200 else _google_api_err("Google Drive", r)
    except Exception as exc:
        return f"Google Drive request failed: {exc}"


def _exec_google_docs(tool: str, args: dict, user_id: Optional[str] = None) -> str:
    """Execute Google Docs MCP operations using the shared per-user OAuth token."""
    import httpx as _httpx

    token, oauth_err = _get_google_oauth_token(user_id)
    if oauth_err:
        return oauth_err
    if not token:
        return "Google Docs not connected. Click 'Connect' under Google Workspace in Agent Swarm first."

    hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    base = "https://docs.googleapis.com/v1/documents"

    try:
        if tool in ("gdocs_create", "docs_create"):
            title = str(args.get("title", "Untitled Document")).strip()
            cr = _httpx.post(base, headers=hdr, json={"title": title}, timeout=20.0)
            if cr.status_code not in (200, 201):
                return _google_api_err("Google Docs", cr)
            doc = cr.json()
            doc_id = doc.get("documentId", "")
            content = str(args.get("content", ""))
            if content and doc_id:
                ur = _httpx.post(
                    f"{base}/{doc_id}:batchUpdate",
                    headers=hdr,
                    json={"requests": [{"insertText": {"location": {"index": 1}, "text": content}}]},
                    timeout=20.0,
                )
                if ur.status_code != 200:
                    return _google_api_err("Google Docs", ur)
            return f"Created Google Doc '{title}' (documentId={doc_id}, url=https://docs.google.com/document/d/{doc_id}/edit)"

        doc_id = str(args.get("document_id") or args.get("file_id") or "").strip()
        if not doc_id:
            return f"{tool} requires document_id"

        if tool in ("gdocs_append", "docs_append"):
            text = str(args.get("text") or args.get("content") or "")
            if not text:
                return "gdocs_append requires text"
            dr = _httpx.get(f"{base}/{doc_id}", headers=hdr, timeout=20.0)
            if dr.status_code != 200:
                return _google_api_err("Google Docs", dr)
            body_content = dr.json().get("body", {}).get("content", [])
            end_index = max(1, (body_content[-1].get("endIndex", 2) - 1) if body_content else 1)
            ur = _httpx.post(
                f"{base}/{doc_id}:batchUpdate",
                headers=hdr,
                json={"requests": [{"insertText": {"location": {"index": end_index}, "text": text}}]},
                timeout=20.0,
            )
            if ur.status_code != 200:
                return _google_api_err("Google Docs", ur)
            return f"Appended {len(text)} chars to Google Doc {doc_id}"

        # gdocs_read
        dr = _httpx.get(f"{base}/{doc_id}", headers=hdr, timeout=20.0)
        if dr.status_code != 200:
            return _google_api_err("Google Docs", dr)
        doc = dr.json()
        chunks: list[str] = []
        for elem in doc.get("body", {}).get("content", []):
            para = elem.get("paragraph")
            if not para:
                continue
            line = "".join(pe.get("textRun", {}).get("content", "") for pe in para.get("elements", []))
            if line:
                chunks.append(line)
        return f"Title: {doc.get('title', '')}\n\n{''.join(chunks)[:6000]}"
    except Exception as exc:
        return f"Google Docs request failed: {exc}"


def _exec_google_sheets(tool: str, args: dict, user_id: Optional[str] = None) -> str:
    """Execute Google Sheets MCP operations using the shared per-user OAuth token."""
    import httpx as _httpx
    import urllib.parse as _up

    token, oauth_err = _get_google_oauth_token(user_id)
    if oauth_err:
        return oauth_err
    if not token:
        return "Google Sheets not connected. Click 'Connect' under Google Workspace in Agent Swarm first."

    hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    base = "https://sheets.googleapis.com/v4/spreadsheets"

    try:
        if tool in ("gsheets_create", "sheets_create"):
            title = str(args.get("title", "Untitled Spreadsheet")).strip()
            r = _httpx.post(base, headers=hdr, json={"properties": {"title": title}}, timeout=20.0)
            if r.status_code not in (200, 201):
                return _google_api_err("Google Sheets", r)
            data = r.json()
            sid = data.get("spreadsheetId", "")
            return f"Created Google Sheet '{title}' (spreadsheetId={sid}, url={data.get('spreadsheetUrl', '')})"

        sid = str(args.get("spreadsheet_id") or args.get("file_id") or "").strip()
        if not sid:
            return f"{tool} requires spreadsheet_id"
        cell_range = _up.quote(str(args.get("range", "Sheet1!A1:Z100")), safe="!:")

        if tool in ("gsheets_write", "sheets_write"):
            values = args.get("values", [])
            r = _httpx.put(
                f"{base}/{sid}/values/{cell_range}",
                headers=hdr,
                params={"valueInputOption": "USER_ENTERED"},
                json={"values": values},
                timeout=20.0,
            )
            return r.text[:2000] if r.status_code == 200 else _google_api_err("Google Sheets", r)

        if tool in ("gsheets_append", "sheets_append"):
            values = args.get("values", [])
            r = _httpx.post(
                f"{base}/{sid}/values/{cell_range}:append",
                headers=hdr,
                params={"valueInputOption": "USER_ENTERED"},
                json={"values": values},
                timeout=20.0,
            )
            return r.text[:2000] if r.status_code == 200 else _google_api_err("Google Sheets", r)

        # gsheets_read
        r = _httpx.get(f"{base}/{sid}/values/{cell_range}", headers=hdr, timeout=20.0)
        return r.text[:6000] if r.status_code == 200 else _google_api_err("Google Sheets", r)
    except Exception as exc:
        return f"Google Sheets request failed: {exc}"


def _exec_google_calendar(tool: str, args: dict, user_id: Optional[str] = None) -> str:
    """Execute Google Calendar MCP operations using the shared per-user OAuth token."""
    import httpx as _httpx
    from datetime import datetime, timezone

    token, oauth_err = _get_google_oauth_token(user_id)
    if oauth_err:
        return oauth_err
    if not token:
        return "Google Calendar not connected. Click 'Connect' under Google Workspace in Agent Swarm first."

    hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    base = "https://www.googleapis.com/calendar/v3/calendars/primary/events"

    try:
        if tool in ("gcal_delete_event", "calendar_delete_event"):
            event_id = str(args.get("event_id", "")).strip()
            if not event_id:
                return "gcal_delete_event requires event_id"
            r = _httpx.delete(f"{base}/{event_id}", headers=hdr, timeout=20.0)
            if r.status_code in (200, 204):
                return f"Deleted Calendar event {event_id}"
            return _google_api_err("Google Calendar", r)

        if tool in ("gcal_create_event", "calendar_create_event"):
            summary = str(args.get("summary", "New Event")).strip()
            start = str(args.get("start", "")).strip()
            end = str(args.get("end", "")).strip()
            if not start or not end:
                return "gcal_create_event requires RFC3339 'start' and 'end' timestamps (or YYYY-MM-DD dates)"
            event_body: dict = {
                "summary": summary,
                "start": {"date": start} if len(start) == 10 else {"dateTime": start},
                "end": {"date": end} if len(end) == 10 else {"dateTime": end},
            }
            if args.get("description"):
                event_body["description"] = str(args["description"])
            if args.get("location"):
                event_body["location"] = str(args["location"])
            if isinstance(args.get("attendees"), list):
                event_body["attendees"] = [{"email": str(e)} for e in args["attendees"] if e]
            r = _httpx.post(base, headers=hdr, json=event_body, timeout=20.0)
            return r.text[:2500] if r.status_code in (200, 201) else _google_api_err("Google Calendar", r)

        # gcal_list_events
        max_results = max(1, min(50, int(args.get("max_results", 10))))
        params: dict = {
            "maxResults": max_results,
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeMin": str(args.get("time_min") or datetime.now(timezone.utc).isoformat()),
        }
        if args.get("time_max"):
            params["timeMax"] = str(args["time_max"])
        if args.get("query"):
            params["q"] = str(args["query"])
        r = _httpx.get(base, headers=hdr, params=params, timeout=20.0)
        return r.text[:6000] if r.status_code == 200 else _google_api_err("Google Calendar", r)
    except Exception as exc:
        return f"Google Calendar request failed: {exc}"


def _run_code_workspace_sandbox(
    files: list[dict[str, str]],
    entry_file: Optional[str] = None,
    stdin_text: str = "",
    command: Optional[str] = None,
) -> dict[str, Any]:
    """Compile/execute workspace virtual files inside an isolated temporary directory."""
    import sys
    import tempfile

    if not files:
        return {
            "ok": False,
            "exit_code": 1,
            "language": "unknown",
            "stdout": "",
            "stderr": "No workspace files provided to execute.",
            "duration_ms": 0,
        }

    t_start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="prism_ws_") as tmpdir:
        root = pathlib.Path(tmpdir).resolve()
        written: list[pathlib.Path] = []

        for item in files:
            rel_raw = str(item.get("path") or "").strip().lstrip("/\\")
            if not rel_raw or ".." in pathlib.PurePosixPath(rel_raw.replace("\\", "/")).parts:
                continue
            target = (root / rel_raw).resolve()
            if not str(target).startswith(str(root)):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(item.get("content") or ""), encoding="utf-8")
            written.append(target)

        if not written:
            return {
                "ok": False,
                "exit_code": 1,
                "language": "unknown",
                "stdout": "",
                "stderr": "No valid workspace file paths provided.",
                "duration_ms": 0,
            }

        rel_paths = [str(p.relative_to(root)).replace("\\", "/") for p in written]

        # Determine entry file
        chosen_rel = (entry_file or "").strip().lstrip("/\\")
        if not chosen_rel or chosen_rel not in rel_paths:
            for ext in (".py", ".js", ".mjs", ".c", ".cpp", ".cc", ".java", ".html", ".tsx", ".jsx"):
                match = next((p for p in rel_paths if p.lower().endswith(ext)), None)
                if match:
                    chosen_rel = match
                    break
            if not chosen_rel:
                chosen_rel = rel_paths[0]

        ext = pathlib.Path(chosen_rel).suffix.lower()

        def _exec(cmd: list[str], stdin_val: Optional[str] = None) -> tuple[int, str, str]:
            proc = subprocess.run(
                cmd,
                cwd=str(root),
                input=stdin_val,
                capture_output=True,
                text=True,
                timeout=12,
                encoding="utf-8",
                errors="replace",
            )
            return proc.returncode, proc.stdout[:8000], proc.stderr[:4000]

        try:
            # Explicit terminal command support (safe workspace-scoped commands)
            if command and command.strip():
                parts = shlex.split(command.strip())
                cmd_name = parts[0].lower() if parts else ""
                if cmd_name in ("python", "python3", "py") and len(parts) >= 2:
                    chosen_rel = parts[1]
                    ext = ".py"
                elif cmd_name in ("node",) and len(parts) >= 2:
                    chosen_rel = parts[1]
                    ext = ".js"
                elif cmd_name in ("gcc", "cc"):
                    ext = ".c"
                elif cmd_name in ("g++",):
                    ext = ".cpp"
                elif cmd_name in ("javac", "java"):
                    ext = ".java"

            if ext == ".py":
                code, out, err = _exec([sys.executable, chosen_rel], stdin_text or None)
                lang = "python"
            elif ext in (".js", ".mjs"):
                node_bin = shutil.which("node")
                if not node_bin:
                    return {"ok": False, "exit_code": 1, "language": "javascript", "stdout": "", "stderr": "Node.js is not installed on PATH.", "duration_ms": 0}
                code, out, err = _exec([node_bin, chosen_rel], stdin_text or None)
                lang = "javascript"
            elif ext == ".c":
                gcc_bin = shutil.which("gcc")
                if not gcc_bin:
                    return {"ok": False, "exit_code": 1, "language": "c", "stdout": "", "stderr": "gcc compiler is not installed on PATH.", "duration_ms": 0}
                c_files = [p for p in rel_paths if p.lower().endswith(".c")] or [chosen_rel]
                exe_path = str(root / ("main.exe" if os.name == "nt" else "main.out"))
                cc_code, cc_out, cc_err = _exec([gcc_bin, *c_files, "-o", exe_path])
                if cc_code != 0:
                    return {
                        "ok": False,
                        "exit_code": cc_code,
                        "language": "c",
                        "stdout": cc_out,
                        "stderr": cc_err or "C compilation failed",
                        "duration_ms": int((time.perf_counter() - t_start) * 1000),
                    }
                code, out, err = _exec([exe_path], stdin_text or None)
                lang = "c"
            elif ext in (".cpp", ".cc", ".cxx"):
                gpp_bin = shutil.which("g++")
                if not gpp_bin:
                    return {"ok": False, "exit_code": 1, "language": "cpp", "stdout": "", "stderr": "g++ compiler is not installed on PATH.", "duration_ms": 0}
                cpp_files = [p for p in rel_paths if p.lower().endswith((".cpp", ".cc", ".cxx"))] or [chosen_rel]
                exe_path = str(root / ("main.exe" if os.name == "nt" else "main.out"))
                cc_code, cc_out, cc_err = _exec([gpp_bin, "-std=c++17", *cpp_files, "-o", exe_path])
                if cc_code != 0:
                    return {
                        "ok": False,
                        "exit_code": cc_code,
                        "language": "cpp",
                        "stdout": cc_out,
                        "stderr": cc_err or "C++ compilation failed",
                        "duration_ms": int((time.perf_counter() - t_start) * 1000),
                    }
                code, out, err = _exec([exe_path], stdin_text or None)
                lang = "cpp"
            elif ext == ".java":
                javac_bin = shutil.which("javac")
                java_bin = shutil.which("java")
                if not javac_bin or not java_bin:
                    return {"ok": False, "exit_code": 1, "language": "java", "stdout": "", "stderr": "JDK (javac/java) is not installed on PATH.", "duration_ms": 0}
                java_files = [p for p in rel_paths if p.lower().endswith(".java")] or [chosen_rel]
                jc_code, jc_out, jc_err = _exec([javac_bin, *java_files])
                if jc_code != 0:
                    return {
                        "ok": False,
                        "exit_code": jc_code,
                        "language": "java",
                        "stdout": jc_out,
                        "stderr": jc_err or "Java compilation failed",
                        "duration_ms": int((time.perf_counter() - t_start) * 1000),
                    }
                main_class = pathlib.Path(chosen_rel).stem
                for jf in java_files:
                    txt = (root / jf).read_text(encoding="utf-8", errors="replace")
                    if "public static void main" in txt:
                        m = re.search(r"public\s+class\s+([A-Za-z_]\w*)", txt) or re.search(r"class\s+([A-Za-z_]\w*)", txt)
                        main_class = m.group(1) if m else pathlib.Path(jf).stem
                        break
                code, out, err = _exec([java_bin, main_class], stdin_text or None)
                lang = "java"
            elif ext in (".html", ".htm", ".tsx", ".jsx"):
                lang = "web"
                code = 0
                out = f"Verified {len(written)} web workspace file(s) ({', '.join(rel_paths)}). Live preview ready."
                err = ""
            else:
                return {
                    "ok": False,
                    "exit_code": 1,
                    "language": ext.lstrip(".") or "text",
                    "stdout": "",
                    "stderr": f"Unsupported execution file type: {chosen_rel}",
                    "duration_ms": int((time.perf_counter() - t_start) * 1000),
                }

            return {
                "ok": code == 0,
                "exit_code": code,
                "language": lang,
                "entry_file": chosen_rel,
                "stdout": out,
                "stderr": err,
                "duration_ms": int((time.perf_counter() - t_start) * 1000),
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "exit_code": 124,
                "language": ext.lstrip("."),
                "entry_file": chosen_rel,
                "stdout": "",
                "stderr": "Execution timed out after 12 seconds.",
                "duration_ms": int((time.perf_counter() - t_start) * 1000),
            }
        except Exception as exc:
            return {
                "ok": False,
                "exit_code": 1,
                "language": ext.lstrip("."),
                "entry_file": chosen_rel,
                "stdout": "",
                "stderr": f"Sandbox runner error: {exc}",
                "duration_ms": int((time.perf_counter() - t_start) * 1000),
            }


def _resolve_video_search_url(
    query: str,
    *,
    run_id: str = "default",
    worker: str = "Agent-A",
) -> tuple[Optional[str], str]:
    """Search for a video/media URL for a plain-text query and return (url, title)."""
    q = optimize_search_query(query) or query.strip()
    if not q:
        return None, ""
    resp = execute_structured_search(
        SearchRequest(query=q, search_type="videos", result_limit=6),
        run_id=run_id,
        worker=worker,
        log_fn=_log,
    )
    items = getattr(resp, "organic_results", None)
    if items is None and isinstance(resp, dict):
        items = resp.get("organic_results") or resp.get("results") or []
    for item in items or []:
        link = (
            item.get("link") or item.get("url")
            if isinstance(item, dict)
            else getattr(item, "link", None) or getattr(item, "url", None)
        )
        link_str = str(link or "").strip()
        if not link_str:
            continue
        title_val = (
            item.get("title") if isinstance(item, dict) else getattr(item, "title", "")
        )
        best = extract_best_media_url(link_str) or link_str
        return best, str(title_val or "").strip()
    return None, ""


def _dispatch_tool(
    tool_call: dict,
    user_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    worker: str = "Agent-A",
    github_user_id: Optional[str] = None,
) -> str:
    """Dispatch a parsed tool call to the correct executor."""
    tool = tool_call.get("tool", "").lower()
    args = tool_call.get("arguments", {})

    if tool in ("read_skill", "load_skill"):
        skill_name = args.get("name") or args.get("skill") or args.get("slug") or args.get("id") or ""
        loaded = read_skill_content(str(skill_name))
        if not loaded:
            available = ", ".join(s["id"] for s in list_skills())
            return f"Skill '{skill_name}' not found. Available skills: {available}"
        return f"## Skill: {loaded['name']} ({loaded['id']})\n\n{loaded['content']}"

    if tool == "workspace_write_file":
        rel_path = str(args.get("path") or args.get("filename") or "").strip()
        content = str(args.get("content") or "")
        if not agent_id:
            return "workspace_write_file error: missing active run id."
        res = write_workspace_file(agent_id, rel_path, content, worker=worker, log_fn=_log)
        if not res.get("ok"):
            return f"Error writing workspace file: {res.get('error')}"
        return f"Workspace file {res['action']}: `{res['path']}` ({res['bytes']} bytes). Visible live in Code Workspace."

    if tool == "workspace_read_file":
        rel_path = str(args.get("path") or args.get("filename") or "").strip()
        if not agent_id:
            return "workspace_read_file error: missing active run id."
        res = read_workspace_file(agent_id, rel_path, worker=worker)
        if not res.get("ok"):
            return f"Error: {res.get('error')}"
        return f"Contents of `{res['path']}`:\n\n{res['content']}"

    if tool == "workspace_list_files":
        if not agent_id:
            return "workspace_list_files error: missing active run id."
        ws_files = list_workspace_files(agent_id)
        if not ws_files:
            return "Workspace is currently empty (0 files)."
        return "Workspace files:\n- " + "\n- ".join(ws_files)

    if tool == "workspace_delete_file":
        rel_path = str(args.get("path") or args.get("filename") or "").strip()
        if not agent_id:
            return "workspace_delete_file error: missing active run id."
        res = delete_workspace_file(agent_id, rel_path, worker=worker)
        return f"Deleted `{rel_path}` from workspace." if res.get("ok") else f"File not found: `{rel_path}`"

    if tool in ("workspace_run", "run_code", "test_code"):
        files_arg = args.get("files")
        if not isinstance(files_arg, list) or not files_arg:
            code_str = args.get("code")
            fname = str(args.get("filename") or args.get("entry_file") or "").strip()
            if code_str is not None and str(code_str).strip():
                if not fname:
                    lang_hint = str(args.get("language") or "python").lower()
                    ext_map = {"python": "main.py", "py": "main.py", "javascript": "index.js", "js": "index.js", "c": "main.c", "cpp": "main.cpp", "c++": "main.cpp", "java": "Main.java", "html": "index.html"}
                    fname = ext_map.get(lang_hint, "main.py")
                files_arg = [{"path": fname, "content": str(code_str)}]
            else:
                files_arg = None
        if agent_id:
            res = run_in_workspace(
                agent_id,
                worker=worker,
                files=files_arg,
                entry_file=args.get("entry_file") or args.get("filename"),
                stdin_text=str(args.get("stdin") or ""),
                command=args.get("command"),
                log_fn=_log,
            )
        else:
            res = _run_code_workspace_sandbox(
                files=files_arg or [],
                entry_file=args.get("entry_file") or args.get("filename"),
                stdin_text=str(args.get("stdin") or ""),
                command=args.get("command"),
            )
        status = "PASSED" if res["ok"] else f"FAILED (exit {res['exit_code']})"
        parts = [f"[Code Workspace · {res['language']} · {status} · {res['duration_ms']}ms]"]
        if res["stdout"]:
            parts.append(f"STDOUT:\n{res['stdout']}")
        if res["stderr"]:
            parts.append(f"STDERR:\n{res['stderr']}")
        if not res["stdout"] and not res["stderr"]:
            parts.append("(no output)")
        return "\n\n".join(parts)

    # Structured Search & Extraction tools (DuckDuckGo default + Brave/Bing fallback)
    if tool in ("web_search", "search_web"):
        rid = agent_id or "default"
        try:
            q = str(args.get("query") or args.get("q") or "").strip()
            if not q:
                return "search_web error: `query` is required."
            s_req = SearchRequest(
                query=q,
                engine=args.get("engine"),
                language=args.get("language"),
                region=args.get("region"),
                result_limit=int(args.get("result_limit") or 10),
                time_range=args.get("time_range"),
                search_type=str(args.get("search_type") or "web"),  # type: ignore[arg-type]
                page=int(args.get("page") or 1),
            )
            resp = execute_structured_search(s_req, run_id=rid, worker=worker, log_fn=_log)
            return json.dumps(resp.model_dump(), ensure_ascii=False)
        except Exception as exc:
            return f"search_web error: {exc}"

    if tool == "multi_engine_search":
        rid = agent_id or "default"
        try:
            queries_arg = args.get("queries")
            if isinstance(queries_arg, str):
                queries_list = [queries_arg]
            elif isinstance(queries_arg, list):
                queries_list = [str(x) for x in queries_arg]
            else:
                queries_list = [str(args.get("query") or "")]
            engines_arg = args.get("engines") if isinstance(args.get("engines"), list) else None
            res = execute_multi_engine_search(
                queries_list,
                engines=engines_arg,
                result_limit=int(args.get("result_limit") or 10),
                language=args.get("language"),
                region=args.get("region"),
                search_type=str(args.get("search_type") or "web"),  # type: ignore[arg-type]
                run_id=rid,
                log_fn=_log,
            )
            return json.dumps(res, ensure_ascii=False)
        except Exception as exc:
            return f"multi_engine_search error: {exc}"

    if tool == "extract_page":
        rid = agent_id or "default"
        try:
            url_arg = str(args.get("url") or "").strip()
            if not url_arg:
                return "extract_page error: `url` is required."
            res = extract_structured_page(
                url_arg,
                run_id=rid,
                worker=worker,
                selector=str(args.get("selector") or ""),
                log_fn=_log,
            )
            return json.dumps(res, ensure_ascii=False)
        except Exception as exc:
            return f"extract_page error: {exc}"

    # Playwright Multi-Agent Browser MCP tools
    if tool in BROWSER_TOOLS:
        return execute_browser_tool(
            tool,
            args,
            run_id=agent_id or "default",
            worker=worker,
            log_fn=_log,
        )

    # Document Intelligence & Obscura Research tools
    if tool in DOCUMENT_TOOLS:
        rid = agent_id or "default"
        try:
            if tool == "research_web":
                topic = str(args.get("topic") or args.get("query") or "").strip()
                fmt = "excel" if str(args.get("output_format") or "").lower() == "excel" else "pdf"
                plan = build_research_plan(topic, output_format=fmt, force_web_research=True)
                srcs, lims = run_obscura_research(plan, run_id=rid, log_fn=_log)
                dossier = assemble_research_dossier(plan, srcs, lims)
                return format_dossier_for_llm(dossier, max_chars=7500)
            if tool == "create_pdf_report":
                from pdf_engine import PdfDocumentSpec, render_and_inspect_pdf
                from workspace_agent import get_workspace_dir

                spec_dict = args.get("spec") if isinstance(args.get("spec"), dict) else args
                spec = PdfDocumentSpec.model_validate(spec_dict)
                docs_dir = get_workspace_dir(rid) / "documents"
                out_path = docs_dir / (re.sub(r"[^A-Za-z0-9_-]+", "_", spec.title.lower())[:48] + ".pdf")
                res = render_and_inspect_pdf(spec, output_path=out_path, preview_dir=docs_dir / "tool_pages")
                return json.dumps({k: v for k, v in res.items() if k != "preview_pages"}, ensure_ascii=False)
            if tool == "create_excel_workbook":
                from excel_engine import ExcelWorkbookSpec, render_and_validate_workbook
                from workspace_agent import get_workspace_dir

                spec_dict = args.get("spec") if isinstance(args.get("spec"), dict) else args
                spec = ExcelWorkbookSpec.model_validate(spec_dict)
                docs_dir = get_workspace_dir(rid) / "documents"
                out_path = docs_dir / (re.sub(r"[^A-Za-z0-9_-]+", "_", spec.title.lower())[:48] + ".xlsx")
                res = render_and_validate_workbook(spec, output_path=out_path)
                return json.dumps({k: v for k, v in res.items() if k != "preview"}, ensure_ascii=False)
            if tool == "inspect_document":
                st = get_document_state(rid)
                return json.dumps({"artifacts": [{k: v for k, v in a.items() if k not in ("spec", "workbook_preview")} for a in st.get("artifacts", [])]}, ensure_ascii=False)
        except Exception as exc:
            return f"Document tool `{tool}` error: {exc}"

    # Media playback & OS media control tools
    if tool in MEDIA_TOOLS:
        try:
            if tool == "play_media":
                src = str(args.get("source") or args.get("url") or args.get("path") or "").strip()
                resolved_title = str(args.get("title") or "").strip()
                _looks_like_file_or_url = (
                    not src
                    or src.startswith(("http://", "https://", "file://", ".", "~"))
                    or "/" in src
                    or "\\" in src
                    or bool(pathlib.Path(src).suffix)
                    or (pathlib.Path(WORKSPACE_ROOT) / src).exists()
                )
                if not _looks_like_file_or_url:
                    q = optimize_search_query(src) or src
                    best_url, best_title = _resolve_video_search_url(
                        q,
                        run_id=agent_id or "default",
                        worker=worker,
                    )
                    if not best_url:
                        return json.dumps({
                            "ok": False,
                            "error": f"No playable video/media URL found for query '{q}'. Try searching first via search_web(query, search_type='videos').",
                        })
                    src = best_url
                    if not resolved_title:
                        resolved_title = best_title or q
                classified = classify_media_source(
                    src,
                    title=resolved_title,
                    media_type_hint=args.get("media_type"),
                    open_externally=bool(args.get("open_externally", False)),
                    workspace_root=pathlib.Path(WORKSPACE_ROOT),
                )
                ev = enqueue_media_event({
                    **classified,
                    "run_id": agent_id or "",
                    "worker": worker,
                })
                if agent_id and agent_id in _agents:
                    _agents[agent_id].setdefault("media_actions", []).append(ev)
                if classified["mode"] == "external_browser":
                    return json.dumps({
                        "ok": True,
                        "mode": "external_browser",
                        "url": classified["external_url"],
                        "title": classified["title"],
                        "message": f"Opened '{classified['title']}' in the system browser ({classified.get('reason', 'DRM / external site')}).",
                    })
                return json.dumps({
                    "ok": True,
                    "mode": "in_app",
                    "media_type": classified["media_type"],
                    "title": classified["title"],
                    "stream_url": classified["stream_url"],
                    "message": f"Now playing '{classified['title']}' ({classified['media_type']}) inside PrismSpace's Media Player.",
                })

            if tool == "open_in_browser":
                url_arg = str(args.get("url") or args.get("source") or "").strip()
                classified = classify_media_source(
                    url_arg,
                    title=str(args.get("title") or ""),
                    open_externally=True,
                    workspace_root=pathlib.Path(WORKSPACE_ROOT),
                )
                ev = enqueue_media_event({
                    **classified,
                    "run_id": agent_id or "",
                    "worker": worker,
                })
                if agent_id and agent_id in _agents:
                    _agents[agent_id].setdefault("media_actions", []).append(ev)
                return json.dumps({
                    "ok": True,
                    "mode": "external_browser",
                    "url": classified["external_url"],
                    "title": classified["title"],
                    "message": f"Dispatched '{classified['external_url']}' to open in the user's system browser.",
                })

            if tool == "media_control":
                cmd = str(args.get("command") or args.get("action") or "play_pause").strip()
                target = str(args.get("target") or "auto").strip().lower()
                in_app_ev = None
                if target != "os":
                    in_app_ev = enqueue_media_event({
                        "action": "control",
                        "command": cmd,
                        "target": target,
                        "run_id": agent_id or "",
                        "worker": worker,
                    })
                os_res = None
                if target == "os" or cmd in ("volume_up", "volume_down", "mute"):
                    os_res = execute_os_media_control(cmd)
                elif target == "auto":
                    # Best-effort OS dispatch only if no in-app track has been queued in this session.
                    recent = list_media_events(0).get("events") or []
                    has_in_app_play = any(e.get("action") == "play" for e in recent)
                    if not has_in_app_play:
                        os_res = execute_os_media_control(cmd)
                return json.dumps({
                    "ok": True,
                    "command": cmd,
                    "target": target,
                    "in_app_dispatched": bool(in_app_ev),
                    "os_result": os_res,
                })
        except Exception as exc:
            return f"Media tool error ({tool}): {exc}"

    # Update live MCP worker telemetry cursor for non-browser MCP tools too
    if agent_id:
        update_worker_cursor(
            agent_id,
            worker,
            "mcp",
            f"MCP: {tool}",
            active=True,
            browser_used=False,
        )

    # Filesystem tools
    if tool == "search_files":
        return _exec_search_files(args)
    if tool == "read_file":
        return _exec_read_file(args)
    if tool == "write_file":
        return _exec_write_file(args)
    if tool == "edit_file":
        return "edit_file: use read_file then write_file for now — direct patch execution coming soon."
    if tool == "create_directory":
        return _exec_create_directory(args)
    if tool == "delete_file":
        return _exec_delete_file(args)
    if tool == "move_file":
        return _exec_move_file(args, agent_id)
    if tool == "copy_file":
        return _exec_copy_file(args, agent_id)
    if tool == "list_directory_tree":
        return _exec_list_directory_tree(args)
    if tool == "get_file_metadata":
        return _exec_get_file_metadata(args)
    if tool == "terminal":
        return _exec_terminal(args)

    # Structured operating-system tools
    if tool in {
        "system_info", "disk_usage", "list_processes", "process_status", "stop_process", "restart_process",
        "list_services", "service_status", "start_service", "stop_service", "restart_service",
        "package_manager", "install_package", "get_environment", "set_environment", "remove_environment",
        "create_archive", "extract_archive", "get_permissions", "set_permissions",
        "list_scheduled_tasks", "create_scheduled_task", "delete_scheduled_task", "run_scheduled_task",
        "ping_host", "dns_lookup",
    }:
        return execute_os_tool(tool, args)

    # SQLite tools
    if tool in ("read_query", "write_query", "create_table", "list_tables", "describe_table"):
        return _exec_sqlite(args, tool)

    # Memory tools
    if tool in ("set_memory", "get_memory", "list_memory", "delete_memory"):
        return _exec_memory(args, tool)

    # Per-user Gmail MCP (read + send)
    if tool.startswith("gmail_") or tool == "send_email":
        return _exec_gmail(tool, args, user_id)

    # GitHub tools (per-user OAuth token + PAT fallback)
    if tool.startswith("github_") or tool in ("get_repo", "search_code", "list_issues", "create_pr", "get_commit"):
        return _exec_github(tool, args, github_user_id)

    # Google Drive tools (shared per-user OAuth token + env fallback)
    if tool.startswith("gdrive_") or tool.startswith("google_drive_") or tool in ("read_doc", "create_drive_file"):
        return _exec_google_drive(tool, args, user_id)

    # Google Docs tools (shared per-user OAuth token)
    if tool.startswith("gdocs_") or tool.startswith("docs_"):
        return _exec_google_docs(tool, args, user_id)

    # Google Sheets tools (shared per-user OAuth token)
    if tool.startswith("gsheets_") or tool.startswith("sheets_"):
        return _exec_google_sheets(tool, args, user_id)

    # Google Calendar tools (shared per-user OAuth token)
    if tool.startswith("gcal_") or tool.startswith("calendar_"):
        return _exec_google_calendar(tool, args, user_id)

    return (
        f"Tool '{tool}' was recognised but has no local executor. "
        "It will be handled by the MCP server process when integrated."
    )


def _tool_requires_approval(tool: str, args: dict) -> bool:
    if tool in WORKSPACE_TOOLS:
        # Strictly isolated to backend/.workspaces/<agent_id>/ — never touches host repo
        return False
    if (
        tool in DESTRUCTIVE_OS_TOOLS
        or tool in {
            "delete_file",
            "move_file",
            "write_file",
            "edit_file",
            "create_directory",
            "copy_file",
            "send_email",
            "create_pr",
            "gcal_delete_event",
            "set_environment",
            "remove_environment",
            "install_package",
        }
    ):
        return True
    if tool != "terminal":
        return False
    command = str(args.get("command", "")).lower()
    return bool(re.search(r"\b(remove-item|del|erase|rm|rmdir|move-item|mv|kill|taskkill|setx|chmod|chown|install|schtasks|systemctl\s+(start|stop|restart)|sudo)\b", command))


async def _await_tool_approval(agent_id: str, tool: str, args: dict) -> bool:
    if not _tool_requires_approval(tool, args):
        return True

    lock = _tool_approval_locks.setdefault(agent_id, asyncio.Lock())
    async with lock:
        agent = _agents[agent_id]
        approval_id = uuid.uuid4().hex[:12]
        pending = {
            "id": approval_id,
            "tool": tool,
            "arguments": args,
            "reason": f"The `{tool}` operation can change system or workspace state.",
        }
        agent["pending_approval"] = pending
        agent["status"] = "awaiting_approval"
        agent["updated_at"] = datetime.utcnow().isoformat()
        _tool_approval_decisions.pop(agent_id, None)
        event = asyncio.Event()
        _tool_approval_events[agent_id] = event
        _log(agent_id, f"[APPROVAL] Waiting for operator approval before `{tool}` ({approval_id})")

        try:
            await asyncio.wait_for(event.wait(), timeout=300)
        except asyncio.TimeoutError:
            _log(agent_id, f"[APPROVAL] Timed out for `{tool}` ({approval_id})")
            approved = False
        else:
            approved = _tool_approval_decisions.pop(agent_id, False)
        finally:
            _tool_approval_events.pop(agent_id, None)
            agent["pending_approval"] = None
            if agent.get("status") == "awaiting_approval":
                agent["status"] = "running"
                agent["updated_at"] = datetime.utcnow().isoformat()

        _log(agent_id, f"[APPROVAL] {'Approved' if approved else 'Rejected'} `{tool}` ({approval_id})")
        return approved


async def _tool_use_loop(
    agent_id: str,
    initial_response: str,
    request: "CreateAgentRequest",
    max_iterations: int = 10,
    max_correction_attempts: int = 1,
    worker: str = "Agent-A",
    system_prompt: Optional[str] = None,
    provider_override: Optional[str] = None,
    model_override: Optional[str] = None,
    api_key_override: Optional[str] = None,
    objective_override: Optional[str] = None,
) -> str:
    """
    Implements a strict ReAct loop (Reason → Act → STOP → Observe) with 
    aggressive self-correction for hallucination prevention.
    """
    active_provider = (provider_override or request.provider).lower()
    active_model = model_override or request.model
    active_api_key = api_key_override if api_key_override is not None else request.api_key
    active_objective = objective_override or request.objective

    conversation_history: list[dict[str, str]] = _normalise_chat_history(request.chat_history)
    conversation_history.append({"role": "user", "content": active_objective})
    
    current_response = initial_response
    iteration = 0
    correction_attempts = 0
    
    while iteration < max_iterations:
        iteration += 1
        
        # Check if current response contains a tool call
        tool_calls = _parse_tool_calls(current_response)
        
        if not tool_calls:
            if iteration == 1 and correction_attempts < max_correction_attempts:
                correction_attempts += 1
                
                _log(agent_id, f"⚠️ [{worker}] HALLUCINATION DETECTED on iteration {iteration} (attempt {correction_attempts}/{max_correction_attempts})")
                _log(agent_id, f"   [{worker}] Model output conversational text instead of tool call JSON")
                _log(agent_id, f"   Response preview: {current_response[:200].replace(chr(10), ' ')}...")
                
                conversation_history.append({"role": "assistant", "content": current_response})
                
                ws_active = bool(get_workspace_state(agent_id).get("enabled"))
                if ws_active:
                    correction_message = (
                        "You must work inside the isolated Code Workspace using ONE JSON tool call and STOP:\n"
                        "```json\n"
                        '{"tool": "workspace_write_file", "arguments": {"path": "index.html", "content": "..."}}\n'
                        "```\n"
                        "Available Workspace tools:\n"
                        "- workspace_write_file(path, content)\n"
                        "- workspace_read_file(path)\n"
                        "- workspace_list_files()\n"
                        "- workspace_delete_file(path)\n"
                        "- workspace_run(command?, entry_file?, stdin?)\n\n"
                        f"Original task: {active_objective}\n\n"
                        "Output ONE JSON tool call and nothing else."
                    )
                else:
                    correction_message = (
                        "❌ ERROR: HALLUCINATION DETECTED ❌\n\n"
                        "You output a conversational summary instead of executing tools.\n"
                        "This is FORBIDDEN. You are NOT allowed to:\n"
                        "- Describe what you plan to do\n"
                        "- Summarize what you 'did' without actually calling tools\n"
                        "- Write conversational responses before calling tools\n"
                        "- Imagine or fabricate tool execution results\n\n"
                        
                        "YOU MUST:\n"
                        "1. Output ONLY a raw JSON tool call object in a code block\n"
                        "2. Use this EXACT format:\n"
                        "```json\n"
                        '{"tool": "tool_name", "arguments": {"key": "value"}}\n'
                        "```\n"
                        "3. STOP IMMEDIATELY after the closing ```\n"
                        "4. DO NOT write anything else\n\n"
                        
                        "Available tools you can call:\n"
                        "- browser_navigate: Open a URL in headless Obscura (url)\n"
                        "- browser_click: Click an element (selector, text, or x/y)\n"
                        "- browser_type: Type into an input (selector, text, submit)\n"
                        "- browser_scroll: Scroll page (direction, amount)\n"
                        "- browser_extract: Extract page headings, links, and text (selector, include_links)\n"
                        "- browser_screenshot: Capture live viewport screenshot (full_page)\n"
                        "- play_media: Play local media files/direct URLs in PrismSpace or open YouTube/DRM sites in system browser (source, title?, open_externally?)\n"
                        "- open_in_browser: Open a URL in the user's system browser (url, title?)\n"
                        "- media_control: Control PrismSpace/OS media playback (command: play_pause|play|pause|next|previous|stop|volume_up|volume_down|mute, target?)\n"
                        "- search_files / read_file / write_file / list_directory_tree: Workspace files\n"
                        "- terminal: Run a shell command in the workspace (command, cwd, timeout)\n"
                        "- set_memory / get_memory / list_memory: Persistent MCP memory store\n"
                        "- read_query / write_query / list_tables: SQLite MCP database\n"
                        "- github_get_repo / github_search_code / github_list_issues: GitHub MCP\n"
                        "- gmail_list_messages / gmail_get_message / send_email: Gmail MCP\n"
                        "- gdrive_search / gdrive_list / gdrive_read / gdrive_create: Google Drive MCP\n"
                        "- gdocs_read / gdocs_create / gdocs_append: Google Docs MCP\n"
                        "- gsheets_read / gsheets_write / gsheets_append / gsheets_create: Google Sheets MCP\n"
                        "- gcal_list_events / gcal_create_event / gcal_delete_event: Google Calendar MCP\n\n"
                        
                        f"Original user request: {active_objective}\n\n"
                        
                        "NOW: Output the JSON tool call and NOTHING ELSE."
                    )
                
                conversation_history.append({"role": "user", "content": correction_message})
                
                _log(agent_id, f"🔄 [{worker}] Forcing retry with correction prompt (attempt {correction_attempts}/{max_correction_attempts})...")
                try:
                    _orpo_record_trace(
                        agent_id,
                        "retry",
                        worker=worker,
                        provider=active_provider,
                        model=active_model,
                        status="retried",
                        input_summary=active_objective,
                        output_summary=current_response,
                        metadata={"attempt": correction_attempts, "reason": "missing_tool_call"},
                    )
                except Exception:
                    pass
                
                try:
                    current_response = await _call_llm_provider(
                        active_provider,
                        active_model,
                        "",
                        conversation_history,
                        api_key=active_api_key,
                        system_prompt=system_prompt,
                        base_url=getattr(request, "ollama_base_url", None),
                        requires_tools=True,
                    )
                except OllamaError:
                    raise
                except Exception as exc:
                    _log(agent_id, f"❌ [{worker}] Error during correction retry: {exc}")
                    return f"Error during hallucination correction: {exc}\n\nOriginal response:\n{current_response}"
                
                _log(agent_id, f"✓ [{worker}] Received correction retry response ({len(current_response)} chars)")
                iteration -= 1
                continue
            
            if iteration == 1 and correction_attempts >= max_correction_attempts and max_correction_attempts > 0:
                _log(agent_id, f"❌ [{worker}] FAILED to correct hallucination after {max_correction_attempts} attempts")
                _log(agent_id, f"⚠️ [{worker}] Returning response as-is (model did not emit tool call)")
                if active_provider == "ollama":
                    raise OllamaError(
                        f"Local Ollama model '{active_model}' did not emit valid tool calls required for this task. "
                        "Select a tool-capable local model (e.g., qwen2.5 or llama3.2)."
                    )
                return (
                    f"[WARNING: Model failed to follow tool call instructions after {max_correction_attempts} correction attempts]\n\n"
                    f"{current_response}"
                )
            
            _log(agent_id, f"✓ [{worker}] No tool calls in iteration {iteration} - treating as final answer")
            return current_response
        
        _log(agent_id, f"🔧 [{worker}] Iteration {iteration}: Detected {len(tool_calls)} tool call(s)")
        
        if correction_attempts > 0:
            _log(agent_id, f"✓ [{worker}] Model corrected after {correction_attempts} attempt(s)")
            correction_attempts = 0
        
        tool_results: list[str] = []
        for idx, tc in enumerate(tool_calls, 1):
            tool_name = tc.get("tool", "unknown")
            tool_args = tc.get("arguments", {})
            
            _log(agent_id, f"   [{worker}] [{idx}/{len(tool_calls)}] Executing `{tool_name}` with args: {json.dumps(tool_args, ensure_ascii=False)[:100]}...")
            try:
                _orpo_record_trace(
                    agent_id,
                    "tool_call",
                    worker=worker,
                    provider=active_provider,
                    model=active_model,
                    tool_name=tool_name,
                    status="started",
                    input_summary=json.dumps(tool_args, ensure_ascii=False),
                    metadata={"iteration": iteration, "call_index": idx},
                )
            except Exception:
                pass

            t_tool = time.perf_counter()
            approved = await _await_tool_approval(agent_id, tool_name, tool_args)
            if not approved:
                result = f"Operation `{tool_name}` was rejected or timed out by the operator."
            else:
                result = await asyncio.to_thread(
                    _dispatch_tool,
                    tc,
                    getattr(request, "user_id", None),
                    agent_id,
                    worker,
                    getattr(request, "github_user_id", None),
                )
            tool_latency_ms = round((time.perf_counter() - t_tool) * 1000, 2)
            preview = result[:150].replace("\n", " ")
            _log(agent_id, f"   ✓ [{worker}] `{tool_name}` returned {len(result)} chars: {preview}...")

            # Feed tool errors into ORPO mistake memory so future runs avoid the same path
            res_head = (result or "").lstrip()[:240].lower()
            is_tool_err = (
                (not approved)
                or res_head.startswith(("error:", "error ", "failed", "exception", "traceback"))
                or "tool_use_failed" in res_head
                or "unsupported parameter(s)" in res_head
                or bool(re.search(r"error code:\s*[45]\d{2}|request failed\s*\([45]\d{2}\)", res_head))
                or (tool_name == "workspace_run" and ('"ok": false' in (result or "").lower() or "exit code: 1" in (result or "").lower()))
                or "timed out" in res_head
            )
            try:
                _orpo_record_trace(
                    agent_id,
                    "tool_result",
                    worker=worker,
                    provider=active_provider,
                    model=active_model,
                    tool_name=tool_name,
                    status="error" if is_tool_err else "ok",
                    output_summary=result,
                    error_text=result[:500] if is_tool_err else "",
                    latency_ms=tool_latency_ms,
                    metadata={"iteration": iteration, "approved": approved},
                )
            except Exception:
                pass
            if is_tool_err:
                a_ref = _agents.get(agent_id)
                if a_ref is not None:
                    a_ref["tool_errors"] = int(a_ref.get("tool_errors") or 0) + 1
                    failed_list = a_ref.setdefault("_orpo_failed_attempts", [])
                    if len(failed_list) < 6:
                        failed_list.append({
                            "worker": worker,
                            "rejected": f"Tool `{tool_name}` with {json.dumps(tool_args, ensure_ascii=False)[:180]} failed: {(result or '')[:260]}",
                            "reward_score": 0.2,
                        })
                try:
                    _orpo_record_mistake(
                        request.objective,
                        f"Tool `{tool_name}` failed: {(result or '')[:260]}",
                        task_mode="code_workspace" if tool_name.startswith("workspace_") else "general",
                        worker=worker,
                        provider=active_provider,
                        model=active_model,
                        failed_path=f"{tool_name}({json.dumps(tool_args, ensure_ascii=False)[:140]})",
                        reward_score=0.2,
                    )
                except Exception:
                    pass
            
            tool_results.append(
                f"=== Tool Call {idx}: {tool_name} (Worker: {worker}) ===\n"
                f"Arguments:\n{json.dumps(tool_args, indent=2, ensure_ascii=False)}\n\n"
                f"Execution Result:\n{result}\n"
            )
        
        conversation_history.append({"role": "assistant", "content": current_response})
        
        observation_message = (
            f"## Tool Execution Results (Iteration {iteration}, Worker: {worker})\n\n"
            f"You called {len(tool_calls)} tool(s). Here are the REAL execution results:\n\n"
            + "\n".join(tool_results)
            + "\n\n---\n\n"
            "Based on these REAL results, you can now:\n"
            "1. Call another tool if you need more information (output another tool call JSON)\n"
            "2. Provide your final answer to the assigned task (if you have enough information)\n\n"
            "Remember: DO NOT hallucinate results. DO NOT describe what you 'did' - the tools were already executed. "
            "Either call another tool OR synthesize a final answer from the results above."
        )
        
        conversation_history.append({"role": "user", "content": observation_message})
        
        _log(agent_id, f"📝 [{worker}] Sending {len(tool_results)} tool result(s) back to LLM for iteration {iteration + 1}...")
        
        try:
            current_response = await _call_llm_provider(
                active_provider,
                active_model,
                "",
                conversation_history,
                api_key=active_api_key,
                system_prompt=system_prompt,
                base_url=getattr(request, "ollama_base_url", None),
                requires_tools=False,
            )
        except OllamaError:
            raise
        except Exception as exc:
            _log(agent_id, f"❌ [{worker}] Error in iteration {iteration}: {exc}")
            retry_cls = _classify_failure(
                str(exc),
                remaining_retries=max(0, max_iterations - iteration),
                provider=active_provider,
            )
            if not retry_cls.should_retry:
                _log(
                    agent_id,
                    f"🛑 [{worker}] Decision policy skipped retry ({retry_cls.failure_class}: {retry_cls.reason})",
                )
            try:
                _orpo_record_mistake(
                    request.objective,
                    f"LLM/tool loop error in iteration {iteration}: {exc}",
                    worker=worker,
                    provider=active_provider,
                    model=active_model,
                    failed_path=f"{active_provider}/{active_model}",
                    reward_score=0.15,
                )
            except Exception:
                pass
            return f"Error during tool execution loop: {exc}\n\nLast valid response:\n{current_response}"
        
        _log(agent_id, f"✓ [{worker}] Received response for iteration {iteration + 1} ({len(current_response)} chars)")
    
    _log(agent_id, f"⚠️ [{worker}] Max iterations ({max_iterations}) reached. Returning current response.")
    return (
        f"[Note: Reached maximum iteration limit of {max_iterations}]\n\n"
        f"{current_response}"
    )


def _provider_has_key(provider: str, explicit_key: Optional[str]) -> bool:
    prov = (provider or "").lower()
    if prov == "ollama":
        return True
    if explicit_key:
        return True
    env_map = {
        "nvidia": "NVIDIA_API_KEY",
        "groq": "GROQ_API_KEY",
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "google": "GEMINI_API_KEY",
        "gemini": "GEMINI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
    }
    if prov == "nvidia":
        return True
    env_key = env_map.get(prov)
    if env_key and os.environ.get(env_key):
        return True
    if prov in ("google", "gemini") and os.environ.get("GOOGLE_API_KEY"):
        return True
    return False


def _resolve_worker_llm(index: int, request: "CreateAgentRequest") -> tuple[str, str, Optional[str]]:
    """Resolve (provider, model, api_key) for worker `index` with safe fallback."""
    if index < len(request.worker_models):
        wm = request.worker_models[index]
        w_prov = (wm.get("provider") or request.provider).lower()
        w_model = wm.get("model") or request.model
        w_key = wm.get("api_key") or (request.api_key if w_prov == request.provider.lower() else None)
        if _provider_has_key(w_prov, w_key):
            return w_prov, w_model, w_key
    return request.provider.lower(), request.model, request.api_key


async def _run_worker_react(
    agent_id: str,
    request: "CreateAgentRequest",
    *,
    worker: str,
    role_title: str,
    role_instructions: str,
    worker_objective: str,
    worker_index: int,
    max_iterations: int = 5,
    max_correction_attempts: int = 1,
) -> str:
    """Execute one specialized worker's ReAct tool loop and update cursor telemetry."""
    w_prov, w_model, w_key = _resolve_worker_llm(worker_index, request)
    system_prompt = _build_system_prompt(
        f"You are **{worker} ({role_title})** inside a {request.max_agents}-agent PrismSpace swarm.\n"
        f"{role_instructions}",
        objective=request.objective,
        selected_skills=request.selected_skills,
        compact=(w_prov == "groq"),
    )

    ws_enabled = bool(get_workspace_state(agent_id).get("enabled"))
    if ws_enabled:
        update_workspace_worker(
            agent_id,
            worker,
            status="thinking",
            action=f"{role_title}: planning",
            role=role_title,
        )
    update_worker_cursor(
        agent_id,
        worker,
        "thinking",
        f"{role_title}: planning",
        active=True,
        browser_used=False,
    )
    _log(agent_id, f"🤖 [{worker}] ({role_title}) starting on {w_prov}/{w_model}...")

    try:
        from langgraph_swarm import _needs_tools
        worker_needs_tools = bool(ws_enabled or _needs_tools(worker_objective))
    except Exception:
        worker_needs_tools = bool(ws_enabled)

    try:
        initial = await _call_llm_provider(
            w_prov,
            w_model,
            worker_objective,
            request.chat_history,
            api_key=w_key,
            system_prompt=system_prompt,
            base_url=getattr(request, "ollama_base_url", None),
            requires_tools=worker_needs_tools,
        )
        _log(agent_id, f"[{worker}] Received initial response ({len(initial)} chars)")

        output = await _tool_use_loop(
            agent_id,
            initial,
            request,
            max_iterations=max_iterations,
            max_correction_attempts=max_correction_attempts,
            worker=worker,
            system_prompt=system_prompt,
            provider_override=w_prov,
            model_override=w_model,
            api_key_override=w_key,
            objective_override=worker_objective,
        )
    except Exception as worker_exc:
        primary_prov = request.provider.lower()
        primary_model = request.model
        # Never fall back from local Ollama to a cloud provider on failure
        if (
            (w_prov, w_model) != (primary_prov, primary_model)
            and w_prov != "ollama"
            and primary_prov != "ollama"
        ):
            _log(
                agent_id,
                f"⚠️ [{worker}] {w_prov}/{w_model} failed ({str(worker_exc)[:160]}); "
                f"falling back to primary {primary_prov}/{primary_model}...",
            )
            w_prov, w_model, w_key = primary_prov, primary_model, request.api_key
            fallback_prompt = _build_system_prompt(
                f"You are **{worker} ({role_title})** inside a {request.max_agents}-agent PrismSpace swarm.\n"
                f"{role_instructions}",
                objective=request.objective,
                selected_skills=request.selected_skills,
                compact=(w_prov == "groq"),
            )
            initial = await _call_llm_provider(
                w_prov,
                w_model,
                worker_objective,
                request.chat_history,
                api_key=w_key,
                system_prompt=fallback_prompt,
                base_url=getattr(request, "ollama_base_url", None),
                requires_tools=worker_needs_tools,
            )
            _log(agent_id, f"[{worker}] Received fallback response ({len(initial)} chars)")
            output = await _tool_use_loop(
                agent_id,
                initial,
                request,
                max_iterations=max_iterations,
                max_correction_attempts=max_correction_attempts,
                worker=worker,
                system_prompt=fallback_prompt,
                provider_override=w_prov,
                model_override=w_model,
                api_key_override=w_key,
                objective_override=worker_objective,
            )
        else:
            raise

    if ws_enabled:
        # Safety net: if a coding worker emitted code blocks instead of calling workspace_write_file, sync them into Workspace
        if "```" in output:
            extract_and_sync_code_blocks(agent_id, output, worker=worker, log_fn=_log)
        update_workspace_worker(
            agent_id,
            worker,
            status="done",
            action="Done",
            role=role_title,
        )

    update_worker_cursor(
        agent_id,
        worker,
        "done",
        f"{role_title}: complete",
        active=False,
        browser_used=False,
    )
    _log(agent_id, f"✅ [{worker}] Finished ({len(output)} chars)")
    return output


# ---------------------------------------------------------------------------
# Background task: LangGraph persistent multi-agent orchestration
# ---------------------------------------------------------------------------


def _reconstruct_agent_request(
    agent_id: str,
    api_key_override: Optional[str] = None,
    worker_models_override: Optional[list[dict[str, str]]] = None,
) -> CreateAgentRequest:
    cached = _run_requests.get(agent_id)
    if cached is not None:
        req = cached.model_copy(deep=True)
    else:
        agent = _agents.get(agent_id, {})
        saved = _saved_requests.get(agent_id, {})
        req = CreateAgentRequest(
            objective=saved.get("objective") or agent.get("objective") or "",
            model=saved.get("model") or agent.get("model") or "nvidia/nemotron-3.5-lightning-30b-a3b",
            provider=saved.get("provider") or agent.get("provider") or "nvidia",
            api_key=None,
            ollama_base_url=saved.get("ollama_base_url") or agent.get("ollama_base_url"),
            max_agents=int(saved.get("max_agents") or agent.get("max_agents") or 4),
            worker_mode=str(saved.get("worker_mode") or "manual"),
            human_in_loop=bool(
                saved["human_in_loop"] if "human_in_loop" in saved else agent.get("human_in_loop", False)
            ),
            user_id=saved.get("user_id") or agent.get("user_id"),
            github_user_id=saved.get("github_user_id") or agent.get("github_user_id"),
            worker_models=saved.get("worker_models") or agent.get("worker_models") or [],
            selected_skills=saved.get("selected_skills") or agent.get("selected_skills") or [],
        )

    if api_key_override:
        req.api_key = api_key_override
    if worker_models_override:
        req.worker_models = worker_models_override
    return req


async def _execute_swarm_graph(
    agent_id: str,
    request: CreateAgentRequest,
    *,
    is_fresh: bool = True,
    resume_decision: Optional[bool] = None,
    checkpoint_id: Optional[str] = None,
) -> None:
    """
    Execute, HITL-resume, crash-resume, or time-travel replay a multi-agent run
    through LangGraph + AsyncSqliteSaver checkpoints.
    """
    agent = _agents[agent_id]
    my_gen = _run_generations.get(agent_id, 0)
    started = time.perf_counter()
    _run_requests[agent_id] = request
    _saved_requests[agent_id] = {
        k: v
        for k, v in request.model_dump().items()
        if k != "api_key"
    }

    def _plan_fn(objective: str, max_agents: int) -> dict:
        return _plan_swarm_tasks(objective, max_agents)

    def _init_browser_fn(
        aid: str,
        *,
        max_agents: int,
        tab_mode: str,
        tab_reason: str,
        semantic_plan: dict,
    ) -> None:
        a = _agents[aid]
        a["semantic_plan"] = semantic_plan
        sub_agents = [f"Agent-{chr(65+i)}" for i in range(max_agents)]
        a["selected_agents"] = sub_agents
        if tab_mode == "code_workspace":
            init_workspace_session(
                aid,
                max_agents=max_agents,
                objective=request.objective,
                assignments=semantic_plan.get("assignments"),
            )
        else:
            init_browser_session(
                aid,
                max_agents=max_agents,
                tab_mode=tab_mode,
                tab_reason=tab_reason,
                semantic_plan=semantic_plan,
            )
        assignments_by_worker = {
            item["worker"]: item for item in semantic_plan.get("assignments", [])
        }
        for i, sa in enumerate(sub_agents):
            w_prov, w_model, _ = _resolve_worker_llm(i, request)
            subtask_preview = (assignments_by_worker.get(sa, {}).get("subtask") or "")[:72]
            tab_label = assignments_by_worker.get(sa, {}).get("tab_label", "")
            _log(aid, f"   -> {sa} [{tab_label}] ready ({w_prov}/{w_model}) :: {subtask_preview}")
        save_run_record(a)

    async def _run_single_fn(aid: str) -> str:
        from langgraph_swarm import _is_coding_task, _needs_tools

        a_ref = _agents.get(aid) or {}
        td = a_ref.get("typed_decision") or {}
        is_code = _is_coding_task(request.objective) or bool(get_workspace_state(aid).get("enabled"))
        is_media = (not is_code) and is_media_request_objective(request.objective)
        needs_tools = bool(
            is_code
            or is_media
            or td.get("needs_tools")
            or (not td.get("skip_planning_overhead") and _needs_tools(request.objective))
        )
        role_hint = (
            "You are the Lead Builder working STRICTLY inside the isolated PrismSpace Code Workspace. "
            "Write all files using `workspace_write_file`, run checks/commands using `workspace_run`, debug and fix any errors inside the workspace, "
            "and finish with a short summary of created files and verification results (no raw code dump). "
            "Do NOT invoke `browser_*` tools or host filesystem tools."
            if is_code
            else (
                "You are executing a video/media search and playback request. "
                "Follow these exact steps:\n"
                "1. Formulate concise search keywords (strip verbs like 'search and open a video explaining') and call `search_web(query, search_type=\"videos\")`.\n"
                "2. Select the best direct watch URL (e.g. YouTube) or playable direct/non-DRM media URL from the results.\n"
                "3. Immediately call `play_media(source=<url>, title=<short title>)` — PrismSpace automatically opens YouTube/DRM sites in the user's default system browser and plays non-DRM media inside the in-app Media Player.\n"
                "4. Finish with the video title, URL, and where it was opened/played."
                if is_media
                else None
            )
        )
        sys_prompt = _build_system_prompt(
            role_hint,
            objective=request.objective,
            selected_skills=request.selected_skills,
            compact=(request.provider == "groq"),
            include_tools=(is_code or needs_tools),
        )
        if is_code:
            update_workspace_worker(aid, "Agent-A", status="thinking", action="Architect: planning", role="Lead Builder")
        _log(aid, f"Sending prompt to {request.provider}/{request.model}...")
        res = await _call_llm_provider(
            request.provider,
            request.model,
            request.objective,
            request.chat_history,
            api_key=request.api_key,
            system_prompt=sys_prompt,
            base_url=getattr(request, "ollama_base_url", None),
            requires_tools=needs_tools,
        )
        _log(aid, f"Received response from {request.provider} ({len(res)} chars)")
        final = await _tool_use_loop(
            aid,
            res,
            request,
            worker="Agent-A",
            system_prompt=sys_prompt,
            max_iterations=8 if is_code else (1 if not needs_tools else 10),
            max_correction_attempts=1 if (is_code or needs_tools) else 0,
        )
        if is_code:
            if "```" in final:
                extract_and_sync_code_blocks(aid, final, worker="Agent-A", log_fn=_log)
            update_workspace_worker(aid, "Agent-A", status="done", action="Done", role="Lead Builder")
        return final

    async def _run_worker_fn(
        aid: str,
        *,
        worker: str,
        role_title: str,
        role_instructions: str,
        worker_objective: str,
        worker_index: int,
        max_iterations: int,
        max_correction_attempts: int,
    ) -> str:
        return await _run_worker_react(
            aid,
            request,
            worker=worker,
            role_title=role_title,
            role_instructions=role_instructions,
            worker_objective=worker_objective,
            worker_index=worker_index,
            max_iterations=max_iterations,
            max_correction_attempts=max_correction_attempts,
        )

    def _on_status_fn(
        aid: str,
        status: str,
        graph_node: Optional[str],
        extra: Optional[dict],
    ) -> None:
        if aid in _cancelled_runs:
            return
        a = _agents.get(aid)
        if not a:
            return
        a["status"] = status
        if graph_node:
            a["graph_node"] = graph_node
        a["resumable"] = status in ("failed", "cancelled", "awaiting_approval")
        a["updated_at"] = datetime.utcnow().isoformat()
        if extra:
            a.update(extra)
        save_run_record(a)

    def _on_plan_fn(aid: str, steps: list[dict]) -> None:
        a = _agents.get(aid)
        if not a:
            return
        a["execution_plan"] = steps
        a["updated_at"] = datetime.utcnow().isoformat()
        save_run_record(a)

    def _on_step_fn(
        aid: str,
        step_id: Optional[str],
        worker: Optional[str],
        status: str,
        detail: Optional[str] = None,
    ) -> None:
        a = _agents.get(aid)
        if not a:
            return
        a["execution_plan"] = update_plan_step(
            a.get("execution_plan"),
            step_id=step_id,
            worker=worker,
            status=status,
            detail=detail,
        )
        a["updated_at"] = datetime.utcnow().isoformat()
        save_run_record(a)

    def _orpo_reward_fn(
        objective: str,
        response: str,
        *,
        task_mode: str = "general",
        run_id: Optional[str] = None,
        worker: str = "Agent-D",
        node: str = "validate_node",
    ) -> dict:
        a_ref = _agents.get(run_id or agent_id) or {}
        ws_ref = get_workspace_state(run_id or agent_id)
        checks_passed = ws_ref.get("checks_passed") if ws_ref.get("enabled") else None
        return _orpo_score(
            objective,
            response,
            task_mode=task_mode,
            tool_errors=int(a_ref.get("tool_errors") or 0),
            workspace_checks_passed=checks_passed,
            run_id=run_id or agent_id,
            worker=worker,
            node=node,
        )

    def _orpo_avoidance_fn(objective: str, *, task_mode: Optional[str] = None) -> dict:
        return _orpo_avoidance(objective, task_mode=task_mode, top_k=3)

    fallback_state = {
        "agent_id": agent_id,
        "objective": request.objective,
        "provider": request.provider,
        "model": request.model,
        "max_agents": request.max_agents,
        "human_in_loop": request.human_in_loop,
        "typed_decision": agent.get("typed_decision"),
        "execution_plan": list(agent.get("execution_plan") or []),
        "is_followup": bool(getattr(request, "_is_followup", False)),
        "approved": True if is_fresh and getattr(request, "_auto_approve_followup", False) else None,
        "single_result": None,
        "out_a": None,
        "out_b": None,
        "out_c": None,
        "out_d": None,
        "final_result": None,
        "retry_count": 0,
        "validation_passed": False,
        "error": None,
    }

    telemetry_token = _ACTIVE_TELEMETRY_AGENT_ID.set(agent_id)
    try:
        doc_gen_type = detect_document_generation_type(request.objective)
        if doc_gen_type and is_fresh and not getattr(request, "_is_followup", False):
            # Dedicated fast, deterministic Research + PDF/Excel Document Pipeline
            _log(agent_id, f"📄 Document Intelligence pipeline active (format={doc_gen_type}, model={request.provider}/{request.model})")
            agent["status"] = "running"
            agent["graph_node"] = "document_pipeline"
            agent.setdefault("semantic_plan", {})["tab_mode"] = f"document_{doc_gen_type}"
            agent["updated_at"] = datetime.utcnow().isoformat()
            save_run_record(agent)

            async def _llm_draft_spec(sys_msg: str, user_msg: str) -> str:
                return await _call_llm_provider(
                    request.provider,
                    request.model,
                    user_msg,
                    request.chat_history,
                    api_key=request.api_key,
                    system_prompt=sys_msg,
                    base_url=getattr(request, "ollama_base_url", None),
                    requires_tools=False,
                )

            doc_state = await run_document_pipeline(
                run_id=agent_id,
                objective=request.objective,
                generation_type=doc_gen_type,
                llm_draft_fn=_llm_draft_spec,
                log_fn=_log,
                cancel_check=lambda: agent_id in _cancelled_runs,
                template_override=getattr(request, "document_template", None),
            )
            if agent_id in _cancelled_runs:
                agent["status"] = "cancelled"
                agent["resumable"] = True
                agent["updated_at"] = datetime.utcnow().isoformat()
                save_run_record(agent)
                mark_browser_run_finished(agent_id)
                return

            artifacts = doc_state.get("artifacts") or []
            latest_art = artifacts[-1] if artifacts else None
            sources_list = (doc_state.get("research") or {}).get("sources") or []
            extracted_src_n = sum(1 for s in sources_list if s.get("extraction_status") == "extracted")
            snippet_src_n = sum(1 for s in sources_list if s.get("extraction_status") == "snippet_only")
            usable_src_n = extracted_src_n + snippet_src_n
            agent["status"] = "completed"
            agent["graph_node"] = "document_pipeline"
            agent["resumable"] = False
            agent["execution_plan"] = finalize_plan_steps(agent.get("execution_plan"), "completed")
            agent["updated_at"] = datetime.utcnow().isoformat()
            if latest_art:
                src_detail = (
                    f"{extracted_src_n} full + {snippet_src_n} snippet-only / {len(sources_list)}"
                    if snippet_src_n > 0
                    else f"{usable_src_n}/{len(sources_list)}"
                )
                agent["result"] = (
                    f"Generated **{latest_art['file_name']}** ({latest_art['format'].upper()}, "
                    f"{latest_art['file_size']:,} bytes, {latest_art.get('page_count', 1)} "
                    f"{'page(s)' if doc_gen_type == 'pdf' else 'worksheet(s)'}).\n\n"
                    f"- Verified sources used: {src_detail}\n"
                    f"- Open the **Documents** tab to inspect Preview, Generation Steps, Research Sources, and Download."
                )
            else:
                agent["result"] = "Document pipeline finished without producing an artifact."
            _orpo_record_outcome(
                agent_id,
                request.objective,
                "completed",
                agent["result"],
                task_mode=f"document_{doc_gen_type}",
                provider=request.provider,
                model=request.model,
            )
            save_run_record(agent)
            mark_browser_run_finished(agent_id)
            _record_runtime_event(agent, request, started)
            return

        if is_fresh:
            _log(agent_id, f"Initialising LangGraph Hive runtime ({request.provider}/{request.model})")
            try:
                _orpo_record_trace(
                    agent_id,
                    "run_started",
                    worker="coordinator",
                    provider=request.provider,
                    model=request.model,
                    status="running",
                    input_summary=request.objective,
                    metadata={"max_agents": request.max_agents, "human_in_loop": request.human_in_loop},
                )
                _orpo_record_trace(
                    agent_id,
                    "model_selected",
                    worker="coordinator",
                    provider=request.provider,
                    model=request.model,
                    status="ok",
                    input_summary=f"{request.provider}/{request.model}",
                    metadata={"worker_models": request.worker_models},
                )
            except Exception:
                pass
        else:
            save_run_record(agent)

        outcome = await run_or_resume_swarm_graph(
            agent_id=agent_id,
            initial_state=fallback_state if is_fresh else None,
            fallback_initial_state=fallback_state,
            resume_decision=resume_decision,
            checkpoint_id=checkpoint_id,
            plan_fn=_plan_fn,
            init_browser_fn=_init_browser_fn,
            get_browser_state_fn=get_browser_state,
            run_single_fn=_run_single_fn,
            run_worker_fn=_run_worker_fn,
            log_fn=_log,
            on_status_fn=_on_status_fn,
            on_plan_fn=_on_plan_fn,
            on_step_fn=_on_step_fn,
            reward_fn=_orpo_reward_fn,
            avoidance_fn=_orpo_avoidance_fn,
        )

        if _run_generations.get(agent_id) != my_gen:
            return
        if outcome["status"] == "interrupted":
            agent["status"] = "awaiting_approval"
            agent["graph_node"] = "approval_node"
            agent["resumable"] = True
            agent["updated_at"] = datetime.utcnow().isoformat()
            save_run_record(agent)
            return

        gstate = outcome.get("state") or {}
        if agent_id in _cancelled_runs or gstate.get("last_node") == "cancelled_end" or gstate.get("approved") is False:
            agent["status"] = "cancelled"
            agent["graph_node"] = "cancelled_end"
            agent["resumable"] = True
            agent["pending_approval"] = None
            agent["execution_plan"] = finalize_plan_steps(
                gstate.get("execution_plan") or agent.get("execution_plan"),
                "cancelled",
            )
            agent["updated_at"] = datetime.utcnow().isoformat()
            save_run_record(agent)
            mark_browser_run_finished(agent_id)
            return

        agent["status"] = "completed"
        agent["graph_node"] = gstate.get("last_node") or "validate_node"
        agent["resumable"] = False
        agent["retry_count"] = int(gstate.get("retry_count") or 0)
        agent["execution_plan"] = finalize_plan_steps(
            gstate.get("execution_plan") or agent.get("execution_plan"),
            "completed",
        )
        if gstate.get("reward_score") is not None:
            agent["reward_score"] = gstate.get("reward_score")
        if gstate.get("reward_mode"):
            agent["orpo_mode"] = gstate.get("reward_mode")
        if gstate.get("reward_feedback"):
            agent["reward_feedback"] = gstate.get("reward_feedback")
        agent["updated_at"] = datetime.utcnow().isoformat()
        raw_final = gstate.get("final_result") or ""
        ws_state = get_workspace_state(agent_id)
        task_mode = gstate.get("tab_mode") or ("code_workspace" if ws_state.get("enabled") else "general")
        if ws_state.get("enabled"):
            mark_workspace_run_finished(agent_id, ok=True)
            if not ws_state.get("files") and "```" in raw_final:
                extract_and_sync_code_blocks(agent_id, raw_final, worker="Agent-B", log_fn=_log)
                ws_state = get_workspace_state(agent_id)
            file_list = [f["path"] for f in ws_state.get("files") or []]
            if file_list:
                checks_txt = (
                    "Passed" if ws_state.get("checks_passed") is True
                    else "Failed" if ws_state.get("checks_passed") is False
                    else "Pending"
                )
                agent["result"] = (
                    f"Completed in Code Workspace ({len(file_list)} file{'s' if len(file_list) != 1 else ''}, checks: {checks_txt}).\n\n"
                    f"Files: " + ", ".join(f"`{p}`" for p in file_list) + "\n\n"
                    "Open the **Workspace** tab to inspect files, live preview, and terminal output."
                )
            else:
                agent["result"] = raw_final
        else:
            if is_media_request_objective(request.objective) and not agent.get("media_actions"):
                try:
                    resolved_url = extract_best_media_url(
                        raw_final + "\n" + "\n".join(_logs.get(agent_id, []))
                    )
                    resolved_title = ""
                    if not resolved_url:
                        search_q = optimize_search_query(request.objective) or request.objective
                        resolved_url, resolved_title = await asyncio.to_thread(
                            _resolve_video_search_url,
                            search_q,
                            run_id=agent_id,
                            worker="Agent-A",
                        )
                    if resolved_url:
                        classified = classify_media_source(
                            resolved_url,
                            title=resolved_title,
                            workspace_root=pathlib.Path(WORKSPACE_ROOT),
                        )
                        ev = enqueue_media_event({
                            **classified,
                            "run_id": agent_id,
                            "worker": "Agent-A",
                        })
                        agent.setdefault("media_actions", []).append(ev)
                        target_desc = ev.get("external_url") or ev.get("stream_url") or resolved_url
                        _log(agent_id, f"[MEDIA] Dispatched '{ev.get('title')}' ({ev.get('mode')}) -> {target_desc}")
                        if resolved_url not in (raw_final or ""):
                            mode_note = (
                                f"Opened **{ev.get('title') or resolved_url}** in your default system browser ({ev.get('external_url')})."
                                if ev.get("mode") == "external_browser"
                                else f"Playing **{ev.get('title') or resolved_url}** inside PrismSpace's Media Player."
                            )
                            raw_final = (f"{raw_final.rstrip()}\n\n{mode_note}" if raw_final.strip() else mode_note)
                except Exception as media_exc:
                    _log(agent_id, f"[MEDIA] Auto-dispatch skipped: {media_exc}")
            agent["result"] = raw_final

        failed_attempts = list(agent.pop("_orpo_failed_attempts", []) or [])
        if gstate.get("rejected_output"):
            failed_attempts.append({
                "worker": "Agent-D" if request.max_agents >= 4 else "Agent-A",
                "rejected": str(gstate.get("rejected_output")),
                "reward_score": 0.25,
            })
        orpo_outcome = _orpo_record_outcome(
            agent_id,
            request.objective,
            "completed",
            raw_final or agent["result"],
            task_mode=task_mode,
            provider=request.provider,
            model=request.model,
            reward_score=agent.get("reward_score"),
            failed_attempts=failed_attempts,
            tool_errors=int(agent.get("tool_errors") or 0),
            workspace_checks_passed=ws_state.get("checks_passed") if ws_state.get("enabled") else None,
        )
        if orpo_outcome.get("preference_pairs_created"):
            _log(
                agent_id,
                f"📈 [MEMORY] Saved {orpo_outcome['preference_pairs_created']} comparison(s) to run memory",
            )
        _log(agent_id, "Task completed successfully!")
        save_run_record(agent)
        mark_browser_run_finished(agent_id)
        _record_runtime_event(agent, request, started)

    except asyncio.CancelledError:
        if _run_generations.get(agent_id) != my_gen:
            return
        agent["status"] = "cancelled"
        agent["graph_node"] = "cancelled_end"
        agent["resumable"] = True
        agent["pending_approval"] = None
        agent["execution_plan"] = finalize_plan_steps(agent.get("execution_plan"), "cancelled")
        agent["updated_at"] = datetime.utcnow().isoformat()
        if not agent.get("result"):
            agent["result"] = "Stopped by operator. Click Resume to continue from the last LangGraph checkpoint."
        if not any("Run stopped by operator" in line or "Stop requested by operator" in line for line in _logs.get(agent_id, [])[-5:]):
            _log(agent_id, "🛑 Run stopped by operator")
        save_run_record(agent)
        mark_browser_run_finished(agent_id)
        mark_workspace_run_finished(agent_id, ok=False)
        return

    except Exception as exc:
        if _run_generations.get(agent_id) != my_gen:
            return
        if agent_id in _cancelled_runs:
            agent["status"] = "cancelled"
            agent["graph_node"] = "cancelled_end"
            agent["resumable"] = True
            agent["pending_approval"] = None
            agent["execution_plan"] = finalize_plan_steps(agent.get("execution_plan"), "cancelled")
            agent["updated_at"] = datetime.utcnow().isoformat()
            save_run_record(agent)
            mark_browser_run_finished(agent_id)
            mark_workspace_run_finished(agent_id, ok=False)
            return
        agent["status"] = "failed"
        agent["resumable"] = True
        agent["execution_plan"] = finalize_plan_steps(agent.get("execution_plan"), "failed")
        agent["updated_at"] = datetime.utcnow().isoformat()
        error_msg = str(exc)
        agent["result"] = f"Error: {error_msg}"
        agent["reward_score"] = 0.15
        agent["orpo_mode"] = _orpo_status().get("active_mode")
        _orpo_record_outcome(
            agent_id,
            request.objective,
            "failed",
            agent["result"],
            task_mode="code_workspace" if get_workspace_state(agent_id).get("enabled") else "general",
            provider=request.provider,
            model=request.model,
            reward_score=0.15,
            tool_errors=int(agent.get("tool_errors") or 0),
            workspace_checks_passed=get_workspace_state(agent_id).get("checks_passed") if get_workspace_state(agent_id).get("enabled") else None,
        )
        _log(agent_id, f"[ERROR] Agent failed: {error_msg}")
        _log(agent_id, "🛡️ [MEMORY] Saved issue so future similar prompts avoid this path")
        save_run_record(agent)
        mark_browser_run_finished(agent_id)
        mark_workspace_run_finished(agent_id, ok=False)
        _record_runtime_event(agent, request, started)
    finally:
        _ACTIVE_TELEMETRY_AGENT_ID.reset(telemetry_token)


async def _run_hive_agent(agent_id: str, request: CreateAgentRequest) -> None:
    """Start a fresh LangGraph-orchestrated multi-agent run."""
    await _execute_swarm_graph(agent_id, request, is_fresh=True)


async def _resume_hive_agent(
    agent_id: str,
    request: CreateAgentRequest,
    *,
    resume_decision: Optional[bool] = None,
    checkpoint_id: Optional[str] = None,
) -> None:
    """Resume an interrupted/failed run or replay from a specific checkpoint."""
    await _execute_swarm_graph(
        agent_id,
        request,
        is_fresh=False,
        resume_decision=resume_decision,
        checkpoint_id=checkpoint_id,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/health")
async def health_check():
    """Liveness probe — used by the frontend to verify the backend is running."""
    return {
        "status": "ok",
        "version": "0.1.2",
        "agents": len(_agents),
        "ml_models": _ml_status() if _ML_AVAILABLE else {"loaded": False},
    }


@app.post("/api/byok/verify")
async def verify_byok_key(request: Request):
    """Verify a user-provided provider key without persisting or logging it."""
    try:
        body = await request.json()
    except Exception:
        return {"valid": False, "error": "Invalid request body"}
    provider = body.get("provider") if isinstance(body, dict) else None
    api_key = body.get("apiKey", "") if isinstance(body, dict) else ""
    if not isinstance(provider, str) or not provider:
        return JSONResponse({"valid": False, "error": "Missing provider identifier"}, status_code=400)
    clean_key = api_key.strip() if isinstance(api_key, str) else ""
    if not clean_key:
        return JSONResponse({"valid": False, "error": "API key cannot be empty"}, status_code=400)

    provider_name = provider.lower()
    checks = {
        "openrouter": ("https://openrouter.ai/api/v1/auth/key", {"Authorization": f"Bearer {clean_key}", "HTTP-Referer": "https://prismspace.app", "X-Title": "PrismSpace"}),
        "groq": ("https://api.groq.com/openai/v1/models", {"Authorization": f"Bearer {clean_key}"}),
        "openai": ("https://api.openai.com/v1/models", {"Authorization": f"Bearer {clean_key}"}),
        "anthropic": ("https://api.anthropic.com/v1/models", {"x-api-key": clean_key, "anthropic-version": "2023-06-01"}),
        "nvidia": ("https://integrate.api.nvidia.com/v1/models", {"Authorization": f"Bearer {clean_key}"}),
        "deepseek": ("https://api.deepseek.com/models", {"Authorization": f"Bearer {clean_key}"}),
    }
    if provider_name == "google":
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        params = {"key": clean_key}
        headers = {}
    elif provider_name in checks:
        url, headers = checks[provider_name]
        params = None
    else:
        return {"valid": True, "provider": provider_name, "message": "Key format accepted."}

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(url, headers=headers, params=params)
    except httpx.HTTPError:
        return JSONResponse(
            {"valid": False, "provider": provider_name, "error": "Network error while verifying the provider key."},
            status_code=502,
        )

    try:
        data = response.json() if response.content else {}
    except ValueError:
        data = {}

    if not response.is_success:
        if provider_name == "openrouter" and not (data.get("error") or {}).get("message"):
            message = (
                "Invalid OpenRouter API key (401 Unauthorized). Verify your key at openrouter.ai/keys"
                if response.status_code == 401
                else f"OpenRouter returned HTTP error {response.status_code}"
            )
        elif provider_name == "openrouter":
            message = (data.get("error") or {}).get("message")
        else:
            message = {
                "groq": "Invalid Groq API key (401 Unauthorized).",
                "openai": "Invalid OpenAI API key (401 Unauthorized).",
                "anthropic": "Invalid Anthropic API key (401 Unauthorized).",
                "google": "Invalid Google Gemini API key.",
                "nvidia": "Invalid NVIDIA NIM API key.",
                "deepseek": "Invalid DeepSeek API key.",
            }[provider_name]
        return JSONResponse({"valid": False, "provider": provider_name, "error": message}, status_code=400)

    if provider_name == "openrouter" and not data.get("data"):
        return JSONResponse(
            {"valid": False, "provider": provider_name, "error": "OpenRouter returned an unexpected response."},
            status_code=400,
        )

    messages = {
        "openrouter": "OpenRouter API key is valid and active!",
        "groq": "Groq Cloud API key verified successfully!",
        "openai": "OpenAI API key verified successfully!",
        "anthropic": "Anthropic Claude API key verified successfully!",
        "google": "Google Gemini API key verified successfully!",
        "nvidia": "NVIDIA NIM API key verified successfully!",
        "deepseek": "DeepSeek API key verified successfully!",
    }
    result = {"valid": True, "provider": provider_name, "message": messages[provider_name]}
    if provider_name == "openrouter":
        details = data.get("data") or {}
        usage = details.get("usage")
        limit = details.get("limit")
        result["details"] = {
            "label": details.get("label") or "Default API Key",
            "usage": f"${float(usage):.4f}" if usage is not None else None,
            "limit": f"${float(limit):.2f}" if limit is not None else "Unlimited",
            "is_free_tier": bool(details.get("is_free_tier")),
            "rate_limit": details.get("rate_limit"),
        }
    elif provider_name in {"groq", "openai"}:
        result["details"] = {"models_available": len(data.get("data") or [])}
    return result


@app.post("/api/internal/runtime-credentials")
async def update_runtime_credentials(request: Request):
    """Apply an in-memory AI provider credential update pushed by the Tauri keyring host."""
    if os.environ.get("PRISM_DESKTOP_MODE") != "1":
        raise HTTPException(status_code=404, detail="Not available outside desktop runtime")
    body = await request.json()
    env_key = str(body.get("env_key") or "").strip().upper()
    allowed_keys = {
        "GROQ_API_KEY",
        "NVIDIA_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "DEEPSEEK_API_KEY",
    }
    if env_key not in allowed_keys:
        raise HTTPException(status_code=400, detail="Unsupported credential key")
    if body.get("remove"):
        os.environ.pop(env_key, None)
    else:
        val = str(body.get("value") or "").strip()
        if not val:
            raise HTTPException(status_code=400, detail="Credential value cannot be empty")
        os.environ[env_key] = val
    return {"ok": True, "env_key": env_key}


@app.post("/api/system/prepare-update")
async def prepare_system_for_update():
    """Stop active agent runs, close Obscura browser, and flush SQLite WAL files before update."""
    for aid, agent in list(_agents.items()):
        if agent.get("status") in ("initialising", "planning", "running"):
            _cancelled_runs.add(aid)
            _cancelled_operations.add(aid)
            task = _active_run_tasks.get(aid)
            if task is not None and not task.done():
                task.cancel()
            agent["status"] = "cancelled"
            agent["graph_node"] = "cancelled_end"
            agent["resumable"] = True
            agent["updated_at"] = datetime.utcnow().isoformat()
            save_run_record(agent)

    shutdown_browser_engine()
    for db_name in (".swarm_runs.db", ".swarm_checkpoints.db", "user_tokens.db", "prismspace.db"):
        db_path = data_dir() / db_name
        if db_path.is_file():
            try:
                conn = sqlite3.connect(str(db_path), timeout=5.0)
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.close()
            except Exception:
                pass
    return {"ok": True}


@app.get("/api/mcp")
async def list_mcp_servers():
    """Return MCP server configuration with credential values masked."""
    mcp_servers = _load_mcp_servers()
    tools_env = _load_tools_env()
    servers = []
    token_usage: dict[str, list[str]] = {}

    for name, config in mcp_servers.items():
        env_config = config.get("env", {}) or {}
        env_vars = []
        for env_key, env_value in env_config.items():
            resolved_key = _extract_env_key(env_value)
            configured = bool(tools_env.get(resolved_key) or os.environ.get(resolved_key))
            token_usage.setdefault(resolved_key, []).append(name)
            env_vars.append({
                "key": resolved_key,
                "configured": configured,
            })

        servers.append({
            "name": name,
            "transport": config.get("transport", "unknown"),
            "command": config.get("command", ""),
            "args": config.get("args", []),
            "description": config.get("description", ""),
            "env": env_vars,
        })

    token_keys = set(tools_env.keys()) | set(token_usage.keys())
    tokens = [
        {
            "key": key,
            "configured": bool(tools_env.get(key) or os.environ.get(key)),
            "masked": _mask_token(tools_env.get(key) or os.environ.get(key, "")),
            "used_by": token_usage.get(key, []),
        }
        for key in sorted(token_keys)
    ]

    return {
        "servers": servers,
        "tokens": tokens,
        "env_file": "OS-encrypted desktop settings" if os.environ.get("PRISM_DESKTOP_MODE") == "1" else TOOLS_ENV_PATH,
    }


@app.post("/api/mcp/pick-directory")
async def pick_mcp_directory():
    """Open a native OS folder picker dialog and return the selected absolute path."""
    import sys
    import tempfile

    def _open_dialog() -> str:
        fd, out_file = tempfile.mkstemp(prefix="prism_pick_dir_", suffix=".txt")
        os.close(fd)
        script = (
            "import os, sys, tkinter as tk\n"
            "from tkinter import filedialog\n"
            "out_path = sys.argv[1]\n"
            "root = tk.Tk()\n"
            "root.withdraw()\n"
            "root.attributes('-topmost', True)\n"
            "path = filedialog.askdirectory(title='Select Allowed Directory', mustexist=True)\n"
            "if path:\n"
            "    with open(out_path, 'w', encoding='utf-8') as f:\n"
            "        f.write(path)\n"
            "os._exit(0)\n"
        )
        try:
            proc = subprocess.run(
                [sys.executable, "-c", script, out_file],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=120,
            )
            if proc.returncode != 0:
                err_text = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
                raise RuntimeError(err_text or "Folder dialog failed")
            with open(out_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        finally:
            try:
                os.remove(out_file)
            except OSError:
                pass

    try:
        selected = await asyncio.to_thread(_open_dialog)
    except subprocess.TimeoutExpired:
        print("[MCP] pick-directory timed out")
        return {"path": None, "cancelled": True}
    except Exception as exc:
        print(f"[MCP] pick-directory error: {exc}")
        raise HTTPException(status_code=500, detail=f"Unable to open folder dialog: {exc}")

    if not selected:
        print("[MCP] pick-directory cancelled")
        return {"path": None, "cancelled": True}

    normalized = os.path.normpath(selected)
    print(f"[MCP] pick-directory selected: {normalized}")
    return {"path": normalized, "cancelled": False}


@app.post("/api/mcp/tokens")
async def save_mcp_token(body: McpTokenRequest):
    """Attach or update an env token for a configured MCP server."""
    server_name = body.server_name.strip() if body.server_name else ""
    env_key = body.env_key.strip().upper()
    token = body.token.strip()

    if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", env_key):
        raise HTTPException(status_code=400, detail="Invalid environment variable name")
    if not token:
        raise HTTPException(status_code=400, detail="Token cannot be empty")

    if server_name:
        mcp_servers = _load_mcp_servers()
        server = mcp_servers.get(server_name)
        if not server:
            raise HTTPException(status_code=404, detail="MCP server not found")

        server.setdefault("env", {})
        server["env"][env_key] = f"${{{env_key}}}"
        _write_mcp_servers(mcp_servers)

    _write_tools_env_value(env_key, token)

    return {
        "ok": True,
        "server": server_name or None,
        "env_key": env_key,
        "env_file": "OS-encrypted desktop settings" if os.environ.get("PRISM_DESKTOP_MODE") == "1" else TOOLS_ENV_PATH,
        "configured": True,
    }


@app.delete("/api/mcp/tokens")
async def remove_mcp_token(body: McpTokenRemoveRequest):
    """Remove an env token from the tools .env and optionally from an MCP server entry."""
    server_name = body.server_name.strip() if body.server_name else ""
    env_key = body.env_key.strip().upper()

    if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", env_key):
        raise HTTPException(status_code=400, detail="Invalid environment variable name")

    desktop_mode = os.environ.get("PRISM_DESKTOP_MODE") == "1"
    try:
        if desktop_mode:
            user_secrets.delete_secret(env_key)
            os.environ.pop(env_key, None)
        else:
            if os.path.exists(TOOLS_ENV_PATH):
                with open(TOOLS_ENV_PATH, encoding="utf-8") as f:
                    lines = f.read().splitlines()
            else:
                lines = []

            new_lines = [ln for ln in lines if not ln.strip().startswith(f"{env_key}=")]

            while new_lines and not new_lines[-1].strip():
                new_lines.pop()

            with open(TOOLS_ENV_PATH, "w", encoding="utf-8") as f:
                if new_lines:
                    f.write("\n".join(new_lines).rstrip() + "\n")
                else:
                    f.write("")

        # Also remove env reference from MCP server config if requested
        if server_name:
            mcp_servers = _load_mcp_servers()
            server = mcp_servers.get(server_name)
            if server and server.get("env"):
                # env entries map env_key -> "${ENV_KEY}" or similar
                envs = server.get("env", {})
                # remove any env mapping that resolves to this key
                keys_to_remove = [k for k, v in envs.items() if _extract_env_key(v) == env_key]
                for k in keys_to_remove:
                    envs.pop(k, None)
                server["env"] = envs
                _write_mcp_servers(mcp_servers)

        return {"ok": True, "env_key": env_key, "env_file": "OS-encrypted desktop settings" if desktop_mode else TOOLS_ENV_PATH}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/agents")
async def list_agents():
    """Return all agents ordered by creation time (newest first)."""
    agents = sorted(_agents.values(), key=lambda a: a["created_at"], reverse=True)
    return {"agents": agents}


@app.post("/api/agents", status_code=201)
async def create_agent(
    request: CreateAgentRequest,
    background_tasks: BackgroundTasks,
):
    """Create a new Hive agent task and start it in the background."""
    agent_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()

    # --- Typed Decision Engine (LAYA-inspired) & ML Intelligence ---
    typed_decision = None
    intelligence = None
    if _ML_AVAILABLE:
        try:
            history_dicts = [
                {"role": m.role, "content": m.content}
                for m in (request.chat_history or [])[-4:]
            ]
            typed_decision = _evaluate_typed_decision(
                request.objective,
                worker_mode=request.worker_mode or "manual",
                requested_max_agents=request.max_agents,
                human_in_loop=request.human_in_loop,
                chat_history=history_dicts,
                config=request.decision_config,
            )
            if typed_decision is not None:
                if (request.worker_mode or "").lower() == "auto":
                    auto_count = max(1, min(4, int(typed_decision.get("actual_workers") or 1)))
                    request.max_agents = auto_count
                    if request.worker_models and len(request.worker_models) > auto_count:
                        request.worker_models = request.worker_models[:auto_count]

                # Safety authority check: typed decision can escalate to review, never weaken user opt-in
                if typed_decision.get("requires_human_review") and not request.human_in_loop:
                    request.human_in_loop = True

            # Only invoke legacy tabular intelligence when optimization is disabled or explicit telemetry needed
            if typed_decision is None or typed_decision.get("decision_path") == "disabled":
                result = _ml_analyze(request.objective)
                if result is not None:
                    intelligence = result.to_dict()
                    if (request.worker_mode or "").lower() == "auto":
                        auto_count = max(1, min(4, int(result.recommended_workers or 1)))
                        request.max_agents = auto_count
                    if result.approval_required and not request.human_in_loop:
                        request.human_in_loop = True
            else:
                intelligence = {
                    "intent": typed_decision.get("task_category"),
                    "intent_confidence": typed_decision.get("confidence") or 0.0,
                    "recommended_provider": request.provider,
                    "recommended_workers": typed_decision.get("recommended_workers"),
                    "recommended_tab_mode": typed_decision.get("tab_mode_hint"),
                    "approval_required": typed_decision.get("requires_human_review"),
                    "approval_reason": typed_decision.get("human_review_reason"),
                    "decision_path": typed_decision.get("decision_path"),
                }
        except Exception as exc:
            intelligence = {"error": str(exc)}

    # Explicit provider model prefixes
    if request.model.startswith("openrouter/"):
        request.provider = "openrouter"
    elif request.model.startswith("ollama/"):
        request.provider = "ollama"

    if (request.provider or "").lower() == "ollama":
        # Local Ollama runs never store or forward API keys
        request.api_key = None

    initial_sem_hint = {
        "tab_mode": (intelligence or {}).get("recommended_tab_mode") or "separate_tabs",
        "assignments": (intelligence or {}).get("worker_assignments") or [],
    }
    initial_plan = build_initial_execution_plan(
        request.objective,
        request.max_agents,
        initial_sem_hint,
        plan_completed=False,
    )

    agent = {
        "id": agent_id,
        "objective": request.objective,
        "model": request.model,
        "provider": request.provider,
        "ollama_base_url": request.ollama_base_url,
        "max_agents": request.max_agents,
        "worker_mode": request.worker_mode,
        "worker_models": request.worker_models,
        "human_in_loop": request.human_in_loop,
        "user_id": request.user_id,
        "github_user_id": request.github_user_id,
        "selected_skills": request.selected_skills,
        "status": "initialising",
        "created_at": now,
        "updated_at": now,
        "result": None,
        "approved": None,
        "pending_approval": None,
        "resumable": False,
        "graph_node": "initialising",
        "intelligence": intelligence,
        "typed_decision": typed_decision,
        "provider_calls": 0,
        "tokens_input": None,
        "tokens_output": None,
        "execution_plan": initial_plan,
    }

    if getattr(request, "search_config", None):
        try:
            update_search_runtime_config(request.search_config)
        except Exception:
            pass
    _agents[agent_id] = agent
    _logs[agent_id] = []
    if request.attachments:
        att_ctx, image_urls = await asyncio.to_thread(
            _materialize_reply_attachments,
            agent_id,
            request.attachments,
        )
        if att_ctx and "User-Attached Files" not in request.objective:
            request.objective = f"{request.objective}\n\n{att_ctx}"
        if image_urls:
            _run_images[agent_id] = image_urls
            setattr(_call_openai, "_pending_images", image_urls)
            setattr(_call_nvidia, "_pending_images", image_urls)
    save_run_record(agent, request.model_dump())

    # Log typed decision results
    if typed_decision is not None:
        _log(
            agent_id,
            f"🧭 Typed Decision [{typed_decision.get('decision_path')}] "
            f"category={typed_decision.get('task_category')} "
            f"complexity={typed_decision.get('task_complexity')}/4 "
            f"parallel={'yes' if typed_decision.get('requires_parallelization') else 'no'} "
            f"workers={typed_decision.get('actual_workers')} (rec={typed_decision.get('recommended_workers')}) "
            f"latency={typed_decision.get('decision_latency_ms')}ms "
            f"{'(uncertain fallback)' if typed_decision.get('uncertain') else ''}",
        )
    elif intelligence and "error" not in intelligence:
        _log(agent_id, f"🧠 ML Intelligence: intent={intelligence.get('intent')} "
             f"provider={intelligence.get('recommended_provider')} "
             f"workers={intelligence.get('recommended_workers', request.max_agents)} "
             f"latency≈{intelligence.get('estimated_latency_seconds', '?')}s "
             f"cost≈{intelligence.get('estimated_cost', '?')} "
             f"approval={'required (' + str(intelligence.get('approval_reason')) + ')' if intelligence.get('approval_required') else 'auto-skipped (low risk)'} "
             f"anomaly={'⚠️ YES' if intelligence.get('is_anomalous') else 'no'}")

    _start_agent_task(agent_id, _run_hive_agent(agent_id, request))
    return agent


@app.get("/api/agents/{agent_id}")
async def get_agent(agent_id: str):
    """Get a single agent's full status."""
    agent = _agents.get(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@app.get("/api/agents/{agent_id}/browser")
async def get_agent_browser(agent_id: str):
    """Get live multi-agent browser viewport screenshot and cursor telemetry."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    return get_browser_state(agent_id)


@app.get("/api/agents/{agent_id}/browser/stream")
async def stream_agent_browser(agent_id: str, request: Request):
    """Stream live Obscura CDP screencast frames and cursor telemetry via SSE."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")

    def _compact_state(raw_state: dict[str, Any]) -> dict[str, Any]:
        # Avoid shipping redundant peer JPEG copies in same_tab mode over SSE.
        if raw_state.get("tab_mode") == "same_tab" and raw_state.get("screenshot"):
            active_id = raw_state.get("active_worker")
            workers = raw_state.get("workers") or {}
            for wid, w in workers.items():
                if wid != active_id:
                    w["screenshot"] = None
            raw_state["cursors"] = list(workers.values())
        return raw_state

    async def _event_generator() -> AsyncGenerator[str, None]:
        sub_token = subscribe_browser_updates(agent_id)
        _, event = sub_token
        last_seq = -1
        last_status = ""
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break

                state = _compact_state(get_browser_state(agent_id))
                seq = int(state.get("state_seq", 0))
                status = _agents.get(agent_id, {}).get("status", "")
                if seq != last_seq or status != last_status:
                    last_seq = seq
                    last_status = status
                    yield f"data: {json.dumps({'type': 'state', 'state': state})}\n\n"
                    await asyncio.sleep(0.12)

                if status in ("completed", "failed", "cancelled"):
                    yield f"data: {json.dumps({'type': 'done', 'done': True, 'state': state})}\n\n"
                    break

                event.clear()
                if int(get_browser_state(agent_id).get("state_seq", 0)) != last_seq:
                    continue

                try:
                    await asyncio.wait_for(event.wait(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            unsubscribe_browser_updates(agent_id, sub_token)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "Content-Encoding": "none",
            "X-Accel-Buffering": "no",
        },
    )


class WorkspaceFileSaveRequest(BaseModel):
    path: str
    content: str


@app.get("/api/agents/{agent_id}/workspace")
async def get_agent_workspace(agent_id: str):
    """Get live isolated coding workspace state (files, workers, terminal, events)."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    return get_workspace_state(agent_id)


@app.put("/api/agents/{agent_id}/workspace/files")
async def save_agent_workspace_file(agent_id: str, body: WorkspaceFileSaveRequest):
    """Persist manual user edits from Code Workspace UI into the run workspace."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    res = write_workspace_file(agent_id, body.path, body.content, worker="User", log_fn=_log)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Save failed"))
    return {"ok": True, "workspace": get_workspace_state(agent_id)}


class RegenerateDocumentRequest(BaseModel):
    template: Optional[str] = None


@app.get("/api/agents/{agent_id}/documents")
async def get_agent_documents(agent_id: str):
    """Get document generation workspace state: stages, research sources, artifacts & Excel preview."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    return get_document_state(agent_id)


@app.get("/api/agents/{agent_id}/documents/stream")
async def stream_agent_documents(agent_id: str, request: Request):
    """Stream real-time document generation stage events, research sources, and output updates via SSE."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")

    async def _event_generator() -> AsyncGenerator[str, None]:
        sub_token = subscribe_document_updates(agent_id)
        _, event = sub_token
        last_seq = -1
        last_status = ""
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                state = get_document_state(agent_id)
                seq = int(state.get("state_seq", 0))
                status = _agents.get(agent_id, {}).get("status", "")
                if seq != last_seq or status != last_status:
                    last_seq = seq
                    last_status = status
                    yield f"data: {json.dumps({'type': 'state', 'state': state}, default=str)}\n\n"
                    await asyncio.sleep(0.08)
                if status in ("completed", "failed", "cancelled") and not state.get("active"):
                    yield f"data: {json.dumps({'type': 'done', 'done': True, 'state': state}, default=str)}\n\n"
                    break
                event.clear()
                if int(get_document_state(agent_id).get("state_seq", 0)) != last_seq:
                    continue
                try:
                    await asyncio.wait_for(event.wait(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            unsubscribe_document_updates(agent_id, sub_token)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "Content-Encoding": "none",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/agents/{agent_id}/documents/{doc_id}/pages/{page_num}")
async def get_agent_document_page_image(agent_id: str, doc_id: str, page_num: int):
    """Serve rendered PNG page preview for a generated PDF document."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    state = get_document_state(agent_id)
    art = next((a for a in state.get("artifacts") or [] if a.get("doc_id") == doc_id), None)
    if not art or art.get("format") != "pdf":
        raise HTTPException(status_code=404, detail="PDF document not found")
    from workspace_agent import get_workspace_dir

    page_path = (get_workspace_dir(agent_id) / "documents" / f"{doc_id}_pages" / f"page_{page_num}.png").resolve()
    if not page_path.is_file():
        raise HTTPException(status_code=404, detail="Rendered page not found")
    return Response(
        content=page_path.read_bytes(),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.get("/api/agents/{agent_id}/documents/{doc_id}/download")
async def download_agent_document(agent_id: str, doc_id: str):
    """Download the generated PDF or Excel artifact."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    state = get_document_state(agent_id)
    art = next((a for a in state.get("artifacts") or [] if a.get("doc_id") == doc_id), None)
    if not art:
        raise HTTPException(status_code=404, detail="Document not found")
    fp = pathlib.Path(str(art.get("file_path") or "")).resolve()
    from workspace_agent import get_workspace_dir

    ws_root = get_workspace_dir(agent_id).resolve()
    if not str(fp).startswith(str(ws_root)) or not fp.is_file():
        raise HTTPException(status_code=404, detail="Document file is missing")
    media_type = (
        "application/pdf"
        if art.get("format") == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    fname = str(art.get("file_name") or fp.name)
    return Response(
        content=fp.read_bytes(),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/agents/{agent_id}/documents/{doc_id}/regenerate")
async def regenerate_agent_document(
    agent_id: str,
    doc_id: str,
    body: Optional[RegenerateDocumentRequest] = None,
):
    """Re-render an existing document artifact (optionally switching PDF template)."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    try:
        new_art = await asyncio.to_thread(
            regenerate_document_artifact,
            agent_id,
            doc_id,
            template_override=body.template if body else None,
        )
        return {"ok": True, "artifact": new_art, "state": get_document_state(agent_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/agents/{agent_id}/approve")
async def approve_agent(
    agent_id: str,
    body: ApproveAgentRequest,
    background_tasks: BackgroundTasks,
):
    """Human-in-the-loop approval or rejection of a paused agent (via LangGraph resume)."""
    agent = _agents.get(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    pending_tool = agent.get("pending_approval")
    if pending_tool:
        event = _tool_approval_events.get(agent_id)
        if event is None:
            raise HTTPException(status_code=409, detail="Tool approval is no longer active")
        _tool_approval_decisions[agent_id] = body.approved
        _log(agent_id, f"👤 Operator {'approved' if body.approved else 'rejected'} `{pending_tool.get('tool')}`" + (f": {body.message}" if body.message else ""))
        event.set()
        return {"ok": True, "action": "approved" if body.approved else "rejected", "tool": pending_tool.get("tool")}

    # If already approved/rejected, ignore duplicate clicks from UI
    if agent.get("approved") is not None and agent.get("status") != "awaiting_approval":
        return {"ok": True, "action": "already_handled"}

    if agent["status"] != "awaiting_approval":
        raise HTTPException(status_code=400, detail="Agent is not awaiting approval")

    agent["approved"] = body.approved
    # Optimistically update status to prevent UI polling race conditions
    agent["status"] = "running" if body.approved else "cancelled"
    agent["resumable"] = not body.approved
    agent["updated_at"] = datetime.utcnow().isoformat()
    save_run_record(agent)

    action = "approved" if body.approved else "rejected"
    _log(agent_id, f"👤 Operator {action}" + (f": {body.message}" if body.message else ""))

    req_obj = _reconstruct_agent_request(agent_id)
    _start_agent_task(
        agent_id,
        _resume_hive_agent(
            agent_id,
            req_obj,
            resume_decision=body.approved,
        ),
    )
    return {"ok": True, "action": action}


@app.post("/api/agents/{agent_id}/reply")
async def reply_to_agent(
    agent_id: str,
    body: ReplyAgentRequest,
    background_tasks: BackgroundTasks,
):
    """Send a follow-up suggestion/refinement (even while active) to an existing swarm run in place."""
    agent = _agents.get(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    was_active = agent.get("status") in ("initialising", "planning", "running", "awaiting_approval")
    msg = (body.message or "").strip()
    if not msg and not body.attachments:
        raise HTTPException(status_code=400, detail="Reply message or attachment is required.")

    if was_active:
        proc = _active_operations.pop(agent_id, None)
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        approval_event = _tool_approval_events.get(agent_id)
        if approval_event is not None:
            _tool_approval_decisions[agent_id] = True
            approval_event.set()

    att_context, image_urls = await asyncio.to_thread(
        _materialize_reply_attachments,
        agent_id,
        body.attachments,
    )
    if image_urls:
        _run_images[agent_id] = image_urls
        setattr(_call_openai, "_pending_images", image_urls)
        setattr(_call_nvidia, "_pending_images", image_urls)
    else:
        _run_images.pop(agent_id, None)
        setattr(_call_openai, "_pending_images", None)
        setattr(_call_nvidia, "_pending_images", None)

    req_obj = _reconstruct_agent_request(
        agent_id,
        api_key_override=body.api_key,
        worker_models_override=body.worker_models or None,
    )

    prior_result = (agent.get("result") or "").strip()
    if prior_result:
        req_obj.chat_history = [
            *list(req_obj.chat_history or [])[-12:],
            ChatContextMessage(role="user", content=req_obj.objective[:3000]),
            ChatContextMessage(role="assistant", content=prior_result[:4000]),
        ]

    base_objective = str(agent.get("objective") or req_obj.objective)
    followup_parts = [
        f"Original goal: {base_objective}",
        f"Follow-up instructions from the user (apply directly to the existing workspace/work in progress — improve quality and refine instead of starting an unrelated run):\n{msg or 'Please inspect the attached files/images and apply appropriate updates.'}",
    ]
    if att_context:
        followup_parts.append(att_context)

    req_obj.objective = "\n\n".join(followup_parts)
    req_obj.human_in_loop = False  # Operator just initiated this reply directly
    setattr(req_obj, "_auto_approve_followup", True)
    setattr(req_obj, "_is_followup", True)

    agent["execution_plan"] = merge_followup_execution_plan(
        agent.get("execution_plan"),
        msg or "Apply follow-up updates",
        req_obj.max_agents,
        agent.get("semantic_plan"),
    )
    agent["status"] = "running"
    agent["approved"] = True
    agent["resumable"] = False
    agent["result"] = None
    agent["updated_at"] = datetime.utcnow().isoformat()
    save_run_record(agent)

    att_note = f" + {len(body.attachments)} attachment(s)" if body.attachments else ""
    _log(agent_id, f"💬 Operator follow-up{att_note}: {msg[:180]}")

    _start_agent_task(agent_id, _run_hive_agent(agent_id, req_obj))
    return agent


@app.post("/api/agents/{agent_id}/resume")
async def resume_agent(
    agent_id: str,
    background_tasks: BackgroundTasks,
    body: Optional[ResumeAgentRequest] = None,
):
    """Resume an interrupted/failed/cancelled swarm run or replay from a checkpoint_id."""
    agent = _agents.get(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    if agent.get("status") in ("initialising", "planning", "running"):
        return agent

    checkpoint_id = body.checkpoint_id if body else None
    api_key = body.api_key if body else None
    worker_models = body.worker_models if body and body.worker_models else None

    if worker_models:
        agent["worker_models"] = worker_models

    # If previously rejected/cancelled at HITL, unblock approval on explicit resume
    if agent.get("status") == "cancelled" or agent.get("approved") is False:
        agent["approved"] = True

    agent["status"] = "running"
    agent["resumable"] = False
    agent["result"] = None
    agent["updated_at"] = datetime.utcnow().isoformat()
    save_run_record(agent)

    if checkpoint_id:
        _log(agent_id, f"🕰️ Operator triggered Time-Travel Replay from checkpoint {checkpoint_id[:12]}")
    else:
        _log(agent_id, "🔄 Operator triggered LangGraph Resume from last saved checkpoint")

    req_obj = _reconstruct_agent_request(
        agent_id,
        api_key_override=api_key,
        worker_models_override=worker_models,
    )
    _start_agent_task(
        agent_id,
        _resume_hive_agent(
            agent_id,
            req_obj,
            checkpoint_id=checkpoint_id,
        ),
    )
    return agent


@app.get("/api/agents/{agent_id}/checkpoints")
async def get_agent_checkpoints(agent_id: str):
    """List saved LangGraph SQLite checkpoints for time-travel inspection & replay."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    checkpoints = await list_checkpoints(agent_id)
    return {"agent_id": agent_id, "checkpoints": checkpoints}


@app.delete("/api/agents/{agent_id}")
async def delete_agent(agent_id: str):
    """Remove an agent from the registry and persisted SQLite store."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    _cancelled_runs.add(agent_id)
    task = _active_run_tasks.pop(agent_id, None)
    if task and not task.done():
        task.cancel()
    process = _active_operations.pop(agent_id, None)
    if process and process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
    _agents.pop(agent_id, None)
    _logs.pop(agent_id, None)
    _run_requests.pop(agent_id, None)
    _saved_requests.pop(agent_id, None)
    delete_workspace_session(agent_id)
    delete_browser_session(agent_id)
    delete_run_record(agent_id)
    return {"ok": True}


@app.post("/api/agents/{agent_id}/stop")
async def stop_agent(agent_id: str):
    """Stop an active or paused swarm run and mark it cancelled/resumable."""
    agent = _agents.get(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    if agent.get("status") in ("completed", "failed", "cancelled"):
        return agent

    _cancelled_runs.add(agent_id)
    _cancelled_operations.add(agent_id)

    process = _active_operations.get(agent_id)
    if process is not None and process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass

    approval_event = _tool_approval_events.get(agent_id)
    if approval_event is not None:
        _tool_approval_decisions[agent_id] = False
        approval_event.set()

    task = _active_run_tasks.get(agent_id)
    if task is not None and not task.done():
        task.cancel()

    agent["status"] = "cancelled"
    agent["graph_node"] = "cancelled_end"
    agent["resumable"] = True
    agent["pending_approval"] = None
    agent["execution_plan"] = finalize_plan_steps(agent.get("execution_plan"), "cancelled")
    agent["updated_at"] = datetime.utcnow().isoformat()
    if not agent.get("result"):
        agent["result"] = "Stopped by operator. Click Resume to continue from the last LangGraph checkpoint."
    _log(agent_id, "🛑 Stop requested by operator")
    save_run_record(agent)
    mark_browser_run_finished(agent_id)
    mark_workspace_run_finished(agent_id, ok=False)
    return agent


@app.get("/api/agents/{agent_id}/logs/snapshot")
async def get_logs_snapshot(agent_id: str, since: int = 0):
    """Return current log lines immediately as JSON (fast initial load & fallback)."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    lines = _logs.get(agent_id, [])
    safe_since = max(0, since)
    entries = [{"index": idx, "line": line} for idx, line in enumerate(lines[safe_since:], start=safe_since)]
    status = _agents.get(agent_id, {}).get("status", "")
    done = status in ("completed", "failed", "cancelled")
    return {"entries": entries, "next_index": len(lines), "done": done, "status": status}


@app.get("/api/agents/{agent_id}/logs")
async def stream_logs(agent_id: str, since: int = 0, format: Optional[str] = None):
    """
    Server-Sent Events stream of agent log lines.
    `since` is the index of the last log line already seen by the client.
    When `format=json` is supplied, return the snapshot immediately.
    """
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    if format == "json":
        return await get_logs_snapshot(agent_id, since=since)

    async def _event_generator() -> AsyncGenerator[str, None]:
        cursor = max(0, since)
        idle_ticks = 0
        yield ": connected\n\n"
        while True:
            lines = _logs.get(agent_id, [])
            if cursor < len(lines):
                idle_ticks = 0
                for line in lines[cursor:]:
                    data = json.dumps({"line": line, "index": cursor})
                    yield f"data: {data}\n\n"
                    cursor += 1
            else:
                idle_ticks += 1
                if idle_ticks >= 20:
                    idle_ticks = 0
                    yield ": keepalive\n\n"

            agent = _agents.get(agent_id, {})
            if agent.get("status") in ("completed", "failed", "cancelled"):
                yield f"data: {json.dumps({'done': True})}\n\n"
                break

            await asyncio.sleep(0.5)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "Content-Encoding": "none",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/agents/{agent_id}/cancel-operation")
async def cancel_operation(agent_id: str):
    """Cancel the active native transfer for an agent, if one is running."""
    if agent_id not in _agents:
        raise HTTPException(status_code=404, detail="Agent not found")
    process = _active_operations.get(agent_id)
    if process is None or process.poll() is not None:
        return {"ok": False, "cancelled": False, "detail": "No cancellable operation is running"}
    _cancelled_operations.add(agent_id)
    try:
        process.kill()
    except OSError:
        pass
    _log(agent_id, "[TRANSFER] Cancellation requested by operator")
    return {"ok": True, "cancelled": True}


@app.get("/api/intelligence")
async def intelligence_endpoint(text: str):
    """Standalone ML intelligence endpoint — analyze a prompt without creating an agent."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="ML models not loaded")
    try:
        result = _ml_analyze(text)
        if result is None:
            raise HTTPException(status_code=500, detail="Analysis returned None")
        return result.to_dict()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


class DecisionEngineRequest(BaseModel):
    objective: str
    worker_mode: str = "auto"
    max_agents: int = 4
    human_in_loop: bool = False
    decision_config: Optional[dict] = None


@app.get("/api/decision-engine/status")
async def decision_engine_status_endpoint():
    """Return typed decision engine & optional LAYA runtime availability/telemetry."""
    return await asyncio.to_thread(_get_decision_engine_status)


@app.post("/api/decision-engine/status")
async def decision_engine_status_with_config_endpoint(req: dict):
    """Evaluate LAYA checkpoint & configuration status against submitted settings."""
    return await asyncio.to_thread(_get_decision_engine_status, req)


@app.post("/api/decision-engine/evaluate")
async def decision_engine_evaluate_endpoint(req: DecisionEngineRequest):
    """Evaluate a task through the typed decision engine without starting an agent run."""
    res = await asyncio.to_thread(
        _evaluate_typed_decision,
        req.objective,
        worker_mode=req.worker_mode,
        requested_max_agents=req.max_agents,
        human_in_loop=req.human_in_loop,
        config=req.decision_config,
    )
    if res is None:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    return res


@app.get("/api/decision-engine/models")
async def decision_engine_models_list_endpoint(checkpoint_path: Optional[str] = None):
    """List curated LAYA checkpoints, downloaded/imported folders, and custom distilled `.npz` weights."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    return await asyncio.to_thread(_list_laya_models, checkpoint_path=checkpoint_path)


class LayaDownloadRequest(BaseModel):
    model_id: str
    hf_token: Optional[str] = None


@app.post("/api/decision-engine/download")
async def decision_engine_download_start_endpoint(req: LayaDownloadRequest):
    """Start downloading official LAYA weights from Hugging Face Hub with progress tracking."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    try:
        return await _start_laya_model_download(req.model_id, hf_token=req.hf_token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/decision-engine/download/{job_id}")
async def decision_engine_download_status_endpoint(job_id: str):
    """Poll status/progress of a LAYA weights download job."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    job = _get_laya_download_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Download job not found: {job_id}")
    return job


@app.post("/api/decision-engine/download/{job_id}/cancel")
async def decision_engine_download_cancel_endpoint(job_id: str):
    """Cancel an active LAYA weights download job cleanly."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    job = await _cancel_laya_download_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Download job not found: {job_id}")
    return job


class LayaImportRequest(BaseModel):
    path: str
    name: Optional[str] = None


@app.post("/api/decision-engine/import")
async def decision_engine_import_path_endpoint(req: LayaImportRequest):
    """Import local LAYA checkpoint directory, archive, or distilled `.npz` weight file."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    try:
        result = await asyncio.to_thread(_import_laya_weights, req.path, name=req.name)
        from decision_engine import get_decision_engine
        get_decision_engine().clear_cache()
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/decision-engine/import-upload")
async def decision_engine_import_upload_endpoint(request: Request):
    """Import uploaded LAYA weights bytes (`.npz`, `.zip`, `.tar.gz`) without extra multipart deps."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    filename = str(request.headers.get("x-filename") or "weights.npz").strip()
    model_name = request.headers.get("x-model-name")
    payload = await request.body()
    if not payload:
        raise HTTPException(status_code=400, detail="Empty upload payload.")
    if len(payload) > 256 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Uploaded archive exceeds 256 MB HTTP upload cap; use local path import instead.")
    try:
        result = await asyncio.to_thread(
            _import_laya_weights_bytes,
            filename,
            payload,
            name=model_name,
        )
        from decision_engine import get_decision_engine
        get_decision_engine().clear_cache()
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/decision-engine/distilled/reset")
async def decision_engine_reset_distilled_endpoint():
    """Revert active distilled weights to the bundled default artifact."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    res = await asyncio.to_thread(_reset_active_distilled_weights)
    from decision_engine import get_decision_engine
    get_decision_engine().clear_cache()
    return res


@app.delete("/api/decision-engine/models/{model_id}")
async def decision_engine_delete_model_endpoint(model_id: str):
    """Remove a downloaded/imported LAYA model from managed storage."""
    if not _ML_AVAILABLE:
        raise HTTPException(status_code=503, detail="Decision engine unavailable")
    try:
        res = await asyncio.to_thread(_delete_laya_model, model_id)
        from decision_engine import get_decision_engine
        get_decision_engine().clear_cache()
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# ORPO Reward Model & Mistake-Avoidance Memory API
# ---------------------------------------------------------------------------

@app.get("/api/search/providers")
async def search_providers_endpoint():
    """Return configured search providers, runtime defaults, and backend-only optional API status."""
    return await asyncio.to_thread(get_search_provider_status)


@app.get("/api/search/config")
async def search_config_get_endpoint():
    """Return current runtime Obscura search engine configuration."""
    return get_search_runtime_config()


@app.post("/api/search/config")
async def search_config_update_endpoint(req: dict):
    """Update Obscura search engine settings immediately without restarting."""
    return update_search_runtime_config(req or {})


@app.post("/api/search/query")
async def search_query_endpoint(req: SearchRequest):
    """Execute a structured SERP search (DuckDuckGo default + automatic fallback)."""
    resp = await asyncio.to_thread(execute_structured_search, req)
    return resp.model_dump()


@app.post("/api/search/multi")
async def search_multi_endpoint(req: dict):
    """Execute bounded concurrent multi-engine/multi-query structured search."""
    queries = [str(q) for q in (req.get("queries") or [])]
    if not queries and req.get("query"):
        queries = [str(req["query"])]
    engines = req.get("engines") if isinstance(req.get("engines"), list) else None
    return await asyncio.to_thread(
        execute_multi_engine_search,
        queries,
        engines=engines,
        result_limit=int(req.get("result_limit") or 10),
        language=req.get("language"),
        region=req.get("region"),
        search_type=str(req.get("search_type") or "web"),
    )


class OrpoFeedbackRequest(BaseModel):
    prompt: str
    rating: str  # "good" | "bad"
    run_id: Optional[str] = None
    note: Optional[str] = None
    chosen: Optional[str] = None
    rejected: Optional[str] = None
    task_mode: Optional[str] = "general"
    worker: Optional[str] = "Agent-D"
    provider: Optional[str] = ""
    model: Optional[str] = ""


@app.get("/api/orpo/status")
async def orpo_status_endpoint():
    """Return ORPO reward model status, adapter metadata, and memory counts."""
    return await asyncio.to_thread(_orpo_status)


@app.get("/api/orpo/mistakes")
async def orpo_mistakes_endpoint(q: Optional[str] = None, limit: int = 20):
    """List recorded mistakes, optionally ranked by similarity to `q`."""
    items = await asyncio.to_thread(_orpo_list_mistakes, q, limit)
    return {"mistakes": items, "count": len(items)}


@app.get("/api/orpo/preferences")
async def orpo_preferences_endpoint(limit: int = 20, split: Optional[str] = None):
    """List collected `{prompt, chosen, rejected}` preference pairs."""
    items = await asyncio.to_thread(_orpo_list_preferences, limit, split=split)
    return {"preferences": items, "count": len(items)}


@app.get("/api/agents/{agent_id}/trace")
async def agent_trace_endpoint(agent_id: str):
    """Return bounded, redacted, step-ordered trace events and evaluations for a run."""
    return await asyncio.to_thread(_orpo_get_trace, agent_id)


@app.get("/api/orpo/dashboard")
async def orpo_dashboard_endpoint(run_limit: int = 15, candidate_limit: int = 10):
    """Return full ORPO improvement loop dashboard state (traces, splits, replays, candidates, capabilities)."""
    return await asyncio.to_thread(_orpo_dashboard, run_limit=run_limit, candidate_limit=candidate_limit)


class OrpoEvaluateRequest(BaseModel):
    objective: Optional[str] = ""
    response: Optional[str] = ""
    status: Optional[str] = ""
    tool_errors: int = 0
    workspace_checks_passed: Optional[bool] = None
    policy_blocked: bool = False


@app.post("/api/orpo/evaluate/{run_id}")
async def orpo_evaluate_run_endpoint(run_id: str, req: OrpoEvaluateRequest):
    """Run deterministic evaluation on a traced run and store evaluation provenance."""
    a_ref = _agents.get(run_id) or {}
    ws_ref = get_workspace_state(run_id)
    obj = req.objective or str(a_ref.get("objective") or "")
    resp = req.response or str(a_ref.get("result") or "")
    st = req.status or str(a_ref.get("status") or "")
    t_errs = req.tool_errors if req.tool_errors else int(a_ref.get("tool_errors") or 0)
    checks = (
        req.workspace_checks_passed
        if req.workspace_checks_passed is not None
        else (ws_ref.get("checks_passed") if ws_ref.get("enabled") else None)
    )
    return await asyncio.to_thread(
        _orpo_evaluate_run,
        run_id,
        objective=obj,
        response=resp,
        status=st,
        tool_errors=t_errs,
        workspace_checks_passed=checks,
        policy_blocked=req.policy_blocked,
    )


class OrpoReplayRequest(BaseModel):
    cases: Optional[list[dict]] = None
    title: Optional[str] = ""
    description: Optional[str] = ""


@app.post("/api/orpo/replay")
async def orpo_replay_endpoint(req: OrpoReplayRequest):
    """Run isolated failure + regression + holdout replay simulation comparing baseline vs candidate."""
    try:
        return await asyncio.to_thread(_orpo_run_replay, cases=req.cases)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/orpo/candidates/propose")
async def orpo_propose_candidate_endpoint(req: OrpoReplayRequest):
    """Propose and evaluate a candidate on failure/regression/holdout suites inside isolated replay."""
    try:
        return await asyncio.to_thread(
            _orpo_propose_candidate,
            title=req.title or "",
            description=req.description or "",
            cases=req.cases,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


class OrpoCandidateDecisionRequest(BaseModel):
    approved_by: Optional[str] = "operator"
    note: Optional[str] = ""
    reason: Optional[str] = ""


@app.post("/api/orpo/candidates/{candidate_id}/promote")
async def orpo_promote_candidate_endpoint(candidate_id: str, req: OrpoCandidateDecisionRequest):
    """Explicit human approval gate to promote a candidate that passed replay & regression checks."""
    try:
        return await asyncio.to_thread(
            _orpo_promote_candidate,
            candidate_id,
            approved_by=req.approved_by or "operator",
            note=req.note or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/orpo/candidates/{candidate_id}/reject")
async def orpo_reject_candidate_endpoint(candidate_id: str, req: OrpoCandidateDecisionRequest):
    """Reject a proposed improvement candidate."""
    try:
        return await asyncio.to_thread(
            _orpo_reject_candidate,
            candidate_id,
            reason=req.reason or req.note or "Rejected by human reviewer.",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


class OrpoDryRunTrainRequest(BaseModel):
    min_train_rows: int = 2


@app.post("/api/orpo/train/dry-run")
async def orpo_dry_run_train_endpoint(req: OrpoDryRunTrainRequest):
    """Export validated splits and validate ORPO training manifest without touching active adapters or requiring CUDA."""
    try:
        return await asyncio.to_thread(_orpo_dry_run_training, min_train_rows=req.min_train_rows)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/orpo/feedback")
async def orpo_feedback_endpoint(req: OrpoFeedbackRequest):
    """Record operator thumbs-up / flag-mistake feedback into ORPO reward memory."""
    try:
        res = await asyncio.to_thread(
            _orpo_record_feedback,
            req.prompt,
            req.rating,
            run_id=req.run_id or "",
            note=req.note or "",
            chosen=req.chosen or "",
            rejected=req.rejected or "",
            task_mode=req.task_mode or "general",
            worker=req.worker or "Agent-D",
            provider=req.provider or "",
            model=req.model or "",
        )
        if isinstance(res, dict) and res.get("ok") is False:
            raise HTTPException(
                status_code=500,
                detail=str(res.get("error") or "ORPO feedback unavailable"),
            )
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# Agent Skills (Progressive Disclosure + Custom SKILL.md Upload)
# ---------------------------------------------------------------------------

class SkillUploadRequest(BaseModel):
    filename: str
    content: str
    name: Optional[str] = None
    description: Optional[str] = None


class WorkspaceRunRequest(BaseModel):
    files: list[dict[str, str]]
    entry_file: Optional[str] = None
    stdin: str = ""
    command: Optional[str] = None


@app.post("/api/workspace/run")
async def workspace_run_endpoint(req: WorkspaceRunRequest):
    """Compile and execute workspace virtual files inside an isolated temp sandbox."""
    return await asyncio.to_thread(
        _run_code_workspace_sandbox,
        req.files,
        req.entry_file,
        req.stdin,
        req.command,
    )


@app.get("/api/skills")
async def get_skills_endpoint():
    """List built-in and custom agent skills (metadata + preview)."""
    return {"skills": list_skills()}


@app.post("/api/skills")
async def upload_skill_endpoint(req: SkillUploadRequest):
    """Save a custom SKILL.md uploaded from the user's computer."""
    try:
        saved = save_custom_skill(
            filename=req.filename,
            content=req.content,
            name=req.name,
            description=req.description,
        )
        return {"ok": True, "skill": saved, "skills": list_skills()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.delete("/api/skills/{skill_id:path}")
async def delete_skill_endpoint(skill_id: str):
    """Delete a custom skill uploaded by the user."""
    try:
        deleted = delete_custom_skill(skill_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not deleted:
        raise HTTPException(status_code=404, detail="Custom skill not found")
    return {"ok": True, "skills": list_skills()}


# ---------------------------------------------------------------------------
# Per-user Gmail OAuth (production multi-user MCP)
# ---------------------------------------------------------------------------

@app.post("/api/scrape-docs")
async def scrape_docs_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid request body."}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid request body."}, status_code=400)
    url = body.get("url")
    if not isinstance(url, str) or not url.strip():
        return JSONResponse({"error": "Paste a link to scrape."}, status_code=400)
    output_format = body.get("format", "json")
    if not isinstance(output_format, str) or output_format not in {"json", "csv"}:
        return JSONResponse({"error": "Format must be json or csv."}, status_code=400)
    max_pages = body.get("maxPages", 8)
    try:
        max_pages = int(max_pages)
    except (TypeError, ValueError):
        max_pages = 8
    try:
        result = await scrape_desktop_docs(
            url.strip(),
            mode=body.get("mode", "single"),
            max_pages=max_pages,
        )
        if output_format == "csv":
            return Response(scrape_result_to_csv(result), media_type="text/csv; charset=utf-8")
        return result
    except ScrapeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception:
        return JSONResponse({"error": "Scrape failed while loading the page."}, status_code=502)


@app.post("/api/desktop/migrate-data")
async def migrate_legacy_data_endpoint(request: Request):
    if os.environ.get("PRISM_DESKTOP_MODE") != "1":
        raise HTTPException(status_code=404, detail="Desktop data migration is unavailable")
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid migration request."}, status_code=400)
    if not isinstance(body, dict) or not isinstance(body.get("sourceDirectory"), str):
        return JSONResponse({"error": "Select the old PrismSpace backend folder or project folder."}, status_code=400)
    old_key = body.get("legacyFernetKey")
    if old_key is not None and not isinstance(old_key, str):
        return JSONResponse({"error": "The legacy encryption key is invalid."}, status_code=400)
    try:
        migrated = await asyncio.to_thread(
            import_legacy_directory,
            pathlib.Path(body["sourceDirectory"]),
            data_dir(),
            old_key,
            os.environ.get("FERNET_KEY"),
        )
        tools_dir = pathlib.Path(body["sourceDirectory"]).expanduser()
        if (tools_dir / "backend").is_dir():
            tools_dir = tools_dir / "backend"
        migrated_secrets = await asyncio.to_thread(
            user_secrets.import_env_file,
            tools_dir / "hive" / "tools" / ".env",
        )
        return {"ok": True, "databases": migrated, "secretsImported": migrated_secrets}
    except MigrationError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception:
        return JSONResponse({"error": "Legacy data import failed. No source files were changed."}, status_code=500)

def _require_desktop_oauth_storage():
    if os.environ.get("PRISM_DESKTOP_MODE") == "1" and not os.environ.get("FERNET_KEY", "").strip():
        raise HTTPException(
            status_code=503,
            detail="Secure credential storage is unavailable. Enable Windows Credential Manager or a Linux Secret Service keyring, then restart PrismSpace.",
        )

@app.get("/api/auth/google/login")
async def google_login():
    """Return Google consent URL. Frontend redirects user there (1-click Connect)."""
    if not _GMAIL_OAUTH_AVAILABLE:
        raise HTTPException(status_code=503, detail="google_oauth module not available")
    _require_desktop_oauth_storage()
    try:
        login_url = _gmail_oauth.build_login_url()  # type: ignore
        state = parse_qs(urlparse(login_url).query).get("state", [""])[0]
        return {"url": login_url, "state": state}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/auth/google/callback")
async def google_callback(code: str = "", state: str = ""):
    """Exchange ?code for tokens, store per user_id. Called after Google consent."""
    if not _GMAIL_OAUTH_AVAILABLE:
        raise HTTPException(status_code=503, detail="google_oauth module not available")
    if not code:
        raise HTTPException(status_code=400, detail="Missing ?code")
    try:
        result = _gmail_oauth.exchange_code(code, state)  # type: ignore
        if os.environ.get("PRISM_DESKTOP_MODE") == "1":
            store_result(_gmail_oauth.DB_PATH, "google", state, result)  # type: ignore
            return HTMLResponse(
                "<!doctype html><meta charset='utf-8'><title>PrismSpace connected</title>"
                "<main><h1>Google connected</h1><p>You can return to PrismSpace.</p></main>"
            )
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/auth/google/complete")
async def google_oauth_complete(state: str = ""):
    if os.environ.get("PRISM_DESKTOP_MODE") != "1":
        raise HTTPException(status_code=404, detail="Desktop OAuth completion is unavailable")
    result = consume_result(data_dir() / "user_tokens.db", "google", state)
    if result is None:
        return JSONResponse({"pending": True}, status_code=202)
    return {"pending": False, **result}


@app.get("/api/gmail/status")
async def gmail_status(user_id: str = ""):
    if not _GMAIL_OAUTH_AVAILABLE or not user_id:
        return {"connected": False}
    return _gmail_oauth.get_status(user_id)  # type: ignore


@app.post("/api/gmail/disconnect")
async def gmail_disconnect(body: dict):
    if _GMAIL_OAUTH_AVAILABLE and body.get("user_id"):
        _gmail_oauth.disconnect(body["user_id"])  # type: ignore
    return {"ok": True}


# ---------------------------------------------------------------------------
# Per-user GitHub OAuth endpoints (multi-user MCP)
# ---------------------------------------------------------------------------

@app.get("/api/auth/github/login")
async def github_login():
    """Return GitHub OAuth authorization URL."""
    if not _GITHUB_OAUTH_AVAILABLE:
        raise HTTPException(status_code=503, detail="github_oauth module not available")
    try:
        return {"url": _github_oauth.build_login_url()}  # type: ignore
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/auth/github/device/start")
async def github_device_start():
    if os.environ.get("PRISM_DESKTOP_MODE") != "1":
        raise HTTPException(status_code=404, detail="Desktop device flow is unavailable")
    if not _GITHUB_OAUTH_AVAILABLE:
        raise HTTPException(status_code=503, detail="github_oauth module not available")
    _require_desktop_oauth_storage()
    try:
        return _github_oauth.begin_device_flow()  # type: ignore
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/auth/github/device/poll")
async def github_device_poll(body: dict):
    if os.environ.get("PRISM_DESKTOP_MODE") != "1":
        raise HTTPException(status_code=404, detail="Desktop device flow is unavailable")
    if not _GITHUB_OAUTH_AVAILABLE:
        raise HTTPException(status_code=503, detail="github_oauth module not available")
    device_code = body.get("device_code", "")
    if not isinstance(device_code, str) or not device_code:
        raise HTTPException(status_code=400, detail="Missing device authorization code")
    try:
        result = _github_oauth.poll_device_flow(device_code)  # type: ignore
        if result.get("pending"):
            return JSONResponse(result, status_code=202)
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/auth/github/callback")
async def github_callback(code: str = "", state: str = ""):
    """Exchange ?code for token, store per GitHub user_id."""
    if not _GITHUB_OAUTH_AVAILABLE:
        raise HTTPException(status_code=503, detail="github_oauth module not available")
    if not code:
        raise HTTPException(status_code=400, detail="Missing ?code")
    try:
        return _github_oauth.exchange_code(code, state)  # type: ignore
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/github/status")
async def github_status(user_id: str = ""):
    if not _GITHUB_OAUTH_AVAILABLE or not user_id:
        return {"connected": False}
    return _github_oauth.get_status(user_id)  # type: ignore


@app.post("/api/github/disconnect")
async def github_disconnect(body: dict):
    if _GITHUB_OAUTH_AVAILABLE and body.get("user_id"):
        _github_oauth.disconnect(body["user_id"])  # type: ignore
    return {"ok": True}


# ---------------------------------------------------------------------------
# Local Ollama provider discovery, pull & test API (never requires an API key)
# ---------------------------------------------------------------------------


@app.get("/api/ollama/status")
async def ollama_status_endpoint(base_url: Optional[str] = None):
    return await fetch_ollama_status(base_url)


@app.get("/api/ollama/models")
async def ollama_models_endpoint(base_url: Optional[str] = None):
    return await fetch_ollama_status(base_url)


@app.post("/api/ollama/test")
async def ollama_test_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    base_url = body.get("base_url") if isinstance(body, dict) else None
    result = await fetch_ollama_status(base_url)
    return JSONResponse(result, status_code=200 if result.get("reachable") else 502)


@app.post("/api/ollama/pull")
async def ollama_pull_start_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON request body")
    model = str(body.get("model") or "").strip() if isinstance(body, dict) else ""
    base_url = body.get("base_url") if isinstance(body, dict) else None
    if not model:
        raise HTTPException(status_code=400, detail="Model name is required to pull.")
    try:
        return await start_ollama_pull(model, base_url=base_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/ollama/pull/{job_id}")
async def ollama_pull_status_endpoint(job_id: str):
    job = get_ollama_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Ollama pull job not found")
    return job


@app.post("/api/ollama/pull/{job_id}/cancel")
async def ollama_pull_cancel_endpoint(job_id: str):
    job = await cancel_ollama_pull(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Ollama pull job not found")
    return job


# ---------------------------------------------------------------------------
# Local sherpa-onnx Voice ASR / TTS API (strictly local, zero persistence)
# ---------------------------------------------------------------------------


@app.get("/api/voice/status")
async def voice_status_endpoint(
    model_dir: Optional[str] = None,
    personaplex_url: Optional[str] = None,
):
    return await asyncio.to_thread(
        get_voice_status,
        model_dir,
        personaplex_url=personaplex_url,
    )


@app.get("/api/voice/personaplex/status")
async def voice_personaplex_status_endpoint(
    server_url: Optional[str] = None,
    model_dir: Optional[str] = None,
):
    return await asyncio.to_thread(
        check_personaplex_status,
        server_url=server_url,
        custom_dir=model_dir,
    )


@app.post("/api/voice/models/install")
async def voice_install_start_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON request body")
    kind = str(body.get("kind") or "").strip() if isinstance(body, dict) else ""
    item_id = str(body.get("id") or "").strip() if isinstance(body, dict) else ""
    model_dir = body.get("model_dir") if isinstance(body, dict) else None
    hf_token = body.get("hf_token") if isinstance(body, dict) else None
    try:
        return await start_voice_model_install(
            kind,
            item_id,
            custom_dir=model_dir,
            hf_token=hf_token,
        )
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/voice/models/install/{job_id}")
async def voice_install_status_endpoint(job_id: str):
    job = get_voice_install_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Voice model download job not found")
    return job


@app.post("/api/voice/models/install/{job_id}/cancel")
async def voice_install_cancel_endpoint(job_id: str):
    job = await cancel_voice_model_install(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Voice model download job not found")
    return job


@app.delete("/api/voice/models/{kind}/{item_id}")
async def voice_model_delete_endpoint(kind: str, item_id: str, model_dir: Optional[str] = None):
    removed = await asyncio.to_thread(delete_voice_model, kind, item_id, custom_dir=model_dir)
    return {"ok": True, "removed": removed}


@app.post("/api/voice/transcribe")
async def voice_transcribe_endpoint(request: Request):
    import base64 as _b64

    ctype = (request.headers.get("content-type") or "").lower()
    asr_model = request.query_params.get("asr_model") or "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17"
    language = request.query_params.get("language") or "en"
    model_dir = request.query_params.get("model_dir") or None

    if "application/json" in ctype:
        body = await request.json()
        raw_b64 = str(body.get("audio_base64") or "").strip() if isinstance(body, dict) else ""
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        if not raw_b64:
            raise HTTPException(status_code=400, detail="Missing audio_base64 payload.")
        try:
            wav_bytes = _b64.b64decode(raw_b64, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid base64 audio payload.")
        asr_model = str(body.get("asr_model") or asr_model)
        language = str(body.get("language") or language)
        model_dir = body.get("model_dir") or model_dir
    else:
        wav_bytes = await request.body()

    try:
        return await asyncio.to_thread(
            transcribe_audio_bytes,
            wav_bytes,
            asr_model_id=asr_model,
            language=language,
            custom_dir=model_dir,
        )
    except VoiceRuntimeUnavailableError as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc), "code": exc.code})
    except VoiceModelMissingError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.post("/api/voice/synthesize")
async def voice_synthesize_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON request body")
    text = str(body.get("text") or "").strip() if isinstance(body, dict) else ""
    voice = str(body.get("voice") or "kristin").strip() if isinstance(body, dict) else "kristin"
    speed = float(body.get("speed") or 1.0) if isinstance(body, dict) else 1.0
    model_dir = body.get("model_dir") if isinstance(body, dict) else None
    try:
        wav_bytes, spec = await asyncio.to_thread(
            synthesize_speech_wav,
            text,
            voice=voice,
            speed=speed,
            custom_dir=model_dir,
        )
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "Cache-Control": "no-store",
                "X-Prism-Voice-Id": spec.id,
                "X-Prism-Voice-Local": "true",
            },
        )
    except VoiceRuntimeUnavailableError as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc), "code": exc.code})
    except VoiceModelMissingError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.post("/api/voice/test")
async def voice_test_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    voice = str(body.get("voice") or "kristin").strip() if isinstance(body, dict) else "kristin"
    language = str(body.get("language") or "en").strip().lower() if isinstance(body, dict) else "en"
    speed = float(body.get("speed") or 1.0) if isinstance(body, dict) else 1.0
    model_dir = body.get("model_dir") if isinstance(body, dict) else None
    default_samples = {
        "en": "Hello! Local sherpa-onnx speech synthesis is ready in PrismSpace.",
        "es": "Hola. La síntesis de voz local en PrismSpace está lista.",
        "fr": "Bonjour. La synthèse vocale locale dans PrismSpace est prête.",
        "de": "Hallo. Die lokale Sprachausgabe in PrismSpace ist bereit.",
    }
    text = str(body.get("text") or default_samples.get(language, default_samples["en"])).strip() if isinstance(body, dict) else default_samples["en"]
    try:
        wav_bytes, spec = await asyncio.to_thread(
            synthesize_speech_wav,
            text,
            voice=voice,
            speed=speed,
            custom_dir=model_dir,
        )
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={"Cache-Control": "no-store", "X-Prism-Voice-Id": spec.id},
        )
    except VoiceRuntimeUnavailableError as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc), "code": exc.code})
    except VoiceModelMissingError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.get("/api/voice/devices")
async def voice_devices_endpoint():
    return await asyncio.to_thread(list_audio_input_devices)


@app.post("/api/voice/unload")
async def voice_unload_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    kind = body.get("kind") if isinstance(body, dict) else None
    return await asyncio.to_thread(unload_voice_models, kind)


@app.get("/api/voice/wake/status")
async def voice_wake_status_endpoint():
    return get_wake_word_service().get_status()


@app.post("/api/voice/wake/start")
async def voice_wake_start_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    phrase = str(body.get("phrase") or "Prism").strip() or "Prism"
    model_id = str(body.get("model_id") or "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01").strip()
    sensitivity = float(body.get("sensitivity") if body.get("sensitivity") is not None else 0.6)
    device_id = body.get("device_id")
    model_dir = body.get("model_dir")
    capture_mode = str(body.get("capture_mode") or "auto").strip()
    try:
        return await asyncio.to_thread(
            get_wake_word_service().start,
            phrase=phrase,
            model_id=model_id,
            sensitivity=sensitivity,
            device_id=device_id,
            custom_dir=model_dir,
            capture_mode=capture_mode,
        )
    except VoiceRuntimeUnavailableError as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc), "code": exc.code})
    except VoiceModelMissingError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.post("/api/voice/wake/stop")
async def voice_wake_stop_endpoint():
    return await asyncio.to_thread(get_wake_word_service().stop)


@app.post("/api/voice/wake/suppress")
async def voice_wake_suppress_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    suppressed = bool(body.get("suppressed")) if isinstance(body, dict) else False
    return get_wake_word_service().set_suppressed(suppressed)


@app.post("/api/voice/wake/feed")
async def voice_wake_feed_endpoint(request: Request):
    """Feed raw int16 PCM mono 16kHz bytes into the local wake-word detector (in-memory only)."""
    import numpy as _np

    raw = await request.body()
    if len(raw) < 2:
        return {"detected": None}
    if len(raw) % 2 == 1:
        raw = raw[:-1]
    sample_rate = int(request.query_params.get("sample_rate") or 16000)
    samples = _np.frombuffer(raw, dtype=_np.int16).astype(_np.float32) / 32768.0
    matched = await asyncio.to_thread(get_wake_word_service().feed_pcm_chunk, samples, sample_rate)
    return {"detected": matched}


@app.websocket("/api/voice/wake/stream")
async def voice_wake_stream_ws(websocket: WebSocket):
    import numpy as _np

    expected_token = os.environ.get("HIVE_DESKTOP_TOKEN", "").strip()
    if expected_token:
        supplied = (websocket.query_params.get("token") or "").strip()
        if not supplied or not hmac.compare_digest(supplied, expected_token):
            await websocket.close(code=1008)
            return

    await websocket.accept()
    sample_rate = int(websocket.query_params.get("sample_rate") or 16000)
    svc = get_wake_word_service()
    try:
        while True:
            raw = await websocket.receive_bytes()
            if len(raw) < 2:
                continue
            if len(raw) % 2 == 1:
                raw = raw[:-1]
            samples = _np.frombuffer(raw, dtype=_np.int16).astype(_np.float32) / 32768.0
            matched = await asyncio.to_thread(svc.feed_pcm_chunk, samples, sample_rate)
            if matched:
                await websocket.send_json({"event": "wake_detected", "matched": matched})
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close()
        except Exception:
            pass


@app.get("/api/voice/wake/events")
async def voice_wake_events_endpoint(request: Request):
    """Stream wake-word detections & listener state changes via SSE."""
    svc = get_wake_word_service()

    async def _gen() -> AsyncGenerator[str, None]:
        sub = svc.subscribe()
        _, q = sub
        try:
            yield f"data: {json.dumps({'event': 'status', 'status': svc.get_status()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            svc.unsubscribe(sub)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "Content-Encoding": "none",
            "X-Accel-Buffering": "no",
        },
    )


class PrismVoiceTurnRequest(BaseModel):
    transcript: str
    model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    provider: str = "nvidia"
    api_key: Optional[str] = None
    ollama_base_url: Optional[str] = None
    max_agents: int = 4
    worker_mode: str = "auto"
    human_in_loop: bool = False
    chat_history: list[ChatContextMessage] = Field(default_factory=list)
    user_id: Optional[str] = None
    github_user_id: Optional[str] = None
    worker_models: list[dict[str, str]] = Field(default_factory=list)
    selected_skills: list[str] = Field(default_factory=list)
    decision_config: Optional[dict] = None
    answer_simple_in_floating: bool = True
    open_complex_in_swarm: bool = True


_PRISM_FLOATING_SYSTEM_PROMPT = (
    "You are Prism, the concise voice assistant built into PrismSpace. "
    "Answer the user's question clearly, accurately, and concisely in natural spoken prose "
    "(aim for 2 to 4 crisp sentences unless more detail is explicitly requested)."
)


@app.post("/api/voice/prism-turn")
async def voice_prism_turn_endpoint(
    req: PrismVoiceTurnRequest,
    background_tasks: BackgroundTasks,
):
    """
    Route a recognized spoken request conservatively:
    - Simple questions -> direct response via selected provider/model for floating Prism UI.
    - Complex / coding / research / tool / ambiguous tasks -> single Agent Swarm run via create_agent.
    """
    transcript = (req.transcript or "").strip()
    if not transcript:
        raise HTTPException(status_code=400, detail="Transcript is empty.")

    resolved_provider = (req.provider or "nvidia").strip().lower()
    if req.model.startswith("openrouter/"):
        resolved_provider = "openrouter"
    elif req.model.startswith("ollama/"):
        resolved_provider = "ollama"

    history_dicts = [
        {"role": m.role, "content": m.content}
        for m in (req.chat_history or [])[-8:]
    ]

    decision: Optional[dict[str, Any]] = None
    if _ML_AVAILABLE:
        try:
            decision = await asyncio.to_thread(
                _evaluate_typed_decision,
                transcript,
                worker_mode=req.worker_mode or "auto",
                requested_max_agents=req.max_agents,
                human_in_loop=req.human_in_loop,
                chat_history=history_dicts,
                config=req.decision_config,
            )
        except Exception:
            decision = None

    routing = classify_prism_voice_route(
        transcript,
        decision,
        answer_simple_in_floating=req.answer_simple_in_floating,
        open_complex_in_swarm=req.open_complex_in_swarm,
    )

    if routing["route"] == "floating_answer":
        try:
            reply = await _call_llm_provider(
                resolved_provider,
                req.model,
                transcript,
                history_dicts,
                api_key=None if resolved_provider == "ollama" else req.api_key,
                system_prompt=_PRISM_FLOATING_SYSTEM_PROMPT,
                base_url=req.ollama_base_url if resolved_provider == "ollama" else None,
                requires_tools=False,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Selected provider ({resolved_provider}/{req.model}) failed: {exc}",
            )
        return {
            "route": "floating_answer",
            "transcript": transcript,
            "reply": (reply or "").strip(),
            "provider": resolved_provider,
            "model": req.model,
            "local": resolved_provider == "ollama",
            "decision": decision,
            "routing": routing,
        }

    # Complex / tool / research / coding / uncertain -> hand off seamlessly to create_agent ONCE
    agent_req = CreateAgentRequest(
        objective=transcript,
        model=req.model,
        provider=resolved_provider,
        api_key=None if resolved_provider == "ollama" else req.api_key,
        ollama_base_url=req.ollama_base_url if resolved_provider == "ollama" else None,
        max_agents=req.max_agents,
        worker_mode=req.worker_mode or "auto",
        human_in_loop=req.human_in_loop,
        chat_history=req.chat_history,
        user_id=req.user_id,
        github_user_id=req.github_user_id,
        worker_models=req.worker_models,
        selected_skills=req.selected_skills,
        decision_config=req.decision_config,
    )
    agent = await create_agent(agent_req, background_tasks)
    return {
        "route": "agent_swarm",
        "transcript": transcript,
        "agent_id": agent["id"],
        "agent": agent,
        "provider": resolved_provider,
        "model": req.model,
        "local": resolved_provider == "ollama",
        "decision": decision,
        "routing": routing,
    }


@app.post("/api/voice/capture/start")
async def voice_capture_start_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    device_id = body.get("device_id") if isinstance(body, dict) else None
    try:
        return await asyncio.to_thread(get_turn_recorder().start, device_id=device_id)
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.get("/api/voice/capture/status")
async def voice_capture_status_endpoint():
    return get_turn_recorder().get_status()


@app.post("/api/voice/capture/stop")
async def voice_capture_stop_endpoint():
    try:
        wav_bytes = await asyncio.to_thread(get_turn_recorder().stop_wav_bytes)
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={"Cache-Control": "no-store"},
        )
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.post("/api/voice/capture/cancel")
async def voice_capture_cancel_endpoint():
    return await asyncio.to_thread(get_turn_recorder().cancel)


@app.post("/api/voice/play")
async def voice_play_native_endpoint(request: Request):
    wav_bytes = await request.body()
    try:
        return await asyncio.to_thread(play_wav_native, wav_bytes)
    except VoiceError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "code": exc.code})


@app.post("/api/voice/stop-playback")
async def voice_stop_playback_endpoint():
    return await asyncio.to_thread(stop_wav_native)


@app.get("/api/media/events")
async def media_events_endpoint(after_seq: int = 0):
    return list_media_events(after_seq=after_seq)


@app.get("/api/media/events/stream")
async def media_events_stream_endpoint(request: Request, after_seq: int = 0):
    async def _gen() -> AsyncGenerator[str, None]:
        cursor = max(0, int(after_seq))
        token = subscribe_media_events()
        _, ev = token
        try:
            initial = list_media_events(after_seq=cursor)
            if initial["events"]:
                cursor = int(initial["latest_seq"])
                yield f"data: {json.dumps(initial)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    await asyncio.wait_for(ev.wait(), timeout=20.0)
                    ev.clear()
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                batch = list_media_events(after_seq=cursor)
                if batch["events"]:
                    cursor = int(batch["latest_seq"])
                    yield f"data: {json.dumps(batch)}\n\n"
        finally:
            unsubscribe_media_events(token)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.get("/api/media/stream")
async def media_stream_endpoint(request: Request, ticket: str = ""):
    entry = resolve_media_ticket(ticket)
    if not entry:
        raise HTTPException(status_code=404, detail="Media stream ticket not found or expired")
    file_path = pathlib.Path(entry["path"])
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Media file is no longer available")

    file_size = file_path.stat().st_size
    mime_type = entry["mime_type"]
    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        spec = range_header[6:].split(",", 1)[0].strip()
        start_str, _, end_str = spec.partition("-")
        try:
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else file_size - 1
        except ValueError:
            raise HTTPException(status_code=416, detail="Invalid range header")
        if start < 0 or end >= file_size or start > end:
            raise HTTPException(status_code=416, detail="Requested range not satisfiable")
        length = end - start + 1
        with file_path.open("rb") as fh:
            fh.seek(start)
            data = fh.read(length)
        return Response(
            content=data,
            status_code=206,
            media_type=mime_type,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
                "Cache-Control": "no-store",
            },
        )

    data = await asyncio.to_thread(file_path.read_bytes)
    return Response(
        content=data,
        media_type=mime_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/media/open")
async def media_open_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON body")
    src = str(body.get("source") or body.get("url") or body.get("path") or "").strip()
    if not src:
        raise HTTPException(status_code=400, detail="Missing 'source' URL or path")
    try:
        classified = classify_media_source(
            src,
            title=str(body.get("title") or ""),
            media_type_hint=body.get("media_type"),
            open_externally=bool(body.get("open_externally", False)),
            workspace_root=pathlib.Path(WORKSPACE_ROOT),
        )
        ev = enqueue_media_event(classified)
        return {"ok": True, "event": ev}
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/media/control")
async def media_control_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected JSON body")
    cmd = str(body.get("command") or "play_pause").strip()
    target = str(body.get("target") or "os").strip().lower()
    try:
        if target in ("in_app", "auto"):
            enqueue_media_event({"action": "control", "command": cmd, "target": target})
        os_res = None
        if target in ("os", "auto"):
            os_res = await asyncio.to_thread(execute_os_media_control, cmd)
        return {"ok": True, "command": cmd, "target": target, "os_result": os_res}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.on_event("shutdown")
async def _on_shutdown() -> None:
    try:
        get_turn_recorder().cancel()
    except Exception:
        pass
    try:
        get_wake_word_service().stop()
    except Exception:
        pass
    shutdown_browser_engine()


# ---------------------------------------------------------------------------
# Dev entry-point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    reload_enabled = os.getenv("PRISM_BACKEND_RELOAD", "false").lower() == "true"
    bind_host = os.getenv("HIVE_BIND_HOST", "127.0.0.1")
    bind_port = int(os.getenv("HIVE_PORT", "7433"))
    uvicorn.run("muliti-agent:app", host=bind_host, port=bind_port, reload=reload_enabled)
