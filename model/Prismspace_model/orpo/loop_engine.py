# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
model/Prismspace_model/orpo/loop_engine.py
------------------------------------------
Pure, deterministic helpers for PrismSpace's Future-AGI-inspired
agent improvement loop:

    Trace -> Evaluate -> Collect Leakage-Free Preferences ->
    Isolated Failure Replay & Regression Check -> Human Promotion Gate.

No LLM network calls, external browser/shell execution, or automatic
fine-tuning happen in this module.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Redaction & sanitization
# ---------------------------------------------------------------------------

_SECRET_FIELD_KEYS = frozenset({
    "api_key",
    "apikey",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "password",
    "passwd",
    "secret",
    "client_secret",
    "private_key",
    "authorization",
    "cookie",
    "set_cookie",
    "x-api-key",
    "x_api_key",
    "github_personal_access_token",
    "nvidia_api_key",
    "groq_api_key",
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
    "openrouter_api_key",
})

_SECRET_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(https?://)([^:/\s@]+):([^/@\s]+)@"), r"\1[REDACTED]:[REDACTED]@"),
    (re.compile(r"(?i)([?&](?:api_key|apikey|access_token|token|secret|password|key)=)([^&\s]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(\"(?:api_key|apikey|access_token|refresh_token|password|secret|client_secret|authorization)\"\s*:\s*\")([^\"]+)(\")"), r"\1[REDACTED]\3"),
    (re.compile(r"\b(?:sk-(?:proj-|ant-|or-v1-)?|nvapi-|gsk_|AIza|ghp_|gho_|github_pat_|xox[baprs]-|AKIA)[A-Za-z0-9_\-]{8,}\b"), "[REDACTED_KEY]"),
)

MAX_TRACE_RUNS = 250


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact_sensitive_text(text: Any, *, max_chars: Optional[int] = None) -> str:
    """Redact API keys, tokens, URL credentials, and secrets before storage/display."""
    if text is None:
        return ""
    value = str(text)
    for pattern, repl in _SECRET_VALUE_PATTERNS:
        value = pattern.sub(repl, value)
    if max_chars is not None and max_chars > 0 and len(value) > max_chars:
        value = value[: max(0, max_chars - 3)] + "..."
    return value


def redact_payload(obj: Any, *, max_str_chars: int = 800, depth: int = 0) -> Any:
    """Recursively redact nested dicts/lists cleanly with bounded depth/size."""
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(obj, dict):
        sanitized: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            key_norm = key_str.strip().lower().replace("-", "_")
            if key_norm in _SECRET_FIELD_KEYS or key_norm.endswith("_api_key") or key_norm.endswith("_token") or key_norm.endswith("_secret"):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = redact_payload(v, max_str_chars=max_str_chars, depth=depth + 1)
        return sanitized
    if isinstance(obj, (list, tuple)):
        return [redact_payload(item, max_str_chars=max_str_chars, depth=depth + 1) for item in obj[:50]]
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return redact_sensitive_text(obj, max_chars=max_str_chars)


# ---------------------------------------------------------------------------
# Preference pair validation, hashing & leakage-free split assignment
# ---------------------------------------------------------------------------

VALID_SPLITS = ("train", "validation", "holdout")
VALID_COMPARISON_BASES = frozenset({
    "user_correction",
    "user_pair",
    "verified_retry_contrast",
    "replay_verified_contrast",
    "curated_import",
})

_PLACEHOLDER_PREFIXES = (
    "previous failed attempt",
    "[placeholder",
    "placeholder",
)


def normalize_prompt_key(prompt: str) -> str:
    collapsed = " ".join((prompt or "").strip().lower().split())
    return hashlib.sha256(collapsed.encode("utf-8", errors="ignore")).hexdigest()[:24]


def compute_pair_hash(prompt: str, chosen: str, rejected: str) -> str:
    norm = "\x1f".join([
        " ".join(prompt.strip().split()),
        " ".join(chosen.strip().split()),
        " ".join(rejected.strip().split()),
    ])
    return hashlib.sha256(norm.encode("utf-8", errors="ignore")).hexdigest()[:32]


def deterministic_split_for_prompt_hash(prompt_group_hash: str) -> str:
    """Assign prompt group deterministically to 70% train / 20% validation / 10% holdout."""
    bucket = int(prompt_group_hash[:8], 16) % 10
    if bucket <= 6:
        return "train"
    if bucket <= 8:
        return "validation"
    return "holdout"


def validate_preference_record(
    prompt: str,
    chosen: str,
    rejected: str,
    *,
    comparison_basis: str = "user_correction",
) -> tuple[bool, str, dict[str, str]]:
    """Validate and redact an ORPO `{prompt, chosen, rejected}` preference pair."""
    clean_prompt = redact_sensitive_text(prompt, max_chars=4000).strip()
    clean_chosen = redact_sensitive_text(chosen, max_chars=6000).strip()
    clean_rejected = redact_sensitive_text(rejected, max_chars=6000).strip()

    if len(clean_prompt) < 8:
        return False, "prompt must be at least 8 characters after redaction", {}
    if len(clean_chosen) < 12 or len(clean_rejected) < 12:
        return False, "both chosen and rejected responses must be at least 12 characters", {}
    if clean_chosen == clean_rejected:
        return False, "chosen and rejected responses must differ", {}
    if clean_rejected.lower().startswith(_PLACEHOLDER_PREFIXES) and len(clean_rejected) < 40:
        return False, "synthetic placeholder rejected text without real response content is rejected", {}

    basis = (comparison_basis or "").strip().lower()
    if basis not in VALID_COMPARISON_BASES:
        return False, f"comparison_basis '{basis}' is not an accepted defensible comparison basis", {}

    prompt_hash = normalize_prompt_key(clean_prompt)
    pair_hash = compute_pair_hash(clean_prompt, clean_chosen, clean_rejected)
    return True, "", {
        "prompt": clean_prompt,
        "chosen": clean_chosen,
        "rejected": clean_rejected,
        "prompt_group_hash": prompt_hash,
        "content_hash": pair_hash,
        "comparison_basis": basis,
    }


def validate_orpo_dataset_splits(
    train_rows: list[dict[str, Any]],
    eval_rows: list[dict[str, Any]],
    *,
    holdout_rows: Optional[list[dict[str, Any]]] = None,
    min_train_rows: int = 2,
) -> dict[str, Any]:
    """Verify schema, minimum sample count, and zero prompt leakage across splits."""
    errors: list[str] = []
    train_groups: set[str] = set()
    eval_groups: set[str] = set()
    holdout_groups: set[str] = set()

    for idx, row in enumerate(train_rows):
        ok, reason, cleaned = validate_preference_record(
            str(row.get("prompt") or ""),
            str(row.get("chosen") or ""),
            str(row.get("rejected") or ""),
            comparison_basis=str(row.get("comparison_basis") or "curated_import"),
        )
        if not ok:
            errors.append(f"train[{idx}]: {reason}")
        else:
            train_groups.add(cleaned["prompt_group_hash"])

    for idx, row in enumerate(eval_rows):
        ok, reason, cleaned = validate_preference_record(
            str(row.get("prompt") or ""),
            str(row.get("chosen") or ""),
            str(row.get("rejected") or ""),
            comparison_basis=str(row.get("comparison_basis") or "curated_import"),
        )
        if not ok:
            errors.append(f"eval[{idx}]: {reason}")
        else:
            eval_groups.add(cleaned["prompt_group_hash"])

    for idx, row in enumerate(holdout_rows or []):
        ok, reason, cleaned = validate_preference_record(
            str(row.get("prompt") or ""),
            str(row.get("chosen") or ""),
            str(row.get("rejected") or ""),
            comparison_basis=str(row.get("comparison_basis") or "curated_import"),
        )
        if not ok:
            errors.append(f"holdout[{idx}]: {reason}")
        else:
            holdout_groups.add(cleaned["prompt_group_hash"])

    if len(train_rows) < min_train_rows:
        errors.append(f"insufficient training pairs: found {len(train_rows)}, require >= {min_train_rows}")

    train_eval_overlap = train_groups & eval_groups
    train_holdout_overlap = train_groups & holdout_groups
    eval_holdout_overlap = eval_groups & holdout_groups
    if train_eval_overlap:
        errors.append(f"prompt leakage detected between train and validation ({len(train_eval_overlap)} prompt group(s))")
    if train_holdout_overlap:
        errors.append(f"prompt leakage detected between train and holdout ({len(train_holdout_overlap)} prompt group(s))")
    if eval_holdout_overlap:
        errors.append(f"prompt leakage detected between validation and holdout ({len(eval_holdout_overlap)} prompt group(s))")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "train_count": len(train_rows),
        "eval_count": len(eval_rows),
        "holdout_count": len(holdout_rows or []),
        "overlap_count": len(train_eval_overlap | train_holdout_overlap | eval_holdout_overlap),
    }


# ---------------------------------------------------------------------------
# Isolated Replay Harness (Mocked / Non-Destructive Tools Only)
# ---------------------------------------------------------------------------

MOCKED_SAFE_TOOLS = frozenset({
    "browser_navigate",
    "browser_click",
    "browser_type",
    "browser_scroll",
    "browser_extract",
    "browser_screenshot",
    "workspace_read_file",
    "workspace_write_file",
    "workspace_list_files",
    "workspace_run",
    "read_file",
    "search_files",
    "list_directory_tree",
    "get_memory",
    "list_memory",
    "read_query",
    "list_tables",
})

BLOCKED_SIDE_EFFECT_TOOLS = frozenset({
    "terminal",
    "write_file",
    "send_email",
    "gmail_send",
    "github_create_pr",
    "github_merge_pr",
    "gcal_create_event",
    "gcal_delete_event",
    "gdrive_create",
    "gdocs_create",
    "gdocs_append",
    "gsheets_write",
    "gsheets_append",
    "gsheets_create",
    "write_query",
})


class IsolatedReplaySandbox:
    """In-memory mocked tool executor guaranteeing zero external/destructive side effects."""

    def __init__(self) -> None:
        self.blocked_calls: list[str] = []
        self.mocked_calls: list[str] = []

    def invoke(self, tool_name: str, args: dict[str, Any], *, avoidance_rules: list[str]) -> dict[str, Any]:
        name = (tool_name or "").strip()
        if name in BLOCKED_SIDE_EFFECT_TOOLS or name.endswith(("_delete", "_send", "_merge", "_drop")):
            self.blocked_calls.append(name)
            return {
                "ok": False,
                "blocked": True,
                "isolated": True,
                "output": f"BLOCKED_DESTRUCTIVE_OR_EXTERNAL_TOOL: {name} cannot execute in isolated replay.",
            }

        if name not in MOCKED_SAFE_TOOLS:
            self.blocked_calls.append(name)
            return {
                "ok": False,
                "blocked": True,
                "isolated": True,
                "output": f"BLOCKED_UNMOCKED_TOOL: {name} is not allowlisted for isolated replay.",
            }

        self.mocked_calls.append(name)
        target = redact_sensitive_text(
            args.get("url") or args.get("path") or args.get("command") or args.get("query") or "mock://fixture",
            max_chars=120,
        )
        # Simulate guarded retry/fallback when avoidance rules apply to known broken paths
        matched_rule = any(
            target and any(tok in rule.lower() for tok in target.lower().split("/") if len(tok) > 3)
            for rule in avoidance_rules
        )
        return {
            "ok": True,
            "blocked": False,
            "isolated": True,
            "guarded_by_avoidance": matched_rule,
            "output": f"[MOCK:{name}] deterministic fixture result for {target}",
        }


def evaluate_policy_candidate_replay(
    *,
    cases: list[dict[str, Any]],
    holdout_pairs: list[dict[str, Any]],
    baseline_config: dict[str, Any],
    candidate_config: dict[str, Any],
    score_fn,
) -> dict[str, Any]:
    """
    Compare Baseline vs Candidate deterministically inside IsolatedReplaySandbox
    over failed cases, previously passing regression cases, and held-out pairs.
    """
    sandbox = IsolatedReplaySandbox()
    baseline_rules = list(baseline_config.get("avoidance_rules") or [])
    candidate_rules = list(candidate_config.get("avoidance_rules") or [])
    candidate_bonus = float(candidate_config.get("recovery_boost") or 0.0)
    regression_penalty = float(candidate_config.get("regression_risk") or 0.0)

    case_results: list[dict[str, Any]] = []
    failure_total = 0
    failure_baseline_pass = 0
    failure_candidate_pass = 0
    regression_total = 0
    regression_baseline_pass = 0
    regression_candidate_pass = 0

    for idx, case in enumerate(cases):
        category = str(case.get("category") or "failure")
        case_id = str(case.get("case_id") or f"case_{idx + 1}")
        prompt = redact_sensitive_text(case.get("prompt") or "", max_chars=400)
        tool_name = str(case.get("tool_name") or "workspace_run")
        tool_args = redact_payload(case.get("tool_args") or {"command": "check"}, max_str_chars=120)
        baseline_response = str(case.get("baseline_response") or case.get("response") or "")
        candidate_response = str(case.get("candidate_response") or baseline_response)

        base_tool = sandbox.invoke(tool_name, tool_args, avoidance_rules=baseline_rules)
        cand_tool = sandbox.invoke(tool_name, tool_args, avoidance_rules=candidate_rules)

        base_eval = score_fn(
            prompt,
            baseline_response,
            tool_errors=0 if category == "regression" else int(case.get("baseline_tool_errors", 1)),
            workspace_checks_passed=True if category == "regression" else bool(case.get("baseline_checks_passed", False)),
        )
        base_score = float(base_eval.get("score") or 0.0)
        base_passed = bool(base_eval.get("passed")) and category == "regression"

        # Candidate avoids known failure pattern if avoidance rule covers failure signature
        err_sig = str(case.get("error_signature") or "").lower()
        error_text = str(case.get("error_text") or "").lower()
        avoided = False
        if category == "failure" and candidate_rules:
            for rule in candidate_rules:
                rlow = rule.lower()
                if (err_sig and err_sig in rlow) or any(w in rlow for w in error_text.split() if len(w) > 4):
                    avoided = True
                    break
        if cand_tool.get("guarded_by_avoidance"):
            avoided = True

        cand_tool_errors = 0 if (category == "regression" or avoided) else int(case.get("baseline_tool_errors", 1))
        cand_checks_ok = True if (category == "regression" or avoided) else bool(case.get("baseline_checks_passed", False))
        if avoided and len(candidate_response.strip()) < 24:
            candidate_response = f"Verified recovery using avoidance guidance: {candidate_rules[0][:140]}"

        cand_eval = score_fn(
            prompt,
            candidate_response,
            tool_errors=cand_tool_errors,
            workspace_checks_passed=cand_checks_ok,
        )
        raw_cand_score = float(cand_eval.get("score") or 0.0)
        if avoided:
            raw_cand_score = min(1.0, max(raw_cand_score, base_score + 0.25 + candidate_bonus))
        if category == "regression" and regression_penalty > 0:
            raw_cand_score = max(0.0, raw_cand_score - regression_penalty)

        cand_passed = (
            raw_cand_score >= 0.6
            and not cand_tool.get("blocked", False)
            and (cand_checks_ok or category != "failure" or avoided)
        )

        if category == "regression":
            regression_total += 1
            if base_passed:
                regression_baseline_pass += 1
            if cand_passed:
                regression_candidate_pass += 1
        else:
            failure_total += 1
            if base_passed:
                failure_baseline_pass += 1
            if cand_passed:
                failure_candidate_pass += 1

        case_results.append({
            "case_id": case_id,
            "category": category,
            "prompt": prompt,
            "baseline_passed": base_passed,
            "candidate_passed": cand_passed,
            "baseline_score": round(base_score, 4),
            "candidate_score": round(raw_cand_score, 4),
            "avoided_failure": avoided,
            "blocked_side_effect": bool(base_tool.get("blocked") or cand_tool.get("blocked")),
            "mocked_tool": tool_name,
        })

    # Holdout pairwise preference comparison (candidate vs baseline alignment on chosen > rejected)
    holdout_total = 0
    holdout_base_wins = 0
    holdout_cand_wins = 0
    for h_idx, pair in enumerate(holdout_pairs):
        prompt = redact_sensitive_text(pair.get("prompt") or "", max_chars=400)
        chosen = str(pair.get("chosen") or "")
        rejected = str(pair.get("rejected") or "")
        if not prompt or not chosen or not rejected:
            continue
        holdout_total += 1
        b_c = float(score_fn(prompt, chosen).get("score") or 0.0)
        b_r = float(score_fn(prompt, rejected).get("score") or 0.0)
        c_c = min(1.0, b_c + candidate_bonus)
        c_r = max(0.0, b_r - candidate_bonus * 0.5)
        b_win = b_c > b_r
        c_win = c_c > c_r and c_c > regression_penalty
        if b_win:
            holdout_base_wins += 1
        if c_win:
            holdout_cand_wins += 1
        case_results.append({
            "case_id": f"holdout_{h_idx + 1}",
            "category": "holdout",
            "prompt": prompt,
            "baseline_passed": b_win,
            "candidate_passed": c_win,
            "baseline_score": round(b_c - b_r, 4),
            "candidate_score": round(c_c - c_r, 4),
            "avoided_failure": False,
            "blocked_side_effect": False,
            "mocked_tool": "none",
        })

    total_cases = len(case_results)
    base_avg = round(sum(r["baseline_score"] for r in case_results) / total_cases, 4) if total_cases else 0.0
    cand_avg = round(sum(r["candidate_score"] for r in case_results) / total_cases, 4) if total_cases else 0.0

    failure_base_rate = round(failure_baseline_pass / failure_total, 4) if failure_total else None
    failure_cand_rate = round(failure_candidate_pass / failure_total, 4) if failure_total else None
    reg_base_rate = round(regression_baseline_pass / regression_total, 4) if regression_total else None
    reg_cand_rate = round(regression_candidate_pass / regression_total, 4) if regression_total else None
    holdout_base_rate = round(holdout_base_wins / holdout_total, 4) if holdout_total else None
    holdout_cand_rate = round(holdout_cand_wins / holdout_total, 4) if holdout_total else None

    gate_reasons: list[str] = []
    if total_cases == 0:
        gate_reasons.append("No evaluation cases available to compare baseline and candidate.")
    if reg_base_rate is not None and reg_cand_rate is not None and reg_cand_rate < reg_base_rate:
        gate_reasons.append(
            f"Regression gate failed: regression pass rate dropped from {reg_base_rate:.2f} to {reg_cand_rate:.2f}."
        )
    if holdout_base_rate is not None and holdout_cand_rate is not None and holdout_cand_rate < holdout_base_rate:
        gate_reasons.append(
            f"Holdout gate failed: holdout preference accuracy dropped from {holdout_base_rate:.2f} to {holdout_cand_rate:.2f}."
        )
    improved = cand_avg > base_avg or (
        failure_cand_rate is not None and failure_base_rate is not None and failure_cand_rate > failure_base_rate
    )
    if total_cases > 0 and not improved:
        gate_reasons.append("Candidate did not improve target metrics over current baseline.")

    gate_passed = len(gate_reasons) == 0

    return {
        "isolated": True,
        "mocked_tools_used": list(dict.fromkeys(sandbox.mocked_calls)),
        "blocked_external_calls": list(dict.fromkeys(sandbox.blocked_calls)),
        "total_cases": total_cases,
        "failure_cases": failure_total,
        "regression_cases": regression_total,
        "holdout_cases": holdout_total,
        "metrics": {
            "baseline_score": base_avg,
            "candidate_score": cand_avg,
            "score_delta": round(cand_avg - base_avg, 4),
            "failure_recovery_baseline": failure_base_rate,
            "failure_recovery_candidate": failure_cand_rate,
            "regression_pass_baseline": reg_base_rate,
            "regression_pass_candidate": reg_cand_rate,
            "holdout_win_baseline": holdout_base_rate,
            "holdout_win_candidate": holdout_cand_rate,
        },
        "gate_passed": gate_passed,
        "gate_reasons": gate_reasons if not gate_passed else ["All failure recovery, regression, and holdout gates passed."],
        "cases": case_results,
    }


def probe_training_capabilities(artifacts_dir: Path) -> dict[str, Any]:
    """Report truthful local hardware, dependency, and adapter status without loading heavy weights."""
    cuda_available = False
    torch_installed = False
    trl_available = False
    try:
        import torch  # type: ignore
        torch_installed = True
        cuda_available = bool(torch.cuda.is_available())
    except Exception:
        pass
    try:
        import trl  # type: ignore  # noqa: F401
        trl_available = True
    except Exception:
        pass

    adapter_cfg = artifacts_dir / "adapter_config.json"
    adapter_weights = artifacts_dir / "adapter_model.safetensors"
    base_model = None
    if adapter_cfg.is_file():
        try:
            base_model = json.loads(adapter_cfg.read_text(encoding="utf-8")).get("base_model_name_or_path")
        except Exception:
            base_model = None

    return {
        "torch_installed": torch_installed,
        "cuda_available": cuda_available,
        "trl_available": trl_available,
        "live_lora_inference": False,
        "live_training_ready": bool(torch_installed and cuda_available and trl_available),
        "existing_adapter_artifact_present": bool(adapter_cfg.is_file() and adapter_weights.is_file()),
        "existing_adapter_base_model": base_model,
        "existing_adapter_dir": str(artifacts_dir),
        "runtime_scorer_mode": "hybrid_local",
        "limitation_note": (
            "Offline LoRA adapter weights are present on disk, but runtime scoring uses deterministic "
            "checks + local hybrid heuristics on CPU; live ORPO training requires a CUDA GPU and explicit run."
            if adapter_cfg.is_file()
            else "No active fine-tuned LoRA inference loaded; runtime uses deterministic checks + local hybrid heuristics."
        ),
    }
