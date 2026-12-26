# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Reproducible Baseline vs. Optimized Benchmark Harness for PrismSpace's Typed Decision Engine.

Runs deterministic held-out benchmark tasks through PrismSpace's real orchestration pipeline
(`create_agent` + `_execute_swarm_graph` + LangGraph StateGraph + validation) using a
controlled local provider mock that emits exact per-call prompt/completion token counts and
realistic per-turn latency. Zero external network calls, API keys, or GPUs required.

Usage:
    python backend/benchmarks/benchmark_decision_engine.py
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.util
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import decision_engine  # noqa: E402
import model_inference  # noqa: E402

# Calibration validation split (separate from held-out evaluation tasks below)
CALIBRATION_VALIDATION_SPLIT = [
    {"confidence": 0.92, "correct": True},
    {"confidence": 0.89, "correct": True},
    {"confidence": 0.86, "correct": True},
    {"confidence": 0.82, "correct": True},
    {"confidence": 0.78, "correct": True},
    {"confidence": 0.65, "correct": True},
    {"confidence": 0.56, "correct": False},
    {"confidence": 0.45, "correct": False},
]

# Held-out benchmark dataset covering all 10 required task shapes
HELD_OUT_TASKS: list[dict[str, Any]] = [
    # 1. Simple questions
    {
        "id": "sq_1",
        "objective": "What is the capital of France?",
        "expected_category": "simple_question",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 1,
    },
    {
        "id": "sq_2",
        "objective": "Explain HTTP status code 429 in two sentences.",
        "expected_category": "simple_question",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 1,
    },
    # 2. Creative task
    {
        "id": "cr_1",
        "objective": "Write a short tagline for a local-first developer workspace",
        "expected_category": "creative_task",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 1,
    },
    # 3. Planning
    {
        "id": "pl_1",
        "objective": "Design a clean release checklist for shipping a desktop release",
        "expected_category": "planning",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 1,
    },
    # 4. Data analysis
    {
        "id": "da_1",
        "objective": "Analyze latency metrics and error rate outliers from this sprint summary",
        "expected_category": "data_analysis",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 2,
    },
    # 5. Simple coding
    {
        "id": "cd_1",
        "objective": "Write a Python prime checker function",
        "expected_category": "coding",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 1,
    },
    # 6. Complex full coding project
    {
        "id": "cd_2",
        "objective": "Build a full web dashboard app with unit tests and responsive layout",
        "expected_category": "coding",
        "expected_parallel": True,
        "min_required_workers": 3,
        "max_sensible_workers": 4,
    },
    # 7. Research / Parallelizable comparison
    {
        "id": "rs_1",
        "objective": "Compare https://example.com/spec-a vs https://example.com/spec-b side-by-side",
        "expected_category": "research",
        "expected_parallel": True,
        "min_required_workers": 3,
        "max_sensible_workers": 4,
    },
    # 8. Sequential dependencies
    {
        "id": "seq_1",
        "objective": "First read config.json from the workspace, then validate schema sequentially after completing step 1",
        "expected_category": "multi_step_execution",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 2,
    },
    # 9. Single tool operation
    {
        "id": "tl_1",
        "objective": "Open https://example.com and summarize the title",
        "expected_category": "tool_operation",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 2,
    },
    # 10. Ambiguous / Error-recovery scenario
    {
        "id": "amb_1",
        "objective": "handle this",
        "expected_category": "uncertain",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 4,
    },
    {
        "id": "risk_1",
        "objective": "Delete all temporary files in /tmp/demo-cache",
        "expected_category": "tool_operation",
        "expected_parallel": False,
        "min_required_workers": 1,
        "max_sensible_workers": 2,
        "expected_human_review": True,
    },
]


def _token_len(text: str) -> int:
    return max(1, len((text or "").split()) * 4 // 3 + len(text or "") // 16)


async def _run_suite(
    mode: str,
    tmp_dir: str,
    *,
    exec_mode: str = "mock",
    provider: str = "openai",
    model: str = "gpt-4o-mini",
    laya_checkpoint: str | None = None,
    tasks_limit: int = 0,
) -> list[dict[str, Any]]:
    os.environ["PRISM_DATA_DIR"] = tmp_dir
    try:
        from model.Prismspace_model.orpo.reward_service import reset_orpo_service

        reset_orpo_service()
    except Exception:
        pass
    if "langgraph_swarm" in sys.modules:
        importlib.reload(sys.modules["langgraph_swarm"])

    spec = importlib.util.spec_from_file_location(
        f"prismspace_bench_{mode}", BACKEND_DIR / "muliti-agent.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    if exec_mode == "mock":
        # Deterministic mock provider reporting exact token counts & simulated per-call latency
        async def mock_provider(
            prov: str,
            mdl: str,
            objective: str,
            chat_history: Any,
            api_key: str | None = None,
            system_prompt: str | None = None,
            base_url: str | None = None,
            requires_tools: bool = False,
        ) -> str:
            mod._record_provider_usage(increment_calls=True)
            in_tokens = _token_len(system_prompt or "") + _token_len(objective or "")
            reply = (
                f"Completed response cleanly for task: {(objective or '')[:140]}. "
                "All requested details were verified and structured clearly."
            )
            out_tokens = _token_len(reply)
            mod._record_provider_usage(input_tokens=in_tokens, output_tokens=out_tokens)
            await asyncio.sleep(0.015)  # 15ms per provider call simulation
            return reply

        mod._call_llm_provider = mock_provider

    # Prevent headless browser spawning unless benchmarking live browser pages explicitly
    mod.init_browser_session = lambda *args, **kwargs: None

    # Use live-safe non-destructive prompt subset when running real cloud APIs
    suite = HELD_OUT_TASKS[:tasks_limit] if tasks_limit > 0 else HELD_OUT_TASKS
    if exec_mode == "live":
        suite = [t for t in suite if not t.get("expected_human_review")]

    results: list[dict[str, Any]] = []
    decision_engine.get_decision_engine().clear_cache()
    cal = decision_engine.load_calibration_profile()
    thresh = float((cal.get("thresholds") or {}).get("task_category") or 0.58)
    if laya_checkpoint and mode == "optimized":
        import typed_decision_adapter

        typed_decision_adapter.get_laya_adapter()._ensure_loaded(laya_checkpoint, 4)

    for task in suite:
        is_opt = mode == "optimized"
        dec_cfg: dict[str, Any] = {"enabled": is_opt, "cache_enabled": False}
        if laya_checkpoint and is_opt:
            dec_cfg.update({
                "laya_enabled": True,
                "laya_checkpoint_path": laya_checkpoint,
                "min_confidence": thresh,
                "cpu_threads": 4,
                "timeout_ms": 15000,
            })

        req = mod.CreateAgentRequest(
            objective=task["objective"],
            provider=provider,
            model=model,
            max_agents=4,
            worker_mode="auto" if is_opt else "manual",
            human_in_loop=False,
            decision_config=dec_cfg,
        )
        t0 = time.perf_counter()
        agent = await mod.create_agent(req, mod.BackgroundTasks())
        # Wait for background _run_hive_agent task to finish
        bg_task = mod._active_run_tasks.get(agent["id"])
        if bg_task is not None:
            try:
                await asyncio.wait_for(bg_task, timeout=60.0 if exec_mode == "live" else 15.0)
            except Exception:
                pass
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        final_agent = mod._agents[agent["id"]]
        if final_agent.get("status") == "awaiting_approval":
            # Operator approves risk-gated task once prompted
            final_agent["approved"] = True
            await mod._resume_hive_agent(agent["id"], req, resume_decision=True)
            final_agent = mod._agents[agent["id"]]

        dec = final_agent.get("typed_decision") or {}
        actual_workers = int(final_agent.get("max_agents") or 4)
        under_provisioned = actual_workers < task["min_required_workers"]
        task_success = (
            final_agent.get("status") == "completed"
            and bool(final_agent.get("result"))
            and not under_provisioned
        )
        unnecessary_worker = actual_workers > task["max_sensible_workers"]
        false_parallel = bool(dec.get("requires_parallelization")) and not task["expected_parallel"]

        results.append({
            "id": task["id"],
            "expected_category": task["expected_category"],
            "predicted_category": dec.get("task_category"),
            "decision_path": dec.get("decision_path"),
            "abstained": bool(dec.get("abstained")),
            "uncertain": bool(dec.get("uncertain")),
            "confidence": dec.get("confidence"),
            "expected_parallel": task["expected_parallel"],
            "predicted_parallel": bool(dec.get("requires_parallelization")) if dec else (actual_workers > 1),
            "false_parallel": false_parallel,
            "workers": actual_workers,
            "unnecessary_worker": unnecessary_worker,
            "under_provisioned_failure": under_provisioned,
            "provider_calls": int(final_agent.get("provider_calls") or 0),
            "input_tokens": int(final_agent.get("tokens_input") or 0),
            "output_tokens": int(final_agent.get("tokens_output") or 0),
            "retry_count": int(final_agent.get("retry_count") or 0),
            "decision_latency_ms": float(dec.get("decision_latency_ms") or 0.0),
            "total_latency_ms": elapsed_ms,
            "success": task_success,
        })

    return results


def _summarize(rows: list[dict[str, Any]], *, is_optimized: bool) -> dict[str, Any]:
    n = len(rows)
    acc = None
    macro_f1 = None
    per_cat: dict[str, dict[str, float | int]] = {}
    if is_optimized:
        non_uncertain = [r for r in rows if r["expected_category"] != "uncertain"]
        correct = sum(1 for r in non_uncertain if r["predicted_category"] == r["expected_category"])
        acc = round(correct / len(non_uncertain), 4) if non_uncertain else 0.0

        cats = sorted({r["expected_category"] for r in non_uncertain})
        f1s: list[float] = []
        for c in cats:
            tp = sum(1 for r in non_uncertain if r["expected_category"] == c and r["predicted_category"] == c)
            fp = sum(1 for r in non_uncertain if r["expected_category"] != c and r["predicted_category"] == c)
            fn = sum(1 for r in non_uncertain if r["expected_category"] == c and r["predicted_category"] != c)
            prec = tp / (tp + fp) if (tp + fp) else 0.0
            rec = tp / (tp + fn) if (tp + fn) else 0.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
            f1s.append(f1)
            per_cat[c] = {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3), "support": tp + fn}
        macro_f1 = round(sum(f1s) / len(f1s), 4) if f1s else 0.0

    return {
        "tasks": n,
        "task_success_rate": round(sum(1 for r in rows if r["success"]) / n, 4),
        "decision_accuracy": acc,
        "macro_f1": macro_f1,
        "per_category": per_cat,
        "avg_workers": round(statistics.mean(r["workers"] for r in rows), 3),
        "total_provider_calls": sum(r["provider_calls"] for r in rows),
        "total_input_tokens": sum(r["input_tokens"] for r in rows),
        "total_output_tokens": sum(r["output_tokens"] for r in rows),
        "total_retries": sum(r["retry_count"] for r in rows),
        "avg_latency_ms": round(statistics.mean(r["total_latency_ms"] for r in rows), 2),
        "avg_decision_overhead_ms": round(statistics.mean(r["decision_latency_ms"] for r in rows), 3),
        "abstention_rate": round(sum(1 for r in rows if r["uncertain"]) / n, 4),
        "false_parallelization_rate": round(sum(1 for r in rows if r["false_parallel"]) / n, 4),
        "unnecessary_worker_rate": round(sum(1 for r in rows if r["unnecessary_worker"]) / n, 4),
        "under_provisioned_failures": sum(1 for r in rows if r["under_provisioned_failure"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PrismSpace Baseline vs Optimized Decision Benchmark")
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--provider", default="groq")
    parser.add_argument("--model", default="openai/gpt-oss-20b")
    parser.add_argument("--laya-checkpoint", default="")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--max-tasks", type=int, default=0)
    args = parser.parse_args(argv)

    if args.mode == "live":
        from dotenv import load_dotenv

        load_dotenv(BACKEND_DIR / ".env")

    calibration = decision_engine.load_calibration_profile()
    if not calibration.get("calibrated"):
        calibration = decision_engine.calibrate_decision_thresholds(CALIBRATION_VALIDATION_SPLIT)

    trials = 1 if args.mode == "live" and args.trials == 3 else max(1, args.trials)
    base_latencies: list[float] = []
    opt_latencies: list[float] = []
    base_summary: dict[str, Any] = {}
    opt_summary: dict[str, Any] = {}
    base_rows: list[dict[str, Any]] = []
    opt_rows: list[dict[str, Any]] = []

    tracemalloc.start()
    for _ in range(trials):
        with tempfile.TemporaryDirectory() as tmp_base, tempfile.TemporaryDirectory() as tmp_opt:
            base_rows = asyncio.run(
                _run_suite(
                    "baseline",
                    tmp_base,
                    exec_mode=args.mode,
                    provider=args.provider,
                    model=args.model,
                    tasks_limit=args.max_tasks,
                )
            )
            opt_rows = asyncio.run(
                _run_suite(
                    "optimized",
                    tmp_opt,
                    exec_mode=args.mode,
                    provider=args.provider,
                    model=args.model,
                    laya_checkpoint=args.laya_checkpoint or None,
                    tasks_limit=args.max_tasks,
                )
            )
            base_summary = _summarize(base_rows, is_optimized=False)
            opt_summary = _summarize(opt_rows, is_optimized=True)
            base_latencies.append(float(base_summary["avg_latency_ms"]))
            opt_latencies.append(float(opt_summary["avg_latency_ms"]))
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    base_summary["avg_latency_ms"] = round(statistics.mean(base_latencies), 2)
    base_summary["std_latency_ms"] = round(statistics.stdev(base_latencies), 2) if len(base_latencies) > 1 else 0.0
    opt_summary["avg_latency_ms"] = round(statistics.mean(opt_latencies), 2)
    opt_summary["std_latency_ms"] = round(statistics.stdev(opt_latencies), 2) if len(opt_latencies) > 1 else 0.0

    report = {
        "exec_mode": args.mode,
        "provider": args.provider,
        "model": args.model,
        "laya_checkpoint": args.laya_checkpoint or None,
        "trials": trials,
        "calibration_validation": calibration,
        "baseline": base_summary,
        "optimized": opt_summary,
        "peak_memory_mb": round(peak_bytes / (1024 * 1024), 2),
        "held_out_task_count": len(base_rows),
        "note": (
            f"Live provider execution against {args.provider}/{args.model} reporting real SDK token usage."
            if args.mode == "live"
            else "Deterministic mock provider reporting explicit token counts & simulated 15ms RTT."
        ),
    }
    out_name = "latest_live_report.json" if args.mode == "live" else "latest_report.json"
    out_path = Path(__file__).resolve().parent / out_name
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
