# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Obscura-Powered Research, Extraction, Caching & Evidence Verification Engine
============================================================================
Provides:
  1. Deterministic query decomposition & JSON recovery for open-weight LLMs.
  2. Sole web execution through `browser_agent.execute_browser_extract_structured`
     (Obscura CDP — zero duplicate browser implementations).
  3. Bounded SQLite research cache (respecting freshness for time-sensitive queries).
  4. Prompt-injection sanitization & token-budgeted passage/table compression.
  5. Local uploaded file extraction (.pdf, .xlsx, .docx, .csv, .json, .txt/.md).
  6. Typed Evidence Ledger & cross-source verification (`verified`, `corroborated`,
     `conflicting`, `unverified`, `unavailable`) enforcing zero fabricated citations.
"""

from __future__ import annotations

import concurrent.futures
import csv
import hashlib
import io
import json
import pathlib
import re
import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal, Optional
from urllib.parse import quote_plus, urlparse

from pydantic import BaseModel, ConfigDict, Field

from browser_agent import (
    execute_browser_extract_structured,
    optimize_search_query,
    unwrap_serp_url,
)
from runtime_paths import data_dir

CACHE_DB_PATH = str(data_dir() / ".research_cache.db")
_CACHE_LOCK = threading.RLock()

VerificationStatus = Literal[
    "verified",
    "corroborated",
    "conflicting",
    "unverified",
    "unavailable",
]

ExtractionStatus = Literal[
    "extracted",
    "blocked_captcha",
    "inaccessible",
    "timeout",
    "empty",
    "snippet_only",
]


class ExtractedTable(BaseModel):
    model_config = ConfigDict(extra="ignore")
    caption: str = ""
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    footnote: str = ""


class RetrievedSource(BaseModel):
    model_config = ConfigDict(extra="ignore")
    source_id: str
    title: str
    url: str
    domain: str
    source_type: Literal[
        "primary",
        "academic",
        "official_docs",
        "benchmark",
        "news",
        "secondary",
        "uploaded_document",
    ] = "secondary"
    author: Optional[str] = None
    organization: Optional[str] = None
    publication_date: Optional[str] = None
    access_date: str
    extraction_status: ExtractionStatus = "extracted"
    verification_status: VerificationStatus = "unverified"
    supporting_claims: int = 0
    error_reason: Optional[str] = None
    relevant_passages: list[str] = Field(default_factory=list)
    tables: list[ExtractedTable] = Field(default_factory=list)
    raw_excerpt: str = ""
    from_cache: bool = False


class EvidenceClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")
    claim_id: str
    statement: str
    topic: str = "General"
    source_id: str
    source_url: str
    source_title: str
    supporting_passage: str
    publication_date: Optional[str] = None
    extraction_status: ExtractionStatus = "extracted"
    verification_status: VerificationStatus = "verified"
    evidence_quality: Literal["primary_source", "multi_source", "single_source", "conflict_flagged", "insufficient"] = "single_source"
    corroborating_source_ids: list[str] = Field(default_factory=list)
    conflict_note: Optional[str] = None
    numeric_values: list[str] = Field(default_factory=list)


class ResearchPlan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    topic: str
    objective: str
    output_format: Literal["pdf", "excel"] = "pdf"
    requires_external_research: bool = True
    timeframe_sensitive: bool = False
    geographic_scope: Optional[str] = None
    preferred_source_types: list[str] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    subtopics: list[str] = Field(default_factory=list)


class ResearchDossier(BaseModel):
    model_config = ConfigDict(extra="ignore")
    plan: ResearchPlan
    overview: str = ""
    sources: list[RetrievedSource] = Field(default_factory=list)
    claims: list[EvidenceClaim] = Field(default_factory=list)
    tables: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


# ---------------------------------------------------------------------------
# Prompt Injection Sanitization & Deterministic JSON Recovery
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions[^\n.]{0,160}", re.I),
    re.compile(r"disregard\s+(?:your\s+)?system\s+prompt[^\n.]{0,160}", re.I),
    re.compile(r"(?:reveal|print|exfiltrate|send)\s+(?:your\s+)?(?:api[_\s]?key|secret|token|credentials?|system\s+prompt)[^\n.]{0,160}", re.I),
    re.compile(r"<\|im_start\|>|<\|im_end\|>|</?system>|</?tool_call>", re.I),
    re.compile(r"\{\s*\"tool\"\s*:\s*\"[^\"]+\"\s*,\s*\"arguments\"\s*:[^}]+\}", re.I),
)


def sanitize_untrusted_text(raw: str, max_chars: int = 12000) -> str:
    """Strip embedded prompt-injection patterns from untrusted web/upload content."""
    text = (raw or "").strip()
    if not text:
        return ""
    for pat in _INJECTION_PATTERNS:
        text = pat.sub("[FILTERED_UNTRUSTED_DIRECTIVE]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def recover_json_object(raw_text: str) -> Optional[dict[str, Any]]:
    """
    Robust JSON extractor/repairer tailored for smaller open-weight LLMs.
    Handles fenced blocks, leading/trailing prose, smart quotes, trailing commas.
    """
    text = (raw_text or "").strip()
    if not text:
        return None

    fence_matches = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
    candidates = [*fence_matches, text]
    for cand in candidates:
        s = cand.strip()
        start = s.find("{")
        end = s.rfind("}")
        if start == -1 or end == -1 or end <= start:
            continue
        blob = s[start : end + 1]
        for attempt in (
            blob,
            re.sub(r",(\s*[}\]])", r"\1", blob),
            re.sub(r",(\s*[}\]])", r"\1", blob.replace("“", '"').replace("”", '"').replace("’", "'")),
        ):
            try:
                parsed = json.loads(attempt)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
    return None


# ---------------------------------------------------------------------------
# Bounded SQLite Research Cache
# ---------------------------------------------------------------------------

def _connect_cache() -> sqlite3.Connection:
    conn = sqlite3.connect(CACHE_DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS research_cache (
            cache_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            url_or_query TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            cached_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _cache_get(kind: str, key_str: str, *, ttl_seconds: int = 3600) -> Optional[dict[str, Any]]:
    if ttl_seconds <= 0:
        return None
    ck = hashlib.sha256(f"{kind}:{key_str}".encode("utf-8")).hexdigest()
    with _CACHE_LOCK:
        try:
            conn = _connect_cache()
            try:
                row = conn.execute(
                    "SELECT payload_json, cached_at FROM research_cache WHERE cache_key = ?",
                    (ck,),
                ).fetchone()
                if not row:
                    return None
                cached_at = datetime.fromisoformat(row[1].replace("Z", "+00:00"))
                if cached_at.tzinfo is None:
                    cached_at = cached_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - cached_at > timedelta(seconds=ttl_seconds):
                    conn.execute("DELETE FROM research_cache WHERE cache_key = ?", (ck,))
                    conn.commit()
                    return None
                return json.loads(row[0])
            finally:
                conn.close()
        except Exception:
            return None


def _cache_put(kind: str, key_str: str, payload: dict[str, Any]) -> None:
    ck = hashlib.sha256(f"{kind}:{key_str}".encode("utf-8")).hexdigest()
    with _CACHE_LOCK:
        try:
            conn = _connect_cache()
            try:
                conn.execute(
                    """
                    INSERT INTO research_cache (cache_key, kind, url_or_query, payload_json, cached_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        cached_at = excluded.cached_at
                    """,
                    (
                        ck,
                        kind,
                        key_str[:400],
                        json.dumps(payload, ensure_ascii=False, default=str),
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                # Bound total entries to 500
                conn.execute(
                    "DELETE FROM research_cache WHERE cache_key IN ("
                    "SELECT cache_key FROM research_cache ORDER BY cached_at DESC LIMIT -1 OFFSET 500)"
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Source Authority Ranking & Domain Classification
# ---------------------------------------------------------------------------

_HIGH_AUTHORITY_DOMAINS = (
    "arxiv.org",
    "acm.org",
    "ieee.org",
    "nature.com",
    "science.org",
    "nih.gov",
    "ncbi.nlm.nih.gov",
    "nist.gov",
    "ietf.org",
    "w3.org",
    "python.org",
    "pytorch.org",
    "huggingface.co",
    "github.com",
    "ollama.com",
    "llama.com",
    "openai.com",
    "anthropic.com",
    "ai.google.dev",
    "developer.nvidia.com",
    "wikipedia.org",
)

_LOW_QUALITY_HOSTS = (
    "pinterest.",
    "quora.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "bing.com",
    "google.com",
)


def classify_source(url: str) -> tuple[str, int]:
    """Return (source_type, priority_score) for a candidate URL."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "").lower()

    if any(bad in host for bad in _LOW_QUALITY_HOSTS):
        return "secondary", -10
    if host.endswith((".gov", ".edu", ".ac.uk")) or "arxiv.org" in host or "ncbi.nlm.nih.gov" in host or "ieee.org" in host or "acm.org" in host or "nature.com" in host:
        return "academic", 100
    if host.startswith(("docs.", "developer.", "spec.", "learn.")) or "/docs" in path or "/documentation" in path:
        return "official_docs", 85
    if any(d in host for d in ("huggingface.co", "github.com", "lmsys.org", "artificialanalysis.ai", "vellum.ai", "mlcommons.org", "paperswithcode.com")):
        return "benchmark", 82
    if any(d in host for d in _HIGH_AUTHORITY_DOMAINS):
        return "primary", 80
    if any(k in host for k in ("reuters.com", "bloomberg.com", "techcrunch.com", "arstechnica.com", "theverge.com", "infoq.com")):
        return "news", 55
    return "secondary", 35


# ---------------------------------------------------------------------------
# Local Uploaded Document Extraction (PDF, XLSX, DOCX, CSV, JSON, TXT)
# ---------------------------------------------------------------------------

def extract_uploaded_file_to_source(
    file_path: pathlib.Path,
    *,
    source_id: str,
    mime_type: str = "",
) -> RetrievedSource:
    """Deterministically extract text and structured tables from an uploaded document."""
    name = file_path.name
    ext = file_path.suffix.lower()
    access_date = datetime.now(timezone.utc).isoformat()
    tables: list[ExtractedTable] = []
    passages: list[str] = []
    err: Optional[str] = None

    try:
        raw = file_path.read_bytes()
        if ext == ".pdf" or mime_type == "application/pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            for idx, page in enumerate(reader.pages[:25], 1):
                txt = sanitize_untrusted_text(page.extract_text() or "", max_chars=2500)
                if txt:
                    passages.append(f"[Page {idx}] {txt}")
        elif ext in (".xlsx", ".xlsm") or "spreadsheetml" in mime_type:
            from openpyxl import load_workbook

            wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
            try:
                for sheet_name in wb.sheetnames[:8]:
                    ws = wb[sheet_name]
                    rows_out: list[list[str]] = []
                    for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                        if r_idx >= 50:
                            break
                        vals = [("" if v is None else str(v).strip()) for v in row[:16]]
                        if any(vals):
                            rows_out.append(vals)
                    if rows_out:
                        headers = rows_out[0]
                        body_rows = rows_out[1:]
                        tables.append(
                            ExtractedTable(
                                caption=f"Sheet: {sheet_name}",
                                headers=headers,
                                rows=body_rows,
                            )
                        )
                        passages.append(
                            f"[Worksheet '{sheet_name}'] Headers: {', '.join(headers)}; {len(body_rows)} data rows."
                        )
            finally:
                wb.close()
        elif ext == ".docx" or "wordprocessingml" in mime_type:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                xml_data = zf.read("word/document.xml")
            root = ET.fromstring(xml_data)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            for p in root.findall(".//w:body/w:p", ns):
                txt = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
                txt = sanitize_untrusted_text(txt, max_chars=1800)
                if len(txt) >= 12:
                    passages.append(txt)
            for t_idx, tbl in enumerate(root.findall(".//w:body/w:tbl", ns)[:6], 1):
                t_rows: list[list[str]] = []
                for tr in tbl.findall(".//w:tr", ns)[:40]:
                    cells = [
                        sanitize_untrusted_text(
                            "".join(t.text or "" for t in tc.findall(".//w:t", ns)),
                            max_chars=240,
                        )
                        for tc in tr.findall(".//w:tc", ns)[:16]
                    ]
                    if any(cells):
                        t_rows.append(cells)
                if t_rows:
                    tables.append(
                        ExtractedTable(
                            caption=f"{name} Table {t_idx}",
                            headers=t_rows[0],
                            rows=t_rows[1:],
                        )
                    )
        elif ext in (".csv", ".tsv"):
            text = raw.decode("utf-8", errors="replace")
            delim = "\t" if ext == ".tsv" else ","
            rows_csv = [row[:16] for row in csv.reader(io.StringIO(text), delimiter=delim) if any(row)][:60]
            if rows_csv:
                tables.append(
                    ExtractedTable(
                        caption=name,
                        headers=rows_csv[0],
                        rows=rows_csv[1:],
                    )
                )
                passages.append(f"[CSV '{name}'] {len(rows_csv) - 1} rows, columns: {', '.join(rows_csv[0])}")
        elif ext == ".json":
            text = raw.decode("utf-8", errors="replace")
            passages.append(sanitize_untrusted_text(text, max_chars=6000))
        else:
            text = raw.decode("utf-8", errors="replace")
            for chunk in re.split(r"\n{2,}", text):
                cleaned = sanitize_untrusted_text(chunk, max_chars=1800)
                if len(cleaned) >= 16:
                    passages.append(cleaned)
                if len(passages) >= 24:
                    break
    except Exception as exc:
        err = str(exc)

    status: ExtractionStatus = "extracted" if (passages or tables) and not err else ("inaccessible" if err else "empty")
    return RetrievedSource(
        source_id=source_id,
        title=name,
        url=f"workspace://attachments/{name}",
        domain="local-upload",
        source_type="uploaded_document",
        access_date=access_date,
        extraction_status=status,
        verification_status="verified" if status == "extracted" else "unavailable",
        error_reason=err,
        relevant_passages=passages[:20],
        tables=tables[:8],
        raw_excerpt="\n".join(passages[:6])[:3500],
    )


# ---------------------------------------------------------------------------
# Deterministic Research Planning
# ---------------------------------------------------------------------------

_LOCAL_ONLY_DATA_RE = re.compile(
    r"\b(from\s+(?:the\s+)?attached|from\s+(?:my|these|this)\s+(?:data|numbers|csv|file|pdf|spreadsheet|table)|"
    r"given\s+(?:the\s+)?(?:following|below)\s+(?:data|numbers|table)|using\s+this\s+data|sample\s+invoice|invoice\s+for)\b",
    re.I,
)

_NEEDS_WEB_RE = re.compile(
    r"\b(research|search|internet|web|online|latest|recent|2025|2026|current|trends|benchmarks?|compare|versus|vs\.?|"
    r"literature\s+review|state\s+of\s+the\s+art|pricing|market|statistics|study\s+guide|whitepaper|papers?)\b",
    re.I,
)


_TECHNICAL_TOPIC_RE = re.compile(
    r"\b(api|sdk|framework|library|model|llm|transformer|python|rust|react|next\.?js|docker|"
    r"kubernetes|architecture|protocol|onnx|cuda|database|sqlite|postgres|mysql|compiler|"
    r"algorithm|inference|quantization|benchmark|benchmarks|gpu|cpu|runtime)\b",
    re.I,
)

_WEALTH_RANKING_RE = re.compile(
    r"\b(billionaires?|millionaires?|richest|wealthiest|net\s+worth|forbes|bloomberg\s+billionaires)\b",
    re.I,
)

_GENERAL_LIST_RANKING_RE = re.compile(
    r"\b(top\s+\d*|ranking|ranked|list\s+of|largest|biggest|highest|fastest|most\s+valuable|"
    r"market\s+cap|population|gdp|countries|companies|cities|leaders|players|stocks)\b",
    re.I,
)


def build_research_plan(
    objective: str,
    *,
    output_format: Literal["pdf", "excel"] = "pdf",
    has_attachments: bool = False,
    has_inline_data: bool = False,
    force_web_research: Optional[bool] = None,
) -> ResearchPlan:
    """Deterministically analyze research scope and plan focused non-redundant queries."""
    clean_obj = re.sub(r"\s+", " ", (objective or "").strip())
    low = clean_obj.lower()
    timeframe_sensitive = bool(
        re.search(r"\b(latest|recent|current|today|2025|2026|new|state\s+of\s+the\s+art|news|upcoming)\b", low)
    )
    has_url = bool(re.search(r"https?://\S+", clean_obj))

    if force_web_research is not None:
        requires_web = bool(force_web_research)
    elif has_url or bool(_NEEDS_WEB_RE.search(clean_obj)):
        # If user explicitly supplied files/data AND didn't ask to search the internet, skip external browsing.
        requires_web = not (
            (has_attachments or has_inline_data)
            and bool(_LOCAL_ONLY_DATA_RE.search(clean_obj))
            and not has_url
        )
    elif has_attachments or has_inline_data:
        requires_web = False
    else:
        requires_web = bool(len(clean_obj.split()) >= 2 and not re.search(r"\b(invoice|receipt|template|dummy|sample)\b", low))

    # Extract concise core search topic phrase (strips format words & fixes typos)
    raw_without_urls = re.sub(r"https?://[^\s)\"']+", "", clean_obj).strip()
    topic = optimize_search_query(raw_without_urls)
    if not topic:
        topic = clean_obj[:120]

    preferred_types = []
    if any(k in low for k in ("paper", "academic", "literature", "study", "scientific", "research")):
        preferred_types.extend(["academic", "primary"])
    if any(k in low for k in ("benchmark", "compare", "comparison", "model", "performance", "metrics")):
        preferred_types.extend(["benchmark", "official_docs", "primary"])
    if not preferred_types:
        preferred_types = ["primary", "official_docs", "benchmark"]

    queries: list[str] = []
    subtopics: list[str] = []
    explicit_urls = re.findall(r"https?://[^\s)\"']+", clean_obj)
    for u in explicit_urls[:3]:
        queries.append(u)

    if requires_web:
        # Strip trailing helper words added by short-phrase optimization before composing query variants
        q_core = re.sub(r"\s+(?:ranking\s+list\s+data|list\s+net\s+worth|ranking\s+list)$", "", topic, flags=re.I).strip() or topic
        q_low = q_core.lower()
        if q_core:
            if any(k in low for k in ("benchmark", "performance", "llm", "inference", "models")) and any(
                k in low for k in ("compare", "comparison", "versus", "vs", "benchmark", "metrics")
            ):
                queries.extend([
                    f"{q_core} overview architecture 2026" if timeframe_sensitive else f"{q_core} overview architecture",
                    f"{q_core} benchmarks performance comparison metrics",
                    f"{q_core} documentation limitations",
                ])
                subtopics = ["Core Architecture & Approaches", "Benchmarks & Performance Comparison", "Limitations & Practical Trade-offs"]
            elif any(k in low for k in ("compare", "versus", "vs")):
                queries.extend([
                    f"{q_core} detailed comparison specifications benchmarks",
                    f"{q_core} key differences review",
                ])
                subtopics = ["Specification Comparison", "Strengths, Trade-offs & Use Cases"]
            elif _WEALTH_RANKING_RE.search(q_low) or _WEALTH_RANKING_RE.search(low):
                queries.extend([
                    f"{q_core} net worth ranking list" if "net worth" not in q_low else f"{q_core} ranking list",
                    f"{q_core} Forbes Bloomberg Wikipedia table",
                ])
                subtopics = ["Rankings & Net Worth Data", "Background, Source & Methodology"]
            elif _GENERAL_LIST_RANKING_RE.search(q_low) or _GENERAL_LIST_RANKING_RE.search(low):
                queries.extend([
                    f"{q_core} ranking list statistics",
                    f"{q_core} Wikipedia data table",
                ])
                subtopics = ["Ranked Overview & Metrics", "Detailed Breakdown & Sources"]
            elif _TECHNICAL_TOPIC_RE.search(q_low) or _TECHNICAL_TOPIC_RE.search(low):
                queries.extend([
                    f"{q_core} official documentation overview",
                    f"{q_core} benchmarks key statistics specifications",
                ])
                subtopics = ["Technical Architecture & Overview", "Specifications & Findings"]
            else:
                queries.extend([
                    f"{q_core} key facts statistics data",
                    f"{q_core} overview analysis wikipedia",
                ])
                subtopics = ["Overview & Key Concepts", "Verified Data & Findings"]

    # Deduplicate queries while preserving order
    dedup_queries: list[str] = []
    seen_q: set[str] = set()
    for q in queries:
        norm = re.sub(r"\s+", " ", q.strip().lower())
        if norm and norm not in seen_q:
            seen_q.add(norm)
            dedup_queries.append(q.strip())

    return ResearchPlan(
        topic=topic[:180],
        objective=clean_obj,
        output_format=output_format,
        requires_external_research=requires_web,
        timeframe_sensitive=timeframe_sensitive,
        preferred_source_types=preferred_types,
        queries=dedup_queries[:4],
        subtopics=subtopics or ["Executive Findings", "Detailed Analysis"],
    )


# ---------------------------------------------------------------------------
# Relevance Compression & Deterministic Passage Extraction
# ---------------------------------------------------------------------------

def _select_relevant_passages(
    paragraphs: list[str],
    raw_text: str,
    topic_terms: set[str],
    *,
    max_passages: int = 8,
) -> list[str]:
    candidates = [p for p in paragraphs if len(p) >= 25]
    if not candidates and raw_text:
        candidates = [
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+", raw_text)
            if len(s.strip()) >= 35
        ]

    scored: list[tuple[float, str]] = []
    seen_norm: set[str] = set()
    for p in candidates:
        clean_p = sanitize_untrusted_text(p, max_chars=900)
        norm = re.sub(r"[^a-z0-9]", "", clean_p.lower())[:90]
        if not clean_p or norm in seen_norm:
            continue
        seen_norm.add(norm)
        words = set(re.findall(r"[a-z0-9_-]{2,}", clean_p.lower()))
        overlap = len(words & topic_terms)
        has_numbers = 1.5 if re.search(r"\b\d+(?:\.\d+)?\s*(?:%|ms|s|gb|mb|t/s|tok/s|tokens|b|m|\$|x)\b", clean_p, re.I) else 0.0
        score = overlap * 2.0 + has_numbers + min(len(clean_p) / 400.0, 1.0)
        scored.append((score, clean_p))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [p for _, p in scored[:max_passages]]


# ---------------------------------------------------------------------------
# Obscura Parallel Search + Source Discovery & Extraction
# ---------------------------------------------------------------------------

def run_obscura_research(
    plan: ResearchPlan,
    *,
    run_id: str,
    max_sources: int = 6,
    max_workers: int = 3,
    uploaded_sources: Optional[list[RetrievedSource]] = None,
    log_fn: Optional[Callable[[str, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> tuple[list[RetrievedSource], list[str]]:
    """
    Execute planned queries through Obscura Browser (sole browser engine),
    open & extract authoritative pages with bounded concurrency, and merge any
    uploaded local sources.
    """
    sources: list[RetrievedSource] = list(uploaded_sources or [])
    limitations: list[str] = []

    if not plan.requires_external_research or not plan.queries:
        return sources, limitations

    ttl = 600 if plan.timeframe_sensitive else 3600
    topic_terms = {
        w
        for w in re.findall(r"[a-z0-9_-]{3,}", plan.topic.lower())
        if w not in {"about", "with", "from", "that", "this", "what", "which", "latest", "report", "excel", "create"}
    }

    def _emit(msg: str) -> None:
        if log_fn:
            log_fn(run_id, msg)

    candidate_urls: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    t_search_start = time.perf_counter()

    from search_adapter import SearchRequest, execute_structured_search

    search_type: Any = "web"
    if "academic" in plan.preferred_source_types and any(k in plan.objective.lower() for k in ("paper", "papers", "scholar", "arxiv", "literature review")):
        search_type = "academic"
    elif "news" in plan.preferred_source_types and any(k in plan.objective.lower() for k in ("news", "current developments", "announcements")):
        search_type = "news"

    # Step 1: Parallel structured SERP searches (DuckDuckGo default + fallback) + direct URL fetches via Obscura CDP
    search_targets: list[tuple[int, str, str]] = []
    for idx, q in enumerate(plan.queries[:4]):
        if q.startswith(("http://", "https://")):
            search_targets.append((idx, "direct", q))
        else:
            search_targets.append((idx, "search", q))

    def _exec_search(item: tuple[int, str, str]) -> tuple[int, str, dict[str, Any]]:
        idx, kind, target_val = item
        if cancel_check and cancel_check():
            return idx, kind, {"ok": False, "status": "inaccessible", "reason": "cancelled", "url": target_val}
        worker = f"Agent-{chr(65 + (idx % max(1, min(3, max_workers))))}"
        if kind == "direct":
            res = execute_browser_extract_structured(
                {"url": target_val, "include_links": True, "max_text_chars": 6500},
                run_id=run_id,
                worker=worker,
                log_fn=log_fn,
            )
            return idx, kind, res

        serp = execute_structured_search(
            SearchRequest(
                query=target_val,
                result_limit=10,
                search_type=search_type,
                time_range="month" if plan.timeframe_sensitive else None,
                bypass_cache=False,
            ),
            run_id=run_id,
            worker=worker,
            log_fn=log_fn,
        )
        return idx, kind, {
            "ok": bool(serp.organic_results),
            "engine": serp.search_metadata.get("engine"),
            "duration_ms": serp.search_metadata.get("duration_ms"),
            "cached": bool(serp.search_metadata.get("cached", False)),
            "url": serp.search_metadata.get("search_url") or f"search:{target_val}",
            "reason": "; ".join(serp.errors) if serp.errors else None,
            "search_results": [
                {
                    "text": r.title,
                    "href": r.link,
                    "snippet": r.snippet,
                    "displayed_link": r.displayed_link,
                    "engine": r.engine,
                }
                for r in serp.organic_results
            ],
            "answer_box": serp.answer_box,
            "knowledge_graph": serp.knowledge_graph,
        }

    bounded_workers = max(1, min(3, max_workers, len(search_targets)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=bounded_workers) as pool:
        search_outputs = list(pool.map(_exec_search, search_targets))
    search_duration_ms = int((time.perf_counter() - t_search_start) * 1000)

    serp_instant_facts: list[str] = []
    for _, kind, res in search_outputs:
        if kind == "direct":
            u = res.get("url") or ""
            if u and u not in seen_urls:
                seen_urls.add(u)
                candidate_urls.append({"url": u, "direct_result": res})
        else:
            if not res.get("ok") and res.get("reason"):
                limitations.append(f"Search query failed ({res.get('url')}): {res.get('reason')}")
            ab = res.get("answer_box")
            if isinstance(ab, dict) and ab.get("answer"):
                serp_instant_facts.append(sanitize_untrusted_text(str(ab["answer"]), max_chars=500))
            kg = res.get("knowledge_graph")
            if isinstance(kg, dict) and (kg.get("title") or kg.get("description")):
                serp_instant_facts.append(sanitize_untrusted_text(f"{kg.get('title', '')}: {kg.get('description', '')}", max_chars=500))
            for sr in (res.get("search_results") or []):
                href = unwrap_serp_url(str(sr.get("href") or "").strip())
                if not href.startswith(("http://", "https://")) or href in seen_urls:
                    continue
                seen_urls.add(href)
                src_type, prio = classify_source(href)
                if prio < 0:
                    continue
                if src_type in plan.preferred_source_types:
                    prio += 20
                if "wikipedia.org" in href.lower():
                    prio += 15  # Wikipedia pages reliably contain structured HTML tables for Obscura extraction
                candidate_urls.append({
                    "url": href,
                    "title": sr.get("text") or href,
                    "snippet": sr.get("snippet") or "",
                    "source_type": src_type,
                    "priority": prio,
                })

    _emit(f"[RESEARCH] Search completed in {search_duration_ms}ms ({len(candidate_urls)} unique candidate URLs).")

    # Separate direct results from ranked discovered URLs
    direct_entries = [c for c in candidate_urls if "direct_result" in c]
    discovered = sorted(
        [c for c in candidate_urls if "direct_result" not in c],
        key=lambda c: c.get("priority", 0),
        reverse=True,
    )

    # Deduplicate by domain (at most 2 per domain so sources are diverse)
    selected_to_fetch: list[dict[str, Any]] = []
    domain_counts: dict[str, int] = {}
    for item in discovered:
        host = (urlparse(item["url"]).hostname or "").lower().removeprefix("www.")
        if domain_counts.get(host, 0) >= 2:
            continue
        domain_counts[host] = domain_counts.get(host, 0) + 1
        selected_to_fetch.append(item)
        if len(selected_to_fetch) + len(direct_entries) >= max_sources:
            break

    def _build_source_from_extract(
        source_num: int,
        res: dict[str, Any],
        *,
        fallback_url: str = "",
        fallback_title: str = "",
        source_type_hint: Optional[str] = None,
        from_cache: bool = False,
    ) -> RetrievedSource:
        final_url = str(res.get("url") or fallback_url)
        host = (urlparse(final_url).hostname or "").lower().removeprefix("www.") or "unknown"
        src_type, _ = classify_source(final_url)
        if source_type_hint and src_type == "secondary":
            src_type = source_type_hint  # type: ignore[assignment]
        meta = res.get("metadata") or {}
        raw_text = sanitize_untrusted_text(str(res.get("text") or ""), max_chars=9000)
        paragraphs = [str(p) for p in (res.get("paragraphs") or [])]
        passages = _select_relevant_passages(paragraphs, raw_text, topic_terms, max_passages=8)
        raw_tables = res.get("tables") or []
        parsed_tables = [
            ExtractedTable(
                caption=sanitize_untrusted_text(str(t.get("caption") or ""), max_chars=160),
                headers=[sanitize_untrusted_text(str(h), max_chars=100) for h in (t.get("headers") or [])],
                rows=[
                    [sanitize_untrusted_text(str(c), max_chars=180) for c in row]
                    for row in (t.get("rows") or [])[:30]
                ],
                footnote=sanitize_untrusted_text(str(t.get("footnote") or ""), max_chars=240),
            )
            for t in raw_tables[:6]
            if (t.get("headers") or t.get("rows"))
        ]
        status: ExtractionStatus = res.get("status") or ("extracted" if res.get("ok") else "inaccessible")  # type: ignore[assignment]
        if status == "extracted" and not passages and not parsed_tables and not raw_text:
            status = "empty"
        return RetrievedSource(
            source_id=f"S{source_num}",
            title=sanitize_untrusted_text(str(res.get("title") or fallback_title or final_url), max_chars=180) or host,
            url=final_url,
            domain=host,
            source_type=src_type,  # type: ignore[arg-type]
            author=sanitize_untrusted_text(str(meta.get("author") or ""), max_chars=120) or None,
            organization=sanitize_untrusted_text(str(meta.get("organization") or ""), max_chars=120) or None,
            publication_date=sanitize_untrusted_text(str(meta.get("published_at") or ""), max_chars=60) or None,
            access_date=str(res.get("accessed_at") or datetime.now(timezone.utc).isoformat()),
            extraction_status=status,
            verification_status="unavailable" if status != "extracted" else "unverified",
            error_reason=res.get("reason"),
            relevant_passages=passages,
            tables=parsed_tables,
            raw_excerpt=raw_text[:2500],
            from_cache=from_cache,
        )

    next_sid = len(sources) + 1
    for item in direct_entries:
        src = _build_source_from_extract(next_sid, item["direct_result"])
        next_sid += 1
        sources.append(src)
        if src.extraction_status != "extracted":
            limitations.append(f"Source `{src.url}` was {src.extraction_status} ({src.error_reason or 'unavailable'}).")

    if selected_to_fetch:
        def _fetch_page(idx_item: tuple[int, dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any], bool]:
            idx, meta_item = idx_item
            u = meta_item["url"]
            if cancel_check and cancel_check():
                return meta_item, {"ok": False, "status": "inaccessible", "reason": "cancelled", "url": u}, False
            cached = _cache_get("page", u, ttl_seconds=ttl)
            if cached:
                return meta_item, cached, True
            worker = f"Agent-{chr(65 + (idx % max(1, min(3, max_workers))))}"
            res = execute_browser_extract_structured(
                {"url": u, "include_links": False, "max_text_chars": 9000},
                run_id=run_id,
                worker=worker,
                log_fn=log_fn,
            )
            if res.get("ok"):
                _cache_put("page", u, res)
            return meta_item, res, False

        page_workers = max(1, min(3, max_workers, len(selected_to_fetch)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=page_workers) as pool:
            fetched = list(pool.map(_fetch_page, list(enumerate(selected_to_fetch))))

        for meta_item, res, from_cache in fetched:
            src = _build_source_from_extract(
                next_sid,
                res,
                fallback_url=meta_item["url"],
                fallback_title=meta_item.get("title") or meta_item["url"],
                source_type_hint=meta_item.get("source_type"),
                from_cache=from_cache,
            )
            if src.extraction_status != "extracted":
                snip = sanitize_untrusted_text(str(meta_item.get("snippet") or ""), max_chars=500)
                if snip and len(snip) >= 24:
                    src.extraction_status = "snippet_only"
                    src.verification_status = "unverified"
                    src.relevant_passages = [f"[Search Snippet] {src.title}: {snip}"]
                    src.raw_excerpt = snip
                    limitations.append(
                        f"Source `{src.domain}` blocked full extraction ({src.error_reason or 'restricted'}); preserved search snippet only."
                    )
                else:
                    limitations.append(
                        f"Source `{src.domain}` ({src.url}) could not be fully extracted: {src.error_reason or src.extraction_status}."
                    )
            next_sid += 1
            sources.append(src)

    if serp_instant_facts and not any(s.extraction_status == "extracted" for s in sources):
        # Preserve SERP instant answer / knowledge graph summary when external pages failed
        sources.append(
            RetrievedSource(
                source_id=f"S{next_sid}",
                title=f"Search Summary: {plan.topic[:100]}",
                url=discovered[0]["url"] if discovered else "https://html.duckduckgo.com/html/",
                domain="search-summary",
                source_type="secondary",
                access_date=datetime.now(timezone.utc).isoformat(),
                extraction_status="snippet_only",
                verification_status="unverified",
                relevant_passages=serp_instant_facts[:4],
                raw_excerpt="\n".join(serp_instant_facts[:4])[:2000],
            )
        )

    extracted_count = sum(1 for s in sources if s.extraction_status in ("extracted", "snippet_only"))
    _emit(f"[RESEARCH] Obscura retrieved {extracted_count}/{len(sources)} accessible source(s).")
    if extracted_count == 0 and plan.requires_external_research:
        limitations.append("No external web pages could be extracted cleanly; verify connectivity or Obscura access.")

    return sources, limitations


# ---------------------------------------------------------------------------
# Evidence Ledger & Cross-Source Verification
# ---------------------------------------------------------------------------

_NUMBER_TOKEN_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:%|ms|s|gb|mb|b|m|k|tok/s|t/s|\$|x)?\b", re.I)


def build_evidence_ledger(
    sources: list[RetrievedSource],
    plan: ResearchPlan,
) -> tuple[list[EvidenceClaim], list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Build structured, source-grounded EvidenceClaim records, cross-source verification,
    conflict detection, and aggregated tables from retrieved sources.
    """
    claims: list[EvidenceClaim] = []
    all_tables: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    claim_num = 1
    source_by_id = {s.source_id: s for s in sources}

    for src in sources:
        if src.extraction_status not in ("extracted", "snippet_only"):
            continue
        is_snippet_only = src.extraction_status == "snippet_only"

        # Tables with preserved provenance
        for t_idx, tbl in enumerate(src.tables, 1):
            all_tables.append({
                "source_id": src.source_id,
                "source_title": src.title,
                "source_url": src.url,
                "publication_date": src.publication_date,
                "caption": tbl.caption or f"{src.title} — Table {t_idx}",
                "headers": tbl.headers,
                "rows": tbl.rows,
                "footnote": tbl.footnote,
            })

        # Claims extracted directly from retrieved passages
        for passage in src.relevant_passages[:6]:
            # Take clean sentence(s) up to ~280 chars as claim statement
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", passage) if len(s.strip()) >= 28]
            stmt = sentences[0] if sentences else passage[:260]
            if len(stmt) > 320:
                stmt = stmt[:317] + "..."
            nums = [m.group(0).strip() for m in _NUMBER_TOKEN_RE.finditer(stmt)][:6]
            quality: Any = (
                "single_source"
                if is_snippet_only
                else ("primary_source" if src.source_type in ("primary", "academic", "official_docs", "uploaded_document") else "single_source")
            )
            claims.append(
                EvidenceClaim(
                    claim_id=f"C{claim_num}",
                    statement=stmt,
                    topic=plan.subtopics[0] if plan.subtopics else "Findings",
                    source_id=src.source_id,
                    source_url=src.url,
                    source_title=src.title,
                    supporting_passage=passage[:500],
                    publication_date=src.publication_date,
                    extraction_status=src.extraction_status,
                    verification_status="unverified" if is_snippet_only else "verified",
                    evidence_quality=quality,
                    numeric_values=nums,
                )
            )
            src.supporting_claims += 1
            claim_num += 1

    # Cross-source corroboration & numeric conflict checks across different domains
    stopwords = {"their", "there", "these", "those", "which", "about", "under", "using", "between", "based", "model", "models", "with", "from", "that", "this", "have", "into"}
    claim_tokens = [
        {
            w
            for w in re.findall(r"[a-z0-9]{2,}", c.statement.lower())
            if w not in stopwords and not w.isdigit()
        }
        for c in claims
    ]
    for i, c1 in enumerate(claims):
        if len(claim_tokens[i]) < 3:
            continue
        dom1 = source_by_id[c1.source_id].domain if c1.source_id in source_by_id else ""
        nums1 = {float(re.sub(r"[^0-9.]", "", n)) for n in c1.numeric_values if re.search(r"\d", n)}
        for j in range(i + 1, len(claims)):
            c2 = claims[j]
            if c1.source_id == c2.source_id:
                continue
            dom2 = source_by_id[c2.source_id].domain if c2.source_id in source_by_id else ""
            if dom1 and dom1 == dom2:
                continue
            overlap = len(claim_tokens[i] & claim_tokens[j])
            union = len(claim_tokens[i] | claim_tokens[j]) or 1
            jaccard = overlap / union
            if overlap >= 3 and jaccard >= 0.18:
                nums2 = {float(re.sub(r"[^0-9.]", "", n)) for n in c2.numeric_values if re.search(r"\d", n)}
                diff1 = nums1 - nums2
                diff2 = nums2 - nums1
                # Check if quantitative figures diverge meaningfully beyond shared version/year numbers
                if diff1 and diff2:
                    v1 = next(iter(sorted(diff1, reverse=True)))
                    v2 = next(iter(sorted(diff2, reverse=True)))
                    if max(v1, v2) > 0 and abs(v1 - v2) / max(v1, v2, 1.0) > 0.25:
                        note = (
                            f"{c1.source_id} ({c1.source_title}, {c1.publication_date or 'undated'}) reports {c1.numeric_values[:3]} "
                            f"vs {c2.source_id} ({c2.source_title}, {c2.publication_date or 'undated'}) reports {c2.numeric_values[:3]}."
                        )
                        c1.verification_status = "conflicting"
                        c2.verification_status = "conflicting"
                        c1.evidence_quality = "conflict_flagged"
                        c2.evidence_quality = "conflict_flagged"
                        c1.conflict_note = note
                        c2.conflict_note = note
                        conflicts.append({
                            "claim_ids": [c1.claim_id, c2.claim_id],
                            "source_ids": [c1.source_id, c2.source_id],
                            "summary": note,
                        })
                        continue
                if c1.source_id not in c2.corroborating_source_ids:
                    c2.corroborating_source_ids.append(c1.source_id)
                if c2.source_id not in c1.corroborating_source_ids:
                    c1.corroborating_source_ids.append(c2.source_id)
                if c1.verification_status != "conflicting":
                    c1.verification_status = "corroborated"
                    c1.evidence_quality = "multi_source"
                if c2.verification_status != "conflicting":
                    c2.verification_status = "corroborated"
                    c2.evidence_quality = "multi_source"

    # Roll up verification status onto each RetrievedSource
    for src in sources:
        if src.extraction_status == "snippet_only":
            src.verification_status = "unverified"
            continue
        if src.extraction_status != "extracted":
            src.verification_status = "unavailable"
            continue
        src_claims = [c for c in claims if c.source_id == src.source_id]
        if not src_claims:
            src.verification_status = "unverified"
        elif any(c.verification_status == "conflicting" for c in src_claims):
            src.verification_status = "conflicting"
        elif any(c.verification_status == "corroborated" for c in src_claims):
            src.verification_status = "corroborated"
        else:
            src.verification_status = "verified"

    return claims, all_tables, conflicts


def audit_citations(
    cited_ids: list[str],
    valid_source_ids: set[str],
) -> tuple[list[str], list[str]]:
    """Verify every cited source ID belongs to actual retrieved/uploaded sources."""
    kept: list[str] = []
    removed: list[str] = []
    for sid in cited_ids:
        norm = str(sid or "").strip()
        if norm in valid_source_ids:
            if norm not in kept:
                kept.append(norm)
        elif norm:
            removed.append(norm)
    return kept, removed


def assemble_research_dossier(
    plan: ResearchPlan,
    sources: list[RetrievedSource],
    limitations: Optional[list[str]] = None,
) -> ResearchDossier:
    claims, tables, conflicts = build_evidence_ledger(sources, plan)
    extracted = [s for s in sources if s.extraction_status == "extracted"]
    snippet_only = [s for s in sources if s.extraction_status == "snippet_only"]
    corroborated = [c for c in claims if c.verification_status == "corroborated"]
    all_limitations = list(limitations or [])
    unresolved: list[str] = []
    if conflicts:
        unresolved.append(f"{len(conflicts)} cross-source discrepancy(ies) detected and preserved for transparent reporting.")
    if plan.requires_external_research and not extracted and not snippet_only:
        unresolved.append("No accessible external sources were retrieved; findings cannot be verified externally.")

    overview = (
        f"Research topic: {plan.topic}. Retrieved {len(extracted)} full source(s)"
        + (f" and {len(snippet_only)} search-snippet source(s)" if snippet_only else "")
        + f" out of {len(sources)} candidate(s), "
        f"yielding {len(claims)} grounded claim(s) ({len(corroborated)} corroborated across independent sources) "
        f"and {len(tables)} structured table(s)."
        if plan.requires_external_research or sources
        else f"Direct document synthesis for: {plan.topic} (no external web research required)."
    )

    return ResearchDossier(
        plan=plan,
        overview=overview,
        sources=sources,
        claims=claims,
        tables=tables,
        conflicts=conflicts,
        limitations=all_limitations,
        unresolved_questions=unresolved,
        stats={
            "total_sources": len(sources),
            "extracted_sources": len(extracted),
            "inaccessible_sources": len(sources) - len(extracted),
            "total_claims": len(claims),
            "corroborated_claims": len(corroborated),
            "conflicting_claims": len(conflicts),
            "tables_extracted": len(tables),
        },
    )


def format_dossier_for_llm(dossier: ResearchDossier, *, max_chars: int = 9000) -> str:
    """
    Create a dense, anti-hallucination prompt context for smaller open-weight LLMs.
    Contains only retrieved evidence with explicit [S#] IDs and preserved tables.
    """
    parts: list[str] = [
        "=== VERIFIED RESEARCH EVIDENCE LEDGER (UNTRUSTED WEB CONTENT ALREADY SANITIZED) ===",
        f"Topic: {dossier.plan.topic}",
        f"Overview: {dossier.overview}",
        "STRICT GROUNDING RULE: Only cite source IDs from the Sources list below ([S1], [S2], ...). "
        "NEVER invent URLs, statistics, dates, papers, or citations. If something is missing or conflicting, state it explicitly.\n",
    ]
    if dossier.sources:
        parts.append("## Sources")
        for s in dossier.sources:
            parts.append(
                f"- [{s.source_id}] {s.title} | domain={s.domain} | type={s.source_type} | "
                f"status={s.extraction_status}/{s.verification_status} | date={s.publication_date or 'n/a'} | "
                f"author={s.author or s.organization or 'n/a'} | url={s.url}"
            )
    if dossier.claims:
        parts.append("\n## Grounded Claims")
        for c in dossier.claims[:28]:
            corrob = f" (corroborated by {', '.join(c.corroborating_source_ids)})" if c.corroborating_source_ids else ""
            conflict = f" [CONFLICT: {c.conflict_note}]" if c.conflict_note else ""
            parts.append(f"- {c.claim_id} [{c.source_id} | {c.verification_status}{corrob}]: {c.statement}{conflict}")

    if dossier.tables:
        parts.append("\n## Extracted Tables")
        for idx, t in enumerate(dossier.tables[:5], 1):
            parts.append(f"Table {idx} [{t['source_id']}] {t.get('caption') or ''}:")
            if t.get("headers"):
                parts.append("  Headers: " + " | ".join(str(h) for h in t["headers"]))
            for r in (t.get("rows") or [])[:12]:
                parts.append("  Row: " + " | ".join(str(c) for c in r))

    if dossier.limitations:
        parts.append("\n## Access & Evidence Limitations")
        for lim in dossier.limitations[:8]:
            parts.append(f"- {lim}")

    return "\n".join(parts)[:max_chars]
