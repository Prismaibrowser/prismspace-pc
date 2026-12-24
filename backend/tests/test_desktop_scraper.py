import unittest
import sys
from pathlib import Path
from threading import Thread
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_scraper import (
    PageParser,
    ScrapeError,
    _request_pinned,
    _resolve_public_addresses,
    normalize_url,
    scrape_result_to_csv,
)


class DesktopScraperTests(unittest.TestCase):
    def test_normalizes_public_url_and_drops_fragment(self):
        self.assertEqual(normalize_url("docs.example.com/guide#intro"), "https://docs.example.com/guide")

    def test_rejects_loopback_private_and_non_http_urls(self):
        for value in ("http://127.0.0.1/admin", "http://10.0.0.4/", "http://localhost/", "file:///etc/passwd"):
            with self.subTest(value=value):
                with self.assertRaises(ScrapeError):
                    normalize_url(value)

    def test_rejects_urls_with_userinfo(self):
        with self.assertRaises(ScrapeError):
            normalize_url("https://user:pass@example.com/path")

    def test_rejects_public_hostnames_that_resolve_to_private_networks(self):
        public = (2, 1, 6, "", ("93.184.216.34", 443))
        private = (2, 1, 6, "", ("192.168.1.20", 443))
        with patch("desktop_scraper.socket.getaddrinfo", return_value=[public, private]):
            with self.assertRaises(ScrapeError):
                _resolve_public_addresses("public.example", 443)

    def test_pinned_request_reads_bounded_http_response(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"<main><h1>Local test</h1></main>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            port = server.server_address[1]
            with patch("desktop_scraper._resolve_public_addresses", return_value=["127.0.0.1"]):
                status, headers, payload = _request_pinned(f"http://public.example:{port}/test")
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers["content-type"])
            self.assertIn(b"Local test", payload)
        finally:
            server.shutdown()
            worker.join(timeout=2)
            server.server_close()

    def test_extracts_content_without_script_noise(self):
        parser = PageParser()
        parser.feed(
            '<html><head><title>Guide | Docs</title>'
            '<meta name="description" content="A short guide"></head>'
            '<body><nav>Navigation</nav><main><h1>Guide</h1><p>Hello <a href="/next">there</a>.</p>'
            '<script>secret()</script></main></body></html>'
        )
        page = parser.result("https://example.com/guide")
        self.assertEqual(page["title"], "Guide")
        self.assertEqual(page["description"], "A short guide")
        self.assertNotIn("Navigation", page["content"])
        self.assertNotIn("secret", page["content"])
        self.assertIn("[there](/next)", page["markdown"])
        self.assertEqual(page["wordCount"], len(str(page["content"]).split()))

    def test_csv_escapes_quotes_and_newlines(self):
        result = {
            "pages": [
                {
                    "title": 'A "title"',
                    "url": "https://example.com",
                    "description": "line one\nline two",
                    "wordCount": 2,
                    "content": "text",
                    "markdown": "# text",
                    "html": "<main>text</main>",
                }
            ]
        }
        csv = scrape_result_to_csv(result)
        self.assertIn('"A ""title"""', csv)
        self.assertIn('"line one\nline two"', csv)


if __name__ == "__main__":
    unittest.main()
