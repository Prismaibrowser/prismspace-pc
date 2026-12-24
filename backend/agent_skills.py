# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Selective skill registry and token-budgeted loader for PrismSpace Agent Swarm.

Reads built-in skills from `agent-skills/<id>/SKILL.md` and user-uploaded custom
skills from `agent-skills/custom/<id>/SKILL.md`. Implements progressive disclosure:
1) Always advertise a compact 1-line catalog + `read_skill(name)` tool.
2) Inject distilled excerpts for at most 2 task-relevant or user-pinned skills so
   fast models stay focused without prompt bloat.
"""
from __future__ import annotations

import pathlib
import re
import os
from typing import Any, Optional
from runtime_paths import data_dir, resource_dir

SKILLS_ROOT = pathlib.Path(os.environ.get("PRISM_SKILLS_DIR", str(resource_dir() / "agent-skills")))
if os.environ.get("PRISM_CUSTOM_SKILLS_DIR"):
    CUSTOM_SKILLS_DIR = pathlib.Path(os.environ["PRISM_CUSTOM_SKILLS_DIR"])
elif os.environ.get("PRISM_DATA_DIR"):
    CUSTOM_SKILLS_DIR = data_dir() / "agent-skills" / "custom"
else:
    CUSTOM_SKILLS_DIR = SKILLS_ROOT / "custom"
MAX_SKILL_FILE_BYTES = 200 * 1024
MAX_INJECTED_SKILLS = 2
MAX_CHARS_PER_INJECTED_SKILL = 1400

_KEYWORD_HINTS: dict[str, tuple[str, ...]] = {
    "coding": (
        "react", "next", "nextjs", "typescript", "tsx", "jsx", "javascript", "code",
        "component", "build", "app", "implement", "refactor", "bug", "function", "api",
    ),
    "designing": (
        "design", "ui", "ux", "landing", "page", "website", "css", "tailwind",
        "typography", "layout", "beauty", "visual", "portfolio", "dashboard", "theme",
    ),
    "tool-calling": (
        "gmail", "email", "drive", "gdrive", "docs", "sheets", "calendar", "github",
        "repo", "issue", "pr", "browser", "playwright", "scrape", "url", "http",
        "file", "terminal", "sql", "sqlite", "search", "tool", "mcp",
    ),
    "auditing": (
        "audit", "review", "security", "vulnerability", "lint", "inspect",
        "regression", "quality", "performance", "check", "verify",
    ),
    "pdf-generation": ("pdf", "report", "invoice", "document", "printable", "reportlab"),
    "excel-generation": ("excel", "xlsx", "spreadsheet", "workbook", "csv", "sheet", "openpyxl", "pandas"),
}


def _ensure_dirs() -> None:
    SKILLS_ROOT.mkdir(parents=True, exist_ok=True)
    CUSTOM_SKILLS_DIR.mkdir(parents=True, exist_ok=True)


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-_]+", "-", (raw or "").strip().lower()).strip("-_")
    return slug[:64] or "custom-skill"


def _parse_frontmatter(raw_text: str, fallback_id: str) -> tuple[dict[str, Any], str]:
    text = raw_text.lstrip("\ufeff")
    meta: dict[str, Any] = {
        "name": fallback_id,
        "description": "",
        "tags": [],
        "category": fallback_id,
    }
    body = text

    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            fm_lines = parts[1].splitlines()
            body = parts[2].lstrip("\r\n")
            for line in fm_lines:
                if ":" not in line or line.startswith(" "):
                    continue
                k, _, v = line.partition(":")
                key = k.strip().lower()
                val = v.strip().strip('"').strip("'")
                if key == "name" and val:
                    meta["name"] = val
                elif key == "description" and val:
                    meta["description"] = val
                elif key == "category" and val:
                    meta["category"] = val
                elif key == "tags":
                    cleaned = val.strip("[]")
                    meta["tags"] = [t.strip().strip('"').strip("'").lower() for t in cleaned.split(",") if t.strip()]

    if not meta["description"]:
        for line in body.splitlines():
            clean = line.strip().lstrip("#").strip()
            if clean:
                meta["description"] = clean[:180]
                break

    return meta, body.strip()


def _infer_category(skill_id: str, meta: dict[str, Any]) -> str:
    sid = skill_id.lower()
    if sid in ("coding", "designing", "tool-calling", "auditing", "pdf-generation", "excel-generation"):
        return sid
    cat = str(meta.get("category") or "").strip().lower()
    return cat or "custom"


def list_skills() -> list[dict[str, Any]]:
    """Return metadata for all built-in (`agent-skills/*`) and custom (`agent-skills/custom/*`) skills."""
    _ensure_dirs()
    entries: list[dict[str, Any]] = []

    def _read_skill_dir(skill_dir: pathlib.Path, source: str, prefix: str = "") -> None:
        md_file = skill_dir / "SKILL.md"
        if not md_file.is_file():
            return
        try:
            raw = md_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        skill_id = f"{prefix}{skill_dir.name}"
        meta, body = _parse_frontmatter(raw, skill_dir.name)
        entries.append({
            "id": skill_id,
            "slug": skill_dir.name,
            "name": str(meta.get("name") or skill_dir.name),
            "description": str(meta.get("description") or ""),
            "category": _infer_category(skill_dir.name, meta),
            "tags": meta.get("tags") or [],
            "source": source,
            "char_count": len(body),
            "preview": body[:240],
        })

    for item in sorted(SKILLS_ROOT.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_dir() or item.name == "custom" or item.name.startswith("."):
            continue
        _read_skill_dir(item, "builtin")

    for item in sorted(CUSTOM_SKILLS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_dir() or item.name.startswith("."):
            continue
        _read_skill_dir(item, "custom", prefix="custom:")

    return entries


def read_skill_content(skill_ref: str) -> Optional[dict[str, Any]]:
    """Load full metadata & markdown body for a skill id or name."""
    _ensure_dirs()
    target = (skill_ref or "").strip().lower()
    if not target:
        return None

    for item in list_skills():
        if item["id"].lower() == target or item["slug"].lower() == target or item["name"].lower() == target:
            folder = (
                CUSTOM_SKILLS_DIR / item["slug"]
                if item["source"] == "custom"
                else SKILLS_ROOT / item["slug"]
            )
            md_file = folder / "SKILL.md"
            if md_file.is_file():
                raw = md_file.read_text(encoding="utf-8", errors="replace")
                _, body = _parse_frontmatter(raw, item["slug"])
                return {**item, "content": body}
    return None


def save_custom_skill(
    filename: str,
    content: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> dict[str, Any]:
    """Save a user-uploaded custom SKILL.md / .md file safely into `agent-skills/custom/<slug>/SKILL.md`."""
    _ensure_dirs()
    raw = (content or "").strip()
    if not raw:
        raise ValueError("Skill file content cannot be empty.")
    if len(raw.encode("utf-8")) > MAX_SKILL_FILE_BYTES:
        raise ValueError("Skill file exceeds 200KB limit.")

    base_name = pathlib.Path(filename or "custom-skill.md").stem
    if base_name.lower() == "skill":
        base_name = name or "custom-skill"
    slug = _slugify(name or base_name)

    target_dir = (CUSTOM_SKILLS_DIR / slug).resolve()
    if not str(target_dir).startswith(str(CUSTOM_SKILLS_DIR.resolve())):
        raise ValueError("Invalid skill path.")
    target_dir.mkdir(parents=True, exist_ok=True)

    meta, body = _parse_frontmatter(raw, slug)
    final_name = (name or meta.get("name") or slug).strip()
    final_desc = (description or meta.get("description") or "Custom user-supplied workflow skill.").strip()

    if raw.lstrip("\ufeff").startswith("---"):
        stored_text = raw
    else:
        stored_text = (
            f"---\n"
            f"name: {final_name}\n"
            f"description: {final_desc}\n"
            f"category: custom\n"
            f"---\n\n"
            f"{body}\n"
        )

    (target_dir / "SKILL.md").write_text(stored_text, encoding="utf-8")
    return {
        "id": f"custom:{slug}",
        "slug": slug,
        "name": final_name,
        "description": final_desc,
        "category": "custom",
        "tags": meta.get("tags") or [],
        "source": "custom",
        "char_count": len(body),
    }


def delete_custom_skill(skill_id: str) -> bool:
    """Delete a user-uploaded custom skill (`custom:<slug>` or `<slug>` inside `agent-skills/custom/`)."""
    _ensure_dirs()
    slug = skill_id.replace("custom:", "", 1).strip()
    slug = _slugify(slug)
    target_dir = (CUSTOM_SKILLS_DIR / slug).resolve()
    if not str(target_dir).startswith(str(CUSTOM_SKILLS_DIR.resolve())) or target_dir == CUSTOM_SKILLS_DIR.resolve():
        return False
    if not target_dir.exists():
        return False
    import shutil
    shutil.rmtree(target_dir, ignore_errors=True)
    return True


def _score_skill_relevance(skill: dict[str, Any], query_text: str) -> int:
    q = query_text.lower()
    words = set(re.findall(r"[a-z0-9_-]{2,}", q))
    score = 0

    sid = skill["slug"].lower()
    for kw in _KEYWORD_HINTS.get(sid, ()):
        if kw in q:
            score += 4

    meta_tokens = set(
        re.findall(
            r"[a-z0-9_-]{3,}",
            f"{skill['name']} {skill['description']} {' '.join(skill.get('tags') or [])}".lower(),
        )
    )
    score += len(words & meta_tokens) * 2

    # Prefer custom user skills gently when they share topical keywords
    if skill["source"] == "custom" and (words & meta_tokens):
        score += 3
    return score


def _distill_skill_body(body: str, skill_id: str, limit: int = MAX_CHARS_PER_INJECTED_SKILL) -> str:
    if len(body) <= limit:
        return body
    truncated = body[:limit].rsplit("\n", 1)[0].rstrip()
    return f"{truncated}\n\n... (call `read_skill` with `name=\"{skill_id}\"` for complete details)"


def build_skill_prompt_section(
    objective: str = "",
    selected_skills: Optional[list[str]] = None,
    worker_role: Optional[str] = None,
    compact: bool = False,
) -> str:
    """
    Build a concise, progressive-disclosure skill section for the system prompt.
    Never dumps all large SKILL.md bodies simultaneously.
    """
    all_skills = list_skills()
    if not all_skills:
        return ""

    pinned_ids = {s.strip().lower() for s in (selected_skills or []) if s and s.strip()}
    query_context = f"{objective or ''} {worker_role or ''}".strip()
    max_injected = 2 if pinned_ids or not compact else 1
    char_limit = 750 if compact else MAX_CHARS_PER_INJECTED_SKILL

    chosen: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. Include pinned skills first (capped)
    if pinned_ids:
        for s in all_skills:
            if s["id"].lower() in pinned_ids or s["slug"].lower() in pinned_ids:
                chosen.append(s)
                seen_ids.add(s["id"])
                if len(chosen) >= max_injected:
                    break

    # 2. Fill remaining slots (up to max_injected) with highest-scoring relevant skills
    if len(chosen) < max_injected and query_context:
        ranked = sorted(
            (s for s in all_skills if s["id"] not in seen_ids),
            key=lambda s: _score_skill_relevance(s, query_context),
            reverse=True,
        )
        for s in ranked:
            if _score_skill_relevance(s, query_context) > 0:
                chosen.append(s)
                seen_ids.add(s["id"])
                if len(chosen) >= max_injected:
                    break

    if compact:
        index_items = ", ".join(f"`{s['id']}`" for s in all_skills)
        lines = [
            f"## Agent Skills\nCatalog (call `read_skill(name)` for full guide): {index_items}",
        ]
    else:
        lines = [
            "## Agent Skills (Selective Loading Active)",
            "Only relevant skill excerpts are pre-loaded to preserve accuracy and speed. "
            "To load the full instructions of any listed skill on demand, call `read_skill(name)`:",
        ]
        for s in all_skills:
            short_desc = s["description"][:95] + ("…" if len(s["description"]) > 95 else "")
            tag = "[custom]" if s["source"] == "custom" else "[builtin]"
            lines.append(f"- `{s['id']}` {tag}: {short_desc}")

    if chosen:
        lines.append("")
        lines.append("### Active Skill Guidance")
        for s in chosen:
            loaded = read_skill_content(s["id"])
            if not loaded:
                continue
            distilled = _distill_skill_body(loaded["content"], s["id"], limit=char_limit)
            lines.append(f"\n#### Skill: {s['name']} (`{s['id']}`)\n{distilled}")

    return "\n".join(lines) + "\n"
