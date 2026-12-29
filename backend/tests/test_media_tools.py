# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0

import importlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import media_tools
import model_inference
import voice_service


class MediaPlaybackToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._cls_tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._cls_tmp.name
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        spec = importlib.util.spec_from_file_location(
            "prismspace_media_test_app",
            BACKEND_DIR / "muliti-agent.py",
        )
        assert spec and spec.loader
        cls.mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.mod
        spec.loader.exec_module(cls.mod)

    @classmethod
    def tearDownClass(cls):
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir
        cls._cls_tmp.cleanup()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.wav_path = Path(self._tmp.name) / "sample_music.wav"
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x01\x00" * 1600)
        self.wav_bytes = buf.getvalue()
        self.wav_path.write_bytes(self.wav_bytes)

    def tearDown(self):
        self._tmp.cleanup()

    def test_youtube_and_drm_urls_route_to_external_browser(self):
        for url in (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ",
            "https://music.youtube.com/watch?v=abc123",
            "https://open.spotify.com/track/3n3Ppam7vgaVa1iaRUc9Lp",
            "https://www.netflix.com/watch/80057281",
            "https://www.twitch.tv/monstercat",
        ):
            res = media_tools.classify_media_source(url)
            self.assertEqual(res["mode"], "external_browser", msg=url)
            self.assertEqual(res["action"], "open_external", msg=url)
            self.assertEqual(res["external_url"], url)

    def test_direct_media_and_local_files_route_to_in_app_player(self):
        mp3_res = media_tools.classify_media_source("https://cdn.example.com/audio/track.mp3")
        self.assertEqual(mp3_res["mode"], "in_app")
        self.assertEqual(mp3_res["media_type"], "audio")

        mp4_res = media_tools.classify_media_source("https://cdn.example.com/video/clip.mp4")
        self.assertEqual(mp4_res["mode"], "in_app")
        self.assertEqual(mp4_res["media_type"], "video")

        local_res = media_tools.classify_media_source(str(self.wav_path))
        self.assertEqual(local_res["mode"], "in_app")
        self.assertEqual(local_res["media_type"], "audio")
        self.assertIn("/api/agent-swarm/media/stream?ticket=", local_res["stream_url"])

        # Can also force external browser on any playable URL
        forced = media_tools.classify_media_source(
            "https://cdn.example.com/video/clip.mp4",
            open_externally=True,
        )
        self.assertEqual(forced["mode"], "external_browser")

    def test_local_media_rejects_non_media_extensions(self):
        secret_file = Path(self._tmp.name) / ".env"
        secret_file.write_text("SECRET=123", encoding="utf-8")
        with self.assertRaises(ValueError):
            media_tools.classify_media_source(str(secret_file))

    def test_decision_and_voice_routing_treat_media_requests_as_single_worker_tool_task(self):
        dec = model_inference.evaluate_typed_decision(
            "play chill lofi music on youtube",
            worker_mode="auto",
        )
        self.assertTrue(dec["needs_tools"])
        self.assertEqual(dec["recommended_workers"], 1)

        route = voice_service.classify_prism_voice_route("play chill lofi music on youtube", dec)
        self.assertEqual(route["route"], "agent_swarm")

    def test_fastapi_media_endpoints_range_streaming_and_ticket_security(self):
        os.environ["HIVE_DESKTOP_TOKEN"] = "media-test-token"
        try:
            client = TestClient(self.mod.app)
            auth = {"Authorization": "Bearer media-test-token"}

            # 1. Open local WAV file -> returns stream ticket + enqueues event
            open_res = client.post(
                "/api/media/open",
                headers=auth,
                json={"source": str(self.wav_path), "title": "Test Tone"},
            )
            self.assertEqual(open_res.status_code, 200)
            ev = open_res.json()["event"]
            self.assertEqual(ev["action"], "play")
            self.assertEqual(ev["media_type"], "audio")
            ticket = ev["ticket"]

            # 2. Range streaming (206) works without Authorization header because ticket is valid
            range_res = client.get(
                f"/api/media/stream?ticket={ticket}",
                headers={"Range": "bytes=0-127"},
            )
            self.assertEqual(range_res.status_code, 206)
            self.assertEqual(len(range_res.content), 128)
            self.assertTrue(range_res.headers.get("content-range", "").startswith("bytes 0-127/"))

            # 3. Invalid ticket stays blocked cleanly (401/404)
            bad_res = client.get("/api/media/stream?ticket=nonexistent_ticket_123")
            self.assertIn(bad_res.status_code, (401, 404))

            # 4. Events endpoint lists the queued play event cleanly
            events_res = client.get(f"/api/media/events?after_seq={int(ev['seq']) - 1}", headers=auth)
            self.assertEqual(events_res.status_code, 200)
            events = events_res.json()["events"]
            self.assertTrue(any(item.get("ticket") == ticket for item in events))

            # 5. Control dispatch (in_app target doesn't require playerctl binary on headless CI)
            ctrl_res = client.post(
                "/api/media/control",
                headers=auth,
                json={"command": "pause", "target": "in_app"},
            )
            self.assertEqual(ctrl_res.status_code, 200)
            self.assertEqual(ctrl_res.json()["command"], "pause")
        finally:
            os.environ.pop("HIVE_DESKTOP_TOKEN", None)


if __name__ == "__main__":
    unittest.main()
