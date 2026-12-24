# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Bounded HTML scraping for the native desktop API."""

from __future__ import annotations

import asyncio
import http.client
import html
import ipaddress
import re
import socket
import ssl
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

USER_AGENT = "Mozilla/5.0 (compatible; PrismSpaceScraper/2.0; +https://prismspace.app)"
DEFAULT_MAX_PAGES = 8
MAX_PAGES = 20
MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 20
BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".test")
NOISE_TAGS = {"script", "style", "svg", "noscript", "iframe", "nav", "footer", "header", "aside"}
SKIPPED_EXTENSIONS = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|avif|pdf|zip|tar|gz|mp4|mov|avi|mp3|woff2?|ttf|eot)$", re.I)


class ScrapeError(ValueError):
    pass


def normalize_url(raw_url: str) -> str:
    value = raw_url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*:", value, re.I):
        value = "https://" + value
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ScrapeError("Only HTTP and HTTPS links are supported.")
    if parsed.username is not None or parsed.password is not None:
        raise ScrapeError("URLs containing credentials are not supported.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ScrapeError("The URL contains an invalid port.") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ScrapeError("The URL contains an invalid port.")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        raise ScrapeError("Local and private network URLs are blocked for safety.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ScrapeError("Local and private network URLs are blocked for safety.")
    netloc = host
    if ":" in host:
        netloc = f"[{host}]"
    if port is not None:
        netloc += f":{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.query, ""))


def _resolve_public_addresses(host: str, port: int) -> list[str]:
    try:
        rows = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ScrapeError("The target host could not be resolved.") from exc
    addresses = {row[4][0] for row in rows}
    if not addresses or any(not ipaddress.ip_address(address.split("%", 1)[0]).is_global for address in addresses):
        raise ScrapeError("Local and private network URLs are blocked for safety.")
    return sorted(addresses)


async def validate_target(raw_url: str) -> str:
    normalized = normalize_url(raw_url)
    parsed = urlsplit(normalized)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        await asyncio.to_thread(_resolve_public_addresses, parsed.hostname or "", port)
    except ValueError as exc:
        raise ScrapeError("The target host could not be resolved safely.") from exc
    return normalized


def _request_pinned(url: str) -> tuple[int, dict[str, str], bytes]:
    """GET a public URL while connecting only to its validated DNS addresses."""
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = _resolve_public_addresses(host, port)
    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parsed.query:
        path += "?" + quote(parsed.query, safe="=&;%:@!$'()*+,-._~/?")
    authority = host
    if ":" in host:
        authority = f"[{host}]"
    if parsed.port:
        authority += f":{parsed.port}"

    last_error: OSError | None = None
    for address in addresses:
        sock: socket.socket | None = None
        try:
            sock = socket.create_connection((address, port), timeout=FETCH_TIMEOUT_SECONDS)
            sock.settimeout(FETCH_TIMEOUT_SECONDS)
            if parsed.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
                sock.settimeout(FETCH_TIMEOUT_SECONDS)
            request = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {authority}\r\n"
                f"User-Agent: {USER_AGENT}\r\n"
                "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8\r\n"
                "Accept-Encoding: identity\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            sock.sendall(request)
            response = http.client.HTTPResponse(sock)
            response.begin()
            headers = {key.lower(): value for key, value in response.getheaders()}
            if int(headers.get("content-length", "0") or "0") > MAX_RESPONSE_BYTES:
                raise ScrapeError("The page is larger than the 5 MB scrape limit.")
            chunks: list[bytes] = []
            size = 0
            while True:
                chunk = response.read(min(64 * 1024, MAX_RESPONSE_BYTES - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise ScrapeError("The page is larger than the 5 MB scrape limit.")
                chunks.append(chunk)
            return response.status, headers, b"".join(chunks)
        except ScrapeError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            last_error = exc
        finally:
            if sock is not None:
                sock.close()
    raise ScrapeError(f"Could not connect to the target host: {last_error or 'connection failed'}")


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.description = ""
        self.text_parts: list[str] = []
        self.markdown_parts: list[str] = []
        self.links: list[str] = []
        self._suppressed: list[str] = []
        self._title_depth = 0
        self._h1_depth = 0
        self._link_depth = 0
        self._link_href = ""
        self._link_parts: list[str] = []
        self._heading_depth = 0
        self._list_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = dict(attrs)
        if tag == "meta" and not self.description:
            key = (attrs_map.get("name") or attrs_map.get("property") or "").lower()
            if key in {"description", "og:description", "twitter:description"}:
                self.description = (attrs_map.get("content") or "").strip()
        if tag in NOISE_TAGS:
            self._suppressed.append(tag)
            return
        if self._suppressed:
            return
        if tag == "title":
            self._title_depth += 1
        elif tag == "h1":
            self._h1_depth += 1
            self._heading_depth = 1
            self.markdown_parts.append("\n\n# ")
        elif tag in {"h2", "h3", "h4", "h5", "h6"}:
            self._heading_depth = int(tag[1])
            self.markdown_parts.append("\n\n" + "#" * self._heading_depth + " ")
        elif tag == "p":
            self.markdown_parts.append("\n\n")
        elif tag == "li":
            self.markdown_parts.append("\n- ")
        elif tag in {"ul", "ol"}:
            self._list_depth += 1
        elif tag == "pre":
            self.markdown_parts.append("\n\n```\n")
        elif tag == "a":
            self._link_depth += 1
            self._link_href = attrs_map.get("href") or ""
            self._link_parts = []
        elif tag == "br":
            self.text_parts.append("\n")
            self.markdown_parts.append("\n")
        elif tag in {"div", "section", "article", "main", "blockquote"}:
            self.markdown_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._suppressed:
            if tag == self._suppressed[-1]:
                self._suppressed.pop()
            return
        if tag == "title" and self._title_depth:
            self._title_depth -= 1
        elif tag == "h1" and self._h1_depth:
            self._h1_depth -= 1
            self._heading_depth = 0
            self.markdown_parts.append("\n\n")
        elif tag.startswith("h") and len(tag) == 2 and tag[1].isdigit():
            self._heading_depth = 0
            self.markdown_parts.append("\n\n")
        elif tag == "p":
            self.markdown_parts.append("\n\n")
        elif tag == "pre":
            self.markdown_parts.append("\n```\n\n")
        elif tag == "a" and self._link_depth:
            label = "".join(self._link_parts).strip()
            href = self._link_href.strip()
            if href:
                self.links.append(href)
            if label and href:
                self.markdown_parts.append(f"[{label}]({href})")
            self._link_depth -= 1
            self._link_href = ""
            self._link_parts = []
        elif tag in {"ul", "ol"} and self._list_depth:
            self._list_depth -= 1
            self.markdown_parts.append("\n")
        elif tag == "blockquote":
            self.markdown_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._suppressed or not data:
            return
        value = re.sub(r"\s+", " ", data)
        self.text_parts.append(value)
        if not self._link_depth:
            self.markdown_parts.append(value)
        if self._title_depth:
            self.title_parts.append(value)
        if self._h1_depth:
            self.h1_parts.append(value)
        if self._link_depth:
            self._link_parts.append(value)

    def result(self, url: str) -> dict[str, object]:
        content = re.sub(r"\s+", " ", " ".join(self.text_parts)).strip()
        title = " ".join(self.h1_parts).strip() or " ".join(self.title_parts).strip() or "Untitled"
        title = re.sub(r"\s*[|—–-]\s*.{2,40}$", "", title).strip() or title
        markdown = re.sub(r"\n{3,}", "\n\n", "".join(self.markdown_parts)).strip()
        if not markdown.startswith("#"):
            markdown = f"# {title}\n\n{markdown}".strip()
        safe_html = "<main>" + html.escape(content) + "</main>"
        return {
            "url": url,
            "title": title,
            "description": self.description,
            "content": content,
            "markdown": markdown,
            "html": safe_html,
            "wordCount": len(content.split()),
        }


async def _fetch_html(url: str) -> tuple[str, str]:
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        current = await validate_target(current)
        status, headers, payload = await asyncio.to_thread(_request_pinned, current)
        if status in {301, 302, 303, 307, 308}:
            location = headers.get("location")
            if not location:
                raise ScrapeError("The target returned an invalid redirect.")
            current = urljoin(current, location)
            continue
        if status < 200 or status >= 300:
            raise ScrapeError(f"Failed to fetch {current} (HTTP {status}).")
        content_type = headers.get("content-type", "")
        if content_type and "text/html" not in content_type and "application/xhtml" not in content_type:
            raise ScrapeError(f"Expected an HTML page, received {content_type}.")
        charset = "utf-8"
        match = re.search(r"charset=([^;\s]+)", content_type, re.I)
        if match:
            charset = match.group(1).strip('"\'')
        return current, payload.decode(charset, errors="replace")
    raise ScrapeError("The target exceeded the redirect limit.")


def _discover_links(raw_html: str, current_url: str, base_url: str) -> list[str]:
    parser = PageParser()
    parser.feed(raw_html)
    base = urlsplit(base_url)
    found: list[str] = []
    for href in parser.links:
        resolved = urljoin(current_url, href)
        parsed = urlsplit(resolved)
        if (parsed.scheme, parsed.netloc) != (base.scheme, base.netloc):
            continue
        if SKIPPED_EXTENSIONS.search(parsed.path):
            continue
        normalized = urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))
        if normalized not in found:
            found.append(normalized)
    return found


async def scrape_docs(url: str, mode: str = "single", max_pages: int = DEFAULT_MAX_PAGES) -> dict[str, object]:
    base_url = await validate_target(url)
    mode = "crawl" if mode == "crawl" else "single"
    max_pages = min(max(int(max_pages), 1), MAX_PAGES)
    queue = [base_url]
    visited: set[str] = set()
    pages: list[dict[str, object]] = []

    while queue and len(pages) < max_pages:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        final_url, raw_html = await _fetch_html(current)
        parser = PageParser()
        parser.feed(raw_html)
        pages.append(parser.result(final_url))
        if mode == "crawl":
            origin = urlsplit(base_url)
            for link in _discover_links(raw_html, final_url, base_url):
                parsed = urlsplit(link)
                if (parsed.scheme, parsed.netloc) == (origin.scheme, origin.netloc) and link not in visited and link not in queue:
                    queue.append(link)

    return {
        "baseUrl": base_url,
        "scrapedAt": datetime.now(timezone.utc).isoformat(),
        "totalPages": len(pages),
        "pages": pages,
    }


def scrape_result_to_csv(result: dict[str, object]) -> str:
    columns = ("title", "url", "description", "wordCount", "content", "markdown", "html")
    lines = [",".join('"' + column + '"' for column in columns)]
    for page in result.get("pages", []):
        values = [page.get(column, "") for column in columns]
        lines.append(",".join('"' + str(value).replace('"', '""') + '"' for value in values))
    return "\n".join(lines)
