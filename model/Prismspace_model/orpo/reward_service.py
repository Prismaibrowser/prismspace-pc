# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
ORPO Reward & Mistake-Avoidance Service
=======================================
Integrates the local ORPO adapter metadata (`model/Prismspace_model/orpo/artifacts`)
into PrismSpace / Agent Swarm as:
  1. A **reward scorer** for validating agent outputs during LangGraph runs.
  2. A **mistake-avoidance memory** that records tool errors, failed checks,
     failed runs, and user-flagged mistakes, then surfaces concise avoidance
     guardrails on future runs with similar prompts.
  3. A **preference pair collector** exporting `{prompt, chosen, rejected}`
     records to `datasets/runtime_preferences.jsonl` in the exact schema
     expected by `train_reward_orpo.py`.

Runs strictly in lightweight CPU-only `hybrid_local` mode using SQLite,
structured quality/verification signals, and stemmed TF-IDF + Jaccard similarity.
No GPU or base-model download is required.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
import uuid
from collections import Counter
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .loop_engine import (
    MAX_TRACE_RUNS,
    compute_pair_hash,
    deterministic_split_for_prompt_hash,
    evaluate_policy_candidate_replay,
    normalize_prompt_key,
    probe_training_capabilities,
    redact_payload,
    redact_sensitive_text,
    validate_orpo_dataset_splits,
    validate_preference_record,
)

LOG = logging.getLogger("orpo_reward_service")

ORPO_DIR = Path(__file__).resolve().parent
REPO_ROOT = ORPO_DIR.parent.parent.parent
ARTIFACTS_DIR = ORPO_DIR / "artifacts"


def _resolve_default_db_path() -> Path:
    explicit = os.environ.get("PRISM_ORPO_DB_PATH")
    if explicit:
        return Path(explicit)
    data_dir = os.environ.get("PRISM_DATA_DIR")
    if data_dir:
        return Path(data_dir) / ".orpo_memory.db"
    return REPO_ROOT / "backend" / ".orpo_memory.db"


def _resolve_default_pref_jsonl() -> Path:
    explicit = os.environ.get("PRISM_ORPO_PREF_JSONL")
    if explicit:
        return Path(explicit)
    data_dir = os.environ.get("PRISM_DATA_DIR")
    if data_dir:
        return Path(data_dir) / "orpo_runtime_preferences.jsonl"
    return ORPO_DIR / "datasets" / "runtime_preferences.jsonl"


DEFAULT_DB_PATH = _resolve_default_db_path()
DEFAULT_PREF_JSONL = _resolve_default_pref_jsonl()

_STOPWORDS = {
    "a", "an", "the", "to", "of", "for", "and", "or", "in", "on", "with",
    "is", "it", "be", "as", "at", "by", "this", "that", "from", "me", "my",
    "please", "can", "you", "want", "need", "make", "using", "into", "about",
    "some", "any", "all", "are", "was", "were", "will", "would", "should",
    "how", "what", "when", "where", "who", "do", "does", "did", "have", "has",
    "build", "create", "write", "generate", "implement", "develop", "give", "help",
    "program", "simple", "based",
}

_ERROR_PATTERNS: list[tuple[str, str]] = [
    (r"tool_use_failed", "tool_use_failed"),
    (r"unsupported parameter\(s\):\s*([a-z0-9_]+)", "unsupported_param"),
    (r"error code:\s*(\d{3})", "http_error"),
    (r"request failed\s*\((\d{3})\)", "http_error"),
    (r"rate_limit_exceeded|request too large|tokens per minute", "rate_limit_tpm"),
    (r"traceback \(most recent call last\)", "python_traceback"),
    (r"syntaxerror|indentationerror|nameerror|typeerror|keyerror|valueerror", "python_exception"),
    (r"compilation failed|error:\s+expected|undefined reference", "compile_error"),
    (r"timed?\s*out|timeout", "timeout"),
    (r"401|unauthorized|invalid api key", "auth_error"),
    (r"403|forbidden", "forbidden_error"),
    (r"404|not found", "not_found"),
    (r"413|payload too large", "payload_too_large"),
    (r"429|too many requests", "rate_limit"),
    (r"permission denied|access denied", "permission_denied"),
    (r"module not found|no module named|cannot find module", "missing_module"),
    (r"\[warning:\s*model failed to follow tool call instructions", "tool_protocol_violation"),
    (r"failed to write|escape|path traversal", "invalid_path"),
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_text(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s+#.-]+", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _stem_token(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 5 and tok.endswith("er"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith(("shes", "ches", "xes", "zes", "ses")):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _extract_tokens(text: str) -> set[str]:
    norm = _normalize_text(text)
    tokens: set[str] = set()
    for tok in norm.split():
        if tok in _STOPWORDS:
            continue
        if len(tok) == 1 and tok not in {"c", "r"}:
            continue
        tokens.add(_stem_token(tok))
    return tokens


def _stemmed_text(text: str) -> str:
    norm = _normalize_text(text)
    parts: list[str] = []
    for tok in norm.split():
        if tok in _STOPWORDS:
            continue
        if len(tok) == 1 and tok not in {"c", "r"}:
            continue
        parts.append(_stem_token(tok))
    return " ".join(parts)


def extract_error_signature(error_text: str, failed_path: str = "") -> str:
    """Derive a stable, compact error signature for deduplicating mistakes."""
    raw = f"{failed_path} {error_text}".lower()
    for pattern, label in _ERROR_PATTERNS:
        m = re.search(pattern, raw, re.IGNORECASE)
        if m:
            if m.groups():
                detail = re.sub(r"[^a-z0-9_]+", "", m.group(1).lower())
                if detail:
                    return f"{label}:{detail}"
            return label
    # Fallback: first meaningful words of normalized error
    norm = _normalize_text(error_text)
    words = [w for w in norm.split() if w not in _STOPWORDS][:5]
    return "err:" + "_".join(words) if words else "err:unknown"


def _compact(text: str, limit: int = 240) -> str:
    single = re.sub(r"\s+", " ", (text or "").strip())
    if len(single) <= limit:
        return single
    return single[: limit - 1].rstrip() + "…"


def _load_artifact_metadata(artifacts_dir: Path = ARTIFACTS_DIR) -> dict[str, Any]:
    adapter_cfg_path = artifacts_dir / "adapter_config.json"
    adapter_weights = artifacts_dir / "adapter_model.safetensors"
    tokenizer_json = artifacts_dir / "tokenizer.json"
    meta: dict[str, Any] = {
        "artifacts_dir": str(artifacts_dir),
        "adapter_present": adapter_weights.exists(),
        "adapter_size_bytes": adapter_weights.stat().st_size if adapter_weights.exists() else 0,
        "config_present": adapter_cfg_path.exists(),
        "tokenizer_present": tokenizer_json.exists(),
        "base_model": None,
        "peft_type": None,
        "lora_r": None,
        "lora_alpha": None,
    }
    if adapter_cfg_path.exists():
        try:
            cfg = json.loads(adapter_cfg_path.read_text(encoding="utf-8"))
            meta["base_model"] = cfg.get("base_model_name_or_path")
            meta["peft_type"] = cfg.get("peft_type")
            meta["lora_r"] = cfg.get("r")
            meta["lora_alpha"] = cfg.get("lora_alpha")
            meta["target_modules"] = cfg.get("target_modules")
        except (OSError, json.JSONDecodeError) as exc:
            meta["config_error"] = str(exc)
    return meta


@dataclass
class MistakeMatch:
    id: int
    prompt: str
    error_signature: str
    error_summary: str
    failed_path: str
    fix_hint: str
    similarity: float
    hits: int
    worker: str
    task_mode: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ORPORewardService:
    """Thread-safe ORPO reward scorer, mistake memory, and preference collector."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        pref_jsonl_path: Optional[Path] = None,
        artifacts_dir: Optional[Path] = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path else _resolve_default_db_path()
        self.pref_jsonl_path = Path(pref_jsonl_path) if pref_jsonl_path else _resolve_default_pref_jsonl()
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir else ARTIFACTS_DIR
        self._lock = threading.RLock()
        self._meta = _load_artifact_metadata(self.artifacts_dir)
        self._cache_rows: Optional[list[dict[str, Any]]] = None
        self._cache_vectors: Optional[list[dict[str, float]]] = None
        self._cache_idf: Optional[dict[str, float]] = None

        self._ensure_tables()

    def _invalidate_cache(self) -> None:
        self._cache_rows = None
        self._cache_vectors = None
        self._cache_idf = None

    # ------------------------------------------------------------------
    # SQLite setup
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _ensure_tables(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS mistake_records (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        prompt TEXT NOT NULL,
                        prompt_norm TEXT NOT NULL,
                        task_mode TEXT NOT NULL DEFAULT 'general',
                        worker TEXT NOT NULL DEFAULT 'Agent-A',
                        provider TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        failed_path TEXT NOT NULL DEFAULT '',
                        error_signature TEXT NOT NULL,
                        error_summary TEXT NOT NULL,
                        fix_hint TEXT NOT NULL DEFAULT '',
                        reward_score REAL NOT NULL DEFAULT 0.2,
                        hits INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_mistake_sig ON mistake_records(prompt_norm, error_signature)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS preference_pairs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        prompt TEXT NOT NULL,
                        chosen TEXT NOT NULL,
                        rejected TEXT NOT NULL,
                        source TEXT NOT NULL DEFAULT 'runtime',
                        worker TEXT NOT NULL DEFAULT '',
                        provider TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        reward_chosen REAL,
                        reward_rejected REAL,
                        run_id TEXT NOT NULL DEFAULT '',
                        content_hash TEXT NOT NULL DEFAULT '',
                        prompt_group_hash TEXT NOT NULL DEFAULT '',
                        split TEXT NOT NULL DEFAULT 'train',
                        comparison_basis TEXT NOT NULL DEFAULT 'curated_import',
                        validated INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                existing_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(preference_pairs)").fetchall()
                }
                for col_name, col_def in (
                    ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                    ("prompt_group_hash", "TEXT NOT NULL DEFAULT ''"),
                    ("split", "TEXT NOT NULL DEFAULT 'train'"),
                    ("comparison_basis", "TEXT NOT NULL DEFAULT 'curated_import'"),
                    ("validated", "INTEGER NOT NULL DEFAULT 1"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE preference_pairs ADD COLUMN {col_name} {col_def}")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pref_content_hash ON preference_pairs(content_hash)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pref_prompt_split ON preference_pairs(prompt_group_hash, split)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS run_rewards (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL DEFAULT '',
                        worker TEXT NOT NULL DEFAULT '',
                        node TEXT NOT NULL DEFAULT '',
                        mode TEXT NOT NULL DEFAULT 'hybrid_local',
                        score REAL NOT NULL,
                        passed INTEGER NOT NULL,
                        issues_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_run_rewards_run_id ON run_rewards(run_id)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS run_summaries (
                        run_id TEXT PRIMARY KEY,
                        objective TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'running',
                        provider TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        task_mode TEXT NOT NULL DEFAULT 'general',
                        started_at TEXT NOT NULL,
                        ended_at TEXT,
                        duration_ms REAL,
                        tokens_input INTEGER,
                        tokens_output INTEGER,
                        cost_usd REAL,
                        tool_calls INTEGER NOT NULL DEFAULT 0,
                        tool_errors INTEGER NOT NULL DEFAULT 0,
                        retries INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS run_traces (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        seq INTEGER NOT NULL,
                        ts TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        worker TEXT NOT NULL DEFAULT '',
                        provider TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        tool_name TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT '',
                        input_summary TEXT NOT NULL DEFAULT '',
                        output_summary TEXT NOT NULL DEFAULT '',
                        error_text TEXT NOT NULL DEFAULT '',
                        latency_ms REAL,
                        tokens_input INTEGER,
                        tokens_output INTEGER,
                        cost_usd REAL,
                        metadata_json TEXT NOT NULL DEFAULT '{}'
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_run_traces_run_seq ON run_traces(run_id, seq)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS run_evaluations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        score REAL,
                        passed INTEGER NOT NULL,
                        reason TEXT NOT NULL DEFAULT '',
                        evaluator TEXT NOT NULL,
                        evaluator_version TEXT NOT NULL DEFAULT '1.0.0',
                        provenance_kind TEXT NOT NULL,
                        signals_json TEXT NOT NULL DEFAULT '{}'
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_run_evals_run_id ON run_evaluations(run_id, id DESC)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS positive_exemplars (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        prompt TEXT NOT NULL,
                        prompt_norm TEXT NOT NULL,
                        task_mode TEXT NOT NULL DEFAULT 'general',
                        worker TEXT NOT NULL DEFAULT 'Agent-D',
                        provider TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        response_excerpt TEXT NOT NULL,
                        reward_score REAL NOT NULL DEFAULT 1.0,
                        hits INTEGER NOT NULL DEFAULT 1,
                        run_id TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pos_exemplar_prompt ON positive_exemplars(prompt_norm)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS improvement_candidates (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        candidate_id TEXT NOT NULL UNIQUE,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL,
                        base_model TEXT NOT NULL DEFAULT '',
                        adapter_dir TEXT NOT NULL DEFAULT '',
                        split_manifest_json TEXT NOT NULL DEFAULT '{}',
                        candidate_config_json TEXT NOT NULL DEFAULT '{}',
                        replay_report_json TEXT NOT NULL DEFAULT '{}',
                        baseline_score REAL,
                        candidate_score REAL,
                        regression_passed INTEGER NOT NULL DEFAULT 0,
                        gate_passed INTEGER NOT NULL DEFAULT 0,
                        gate_reasons_json TEXT NOT NULL DEFAULT '[]',
                        approved_by TEXT,
                        approval_note TEXT,
                        approved_at TEXT,
                        rejected_reason TEXT,
                        rejected_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS training_jobs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        job_id TEXT NOT NULL UNIQUE,
                        mode TEXT NOT NULL,
                        status TEXT NOT NULL,
                        base_model TEXT NOT NULL DEFAULT '',
                        output_dir TEXT NOT NULL DEFAULT '',
                        manifest_json TEXT NOT NULL DEFAULT '{}',
                        evaluation_report_json TEXT NOT NULL DEFAULT '{}',
                        error_text TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        completed_at TEXT
                    )
                    """
                )
                # Backfill hashes & deterministic leakage-free splits for any legacy preference rows
                legacy_rows = conn.execute(
                    "SELECT id, prompt, chosen, rejected, source, content_hash, prompt_group_hash FROM preference_pairs"
                ).fetchall()
                seen_hashes: set[str] = set()
                group_splits: dict[str, str] = {}
                for row in legacy_rows:
                    p_txt = redact_sensitive_text(row["prompt"], max_chars=2000)
                    c_txt = redact_sensitive_text(row["chosen"], max_chars=6000)
                    r_txt = redact_sensitive_text(row["rejected"], max_chars=6000)
                    p_group = row["prompt_group_hash"] or normalize_prompt_key(p_txt)
                    c_hash = row["content_hash"] or compute_pair_hash(p_txt, c_txt, r_txt)
                    assigned_split = group_splits.get(p_group) or deterministic_split_for_prompt_hash(p_group)
                    group_splits[p_group] = assigned_split
                    is_valid = 1 if (
                        len(p_txt.strip()) >= 8
                        and len(c_txt.strip()) >= 12
                        and len(r_txt.strip()) >= 12
                        and c_txt.strip() != r_txt.strip()
                        and c_hash not in seen_hashes
                        and not (r_txt.strip().lower().startswith("previous failed attempt") and len(r_txt.strip()) < 120)
                    ) else 0
                    seen_hashes.add(c_hash)
                    if not row["content_hash"] or not row["prompt_group_hash"]:
                        conn.execute(
                            """
                            UPDATE preference_pairs
                            SET prompt = ?, chosen = ?, rejected = ?, content_hash = ?,
                                prompt_group_hash = ?, split = ?, validated = ?
                            WHERE id = ?
                            """,
                            (p_txt, c_txt, r_txt, c_hash, p_group, assigned_split, is_valid, int(row["id"])),
                        )
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Active mode & status
    # ------------------------------------------------------------------

    @property
    def active_mode(self) -> str:
        return "hybrid_local"

    def status(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                mistake_count = conn.execute("SELECT COUNT(*) FROM mistake_records").fetchone()[0]
                mistake_hits = conn.execute("SELECT COALESCE(SUM(hits), 0) FROM mistake_records").fetchone()[0]
                pref_count = conn.execute("SELECT COUNT(*) FROM preference_pairs").fetchone()[0]
                reward_row = conn.execute(
                    "SELECT COUNT(*), AVG(score) FROM run_rewards"
                ).fetchone()
                scored_count = int(reward_row[0] or 0)
                avg_reward = round(float(reward_row[1]), 4) if reward_row[1] is not None else None
            finally:
                conn.close()

        return {
            "active_mode": self.active_mode,
            "artifacts": self._meta,
            "db_path": str(self.db_path),
            "preference_jsonl": str(self.pref_jsonl_path),
            "preference_jsonl_exists": self.pref_jsonl_path.exists(),
            "stats": {
                "mistakes": int(mistake_count),
                "total_mistake_hits": int(mistake_hits),
                "preference_pairs": int(pref_count),
                "scored_outputs": scored_count,
                "avg_reward": avg_reward,
            },
        }

    # ------------------------------------------------------------------
    # Mistake recording & similarity retrieval
    # ------------------------------------------------------------------

    def record_mistake(
        self,
        prompt: str,
        error_summary: str,
        *,
        task_mode: str = "general",
        worker: str = "Agent-A",
        provider: str = "",
        model: str = "",
        failed_path: str = "",
        fix_hint: str = "",
        reward_score: float = 0.2,
    ) -> int:
        prompt_clean = redact_sensitive_text((prompt or "").strip(), max_chars=1200)
        err_clean = redact_sensitive_text(_compact(error_summary, 400), max_chars=400)
        failed_clean = redact_sensitive_text(_compact(failed_path, 260), max_chars=260)
        hint_clean = redact_sensitive_text((fix_hint or "").strip(), max_chars=300)
        if not prompt_clean or not err_clean:
            return -1
        prompt_norm = _normalize_text(prompt_clean)[:500]
        err_sig = extract_error_signature(err_clean, failed_path=failed_clean)
        now = _utc_now()

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    """
                    SELECT id, hits, fix_hint, error_summary, reward_score
                    FROM mistake_records
                    WHERE prompt_norm = ? AND error_signature = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (prompt_norm, err_sig),
                ).fetchone()
                if existing:
                    new_hits = int(existing["hits"]) + 1
                    new_hint = hint_clean or existing["fix_hint"]
                    new_err = err_clean if len(err_clean) >= len(existing["error_summary"]) else existing["error_summary"]
                    new_score = min(float(existing["reward_score"]), float(reward_score))
                    conn.execute(
                        """
                        UPDATE mistake_records
                        SET hits = ?, fix_hint = ?, error_summary = ?, failed_path = ?,
                            reward_score = ?, updated_at = ?, worker = ?, provider = ?, model = ?
                        WHERE id = ?
                        """,
                        (
                            new_hits,
                            new_hint,
                            new_err,
                            failed_clean,
                            new_score,
                            now,
                            worker,
                            provider,
                            model,
                            int(existing["id"]),
                        ),
                    )
                    conn.commit()
                    self._invalidate_cache()
                    return int(existing["id"])

                cur = conn.execute(
                    """
                    INSERT INTO mistake_records (
                        prompt, prompt_norm, task_mode, worker, provider, model,
                        failed_path, error_signature, error_summary, fix_hint,
                        reward_score, hits, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        prompt_clean[:1200],
                        prompt_norm,
                        task_mode or "general",
                        worker or "Agent-A",
                        provider or "",
                        model or "",
                        _compact(failed_path, 260),
                        err_sig,
                        err_clean,
                        _compact(fix_hint, 300),
                        max(0.0, min(1.0, float(reward_score))),
                        now,
                        now,
                    ),
                )
                conn.commit()
                self._invalidate_cache()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def _build_tfidf_vectors(self, docs: list[str]) -> tuple[dict[str, float], list[dict[str, float]]]:
        """Lightweight pure-Python unigram+bigram IDF-weighted unit vectors (zero sklearn import)."""
        n_docs = len(docs)
        doc_terms: list[list[str]] = []
        df: Counter[str] = Counter()

        for doc in docs:
            toks = _stemmed_text(doc).split()
            terms = list(toks)
            if len(toks) >= 2:
                terms.extend(f"{toks[i]}_{toks[i + 1]}" for i in range(len(toks) - 1))
            doc_terms.append(terms)
            for t in set(terms):
                df[t] += 1

        idf = {t: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0 for t, freq in df.items()}
        vectors: list[dict[str, float]] = []
        for terms in doc_terms:
            tf = Counter(terms)
            vec: dict[str, float] = {}
            norm_sq = 0.0
            for t, count in tf.items():
                w = (1.0 + math.log(count)) * idf.get(t, 1.0)
                vec[t] = w
                norm_sq += w * w
            inv_norm = 1.0 / math.sqrt(norm_sq) if norm_sq > 0 else 0.0
            vectors.append({t: w * inv_norm for t, w in vec.items()} if inv_norm else {})
        return idf, vectors

    def _compute_similarities(
        self,
        query: str,
        docs: list[str],
        *,
        cached_idf: Optional[dict[str, float]] = None,
        cached_vectors: Optional[list[dict[str, float]]] = None,
        cached_tokens: Optional[list[set[str]]] = None,
    ) -> list[float]:
        if not docs or not (query or "").strip():
            return [0.0] * len(docs)

        q_stem_list = _stemmed_text(query).split()
        q_toks = set(q_stem_list)
        if not q_toks:
            return [0.0] * len(docs)

        q_terms = list(q_stem_list)
        if len(q_stem_list) >= 2:
            q_terms.extend(f"{q_stem_list[i]}_{q_stem_list[i + 1]}" for i in range(len(q_stem_list) - 1))

        if cached_idf is not None and cached_vectors is not None and len(cached_vectors) == len(docs):
            idf, vectors = cached_idf, cached_vectors
        else:
            idf, vectors = self._build_tfidf_vectors(docs)

        default_idf = math.log(1.0 + len(docs)) + 1.0
        q_tf = Counter(q_terms)
        q_vec: dict[str, float] = {}
        q_norm_sq = 0.0
        for t, count in q_tf.items():
            w = (1.0 + math.log(count)) * idf.get(t, default_idf)
            q_vec[t] = w
            q_norm_sq += w * w
        q_inv_norm = 1.0 / math.sqrt(q_norm_sq) if q_norm_sq > 0 else 0.0
        if not q_inv_norm:
            return [0.0] * len(docs)
        q_unit = {t: w * q_inv_norm for t, w in q_vec.items()}

        results: list[float] = []
        for idx, d_vec in enumerate(vectors):
            cosine = 0.0
            if d_vec:
                for t, qw in q_unit.items():
                    dw = d_vec.get(t)
                    if dw:
                        cosine += qw * dw
            d_toks = cached_tokens[idx] if cached_tokens is not None else _extract_tokens(docs[idx])
            union = len(q_toks | d_toks)
            jaccard = (len(q_toks & d_toks) / union) if union else 0.0
            results.append(max(cosine, 0.85 * jaccard) if cosine < 0.01 else (0.60 * cosine + 0.40 * jaccard))
        return results

    def _load_cached_mistakes(self) -> tuple[list[dict[str, Any]], dict[str, float], list[dict[str, float]]]:
        with self._lock:
            if (
                self._cache_rows is not None
                and self._cache_idf is not None
                and self._cache_vectors is not None
            ):
                return self._cache_rows, self._cache_idf, self._cache_vectors
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, prompt, task_mode, worker, failed_path,
                           error_signature, error_summary, fix_hint, hits
                    FROM mistake_records
                    ORDER BY updated_at DESC
                    LIMIT 300
                    """
                ).fetchall()
            finally:
                conn.close()
            items: list[dict[str, Any]] = []
            docs: list[str] = []
            for r in rows:
                d = dict(r)
                d["_tokens"] = _extract_tokens(str(d["prompt"]))
                items.append(d)
                docs.append(str(d["prompt"]).strip())
            idf, vectors = self._build_tfidf_vectors(docs) if docs else ({}, [])
            self._cache_rows = items
            self._cache_idf = idf
            self._cache_vectors = vectors
            return items, idf, vectors

    def _matching_positive_exemplars(self, query: str, *, limit: int = 2, min_sim: float = 0.35) -> list[dict[str, Any]]:
        if not query:
            return []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT prompt, task_mode, provider, model, response_excerpt, hits FROM positive_exemplars ORDER BY updated_at DESC LIMIT 120"
                ).fetchall()
            finally:
                conn.close()
        if not rows:
            return []
        docs = [str(r["prompt"]).strip() for r in rows]
        sims = self._compute_similarities(query, docs)
        hits: list[tuple[float, dict[str, Any]]] = []
        for row, sim in zip(rows, sims):
            if sim >= min_sim:
                hits.append((sim, {**dict(row), "similarity": round(float(sim), 3)}))
        hits.sort(key=lambda item: item[0], reverse=True)
        return [item for _, item in hits[:limit]]

    def retrieve_avoidance_guidance(
        self,
        objective: str,
        *,
        task_mode: Optional[str] = None,
        worker: Optional[str] = None,
        top_k: int = 3,
        min_sim: float = 0.20,
    ) -> dict[str, Any]:
        """Find past mistakes & proven positive exemplars from similar prompts and format concise guardrails."""
        query = (objective or "").strip()
        if not query:
            return {"matches": [], "positive_matches": [], "guidance_text": "", "count": 0}

        rows, idf, vectors = self._load_cached_mistakes()
        matches: list[MistakeMatch] = []
        if rows:
            docs = [str(r["prompt"]).strip() for r in rows]
            cached_tokens = [r["_tokens"] for r in rows]
            sims = self._compute_similarities(
                query,
                docs,
                cached_idf=idf,
                cached_vectors=vectors,
                cached_tokens=cached_tokens,
            )

            scored: list[tuple[float, MistakeMatch]] = []
            for row, sim in zip(rows, sims):
                if sim < min_sim:
                    continue
                # Mildly boost same task_mode / same worker / recurring mistakes
                rank = sim * (1.0 + 0.12 * math.log1p(int(row["hits"])))
                if task_mode and row["task_mode"] == task_mode:
                    rank *= 1.08
                if worker and row["worker"] == worker:
                    rank *= 1.04
                scored.append(
                    (
                        rank,
                        MistakeMatch(
                            id=int(row["id"]),
                            prompt=str(row["prompt"]),
                            error_signature=str(row["error_signature"]),
                            error_summary=str(row["error_summary"]),
                            failed_path=str(row["failed_path"]),
                            fix_hint=str(row["fix_hint"]),
                            similarity=round(float(sim), 3),
                            hits=int(row["hits"]),
                            worker=str(row["worker"]),
                            task_mode=str(row["task_mode"]),
                        ),
                    )
                )

            scored.sort(key=lambda item: item[0], reverse=True)
            matches = [m for _, m in scored[: max(1, top_k)]]

        positive_matches = self._matching_positive_exemplars(query, limit=2, min_sim=max(0.35, min_sim))
        if not matches and not positive_matches:
            return {"matches": [], "positive_matches": [], "guidance_text": "", "count": 0}

        lines: list[str] = []
        if matches:
            lines.append("## Past Issues to Avoid")
            for idx, m in enumerate(matches, 1):
                avoid_part = f" Avoid `{m.failed_path}`." if m.failed_path else ""
                hint_part = f" Instead: {m.fix_hint}" if m.fix_hint else ""
                seen_part = f" (seen {m.hits}x)" if m.hits > 1 else ""
                lines.append(
                    f"{idx}. [{m.error_signature}{seen_part}] Previous error: {_compact(m.error_summary, 160)}.{avoid_part}{hint_part}"
                )
        if positive_matches:
            lines.append("## Proven Patterns Liked by Operator")
            for idx, p in enumerate(positive_matches, 1):
                lines.append(
                    f"{idx}. Similar successful approach ({p.get('provider') or 'agent'}): {_compact(str(p.get('response_excerpt') or ''), 160)}"
                )
        return {
            "matches": [m.to_dict() for m in matches],
            "positive_matches": positive_matches,
            "guidance_text": "\n".join(lines),
            "count": len(matches),
        }

    # ------------------------------------------------------------------
    # Preference pairs (SQLite + JSONL matching train_reward_orpo.py)
    # ------------------------------------------------------------------

    def record_preference_pair(
        self,
        prompt: str,
        chosen: str,
        rejected: str,
        *,
        source: str = "runtime",
        worker: str = "",
        provider: str = "",
        model: str = "",
        reward_chosen: Optional[float] = None,
        reward_rejected: Optional[float] = None,
        run_id: str = "",
        comparison_basis: Optional[str] = None,
    ) -> int:
        res = self.insert_validated_preference_pair(
            prompt=prompt,
            chosen=chosen,
            rejected=rejected,
            source=source,
            comparison_basis=comparison_basis or source,
            worker=worker,
            provider=provider,
            model=model,
            reward_chosen=reward_chosen,
            reward_rejected=reward_rejected,
            run_id=run_id,
        )
        return int(res.get("pair_id") or -1)

    def insert_validated_preference_pair(
        self,
        *,
        prompt: str,
        chosen: str,
        rejected: str,
        source: str = "runtime",
        comparison_basis: str = "user_correction",
        worker: str = "",
        provider: str = "",
        model: str = "",
        reward_chosen: Optional[float] = None,
        reward_rejected: Optional[float] = None,
        run_id: str = "",
    ) -> dict[str, Any]:
        ok, err_reason, cleaned = validate_preference_record(
            prompt,
            chosen,
            rejected,
            comparison_basis=comparison_basis,
        )
        if not ok:
            return {"inserted": False, "duplicate": False, "pair_id": -1, "error": err_reason}

        p = cleaned["prompt"][:2000]
        c = cleaned["chosen"][:8000]
        r = cleaned["rejected"][:8000]
        c_hash = cleaned["content_hash"]
        p_group = cleaned["prompt_group_hash"]
        now = _utc_now()

        with self._lock:
            conn = self._connect()
            try:
                dup = conn.execute(
                    "SELECT id, split FROM preference_pairs WHERE content_hash = ? LIMIT 1",
                    (c_hash,),
                ).fetchone()
                if dup:
                    return {
                        "inserted": False,
                        "duplicate": True,
                        "pair_id": int(dup["id"]),
                        "split": dup["split"],
                    }

                existing_group = conn.execute(
                    "SELECT split FROM preference_pairs WHERE prompt_group_hash = ? LIMIT 1",
                    (p_group,),
                ).fetchone()
                split = existing_group["split"] if existing_group else deterministic_split_for_prompt_hash(p_group)

                cur = conn.execute(
                    """
                    INSERT INTO preference_pairs (
                        prompt, chosen, rejected, source, worker, provider, model,
                        reward_chosen, reward_rejected, run_id, content_hash,
                        prompt_group_hash, split, comparison_basis, validated, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        p,
                        c,
                        r,
                        source,
                        worker,
                        provider,
                        model,
                        reward_chosen,
                        reward_rejected,
                        run_id,
                        c_hash,
                        p_group,
                        split,
                        cleaned["comparison_basis"],
                        now,
                    ),
                )
                conn.commit()
                pair_id = int(cur.lastrowid)
            finally:
                conn.close()

        # Append redacted JSONL compatible with model/Prismspace_model/orpo/train_reward_orpo.py
        record = {
            "prompt": p,
            "chosen": c,
            "rejected": r,
            "source": source,
            "comparison_basis": cleaned["comparison_basis"],
            "split": split,
            "content_hash": c_hash,
            "prompt_group_hash": p_group,
            "worker": worker,
            "provider": provider,
            "model": model,
            "reward_chosen": reward_chosen,
            "reward_rejected": reward_rejected,
            "run_id": run_id,
            "recorded_at": now,
        }
        try:
            self.pref_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                with self.pref_jsonl_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            LOG.warning("Could not append ORPO preference JSONL: %s", exc)

        return {
            "inserted": True,
            "duplicate": False,
            "pair_id": pair_id,
            "split": split,
            "content_hash": c_hash,
        }

    # ------------------------------------------------------------------
    # Reward scoring
    # ------------------------------------------------------------------

    def score_response(
        self,
        objective: str,
        response: str,
        *,
        task_mode: str = "general",
        tool_errors: int = 0,
        workspace_checks_passed: Optional[bool] = None,
        run_id: Optional[str] = None,
        worker: str = "Agent-D",
        node: str = "validate_node",
        pass_threshold: float = 0.45,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Score a candidate response using lightweight hybrid_local reward signals."""
        text = (response or "").strip()
        issues: list[str] = []
        heuristic = 0.72

        if not text:
            heuristic = 0.0
            issues.append("Output is empty.")
        elif len(text) < 20:
            heuristic -= 0.42
            issues.append("Output is too short to satisfy the request.")
        elif len(text) >= 120:
            heuristic += 0.06

        lower = text.lower()
        # Protocol / error signals
        if lower.startswith("error:") or "error during tool execution" in lower or "error during hallucination correction" in lower:
            heuristic -= 0.48
            issues.append("Final response returned an execution error.")
        if "tool_use_failed" in lower:
            heuristic -= 0.35
            issues.append("Malformed tool call triggered `tool_use_failed`.")
        if re.search(r"error code:\s*[45]\d{2}|request failed\s*\([45]\d{2}\)", lower):
            heuristic -= 0.40
            issues.append("Response reports an HTTP API failure.")
        if "[warning: model failed to follow tool call instructions" in lower:
            heuristic -= 0.28
            issues.append("Agent failed to execute required tools.")
        if "traceback (most recent call last)" in lower:
            heuristic -= 0.25
            issues.append("Response contains an unhandled Python traceback.")
        if re.search(r"unsupported parameter\(s\)", lower):
            heuristic -= 0.35
            issues.append("Request used an unsupported provider parameter.")

        # Unclosed markdown code fence check
        if text.count("```") % 2 == 1:
            heuristic -= 0.14
            issues.append("Response appears truncated (unclosed code fence).")

        # Tool errors accumulated during the run
        if tool_errors > 0:
            penalty = min(0.28, 0.08 * tool_errors)
            heuristic -= penalty
            issues.append(f"{tool_errors} tool error(s) occurred during execution.")

        # Workspace verification signal (strongest ground truth for coding tasks)
        if workspace_checks_passed is True:
            heuristic += 0.16
        elif workspace_checks_passed is False:
            heuristic -= 0.28
            issues.append("Workspace checks/tests failed.")

        # Compare against stored mistakes for similar prompts
        avoidance = self.retrieve_avoidance_guidance(objective, task_mode=task_mode, top_k=3)
        matched = avoidance["matches"]
        repeated_mistake = False
        for m in matched:
            sig = m["error_signature"]
            sig_base = sig.split(":")[0]
            if sig_base and sig_base not in {"err", "unknown"}:
                if extract_error_signature(text) == sig:
                    heuristic -= 0.22
                    repeated_mistake = True
                    issues.append(f"Repeats past mistake `{sig}` from a similar prompt.")
                    break
            fp = (m.get("failed_path") or "").strip().lower()
            if fp and len(fp) >= 6 and fp in lower and ("error" in lower or "failed" in lower):
                heuristic -= 0.15
                repeated_mistake = True
                issues.append(f"Repeats failing path `{m['failed_path']}`.")
                break

        heuristic = max(0.0, min(1.0, heuristic))
        final_score = round(heuristic, 4)
        mode = "hybrid_local"

        passed = bool(final_score >= pass_threshold and not repeated_mistake)

        # Actionable retry feedback
        feedback_lines: list[str] = []
        if issues:
            feedback_lines.append("Quality check notes:")
            for iss in issues[:4]:
                feedback_lines.append(f"- {iss}")
        if avoidance["guidance_text"] and not passed:
            feedback_lines.append(avoidance["guidance_text"])
        feedback = "\n".join(feedback_lines)

        if persist:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO run_rewards (
                            run_id, worker, node, mode, score, passed, issues_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id or "",
                            worker or "",
                            node or "",
                            mode,
                            final_score,
                            1 if passed else 0,
                            json.dumps(issues, ensure_ascii=False),
                            _utc_now(),
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()
                self._invalidate_cache()

        return {
            "score": final_score,
            "heuristic_score": round(heuristic, 4),
            "passed": passed,
            "mode": mode,
            "issues": issues,
            "feedback": feedback,
            "matched_mistakes": matched,
        }

    # ------------------------------------------------------------------
    # End-of-run outcome & user feedback
    # ------------------------------------------------------------------

    def record_run_outcome(
        self,
        run_id: str,
        objective: str,
        status: str,
        result: str,
        *,
        task_mode: str = "general",
        provider: str = "",
        model: str = "",
        reward_score: Optional[float] = None,
        failed_attempts: Optional[list[dict[str, str]]] = None,
        worker: str = "Agent-D",
        tool_errors: int = 0,
        workspace_checks_passed: Optional[bool] = None,
    ) -> dict[str, Any]:
        """
        Evaluate run outcome using deterministic checks first, record run_ended trace,
        store mistakes on failures, and ONLY create ORPO preference pairs when there is
        a defensible verified comparison (never auto-creating pairs from unverified failures).
        """
        created_pairs = 0
        recorded_mistake_id: Optional[int] = None
        outcome_lower = (status or "").lower()
        res_text = redact_sensitive_text((result or "").strip(), max_chars=8000)

        eval_result = self.evaluate_run(
            run_id=run_id,
            objective=objective,
            response=res_text,
            status=outcome_lower,
            tool_errors=tool_errors,
            workspace_checks_passed=workspace_checks_passed,
        )

        self.record_trace_event(
            run_id=run_id,
            event_type="run_ended",
            worker=worker,
            provider=provider,
            model=model,
            status=outcome_lower or "unknown",
            input_summary=objective,
            output_summary=res_text,
            error_text=res_text if outcome_lower in {"failed", "error"} else "",
            metadata={"evaluation_passed": eval_result["passed"], "evaluation_score": eval_result["score"]},
        )

        if outcome_lower in {"failed", "error"} or res_text.startswith("Error:"):
            recorded_mistake_id = self.record_mistake(
                objective,
                res_text or f"Run ended with status `{status}`.",
                task_mode=task_mode,
                worker=worker,
                provider=provider,
                model=model,
                failed_path=f"{provider}/{model}" if provider or model else "",
                reward_score=reward_score if reward_score is not None else 0.15,
            )
            return {
                "mistake_id": recorded_mistake_id,
                "preference_pairs_created": 0,
                "evaluation": eval_result,
            }

        if outcome_lower == "completed" and res_text and eval_result["passed"]:
            # Pair verified successful output only against actual rejected candidate responses from retries
            for attempt in (failed_attempts or []):
                rejected = redact_sensitive_text((attempt.get("rejected") or "").strip(), max_chars=6000)
                if not rejected or rejected == res_text:
                    continue
                res = self.insert_validated_preference_pair(
                    prompt=objective,
                    chosen=res_text,
                    rejected=rejected,
                    source="self_correction",
                    comparison_basis="verified_retry_contrast",
                    worker=attempt.get("worker") or worker,
                    provider=provider,
                    model=model,
                    reward_chosen=eval_result["score"],
                    reward_rejected=float(attempt.get("reward_score", 0.25)),
                    run_id=run_id,
                )
                if res.get("inserted"):
                    created_pairs += 1

            # Update fix hints on similar past mistakes without fabricating preference pairs
            matches = self.retrieve_avoidance_guidance(
                objective, task_mode=task_mode, top_k=2, min_sim=0.35
            )["matches"]
            fix_summary = redact_sensitive_text(
                f"Succeeded via {provider}/{model}: {_compact(res_text, 140)}",
                max_chars=280,
            )
            with self._lock:
                conn = self._connect()
                try:
                    for m in matches:
                        if not m.get("fix_hint"):
                            conn.execute(
                                "UPDATE mistake_records SET fix_hint = ?, updated_at = ? WHERE id = ?",
                                (fix_summary, _utc_now(), int(m["id"])),
                            )
                    conn.commit()
                finally:
                    conn.close()
                self._invalidate_cache()

        return {
            "mistake_id": recorded_mistake_id,
            "preference_pairs_created": created_pairs,
            "evaluation": eval_result,
        }

    def record_user_feedback(
        self,
        prompt: str,
        rating: str,
        *,
        run_id: str = "",
        note: str = "",
        chosen: str = "",
        rejected: str = "",
        task_mode: str = "general",
        worker: str = "Agent-D",
        provider: str = "",
        model: str = "",
    ) -> dict[str, Any]:
        """Record explicit operator feedback + provenance; create preference pair only when chosen vs rejected exists."""
        normalized = (rating or "").strip().lower()
        if normalized not in {"good", "bad"}:
            raise ValueError("rating must be 'good' or 'bad'")

        clean_note = redact_sensitive_text(note.strip(), max_chars=400)
        clean_chosen = redact_sensitive_text(chosen.strip(), max_chars=8000)
        clean_rejected = redact_sensitive_text(rejected.strip(), max_chars=8000)

        if run_id:
            self.evaluate_run(
                run_id=run_id,
                objective=prompt,
                response=clean_chosen or clean_rejected,
                status="completed" if normalized == "good" else "failed",
                user_rating=normalized,
                user_note=clean_note,
            )
            self.record_trace_event(
                run_id=run_id,
                event_type="user_feedback",
                worker=worker,
                provider=provider,
                model=model,
                status=normalized,
                input_summary=prompt,
                output_summary=clean_note or clean_chosen or clean_rejected,
                metadata={"rating": normalized},
            )

        if normalized == "bad":
            err_text = clean_note or _compact(clean_rejected, 260) or "Flagged as incorrect/unhelpful by operator."
            mid = self.record_mistake(
                prompt,
                err_text,
                task_mode=task_mode,
                worker=worker,
                provider=provider,
                model=model,
                failed_path=f"user_flagged:{provider}/{model}" if provider else "user_flagged",
                fix_hint=f"Avoid repeating: {_compact(clean_note, 160)}" if clean_note else "",
                reward_score=0.1,
            )
            # If no explicit chosen contrast was supplied, check if a prior positively rated response exists for this prompt
            if not clean_chosen and clean_rejected:
                p_norm = _normalize_text(prompt)
                with self._lock:
                    conn = self._connect()
                    try:
                        pos_row = conn.execute(
                            "SELECT response_excerpt FROM positive_exemplars WHERE prompt_norm = ? ORDER BY updated_at DESC LIMIT 1",
                            (p_norm,),
                        ).fetchone()
                        if pos_row and pos_row["response_excerpt"]:
                            clean_chosen = str(pos_row["response_excerpt"])
                    finally:
                        conn.close()
            pair_res: dict[str, Any] = {"inserted": False, "pair_id": -1}
            if clean_chosen and clean_rejected and clean_chosen != clean_rejected:
                pair_res = self.insert_validated_preference_pair(
                    prompt=prompt,
                    chosen=clean_chosen,
                    rejected=clean_rejected,
                    source="user_feedback",
                    comparison_basis="user_correction",
                    worker=worker,
                    provider=provider,
                    model=model,
                    reward_chosen=0.9,
                    reward_rejected=0.1,
                    run_id=run_id,
                )
            return {
                "ok": True,
                "rating": "bad",
                "mistake_id": mid,
                "preference_pair_id": pair_res["pair_id"] if pair_res.get("inserted") else None,
                "preference_split": pair_res.get("split"),
                "preference_error": pair_res.get("error"),
            }

        # rating == "good": store positive exemplar and pair against any prior real bad output on the same prompt
        now_iso = _utc_now()
        p_norm = _normalize_text(prompt)
        if clean_chosen and len(clean_chosen) >= 12:
            with self._lock:
                conn = self._connect()
                try:
                    existing_pos = conn.execute(
                        "SELECT id, hits FROM positive_exemplars WHERE prompt_norm = ? ORDER BY id DESC LIMIT 1",
                        (p_norm,),
                    ).fetchone()
                    if existing_pos:
                        conn.execute(
                            """
                            UPDATE positive_exemplars
                            SET response_excerpt = ?, provider = ?, model = ?, worker = ?, hits = ?, updated_at = ?, run_id = ?
                            WHERE id = ?
                            """,
                            (
                                clean_chosen,
                                str(provider or ""),
                                str(model or ""),
                                str(worker or "Agent-D"),
                                int(existing_pos["hits"] or 1) + 1,
                                now_iso,
                                str(run_id or ""),
                                int(existing_pos["id"]),
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO positive_exemplars (
                                prompt, prompt_norm, task_mode, worker, provider, model,
                                response_excerpt, reward_score, hits, run_id, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1.0, 1, ?, ?, ?)
                            """,
                            (
                                redact_sensitive_text(prompt, max_chars=2000),
                                p_norm,
                                str(task_mode or "general"),
                                str(worker or "Agent-D"),
                                str(provider or ""),
                                str(model or ""),
                                clean_chosen,
                                str(run_id or ""),
                                now_iso,
                                now_iso,
                            ),
                        )
                    conn.commit()
                finally:
                    conn.close()

        if clean_chosen and not clean_rejected:
            # Look up an actual prior rejected/failed response for this prompt (never a synthetic placeholder)
            with self._lock:
                conn = self._connect()
                try:
                    bad_trace = conn.execute(
                        """
                        SELECT rt.output_summary
                        FROM run_traces rt
                        JOIN run_summaries rs ON rs.run_id = rt.run_id
                        WHERE rs.run_id != ?
                          AND LOWER(TRIM(rs.objective)) = LOWER(TRIM(?))
                          AND rt.event_type IN ('run_ended', 'user_feedback')
                          AND rt.status IN ('bad', 'failed', 'error')
                          AND LENGTH(TRIM(rt.output_summary)) >= 16
                        ORDER BY rt.id DESC LIMIT 1
                        """,
                        (str(run_id or ""), prompt),
                    ).fetchone()
                    if bad_trace and bad_trace["output_summary"]:
                        clean_rejected = str(bad_trace["output_summary"]).strip()
                    else:
                        bad_m = conn.execute(
                            """
                            SELECT error_summary FROM mistake_records
                            WHERE prompt_norm = ? AND LENGTH(TRIM(error_summary)) >= 24
                            ORDER BY updated_at DESC LIMIT 1
                            """,
                            (p_norm,),
                        ).fetchone()
                        if bad_m and bad_m["error_summary"]:
                            cand_rej = str(bad_m["error_summary"]).strip()
                            if not cand_rej.lower().startswith(("flag", "error:", "previous failed")):
                                clean_rejected = cand_rej
                finally:
                    conn.close()

        pair_res = {"inserted": False, "pair_id": -1}
        if clean_chosen and clean_rejected and clean_chosen != clean_rejected:
            pair_res = self.insert_validated_preference_pair(
                prompt=prompt,
                chosen=clean_chosen,
                rejected=clean_rejected,
                source="user_feedback",
                comparison_basis="user_pair",
                worker=worker,
                provider=provider,
                model=model,
                reward_chosen=0.95,
                reward_rejected=0.2,
                run_id=run_id,
            )
        return {
            "ok": True,
            "rating": "good",
            "mistake_id": None,
            "positive_saved": bool(clean_chosen and len(clean_chosen) >= 12),
            "preference_pair_id": pair_res["pair_id"] if pair_res.get("inserted") else None,
            "preference_split": pair_res.get("split"),
            "preference_error": pair_res.get("error"),
        }

    # ------------------------------------------------------------------
    # Inspection helpers
    # ------------------------------------------------------------------

    def list_mistakes(self, query: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, prompt, task_mode, worker, provider, model,
                           failed_path, error_signature, error_summary, fix_hint,
                           reward_score, hits, created_at, updated_at
                    FROM mistake_records
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (300 if query else safe_limit,),
                ).fetchall()
            finally:
                conn.close()

        items = [dict(r) for r in rows]
        if query and query.strip():
            sims = self._compute_similarities(
                query.strip(),
                [f"{it['prompt']} {it['error_signature']} {it['error_summary']}" for it in items],
            )
            ranked = sorted(
                zip(sims, items),
                key=lambda x: x[0],
                reverse=True,
            )
            items = [{**it, "similarity": round(float(sim), 3)} for sim, it in ranked if sim >= 0.08][:safe_limit]
        return items

    def list_preferences(self, limit: int = 20, *, split: Optional[str] = None) -> list[dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                if split in {"train", "validation", "holdout"}:
                    rows = conn.execute(
                        """
                        SELECT id, prompt, chosen, rejected, source, comparison_basis, split,
                               validated, content_hash, prompt_group_hash, worker, provider,
                               model, reward_chosen, reward_rejected, run_id, created_at
                        FROM preference_pairs
                        WHERE split = ? AND validated = 1
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (split, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, prompt, chosen, rejected, source, comparison_basis, split,
                               validated, content_hash, prompt_group_hash, worker, provider,
                               model, reward_chosen, reward_rejected, run_id, created_at
                        FROM preference_pairs
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (safe_limit,),
                    ).fetchall()
            finally:
                conn.close()
        return [
            {
                **dict(r),
                "prompt": redact_sensitive_text(r["prompt"]),
                "chosen": redact_sensitive_text(r["chosen"]),
                "rejected": redact_sensitive_text(r["rejected"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Structured Trace Capture (bounded, redacted, step-ordered)
    # ------------------------------------------------------------------

    def record_trace_event(
        self,
        run_id: str,
        event_type: str,
        *,
        worker: str = "",
        provider: str = "",
        model: str = "",
        tool_name: str = "",
        status: str = "",
        input_summary: str = "",
        output_summary: str = "",
        error_text: str = "",
        latency_ms: Optional[float] = None,
        tokens_input: Optional[int] = None,
        tokens_output: Optional[int] = None,
        cost_usd: Optional[float] = None,
        metadata: Optional[dict[str, Any]] = None,
        task_mode: str = "general",
        ts: Optional[str] = None,
    ) -> dict[str, Any]:
        clean_run_id = str(run_id or "").strip()
        if not clean_run_id:
            raise ValueError("run_id is required for trace recording")
        now = ts or _utc_now()
        clean_in = redact_sensitive_text(input_summary, max_chars=1200)
        clean_out = redact_sensitive_text(output_summary, max_chars=1200)
        clean_err = redact_sensitive_text(error_text, max_chars=600)
        clean_meta = redact_payload(metadata or {})
        meta_json = json.dumps(clean_meta, ensure_ascii=False)

        t_in = int(tokens_input) if isinstance(tokens_input, (int, float)) else None
        t_out = int(tokens_output) if isinstance(tokens_output, (int, float)) else None
        c_usd = float(cost_usd) if isinstance(cost_usd, (int, float)) else None
        lat = round(float(latency_ms), 2) if isinstance(latency_ms, (int, float)) else None

        with self._lock:
            conn = self._connect()
            try:
                seq_row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM run_traces WHERE run_id = ?",
                    (clean_run_id,),
                ).fetchone()
                next_seq = int(seq_row[0] or 0) + 1

                conn.execute(
                    """
                    INSERT INTO run_traces (
                        run_id, seq, ts, event_type, worker, provider, model, tool_name,
                        status, input_summary, output_summary, error_text, latency_ms,
                        tokens_input, tokens_output, cost_usd, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_run_id,
                        next_seq,
                        now,
                        str(event_type or "event"),
                        str(worker or ""),
                        str(provider or ""),
                        str(model or ""),
                        str(tool_name or ""),
                        str(status or ""),
                        clean_in,
                        clean_out,
                        clean_err,
                        lat,
                        t_in,
                        t_out,
                        c_usd,
                        meta_json,
                    ),
                )

                existing_sum = conn.execute(
                    "SELECT * FROM run_summaries WHERE run_id = ?",
                    (clean_run_id,),
                ).fetchone()
                is_tool_call = 1 if event_type == "tool_call" else 0
                is_tool_err = 1 if (event_type == "tool_result" and status == "error") else 0
                is_retry = 1 if event_type == "retry" else 0

                if existing_sum is None:
                    objective_text = clean_in if event_type == "run_started" else ""
                    conn.execute(
                        """
                        INSERT INTO run_summaries (
                            run_id, objective, status, provider, model, task_mode,
                            started_at, ended_at, duration_ms, tokens_input, tokens_output,
                            cost_usd, tool_calls, tool_errors, retries, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            clean_run_id,
                            objective_text,
                            status or ("running" if event_type == "run_started" else "unknown"),
                            str(provider or ""),
                            str(model or ""),
                            str(task_mode or "general"),
                            now,
                            now if event_type == "run_ended" else None,
                            lat if event_type == "run_ended" else None,
                            t_in,
                            t_out,
                            c_usd,
                            is_tool_call,
                            is_tool_err,
                            is_retry,
                            now,
                        ),
                    )
                else:
                    sum_t_in = existing_sum["tokens_input"]
                    if t_in is not None:
                        sum_t_in = (int(sum_t_in) if sum_t_in is not None else 0) + t_in
                    sum_t_out = existing_sum["tokens_output"]
                    if t_out is not None:
                        sum_t_out = (int(sum_t_out) if sum_t_out is not None else 0) + t_out
                    sum_cost = existing_sum["cost_usd"]
                    if c_usd is not None:
                        sum_cost = round((float(sum_cost) if sum_cost is not None else 0.0) + c_usd, 6)

                    duration_ms = existing_sum["duration_ms"]
                    ended_at = existing_sum["ended_at"]
                    if event_type == "run_ended":
                        ended_at = now
                        if lat is not None:
                            duration_ms = lat
                        elif existing_sum["started_at"]:
                            try:
                                dt0 = datetime.fromisoformat(str(existing_sum["started_at"]).replace("Z", "+00:00"))
                                dt1 = datetime.fromisoformat(now.replace("Z", "+00:00"))
                                duration_ms = round(max(0.0, (dt1 - dt0).total_seconds() * 1000.0), 2)
                            except Exception:
                                pass

                    new_status = status if (event_type in {"run_ended", "run_started"} and status) else existing_sum["status"]
                    new_obj = existing_sum["objective"] or (clean_in if event_type == "run_started" else "")
                    conn.execute(
                        """
                        UPDATE run_summaries
                        SET objective = ?, status = ?, provider = COALESCE(NULLIF(?, ''), provider),
                            model = COALESCE(NULLIF(?, ''), model), ended_at = ?, duration_ms = ?,
                            tokens_input = ?, tokens_output = ?, cost_usd = ?,
                            tool_calls = tool_calls + ?, tool_errors = tool_errors + ?,
                            retries = retries + ?, updated_at = ?
                        WHERE run_id = ?
                        """,
                        (
                            new_obj,
                            new_status,
                            str(provider or ""),
                            str(model or ""),
                            ended_at,
                            duration_ms,
                            sum_t_in,
                            sum_t_out,
                            sum_cost,
                            is_tool_call,
                            is_tool_err,
                            is_retry,
                            now,
                            clean_run_id,
                        ),
                    )

                # Enforce bounded trace retention by keeping most recent MAX_TRACE_RUNS
                if event_type == "run_started":
                    stale = conn.execute(
                        """
                        SELECT run_id FROM run_summaries
                        ORDER BY started_at DESC
                        LIMIT -1 OFFSET ?
                        """,
                        (MAX_TRACE_RUNS,),
                    ).fetchall()
                    for row in stale:
                        old_rid = row["run_id"]
                        conn.execute("DELETE FROM run_traces WHERE run_id = ?", (old_rid,))
                        conn.execute("DELETE FROM run_summaries WHERE run_id = ?", (old_rid,))

                conn.commit()
            finally:
                conn.close()

        return {"run_id": clean_run_id, "seq": next_seq, "ts": now, "event_type": event_type}

    def get_run_trace(self, run_id: str) -> dict[str, Any]:
        clean_run_id = str(run_id or "").strip()
        with self._lock:
            conn = self._connect()
            try:
                summary_row = conn.execute(
                    "SELECT * FROM run_summaries WHERE run_id = ?",
                    (clean_run_id,),
                ).fetchone()
                trace_rows = conn.execute(
                    "SELECT * FROM run_traces WHERE run_id = ? ORDER BY seq ASC, id ASC",
                    (clean_run_id,),
                ).fetchall()
                eval_rows = conn.execute(
                    "SELECT * FROM run_evaluations WHERE run_id = ? ORDER BY id DESC",
                    (clean_run_id,),
                ).fetchall()
            finally:
                conn.close()

        steps = []
        for r in trace_rows:
            meta: dict[str, Any] = {}
            try:
                parsed_meta = json.loads(r["metadata_json"] or "{}")
                meta = parsed_meta if isinstance(parsed_meta, dict) else {}
            except Exception:
                meta = {}
            steps.append({
                "seq": int(r["seq"]),
                "ts": r["ts"],
                "event_type": r["event_type"],
                "worker": r["worker"],
                "provider": r["provider"],
                "model": r["model"],
                "tool_name": r["tool_name"],
                "status": r["status"],
                "input_summary": redact_sensitive_text(r["input_summary"]),
                "output_summary": redact_sensitive_text(r["output_summary"]),
                "error_text": redact_sensitive_text(r["error_text"]),
                "latency_ms": r["latency_ms"],
                "tokens_input": r["tokens_input"],
                "tokens_output": r["tokens_output"],
                "cost_usd": r["cost_usd"],
                "metadata": meta,
            })

        evaluations = []
        for e in eval_rows:
            try:
                parsed_signals = json.loads(e["signals_json"] or "{}")
                signals = parsed_signals if isinstance(parsed_signals, dict) else {}
            except Exception:
                signals = {}
            evaluations.append({
                "id": int(e["id"]),
                "created_at": e["created_at"],
                "score": e["score"],
                "passed": bool(e["passed"]),
                "reason": redact_sensitive_text(e["reason"]),
                "evaluator": e["evaluator"],
                "evaluator_version": e["evaluator_version"],
                "provenance_kind": e["provenance_kind"],
                "signals": signals,
            })

        summary = dict(summary_row) if summary_row else None
        if summary:
            summary["objective"] = redact_sensitive_text(summary.get("objective"))
        return {
            "run_id": clean_run_id,
            "summary": summary,
            "steps": steps,
            "step_count": len(steps),
            "evaluations": evaluations,
            "latest_evaluation": evaluations[0] if evaluations else None,
            "telemetry_explicit_nulls": True,
        }

    def list_recent_traced_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT rs.*,
                           (SELECT COUNT(*) FROM run_traces rt WHERE rt.run_id = rs.run_id) AS trace_count
                    FROM run_summaries rs
                    ORDER BY rs.updated_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
                results = []
                for row in rows:
                    eval_row = conn.execute(
                        "SELECT * FROM run_evaluations WHERE run_id = ? ORDER BY id DESC LIMIT 1",
                        (row["run_id"],),
                    ).fetchone()
                    latest_eval = None
                    if eval_row:
                        try:
                            parsed_signals = json.loads(eval_row["signals_json"] or "{}")
                            signals = parsed_signals if isinstance(parsed_signals, dict) else {}
                        except Exception:
                            signals = {}
                        latest_eval = {
                            "score": eval_row["score"],
                            "passed": bool(eval_row["passed"]),
                            "reason": redact_sensitive_text(eval_row["reason"]),
                            "evaluator": eval_row["evaluator"],
                            "evaluator_version": eval_row["evaluator_version"],
                            "provenance_kind": eval_row["provenance_kind"],
                            "created_at": eval_row["created_at"],
                            "signals": signals,
                        }
                    item = dict(row)
                    item["objective"] = redact_sensitive_text(item.get("objective"), max_chars=240)
                    item["latest_evaluation"] = latest_eval
                    results.append(item)
            finally:
                conn.close()
        return results

    # ------------------------------------------------------------------
    # Structured Evaluation with Verifiable vs Subjective Provenance
    # ------------------------------------------------------------------

    def evaluate_run(
        self,
        *,
        run_id: str,
        objective: str = "",
        response: str = "",
        status: str = "",
        tool_errors: int = 0,
        workspace_checks_passed: Optional[bool] = None,
        policy_blocked: bool = False,
        user_rating: Optional[str] = None,
        user_note: str = "",
    ) -> dict[str, Any]:
        clean_run_id = str(run_id or "").strip()
        if not clean_run_id:
            raise ValueError("run_id is required for evaluation")

        now = _utc_now()
        if user_rating in {"good", "bad"}:
            passed = user_rating == "good"
            score = 1.0 if passed else 0.0
            evaluator = "user_feedback"
            evaluator_version = "1.0.0"
            provenance_kind = "user_feedback"
            reason = redact_sensitive_text(
                user_note or (
                    "Operator approved output as helpful/accurate."
                    if passed
                    else "Operator flagged output as incorrect or unhelpful."
                ),
                max_chars=300,
            )
            signals: dict[str, Any] = {
                "subjective_human_judgment": True,
                "rating": user_rating,
            }
        else:
            scored = self.score_response(
                objective or clean_run_id,
                response or "",
                tool_errors=tool_errors,
                workspace_checks_passed=workspace_checks_passed,
                run_id=clean_run_id,
                persist=False,
            )
            status_norm = (status or "").strip().lower()
            non_empty = len((response or "").strip()) >= 12
            checks_ok = workspace_checks_passed is not False
            status_ok = status_norm not in {"failed", "error", "cancelled"}
            deterministic_pass = bool(
                status_ok and checks_ok and not policy_blocked and non_empty and tool_errors == 0
            )
            # Combine verifiable pass with non-trivial heuristic guard
            passed = bool(deterministic_pass and scored["passed"])
            score = round(float(scored["score"] or 0.0), 4)
            evaluator = "deterministic_verifier"
            evaluator_version = "1.1.0"
            provenance_kind = "deterministic" if (workspace_checks_passed is not None or tool_errors > 0 or status_norm in {"failed", "error"}) else "hybrid_local"

            reasons: list[str] = []
            if not status_ok:
                reasons.append(f"terminal status={status_norm}")
            if workspace_checks_passed is False:
                reasons.append("workspace checks failed")
            if tool_errors > 0:
                reasons.append(f"{tool_errors} tool error(s)")
            if policy_blocked:
                reasons.append("policy/safety block triggered")
            if not non_empty:
                reasons.append("response empty or too brief")
            if not reasons:
                reasons.extend(scored.get("issues") or ["Verifiable runtime checks passed."])
            reason = redact_sensitive_text("; ".join(reasons[:4]), max_chars=320)
            signals = {
                "subjective_human_judgment": False,
                "status_ok": status_ok,
                "workspace_checks_passed": workspace_checks_passed,
                "tool_errors": int(tool_errors),
                "policy_blocked": bool(policy_blocked),
                "non_empty_output": non_empty,
                "heuristic_subscore": scored["score"],
                "issues": scored.get("issues") or [],
            }

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO run_evaluations (
                        run_id, created_at, score, passed, reason, evaluator,
                        evaluator_version, provenance_kind, signals_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_run_id,
                        now,
                        score,
                        1 if passed else 0,
                        reason,
                        evaluator,
                        evaluator_version,
                        provenance_kind,
                        json.dumps(signals, ensure_ascii=False),
                    ),
                )
                conn.commit()
                eval_id = int(cur.lastrowid)
            finally:
                conn.close()

        return {
            "id": eval_id,
            "run_id": clean_run_id,
            "created_at": now,
            "score": score,
            "passed": passed,
            "reason": reason,
            "evaluator": evaluator,
            "evaluator_version": evaluator_version,
            "provenance_kind": provenance_kind,
            "signals": signals,
        }

    # ------------------------------------------------------------------
    # Leakage-Free Dataset Split Counts & Export
    # ------------------------------------------------------------------

    def get_split_counts(self) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT split, COUNT(*) AS cnt
                    FROM preference_pairs
                    WHERE validated = 1
                    GROUP BY split
                    """
                ).fetchall()
                invalid_cnt = conn.execute(
                    "SELECT COUNT(*) FROM preference_pairs WHERE validated = 0"
                ).fetchone()[0]
            finally:
                conn.close()

        counts = {"train": 0, "validation": 0, "holdout": 0, "invalid_excluded": int(invalid_cnt or 0)}
        for r in rows:
            sp = str(r["split"] or "train")
            if sp in {"train", "validation", "holdout"}:
                counts[sp] = int(r["cnt"])
        counts["validated_total"] = counts["train"] + counts["validation"] + counts["holdout"]
        return counts

    def export_split_datasets(self, output_dir: Path, *, min_train_rows: int = 2) -> dict[str, Any]:
        target_dir = Path(output_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT prompt, chosen, rejected, source, comparison_basis, split,
                           content_hash, prompt_group_hash, worker, provider, model, run_id, created_at
                    FROM preference_pairs
                    WHERE validated = 1
                    ORDER BY id ASC
                    """
                ).fetchall()
            finally:
                conn.close()

        buckets: dict[str, list[dict[str, Any]]] = {"train": [], "validation": [], "holdout": []}
        for r in rows:
            rec = {
                "prompt": redact_sensitive_text(r["prompt"]),
                "chosen": redact_sensitive_text(r["chosen"]),
                "rejected": redact_sensitive_text(r["rejected"]),
                "comparison_basis": r["comparison_basis"] or "curated_import",
                "split": r["split"] or "train",
                "content_hash": r["content_hash"],
                "prompt_group_hash": r["prompt_group_hash"],
            }
            sp = rec["split"] if rec["split"] in buckets else "train"
            buckets[sp].append(rec)

        validation_report = validate_orpo_dataset_splits(
            buckets["train"],
            buckets["validation"],
            holdout_rows=buckets["holdout"],
            min_train_rows=min_train_rows,
        )

        file_hashes: dict[str, str] = {}
        for split_name, items in buckets.items():
            fpath = target_dir / f"{split_name}.jsonl"
            content = "\n".join(json.dumps(it, ensure_ascii=False) for it in items)
            if content:
                content += "\n"
            fpath.write_text(content, encoding="utf-8")
            file_hashes[split_name] = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

        manifest = {
            "created_at": _utc_now(),
            "output_dir": str(target_dir),
            "counts": {k: len(v) for k, v in buckets.items()},
            "file_hashes": file_hashes,
            "validation": validation_report,
        }
        (target_dir / "split_manifest.json").write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )
        return manifest

    # ------------------------------------------------------------------
    # Isolated Replay Simulation & Candidate Lifecycle
    # ------------------------------------------------------------------

    def _build_replay_suite(
        self,
        *,
        max_failures: int = 5,
        max_regressions: int = 5,
        max_holdout: int = 5,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        cases: list[dict[str, Any]] = []
        holdout_pairs: list[dict[str, Any]] = []

        with self._lock:
            conn = self._connect()
            try:
                failed_evals = conn.execute(
                    """
                    SELECT re.run_id, rs.objective, re.reason, rs.tool_errors
                    FROM run_evaluations re
                    JOIN run_summaries rs ON rs.run_id = re.run_id
                    WHERE re.passed = 0 AND LENGTH(TRIM(rs.objective)) >= 8
                    ORDER BY re.id DESC
                    LIMIT ?
                    """,
                    (max_failures,),
                ).fetchall()
                for row in failed_evals:
                    cases.append({
                        "case_id": f"fail_{row['run_id']}",
                        "category": "failure",
                        "prompt": row["objective"],
                        "tool_name": "workspace_run",
                        "tool_args": {"command": "check"},
                        "error_text": row["reason"],
                        "error_signature": extract_error_signature(row["reason"] or ""),
                        "baseline_tool_errors": max(1, int(row["tool_errors"] or 1)),
                        "baseline_checks_passed": False,
                        "baseline_response": f"Error: {row['reason']}",
                    })

                if len(cases) < max_failures:
                    mistakes = conn.execute(
                        """
                        SELECT id, prompt, error_signature, error_summary, fix_hint
                        FROM mistake_records
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (max_failures - len(cases),),
                    ).fetchall()
                    for m in mistakes:
                        cases.append({
                            "case_id": f"mistake_{m['id']}",
                            "category": "failure",
                            "prompt": m["prompt"],
                            "tool_name": "workspace_run",
                            "tool_args": {"command": "check"},
                            "error_text": m["error_summary"],
                            "error_signature": m["error_signature"],
                            "baseline_tool_errors": 1,
                            "baseline_checks_passed": False,
                            "baseline_response": f"Error: {m['error_summary']}",
                        })

                passed_evals = conn.execute(
                    """
                    SELECT re.run_id, rs.objective, re.reason
                    FROM run_evaluations re
                    JOIN run_summaries rs ON rs.run_id = re.run_id
                    WHERE re.passed = 1 AND LENGTH(TRIM(rs.objective)) >= 8
                    ORDER BY re.id DESC
                    LIMIT ?
                    """,
                    (max_regressions,),
                ).fetchall()
                for row in passed_evals:
                    cases.append({
                        "case_id": f"reg_{row['run_id']}",
                        "category": "regression",
                        "prompt": row["objective"],
                        "tool_name": "workspace_run",
                        "tool_args": {"command": "verify"},
                        "baseline_tool_errors": 0,
                        "baseline_checks_passed": True,
                        "baseline_response": (
                            f"Completed verified run cleanly for: {redact_sensitive_text(row['objective'], max_chars=180)}"
                        ),
                    })

                h_rows = conn.execute(
                    """
                    SELECT prompt, chosen, rejected
                    FROM preference_pairs
                    WHERE validated = 1 AND split = 'holdout'
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (max_holdout,),
                ).fetchall()
                holdout_pairs = [dict(r) for r in h_rows]
            finally:
                conn.close()

        return cases, holdout_pairs

    def _active_candidate_config(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT candidate_id, candidate_config_json
                    FROM improvement_candidates
                    WHERE status = 'promoted'
                    ORDER BY approved_at DESC, id DESC
                    LIMIT 1
                    """
                ).fetchone()
            finally:
                conn.close()
        if row:
            try:
                cfg = json.loads(row["candidate_config_json"] or "{}")
                cfg["active_candidate_id"] = row["candidate_id"]
                return cfg
            except Exception:
                pass
        return {"avoidance_rules": [], "recovery_boost": 0.0, "regression_risk": 0.0}

    def run_replay_simulation(
        self,
        *,
        cases: Optional[list[dict[str, Any]]] = None,
        holdout_pairs: Optional[list[dict[str, Any]]] = None,
        candidate_override: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        baseline_cfg = self._active_candidate_config()
        suite_cases, suite_holdout = (
            (cases, holdout_pairs if holdout_pairs is not None else [])
            if cases is not None
            else self._build_replay_suite()
        )
        if candidate_override is not None:
            candidate_cfg = dict(candidate_override)
        else:
            mistakes = self.list_mistakes(limit=12)
            derived_rules = [
                redact_sensitive_text(
                    m.get("fix_hint") or f"Avoid {m['error_signature']}: {m['error_summary']}",
                    max_chars=240,
                )
                for m in mistakes
            ]
            candidate_cfg = {
                "avoidance_rules": list(dict.fromkeys([*baseline_cfg.get("avoidance_rules", []), *derived_rules])),
                "recovery_boost": 0.08 if derived_rules else 0.0,
                "regression_risk": 0.0,
            }

        return evaluate_policy_candidate_replay(
            cases=suite_cases,
            holdout_pairs=suite_holdout,
            baseline_config=baseline_cfg,
            candidate_config=candidate_cfg,
            score_fn=lambda p, r, **kw: self.score_response(p, r, persist=False, **kw),
        )

    def propose_and_evaluate_candidate(
        self,
        *,
        title: str = "",
        description: str = "",
        cases: Optional[list[dict[str, Any]]] = None,
        holdout_pairs: Optional[list[dict[str, Any]]] = None,
        candidate_override: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        cand_id = f"cand-{uuid.uuid4().hex[:10]}"
        replay = self.run_replay_simulation(
            cases=cases,
            holdout_pairs=holdout_pairs,
            candidate_override=candidate_override,
        )
        split_counts = self.get_split_counts()
        gate_passed = bool(replay.get("gate_passed"))
        metrics = replay.get("metrics") or {}
        reg_base = metrics.get("regression_pass_baseline")
        reg_cand = metrics.get("regression_pass_candidate")
        regression_passed = (
            reg_cand >= reg_base if (reg_base is not None and reg_cand is not None) else True
        )
        status = "candidate_available" if (gate_passed and regression_passed) else "evaluation_failed"
        cand_title = redact_sensitive_text(
            title.strip() or f"Policy & Avoidance Candidate ({cand_id})",
            max_chars=120,
        )
        cand_desc = redact_sensitive_text(
            description.strip() or "Replay-tested avoidance guardrails & scoring calibration candidate.",
            max_chars=360,
        )
        cand_cfg = dict(candidate_override or {})
        if not cand_cfg:
            mistakes = self.list_mistakes(limit=12)
            cand_cfg = {
                "avoidance_rules": [
                    redact_sensitive_text(m.get("fix_hint") or m["error_summary"], max_chars=240)
                    for m in mistakes
                ],
                "recovery_boost": 0.08 if mistakes else 0.0,
            }

        caps = probe_training_capabilities(self.artifacts_dir)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO improvement_candidates (
                        candidate_id, title, description, status, base_model, adapter_dir,
                        split_manifest_json, candidate_config_json, replay_report_json,
                        baseline_score, candidate_score, regression_passed, gate_passed,
                        gate_reasons_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cand_id,
                        cand_title,
                        cand_desc,
                        status,
                        str(caps.get("existing_adapter_base_model") or "heuristic-policy"),
                        str(self.artifacts_dir),
                        json.dumps(split_counts, ensure_ascii=False),
                        json.dumps(redact_payload(cand_cfg), ensure_ascii=False),
                        json.dumps(replay, ensure_ascii=False),
                        metrics.get("baseline_score"),
                        metrics.get("candidate_score"),
                        1 if regression_passed else 0,
                        1 if gate_passed else 0,
                        json.dumps(replay.get("gate_reasons") or [], ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "candidate_id": cand_id,
            "title": cand_title,
            "description": cand_desc,
            "status": status,
            "gate_passed": gate_passed,
            "regression_passed": regression_passed,
            "gate_reasons": replay.get("gate_reasons") or [],
            "metrics": metrics,
            "replay": replay,
            "created_at": now,
        }

    def promote_candidate(
        self,
        candidate_id: str,
        *,
        approved_by: str = "operator",
        note: str = "",
    ) -> dict[str, Any]:
        cid = str(candidate_id or "").strip()
        if not cid:
            raise ValueError("candidate_id is required")
        now = _utc_now()
        clean_approver = redact_sensitive_text(approved_by or "operator", max_chars=80)
        clean_note = redact_sensitive_text(note or "", max_chars=300)

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM improvement_candidates WHERE candidate_id = ?",
                    (cid,),
                ).fetchone()
                if not row:
                    raise ValueError(f"Candidate '{cid}' not found")
                if row["status"] != "candidate_available" or not row["gate_passed"] or not row["regression_passed"]:
                    raise ValueError(
                        f"Candidate '{cid}' cannot be promoted (status={row['status']}, "
                        f"gate_passed={bool(row['gate_passed'])}, regression_passed={bool(row['regression_passed'])})"
                    )
                conn.execute(
                    "UPDATE improvement_candidates SET status = 'superseded', updated_at = ? WHERE status = 'promoted'",
                    (now,),
                )
                conn.execute(
                    """
                    UPDATE improvement_candidates
                    SET status = 'promoted', approved_by = ?, approval_note = ?,
                        approved_at = ?, updated_at = ?
                    WHERE candidate_id = ?
                    """,
                    (clean_approver, clean_note, now, now, cid),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": True,
            "candidate_id": cid,
            "status": "promoted",
            "approved_by": clean_approver,
            "approved_at": now,
            "note": clean_note,
        }

    def reject_candidate(self, candidate_id: str, *, reason: str = "") -> dict[str, Any]:
        cid = str(candidate_id or "").strip()
        if not cid:
            raise ValueError("candidate_id is required")
        now = _utc_now()
        clean_reason = redact_sensitive_text(reason or "Rejected by human reviewer.", max_chars=300)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT status FROM improvement_candidates WHERE candidate_id = ?",
                    (cid,),
                ).fetchone()
                if not row:
                    raise ValueError(f"Candidate '{cid}' not found")
                conn.execute(
                    """
                    UPDATE improvement_candidates
                    SET status = 'rejected', rejected_reason = ?, rejected_at = ?, updated_at = ?
                    WHERE candidate_id = ?
                    """,
                    (clean_reason, now, now, cid),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "candidate_id": cid, "status": "rejected", "reason": clean_reason, "rejected_at": now}

    def record_dry_run_training(self, *, output_dir: Optional[Path] = None, min_train_rows: int = 2) -> dict[str, Any]:
        job_id = f"job-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        target_dir = Path(output_dir) if output_dir else (ORPO_DIR / "candidates" / job_id)
        dataset_dir = target_dir / "dataset_splits"
        manifest = self.export_split_datasets(dataset_dir, min_train_rows=min_train_rows)
        caps = probe_training_capabilities(self.artifacts_dir)
        val_info = manifest["validation"]
        base_model = str(caps.get("existing_adapter_base_model") or "Qwen/Qwen2.5-7B-Instruct")

        if not val_info["valid"]:
            err = "; ".join(val_info["errors"])
            report = {
                "status": "failed",
                "mode": "dry_run",
                "reason": err,
                "cuda_available": caps["cuda_available"],
                "trl_available": caps["trl_available"],
                "live_training_executed": False,
            }
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO training_jobs (
                            job_id, mode, status, base_model, output_dir, manifest_json,
                            evaluation_report_json, error_text, created_at, completed_at
                        ) VALUES (?, 'dry_run', 'failed', ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            job_id,
                            base_model,
                            str(target_dir),
                            json.dumps(manifest),
                            json.dumps(report),
                            err,
                            now,
                            _utc_now(),
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()
            return {"ok": False, "job_id": job_id, "status": "failed", "error": err, "manifest": manifest, "report": report}

        report = {
            "status": "dry_run_validated",
            "mode": "dry_run",
            "live_training_executed": False,
            "cuda_available": caps["cuda_available"],
            "trl_available": caps["trl_available"],
            "train_rows": val_info["train_count"],
            "validation_rows": val_info["eval_count"],
            "holdout_rows": val_info["holdout_count"],
            "overlap_count": val_info["overlap_count"],
            "promotion_decision": "requires_cuda_training_or_replay_gate_and_human_approval",
        }
        (target_dir / "training_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (target_dir / "evaluation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO training_jobs (
                        job_id, mode, status, base_model, output_dir, manifest_json,
                        evaluation_report_json, error_text, created_at, completed_at
                    ) VALUES (?, 'dry_run', 'completed', ?, ?, ?, ?, '', ?, ?)
                    """,
                    (
                        job_id,
                        base_model,
                        str(target_dir),
                        json.dumps(manifest),
                        json.dumps(report),
                        now,
                        _utc_now(),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {"ok": True, "job_id": job_id, "status": "completed", "manifest": manifest, "report": report}

    def compute_lifecycle_state(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                running_job = conn.execute(
                    "SELECT job_id, created_at FROM training_jobs WHERE status = 'running' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                latest_cand = conn.execute(
                    "SELECT * FROM improvement_candidates ORDER BY id DESC LIMIT 1"
                ).fetchone()
                promoted_cand = conn.execute(
                    "SELECT * FROM improvement_candidates WHERE status = 'promoted' ORDER BY approved_at DESC, id DESC LIMIT 1"
                ).fetchone()
                latest_job = conn.execute(
                    "SELECT * FROM training_jobs ORDER BY id DESC LIMIT 1"
                ).fetchone()
                run_cnt = int(conn.execute("SELECT COUNT(*) FROM run_summaries").fetchone()[0] or 0)
                eval_cnt = int(conn.execute("SELECT COUNT(*) FROM run_evaluations").fetchone()[0] or 0)
                fail_cnt = int(conn.execute("SELECT COUNT(*) FROM mistake_records").fetchone()[0] or 0)
                good_fb_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM run_evaluations WHERE provenance_kind = 'user_feedback' AND passed = 1"
                    ).fetchone()[0]
                    or 0
                )
                bad_fb_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM run_evaluations WHERE provenance_kind = 'user_feedback' AND passed = 0"
                    ).fetchone()[0]
                    or 0
                )
                pos_ex_cnt = int(conn.execute("SELECT COUNT(*) FROM positive_exemplars").fetchone()[0] or 0)
            finally:
                conn.close()

        splits = self.get_split_counts()
        validated_pairs = splits["validated_total"]
        ready_cases = fail_cnt + eval_cnt

        state = "insufficient_data"
        state_ts = None
        last_error = None
        if running_job:
            state = "training"
            state_ts = running_job["created_at"]
        elif latest_cand and latest_cand["status"] == "candidate_available":
            state = "candidate_available"
            state_ts = latest_cand["updated_at"]
        elif latest_cand and latest_cand["status"] == "evaluation_failed":
            state = "evaluation_failed"
            state_ts = latest_cand["updated_at"]
            try:
                reasons = json.loads(latest_cand["gate_reasons_json"] or "[]")
                last_error = "; ".join(str(x) for x in reasons) if reasons else None
            except Exception:
                last_error = None
        elif latest_cand and latest_cand["status"] == "promoted":
            state = "promoted"
            state_ts = latest_cand["approved_at"] or latest_cand["updated_at"]
        elif validated_pairs >= 2 or ready_cases >= 2:
            state = "ready_to_evaluate"
            state_ts = latest_job["completed_at"] if latest_job else None
        elif run_cnt > 0 or validated_pairs > 0 or fail_cnt > 0:
            state = "collecting_data"

        if not last_error and latest_job and latest_job["status"] == "failed":
            last_error = latest_job["error_text"] or None

        return {
            "lifecycle_state": state,
            "state_updated_at": state_ts,
            "last_error": last_error,
            "active_candidate_id": promoted_cand["candidate_id"] if promoted_cand else None,
            "splits": splits,
            "runs_traced": run_cnt,
            "evaluations_recorded": eval_cnt,
            "good_feedback_count": good_fb_cnt,
            "bad_feedback_count": bad_fb_cnt,
            "positive_exemplars_count": pos_ex_cnt,
        }

    def get_dashboard(self, *, run_limit: int = 15, candidate_limit: int = 10) -> dict[str, Any]:
        status_snapshot = self.status()
        lifecycle = self.compute_lifecycle_state()
        runs = self.list_recent_traced_runs(limit=run_limit)
        mistakes = self.list_mistakes(limit=12)
        preferences = self.list_preferences(limit=15)
        capabilities = probe_training_capabilities(self.artifacts_dir)

        with self._lock:
            conn = self._connect()
            try:
                cand_rows = conn.execute(
                    "SELECT * FROM improvement_candidates ORDER BY id DESC LIMIT ?",
                    (max(1, min(50, candidate_limit)),),
                ).fetchall()
                job_rows = conn.execute(
                    "SELECT * FROM training_jobs ORDER BY id DESC LIMIT 5"
                ).fetchall()
            finally:
                conn.close()

        candidates = []
        for r in cand_rows:
            try:
                parsed_rep = json.loads(r["replay_report_json"] or "{}")
                replay_rep = parsed_rep if isinstance(parsed_rep, dict) else {}
            except Exception:
                replay_rep = {}
            try:
                parsed_reasons = json.loads(r["gate_reasons_json"] or "[]")
                gate_reasons = parsed_reasons if isinstance(parsed_reasons, list) else []
            except Exception:
                gate_reasons = []
            try:
                parsed_manifest = json.loads(r["split_manifest_json"] or "{}")
                split_manifest = parsed_manifest if isinstance(parsed_manifest, dict) else {}
            except Exception:
                split_manifest = {}
            candidates.append({
                "candidate_id": r["candidate_id"],
                "title": r["title"],
                "description": r["description"],
                "status": r["status"],
                "base_model": r["base_model"],
                "baseline_score": r["baseline_score"],
                "candidate_score": r["candidate_score"],
                "regression_passed": bool(r["regression_passed"]),
                "gate_passed": bool(r["gate_passed"]),
                "gate_reasons": gate_reasons,
                "split_counts": split_manifest,
                "replay_summary": {
                    "isolated": replay_rep.get("isolated", True),
                    "total_cases": replay_rep.get("total_cases", 0),
                    "failure_cases": replay_rep.get("failure_cases", 0),
                    "regression_cases": replay_rep.get("regression_cases", 0),
                    "holdout_cases": replay_rep.get("holdout_cases", 0),
                    "metrics": replay_rep.get("metrics") or {},
                    "mocked_tools_used": replay_rep.get("mocked_tools_used") or [],
                    "blocked_external_calls": replay_rep.get("blocked_external_calls") or [],
                    "cases": replay_rep.get("cases") or [],
                },
                "approved_by": r["approved_by"],
                "approved_at": r["approved_at"],
                "approval_note": r["approval_note"],
                "rejected_reason": r["rejected_reason"],
                "rejected_at": r["rejected_at"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })

        training_jobs = [
            {
                "job_id": j["job_id"],
                "mode": j["mode"],
                "status": j["status"],
                "base_model": j["base_model"],
                "output_dir": j["output_dir"],
                "error_text": j["error_text"],
                "created_at": j["created_at"],
                "completed_at": j["completed_at"],
            }
            for j in job_rows
        ]

        return {
            "generated_at": _utc_now(),
            "lifecycle": lifecycle,
            "capabilities": capabilities,
            "status": status_snapshot,
            "runs": runs,
            "mistakes": mistakes,
            "preferences": preferences,
            "candidates": candidates,
            "training_jobs": training_jobs,
        }


# ---------------------------------------------------------------------------
# Singleton accessor & module-level convenience functions
# ---------------------------------------------------------------------------

_service_lock = threading.Lock()
_service_instance: Optional[ORPORewardService] = None


def get_orpo_service() -> ORPORewardService:
    global _service_instance
    if _service_instance is None:
        with _service_lock:
            if _service_instance is None:
                _service_instance = ORPORewardService()
    return _service_instance


def reset_orpo_service() -> None:
    global _service_instance
    with _service_lock:
        _service_instance = None


def score_response(objective: str, response: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().score_response(objective, response, **kwargs)


def retrieve_avoidance_guidance(objective: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().retrieve_avoidance_guidance(objective, **kwargs)


def record_mistake(prompt: str, error_summary: str, **kwargs: Any) -> int:
    return get_orpo_service().record_mistake(prompt, error_summary, **kwargs)


def record_run_outcome(run_id: str, objective: str, status: str, result: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().record_run_outcome(run_id, objective, status, result, **kwargs)


def record_user_feedback(prompt: str, rating: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().record_user_feedback(prompt, rating, **kwargs)


def list_mistakes(query: Optional[str] = None, limit: int = 20) -> list[dict[str, Any]]:
    return get_orpo_service().list_mistakes(query=query, limit=limit)


def list_preferences(limit: int = 20, *, split: Optional[str] = None) -> list[dict[str, Any]]:
    return get_orpo_service().list_preferences(limit=limit, split=split)


def get_orpo_status() -> dict[str, Any]:
    return get_orpo_service().status()


def record_trace_event(run_id: str, event_type: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().record_trace_event(run_id, event_type, **kwargs)


def get_run_trace(run_id: str) -> dict[str, Any]:
    return get_orpo_service().get_run_trace(run_id)


def list_recent_traced_runs(limit: int = 25) -> list[dict[str, Any]]:
    return get_orpo_service().list_recent_traced_runs(limit=limit)


def evaluate_run(run_id: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().evaluate_run(run_id=run_id, **kwargs)


def run_replay_simulation(**kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().run_replay_simulation(**kwargs)


def propose_and_evaluate_candidate(**kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().propose_and_evaluate_candidate(**kwargs)


def promote_candidate(candidate_id: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().promote_candidate(candidate_id, **kwargs)


def reject_candidate(candidate_id: str, **kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().reject_candidate(candidate_id, **kwargs)


def record_dry_run_training(**kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().record_dry_run_training(**kwargs)


def get_orpo_dashboard(**kwargs: Any) -> dict[str, Any]:
    return get_orpo_service().get_dashboard(**kwargs)
