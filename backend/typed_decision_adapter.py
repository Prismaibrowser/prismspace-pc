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

import asyncio
import importlib.util
import os
import re
import shutil
import tarfile
import tempfile
import threading
import time
import tracemalloc
import uuid
import zipfile
from pathlib import Path
from typing import Any, Literal, Optional

import httpx

LAYA_RECOMMENDED_VERSION = "0.6.0"
LAYA_LICENSE = "Apache-2.0"

LAYA_MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "laya-typed-decisions",
        "name": "LAYA Typed Decisions (English · Recommended)",
        "repo_id": "convaiinnovations/laya-typed-decisions",
        "hf_url": "https://huggingface.co/convaiinnovations/laya-typed-decisions",
        "size_mb": 808,
        "license": "Apache-2.0",
        "recommended": True,
        "languages": ["en"],
        "summary": "ModernBERT-large encoder specialized for choice/score/noul typed decisions.",
        "fallback_files": [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "model.safetensors",
        ],
    },
    {
        "id": "laya-multilingual",
        "name": "LAYA Multilingual (100+ Languages)",
        "repo_id": "convaiinnovations/laya-multilingual",
        "hf_url": "https://huggingface.co/convaiinnovations/laya-multilingual",
        "size_mb": 647,
        "license": "Apache-2.0",
        "recommended": False,
        "languages": ["multilingual"],
        "summary": "mmBERT-base encoder supporting 100+ languages for global prompts.",
        "fallback_files": [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "model.safetensors",
        ],
    },
    {
        "id": "laya",
        "name": "LAYA Base (English ModernBERT-large)",
        "repo_id": "convaiinnovations/laya",
        "hf_url": "https://huggingface.co/convaiinnovations/laya",
        "size_mb": 808,
        "license": "Apache-2.0",
        "recommended": False,
        "languages": ["en"],
        "summary": "Default LAYA English encoder checkpoint for local single-pass routing.",
        "fallback_files": [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "model.safetensors",
        ],
    },
)

_LAYA_BY_ID: dict[str, dict[str, Any]] = {spec["id"]: spec for spec in LAYA_MODEL_CATALOG}
_laya_download_jobs: dict[str, dict[str, Any]] = {}
_laya_download_tasks: dict[str, asyncio.Task[None]] = {}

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
            "runtime_installed": installed,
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


def resolve_laya_models_dir(custom_dir: Optional[str] = None) -> Path:
    from runtime_paths import data_dir

    raw = (custom_dir or "").strip() or os.environ.get("PRISM_LAYA_MODELS_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return data_dir() / "laya-models"


def _dir_size_bytes(path: Path) -> int:
    if path.is_file():
        return int(path.stat().st_size)
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += int(item.stat().st_size)
            except OSError:
                pass
    return total


def _sanitize_model_name(raw_name: str, default: str = "custom-laya-model") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (raw_name or "").strip()).strip(".-")
    return cleaned or default


def list_laya_models(
    *,
    checkpoint_path: Optional[str] = None,
    custom_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Return curated LAYA checkpoints, downloaded/imported folders, and custom distilled `.npz` weights."""
    from distilled_decision_model import get_distilled_classifier

    models_dir = resolve_laya_models_dir(custom_dir)
    distilled_dir = models_dir / "distilled"
    active_resolved = ""
    if checkpoint_path and str(checkpoint_path).strip():
        try:
            active_resolved = str(Path(str(checkpoint_path).strip()).expanduser().resolve())
        except Exception:
            active_resolved = str(checkpoint_path).strip()

    catalog_entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for spec in LAYA_MODEL_CATALOG:
        mid = spec["id"]
        seen_ids.add(mid)
        target = models_dir / mid
        ckpt_ok, resolved_str = _checkpoint_exists_on_disk(str(target))
        is_active = False
        if ckpt_ok and active_resolved:
            try:
                is_active = Path(resolved_str).resolve() == Path(active_resolved)
            except Exception:
                is_active = resolved_str == active_resolved
        catalog_entries.append({
            **spec,
            "installed": ckpt_ok,
            "installed_path": resolved_str if ckpt_ok else None,
            "size_bytes": _dir_size_bytes(target) if ckpt_ok else 0,
            "is_active": is_active,
        })

    custom_checkpoints: list[dict[str, Any]] = []
    if models_dir.is_dir():
        for entry in sorted(models_dir.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name in seen_ids or entry.name == "distilled" or entry.name.startswith(".staging-"):
                continue
            ckpt_ok, resolved_str = _checkpoint_exists_on_disk(str(entry))
            if not ckpt_ok:
                continue
            is_active = False
            if active_resolved:
                try:
                    is_active = Path(resolved_str).resolve() == Path(active_resolved)
                except Exception:
                    is_active = resolved_str == active_resolved
            custom_checkpoints.append({
                "id": entry.name,
                "name": entry.name,
                "installed": True,
                "installed_path": resolved_str,
                "size_bytes": _dir_size_bytes(entry),
                "is_active": is_active,
                "source": "imported",
            })

    distilled_status = get_distilled_classifier().get_status()
    active_distilled_path = str(distilled_status.get("path") or "")
    distilled_models: list[dict[str, Any]] = []
    if distilled_dir.is_dir():
        for npz in sorted(distilled_dir.glob("*.npz")):
            is_active = False
            try:
                is_active = npz.resolve() == Path(active_distilled_path).resolve()
            except Exception:
                is_active = str(npz) == active_distilled_path
            distilled_models.append({
                "id": npz.stem,
                "name": npz.stem,
                "path": str(npz),
                "size_bytes": int(npz.stat().st_size),
                "is_active": is_active,
            })

    return {
        "models_dir": str(models_dir),
        "runtime_installed": is_laya_package_installed(),
        "recommended_version": LAYA_RECOMMENDED_VERSION,
        "license": LAYA_LICENSE,
        "active_checkpoint": checkpoint_path or None,
        "catalog": catalog_entries,
        "custom_checkpoints": custom_checkpoints,
        "distilled_active": distilled_status,
        "distilled_models": distilled_models,
    }


def _is_allowed_hf_repo_file(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith(("/", "\\")) or ".." in Path(rel_path).parts:
        return False
    low = rel_path.lower()
    if low in {
        "config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "vocab.txt",
        "vocab.json",
        "merges.txt",
        "generation_config.json",
        "model.safetensors.index.json",
        "pytorch_model.bin.index.json",
        "license",
        "license.txt",
    }:
        return True
    return low.endswith((".safetensors", ".bin", ".model", ".npz"))


async def _fetch_hf_checkpoint_files(
    client: httpx.AsyncClient,
    repo_id: str,
    fallback_files: list[str],
    headers: dict[str, str],
) -> list[tuple[str, int]]:
    """List checkpoint files + sizes from Hugging Face Hub API cleanly."""
    tree_url = f"https://huggingface.co/api/models/{repo_id}/tree/main"
    try:
        resp = await client.get(tree_url, params={"recursive": "true"}, headers=headers)
        if resp.status_code in (401, 403):
            raise PermissionError(
                f"Access to '{repo_id}' requires authentication or license acceptance on Hugging Face."
            )
        if resp.is_success:
            entries = resp.json()
            found: list[tuple[str, int]] = []
            if isinstance(entries, list):
                for item in entries:
                    if not isinstance(item, dict) or item.get("type") != "file":
                        continue
                    rel = str(item.get("path") or "").strip()
                    if not _is_allowed_hf_repo_file(rel):
                        continue
                    sz = int(item.get("size") or 0)
                    found.append((rel, sz))
            if any(p.endswith((".safetensors", ".bin", ".npz")) for p, _ in found):
                return found
    except PermissionError:
        raise
    except Exception:
        pass
    return [(fname, 0) for fname in fallback_files if _is_allowed_hf_repo_file(fname)]


def get_laya_download_job(job_id: str) -> Optional[dict[str, Any]]:
    job = _laya_download_jobs.get(job_id)
    return dict(job) if job else None


async def cancel_laya_download_job(job_id: str) -> Optional[dict[str, Any]]:
    job = _laya_download_jobs.get(job_id)
    if not job:
        return None
    job["cancelled"] = True
    job["status"] = "cancelled"
    job["phase"] = "Cancelling download..."
    job["done"] = True
    task = _laya_download_tasks.get(job_id)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    return dict(job)


async def start_laya_model_download(
    model_id: str,
    *,
    custom_dir: Optional[str] = None,
    hf_token: Optional[str] = None,
) -> dict[str, Any]:
    """Start an explicit background download of an official LAYA checkpoint from Hugging Face Hub."""
    clean_id = (model_id or "").strip()
    spec = _LAYA_BY_ID.get(clean_id)
    if not spec:
        raise ValueError(f"Unknown LAYA model id: '{model_id}'")

    models_dir = resolve_laya_models_dir(custom_dir)
    target_dir = models_dir / spec["id"]
    job_id = f"laya-dl-{uuid.uuid4().hex[:12]}"
    job: dict[str, Any] = {
        "job_id": job_id,
        "model_id": spec["id"],
        "repo_id": spec["repo_id"],
        "label": spec["name"],
        "status": "starting",
        "phase": f"Preparing {spec['name']} download...",
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "percent": 0,
        "done": False,
        "cancelled": False,
        "error": None,
        "checkpoint_path": None,
    }
    _laya_download_jobs[job_id] = job
    clean_token = (hf_token or "").strip()

    async def _runner() -> None:
        staging_dir = models_dir / f".staging-{spec['id']}-{uuid.uuid4().hex[:6]}"
        try:
            models_dir.mkdir(parents=True, exist_ok=True)
            staging_dir.mkdir(parents=True, exist_ok=True)
            headers = {"User-Agent": "PrismSpace/0.1.1"}
            if clean_token:
                headers["Authorization"] = f"Bearer {clean_token}"

            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=10.0),
            ) as client:
                file_list = await _fetch_hf_checkpoint_files(
                    client,
                    spec["repo_id"],
                    list(spec.get("fallback_files") or []),
                    headers,
                )
                resolved_sizes: list[tuple[str, int]] = []
                for rel_path, hint_size in file_list:
                    sz = hint_size
                    if sz <= 0:
                        url = f"https://huggingface.co/{spec['repo_id']}/resolve/main/{rel_path}"
                        try:
                            head = await client.head(url, headers=headers)
                            if head.status_code in (401, 403):
                                raise PermissionError(
                                    f"Downloading {spec['repo_id']} requires authentication or license acceptance."
                                )
                            sz = int(head.headers.get("content-length") or 0)
                        except PermissionError:
                            raise
                        except Exception:
                            sz = 0
                    resolved_sizes.append((rel_path, sz))

                total_all = sum(sz for _, sz in resolved_sizes)
                job["total_bytes"] = total_all
                job["status"] = "downloading"
                downloaded_all = 0

                for idx, (rel_path, _sz) in enumerate(resolved_sizes, start=1):
                    if job.get("cancelled"):
                        raise asyncio.CancelledError()
                    job["phase"] = f"Downloading {rel_path} ({idx}/{len(resolved_sizes)})..."
                    url = f"https://huggingface.co/{spec['repo_id']}/resolve/main/{rel_path}"
                    dest_file = (staging_dir / rel_path).resolve()
                    if staging_dir.resolve() not in dest_file.parents:
                        raise ValueError(f"Unsafe checkpoint relative path: {rel_path}")
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    async with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code in (401, 403):
                            raise PermissionError(
                                f"Access to {spec['repo_id']} rejected (HTTP {resp.status_code})."
                            )
                        if not resp.is_success:
                            raise RuntimeError(f"Failed to download {rel_path} (HTTP {resp.status_code}).")
                        with open(dest_file, "wb") as out_f:
                            async for chunk in resp.aiter_bytes(chunk_size=262144):
                                if job.get("cancelled"):
                                    raise asyncio.CancelledError()
                                out_f.write(chunk)
                                downloaded_all += len(chunk)
                                job["downloaded_bytes"] = downloaded_all
                                if total_all > 0:
                                    job["percent"] = int(min(99, round((downloaded_all / total_all) * 99)))
                                else:
                                    job["percent"] = int(min(99, round((idx / len(resolved_sizes)) * 95)))

            ckpt_ok, ckpt_detail = _checkpoint_exists_on_disk(str(staging_dir))
            if not ckpt_ok:
                raise RuntimeError(f"Downloaded LAYA checkpoint failed validation: {ckpt_detail}")

            if target_dir.exists():
                await asyncio.to_thread(shutil.rmtree, target_dir, True)
            await asyncio.to_thread(shutil.move, str(staging_dir), str(target_dir))
            _ADAPTER_SINGLETON.unload()

            job["status"] = "completed"
            job["phase"] = "Ready"
            job["percent"] = 100
            job["done"] = True
            job["checkpoint_path"] = str(target_dir)
        except asyncio.CancelledError:
            job["cancelled"] = True
            job["status"] = "cancelled"
            job["phase"] = "Cancelled"
            job["done"] = True
        except Exception as exc:
            job["status"] = "error"
            job["phase"] = "Failed"
            job["error"] = str(exc)
            job["done"] = True
        finally:
            if staging_dir.exists():
                await asyncio.to_thread(shutil.rmtree, staging_dir, True)
            _laya_download_tasks.pop(job_id, None)

    _laya_download_tasks[job_id] = asyncio.create_task(_runner())
    return dict(job)


def _locate_checkpoint_root(extracted_dir: Path) -> Optional[Path]:
    ok, _ = _checkpoint_exists_on_disk(str(extracted_dir))
    if ok:
        return extracted_dir
    for candidate in sorted(extracted_dir.iterdir()):
        if candidate.is_dir():
            sub_ok, _ = _checkpoint_exists_on_disk(str(candidate))
            if sub_ok:
                return candidate
    return None


def _safe_extract_archive(archive_path: Path, dest_dir: Path) -> None:
    low = archive_path.name.lower()
    dest_resolved = dest_dir.resolve()
    if low.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                member_path = (dest_resolved / member.filename).resolve()
                if member_path != dest_resolved and dest_resolved not in member_path.parents:
                    raise ValueError(f"Unsafe zip entry path blocked: {member.filename}")
            zf.extractall(dest_resolved)
        return
    if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2")):
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise ValueError(f"Symlink entries in model archive are blocked: {member.name}")
                member_path = (dest_resolved / member.name).resolve()
                if member_path != dest_resolved and dest_resolved not in member_path.parents:
                    raise ValueError(f"Unsafe tar entry path blocked: {member.name}")
            tf.extractall(dest_resolved)
        return
    raise ValueError(f"Unsupported archive format: {archive_path.name}")


def import_laya_weights(
    source_path: str,
    *,
    name: Optional[str] = None,
    custom_dir: Optional[str] = None,
) -> dict[str, Any]:
    """
    Import local LAYA weights from either:
      1. A checkpoint directory (`config.json` + `.safetensors` / `.bin`),
      2. An archive (`.zip`, `.tar`, `.tar.gz`, `.tgz`) containing a LAYA checkpoint, or
      3. A distilled `.npz` weight file compatible with `distilled_decision_model.py`.
    """
    from distilled_decision_model import import_distilled_weights_file

    raw = (source_path or "").strip()
    if not raw:
        raise ValueError("Source path is required to import LAYA weights.")
    src = Path(raw).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Source path does not exist: {src}")

    models_dir = resolve_laya_models_dir(custom_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    # Case 1: Distilled .npz file
    if src.is_file() and src.suffix.lower() == ".npz":
        return import_distilled_weights_file(src, models_dir / "distilled", name=name)

    # Case 2: Single checkpoint directory
    if src.is_dir():
        ckpt_ok, ckpt_detail = _checkpoint_exists_on_disk(str(src))
        if not ckpt_ok:
            raise ValueError(ckpt_detail)
        model_name = _sanitize_model_name(name or src.name, default="imported-laya")
        target_dir = (models_dir / model_name).resolve()
        if src.resolve() != target_dir:
            staging = models_dir / f".staging-import-{uuid.uuid4().hex[:6]}"
            try:
                shutil.copytree(src, staging)
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                shutil.move(str(staging), str(target_dir))
            finally:
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
        _ADAPTER_SINGLETON.unload()
        return {
            "kind": "checkpoint",
            "name": model_name,
            "path": str(target_dir),
            "size_bytes": _dir_size_bytes(target_dir),
            "runtime_installed": is_laya_package_installed(),
        }

    # Case 3: Archive containing checkpoint or distilled .npz
    if src.is_file() and src.name.lower().endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2")):
        staging = models_dir / f".staging-extract-{uuid.uuid4().hex[:6]}"
        staging.mkdir(parents=True, exist_ok=True)
        try:
            _safe_extract_archive(src, staging)
            ckpt_root = _locate_checkpoint_root(staging)
            if ckpt_root is not None:
                stem_base = re.sub(r"\.(tar\.gz|tar\.bz2|tgz|tar|zip)$", "", src.name, flags=re.I)
                model_name = _sanitize_model_name(name or stem_base, default="imported-laya")
                target_dir = (models_dir / model_name).resolve()
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                shutil.move(str(ckpt_root), str(target_dir))
                _ADAPTER_SINGLETON.unload()
                return {
                    "kind": "checkpoint",
                    "name": model_name,
                    "path": str(target_dir),
                    "size_bytes": _dir_size_bytes(target_dir),
                    "runtime_installed": is_laya_package_installed(),
                }
            npz_matches = sorted(staging.rglob("*.npz"))
            if npz_matches:
                return import_distilled_weights_file(npz_matches[0], models_dir / "distilled", name=name)
            raise ValueError(
                "Archive did not contain a valid LAYA checkpoint (config.json + weights) or distilled .npz weights."
            )
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    raise ValueError(
        "Unsupported weights format. Select a LAYA checkpoint folder, .zip/.tar.gz archive, or .npz distilled weights file."
    )


def import_laya_weights_bytes(
    filename: str,
    payload: bytes,
    *,
    name: Optional[str] = None,
    custom_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Import uploaded weights bytes cleanly via bounded temporary staging."""
    safe_filename = Path((filename or "weights.npz").strip()).name
    if not safe_filename:
        raise ValueError("Uploaded filename is missing.")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_file = Path(tmp) / safe_filename
        tmp_file.write_bytes(payload)
        derived_name = name or re.sub(r"\.(npz|tar\.gz|tar\.bz2|tgz|tar|zip)$", "", safe_filename, flags=re.I)
        return import_laya_weights(str(tmp_file), name=derived_name, custom_dir=custom_dir)


def delete_laya_model(model_id: str, *, custom_dir: Optional[str] = None) -> dict[str, Any]:
    """Delete a downloaded/imported LAYA checkpoint or distilled `.npz` inside `laya-models`."""
    from distilled_decision_model import _active_marker_path, reset_active_distilled_weights

    clean = (model_id or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        raise ValueError("Invalid model id.")
    models_dir = resolve_laya_models_dir(custom_dir).resolve()
    ckpt_dir = (models_dir / clean).resolve()
    if ckpt_dir.parent == models_dir and ckpt_dir.is_dir():
        _ADAPTER_SINGLETON.unload()
        shutil.rmtree(ckpt_dir)
        return {"deleted": True, "kind": "checkpoint", "id": clean}

    distilled_file = (models_dir / "distilled" / f"{clean}.npz").resolve()
    if distilled_file.parent == (models_dir / "distilled").resolve() and distilled_file.is_file():
        marker = _active_marker_path()
        reset_to_default = False
        if marker.is_file():
            try:
                if Path(marker.read_text(encoding="utf-8").strip()).resolve() == distilled_file:
                    reset_to_default = True
            except Exception:
                pass
        distilled_file.unlink()
        if reset_to_default:
            reset_active_distilled_weights()
        return {"deleted": True, "kind": "distilled", "id": clean}

    raise FileNotFoundError(f"LAYA model '{clean}' not found in {models_dir}")
