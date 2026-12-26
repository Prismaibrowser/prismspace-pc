#!/usr/bin/env bash
# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
#
# Build the PrismSpace Linux DEB installer and place the output in ./build/
# Runs natively on Debian/Ubuntu (when dpkg-deb is installed) or via Podman/Docker
# Ubuntu container on non-Debian distros (such as Fedora).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$ROOT_DIR/build"
cd "$ROOT_DIR"

SKIP_BACKEND=0
SKIP_SMOKE=0
MODE="auto"

for arg in "$@"; do
  case "$arg" in
    --skip-backend) SKIP_BACKEND=1 ;;
    --skip-smoke) SKIP_SMOKE=1 ;;
    --native) MODE="native" ;;
    --container) MODE="container" ;;
    -h|--help)
      cat <<'EOF'
Usage: scripts/build-deb.sh [--native|--container] [--skip-backend] [--skip-smoke]

Builds the PrismSpace .deb package and copies the output (plus .sha256 and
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

if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" && -f "$HOME/.tauri/prismspace-updater.key" ]]; then
  export TAURI_SIGNING_PRIVATE_KEY
  TAURI_SIGNING_PRIVATE_KEY="$(cat "$HOME/.tauri/prismspace-updater.key")"
  export TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}"
fi

build_native_deb() {
  for cmd in node npm cargo dpkg-deb; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "Missing required command '$cmd' for native DEB build." >&2
      exit 1
    fi
  done

  local PYTHON_BIN=""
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

  if [[ "$SKIP_BACKEND" -eq 0 ]]; then
    echo "[1/4] Packaging Python backend sidecar + Obscura for linux-x64..."
    "$PYTHON_BIN" "$ROOT_DIR/scripts/package-desktop-backend.py" --target linux-x64
  else
    echo "[1/4] Skipping backend packaging (--skip-backend)."
  fi

  local SIDECAR_BIN="$ROOT_DIR/src-tauri/binaries/prismspace-backend-x86_64-unknown-linux-gnu"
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

  echo "[3/3] Building Tauri DEB bundle..."
  local TAURI_EXTRA_ARGS=()
  if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
    echo "TAURI_SIGNING_PRIVATE_KEY not set — building unsigned local .deb (skipping updater .sig)."
    TAURI_EXTRA_ARGS+=(--config '{"bundle":{"createUpdaterArtifacts":false}}')
  fi
  npm run desktop:build -- --bundles deb "${TAURI_EXTRA_ARGS[@]}"
}

build_container_deb() {
  local ENGINE=""
  if command -v podman >/dev/null 2>&1; then
    ENGINE="podman"
  elif command -v docker >/dev/null 2>&1; then
    ENGINE="docker"
  else
    echo "dpkg-deb is not installed and neither podman nor docker was found for Ubuntu DEB packaging." >&2
    exit 1
  fi

  echo "Building .deb inside ubuntu:24.04 via $ENGINE..."
  local VOL_FLAGS="$ROOT_DIR:/work"
  if [[ "$ENGINE" == "podman" ]]; then
    VOL_FLAGS="$ROOT_DIR:/work:Z"
  fi

  "$ENGINE" run --rm \
    -e PRISM_GOOGLE_DESKTOP_CLIENT_ID \
    -e PRISM_GITHUB_OAUTH_CLIENT_ID \
    -e TAURI_SIGNING_PRIVATE_KEY \
    -e TAURI_SIGNING_PRIVATE_KEY_PASSWORD \
    -e SKIP_BACKEND="$SKIP_BACKEND" \
    -e SKIP_SMOKE="$SKIP_SMOKE" \
    -v "$VOL_FLAGS" -w /work ubuntu:24.04 bash -lc '
      set -euo pipefail
      export DEBIAN_FRONTEND=noninteractive
      apt-get update
      apt-get install -y --no-install-recommends \
        ca-certificates curl wget file git build-essential patchelf \
        libssl-dev libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev \
        libwebkit2gtk-4.1-dev libasound2t64 libnss3 libnspr4 libgbm1 libdrm2 \
        libxkbcommon0 libx11-6 libxcomposite1 libxdamage1 libxext6 libxfixes3 \
        libxrandr2 libxcb1 libxshmfence1 libpango-1.0-0 libcairo2 libfontconfig1 libfreetype6
      curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
      apt-get install -y nodejs
      curl --proto "=https" --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
      . "$HOME/.cargo/env"
      curl -LsSf https://astral.sh/uv/install.sh | sh
      export PATH="$HOME/.local/bin:$PATH"
      if [[ "$SKIP_BACKEND" -eq 0 ]]; then
        uv python install 3.11
        uv venv --seed --python 3.11 /tmp/deb-python
        . /tmp/deb-python/bin/activate
        python -m pip install -r backend/requirements-desktop-build.txt
        python scripts/package-desktop-backend.py --target linux-x64
      fi
      if [[ "$SKIP_SMOKE" -eq 0 ]]; then
        src-tauri/binaries/prismspace-backend-x86_64-unknown-linux-gnu --smoke-browser
      fi
      npm ci
      TAURI_EXTRA_ARGS=()
      if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
        TAURI_EXTRA_ARGS+=(--config "{\"bundle\":{\"createUpdaterArtifacts\":false}}")
      fi
      npm run desktop:build -- --bundles deb "${TAURI_EXTRA_ARGS[@]}"
    '
}

if [[ "$MODE" == "native" ]] || { [[ "$MODE" == "auto" ]] && command -v dpkg-deb >/dev/null 2>&1; }; then
  build_native_deb
else
  build_container_deb
fi

APP_VERSION="$(node -p "JSON.parse(require('fs').readFileSync('src-tauri/tauri.conf.json','utf8')).version")"
DEB_DIR="$ROOT_DIR/src-tauri/target/release/bundle/deb"
DEB_ARTIFACT="$(find "$DEB_DIR" -maxdepth 1 -name "*_${APP_VERSION}_*.deb" -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
if [[ -z "$DEB_ARTIFACT" ]]; then
  DEB_ARTIFACT="$(find "$DEB_DIR" -maxdepth 1 -name '*.deb' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
fi

if [[ -z "$DEB_ARTIFACT" || ! -f "$DEB_ARTIFACT" ]]; then
  echo "DEB build did not produce a .deb artifact under $DEB_DIR" >&2
  exit 1
fi

mkdir -p "$BUILD_DIR"
DEST_DEB="$BUILD_DIR/$(basename "$DEB_ARTIFACT")"
cp -f "$DEB_ARTIFACT" "$DEST_DEB"
if [[ -f "${DEB_ARTIFACT}.sig" ]]; then
  cp -f "${DEB_ARTIFACT}.sig" "${DEST_DEB}.sig"
fi
(
  cd "$BUILD_DIR"
  sha256sum "$(basename "$DEST_DEB")" > "$(basename "$DEST_DEB").sha256"
)

echo "DEB package ready in build/:"
ls -lh "$DEST_DEB"
