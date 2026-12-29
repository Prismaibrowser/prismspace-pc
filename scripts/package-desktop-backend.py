#!/usr/bin/env python3
"""Build the platform-specific PyInstaller sidecar consumed by Tauri."""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BINARIES = ROOT / "src-tauri" / "binaries"

if str(pathlib.Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from install_obscura import ensure_obscura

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

    # Download, checksum-verify, and stage the pinned Obscura binary for Tauri bundling.
    obscura_bin = ensure_obscura(target=args.target, dest=ROOT / "desktop" / "obscura")
    print(f"Staged Obscura runtime binary at {obscura_bin}")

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
        "--paths",
        str(ROOT),
        "--distpath",
        str(dist),
        "--workpath",
        str(work / "work"),
        "--specpath",
        str(spec),
        # Keep console subsystem on Windows so Tauri can pipe stdout/stderr
        # (tauri-plugin-shell applies CREATE_NO_WINDOW) and Playwright CDP inherits
        # valid standard handles.
        "--console",
    ]
    if on_linux and shutil.which("strip"):
        command.append("--strip")

    for module in (
        "execution_plan",
        "langgraph_swarm",
        "os_tools",
        "observability",
        "browser_agent",
        "workspace_agent",
        "agent_skills",
        "model_inference",
        "model",
        "model.Prismspace_model",
        "model.Prismspace_model.orpo",
        "model.Prismspace_model.orpo.reward_service",
        "model.Prismspace_model.orpo.loop_engine",
        "desktop_scraper",
        "desktop_mcp_config",
        "legacy_data_migration",
        "user_secrets",
        "ollama_provider",
        "voice_service",
        "media_tools",
        "research_engine",
        "search_adapter",
        "pdf_engine",
        "excel_engine",
        "document_pipeline",
        "sherpa_onnx",
        "reportlab",
        "openpyxl",
        "pypdf",
        "pypdfium2",
        "PIL",
        "decision_engine",
        "distilled_decision_model",
        "typed_decision_adapter",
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
        "playwright.async_api",
        "playwright.sync_api",
    ):
        command.extend(("--hidden-import", module))

    for package in (
        "fastapi",
        "uvicorn",
        "cryptography",
        "prometheus_fastapi_instrumentator",
        "langgraph",
        "playwright",
        "groq",
        "openai",
        "google.genai",
        "anthropic",
        "sherpa_onnx",
        "reportlab",
        "openpyxl",
        "pypdf",
        "pypdfium2",
        "PIL",
    ):
        command.extend(("--collect-all", package))

    # Never bundle optional heavyweight LAYA/ML checkpoints or libraries into default desktop installers.
    # Runtime uses deterministic decision engine + ORPO hybrid_local SQLite scoring when models aren't bundled.
    for excluded in (
        "laya",
        "torch",
        "transformers",
        "huggingface_hub",
        "vegaml",
        "trl",
        "peft",
        "faiss",
        "pandas",
        "scipy",
        "sklearn",
        "xgboost",
        "joblib",
        "matplotlib",
    ):
        command.extend(("--exclude-module", excluded))

    # Include only non-secret runtime templates. Never bundle backend/.env,
    # local SQLite files, virtual environments, or user data.
    separator = ";" if on_windows else ":"
    command.extend(
        ("--add-data", f"{BACKEND / 'muliti-agent.py'}{separator}.")
    )
    distilled_weights = BACKEND / "distilled_decision_weights.npz"
    if distilled_weights.is_file():
        command.extend(("--add-data", f"{distilled_weights}{separator}."))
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
    # Windows os.environ uppercases keys on iteration, so match case-insensitively.
    if on_windows:
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed_environment}
        env.setdefault("SYSTEMROOT", os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows")
    else:
        env = {key: value for key, value in os.environ.items() if key in allowed_environment}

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
