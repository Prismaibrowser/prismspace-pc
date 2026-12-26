# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Local Ollama service detection, model discovery, pull management, and streaming chat."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx

DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
OLLAMA_SETUP_GUIDANCE = (
    "Install Ollama from https://ollama.com/download, start it with `ollama serve`, "
    "and pull at least one model (for example `ollama pull qwen2.5` or `ollama pull llama3.2`)."
)

_TOOL_CAPABLE_FAMILIES = ("llama3", "llama-3", "qwen2", "qwen3", "mistral", "mixtral", "command-r", "granite", "hermes")
_EMBED_ONLY_HINTS = ("embed", "nomic-embed", "mxbai-embed", "all-minilm", "bge-", "snowflake-arctic-embed")


class OllamaError(RuntimeError):
    """Base error for local Ollama operations (never triggers cloud fallback)."""


class OllamaConnectionError(OllamaError):
    """Raised when Ollama is unreachable or returns a transport/URL error."""


class OllamaUnsupportedCapabilityError(OllamaError):
    """Raised when the selected Ollama model does not support required tool or chat operations."""


_pull_jobs: dict[str, dict[str, Any]] = {}
_pull_tasks: dict[str, asyncio.Task[None]] = {}


def validate_ollama_base_url(base_url: Optional[str]) -> str:
    """Validate and normalize an Ollama HTTP/HTTPS endpoint URL."""
    raw = (base_url or DEFAULT_OLLAMA_BASE_URL).strip()
    if not raw:
        return DEFAULT_OLLAMA_BASE_URL
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError(
            f"Invalid Ollama base URL '{raw}'. Expected an http:// or https:// endpoint such as {DEFAULT_OLLAMA_BASE_URL}."
        )
    if parsed.username or parsed.password:
        raise ValueError("Ollama base URL must not contain embedded credentials.")
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc}{path}"


def _heuristic_tool_support(model_name: str, family: str = "") -> Optional[bool]:
    hay = f"{model_name} {family}".lower()
    if any(hint in hay for hint in _EMBED_ONLY_HINTS):
        return False
    if any(hint in hay for hint in _TOOL_CAPABLE_FAMILIES):
        return True
    return None


def _normalize_model_entry(raw: dict[str, Any]) -> dict[str, Any]:
    model_id = str(raw.get("name") or raw.get("model") or "").strip()
    details = raw.get("details") if isinstance(raw.get("details"), dict) else {}
    family = str(details.get("family") or "").strip()
    is_embedding = any(h in f"{model_id} {family}".lower() for h in _EMBED_ONLY_HINTS)
    return {
        "id": model_id,
        "name": model_id,
        "provider": "ollama",
        "local": True,
        "requires_api_key": False,
        "size": int(raw.get("size") or 0),
        "modified_at": str(raw.get("modified_at") or ""),
        "family": family or None,
        "parameter_size": details.get("parameter_size"),
        "quantization_level": details.get("quantization_level"),
        "format": details.get("format"),
        "is_embedding": is_embedding,
        "supports_tools": _heuristic_tool_support(model_id, family),
    }


async def fetch_ollama_status(
    base_url: Optional[str] = None,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Check whether Ollama is reachable and discover all locally installed models."""
    try:
        clean_url = validate_ollama_base_url(base_url)
    except ValueError as exc:
        return {
            "status": "error",
            "reachable": False,
            "base_url": str(base_url or "").strip(),
            "version": None,
            "models": [],
            "models_count": 0,
            "error": str(exc),
            "setup_guidance": OLLAMA_SETUP_GUIDANCE,
        }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            tags_resp = await client.get(f"{clean_url}/api/tags")
            if not tags_resp.is_success:
                return {
                    "status": "error",
                    "reachable": False,
                    "base_url": clean_url,
                    "version": None,
                    "models": [],
                    "models_count": 0,
                    "error": f"Ollama returned HTTP {tags_resp.status_code} from /api/tags.",
                    "setup_guidance": OLLAMA_SETUP_GUIDANCE,
                }
            try:
                tags_data = tags_resp.json()
            except Exception as exc:
                return {
                    "status": "error",
                    "reachable": False,
                    "base_url": clean_url,
                    "version": None,
                    "models": [],
                    "models_count": 0,
                    "error": f"Ollama returned a malformed /api/tags response: {exc}",
                    "setup_guidance": OLLAMA_SETUP_GUIDANCE,
                }

            if not isinstance(tags_data, dict) or not isinstance(tags_data.get("models"), list):
                return {
                    "status": "error",
                    "reachable": False,
                    "base_url": clean_url,
                    "version": None,
                    "models": [],
                    "models_count": 0,
                    "error": "Unexpected payload from Ollama /api/tags: expected a 'models' list.",
                    "setup_guidance": OLLAMA_SETUP_GUIDANCE,
                }

            version: Optional[str] = None
            try:
                ver_resp = await client.get(f"{clean_url}/api/version")
                if ver_resp.is_success:
                    ver_json = ver_resp.json()
                    if isinstance(ver_json, dict) and ver_json.get("version"):
                        version = str(ver_json["version"])
            except Exception:
                pass

        models = [
            _normalize_model_entry(item)
            for item in tags_data["models"]
            if isinstance(item, dict) and (item.get("name") or item.get("model"))
        ]
        return {
            "status": "connected",
            "reachable": True,
            "base_url": clean_url,
            "version": version,
            "models": models,
            "models_count": len(models),
            "error": None,
            "setup_guidance": None if models else (
                "Ollama is running, but no models are installed yet. Pull one from Settings or run `ollama pull llama3.2`."
            ),
        }
    except httpx.TimeoutException:
        return {
            "status": "error",
            "reachable": False,
            "base_url": clean_url,
            "version": None,
            "models": [],
            "models_count": 0,
            "error": f"Timed out connecting to Ollama at {clean_url}.",
            "setup_guidance": OLLAMA_SETUP_GUIDANCE,
        }
    except httpx.ConnectError:
        return {
            "status": "disconnected",
            "reachable": False,
            "base_url": clean_url,
            "version": None,
            "models": [],
            "models_count": 0,
            "error": f"Could not connect to Ollama at {clean_url}. Ensure the Ollama service is running locally.",
            "setup_guidance": OLLAMA_SETUP_GUIDANCE,
        }
    except Exception as exc:
        return {
            "status": "error",
            "reachable": False,
            "base_url": clean_url,
            "version": None,
            "models": [],
            "models_count": 0,
            "error": f"Failed to reach Ollama at {clean_url}: {exc}",
            "setup_guidance": OLLAMA_SETUP_GUIDANCE,
        }


async def inspect_ollama_model_capabilities(
    base_url: str,
    model: str,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Query Ollama /api/show for model completion and tool-calling capabilities."""
    clean_url = validate_ollama_base_url(base_url)
    heuristic = _heuristic_tool_support(model)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{clean_url}/api/show", json={"name": model})
        if resp.status_code == 404:
            return {
                "installed": False,
                "known": True,
                "completion": False,
                "tools": False,
                "embedding_only": False,
                "capabilities": [],
            }
        if not resp.is_success:
            return {
                "installed": True,
                "known": False,
                "completion": True,
                "tools": heuristic,
                "embedding_only": heuristic is False,
                "capabilities": [],
            }
        data = resp.json() if resp.content else {}
    except Exception:
        return {
            "installed": True,
            "known": False,
            "completion": True,
            "tools": heuristic,
            "embedding_only": heuristic is False,
            "capabilities": [],
        }

    caps_raw = data.get("capabilities")
    caps = [str(c).lower() for c in caps_raw] if isinstance(caps_raw, list) else []
    template = str(data.get("template") or "")

    embedding_only = ("embedding" in caps and "completion" not in caps) or (
        not caps and _heuristic_tool_support(model) is False
    )
    has_tools_marker = (".Tools" in template) or ("<tool_call>" in template.lower())
    if caps:
        tools_supported: Optional[bool] = ("tools" in caps) or has_tools_marker
        known = True
        completion = "completion" in caps or not embedding_only
    else:
        tools_supported = True if has_tools_marker else heuristic
        known = has_tools_marker or embedding_only
        completion = not embedding_only

    return {
        "installed": True,
        "known": known,
        "completion": completion,
        "tools": tools_supported,
        "embedding_only": embedding_only,
        "capabilities": caps,
    }


async def call_ollama_chat(
    *,
    model: str,
    objective: str,
    chat_history: list[dict[str, str]],
    system_prompt: Optional[str] = None,
    base_url: Optional[str] = None,
    requires_tools: bool = False,
    on_chunk: Optional[Callable[[str], None]] = None,
    timeout: float = 180.0,
) -> str:
    """Execute a streaming chat completion against the local Ollama /api/chat endpoint."""
    clean_model = (model or "").strip()
    if clean_model.lower().startswith("ollama/"):
        clean_model = clean_model[len("ollama/"):].strip()
    if not clean_model:
        raise OllamaError("No Ollama model selected. Select an installed local model first.")

    try:
        clean_url = validate_ollama_base_url(base_url)
    except ValueError as exc:
        raise OllamaConnectionError(str(exc)) from exc

    caps = await inspect_ollama_model_capabilities(clean_url, clean_model)
    if not caps.get("installed", True):
        raise OllamaError(
            f"Ollama model '{clean_model}' is not installed at {clean_url}. "
            f"Pull it in Settings -> Local AI (Ollama) or run `ollama pull {clean_model}`."
        )
    if caps.get("embedding_only"):
        raise OllamaUnsupportedCapabilityError(
            f"Ollama model '{clean_model}' is an embedding-only model and cannot generate chat or tool responses. "
            "Select a chat/instruction model such as llama3.2 or qwen2.5."
        )
    if requires_tools and caps.get("known") and caps.get("tools") is False:
        raise OllamaUnsupportedCapabilityError(
            f"Ollama model '{clean_model}' does not advertise tool-calling capability in Ollama, "
            "and this task requires tool execution. Select a tool-capable local model (e.g. qwen2.5, llama3.2, or mistral) — "
            "PrismSpace will not silently switch to a cloud provider."
        )

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    for item in chat_history or []:
        role = str(item.get("role") or "user")
        content = str(item.get("content") or "")
        if content:
            messages.append({"role": role, "content": content})
    if objective:
        messages.append({"role": "user", "content": objective})

    payload = {
        "model": clean_model,
        "messages": messages,
        "stream": True,
        "options": {"temperature": 0.7},
    }

    chunks: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=8.0, read=timeout, write=30.0, pool=8.0)) as client:
            async with client.stream("POST", f"{clean_url}/api/chat", json=payload) as resp:
                if resp.status_code == 404:
                    raise OllamaError(
                        f"Ollama model '{clean_model}' was not found at {clean_url}. "
                        f"Pull the model first with `ollama pull {clean_model}`."
                    )
                if not resp.is_success:
                    raw_err = (await resp.aread()).decode("utf-8", errors="replace").strip()
                    err_msg = raw_err
                    try:
                        parsed = json.loads(raw_err)
                        if isinstance(parsed, dict) and parsed.get("error"):
                            err_msg = str(parsed["error"])
                    except Exception:
                        pass
                    if "does not support tools" in err_msg.lower() or "tool" in err_msg.lower() and "support" in err_msg.lower():
                        raise OllamaUnsupportedCapabilityError(
                            f"Ollama model '{clean_model}' rejected tool execution: {err_msg}"
                        )
                    raise OllamaError(f"Ollama API error ({resp.status_code}): {err_msg or 'Unknown error'}")

                async for line in resp.aiter_lines():
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError as exc:
                        raise OllamaError(f"Malformed streaming response from Ollama: {exc}") from exc
                    if isinstance(obj, dict) and obj.get("error"):
                        raise OllamaError(f"Ollama error: {obj['error']}")
                    msg = obj.get("message") if isinstance(obj, dict) else None
                    if isinstance(msg, dict):
                        piece = msg.get("content")
                        if isinstance(piece, str) and piece:
                            chunks.append(piece)
                            if on_chunk is not None:
                                on_chunk(piece)
                    if isinstance(obj, dict) and obj.get("done") is True:
                        break
    except asyncio.CancelledError:
        raise
    except OllamaError:
        raise
    except httpx.TimeoutException as exc:
        raise OllamaConnectionError(
            f"Ollama request to '{clean_model}' at {clean_url} timed out."
        ) from exc
    except httpx.ConnectError as exc:
        raise OllamaConnectionError(
            f"Could not connect to local Ollama at {clean_url}. Start Ollama (`ollama serve`) and try again."
        ) from exc
    except Exception as exc:
        raise OllamaError(f"Ollama inference error: {exc}") from exc

    full = "".join(chunks).strip()
    return full or "(No response generated)"


def get_ollama_pull_job(job_id: str) -> Optional[dict[str, Any]]:
    job = _pull_jobs.get(job_id)
    return dict(job) if job else None


async def cancel_ollama_pull(job_id: str) -> Optional[dict[str, Any]]:
    job = _pull_jobs.get(job_id)
    if not job:
        return None
    job["cancelled"] = True
    job["status"] = "cancelled"
    job["done"] = True
    task = _pull_tasks.get(job_id)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    return dict(job)


async def start_ollama_pull(model: str, base_url: Optional[str] = None) -> dict[str, Any]:
    """Start an explicit user-triggered Ollama model pull with tracked progress and cancel support."""
    clean_model = (model or "").strip()
    if not clean_model:
        raise ValueError("Model name is required to pull from Ollama.")
    clean_url = validate_ollama_base_url(base_url)

    job_id = f"pull-{uuid.uuid4().hex[:12]}"
    job: dict[str, Any] = {
        "job_id": job_id,
        "model": clean_model,
        "base_url": clean_url,
        "status": "starting",
        "phase": "Connecting to Ollama...",
        "completed": 0,
        "total": 0,
        "percent": 0,
        "done": False,
        "cancelled": False,
        "error": None,
    }
    _pull_jobs[job_id] = job

    async def _runner() -> None:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0)) as client:
                async with client.stream(
                    "POST",
                    f"{clean_url}/api/pull",
                    json={"name": clean_model, "stream": True},
                ) as resp:
                    if not resp.is_success:
                        err_text = (await resp.aread()).decode("utf-8", errors="replace").strip()
                        job["status"] = "error"
                        job["error"] = f"Ollama pull failed ({resp.status_code}): {err_text or 'Unknown error'}"
                        job["done"] = True
                        return

                    async for line in resp.aiter_lines():
                        if job.get("cancelled"):
                            job["status"] = "cancelled"
                            job["done"] = True
                            return
                        stripped = line.strip()
                        if not stripped:
                            continue
                        try:
                            event = json.loads(stripped)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        if event.get("error"):
                            job["status"] = "error"
                            job["error"] = str(event["error"])
                            job["done"] = True
                            return
                        phase = str(event.get("status") or "downloading")
                        completed = int(event.get("completed") or job.get("completed") or 0)
                        total = int(event.get("total") or job.get("total") or 0)
                        percent = int(min(100, round((completed / total) * 100))) if total > 0 else int(job.get("percent") or 0)
                        job["phase"] = phase
                        job["status"] = "downloading"
                        job["completed"] = completed
                        job["total"] = total
                        job["percent"] = percent
                        if phase.lower() == "success":
                            job["status"] = "completed"
                            job["percent"] = 100
                            job["done"] = True
                            return

            if not job["done"] and not job["cancelled"]:
                job["status"] = "completed"
                job["percent"] = 100
                job["done"] = True
        except asyncio.CancelledError:
            job["cancelled"] = True
            job["status"] = "cancelled"
            job["done"] = True
        except httpx.ConnectError:
            job["status"] = "error"
            job["error"] = f"Could not connect to Ollama at {clean_url}."
            job["done"] = True
        except Exception as exc:
            job["status"] = "error"
            job["error"] = str(exc)
            job["done"] = True
        finally:
            _pull_tasks.pop(job_id, None)

    _pull_tasks[job_id] = asyncio.create_task(_runner())
    return dict(job)
