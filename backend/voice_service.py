# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Local Speech Recognition (ASR) & Speech Synthesis (TTS) via sherpa-onnx.

All audio processing runs strictly in-memory on the local machine:
- Recordings and transcripts are never persisted to disk or logged by default.
- Models are NOT bundled inside installers; users explicitly trigger downloads
  from verified official k2-fsa/sherpa-onnx GitHub Releases with progress & cancel.
"""

from __future__ import annotations

import asyncio
import collections
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np

from runtime_paths import data_dir

MAX_AUDIO_SECONDS = 120
TARGET_ASR_SAMPLE_RATE = 16000
MAX_TTS_CHARS = 1800


class VoiceError(RuntimeError):
    """Base error for local voice runtime and model operations."""

    def __init__(self, message: str, *, code: str = "voice_error") -> None:
        super().__init__(message)
        self.code = code


class VoiceRuntimeUnavailableError(VoiceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="runtime_unavailable")


class VoiceModelMissingError(VoiceError):
    def __init__(self, message: str, *, code: str = "missing_model") -> None:
        super().__init__(message, code=code)


@dataclass(frozen=True)
class AsrModelSpec:
    id: str
    name: str
    architecture: str  # "streaming_transducer" | "whisper"
    languages: tuple[str, ...]
    streaming: bool
    size_mb: int
    license: str
    attribution: str
    download_url: str
    bundled: bool = False
    recommended: bool = False


@dataclass(frozen=True)
class TtsVoiceSpec:
    id: str
    model_id: str
    name: str
    language: str
    gender: str
    size_mb: int
    license: str
    attribution: str
    download_url: str
    sample_rate: int = 22050
    bundled: bool = False
    recommended: bool = False


@dataclass(frozen=True)
class KwsModelSpec:
    id: str
    name: str
    languages: tuple[str, ...]
    size_mb: int
    license: str
    attribution: str
    download_url: str
    supports_custom_phrases: bool = True
    bundled: bool = False
    recommended: bool = False


SUPPORTED_LANGUAGES: tuple[dict[str, str], ...] = (
    {"code": "en", "label": "English (US)"},
    {"code": "es", "label": "Spanish"},
    {"code": "fr", "label": "French"},
    {"code": "de", "label": "German"},
)

ASR_MODEL_CATALOG: tuple[AsrModelSpec, ...] = (
    AsrModelSpec(
        id="sherpa-onnx-streaming-zipformer-en-20M-2023-02-17",
        name="Streaming Zipformer English 20M",
        architecture="streaming_transducer",
        languages=("en",),
        streaming=True,
        size_mb=128,
        license="Apache-2.0",
        attribution="k2-fsa / Icefall LibriSpeech streaming Zipformer-Transducer (Apache-2.0)",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
            "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17.tar.bz2"
        ),
        bundled=False,
        recommended=True,
    ),
    AsrModelSpec(
        id="sherpa-onnx-whisper-tiny",
        name="Whisper Tiny Multilingual",
        architecture="whisper",
        languages=("en", "es", "fr", "de"),
        streaming=False,
        size_mb=116,
        license="MIT",
        attribution="OpenAI Whisper Tiny exported for sherpa-onnx ONNX Runtime (MIT)",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
            "sherpa-onnx-whisper-tiny.tar.bz2"
        ),
        bundled=False,
        recommended=False,
    ),
)

TTS_VOICE_CATALOG: tuple[TtsVoiceSpec, ...] = (
    TtsVoiceSpec(
        id="kristin",
        model_id="vits-piper-en_US-kristin-medium",
        name="Kristin (Female-sounding · US English)",
        language="en",
        gender="female",
        size_mb=67,
        license="Public Domain",
        attribution="LibriVox public-domain recordings / Rhasspy Piper en_US-kristin-medium",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "vits-piper-en_US-kristin-medium.tar.bz2"
        ),
        sample_rate=22050,
        bundled=False,
        recommended=True,
    ),
    TtsVoiceSpec(
        id="joe",
        model_id="vits-piper-en_US-joe-medium",
        name="Joe (Male-sounding · US English)",
        language="en",
        gender="male",
        size_mb=67,
        license="CC0-1.0",
        attribution="OHF-Voice CC0 dataset / Rhasspy Piper en_US-joe-medium",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "vits-piper-en_US-joe-medium.tar.bz2"
        ),
        sample_rate=22050,
        bundled=False,
        recommended=True,
    ),
    TtsVoiceSpec(
        id="amy",
        model_id="vits-piper-en_US-amy-low",
        name="Amy (Female-sounding · US English)",
        language="en",
        gender="female",
        size_mb=67,
        license="CC-BY-SA-4.0",
        attribution="MycroftAI mimic3-voices (CC BY-SA 4.0) / Rhasspy Piper en_US-amy-low",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "vits-piper-en_US-amy-low.tar.bz2"
        ),
        sample_rate=16000,
        bundled=False,
        recommended=False,
    ),
    TtsVoiceSpec(
        id="davefx",
        model_id="vits-piper-es_ES-davefx-medium",
        name="Davefx (Male-sounding · Spanish)",
        language="es",
        gender="male",
        size_mb=67,
        license="CC0-1.0",
        attribution="OHF-Voice CC0 dataset / Rhasspy Piper es_ES-davefx-medium",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "vits-piper-es_ES-davefx-medium.tar.bz2"
        ),
        sample_rate=22050,
        bundled=False,
        recommended=True,
    ),
    TtsVoiceSpec(
        id="siwis",
        model_id="vits-piper-fr_FR-siwis-medium",
        name="Siwis (Female-sounding · French)",
        language="fr",
        gender="female",
        size_mb=67,
        license="CC-BY-4.0",
        attribution="SIWIS / Edinburgh DataShare 10283/2353 (CC BY 4.0) / Piper fr_FR-siwis-medium",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "vits-piper-fr_FR-siwis-medium.tar.bz2"
        ),
        sample_rate=22050,
        bundled=False,
        recommended=True,
    ),
    TtsVoiceSpec(
        id="thorsten",
        model_id="vits-piper-de_DE-thorsten-medium",
        name="Thorsten (Male-sounding · German)",
        language="de",
        gender="male",
        size_mb=67,
        license="CC0-1.0",
        attribution="Thorsten-Voice (CC0-1.0) / Rhasspy Piper de_DE-thorsten-medium",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
            "vits-piper-de_DE-thorsten-medium.tar.bz2"
        ),
        sample_rate=22050,
        bundled=False,
        recommended=True,
    ),
)

EXCLUDED_VOICE_NOTICE = (
    "Note on voice licensing: Piper's en_US-ryan voice uses the Kaggle RyanSpeech dataset "
    "(CC BY-NC-SA 4.0 Non-Commercial) and is intentionally omitted. Joe (CC0-1.0) and "
    "Kristin (Public Domain) provide permissive male- and female-sounding English voices; "
    "Amy (CC BY-SA 4.0) is available strictly as an optional user-initiated download."
)

KWS_MODEL_CATALOG: tuple[KwsModelSpec, ...] = (
    KwsModelSpec(
        id="sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01",
        name="Zipformer Keyword Spotter English 3.3M",
        languages=("en",),
        size_mb=17,
        license="Apache-2.0",
        attribution="k2-fsa / Icefall GigaSpeech XL streaming Zipformer KWS 3.3M (Apache-2.0)",
        download_url=(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
            "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2"
        ),
        supports_custom_phrases=True,
        bundled=False,
        recommended=True,
    ),
)

_ASR_BY_ID = {spec.id: spec for spec in ASR_MODEL_CATALOG}
_TTS_BY_ID = {spec.id: spec for spec in TTS_VOICE_CATALOG}
_TTS_BY_MODEL_ID = {spec.model_id: spec for spec in TTS_VOICE_CATALOG}
_KWS_BY_ID = {spec.id: spec for spec in KWS_MODEL_CATALOG}

PERSONAPLEX_MODEL_SPEC: dict[str, Any] = {
    "id": "nvidia/personaplex-7b-v1",
    "folder_name": "nvidia--personaplex-7b-v1",
    "name": "NVIDIA PersonaPlex-7B (Two-Way Full-Duplex)",
    "repo_id": "nvidia/personaplex-7b-v1",
    "hf_url": "https://huggingface.co/nvidia/personaplex-7b-v1",
    "github_url": "https://github.com/NVIDIA/personaplex",
    "size_mb": 15400,
    "license": "NVIDIA Open Model License",
    "requires_hf_license_acceptance": True,
    "hardware_note": (
        "Full-duplex two-way speech-to-speech (~15.4 GB weights). "
        "Recommended: 16GB+ VRAM NVIDIA GPU with Moshi server (`python -m moshi.server`); CPU offload is significantly slower."
    ),
    "files": (
        "config.json",
        "tokenizer_spm_32k_3.model",
        "tokenizer-e351c8d8-checkpoint125.safetensors",
        "model.safetensors",
        "voices.tgz",
    ),
    "default_url": "http://localhost:8998",
}

_recognizer_cache: dict[tuple[str, str, str], Any] = {}
_tts_cache: dict[tuple[str, str], Any] = {}
_install_jobs: dict[str, dict[str, Any]] = {}
_install_tasks: dict[str, asyncio.Task[None]] = {}


def _import_sherpa_onnx():
    try:
        import sherpa_onnx  # type: ignore

        return sherpa_onnx
    except Exception as exc:
        raise VoiceRuntimeUnavailableError(
            f"sherpa-onnx runtime is not available on this installation: {exc}"
        ) from exc


def resolve_voice_models_dir(custom_dir: Optional[str] = None) -> Path:
    raw = (custom_dir or "").strip() or os.environ.get("PRISM_VOICE_MODELS_DIR", "").strip()
    if raw:
        base = Path(raw).expanduser()
    else:
        base = data_dir() / "voice-models"
    return base


def _find_first(root: Path, patterns: tuple[str, ...]) -> Optional[Path]:
    for pat in patterns:
        matches = sorted(root.rglob(pat))
        if matches:
            return matches[0]
    return None


def find_asr_model_files(asr_id: str, models_dir: Path) -> Optional[dict[str, Any]]:
    spec = _ASR_BY_ID.get(asr_id)
    if not spec:
        return None
    root = models_dir / "asr" / spec.id
    if not root.is_dir():
        return None

    if spec.architecture == "streaming_transducer":
        encoder = _find_first(root, ("*encoder*.int8.onnx", "*encoder*.onnx"))
        decoder = _find_first(root, ("*decoder*.int8.onnx", "*decoder*.onnx"))
        joiner = _find_first(root, ("*joiner*.int8.onnx", "*joiner*.onnx"))
        tokens = _find_first(root, ("tokens.txt", "*tokens*.txt"))
        if not (encoder and decoder and joiner and tokens):
            return None
        return {
            "spec": spec,
            "root": str(root),
            "encoder": str(encoder),
            "decoder": str(decoder),
            "joiner": str(joiner),
            "tokens": str(tokens),
        }

    if spec.architecture == "whisper":
        encoder = _find_first(root, ("*encoder*.int8.onnx", "*encoder*.onnx"))
        decoder = _find_first(root, ("*decoder*.int8.onnx", "*decoder*.onnx"))
        tokens = _find_first(root, ("*tokens*.txt", "tokens.txt"))
        if not (encoder and decoder and tokens):
            return None
        return {
            "spec": spec,
            "root": str(root),
            "encoder": str(encoder),
            "decoder": str(decoder),
            "tokens": str(tokens),
        }

    return None


def resolve_tts_spec(voice_or_model_id: Optional[str]) -> Optional[TtsVoiceSpec]:
    key = (voice_or_model_id or "kristin").strip().lower()
    if key in _TTS_BY_ID:
        return _TTS_BY_ID[key]
    return _TTS_BY_MODEL_ID.get((voice_or_model_id or "").strip())


def find_tts_voice_files(voice_or_model_id: Optional[str], models_dir: Path) -> Optional[dict[str, Any]]:
    spec = resolve_tts_spec(voice_or_model_id)
    if not spec:
        return None
    root = models_dir / "tts" / spec.model_id
    if not root.is_dir():
        return None
    onnx_file = _find_first(root, ("*.onnx",))
    tokens_file = _find_first(root, ("tokens.txt",))
    espeak_dirs = sorted(p for p in root.rglob("espeak-ng-data") if p.is_dir())
    if not (onnx_file and tokens_file and espeak_dirs):
        return None
    return {
        "spec": spec,
        "root": str(root),
        "model": str(onnx_file),
        "tokens": str(tokens_file),
        "data_dir": str(espeak_dirs[0]),
    }


def find_kws_model_files(kws_id: Optional[str], models_dir: Path) -> Optional[dict[str, Any]]:
    target_id = (kws_id or "").strip() or KWS_MODEL_CATALOG[0].id
    spec = _KWS_BY_ID.get(target_id)
    if not spec:
        return None
    root = models_dir / "kws" / spec.id
    if not root.is_dir():
        return None

    # Prefer int8 quantized ONNX artifacts (~5 MB total) for minimal CPU & RAM overhead
    encoder = _find_first(root, ("*encoder*.int8.onnx", "*encoder*.onnx"))
    decoder = _find_first(root, ("*decoder*.int8.onnx", "*decoder*.onnx"))
    joiner = _find_first(root, ("*joiner*.int8.onnx", "*joiner*.onnx"))
    tokens = _find_first(root, ("tokens.txt", "*tokens*.txt"))
    if not (encoder and decoder and joiner and tokens):
        return None
    return {
        "spec": spec,
        "root": str(root),
        "encoder": str(encoder),
        "decoder": str(decoder),
        "joiner": str(joiner),
        "tokens": str(tokens),
    }


def encode_wake_phrase_bpe(phrase: str, tokens_path: Path) -> list[str]:
    """Encode an English wake phrase into subword pieces present in tokens.txt."""
    clean = re.sub(r"[^A-Za-z0-9'\s]+", " ", (phrase or "").strip()).strip().upper()
    if not clean:
        raise VoiceError("Wake phrase cannot be empty.", code="invalid_phrase")

    vocab: set[str] = set()
    with open(tokens_path, "r", encoding="utf-8") as fh:
        for line in fh:
            parts = line.strip().split()
            if parts:
                vocab.add(parts[0])

    pieces: list[str] = []
    for word in clean.split():
        prefixed = f"\u2581{word}"
        n = len(prefixed)
        dp: list[Optional[list[str]]] = [None] * (n + 1)
        dp[n] = []
        for i in range(n - 1, -1, -1):
            best: Optional[list[str]] = None
            for j in range(n, i, -1):
                sub = prefixed[i:j]
                if sub in vocab and dp[j] is not None:
                    cand = [sub] + dp[j]  # type: ignore[operator]
                    if best is None or len(cand) < len(best):
                        best = cand
            dp[i] = best
        if dp[0] is None:
            raise VoiceError(
                f"Wake phrase word '{word}' cannot be represented by the KWS model vocabulary.",
                code="invalid_phrase",
            )
        pieces.extend(dp[0])
    return pieces


def find_personaplex_files(models_dir: Path) -> Optional[dict[str, Any]]:
    root = models_dir / "personaplex" / PERSONAPLEX_MODEL_SPEC["folder_name"]
    if not root.is_dir():
        return None
    weights = root / "model.safetensors"
    config = root / "config.json"
    if not (weights.is_file() and config.is_file()):
        return None
    if weights.stat().st_size <= 0:
        return None
    return {
        "root": str(root),
        "weights": str(weights),
        "config": str(config),
        "files_present": sorted(p.name for p in root.iterdir() if p.is_file()),
    }


def check_personaplex_status(
    *,
    server_url: Optional[str] = None,
    custom_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Return honest on-disk weight status, Python/GPU runtime readiness, and local Moshi server probe."""
    models_dir = resolve_voice_models_dir(custom_dir)
    installed_files = find_personaplex_files(models_dir)
    base_url = (server_url or PERSONAPLEX_MODEL_SPEC["default_url"]).strip().rstrip("/") or PERSONAPLEX_MODEL_SPEC["default_url"]

    moshi_installed = importlib.util.find_spec("moshi") is not None
    torch_installed = importlib.util.find_spec("torch") is not None
    cuda_available = False
    if torch_installed:
        try:
            import torch  # type: ignore

            cuda_available = bool(torch.cuda.is_available())
        except Exception:
            cuda_available = False

    server_reachable = False
    server_error: Optional[str] = None
    try:
        with httpx.Client(timeout=1.2) as client:
            resp = client.get(base_url)
            server_reachable = resp.status_code < 500
    except Exception as exc:
        server_error = str(exc)

    return {
        **PERSONAPLEX_MODEL_SPEC,
        "files": list(PERSONAPLEX_MODEL_SPEC["files"]),
        "installed": installed_files is not None,
        "installed_path": installed_files["root"] if installed_files else None,
        "files_present": installed_files["files_present"] if installed_files else [],
        "moshi_installed": moshi_installed,
        "torch_installed": torch_installed,
        "cuda_available": cuda_available,
        "server_url": base_url,
        "server_reachable": server_reachable,
        "server_error": None if server_reachable else server_error,
    }


def build_keywords_lines(phrase: str, tokens_path: Path) -> list[str]:
    """Build sherpa-onnx keywords.txt lines for the configured wake phrase."""
    clean = re.sub(r"\s+", " ", (phrase or "Prism").strip()) or "Prism"
    label = re.sub(r"[^A-Za-z0-9_-]+", "", clean) or "Prism"
    primary = encode_wake_phrase_bpe(clean, tokens_path)
    lines = [" ".join(primary) + f" @{label}"]
    # For the default "Prism" wake word, include multiple BPE segmentations so
    # standalone "Prism", "Hey Prism", "Hello Prism", and soft endings match reliably.
    if clean.lower() == "prism":
        vocab: set[str] = set()
        with open(tokens_path, "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split()
                if parts:
                    vocab.add(parts[0])
        candidates = (
            ["\u2581P", "R", "IS", "M"],
            ["\u2581P", "R", "I", "S", "M"],
            ["\u2581P", "RI", "S", "M"],
            ["\u2581PR", "IS", "M"],
            ["\u2581P", "RI", "Z", "M"],
            ["\u2581P", "R", "I", "Z", "M"],
        )
        for cand in candidates:
            if all(tok in vocab for tok in cand):
                alt_line = " ".join(cand) + f" @{label}"
                if alt_line not in lines:
                    lines.append(alt_line)
    return lines


def sensitivity_to_kws_params(sensitivity: float) -> tuple[float, float]:
    """Map UI sensitivity [0.1..1.0] to (keywords_score, keywords_threshold)."""
    s = max(0.1, min(1.0, float(sensitivity if sensitivity is not None else 0.6)))
    score = round(1.4 + s * 1.1, 2)
    threshold = round(0.24 - s * 0.14, 3)
    return score, threshold


def get_voice_status(
    custom_dir: Optional[str] = None,
    *,
    personaplex_url: Optional[str] = None,
) -> dict[str, Any]:
    """Return sherpa-onnx runtime availability, licenses, and installed model status."""
    models_dir = resolve_voice_models_dir(custom_dir)
    runtime_ok = True
    runtime_version: Optional[str] = None
    runtime_error: Optional[str] = None
    try:
        sherpa_onnx = _import_sherpa_onnx()
        runtime_version = getattr(sherpa_onnx, "__version__", None) or "installed"
    except VoiceRuntimeUnavailableError as exc:
        runtime_ok = False
        runtime_error = str(exc)

    asr_models = []
    for spec in ASR_MODEL_CATALOG:
        files = find_asr_model_files(spec.id, models_dir)
        item = asdict(spec)
        item["installed"] = files is not None
        asr_models.append(item)

    tts_voices = []
    for spec in TTS_VOICE_CATALOG:
        files = find_tts_voice_files(spec.id, models_dir)
        item = asdict(spec)
        item["installed"] = files is not None
        tts_voices.append(item)

    kws_models = []
    for spec in KWS_MODEL_CATALOG:
        files = find_kws_model_files(spec.id, models_dir)
        item = asdict(spec)
        item["installed"] = files is not None
        kws_models.append(item)

    return {
        "runtime": {
            "name": "sherpa-onnx",
            "license": "Apache-2.0",
            "available": runtime_ok,
            "version": runtime_version,
            "error": runtime_error,
        },
        "models_dir": str(models_dir),
        "interaction_mode": "turn_based",
        "interaction_note": (
            "Turn-based local voice assistant: say 'Prism' (when wake word is enabled), press your "
            "shortcut, or click speak. sherpa-onnx transcribes locally, the selected agent responds, "
            "and sherpa-onnx synthesizes speech locally."
        ),
        "privacy_note": (
            "Wake-word detection, recordings, and speech synthesis run locally on your device in temporary "
            "memory and are not saved to disk by default. Recognized transcripts are sent to your selected "
            "agent provider (and stay offline only with local Ollama)."
        ),
        "excluded_voice_notice": EXCLUDED_VOICE_NOTICE,
        "languages": list(SUPPORTED_LANGUAGES),
        "asr_models": asr_models,
        "tts_voices": tts_voices,
        "kws_models": kws_models,
        "personaplex": check_personaplex_status(server_url=personaplex_url, custom_dir=custom_dir),
        "wake_word": get_wake_word_service().get_status(),
    }


def _safe_extract_tar_bz2(archive_path: Path, dest_dir: Path) -> None:
    """Safely extract a .tar.bz2 archive while blocking path traversal and symlink escapes."""
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    resolved_dest = dest_dir.resolve()

    with tarfile.open(archive_path, "r:bz2") as tf:
        members = tf.getmembers()
        for member in members:
            member_path = Path(member.name)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise VoiceError(f"Unsafe archive entry rejected: {member.name}", code="unsafe_archive")
            if member.issym() or member.islnk():
                raise VoiceError(f"Unsupported symlink entry in archive: {member.name}", code="unsafe_archive")
            target_path = (dest_dir / member_path).resolve()
            if not str(target_path).startswith(str(resolved_dest)):
                raise VoiceError(f"Archive path escapes destination: {member.name}", code="unsafe_archive")
        tf.extractall(dest_dir)


def get_voice_install_job(job_id: str) -> Optional[dict[str, Any]]:
    job = _install_jobs.get(job_id)
    return dict(job) if job else None


async def cancel_voice_model_install(job_id: str) -> Optional[dict[str, Any]]:
    job = _install_jobs.get(job_id)
    if not job:
        return None
    job["cancelled"] = True
    job["status"] = "cancelled"
    job["done"] = True
    task = _install_tasks.get(job_id)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    return dict(job)


async def start_voice_model_install(
    kind: str,
    item_id: str,
    *,
    custom_dir: Optional[str] = None,
    hf_token: Optional[str] = None,
) -> dict[str, Any]:
    """Start an explicit user-triggered download & extraction for voice/PersonaPlex models."""
    clean_kind = (kind or "").strip().lower()
    if clean_kind == "personaplex":
        models_dir = resolve_voice_models_dir(custom_dir)
        target_dir = models_dir / "personaplex" / PERSONAPLEX_MODEL_SPEC["folder_name"]
        label = PERSONAPLEX_MODEL_SPEC["name"]
        job_id = f"voice-dl-{uuid.uuid4().hex[:12]}"
        job: dict[str, Any] = {
            "job_id": job_id,
            "kind": "personaplex",
            "item_id": PERSONAPLEX_MODEL_SPEC["id"],
            "model_id": PERSONAPLEX_MODEL_SPEC["folder_name"],
            "label": label,
            "status": "starting",
            "phase": f"Preparing {label} download...",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0,
            "done": False,
            "cancelled": False,
            "error": None,
        }
        _install_jobs[job_id] = job
        clean_token = (hf_token or "").strip()

        async def _pplex_runner() -> None:
            staging_dir = models_dir / "personaplex" / f".staging-pplex-{uuid.uuid4().hex[:6]}"
            try:
                models_dir.mkdir(parents=True, exist_ok=True)
                staging_dir.mkdir(parents=True, exist_ok=True)
                headers = {"User-Agent": "PrismSpace/0.1.2"}
                if clean_token:
                    headers["Authorization"] = f"Bearer {clean_token}"

                files: tuple[str, ...] = tuple(PERSONAPLEX_MODEL_SPEC["files"])
                file_sizes: dict[str, int] = {}
                async with httpx.AsyncClient(
                    follow_redirects=True,
                    timeout=httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=10.0),
                ) as client:
                    for fname in files:
                        url = f"https://huggingface.co/{PERSONAPLEX_MODEL_SPEC['repo_id']}/resolve/main/{fname}"
                        head = await client.head(url, headers=headers)
                        if head.status_code in (401, 403):
                            raise VoiceError(
                                "NVIDIA PersonaPlex-7B requires accepting the license at "
                                "https://huggingface.co/nvidia/personaplex-7b-v1 and providing a Hugging Face token.",
                                code="hf_auth_required",
                            )
                        file_sizes[fname] = int(head.headers.get("content-length") or 0)

                    total_all = sum(file_sizes.values())
                    job["total_bytes"] = total_all
                    job["status"] = "downloading"
                    downloaded_all = 0

                    for idx, fname in enumerate(files, start=1):
                        if job.get("cancelled"):
                            raise asyncio.CancelledError()
                        job["phase"] = f"Downloading {fname} ({idx}/{len(files)})..."
                        url = f"https://huggingface.co/{PERSONAPLEX_MODEL_SPEC['repo_id']}/resolve/main/{fname}"
                        dest_file = staging_dir / fname
                        async with client.stream("GET", url, headers=headers) as resp:
                            if resp.status_code in (401, 403):
                                raise VoiceError(
                                    "NVIDIA PersonaPlex-7B requires accepting the license at "
                                    "https://huggingface.co/nvidia/personaplex-7b-v1 and providing a Hugging Face token.",
                                    code="hf_auth_required",
                                )
                            if not resp.is_success:
                                raise VoiceError(
                                    f"Failed to download {fname} (HTTP {resp.status_code}).",
                                    code="download_failed",
                                )
                            with open(dest_file, "wb") as out_f:
                                async for chunk in resp.aiter_bytes(chunk_size=262144):
                                    if job.get("cancelled"):
                                        raise asyncio.CancelledError()
                                    out_f.write(chunk)
                                    downloaded_all += len(chunk)
                                    job["downloaded_bytes"] = downloaded_all
                                    if total_all > 0:
                                        job["percent"] = int(min(99, round((downloaded_all / total_all) * 99)))
                                    else:
                                        job["percent"] = int(min(99, round((idx / len(files)) * 95)))

                if target_dir.exists():
                    await asyncio.to_thread(shutil.rmtree, target_dir, True)
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(shutil.move, str(staging_dir), str(target_dir))

                if find_personaplex_files(models_dir) is None:
                    raise VoiceError(
                        "Downloaded PersonaPlex files are incomplete (missing model.safetensors or config.json).",
                        code="invalid_archive",
                    )
                job["status"] = "completed"
                job["phase"] = "Ready"
                job["percent"] = 100
                job["done"] = True
            except asyncio.CancelledError:
                job["cancelled"] = True
                job["status"] = "cancelled"
                job["phase"] = "Cancelled"
                job["done"] = True
            except Exception as exc:
                job["status"] = "error"
                job["phase"] = "Failed"
                job["error"] = str(exc)
                job["done"] = True
            finally:
                if staging_dir.exists():
                    await asyncio.to_thread(shutil.rmtree, staging_dir, True)
                _install_tasks.pop(job_id, None)

        _install_tasks[job_id] = asyncio.create_task(_pplex_runner())
        return dict(job)

    if clean_kind == "asr":
        spec = _ASR_BY_ID.get(item_id)
        if not spec:
            raise VoiceError(f"Unknown ASR model: {item_id}", code="unknown_model")
        folder_name = spec.id
        url = spec.download_url
        label = spec.name
    elif clean_kind == "tts":
        spec = resolve_tts_spec(item_id)
        if not spec:
            raise VoiceError(f"Unknown TTS voice: {item_id}", code="unknown_model")
        folder_name = spec.model_id
        url = spec.download_url
        label = spec.name
    elif clean_kind == "kws":
        spec = _KWS_BY_ID.get(item_id)
        if not spec:
            raise VoiceError(f"Unknown wake-word model: {item_id}", code="unknown_model")
        folder_name = spec.id
        url = spec.download_url
        label = spec.name
    else:
        raise VoiceError(f"Unsupported model kind: {kind}", code="invalid_kind")

    models_dir = resolve_voice_models_dir(custom_dir)
    target_dir = models_dir / clean_kind / folder_name
    job_id = f"voice-dl-{uuid.uuid4().hex[:12]}"
    job: dict[str, Any] = {
        "job_id": job_id,
        "kind": clean_kind,
        "item_id": item_id,
        "model_id": folder_name,
        "label": label,
        "status": "starting",
        "phase": f"Downloading {label}...",
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "percent": 0,
        "done": False,
        "cancelled": False,
        "error": None,
    }
    _install_jobs[job_id] = job

    async def _runner() -> None:
        tmp_file: Optional[Path] = None
        try:
            models_dir.mkdir(parents=True, exist_ok=True)
            fd, raw_tmp = tempfile.mkstemp(prefix="prism-voice-", suffix=".tar.bz2", dir=str(models_dir))
            os.close(fd)
            tmp_file = Path(raw_tmp)

            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=10.0),
            ) as client:
                async with client.stream("GET", url) as resp:
                    if not resp.is_success:
                        raise VoiceError(
                            f"Download failed with HTTP {resp.status_code} for {label}.",
                            code="download_failed",
                        )
                    total = int(resp.headers.get("content-length") or 0)
                    job["total_bytes"] = total
                    job["status"] = "downloading"
                    downloaded = 0
                    with open(tmp_file, "wb") as out_f:
                        async for chunk in resp.aiter_bytes(chunk_size=131072):
                            if job.get("cancelled"):
                                raise asyncio.CancelledError()
                            out_f.write(chunk)
                            downloaded += len(chunk)
                            job["downloaded_bytes"] = downloaded
                            if total > 0:
                                job["percent"] = int(min(95, round((downloaded / total) * 95)))

            if job.get("cancelled"):
                raise asyncio.CancelledError()

            job["status"] = "extracting"
            job["phase"] = f"Extracting {label}..."
            job["percent"] = 96
            staging_dir = models_dir / clean_kind / f".staging-{folder_name}-{uuid.uuid4().hex[:6]}"
            await asyncio.to_thread(_safe_extract_tar_bz2, tmp_file, staging_dir)

            if target_dir.exists():
                await asyncio.to_thread(shutil.rmtree, target_dir, True)
            target_dir.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.move, str(staging_dir), str(target_dir))

            verified = (
                find_asr_model_files(folder_name, models_dir)
                if clean_kind == "asr"
                else (
                    find_tts_voice_files(item_id, models_dir)
                    if clean_kind == "tts"
                    else find_kws_model_files(folder_name, models_dir)
                )
            )
            if verified is None:
                await asyncio.to_thread(shutil.rmtree, target_dir, True)
                raise VoiceError(
                    f"Extracted archive for {label} did not contain required sherpa-onnx model files.",
                    code="invalid_archive",
                )

            _recognizer_cache.clear()
            _tts_cache.clear()
            job["status"] = "completed"
            job["phase"] = "Ready"
            job["percent"] = 100
            job["done"] = True
        except asyncio.CancelledError:
            job["cancelled"] = True
            job["status"] = "cancelled"
            job["phase"] = "Cancelled"
            job["done"] = True
        except Exception as exc:
            job["status"] = "error"
            job["phase"] = "Failed"
            job["error"] = str(exc)
            job["done"] = True
        finally:
            if tmp_file is not None and tmp_file.exists():
                try:
                    tmp_file.unlink()
                except OSError:
                    pass
            _install_tasks.pop(job_id, None)

    _install_tasks[job_id] = asyncio.create_task(_runner())
    return dict(job)


def delete_voice_model(kind: str, item_id: str, *, custom_dir: Optional[str] = None) -> bool:
    clean_kind = (kind or "").strip().lower()
    if clean_kind == "asr":
        spec = _ASR_BY_ID.get(item_id)
        folder_name = spec.id if spec else item_id
    elif clean_kind == "tts":
        spec = resolve_tts_spec(item_id)
        folder_name = spec.model_id if spec else item_id
    elif clean_kind == "kws":
        get_wake_word_service().stop()
        spec = _KWS_BY_ID.get(item_id)
        folder_name = spec.id if spec else item_id
    elif clean_kind == "personaplex":
        folder_name = PERSONAPLEX_MODEL_SPEC["folder_name"]
    else:
        return False

    models_dir = resolve_voice_models_dir(custom_dir)
    target = models_dir / clean_kind / folder_name
    _recognizer_cache.clear()
    _tts_cache.clear()
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
        return True
    return False


def decode_wav_mono_float32(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    """Decode WAV bytes in memory to mono float32 samples normalized to [-1, 1] at 16 kHz."""
    if not wav_bytes:
        raise VoiceError("Audio recording is empty.", code="empty_audio")
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
    except wave.Error as exc:
        raise VoiceError(f"Unsupported audio format (expected PCM WAV): {exc}", code="invalid_audio") from exc

    if sample_rate <= 0 or n_frames <= 0:
        raise VoiceError("Audio recording contains no samples.", code="empty_audio")
    if n_frames / float(sample_rate) > MAX_AUDIO_SECONDS:
        raise VoiceError(
            f"Audio exceeds the {MAX_AUDIO_SECONDS}-second turn limit.",
            code="audio_too_long",
        )

    if sampwidth == 2:
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        pcm = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sampwidth == 1:
        pcm = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise VoiceError(f"Unsupported WAV sample width: {sampwidth * 8}-bit", code="invalid_audio")

    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)

    if sample_rate != TARGET_ASR_SAMPLE_RATE:
        target_len = max(1, int(round(len(pcm) * TARGET_ASR_SAMPLE_RATE / float(sample_rate))))
        src_x = np.linspace(0.0, 1.0, num=len(pcm), endpoint=False)
        dst_x = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
        pcm = np.interp(dst_x, src_x, pcm).astype(np.float32)
        sample_rate = TARGET_ASR_SAMPLE_RATE

    return np.clip(pcm, -1.0, 1.0).astype(np.float32), sample_rate


def encode_wav_mono_pcm16(samples: np.ndarray | list[float], sample_rate: int) -> bytes:
    """Encode normalized float32 audio samples into in-memory 16-bit mono WAV bytes."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        raise VoiceError("TTS generated empty audio.", code="tts_empty")
    pcm16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _get_or_load_recognizer(asr_model_id: str, language: str, models_dir: Path) -> tuple[Any, AsrModelSpec]:
    files = find_asr_model_files(asr_model_id, models_dir)
    if not files:
        spec = _ASR_BY_ID.get(asr_model_id)
        name = spec.name if spec else asr_model_id
        raise VoiceModelMissingError(
            f"Speech recognition model '{name}' is not installed. Download it in Settings -> Voice Assistant.",
            code="missing_asr_model",
        )
    spec = files["spec"]
    sherpa_onnx = _import_sherpa_onnx()

    lang_key = (language or "en").strip().lower()
    if lang_key not in spec.languages:
        lang_key = spec.languages[0]

    cache_key = (spec.id, lang_key, str(models_dir))
    cached = _recognizer_cache.get(cache_key)
    if cached is not None:
        return cached, spec

    if spec.architecture == "streaming_transducer":
        recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=files["tokens"],
            encoder=files["encoder"],
            decoder=files["decoder"],
            joiner=files["joiner"],
            num_threads=2,
            sample_rate=TARGET_ASR_SAMPLE_RATE,
            feature_dim=80,
            decoding_method="greedy_search",
            provider="cpu",
        )
    elif spec.architecture == "whisper":
        recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=files["encoder"],
            decoder=files["decoder"],
            tokens=files["tokens"],
            language=lang_key,
            task="transcribe",
            num_threads=2,
            provider="cpu",
        )
    else:
        raise VoiceError(f"Unsupported ASR architecture: {spec.architecture}", code="unsupported_model")

    _recognizer_cache[cache_key] = recognizer
    return recognizer, spec


def transcribe_audio_bytes(
    wav_bytes: bytes,
    *,
    asr_model_id: str = "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17",
    language: str = "en",
    custom_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Transcribe an in-memory WAV recording locally with sherpa-onnx without saving anything."""
    models_dir = resolve_voice_models_dir(custom_dir)
    recognizer, spec = _get_or_load_recognizer(asr_model_id, language, models_dir)
    samples, sample_rate = decode_wav_mono_float32(wav_bytes)

    if spec.architecture == "streaming_transducer":
        stream = recognizer.create_stream()
        chunk_size = int(sample_rate * 0.1)  # 100ms streaming chunks
        for idx in range(0, len(samples), chunk_size):
            stream.accept_waveform(sample_rate, samples[idx : idx + chunk_size])
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
        # Trailing silence padding helps flush final word boundaries cleanly
        stream.accept_waveform(sample_rate, np.zeros(int(sample_rate * 0.4), dtype=np.float32))
        stream.input_finished()
        while recognizer.is_ready(stream):
            recognizer.decode_stream(stream)
        result = recognizer.get_result_all(stream)
        text = str(getattr(result, "text", result) or "").strip()
    else:
        stream = recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        recognizer.decode_stream(stream)
        text = str(getattr(stream.result, "text", "") or "").strip()

    return {
        "text": text,
        "language": language,
        "model_id": spec.id,
        "runtime": "sherpa-onnx",
        "streaming": spec.streaming,
        "local": True,
        "requires_api_key": False,
    }


def clean_text_for_tts(text: str) -> str:
    """Normalize markdown agent replies into concise spoken prose."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    cleaned = re.sub(r"```[\s\S]*?```", " Code block omitted. ", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"[*_~]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > MAX_TTS_CHARS:
        cleaned = cleaned[:MAX_TTS_CHARS].rsplit(" ", 1)[0] + "."
    return cleaned


def _get_or_load_tts(voice: Optional[str], models_dir: Path) -> tuple[Any, TtsVoiceSpec]:
    files = find_tts_voice_files(voice, models_dir)
    if not files:
        spec = resolve_tts_spec(voice)
        name = spec.name if spec else str(voice or "kristin")
        raise VoiceModelMissingError(
            f"Text-to-speech voice '{name}' is not installed. Download it in Settings -> Voice Assistant.",
            code="missing_tts_model",
        )
    spec = files["spec"]
    sherpa_onnx = _import_sherpa_onnx()

    cache_key = (spec.model_id, str(models_dir))
    cached = _tts_cache.get(cache_key)
    if cached is not None:
        return cached, spec

    tts_config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=files["model"],
                tokens=files["tokens"],
                data_dir=files["data_dir"],
            ),
            provider="cpu",
            num_threads=2,
        ),
        max_num_sentences=1,
    )
    if not tts_config.validate():
        raise VoiceError(f"Invalid TTS model configuration for {spec.name}.", code="invalid_tts_config")

    tts = sherpa_onnx.OfflineTts(tts_config)
    _tts_cache[cache_key] = tts
    return tts, spec


def _version_at_least(version_str: Optional[str], minimum: tuple[int, ...]) -> bool:
    parts = [int(p) for p in re.findall(r"\d+", str(version_str or ""))[: len(minimum)]]
    while len(parts) < len(minimum):
        parts.append(0)
    return tuple(parts) >= minimum


def synthesize_speech_wav(
    text: str,
    *,
    voice: str = "kristin",
    speed: float = 1.0,
    custom_dir: Optional[str] = None,
) -> tuple[bytes, TtsVoiceSpec]:
    """Synthesize spoken WAV audio in memory using sherpa-onnx without saving anything."""
    spoken = clean_text_for_tts(text)
    if not spoken:
        raise VoiceError("No spoken text was provided for speech synthesis.", code="empty_text")
    clamped_speed = max(0.5, min(2.0, float(speed or 1.0)))
    models_dir = resolve_voice_models_dir(custom_dir)
    tts, spec = _get_or_load_tts(voice, models_dir)
    audio = tts.generate(spoken, sid=0, speed=clamped_speed)
    samples = getattr(audio, "samples", None)
    if samples is None or len(samples) == 0:
        sherpa_onnx = _import_sherpa_onnx()
        version = getattr(sherpa_onnx, "__version__", "")
        if _version_at_least(version, (2, 0)):
            raise VoiceError(
                f"sherpa-onnx {version} removed built-in espeak-ng phonemization needed by Piper VITS voices ({spec.name}). "
                "Install sherpa-onnx>=1.12.0,<2.0.0.",
                code="tts_phonemizer_unavailable",
            )
    wav_bytes = encode_wav_mono_pcm16(samples, int(audio.sample_rate))
    return wav_bytes, spec


def unload_voice_models(kind: Optional[str] = None) -> dict[str, Any]:
    """Unload cached ASR/TTS/KWS runtime models from memory to keep idle RAM low."""
    target = (kind or "all").strip().lower()
    unloaded: list[str] = []
    if target in ("all", "asr"):
        if _recognizer_cache:
            _recognizer_cache.clear()
            unloaded.append("asr")
    if target in ("all", "tts"):
        if _tts_cache:
            _tts_cache.clear()
            unloaded.append("tts")
    if target in ("all", "kws"):
        svc = get_wake_word_service()
        if svc.get_status()["active"]:
            svc.stop()
            unloaded.append("kws")
    return {"ok": True, "unloaded": unloaded}


def list_audio_input_devices() -> dict[str, Any]:
    """Enumerate local audio input devices without persisting or activating capture."""
    devices: list[dict[str, Any]] = []
    error: Optional[str] = None
    backend = "none"

    if sys.platform == "win32":
        backend = "winmm"
        try:
            import ctypes
            from ctypes import wintypes

            class WAVEINCAPSW(ctypes.Structure):
                _fields_ = [
                    ("wMid", wintypes.WORD),
                    ("wPid", wintypes.WORD),
                    ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32),
                    ("dwFormats", wintypes.DWORD),
                    ("wChannels", wintypes.WORD),
                    ("wReserved1", wintypes.WORD),
                ]

            winmm = ctypes.windll.winmm
            count = int(winmm.waveInGetNumDevs())
            for idx in range(count):
                caps = WAVEINCAPSW()
                res = winmm.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps))
                if res == 0:
                    devices.append(
                        {
                            "id": str(idx),
                            "label": caps.szPname.strip() or f"Microphone {idx + 1}",
                            "is_default": idx == 0,
                        }
                    )
        except Exception as exc:
            error = f"Unable to enumerate Windows audio input devices: {exc}"
    else:
        pactl = shutil.which("pactl")
        if pactl:
            backend = "pipewire_pulse"
            try:
                proc = subprocess.run(
                    [pactl, "list", "short", "sources"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if proc.returncode == 0:
                    default_name = ""
                    try:
                        dproc = subprocess.run(
                            [pactl, "get-default-source"],
                            capture_output=True,
                            text=True,
                            timeout=2.0,
                        )
                        if dproc.returncode == 0:
                            default_name = dproc.stdout.strip()
                    except Exception:
                        pass
                    for line in proc.stdout.splitlines():
                        cols = line.split("\t")
                        if len(cols) >= 2:
                            name = cols[1].strip()
                            if ".monitor" in name:
                                continue
                            devices.append(
                                {
                                    "id": name,
                                    "label": name,
                                    "is_default": bool(default_name and name == default_name),
                                }
                            )
                else:
                    msg = (proc.stderr or proc.stdout or "").strip()
                    if msg:
                        error = msg
            except Exception as exc:
                error = f"Unable to inspect PipeWire/PulseAudio sources: {exc}"
        elif shutil.which("arecord"):
            backend = "alsa"
            try:
                proc = subprocess.run(
                    ["arecord", "-l"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if proc.returncode == 0:
                    for line in proc.stdout.splitlines():
                        m = re.match(r"card\s+(\d+):\s+([^\[]+)\[([^\]]+)\],\s+device\s+(\d+):\s+(.+)", line)
                        if m:
                            card, _id, card_name, dev, dev_name = m.groups()
                            devices.append(
                                {
                                    "id": f"plughw:{card},{dev}",
                                    "label": f"{card_name.strip()} — {dev_name.strip()}",
                                    "is_default": False,
                                }
                            )
            except Exception as exc:
                error = f"Unable to enumerate ALSA capture devices: {exc}"

    return {
        "backend": backend,
        "devices": devices,
        "error": error,
    }


def _classify_audio_capture_error(raw_msg: str) -> tuple[str, str]:
    low = (raw_msg or "").lower()
    if any(k in low for k in ("permission", "denied", "access", "not allowed", "operation not permitted")):
        return (
            "permission_denied",
            "Microphone permission was denied. Enable microphone access in your OS privacy settings or use Push-to-Talk / Global Shortcut.",
        )
    if any(k in low for k in ("busy", "allocated", "in use", "resource busy")):
        return (
            "device_busy",
            "Microphone device is busy in another application.",
        )
    if any(k in low for k in ("no such device", "no audio", "no microphone", "no capture", "nodriver", "0 devices")):
        return (
            "no_microphone",
            "No usable microphone input device was found. Connect a microphone or use the keyboard shortcut.",
        )
    if any(k in low for k in ("connection refused", "host is down", "could not connect", "failed to connect")):
        return (
            "audio_daemon_unavailable",
            "Audio server (PipeWire/PulseAudio/ALSA) is unavailable in this session. Wake-word background listening cannot open the microphone; you can still type or use Push-to-Talk.",
        )
    return (
        "capture_error",
        (raw_msg or "Failed to open local microphone stream.").strip(),
    )


class WakeWordService:
    """
    Lightweight opt-in local wake-word ("Prism") detector powered by sherpa-onnx KeywordSpotter.

    - Strictly in-memory: bounded 600ms ring buffer; zero audio saved or uploaded.
    - Energy-gated: skips ONNX decoding during extended silence so idle CPU stays minimal.
    - Cooldown & suppression: prevents duplicate wake triggers while a voice turn is active.
    """

    SAMPLE_RATE = TARGET_ASR_SAMPLE_RATE
    CHUNK_SAMPLES = 1600  # 100ms at 16 kHz
    RMS_SILENCE_GATE = 0.0015
    HANGOVER_SECONDS = 1.2
    DEFAULT_COOLDOWN_SECONDS = 2.5

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state: str = "stopped"  # stopped | starting | listening | suppressed | error
        self._active: bool = False
        self._suppressed: bool = False
        self._phrase: str = "Prism"
        self._model_id: str = KWS_MODEL_CATALOG[0].id
        self._sensitivity: float = 0.6
        self._device_id: Optional[str] = None
        self._capture_backend: str = "none"
        self._error_code: Optional[str] = None
        self._error_message: Optional[str] = None
        self._last_wake_ts: float = 0.0
        self._last_wake_id: Optional[str] = None
        self._wake_count: int = 0
        self._frames_processed: int = 0
        self._frames_gated: int = 0
        self._last_rms: float = 0.0
        self._hangover_until: float = 0.0

        self._kws: Any = None
        self._stream: Any = None
        self._pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=6)
        self._pre_roll_flushed: bool = False

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()

    def subscribe(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        with self._lock:
            self._subscribers.add((loop, q))
        return loop, q

    def unsubscribe(self, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def _emit(self, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                if loop.is_closed():
                    continue
                loop.call_soon_threadsafe(self._safe_put, q, payload)
            except Exception:
                pass

    @staticmethod
    def _safe_put(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
        try:
            if q.full():
                q.get_nowait()
            q.put_nowait(payload)
        except Exception:
            pass

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": self._active,
                "state": self._state,
                "suppressed": self._suppressed,
                "phrase": self._phrase,
                "model_id": self._model_id,
                "sensitivity": self._sensitivity,
                "device_id": self._device_id,
                "capture_backend": self._capture_backend,
                "error_code": self._error_code,
                "error": self._error_message,
                "last_wake_ts": self._last_wake_ts or None,
                "last_wake_id": self._last_wake_id,
                "wake_count": self._wake_count,
                "frames_processed": self._frames_processed,
                "frames_gated": self._frames_gated,
                "local": True,
                "save_recordings": False,
            }

    def _build_spotter(
        self,
        *,
        phrase: str,
        model_id: str,
        sensitivity: float,
        custom_dir: Optional[str],
    ) -> tuple[Any, str]:
        models_dir = resolve_voice_models_dir(custom_dir)
        files = find_kws_model_files(model_id, models_dir)
        if not files:
            spec = _KWS_BY_ID.get(model_id) or KWS_MODEL_CATALOG[0]
            raise VoiceModelMissingError(
                f"Wake-word model '{spec.name}' is not installed. Download it (~{spec.size_mb} MB) in Settings -> Voice Assistant.",
                code="missing_kws_model",
            )
        sherpa_onnx = _import_sherpa_onnx()
        tokens_path = Path(files["tokens"])
        lines = build_keywords_lines(phrase, tokens_path)
        kw_path = Path(files["root"]) / ".active_keywords.txt"
        kw_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        score, threshold = sensitivity_to_kws_params(sensitivity)
        kws = sherpa_onnx.KeywordSpotter(
            tokens=files["tokens"],
            encoder=files["encoder"],
            decoder=files["decoder"],
            joiner=files["joiner"],
            keywords_file=str(kw_path),
            num_threads=1,
            sample_rate=self.SAMPLE_RATE,
            keywords_score=score,
            keywords_threshold=threshold,
            provider="cpu",
        )
        return kws, files["spec"].id

    def init_detector_only(
        self,
        *,
        phrase: str = "Prism",
        model_id: str = KWS_MODEL_CATALOG[0].id,
        sensitivity: float = 0.6,
        custom_dir: Optional[str] = None,
    ) -> dict[str, Any]:
        """Initialize the KWS detector without opening an audio hardware device (for WebSocket/tests)."""
        self.stop()
        with self._lock:
            self._state = "starting"
            self._error_code = None
            self._error_message = None
            self._phrase = (phrase or "Prism").strip() or "Prism"
            self._sensitivity = max(0.1, min(1.0, float(sensitivity)))
            self._model_id = model_id
            self._capture_backend = "stream"
        try:
            kws, resolved_id = self._build_spotter(
                phrase=self._phrase,
                model_id=model_id,
                sensitivity=self._sensitivity,
                custom_dir=custom_dir,
            )
            with self._lock:
                self._kws = kws
                self._stream = kws.create_stream()
                self._model_id = resolved_id
                self._active = True
                self._state = "suppressed" if self._suppressed else "listening"
                self._pre_roll.clear()
                self._pre_roll_flushed = False
            self._emit({"event": "status", "status": self.get_status()})
            return self.get_status()
        except VoiceError as exc:
            with self._lock:
                self._active = False
                self._state = "error"
                self._error_code = exc.code
                self._error_message = str(exc)
            self._emit({"event": "status", "status": self.get_status()})
            raise

    def start(
        self,
        *,
        phrase: str = "Prism",
        model_id: str = KWS_MODEL_CATALOG[0].id,
        sensitivity: float = 0.6,
        device_id: Optional[str] = None,
        custom_dir: Optional[str] = None,
        capture_mode: str = "auto",
    ) -> dict[str, Any]:
        """Start local wake-word monitoring. Raises explicit VoiceError if runtime/model missing."""
        self.stop()
        with self._lock:
            self._state = "starting"
            self._error_code = None
            self._error_message = None
            self._phrase = (phrase or "Prism").strip() or "Prism"
            self._sensitivity = max(0.1, min(1.0, float(sensitivity)))
            self._model_id = model_id
            self._device_id = (device_id or "").strip() or None

        try:
            kws, resolved_id = self._build_spotter(
                phrase=self._phrase,
                model_id=self._model_id,
                sensitivity=self._sensitivity,
                custom_dir=custom_dir,
            )
        except VoiceError as exc:
            with self._lock:
                self._active = False
                self._state = "error"
                self._error_code = exc.code
                self._error_message = str(exc)
            self._emit({"event": "status", "status": self.get_status()})
            raise

        with self._lock:
            self._kws = kws
            self._stream = kws.create_stream()
            self._model_id = resolved_id
            self._pre_roll.clear()
            self._pre_roll_flushed = False
            self._stop_event.clear()

        if capture_mode == "stream":
            with self._lock:
                self._capture_backend = "stream"
                self._active = True
                self._state = "suppressed" if self._suppressed else "listening"
            self._emit({"event": "status", "status": self.get_status()})
            return self.get_status()

        # Start native OS capture thread and wait briefly to catch immediate device/daemon errors
        ready_ev = threading.Event()
        thread = threading.Thread(
            target=self._capture_loop,
            args=(ready_ev,),
            name="prism-wake-word",
            daemon=True,
        )
        with self._lock:
            self._thread = thread
            self._active = True
            self._state = "suppressed" if self._suppressed else "listening"
        thread.start()
        ready_ev.wait(timeout=1.0)
        status = self.get_status()
        self._emit({"event": "status", "status": status})
        return status

    def stop(self) -> dict[str, Any]:
        """Stop wake-word capture immediately and release KWS model & audio device."""
        self._stop_event.set()
        proc: Optional[subprocess.Popen[bytes]] = None
        thread: Optional[threading.Thread] = None
        with self._lock:
            proc = self._proc
            self._proc = None
            thread = self._thread
            self._thread = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)

        with self._lock:
            self._active = False
            self._state = "stopped"
            self._capture_backend = "none"
            self._kws = None
            self._stream = None
            self._pre_roll.clear()
            self._pre_roll_flushed = False
            self._hangover_until = 0.0
        status = self.get_status()
        self._emit({"event": "status", "status": status})
        return status

    def set_suppressed(self, suppressed: bool) -> dict[str, Any]:
        """Temporarily pause KWS decoding while floating voice session is active."""
        with self._lock:
            self._suppressed = bool(suppressed)
            if self._active and self._state in ("listening", "suppressed"):
                self._state = "suppressed" if self._suppressed else "listening"
            if not self._suppressed and self._kws is not None and self._stream is not None:
                try:
                    self._kws.reset_stream(self._stream)
                except Exception:
                    pass
                self._pre_roll.clear()
                self._pre_roll_flushed = False
        status = self.get_status()
        self._emit({"event": "status", "status": status})
        return status

    def feed_pcm_chunk(
        self,
        samples: np.ndarray,
        sample_rate: int = TARGET_ASR_SAMPLE_RATE,
        *,
        bypass_energy_gate: bool = False,
        flush_end: bool = False,
    ) -> Optional[str]:
        """
        Feed an in-memory mono float32 audio chunk into KeywordSpotter.
        Returns the detected wake phrase string when triggered, else None.
        """
        arr = np.asarray(samples, dtype=np.float32)
        if arr.size == 0 and not flush_end:
            return None

        if sample_rate > 0 and sample_rate != self.SAMPLE_RATE and arr.size > 0:
            target_len = max(1, int(round(arr.size * self.SAMPLE_RATE / float(sample_rate))))
            src_x = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
            dst_x = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
            arr = np.interp(dst_x, src_x, arr).astype(np.float32)

        with self._lock:
            if not self._active or self._kws is None or self._stream is None:
                return None
            if self._suppressed:
                return None

            now = time.monotonic()
            self._frames_processed += 1

            if arr.size > 0:
                rms = float(np.sqrt(np.mean(arr * arr)))
                self._last_rms = rms
                if not bypass_energy_gate:
                    if rms >= self.RMS_SILENCE_GATE:
                        self._hangover_until = now + self.HANGOVER_SECONDS
                    elif now > self._hangover_until:
                        if self._pre_roll_flushed:
                            # Flush trailing silence into Zipformer KWS before resetting so
                            # standalone utterances like "Prism" match before hangover reset.
                            tail = np.zeros(int(self.SAMPLE_RATE * 0.66), dtype=np.float32)
                            self._stream.accept_waveform(self.SAMPLE_RATE, tail)
                            self._stream.input_finished()
                            flushed_hit: Optional[str] = None
                            while self._kws.is_ready(self._stream):
                                self._kws.decode_stream(self._stream)
                                raw_res = str(self._kws.get_result(self._stream) or "").strip()
                                if raw_res and (now - self._last_wake_ts) >= self.DEFAULT_COOLDOWN_SECONDS:
                                    self._last_wake_ts = now
                                    wake_id = f"wake-{uuid.uuid4().hex[:10]}"
                                    self._last_wake_id = wake_id
                                    self._wake_count += 1
                                    flushed_hit = raw_res
                                    break
                            try:
                                self._kws.reset_stream(self._stream)
                            except Exception:
                                pass
                            self._pre_roll.clear()
                            self._pre_roll_flushed = False
                            if flushed_hit is not None:
                                self._emit(
                                    {
                                        "event": "wake_detected",
                                        "wake_id": self._last_wake_id,
                                        "phrase": self._phrase,
                                        "matched": flushed_hit,
                                        "timestamp": time.time(),
                                    }
                                )
                                return flushed_hit
                        self._pre_roll.append(arr)
                        self._frames_gated += 1
                        return None

                if not self._pre_roll_flushed and self._pre_roll:
                    for prev in self._pre_roll:
                        self._stream.accept_waveform(self.SAMPLE_RATE, prev)
                    self._pre_roll.clear()
                    self._pre_roll_flushed = True

                self._stream.accept_waveform(self.SAMPLE_RATE, arr)

            if flush_end:
                self._stream.accept_waveform(
                    self.SAMPLE_RATE,
                    np.zeros(int(self.SAMPLE_RATE * 0.66), dtype=np.float32),
                )
                self._stream.input_finished()

            detected: Optional[str] = None
            while self._kws.is_ready(self._stream):
                self._kws.decode_stream(self._stream)
                raw_result = str(self._kws.get_result(self._stream) or "").strip()
                if raw_result:
                    self._kws.reset_stream(self._stream)
                    if (now - self._last_wake_ts) >= self.DEFAULT_COOLDOWN_SECONDS:
                        self._last_wake_ts = now
                        wake_id = f"wake-{uuid.uuid4().hex[:10]}"
                        self._last_wake_id = wake_id
                        self._wake_count += 1
                        self._pre_roll.clear()
                        self._pre_roll_flushed = False
                        detected = raw_result
                        break

        if detected is not None:
            self._emit(
                {
                    "event": "wake_detected",
                    "wake_id": self._last_wake_id,
                    "phrase": self._phrase,
                    "matched": detected,
                    "timestamp": time.time(),
                }
            )
        return detected

    def _set_capture_error(self, raw_msg: str, ready_ev: threading.Event) -> None:
        code, friendly = _classify_audio_capture_error(raw_msg)
        with self._lock:
            self._active = False
            self._state = "error"
            self._error_code = code
            self._error_message = friendly
            self._kws = None
            self._stream = None
        ready_ev.set()
        self._emit({"event": "status", "status": self.get_status()})

    def _capture_loop(self, ready_ev: threading.Event) -> None:
        if sys.platform == "win32":
            self._capture_windows_winmm(ready_ev)
        else:
            self._capture_linux(ready_ev)

    def _capture_linux(self, ready_ev: threading.Event) -> None:
        parecord = shutil.which("parecord")
        pw_record = shutil.which("pw-record")
        device = self._device_id

        if parecord:
            cmd = [
                parecord,
                "--raw",
                "--format=s16le",
                f"--rate={self.SAMPLE_RATE}",
                "--channels=1",
                "--latency-msec=100",
            ]
            if device and device != "default":
                cmd.append(f"--device={device}")
            backend_name = "parecord"
            strip_wav_header = False
        elif pw_record:
            cmd = [
                pw_record,
                "--format=s16",
                f"--rate={self.SAMPLE_RATE}",
                "--channels=1",
                "--latency=100ms",
            ]
            if device and device != "default":
                cmd.extend(["--target", device])
            cmd.append("-")
            backend_name = "pw-record"
            strip_wav_header = True
        else:
            # Pure ALSA fallback via sherpa_onnx.Alsa
            self._capture_linux_alsa(ready_ev)
            return

        with self._lock:
            self._capture_backend = backend_name

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            with self._lock:
                self._proc = proc
        except Exception as exc:
            self._set_capture_error(str(exc), ready_ev)
            return

        chunk_bytes = self.CHUNK_SAMPLES * 2
        header_buf = bytearray() if strip_wav_header else None
        first_chunk_seen = False

        try:
            while not self._stop_event.is_set():
                if proc.poll() is not None:
                    err_text = ""
                    if proc.stderr is not None:
                        err_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
                    if not self._stop_event.is_set():
                        self._set_capture_error(err_text or f"{backend_name} exited unexpectedly.", ready_ev)
                    return

                assert proc.stdout is not None
                raw = proc.stdout.read(chunk_bytes)
                if not raw:
                    continue
                if not first_chunk_seen:
                    first_chunk_seen = True
                    ready_ev.set()

                if header_buf is not None:
                    header_buf.extend(raw)
                    if len(header_buf) < 44:
                        continue
                    combined = bytes(header_buf)
                    header_buf = None
                    raw = combined[44:] if combined[:4] == b"RIFF" else combined

                if len(raw) % 2 == 1:
                    raw = raw[:-1]
                if not raw:
                    continue
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                self.feed_pcm_chunk(samples, self.SAMPLE_RATE)
        finally:
            ready_ev.set()
            with self._lock:
                self._proc = None
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    def _capture_linux_alsa(self, ready_ev: threading.Event) -> None:
        try:
            sherpa_onnx = _import_sherpa_onnx()
            dev = self._device_id or "default"
            with self._lock:
                self._capture_backend = "alsa"
            alsa = sherpa_onnx.Alsa(dev)
            ready_ev.set()
            sr = int(getattr(alsa, "actual_sample_rate", self.SAMPLE_RATE) or self.SAMPLE_RATE)
            n_read = max(320, int(sr * 0.1))
            while not self._stop_event.is_set():
                samples = alsa.read(n_read)
                if samples:
                    self.feed_pcm_chunk(np.asarray(samples, dtype=np.float32), sr)
        except Exception as exc:
            if not self._stop_event.is_set():
                self._set_capture_error(str(exc), ready_ev)

    def _capture_windows_winmm(self, ready_ev: threading.Event) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            class WAVEFORMATEX(ctypes.Structure):
                _fields_ = [
                    ("wFormatTag", wintypes.WORD),
                    ("nChannels", wintypes.WORD),
                    ("nSamplesPerSec", wintypes.DWORD),
                    ("nAvgBytesPerSec", wintypes.DWORD),
                    ("nBlockAlign", wintypes.WORD),
                    ("wBitsPerSample", wintypes.WORD),
                    ("cbSize", wintypes.WORD),
                ]

            class WAVEHDR(ctypes.Structure):
                _fields_ = [
                    ("lpData", ctypes.c_char_p),
                    ("dwBufferLength", wintypes.DWORD),
                    ("dwBytesRecorded", wintypes.DWORD),
                    ("dwUser", ctypes.c_size_t),
                    ("dwFlags", wintypes.DWORD),
                    ("dwLoops", wintypes.DWORD),
                    ("lpNext", ctypes.c_void_p),
                    ("reserved", ctypes.c_size_t),
                ]

            winmm = ctypes.windll.winmm
            if int(winmm.waveInGetNumDevs()) <= 0:
                self._set_capture_error("0 devices: no microphone found", ready_ev)
                return

            with self._lock:
                self._capture_backend = "winmm"

            dev_id = 0xFFFFFFFF  # WAVE_MAPPER
            if self._device_id and self._device_id.isdigit():
                dev_id = int(self._device_id)

            wfx = WAVEFORMATEX(1, 1, self.SAMPLE_RATE, self.SAMPLE_RATE * 2, 2, 16, 0)
            h_wave_in = wintypes.HANDLE()
            rc = winmm.waveInOpen(ctypes.byref(h_wave_in), dev_id, ctypes.byref(wfx), 0, 0, 0)
            if rc != 0:
                err_hint = "device_busy" if rc == 4 else ("no_microphone" if rc == 2 else f"winmm error {rc}")
                self._set_capture_error(err_hint, ready_ev)
                return

            buf_bytes = self.CHUNK_SAMPLES * 2
            num_bufs = 3
            raw_buffers = [ctypes.create_string_buffer(buf_bytes) for _ in range(num_bufs)]
            headers = []
            for buf in raw_buffers:
                hdr = WAVEHDR()
                hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
                hdr.dwBufferLength = buf_bytes
                winmm.waveInPrepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                headers.append((hdr, buf))

            winmm.waveInStart(h_wave_in)
            ready_ev.set()

            WHDR_DONE = 0x00000001
            idx = 0
            try:
                while not self._stop_event.is_set():
                    hdr, buf = headers[idx]
                    if hdr.dwFlags & WHDR_DONE:
                        recorded = int(hdr.dwBytesRecorded)
                        if recorded > 1:
                            pcm = np.frombuffer(buf.raw[: recorded - (recorded % 2)], dtype=np.int16).astype(np.float32) / 32768.0
                            self.feed_pcm_chunk(pcm, self.SAMPLE_RATE)
                        hdr.dwFlags &= ~WHDR_DONE
                        hdr.dwBytesRecorded = 0
                        winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                        idx = (idx + 1) % num_bufs
                    else:
                        time.sleep(0.015)
            finally:
                winmm.waveInStop(h_wave_in)
                winmm.waveInReset(h_wave_in)
                for hdr, _ in headers:
                    winmm.waveInUnprepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInClose(h_wave_in)
        except Exception as exc:
            if not self._stop_event.is_set():
                self._set_capture_error(str(exc), ready_ev)


_WAKE_WORD_SERVICE: Optional[WakeWordService] = None


def get_wake_word_service() -> WakeWordService:
    global _WAKE_WORD_SERVICE
    if _WAKE_WORD_SERVICE is None:
        _WAKE_WORD_SERVICE = WakeWordService()
    return _WAKE_WORD_SERVICE


class VoiceTurnRecorder:
    """
    In-memory native OS microphone turn recorder (parecord / pw-record / ALSA / winmm).
    Used as an automatic fallback when WebView getUserMedia is blocked or unavailable.
    Never writes recordings to disk.
    """

    SAMPLE_RATE = TARGET_ASR_SAMPLE_RATE
    CHUNK_SAMPLES = 1600

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._capturing: bool = False
        self._backend: str = "none"
        self._device_id: Optional[str] = None
        self._level: float = 0.0
        self._error: Optional[str] = None
        self._chunks: list[np.ndarray] = []
        self._started_at: float = 0.0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._max_chunks = int((MAX_AUDIO_SECONDS * self.SAMPLE_RATE) / self.CHUNK_SAMPLES)

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            n_samples = sum(len(c) for c in self._chunks)
            return {
                "capturing": self._capturing,
                "backend": self._backend,
                "level": round(self._level, 3),
                "duration_seconds": round(n_samples / float(self.SAMPLE_RATE), 2),
                "error": self._error,
            }

    def start(self, *, device_id: Optional[str] = None) -> dict[str, Any]:
        self.cancel()
        get_wake_word_service().set_suppressed(True)
        with self._lock:
            self._capturing = True
            self._device_id = (device_id or "").strip() or None
            self._chunks = []
            self._level = 0.0
            self._error = None
            self._started_at = time.monotonic()
            self._stop_event.clear()

        ready_ev = threading.Event()
        t = threading.Thread(
            target=self._record_loop,
            args=(ready_ev,),
            name="prism-turn-recorder",
            daemon=True,
        )
        with self._lock:
            self._thread = t
        t.start()
        ready_ev.wait(timeout=1.0)
        st = self.get_status()
        if st["error"]:
            self.cancel()
            raise VoiceError(str(st["error"]), code="capture_error")
        return st

    def _append_pcm(self, samples: np.ndarray) -> None:
        if samples.size == 0:
            return
        rms = float(np.sqrt(np.mean(samples * samples)))
        with self._lock:
            if not self._capturing:
                return
            self._level = min(1.0, max(0.0, rms * 4.5))
            if len(self._chunks) < self._max_chunks:
                self._chunks.append(samples.copy())

    def _stop_worker(self) -> None:
        self._stop_event.set()
        with self._lock:
            proc = self._proc
            self._proc = None
            thread = self._thread
            self._thread = None
            self._capturing = False
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        get_wake_word_service().set_suppressed(False)

    def stop_wav_bytes(self) -> bytes:
        self._stop_worker()
        with self._lock:
            chunks = self._chunks
            self._chunks = []
            err = self._error
            self._level = 0.0
        if err and not chunks:
            raise VoiceError(err, code="capture_error")
        if not chunks:
            raise VoiceError("No audio captured.", code="empty_audio")
        audio = np.concatenate(chunks)
        return encode_wav_mono_pcm16(audio, self.SAMPLE_RATE)

    def cancel(self) -> dict[str, Any]:
        self._stop_worker()
        with self._lock:
            self._chunks = []
            self._level = 0.0
            self._error = None
        return self.get_status()

    def _record_loop(self, ready_ev: threading.Event) -> None:
        if sys.platform == "win32":
            self._record_windows(ready_ev)
        else:
            self._record_linux(ready_ev)

    def _record_linux(self, ready_ev: threading.Event) -> None:
        parecord = shutil.which("parecord")
        pw_record = shutil.which("pw-record")
        device = self._device_id
        if parecord:
            cmd = [
                parecord,
                "--raw",
                "--format=s16le",
                f"--rate={self.SAMPLE_RATE}",
                "--channels=1",
                "--latency-msec=80",
            ]
            if device and device != "default":
                cmd.append(f"--device={device}")
            backend_name = "parecord"
            strip_header = False
        elif pw_record:
            cmd = [
                pw_record,
                "--format=s16",
                f"--rate={self.SAMPLE_RATE}",
                "--channels=1",
                "--latency=80ms",
            ]
            if device and device != "default":
                cmd.extend(["--target", device])
            cmd.append("-")
            backend_name = "pw-record"
            strip_header = True
        else:
            try:
                sherpa_onnx = _import_sherpa_onnx()
                with self._lock:
                    self._backend = "alsa"
                alsa = sherpa_onnx.Alsa(device or "default")
                ready_ev.set()
                sr = int(getattr(alsa, "actual_sample_rate", self.SAMPLE_RATE) or self.SAMPLE_RATE)
                while not self._stop_event.is_set():
                    raw_samples = alsa.read(max(320, int(sr * 0.1)))
                    if raw_samples:
                        arr = np.asarray(raw_samples, dtype=np.float32)
                        if sr != self.SAMPLE_RATE:
                            target_len = max(1, int(round(len(arr) * self.SAMPLE_RATE / float(sr))))
                            arr = np.interp(
                                np.linspace(0.0, 1.0, target_len, endpoint=False),
                                np.linspace(0.0, 1.0, len(arr), endpoint=False),
                                arr,
                            ).astype(np.float32)
                        self._append_pcm(arr)
                return
            except Exception as exc:
                _, friendly = _classify_audio_capture_error(str(exc))
                with self._lock:
                    self._error = friendly
                    self._capturing = False
                ready_ev.set()
                return

        with self._lock:
            self._backend = backend_name
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            with self._lock:
                self._proc = proc
        except Exception as exc:
            _, friendly = _classify_audio_capture_error(str(exc))
            with self._lock:
                self._error = friendly
                self._capturing = False
            ready_ev.set()
            return

        chunk_bytes = self.CHUNK_SAMPLES * 2
        header_buf = bytearray() if strip_header else None
        first_seen = False
        try:
            while not self._stop_event.is_set():
                if proc.poll() is not None:
                    err_text = ""
                    if proc.stderr is not None:
                        err_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
                    if not self._stop_event.is_set():
                        _, friendly = _classify_audio_capture_error(err_text or f"{backend_name} exited unexpectedly.")
                        with self._lock:
                            self._error = friendly
                            self._capturing = False
                    return
                assert proc.stdout is not None
                raw = proc.stdout.read(chunk_bytes)
                if not raw:
                    continue
                if not first_seen:
                    first_seen = True
                    ready_ev.set()
                if header_buf is not None:
                    header_buf.extend(raw)
                    if len(header_buf) < 44:
                        continue
                    combined = bytes(header_buf)
                    header_buf = None
                    raw = combined[44:] if combined[:4] == b"RIFF" else combined
                if len(raw) % 2 == 1:
                    raw = raw[:-1]
                if not raw:
                    continue
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                self._append_pcm(samples)
        finally:
            ready_ev.set()

    def _record_windows(self, ready_ev: threading.Event) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            class WAVEFORMATEX(ctypes.Structure):
                _fields_ = [
                    ("wFormatTag", wintypes.WORD),
                    ("nChannels", wintypes.WORD),
                    ("nSamplesPerSec", wintypes.DWORD),
                    ("nAvgBytesPerSec", wintypes.DWORD),
                    ("nBlockAlign", wintypes.WORD),
                    ("wBitsPerSample", wintypes.WORD),
                    ("cbSize", wintypes.WORD),
                ]

            class WAVEHDR(ctypes.Structure):
                _fields_ = [
                    ("lpData", ctypes.c_char_p),
                    ("dwBufferLength", wintypes.DWORD),
                    ("dwBytesRecorded", wintypes.DWORD),
                    ("dwUser", ctypes.c_size_t),
                    ("dwFlags", wintypes.DWORD),
                    ("dwLoops", wintypes.DWORD),
                    ("lpNext", ctypes.c_void_p),
                    ("reserved", ctypes.c_size_t),
                ]

            winmm = ctypes.windll.winmm
            if int(winmm.waveInGetNumDevs()) <= 0:
                with self._lock:
                    self._error = "No usable microphone input device was found."
                    self._capturing = False
                ready_ev.set()
                return

            with self._lock:
                self._backend = "winmm"
            dev_id = int(self._device_id) if (self._device_id and self._device_id.isdigit()) else 0xFFFFFFFF
            wfx = WAVEFORMATEX(1, 1, self.SAMPLE_RATE, self.SAMPLE_RATE * 2, 2, 16, 0)
            h_wave_in = wintypes.HANDLE()
            rc = winmm.waveInOpen(ctypes.byref(h_wave_in), dev_id, ctypes.byref(wfx), 0, 0, 0)
            if rc != 0:
                with self._lock:
                    self._error = "Unable to open Windows microphone input."
                    self._capturing = False
                ready_ev.set()
                return

            buf_bytes = self.CHUNK_SAMPLES * 2
            num_bufs = 3
            raw_buffers = [ctypes.create_string_buffer(buf_bytes) for _ in range(num_bufs)]
            headers = []
            for buf in raw_buffers:
                hdr = WAVEHDR()
                hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
                hdr.dwBufferLength = buf_bytes
                winmm.waveInPrepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                headers.append((hdr, buf))

            winmm.waveInStart(h_wave_in)
            ready_ev.set()
            WHDR_DONE = 0x00000001
            idx = 0
            try:
                while not self._stop_event.is_set():
                    hdr, buf = headers[idx]
                    if hdr.dwFlags & WHDR_DONE:
                        recorded = int(hdr.dwBytesRecorded)
                        if recorded > 1:
                            pcm = np.frombuffer(buf.raw[: recorded - (recorded % 2)], dtype=np.int16).astype(np.float32) / 32768.0
                            self._append_pcm(pcm)
                        hdr.dwFlags &= ~WHDR_DONE
                        hdr.dwBytesRecorded = 0
                        winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                        idx = (idx + 1) % num_bufs
                    else:
                        time.sleep(0.015)
            finally:
                winmm.waveInStop(h_wave_in)
                winmm.waveInReset(h_wave_in)
                for hdr, _ in headers:
                    winmm.waveInUnprepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInClose(h_wave_in)
        except Exception as exc:
            with self._lock:
                self._error = str(exc)
                self._capturing = False
            ready_ev.set()


_TURN_RECORDER: Optional[VoiceTurnRecorder] = None


def get_turn_recorder() -> VoiceTurnRecorder:
    global _TURN_RECORDER
    if _TURN_RECORDER is None:
        _TURN_RECORDER = VoiceTurnRecorder()
    return _TURN_RECORDER


_PLAYBACK_LOCK = threading.RLock()
_ACTIVE_PLAY_PROC: Optional[subprocess.Popen[bytes]] = None


def stop_wav_native() -> dict[str, Any]:
    """Stop any in-progress native OS WAV playback immediately."""
    global _ACTIVE_PLAY_PROC
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            winmm = ctypes.windll.winmm
            winmm.PlaySoundW.argtypes = [wintypes.LPCVOID, wintypes.HMODULE, wintypes.DWORD]
            winmm.PlaySoundW.restype = wintypes.BOOL
            winmm.PlaySoundW(None, None, 0)
        except Exception:
            pass
    with _PLAYBACK_LOCK:
        proc = _ACTIVE_PLAY_PROC
        _ACTIVE_PLAY_PROC = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    return {"ok": True, "stopped": True}


def play_wav_native(wav_bytes: bytes) -> dict[str, Any]:
    """In-memory native OS audio playback fallback when WebView AudioContext cannot play."""
    global _ACTIVE_PLAY_PROC
    if not wav_bytes:
        raise VoiceError("Audio payload is empty.", code="empty_audio")
    stop_wav_native()

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        SND_MEMORY = 0x0004
        SND_NODEFAULT = 0x0002
        winmm = ctypes.windll.winmm
        winmm.PlaySoundW.argtypes = [wintypes.LPCVOID, wintypes.HMODULE, wintypes.DWORD]
        winmm.PlaySoundW.restype = wintypes.BOOL
        buf = ctypes.create_string_buffer(wav_bytes, len(wav_bytes))
        ok = bool(winmm.PlaySoundW(ctypes.cast(buf, wintypes.LPCVOID), None, SND_MEMORY | SND_NODEFAULT))
        if not ok:
            raise VoiceError("Windows audio playback failed.", code="playback_failed")
        return {"ok": True, "backend": "winmm"}

    for cmd_name in ("paplay", "pw-play", "aplay"):
        exe = shutil.which(cmd_name)
        if exe:
            args = [exe, "-"] if cmd_name in ("pw-play", "aplay") else [exe]
            proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            with _PLAYBACK_LOCK:
                _ACTIVE_PLAY_PROC = proc
            try:
                proc.communicate(input=wav_bytes, timeout=60.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise VoiceError("Native audio playback timed out.", code="playback_failed")
            finally:
                with _PLAYBACK_LOCK:
                    if _ACTIVE_PLAY_PROC is proc:
                        _ACTIVE_PLAY_PROC = None
            if proc.returncode == 0:
                return {"ok": True, "backend": cmd_name}
    raise VoiceError("No native Linux audio player (paplay/pw-play/aplay) succeeded.", code="playback_failed")


# ---------------------------------------------------------------------------
# Conservative Prism Routing: Floating Answer vs. Full Agent Swarm UI
# ---------------------------------------------------------------------------

_COMPLEX_ACTION_RE = re.compile(
    r"\b("
    r"build|create|implement|write\s+(?:a\s+|an\s+|the\s+)?(?:app|application|script|component|module|website|page|code|test|plan)|"
    r"refactor|debug|fix\s+(?:the\s+)?(?:bug|code|error|issue|repo)|"
    r"research|search\s+(?:the\s+)?(?:web|internet|online)|latest\s+developments|"
    r"analy[sz]e|dataset|spreadsheet|csv|parquet|"
    r"compare\s+.+\b(?:and|vs|versus)\b|multi[- ]?step|execution\s+plan|"
    r"delegate|multiple\s+agents|agent\s+swarm|"
    r"run\s+(?:these\s+)?tools|organi[sz]e\s+the\s+results|"
    r"browse|navigate|scrape|crawl|gmail|email|github|calendar|gdrive|google\s+drive|terminal|shell|command|file|folder|directory|workspace|"
    r"play\s+(?:[\w'&.-]+\s+){0,4}(?:song|music|track|video|audio|playlist|youtube|spotify|vimeo|mp3|mp4|wav|webm|flac|file)|"
    r"listen\s+to|watch\s+(?:[\w'&.-]+\s+){0,4}(?:video|clip|youtube)|on\s+(?:youtube|spotify|netflix|soundcloud|twitch|vimeo)|"
    r"pause\s+(?:music|song|video|playback|media)|resume\s+(?:music|song|video|playback|media)|(?:next|previous)\s+(?:song|track)|open\s+.+\s+in\s+(?:the\s+)?browser"
    r")\b",
    re.IGNORECASE,
)


def classify_prism_voice_route(
    transcript: str,
    decision: Optional[dict[str, Any]],
    *,
    answer_simple_in_floating: bool = True,
    open_complex_in_swarm: bool = True,
) -> dict[str, Any]:
    """
    Conservatively decide whether a spoken transcript should be answered directly
    inside the floating Prism overlay or handed to the full PrismSpace Agent Swarm UI.

    Rule: When uncertain, missing decision, or matching any tool/code/research/multi-step cue,
    always prefer the full Agent Swarm execution path (`route="agent_swarm"`).
    """
    from media_tools import is_media_request_objective

    cleaned = (transcript or "").strip()
    if not cleaned:
        return {
            "route": "floating_answer" if answer_simple_in_floating else "agent_swarm",
            "reason": "Empty transcript.",
            "conservative_override": False,
        }

    if not answer_simple_in_floating:
        return {
            "route": "agent_swarm",
            "reason": "Floating quick answers disabled in behavior settings.",
            "conservative_override": False,
        }

    # Explicit conservative keyword/URL disqualifiers
    if "http://" in cleaned.lower() or "https://" in cleaned.lower():
        return {
            "route": "agent_swarm",
            "reason": "Contains URL requiring browser/research agent.",
            "conservative_override": True,
        }

    if _COMPLEX_ACTION_RE.search(cleaned) or is_media_request_objective(cleaned):
        if open_complex_in_swarm:
            return {
                "route": "agent_swarm",
                "reason": "Matches coding, research, tool, or multi-step orchestration intent.",
                "conservative_override": True,
            }

    if decision is None:
        word_count = len(cleaned.split())
        if word_count <= 25 and not _COMPLEX_ACTION_RE.search(cleaned):
            return {
                "route": "floating_answer",
                "reason": "Short conversational prompt answered in floating pill.",
                "conservative_override": False,
            }
        return {
            "route": "agent_swarm" if open_complex_in_swarm else "floating_answer",
            "reason": "Decision telemetry unavailable; conservatively routing to Agent Swarm.",
            "conservative_override": True,
        }

    # Ultra-vague 1-2 word task commands ("help", "handle this") still route to Agent Swarm,
    # whereas conversational greetings ("hi", "hello", "hey prism") answer directly in the pill.
    low_clean = cleaned.lower().strip(" ?!.")
    if low_clean in ("help", "handle this", "do this", "fix this"):
        return {
            "route": "agent_swarm" if open_complex_in_swarm else "floating_answer",
            "reason": "Ambiguous command routed to Agent Swarm.",
            "conservative_override": True,
        }

    cat = str(decision.get("task_category") or "uncertain")
    decision_path = str(decision.get("decision_path") or "")
    complexity = int(decision.get("task_complexity") if decision.get("task_complexity") is not None else 3)
    uncertain = bool(decision.get("uncertain") or decision.get("abstained"))
    # router_fallback sets needs_browser=True generically; only treat browser/tools as a hard
    # Agent Swarm signal when Stage A/B confidently predicted it (or _COMPLEX_ACTION_RE matched above).
    needs_tools = bool(decision.get("needs_tools") or decision.get("needs_browser")) and decision_path != "router_fallback"
    needs_multi = bool(
        decision.get("requires_parallelization")
        or decision.get("requires_decomposition")
        or decision.get("requires_specialist")
        or decision.get("requires_human_review")
    )

    is_simple = (
        not needs_multi
        and len(cleaned.split()) <= 45
        and (
            (not uncertain and not needs_tools and cat in ("simple_question", "creative_task") and complexity <= 2)
            or (complexity <= 1 and not bool(decision.get("needs_browser") and decision_path != "router_fallback") and cat in ("simple_question", "creative_task", "coding", "multi_step_execution"))
            or (decision_path == "router_fallback" and complexity <= 1 and len(cleaned.split()) <= 25)
        )
    )

    if is_simple:
        return {
            "route": "floating_answer",
            "reason": f"Short prompt answered directly with single agent (category={cat}, complexity={complexity}).",
            "conservative_override": False,
        }

    if open_complex_in_swarm:
        return {
            "route": "agent_swarm",
            "reason": f"Task requires full agent execution (category={cat}, complexity={complexity}).",
            "conservative_override": False,
        }

    return {
        "route": "floating_answer",
        "reason": "Complex Agent Swarm auto-open disabled in settings.",
        "conservative_override": False,
    }
