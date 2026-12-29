/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { prismFetch } from './desktop-api';
import type { VoiceLanguage } from './desktop-settings';
import type { ModelProvider, SwarmAgent, TypedExecutionDecision } from './agent-swarm-client';
export { encodeFloat32ChunksToWav, mapMicrophoneError } from './prism-voice-helpers';

export interface VoiceAsrModelSpec {
  id: string;
  name: string;
  architecture: string;
  languages: string[];
  streaming: boolean;
  size_mb: number;
  license: string;
  attribution: string;
  download_url: string;
  bundled: boolean;
  recommended: boolean;
  installed: boolean;
}

export interface VoiceTtsVoiceSpec {
  id: string;
  model_id: string;
  name: string;
  language: string;
  gender: string;
  size_mb: number;
  license: string;
  attribution: string;
  download_url: string;
  sample_rate: number;
  bundled: boolean;
  recommended: boolean;
  installed: boolean;
}

export interface VoiceKwsModelSpec {
  id: string;
  name: string;
  languages: string[];
  size_mb: number;
  license: string;
  attribution: string;
  download_url: string;
  supports_custom_phrases: boolean;
  bundled: boolean;
  recommended: boolean;
  installed: boolean;
}

export interface WakeWordStatus {
  active: boolean;
  state: 'stopped' | 'starting' | 'listening' | 'suppressed' | 'error';
  suppressed: boolean;
  phrase: string;
  model_id: string;
  sensitivity: number;
  device_id: string | null;
  capture_backend: string;
  error_code: string | null;
  error: string | null;
  last_wake_ts: number | null;
  last_wake_id: string | null;
  wake_count: number;
  frames_processed: number;
  frames_gated: number;
  local: boolean;
  save_recordings: boolean;
}

export interface AudioInputDevice {
  id: string;
  label: string;
  is_default: boolean;
}

export interface PersonaPlexStatus {
  id: string;
  folder_name: string;
  name: string;
  repo_id: string;
  hf_url: string;
  github_url: string;
  size_mb: number;
  license: string;
  requires_hf_license_acceptance: boolean;
  hardware_note: string;
  files: string[];
  default_url: string;
  installed: boolean;
  installed_path: string | null;
  files_present: string[];
  moshi_installed: boolean;
  torch_installed: boolean;
  cuda_available: boolean;
  server_url: string;
  server_reachable: boolean;
  server_error: string | null;
}

export interface VoiceStatusSnapshot {
  runtime: {
    name: string;
    license: string;
    available: boolean;
    version: string | null;
    error: string | null;
  };
  models_dir: string;
  interaction_mode: 'turn_based';
  interaction_note: string;
  privacy_note: string;
  excluded_voice_notice: string;
  languages: { code: VoiceLanguage; label: string }[];
  asr_models: VoiceAsrModelSpec[];
  tts_voices: VoiceTtsVoiceSpec[];
  kws_models?: VoiceKwsModelSpec[];
  personaplex?: PersonaPlexStatus;
  wake_word?: WakeWordStatus;
}

export interface VoiceInstallJob {
  job_id: string;
  kind: 'asr' | 'tts' | 'kws' | 'personaplex';
  item_id: string;
  model_id: string;
  label: string;
  status: 'starting' | 'downloading' | 'extracting' | 'completed' | 'cancelled' | 'error';
  phase: string;
  downloaded_bytes: number;
  total_bytes: number;
  percent: number;
  done: boolean;
  cancelled: boolean;
  error: string | null;
}

export async function getVoiceStatus(
  modelDir?: string | null,
  personaplexUrl?: string | null,
): Promise<VoiceStatusSnapshot> {
  const params = new URLSearchParams();
  if (modelDir?.trim()) params.set('model_dir', modelDir.trim());
  if (personaplexUrl?.trim()) params.set('personaplex_url', personaplexUrl.trim());
  const qs = params.toString() ? `?${params.toString()}` : '';
  const res = await prismFetch(`/api/agent-swarm/voice/status${qs}`, { cache: 'no-store' });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to inspect voice status (${res.status})`);
  }
  return data as VoiceStatusSnapshot;
}

export async function getPersonaPlexStatus(
  serverUrl?: string | null,
  modelDir?: string | null,
): Promise<PersonaPlexStatus> {
  const params = new URLSearchParams();
  if (serverUrl?.trim()) params.set('server_url', serverUrl.trim());
  if (modelDir?.trim()) params.set('model_dir', modelDir.trim());
  const qs = params.toString() ? `?${params.toString()}` : '';
  const res = await prismFetch(`/api/agent-swarm/voice/personaplex/status${qs}`, {
    cache: 'no-store',
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to inspect PersonaPlex status (${res.status})`);
  }
  return data as PersonaPlexStatus;
}

export async function startVoiceModelInstall(
  kind: 'asr' | 'tts' | 'kws' | 'personaplex',
  id: string,
  modelDir?: string | null,
  hfToken?: string | null,
): Promise<VoiceInstallJob> {
  const res = await prismFetch('/api/agent-swarm/voice/models/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      kind,
      id,
      model_dir: modelDir?.trim() || undefined,
      hf_token: hfToken?.trim() || undefined,
    }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to start download (${res.status})`);
  }
  return data as VoiceInstallJob;
}

export async function getVoiceInstallJob(jobId: string): Promise<VoiceInstallJob> {
  const res = await prismFetch(`/api/agent-swarm/voice/models/install/${encodeURIComponent(jobId)}`, {
    cache: 'no-store',
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Download job lookup failed (${res.status})`);
  }
  return data as VoiceInstallJob;
}

export async function cancelVoiceInstallJob(jobId: string): Promise<VoiceInstallJob> {
  const res = await prismFetch(`/api/agent-swarm/voice/models/install/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to cancel download (${res.status})`);
  }
  return data as VoiceInstallJob;
}

export async function deleteVoiceModel(
  kind: 'asr' | 'tts' | 'kws' | 'personaplex',
  id: string,
  modelDir?: string | null,
): Promise<void> {
  const qs = modelDir?.trim() ? `?model_dir=${encodeURIComponent(modelDir.trim())}` : '';
  const res = await prismFetch(
    `/api/agent-swarm/voice/models/${encodeURIComponent(kind)}/${encodeURIComponent(id)}${qs}`,
    { method: 'DELETE' },
  );
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new Error(data?.detail || `Failed to remove model (${res.status})`);
  }
}

export async function transcribeWavAudio(
  wavBlob: Blob,
  opts: {
    asrModel: string;
    language: VoiceLanguage;
    modelDir?: string | null;
    signal?: AbortSignal;
  },
): Promise<{
  text: string;
  language: string;
  model_id: string;
  runtime: string;
  local: boolean;
}> {
  const params = new URLSearchParams({
    asr_model: opts.asrModel,
    language: opts.language,
  });
  if (opts.modelDir?.trim()) {
    params.set('model_dir', opts.modelDir.trim());
  }
  const res = await prismFetch(`/api/agent-swarm/voice/transcribe?${params.toString()}`, {
    method: 'POST',
    headers: { 'Content-Type': 'audio/wav' },
    body: await wavBlob.arrayBuffer(),
    signal: opts.signal,
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const msg =
      data?.detail?.message ||
      (typeof data?.detail === 'string' ? data.detail : null) ||
      `Local speech recognition failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

export async function synthesizeVoiceWav(opts: {
  text: string;
  voice: string;
  speed?: number;
  modelDir?: string | null;
  signal?: AbortSignal;
}): Promise<ArrayBuffer> {
  const res = await prismFetch('/api/agent-swarm/voice/synthesize', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      text: opts.text,
      voice: opts.voice,
      speed: opts.speed ?? 1.0,
      model_dir: opts.modelDir?.trim() || undefined,
    }),
    signal: opts.signal,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    const msg =
      data?.detail?.message ||
      (typeof data?.detail === 'string' ? data.detail : null) ||
      `Local speech synthesis failed (${res.status})`;
    throw new Error(msg);
  }
  return res.arrayBuffer();
}

export async function testVoiceAudio(opts: {
  voice: string;
  language: VoiceLanguage;
  text?: string;
  speed?: number;
  modelDir?: string | null;
  signal?: AbortSignal;
}): Promise<ArrayBuffer> {
  const res = await prismFetch('/api/agent-swarm/voice/test', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      voice: opts.voice,
      language: opts.language,
      text: opts.text,
      speed: opts.speed ?? 1.0,
      model_dir: opts.modelDir?.trim() || undefined,
    }),
    signal: opts.signal,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    const msg =
      data?.detail?.message ||
      (typeof data?.detail === 'string' ? data.detail : null) ||
      `Voice test failed (${res.status})`;
    throw new Error(msg);
  }
  return res.arrayBuffer();
}

export async function getAudioInputDevices(): Promise<{
  backend: string;
  devices: AudioInputDevice[];
  error: string | null;
}> {
  const res = await prismFetch('/api/agent-swarm/voice/devices', { cache: 'no-store' });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    return { backend: 'none', devices: [], error: data?.detail || 'Failed to list audio devices.' };
  }
  return data;
}

export async function startNativeVoiceCapture(deviceId?: string | null): Promise<{
  capturing: boolean;
  backend: string;
  level: number;
  duration_seconds: number;
  error: string | null;
}> {
  const res = await prismFetch('/api/agent-swarm/voice/capture/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ device_id: deviceId || null }),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(
      data?.detail?.message ||
        (typeof data?.detail === 'string' ? data.detail : null) ||
        `Unable to open native microphone (${res.status})`,
    );
  }
  return data;
}

export async function getNativeVoiceCaptureStatus(): Promise<{
  capturing: boolean;
  backend: string;
  level: number;
  duration_seconds: number;
  error: string | null;
}> {
  const res = await prismFetch('/api/agent-swarm/voice/capture/status', { cache: 'no-store' });
  const data = await res.json().catch(() => null);
  if (!res.ok || !data) {
    return { capturing: false, backend: 'none', level: 0, duration_seconds: 0, error: null };
  }
  return data;
}

export async function stopNativeVoiceCapture(): Promise<Blob> {
  const res = await prismFetch('/api/agent-swarm/voice/capture/stop', { method: 'POST' });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new Error(
      data?.detail?.message ||
        (typeof data?.detail === 'string' ? data.detail : null) ||
        `Unable to stop microphone capture (${res.status})`,
    );
  }
  return res.blob();
}

export async function cancelNativeVoiceCapture(): Promise<void> {
  await prismFetch('/api/agent-swarm/voice/capture/cancel', { method: 'POST' }).catch(() => undefined);
}

export async function playWavNative(wavBytes: ArrayBuffer, signal?: AbortSignal): Promise<void> {
  const onAbort = () => {
    void stopNativePlayback();
  };
  if (signal) {
    if (signal.aborted) {
      throw new DOMException('Aborted', 'AbortError');
    }
    signal.addEventListener('abort', onAbort, { once: true });
  }
  try {
    const res = await prismFetch('/api/agent-swarm/voice/play', {
      method: 'POST',
      headers: { 'Content-Type': 'audio/wav' },
      body: wavBytes,
      signal,
    });
    if (!res.ok) {
      const data = await res.json().catch(() => null);
      throw new Error(
        data?.detail?.message ||
          (typeof data?.detail === 'string' ? data.detail : null) ||
          `Native audio playback failed (${res.status})`,
      );
    }
  } finally {
    signal?.removeEventListener('abort', onAbort);
  }
}

export async function stopNativePlayback(): Promise<void> {
  await prismFetch('/api/agent-swarm/voice/stop-playback', { method: 'POST' }).catch(() => undefined);
}

/**
 * Play synthesized WAV audio reliably across WebView and browser runtimes.
 * On Tauri Linux (WebKitGTK), native PipeWire/PulseAudio/ALSA playback avoids silent WebAudio sinks.
 */
export async function playWavReliable(
  wavBytes: ArrayBuffer,
  opts?: {
    signal?: AbortSignal;
    ctxRef?: { current: AudioContext | null };
    sourceRef?: { current: AudioBufferSourceNode | null };
    onAnalyser?: (analyser: AnalyserNode | null) => void;
  },
): Promise<void> {
  const signal = opts?.signal;
  if (signal?.aborted) {
    throw new DOMException('Aborted', 'AbortError');
  }

  const isDesktopWebview =
    typeof window !== 'undefined' &&
    Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
  const preferNativeLinux =
    isDesktopWebview &&
    typeof navigator !== 'undefined' &&
    /linux/i.test(navigator.platform || '');

  if (preferNativeLinux) {
    opts?.onAnalyser?.(null);
    await playWavNative(wavBytes, signal);
    return;
  }

  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    const ctx =
      opts?.ctxRef?.current && opts.ctxRef.current.state !== 'closed'
        ? opts.ctxRef.current
        : new AudioCtx();
    if (opts?.ctxRef) {
      opts.ctxRef.current = ctx;
    }
    if (ctx.state === 'suspended') {
      await ctx.resume();
    }
    const audioBuffer = await ctx.decodeAudioData(wavBytes.slice(0));
    if (signal?.aborted) {
      throw new DOMException('Aborted', 'AbortError');
    }

    await new Promise<void>((resolve, reject) => {
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      const src = ctx.createBufferSource();
      src.buffer = audioBuffer;
      src.connect(analyser);
      analyser.connect(ctx.destination);
      if (opts?.sourceRef) {
        opts.sourceRef.current = src;
      }
      opts?.onAnalyser?.(analyser);

      let settled = false;
      const maxWaitMs = Math.max(1500, Math.round(audioBuffer.duration * 1000 + 1200));
      const watchdog = window.setTimeout(() => finalize(), maxWaitMs);

      const finalize = (err?: unknown) => {
        if (settled) return;
        settled = true;
        window.clearTimeout(watchdog);
        signal?.removeEventListener('abort', onAbort);
        if (opts?.sourceRef) {
          opts.sourceRef.current = null;
        }
        opts?.onAnalyser?.(null);
        try {
          src.onended = null;
          src.stop();
          src.disconnect();
        } catch {
          // ignore
        }
        if (err) reject(err);
        else resolve();
      };

      const onAbort = () => finalize(new DOMException('Aborted', 'AbortError'));
      signal?.addEventListener('abort', onAbort, { once: true });
      src.onended = () => finalize();
      src.start(0);
    });
  } catch (err) {
    if ((err as Error)?.name === 'AbortError' || signal?.aborted) {
      throw err;
    }
    opts?.onAnalyser?.(null);
    await playWavNative(wavBytes, signal);
  }
}

export async function getWakeWordStatus(): Promise<WakeWordStatus> {
  const res = await prismFetch('/api/agent-swarm/voice/wake/status', { cache: 'no-store' });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to inspect wake-word status (${res.status})`);
  }
  return data as WakeWordStatus;
}

export async function startWakeWordListener(opts: {
  phrase?: string;
  modelId?: string;
  sensitivity?: number;
  deviceId?: string | null;
  modelDir?: string | null;
  captureMode?: 'auto' | 'stream';
}): Promise<WakeWordStatus> {
  const res = await prismFetch('/api/agent-swarm/voice/wake/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      phrase: opts.phrase || 'Prism',
      model_id: opts.modelId || 'sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01',
      sensitivity: opts.sensitivity ?? 0.6,
      device_id: opts.deviceId || null,
      model_dir: opts.modelDir?.trim() || undefined,
      capture_mode: opts.captureMode || 'auto',
    }),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const msg =
      data?.detail?.message ||
      (typeof data?.detail === 'string' ? data.detail : null) ||
      `Failed to start wake-word listener (${res.status})`;
    throw new Error(msg);
  }
  return data as WakeWordStatus;
}

export async function stopWakeWordListener(): Promise<WakeWordStatus> {
  const res = await prismFetch('/api/agent-swarm/voice/wake/stop', {
    method: 'POST',
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to stop wake-word listener (${res.status})`);
  }
  return data as WakeWordStatus;
}

export async function suppressWakeWordListener(suppressed: boolean): Promise<WakeWordStatus> {
  const res = await prismFetch('/api/agent-swarm/voice/wake/suppress', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ suppressed }),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to update wake-word suppression (${res.status})`);
  }
  return data as WakeWordStatus;
}

export async function unloadVoiceModels(kind: 'all' | 'asr' | 'tts' | 'kws' = 'all'): Promise<void> {
  await prismFetch('/api/agent-swarm/voice/unload', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind }),
  }).catch(() => undefined);
}

export interface PrismTurnRequest {
  transcript: string;
  model: string;
  provider: ModelProvider | string;
  api_key?: string;
  ollama_base_url?: string;
  max_agents?: number;
  worker_mode?: 'auto' | 'manual';
  human_in_loop?: boolean;
  chat_history?: Array<{ role: 'user' | 'assistant'; content: string }>;
  user_id?: string;
  github_user_id?: string;
  worker_models?: Array<{ model: string; provider: string; api_key?: string }>;
  selected_skills?: string[];
  decision_config?: Record<string, unknown>;
  answer_simple_in_floating?: boolean;
  open_complex_in_swarm?: boolean;
}

export interface PrismTurnResponse {
  route: 'floating_answer' | 'agent_swarm';
  transcript: string;
  reply?: string;
  agent_id?: string;
  agent?: SwarmAgent;
  provider: string;
  model: string;
  local: boolean;
  decision: TypedExecutionDecision | null;
  routing: {
    route: 'floating_answer' | 'agent_swarm';
    reason: string;
    conservative_override: boolean;
  };
}

export async function runPrismVoiceTurn(
  payload: PrismTurnRequest,
  signal?: AbortSignal,
): Promise<PrismTurnResponse> {
  const res = await prismFetch('/api/agent-swarm/voice/prism-turn', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const msg =
      data?.detail?.message ||
      (typeof data?.detail === 'string' ? data.detail : null) ||
      `Prism voice turn failed (${res.status})`;
    throw new Error(msg);
  }
  return data as PrismTurnResponse;
}
