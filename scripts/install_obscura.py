#!/usr/bin/env python3
"""Download and checksum-verify the pinned Obscura browser release."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / "desktop" / "obscura"

OBSCURA_VERSION = "v0.2.9"

OBSCURA_ARTIFACTS: dict[str, dict[str, object]] = {
    "linux-x64": {
        "asset": "obscura-x86_64-linux.tar.gz",
        "url": f"https://github.com/h4ckf0r0day/obscura/releases/download/{OBSCURA_VERSION}/obscura-x86_64-linux.tar.gz",
        "sha256": "c96b3997f6a9993b113d3f680d4c0799583dace51bc6329803b34d9ec9c71b25",
        "binary": "obscura",
        "expected_files": ["obscura", "obscura-worker"],
        "executable_files": ["obscura", "obscura-worker"],
    },
    "windows-x64": {
        "asset": "obscura-x86_64-windows.zip",
        "url": f"https://github.com/h4ckf0r0day/obscura/releases/download/{OBSCURA_VERSION}/obscura-x86_64-windows.zip",
        "sha256": "3f0b770e5eee4aa2f3de8c0fff871cab47f5ec3c315312f7659b420acc9554e9",
        "binary": "obscura.exe",
        "expected_files": [
            "obscura.exe",
            "obscura-worker.exe",
            "vcruntime140.dll",
            "vcruntime140_1.dll",
        ],
        "executable_files": ["obscura.exe", "obscura-worker.exe"],
    },
}


def detect_target() -> str:
    if sys.platform == "win32":
        return "windows-x64"
    if sys.platform.startswith("linux"):
        return "linux-x64"
    raise RuntimeError(f"Unsupported host platform for Obscura bundling: {sys.platform}")


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def is_obscura_installed(dest: pathlib.Path, target: str) -> bool:
    spec = OBSCURA_ARTIFACTS[target]
    manifest_path = dest / ".obscura-manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if (
        manifest.get("version") != OBSCURA_VERSION
        or manifest.get("target") != target
        or manifest.get("sha256") != spec["sha256"]
    ):
        return False
    return all((dest / rel).is_file() for rel in spec["expected_files"])


def _safe_extract_tar(archive: pathlib.Path, out_dir: pathlib.Path) -> None:
    resolved_out = out_dir.resolve()
    with tarfile.open(archive, "r:gz") as tf:
        for member in tf.getmembers():
            member_path = (out_dir / member.name).resolve()
            if not str(member_path).startswith(str(resolved_out)):
                raise RuntimeError(f"Refusing unsafe archive member path: {member.name}")
            if member.issym() or member.islnk():
                raise RuntimeError(f"Refusing archive link entry: {member.name}")
        if hasattr(tarfile, "data_filter"):
            tf.extractall(out_dir, filter="data")
        else:
            tf.extractall(out_dir)


def _safe_extract_zip(archive: pathlib.Path, out_dir: pathlib.Path) -> None:
    resolved_out = out_dir.resolve()
    with zipfile.ZipFile(archive, "r") as zf:
        for info in zf.infolist():
            member_path = (out_dir / info.filename).resolve()
            if not str(member_path).startswith(str(resolved_out)):
                raise RuntimeError(f"Refusing unsafe archive member path: {info.filename}")
        zf.extractall(out_dir)


def ensure_obscura(
    target: str = "auto",
    dest: pathlib.Path = DEFAULT_DEST,
    *,
    force: bool = False,
) -> pathlib.Path:
    """Download, verify SHA-256 checksum, and install the pinned Obscura release."""
    resolved_target = detect_target() if target == "auto" else target
    if resolved_target not in OBSCURA_ARTIFACTS:
        raise ValueError(f"Unsupported Obscura target: {resolved_target}")

    spec = OBSCURA_ARTIFACTS[resolved_target]
    dest = dest.resolve()
    binary_path = dest / str(spec["binary"])
    if not force and is_obscura_installed(dest, resolved_target):
        return binary_path

    expected_sha256 = str(spec["sha256"]).lower()
    url = str(spec["url"])
    asset = str(spec["asset"])

    with tempfile.TemporaryDirectory(prefix="prism-obscura-dl-") as tmp_str:
        tmp_dir = pathlib.Path(tmp_str)
        archive_path = tmp_dir / asset
        extract_dir = tmp_dir / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        req = urllib.request.Request(url, headers={"User-Agent": "PrismSpace-Builder/1.0"})
        with urllib.request.urlopen(req, timeout=180) as resp, archive_path.open("wb") as out:
            shutil.copyfileobj(resp, out)

        actual_sha256 = _sha256_file(archive_path)
        if actual_sha256 != expected_sha256:
            raise RuntimeError(
                f"Obscura SHA-256 mismatch for {asset}: expected {expected_sha256}, got {actual_sha256}"
            )

        if asset.endswith(".tar.gz"):
            _safe_extract_tar(archive_path, extract_dir)
        elif asset.endswith(".zip"):
            _safe_extract_zip(archive_path, extract_dir)
        else:
            raise RuntimeError(f"Unsupported Obscura archive format: {asset}")

        for rel in spec["expected_files"]:
            if not (extract_dir / rel).is_file():
                raise RuntimeError(
                    f"Obscura archive {asset} missing expected file: {rel}"
                )

        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True, exist_ok=True)
        for item in extract_dir.iterdir():
            target_path = dest / item.name
            if item.is_dir():
                shutil.copytree(item, target_path)
            else:
                shutil.copy2(item, target_path)

        if sys.platform != "win32":
            for rel in spec["executable_files"]:
                exe = dest / rel
                if exe.exists():
                    exe.chmod(0o755)

        manifest = {
            "version": OBSCURA_VERSION,
            "target": resolved_target,
            "asset": asset,
            "sha256": expected_sha256,
            "files": list(spec["expected_files"]),
        }
        (dest / ".obscura-manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

    return binary_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Install pinned Obscura release binaries")
    parser.add_argument(
        "--target",
        default="auto",
        choices=["auto", *OBSCURA_ARTIFACTS.keys()],
    )
    parser.add_argument("--dest", type=pathlib.Path, default=DEFAULT_DEST)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    binary = ensure_obscura(target=args.target, dest=args.dest, force=args.force)
    print(f"Obscura {OBSCURA_VERSION} verified at {binary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
