# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Optional LAYA (`laya==0.6.0`, Apache-2.0) local typed-decision backend adapter.

Reference:
  - Docs: https://nandhakishorm.github.io/laya/
  - Source: https://github.com/NandhaKishorM/laya

Design rules:
  - Disabled by default (`laya_enabled=False`) and lazy-imported only when enabled.
  - Strictly local/CPU-compatible (`LAYA_DEVICE=cpu`, `local_files_only` checkpoint checks).
  - Never automatically downloads checkpoints and never falls back to a cloud LLM.
"""

from __future__ import annotations

import importlib.util
import os
import threading
import time
import tracemalloc
from pathlib import Path
from typing import Any, Literal, Optional

LAYA_RECOMMENDED_VERSION = "0.6.0"
LAYA_LICENSE = "Apache-2.0"

LayaStatusCode = Literal[
    "not_installed",
    "installed_disabled",
    "enabled",
    "checkpoint_available",
    "checkpoint_missing",
    "loading",
    "ready",
    "inference_error",
]


def is_laya_package_installed() -> bool:
    """Check whether `laya` is importable without eagerly importing torch/transformers."""
    try:
        return importlib.util.find_spec("laya") is not None
    except Exception:
        return False


def build_laya_questions_schema() -> dict[str, dict[str, Any]]:
    """
    Build a single-pass LAYA multi-decision prompt dictionary using LAYA's native
    `choice`, `score`, and `noul` primitives (`type`, `instructions`, `criteria`).
    """
    return {
        "task_category": {
            "type": "choice",
            "instructions": "Classify the primary category of this user request for desktop agent orchestration.",
            "criteria": {
                "simple_question": "Direct factual question or concise explanation needing no tools or code edits",
                "coding": "Writing, debugging, testing, or building software inside the code workspace",
                "research": "Gathering, reading, or comparing information across web pages or sources",
                "planning": "Designing architecture, milestones, schedules, or structured execution plans",
                "multi_step_execution": "Coordinated workflow with sequential dependencies spanning multiple steps or domains",
                "tool_operation": "Operating external tools, browser actions, files, SQLite, GitHub, or workspace MCPs",
                "data_analysis": "Quantitative analysis, spreadsheets, metrics comparison, or data inspection",
                "creative_task": "Writing prose, stories, marketing copy, or creative media text",
                "uncertain": "Ambiguous, underspecified, or conflicting request that cannot be categorized reliably",
            },
        },
        "task_complexity": {
            "type": "score",
            "instructions": "Rate execution complexity on a 0-4 scale from trivial single-turn reply to coordinated multi-agent workflow.",
            "criteria": [
                "Trivial single-turn direct reply",
                "Simple lookup or focused explanation",
                "Moderate single-domain execution",
                "Complex multi-step or coding workflow",
                "Coordinated multi-agent workflow",
            ],
        },
        "requires_parallelization": {
            "type": "noul",
            "instructions": "Can this request benefit from splitting genuinely independent subtasks across multiple parallel agent workers?",
            "criteria": {
                "false": "Better handled sequentially or by a single worker",
                "true": "Contains genuinely independent subtasks that benefit from parallel workers",
            },
        },
        "requires_decomposition": {
            "type": "noul",
            "instructions": "Does this request require breaking into explicit intermediate subtasks or steps before answering?",
            "criteria": {
                "false": "Can be answered directly in a single pass",
                "true": "Requires explicit intermediate subtasks or steps before answering",
            },
        },
        "requires_specialist": {
            "type": "noul",
            "instructions": "Does this request require a specialized domain worker such as a builder, tester, MCP manager, or verifier?",
            "criteria": {
                "false": "No specialized builder, tester, or MCP worker required",
                "true": "Requires a specialized builder, verifier, or domain worker",
            },
        },
        "requires_human_review": {
            "type": "noul",
            "instructions": "Does this request involve destructive operations, external emails/writes, or system mutations needing operator approval?",
            "criteria": {
                "false": "Safe read-only or local reasoning request",
                "true": "Involves destructive mutations, external writes, or operator approval risk",
            },
        },
        "retry_recommendation": {
            "type": "choice",
            "instructions": "If an execution issue occurred or looks likely, select the safest recovery path.",
            "criteria": {
                "no_retry": "Do not retry automatically",
                "retry_same_config": "Retry once with the current configuration",
                "retry_corrected_plan": "Retry with a corrected prompt, tool call, or plan",
                "escalate_router": "Escalate decision to the standard PrismSpace router",
                "request_human_review": "Pause and ask the operator for review",
            },
        },
    }


def _checkpoint_exists_on_disk(checkpoint_path: Optional[str]) -> tuple[bool, str]:
    raw = (checkpoint_path or "").strip()
    if not raw:
        return False, "No local LAYA checkpoint path configured."
    path = Path(raw).expanduser()
    if not path.exists():
        return False, f"Configured LAYA checkpoint path does not exist: {path}"
    if path.is_file():
        return True, str(path)
    # Directory must contain weights/config rather than an empty folder
    has_files = any(
        (path / candidate).is_file()
        for candidate in ("config.json", "model.safetensors", "pytorch_model.bin")
    ) or any(path.glob("*.safetensors"))
    if not has_files:
        return False, f"Directory '{path}' does not contain local LAYA checkpoint weights/config."
    return True, str(path)


class LayaAdapter:
    """Thread-safe lazy loader and CPU inference wrapper for optional LAYA."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._router: Any = None
        self._loaded_checkpoint: Optional[str] = None
        self._loaded_threads: Optional[int] = None
        self._status: LayaStatusCode = (
            "installed_disabled" if is_laya_package_installed() else "not_installed"
        )
        self._last_error: Optional[str] = None
        self._load_ms: Optional[float] = None
        self._peak_memory_kb: Optional[float] = None

    def get_status(
        self,
        *,
        laya_enabled: bool = False,
        checkpoint_path: Optional[str] = None,
    ) -> dict[str, Any]:
        installed = is_laya_package_installed()
        ckpt_ok, ckpt_detail = _checkpoint_exists_on_disk(checkpoint_path)

        status: LayaStatusCode
        if not installed:
            status = "not_installed"
        elif not laya_enabled:
            status = "installed_disabled"
        elif self._last_error:
            status = "inference_error"
        elif self._router is not None and self._loaded_checkpoint == ckpt_detail:
            status = "ready"
        elif not ckpt_ok:
            status = "checkpoint_missing"
        elif self._status == "loading":
            status = "loading"
        else:
            status = "checkpoint_available" if ckpt_ok else "enabled"

        return {
            "installed": installed,
            "enabled": bool(laya_enabled),
            "status": status,
            "recommended_version": LAYA_RECOMMENDED_VERSION,
            "license": LAYA_LICENSE,
            "checkpoint_configured": bool((checkpoint_path or "").strip()),
            "checkpoint_available": ckpt_ok,
            "checkpoint_path": ckpt_detail if ckpt_ok else (checkpoint_path or None),
            "checkpoint_note": None if ckpt_ok else ckpt_detail,
            "load_ms": self._load_ms,
            "peak_memory_kb": self._peak_memory_kb,
            "last_error": self._last_error,
        }

    def unload(self) -> None:
        with self._lock:
            self._router = None
            self._loaded_checkpoint = None
            self._last_error = None
            self._status = "installed_disabled" if is_laya_package_installed() else "not_installed"

    def _ensure_loaded(self, checkpoint_path: str, cpu_threads: int) -> Any:
        ckpt_ok, resolved_ckpt = _checkpoint_exists_on_disk(checkpoint_path)
        if not ckpt_ok:
            raise FileNotFoundError(resolved_ckpt)

        with self._lock:
            if (
                self._router is not None
                and self._loaded_checkpoint == resolved_ckpt
                and self._loaded_threads == cpu_threads
            ):
                return self._router

            self._status = "loading"
            self._last_error = None
            os.environ["LAYA_DEVICE"] = "cpu"
            os.environ["LAYA_THREADS"] = str(max(1, int(cpu_threads)))
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"

            t0 = time.perf_counter()
            was_tracing = tracemalloc.is_tracing()
            if not was_tracing:
                tracemalloc.start()
            try:
                from laya import Router  # type: ignore

                router = Router(
                    models={"typed-decisions": resolved_ckpt},
                    device="cpu",
                    max_loaded=1,
                    default="typed-decisions",
                    preload=False,
                    vega=False,
                )
                router.load("typed-decisions")
                self._router = router
                self._loaded_checkpoint = resolved_ckpt
                self._loaded_threads = cpu_threads
                self._load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                _, peak = tracemalloc.get_traced_memory()
                self._peak_memory_kb = round(peak / 1024.0, 2)
                self._status = "ready"
                return router
            except Exception as exc:
                self._last_error = f"LAYA initialization failed: {exc}"
                self._status = "inference_error"
                raise RuntimeError(self._last_error) from exc
            finally:
                if not was_tracing:
                    tracemalloc.stop()

    def predict_schema(
        self,
        text: str,
        *,
        laya_enabled: bool,
        checkpoint_path: Optional[str],
        cpu_threads: int = 2,
        max_len: int = 512,
        min_confidence: float = 0.58,
    ) -> dict[str, Any]:
        """Run a single forward pass against a verified local LAYA checkpoint."""
        if not laya_enabled:
            raise RuntimeError("LAYA backend is disabled in configuration.")
        if not is_laya_package_installed():
            self._status = "not_installed"
            raise RuntimeError("Optional `laya` package is not installed.")
        if not checkpoint_path:
            self._status = "checkpoint_missing"
            raise FileNotFoundError("No local LAYA checkpoint path is configured.")

        router = self._ensure_loaded(checkpoint_path, cpu_threads)
        questions = build_laya_questions_schema()

        t0 = time.perf_counter()
        try:
            raw = router.predict(
                text,
                questions,
                model="typed-decisions",
                max_len=max_len,
                min_confidence=min_confidence,
            )
        except Exception as exc:
            self._last_error = f"LAYA inference failed: {exc}"
            self._status = "inference_error"
            raise RuntimeError(self._last_error) from exc

        infer_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not isinstance(raw, dict) or not isinstance(raw.get("answers"), dict):
            self._last_error = "Malformed response from LAYA router.predict()"
            self._status = "inference_error"
            raise ValueError(self._last_error)

        return {
            "raw": raw,
            "inference_ms": infer_ms,
            "load_ms": self._load_ms,
            "peak_memory_kb": self._peak_memory_kb,
            "checkpoint": self._loaded_checkpoint,
            "cpu_threads": cpu_threads,
        }


_ADAPTER_SINGLETON = LayaAdapter()


def get_laya_adapter() -> LayaAdapter:
    return _ADAPTER_SINGLETON
