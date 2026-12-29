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

    def test_video_prompt_routing_and_query_optimization(self):
        import langgraph_swarm
        import voice_service
        from browser_agent import optimize_search_query
        from decision_engine import get_decision_engine
        from media_tools import extract_best_media_url, is_media_request_objective

        prompt = "search and open a video explaining what is AI"
        self.assertTrue(is_media_request_objective(prompt))
        self.assertTrue(langgraph_swarm._needs_tools(prompt))
        self.assertFalse(is_media_request_objective("summarize the quarterly PDF financial report"))

        engine = get_decision_engine()
        dec = engine.decide(prompt, requested_max_agents=4)
        self.assertEqual(dec.task_category, "tool_operation")
        self.assertTrue(dec.needs_tools)
        self.assertTrue(dec.needs_browser)
        self.assertFalse(dec.requires_parallelization)
        self.assertEqual(dec.recommended_workers, 1)

        route = voice_service.classify_prism_voice_route(prompt, dec.model_dump())
        self.assertEqual(route["route"], "agent_swarm")

        cleaned_q = optimize_search_query(prompt)
        self.assertNotIn("search and open", cleaned_q.lower())
        self.assertIn("ai", cleaned_q.lower())

        # extract_best_media_url ignores bare search pages and picks playable/watch URLs
        mixed_text = (
            "Visited https://www.bing.com/search?q=ai and https://www.youtube.com/ "
            "then found https://www.youtube.com/watch?v=kWmX3pd1f10 explaining AI."
        )
        self.assertEqual(
            extract_best_media_url(mixed_text),
            "https://www.youtube.com/watch?v=kWmX3pd1f10",
        )

    def test_http_upgrade_and_external_vs_in_app_classification(self):
        from media_tools import classify_media_source

        yt_http = classify_media_source("http://youtube.com/watch?v=kWmX3pd1f10")
        self.assertEqual(yt_http["mode"], "external_browser")
        self.assertEqual(yt_http["external_url"], "https://youtube.com/watch?v=kWmX3pd1f10")

        dm = classify_media_source("https://www.dailymotion.com/video/x8abcde")
        self.assertEqual(dm["mode"], "external_browser")

        arc = classify_media_source("http://archive.org/embed/SampleVideo")
        self.assertEqual(arc["mode"], "in_app")
        self.assertEqual(arc["media_type"], "embed")
        self.assertEqual(arc["stream_url"], "https://archive.org/embed/SampleVideo")

        mp4 = classify_media_source("https://cdn.example.org/explainer/what-is-ai.mp4")
        self.assertEqual(mp4["mode"], "in_app")
        self.assertEqual(mp4["media_type"], "video")

    def test_video_search_adapter_and_youtube_html_parsing(self):
        from unittest.mock import MagicMock, patch
        import httpx
        from search_adapter import SearchRequest, _run_http_discovery_fallback, resolve_engine_for_request

        req = SearchRequest(query="what is AI", search_type="videos", result_limit=4)
        self.assertEqual(resolve_engine_for_request(req), "youtube")
        # Legacy google_videos maps cleanly to youtube without touching Google Search
        legacy_req = SearchRequest(query="what is AI", engine="google_videos", search_type="videos", result_limit=4)
        self.assertEqual(resolve_engine_for_request(legacy_req), "youtube")

        sample_yt_html = (
            '<html><body><script>var ytInitialData = {"videoRenderer":{"videoId":"aircAruvnKk",'
            '"title":{"runs":[{"text":"But what is a neural network?"}]},"ownerText":{"runs":[{"text":"3Blue1Brown"}]},'
            '"lengthText":{"simpleText":"19:13"}}};</script></body></html>'
        )
        fake_resp = httpx.Response(200, text=sample_yt_html, request=httpx.Request("GET", "https://www.youtube.com/results?search_query=what+is+AI"))

        with patch("search_adapter.httpx.get", new=MagicMock(return_value=fake_resp)):
            resp = _run_http_discovery_fallback(req, "what is AI", "en", "US")

        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertGreaterEqual(len(resp.organic_results), 1)
        self.assertEqual(resp.organic_results[0].link, "https://www.youtube.com/watch?v=aircAruvnKk")
        self.assertIn("neural network", resp.organic_results[0].title.lower())

    def test_play_media_topic_resolution_and_post_run_safety_net(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from media_tools import list_media_events

        # 1. play_media with a plain topic query resolves via video search instead of failing FileNotFoundError
        fake_resp = SimpleNamespace(
            organic_results=[
                SimpleNamespace(
                    title="What is AI? Explained Simply",
                    link="https://www.youtube.com/watch?v=kWmX3pd1f10",
                    snippet="Intro to AI",
                )
            ]
        )
        mock_search = MagicMock(return_value=fake_resp)
        with patch.object(self.mod, "execute_structured_search", mock_search):
            raw = self.mod._dispatch_tool(
                {"tool": "play_media", "arguments": {"source": "what is AI"}},
                agent_id=None,
                worker="Agent-A",
            )

        parsed = json.loads(raw)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["mode"], "external_browser")
        self.assertEqual(parsed["url"], "https://www.youtube.com/watch?v=kWmX3pd1f10")

        # 2. Verify queued media event reflects external_browser open_external for YouTube
        recent = list_media_events(after_seq=0).get("events") or []
        self.assertTrue(
            any(
                e.get("action") == "open_external"
                and e.get("external_url") == "https://www.youtube.com/watch?v=kWmX3pd1f10"
                for e in recent
            )
        )

        # 3. Verify _resolve_video_search_url works identically when used by completion safety net
        with patch.object(self.mod, "execute_structured_search", mock_search):
            url, title = self.mod._resolve_video_search_url("what is AI", run_id="test-run", worker="Agent-A")
        self.assertEqual(url, "https://www.youtube.com/watch?v=kWmX3pd1f10")
        self.assertEqual(title, "What is AI? Explained Simply")


if __name__ == "__main__":
    unittest.main()
