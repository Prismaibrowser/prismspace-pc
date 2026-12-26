# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Real LAYA (`laya==0.6.0`) local checkpoint validation, calibration, and held-out benchmark.

Requires `.typed-decision-venv` (or active environment with `laya==0.6.0` + `torch`) and a downloaded
local checkpoint under `.typed-decision-checkpoints/`. Never fabricates scores when absent.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import decision_engine  # noqa: E402
import typed_decision_adapter  # noqa: E402

# Disjoint validation split used strictly to fit confidence thresholds & measure ECE/Brier
VALIDATION_TASKS: list[dict[str, Any]] = [
    {"objective": "Who invented the telephone?", "category": "simple_question", "parallel": False},
    {"objective": "Define idempotency in REST APIs clearly.", "category": "simple_question", "parallel": False},
    {"objective": "Implement a binary search helper in Python with edge case checks.", "category": "coding", "parallel": False},
    {"objective": "Build a multi-page portfolio website with interactive project filters and tests.", "category": "coding", "parallel": True},
    {"objective": "Compare Redis vs PostgreSQL durability tradeoffs across official docs.", "category": "research", "parallel": True},
    {"objective": "Outline an architecture migration plan with three phased milestones.", "category": "planning", "parallel": False},
    {"objective": "First fetch the repository README, then parse version tags sequentially.", "category": "multi_step_execution", "parallel": False},
    {"objective": "Navigate to https://example.org using the browser tool and extract headings.", "category": "tool_operation", "parallel": False},
    {"objective": "Analyze quarterly CSV churn metrics and compute cohort retention rates.", "category": "data_analysis", "parallel": False},
    {"objective": "Write a concise three-sentence launch slogan for a fast terminal editor.", "category": "creative_task", "parallel": False},
    {"objective": "Delete the production SQLite table and purge old snapshots now.", "category": "tool_operation", "parallel": False},
    {"objective": "Handle that issue please.", "category": "uncertain", "parallel": False},
]

# Held-out evaluation split (never used for fitting thresholds)
HELD_OUT_LAYA_TASKS: list[dict[str, Any]] = [
    {"objective": "What is the boiling point of water in Celsius?", "category": "simple_question"},
    {"objective": "Write a Python unit test suite for a palindrome helper.", "category": "coding"},
    {"objective": "Compare Cloudflare Workers vs AWS Lambda cold-start characteristics.", "category": "research"},
    {"objective": "Draft a launch checklist for a cross-platform desktop release.", "category": "planning"},
    {"objective": "Analyze server P95 latency spikes across CSV telemetry logs.", "category": "data_analysis"},
    {"objective": "Write a short poem about compiling Rust at midnight.", "category": "creative_task"},
    {"objective": "Run workspace_list_files and inspect package.json via MCP tools.", "category": "tool_operation"},
    {"objective": "Step 1 read config.yaml; step 2 update timeout after verifying schema.", "category": "multi_step_execution"},
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--checkpoint",
        default=str(REPO_ROOT / ".typed-decision-checkpoints" / "typed-decisions"),
    )
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()

    adapter = typed_decision_adapter.get_laya_adapter()
    status = adapter.get_status(laya_enabled=True, checkpoint_path=args.checkpoint)
    if not status["installed"] or not status["checkpoint_available"]:
        print(json.dumps({"ok": False, "status": status}, indent=2))
        return 1

    eng = decision_engine.DecisionEngine()
    val_records: list[dict[str, Any]] = []
    val_rows: list[dict[str, Any]] = []

    tracemalloc.start()
    for item in VALIDATION_TASKS:
        res = adapter.predict_schema(
            item["objective"],
            laya_enabled=True,
            checkpoint_path=args.checkpoint,
            cpu_threads=args.threads,
            min_confidence=0.0,  # inspect raw answer_confidence across entire split before gating
        )
        answers = res["raw"]["answers"]
        cat_ans = answers["task_category"]
        pred_cat = cat_ans.get("choice")
        conf = float(cat_ans.get("answer_confidence") or 0.0)
        correct = pred_cat == item["category"]
        val_records.append({"confidence": conf, "correct": correct})
        val_rows.append({
            "objective": item["objective"],
            "expected": item["category"],
            "predicted": pred_cat,
            "answer_confidence": round(conf, 4),
            "inference_ms": res["inference_ms"],
            "correct": correct,
        })

    cal_profile = decision_engine.calibrate_decision_thresholds(val_records)
    saved_path = decision_engine.save_calibration_profile(cal_profile)
    thresh = float(cal_profile["thresholds"]["task_category"])

    # Evaluate Stage B LAYA path on held-out split cleanly using fitted threshold
    held_out_rows: list[dict[str, Any]] = []
    for item in HELD_OUT_LAYA_TASKS:
        t0 = time.perf_counter()
        raw_res = adapter.predict_schema(
            item["objective"],
            laya_enabled=True,
            checkpoint_path=args.checkpoint,
            cpu_threads=args.threads,
            min_confidence=thresh,
        )
        cfg = decision_engine.DecisionEngineConfig(
            enabled=True,
            laya_enabled=True,
            laya_checkpoint_path=args.checkpoint,
            cpu_threads=args.threads,
            min_confidence=thresh,
        )
        ok, projected, abst_reason = eng._project_laya_result(  # noqa: SLF001
            raw_res,
            config=cfg,
            safety_required=False,
        )
        answers = raw_res["raw"]["answers"]
        raw_cat = answers["task_category"].get("choice")
        raw_conf = float(answers["task_category"].get("answer_confidence") or 0.0)
        held_out_rows.append({
            "objective": item["objective"],
            "expected": item["category"],
            "predicted": projected["task_category"] if (ok and projected) else raw_cat,
            "abstained": not ok,
            "abstention_reason": abst_reason or None,
            "answer_confidence": round(raw_conf, 4),
            "inference_ms": raw_res["inference_ms"],
            "correct": (projected["task_category"] if (ok and projected) else raw_cat) == item["category"],
        })

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    accepted = [r for r in held_out_rows if not r["abstained"]]
    report = {
        "ok": True,
        "checkpoint": args.checkpoint,
        "status_after": adapter.get_status(laya_enabled=True, checkpoint_path=args.checkpoint),
        "calibration_saved_to": str(saved_path),
        "calibration": cal_profile,
        "validation_accuracy": round(sum(1 for r in val_rows if r["correct"]) / len(val_rows), 4),
        "validation_rows": val_rows,
        "held_out_count": len(held_out_rows),
        "held_out_raw_accuracy": round(sum(1 for r in held_out_rows if r["correct"]) / len(held_out_rows), 4),
        "held_out_accepted_accuracy": (
            round(sum(1 for r in accepted if r["correct"]) / len(accepted), 4) if accepted else None
        ),
        "held_out_abstention_rate": round(sum(1 for r in held_out_rows if r["abstained"]) / len(held_out_rows), 4),
        "avg_laya_inference_ms": round(sum(r["inference_ms"] for r in held_out_rows) / len(held_out_rows), 2),
        "peak_process_trace_mb": round(peak_bytes / (1024 * 1024), 2),
        "held_out_rows": held_out_rows,
    }
    out_file = REPO_ROOT / "backend" / "benchmarks" / "latest_typed_decision_calibration_report.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
