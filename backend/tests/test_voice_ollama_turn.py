# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""End-to-end turn test: mic WAV -> sherpa-onnx ASR -> local Ollama -> sherpa-onnx TTS."""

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
    spec = importlib.util.spec_from_file_location("muliti_agent_voice_ollama", BACKEND_DIR / "muliti-agent.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_wav(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class VoiceOllamaTurnIntegrationTests(unittest.TestCase):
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

    def test_turn_based_voice_routes_strictly_through_local_ollama_and_speaks_reply(self) -> None:
        received_prompts: list[str] = []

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
                    self.wfile.write(json.dumps({"capabilities": ["completion", "tools"]}).encode("utf-8"))
                    return
                if self.path == "/api/chat":
                    for msg in body.get("messages") or []:
                        if msg.get("role") == "user":
                            received_prompts.append(msg.get("content", ""))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    chunk = json.dumps({
                        "model": body.get("model"),
                        "message": {"role": "assistant", "content": "All tests pass offline via Ollama."},
                        "done": True,
                    }).encode("utf-8") + b"\n"
                    self.wfile.write(chunk)
                    return
                self.send_response(404)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        ollama_url = f"http://127.0.0.1:{server.server_port}"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            asr_dir = tmp_path / "asr" / "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17"
            asr_dir.mkdir(parents=True)
            for fn in ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt"):
                (asr_dir / fn).write_bytes(b"stub")
            tts_dir = tmp_path / "tts" / "vits-piper-en_US-kristin-medium"
            (tts_dir / "espeak-ng-data").mkdir(parents=True)
            (tts_dir / "en_US-kristin-medium.onnx").write_bytes(b"stub")
            (tts_dir / "tokens.txt").write_bytes(b"stub")

            class FakeStream:
                def accept_waveform(self, sr, samples):
                    return

                def input_finished(self):
                    return

            class FakeRecognizer:
                def create_stream(self):
                    return FakeStream()

                def is_ready(self, s):
                    return False

                def decode_stream(self, s):
                    return

                def get_result_all(self, s):
                    return SimpleNamespace(text="summarize our offline status")

            class FakeTts:
                def __init__(self, cfg):
                    self.cfg = cfg

                def generate(self, text: str, sid: int = 0, speed: float = 1.0):
                    return SimpleNamespace(samples=np.full(1600, 0.2, dtype=np.float32), sample_rate=22050)

            fake_sherpa = SimpleNamespace(
                __version__="2.0.4",
                OnlineRecognizer=SimpleNamespace(from_transducer=lambda **kw: FakeRecognizer()),
                OfflineRecognizer=SimpleNamespace(from_whisper=lambda **kw: FakeRecognizer()),
                OfflineTts=FakeTts,
                OfflineTtsConfig=lambda **kw: SimpleNamespace(validate=lambda: True, **kw),
                OfflineTtsModelConfig=lambda **kw: SimpleNamespace(**kw),
                OfflineTtsVitsModelConfig=lambda **kw: SimpleNamespace(**kw),
            )

            try:
                with patch.dict(os.environ, {"PRISM_VOICE_MODELS_DIR": tmp}), \
                     patch.object(voice_service, "_import_sherpa_onnx", return_value=fake_sherpa), \
                     patch.object(self.app_mod, "_call_nvidia", side_effect=AssertionError("Cloud provider used!")), \
                     patch.object(self.app_mod, "_call_openai", side_effect=AssertionError("Cloud provider used!")):
                    with TestClient(self.app_mod.app) as client:
                        # 1. Local STT
                        mic_wav = _make_wav(np.full(3200, 0.1, dtype=np.float32))
                        asr_res = client.post(
                            "/api/voice/transcribe",
                            content=mic_wav,
                            headers={"Content-Type": "audio/wav"},
                        )
                        self.assertEqual(asr_res.status_code, 200)
                        transcript = asr_res.json()["text"]
                        self.assertEqual(transcript, "summarize our offline status")

                        # 2. Agent execution through local Ollama (no API key)
                        import asyncio

                        reply = asyncio.run(
                            self.app_mod._call_llm_provider(
                                "ollama",
                                "llama3.2:latest",
                                transcript,
                                [],
                                api_key=None,
                                base_url=ollama_url,
                            )
                        )
                        self.assertEqual(reply, "All tests pass offline via Ollama.")
                        self.assertEqual(received_prompts, ["summarize our offline status"])

                        # 3. Local TTS
                        tts_res = client.post("/api/voice/synthesize", json={"text": reply, "voice": "kristin"})
                        self.assertEqual(tts_res.status_code, 200)
                        self.assertEqual(tts_res.headers["content-type"], "audio/wav")
                        with wave.open(io.BytesIO(tts_res.content), "rb") as wf:
                            self.assertGreater(wf.getnframes(), 0)
            finally:
                voice_service._recognizer_cache.clear()
                voice_service._tts_cache.clear()
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
