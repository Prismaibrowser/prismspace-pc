# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
backend/execution_plan.py
─────────────────────────
Builds, updates, and formats structured execution plans (`execution_plan`)
for PrismSpace agent runs so agents receive ordered steps and report live
step-by-step progress (`pending`, `in_progress`, `done`, `failed`, `cancelled`)
to the UI.
"""

from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlparse

StepStatus = str  # "pending" | "in_progress" | "done" | "failed" | "skipped" | "cancelled"

_NOISE_PREFIX_RE = re.compile(
    r"^(?:"
    r"primary objective:|your assigned subtask[^:]*:|"
    r"follow-up instructions[^:]*:|original goal:|"
    r"independently search(?: and gather verified facts[^:]*for)?|"
    r"separately search(?: and gather verified facts[^:]*for)?|"
    r"conduct an independent search[^:]*for|"
    r"analyze and extract structured findings for:?|"
    r"check configured mcp connections,\s*retrieve relevant mcp data,?\s*and assist with distributed subtasks for:?|"
    r"search angle \d+[^:]*:"
    r")\s*",
    re.IGNORECASE,
)

_ACTION_LEAD_RE = re.compile(
    r"^(analyze|build|check|collect|compare|compile|create|debug|design|draft|evaluate|"
    r"extract|fetch|find|fix|gather|generate|implement|inspect|investigate|list|look up|"
    r"navigate|open|optimize|plan|read|refine|remove|research|review|run|search|summarize|"
    r"test|update|verify|write)\b",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.utcnow().isoformat()


def _shorten_title(text: str, *, max_len: int = 58) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip().strip("'\"`"))
    if not cleaned:
        return ""
    if len(cleaned) <= max_len:
        return cleaned[0].upper() + cleaned[1:]
    cut = cleaned[: max_len - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,;:-")
    return (cut[0].upper() + cut[1:] + "…") if cut else cleaned[: max_len - 1] + "…"


def _extract_host(url: str) -> str:
    try:
        host = urlparse(url).netloc or ""
        return host.removeprefix("www.")
    except Exception:
        return ""


def _clean_objective_focus(objective: str) -> str:
    text = (objective or "").strip()
    if "Follow-up instructions from the user" in text:
        after = text.split("Follow-up instructions from the user", 1)[1]
        if ":" in after:
            text = after.split(":", 1)[1].strip()
    text = re.split(r"\n\s*\n|\[Attached files?:", text, maxsplit=1)[0].strip()
    text = re.sub(r"https?://\S+", lambda m: _extract_host(m.group(0)) or "target page", text)
    text = re.sub(r"\s+", " ", text).strip(" .,:;")
    return text


def summarize_step_title(
    *,
    subtask: str = "",
    role: str = "",
    objective: str = "",
    tab_mode: str = "separate_tabs",
    worker: str = "Agent-A",
    target_url: Optional[str] = None,
    comparative: bool = False,
) -> str:
    """Turn raw semantic subtask / objective text into a crisp imperative step title."""
    raw = (subtask or "").strip()
    cleaned = _NOISE_PREFIX_RE.sub("", raw).strip()
    cleaned = re.sub(r"\(independent of [^)]+\)", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*to answer:\s*.*$", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = cleaned.strip("'\" ")

    if target_url:
        host = _extract_host(target_url)
        if host and len(cleaned) > 48:
            return _shorten_title(f"Inspect {host} and extract details")

    role_l = (role or "").lower()
    focus = _clean_objective_focus(objective)

    if tab_mode == "code_workspace":
        if "architect" in role_l or worker == "Agent-A":
            return _shorten_title(f"Design architecture for {focus}" if focus else "Design architecture and plan")
        if "builder" in role_l or worker == "Agent-B":
            return _shorten_title(f"Build core files for {focus}" if focus else "Build core application files")
        if "mcp" in role_l or worker == "Agent-C":
            return "Add helper modules and MCP context"
        if "tester" in role_l or "verifier" in role_l or worker == "Agent-D":
            return "Run workspace checks, debug, and verify"

    if worker == "Agent-C" or "mcp" in role_l:
        if not cleaned or "configured mcp" in raw.lower():
            return "Gather MCP context and extra sources"

    if worker == "Agent-D" or "verifier" in role_l:
        return "Verify findings and synthesize result"

    if comparative and worker in ("Agent-A", "Agent-B"):
        quoted = re.search(r"'([^']{2,42})'", raw)
        if quoted:
            subject = quoted.group(1).strip()
            verb = "Research" if worker == "Agent-A" else "Gather"
            return _shorten_title(f"{verb} {subject} specs and details")
        if "angle 2" in raw.lower() or "counterpoints" in raw.lower():
            return _shorten_title(f"Gather trade-offs and alternatives for {focus}")

    if cleaned:
        # Remove trailing duplicate of full objective when noisy
        if len(cleaned) > 64 and focus and focus.lower() in cleaned.lower():
            idx = cleaned.lower().find(focus.lower())
            prefix = cleaned[:idx].strip(" :-")
            if prefix and len(prefix) <= 32:
                cleaned = f"{prefix} {focus}".strip()
        if not _ACTION_LEAD_RE.match(cleaned):
            if tab_mode == "same_tab" and worker == "Agent-A":
                cleaned = f"Navigate and inspect {cleaned}"
            elif tab_mode == "same_tab" and worker == "Agent-B":
                cleaned = f"Extract details for {cleaned}"
            elif worker == "Agent-A":
                cleaned = f"Research {cleaned}"
            elif worker == "Agent-B":
                cleaned = f"Analyze {cleaned}"
            else:
                cleaned = f"Execute {cleaned}"
        return _shorten_title(cleaned)

    if focus:
        if worker == "Agent-A":
            return _shorten_title(f"Investigate {focus}")
        if worker == "Agent-B":
            return _shorten_title(f"Analyze details for {focus}")
        return _shorten_title(focus)

    return f"Execute {role or worker} task"


def build_initial_execution_plan(
    objective: str,
    max_agents: int,
    semantic_plan: Optional[dict[str, Any]] = None,
    *,
    plan_completed: bool = False,
    is_followup: bool = False,
) -> list[dict[str, Any]]:
    """
    Create an ordered execution plan card (`pending` / `in_progress` / `done`)
    matching the swarm worker topology and objective.
    """
    count = max(1, min(4, int(max_agents or 1)))
    sem = semantic_plan or {}
    tab_mode = sem.get("tab_mode") or "separate_tabs"
    comparative = bool(sem.get("comparative"))
    assignments = sem.get("assignments") or []
    by_worker = {
        str(item.get("worker")): item
        for item in assignments
        if isinstance(item, dict) and item.get("worker")
    }
    focus = _clean_objective_focus(objective)
    now = _now_iso()

    if is_followup:
        plan_title = _shorten_title(f"Review follow-up: {focus}" if focus else "Review follow-up request")
    elif tab_mode == "code_workspace":
        plan_title = _shorten_title(f"Inspect scope and plan workspace build")
    elif focus:
        plan_title = _shorten_title(f"Inspect task scope and assign workers")
    else:
        plan_title = "Analyze prompt and assign workers"

    steps: list[dict[str, Any]] = [
        {
            "id": "step-plan",
            "title": plan_title,
            "status": "done" if plan_completed else "in_progress",
            "phase": "plan",
            "worker": None,
            "node": "plan_node",
            "detail": f"{count} worker{'s' if count > 1 else ''}" if plan_completed else "Planning…",
            "updated_at": now,
        }
    ]

    if count == 1:
        item_a = by_worker.get("Agent-A", {})
        exec_title = summarize_step_title(
            subtask=str(item_a.get("subtask") or focus),
            role=str(item_a.get("role") or "Lead"),
            objective=objective,
            tab_mode=tab_mode,
            worker="Agent-A",
            target_url=item_a.get("target_url"),
            comparative=comparative,
        )
        steps.append(
            {
                "id": "step-worker-a",
                "title": exec_title,
                "status": "pending",
                "phase": "execute",
                "worker": "Agent-A",
                "node": "single_worker",
                "detail": None,
                "updated_at": now,
            }
        )
    else:
        # Workers A, B (and C when >=3) execute primary work; D (or validate_node) verifies & synthesizes
        exec_workers = ["Agent-A", "Agent-B"] + (["Agent-C"] if count >= 3 else [])
        for wid in exec_workers:
            item = by_worker.get(wid, {})
            if tab_mode == "same_tab":
                node_name = (
                    "shared_agent_a"
                    if wid == "Agent-A"
                    else "shared_agent_b"
                    if wid == "Agent-B"
                    else "agent_c_mcp"
                )
            else:
                node_name = "parallel_agents_ab"

            step_title = summarize_step_title(
                subtask=str(item.get("subtask") or ""),
                role=str(item.get("role") or ""),
                objective=objective,
                tab_mode=tab_mode,
                worker=wid,
                target_url=item.get("target_url"),
                comparative=comparative,
            )
            steps.append(
                {
                    "id": f"step-worker-{wid.split('-')[-1].lower()}",
                    "title": step_title,
                    "status": "pending",
                    "phase": "execute",
                    "worker": wid,
                    "node": node_name,
                    "detail": None,
                    "updated_at": now,
                }
            )

    if count >= 4:
        verify_title = (
            "Run workspace checks, fix errors, and verify"
            if tab_mode == "code_workspace"
            else "Verify findings and synthesize final output"
        )
        verify_node = "agent_d_verify"
        verify_worker: Optional[str] = "Agent-D"
    else:
        verify_title = (
            "Run checks and finalize workspace output"
            if tab_mode == "code_workspace"
            else "Verify quality and deliver final response"
        )
        verify_node = "validate_node"
        verify_worker = None

    steps.append(
        {
            "id": "step-verify",
            "title": verify_title,
            "status": "pending",
            "phase": "verify",
            "worker": verify_worker,
            "node": verify_node,
            "detail": None,
            "updated_at": now,
        }
    )
    return steps


def merge_followup_execution_plan(
    prior_steps: Optional[list[dict[str, Any]]],
    followup_message: str,
    max_agents: int,
    semantic_plan: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Preserve prior completed steps and append a new follow-up execution cycle."""
    kept: list[dict[str, Any]] = []
    now = _now_iso()
    for idx, step in enumerate(prior_steps or []):
        s = copy.deepcopy(step)
        if s.get("status") == "done":
            s["id"] = f"{s.get('id', f'step-{idx}')}-r{len(kept)}"
            kept.append(s)

    next_round = build_initial_execution_plan(
        followup_message,
        max_agents,
        semantic_plan,
        plan_completed=False,
        is_followup=True,
    )
    suffix = f"-f{len(kept) + 1}"
    for s in next_round:
        s["id"] = f"{s['id']}{suffix}"
        s["updated_at"] = now
    return kept + next_round


def update_plan_step(
    steps: Optional[list[dict[str, Any]]],
    *,
    step_id: Optional[str] = None,
    worker: Optional[str] = None,
    phase: Optional[str] = None,
    status: Optional[str] = None,
    detail: Optional[str] = None,
    title: Optional[str] = None,
    only_latest: bool = True,
) -> list[dict[str, Any]]:
    """Immutably update matching execution plan step(s) by id, worker, or phase."""
    updated = copy.deepcopy(list(steps or []))
    now = _now_iso()
    indices = range(len(updated) - 1, -1, -1) if only_latest else range(len(updated))

    for i in indices:
        step = updated[i]
        # Skip frozen historical steps from prior follow-up rounds when matching by base id
        if step_id and step.get("id") != step_id and not str(step.get("id", "")).startswith(f"{step_id}-f"):
            continue
        if step_id and "-r" in str(step.get("id", "")) and step.get("status") == "done":
            continue
        if worker and step.get("worker") != worker:
            continue
        if phase and step.get("phase") != phase:
            continue

        if status is not None:
            step["status"] = status
        if detail is not None:
            step["detail"] = detail
        if title is not None:
            step["title"] = title
        step["updated_at"] = now
        if only_latest:
            break

    return updated


def finalize_plan_steps(
    steps: Optional[list[dict[str, Any]]],
    terminal_status: str,
) -> list[dict[str, Any]]:
    """Finalize remaining steps when a run completes, fails, or is cancelled."""
    updated = copy.deepcopy(list(steps or []))
    now = _now_iso()
    term = (terminal_status or "").lower()

    for step in updated:
        cur = step.get("status")
        if term == "completed":
            if cur in ("pending", "in_progress"):
                step["status"] = "done"
                step["updated_at"] = now
        elif term == "cancelled":
            if cur == "in_progress":
                step["status"] = "cancelled"
                step["updated_at"] = now
        elif term == "failed":
            if cur == "in_progress":
                step["status"] = "failed"
                step["updated_at"] = now

    return updated


def format_plan_prompt_block(
    steps: Optional[list[dict[str, Any]]],
    *,
    worker: Optional[str] = None,
) -> str:
    """Format the ordered execution plan so worker LLMs execute strictly according to plan."""
    if not steps:
        return ""
    lines = ["## Execution Plan (Follow this plan and complete your assigned step)"]
    for idx, step in enumerate(steps, 1):
        status = step.get("status") or "pending"
        marker = "[DONE]" if status == "done" else "[ACTIVE]" if status == "in_progress" else "[TODO]"
        owner = f" ({step['worker']})" if step.get("worker") else ""
        mine = " <-- YOUR STEP" if worker and step.get("worker") == worker else ""
        lines.append(f"{idx}. {marker} {step.get('title', '')}{owner}{mine}")
    return "\n".join(lines)
