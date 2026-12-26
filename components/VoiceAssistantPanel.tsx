/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { VoiceRing, useMicrophone } from 'voice-ring';
import {
  AlertTriangle,
  Cpu,
  Mic,
  MicOff,
  Settings,
  ShieldCheck,
  Square,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import type { VoiceSettings } from '@/lib/desktop-settings';
import {
  encodeFloat32ChunksToWav,
  getVoiceStatus,
  mapMicrophoneError,
  synthesizeVoiceWav,
  transcribeWavAudio,
  type VoiceStatusSnapshot,
} from '@/lib/voice-client';
import { cn } from '@/lib/utils';

export type VoiceAssistantPhase =
  | 'permission_required'
  | 'permission_denied'
  | 'idle'
  | 'listening'
  | 'processing_speech'
  | 'generating'
  | 'speaking'
  | 'stopped'
  | 'error';

export interface VoiceAssistantPanelProps {
  voiceSettings: VoiceSettings;
  selectedModel: string;
  selectedProvider: string;
  activeAgentStatus?: string | null;
  activeAgentResult?: string | null;
  activeAgentId?: string | null;
  onLaunchVoicePrompt: (transcript: string) => Promise<string | null>;
  onCancelActiveAgent?: () => Promise<void> | void;
  onOpenVoiceSettings: () => void;
  onClose?: () => void;
}

const PHASE_META: Record<
  VoiceAssistantPhase,
  { label: string; toneClass: string }
> = {
  permission_required: {
    label: 'Microphone permission required',
    toneClass: 'border-amber-400/35 bg-amber-400/10 text-amber-200',
  },
  permission_denied: {
    label: 'Microphone permission denied',
    toneClass: 'border-rose-500/40 bg-rose-500/15 text-rose-200',
  },
  idle: {
    label: 'Ready (Turn-Based)',
    toneClass: 'border-white/15 bg-white/[0.06] text-slate-200',
  },
  listening: {
    label: 'Listening…',
    toneClass: 'border-[#00df81]/40 bg-[#00df81]/15 text-[#00df81]',
  },
  processing_speech: {
    label: 'Processing speech (sherpa-onnx)…',
    toneClass: 'border-sky-400/35 bg-sky-400/15 text-sky-200',
  },
  generating: {
    label: 'Generating agent response…',
    toneClass: 'border-sky-400/35 bg-sky-400/15 text-sky-200',
  },
  speaking: {
    label: 'Speaking response…',
    toneClass: 'border-[#00df81]/40 bg-[#00df81]/15 text-[#00df81]',
  },
  stopped: {
    label: 'Stopped',
    toneClass: 'border-white/15 bg-white/[0.06] text-slate-300',
  },
  error: {
    label: 'Error',
    toneClass: 'border-rose-500/40 bg-rose-500/15 text-rose-200',
  },
};

export function VoiceAssistantPanel({
  voiceSettings,
  selectedModel,
  selectedProvider,
  activeAgentStatus,
  activeAgentResult,
  activeAgentId,
  onLaunchVoicePrompt,
  onCancelActiveAgent,
  onOpenVoiceSettings,
  onClose,
}: VoiceAssistantPanelProps) {
  const mic = useMicrophone({
    constraints: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });

  const [phase, setPhase] = useState<VoiceAssistantPhase>('idle');
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatusSnapshot | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [playbackAnalyser, setPlaybackAnalyser] = useState<AnalyserNode | null>(null);
  const [lastTurnAgentId, setLastTurnAgentId] = useState<string | null>(null);

  const chunksRef = useRef<Float32Array[]>([]);
  const sampleRateRef = useRef<number>(16000);
  const captureCtxRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const sourceNodeRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const playbackCtxRef = useRef<AudioContext | null>(null);
  const playbackSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const activeRunIdRef = useRef<string | null>(null);
  const spokenRunIdRef = useRef<string | null>(null);
  const phaseRef = useRef<VoiceAssistantPhase>('idle');

  const setPhaseSync = useCallback((next: VoiceAssistantPhase) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  const refreshStatus = useCallback(async () => {
    setStatusLoading(true);
    try {
      const snap = await getVoiceStatus(voiceSettings.model_dir);
      setVoiceStatus(snap);
    } catch {
      setVoiceStatus(null);
    } finally {
      setStatusLoading(false);
    }
  }, [voiceSettings.model_dir]);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  useEffect(() => {
    if (mic.state === 'denied') {
      setPhaseSync('permission_denied');
      setErrorMessage(
        'Microphone permission was denied. Enable microphone access in your OS or browser settings and click Retry.',
      );
    } else if (mic.state === 'unsupported') {
      setPhaseSync('error');
      setErrorMessage('Microphone capture is unsupported in this browser runtime.');
    }
  }, [mic.state, setPhaseSync]);

  const teardownCaptureNodes = useCallback(() => {
    try {
      processorRef.current?.disconnect();
      sourceNodeRef.current?.disconnect();
    } catch {
      // ignore disconnect errors
    }
    processorRef.current = null;
    sourceNodeRef.current = null;
    if (captureCtxRef.current && captureCtxRef.current.state !== 'closed') {
      void captureCtxRef.current.close().catch(() => undefined);
    }
    captureCtxRef.current = null;
    mic.stop();
  }, [mic]);

  const stopPlayback = useCallback(
    (markStopped = true) => {
      if (abortControllerRef.current && phaseRef.current === 'speaking') {
        abortControllerRef.current.abort();
      }
      if (playbackSourceRef.current) {
        try {
          playbackSourceRef.current.onended = null;
          playbackSourceRef.current.stop();
          playbackSourceRef.current.disconnect();
        } catch {
          // already stopped
        }
        playbackSourceRef.current = null;
      }
      setPlaybackAnalyser(null);
      if (markStopped) {
        setPhaseSync('stopped');
      }
    },
    [setPhaseSync],
  );

  const cancelAllOperations = useCallback(async () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    chunksRef.current = [];
    teardownCaptureNodes();
    stopPlayback(false);
    const shouldCancelAgent =
      phaseRef.current === 'generating' && activeRunIdRef.current && onCancelActiveAgent;
    activeRunIdRef.current = null;
    if (shouldCancelAgent) {
      try {
        await onCancelActiveAgent();
      } catch {
        // ignore cancel errors
      }
    }
    setPhaseSync('stopped');
  }, [onCancelActiveAgent, setPhaseSync, stopPlayback, teardownCaptureNodes]);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
      chunksRef.current = [];
      teardownCaptureNodes();
      if (playbackSourceRef.current) {
        try {
          playbackSourceRef.current.stop();
        } catch {
          // ignore
        }
      }
      if (playbackCtxRef.current && playbackCtxRef.current.state !== 'closed') {
        void playbackCtxRef.current.close().catch(() => undefined);
      }
    };
  }, [teardownCaptureNodes]);

  const readinessIssues = useMemo(() => {
    if (!voiceSettings.enabled) {
      return {
        ready: false,
        message: 'Local voice is currently disabled. Enable it in Settings -> Voice Assistant.',
      };
    }
    if (!voiceStatus) return { ready: true, message: null as string | null };
    if (!voiceStatus.runtime.available) {
      return {
        ready: false,
        message: voiceStatus.runtime.error || 'sherpa-onnx runtime is unavailable in this build.',
      };
    }
    const asrReady = voiceStatus.asr_models.some(
      (m) => m.id === voiceSettings.asr_model && m.installed,
    );
    const ttsReady = voiceStatus.tts_voices.some(
      (v) => v.id === voiceSettings.voice && v.installed,
    );
    if (!asrReady && !ttsReady) {
      return {
        ready: false,
        message: 'Speech recognition (ASR) and voice (TTS) models are not installed yet.',
      };
    }
    if (!asrReady) {
      return {
        ready: false,
        message: `ASR model "${voiceSettings.asr_model}" is missing. Download it in Voice Settings.`,
      };
    }
    if (!ttsReady) {
      return {
        ready: false,
        message: `TTS voice "${voiceSettings.voice}" is missing. Download it in Voice Settings.`,
      };
    }
    return { ready: true, message: null as string | null };
  }, [voiceSettings.asr_model, voiceSettings.enabled, voiceSettings.voice, voiceStatus]);

  const speakResponse = useCallback(
    async (text: string) => {
      const controller = new AbortController();
      abortControllerRef.current = controller;
      setPhaseSync('speaking');
      try {
        const wavBytes = await synthesizeVoiceWav({
          text,
          voice: voiceSettings.voice,
          modelDir: voiceSettings.model_dir,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;

        const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        if (!playbackCtxRef.current || playbackCtxRef.current.state === 'closed') {
          playbackCtxRef.current = new AudioCtx();
        }
        const ctx = playbackCtxRef.current;
        if (ctx.state === 'suspended') {
          await ctx.resume();
        }

        const audioBuffer = await ctx.decodeAudioData(wavBytes.slice(0));
        if (controller.signal.aborted) return;

        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        const src = ctx.createBufferSource();
        src.buffer = audioBuffer;
        src.connect(analyser);
        analyser.connect(ctx.destination);

        playbackSourceRef.current = src;
        setPlaybackAnalyser(analyser);
        src.onended = () => {
          playbackSourceRef.current = null;
          setPlaybackAnalyser(null);
          if (phaseRef.current === 'speaking') {
            setPhaseSync('idle');
          }
        };
        src.start(0);
      } catch (err) {
        if ((err as Error)?.name === 'AbortError') {
          setPhaseSync('stopped');
          return;
        }
        setPhaseSync('error');
        setErrorMessage(
          err instanceof Error ? err.message : 'Failed to synthesize or play speech.',
        );
      }
    },
    [setPhaseSync, voiceSettings.model_dir, voiceSettings.voice],
  );

  // Trigger TTS playback when the voice-initiated agent run finishes
  useEffect(() => {
    if (
      phase !== 'generating' ||
      !activeRunIdRef.current ||
      activeAgentId !== activeRunIdRef.current
    ) {
      return;
    }

    if (activeAgentStatus === 'completed' && activeAgentResult) {
      if (spokenRunIdRef.current === activeAgentId) return;
      spokenRunIdRef.current = activeAgentId;
      void speakResponse(activeAgentResult);
      return;
    }

    if (activeAgentStatus === 'failed') {
      activeRunIdRef.current = null;
      setPhaseSync('error');
      setErrorMessage(
        activeAgentResult || 'Agent execution failed before generating a spoken response.',
      );
      return;
    }

    if (activeAgentStatus === 'cancelled') {
      activeRunIdRef.current = null;
      setPhaseSync('stopped');
    }
  }, [activeAgentId, activeAgentResult, activeAgentStatus, phase, setPhaseSync, speakResponse]);

  const startListening = useCallback(async () => {
    if (phaseRef.current === 'listening' || phaseRef.current === 'processing_speech') return;
    if (!readinessIssues.ready) {
      setErrorMessage(readinessIssues.message);
      setPhaseSync('error');
      return;
    }

    stopPlayback(false);
    setErrorMessage(null);
    chunksRef.current = [];
    setPhaseSync('permission_required');

    const stream = await mic.start();
    if (!stream) {
      const mapped = mapMicrophoneError(mic.error || new Error('PermissionDeniedError'));
      setPhaseSync(mapped.code === 'permission_denied' ? 'permission_denied' : 'error');
      setErrorMessage(mapped.message);
      return;
    }

    try {
      const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      if (ctx.state === 'suspended') {
        await ctx.resume();
      }
      sampleRateRef.current = ctx.sampleRate || 16000;
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      const muteGain = ctx.createGain();
      muteGain.gain.value = 0;

      processor.onaudioprocess = (event) => {
        if (phaseRef.current !== 'listening') return;
        const input = event.inputBuffer.getChannelData(0);
        chunksRef.current.push(new Float32Array(input));
      };

      source.connect(processor);
      processor.connect(muteGain);
      muteGain.connect(ctx.destination);

      captureCtxRef.current = ctx;
      processorRef.current = processor;
      sourceNodeRef.current = source;
      setPhaseSync('listening');
    } catch (err) {
      teardownCaptureNodes();
      setPhaseSync('error');
      setErrorMessage(
        err instanceof Error ? err.message : 'Unable to open browser audio capture pipeline.',
      );
    }
  }, [mic, readinessIssues.message, readinessIssues.ready, setPhaseSync, stopPlayback, teardownCaptureNodes]);

  const finishListeningAndRunTurn = useCallback(async () => {
    if (phaseRef.current !== 'listening') return;
    const capturedChunks = chunksRef.current;
    chunksRef.current = [];
    const sr = sampleRateRef.current;
    teardownCaptureNodes();

    const wavBlob = encodeFloat32ChunksToWav(capturedChunks, sr, 16000);
    if (wavBlob.size <= 44) {
      setPhaseSync('error');
      setErrorMessage('No microphone audio was captured. Hold and speak before releasing.');
      return;
    }

    const controller = new AbortController();
    abortControllerRef.current = controller;
    setPhaseSync('processing_speech');

    try {
      const result = await transcribeWavAudio(wavBlob, {
        asrModel: voiceSettings.asr_model,
        language: voiceSettings.language,
        modelDir: voiceSettings.model_dir,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;

      const text = (result.text || '').trim();
      if (!text) {
        setPhaseSync('error');
        setErrorMessage('No intelligible speech detected. Try speaking clearly closer to the mic.');
        return;
      }

      setPhaseSync('generating');
      const launchedId = await onLaunchVoicePrompt(text);
      if (controller.signal.aborted) return;
      if (!launchedId) {
        setPhaseSync('error');
        setErrorMessage('Could not start agent turn for spoken prompt.');
        return;
      }
      activeRunIdRef.current = launchedId;
      spokenRunIdRef.current = null;
      setLastTurnAgentId(launchedId);
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') {
        setPhaseSync('stopped');
        return;
      }
      setPhaseSync('error');
      setErrorMessage(
        err instanceof Error ? err.message : 'Voice transcription failed.',
      );
    }
  }, [
    onLaunchVoicePrompt,
    setPhaseSync,
    teardownCaptureNodes,
    voiceSettings.asr_model,
    voiceSettings.language,
    voiceSettings.model_dir,
  ]);

  const ringState: 'idle' | 'listening' | 'speaking' | 'processing' =
    phase === 'listening'
      ? 'listening'
      : phase === 'speaking'
      ? 'speaking'
      : phase === 'processing_speech' || phase === 'generating'
      ? 'processing'
      : 'idle';

  const ringEmotion: 'positive' | 'negative' | 'calm' =
    phase === 'error' || phase === 'permission_denied'
      ? 'negative'
      : phase === 'listening' || phase === 'speaking'
      ? 'positive'
      : 'calm';

  const meta = PHASE_META[phase];
  const isOllamaActive = selectedProvider.toLowerCase() === 'ollama';
  const isBusy = phase === 'processing_speech' || phase === 'generating';

  return (
    <div className="rounded-2xl border border-white/[0.1] bg-[#0a0f17]/95 p-4 text-white shadow-2xl backdrop-blur-xl">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] pb-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold text-white">
              Turn-Based Local Voice Assistant
            </span>
            <span className="rounded-md bg-[#00df81]/15 px-1.5 py-0.5 font-mono text-[10px] text-[#00df81]">
              sherpa-onnx
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Audio is captured and spoken locally in memory — never saved by default.
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onOpenVoiceSettings}
            className="inline-flex items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-[11px] text-slate-200 hover:bg-white/[0.09] cursor-pointer"
          >
            <Settings className="size-3" />
            Voice Setup
          </button>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close voice assistant"
              className="rounded-lg p-1 text-slate-400 hover:bg-white/[0.06] hover:text-white cursor-pointer"
            >
              <X className="size-4" />
            </button>
          )}
        </div>
      </div>

      <div className="mt-4 flex flex-col items-center gap-3">
        <div className="relative flex items-center justify-center">
          <VoiceRing
            type="ring"
            state={ringState}
            stream={phase === 'listening' ? mic.stream : null}
            analyser={phase === 'speaking' ? playbackAnalyser : null}
            emotion={ringEmotion}
            size={140}
            theme="dark"
            hoverBend
          />
        </div>

        <div className="flex flex-wrap items-center justify-center gap-2">
          <span
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full border px-3 py-1 font-mono text-[11px]',
              meta.toneClass,
            )}
          >
            {phase === 'speaking' ? <Volume2 className="size-3" /> : <Mic className="size-3" />}
            {meta.label}
          </span>

          <span
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10.5px]',
              isOllamaActive
                ? 'border-emerald-400/35 bg-emerald-400/10 text-emerald-300'
                : 'border-amber-400/30 bg-amber-400/10 text-amber-200',
            )}
          >
            {isOllamaActive ? <Cpu className="size-3" /> : <ShieldCheck className="size-3" />}
            {isOllamaActive
              ? `Offline · Ollama (${selectedModel})`
              : `${selectedProvider}/${selectedModel} · Transcript sent to selected provider`}
          </span>
        </div>

        {!statusLoading && !readinessIssues.ready && (
          <div className="w-full rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200 flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-2">
              <AlertTriangle className="size-4 shrink-0" />
              {readinessIssues.message}
            </span>
            <button
              type="button"
              onClick={onOpenVoiceSettings}
              className="rounded-md bg-amber-400/20 px-2.5 py-1 font-medium text-amber-100 hover:bg-amber-400/30 cursor-pointer"
            >
              Configure Models
            </button>
          </div>
        )}

        {errorMessage && (
          <div className="w-full rounded-xl border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200">
            {errorMessage}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-center gap-2.5 pt-1">
          {voiceSettings.input_mode === 'push_to_talk' ? (
            <button
              type="button"
              disabled={isBusy || !readinessIssues.ready}
              onPointerDown={(e) => {
                e.preventDefault();
                void startListening();
              }}
              onPointerUp={() => void finishListeningAndRunTurn()}
              onPointerCancel={() => void finishListeningAndRunTurn()}
              onKeyDown={(e) => {
                if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) {
                  e.preventDefault();
                  void startListening();
                }
              }}
              onKeyUp={(e) => {
                if (e.key === ' ' || e.key === 'Enter') {
                  e.preventDefault();
                  void finishListeningAndRunTurn();
                }
              }}
              className={cn(
                'inline-flex h-10 select-none items-center gap-2 rounded-xl px-4 text-xs font-semibold transition-all cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
                phase === 'listening'
                  ? 'bg-rose-500 text-white shadow-lg shadow-rose-500/25'
                  : 'bg-[#00df81] text-[#06190e] hover:opacity-90',
              )}
            >
              {phase === 'listening' ? <MicOff className="size-4" /> : <Mic className="size-4" />}
              {phase === 'listening' ? 'Release to Send' : 'Hold to Speak (Push-to-Talk)'}
            </button>
          ) : (
            <button
              type="button"
              disabled={isBusy || !readinessIssues.ready}
              onClick={() => {
                if (phase === 'listening') {
                  void finishListeningAndRunTurn();
                } else {
                  void startListening();
                }
              }}
              className={cn(
                'inline-flex h-10 items-center gap-2 rounded-xl px-4 text-xs font-semibold transition-all cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed',
                phase === 'listening'
                  ? 'bg-rose-500 text-white'
                  : 'bg-[#00df81] text-[#06190e] hover:opacity-90',
              )}
            >
              {phase === 'listening' ? <Square className="size-3.5" /> : <Mic className="size-4" />}
              {phase === 'listening' ? 'Finish Turn' : 'Start Speaking'}
            </button>
          )}

          {phase === 'speaking' && (
            <button
              type="button"
              onClick={() => stopPlayback(true)}
              className="inline-flex h-10 items-center gap-1.5 rounded-xl border border-amber-400/35 bg-amber-400/15 px-3.5 text-xs font-medium text-amber-200 hover:bg-amber-400/25 cursor-pointer"
            >
              <VolumeX className="size-4" />
              Stop Playback
            </button>
          )}

          {(phase === 'listening' ||
            phase === 'processing_speech' ||
            phase === 'generating' ||
            phase === 'speaking') && (
            <button
              type="button"
              onClick={() => void cancelAllOperations()}
              className="inline-flex h-10 items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/15 px-3.5 text-xs font-medium text-rose-200 hover:bg-rose-500/25 cursor-pointer"
            >
              <Square className="size-3.5" />
              Cancel
            </button>
          )}
        </div>

        <p className="text-center text-[10.5px] text-slate-500">
          Turn-based interaction (not full-duplex/interruptible). Voice models:{' '}
          <span className="font-mono text-slate-400">{voiceSettings.asr_model}</span> →{' '}
          <span className="font-mono text-slate-400">{voiceSettings.voice}</span> ({voiceSettings.language.toUpperCase()}).
          {lastTurnAgentId ? ` Active turn: ${lastTurnAgentId.slice(0, 8)}.` : ''}
        </p>
      </div>
    </div>
  );
}
