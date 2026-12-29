# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Unified Structured SERP Search Adapter & Multi-Engine Orchestrator
==================================================================
Provides a provider-independent structured search layer over Obscura Browser
(defaulting to Google, with configurable fallback & bounded concurrent search
across Brave, DuckDuckGo, Bing, Yahoo, Yandex, Baidu, Startpage, specialized
Google verticals, and optional backend-only SerpApi when configured).
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal, Optional
from html import unescape as html_unescape
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from browser_agent import (
    build_search_engine_url,
    execute_browser_extract_structured,
    get_search_runtime_config,
    map_agent_search_engine,
    optimize_search_query,
    unwrap_serp_url,
)
from runtime_paths import data_dir

SERP_CACHE_DB_PATH = str(data_dir() / ".serp_cache.db")
_SERP_CACHE_LOCK = threading.RLock()

SUPPORTED_SEARCH_ENGINES: list[dict[str, Any]] = [
    {"id": "duckduckgo", "name": "DuckDuckGo", "purpose": "Primary general web search (CAPTCHA-free)", "category": "general"},
    {"id": "brave", "name": "Brave", "purpose": "Independent web index and discovery", "category": "general"},
    {"id": "bing", "name": "Bing", "purpose": "Fallback and alternative web coverage", "category": "general"},
    {"id": "yahoo", "name": "Yahoo", "purpose": "Additional web discovery", "category": "general"},
    {"id": "yandex", "name": "Yandex", "purpose": "International search", "category": "general"},
    {"id": "baidu", "name": "Baidu", "purpose": "Chinese-language research", "category": "general"},
    {"id": "startpage", "name": "Startpage", "purpose": "Privacy-oriented web search", "category": "general"},
    {"id": "bing_news", "name": "Bing News", "purpose": "Current events & news", "category": "news"},
    {"id": "youtube", "name": "YouTube", "purpose": "Video discovery and links", "category": "videos"},
]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    query: str
    engine: Optional[str] = None
    language: Optional[str] = None
    region: Optional[str] = None
    result_limit: int = Field(default=10, ge=1, le=30)
    time_range: Optional[Literal["day", "week", "month", "year"]] = None
    search_type: Literal["web", "academic", "news", "images", "videos", "patents", "books", "local"] = "web"
    include_answer_box: bool = True
    include_related_questions: bool = True
    page: int = Field(default=1, ge=1, le=10)
    bypass_cache: bool = False
    optimize_query: bool = True


class SearchOrganicResult(BaseModel):
    model_config = ConfigDict(extra="ignore")
    position: int
    title: str
    link: str
    displayed_link: str = ""
    snippet: str = ""
    source: Optional[str] = None
    published_date: Optional[str] = None
    favicon: Optional[str] = None
    result_type: str = "organic"
    sitelinks: list[dict[str, str]] = Field(default_factory=list)
    engine: Optional[str] = None


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    search_metadata: dict[str, Any]
    search_information: dict[str, Any]
    organic_results: list[SearchOrganicResult] = Field(default_factory=list)
    answer_box: Optional[dict[str, Any]] = None
    knowledge_graph: Optional[dict[str, Any]] = None
    related_questions: list[dict[str, Any]] = Field(default_factory=list)
    news_results: list[dict[str, Any]] = Field(default_factory=list)
    image_results: list[dict[str, Any]] = Field(default_factory=list)
    local_results: list[dict[str, Any]] = Field(default_factory=list)
    pagination: dict[str, Any] = Field(default_factory=lambda: {"current_page": 1, "next_page_available": False, "next_page_token": None})
    errors: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Separate Raw + Normalized SERP Cache
# ---------------------------------------------------------------------------

def _connect_serp_cache() -> sqlite3.Connection:
    conn = sqlite3.connect(SERP_CACHE_DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS serp_cache (
            cache_key TEXT PRIMARY KEY,
            engine TEXT NOT NULL,
            query TEXT NOT NULL,
            normalized_json TEXT NOT NULL,
            raw_json TEXT,
            cached_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _serp_cache_key(req: SearchRequest, resolved_engine: str, lang: str, reg: str) -> str:
    raw = f"{resolved_engine}|{lang}|{reg}|{req.search_type}|{req.time_range or ''}|{req.page}|{req.result_limit}|{req.query.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _serp_cache_get(key: str, *, ttl_seconds: int) -> Optional[SearchResponse]:
    if ttl_seconds <= 0:
        return None
    with _SERP_CACHE_LOCK:
        try:
            conn = _connect_serp_cache()
            try:
                row = conn.execute(
                    "SELECT normalized_json, cached_at FROM serp_cache WHERE cache_key = ?",
                    (key,),
                ).fetchone()
                if not row:
                    return None
                cached_at = datetime.fromisoformat(row[1].replace("Z", "+00:00"))
                if cached_at.tzinfo is None:
                    cached_at = cached_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - cached_at > timedelta(seconds=ttl_seconds):
                    conn.execute("DELETE FROM serp_cache WHERE cache_key = ?", (key,))
                    conn.commit()
                    return None
                data = json.loads(row[0])
                data["search_metadata"]["cached"] = True
                return SearchResponse.model_validate(data)
            finally:
                conn.close()
        except Exception:
            return None


def _serp_cache_put(key: str, engine: str, query: str, resp: SearchResponse, raw_payload: Any) -> None:
    with _SERP_CACHE_LOCK:
        try:
            conn = _connect_serp_cache()
            try:
                conn.execute(
                    """
                    INSERT INTO serp_cache (cache_key, engine, query, normalized_json, raw_json, cached_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        normalized_json = excluded.normalized_json,
                        raw_json = excluded.raw_json,
                        cached_at = excluded.cached_at
                    """,
                    (
                        key,
                        engine,
                        query[:300],
                        json.dumps(resp.model_dump(), ensure_ascii=False, default=str),
                        json.dumps(raw_payload, ensure_ascii=False, default=str)[:40000],
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                conn.execute(
                    "DELETE FROM serp_cache WHERE cache_key IN ("
                    "SELECT cache_key FROM serp_cache ORDER BY cached_at DESC LIMIT -1 OFFSET 400)"
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Backend-Only Search Provider Credential Lookup (Never Exposed to Frontend)
# ---------------------------------------------------------------------------

def _get_serpapi_key() -> Optional[str]:
    env_key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if env_key:
        return env_key
    try:
        from user_secrets import load_secrets

        sec = load_secrets()
        val = (sec.get("SERPAPI_API_KEY") or "").strip()
        if val:
            return val
    except Exception:
        pass
    return None


def get_search_provider_status() -> dict[str, Any]:
    """Return runtime search config and backend-only API availability (zero key leakage)."""
    cfg = get_search_runtime_config()
    serpapi_configured = bool(_get_serpapi_key())
    return {
        "config": cfg,
        "providers": SUPPORTED_SEARCH_ENGINES,
        "optional_apis": [
            {
                "id": "serpapi",
                "name": "SerpApi",
                "configured": serpapi_configured,
                "env_key": "SERPAPI_API_KEY",
            }
        ],
    }


def resolve_engine_for_request(req: SearchRequest) -> str:
    """Resolve effective CAPTCHA-free agent engine based on explicit choice, search_type, and runtime default."""
    cfg = get_search_runtime_config()
    if req.engine and req.engine.strip():
        requested = req.engine.strip().lower()
        if requested == "serpapi":
            return "serpapi"
        return map_agent_search_engine(requested)
    if req.search_type == "academic":
        return "duckduckgo"
    if req.search_type == "news":
        return "bing_news"
    if req.search_type == "images":
        return "brave"
    if req.search_type == "videos":
        return "youtube"
    if req.search_type in ("patents", "books"):
        return "duckduckgo"
    return map_agent_search_engine(str(cfg.get("default_engine") or "duckduckgo"))


# ---------------------------------------------------------------------------
# Provider Adapters -> Normalized SERP JSON
# ---------------------------------------------------------------------------

def _run_serpapi_adapter(req: SearchRequest, lang: str, reg: str) -> tuple[SearchResponse, Any]:
    api_key = _get_serpapi_key()
    t0 = time.perf_counter()
    req_id = f"search_{uuid.uuid4().hex[:8]}"
    ts = datetime.now(timezone.utc).isoformat()
    if not api_key:
        return (
            SearchResponse(
                search_metadata={
                    "status": "error",
                    "request_id": req_id,
                    "query": req.query,
                    "engine": "serpapi",
                    "timestamp": ts,
                    "duration_ms": 0,
                    "result_count": 0,
                    "location": reg,
                    "language": lang,
                },
                search_information={"query_displayed": req.query, "total_results": None, "results_state": "error"},
                errors=["SERPAPI_API_KEY is not configured."],
            ),
            None,
        )

    engine_param = "google_scholar" if req.search_type == "academic" else ("google_news" if req.search_type == "news" else "google")
    params: dict[str, Any] = {
        "q": req.query,
        "engine": engine_param,
        "hl": lang,
        "gl": reg or "us",
        "num": req.result_limit,
        "api_key": api_key,
    }
    if req.page > 1:
        params["start"] = (req.page - 1) * req.result_limit

    try:
        resp = httpx.get("https://serpapi.com/search.json", params=params, timeout=15.0)
        resp.raise_for_status()
        raw = resp.json()
    except Exception as exc:
        dur = int((time.perf_counter() - t0) * 1000)
        return (
            SearchResponse(
                search_metadata={
                    "status": "error",
                    "request_id": req_id,
                    "query": req.query,
                    "engine": "serpapi",
                    "timestamp": ts,
                    "duration_ms": dur,
                    "result_count": 0,
                    "location": reg,
                    "language": lang,
                },
                search_information={"query_displayed": req.query, "total_results": None, "results_state": "error"},
                errors=[f"SerpApi request failed: {exc}"],
            ),
            None,
        )

    organic: list[SearchOrganicResult] = []
    for idx, item in enumerate(raw.get("organic_results") or [], 1):
        link = str(item.get("link") or "").strip()
        if not link:
            continue
        organic.append(
            SearchOrganicResult(
                position=int(item.get("position") or idx),
                title=str(item.get("title") or link),
                link=link,
                displayed_link=str(item.get("displayed_link") or ""),
                snippet=str(item.get("snippet") or ""),
                source=item.get("source"),
                published_date=item.get("date"),
                favicon=item.get("favicon"),
                result_type="academic" if engine_param == "google_scholar" else "organic",
                sitelinks=list((item.get("sitelinks") or {}).get("inline") or [])[:4] if isinstance(item.get("sitelinks"), dict) else [],
                engine="serpapi",
            )
        )
        if len(organic) >= req.result_limit:
            break

    dur = int((time.perf_counter() - t0) * 1000)
    search_info = raw.get("search_information") or {}
    norm = SearchResponse(
        search_metadata={
            "status": "success",
            "request_id": req_id,
            "query": req.query,
            "engine": f"serpapi:{engine_param}",
            "timestamp": ts,
            "duration_ms": dur,
            "result_count": len(organic),
            "location": reg or None,
            "language": lang,
        },
        search_information={
            "query_displayed": search_info.get("query_displayed") or req.query,
            "total_results": search_info.get("total_results"),
            "results_state": "success" if organic else "empty",
        },
        organic_results=organic,
        answer_box=raw.get("answer_box") if req.include_answer_box else None,
        knowledge_graph=raw.get("knowledge_graph"),
        related_questions=list(raw.get("related_questions") or [])[:6] if req.include_related_questions else [],
        news_results=list(raw.get("news_results") or [])[:10],
        image_results=list(raw.get("images_results") or [])[:10],
        local_results=list(raw.get("local_results") or [])[:6],
        pagination={
            "current_page": req.page,
            "next_page_available": bool((raw.get("serpapi_pagination") or {}).get("next")),
            "next_page_token": str(req.page + 1) if (raw.get("serpapi_pagination") or {}).get("next") else None,
        },
        errors=[],
    )
    return norm, raw


def _run_obscura_adapter(
    req: SearchRequest,
    engine: str,
    lang: str,
    reg: str,
    *,
    run_id: str,
    worker: str,
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> tuple[SearchResponse, Any]:
    t0 = time.perf_counter()
    req_id = f"search_{uuid.uuid4().hex[:8]}"
    ts = datetime.now(timezone.utc).isoformat()
    cfg = get_search_runtime_config()
    executed_query = optimize_search_query(req.query) if req.optimize_query else req.query.strip()
    executed_query = executed_query or req.query.strip()
    search_url = build_search_engine_url(
        executed_query,
        engine=engine,
        language=lang,
        region=reg,
        safe_search=cfg.get("safe_search"),
        time_range=req.time_range,
        result_limit=req.result_limit,
        page=req.page,
    )
    raw_res = execute_browser_extract_structured(
        {"url": search_url, "include_links": True, "max_text_chars": 6500},
        run_id=run_id,
        worker=worker,
        log_fn=log_fn,
    )
    dur = int((time.perf_counter() - t0) * 1000)

    if not raw_res.get("ok"):
        return (
            SearchResponse(
                search_metadata={
                    "status": "error",
                    "request_id": req_id,
                    "query": req.query,
                    "engine": engine,
                    "timestamp": ts,
                    "duration_ms": dur,
                    "result_count": 0,
                    "location": reg or None,
                    "language": lang,
                    "search_url": search_url,
                },
                search_information={"query_displayed": executed_query, "original_query": req.query, "total_results": None, "results_state": raw_res.get("status", "error")},
                errors=[str(raw_res.get("reason") or raw_res.get("status") or "search_failed")],
            ),
            raw_res,
        )

    organic: list[SearchOrganicResult] = []
    for idx, sr in enumerate(raw_res.get("search_results") or [], 1):
        href = unwrap_serp_url(str(sr.get("href") or "").strip())
        if not href.startswith(("http://", "https://")):
            continue
        domain = (urlparse(href).hostname or "").lower().removeprefix("www.")
        organic.append(
            SearchOrganicResult(
                position=int(sr.get("position") or idx),
                title=str(sr.get("text") or href),
                link=href,
                displayed_link=str(sr.get("displayed_link") or domain),
                snippet=str(sr.get("snippet") or ""),
                source=sr.get("source") or domain,
                published_date=None,
                result_type="academic" if engine == "google_scholar" else ("news" if "news" in engine else "organic"),
                engine=engine,
            )
        )
        if len(organic) >= req.result_limit:
            break

    news_list = [r.model_dump() for r in organic] if "news" in engine else []
    norm = SearchResponse(
        search_metadata={
            "status": "success" if organic else "empty",
            "request_id": req_id,
            "query": req.query,
            "query_executed": executed_query,
            "engine": engine,
            "timestamp": ts,
            "duration_ms": dur,
            "result_count": len(organic),
            "location": reg or None,
            "language": lang,
            "search_url": raw_res.get("url") or search_url,
        },
        search_information={
            "query_displayed": executed_query,
            "original_query": req.query,
            "total_results": None,
            "results_state": "success" if organic else "empty",
        },
        organic_results=organic,
        answer_box=raw_res.get("answer_box") if req.include_answer_box else None,
        knowledge_graph=raw_res.get("knowledge_graph"),
        related_questions=list(raw_res.get("related_questions") or [])[:6] if req.include_related_questions else [],
        news_results=news_list,
        pagination={
            "current_page": req.page,
            "next_page_available": bool(raw_res.get("next_page_available", False)),
            "next_page_token": str(req.page + 1) if raw_res.get("next_page_available") else None,
        },
        errors=[],
    )
    return norm, raw_res


def _run_http_discovery_fallback(
    req: SearchRequest,
    executed_query: str,
    lang: str,
    reg: str,
) -> Optional[SearchResponse]:
    """
    Lightweight HTTP discovery fallback (YouTube / DuckDuckGo HTML / Wikipedia API) used ONLY
    when headless browser SERP extraction across primary/fallback engines returned 0 results.
    """
    t0 = time.perf_counter()
    req_id = f"search_{uuid.uuid4().hex[:8]}"
    ts = datetime.now(timezone.utc).isoformat()
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": f"{lang},en;q=0.9",
    }
    organic: list[SearchOrganicResult] = []
    seen_links: set[str] = set()

    # 0. For video requests, try YouTube search HTML first to extract real watch URLs directly
    if req.search_type == "videos":
        try:
            r_yt = httpx.get(
                "https://www.youtube.com/results",
                params={"search_query": executed_query},
                headers=headers,
                timeout=4.5,
                follow_redirects=True,
            )
            if r_yt.status_code == 200 and r_yt.text:
                yt_matches = re.findall(
                    r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"[\s\S]{0,600}?"title"\s*:\s*\{\s*"runs"\s*:\s*\[\s*\{\s*"text"\s*:\s*"([^"]+)"',
                    r_yt.text,
                )
                if not yt_matches:
                    for vid in re.findall(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', r_yt.text):
                        yt_matches.append((vid, f"{executed_query} - YouTube"))
                for vid, raw_title in yt_matches:
                    watch_url = f"https://www.youtube.com/watch?v={vid}"
                    if watch_url in seen_links:
                        continue
                    seen_links.add(watch_url)
                    clean_title = raw_title.encode("utf-8", errors="ignore").decode("unicode_escape", errors="ignore")
                    organic.append(
                        SearchOrganicResult(
                            position=len(organic) + 1,
                            title=clean_title[:180],
                            link=watch_url,
                            displayed_link="youtube.com",
                            snippet=f"YouTube video for {executed_query}",
                            source="youtube.com",
                            result_type="video",
                            engine="youtube",
                        )
                    )
                    if len(organic) >= min(6, req.result_limit):
                        break
        except Exception:
            pass

    # 1. Try DuckDuckGo HTML static endpoint
    try:
        ddg_query = f"{executed_query} youtube" if (req.search_type == "videos" and "youtube" not in executed_query.lower() and not organic) else executed_query
        r_ddg = httpx.get(
            "https://html.duckduckgo.com/html/",
            params={"q": ddg_query},
            headers=headers,
            timeout=4.0,
            follow_redirects=True,
        )
        if r_ddg.status_code == 200 and r_ddg.text:
            anchors = re.findall(
                r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>',
                r_ddg.text,
                re.I,
            )
            snippets = re.findall(
                r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)</a>|'
                r'<div[^>]*class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)</div>',
                r_ddg.text,
                re.I,
            )
            for idx, (raw_href, raw_title) in enumerate(anchors[: req.result_limit]):
                link = unwrap_serp_url(html_unescape(raw_href))
                if not link.startswith(("http://", "https://")) or link in seen_links:
                    continue
                seen_links.add(link)
                title = re.sub(r"<[^>]+>", "", html_unescape(raw_title)).strip() or link
                snip_tuple = snippets[idx] if idx < len(snippets) else ("", "")
                raw_snip = snip_tuple[0] or snip_tuple[1] or ""
                snippet = re.sub(r"<[^>]+>", "", html_unescape(raw_snip)).strip()
                dom = (urlparse(link).hostname or "").lower().removeprefix("www.")
                organic.append(
                    SearchOrganicResult(
                        position=len(organic) + 1,
                        title=title[:180],
                        link=link,
                        displayed_link=dom,
                        snippet=snippet[:360],
                        source=dom,
                        result_type="organic",
                        engine="duckduckgo_html",
                    )
                )
    except Exception:
        pass

    # 2. Supplement with Wikipedia Search API for open reference & structured HTML tables
    if len(organic) < min(4, req.result_limit):
        try:
            r_wiki = httpx.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": executed_query,
                    "srlimit": 4,
                    "format": "json",
                    "utf8": 1,
                },
                headers=headers,
                timeout=4.0,
            )
            if r_wiki.status_code == 200:
                hits = ((r_wiki.json() or {}).get("query") or {}).get("search") or []
                for hit in hits:
                    title = str(hit.get("title") or "").strip()
                    if not title:
                        continue
                    wiki_url = f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"
                    if wiki_url in seen_links:
                        continue
                    seen_links.add(wiki_url)
                    snip = re.sub(r"<[^>]+>", "", html_unescape(str(hit.get("snippet") or ""))).strip()
                    organic.append(
                        SearchOrganicResult(
                            position=len(organic) + 1,
                            title=f"{title} - Wikipedia",
                            link=wiki_url,
                            displayed_link="en.wikipedia.org",
                            snippet=snip[:360],
                            source="en.wikipedia.org",
                            result_type="organic",
                            engine="wikipedia_api",
                        )
                    )
                    if len(organic) >= req.result_limit:
                        break
        except Exception:
            pass

    if not organic:
        return None

    dur = int((time.perf_counter() - t0) * 1000)
    return SearchResponse(
        search_metadata={
            "status": "success",
            "request_id": req_id,
            "query": req.query,
            "query_executed": executed_query,
            "engine": organic[0].engine or "duckduckgo_html",
            "timestamp": ts,
            "duration_ms": dur,
            "result_count": len(organic),
            "location": reg or None,
            "language": lang,
        },
        search_information={
            "query_displayed": executed_query,
            "original_query": req.query,
            "total_results": None,
            "results_state": "success",
        },
        organic_results=organic,
        errors=[],
    )


# ---------------------------------------------------------------------------
# Adaptive Search Orchestrator & Multi-Engine Deduplication
# ---------------------------------------------------------------------------

def execute_structured_search(
    req: SearchRequest,
    *,
    run_id: str = "search-default",
    worker: str = "Agent-A",
    log_fn: Optional[Callable[[str, str], None]] = None,
    fallback_on_empty: Optional[bool] = None,
) -> SearchResponse:
    """
    Execute a structured search using Google (or configured default), caching
    normalized results separately from raw provider payloads, with automatic
    fallback across configured alternative engines when primary fails/is empty.
    """
    cfg = get_search_runtime_config()
    primary = resolve_engine_for_request(req)
    lang = (req.language or cfg.get("language") or "en").lower()
    reg = (req.region if req.region is not None else cfg.get("region") or "us").lower()
    use_fallback = bool(cfg.get("auto_fallback", True) if fallback_on_empty is None else fallback_on_empty)
    ttl = 0 if (req.bypass_cache or req.time_range in ("day", "week")) else 1800
    executed_query = (optimize_search_query(req.query) if req.optimize_query else req.query.strip()) or req.query.strip()

    if primary == "serpapi":
        cache_key = _serp_cache_key(req, "serpapi", lang, reg)
        cached = _serp_cache_get(cache_key, ttl_seconds=ttl)
        if cached:
            return cached
        norm, raw = _run_serpapi_adapter(req, lang, reg)
        if norm.organic_results:
            _serp_cache_put(cache_key, "serpapi", req.query, norm, raw)
            return norm
        # Fallback to Obscura DuckDuckGo if SerpApi unconfigured or failed
        primary = "duckduckgo"

    candidates = [primary]
    if use_fallback:
        alts = [
            map_agent_search_engine(e)
            for e in (cfg.get("alternative_engines") or ["brave", "bing", "yahoo"])
        ]
        if req.search_type == "news":
            alts = ["bing_news", "brave", "duckduckgo"]
        elif req.search_type == "videos":
            alts = ["youtube", "duckduckgo", "brave"]
        elif req.search_type == "academic":
            alts = ["duckduckgo", "brave", "bing"]
        for alt in alts:
            if alt not in candidates:
                candidates.append(alt)

    errors_collected: list[str] = []
    last_resp: Optional[SearchResponse] = None

    for eng in candidates:
        cache_key = _serp_cache_key(req, eng, lang, reg)
        cached = _serp_cache_get(cache_key, ttl_seconds=ttl)
        if cached and cached.organic_results:
            return cached

        norm, raw = _run_obscura_adapter(
            req,
            eng,
            lang,
            reg,
            run_id=run_id,
            worker=worker,
            log_fn=log_fn,
        )
        last_resp = norm
        if norm.organic_results:
            if errors_collected:
                norm.errors.extend(errors_collected)
                norm.search_metadata["fallback_from"] = candidates[0]
            _serp_cache_put(cache_key, eng, req.query, norm, raw)
            return norm
        errors_collected.extend(f"{eng}: {e}" for e in (norm.errors or ["empty_results"]))

    if use_fallback:
        http_resp = _run_http_discovery_fallback(req, executed_query, lang, reg)
        if http_resp and http_resp.organic_results:
            http_resp.errors.extend(errors_collected)
            http_resp.search_metadata["fallback_from"] = candidates[0]
            _serp_cache_put(_serp_cache_key(req, str(http_resp.search_metadata.get("engine") or "http_fallback"), lang, reg), str(http_resp.search_metadata.get("engine") or "http_fallback"), req.query, http_resp, {})
            return http_resp

    if last_resp is not None:
        last_resp.errors = errors_collected
        return last_resp
    return SearchResponse(
        search_metadata={"status": "error", "request_id": f"search_{uuid.uuid4().hex[:8]}", "query": req.query, "engine": primary, "timestamp": datetime.now(timezone.utc).isoformat(), "duration_ms": 0, "result_count": 0, "language": lang},
        search_information={"query_displayed": req.query, "total_results": None, "results_state": "error"},
        errors=errors_collected,
    )


def execute_multi_engine_search(
    queries: list[str],
    *,
    engines: Optional[list[str]] = None,
    result_limit: int = 10,
    language: Optional[str] = None,
    region: Optional[str] = None,
    search_type: Literal["web", "academic", "news", "images", "patents", "books", "local"] = "web",
    run_id: str = "search-default",
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> dict[str, Any]:
    """
    Execute bounded concurrent structured searches across queries/engines and
    merge + deduplicate results while preserving engine provenance and timings.
    """
    cfg = get_search_runtime_config()
    t0 = time.perf_counter()
    clean_queries: list[str] = []
    seen_q: set[str] = set()
    for q in queries:
        qn = re.sub(r"\s+", " ", (q or "").strip())
        if qn and qn.lower() not in seen_q:
            seen_q.add(qn.lower())
            clean_queries.append(qn)

    chosen_engines = [
        map_agent_search_engine(e)
        for e in (engines or [cfg.get("default_engine") or "duckduckgo"])
        if e and e.strip()
    ]
    if not chosen_engines:
        chosen_engines = ["duckduckgo"]

    tasks: list[tuple[int, str, str]] = []
    for idx, q in enumerate(clean_queries[:6]):
        for eng in chosen_engines[:3]:
            tasks.append((len(tasks), q, eng))

    max_conc = max(1, min(int(cfg.get("max_concurrent_searches") or 3), len(tasks) or 1))

    def _run_one(item: tuple[int, str, str]) -> SearchResponse:
        idx, q, eng = item
        worker = f"Agent-{chr(65 + (idx % 3))}"
        return execute_structured_search(
            SearchRequest(
                query=q,
                engine=eng,
                language=language,
                region=region,
                result_limit=result_limit,
                search_type=search_type,
            ),
            run_id=run_id,
            worker=worker,
            log_fn=log_fn,
            fallback_on_empty=(len(chosen_engines) == 1),
        )

    responses: list[SearchResponse] = []
    if tasks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_conc) as pool:
            responses = list(pool.map(_run_one, tasks))

    dedup_results: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    all_errors: list[str] = []
    answer_boxes: list[dict[str, Any]] = []
    related_questions: list[dict[str, Any]] = []

    for r in responses:
        all_errors.extend(r.errors)
        if r.answer_box:
            answer_boxes.append({"engine": r.search_metadata.get("engine"), **r.answer_box})
        for rq in r.related_questions:
            if rq not in related_questions:
                related_questions.append(rq)
        for item in r.organic_results:
            norm_url = item.link.rstrip("/")
            if norm_url in seen_urls:
                continue
            seen_urls.add(norm_url)
            dedup_results.append(item.model_dump())

    return {
        "status": "success" if dedup_results else ("error" if all_errors else "empty"),
        "queries": clean_queries,
        "engines_used": sorted({str(r.search_metadata.get("engine")) for r in responses}),
        "total_duration_ms": int((time.perf_counter() - t0) * 1000),
        "result_count": len(dedup_results),
        "organic_results": dedup_results,
        "answer_boxes": answer_boxes[:3],
        "related_questions": related_questions[:8],
        "errors": all_errors,
    }


def extract_structured_page(
    url: str,
    *,
    run_id: str = "search-default",
    worker: str = "Agent-A",
    selector: str = "",
    max_text_chars: int = 8000,
    log_fn: Optional[Callable[[str, str], None]] = None,
) -> dict[str, Any]:
    """Extract structured page content matching the Part 5.2 extraction schema via Obscura."""
    res = execute_browser_extract_structured(
        {"url": url, "selector": selector, "include_links": True, "max_text_chars": max_text_chars},
        run_id=run_id,
        worker=worker,
        log_fn=log_fn,
    )
    meta = res.get("metadata") or {}
    final_url = str(res.get("url") or url)
    domain = (urlparse(final_url).hostname or "").lower().removeprefix("www.")
    main_text = str(res.get("text") or "")
    words = len(main_text.split())

    sections: list[dict[str, str]] = []
    for h in (res.get("headings") or [])[:12]:
        sections.append({"heading": str(h), "text": ""})

    return {
        "source": {
            "title": res.get("title") or domain or final_url,
            "url": final_url,
            "canonical_url": meta.get("canonical_url") or final_url,
            "domain": domain,
            "author": meta.get("author") or None,
            "organization": meta.get("organization") or None,
            "published_at": meta.get("published_at") or None,
            "accessed_at": res.get("accessed_at"),
        },
        "extraction": {
            "status": "success" if res.get("ok") else res.get("status", "error"),
            "method": "obscura_browser",
            "word_count": words,
            "truncated": len(main_text) >= max_text_chars,
            "error": res.get("reason"),
        },
        "content": {
            "summary": meta.get("description") or None,
            "main_text": main_text,
            "sections": sections,
            "tables": res.get("tables") or [],
            "important_links": (res.get("links") or [])[:12],
            "metadata": meta,
        },
        "evidence": [],
    }
