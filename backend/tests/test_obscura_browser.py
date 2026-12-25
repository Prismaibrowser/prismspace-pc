import http.server
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import browser_agent  # noqa: E402


class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/second"):
            body = (
                "<!doctype html><html><head><title>Second Page</title></head>"
                "<body style='background:#f4f4f5'><h1>Second Fixture</h1>"
                "<p id='second-text'>Isolated Tab Content</p></body></html>"
            ).encode("utf-8")
        elif self.path.startswith("/dynamic"):
            body = (
                "<!doctype html><html><head><title>Dynamic Page</title></head>"
                "<body style='background:#ffffff;color:#111;padding:24px'>"
                "<h1>Dynamic Fixture</h1>"
                "<div id='clock-box' style='width:320px;height:120px;background:#e2e8f0;font-size:28px;padding:16px'>Initial</div>"
                "<script>"
                "let tick = 0;"
                "setInterval(() => {"
                "  tick += 1;"
                "  const box = document.getElementById('clock-box');"
                "  box.textContent = 'Frame Tick ' + tick;"
                "  box.style.background = tick % 2 === 0 ? '#bbf7d0' : '#bfdbfe';"
                "}, 120);"
                "</script></body></html>"
            ).encode("utf-8")
        else:
            body = (
                "<!doctype html><html><head><title>PrismSpace Fixture</title></head>"
                "<body style='background:#ffffff;color:#111;padding:24px'>"
                "<h1>Obscura Fixture</h1>"
                "<button id='action-btn' onclick=\"document.getElementById('status').textContent='Button Activated'\">Trigger</button>"
                "<div id='status'>Waiting</div>"
                "<form onsubmit=\"event.preventDefault(); document.getElementById('submitted').textContent = document.getElementById('name-input').value;\">"
                "  <input id='name-input' name='q' type='text' />"
                "  <div id='submitted'></div>"
                "</form>"
                "<p><a id='next-link' href='/second'>Go Second</a></p>"
                "<div style='height:1400px'>Scroll Spacer</div>"
                "</body></html>"
            ).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: A002
        return


class ObscuraBrowserIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_private = os.environ.get("PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK")
        os.environ["PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK"] = "1"

        cls._tmp = tempfile.TemporaryDirectory()
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])

        cls._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        cls._port = cls._server.server_address[1]
        cls._server_thread = threading.Thread(
            target=cls._server.serve_forever, daemon=True
        )
        cls._server_thread.start()

        spec = importlib.util.spec_from_file_location(
            "prismspace_obscura_api_test", BACKEND_DIR / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls._api_mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls._api_mod
        spec.loader.exec_module(cls._api_mod)
        cls._client = TestClient(cls._api_mod.app)

    @classmethod
    def tearDownClass(cls):
        browser_agent.shutdown_browser_engine()
        cls._server.shutdown()
        cls._server.server_close()
        if cls._prev_private is None:
            os.environ.pop("PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK", None)
        else:
            os.environ["PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK"] = cls._prev_private
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir
        cls._tmp.cleanup()

    def test_missing_obscura_binary_fails_without_chromium_fallback(self):
        missing = str(Path(self._tmp.name) / "nonexistent-obscura")
        with patch.dict(
            os.environ,
            {"PRISM_OBSCURA_BIN": missing, "PRISM_RESOURCE_DIR": self._tmp.name},
            clear=False,
        ), patch("browser_agent.shutil.which", return_value=None), patch.object(
            Path, "is_file", return_value=False
        ):
            with self.assertRaises(RuntimeError) as ctx:
                browser_agent.get_obscura_binary_path()
            self.assertIn("Obscura browser binary was not found", str(ctx.exception))

    def test_obscura_tools_tab_isolation_live_screencast_and_sse_cleanup(self):
        run_id = "test-obscura-run"
        base_url = f"http://127.0.0.1:{self._port}"
        self._api_mod._agents[run_id] = {
            "id": run_id,
            "objective": "Verify Obscura automation and live UI streaming",
            "model": "test",
            "provider": "nvidia",
            "max_agents": 2,
            "human_in_loop": False,
            "status": "running",
            "created_at": "2026-12-25T00:00:00",
            "updated_at": "2026-12-25T00:00:00",
            "result": None,
            "approved": None,
            "resumable": False,
        }
        browser_agent.init_browser_session(run_id, max_agents=2, tab_mode="separate_tabs")

        try:
            # 1. Navigate Agent-A & verify DOM + screenshot
            nav_res = browser_agent.execute_browser_tool(
                "browser_navigate",
                {"url": f"{base_url}/"},
                run_id=run_id,
                worker="Agent-A",
            )
            self.assertIn("PrismSpace Fixture", nav_res)

            # 2. Click interaction
            click_res = browser_agent.execute_browser_tool(
                "browser_click",
                {"selector": "#action-btn"},
                run_id=run_id,
                worker="Agent-A",
            )
            self.assertIn("clicked #action-btn", click_res)

            # 3. Type & submit interaction
            type_res = browser_agent.execute_browser_tool(
                "browser_type",
                {"selector": "#name-input", "text": "ObscuraAgent", "submit": True},
                run_id=run_id,
                worker="Agent-A",
            )
            self.assertIn("ObscuraAgent", type_res)

            # 4. Scroll & extract DOM text/links
            scroll_res = browser_agent.execute_browser_tool(
                "browser_scroll",
                {"direction": "down", "amount": 320},
                run_id=run_id,
                worker="Agent-A",
            )
            self.assertIn("scrolled down", scroll_res)

            extract_res = browser_agent.execute_browser_tool(
                "browser_extract",
                {"include_links": True},
                run_id=run_id,
                worker="Agent-A",
            )
            self.assertIn("Button Activated", extract_res)
            self.assertIn("ObscuraAgent", extract_res)
            self.assertIn("/second", extract_res)

            # 5. Isolate second worker tab on Agent-B
            nav_b = browser_agent.execute_browser_tool(
                "browser_navigate",
                {"url": f"{base_url}/second"},
                run_id=run_id,
                worker="Agent-B",
            )
            self.assertIn("Second Page", nav_b)
            extract_b = browser_agent.execute_browser_tool(
                "browser_extract",
                {"selector": "#second-text"},
                run_id=run_id,
                worker="Agent-B",
            )
            self.assertIn("Isolated Tab Content", extract_b)

            # 6. Dynamic page: verify CDP screencast frames update asynchronously between tool calls
            browser_agent.execute_browser_tool(
                "browser_navigate",
                {"url": f"{base_url}/dynamic"},
                run_id=run_id,
                worker="Agent-A",
            )
            state_before = browser_agent.get_browser_state(run_id)
            seq_before = int(state_before["frame_seq"])
            self.assertEqual(state_before["engine"], "obscura")
            self.assertEqual(state_before["stream_mode"], "cdp_screencast")
            self.assertTrue(state_before["screencast_active"])

            # Wait briefly with NO browser tool calls while setInterval repaints the page
            deadline = time.monotonic() + 2.5
            seq_after = seq_before
            while time.monotonic() < deadline:
                state_now = browser_agent.get_browser_state(run_id)
                seq_after = int(state_now["frame_seq"])
                if seq_after > seq_before:
                    break
                time.sleep(0.05)
            self.assertGreater(
                seq_after,
                seq_before,
                "Expected CDP screencast frames to advance asynchronously between tool calls",
            )

            # 7. Explicit screenshot tool & existing UI JSON endpoint
            shot_res = browser_agent.execute_browser_tool(
                "browser_screenshot",
                {"full_page": False},
                run_id=run_id,
                worker="Agent-A",
            )
            self.assertIn("Captured live screenshot", shot_res)

            api_snap = self._client.get(f"/api/agents/{run_id}/browser")
            self.assertEqual(api_snap.status_code, 200)
            snap_json = api_snap.json()
            self.assertTrue(snap_json["browser_used"])
            self.assertEqual(snap_json["engine"], "obscura")
            self.assertTrue(
                str(snap_json["workers"]["Agent-A"]["screenshot"]).startswith(
                    "data:image/jpeg;base64,"
                )
            )
            self.assertTrue(
                str(snap_json["workers"]["Agent-B"]["screenshot"]).startswith(
                    "data:image/jpeg;base64,"
                )
            )
            self.assertGreaterEqual(len(snap_json["events"]), 5)

            # 8. Verify SSE stream emits live state and ends cleanly when run finishes
            self._api_mod._agents[run_id]["status"] = "completed"
            browser_agent.mark_browser_run_finished(run_id)
            stream_payloads = []
            with self._client.stream("GET", f"/api/agents/{run_id}/browser/stream") as resp:
                self.assertEqual(resp.status_code, 200)
                for raw_line in resp.iter_lines():
                    if raw_line.startswith("data:"):
                        stream_payloads.append(json.loads(raw_line[5:].strip()))
            self.assertTrue(any(p.get("type") == "state" for p in stream_payloads))
            self.assertTrue(any(p.get("done") is True for p in stream_payloads))

            # 9. Verify contexts and Obscura process shut down cleanly
            close_res = browser_agent.execute_browser_tool(
                "browser_close", {}, run_id=run_id, worker="Agent-A"
            )
            self.assertIn("Closed", close_res)
            browser_agent.shutdown_browser_engine()
            self.assertIsNone(browser_agent._OBSCURA_THREAD._obscura_proc)
        finally:
            browser_agent.delete_browser_session(run_id)
            self._api_mod._agents.pop(run_id, None)


if __name__ == "__main__":
    unittest.main()
