# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""PyInstaller entry point for the Tauri-managed PrismSpace backend."""

from __future__ import annotations

import importlib.util
import os
import pathlib
import sys

import uvicorn


def configure_playwright_browsers() -> None:
    """Point Playwright at Tauri-bundled or staged browsers without unpacking them into /tmp."""
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if configured and configured != "0" and pathlib.Path(configured).is_dir():
        return

    candidates: list[pathlib.Path] = []
    resource_dir = os.environ.get("PRISM_RESOURCE_DIR", "").strip()
    if resource_dir:
        candidates.append(pathlib.Path(resource_dir) / "playwright-browsers")

    exe_path = pathlib.Path(sys.executable).resolve()
    candidates.append(exe_path.parent / "playwright-browsers")
    if len(exe_path.parents) >= 3:
        candidates.append(exe_path.parents[2] / "desktop" / "playwright-browsers")

    backend_parent = pathlib.Path(__file__).resolve().parent.parent
    candidates.append(backend_parent / "desktop" / "playwright-browsers")

    for candidate in candidates:
        if candidate.is_dir() and any(candidate.iterdir()):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)
            return


def load_application():
    backend_dir = pathlib.Path(__file__).resolve().parent
    source = backend_dir / "muliti-agent.py"
    spec = importlib.util.spec_from_file_location("prismspace_backend_app", source)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load PrismSpace backend application")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.app


if __name__ == "__main__":
    configure_playwright_browsers()
    if "--smoke-browser" in sys.argv:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                args=["--no-sandbox"] if sys.platform != "win32" else [],
            )
            page = browser.new_page()
            page.goto("data:text/html,<title>PrismSpace</title><h1>Browser ready</h1>")
            if page.locator("h1").inner_text() != "Browser ready":
                raise RuntimeError("Bundled Chromium smoke check failed")
            browser.close()
        raise SystemExit(0)
    uvicorn.run(
        load_application(),
        host=os.environ.get("HIVE_BIND_HOST", "127.0.0.1"),
        port=int(os.environ.get("HIVE_PORT", "7433")),
        reload=False,
        log_level="warning",
    )
