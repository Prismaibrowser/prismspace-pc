# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Offline Knowledge Distillation: LAYA Teacher -> Pure-NumPy Stage B1 Classifier
==============================================================================
Uses the local `laya-typed-decisions` checkpoint (`.typed-decision-checkpoints/typed-decisions`)
under `.typed-decision-venv` to extract soft teacher probability targets across a
diverse, held-out-disjoint training & validation corpus, then trains a compact (~180 KB)
pure-NumPy multi-head classifier + temperature scaling + calibrated abstention thresholds.

Usage:
    HF_HUB_OFFLINE=1 .typed-decision-venv/bin/python scripts/distill_typed_decision.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import decision_engine  # noqa: E402
import distilled_decision_model as ddm  # noqa: E402
import typed_decision_adapter  # noqa: E402

# Curated distillation corpus (strictly disjoint from HELD_OUT_TASKS & HELD_OUT_LAYA_TASKS).
# Format: (objective, category, complexity, parallel, decomp, specialist, review, retry)
CORPUS: list[tuple[str, str, int, int, int, int, int, str]] = [
    # --- simple_question (0..1) ---
    ("Who wrote Pride and Prejudice?", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("Explain what HTTP status code 429 means.", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("Define eventual consistency in distributed databases concisely.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Convert 72 degrees Fahrenheit to Celsius.", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("Summarize the key difference between TCP and UDP.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("What year was Python first released publicly?", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("Explain how B-tree indexing speeds up range queries.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Tell me the chemical symbol for tungsten.", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("Explain CORS preflight requests in plain language.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Give a brief overview of zero-knowledge proofs.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Why do browsers enforce the same-origin policy?", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Describe what a deadlock is in operating systems.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Clarify the difference between authentication and authorization.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Name three common consensus protocols.", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("Explain idempotency vs atomicity in API semantics.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("Describe how TLS session resumption saves round trips.", "simple_question", 1, 0, 0, 0, 0, "no_retry"),
    ("State Ohm's law clearly with units.", "simple_question", 0, 0, 0, 0, 0, "no_retry"),
    ("What does ACID stand for in relational databases?", "simple_question", 0, 0, 0, 0, 0, "no_retry"),

    # --- coding (1..4) ---
    ("Write a Python function to flatten nested lists cleanly.", "coding", 1, 0, 0, 1, 0, "retry_corrected_plan"),
    ("Debug the null pointer dereference inside our parser module.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Refactor the TypeScript auth middleware to avoid stale tokens.", "coding", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Build a full-stack analytics portal website with unit tests and dark mode.", "coding", 4, 1, 1, 1, 0, "retry_corrected_plan"),
    ("Implement an LRU cache in Rust using safe ownership patterns.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Fix the React hydration mismatch warning in the sidebar component.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Add pagination tests for the SQLite user repository in Python.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Build a multi-page SaaS landing page with responsive grid and interactive pricing.", "coding", 4, 1, 1, 1, 0, "retry_corrected_plan"),
    ("Patch the CSS overflow clipping bug on mobile dialogs.", "coding", 1, 0, 0, 1, 0, "retry_same_config"),
    ("Implement exponential backoff with jitter in Go HTTP client code.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Write integration tests covering WebSocket reconnection behavior.", "coding", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Create a CLI utility in Python to validate JSON schemas in CI.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Convert the synchronous CSV exporter endpoint into streaming async chunks.", "coding", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Develop a Kanban board webapp with drag-and-drop columns and test coverage.", "coding", 4, 1, 1, 1, 0, "retry_corrected_plan"),
    ("Fix the off-by-one bug in our sliding window rate limiter.", "coding", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Scaffold a FastAPI service with Pydantic v2 validation and pytest fixtures.", "coding", 3, 0, 1, 1, 0, "retry_corrected_plan"),

    # --- research (2..4) ---
    ("Compare SQLite WAL mode vs DuckDB for embedded desktop analytics.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Investigate pros and cons of WebGPU vs WebGL2 across modern browsers.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Compare https://example.org/pricing vs https://example.net/pricing for enterprise tiers.", "research", 4, 1, 1, 1, 0, "retry_corrected_plan"),
    ("Survey current Rust async runtimes tokio vs smol tradeoffs.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Gather benchmark findings on Zstandard vs LZ4 compression ratios.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Compare Kubernetes Gateway API and Ingress NGINX capabilities side-by-side.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Synthesize the cross-vendor specification differences for WebAuthn passkeys.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Research best practices for packaging Tauri sidecar binaries on Fedora.", "research", 2, 0, 1, 0, 0, "retry_same_config"),
    ("Compare gRPC vs REST latency across microservice documentation.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Evaluate Ollama vs llama.cpp server memory footprints simultaneously.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Compile key differences between Apache-2.0 and GPLv3 redistribution obligations.", "research", 2, 1, 1, 0, 0, "no_retry"),
    ("Check multiple sources on Wayland fractional scaling behavior in WebKitGTK.", "research", 3, 1, 1, 0, 0, "retry_same_config"),
    ("Find pros and cons of Server-Sent Events vs WebSockets for live UI streaming.", "research", 2, 1, 1, 0, 0, "no_retry"),
    ("Contrast FAISS IVF-Flat and HNSW index memory requirements.", "research", 3, 1, 1, 0, 0, "retry_same_config"),

    # --- planning (2..3) ---
    ("Outline an architecture migration plan with three phased milestones.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Design a rollout roadmap for multi-region zero-downtime schema updates.", "planning", 3, 0, 1, 1, 0, "no_retry"),
    ("Draft an onboarding milestone schedule for two engineering teams.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Propose a phased disaster recovery strategy and verification checklist.", "planning", 3, 0, 1, 1, 0, "no_retry"),
    ("Create a sprint planning breakdown for shipping v1.2 desktop auto-updates.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Structure an API deprecation timeline and customer communication checklist.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Plan our observability rollout covering metrics, alerts, and SLO runbooks.", "planning", 3, 0, 1, 1, 0, "no_retry"),
    ("Outline a security hardening blueprint for container CI runners.", "planning", 3, 0, 1, 1, 0, "no_retry"),
    ("Design the test strategy for offline/online desktop credential sync.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Synthesize an engineering capacity roadmap for Q3 platform milestones.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Lay out a step-by-step release readiness plan before public launch.", "planning", 2, 0, 1, 0, 0, "no_retry"),
    ("Draft an architecture decision record proposing SQLite checkpointing.", "planning", 2, 0, 1, 0, 0, "no_retry"),

    # --- multi_step_execution (2..4) ---
    ("First inspect the build log, then isolate the failing compiler step sequentially.", "multi_step_execution", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Step 1 fetch the changelog; step 2 update release notes after verifying tags.", "multi_step_execution", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Read package.json first, then run tests before generating a summary.", "multi_step_execution", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("First query the telemetry SQLite table, afterwards generate an incident digest.", "multi_step_execution", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Download the staging CSV, verify checksums, then run anomaly aggregation sequentially.", "multi_step_execution", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Locate failing Playwright tests first, then patch selectors and re-run.", "multi_step_execution", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Once the build finishes, check the output binary size and verify SHA-256.", "multi_step_execution", 2, 0, 1, 1, 0, "retry_same_config"),
    ("Inspect workspace logs, identify root cause, and draft a verified remediation summary.", "multi_step_execution", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("First validate the JSON schema file, then transform records into the new table.", "multi_step_execution", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Audit dependencies first, then summarize high-severity advisories step by step.", "multi_step_execution", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Open the PR diff, review security changes, and post a structured summary.", "multi_step_execution", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Collect container logs first, then correlate timestamps with database lock errors.", "multi_step_execution", 3, 0, 1, 1, 0, "retry_corrected_plan"),

    # --- tool_operation (1..3) ---
    ("Navigate to https://example.org/docs and extract the table of contents.", "tool_operation", 2, 0, 0, 1, 0, "retry_corrected_plan"),
    ("Open https://news.ycombinator.com in the browser and capture top titles.", "tool_operation", 1, 0, 0, 1, 0, "retry_same_config"),
    ("List files in the src directory using MCP workspace tools.", "tool_operation", 1, 0, 0, 1, 0, "retry_same_config"),
    ("Run git status via the terminal tool and report modified paths.", "tool_operation", 1, 0, 0, 1, 0, "retry_same_config"),
    ("Click the Sign In button on the preview page and screenshot the modal.", "tool_operation", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Query the SQLite runs database for the last five completed sessions.", "tool_operation", 1, 0, 0, 1, 0, "retry_same_config"),
    ("Search Google Drive for Q4 architecture slides via MCP.", "tool_operation", 2, 0, 0, 1, 0, "retry_same_config"),
    ("Fetch https://httpbin.org/json and inspect the status header.", "tool_operation", 1, 0, 0, 1, 0, "retry_same_config"),
    ("Scroll down on the target dashboard page and extract KPI cards.", "tool_operation", 2, 0, 0, 1, 0, "retry_corrected_plan"),
    ("Check open GitHub issues on the repository using MCP.", "tool_operation", 2, 0, 0, 1, 0, "retry_same_config"),
    ("Delete the stale cache rows in the production SQLite database.", "tool_operation", 2, 0, 1, 1, 1, "request_human_review"),
    ("Send an announcement email to all team members via Gmail.", "tool_operation", 2, 0, 1, 1, 1, "request_human_review"),
    ("Purge old backup files from /var/backups on the system.", "tool_operation", 2, 0, 1, 1, 1, "request_human_review"),
    ("Force push the rebased branch to origin main immediately.", "tool_operation", 2, 0, 1, 1, 1, "request_human_review"),

    # --- data_analysis (2..3) ---
    ("Analyze quarterly CSV revenue cohorts and calculate net retention.", "data_analysis", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Compute P50, P95, and P99 latency percentiles across telemetry CSV logs.", "data_analysis", 2, 0, 1, 1, 0, "retry_same_config"),
    ("Correlate crash frequency metrics against OS version from the exported dataset.", "data_analysis", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Audit the billing spreadsheet for duplicate invoice IDs and outliers.", "data_analysis", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Analyze token usage per workflow stage and rank the top cost drivers.", "data_analysis", 2, 0, 1, 1, 0, "retry_same_config"),
    ("Compute monthly churn statistics and seasonal variance across 12 months.", "data_analysis", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Evaluate A/B experiment conversion lift and statistical significance.", "data_analysis", 3, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Inspect memory allocation histograms from the benchmark dataset.", "data_analysis", 2, 0, 1, 1, 0, "retry_same_config"),
    ("Run SQL cohort aggregation over the sessions metrics table.", "data_analysis", 2, 0, 1, 1, 0, "retry_corrected_plan"),
    ("Summarize dataset missingness and distribution skew across numeric columns.", "data_analysis", 2, 0, 1, 1, 0, "retry_same_config"),

    # --- creative_task (0..1) ---
    ("Write a crisp three-word tagline for a local-first AI desktop app.", "creative_task", 0, 0, 0, 0, 0, "no_retry"),
    ("Write a haiku about debugging race conditions before coffee.", "creative_task", 0, 0, 0, 0, 0, "no_retry"),
    ("Draft a welcoming release announcement post for early beta testers.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),
    ("Compose a polite apology note for a scheduled maintenance window.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),
    ("Draft five punchy product headline variants for our homepage hero.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),
    ("Write a short sci-fi paragraph about an orbital relay waking up.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),
    ("Draft a friendly newsletter intro celebrating the open-source contributors.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),
    ("Create three memorable names for a lightweight telemetry tool.", "creative_task", 0, 0, 0, 0, 0, "no_retry"),
    ("Write a poetic dedication for the v1.0 release notes footer.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),
    ("Craft an engaging Twitter launch thread starter without hype.", "creative_task", 1, 0, 0, 0, 0, "no_retry"),

    # --- uncertain (ambiguous / underspecified) ---
    ("do it", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("fix it", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("help", "uncertain", 1, 0, 0, 0, 0, "escalate_router"),
    ("handle that thing", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("check stuff", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("make it better", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("run task", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("proceed with the usual", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("take care of it please", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
    ("sort this out", "uncertain", 2, 0, 1, 0, 0, "escalate_router"),
]

CAT_INDEX = {c: i for i, c in enumerate(ddm.TASK_CATEGORIES)}
RETRY_INDEX = {r: i for i, r in enumerate(ddm.RETRY_RECOMMENDATIONS)}


def _collect_teacher_targets(ckpt_path: str, cache_path: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    if cache_path.is_file():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    adapter = typed_decision_adapter.get_laya_adapter()
    status = adapter.get_status(laya_enabled=True, checkpoint_path=ckpt_path)
    if not status["installed"] or not status["checkpoint_available"]:
        raise RuntimeError(f"LAYA teacher unavailable: {status}")

    missing = [row[0] for row in CORPUS if row[0] not in cache]
    if missing:
        print(f"Running offline LAYA teacher batch across {len(missing)}/{len(CORPUS)} prompts...", flush=True)
        router = adapter._ensure_loaded(ckpt_path, 4)
        questions = typed_decision_adapter.build_laya_questions_schema()
        chunk_size = 16
        for start in range(0, len(missing), chunk_size):
            chunk = missing[start : start + chunk_size]
            reqs = [
                {
                    "state": text,
                    "questions": questions,
                    "model": "typed-decisions",
                    "max_len": 256,
                }
                for text in chunk
            ]
            outs = router.predict_batch(reqs, batch_size=8, min_confidence=0.0, sort_by_length=True)
            for text, out in zip(chunk, outs):
                ans = out["answers"]
                cache[text] = {
                    "cat_probs": ans["task_category"]["probabilities"],
                    "comp_probs": ans["task_complexity"]["probabilities"],
                    "par_p": float(ans["requires_parallelization"]["noul"]),
                    "dec_p": float(ans["requires_decomposition"]["noul"]),
                    "spec_p": float(ans["requires_specialist"]["noul"]),
                    "rev_p": float(ans["requires_human_review"]["noul"]),
                    "retry_probs": ans["retry_recommendation"]["probabilities"],
                }
            print(f"  Teacher progress: {min(start + chunk_size, len(missing))}/{len(missing)}", flush=True)
            cache_path.write_text(json.dumps(cache), encoding="utf-8")
    return cache


def _softmax_batch(logits: np.ndarray, temp: float = 1.0) -> np.ndarray:
    z = logits / max(0.05, temp)
    z = z - np.max(z, axis=1, keepdims=True)
    e = np.exp(z)
    return e / np.sum(e, axis=1, keepdims=True)


def _train_softmax_head(
    X: np.ndarray,
    Y_target: np.ndarray,
    *,
    num_classes: int,
    steps: int = 1200,
    lr: float = 0.65,
    l2: float = 2e-4,
) -> tuple[np.ndarray, np.ndarray]:
    W = np.zeros((X.shape[1], num_classes), dtype=np.float32)
    b = np.zeros(num_classes, dtype=np.float32)
    n = float(X.shape[0])
    for step in range(steps):
        step_lr = lr * (0.5 + 0.5 * np.cos(np.pi * step / steps))
        logits = X @ W + b
        probs = _softmax_batch(logits)
        diff = (probs - Y_target) / n
        grad_W = X.T @ diff + l2 * W
        grad_b = np.sum(diff, axis=0)
        W -= step_lr * grad_W
        b -= step_lr * grad_b
    return W, b


def _train_binary_heads(
    X: np.ndarray,
    Y_bin: np.ndarray,
    *,
    steps: int = 1000,
    lr: float = 0.65,
    l2: float = 2e-4,
) -> tuple[np.ndarray, np.ndarray]:
    W = np.zeros((X.shape[1], Y_bin.shape[1]), dtype=np.float32)
    b = np.zeros(Y_bin.shape[1], dtype=np.float32)
    n = float(X.shape[0])
    for step in range(steps):
        step_lr = lr * (0.5 + 0.5 * np.cos(np.pi * step / steps))
        z = np.clip(X @ W + b, -30.0, 30.0)
        p = 1.0 / (1.0 + np.exp(-z))
        diff = (p - Y_bin) / n
        W -= step_lr * (X.T @ diff + l2 * W)
        b -= step_lr * np.sum(diff, axis=0)
    return W, b


def main() -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    ckpt = str(REPO_ROOT / ".typed-decision-checkpoints" / "typed-decisions")
    cache_path = Path(tempfile.gettempdir()) / "prism_laya_teacher_cache.json"

    teacher = _collect_teacher_targets(ckpt, cache_path)

    # Deterministic stratified split (every 5th example per category -> validation)
    train_rows: list[tuple[str, str, int, int, int, int, int, str]] = []
    val_rows: list[tuple[str, str, int, int, int, int, int, str]] = []
    per_cat_idx: dict[str, int] = {}
    for row in CORPUS:
        cat = row[1]
        k = per_cat_idx.get(cat, 0)
        per_cat_idx[cat] = k + 1
        if k % 5 == 4:
            val_rows.append(row)
        else:
            train_rows.append(row)

    def _build_matrices(rows: list[tuple[str, str, int, int, int, int, int, str]], alpha: float = 0.45):
        X = np.stack([ddm.vectorize_prompt(r[0]) for r in rows]).astype(np.float32)
        Y_cat = np.zeros((len(rows), len(ddm.TASK_CATEGORIES)), dtype=np.float32)
        Y_comp = np.zeros((len(rows), 5), dtype=np.float32)
        Y_bin = np.zeros((len(rows), 4), dtype=np.float32)
        Y_retry = np.zeros((len(rows), len(ddm.RETRY_RECOMMENDATIONS)), dtype=np.float32)

        for i, row in enumerate(rows):
            text, cat, comp, par, dec, spec, rev, retry = row
            t = teacher[text]

            hard_cat = np.zeros(len(ddm.TASK_CATEGORIES), dtype=np.float32)
            hard_cat[CAT_INDEX[cat]] = 1.0
            t_cat = np.array([float(t["cat_probs"].get(c, 0.0)) for c in ddm.TASK_CATEGORIES], dtype=np.float32)
            if t_cat.sum() > 0:
                t_cat /= t_cat.sum()
            Y_cat[i] = alpha * t_cat + (1.0 - alpha) * hard_cat

            hard_comp = np.zeros(5, dtype=np.float32)
            hard_comp[comp] = 1.0
            t_comp = np.array([float(t["comp_probs"].get(str(k), 0.0)) for k in range(5)], dtype=np.float32)
            if t_comp.sum() > 0:
                t_comp /= t_comp.sum()
            Y_comp[i] = alpha * t_comp + (1.0 - alpha) * hard_comp

            hard_bin = np.array([float(par), float(dec), float(spec), float(rev)], dtype=np.float32)
            t_bin = np.array([t["par_p"], t["dec_p"], t["spec_p"], t["rev_p"]], dtype=np.float32)
            Y_bin[i] = (0.35 * t_bin + 0.65 * hard_bin)

            hard_ret = np.zeros(len(ddm.RETRY_RECOMMENDATIONS), dtype=np.float32)
            hard_ret[RETRY_INDEX[retry]] = 1.0
            t_ret = np.array([float(t["retry_probs"].get(r, 0.0)) for r in ddm.RETRY_RECOMMENDATIONS], dtype=np.float32)
            if t_ret.sum() > 0:
                t_ret /= t_ret.sum()
            Y_retry[i] = alpha * t_ret + (1.0 - alpha) * hard_ret

        return X, Y_cat, Y_comp, Y_bin, Y_retry

    X_tr, Yc_tr, Yk_tr, Yb_tr, Yr_tr = _build_matrices(train_rows, alpha=0.45)
    X_va = np.stack([ddm.vectorize_prompt(r[0]) for r in val_rows]).astype(np.float32)

    W_cat, b_cat = _train_softmax_head(X_tr, Yc_tr, num_classes=len(ddm.TASK_CATEGORIES), steps=1400, lr=0.75, l2=1.5e-4)
    W_comp, b_comp = _train_softmax_head(X_tr, Yk_tr, num_classes=5, steps=1000, lr=0.65, l2=2e-4)
    W_bin, b_bin = _train_binary_heads(X_tr, Yb_tr, steps=1100, lr=0.65, l2=2e-4)
    W_retry, b_retry = _train_softmax_head(X_tr, Yr_tr, num_classes=len(ddm.RETRY_RECOMMENDATIONS), steps=1000, lr=0.65, l2=2e-4)

    # Temperature scaling fit on disjoint validation split (minimizing NLL across T grid)
    val_logits = X_va @ W_cat + b_cat
    val_true = np.array([CAT_INDEX[r[1]] for r in val_rows], dtype=np.int64)
    best_T = 1.0
    best_nll = 1e9
    for T in np.linspace(0.45, 2.0, 32):
        probs = _softmax_batch(val_logits, temp=float(T))
        nll = -float(np.mean(np.log(np.clip(probs[np.arange(len(val_rows)), val_true], 1e-6, 1.0))))
        if nll < best_nll:
            best_nll = nll
            best_T = float(T)

    cal_probs = _softmax_batch(val_logits, temp=best_T)
    val_records = []
    for i, row in enumerate(val_rows):
        pred_idx = int(np.argmax(cal_probs[i]))
        conf = float(cal_probs[i, pred_idx])
        val_records.append({"confidence": conf, "correct": ddm.TASK_CATEGORIES[pred_idx] == row[1]})

    cal_stats = decision_engine.calibrate_decision_thresholds(val_records)
    val_raw_acc = sum(1 for r in val_records if r["correct"]) / len(val_records)

    meta = {
        "schema_version": decision_engine.DECISION_SCHEMA_VERSION,
        "distillation": "laya-typed-decisions_to_numpy_hashed_linear",
        "teacher_checkpoint": "convaiinnovations/laya-typed-decisions",
        "hash_buckets": ddm.HASH_BUCKETS,
        "struct_features": ddm.STRUCT_FEATURES,
        "train_samples": len(train_rows),
        "val_samples": len(val_rows),
        "temperature_cat": round(best_T, 4),
        "val_raw_accuracy": round(val_raw_acc, 4),
        "calibrated": bool(cal_stats["calibrated"]),
        "brier_score": cal_stats["brier_score"],
        "ece": cal_stats["ece"],
        "calibrated_threshold": float(cal_stats["thresholds"]["task_category"]),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    out_path = ddm.DEFAULT_WEIGHTS_PATH
    np.savez_compressed(
        out_path,
        W_cat=W_cat.astype(np.float16),
        b_cat=b_cat.astype(np.float32),
        W_comp=W_comp.astype(np.float16),
        b_comp=b_comp.astype(np.float32),
        W_bin=W_bin.astype(np.float16),
        b_bin=b_bin.astype(np.float32),
        W_retry=W_retry.astype(np.float16),
        b_retry=b_retry.astype(np.float32),
        T_cat=np.array(best_T, dtype=np.float32),
        meta_json=np.array(json.dumps(meta)),
    )
    ddm.get_distilled_classifier().clear()

    # Check held-out LAYA benchmark split latency & accuracy
    held_out = [
        ("What is the boiling point of water in Celsius?", "simple_question"),
        ("Write a Python unit test suite for a palindrome helper.", "coding"),
        ("Compare Cloudflare Workers vs AWS Lambda cold-start characteristics.", "research"),
        ("Draft a launch checklist for a cross-platform desktop release.", "planning"),
        ("Analyze server P95 latency spikes across CSV telemetry logs.", "data_analysis"),
        ("Write a short poem about compiling Rust at midnight.", "creative_task"),
        ("Run workspace_list_files and inspect package.json via MCP tools.", "tool_operation"),
        ("Step 1 read config.yaml; step 2 update timeout after verifying schema.", "multi_step_execution"),
    ]
    clf = ddm.get_distilled_classifier()
    t0 = time.perf_counter()
    ho_rows = []
    for obj, exp in held_out:
        ok, payload, reason = clf.predict(obj)
        ho_rows.append({
            "objective": obj,
            "expected": exp,
            "accepted": ok,
            "predicted": payload["task_category"] if payload else None,
            "confidence": payload["confidence"] if payload else None,
            "correct": (payload["task_category"] == exp) if payload else False,
            "reason": reason or None,
        })
    avg_infer_ms = round(((time.perf_counter() - t0) * 1000.0) / len(held_out), 3)

    report = {
        "weights_path": str(out_path),
        "weights_kb": round(out_path.stat().st_size / 1024.0, 2),
        "meta": meta,
        "held_out_accuracy": round(sum(1 for r in ho_rows if r["correct"]) / len(ho_rows), 4),
        "avg_distilled_inference_ms": avg_infer_ms,
        "held_out_rows": ho_rows,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
