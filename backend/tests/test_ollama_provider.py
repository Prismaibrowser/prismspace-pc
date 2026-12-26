# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Deterministic tests for Ollama discovery, streaming chat, cancel, tool errors, and zero cloud fallback."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

from ollama_provider import (
    OllamaConnectionError,
    OllamaError,
    OllamaUnsupportedCapabilityError,
    call_ollama_chat,
    fetch_ollama_status,
    validate_ollama_base_url,
)


def _load_backend_app():
    if "langgraph_swarm" in sys.modules:
        importlib.reload(sys.modules["langgraph_swarm"])
    spec = importlib.util.spec_from_file_location("muliti_agent_ollama_test", BACKEND_DIR / "muliti-agent.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeOllamaState:
    def __init__(self) -> None:
        self.models: list[dict] = []
        self.show_payloads: dict[str, dict] = {}
        self.chat_chunks: list[str] = ["Local ", "Ollama ", "reply."]
        self.last_headers: dict[str, str] = {}
        self.chat_delay_s: float = 0.0


def _start_fake_ollama(state: _FakeOllamaState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            if self.path == "/api/tags":
                payload = json.dumps({"models": state.models}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/api/version":
                payload = json.dumps({"version": "0.6.5"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/show":
                name = str(body.get("name") or "")
                if name in state.show_payloads:
                    payload = json.dumps(state.show_payloads[name]).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.end_headers()
                return

            if self.path == "/api/chat":
                model = str(body.get("model") or "")
                if model == "missing-model":
                    self.send_response(404)
                    self.end_headers()
                    self.wfile.write(b'{"error":"model missing-model not found"}')
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                import time

                try:
                    for idx, piece in enumerate(state.chat_chunks):
                        if state.chat_delay_s:
                            time.sleep(state.chat_delay_s)
                        line = json.dumps({
                            "model": model,
                            "message": {"role": "assistant", "content": piece},
                            "done": idx == len(state.chat_chunks) - 1,
                        }).encode("utf-8") + b"\n"
                        self.wfile.write(line)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
                return

            if self.path == "/api/pull":
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for event in (
                    {"status": "pulling manifest"},
                    {"status": "downloading", "completed": 50, "total": 100},
                    {"status": "success", "completed": 100, "total": 100},
                ):
                    self.wfile.write((json.dumps(event) + "\n").encode("utf-8"))
                    self.wfile.flush()
                return

            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


class OllamaProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        cls.app_mod = _load_backend_app()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])

    def test_validate_url_rejects_invalid_and_normalizes_valid(self) -> None:
        self.assertEqual(validate_ollama_base_url("http://localhost:11434/"), "http://localhost:11434")
        with self.assertRaises(ValueError):
            validate_ollama_base_url("ftp://localhost:11434")
        with self.assertRaises(ValueError):
            validate_ollama_base_url("not-a-url")

    def test_unreachable_and_invalid_url_status(self) -> None:
        invalid = asyncio.run(fetch_ollama_status("bad-url"))
        self.assertFalse(invalid["reachable"])
        self.assertEqual(invalid["status"], "error")

        # Bind unused port cleanly then close it to guarantee connection refused
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        down = asyncio.run(fetch_ollama_status(f"http://127.0.0.1:{port}", timeout=5.0))
        self.assertFalse(down["reachable"])
        self.assertEqual(down["status"], "disconnected")
        self.assertIn("ollama serve", down["setup_guidance"])

    def test_reachable_zero_models_and_dynamic_discovery(self) -> None:
        state = _FakeOllamaState()
        server, url = _start_fake_ollama(state)
        try:
            empty_status = asyncio.run(fetch_ollama_status(url))
            self.assertTrue(empty_status["reachable"])
            self.assertEqual(empty_status["status"], "connected")
            self.assertEqual(empty_status["models"], [])
            self.assertIn("no models are installed", empty_status["setup_guidance"])

            state.models = [
                {
                    "name": "llama3.2:latest",
                    "size": 2019393189,
                    "modified_at": "2026-12-25T10:00:00Z",
                    "details": {"family": "llama", "parameter_size": "3.2B", "quantization_level": "Q4_K_M"},
                },
                {
                    "name": "nomic-embed-text:latest",
                    "size": 274000000,
                    "modified_at": "2026-12-25T10:00:00Z",
                    "details": {"family": "nomic-bert", "parameter_size": "137M"},
                },
            ]
            filled = asyncio.run(fetch_ollama_status(url))
            self.assertTrue(filled["reachable"])
            self.assertEqual(filled["version"], "0.6.5")
            self.assertEqual(len(filled["models"]), 2)
            self.assertFalse(filled["models"][0]["requires_api_key"])
            self.assertTrue(filled["models"][0]["local"])
            self.assertTrue(filled["models"][1]["is_embedding"])
        finally:
            server.shutdown()
            server.server_close()

    def test_streaming_chat_no_api_key_cancel_and_unsupported_tools(self) -> None:
        state = _FakeOllamaState()
        state.models = [{"name": "llama3.2:latest"}, {"name": "tiny-chat:latest"}, {"name": "nomic-embed-text:latest"}]
        state.show_payloads = {
            "llama3.2:latest": {"capabilities": ["completion", "tools"]},
            "tiny-chat:latest": {"capabilities": ["completion"], "template": "{{ .Prompt }}"},
            "nomic-embed-text:latest": {"capabilities": ["embedding"]},
        }
        server, url = _start_fake_ollama(state)
        try:
            seen: list[str] = []
            reply = asyncio.run(
                call_ollama_chat(
                    model="llama3.2:latest",
                    objective="Say hi",
                    chat_history=[],
                    base_url=url,
                    on_chunk=seen.append,
                )
            )
            self.assertEqual(reply, "Local Ollama reply.")
            self.assertEqual(seen, ["Local ", "Ollama ", "reply."])
            self.assertNotIn("authorization", state.last_headers)

            with self.assertRaises(OllamaUnsupportedCapabilityError):
                asyncio.run(
                    call_ollama_chat(
                        model="nomic-embed-text:latest",
                        objective="Hello",
                        chat_history=[],
                        base_url=url,
                    )
                )

            with self.assertRaises(OllamaUnsupportedCapabilityError):
                asyncio.run(
                    call_ollama_chat(
                        model="tiny-chat:latest",
                        objective="Search files",
                        chat_history=[],
                        base_url=url,
                        requires_tools=True,
                    )
                )

            # Verify cancellation stops streaming task cleanly
            state.chat_delay_s = 0.2

            async def _run_and_cancel():
                task = asyncio.create_task(
                    call_ollama_chat(
                        model="llama3.2:latest",
                        objective="Long prompt",
                        chat_history=[],
                        base_url=url,
                    )
                )
                await asyncio.sleep(0.05)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            asyncio.run(_run_and_cancel())
        finally:
            server.shutdown()
            server.server_close()

    def test_ollama_error_never_falls_back_to_cloud_provider(self) -> None:
        mod = self.app_mod
        req = mod.CreateAgentRequest(
            objective="Explain quantum tunneling",
            provider="ollama",
            model="nonexistent-local:latest",
            ollama_base_url="http://127.0.0.1:9",
            max_agents=1,
        )
        self.assertTrue(mod._provider_has_key("ollama", None))
        with patch.object(mod, "_call_nvidia", side_effect=AssertionError("Cloud fallback MUST NOT happen")), \
             patch.object(mod, "_call_openai", side_effect=AssertionError("Cloud fallback MUST NOT happen")), \
             patch.object(mod, "_call_groq", side_effect=AssertionError("Cloud fallback MUST NOT happen")):
            with self.assertRaises(OllamaError):
                asyncio.run(
                    mod._call_llm_provider(
                        req.provider,
                        req.model,
                        req.objective,
                        [],
                        base_url=req.ollama_base_url,
                    )
                )

    def test_api_ollama_routes_and_manual_pull_lifecycle(self) -> None:
        state = _FakeOllamaState()
        state.models = [{"name": "qwen2.5:7b"}]
        server, url = _start_fake_ollama(state)
        try:
            with TestClient(self.app_mod.app) as client:
                res = client.get("/api/ollama/status", params={"base_url": url})
                self.assertEqual(res.status_code, 200)
                self.assertTrue(res.json()["reachable"])
                self.assertEqual(res.json()["models"][0]["id"], "qwen2.5:7b")

                pull_res = client.post("/api/ollama/pull", json={"base_url": url, "model": "qwen2.5:7b"})
                self.assertEqual(pull_res.status_code, 200)
                job_id = pull_res.json()["job_id"]
                final_job = client.get(f"/api/ollama/pull/{job_id}").json()
                self.assertIn(final_job["status"], ("starting", "downloading", "completed"))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
