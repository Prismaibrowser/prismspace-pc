# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Deterministic tests for sherpa-onnx voice runtime, model handling, synthesis, and zero recording persistence."""

from __future__ import annotations

import importlib
import importlib.util
import io
import os
import pathlib
import sys
import tarfile
import tempfile
import unittest
import wave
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
    spec = importlib.util.spec_from_file_location("muliti_agent_voice_test", BACKEND_DIR / "muliti-agent.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_pcm16_wav(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _seed_fake_voice_models(models_dir: pathlib.Path) -> None:
    asr_dir = models_dir / "asr" / "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17"
    asr_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("encoder-epoch-99-avg-1.onnx", "decoder-epoch-99-avg-1.onnx", "joiner-epoch-99-avg-1.onnx", "tokens.txt"):
        (asr_dir / fname).write_bytes(b"stub")

    tts_dir = models_dir / "tts" / "vits-piper-en_US-kristin-medium"
    (tts_dir / "espeak-ng-data").mkdir(parents=True, exist_ok=True)
    (tts_dir / "en_US-kristin-medium.onnx").write_bytes(b"stub")
    (tts_dir / "tokens.txt").write_bytes(b"stub")


class VoiceServiceTests(unittest.TestCase):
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

    def setUp(self) -> None:
        voice_service._recognizer_cache.clear()
        voice_service._tts_cache.clear()

    def test_status_reports_missing_models_licenses_and_privacy_without_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status = voice_service.get_voice_status(custom_dir=tmp)
            self.assertEqual(status["runtime"]["name"], "sherpa-onnx")
            self.assertEqual(status["interaction_mode"], "turn_based")
            self.assertTrue(all(not m["installed"] for m in status["asr_models"]))
            self.assertTrue(all(not v["installed"] for v in status["tts_voices"]))
            voice_ids = {v["id"]: v for v in status["tts_voices"]}
            self.assertIn("kristin", voice_ids)
            self.assertIn("joe", voice_ids)
            self.assertIn("amy", voice_ids)
            self.assertEqual(voice_ids["kristin"]["license"], "Public Domain")
            self.assertEqual(voice_ids["joe"]["license"], "CC0-1.0")
            self.assertIn("CC BY-NC-SA 4.0", status["excluded_voice_notice"])

    def test_missing_asr_and_tts_models_raise_explicit_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _make_pcm16_wav(np.zeros(1600, dtype=np.float32))
            with self.assertRaises(voice_service.VoiceModelMissingError):
                voice_service.transcribe_audio_bytes(wav, custom_dir=tmp)
            with self.assertRaises(voice_service.VoiceModelMissingError):
                voice_service.synthesize_speech_wav("Hello world", voice="kristin", custom_dir=tmp)

    def test_runtime_unavailable_raises_explicit_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _seed_fake_voice_models(pathlib.Path(tmp))
            wav = _make_pcm16_wav(np.zeros(1600, dtype=np.float32))
            with patch.object(
                voice_service,
                "_import_sherpa_onnx",
                side_effect=voice_service.VoiceRuntimeUnavailableError("sherpa-onnx missing"),
            ):
                with self.assertRaises(voice_service.VoiceRuntimeUnavailableError):
                    voice_service.transcribe_audio_bytes(wav, custom_dir=tmp)
                with self.assertRaises(voice_service.VoiceRuntimeUnavailableError):
                    voice_service.synthesize_speech_wav("Hello", voice="kristin", custom_dir=tmp)

    def test_safe_extract_blocks_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bad_tar = tmp_path / "bad.tar.bz2"
            with tarfile.open(bad_tar, "w:bz2") as tf:
                info = tarfile.TarInfo("../escape.txt")
                data = b"pwn"
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            with self.assertRaises(voice_service.VoiceError):
                voice_service._safe_extract_tar_bz2(bad_tar, tmp_path / "out")

    def test_transcription_and_synthesis_stay_in_memory_with_no_saved_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            _seed_fake_voice_models(tmp_path)
            before_files = sorted(str(p) for p in tmp_path.rglob("*"))

            class FakeStream:
                def __init__(self) -> None:
                    self.frames: list[int] = []

                def accept_waveform(self, sr: int, samples) -> None:
                    self.frames.append(len(samples))

                def input_finished(self) -> None:
                    return

            class FakeRecognizer:
                def create_stream(self):
                    return FakeStream()

                def is_ready(self, stream) -> bool:
                    return False

                def decode_stream(self, stream) -> None:
                    return

                def get_result_all(self, stream):
                    return SimpleNamespace(text="check local weather without cloud")

            class FakeTts:
                def __init__(self, config) -> None:
                    self.config = config

                def generate(self, text: str, sid: int = 0, speed: float = 1.0):
                    return SimpleNamespace(samples=np.full(2205, 0.25, dtype=np.float32), sample_rate=22050)

            fake_sherpa = SimpleNamespace(
                __version__="1.13.8",
                OnlineRecognizer=SimpleNamespace(from_transducer=lambda **kw: FakeRecognizer()),
                OfflineRecognizer=SimpleNamespace(from_whisper=lambda **kw: FakeRecognizer()),
                OfflineTts=FakeTts,
                OfflineTtsConfig=lambda **kw: SimpleNamespace(validate=lambda: True, **kw),
                OfflineTtsModelConfig=lambda **kw: SimpleNamespace(**kw),
                OfflineTtsVitsModelConfig=lambda **kw: SimpleNamespace(**kw),
            )

            wav_in = _make_pcm16_wav(np.sin(np.linspace(0, 20, 8000, dtype=np.float32)) * 0.2, sample_rate=44100)
            with patch.dict(os.environ, {"PRISM_VOICE_MODELS_DIR": tmp}), \
                 patch.object(voice_service, "_import_sherpa_onnx", return_value=fake_sherpa):
                with TestClient(self.app_mod.app) as client:
                    tr_res = client.post(
                        "/api/voice/transcribe",
                        content=wav_in,
                        headers={"Content-Type": "audio/wav"},
                    )
                    self.assertEqual(tr_res.status_code, 200)
                    tr_json = tr_res.json()
                    self.assertEqual(tr_json["text"], "check local weather without cloud")
                    self.assertTrue(tr_json["local"])
                    self.assertFalse(tr_json["requires_api_key"])

                    tts_res = client.post("/api/voice/synthesize", json={"text": "**Done!** Checked `main.py`.", "voice": "kristin"})
                    self.assertEqual(tts_res.status_code, 200)
                    self.assertEqual(tts_res.headers["content-type"], "audio/wav")
                    with wave.open(io.BytesIO(tts_res.content), "rb") as wf:
                        self.assertEqual(wf.getframerate(), 22050)
                        self.assertGreater(wf.getnframes(), 0)

                    test_res = client.post("/api/voice/test", json={"voice": "kristin", "language": "en"})
                    self.assertEqual(test_res.status_code, 200)
                    self.assertEqual(test_res.headers["content-type"], "audio/wav")

            after_files = sorted(str(p) for p in tmp_path.rglob("*"))
            # Confirm zero recordings, transcripts, or generated WAV files were written to disk
            self.assertEqual(before_files, after_files)

    def test_empty_tts_reports_sherpa_v2_phonemizer_removal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _seed_fake_voice_models(pathlib.Path(tmp))

            class EmptyTts:
                def __init__(self, config) -> None:
                    self.config = config

                def generate(self, text: str, sid: int = 0, speed: float = 1.0):
                    return SimpleNamespace(samples=[], sample_rate=22050)

            for version, expected_code in (("2.0.4", "tts_phonemizer_unavailable"), ("1.13.8", "tts_empty")):
                voice_service._tts_cache.clear()
                fake_sherpa = SimpleNamespace(
                    __version__=version,
                    OfflineTts=EmptyTts,
                    OfflineTtsConfig=lambda **kw: SimpleNamespace(validate=lambda: True, **kw),
                    OfflineTtsModelConfig=lambda **kw: SimpleNamespace(**kw),
                    OfflineTtsVitsModelConfig=lambda **kw: SimpleNamespace(**kw),
                )
                with patch.object(voice_service, "_import_sherpa_onnx", return_value=fake_sherpa):
                    with self.assertRaises(voice_service.VoiceError) as ctx:
                        voice_service.synthesize_speech_wav("Hello", voice="kristin", custom_dir=tmp)
                    self.assertEqual(ctx.exception.code, expected_code)

    def test_personaplex_status_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models_dir = pathlib.Path(tmp)
            st_missing = voice_service.check_personaplex_status(
                server_url="http://127.0.0.1:9",
                custom_dir=tmp,
            )
            self.assertEqual(st_missing["id"], "nvidia/personaplex-7b-v1")
            self.assertFalse(st_missing["installed"])
            self.assertFalse(st_missing["server_reachable"])

            pplex_dir = models_dir / "personaplex" / voice_service.PERSONAPLEX_MODEL_SPEC["folder_name"]
            pplex_dir.mkdir(parents=True, exist_ok=True)
            (pplex_dir / "config.json").write_text("{}", encoding="utf-8")
            (pplex_dir / "model.safetensors").write_bytes(b"weights")

            st_present = voice_service.check_personaplex_status(
                server_url="http://127.0.0.1:9",
                custom_dir=tmp,
            )
            self.assertTrue(st_present["installed"])
            self.assertTrue(voice_service.delete_voice_model("personaplex", "nvidia/personaplex-7b-v1", custom_dir=tmp))
            self.assertFalse(pplex_dir.exists())

    def test_turn_recorder_in_memory_wav_encoding_and_cancel(self) -> None:
        rec = voice_service.VoiceTurnRecorder()
        rec._capturing = True
        rec._append_pcm(np.full(1600, 0.25, dtype=np.float32))
        st = rec.get_status()
        self.assertTrue(st["capturing"])
        self.assertGreater(st["level"], 0.0)
        wav_bytes = rec.stop_wav_bytes()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnframes(), 1600)
        rec.cancel()
        self.assertFalse(rec.get_status()["capturing"])

    def test_native_playback_and_stop_endpoint(self) -> None:
        with patch.object(voice_service.shutil, "which", return_value=None):
            with self.assertRaises(voice_service.VoiceError) as ctx:
                voice_service.play_wav_native(_make_pcm16_wav(np.full(1600, 0.1, dtype=np.float32)))
            self.assertEqual(ctx.exception.code, "playback_failed")

        with TestClient(self.app_mod.app) as client:
            stop_res = client.post("/api/voice/stop-playback")
            self.assertEqual(stop_res.status_code, 200)
            self.assertTrue(stop_res.json()["ok"])


if __name__ == "__main__":
    unittest.main()
