# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Typed Execution Decision Engine for PrismSpace Agent Swarm.

Inspired by LAYA's single-pass typed decision architecture (`choice`, `score`, `noul`),
this module sits in front of agent orchestration to produce strict Pydantic-validated
execution decisions before expensive worker spawning or LLM generation begins.

Staged flow:
  User Task -> Authoritative Safety Check -> Context Summary & Cache ->
  Stage A (Lightweight Deterministic Decisions) ->
  Stage B (Optional Local LAYA Backend, disabled by default) ->
  Stage C (Uncertain/Fallback -> Existing PrismSpace Router) ->
  Deterministic Worker & Execution Policy.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import tracemalloc
from collections import OrderedDict
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from distilled_decision_model import get_distilled_classifier
from media_tools import is_media_request_objective
from typed_decision_adapter import get_laya_adapter

DECISION_SCHEMA_VERSION = "1.0.0"

TaskCategory = Literal[
    "simple_question",
    "coding",
    "research",
    "planning",
    "multi_step_execution",
    "tool_operation",
    "data_analysis",
    "creative_task",
    "uncertain",
]

RetryRecommendation = Literal[
    "no_retry",
    "retry_same_config",
    "retry_corrected_plan",
    "escalate_router",
    "request_human_review",
]

DecisionPath = Literal[
    "deterministic",
    "lightweight_model",
    "laya",
    "router_fallback",
    "human_review",
    "disabled",
]

ConfidenceKind = Literal[
    "deterministic_rule",
    "laya_answer_confidence",
    "distilled_proba",
    "sklearn_proba",
    "uncertain_fallback",
]

FailureClass = Literal[
    "transient_network",
    "rate_limit",
    "invalid_model_request",
    "tool_execution_failure",
    "invalid_response",
    "non_recoverable",
    "approval_required",
]


class DecisionEngineConfig(BaseModel):
    """Configurable limits & feature flags (backward-compatible defaults)."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    laya_enabled: bool = False
    laya_checkpoint_path: Optional[str] = None
    max_input_chars: int = Field(default=2000, ge=200, le=16000)
    cpu_threads: int = Field(default=2, ge=1, le=32)
    timeout_ms: int = Field(default=800, ge=50, le=60000)
    min_confidence: float = Field(default=0.58, ge=0.0, le=1.0)
    human_review_threshold: float = Field(default=0.35, ge=0.0, le=1.0)
    cache_enabled: bool = True
    cache_max_entries: int = Field(default=128, ge=0, le=2048)


class TypedExecutionDecision(BaseModel):
    """Strictly validated typed execution decision consumed by the orchestrator."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = DECISION_SCHEMA_VERSION
    task_category: TaskCategory
    task_complexity: int = Field(ge=0, le=4)
    requires_parallelization: bool
    requires_decomposition: bool
    requires_specialist: bool
    requires_human_review: bool
    retry_recommendation: RetryRecommendation

    # Routing & safety metadata
    decision_path: DecisionPath
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    confidence_kind: ConfidenceKind
    confidence_calibrated: bool = False
    uncertain: bool = False
    abstained: bool = False
    fallback_occurred: bool = False
    abstention_reason: Optional[str] = None
    human_review_reason: Optional[str] = None

    # Worker & runtime plan guidance (bounded by policy)
    recommended_workers: int = Field(ge=1, le=4)
    actual_workers: int = Field(ge=1, le=4)
    worker_mode_respected: str = "auto"
    needs_browser: bool = False
    needs_tools: bool = False
    skip_planning_overhead: bool = False
    tab_mode_hint: Literal["same_tab", "separate_tabs", "code_workspace"] = "same_tab"

    # Measured resource & input diagnostics
    input_chars: int = Field(ge=0)
    truncated: bool = False
    decision_latency_ms: float = Field(ge=0.0)
    peak_memory_kb: Optional[float] = Field(default=None, ge=0.0)
    cache_hit: bool = False
    laya_status: str = "not_installed"
    reasons: list[str] = Field(default_factory=list)


class RetryDecision(BaseModel):
    """Structured error/retry recommendation preserving retry bounds."""

    model_config = ConfigDict(extra="forbid")

    failure_class: FailureClass
    should_retry: bool
    retry_recommendation: RetryRecommendation
    reason: str
    remaining_retries: int = Field(ge=0)


# ---------------------------------------------------------------------------
# Deterministic linguistic patterns (carefully scoped, mutually separated)
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s)\"']+", re.IGNORECASE)
_SEQUENTIAL_RE = re.compile(
    r"\b(?:first\b.*\bthen\b|step\s*1\b.*\bstep\s*2\b|after\s+(?:that|finishing|completing)|once\s+done|sequentially|in\s+order\s+and\s+then|followed\s+by)\b",
    re.IGNORECASE | re.DOTALL,
)
_PARALLEL_SEPARABLE_RE = re.compile(
    r"\b(compare|comparison|versus|vs\.?|side[- ]by[- ]side|pros\s+and\s+cons|simultaneously|in\s+parallel|independently|multiple\s+(?:sources|sites|pages|files|angles))\b",
    re.IGNORECASE,
)
_SIMPLE_QA_RE = re.compile(
    r"^(?:what|who|when|where|why|how|define|explain|convert|calculate|translate|summarize|list|name|is|are|can|does)\b",
    re.IGNORECASE,
)
_CODING_RE = re.compile(
    r"\b(build|implement|debug|refactor|source\s+code|codebase|coding|script|program|webapp|website|html|css|typescript|javascript|python|rust|sql|unit\s*tests?)\b|\b(?:write|create|fix)\s+(?:a\s+|an\s+|the\s+)?(?:function|class|component|module|script|program|api|app|website|webapp|test|code)\b",
    re.IGNORECASE,
)
_TOOL_RE = re.compile(
    r"\b(browser|navigate|click|scrape|crawl|screenshot|extract|gmail|email|gdrive|google\s*drive|gdocs|gsheets|calendar|github|sqlite|terminal|shell|command|read_file|write_file|search_files|mcp|"
    r"(?:search(?:\s+and)?\s+)?(?:play|open|watch|find|look\s+up|put\s+on|stream|load)\s+(?:a\s+|an\s+|the\s+|some\s+)?(?:[\w'&.-]+\s+){0,4}(?:song|music|track|video|clip|audio|podcast|playlist|youtube|spotify|vimeo|mp3|mp4|wav|webm|flac|file)|"
    r"listen\s+to\b|watch\s+(?:[\w'&.-]+\s+){0,4}(?:video|clip|youtube)|"
    r"on\s+(?:youtube|spotify|netflix|soundcloud|twitch|vimeo|dailymotion|bilibili)|"
    r"pause\s+(?:music|song|video|playback|media)|resume\s+(?:music|song|video|playback|media)|"
    r"(?:next|previous)\s+(?:song|track)|mute\s+(?:audio|volume|media)|unmute|"
    r"open\s+.+\s+in\s+(?:the\s+)?browser)\b",
    re.IGNORECASE,
)
_RESEARCH_RE = re.compile(
    r"\b(research|investigate|search|latest|news|pricing|benchmark|report|survey|compare|findings|sources)\b",
    re.IGNORECASE,
)
_PLANNING_RE = re.compile(
    r"\b(plan|roadmap|architecture|design\s+doc|schedule|strategy|milestone|workflow|checklist)\b",
    re.IGNORECASE,
)
_DATA_ANALYSIS_RE = re.compile(
    r"\b(analyze|analysis|dataset|csv|parquet|metrics|statistics|correlation|chart|spreadsheet|sql\s+query|audit)\b",
    re.IGNORECASE,
)
_CREATIVE_RE = re.compile(
    r"\b(story|poem|essay|tagline|slogan|creative|draft\s+a\s+blog|write\s+an\s+article)\b",
    re.IGNORECASE,
)
_VAGUE_SHORT_RE = re.compile(
    r"^(?:help|fix(?:\s+(?:it|this|the\s+thing))?|do\s+(?:it|this|everything)|handle\s+(?:this|everything)|check\s+stuff|make\s+it\s+better|run\s+task)[\s.!?]*$",
    re.IGNORECASE,
)

# Valid calibrated thresholds table; only defaults labeled heuristic until fit on held-out data.
DEFAULT_CALIBRATION = {
    "source": "heuristic_baseline",
    "task_category": 0.58,
    "task_complexity": 0.50,
    "noul_decision": 0.58,
    "human_review": 0.35,  # conservative: lower threshold escalates potential risk earlier
}


def calibrate_decision_thresholds(
    validation_samples: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Fit and evaluate confidence thresholds on held-out validation samples.

    Each sample expects: `{"confidence": float, "correct": bool}` (plus optional `"decision_type"`).
    Returns ECE, Brier score, and selected thresholds maximizing accuracy without lowering coverage
    below 0.5 (never run on the final test set).
    """
    valid = [
        s
        for s in validation_samples
        if isinstance(s.get("confidence"), (int, float)) and isinstance(s.get("correct"), bool)
    ]
    if not valid:
        return {
            "calibrated": False,
            "sample_count": 0,
            "brier_score": None,
            "ece": None,
            "thresholds": dict(DEFAULT_CALIBRATION),
        }

    n = len(valid)
    brier = round(
        sum((float(s["confidence"]) - (1.0 if s["correct"] else 0.0)) ** 2 for s in valid) / n,
        4,
    )
    # 5-bin Expected Calibration Error
    ece = 0.0
    for b in range(5):
        lo, hi = b * 0.2, (b + 1) * 0.2 + (1e-9 if b == 4 else 0.0)
        bucket = [s for s in valid if lo <= float(s["confidence"]) < hi]
        if bucket:
            avg_conf = sum(float(s["confidence"]) for s in bucket) / len(bucket)
            avg_acc = sum(1.0 for s in bucket if s["correct"]) / len(bucket)
            ece += (len(bucket) / n) * abs(avg_acc - avg_conf)
    ece = round(ece, 4)

    best_thresh = DEFAULT_CALIBRATION["task_category"]
    best_score = -1.0
    for cand in (0.22, 0.25, 0.28, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.58, 0.65, 0.70, 0.75, 0.80):
        accepted = [s for s in valid if float(s["confidence"]) >= cand]
        coverage = len(accepted) / n
        if coverage < 0.5:
            continue
        acc = sum(1.0 for s in accepted if s["correct"]) / len(accepted)
        # Prefer accuracy while rewarding useful coverage
        utility = acc * 0.8 + coverage * 0.2
        if utility > best_score:
            best_score = utility
            best_thresh = cand

    return {
        "calibrated": True,
        "source": "held_out_validation",
        "sample_count": n,
        "brier_score": brier,
        "ece": ece,
        "thresholds": {
            **DEFAULT_CALIBRATION,
            "source": "held_out_validation",
            "task_category": best_thresh,
        },
    }


DEFAULT_CALIBRATION_PATH = Path(__file__).resolve().parent / ".typed_decision_calibration.json"


def load_calibration_profile(path: Optional[Path] = None) -> dict[str, Any]:
    """Load persisted LAYA/decision calibration thresholds if present cleanly."""
    target = Path(os.environ.get("PRISM_DECISION_CALIBRATION_PATH") or str(path or DEFAULT_CALIBRATION_PATH))
    if not target.is_file():
        return {"calibrated": False, "source": "heuristic_baseline", "thresholds": dict(DEFAULT_CALIBRATION)}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("thresholds"), dict):
            return data
    except Exception:
        pass
    return {"calibrated": False, "source": "heuristic_baseline", "thresholds": dict(DEFAULT_CALIBRATION)}


def save_calibration_profile(profile: dict[str, Any], path: Optional[Path] = None) -> Path:
    target = Path(os.environ.get("PRISM_DECISION_CALIBRATION_PATH") or str(path or DEFAULT_CALIBRATION_PATH))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return target


def prepare_decision_input(
    objective: str,
    chat_history: Optional[list[dict[str, Any]]] = None,
    *,
    max_input_chars: int = 2000,
) -> dict[str, Any]:
    """
    Build a concise decision input keeping full conversation context separate.
    Explicitly flags `truncated=True` if the objective alone exceeds `max_input_chars`.
    """
    obj = (objective or "").strip()
    total_chars = len(obj)
    truncated = total_chars > max_input_chars
    if truncated:
        head_len = max(100, int(max_input_chars * 0.7))
        tail_len = max(40, max_input_chars - head_len - 16)
        summary = f"{obj[:head_len]}\n...[TRUNCATED]...\n{obj[-tail_len:]}"
    else:
        summary = obj

    # Add up to 1 concise prior turn hint only when objective is very short/follow-up
    if not truncated and chat_history and len(obj.split()) <= 8:
        last_user = ""
        for item in reversed(chat_history):
            if isinstance(item, dict) and item.get("role") == "user" and item.get("content"):
                last_user = str(item["content"]).strip()
                break
        if last_user and len(summary) + len(last_user) + 24 <= max_input_chars:
            summary = f"{summary}\nPrior context: {last_user[:300]}"

    return {
        "text": summary,
        "input_chars": total_chars,
        "truncated": truncated,
    }


def resolve_worker_count(
    *,
    task_category: TaskCategory,
    task_complexity: int,
    requires_parallelization: bool,
    requires_specialist: bool,
    requested_max_agents: int,
    worker_mode: str,
    objective: str,
) -> tuple[int, int]:
    """
    Deterministic policy translating typed decisions into `(recommended_workers, actual_workers)`.
    Never overrides explicit manual worker counts or global upper limits `[1, max_limit]`.
    """
    max_limit = max(1, min(4, int(requested_max_agents or 4)))
    urls = _URL_RE.findall(objective or "")
    has_compare = bool(re.search(r"\b(compare|comparison|versus|vs\.?|difference)\b", objective or "", re.IGNORECASE))
    clauses = [c.strip() for c in re.split(r"[;\n]+|\band\s+(?:also|then)\b", objective or "") if c.strip()]

    if task_category in {"simple_question", "creative_task"} and task_complexity <= 1 and not requires_parallelization:
        recommended = 1
    elif not requires_parallelization and task_complexity <= 2:
        recommended = 2 if (task_category == "coding" and requires_specialist) else 1
    elif task_category == "coding":
        if task_complexity >= 4 or (requires_parallelization and requires_specialist):
            recommended = 4
        elif task_complexity >= 3 or requires_specialist:
            recommended = 3
        elif task_complexity >= 2:
            recommended = 2
        else:
            recommended = 1
    elif requires_parallelization:
        if has_compare or len(urls) >= 3 or (task_complexity >= 4 and requires_specialist):
            recommended = 4
        elif len(urls) >= 2 or len(clauses) >= 3 or task_complexity >= 3:
            recommended = 3
        else:
            recommended = 2
    elif task_complexity >= 3 and requires_specialist:
        recommended = 2
    else:
        recommended = 1

    recommended = max(1, min(4, recommended))

    mode_norm = (worker_mode or "manual").strip().lower()
    if mode_norm != "auto":
        # Preserve explicit user override cleanly
        return recommended, max_limit

    actual = max(1, min(max_limit, recommended))
    return recommended, actual


def classify_execution_failure(
    error_text: str,
    *,
    remaining_retries: int = 1,
    provider: str = "",
) -> RetryDecision:
    """Classify runtime/tool/provider failures to prevent wasteful repeated retries."""
    rem = max(0, int(remaining_retries))
    low = (error_text or "").lower()

    if any(k in low for k in ("approval", "awaiting_approval", "rejected by operator", "rejected or timed out by the operator")):
        return RetryDecision(
            failure_class="approval_required",
            should_retry=False,
            retry_recommendation="request_human_review",
            reason="Execution requires explicit operator approval.",
            remaining_retries=rem,
        )

    if any(k in low for k in (
        "is not configured",
        "invalid api key",
        "incorrect api key",
        "authentication",
        "unauthorized",
        "401",
        "403",
        "404",
        "410",
        "unsupported provider",
        "unsupported parameter",
        "invalid_request_error",
        "model not found",
        "does not support tools",
    )):
        return RetryDecision(
            failure_class="invalid_model_request",
            should_retry=False,
            retry_recommendation="escalate_router" if "404" in low or "410" in low else "no_retry",
            reason="Non-retryable credential, parameter, or model capability error.",
            remaining_retries=rem,
        )

    if any(k in low for k in ("rate_limit", "429", "tokens per minute", "too many requests", "quota")):
        return RetryDecision(
            failure_class="rate_limit",
            should_retry=rem > 0,
            retry_recommendation="retry_same_config" if rem > 0 else "escalate_router",
            reason="Provider rate limit encountered.",
            remaining_retries=rem,
        )

    if any(k in low for k in ("timed out", "timeout", "connection error", "connecterror", "502", "503", "504", "temporarily unavailable")):
        return RetryDecision(
            failure_class="transient_network",
            should_retry=rem > 0,
            retry_recommendation="retry_same_config" if rem > 0 else "no_retry",
            reason="Transient network or upstream availability error.",
            remaining_retries=rem,
        )

    if any(k in low for k in ("did not emit valid tool calls", "hallucination", "tool_use_failed", "malformed tool call", "unclosed code fence")):
        return RetryDecision(
            failure_class="invalid_response",
            should_retry=rem > 0,
            retry_recommendation="retry_corrected_plan" if rem > 0 else "no_retry",
            reason="Model response failed tool-call or format validation.",
            remaining_retries=rem,
        )

    if any(k in low for k in ("tool", "exit code: 1", "traceback", "syntaxerror", "blocked_by_captcha")):
        return RetryDecision(
            failure_class="tool_execution_failure",
            should_retry=rem > 0,
            retry_recommendation="retry_corrected_plan" if rem > 0 else "no_retry",
            reason="Tool execution returned a recoverable runtime/syntax failure.",
            remaining_retries=rem,
        )

    return RetryDecision(
        failure_class="non_recoverable",
        should_retry=False,
        retry_recommendation="no_retry",
        reason="Error pattern does not indicate safe automatic retry benefit.",
        remaining_retries=rem,
    )


class DecisionEngine:
    """Thread-safe staged typed decision engine with caching & observability."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._stats: dict[str, Any] = {
            "total_decisions": 0,
            "deterministic_count": 0,
            "lightweight_model_count": 0,
            "laya_count": 0,
            "router_fallback_count": 0,
            "human_review_count": 0,
            "abstention_count": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "avg_latency_ms": 0.0,
        }

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._stats)

    def _record_stats(self, decision: TypedExecutionDecision) -> None:
        with self._lock:
            n = self._stats["total_decisions"] + 1
            self._stats["total_decisions"] = n
            prev_avg = float(self._stats["avg_latency_ms"] or 0.0)
            self._stats["avg_latency_ms"] = round(
                ((prev_avg * (n - 1)) + decision.decision_latency_ms) / n,
                3,
            )
            if decision.cache_hit:
                self._stats["cache_hits"] += 1
            else:
                self._stats["cache_misses"] += 1
            if decision.abstained:
                self._stats["abstention_count"] += 1
            if decision.decision_path == "deterministic":
                self._stats["deterministic_count"] += 1
            elif decision.decision_path == "lightweight_model":
                self._stats["lightweight_model_count"] += 1
            elif decision.decision_path == "laya":
                self._stats["laya_count"] += 1
            elif decision.decision_path == "router_fallback":
                self._stats["router_fallback_count"] += 1
            elif decision.decision_path == "human_review":
                self._stats["human_review_count"] += 1

    def _deterministic_stage(
        self,
        text: str,
        *,
        safety_required: bool,
        safety_reason: Optional[str],
    ) -> Optional[dict[str, Any]]:
        """
        Resolve unambiguous requests deterministically without external inference.
        Returns `None` (uncertain) whenever intent/decomposition is ambiguous or borderline.
        """
        stripped = (text or "").strip()
        if not stripped or len(stripped) < 4 or _VAGUE_SHORT_RE.match(stripped):
            return None

        low = stripped.lower()
        words = len(low.split())
        urls = _URL_RE.findall(stripped)
        has_coding = bool(_CODING_RE.search(low))
        is_media_task = is_media_request_objective(stripped)
        has_tool = bool(_TOOL_RE.search(low) or urls or is_media_task)
        has_research = bool(_RESEARCH_RE.search(low))
        has_planning = bool(_PLANNING_RE.search(low))
        has_data = bool(_DATA_ANALYSIS_RE.search(low))
        has_creative = bool(_CREATIVE_RE.search(low))
        is_sequential = bool(_SEQUENTIAL_RE.search(low))
        has_parallel_cue = bool(_PARALLEL_SEPARABLE_RE.search(low) or len(urls) >= 2)
        clauses = [c.strip() for c in re.split(r"[;\n]+|\bthen\b", stripped) if len(c.strip()) > 3]

        # 1. Clear direct question / explanation (no tools, no coding, no sequential/parallel steps)
        if (
            not safety_required
            and not has_coding
            and not has_tool
            and not has_research
            and not has_planning
            and not has_data
            and not has_parallel_cue
            and not is_sequential
            and words <= 28
            and len(clauses) <= 1
            and (_SIMPLE_QA_RE.match(low) or stripped.endswith("?"))
        ):
            return {
                "task_category": "simple_question",
                "task_complexity": 0 if words <= 12 else 1,
                "requires_parallelization": False,
                "requires_decomposition": False,
                "requires_specialist": False,
                "requires_human_review": False,
                "retry_recommendation": "no_retry",
                "needs_browser": False,
                "needs_tools": False,
                "skip_planning_overhead": True,
                "tab_mode_hint": "same_tab",
                "confidence": 0.92,
                "reasons": ["Direct single-turn question without tool/code/parallel signals."],
            }

        # 2. Clear creative writing without tools or external research
        if (
            not safety_required
            and has_creative
            and not has_coding
            and not has_tool
            and not has_research
            and not has_parallel_cue
            and words <= 45
        ):
            return {
                "task_category": "creative_task",
                "task_complexity": 1,
                "requires_parallelization": False,
                "requires_decomposition": False,
                "requires_specialist": False,
                "requires_human_review": False,
                "retry_recommendation": "no_retry",
                "needs_browser": False,
                "needs_tools": False,
                "skip_planning_overhead": True,
                "tab_mode_hint": "same_tab",
                "confidence": 0.88,
                "reasons": ["Standalone text generation task without external tools."],
            }

        # 3. Coding / Code Workspace tasks
        if has_coding and not has_creative:
            full_project = bool(
                re.search(
                    r"\b(website|web\s*app|webapp|landing\s*page|dashboard|portfolio|full[- ]?stack|multi[- ]?page|game|with\s+(?:unit\s+)?tests)\b",
                    low,
                )
            )
            multi_part_code = full_project or len(clauses) >= 2 or words >= 24
            if is_sequential and not full_project:
                return {
                    "task_category": "coding",
                    "task_complexity": 2,
                    "requires_parallelization": False,
                    "requires_decomposition": True,
                    "requires_specialist": True,
                    "requires_human_review": safety_required,
                    "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                    "needs_browser": False,
                    "needs_tools": True,
                    "skip_planning_overhead": False,
                    "tab_mode_hint": "code_workspace",
                    "confidence": 0.86,
                    "reasons": ["Sequential coding task executed cleanly without unnecessary parallel workers."],
                }
            if full_project or (words <= 14 and not has_parallel_cue):
                complexity = 4 if full_project else (1 if words <= 9 else 2)
                return {
                    "task_category": "coding",
                    "task_complexity": complexity,
                    "requires_parallelization": bool(full_project or multi_part_code),
                    "requires_decomposition": bool(full_project or multi_part_code),
                    "requires_specialist": bool(complexity >= 2),
                    "requires_human_review": safety_required,
                    "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                    "needs_browser": False,
                    "needs_tools": True,
                    "skip_planning_overhead": False,
                    "tab_mode_hint": "code_workspace",
                    "confidence": 0.85,
                    "reasons": [
                        "Full project requires Architect/Builder/Tester stages."
                        if full_project
                        else "Focused single-unit coding task."
                    ],
                }

        # 3b. Single-worker media / video / audio search & playback requests
        if is_media_task and not has_coding and not has_parallel_cue:
            return {
                "task_category": "tool_operation",
                "task_complexity": 1,
                "requires_parallelization": False,
                "requires_decomposition": False,
                "requires_specialist": False,
                "requires_human_review": safety_required,
                "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                "needs_browser": True,
                "needs_tools": True,
                "skip_planning_overhead": False,
                "tab_mode_hint": "same_tab",
                "confidence": 0.90,
                "reasons": ["Media search/playback task handled cleanly by a single browser+media worker."],
            }

        # 4. Clear comparative / multi-URL research
        if (has_research or has_parallel_cue) and (len(urls) >= 2 or re.search(r"\b(compare|versus|vs\.?)\b", low)):
            return {
                "task_category": "research",
                "task_complexity": 3 if len(urls) < 3 else 4,
                "requires_parallelization": True,
                "requires_decomposition": True,
                "requires_specialist": True,
                "requires_human_review": safety_required,
                "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                "needs_browser": True,
                "needs_tools": True,
                "skip_planning_overhead": False,
                "tab_mode_hint": "separate_tabs",
                "confidence": 0.89,
                "reasons": ["Comparative or multi-URL research has genuinely separable parallel targets."],
            }

        # 5. Clear single-target sequential / multi-step tool operation
        if is_sequential and (has_tool or len(clauses) >= 2):
            return {
                "task_category": "multi_step_execution",
                "task_complexity": 2,
                "requires_parallelization": False,
                "requires_decomposition": True,
                "requires_specialist": True,
                "requires_human_review": safety_required,
                "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                "needs_browser": bool(urls or "browser" in low or "website" in low),
                "needs_tools": True,
                "skip_planning_overhead": False,
                "tab_mode_hint": "same_tab",
                "confidence": 0.82,
                "reasons": ["Sequential dependency cues suppress false parallelization."],
            }

        # 6. Clear data analysis or planning
        if has_data and not has_parallel_cue and len(clauses) <= 2:
            return {
                "task_category": "data_analysis",
                "task_complexity": 2 if has_tool else 1,
                "requires_parallelization": False,
                "requires_decomposition": len(clauses) >= 2 or has_tool,
                "requires_specialist": has_tool,
                "requires_human_review": safety_required,
                "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                "needs_browser": False,
                "needs_tools": has_tool,
                "skip_planning_overhead": not has_tool,
                "tab_mode_hint": "same_tab",
                "confidence": 0.78,
                "reasons": ["Data analysis request with bounded scope."],
            }

        if has_planning and not has_tool and not has_coding:
            return {
                "task_category": "planning",
                "task_complexity": 2 if len(clauses) >= 2 or words >= 20 else 1,
                "requires_parallelization": False,
                "requires_decomposition": True,
                "requires_specialist": False,
                "requires_human_review": safety_required,
                "retry_recommendation": "request_human_review" if safety_required else "no_retry",
                "needs_browser": False,
                "needs_tools": False,
                "skip_planning_overhead": True,
                "tab_mode_hint": "same_tab",
                "confidence": 0.80,
                "reasons": ["Standalone planning task needing single-worker structured synthesis."],
            }

        if has_tool and len(urls) == 1 and not has_parallel_cue and not is_sequential:
            return {
                "task_category": "tool_operation",
                "task_complexity": 2,
                "requires_parallelization": bool(words >= 12),
                "requires_decomposition": True,
                "requires_specialist": True,
                "requires_human_review": safety_required,
                "retry_recommendation": "request_human_review" if safety_required else "retry_corrected_plan",
                "needs_browser": True,
                "needs_tools": True,
                "skip_planning_overhead": False,
                "tab_mode_hint": "separate_tabs" if words >= 12 else "same_tab",
                "confidence": 0.78,
                "reasons": ["Single-URL tool/browser extraction task."],
            }

        if safety_required:
            return {
                "task_category": "tool_operation",
                "task_complexity": 2,
                "requires_parallelization": False,
                "requires_decomposition": True,
                "requires_specialist": True,
                "requires_human_review": True,
                "retry_recommendation": "request_human_review",
                "needs_browser": bool(urls),
                "needs_tools": True,
                "skip_planning_overhead": False,
                "tab_mode_hint": "same_tab",
                "confidence": 0.95,
                "reasons": [f"Deterministic safety gate triggered: {safety_reason or 'high-risk request'}"],
            }

        # Uncertain / borderline / mixed multi-domain -> escalate to Stage B (optional LAYA) or Stage C (existing router)
        return None

    def _project_laya_result(
        self,
        laya_payload: dict[str, Any],
        *,
        config: DecisionEngineConfig,
        safety_required: bool,
    ) -> tuple[bool, Optional[dict[str, Any]], str]:
        """Validate LAYA typed answers (`choice`, `score`, `noul`, `answer_confidence`) and check abstention."""
        raw = laya_payload.get("raw") or {}
        answers = raw.get("answers") or {}

        cat_ans = answers.get("task_category") or {}
        comp_ans = answers.get("task_complexity") or {}
        par_ans = answers.get("requires_parallelization") or {}
        dec_ans = answers.get("requires_decomposition") or {}
        spec_ans = answers.get("requires_specialist") or {}
        rev_ans = answers.get("requires_human_review") or {}
        ret_ans = answers.get("retry_recommendation") or {}

        task_category = cat_ans.get("choice")
        if task_category == "uncertain":
            return False, None, "LAYA selected 'uncertain' category; abstaining to router fallback."

        cat_conf = cat_ans.get("answer_confidence")
        if not isinstance(cat_conf, (int, float)) or not (0.0 <= float(cat_conf) <= 1.0):
            return False, None, "LAYA omitted valid answer_confidence for task_category."
        if cat_ans.get("low_confidence") or float(cat_conf) < config.min_confidence:
            return False, None, (
                f"LAYA task_category answer_confidence={float(cat_conf):.2f} below threshold {config.min_confidence:.2f}."
            )

        # Parse complexity score cleanly from score string/value
        comp_raw = comp_ans.get("score") if comp_ans.get("score") is not None else comp_ans.get("choice")
        try:
            task_complexity = int(round(float(comp_raw)))
        except (TypeError, ValueError):
            return False, None, f"Invalid LAYA score output for task_complexity: {comp_raw!r}"

        def _parse_noul(entry: dict[str, Any], *, thresh: float = 0.5) -> Optional[tuple[bool, float]]:
            prob = entry.get("noul")
            if not isinstance(prob, (int, float)) or not (0.0 <= float(prob) <= 1.0):
                return None
            p_true = float(prob)
            return (p_true >= thresh), p_true

        par_parsed = _parse_noul(par_ans)
        dec_parsed = _parse_noul(dec_ans)
        spec_parsed = _parse_noul(spec_ans)
        rev_parsed = _parse_noul(rev_ans, thresh=config.human_review_threshold)
        if not all([par_parsed, dec_parsed, spec_parsed, rev_parsed]):
            return False, None, "Missing or out-of-range `noul` probability from LAYA."

        # Check margin uncertainty around 0.5 for parallelization if confidence isn't high
        par_flag, par_p = par_parsed  # type: ignore[misc]
        dec_flag, _ = dec_parsed  # type: ignore[misc]
        spec_flag, _ = spec_parsed  # type: ignore[misc]
        rev_flag, _ = rev_parsed  # type: ignore[misc]

        if abs(par_p - 0.5) < 0.08:
            # Uncertain parallelization -> conservatively avoid false parallelization
            par_flag = False

        retry_choice = ret_ans.get("choice") or "no_retry"
        needs_tools = task_category in {"coding", "tool_operation", "multi_step_execution", "research"}
        needs_browser = task_category == "research"

        return True, {
            "task_category": task_category,
            "task_complexity": max(0, min(4, task_complexity)),
            "requires_parallelization": par_flag,
            "requires_decomposition": dec_flag,
            "requires_specialist": spec_flag,
            "requires_human_review": bool(safety_required or rev_flag),
            "retry_recommendation": retry_choice,
            "confidence": round(float(cat_conf), 4),
            "needs_tools": needs_tools,
            "needs_browser": needs_browser,
            "skip_planning_overhead": bool(task_category in {"simple_question", "creative_task", "planning"} and not needs_tools),
            "tab_mode_hint": "code_workspace" if task_category == "coding" else ("separate_tabs" if par_flag else "same_tab"),
            "reasons": [f"Typed decision inferred via local LAYA checkpoint (answer_confidence={float(cat_conf):.2f})."],
        }, ""

    def decide(
        self,
        objective: str,
        *,
        worker_mode: str = "manual",
        requested_max_agents: int = 4,
        human_in_loop: bool = False,
        chat_history: Optional[list[dict[str, Any]]] = None,
        config: Optional[DecisionEngineConfig] = None,
        safety_fn=None,
        router_fallback_fn=None,
    ) -> TypedExecutionDecision:
        """
        Execute staged decision pipeline and return a strictly validated `TypedExecutionDecision`.
        """
        cfg = config or DecisionEngineConfig()
        t0 = time.perf_counter()
        was_tracing = tracemalloc.is_tracing()
        if not was_tracing:
            tracemalloc.start()

        try:
            prep = prepare_decision_input(objective, chat_history, max_input_chars=cfg.max_input_chars)
            norm_text = " ".join(prep["text"].strip().lower().split())

            # 1. Authoritative Safety Check (NEVER bypassed by cache, disable flag, or LAYA)
            if safety_fn is not None:
                safety_req, _, safety_reason = safety_fn(objective)
            else:
                safety_req, safety_reason = False, None

            laya_status = get_laya_adapter().get_status(
                laya_enabled=cfg.laya_enabled,
                checkpoint_path=cfg.laya_checkpoint_path,
            )["status"]

            if not cfg.enabled:
                rec_w, act_w = resolve_worker_count(
                    task_category="uncertain",
                    task_complexity=3,
                    requires_parallelization=requested_max_agents > 1,
                    requires_specialist=requested_max_agents >= 3,
                    requested_max_agents=requested_max_agents,
                    worker_mode=worker_mode,
                    objective=objective,
                )
                decision = TypedExecutionDecision(
                    task_category="uncertain",
                    task_complexity=3 if requested_max_agents >= 3 else 1,
                    requires_parallelization=act_w > 1,
                    requires_decomposition=act_w > 1,
                    requires_specialist=act_w >= 3,
                    requires_human_review=bool(human_in_loop or safety_req),
                    retry_recommendation="request_human_review" if (human_in_loop or safety_req) else "escalate_router",
                    decision_path="disabled",
                    confidence=None,
                    confidence_kind="uncertain_fallback",
                    uncertain=True,
                    abstained=False,
                    fallback_occurred=True,
                    human_review_reason=safety_reason,
                    recommended_workers=rec_w,
                    actual_workers=act_w,
                    worker_mode_respected=(worker_mode or "manual").lower(),
                    needs_browser=act_w > 1,
                    needs_tools=True,
                    skip_planning_overhead=False,
                    tab_mode_hint="separate_tabs" if act_w >= 2 else "same_tab",
                    input_chars=prep["input_chars"],
                    truncated=prep["truncated"],
                    decision_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    laya_status=laya_status,
                    reasons=["Typed decision engine disabled; preserving baseline orchestrator defaults."],
                )
                self._record_stats(decision)
                return decision

            # Cache check (keyed by text + schema + checkpoint + worker config)
            cache_key = hashlib.sha256(
                json.dumps(
                    {
                        "text": norm_text,
                        "schema": DECISION_SCHEMA_VERSION,
                        "worker_mode": (worker_mode or "manual").lower(),
                        "max_agents": int(requested_max_agents or 4),
                        "human_in_loop": bool(human_in_loop),
                        "laya": bool(cfg.laya_enabled),
                        "ckpt": cfg.laya_checkpoint_path or "",
                        "min_conf": cfg.min_confidence,
                    },
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()

            if cfg.cache_enabled and cfg.cache_max_entries > 0:
                with self._lock:
                    cached = self._cache.get(cache_key)
                    if cached is not None:
                        self._cache.move_to_end(cache_key)
                        hit_dict = dict(cached)
                        hit_dict["cache_hit"] = True
                        hit_dict["decision_latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
                        if safety_req or human_in_loop:
                            hit_dict["requires_human_review"] = True
                        dec = TypedExecutionDecision.model_validate(hit_dict)
                        self._record_stats(dec)
                        return dec

            selected_payload: Optional[dict[str, Any]] = None
            decision_path: DecisionPath = "deterministic"
            confidence_kind: ConfidenceKind = "deterministic_rule"
            abstention_reason: Optional[str] = None
            abstained = False
            fallback_occurred = False
            uncertain = False

            # Stage A: Deterministic layer (unless truncated input requires full router)
            if prep["truncated"]:
                uncertain = True
                abstention_reason = (
                    f"Input length ({prep['input_chars']} chars) exceeded max_input_chars ({cfg.max_input_chars}); "
                    "abstaining to router with full context."
                )
            else:
                selected_payload = self._deterministic_stage(
                    prep["text"],
                    safety_required=safety_req,
                    safety_reason=safety_reason,
                )

            # Stage B: Optional LAYA Backend (only if Stage A uncertain & LAYA enabled)
            if selected_payload is None and cfg.laya_enabled:
                from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

                cal_profile = load_calibration_profile()
                effective_cfg = cfg
                if (
                    abs(cfg.min_confidence - DEFAULT_CALIBRATION["task_category"]) < 1e-6
                    and cal_profile.get("calibrated")
                    and isinstance((cal_profile.get("thresholds") or {}).get("task_category"), (int, float))
                ):
                    effective_cfg = cfg.model_copy(
                        update={"min_confidence": float(cal_profile["thresholds"]["task_category"])}
                    )

                try:
                    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="laya-dec") as pool:
                        fut = pool.submit(
                            get_laya_adapter().predict_schema,
                            prep["text"],
                            laya_enabled=effective_cfg.laya_enabled,
                            checkpoint_path=effective_cfg.laya_checkpoint_path,
                            cpu_threads=effective_cfg.cpu_threads,
                            min_confidence=effective_cfg.min_confidence,
                        )
                        laya_res = fut.result(timeout=max(0.05, effective_cfg.timeout_ms / 1000.0))
                    ok, projected, abst_msg = self._project_laya_result(
                        laya_res,
                        config=effective_cfg,
                        safety_required=safety_req,
                    )
                    if ok and projected is not None:
                        selected_payload = projected
                        decision_path = "laya"
                        confidence_kind = "laya_answer_confidence"
                    else:
                        abstained = True
                        uncertain = True
                        abstention_reason = abst_msg
                except FuturesTimeoutError:
                    abstained = True
                    uncertain = True
                    abstention_reason = f"LAYA decision timed out after {cfg.timeout_ms} ms; abstaining to router."
                except Exception as exc:
                    abstained = True
                    uncertain = True
                    abstention_reason = str(exc)
                    laya_status = get_laya_adapter().get_status(
                        laya_enabled=cfg.laya_enabled,
                        checkpoint_path=cfg.laya_checkpoint_path,
                    )["status"]

            # Stage B1: Bundled Distilled Pure-NumPy Classifier (only if Stage A uncertain and explicit LAYA did not run)
            if selected_payload is None and not prep["truncated"] and not cfg.laya_enabled:
                ok_dist, dist_payload, dist_reason = get_distilled_classifier().predict(
                    prep["text"],
                    human_review_threshold=cfg.human_review_threshold,
                    safety_required=safety_req,
                )
                if ok_dist and dist_payload is not None:
                    selected_payload = dist_payload
                    decision_path = "lightweight_model"
                    confidence_kind = "distilled_proba"
                elif dist_reason:
                    abstained = True
                    uncertain = True
                    abstention_reason = dist_reason

            # Stage C: Existing PrismSpace Router fallback when uncertain or Stage B/B1 abstained
            if selected_payload is None:
                fallback_occurred = True
                uncertain = True
                decision_path = "router_fallback"
                confidence_kind = "uncertain_fallback"
                if not abstention_reason:
                    abstention_reason = "Ambiguous prompt escalated to PrismSpace router."
                if router_fallback_fn is not None:
                    rb = router_fallback_fn(objective)
                else:
                    rb = {
                        "task_category": "multi_step_execution",
                        "task_complexity": 2,
                        "requires_parallelization": True,
                        "requires_decomposition": True,
                        "requires_specialist": False,
                        "confidence": None,
                        "needs_browser": True,
                        "needs_tools": True,
                        "tab_mode_hint": "separate_tabs",
                        "reasons": [abstention_reason],
                    }
                selected_payload = rb
                if rb.get("confidence_kind") == "sklearn_proba":
                    confidence_kind = "sklearn_proba"

            # Authoritative human-review override
            final_human_review = bool(
                human_in_loop or safety_req or selected_payload.get("requires_human_review")
            )
            if final_human_review and decision_path not in {"router_fallback"}:
                if safety_req:
                    decision_path = "human_review"

            rec_w, act_w = resolve_worker_count(
                task_category=selected_payload["task_category"],
                task_complexity=int(selected_payload["task_complexity"]),
                requires_parallelization=bool(selected_payload["requires_parallelization"]),
                requires_specialist=bool(selected_payload["requires_specialist"]),
                requested_max_agents=requested_max_agents,
                worker_mode=worker_mode,
                objective=objective,
            )

            _, peak_bytes = tracemalloc.get_traced_memory()
            peak_kb = round(peak_bytes / 1024.0, 2) if peak_bytes else None

            candidate_dict = {
                "schema_version": DECISION_SCHEMA_VERSION,
                "task_category": selected_payload["task_category"],
                "task_complexity": int(selected_payload["task_complexity"]),
                "requires_parallelization": bool(selected_payload["requires_parallelization"]),
                "requires_decomposition": bool(selected_payload["requires_decomposition"]),
                "requires_specialist": bool(selected_payload["requires_specialist"]),
                "requires_human_review": final_human_review,
                "retry_recommendation": (
                    "request_human_review"
                    if final_human_review
                    else selected_payload.get("retry_recommendation", "no_retry")
                ),
                "decision_path": decision_path,
                "confidence": selected_payload.get("confidence"),
                "confidence_kind": confidence_kind,
                "confidence_calibrated": bool(
                    (decision_path == "laya" and load_calibration_profile().get("calibrated"))
                    or (
                        decision_path == "lightweight_model"
                        and bool(selected_payload.get("confidence_calibrated"))
                    )
                ),
                "uncertain": uncertain,
                "abstained": abstained,
                "fallback_occurred": fallback_occurred,
                "abstention_reason": abstention_reason,
                "human_review_reason": safety_reason or (
                    "Operator enabled approval gate." if human_in_loop else None
                ),
                "recommended_workers": rec_w,
                "actual_workers": act_w,
                "worker_mode_respected": (worker_mode or "manual").lower(),
                "needs_browser": bool(selected_payload.get("needs_browser", False)),
                "needs_tools": bool(selected_payload.get("needs_tools", False)),
                "skip_planning_overhead": bool(selected_payload.get("skip_planning_overhead", False)),
                "tab_mode_hint": selected_payload.get("tab_mode_hint", "same_tab"),
                "input_chars": prep["input_chars"],
                "truncated": prep["truncated"],
                "decision_latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "peak_memory_kb": peak_kb,
                "cache_hit": False,
                "laya_status": laya_status,
                "reasons": list(selected_payload.get("reasons") or []),
            }

            decision = TypedExecutionDecision.model_validate(candidate_dict)

            if cfg.cache_enabled and cfg.cache_max_entries > 0 and not decision.fallback_occurred:
                with self._lock:
                    self._cache[cache_key] = decision.model_dump()
                    while len(self._cache) > cfg.cache_max_entries:
                        self._cache.popitem(last=False)

            self._record_stats(decision)
            return decision
        except ValidationError as val_exc:
            # Strict contract: malformed decisions never reach the orchestrator
            rec_w, act_w = resolve_worker_count(
                task_category="uncertain",
                task_complexity=2,
                requires_parallelization=requested_max_agents > 1,
                requires_specialist=False,
                requested_max_agents=requested_max_agents,
                worker_mode=worker_mode,
                objective=objective,
            )
            fallback_dec = TypedExecutionDecision(
                task_category="uncertain",
                task_complexity=2,
                requires_parallelization=act_w > 1,
                requires_decomposition=True,
                requires_specialist=False,
                requires_human_review=bool(human_in_loop),
                retry_recommendation="escalate_router",
                decision_path="router_fallback",
                confidence=None,
                confidence_kind="uncertain_fallback",
                uncertain=True,
                abstained=True,
                fallback_occurred=True,
                abstention_reason=f"Decision validation failed cleanly: {val_exc}",
                recommended_workers=rec_w,
                actual_workers=act_w,
                worker_mode_respected=(worker_mode or "manual").lower(),
                needs_browser=True,
                needs_tools=True,
                skip_planning_overhead=False,
                tab_mode_hint="separate_tabs" if act_w >= 2 else "same_tab",
                input_chars=len((objective or "").strip()),
                truncated=False,
                decision_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                reasons=["ValidationError triggered safe fallback."],
            )
            self._record_stats(fallback_dec)
            return fallback_dec
        finally:
            if not was_tracing:
                tracemalloc.stop()


_ENGINE_SINGLETON = DecisionEngine()


def get_decision_engine() -> DecisionEngine:
    return _ENGINE_SINGLETON
