#!/usr/bin/env python3
"""Build the platform-specific PyInstaller sidecar consumed by Tauri."""

from __future__ import annotations

import argparse
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BINARIES = ROOT / "src-tauri" / "binaries"

TARGETS = {
    "windows-x64": "x86_64-pc-windows-msvc",
    "linux-x64": "x86_64-unknown-linux-gnu",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, choices=TARGETS)
    args = parser.parse_args()

    on_windows = sys.platform == "win32"
    on_linux = sys.platform.startswith("linux")
    if (args.target == "windows-x64" and not on_windows) or (
        args.target == "linux-x64" and not on_linux
    ):
        parser.error("PyInstaller sidecars must be built on their target operating system")

    executable_name = "prismspace-backend.exe" if on_windows else "prismspace-backend"
    suffix = ".exe" if on_windows else ""
    destination = BINARIES / f"prismspace-backend-{TARGETS[args.target]}{suffix}"

    work = ROOT / ".desktop-build" / args.target
    dist = work / "dist"
    spec = work / "spec"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    BINARIES.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        "prismspace-backend",
        "--paths",
        str(BACKEND),
        "--distpath",
        str(dist),
        "--workpath",
        str(work / "work"),
        "--specpath",
        str(spec),
        # Keep console subsystem on Windows so Tauri can pipe stdout/stderr
        # (tauri-plugin-shell applies CREATE_NO_WINDOW) and Playwright inherits
        # valid standard handles without silent --windowed crashes.
        "--console",
    ]

    for module in (
        "langgraph_swarm",
        "os_tools",
        "observability",
        "browser_agent",
        "workspace_agent",
        "agent_skills",
        "model_inference",
        "desktop_scraper",
        "desktop_mcp_config",
        "legacy_data_migration",
        "user_secrets",
        "fastapi",
        "fastapi.middleware.cors",
        "fastapi.responses",
        "pydantic",
        "uvicorn",
        "dotenv",
        "httpx",
        "cryptography.fernet",
        "prometheus_fastapi_instrumentator",
        "prometheus_client",
        "groq",
        "openai",
        "google.genai",
        "anthropic",
        "google_oauth",
        "github_oauth",
        "oauth_state",
        "runtime_paths",
        "langgraph.checkpoint.sqlite.aio",
        "langgraph.checkpoint.sqlite",
        "playwright.sync_api",
        "sklearn.impute",
        "sklearn.compose",
        "sklearn.pipeline",
        "sklearn.feature_extraction.text",
    ):
        command.extend(("--hidden-import", module))

    for package in (
        "fastapi",
        "uvicorn",
        "cryptography",
        "prometheus_fastapi_instrumentator",
        "faiss",
        "langgraph",
        "playwright",
        "groq",
        "openai",
        "google.genai",
        "anthropic",
    ):
        command.extend(("--collect-all", package))

    # Include only non-secret runtime templates. Never bundle backend/.env,
    # local SQLite files, virtual environments, or user data.
    separator = ";" if on_windows else ":"
    command.extend(
        ("--add-data", f"{BACKEND / 'muliti-agent.py'}{separator}.")
    )
    template = BACKEND / "hive" / "tools" / "mcp_servers.json"
    if template.is_file():
        command.extend(("--add-data", f"{template}{separator}backend/hive/tools"))

    command.append(str(BACKEND / "desktop_entry.py"))
    allowed_environment = {
        "PATH",
        "HOME",
        "USERPROFILE",
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PATHEXT",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "COMMONPROGRAMFILES(X86)",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "LIB",
        "INCLUDE",
        "SDKROOT",
        "MACOSX_DEPLOYMENT_TARGET",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
    }
    playwright_browsers_dir = ROOT / "desktop" / "playwright-browsers"
    playwright_browsers_dir.mkdir(parents=True, exist_ok=True)
    # Windows os.environ uppercases keys on iteration, so match case-insensitively.
    if on_windows:
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed_environment}
        env.setdefault("SYSTEMROOT", os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows")
    else:
        env = {key: value for key, value in os.environ.items() if key in allowed_environment}
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(playwright_browsers_dir)
    subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        cwd=BACKEND,
        env=env,
        check=True,
    )
    if not any(playwright_browsers_dir.iterdir()):
        raise RuntimeError("Playwright Chromium install completed without browser files")

    # Remove any legacy package-local browsers so PyInstaller --onefile stays small
    # and extracts quickly; Tauri bundles desktop/playwright-browsers as a resource.
    playwright_spec = importlib.util.find_spec("playwright")
    if playwright_spec and playwright_spec.origin:
        legacy_browser_dir = pathlib.Path(playwright_spec.origin).parent / "driver" / "package" / ".local-browsers"
        if legacy_browser_dir.is_dir():
            shutil.rmtree(legacy_browser_dir, ignore_errors=True)

    subprocess.run(command, cwd=ROOT, env=env, check=True)

    built = dist / executable_name
    if not built.is_file():
        raise RuntimeError(f"PyInstaller did not produce {built}")
    shutil.copy2(built, destination)
    if not on_windows:
        destination.chmod(0o755)
    print(f"Built {destination.relative_to(ROOT)} ({destination.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
