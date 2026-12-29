# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Lightweight pure-NumPy multi-head typed decision classifier (Stage B1).

Trained offline via knowledge distillation from the local `laya-typed-decisions`
teacher checkpoint (`.typed-decision-checkpoints/typed-decisions`), enabling
sub-2 ms CPU generalization on borderline prompts using only `numpy` and a
~180 KB compressed `.npz` weight artifact (zero PyTorch/transformers/sklearn/pandas
runtime dependencies).
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import zlib
from pathlib import Path
from typing import Any, Optional

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

TASK_CATEGORIES: tuple[str, ...] = (
    "simple_question",
    "coding",
    "research",
    "planning",
    "multi_step_execution",
    "tool_operation",
    "data_analysis",
    "creative_task",
    "uncertain",
)

RETRY_RECOMMENDATIONS: tuple[str, ...] = (
    "no_retry",
    "retry_same_config",
    "retry_corrected_plan",
    "escalate_router",
    "request_human_review",
)

HASH_BUCKETS = 4096
STRUCT_FEATURES = 16
TOTAL_DIM = HASH_BUCKETS + STRUCT_FEATURES

DEFAULT_WEIGHTS_PATH = Path(__file__).resolve().parent / "distilled_decision_weights.npz"

_URL_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_CODE_HINT_RE = re.compile(
    r"\b(function|class|module|script|endpoint|api|bug|debug|refactor|unit\s*test|pytest|python|typescript|javascript|rust|sql|react|component|html|css|repo|build|compile)\b|[{}();=<>]",
    re.IGNORECASE,
)
_PARALLEL_RE = re.compile(
    r"\b(compare|versus|vs\.?|side[- ]by[- ]side|pros\s+and\s+cons|simultaneously|in\s+parallel|independently|both|multiple|across\s+(?:teams|services|providers|vendors|sources))\b",
    re.IGNORECASE,
)
_SEQ_RE = re.compile(
    r"\b(first|then|afterwards?|sequentially|step\s*[1-9]|once\s+done|followed\s+by|before\s+doing)\b",
    re.IGNORECASE,
)
_TOOL_RE = re.compile(
    r"\b(browser|navigate|click|scrape|extract|email|gmail|drive|calendar|github|sqlite|file|csv|terminal|shell|mcp|fetch|open)\b",
    re.IGNORECASE,
)
_RISK_RE = re.compile(
    r"\b(delete|drop|truncate|purge|wipe|rm\s+-rf|destroy|overwrite|send\s+(?:email|mail)|publish|push\s+to\s+prod|force[- ]push|deploy)\b",
    re.IGNORECASE,
)
_PLAN_RE = re.compile(
    r"\b(plan|roadmap|architecture|strategy|checklist|rollout|milestone|design\s+doc|schedule|migration)\b",
    re.IGNORECASE,
)
_DATA_RE = re.compile(
    r"\b(analyze|analysis|dataset|csv|metrics|statistics|correlation|cohort|latency|p95|p99|throughput|chart|table|retention)\b",
    re.IGNORECASE,
)
_CREATIVE_RE = re.compile(
    r"\b(story|poem|slogan|tagline|essay|blog|haiku|caption|pitch|creative|announcement|newsletter)\b",
    re.IGNORECASE,
)


def vectorize_prompt(text: str) -> Any:
    """Encode prompt into deterministic L2-normalized float32 feature vector."""
    if np is None:
        return None
    vec = np.zeros(TOTAL_DIM, dtype=np.float32)
    raw = (text or "").strip()
    if not raw:
        return vec

    low = raw.lower()
    words = re.findall(r"[a-z0-9_./:-]+", low)

    # Word unigrams (weight 1.0)
    for w in words:
        idx = zlib.crc32(f"w:{w}".encode("utf-8")) % HASH_BUCKETS
        vec[idx] += 1.0

    # Word bigrams (weight 1.15)
    for i in range(len(words) - 1):
        idx = zlib.crc32(f"b:{words[i]}_{words[i + 1]}".encode("utf-8")) % HASH_BUCKETS
        vec[idx] += 1.15

    # Character 3- and 4-grams (weight 0.55) for morphological robustness
    padded = f"^{low[:400]}$"
    for n in (3, 4):
        for i in range(max(0, len(padded) - n + 1)):
            cg = padded[i : i + n]
            idx = zlib.crc32(f"c{n}:{cg}".encode("utf-8")) % HASH_BUCKETS
            vec[idx] += 0.55

    # L2-normalize hashed text features so length alone does not swamp signals
    text_norm = float(np.linalg.norm(vec[:HASH_BUCKETS]))
    if text_norm > 1e-8:
        vec[:HASH_BUCKETS] /= text_norm

    # Append bounded structural signals [0..1] scaled modestly
    off = HASH_BUCKETS
    clauses = [c for c in re.split(r"[;\n]+|\bthen\b", raw) if c.strip()]
    urls = _URL_RE.findall(raw)
    wc = len(words)
    vec[off + 0] = min(1.0, math.log1p(wc) / 4.5) * 0.65
    vec[off + 1] = min(1.0, len(clauses) / 4.0) * 0.65
    vec[off + 2] = (1.0 if "?" in raw else 0.0) * 0.70
    vec[off + 3] = min(1.0, len(urls) / 2.0) * 0.75
    vec[off + 4] = (1.0 if _CODE_HINT_RE.search(low) else 0.0) * 0.75
    vec[off + 5] = (1.0 if _PARALLEL_RE.search(low) else 0.0) * 0.75
    vec[off + 6] = (1.0 if _SEQ_RE.search(low) else 0.0) * 0.75
    vec[off + 7] = (1.0 if _TOOL_RE.search(low) else 0.0) * 0.75
    vec[off + 8] = (1.0 if _RISK_RE.search(low) else 0.0) * 0.85
    vec[off + 9] = (1.0 if _PLAN_RE.search(low) else 0.0) * 0.75
    vec[off + 10] = (1.0 if _DATA_RE.search(low) else 0.0) * 0.75
    vec[off + 11] = (1.0 if _CREATIVE_RE.search(low) else 0.0) * 0.75
    vec[off + 12] = (1.0 if wc <= 3 else 0.0) * 0.80
    vec[off + 13] = (1.0 if wc <= 10 else 0.0) * 0.50
    vec[off + 14] = (1.0 if re.match(r"^(what|who|when|where|why|how|define|explain|is|are|can)\b", low) else 0.0) * 0.70
    vec[off + 15] = (1.0 if re.search(r"\b(it|this|that|stuff|thing|issue)\b", low) and wc <= 5 else 0.0) * 0.85

    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec


def _softmax(logits: Any, temperature: float = 1.0) -> Any:
    scaled = logits / max(0.05, float(temperature))
    shifted = scaled - np.max(scaled)
    exps = np.exp(shifted)
    return exps / np.sum(exps)


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-min(z, 40.0)))
    ez = math.exp(max(z, -40.0))
    return ez / (1.0 + ez)


def _active_marker_path() -> Path:
    from runtime_paths import data_dir

    return data_dir() / ".active_distilled_weights"


def _resolve_weights_path(explicit: Optional[Path] = None) -> Path:
    if explicit is not None:
        return explicit
    env_path = os.environ.get("PRISM_DISTILLED_DECISION_WEIGHTS")
    if env_path:
        return Path(env_path).expanduser()
    try:
        marker = _active_marker_path()
        if marker.is_file():
            custom_raw = marker.read_text(encoding="utf-8").strip()
            if custom_raw:
                cand = Path(custom_raw).expanduser()
                if cand.is_file():
                    return cand
    except Exception:
        pass
    return DEFAULT_WEIGHTS_PATH


def validate_distilled_weights_file(path: Path) -> dict[str, Any]:
    """Validate required tensor shapes inside a `.npz` distilled decision artifact."""
    if np is None:
        raise RuntimeError("numpy is required to validate distilled decision weights.")
    if not path.is_file():
        raise FileNotFoundError(f"Distilled weights file not found: {path}")
    with np.load(path, allow_pickle=False) as data:
        required = ("W_cat", "b_cat", "W_comp", "b_comp", "W_bin", "b_bin", "W_retry", "b_retry")
        missing = [k for k in required if k not in data]
        if missing:
            raise ValueError(f"Invalid distilled weights archive; missing arrays: {', '.join(missing)}")
        w_cat = data["W_cat"]
        b_cat = data["b_cat"]
        if getattr(w_cat, "ndim", 0) != 2 or w_cat.shape[0] != TOTAL_DIM or w_cat.shape[1] != len(TASK_CATEGORIES):
            raise ValueError(
                f"Incompatible W_cat shape {getattr(w_cat, 'shape', None)}; expected ({TOTAL_DIM}, {len(TASK_CATEGORIES)})."
            )
        if getattr(b_cat, "shape", None) != (len(TASK_CATEGORIES),):
            raise ValueError(f"Incompatible b_cat shape {getattr(b_cat, 'shape', None)}.")
        meta_raw = str(data["meta_json"].tolist()) if "meta_json" in data else "{}"
        meta = json.loads(meta_raw) if meta_raw else {}
    return meta if isinstance(meta, dict) else {}


class DistilledDecisionClassifier:
    """Thread-safe lazy loader and pure-NumPy inference runner for Stage B1."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded_path: Optional[str] = None
        self._weights: Optional[dict[str, Any]] = None
        self._meta: dict[str, Any] = {}
        self._load_error: Optional[str] = None

    def clear(self) -> None:
        with self._lock:
            self._loaded_path = None
            self._weights = None
            self._meta = {}
            self._load_error = None

    def _ensure_loaded(self, path: Optional[Path] = None) -> bool:
        if np is None:
            self._load_error = "numpy is not available"
            return False
        target = _resolve_weights_path(path)
        resolved = str(target)
        with self._lock:
            if self._weights is not None and self._loaded_path == resolved:
                return True
            if not target.is_file():
                self._load_error = f"Distilled weights not found at {target}"
                return False
            try:
                with np.load(target, allow_pickle=False) as data:
                    weights = {
                        "W_cat": data["W_cat"].astype(np.float32),
                        "b_cat": data["b_cat"].astype(np.float32),
                        "W_comp": data["W_comp"].astype(np.float32),
                        "b_comp": data["b_comp"].astype(np.float32),
                        "W_bin": data["W_bin"].astype(np.float32),
                        "b_bin": data["b_bin"].astype(np.float32),
                        "W_retry": data["W_retry"].astype(np.float32),
                        "b_retry": data["b_retry"].astype(np.float32),
                        "T_cat": float(data["T_cat"]) if "T_cat" in data else 1.0,
                    }
                    meta_raw = str(data["meta_json"].tolist()) if "meta_json" in data else "{}"
                    meta = json.loads(meta_raw) if meta_raw else {}
                self._weights = weights
                self._meta = meta if isinstance(meta, dict) else {}
                self._loaded_path = resolved
                self._load_error = None
                return True
            except Exception as exc:
                self._load_error = f"Failed to load distilled weights: {exc}"
                return False

    def get_status(self, path: Optional[Path] = None) -> dict[str, Any]:
        target = _resolve_weights_path(path)
        ready = self._ensure_loaded(target)
        try:
            is_custom = target.resolve() != DEFAULT_WEIGHTS_PATH.resolve()
        except Exception:
            is_custom = str(target) != str(DEFAULT_WEIGHTS_PATH)
        return {
            "available": ready,
            "path": str(target),
            "is_custom": is_custom,
            "size_bytes": target.stat().st_size if target.is_file() else 0,
            "error": None if ready else self._load_error,
            "meta": dict(self._meta),
        }

    def predict(
        self,
        text: str,
        *,
        min_confidence: Optional[float] = None,
        human_review_threshold: float = 0.35,
        safety_required: bool = False,
        weights_path: Optional[Path] = None,
    ) -> tuple[bool, Optional[dict[str, Any]], str]:
        """
        Evaluate a prompt cleanly via pure-NumPy multi-head forward pass.

        Returns `(accepted, payload_or_None, reason)`.
        """
        if not self._ensure_loaded(weights_path):
            return False, None, self._load_error or "Distilled decision model unavailable."

        w = self._weights
        assert w is not None
        x = vectorize_prompt(text)
        if x is None:
            return False, None, "NumPy vectorization failed."

        cat_logits = x @ w["W_cat"] + w["b_cat"]
        cat_probs = _softmax(cat_logits, temperature=w["T_cat"])
        cat_idx = int(np.argmax(cat_probs))
        task_category = TASK_CATEGORIES[cat_idx]
        cat_conf = float(cat_probs[cat_idx])

        default_thresh = float(self._meta.get("calibrated_threshold") or 0.42)
        thresh = default_thresh if min_confidence is None else float(min_confidence)

        if task_category == "uncertain":
            return False, None, "Distilled Stage B1 classified prompt as 'uncertain'; abstaining to router fallback."
        if cat_conf < thresh:
            return (
                False,
                None,
                f"Distilled Stage B1 confidence={cat_conf:.2f} below calibrated threshold {thresh:.2f}.",
            )

        comp_logits = x @ w["W_comp"] + w["b_comp"]
        comp_probs = _softmax(comp_logits)
        task_complexity = int(round(float(np.sum(comp_probs * np.arange(5, dtype=np.float32)))))
        task_complexity = max(0, min(4, task_complexity))

        bin_logits = x @ w["W_bin"] + w["b_bin"]
        par_p = _sigmoid(float(bin_logits[0]))
        dec_p = _sigmoid(float(bin_logits[1]))
        spec_p = _sigmoid(float(bin_logits[2]))
        rev_p = _sigmoid(float(bin_logits[3]))

        # Conservative margin guard against false parallelization
        par_flag = False if abs(par_p - 0.5) < 0.08 else (par_p >= 0.5)
        dec_flag = dec_p >= 0.5
        spec_flag = spec_p >= 0.5
        rev_flag = bool(safety_required or rev_p >= human_review_threshold)

        retry_logits = x @ w["W_retry"] + w["b_retry"]
        retry_idx = int(np.argmax(_softmax(retry_logits)))
        retry_choice = RETRY_RECOMMENDATIONS[retry_idx]

        needs_tools = task_category in {"coding", "tool_operation", "multi_step_execution", "research", "data_analysis"}
        needs_browser = task_category in {"research", "tool_operation"}
        calibrated_flag = bool(self._meta.get("calibrated"))

        return (
            True,
            {
                "task_category": task_category,
                "task_complexity": task_complexity,
                "requires_parallelization": par_flag,
                "requires_decomposition": dec_flag,
                "requires_specialist": spec_flag,
                "requires_human_review": rev_flag,
                "retry_recommendation": retry_choice,
                "confidence": round(cat_conf, 4),
                "confidence_calibrated": calibrated_flag,
                "needs_tools": needs_tools,
                "needs_browser": needs_browser,
                "skip_planning_overhead": bool(
                    task_category in {"simple_question", "creative_task", "planning"} and not needs_tools
                ),
                "tab_mode_hint": (
                    "code_workspace"
                    if task_category == "coding"
                    else ("separate_tabs" if par_flag else "same_tab")
                ),
                "reasons": [
                    f"Distilled pure-NumPy classifier resolved category={task_category} "
                    f"(conf={cat_conf:.2f}, LAYA-teacher distilled)."
                ],
            },
            "",
        )


_DISTILLED_SINGLETON = DistilledDecisionClassifier()


def import_distilled_weights_file(
    src_path: Path,
    dest_dir: Path,
    *,
    name: Optional[str] = None,
) -> dict[str, Any]:
    """Validate, copy into managed storage, and activate a custom `.npz` weight file."""
    import shutil

    meta = validate_distilled_weights_file(src_path)
    raw_name = (name or src_path.stem or "custom_distilled").strip()
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_name).strip(".-") or "custom_distilled"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = (dest_dir / f"{safe_stem}.npz").resolve()
    if src_path.resolve() != dest_file:
        shutil.copy2(src_path, dest_file)
    marker = _active_marker_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(dest_file), encoding="utf-8")
    _DISTILLED_SINGLETON.clear()
    status = _DISTILLED_SINGLETON.get_status(dest_file)
    return {
        "kind": "distilled",
        "name": safe_stem,
        "path": str(dest_file),
        "size_bytes": dest_file.stat().st_size,
        "meta": meta,
        "status": status,
    }


def reset_active_distilled_weights() -> dict[str, Any]:
    """Revert active distilled weights back to bundled `distilled_decision_weights.npz`."""
    marker = _active_marker_path()
    if marker.is_file():
        marker.unlink(missing_ok=True)
    _DISTILLED_SINGLETON.clear()
    return _DISTILLED_SINGLETON.get_status()


def get_distilled_classifier() -> DistilledDecisionClassifier:
    return _DISTILLED_SINGLETON
