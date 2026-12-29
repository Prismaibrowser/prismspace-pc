import http.server
import importlib
import importlib.util
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import browser_agent  # noqa: E402
import search_adapter  # noqa: E402


class _SerpFixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/google-serp"):
            body = (
                "<!doctype html><html><head><title>local LLM benchmarks - Google Search</title></head>"
                "<body><div id='search'><div id='rso'>"
                "<div class='g'><a href='https://example.org/paper-1'><h3>Open-Weight Coding Models 2026</h3></a>"
                "<cite>example.org/paper-1</cite>"
                "<div class='VwiC3b'>Comprehensive benchmark comparison of 2026 coding models.</div></div>"
                "<div class='g'><a href='https://example.net/bench'><h3>Inference Speed Telemetry</h3></a>"
                "<cite>example.net/bench</cite>"
                "<div class='VwiC3b'>Tokens per second across consumer GPUs.</div></div>"
                "</div></div>"
                "<div data-attrid='wa:/description'>Quantized 30B models sustain 85 tok/s on workstation GPUs.</div>"
                "<div data-attrid='title'>Local LLM Inference</div>"
                "<div class='related-question-pair'><span>Which open-weight model scores highest on HumanEval?</span></div>"
                "<a id='pnnext' href='/google-serp?page=2'>Next</a>"
                "</body></html>"
            ).encode("utf-8")
            code = 200
        elif self.path.startswith("/article"):
            body = (
                "<!doctype html><html><head>"
                "<title>2026 Coding Model Benchmarks</title>"
                '<meta name="author" content="Research Team">'
                '<meta property="og:site_name" content="EvalLab">'
                '<meta property="article:published_time" content="2026-11-10">'
                "</head><body><main>"
                "<h1>Benchmark Table</h1>"
                "<table><caption>Coding Benchmarks</caption>"
                "<tr><th>Model</th><th>HumanEval</th><th>TokPerSec</th></tr>"
                "<tr><td>Model-X</td><td>88.4%</td><td>92</td></tr>"
                "</table>"
                "</main></body></html>"
            ).encode("utf-8")
            code = 200
        else:
            body = b"Not Found"
            code = 404

        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: A002
        return


class ObscuraSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_private = os.environ.get("PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK")
        os.environ["PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK"] = "1"
        cls._tmp = tempfile.TemporaryDirectory()
        cls._prev_data = os.environ.get("PRISM_DATA_DIR")
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        for mod_name in ("langgraph_swarm", "search_adapter", "research_engine", "workspace_agent", "document_pipeline"):
            if mod_name in sys.modules:
                importlib.reload(sys.modules[mod_name])

        cls._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SerpFixtureHandler)
        cls._port = cls._server.server_address[1]
        cls._thread = threading.Thread(target=cls._server.serve_forever, daemon=True)
        cls._thread.start()

        spec = importlib.util.spec_from_file_location(
            "prismspace_search_api_test", BACKEND_DIR / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls._api = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls._api
        spec.loader.exec_module(cls._api)
        cls._client = TestClient(cls._api.app)

    @classmethod
    def tearDownClass(cls):
        browser_agent.shutdown_browser_engine()
        cls._server.shutdown()
        cls._server.server_close()
        if cls._prev_private is None:
            os.environ.pop("PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK", None)
        else:
            os.environ["PRISM_OBSCURA_ALLOW_PRIVATE_NETWORK"] = cls._prev_private
        if cls._prev_data is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data
        cls._tmp.cleanup()

    def test_google_is_default_and_urls_are_not_forced_to_bing(self):
        cfg = browser_agent.get_search_runtime_config()
        self.assertEqual(cfg["default_engine"], "google")

        default_url = browser_agent.build_search_engine_url("local llm inference")
        self.assertTrue(default_url.startswith("https://www.google.com/search?"))
        self.assertIn("q=local+llm+inference", default_url)

        in_url = browser_agent.build_search_engine_url("ai news", engine="google", region="in")
        self.assertTrue(in_url.startswith("https://www.google.co.in/search?"))

        scholar_url = browser_agent.build_search_engine_url("ORPO preference optimization", engine="google_scholar")
        self.assertTrue(scholar_url.startswith("https://scholar.google.com/scholar?"))

        # Preserve explicit engine URLs without forcing Bing
        self.assertEqual(
            browser_agent._normalize_url("https://www.google.com/search?q=test"),
            "https://www.google.com/search?q=test",
        )
        self.assertEqual(
            browser_agent._normalize_url("https://search.brave.com/search?q=test"),
            "https://search.brave.com/search?q=test",
        )
        # Bare non-URL text resolves to default Google search
        self.assertTrue(
            browser_agent._normalize_url("open weight models").startswith("https://www.google.com/search?")
        )

    def test_structured_serp_fallback_dedup_and_page_extraction(self):
        base = f"http://127.0.0.1:{self._port}"
        # Simulate primary Google returning empty and Brave returning real results
        def _fake_obscura_adapter(req, eng, lang, reg, **_kw):
            if eng == "google":
                return (
                    search_adapter.SearchResponse(
                        search_metadata={"status": "error", "request_id": "s1", "query": req.query, "engine": "google", "timestamp": "2026-12-29T00:00:00Z", "duration_ms": 12, "result_count": 0, "language": lang},
                        search_information={"query_displayed": req.query, "total_results": None, "results_state": "blocked"},
                        errors=["blocked_captcha"],
                    ),
                    {},
                )
            return (
                search_adapter.SearchResponse(
                    search_metadata={"status": "success", "request_id": "s2", "query": req.query, "engine": eng, "timestamp": "2026-12-29T00:00:00Z", "duration_ms": 20, "result_count": 2, "language": lang},
                    search_information={"query_displayed": req.query, "total_results": None, "results_state": "success"},
                    organic_results=[
                        search_adapter.SearchOrganicResult(
                            position=1,
                            title="Primary Paper",
                            link="https://arxiv.org/abs/2601.00001",
                            displayed_link="arxiv.org",
                            snippet="Actual snippet",
                            engine=eng,
                        ),
                        search_adapter.SearchOrganicResult(
                            position=2,
                            title="Duplicate Link",
                            link="https://arxiv.org/abs/2601.00001/",
                            displayed_link="arxiv.org",
                            snippet="Same link",
                            engine=eng,
                        ),
                    ],
                ),
                {},
            )

        with patch.object(search_adapter, "_run_obscura_adapter", side_effect=_fake_obscura_adapter):
            resp = search_adapter.execute_structured_search(
                search_adapter.SearchRequest(query="test fallback", bypass_cache=True),
            )
            self.assertEqual(resp.search_metadata["engine"], "brave")
            self.assertEqual(resp.search_metadata["fallback_from"], "google")
            self.assertIsNone(resp.search_information["total_results"])

            multi = search_adapter.execute_multi_engine_search(
                ["query one", "Query One"],
                engines=["brave", "duckduckgo"],
            )
            self.assertEqual(len(multi["queries"]), 1)
            # Duplicate trailing-slash URL deduplicated across engines
            self.assertEqual(multi["result_count"], 1)

        # Real Obscura structured page extraction against local fixture
        extracted = search_adapter.extract_structured_page(f"{base}/article", run_id="search-extract-test")
        self.assertEqual(extracted["extraction"]["status"], "success")
        self.assertEqual(extracted["source"]["author"], "Research Team")
        self.assertEqual(extracted["content"]["tables"][0]["headers"], ["Model", "HumanEval", "TokPerSec"])

    def test_search_api_endpoints_and_credential_safety(self):
        with patch.dict(os.environ, {"SERPAPI_API_KEY": "super-secret-serpapi-key-123"}, clear=False):
            r_prov = self._client.get("/api/search/providers")
            self.assertEqual(r_prov.status_code, 200)
            body_text = r_prov.text
            self.assertNotIn("super-secret-serpapi-key-123", body_text)
            payload = r_prov.json()
            self.assertEqual(payload["config"]["default_engine"], "google")
            self.assertTrue(payload["optional_apis"][0]["configured"])

        r_cfg = self._client.post("/api/search/config", json={"default_engine": "brave", "region": "uk"})
        self.assertEqual(r_cfg.status_code, 200)
        self.assertEqual(r_cfg.json()["default_engine"], "brave")

        # Restore Google default
        r_reset = self._client.post("/api/search/config", json={"default_engine": "google", "region": "us"})
        self.assertEqual(r_reset.status_code, 200)
        self.assertEqual(r_reset.json()["default_engine"], "google")


if __name__ == "__main__":
    unittest.main()
