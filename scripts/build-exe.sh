#!/usr/bin/env bash
# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
#
# Build the PrismSpace Windows NSIS .exe installer and place the output in ./build/
# Intended to run natively on Windows (Git Bash / MSYS2 / Cygwin), or cross-build
# on Linux when makensis, cargo-xwin, and pre-built Windows backend/Obscura binaries exist.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$ROOT_DIR/build"
cd "$ROOT_DIR"

SKIP_BACKEND=0
SKIP_SMOKE=0

for arg in "$@"; do
  case "$arg" in
    --skip-backend) SKIP_BACKEND=1 ;;
    --skip-smoke) SKIP_SMOKE=1 ;;
    -h|--help)
      cat <<'EOF'
Usage: scripts/build-exe.sh [--skip-backend] [--skip-smoke]

Builds the PrismSpace Windows NSIS .exe installer and copies the output (plus
.sha256 and optional .sig) into ./build/.
Note: Packaging the Windows Python sidecar via PyInstaller requires running on
Windows (Git Bash / MSYS2).
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" && -f "$HOME/.tauri/prismspace-updater.key" ]]; then
  export TAURI_SIGNING_PRIVATE_KEY
  TAURI_SIGNING_PRIVATE_KEY="$(cat "$HOME/.tauri/prismspace-updater.key")"
  export TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}"
fi

UNAME_S="$(uname -s || echo unknown)"
IS_WINDOWS_SHELL=0
case "$UNAME_S" in
  MINGW*|MSYS*|CYGWIN*) IS_WINDOWS_SHELL=1 ;;
esac

SIDECAR_EXE="$ROOT_DIR/src-tauri/binaries/prismspace-backend-x86_64-pc-windows-msvc.exe"

if [[ "$IS_WINDOWS_SHELL" -eq 1 ]]; then
  for cmd in node npm cargo; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "Missing required command '$cmd' for Windows .exe build." >&2
      exit 1
    fi
  done

  PYTHON_BIN=""
  if [[ -x "$ROOT_DIR/.desktop-python/Scripts/python.exe" ]]; then
    PYTHON_BIN="$ROOT_DIR/.desktop-python/Scripts/python.exe"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python)"
  elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
  else
    echo "Windows Python 3 is required to build prismspace-backend-x86_64-pc-windows-msvc.exe." >&2
    exit 1
  fi

  if [[ "$SKIP_BACKEND" -eq 0 ]]; then
    echo "[1/4] Packaging Python backend sidecar + Obscura for windows-x64..."
    "$PYTHON_BIN" "$ROOT_DIR/scripts/package-desktop-backend.py" --target windows-x64
  else
    echo "[1/4] Skipping backend packaging (--skip-backend)."
  fi

  if [[ ! -f "$SIDECAR_EXE" ]]; then
    echo "Missing Windows backend sidecar: $SIDECAR_EXE" >&2
    exit 1
  fi

  if [[ "$SKIP_SMOKE" -eq 0 ]]; then
    echo "[2/4] Smoke-testing packaged Python + Obscura CDP..."
    "$SIDECAR_EXE" --smoke-browser
  else
    echo "[2/4] Skipping smoke test (--skip-smoke)."
  fi

  echo "[3/3] Building Windows NSIS .exe bundle..."
  TAURI_EXTRA_ARGS=()
  if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
    echo "TAURI_SIGNING_PRIVATE_KEY not set — building unsigned local .exe (skipping updater .sig)."
    TAURI_EXTRA_ARGS+=(--config '{"bundle":{"createUpdaterArtifacts":false}}')
  fi
  npm run desktop:build -- --bundles nsis "${TAURI_EXTRA_ARGS[@]}"
else
  # Non-Windows host (Linux): only cross-compile if all Windows toolchain + sidecar pieces are present
  MISSING=()
  for req in makensis cargo-xwin node npm cargo; do
    if ! command -v "$req" >/dev/null 2>&1; then
      MISSING+=("$req")
    fi
  done
  if [[ ! -f "$SIDECAR_EXE" ]]; then
    MISSING+=("pre-built $SIDECAR_EXE (PyInstaller sidecars cannot cross-compile from Linux)")
  fi
  if [[ ! -f "$ROOT_DIR/desktop/obscura/obscura.exe" ]]; then
    MISSING+=("Windows desktop/obscura/obscura.exe")
  fi

  if [[ "${#MISSING[@]}" -gt 0 ]]; then
    printf 'Cannot build Windows .exe from %s because required Windows prerequisites are missing:\n' "$UNAME_S" >&2
    for item in "${MISSING[@]}"; do
      printf '  - %s\n' "$item" >&2
    done
    printf '\nRun scripts/build-exe.sh on Windows (Git Bash / MSYS2), or use the Windows CI job.\n' >&2
    exit 1
  fi

  echo "[1/1] Cross-building Windows NSIS .exe bundle via cargo-xwin..."
  TAURI_EXTRA_ARGS=()
  if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
    echo "TAURI_SIGNING_PRIVATE_KEY not set — building unsigned local .exe (skipping updater .sig)."
    TAURI_EXTRA_ARGS+=(--config '{"bundle":{"createUpdaterArtifacts":false}}')
  fi
  npm run desktop:build -- --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis "${TAURI_EXTRA_ARGS[@]}"
fi

APP_VERSION="$(node -p "JSON.parse(require('fs').readFileSync('src-tauri/tauri.conf.json','utf8')).version")"
NSIS_DIR="$ROOT_DIR/src-tauri/target/release/bundle/nsis"
if [[ ! -d "$NSIS_DIR" && -d "$ROOT_DIR/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis" ]]; then
  NSIS_DIR="$ROOT_DIR/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis"
fi

EXE_ARTIFACT="$(find "$NSIS_DIR" -maxdepth 1 -name "*${APP_VERSION}*setup*.exe" -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
if [[ -z "$EXE_ARTIFACT" ]]; then
  EXE_ARTIFACT="$(find "$NSIS_DIR" -maxdepth 1 -name '*.exe' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
fi

if [[ -z "$EXE_ARTIFACT" || ! -f "$EXE_ARTIFACT" ]]; then
  echo "NSIS build did not produce a .exe installer under $NSIS_DIR" >&2
  exit 1
fi

mkdir -p "$BUILD_DIR"
DEST_EXE="$BUILD_DIR/$(basename "$EXE_ARTIFACT")"
cp -f "$EXE_ARTIFACT" "$DEST_EXE"
if [[ -f "${EXE_ARTIFACT}.sig" ]]; then
  cp -f "${EXE_ARTIFACT}.sig" "${DEST_EXE}.sig"
fi
(
  cd "$BUILD_DIR"
  sha256sum "$(basename "$DEST_EXE")" > "$(basename "$DEST_EXE").sha256"
)

echo "Windows .exe installer ready in build/:"
ls -lh "$DEST_EXE"
