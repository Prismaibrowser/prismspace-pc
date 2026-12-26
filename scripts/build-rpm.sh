#!/usr/bin/env bash
# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
#
# Build the PrismSpace Linux RPM installer and place the output in ./build/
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
Usage: scripts/build-rpm.sh [--skip-backend] [--skip-smoke]

Builds the PrismSpace .rpm package and copies the output (plus .sha256 and
optional .sig) into ./build/.
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

for cmd in node npm cargo rpmbuild; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Missing required command '$cmd' for RPM build." >&2
    exit 1
  fi
done

PYTHON_BIN=""
if [[ -x "$ROOT_DIR/.desktop-python/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.desktop-python/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python)"
else
  echo "Python 3 is required to package the desktop backend." >&2
  exit 1
fi

if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" && -f "$HOME/.tauri/prismspace-updater.key" ]]; then
  export TAURI_SIGNING_PRIVATE_KEY
  TAURI_SIGNING_PRIVATE_KEY="$(cat "$HOME/.tauri/prismspace-updater.key")"
  export TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}"
fi

if [[ "$SKIP_BACKEND" -eq 0 ]]; then
  echo "[1/4] Packaging Python backend sidecar + Obscura for linux-x64..."
  "$PYTHON_BIN" "$ROOT_DIR/scripts/package-desktop-backend.py" --target linux-x64
else
  echo "[1/4] Skipping backend packaging (--skip-backend)."
fi

SIDECAR_BIN="$ROOT_DIR/src-tauri/binaries/prismspace-backend-x86_64-unknown-linux-gnu"
if [[ ! -x "$SIDECAR_BIN" ]]; then
  echo "Missing Linux backend sidecar: $SIDECAR_BIN" >&2
  exit 1
fi

if [[ "$SKIP_SMOKE" -eq 0 ]]; then
  echo "[2/4] Smoke-testing packaged Python + Obscura CDP..."
  "$SIDECAR_BIN" --smoke-browser
else
  echo "[2/4] Skipping smoke test (--skip-smoke)."
fi

echo "[3/3] Building Tauri RPM bundle..."
TAURI_EXTRA_ARGS=()
if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  echo "TAURI_SIGNING_PRIVATE_KEY not set — building unsigned local .rpm (skipping updater .sig)."
  TAURI_EXTRA_ARGS+=(--config '{"bundle":{"createUpdaterArtifacts":false}}')
fi
npm run desktop:build -- --bundles rpm "${TAURI_EXTRA_ARGS[@]}"

APP_VERSION="$(node -p "JSON.parse(require('fs').readFileSync('src-tauri/tauri.conf.json','utf8')).version")"
RPM_DIR="$ROOT_DIR/src-tauri/target/release/bundle/rpm"
RPM_ARTIFACT="$(find "$RPM_DIR" -maxdepth 1 -name "*-${APP_VERSION}-*.rpm" -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
if [[ -z "$RPM_ARTIFACT" ]]; then
  RPM_ARTIFACT="$(find "$RPM_DIR" -maxdepth 1 -name '*.rpm' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
fi

if [[ -z "$RPM_ARTIFACT" || ! -f "$RPM_ARTIFACT" ]]; then
  echo "RPM build did not produce an .rpm artifact under $RPM_DIR" >&2
  exit 1
fi

mkdir -p "$BUILD_DIR"
DEST_RPM="$BUILD_DIR/$(basename "$RPM_ARTIFACT")"
cp -f "$RPM_ARTIFACT" "$DEST_RPM"
if [[ -f "${RPM_ARTIFACT}.sig" ]]; then
  cp -f "${RPM_ARTIFACT}.sig" "${DEST_RPM}.sig"
fi
(
  cd "$BUILD_DIR"
  sha256sum "$(basename "$DEST_RPM")" > "$(basename "$DEST_RPM").sha256"
)

echo "RPM package ready in build/:"
ls -lh "$DEST_RPM"
