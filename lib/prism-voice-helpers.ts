/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */

export type SignalOrbState = 'idle' | 'listening' | 'thinking' | 'speaking';

export type PrismAssistantPhase =
  | 'idle'
  | 'wake_detected'
  | 'listening'
  | 'transcribing'
  | 'processing'
  | 'agent_working'
  | 'speaking'
  | 'stopped'
  | 'error'
  | 'permission_denied';

export function mapPhaseToOrbProps(
  phase: PrismAssistantPhase,
  accentColor: string,
  liveLevel: number | undefined,
): {
  orbState: SignalOrbState;
  color: string;
  highlight: string;
  level: number | undefined;
  speed: number;
} {
  switch (phase) {
    case 'wake_detected':
    case 'listening':
      return {
        orbState: 'listening',
        color: accentColor || '#00df81',
        highlight: '#7efce0',
        level: liveLevel,
        speed: 1.0,
      };
    case 'transcribing':
    case 'processing':
    case 'agent_working':
      return {
        orbState: 'thinking',
        color: '#2852f5',
        highlight: '#7ec9ff',
        level: undefined,
        speed: 1.05,
      };
    case 'speaking':
      return {
        orbState: 'speaking',
        color: accentColor || '#00df81',
        highlight: '#9ef9d8',
        level: liveLevel,
        speed: 1.0,
      };
    case 'error':
    case 'permission_denied':
      return {
        orbState: 'idle',
        color: '#f43f5e',
        highlight: '#fda4af',
        level: undefined,
        speed: 0.45,
      };
    case 'stopped':
    case 'idle':
    default:
      return {
        orbState: 'idle',
        color: '#2563eb',
        highlight: '#7ec9ff',
        level: undefined,
        speed: 0.8,
      };
  }
}

/** Encode mono float32 audio chunks into a 16-bit 16kHz PCM WAV Blob strictly in-memory. */
export function encodeFloat32ChunksToWav(
  chunks: Float32Array[],
  inputSampleRate: number,
  targetSampleRate = 16000,
): Blob {
  const totalLen = chunks.reduce((acc, c) => acc + c.length, 0);
  if (totalLen === 0) {
    return new Blob([], { type: 'audio/wav' });
  }
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.length;
  }

  let resampled = merged;
  if (inputSampleRate > 0 && inputSampleRate !== targetSampleRate) {
    const ratio = inputSampleRate / targetSampleRate;
    const newLength = Math.max(1, Math.round(merged.length / ratio));
    resampled = new Float32Array(newLength);
    for (let i = 0; i < newLength; i++) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const next = idx + 1 < merged.length ? merged[idx + 1] : merged[idx];
      resampled[i] = merged[idx] + frac * (next - merged[idx]);
    }
  }

  const buffer = new ArrayBuffer(44 + resampled.length * 2);
  const view = new DataView(buffer);
  const writeStr = (pos: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(pos + i, s.charCodeAt(i));
  };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + resampled.length * 2, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, targetSampleRate, true);
  view.setUint32(28, targetSampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, resampled.length * 2, true);

  let byteOffset = 44;
  for (let i = 0; i < resampled.length; i++) {
    const clamped = Math.max(-1, Math.min(1, resampled[i]));
    view.setInt16(byteOffset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    byteOffset += 2;
  }

  return new Blob([buffer], { type: 'audio/wav' });
}

export function mapMicrophoneError(err: unknown): {
  code: 'permission_denied' | 'no_microphone' | 'device_busy' | 'unsupported' | 'unknown';
  message: string;
} {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return {
      code: 'unsupported',
      message: 'Microphone capture is not supported in this browser/WebView.',
    };
  }
  const name = err instanceof Error ? err.name : '';
  const msg = err instanceof Error ? err.message : String(err || '');
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || /denied|permission/i.test(msg)) {
    return {
      code: 'permission_denied',
      message: 'Microphone permission was denied. Allow microphone access in your OS/browser settings and retry.',
    };
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return {
      code: 'no_microphone',
      message: 'No audio input device was detected. Connect a microphone and try again.',
    };
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return {
      code: 'device_busy',
      message: 'Microphone is busy or unavailable to capture.',
    };
  }
  return {
    code: 'unknown',
    message: msg || 'Failed to start microphone capture.',
  };
}

