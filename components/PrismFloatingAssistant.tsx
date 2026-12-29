/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import {
  AlertTriangle,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Mic,
  MicOff,
  Send,
  Settings,
  Sparkles,
  Square,
  VolumeX,
  X,
} from 'lucide-react';
import SignalOrb from '@/components/SignalOrb';
import {
  DEFAULT_VOICE_SETTINGS,
  getAppSettings,
  type AppSettings,
  type VoiceSettings,
} from '@/lib/desktop-settings';
import {
  BYOK_PROVIDERS,
  getAllPromptModels,
  getConfiguredProvidersSnapshot,
  getProviderForModel,
  getStoredApiKey,
  getIntelligentByokWorkerModels,
  syncDesktopProviderStatuses,
} from '@/lib/byok-storage';
import {
  fetchOllamaStatus,
  getCachedOllamaBaseUrl,
  getCachedOllamaModels,
} from '@/lib/ollama-client';
import {
  cancelNativeVoiceCapture,
  encodeFloat32ChunksToWav,
  getNativeVoiceCaptureStatus,
  getVoiceStatus,
  mapMicrophoneError,
  playWavNative,
  runPrismVoiceTurn,
  startNativeVoiceCapture,
  stopNativeVoiceCapture,
  suppressWakeWordListener,
  synthesizeVoiceWav,
  transcribeWavAudio,
  unloadVoiceModels,
  type VoiceStatusSnapshot,
} from '@/lib/voice-client';
import {
  hidePrismAssistant,
  mapPhaseToOrbProps,
  openMainToAgent,
  openMainToSettings,
  resizePrismAssistant,
  type PrismAssistantPhase,
} from '@/lib/prism-assistant';
import { cn } from '@/lib/utils';

export type { PrismAssistantPhase };

interface FloatingTurn {
  role: 'user' | 'assistant';
  content: string;
  route?: 'floating_answer' | 'agent_swarm';
  agentId?: string;
}

export interface PrismFloatingAssistantProps {
  /** True when mounted inside the dedicated Tauri floating window (`/prism-assistant`). */
  standaloneWindow?: boolean;
  /** Controlled visibility when embedded as a web overlay. */
  open?: boolean;
  onRequestClose?: () => void;
}

const LONG_ANSWER_CHAR_LIMIT = 260;

function resolveActiveModelAndProvider(settings: AppSettings | null): {
  model: string;
  provider: string;
  ollamaBaseUrl: string;
} {
  const storedKeys = getConfiguredProvidersSnapshot();
  const ollamaModels = settings?.ollama?.enabled ? getCachedOllamaModels() : [];
  const ollamaBaseUrl =
    settings?.ollama?.base_url || getCachedOllamaBaseUrl() || 'http://localhost:11434';

  const savedModel =
    typeof window !== 'undefined' ? localStorage.getItem('prism_swarm_model') : null;
  const available = getAllPromptModels(storedKeys, ollamaModels);

  if (savedModel && available.some((m) => m.id === savedModel)) {
    const prov = getProviderForModel(savedModel);
    if (prov === 'ollama') {
      return { model: savedModel, provider: 'ollama', ollamaBaseUrl };
    }
    const hasSavedKey = Boolean(
      storedKeys[prov]?.trim() || settings?.providers?.configured?.includes(prov),
    );
    if (hasSavedKey) {
      return { model: savedModel, provider: prov, ollamaBaseUrl };
    }
  }

  if (settings?.ollama?.enabled && settings.ollama.default_model) {
    return {
      model: settings.ollama.default_model,
      provider: 'ollama',
      ollamaBaseUrl,
    };
  }

  const configuredFromSettings = settings?.providers?.configured || [];
  for (const provId of configuredFromSettings) {
    const provSpec = BYOK_PROVIDERS.find((p) => p.id === provId);
    const rec = provSpec?.models.find((m) => m.recommended) || provSpec?.models[0];
    if (rec) {
      return { model: rec.id, provider: provId, ollamaBaseUrl };
    }
  }

  const smart = getIntelligentByokWorkerModels(storedKeys, 1);
  const picked = smart[0] || 'nvidia/nemotron-3.5-lightning-30b-a3b';
  return {
    model: picked,
    provider: getProviderForModel(picked),
    ollamaBaseUrl,
  };
}

export function PrismFloatingAssistant({
  standaloneWindow = false,
  open = true,
  onRequestClose,
}: PrismFloatingAssistantProps) {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatusSnapshot | null>(null);
  const [phase, setPhase] = useState<PrismAssistantPhase>('idle');
  const [windowVisible, setWindowVisible] = useState<boolean>(standaloneWindow ? false : open);
  const [inputText, setInputText] = useState('');
  const [transcript, setTranscript] = useState('');
  const [answerText, setAnswerText] = useState('');
  const [answerExpanded, setAnswerExpanded] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [handoffNotice, setHandoffNotice] = useState<string | null>(null);
  const [turns, setTurns] = useState<FloatingTurn[]>([]);
  const [liveLevel, setLiveLevel] = useState<number | undefined>(undefined);
  const [reducedMotion, setReducedMotion] = useState(false);
  const [modelMeta, setModelMeta] = useState(() => resolveActiveModelAndProvider(null));

  const phaseRef = useRef<PrismAssistantPhase>('idle');
  const visibleRef = useRef<boolean>(windowVisible);
  const settingsRef = useRef<AppSettings | null>(null);
  const turnsRef = useRef<FloatingTurn[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const captureCtxRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const sourceNodeRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const micAnalyserRef = useRef<AnalyserNode | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);
  const sampleRateRef = useRef<number>(16000);
  const rafLevelRef = useRef<number>(0);

  const playbackCtxRef = useRef<AudioContext | null>(null);
  const playbackSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const playbackAnalyserRef = useRef<AnalyserNode | null>(null);

  const idleTimerRef = useRef<number | null>(null);
  const unloadTimerRef = useRef<number | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const nativeCaptureRef = useRef<boolean>(false);
  const nativePollRef = useRef<number | null>(null);

  const voiceSettings: VoiceSettings = settings?.voice || DEFAULT_VOICE_SETTINGS;
  const accentColor = settings?.appearance?.accent_color || '#00df81';

  const setPhaseSync = useCallback((next: PrismAssistantPhase) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  useEffect(() => {
    visibleRef.current = windowVisible;
  }, [windowVisible]);

  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    setReducedMotion(mq.matches);
    const onChange = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const stopLevelMeter = useCallback(() => {
    if (rafLevelRef.current) {
      cancelAnimationFrame(rafLevelRef.current);
      rafLevelRef.current = 0;
    }
    setLiveLevel(undefined);
  }, []);

  const startLevelMeter = useCallback(
    (analyser: AnalyserNode | null) => {
      stopLevelMeter();
      if (!analyser || !visibleRef.current) return;
      const buf = new Uint8Array(analyser.fftSize);
      const tick = () => {
        if (!visibleRef.current) {
          stopLevelMeter();
          return;
        }
        analyser.getByteTimeDomainData(buf);
        let sumSq = 0;
        for (let i = 0; i < buf.length; i++) {
          const v = (buf[i] - 128) / 128;
          sumSq += v * v;
        }
        const rms = Math.sqrt(sumSq / buf.length);
        // Normalize typical conversational RMS into [0..1]
        setLiveLevel(Math.min(1, Math.max(0, rms * 4.2)));
        rafLevelRef.current = requestAnimationFrame(tick);
      };
      rafLevelRef.current = requestAnimationFrame(tick);
    },
    [stopLevelMeter],
  );

  const teardownCapture = useCallback(() => {
    stopLevelMeter();
    if (nativePollRef.current !== null) {
      window.clearInterval(nativePollRef.current);
      nativePollRef.current = null;
    }
    if (nativeCaptureRef.current) {
      nativeCaptureRef.current = false;
      void cancelNativeVoiceCapture();
    }
    try {
      processorRef.current?.disconnect();
      sourceNodeRef.current?.disconnect();
    } catch {
      // ignore
    }
    processorRef.current = null;
    sourceNodeRef.current = null;
    micAnalyserRef.current = null;
    if (captureCtxRef.current && captureCtxRef.current.state !== 'closed') {
      void captureCtxRef.current.close().catch(() => undefined);
    }
    captureCtxRef.current = null;
    if (micStreamRef.current) {
      for (const track of micStreamRef.current.getTracks()) {
        track.stop();
      }
      micStreamRef.current = null;
    }
  }, [stopLevelMeter]);

  const stopPlayback = useCallback(
    (resetPhase = true) => {
      if (playbackSourceRef.current) {
        try {
          playbackSourceRef.current.onended = null;
          playbackSourceRef.current.stop();
          playbackSourceRef.current.disconnect();
        } catch {
          // ignore
        }
        playbackSourceRef.current = null;
      }
      playbackAnalyserRef.current = null;
      stopLevelMeter();
      if (resetPhase && phaseRef.current === 'speaking') {
        setPhaseSync('idle');
      }
    },
    [setPhaseSync, stopLevelMeter],
  );

  const clearTimers = useCallback(() => {
    if (idleTimerRef.current !== null) {
      window.clearTimeout(idleTimerRef.current);
      idleTimerRef.current = null;
    }
    if (unloadTimerRef.current !== null) {
      window.clearTimeout(unloadTimerRef.current);
      unloadTimerRef.current = null;
    }
  }, []);

  const cancelActiveOperations = useCallback(
    (nextPhase: PrismAssistantPhase = 'stopped') => {
      abortRef.current?.abort();
      abortRef.current = null;
      chunksRef.current = [];
      teardownCapture();
      stopPlayback(false);
      setPhaseSync(nextPhase);
    },
    [setPhaseSync, stopPlayback, teardownCapture],
  );

  const refreshRuntimeContext = useCallback(async () => {
    try {
      const next = await getAppSettings();
      settingsRef.current = next;
      setSettings(next);
      if (next.ollama?.enabled) {
        await fetchOllamaStatus(next.ollama.base_url, {
          publishToCatalogue: true,
          enabled: true,
        }).catch(() => undefined);
      }
      await syncDesktopProviderStatuses().catch(() => undefined);
      setModelMeta(resolveActiveModelAndProvider(next));
      const vs = await getVoiceStatus(next.voice.model_dir, next.voice.personaplex_url).catch(() => null);
      if (vs) setVoiceStatus(vs);
      return next;
    } catch {
      return settingsRef.current;
    }
  }, []);

  useEffect(() => {
    void refreshRuntimeContext();
  }, [refreshRuntimeContext]);

  const scheduleIdleReturn = useCallback(() => {
    clearTimers();
    const cur = settingsRef.current?.voice || DEFAULT_VOICE_SETTINGS;
    if (!cur.auto_idle_return) return;
    const timeoutMs = Math.max(5, Math.min(300, cur.session_timeout_seconds || 30)) * 1000;
    idleTimerRef.current = window.setTimeout(() => {
      if (phaseRef.current === 'idle' || phaseRef.current === 'stopped') {
        setPhaseSync('idle');
        if (standaloneWindow) {
          void suppressWakeWordListener(false).catch(() => undefined);
          void hidePrismAssistant();
        }
      }
    }, timeoutMs);
    // Unload optional ASR/TTS models after 2 minutes of inactivity to keep RAM lean
    unloadTimerRef.current = window.setTimeout(() => {
      if (!visibleRef.current) {
        void unloadVoiceModels('asr');
        void unloadVoiceModels('tts');
      }
    }, 120_000);
  }, [clearTimers, setPhaseSync, standaloneWindow]);

  const speakReply = useCallback(
    async (text: string) => {
      const vSettings = settingsRef.current?.voice || DEFAULT_VOICE_SETTINGS;
      if (!vSettings.enabled || !vSettings.speak_responses || !vSettings.auto_speak) {
        setPhaseSync('idle');
        scheduleIdleReturn();
        return;
      }

      const controller = new AbortController();
      abortRef.current = controller;
      setPhaseSync('speaking');
      try {
        const wavBytes = await synthesizeVoiceWav({
          text,
          voice: vSettings.voice,
          modelDir: vSettings.model_dir,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;

        try {
          const AudioCtx =
            window.AudioContext ||
            (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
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
          playbackAnalyserRef.current = analyser;
          startLevelMeter(analyser);

          src.onended = () => {
            playbackSourceRef.current = null;
            playbackAnalyserRef.current = null;
            stopLevelMeter();
            if (phaseRef.current === 'speaking') {
              setPhaseSync('idle');
              scheduleIdleReturn();
            }
          };
          src.start(0);
        } catch {
          if (controller.signal.aborted) return;
          stopLevelMeter();
          await playWavNative(wavBytes);
          if (phaseRef.current === 'speaking') {
            setPhaseSync('idle');
            scheduleIdleReturn();
          }
        }
      } catch (err) {
        stopLevelMeter();
        if ((err as Error)?.name === 'AbortError') {
          setPhaseSync('stopped');
          return;
        }
        setErrorMessage(
          err instanceof Error ? err.message : 'Unable to play spoken reply.',
        );
        setPhaseSync('idle');
        scheduleIdleReturn();
      }
    },
    [scheduleIdleReturn, setPhaseSync, startLevelMeter, stopLevelMeter],
  );

  const submitPrompt = useCallback(
    async (rawText: string) => {
      const cleaned = rawText.trim();
      if (!cleaned) return;

      clearTimers();
      stopPlayback(false);
      setErrorMessage(null);
      setHandoffNotice(null);
      setTranscript(cleaned);
      setInputText('');
      setAnswerExpanded(false);

      const curSettings = settingsRef.current || (await refreshRuntimeContext());
      const activeMeta = resolveActiveModelAndProvider(curSettings);
      setModelMeta(activeMeta);

      const controller = new AbortController();
      abortRef.current = controller;
      setPhaseSync('processing');

      const apiKey =
        activeMeta.provider === 'ollama' || isTauri()
          ? undefined
          : getStoredApiKey(activeMeta.provider) || undefined;

      const historyPayload = turnsRef.current.slice(-8).map((t) => ({
        role: t.role,
        content: t.content,
      }));

      try {
        const res = await runPrismVoiceTurn(
          {
            transcript: cleaned,
            model: activeMeta.model,
            provider: activeMeta.provider,
            api_key: apiKey,
            ollama_base_url:
              activeMeta.provider === 'ollama' ? activeMeta.ollamaBaseUrl : undefined,
            worker_mode: 'auto',
            max_agents: 4,
            chat_history: historyPayload,
            decision_config: curSettings?.decision_engine as Record<string, unknown> | undefined,
            answer_simple_in_floating:
              curSettings?.voice?.answer_simple_in_floating ?? true,
            open_complex_in_swarm: curSettings?.voice?.open_complex_in_swarm ?? true,
          },
          controller.signal,
        );
        if (controller.signal.aborted) return;

        if (res.route === 'agent_swarm' && res.agent_id) {
          setPhaseSync('agent_working');
          setHandoffNotice('Continuing in PrismSpace Agent Swarm…');
          setAnswerText('');
          setTurns((prev) => [
            ...prev,
            { role: 'user', content: cleaned, route: 'agent_swarm', agentId: res.agent_id },
          ]);

          window.setTimeout(() => {
            void suppressWakeWordListener(false).catch(() => undefined);
            void openMainToAgent({
              agentId: res.agent_id!,
              transcript: cleaned,
              agent: res.agent,
              chatHistory: historyPayload,
            });
            if (!standaloneWindow) {
              onRequestClose?.();
            }
          }, 420);
          return;
        }

        const reply = (res.reply || '').trim() || 'Done.';
        setAnswerText(reply);
        setTurns((prev) => [
          ...prev,
          { role: 'user', content: cleaned, route: 'floating_answer' },
          { role: 'assistant', content: reply, route: 'floating_answer' },
        ]);
        await speakReply(reply);
      } catch (err) {
        if ((err as Error)?.name === 'AbortError') {
          setPhaseSync('stopped');
          return;
        }
        setPhaseSync('error');
        setErrorMessage(
          err instanceof Error ? err.message : 'Unable to process request.',
        );
      }
    },
    [
      clearTimers,
      onRequestClose,
      refreshRuntimeContext,
      setPhaseSync,
      speakReply,
      standaloneWindow,
      stopPlayback,
    ],
  );

  const finishListeningAndTranscribe = useCallback(async () => {
    if (phaseRef.current !== 'listening' && phaseRef.current !== 'wake_detected') return;
    if (nativePollRef.current !== null) {
      window.clearInterval(nativePollRef.current);
      nativePollRef.current = null;
    }

    let wavBlob: Blob;
    if (nativeCaptureRef.current) {
      nativeCaptureRef.current = false;
      stopLevelMeter();
      try {
        wavBlob = await stopNativeVoiceCapture();
      } catch (err) {
        setPhaseSync('error');
        setErrorMessage(
          err instanceof Error ? err.message : 'No speech captured.',
        );
        return;
      }
    } else {
      const chunks = chunksRef.current;
      chunksRef.current = [];
      const sr = sampleRateRef.current;
      teardownCapture();
      wavBlob = encodeFloat32ChunksToWav(chunks, sr, 16000);
    }

    if (wavBlob.size <= 44) {
      setPhaseSync('idle');
      setErrorMessage('No speech captured. Hold mic or type your question below.');
      return;
    }

    const vSettings = settingsRef.current?.voice || DEFAULT_VOICE_SETTINGS;
    const controller = new AbortController();
    abortRef.current = controller;
    setPhaseSync('transcribing');

    try {
      const tr = await transcribeWavAudio(wavBlob, {
        asrModel: vSettings.asr_model,
        language: vSettings.language,
        modelDir: vSettings.model_dir,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      const text = (tr.text || '').trim();
      if (!text) {
        setPhaseSync('idle');
        setErrorMessage('Could not catch that — try speaking again or typing below.');
        return;
      }
      setTranscript(text);
      await submitPrompt(text);
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') {
        setPhaseSync('stopped');
        return;
      }
      setPhaseSync('error');
      setErrorMessage(
        err instanceof Error ? err.message : 'Local speech transcription failed.',
      );
    }
  }, [setPhaseSync, stopLevelMeter, submitPrompt, teardownCapture]);

  const startListening = useCallback(async () => {
    if (
      phaseRef.current === 'listening' ||
      phaseRef.current === 'transcribing' ||
      phaseRef.current === 'processing'
    ) {
      return;
    }
    clearTimers();
    stopPlayback(false);
    setErrorMessage(null);
    setHandoffNotice(null);

    const curSettings = settingsRef.current || (await refreshRuntimeContext());
    const vSettings = curSettings?.voice || DEFAULT_VOICE_SETTINGS;
    if (!vSettings.enabled) {
      setPhaseSync('idle');
      setErrorMessage('Voice input is disabled. Type below or enable Voice in Settings.');
      return;
    }

    chunksRef.current = [];
    void suppressWakeWordListener(true).catch(() => undefined);

    const startNativeFallback = async (): Promise<boolean> => {
      try {
        await startNativeVoiceCapture(vSettings.mic_device_id);
        nativeCaptureRef.current = true;
        setPhaseSync('listening');
        const startedAt = performance.now();
        let speechHeard = false;
        let lastVoiceAt = startedAt;
        let finalizing = false;
        nativePollRef.current = window.setInterval(async () => {
          if (!nativeCaptureRef.current || phaseRef.current !== 'listening' || finalizing) return;
          const st = await getNativeVoiceCaptureStatus();
          setLiveLevel(st.level);
          const now = performance.now();
          if (st.level > 0.08) {
            speechHeard = true;
            lastVoiceAt = now;
          }
          if ((speechHeard && now - lastVoiceAt > 1350 && now - startedAt > 500) || now - startedAt > 20000) {
            finalizing = true;
            void finishListeningAndTranscribe();
          }
        }, 110);
        return true;
      } catch {
        return false;
      }
    };

    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      const okNative = await startNativeFallback();
      if (!okNative) {
        setPhaseSync('permission_denied');
        setErrorMessage('Microphone capture is unavailable. Type below or check Voice Settings.');
      }
      return;
    }

    try {
      const audioConstraint: MediaTrackConstraints = {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      };
      const stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
      micStreamRef.current = stream;

      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      if (ctx.state === 'suspended') {
        await ctx.resume();
      }
      sampleRateRef.current = ctx.sampleRate || 16000;

      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      const processor = ctx.createScriptProcessor(2048, 1, 1);
      const muteGain = ctx.createGain();
      muteGain.gain.value = 0;

      // Energy-based End-of-Utterance (VAD) in memory:
      // Detects speech onset, then finalizes turn after ~1.35s of trailing silence (or 25s max).
      let speechHeard = false;
      let speechStartMs = 0;
      let lastVoiceMs = performance.now();
      const listenStartMs = performance.now();
      let finalizing = false;

      processor.onaudioprocess = (ev) => {
        if (phaseRef.current !== 'listening' || finalizing) return;
        const input = ev.inputBuffer.getChannelData(0);
        chunksRef.current.push(new Float32Array(input));

        let sumSq = 0;
        for (let i = 0; i < input.length; i++) {
          sumSq += input[i] * input[i];
        }
        const rms = Math.sqrt(sumSq / input.length);
        const now = performance.now();
        if (rms > 0.015) {
          if (!speechHeard) {
            speechHeard = true;
            speechStartMs = now;
          }
          lastVoiceMs = now;
        }
        const elapsed = now - listenStartMs;
        if (
          (speechHeard && now - speechStartMs > 350 && now - lastVoiceMs > 1350) ||
          elapsed > 25000
        ) {
          finalizing = true;
          window.setTimeout(() => void finishListeningAndTranscribe(), 0);
        }
      };

      source.connect(analyser);
      analyser.connect(processor);
      processor.connect(muteGain);
      muteGain.connect(ctx.destination);

      captureCtxRef.current = ctx;
      sourceNodeRef.current = source;
      micAnalyserRef.current = analyser;
      processorRef.current = processor;

      setPhaseSync('listening');
      startLevelMeter(analyser);
    } catch (err) {
      teardownCapture();
      const okNative = await startNativeFallback();
      if (!okNative) {
        const mapped = mapMicrophoneError(err);
        setPhaseSync(mapped.code === 'permission_denied' ? 'permission_denied' : 'error');
        setErrorMessage(mapped.message);
      }
    }
  }, [
    clearTimers,
    finishListeningAndTranscribe,
    refreshRuntimeContext,
    setPhaseSync,
    startLevelMeter,
    stopPlayback,
    teardownCapture,
  ]);

  const handleClose = useCallback(() => {
    clearTimers();
    cancelActiveOperations('idle');
    setWindowVisible(false);
    void suppressWakeWordListener(false).catch(() => undefined);
    if (standaloneWindow) {
      void hidePrismAssistant();
    } else {
      onRequestClose?.();
    }
  }, [cancelActiveOperations, clearTimers, onRequestClose, standaloneWindow]);

  // Dynamically resize standalone Tauri overlay when answer card grows/expands
  useEffect(() => {
    if (!standaloneWindow || !windowVisible) return;
    const hasAnswer = Boolean(answerText);
    const hasError = Boolean(errorMessage);
    const targetHeight = answerExpanded
      ? 620
      : hasAnswer
      ? 520
      : hasError
      ? 450
      : 380;
    void resizePrismAssistant(460, targetHeight);
  }, [answerExpanded, answerText, errorMessage, standaloneWindow, windowVisible]);

  // Listen to Tauri / window activation & deactivation events
  useEffect(() => {
    const onActivated = async (trigger: string) => {
      setWindowVisible(true);
      visibleRef.current = true;
      const latest = await refreshRuntimeContext();
      const vs = latest?.voice || DEFAULT_VOICE_SETTINGS;
      if (trigger === 'wake') {
        setPhaseSync('wake_detected');
      }
      const asrInstalled = Boolean(
        voiceStatus?.asr_models?.some((m) => m.id === vs.asr_model && m.installed),
      );
      if (vs.enabled && (trigger === 'wake' || trigger === 'shortcut' || trigger === 'tray')) {
        if (asrInstalled || voiceStatus === null) {
          window.setTimeout(() => void startListening(), 120);
          return;
        }
      }
      setPhaseSync('idle');
      window.setTimeout(() => inputRef.current?.focus(), 80);
    };

    const onDeactivated = () => {
      clearTimers();
      cancelActiveOperations('idle');
      setWindowVisible(false);
      visibleRef.current = false;
      void suppressWakeWordListener(false).catch(() => undefined);
    };

    const winActivated = (e: Event) => {
      const detail = (e as CustomEvent<{ trigger?: string }>).detail;
      void onActivated(detail?.trigger || 'manual');
    };
    const winDeactivated = () => onDeactivated();

    window.addEventListener('prism:assistant-activated', winActivated);
    window.addEventListener('prism:assistant-deactivated', winDeactivated);

    let unlistenAct: (() => void) | null = null;
    let unlistenDeact: (() => void) | null = null;
    let unlistenSettings: (() => void) | null = null;

    if (isTauri()) {
      void listen<{ trigger?: string }>('prism:assistant-activated', (ev) => {
        void onActivated(ev.payload?.trigger || 'manual');
      }).then((fn) => {
        unlistenAct = fn;
      });
      void listen('prism:assistant-deactivated', () => {
        onDeactivated();
      }).then((fn) => {
        unlistenDeact = fn;
      });
      void listen<AppSettings>('prism:settings-updated', (ev) => {
        if (ev.payload) {
          settingsRef.current = ev.payload;
          setSettings(ev.payload);
          setModelMeta(resolveActiveModelAndProvider(ev.payload));
        }
      }).then((fn) => {
        unlistenSettings = fn;
      });
    }

    return () => {
      window.removeEventListener('prism:assistant-activated', winActivated);
      window.removeEventListener('prism:assistant-deactivated', winDeactivated);
      unlistenAct?.();
      unlistenDeact?.();
      unlistenSettings?.();
    };
  }, [
    cancelActiveOperations,
    clearTimers,
    refreshRuntimeContext,
    setPhaseSync,
    startListening,
    voiceStatus,
  ]);

  // Embedded web visibility sync
  useEffect(() => {
    if (!standaloneWindow) {
      setWindowVisible(open);
      if (!open) {
        cancelActiveOperations('idle');
      } else {
        window.setTimeout(() => inputRef.current?.focus(), 60);
      }
    }
  }, [cancelActiveOperations, open, standaloneWindow]);

  // Escape dismissal & blur-outside dismissal (when idle in standalone overlay)
  useEffect(() => {
    if (!windowVisible) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        handleClose();
      }
    };
    const onBlur = () => {
      if (!standaloneWindow) return;
      // Only auto-dismiss on click-outside when not actively capturing/processing/speaking
      if (
        phaseRef.current === 'idle' ||
        phaseRef.current === 'stopped' ||
        phaseRef.current === 'error'
      ) {
        window.setTimeout(() => {
          if (!document.hasFocus() && visibleRef.current) {
            handleClose();
          }
        }, 160);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('blur', onBlur);
    };
  }, [handleClose, standaloneWindow, windowVisible]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      clearTimers();
      abortRef.current?.abort();
      teardownCapture();
      stopPlayback(false);
      if (playbackCtxRef.current && playbackCtxRef.current.state !== 'closed') {
        void playbackCtxRef.current.close().catch(() => undefined);
      }
    };
  }, [clearTimers, stopPlayback, teardownCapture]);

  const orbProps = useMemo(
    () => mapPhaseToOrbProps(phase, accentColor, liveLevel),
    [accentColor, liveLevel, phase],
  );

  if (!standaloneWindow && !windowVisible) {
    return null;
  }

  const isLongAnswer = answerText.length > LONG_ANSWER_CHAR_LIMIT;
  const displayedAnswer =
    isLongAnswer && !answerExpanded
      ? `${answerText.slice(0, LONG_ANSWER_CHAR_LIMIT).trimEnd()}…`
      : answerText;
  const isBusy =
    phase === 'transcribing' || phase === 'processing' || phase === 'agent_working';

  const activeStatusLabel =
    phase === 'wake_detected'
      ? 'Prism activated…'
      : phase === 'listening'
      ? 'Listening…'
      : phase === 'transcribing'
      ? 'Transcribing…'
      : phase === 'processing'
      ? 'Thinking…'
      : phase === 'agent_working'
      ? 'Opening Agent Swarm…'
      : phase === 'speaking'
      ? 'Speaking…'
      : null;

  const handleOpenConversationInPrismSpace = () => {
    void suppressWakeWordListener(false).catch(() => undefined);
    void openMainToAgent({
      agentId: '',
      transcript: transcript || turns[turns.length - 1]?.content || '',
      chatHistory: turns.map((t) => ({ role: t.role, content: t.content })),
    });
    if (!standaloneWindow) {
      onRequestClose?.();
    }
  };

  return (
    <div
      className={cn(
        'w-full select-none text-white',
        standaloneWindow
          ? 'flex min-h-screen flex-col items-center justify-start bg-transparent p-3'
          : 'w-[440px] max-w-[calc(100vw-24px)]',
      )}
    >
      <div
        className={cn(
          'relative w-full overflow-hidden rounded-[26px] border border-white/[0.14] bg-[#0a0f18]/90 text-white shadow-[0_24px_80px_rgba(0,0,0,0.75)] backdrop-blur-2xl transition-all',
          reducedMotion ? 'duration-0' : 'duration-200',
        )}
      >
        {/* Top Ambient Luminous Rim */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-8 top-0 h-px opacity-75"
          style={{
            background: `linear-gradient(90deg, transparent, ${orbProps.highlight}, transparent)`,
          }}
        />

        {/* Drag / Header Bar */}
        <div
          data-tauri-drag-region={standaloneWindow ? '' : undefined}
          className="flex items-center justify-between px-4 pt-3 pb-1"
        >
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold tracking-tight text-white/90">
              <Sparkles className="size-3.5 text-[#00df81]" />
              Prism
            </span>
            {activeStatusLabel && (
              <span
                className={cn(
                  'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px]',
                  phase === 'listening'
                    ? 'border-[#00df81]/45 bg-[#00df81]/15 text-[#00df81]'
                    : 'border-white/10 bg-white/[0.05] text-slate-300',
                )}
              >
                {phase === 'listening' && (
                  <span className="size-1.5 animate-pulse rounded-full bg-[#00df81]" />
                )}
                {activeStatusLabel}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => void openMainToSettings('voice')}
              title="Voice & Prism Settings"
              aria-label="Voice & Prism Settings"
              className="rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
            >
              <Settings className="size-3.5" />
            </button>
            <button
              type="button"
              onClick={handleClose}
              title="Close Prism (Esc)"
              aria-label="Close Prism"
              className="rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
            >
              <X className="size-3.5" />
            </button>
          </div>
        </div>

        {/* Central Signal Orb */}
        <div
          data-tauri-drag-region={standaloneWindow ? '' : undefined}
          className="flex flex-col items-center px-5 pt-2 pb-3"
        >
          <SignalOrb
            state={orbProps.orbState}
            level={orbProps.level}
            color={orbProps.color}
            highlight={orbProps.highlight}
            speed={orbProps.speed}
            size={112}
            paused={!windowVisible}
            followPointer={windowVisible && !reducedMotion}
            onClick={() => {
              if (phase === 'listening') {
                void finishListeningAndTranscribe();
              } else if (phase === 'speaking') {
                stopPlayback(true);
              } else if (!isBusy) {
                void startListening();
              }
            }}
            ariaLabel={`Prism assistant orb${activeStatusLabel ? ` (${activeStatusLabel})` : ''}`}
          />

          {transcript && (
            <p className="mt-2 max-w-full text-center text-[13px] font-medium text-white/90 line-clamp-2">
              “{transcript}”
            </p>
          )}
        </div>

        {/* Compact Answer / Transition Card */}
        <div className="space-y-2.5 px-4 pb-4">
          {handoffNotice && (
            <div className="rounded-2xl border border-[#00df81]/30 bg-[#00df81]/10 px-3.5 py-2.5 text-xs text-[#a7f3d0]">
              <div className="flex items-center justify-between gap-2 font-medium">
                <span>{handoffNotice}</span>
                <ArrowUpRight className="size-3.5 shrink-0" />
              </div>
              <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-black/40">
                <div className="h-full w-2/3 animate-pulse rounded-full bg-[#00df81]" />
              </div>
            </div>
          )}

          {answerText && (
            <div className="rounded-2xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-3 text-[13px] leading-relaxed text-slate-100">
              <div className="max-h-48 overflow-y-auto whitespace-pre-wrap pr-1">
                {displayedAnswer}
              </div>

              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.07] pt-2">
                <div className="flex items-center gap-1.5">
                  {isLongAnswer && (
                    <button
                      type="button"
                      onClick={() => setAnswerExpanded((v) => !v)}
                      className="inline-flex items-center gap-1 rounded-lg bg-white/[0.06] px-2 py-1 text-[11px] text-slate-300 hover:bg-white/[0.12] hover:text-white cursor-pointer"
                    >
                      {answerExpanded ? (
                        <>
                          <ChevronUp className="size-3" />
                          Collapse
                        </>
                      ) : (
                        <>
                          <ChevronDown className="size-3" />
                          Expand
                        </>
                      )}
                    </button>
                  )}

                  {phase === 'speaking' ? (
                    <button
                      type="button"
                      onClick={() => stopPlayback(true)}
                      className="inline-flex items-center gap-1 rounded-lg border border-amber-400/35 bg-amber-400/15 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-400/25 cursor-pointer"
                    >
                      <VolumeX className="size-3" />
                      Stop Speaking
                    </button>
                  ) : (
                    voiceSettings.keep_conversation_active && (
                      <button
                        type="button"
                        onClick={() => void startListening()}
                        className="inline-flex items-center gap-1 rounded-lg bg-[#00df81]/15 px-2.5 py-1 text-[11px] font-medium text-[#00df81] hover:bg-[#00df81]/25 cursor-pointer"
                      >
                        <Mic className="size-3" />
                        Follow-up
                      </button>
                    )
                  )}
                </div>

                <button
                  type="button"
                  onClick={handleOpenConversationInPrismSpace}
                  className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/[0.1] hover:text-white cursor-pointer"
                >
                  Open in PrismSpace
                  <ArrowUpRight className="size-3" />
                </button>
              </div>
            </div>
          )}

          {errorMessage && (
            <div className="rounded-2xl border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200 space-y-2">
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-rose-300" />
                <span>{errorMessage}</span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setErrorMessage(null);
                    setPhaseSync('idle');
                    inputRef.current?.focus();
                  }}
                  className="rounded-md bg-white/[0.1] px-2 py-1 text-[11px] text-white hover:bg-white/[0.16] cursor-pointer"
                >
                  Type instead
                </button>
                <button
                  type="button"
                  onClick={() => void openMainToSettings('voice')}
                  className="rounded-md bg-rose-400/20 px-2 py-1 text-[11px] text-rose-100 hover:bg-rose-400/30 cursor-pointer"
                >
                  Voice Settings
                </button>
              </div>
            </div>
          )}

          {/* Rounded Dark Siri-Style Conversational Input Bar */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submitPrompt(inputText);
            }}
            className="flex items-center gap-2 rounded-full border border-white/[0.12] bg-black/55 px-3 py-1.5 focus-within:border-[#00df81]/50"
          >
            <button
              type="button"
              disabled={isBusy}
              onClick={() => {
                if (phase === 'listening') {
                  void finishListeningAndTranscribe();
                } else if (phase === 'speaking') {
                  stopPlayback(true);
                } else {
                  void startListening();
                }
              }}
              aria-label={
                phase === 'listening' ? 'Finish speaking' : 'Speak to Prism'
              }
              title={phase === 'listening' ? 'Finish speaking' : 'Speak to Prism'}
              className={cn(
                'grid size-8 shrink-0 place-items-center rounded-full transition-colors cursor-pointer disabled:opacity-45',
                phase === 'listening'
                  ? 'bg-rose-500 text-white'
                  : 'bg-[#00df81]/20 text-[#00df81] hover:bg-[#00df81]/30',
              )}
            >
              {phase === 'listening' ? (
                <MicOff className="size-4" />
              ) : (
                <Mic className="size-4" />
              )}
            </button>

            <input
              ref={inputRef}
              type="text"
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              disabled={phase === 'listening' || isBusy}
              placeholder={
                phase === 'listening'
                  ? 'Listening… speak naturally'
                  : 'Ask Prism anything…'
              }
              className="min-w-0 flex-1 bg-transparent text-[13px] text-white placeholder:text-slate-400 focus:outline-none disabled:opacity-60"
            />

            {(phase === 'listening' || isBusy || phase === 'speaking') ? (
              <button
                type="button"
                onClick={() => cancelActiveOperations('stopped')}
                aria-label="Cancel request"
                title="Cancel"
                className="inline-flex h-7 shrink-0 items-center gap-1 rounded-full bg-rose-500/20 px-2.5 text-[11px] font-medium text-rose-200 hover:bg-rose-500/30 cursor-pointer"
              >
                <Square className="size-2.5" />
                Cancel
              </button>
            ) : (
              <button
                type="submit"
                disabled={!inputText.trim()}
                aria-label="Send request"
                className="grid size-8 shrink-0 place-items-center rounded-full bg-[#00df81] text-[#06190e] transition-opacity hover:opacity-90 disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
              >
                <Send className="size-3.5" />
              </button>
            )}
          </form>
        </div>
      </div>
    </div>
  );
}
