# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Tests for Prism wake-word detection, local voice turn lifecycle, and conservative routing."""

from __future__ import annotations

import importlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import voice_service


def _load_backend_app():
    if "langgraph_swarm" in sys.modules:
        importlib.reload(sys.modules["langgraph_swarm"])
    spec = importlib.util.spec_from_file_location("muliti_agent_prism_test", BACKEND_DIR / "muliti-agent.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _seed_kws_files(models_dir: pathlib.Path) -> pathlib.Path:
    kws_dir = models_dir / "kws" / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
    kws_dir.mkdir(parents=True, exist_ok=True)
    for fn in (
        "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    ):
        (kws_dir / fn).write_bytes(b"stub")
    (kws_dir / "tokens.txt").write_text(
        "<blk> 0\n<sos/eos> 1\n<unk> 2\nS 3\nM 19\nR 24\nP 26\nI 31\nRI 58\n\u2581P 76\nIS 187\n",
        encoding="utf-8",
    )
    return kws_dir


def _seed_asr_tts_files(models_dir: pathlib.Path) -> None:
    asr_dir = models_dir / "asr" / "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17"
    asr_dir.mkdir(parents=True, exist_ok=True)
    for fn in ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt"):
        (asr_dir / fn).write_bytes(b"stub")
    tts_dir = models_dir / "tts" / "vits-piper-en_US-kristin-medium"
    (tts_dir / "espeak-ng-data").mkdir(parents=True, exist_ok=True)
    (tts_dir / "en_US-kristin-medium.onnx").write_bytes(b"stub")
    (tts_dir / "tokens.txt").write_bytes(b"stub")


def _make_wav(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class PrismWakeWordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = voice_service.WakeWordService()

    def tearDown(self) -> None:
        self.svc.stop()

    def test_wake_word_disabled_by_default_and_missing_model_errors(self) -> None:
        st = self.svc.get_status()
        self.assertFalse(st["active"])
        self.assertEqual(st["state"], "stopped")
        self.assertFalse(st["save_recordings"])

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(voice_service.VoiceModelMissingError):
                self.svc.init_detector_only(custom_dir=tmp)
            err_st = self.svc.get_status()
            self.assertEqual(err_st["state"], "error")
            self.assertEqual(err_st["error_code"], "missing_kws_model")

    def test_bpe_encoding_for_prism_and_invalid_phrase(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kws_dir = _seed_kws_files(pathlib.Path(tmp))
            lines = voice_service.build_keywords_lines("Prism", kws_dir / "tokens.txt")
            self.assertTrue(any("\u2581P RI S M @Prism" in ln for ln in lines))
            self.assertTrue(any("\u2581P R I S M @Prism" in ln for ln in lines))
            with self.assertRaises(voice_service.VoiceError):
                voice_service.encode_wake_phrase_bpe("ZXQ", kws_dir / "tokens.txt")

    def test_prism_detection_cooldown_suppression_false_positives_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _seed_kws_files(pathlib.Path(tmp))

            class FakeStream:
                def __init__(self) -> None:
                    self.chunks: list[np.ndarray] = []

                def accept_waveform(self, sr: int, arr) -> None:
                    self.chunks.append(np.asarray(arr, dtype=np.float32))

                def input_finished(self) -> None:
                    return

            class FakeSpotter:
                def __init__(self, **kw) -> None:
                    self.pending = False
                    self.result = ""

                def create_stream(self):
                    return FakeStream()

                def is_ready(self, stream) -> bool:
                    if not stream.chunks:
                        return False
                    peak = float(np.max(np.abs(stream.chunks[-1])))
                    # Trigger only on strong positive test signal (>= 0.45), ignore low-level speech/noise
                    self.result = "Prism" if peak >= 0.45 else ""
                    stream.chunks.clear()
                    return True

                def decode_stream(self, stream) -> None:
                    return

                def get_result(self, stream) -> str:
                    res = self.result
                    self.result = ""
                    return res

                def reset_stream(self, stream) -> None:
                    self.result = ""

            fake_sherpa = SimpleNamespace(__version__="2.0.4", KeywordSpotter=FakeSpotter)
            with patch.object(voice_service, "_import_sherpa_onnx", return_value=fake_sherpa):
                st = self.svc.init_detector_only(phrase="Prism", sensitivity=0.6, custom_dir=tmp)
                self.assertTrue(st["active"])
                self.assertEqual(st["state"], "listening")

                # 1. Pure silence is gated out cleanly (0 ONNX decodes)
                silence = np.zeros(1600, dtype=np.float32)
                self.assertIsNone(self.svc.feed_pcm_chunk(silence, 16000))
                self.assertGreaterEqual(self.svc.get_status()["frames_gated"], 1)

                # 2. Unrelated speech (low/mid amplitude 0.2) -> no false positive
                other_speech = np.full(1600, 0.2, dtype=np.float32)
                self.assertIsNone(self.svc.feed_pcm_chunk(other_speech, 16000))

                # 3. "Prism" spoken -> triggers wake word once
                wake_audio = np.full(1600, 0.6, dtype=np.float32)
                hit = self.svc.feed_pcm_chunk(wake_audio, 16000)
                self.assertEqual(hit, "Prism")
                self.assertEqual(self.svc.get_status()["wake_count"], 1)

                # 4. Immediate repeat within cooldown window -> suppressed
                self.assertIsNone(self.svc.feed_pcm_chunk(wake_audio, 16000))
                self.assertEqual(self.svc.get_status()["wake_count"], 1)

                # 5. Suppression while active assistant session is open
                self.svc._last_wake_ts = 0.0
                self.svc.set_suppressed(True)
                self.assertEqual(self.svc.get_status()["state"], "suppressed")
                self.assertIsNone(self.svc.feed_pcm_chunk(wake_audio, 16000))

                # 6. Stopping listener clears KWS model & stops state
                stopped = self.svc.stop()
                self.assertFalse(stopped["active"])
                self.assertEqual(stopped["state"], "stopped")
                self.assertIsNone(self.svc._kws)

    def test_microphone_permission_and_unavailable_error_mapping(self) -> None:
        self.assertEqual(
            voice_service._classify_audio_capture_error("Permission denied by PulseAudio")[0],
            "permission_denied",
        )
        self.assertEqual(
            voice_service._classify_audio_capture_error("0 devices: no microphone found")[0],
            "no_microphone",
        )
        self.assertEqual(
            voice_service._classify_audio_capture_error("Connection failure: Connection refused")[0],
            "audio_daemon_unavailable",
        )


class PrismRoutingAndEndToEndTests(unittest.TestCase):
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

    def test_conservative_routing_matrix(self) -> None:
        simple_queries = [
            "hi",
            "hello",
            "hello prism",
            "tell me a joke",
            "write a haiku about rain",
            "what is python used for?",
            "What is machine learning?",
            "Explain recursion.",
            "What does HTTP mean?",
            "Convert 25 Celsius to Fahrenheit.",
            "Summarize this short piece of text.",
            "What is the difference between an array and a linked list?",
        ]
        for q in simple_queries:
            dec = self.app_mod._evaluate_typed_decision(q, worker_mode="auto", requested_max_agents=4)
            route = voice_service.classify_prism_voice_route(q, dec)
            self.assertEqual(route["route"], "floating_answer", msg=f"Failed for {q!r}: {dec} / {route}")

        complex_tasks = [
            "Research the latest developments in Rust.",
            "Build a complete React application.",
            "Analyse this dataset.",
            "Search the internet and compare these products.",
            "Create a multi-step execution plan.",
            "Run these tools and organise the results.",
            "Delegate this task to multiple agents.",
            "handle this",
            "help",
        ]
        for q in complex_tasks:
            dec = self.app_mod._evaluate_typed_decision(q, worker_mode="auto", requested_max_agents=4)
            route = voice_service.classify_prism_voice_route(q, dec)
            self.assertEqual(route["route"], "agent_swarm", msg=f"Failed for {q!r}: {dec} / {route}")

    def test_prism_turn_simple_stays_floating_and_complex_creates_single_agent(self) -> None:
        # Local mock Ollama server so provider selection & local privacy are exercised without network
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                if self.path == "/api/show":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"capabilities": ["completion"]}).encode("utf-8"))
                    return
                if self.path == "/api/chat":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    self.wfile.write(
                        json.dumps({
                            "model": body.get("model"),
                            "message": {"role": "assistant", "content": "HTTP stands for Hypertext Transfer Protocol."},
                            "done": True,
                        }).encode("utf-8") + b"\n"
                    )
                    return
                self.send_response(404)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        ollama_url = f"http://127.0.0.1:{server.server_port}"

        try:
            with patch.object(
                self.app_mod,
                "_start_agent_task",
                side_effect=lambda _id, coro: coro.close(),
            ):
                with TestClient(self.app_mod.app) as client:
                    before_count = len(self.app_mod._agents)

                    # 1. Simple query -> answered directly in floating Prism via Ollama
                    res_simple = client.post(
                        "/api/voice/prism-turn",
                        json={
                            "transcript": "What does HTTP mean?",
                            "model": "llama3.2:latest",
                            "provider": "ollama",
                            "ollama_base_url": ollama_url,
                        },
                    )
                    self.assertEqual(res_simple.status_code, 200)
                    data_simple = res_simple.json()
                    self.assertEqual(data_simple["route"], "floating_answer")
                    self.assertTrue(data_simple["local"])
                    self.assertEqual(data_simple["provider"], "ollama")
                    self.assertIn("Hypertext Transfer Protocol", data_simple["reply"])
                    self.assertEqual(len(self.app_mod._agents), before_count)

                    # 2. Complex task -> creates exactly ONE agent preserving provider/model & HITL
                    res_complex = client.post(
                        "/api/voice/prism-turn",
                        json={
                            "transcript": "Build a complete React application.",
                            "model": "gpt-4o",
                            "provider": "openai",
                            "human_in_loop": True,
                            "chat_history": [{"role": "user", "content": "Prior context"}],
                        },
                    )
                    self.assertEqual(res_complex.status_code, 200)
                    data_complex = res_complex.json()
                    self.assertEqual(data_complex["route"], "agent_swarm")
                    self.assertEqual(len(self.app_mod._agents), before_count + 1)
                    created = self.app_mod._agents[data_complex["agent_id"]]
                    self.assertEqual(created["objective"], "Build a complete React application.")
                    self.assertEqual(created["provider"], "openai")
                    self.assertEqual(created["model"], "gpt-4o")
                    self.assertTrue(created["human_in_loop"])

                    # 3. Unload voice models endpoint succeeds cleanly
                    res_unload = client.post("/api/voice/unload", json={"kind": "all"})
                    self.assertEqual(res_unload.status_code, 200)
                    self.assertTrue(res_unload.json()["ok"])
        finally:
            server.shutdown()
            server.server_close()

    @staticmethod
    async def _noop_coro():
        return None


if __name__ == "__main__":
    unittest.main()
