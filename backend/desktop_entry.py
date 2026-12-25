# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""PyInstaller entry point for the Tauri-managed PrismSpace backend."""

from __future__ import annotations

import importlib.util
import multiprocessing
import os
import pathlib
import sys
import traceback

import uvicorn


def _ensure_std_streams() -> None:
    """Guard against None stdio streams in frozen Windows environments."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def configure_obscura_runtime() -> pathlib.Path:
    """Ensure PRISM_OBSCURA_BIN resolves to the staged or bundled Obscura binary."""
    backend_dir = pathlib.Path(__file__).resolve().parent
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

    from browser_agent import get_obscura_binary_path

    obscura_bin = get_obscura_binary_path()
    os.environ["PRISM_OBSCURA_BIN"] = str(obscura_bin)
    return obscura_bin


def run_browser_smoke_test() -> None:
    """Launch the packaged Obscura binary and exercise it via Playwright connectOverCDP."""
    obscura_bin = configure_obscura_runtime()
    from browser_agent import (
        execute_browser_tool,
        get_browser_state,
        shutdown_browser_engine,
    )

    run_id = "smoke-obscura-check"
    print(f"Smoke-testing Obscura CDP via {obscura_bin}", flush=True)
    try:
        nav_result = execute_browser_tool(
            "browser_navigate",
            {
                "url": (
                    "data:text/html,<title>PrismSpace Obscura</title>"
                    "<h1>Browser ready</h1><p id='msg'>Smoke OK</p>"
                )
            },
            run_id=run_id,
            worker="Agent-A",
        )
        if "PrismSpace Obscura" not in nav_result:
            raise RuntimeError(f"Obscura navigation failed: {nav_result}")

        extracted = execute_browser_tool(
            "browser_extract",
            {"selector": "#msg"},
            run_id=run_id,
            worker="Agent-A",
        )
        if "Smoke OK" not in extracted:
            raise RuntimeError(f"Obscura DOM extraction failed: {extracted}")

        state = get_browser_state(run_id)
        screenshot = state.get("screenshot") or ""
        if not str(screenshot).startswith("data:image/jpeg;base64,"):
            raise RuntimeError("Obscura smoke check did not produce a JPEG frame")

        execute_browser_tool("browser_close", {}, run_id=run_id, worker="Agent-A")
    finally:
        shutdown_browser_engine()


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
    multiprocessing.freeze_support()
    _ensure_std_streams()
    if "--smoke-browser" in sys.argv:
        try:
            run_browser_smoke_test()
        except Exception:
            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()
            raise SystemExit(1)
        raise SystemExit(0)

    try:
        configure_obscura_runtime()
    except Exception:
        # Defer binary lookup errors to browser tool calls so non-browser routes still start,
        # while printing a clear warning to backend.log.
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()

    uvicorn.run(
        load_application(),
        host=os.environ.get("HIVE_BIND_HOST", "127.0.0.1"),
        port=int(os.environ.get("HIVE_PORT", "7433")),
        reload=False,
        log_level="warning",
    )
