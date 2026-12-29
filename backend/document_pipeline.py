# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
PrismSpace Document Intelligence & Research Pipeline Orchestrator
=================================================================
Coordinates end-to-end research -> extraction -> verification -> open-weight JSON
spec drafting -> citation audit -> deterministic PDF / Excel rendering -> quality
inspection -> export & live SSE stage telemetry.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal, Optional

from excel_engine import (
    ExcelChartSpec,
    ExcelColumnSpec,
    ExcelKpiCardSpec,
    ExcelSheetSpec,
    ExcelSourceRowSpec,
    ExcelWorkbookSpec,
    render_and_validate_workbook,
)
from pdf_engine import (
    PdfChartSeries,
    PdfChartSpec,
    PdfDocumentSpec,
    PdfKpiItem,
    PdfReferenceSpec,
    PdfSectionSpec,
    PdfTableSpec,
    render_and_inspect_pdf,
    select_pdf_template,
)
from research_engine import (
    ResearchDossier,
    RetrievedSource,
    assemble_research_dossier,
    audit_citations,
    build_research_plan,
    extract_uploaded_file_to_source,
    format_dossier_for_llm,
    recover_json_object,
    run_obscura_research,
)
from workspace_agent import get_workspace_dir

_DOC_LOCK = threading.RLock()
_DOC_SESSIONS: dict[str, dict[str, Any]] = {}
_DOC_SUBSCRIBERS: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}

DOCUMENT_TOOLS = {
    "research_web",
    "create_pdf_report",
    "create_excel_workbook",
    "inspect_document",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify_filename(raw: str, ext: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", (raw or "document").strip()).strip("_").lower()
    base = base[:48] or "prismspace_report"
    return f"{base}.{ext.lstrip('.')}"


# ---------------------------------------------------------------------------
# Intent Detection (PDF / Excel Research & Generation)
# ---------------------------------------------------------------------------

_WEB_APP_EXCLUDE_RE = re.compile(
    r"\b(react\s+app|next\.?js\s+app|web\s*app|website|landing\s*page|viewer\s+component|ui\s+component)\b",
    re.I,
)

_GOOGLE_WORKSPACE_SHEET_RE = re.compile(
    r"\b(gsheets|google\s+sheets?|gdocs|google\s+docs?|google\s+drive|gdrive)\b",
    re.I,
)

_EXCEL_DOC_RE = re.compile(
    r"(\.xlsx?\b|\b(?:excel|xlsx|spreadsheet|workbook|worksheets?)\b|"
    r"\b(?:financial\s+model|kpi\s+(?:tracker|dashboard|sheet)|budget\s+sheet|calculated\s+report)\b|"
    r"(?:^|\b)(?:create|make|generate|build)?\s*(?:an?\s+)?sheets?\s+(?:for|of|about|on|with)\b)",
    re.I,
)

_PDF_DOC_RE = re.compile(
    r"(\.pdf\b|\b(?:pdf|reportlab|literature\s+review|research\s+paper|technical\s+report|"
    r"study\s+guide|business\s+report|project\s+report|whitepaper|academic\s+notes|"
    r"detailed\s+report|polished\s+report|create\s+(?:a\s+)?report|generate\s+(?:a\s+)?report)\b)",
    re.I,
)


def detect_document_generation_type(objective: str) -> Optional[Literal["pdf", "excel"]]:
    """Detect if an objective is a PDF or Excel production task without colliding with web-app coding."""
    text = (objective or "").strip()
    if not text or _WEB_APP_EXCLUDE_RE.search(text):
        return None
    if _GOOGLE_WORKSPACE_SHEET_RE.search(text) and not re.search(r"\b(excel|xlsx|\.xlsx?)\b", text, re.I):
        return None
    has_excel = bool(_EXCEL_DOC_RE.search(text))
    has_pdf = bool(_PDF_DOC_RE.search(text))
    if has_excel and not has_pdf:
        return "excel"
    if has_pdf and not has_excel:
        return "pdf"
    if has_excel and has_pdf:
        # Prefer Excel if workbook/spreadsheet explicitly targeted as primary artifact
        if re.search(r"\b(excel\s+workbook|xlsx|spreadsheet)\b", text, re.I):
            return "excel"
        return "pdf"
    return None


# ---------------------------------------------------------------------------
# Live Event State & SSE Notification Bus
# ---------------------------------------------------------------------------

def _docs_dir(run_id: str) -> pathlib.Path:
    d = get_workspace_dir(run_id) / "documents"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _persist_doc_state_locked(run_id: str, session: dict[str, Any]) -> None:
    try:
        state_path = _docs_dir(run_id) / ".doc_state.json"
        state_path.write_text(json.dumps(session, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    except Exception:
        pass


def _notify_doc_subscribers_locked(run_id: str) -> None:
    subs = _DOC_SUBSCRIBERS.get(run_id)
    if not subs:
        return
    alive: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
    for loop, event in subs:
        if loop.is_closed():
            continue
        try:
            loop.call_soon_threadsafe(event.set)
            alive.append((loop, event))
        except RuntimeError:
            pass
    if alive:
        _DOC_SUBSCRIBERS[run_id] = alive
    else:
        _DOC_SUBSCRIBERS.pop(run_id, None)


def subscribe_document_updates(run_id: str) -> tuple[asyncio.AbstractEventLoop, asyncio.Event]:
    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    with _DOC_LOCK:
        _DOC_SUBSCRIBERS.setdefault(run_id, []).append((loop, event))
    return loop, event


def unsubscribe_document_updates(
    run_id: str,
    token: tuple[asyncio.AbstractEventLoop, asyncio.Event],
) -> None:
    with _DOC_LOCK:
        subs = _DOC_SUBSCRIBERS.get(run_id)
        if not subs:
            return
        remaining = [x for x in subs if x is not token]
        if remaining:
            _DOC_SUBSCRIBERS[run_id] = remaining
        else:
            _DOC_SUBSCRIBERS.pop(run_id, None)


def get_document_state(run_id: str) -> dict[str, Any]:
    with _DOC_LOCK:
        if run_id in _DOC_SESSIONS:
            return json.loads(json.dumps(_DOC_SESSIONS[run_id], default=str))
        state_path = get_workspace_dir(run_id) / "documents" / ".doc_state.json"
        if state_path.is_file():
            try:
                loaded = json.loads(state_path.read_text(encoding="utf-8"))
                _DOC_SESSIONS[run_id] = loaded
                return json.loads(json.dumps(loaded, default=str))
            except Exception:
                pass
        return {
            "run_id": run_id,
            "enabled": False,
            "active": False,
            "generation_type": None,
            "state_seq": 0,
            "stages": [],
            "research": {"required": False, "sources": [], "claims": [], "conflicts": [], "limitations": []},
            "artifacts": [],
            "active_document_id": None,
            "updated_at": _now_iso(),
        }


def _default_stages(generation_type: Literal["pdf", "excel"], *, research_needed: bool) -> list[dict[str, Any]]:
    task_id = uuid.uuid4().hex[:10]
    raw_defs = [
        ("understand_request", "Understand Request", "Analyze goal, format, scope, and source requirements."),
        ("plan_research", "Research Planning", "Decompose topic into focused search queries." if research_needed else "Skipped — using user-supplied inputs."),
        ("gather_information", "Obscura Web Gathering", "Run parallel Google/multi-engine search & open candidate pages in Obscura." if research_needed else "Read local uploaded documents and provided inputs."),
        ("extract_content", "Content & Table Extraction", "Extract structured passages, tables, dates, and metadata."),
        ("verify_claims", "Evidence Verification", "Cross-reference claims, flag conflicts, audit provenance."),
        ("plan_document", "Structure Planning", f"Select {'PDF template & outline' if generation_type == 'pdf' else 'worksheets, formulas & chart plan'}."),
        ("draft_content", "Structured Drafting", f"Generate strict typed JSON specification for {'PDF' if generation_type == 'pdf' else 'Excel'}."),
        ("integrate_citations", "Citation & Schema Audit", "Verify every citation and remove any ungrounded claim."),
        ("render_document", "PDF Rendering" if generation_type == "pdf" else "Workbook Construction", f"Compile {'ReportLab PDF + vector charts' if generation_type == 'pdf' else 'openpyxl sheets, formulas & charts'}."),
        ("inspect_output", "Layout Inspection" if generation_type == "pdf" else "Formula & Reference Validation", "Inspect rendered pages for clipping/blank overflow." if generation_type == "pdf" else "Recalculate formulas and verify cross-sheet references."),
        ("export_output", "Final Export", "Package downloadable document and preview assets."),
    ]
    return [
        {
            "task_id": task_id,
            "generation_type": generation_type,
            "stage_id": sid,
            "stage_name": name,
            "description": desc,
            "status": "waiting",
            "started_at": None,
            "completed_at": None,
            "duration_ms": None,
            "diagnostics": None,
            "error_details": None,
        }
        for sid, name, desc in raw_defs
    ]


def _init_document_session(
    run_id: str,
    generation_type: Literal["pdf", "excel"],
    *,
    research_needed: bool,
) -> dict[str, Any]:
    with _DOC_LOCK:
        session = {
            "run_id": run_id,
            "enabled": True,
            "active": True,
            "generation_type": generation_type,
            "state_seq": 1,
            "stages": _default_stages(generation_type, research_needed=research_needed),
            "research": {
                "required": research_needed,
                "plan": None,
                "sources": [],
                "claims": [],
                "conflicts": [],
                "limitations": [],
                "stats": {},
            },
            "artifacts": [],
            "active_document_id": None,
            "updated_at": _now_iso(),
        }
        _DOC_SESSIONS[run_id] = session
        _persist_doc_state_locked(run_id, session)
        _notify_doc_subscribers_locked(run_id)
        return session


def _update_stage(
    run_id: str,
    stage_id: str,
    *,
    status: str,
    description: Optional[str] = None,
    diagnostics: Optional[str] = None,
    error_details: Optional[str] = None,
    t0: Optional[float] = None,
) -> None:
    with _DOC_LOCK:
        session = _DOC_SESSIONS.get(run_id)
        if not session:
            return
        now = _now_iso()
        for st in session["stages"]:
            if st["stage_id"] == stage_id:
                if status == "running" and not st["started_at"]:
                    st["started_at"] = now
                if status in ("completed", "needs_attention", "failed", "skipped"):
                    if not st["started_at"]:
                        st["started_at"] = now
                    st["completed_at"] = now
                    if t0 is not None:
                        st["duration_ms"] = int((time.perf_counter() - t0) * 1000)
                st["status"] = status
                if description is not None:
                    st["description"] = description
                if diagnostics is not None:
                    st["diagnostics"] = diagnostics
                if error_details is not None:
                    st["error_details"] = error_details
                break
        session["state_seq"] = int(session.get("state_seq", 0)) + 1
        session["updated_at"] = now
        _persist_doc_state_locked(run_id, session)
        _notify_doc_subscribers_locked(run_id)


# ---------------------------------------------------------------------------
# Open-Weight LLM Schema Prompts, Parsing & Deterministic Recovery
# ---------------------------------------------------------------------------

def _coerce_pdf_spec(
    raw_obj: dict[str, Any],
    *,
    objective: str,
    dossier: ResearchDossier,
    template_override: Optional[str] = None,
) -> PdfDocumentSpec:
    tpl = select_pdf_template(objective, template_override or raw_obj.get("template"))
    title = str(raw_obj.get("title") or dossier.plan.topic or "Research Report").strip()[:160]
    subtitle = str(raw_obj.get("subtitle") or "").strip()[:240]
    doc_type = str(raw_obj.get("document_type") or "technical_report").strip()
    exec_sum = str(raw_obj.get("executive_summary") or raw_obj.get("summary") or "").strip()

    kpis: list[PdfKpiItem] = []
    for k in (raw_obj.get("kpis") or [])[:4]:
        if isinstance(k, dict) and k.get("label") and k.get("value") is not None:
            kpis.append(PdfKpiItem(label=str(k["label"]), value=str(k["value"]), delta=str(k.get("delta") or "")))

    sections: list[PdfSectionSpec] = []
    for raw_sec in (raw_obj.get("sections") or [])[:14]:
        if not isinstance(raw_sec, dict) or not raw_sec.get("heading"):
            continue
        paras = [str(p).strip() for p in (raw_sec.get("paragraphs") or []) if str(p).strip()]
        bullets = [str(b).strip() for b in (raw_sec.get("bullets") or []) if str(b).strip()]
        tbl = None
        if isinstance(raw_sec.get("table"), dict) and (raw_sec["table"].get("headers") or raw_sec["table"].get("rows")):
            t = raw_sec["table"]
            tbl = PdfTableSpec(
                caption=str(t.get("caption") or ""),
                headers=[str(h) for h in (t.get("headers") or [])],
                rows=[[str(c) for c in r] for r in (t.get("rows") or []) if isinstance(r, list)],
                footnote=str(t.get("footnote") or ""),
            )
        ch = None
        if isinstance(raw_sec.get("chart"), dict) and raw_sec["chart"].get("categories") and raw_sec["chart"].get("series"):
            c = raw_sec["chart"]
            series_list = []
            for s in c.get("series") or []:
                if isinstance(s, dict) and isinstance(s.get("values"), list):
                    vals = []
                    for v in s["values"]:
                        try:
                            vals.append(float(v))
                        except Exception:
                            vals.append(0.0)
                    series_list.append(PdfChartSeries(name=str(s.get("name") or "Series"), values=vals))
            if series_list:
                ch_type = str(c.get("chart_type") or "bar").lower()
                if ch_type not in ("bar", "line", "pie", "comparison_bar"):
                    ch_type = "bar"
                ch = PdfChartSpec(
                    chart_type=ch_type,  # type: ignore[arg-type]
                    title=str(c.get("title") or raw_sec["heading"]),
                    categories=[str(cat) for cat in c["categories"]],
                    series=series_list,
                    unit=str(c.get("unit") or ""),
                    caption=str(c.get("caption") or ""),
                    source_ids=[str(sid) for sid in (c.get("source_ids") or [])],
                )
        sections.append(
            PdfSectionSpec(
                heading=str(raw_sec["heading"])[:140],
                level=int(raw_sec.get("level") or 1) if int(raw_sec.get("level") or 1) in (1, 2, 3) else 1,
                paragraphs=paras,
                bullets=bullets,
                callout=str(raw_sec.get("callout") or ""),
                table=tbl,
                chart=ch,
                source_ids=[str(sid) for sid in (raw_sec.get("source_ids") or [])],
            )
        )

    return PdfDocumentSpec(
        title=title,
        subtitle=subtitle,
        document_type=doc_type,
        template=tpl,
        executive_summary=exec_sum,
        kpis=kpis,
        sections=sections,
        limitations=list(dossier.limitations),
    )


def _deterministic_fallback_pdf_spec(
    objective: str,
    dossier: ResearchDossier,
    template_override: Optional[str] = None,
) -> PdfDocumentSpec:
    """Strictly grounded zero-hallucination fallback PDF built straight from verified dossier evidence."""
    tpl = select_pdf_template(objective, template_override)
    sections: list[PdfSectionSpec] = []

    if dossier.claims:
        bullets = [
            f"{c.statement} [{c.source_id}]"
            + (f" (Corroborated: {', '.join(c.corroborating_source_ids)})" if c.corroborating_source_ids else "")
            for c in dossier.claims[:14]
        ]
        sections.append(
            PdfSectionSpec(
                heading="Verified Evidence & Key Findings",
                level=1,
                paragraphs=[dossier.overview],
                bullets=bullets,
            )
        )

    for idx, t in enumerate(dossier.tables[:4], 1):
        sections.append(
            PdfSectionSpec(
                heading=t.get("caption") or f"Extracted Data Table {idx}",
                level=2,
                paragraphs=[f"Extracted directly from [{t['source_id']}] {t.get('source_title') or ''}."],
                table=PdfTableSpec(
                    caption=t.get("caption") or "",
                    headers=[str(h) for h in (t.get("headers") or [])],
                    rows=[[str(c) for c in r] for r in (t.get("rows") or [])],
                    footnote=t.get("footnote") or "",
                ),
                source_ids=[t["source_id"]],
            )
        )

    if dossier.conflicts:
        sections.append(
            PdfSectionSpec(
                heading="Source Discrepancies & Verification Notes",
                level=1,
                bullets=[c["summary"] for c in dossier.conflicts[:8]],
            )
        )

    if not sections:
        sections.append(
            PdfSectionSpec(
                heading="Scope & Findings",
                level=1,
                paragraphs=[dossier.overview or f"Report prepared for: {objective}"],
                callout="No verifiable external evidence was retrieved for additional claims.",
            )
        )

    kpis = [
        PdfKpiItem(label="Accessible Sources", value=str(dossier.stats.get("extracted_sources", 0))),
        PdfKpiItem(label="Grounded Claims", value=str(dossier.stats.get("total_claims", 0))),
        PdfKpiItem(label="Corroborated", value=str(dossier.stats.get("corroborated_claims", 0))),
        PdfKpiItem(label="Extracted Tables", value=str(dossier.stats.get("tables_extracted", 0))),
    ]
    return PdfDocumentSpec(
        title=dossier.plan.topic[:140] or "Research Report",
        subtitle="Evidence-grounded document compiled by PrismSpace",
        template=tpl,
        executive_summary=dossier.overview,
        kpis=kpis if dossier.sources else [],
        sections=sections,
        limitations=list(dossier.limitations),
    )


def _coerce_excel_spec(
    raw_obj: dict[str, Any],
    *,
    objective: str,
    dossier: ResearchDossier,
) -> ExcelWorkbookSpec:
    title = str(raw_obj.get("title") or dossier.plan.topic or "PrismSpace Workbook").strip()[:140]
    subtitle = str(raw_obj.get("subtitle") or "").strip()[:200]
    kpis: list[ExcelKpiCardSpec] = []
    for k in (raw_obj.get("kpis") or [])[:5]:
        if isinstance(k, dict) and k.get("label"):
            kpis.append(
                ExcelKpiCardSpec(
                    label=str(k["label"]),
                    formula_or_value=k.get("formula_or_value", k.get("value", "")),
                    number_format=str(k.get("number_format") or "#,##0.00"),
                    note=str(k.get("note") or ""),
                )
            )

    sheets: list[ExcelSheetSpec] = []
    for raw_s in (raw_obj.get("sheets") or [])[:8]:
        if not isinstance(raw_s, dict) or not raw_s.get("name"):
            continue
        cols: list[ExcelColumnSpec] = []
        for col in raw_s.get("columns") or []:
            if isinstance(col, str):
                cols.append(ExcelColumnSpec(header=col))
            elif isinstance(col, dict) and col.get("header"):
                align = str(col.get("align") or "left")
                if align not in ("left", "center", "right"):
                    align = "left"
                cols.append(
                    ExcelColumnSpec(
                        key=str(col.get("key") or ""),
                        header=str(col["header"]),
                        width=col.get("width"),
                        number_format=col.get("number_format"),
                        align=align,  # type: ignore[arg-type]
                    )
                )
        rows = [r for r in (raw_s.get("rows") or []) if isinstance(r, list)]
        header_names = [c.header.strip().lower() for c in cols]
        # Reject empty schema-placeholder sheets copied from the prompt example
        if not rows and header_names == ["item", "score"]:
            continue
        charts: list[ExcelChartSpec] = []
        if rows:
            for ch in raw_s.get("charts") or []:
                if isinstance(ch, dict) and ch.get("title"):
                    ct = str(ch.get("chart_type") or "bar").lower()
                    if ct not in ("bar", "line", "pie", "area"):
                        ct = "bar"
                    charts.append(
                        ExcelChartSpec(
                            chart_type=ct,  # type: ignore[arg-type]
                            title=str(ch["title"]),
                            category_col=max(1, int(ch.get("category_col") or 1)),
                            value_cols=[max(1, int(vc)) for vc in (ch.get("value_cols") or [2])],
                            position=str(ch.get("position") or "G4"),
                        )
                    )
        totals_row = raw_s.get("totals_row") if (rows and isinstance(raw_s.get("totals_row"), list)) else None
        kind = str(raw_s.get("kind") or "data")
        if kind not in ("dashboard", "summary", "data", "calculations", "analysis", "charts", "sources"):
            kind = "data"
        sheets.append(
            ExcelSheetSpec(
                name=str(raw_s["name"]),
                kind=kind,  # type: ignore[arg-type]
                title=str(raw_s.get("title") or raw_s["name"]),
                subtitle=str(raw_s.get("subtitle") or ""),
                columns=cols,
                rows=rows,
                totals_row=totals_row,
                auto_filter=bool(raw_s.get("auto_filter", True)),
                charts=charts,
            )
        )

    return ExcelWorkbookSpec(
        title=title,
        subtitle=subtitle,
        workbook_type=str(raw_obj.get("workbook_type") or "analysis"),
        kpis=kpis,
        sheets=sheets,
    )


def _deterministic_fallback_excel_spec(objective: str, dossier: ResearchDossier) -> ExcelWorkbookSpec:
    """Grounded deterministic workbook fallback when tables exist or LLM output could not be parsed."""
    sheets: list[ExcelSheetSpec] = []
    for idx, tbl in enumerate(dossier.tables[:4], 1):
        headers = [str(h) for h in (tbl.get("headers") or [])]
        rows = list(tbl.get("rows") or [])
        if not headers and rows:
            headers = [f"Column {i + 1}" for i in range(len(rows[0]))]
        cols = [ExcelColumnSpec(header=h) for h in [*headers, "Source"]]
        augmented_rows = [list(r) + [tbl["source_id"]] for r in rows]
        sheets.append(
            ExcelSheetSpec(
                name=f"Data_{idx}",
                kind="data",
                title=tbl.get("caption") or f"Extracted Table {idx}",
                subtitle=f"Source [{tbl['source_id']}]: {tbl.get('source_title') or ''}",
                columns=cols,
                rows=augmented_rows,
            )
        )

    if dossier.claims:
        sheets.append(
            ExcelSheetSpec(
                name="Verified Findings",
                kind="analysis",
                title="Verified Research Claims",
                columns=[
                    ExcelColumnSpec(header="Claim ID", width=12),
                    ExcelColumnSpec(header="Statement", width=56),
                    ExcelColumnSpec(header="Verification", width=16),
                    ExcelColumnSpec(header="Source ID", width=12),
                    ExcelColumnSpec(header="Date", width=14),
                ],
                rows=[
                    [c.claim_id, c.statement, c.verification_status, c.source_id, c.publication_date or "-"]
                    for c in dossier.claims[:35]
                ],
                totals_row=["Total Claims", f"=COUNTA(B5:B{4 + min(35, len(dossier.claims))})", "", "", ""],
            )
        )

    if not sheets:
        sheets.append(
            ExcelSheetSpec(
                name="Summary",
                kind="summary",
                title=dossier.plan.topic[:100],
                columns=[ExcelColumnSpec(header="Item", width=28), ExcelColumnSpec(header="Detail", width=64)],
                rows=[["Objective", objective], ["Research Overview", dossier.overview]],
            )
        )

    return ExcelWorkbookSpec(
        title=dossier.plan.topic[:120] or "PrismSpace Analysis",
        subtitle="Evidence-grounded Excel workbook",
        kpis=[
            ExcelKpiCardSpec(label="Sources Retrieved", formula_or_value=len(dossier.sources), number_format="#,##0"),
            ExcelKpiCardSpec(label="Grounded Claims", formula_or_value=len(dossier.claims), number_format="#,##0"),
        ],
        sheets=sheets,
    )


def _audit_pdf_spec_citations(spec: PdfDocumentSpec, dossier: ResearchDossier) -> tuple[PdfDocumentSpec, list[str]]:
    """Strip any fabricated [S#] citations and bind references solely to retrieved dossier sources."""
    valid_ids = {s.source_id for s in dossier.sources if s.extraction_status == "extracted"}
    removed_refs: list[str] = []

    def _clean_text_cites(txt: str) -> str:
        def _repl(m: re.Match[str]) -> str:
            raw_tokens = [tok.strip() for tok in m.group(1).split(",")]
            kept, bad = audit_citations(raw_tokens, valid_ids)
            removed_refs.extend(bad)
            return f"[{', '.join(kept)}]" if kept else ""
        return re.sub(r"\[(S\d+(?:\s*,\s*S\d+)*)\]", _repl, txt or "")

    spec.executive_summary = _clean_text_cites(spec.executive_summary)
    for sec in spec.sections:
        sec.paragraphs = [_clean_text_cites(p) for p in sec.paragraphs]
        sec.bullets = [_clean_text_cites(b) for b in sec.bullets]
        sec.callout = _clean_text_cites(sec.callout)
        kept, bad = audit_citations(sec.source_ids, valid_ids)
        removed_refs.extend(bad)
        sec.source_ids = kept
        if sec.chart:
            c_kept, c_bad = audit_citations(sec.chart.source_ids, valid_ids)
            removed_refs.extend(c_bad)
            sec.chart.source_ids = c_kept

    spec.references = [
        PdfReferenceSpec(
            source_id=s.source_id,
            title=s.title,
            url=s.url,
            domain=s.domain,
            author=s.author,
            organization=s.organization,
            publication_date=s.publication_date,
            access_date=s.access_date,
            source_type=s.source_type,
            verification_status=s.verification_status,
        )
        for s in dossier.sources
        if s.extraction_status == "extracted"
    ]
    return spec, sorted(set(removed_refs))


def _attach_excel_sources(spec: ExcelWorkbookSpec, dossier: ResearchDossier) -> ExcelWorkbookSpec:
    spec.sources = [
        ExcelSourceRowSpec(
            source_id=s.source_id,
            title=s.title,
            domain=s.domain,
            source_type=s.source_type,
            author=s.author or s.organization,
            publication_date=s.publication_date,
            access_date=s.access_date,
            extraction_status=s.extraction_status,
            verification_status=s.verification_status,
            url=s.url,
        )
        for s in dossier.sources
    ]
    return spec


# ---------------------------------------------------------------------------
# End-to-End Document Pipeline Runner
# ---------------------------------------------------------------------------

def _load_uploaded_workspace_sources(run_id: str) -> list[RetrievedSource]:
    ws_dir = get_workspace_dir(run_id)
    att_dir = ws_dir / "attachments"
    if not att_dir.is_dir():
        return []
    sources: list[RetrievedSource] = []
    idx = 1
    for fp in sorted(att_dir.iterdir()):
        if not fp.is_file() or fp.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            continue
        sources.append(extract_uploaded_file_to_source(fp, source_id=f"U{idx}"))
        idx += 1
    return sources


async def run_document_pipeline(
    *,
    run_id: str,
    objective: str,
    generation_type: Literal["pdf", "excel"],
    llm_draft_fn: Optional[Callable[[str, str], Awaitable[str]]] = None,
    log_fn: Optional[Callable[[str, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    template_override: Optional[str] = None,
    force_web_research: Optional[bool] = None,
    existing_dossier: Optional[ResearchDossier] = None,
) -> dict[str, Any]:
    """
    Execute the complete 11-stage document intelligence pipeline with live stage events.
    Optimised for small open-weight LLMs (at most 1 drafting call + optional 1 schema retry).
    """
    def _log_msg(msg: str) -> None:
        if log_fn:
            log_fn(run_id, msg)

    uploaded_sources = await asyncio.to_thread(_load_uploaded_workspace_sources, run_id)
    has_inline_data = bool(re.search(r"\|.+\|.*\n.*\||,\s*\d+(?:\.\d+)?", objective or ""))

    plan = (
        existing_dossier.plan
        if existing_dossier is not None
        else build_research_plan(
            objective,
            output_format=generation_type,
            has_attachments=len(uploaded_sources) > 0,
            has_inline_data=has_inline_data,
            force_web_research=force_web_research,
        )
    )
    research_needed = bool(plan.requires_external_research)

    _init_document_session(run_id, generation_type, research_needed=research_needed)

    # Stage 1: Understand Request
    t0 = time.perf_counter()
    _update_stage(run_id, "understand_request", status="running", t0=t0)
    _update_stage(
        run_id,
        "understand_request",
        status="completed",
        t0=t0,
        diagnostics=f"format={generation_type}, external_research={research_needed}, uploaded_files={len(uploaded_sources)}",
    )

    if cancel_check and cancel_check():
        _mark_pipeline_finished(run_id, active=False)
        return get_document_state(run_id)

    # Stages 2–5: Research, Extraction, Verification (or clean skip when local-only)
    if existing_dossier is not None:
        dossier = existing_dossier
        for sid in ("plan_research", "gather_information", "extract_content", "verify_claims"):
            _update_stage(run_id, sid, status="completed", diagnostics="Reused verified research dossier.")
    elif research_needed:
        t_plan = time.perf_counter()
        _update_stage(run_id, "plan_research", status="running", t0=t_plan)
        if llm_draft_fn is not None and any(not q.startswith(("http://", "https://")) for q in plan.queries):
            try:
                from browser_agent import optimize_search_query

                q_sys = (
                    "Convert the user request into 2-3 short, typo-free Google search queries (3-7 words each) "
                    "that quickly find authoritative factual tables, lists, or primary sources. "
                    "NEVER include prompt wrapper words like 'excel', 'sheet', 'sheets', 'pdf', 'create', 'report', or raw typos. "
                    'Return ONLY valid JSON: {"topic": "clean topic", "queries": ["query 1", "query 2"]}'
                )
                raw_q_reply = await asyncio.wait_for(
                    llm_draft_fn(q_sys, f"User Request: {objective}"),
                    timeout=6.0,
                )
                q_obj = recover_json_object(raw_q_reply)
                if isinstance(q_obj, dict) and isinstance(q_obj.get("queries"), list):
                    llm_queries: list[str] = [
                        q for q in plan.queries if q.startswith(("http://", "https://"))
                    ]
                    seen_lq: set[str] = {q.lower() for q in llm_queries}
                    for raw_q in q_obj["queries"][:3]:
                        if isinstance(raw_q, str) and raw_q.strip():
                            opt_q = optimize_search_query(raw_q.strip())
                            if opt_q and opt_q.lower() not in seen_lq:
                                seen_lq.add(opt_q.lower())
                                llm_queries.append(opt_q)
                    if llm_queries:
                        plan.queries = llm_queries[:4]
                    if isinstance(q_obj.get("topic"), str) and q_obj["topic"].strip():
                        plan.topic = optimize_search_query(q_obj["topic"].strip())[:180] or plan.topic
            except Exception:
                pass
        _log_msg(f"🔎 [RESEARCH] Planned {len(plan.queries)} query angle(s): {plan.queries}")
        _update_stage(
            run_id,
            "plan_research",
            status="completed",
            t0=t_plan,
            diagnostics=f"Queries: {', '.join(plan.queries)}",
        )

        t_gather = time.perf_counter()
        _update_stage(run_id, "gather_information", status="running", t0=t_gather)
        raw_sources, limitations = await asyncio.to_thread(
            run_obscura_research,
            plan,
            run_id=run_id,
            max_sources=6,
            max_workers=3,
            uploaded_sources=uploaded_sources,
            log_fn=log_fn,
            cancel_check=cancel_check,
        )
        extracted_n = sum(1 for s in raw_sources if s.extraction_status in ("extracted", "snippet_only"))
        _update_stage(
            run_id,
            "gather_information",
            status="completed" if extracted_n > 0 else "needs_attention",
            t0=t_gather,
            diagnostics=f"Obscura opened {len(raw_sources)} candidate source(s); {extracted_n} accessible.",
            error_details="; ".join(limitations[:3]) if extracted_n == 0 else None,
        )

        t_ext = time.perf_counter()
        _update_stage(run_id, "extract_content", status="running", t0=t_ext)
        t_ver = time.perf_counter()
        _update_stage(run_id, "verify_claims", status="running", t0=t_ver)
        dossier = await asyncio.to_thread(assemble_research_dossier, plan, raw_sources, limitations)

        with _DOC_LOCK:
            sess = _DOC_SESSIONS.get(run_id)
            if sess is not None:
                sess["research"] = {
                    "required": True,
                    "plan": plan.model_dump(),
                    "sources": [s.model_dump() for s in dossier.sources],
                    "claims": [c.model_dump() for c in dossier.claims],
                    "conflicts": dossier.conflicts,
                    "limitations": dossier.limitations,
                    "stats": dossier.stats,
                }
                _persist_doc_state_locked(run_id, sess)
                _notify_doc_subscribers_locked(run_id)

        _update_stage(
            run_id,
            "extract_content",
            status="completed",
            t0=t_ext,
            diagnostics=f"Extracted {dossier.stats.get('tables_extracted', 0)} table(s) & passages.",
        )
        ver_status = "needs_attention" if (dossier.conflicts or extracted_n == 0) else "completed"
        _update_stage(
            run_id,
            "verify_claims",
            status=ver_status,
            t0=t_ver,
            diagnostics=f"{dossier.stats.get('total_claims', 0)} claim(s), {dossier.stats.get('corroborated_claims', 0)} corroborated, {len(dossier.conflicts)} conflict(s).",
        )
    else:
        _update_stage(run_id, "plan_research", status="skipped", diagnostics="External web research not required.")
        t_gather = time.perf_counter()
        _update_stage(run_id, "gather_information", status="completed" if uploaded_sources else "skipped", t0=t_gather, diagnostics=f"Loaded {len(uploaded_sources)} uploaded source(s).")
        dossier = await asyncio.to_thread(assemble_research_dossier, plan, uploaded_sources, [])
        with _DOC_LOCK:
            sess = _DOC_SESSIONS.get(run_id)
            if sess is not None:
                sess["research"] = {
                    "required": False,
                    "plan": plan.model_dump(),
                    "sources": [s.model_dump() for s in dossier.sources],
                    "claims": [c.model_dump() for c in dossier.claims],
                    "conflicts": dossier.conflicts,
                    "limitations": dossier.limitations,
                    "stats": dossier.stats,
                }
                _persist_doc_state_locked(run_id, sess)
                _notify_doc_subscribers_locked(run_id)
        _update_stage(run_id, "extract_content", status="completed" if uploaded_sources else "skipped")
        _update_stage(run_id, "verify_claims", status="completed" if uploaded_sources else "skipped")

    if cancel_check and cancel_check():
        _mark_pipeline_finished(run_id, active=False)
        return get_document_state(run_id)

    # Stage 6: Plan Document & Template
    t_pd = time.perf_counter()
    _update_stage(run_id, "plan_document", status="running", t0=t_pd)
    chosen_template = select_pdf_template(objective, template_override) if generation_type == "pdf" else None
    _update_stage(
        run_id,
        "plan_document",
        status="completed",
        t0=t_pd,
        diagnostics=f"template={chosen_template}" if chosen_template else "workbook_structure=multi-sheet",
    )

    # Stage 7: Draft Structured JSON Specification (with Schema Recovery for Open-Weight LLMs)
    t_draft = time.perf_counter()
    _update_stage(run_id, "draft_content", status="running", t0=t_draft)
    evidence_ctx = format_dossier_for_llm(dossier, max_chars=8500)

    drafted_json: Optional[dict[str, Any]] = None
    draft_diag = "Deterministic evidence synthesis"
    if llm_draft_fn is not None:
        schema_hint = (
            _PDF_JSON_SCHEMA_HINT if generation_type == "pdf" else _EXCEL_JSON_SCHEMA_HINT
        )
        sys_msg = (
            "You are a precision Document Architect producing STRICT JSON ONLY (no prose outside JSON).\n"
            "ANTI-HALLUCINATION RULES:\n"
            "- Use ONLY facts, metrics, and source IDs ([S1], [S2], [U1]) from the Evidence Ledger below (or user-provided data).\n"
            "- NEVER invent URLs, papers, dates, benchmarks, or citations.\n"
            "- If evidence is missing or conflicting, state that clearly.\n\n"
            + schema_hint
        )
        user_msg = f"User Request: {objective}\n\n{evidence_ctx}"
        try:
            raw_reply = await llm_draft_fn(sys_msg, user_msg)
            drafted_json = recover_json_object(raw_reply)
            if drafted_json is None:
                # Targeted single retry with explicit JSON repair prompt
                retry_reply = await llm_draft_fn(
                    sys_msg,
                    "Your previous output was not valid JSON. Return ONLY a single valid ```json { ... } ``` object matching the schema.",
                )
                drafted_json = recover_json_object(retry_reply)
            draft_diag = "LLM structured JSON parsed cleanly" if drafted_json else "LLM JSON invalid — recovered deterministically from verified dossier"
        except Exception as exc:
            draft_diag = f"Drafting fallback ({exc})"

    pdf_spec: Optional[PdfDocumentSpec] = None
    excel_spec: Optional[ExcelWorkbookSpec] = None
    if generation_type == "pdf":
        if drafted_json:
            pdf_spec = _coerce_pdf_spec(drafted_json, objective=objective, dossier=dossier, template_override=chosen_template)
        if pdf_spec is None or not pdf_spec.sections:
            pdf_spec = _deterministic_fallback_pdf_spec(objective, dossier, template_override=chosen_template)
    else:
        if drafted_json:
            excel_spec = _coerce_excel_spec(drafted_json, objective=objective, dossier=dossier)
        if excel_spec is None or not excel_spec.sheets:
            excel_spec = _deterministic_fallback_excel_spec(objective, dossier)

    _update_stage(run_id, "draft_content", status="completed", t0=t_draft, diagnostics=draft_diag)

    # Stage 8: Citation & Schema Audit
    t_cite = time.perf_counter()
    _update_stage(run_id, "integrate_citations", status="running", t0=t_cite)
    removed_cites: list[str] = []
    if generation_type == "pdf" and pdf_spec is not None:
        pdf_spec, removed_cites = _audit_pdf_spec_citations(pdf_spec, dossier)
        cite_diag = f"{len(pdf_spec.references)} verified reference(s); stripped {len(removed_cites)} ungrounded citation(s)"
    elif excel_spec is not None:
        excel_spec = _attach_excel_sources(excel_spec, dossier)
        cite_diag = f"Attached {len(excel_spec.sources)} verified source row(s)"
    else:
        cite_diag = "Audit complete"

    _update_stage(
        run_id,
        "integrate_citations",
        status="needs_attention" if removed_cites else "completed",
        t0=t_cite,
        diagnostics=cite_diag,
    )

    # Stage 9 & 10: Render & Inspect
    doc_id = f"doc-{uuid.uuid4().hex[:8]}"
    docs_root = _docs_dir(run_id)
    t_render = time.perf_counter()
    _update_stage(run_id, "render_document", status="running", t0=t_render)

    try:
        if generation_type == "pdf" and pdf_spec is not None:
            fname = _slugify_filename(pdf_spec.title, "pdf")
            out_file = docs_root / fname
            preview_dir = docs_root / f"{doc_id}_pages"
            render_res = await asyncio.to_thread(
                render_and_inspect_pdf,
                pdf_spec,
                output_path=out_file,
                preview_dir=preview_dir,
            )
            _update_stage(
                run_id,
                "render_document",
                status="completed",
                t0=t_render,
                diagnostics=f"{render_res['page_count']} page(s), {render_res['file_size']} bytes, template={pdf_spec.template}",
            )
            t_insp = time.perf_counter()
            _update_stage(
                run_id,
                "inspect_output",
                status="needs_attention" if render_res["warnings"] else "completed",
                t0=t_insp,
                diagnostics=("Auto-repaired overflow/margins. " if render_res["auto_repaired"] else "") + "; ".join(c["detail"] for c in render_res["checks"]),
                error_details="; ".join(render_res["warnings"]) if render_res["warnings"] else None,
            )
            artifact = {
                "doc_id": doc_id,
                "format": "pdf",
                "title": pdf_spec.title,
                "template": pdf_spec.template,
                "file_name": render_res["file_name"],
                "file_path": render_res["file_path"],
                "file_size": render_res["file_size"],
                "created_at": _now_iso(),
                "page_count": render_res["page_count"],
                "auto_repaired": render_res["auto_repaired"],
                "warnings": render_res["warnings"],
                "checks": render_res["checks"],
                "preview_pages": render_res["preview_pages"],
                "workbook_preview": None,
                "spec": pdf_spec.model_dump(),
            }
        elif excel_spec is not None:
            fname = _slugify_filename(excel_spec.title, "xlsx")
            out_file = docs_root / fname
            render_res = await asyncio.to_thread(
                render_and_validate_workbook,
                excel_spec,
                output_path=out_file,
            )
            _update_stage(
                run_id,
                "render_document",
                status="completed",
                t0=t_render,
                diagnostics=f"{len(render_res['sheet_names'])} worksheet(s), {render_res['file_size']} bytes",
            )
            t_insp = time.perf_counter()
            _update_stage(
                run_id,
                "inspect_output",
                status="needs_attention" if render_res["error_count"] > 0 else "completed",
                t0=t_insp,
                diagnostics=f"{render_res['formula_count']} formula(s) checked, {render_res['error_count']} error(s)",
                error_details="; ".join(render_res["warnings"]) if render_res["warnings"] else None,
            )
            artifact = {
                "doc_id": doc_id,
                "format": "excel",
                "title": excel_spec.title,
                "template": excel_spec.workbook_type,
                "file_name": render_res["file_name"],
                "file_path": render_res["file_path"],
                "file_size": render_res["file_size"],
                "created_at": _now_iso(),
                "page_count": len(render_res["sheet_names"]),
                "formula_count": render_res["formula_count"],
                "error_count": render_res["error_count"],
                "warnings": render_res["warnings"],
                "checks": render_res["checks"],
                "preview_pages": [],
                "workbook_preview": render_res["preview"],
                "spec": excel_spec.model_dump(),
            }
        else:
            raise RuntimeError("Document specification was empty.")
    except Exception as exc:
        _update_stage(run_id, "render_document", status="failed", t0=t_render, error_details=str(exc))
        _update_stage(run_id, "export_output", status="failed", error_details=str(exc))
        _mark_pipeline_finished(run_id, active=False)
        raise

    # Stage 11: Final Export
    t_exp = time.perf_counter()
    with _DOC_LOCK:
        sess = _DOC_SESSIONS.get(run_id)
        if sess is not None:
            sess["artifacts"] = [*sess.get("artifacts", []), artifact]
            sess["active_document_id"] = doc_id
            sess["active"] = False
            sess["state_seq"] = int(sess.get("state_seq", 0)) + 1
            sess["updated_at"] = _now_iso()
            _persist_doc_state_locked(run_id, sess)
            _notify_doc_subscribers_locked(run_id)

    _update_stage(
        run_id,
        "export_output",
        status="completed",
        t0=t_exp,
        diagnostics=f"Saved `{artifact['file_name']}` ({artifact['file_size']} bytes)",
    )
    _log_msg(f"📄 [DOCUMENT] Exported {artifact['format'].upper()} `{artifact['file_name']}` ({artifact['file_size']} bytes)")
    return get_document_state(run_id)


def _mark_pipeline_finished(run_id: str, *, active: bool = False) -> None:
    with _DOC_LOCK:
        sess = _DOC_SESSIONS.get(run_id)
        if sess is not None:
            sess["active"] = active
            sess["state_seq"] = int(sess.get("state_seq", 0)) + 1
            sess["updated_at"] = _now_iso()
            _persist_doc_state_locked(run_id, sess)
            _notify_doc_subscribers_locked(run_id)


def regenerate_document_artifact(
    run_id: str,
    doc_id: str,
    *,
    template_override: Optional[str] = None,
) -> dict[str, Any]:
    """Re-render an existing artifact (e.g. with a new template) preserving research provenance."""
    state = get_document_state(run_id)
    target = next((a for a in state.get("artifacts") or [] if a.get("doc_id") == doc_id), None)
    if not target:
        raise ValueError(f"Document `{doc_id}` not found")

    docs_root = _docs_dir(run_id)
    new_doc_id = f"doc-{uuid.uuid4().hex[:8]}"
    fmt = target["format"]
    if fmt == "pdf":
        spec = PdfDocumentSpec.model_validate(target["spec"])
        if template_override:
            spec.template = select_pdf_template(spec.title, template_override)
        out_file = docs_root / _slugify_filename(spec.title, "pdf")
        preview_dir = docs_root / f"{new_doc_id}_pages"
        render_res = render_and_inspect_pdf(spec, output_path=out_file, preview_dir=preview_dir)
        new_art = {
            **target,
            "doc_id": new_doc_id,
            "template": spec.template,
            "file_name": render_res["file_name"],
            "file_path": render_res["file_path"],
            "file_size": render_res["file_size"],
            "created_at": _now_iso(),
            "page_count": render_res["page_count"],
            "auto_repaired": render_res["auto_repaired"],
            "warnings": render_res["warnings"],
            "checks": render_res["checks"],
            "preview_pages": render_res["preview_pages"],
            "spec": spec.model_dump(),
        }
    else:
        spec_xl = ExcelWorkbookSpec.model_validate(target["spec"])
        out_file = docs_root / _slugify_filename(spec_xl.title, "xlsx")
        render_res = render_and_validate_workbook(spec_xl, output_path=out_file)
        new_art = {
            **target,
            "doc_id": new_doc_id,
            "file_name": render_res["file_name"],
            "file_path": render_res["file_path"],
            "file_size": render_res["file_size"],
            "created_at": _now_iso(),
            "page_count": len(render_res["sheet_names"]),
            "formula_count": render_res["formula_count"],
            "error_count": render_res["error_count"],
            "warnings": render_res["warnings"],
            "checks": render_res["checks"],
            "workbook_preview": render_res["preview"],
            "spec": spec_xl.model_dump(),
        }

    with _DOC_LOCK:
        sess = _DOC_SESSIONS.get(run_id)
        if sess is not None:
            sess["artifacts"] = [*sess.get("artifacts", []), new_art]
            sess["active_document_id"] = new_doc_id
            sess["state_seq"] = int(sess.get("state_seq", 0)) + 1
            sess["updated_at"] = _now_iso()
            _persist_doc_state_locked(run_id, sess)
            _notify_doc_subscribers_locked(run_id)
    return new_art


_PDF_JSON_SCHEMA_HINT = """Output ONE ```json { ... } ``` object with this exact shape:
{
  "title": "Concise Report Title",
  "subtitle": "Optional clear subtitle",
  "document_type": "technical_report|research_paper|business_report|study_guide|literature_review|proposal|invoice",
  "template": "modern_report|minimal_editorial|academic|business_report|technical_docs",
  "executive_summary": "3-5 sentence grounded summary citing [S1], [S2]...",
  "kpis": [{"label": "Metric", "value": "123", "delta": "optional note"}],
  "sections": [
    {
      "heading": "Section Heading",
      "level": 1,
      "paragraphs": ["Factual paragraph grounded in evidence [S1]."],
      "bullets": ["Concise key point [S2]"],
      "callout": "Optional key takeaway or conflict note",
      "table": {"caption": "Table title", "headers": ["Col A", "Col B"], "rows": [["val", "val"]], "footnote": "Source [S1]"},
      "chart": {"chart_type": "bar|line|pie", "title": "Chart Title", "categories": ["A", "B"], "series": [{"name": "Metric", "values": [10, 20]}], "unit": "ms", "source_ids": ["S1"]}
    }
  ]
}"""

_EXCEL_JSON_SCHEMA_HINT = """Output ONE ```json { ... } ``` object with this exact shape:
{
  "title": "Workbook Title",
  "subtitle": "Scope and date",
  "workbook_type": "analysis|dashboard|financial|comparison|tracker",
  "kpis": [{"label": "Total / Metric", "formula_or_value": "=COUNTA('Data'!A5:A14)", "number_format": "#,##0"}],
  "sheets": [
    {
      "name": "Data",
      "kind": "data|summary|dashboard|calculations|analysis",
      "title": "Sheet Heading",
      "columns": [{"header": "Column Name", "number_format": null, "align": "left"}, {"header": "Numeric Metric", "number_format": "#,##0.0", "align": "right"}],
      "rows": [["Real Entity 1", 100.0], ["Real Entity 2", 85.0]],
      "totals_row": ["Average", "=AVERAGE(B5:B6)"],
      "charts": [{"chart_type": "bar|line|pie", "title": "Comparison", "category_col": 1, "value_cols": [2], "position": "F4"}]
    }
  ]
}
IMPORTANT: Replace the example fields with REAL domain columns and REAL extracted rows from the Evidence Ledger. If rows is empty, set totals_row to null and charts to []. Header row starts at Row 4 (or Row 7 on first sheet if kpis are non-empty); match formula ranges to the exact data start/end rows. Use Excel formulas (=SUM, =AVERAGE, =IF, =INDEX/MATCH, never XLOOKUP/FILTER/UNIQUE)."""
