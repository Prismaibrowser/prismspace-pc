/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { VoiceRing } from 'voice-ring';
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  Keyboard,
  Loader2,
  Mic,
  MicOff,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Volume2,
  VolumeX,
  X,
  Zap,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { AppleSwitch } from '@/components/unlumen-ui/apple-switch';
import {
  openExternalUrl,
  updateAppSettings,
  type AppSettings,
  type VoiceDuplexMode,
  type VoiceInputMode,
  type VoiceLanguage,
} from '@/lib/desktop-settings';
import {
  cancelOllamaPull,
  clearCachedOllamaModels,
  fetchOllamaStatus,
  formatBytes,
  getOllamaPullStatus,
  isValidOllamaUrlInput,
  OLLAMA_PROVIDER_META,
  startOllamaPull,
  testOllamaConnection,
  type OllamaPullJob,
  type OllamaStatusResponse,
} from '@/lib/ollama-client';
import {
  cancelVoiceInstallJob,
  deleteVoiceModel,
  getAudioInputDevices,
  getPersonaPlexStatus,
  getVoiceInstallJob,
  getVoiceStatus,
  playWavNative,
  startVoiceModelInstall,
  startWakeWordListener,
  stopWakeWordListener,
  testVoiceAudio,
  type AudioInputDevice,
  type PersonaPlexStatus,
  type VoiceInstallJob,
  type VoiceStatusSnapshot,
} from '@/lib/voice-client';
import {
  getPrismShortcutStatus,
  showPrismAssistant,
  type GlobalShortcutStatus,
} from '@/lib/prism-assistant';
import { cn } from '@/lib/utils';

interface PanelProps {
  settings: AppSettings;
  onSettingsUpdated: (next: AppSettings) => void;
  compact?: boolean;
}

export function OllamaSettingsPanel({
  settings,
  onSettingsUpdated,
  compact = false,
}: PanelProps) {
  const [enabled, setEnabled] = useState<boolean>(settings.ollama.enabled);
  const [baseUrlInput, setBaseUrlInput] = useState<string>(
    settings.ollama.base_url || OLLAMA_PROVIDER_META.defaultBaseUrl,
  );
  const [defaultModel, setDefaultModel] = useState<string>(
    settings.ollama.default_model || '',
  );
  const [statusState, setStatusState] = useState<
    'disconnected' | 'connecting' | 'connected' | 'error'
  >('disconnected');
  const [snapshot, setSnapshot] = useState<OllamaStatusResponse | null>(null);
  const [urlError, setUrlError] = useState<string | null>(null);

  const [pullModelInput, setPullModelInput] = useState<string>('');
  const [pullJob, setPullJob] = useState<OllamaPullJob | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setEnabled(settings.ollama.enabled);
    setBaseUrlInput(settings.ollama.base_url || OLLAMA_PROVIDER_META.defaultBaseUrl);
    setDefaultModel(settings.ollama.default_model || '');
  }, [settings.ollama]);

  const runProbe = useCallback(
    async (url: string, opts: { explicitTest?: boolean; nextEnabled?: boolean } = {}) => {
      const validated = isValidOllamaUrlInput(url);
      if (!validated) {
        setUrlError(
          `Enter a valid http:// or https:// URL (for example ${OLLAMA_PROVIDER_META.defaultBaseUrl}).`,
        );
        setStatusState('error');
        return null;
      }
      setUrlError(null);
      setStatusState('connecting');
      try {
        const useEnabled = opts.nextEnabled ?? enabled;
        const res = opts.explicitTest
          ? await testOllamaConnection(validated, {
              publishToCatalogue: useEnabled,
              enabled: useEnabled,
            })
          : await fetchOllamaStatus(validated, {
              publishToCatalogue: useEnabled,
              enabled: useEnabled,
            });
        setSnapshot(res);
        setStatusState(res.status);
        return res;
      } catch (err) {
        setStatusState('error');
        setSnapshot({
          status: 'error',
          reachable: false,
          base_url: validated,
          version: null,
          models: [],
          models_count: 0,
          error: err instanceof Error ? err.message : 'Failed to inspect Ollama service.',
          setup_guidance:
            'Install Ollama from ollama.com/download and start it locally with `ollama serve`.',
        });
        return null;
      }
    },
    [enabled],
  );

  useEffect(() => {
    void runProbe(settings.ollama.base_url || OLLAMA_PROVIDER_META.defaultBaseUrl, {
      nextEnabled: settings.ollama.enabled,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!pullJob || pullJob.done) return;
    const timer = window.setInterval(async () => {
      try {
        const latest = await getOllamaPullStatus(pullJob.job_id);
        setPullJob(latest);
        if (latest.done) {
          window.clearInterval(timer);
          if (latest.status === 'completed') {
            toast.success(`Pulled Ollama model "${latest.model}"`);
            await runProbe(baseUrlInput, { nextEnabled: enabled });
          } else if (latest.status === 'error' && latest.error) {
            toast.error(latest.error);
          }
        }
      } catch {
        window.clearInterval(timer);
      }
    }, 650);
    return () => window.clearInterval(timer);
  }, [baseUrlInput, enabled, pullJob, runProbe]);

  const persistOllama = async (next: {
    enabled?: boolean;
    base_url?: string;
    default_model?: string | null;
  }) => {
    setSaving(true);
    try {
      const updated = await updateAppSettings({
        ollama: {
          enabled: next.enabled ?? enabled,
          base_url:
            next.base_url ??
            (isValidOllamaUrlInput(baseUrlInput) || OLLAMA_PROVIDER_META.defaultBaseUrl),
          default_model:
            next.default_model !== undefined ? next.default_model : defaultModel || null,
        },
      });
      onSettingsUpdated(updated);
      return updated;
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async (checked: boolean) => {
    setEnabled(checked);
    await persistOllama({ enabled: checked });
    if (!checked) {
      clearCachedOllamaModels();
    } else {
      await runProbe(baseUrlInput, { nextEnabled: true });
    }
  };

  const handleSaveAndTestUrl = async () => {
    const validated = isValidOllamaUrlInput(baseUrlInput);
    if (!validated) {
      setUrlError(
        `Invalid URL. Use an HTTP/HTTPS endpoint such as ${OLLAMA_PROVIDER_META.defaultBaseUrl}.`,
      );
      setStatusState('error');
      return;
    }
    setBaseUrlInput(validated);
    await persistOllama({ base_url: validated });
    const res = await runProbe(validated, { explicitTest: true, nextEnabled: enabled });
    if (res?.reachable) {
      toast.success(
        `Connected to Ollama${res.version ? ` v${res.version}` : ''} (${res.models_count} model${res.models_count === 1 ? '' : 's'})`,
      );
    } else if (res?.error) {
      toast.error(res.error);
    }
  };

  const handleDefaultModelChange = async (modelId: string) => {
    setDefaultModel(modelId);
    await persistOllama({ default_model: modelId || null });
    toast.success(
      modelId ? `Default local model set to ${modelId}` : 'Cleared default Ollama model',
    );
  };

  const handleStartPull = async () => {
    const modelName = pullModelInput.trim();
    const validated = isValidOllamaUrlInput(baseUrlInput);
    if (!validated) {
      setUrlError('Enter a valid Ollama URL first.');
      return;
    }
    if (!modelName) {
      toast.error('Enter a model tag to pull (for example llama3.2 or qwen2.5:7b).');
      return;
    }
    try {
      const started = await startOllamaPull(modelName, validated);
      setPullJob(started);
      toast.success(`Pulling ${modelName} from Ollama…`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to start Ollama pull');
    }
  };

  const handleCancelPull = async () => {
    if (!pullJob) return;
    try {
      const cancelled = await cancelOllamaPull(pullJob.job_id);
      setPullJob(cancelled);
      toast.success('Cancelled Ollama model pull');
    } catch {
      // ignore
    }
  };

  const statusBadge = useMemo(() => {
    if (statusState === 'connecting') {
      return {
        text: 'Connecting…',
        cls: 'border-sky-400/35 bg-sky-400/10 text-sky-200',
      };
    }
    if (statusState === 'connected') {
      return {
        text: `Connected${snapshot?.version ? ` · v${snapshot.version}` : ''}`,
        cls: 'border-[#00df81]/35 bg-[#00df81]/15 text-[#00df81]',
      };
    }
    if (statusState === 'error') {
      return {
        text: 'Error',
        cls: 'border-rose-500/35 bg-rose-500/15 text-rose-200',
      };
    }
    return {
      text: 'Disconnected',
      cls: 'border-white/15 bg-white/[0.06] text-slate-300',
    };
  }, [snapshot?.version, statusState]);

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] divide-y divide-white/[0.06]">
        <div className="flex items-start justify-between gap-4 p-4">
          <div className="flex items-start gap-3">
            <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-[#00df81]/10 text-[#00df81]">
              <Cpu className="size-4" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[13px] font-semibold text-white">
                  Local Ollama Models
                </span>
                <span className="inline-flex items-center gap-1.5 font-mono text-[10.5px] text-slate-400">
                  <span
                    className={cn(
                      'size-1.5 rounded-full',
                      statusState === 'connected'
                        ? 'bg-[#00df81]'
                        : statusState === 'error'
                        ? 'bg-rose-400'
                        : 'bg-slate-500',
                    )}
                  />
                  {statusBadge.text}
                </span>
              </div>
              <p className="mt-1 text-xs text-slate-400">
                Run local models without an API key.
              </p>
            </div>
          </div>
          <AppleSwitch
            checked={enabled}
            disabled={saving}
            onCheckedChange={(checked) => void handleToggleEnabled(checked)}
            size="sm"
            aria-label="Enable Ollama local provider"
          />
        </div>

        <div className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="text-xs font-medium text-slate-200">
              Ollama Base URL
            </label>
            <button
              type="button"
              onClick={() => void openExternalUrl(OLLAMA_PROVIDER_META.downloadUrl)}
              className="inline-flex items-center gap-1 text-xs text-[#00df81] hover:underline cursor-pointer"
            >
              Download Ollama
              <ExternalLink className="size-3" />
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              type="url"
              value={baseUrlInput}
              onChange={(e) => {
                setBaseUrlInput(e.target.value);
                setUrlError(null);
              }}
              placeholder={OLLAMA_PROVIDER_META.defaultBaseUrl}
              className="h-9 min-w-[220px] flex-1 rounded-lg border border-white/[0.1] bg-black/40 px-3 font-mono text-xs text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none"
            />
            <button
              type="button"
              disabled={statusState === 'connecting' || saving}
              onClick={() => void handleSaveAndTestUrl()}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:bg-white/[0.09] cursor-pointer disabled:opacity-50"
            >
              {statusState === 'connecting' ? (
                <Loader2 className="size-3.5 animate-spin text-[#00df81]" />
              ) : (
                <Zap className="size-3.5 text-[#38bdf8]" />
              )}
              Test Connection
            </button>
            <button
              type="button"
              disabled={statusState === 'connecting'}
              onClick={() => void runProbe(baseUrlInput, { nextEnabled: enabled })}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:bg-white/[0.09] cursor-pointer disabled:opacity-50"
            >
              <RefreshCw
                className={cn(
                  'size-3.5',
                  statusState === 'connecting' && 'animate-spin',
                )}
              />
              Refresh Models
            </button>
          </div>

          {urlError && (
            <p className="text-xs text-rose-300">{urlError}</p>
          )}

          {snapshot?.error && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200 space-y-1">
              <div className="font-medium flex items-center gap-1.5">
                <AlertTriangle className="size-3.5 shrink-0" />
                {snapshot.error}
              </div>
              {snapshot.setup_guidance && (
                <p className="text-[11px] text-amber-100/80">{snapshot.setup_guidance}</p>
              )}
            </div>
          )}

          {snapshot?.reachable && snapshot.models.length === 0 && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
              Ollama is reachable, but no models are installed yet. Pull a tool-capable local model below (for example <code className="font-mono text-white">llama3.2</code> or <code className="font-mono text-white">qwen2.5</code>).
            </div>
          )}
        </div>

        <div className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-medium text-slate-200">
                Installed Models ({snapshot?.models.length ?? 0})
              </div>
              <div className="text-[11px] text-slate-400">
                Choose a default local model.
              </div>
            </div>
          </div>

          <select
            value={defaultModel}
            onChange={(e) => void handleDefaultModelChange(e.target.value)}
            disabled={!snapshot?.models.length}
            aria-label="Default Ollama model"
            className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 font-mono text-xs text-white focus:border-[#00df81] focus:outline-none disabled:opacity-50"
          >
            <option value="">
              {snapshot?.models.length
                ? 'Choose a default local model…'
                : 'No local models discovered'}
            </option>
            {(snapshot?.models || []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
                {m.parameter_size ? ` (${m.parameter_size})` : ''}
                {m.size ? ` · ${formatBytes(m.size)}` : ''}
                {m.is_embedding ? ' [Embedding only]' : ''}
              </option>
            ))}
          </select>

          {!compact && snapshot && snapshot.models.length > 0 && (
            <div className="max-h-40 overflow-y-auto rounded-lg border border-white/[0.06] bg-black/25 divide-y divide-white/[0.05]">
              {snapshot.models.map((m) => (
                <div
                  key={m.id}
                  className="flex items-center justify-between gap-2 px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="font-mono text-white truncate">{m.name}</div>
                    <div className="text-[10.5px] text-slate-400">
                      {[m.family, m.parameter_size, m.quantization_level, m.size ? formatBytes(m.size) : null]
                        .filter(Boolean)
                        .join(' · ') || 'Local Ollama model'}
                    </div>
                  </div>
                  {m.is_embedding && (
                    <span className="font-mono text-[10px] text-amber-300/80 shrink-0">
                      Embedding
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Explicit manual Pull Model action */}
          <div className="pt-2 space-y-2 border-t border-white/[0.06]">
            <div className="text-xs font-medium text-slate-200">
              Pull Ollama Model (Manual Action)
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={pullModelInput}
                onChange={(e) => setPullModelInput(e.target.value)}
                placeholder="e.g. llama3.2, qwen2.5:7b, mistral"
                disabled={Boolean(pullJob && !pullJob.done)}
                className="h-9 min-w-[200px] flex-1 rounded-lg border border-white/[0.1] bg-black/40 px-3 font-mono text-xs text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none disabled:opacity-50"
              />
              {pullJob && !pullJob.done ? (
                <button
                  type="button"
                  onClick={() => void handleCancelPull()}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/15 px-3 text-xs font-medium text-rose-200 hover:bg-rose-500/25 cursor-pointer"
                >
                  <X className="size-3.5" />
                  Cancel Pull
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => void handleStartPull()}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#00df81] px-3.5 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
                >
                  <Download className="size-3.5" />
                  Pull Model
                </button>
              )}
            </div>

            {pullJob && (
              <div className="rounded-lg border border-white/[0.08] bg-black/35 p-2.5 text-xs space-y-1.5">
                <div className="flex items-center justify-between text-slate-300">
                  <span className="truncate font-mono">
                    {pullJob.model}: {pullJob.phase}
                  </span>
                  <span className="font-mono tabular-nums">{pullJob.percent}%</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
                  <div
                    className="h-full rounded-full bg-[#00df81] transition-all"
                    style={{ width: `${pullJob.percent}%` }}
                  />
                </div>
                {pullJob.error && (
                  <p className="text-rose-300">{pullJob.error}</p>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <p className="px-1 text-[11px] text-slate-400">
        Ollama inference runs offline. Web search and cloud providers require internet.
      </p>
    </div>
  );
}

export function VoiceSettingsPanel({
  settings,
  onSettingsUpdated,
  compact = false,
}: PanelProps) {
  const [voiceEnabled, setVoiceEnabled] = useState<boolean>(settings.voice.enabled);
  const [language, setLanguage] = useState<VoiceLanguage>(settings.voice.language || 'en');
  const [inputMode, setInputMode] = useState<VoiceInputMode>(
    settings.voice.input_mode || 'push_to_talk',
  );
  const [asrModel, setAsrModel] = useState<string>(settings.voice.asr_model);
  const [selectedVoice, setSelectedVoice] = useState<string>(settings.voice.voice);
  const [selectedTtsModel, setSelectedTtsModel] = useState<string>(settings.voice.tts_model);

  const [wakeWordEnabled, setWakeWordEnabled] = useState<boolean>(settings.voice.wake_word_enabled);
  const [wakePhrase, setWakePhrase] = useState<string>(settings.voice.wake_phrase || 'Prism');
  const [wakeSensitivity, setWakeSensitivity] = useState<number>(settings.voice.wake_word_sensitivity ?? 0.6);
  const [micDeviceId, setMicDeviceId] = useState<string>(settings.voice.mic_device_id || '');
  const [globalShortcut, setGlobalShortcut] = useState<string>(settings.voice.global_shortcut || 'CommandOrControl+Shift+Space');
  const [globalShortcutEnabled, setGlobalShortcutEnabled] = useState<boolean>(settings.voice.global_shortcut_enabled ?? true);
  const [speakResponses, setSpeakResponses] = useState<boolean>(settings.voice.speak_responses ?? true);
  const [autoSpeak, setAutoSpeak] = useState<boolean>(settings.voice.auto_speak ?? true);
  const [keepConversationActive, setKeepConversationActive] = useState<boolean>(settings.voice.keep_conversation_active ?? true);
  const [sessionTimeoutSeconds, setSessionTimeoutSeconds] = useState<number>(settings.voice.session_timeout_seconds ?? 30);
  const [autoIdleReturn, setAutoIdleReturn] = useState<boolean>(settings.voice.auto_idle_return ?? true);
  const [answerSimpleInFloating, setAnswerSimpleInFloating] = useState<boolean>(settings.voice.answer_simple_in_floating ?? true);
  const [openComplexInSwarm, setOpenComplexInSwarm] = useState<boolean>(settings.voice.open_complex_in_swarm ?? true);
  const [showLaunchIndicator, setShowLaunchIndicator] = useState<boolean>(settings.voice.show_launch_indicator ?? true);
  const [duplexMode, setDuplexMode] = useState<VoiceDuplexMode>(settings.voice.duplex_mode || 'turn_based');
  const [personaplexUrl, setPersonaplexUrl] = useState<string>(settings.voice.personaplex_url || 'http://localhost:8998');
  const [hfToken, setHfToken] = useState('');
  const [personaplexStatus, setPersonaplexStatus] = useState<PersonaPlexStatus | null>(null);
  const [checkingPersonaPlex, setCheckingPersonaPlex] = useState(false);

  const [micDevices, setMicDevices] = useState<AudioInputDevice[]>([]);
  const [nativeAudioReady, setNativeAudioReady] = useState(false);
  const [micPermState, setMicPermState] = useState<'granted' | 'denied' | 'prompt' | 'unknown'>('unknown');
  const [micPermError, setMicPermError] = useState<string | null>(null);
  const [shortcutStatus, setShortcutStatus] = useState<GlobalShortcutStatus | null>(null);

  const [status, setStatus] = useState<VoiceStatusSnapshot | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(true);
  const [installJob, setInstallJob] = useState<VoiceInstallJob | null>(null);

  const [testingVoice, setTestingVoice] = useState(false);
  const [previewingVoiceId, setPreviewingVoiceId] = useState<string | null>(null);
  const [testAnalyser, setTestAnalyser] = useState<AnalyserNode | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const testCtxRef = useRef<AudioContext | null>(null);
  const testSrcRef = useRef<AudioBufferSourceNode | null>(null);
  const testAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setVoiceEnabled(settings.voice.enabled);
    setLanguage(settings.voice.language || 'en');
    setInputMode(settings.voice.input_mode || 'push_to_talk');
    setAsrModel(settings.voice.asr_model);
    setSelectedVoice(settings.voice.voice);
    setSelectedTtsModel(settings.voice.tts_model);
    setWakeWordEnabled(settings.voice.wake_word_enabled);
    setWakePhrase(settings.voice.wake_phrase || 'Prism');
    setWakeSensitivity(settings.voice.wake_word_sensitivity ?? 0.6);
    setMicDeviceId(settings.voice.mic_device_id || '');
    setGlobalShortcut(settings.voice.global_shortcut || 'CommandOrControl+Shift+Space');
    setGlobalShortcutEnabled(settings.voice.global_shortcut_enabled ?? true);
    setSpeakResponses(settings.voice.speak_responses ?? true);
    setAutoSpeak(settings.voice.auto_speak ?? true);
    setKeepConversationActive(settings.voice.keep_conversation_active ?? true);
    setSessionTimeoutSeconds(settings.voice.session_timeout_seconds ?? 30);
    setAutoIdleReturn(settings.voice.auto_idle_return ?? true);
    setAnswerSimpleInFloating(settings.voice.answer_simple_in_floating ?? true);
    setOpenComplexInSwarm(settings.voice.open_complex_in_swarm ?? true);
    setShowLaunchIndicator(settings.voice.show_launch_indicator ?? true);
    setDuplexMode(settings.voice.duplex_mode || 'turn_based');
    setPersonaplexUrl(settings.voice.personaplex_url || 'http://localhost:8998');
  }, [settings.voice]);

  const loadDevicesAndPermissions = useCallback(async () => {
    let hasNativeMic = false;
    try {
      const devRes = await getAudioInputDevices();
      let list = devRes.devices || [];
      hasNativeMic = list.length > 0 && !devRes.error;
      if (list.length === 0 && typeof navigator !== 'undefined' && navigator.mediaDevices?.enumerateDevices) {
        const mediaList = await navigator.mediaDevices.enumerateDevices().catch(() => []);
        list = mediaList
          .filter((d) => d.kind === 'audioinput')
          .map((d, idx) => ({
            id: d.deviceId || `mic-${idx}`,
            label: d.label || `Microphone ${idx + 1}`,
            is_default: d.deviceId === 'default' || idx === 0,
          }));
      }
      setMicDevices(list);
      setNativeAudioReady(hasNativeMic);
    } catch {
      setMicDevices([]);
      setNativeAudioReady(false);
    }

    if (typeof navigator !== 'undefined' && navigator.permissions?.query) {
      try {
        const p = await navigator.permissions.query({ name: 'microphone' as PermissionName });
        setMicPermState(p.state);
      } catch {
        setMicPermState(hasNativeMic ? 'granted' : 'unknown');
      }
    } else if (hasNativeMic) {
      setMicPermState('granted');
    }

    try {
      const sc = await getPrismShortcutStatus();
      setShortcutStatus(sc);
    } catch {
      // ignore
    }
  }, []);

  const loadVoiceStatus = useCallback(async () => {
    setLoadingStatus(true);
    try {
      const snap = await getVoiceStatus(settings.voice.model_dir, settings.voice.personaplex_url);
      setStatus(snap);
      if (snap.personaplex) {
        setPersonaplexStatus(snap.personaplex);
      }
    } catch {
      setStatus(null);
    } finally {
      setLoadingStatus(false);
    }
  }, [settings.voice.model_dir, settings.voice.personaplex_url]);

  useEffect(() => {
    void loadVoiceStatus();
    void loadDevicesAndPermissions();
  }, [loadDevicesAndPermissions, loadVoiceStatus]);

  useEffect(() => {
    if (!installJob || installJob.done) return;
    const timer = window.setInterval(async () => {
      try {
        const latest = await getVoiceInstallJob(installJob.job_id);
        setInstallJob(latest);
        if (latest.done) {
          window.clearInterval(timer);
          if (latest.status === 'completed') {
            toast.success(`${latest.label} installed locally`);
            await loadVoiceStatus();
          } else if (latest.status === 'error' && latest.error) {
            toast.error(latest.error);
          }
        }
      } catch {
        window.clearInterval(timer);
      }
    }, 650);
    return () => window.clearInterval(timer);
  }, [installJob, loadVoiceStatus]);

  useEffect(() => {
    return () => {
      testAbortRef.current?.abort();
      if (testSrcRef.current) {
        try {
          testSrcRef.current.stop();
        } catch {
          // ignore
        }
      }
      if (testCtxRef.current && testCtxRef.current.state !== 'closed') {
        void testCtxRef.current.close().catch(() => undefined);
      }
    };
  }, []);

  const persistVoice = async (patch: Partial<AppSettings['voice']>) => {
    const updated = await updateAppSettings({
      voice: {
        ...settings.voice,
        enabled: patch.enabled ?? voiceEnabled,
        language: patch.language ?? language,
        input_mode: patch.input_mode ?? inputMode,
        asr_model: patch.asr_model ?? asrModel,
        tts_model: patch.tts_model ?? selectedTtsModel,
        voice: patch.voice ?? selectedVoice,
        wake_word_enabled: patch.wake_word_enabled ?? wakeWordEnabled,
        wake_phrase: patch.wake_phrase ?? wakePhrase,
        wake_word_sensitivity: patch.wake_word_sensitivity ?? wakeSensitivity,
        mic_device_id:
          patch.mic_device_id !== undefined
            ? patch.mic_device_id
            : micDeviceId || null,
        global_shortcut: patch.global_shortcut ?? globalShortcut,
        global_shortcut_enabled: patch.global_shortcut_enabled ?? globalShortcutEnabled,
        speak_responses: patch.speak_responses ?? speakResponses,
        auto_speak: patch.auto_speak ?? autoSpeak,
        keep_conversation_active: patch.keep_conversation_active ?? keepConversationActive,
        session_timeout_seconds: patch.session_timeout_seconds ?? sessionTimeoutSeconds,
        auto_idle_return: patch.auto_idle_return ?? autoIdleReturn,
        answer_simple_in_floating: patch.answer_simple_in_floating ?? answerSimpleInFloating,
        open_complex_in_swarm: patch.open_complex_in_swarm ?? openComplexInSwarm,
        show_launch_indicator: patch.show_launch_indicator ?? showLaunchIndicator,
        duplex_mode: patch.duplex_mode ?? duplexMode,
        personaplex_url: patch.personaplex_url ?? personaplexUrl,
        save_recordings: false,
      },
    });
    onSettingsUpdated(updated);
    window.setTimeout(() => void loadDevicesAndPermissions(), 200);
  };

  const handleRequestMicPermission = async () => {
    setMicPermError(null);
    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.getUserMedia) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        for (const track of stream.getTracks()) track.stop();
        setMicPermState('granted');
        await loadDevicesAndPermissions();
        return true;
      } catch (err) {
        if (nativeAudioReady) {
          setMicPermState('granted');
          await loadDevicesAndPermissions();
          return true;
        }
        setMicPermState('denied');
        setMicPermError(
          err instanceof Error
            ? `${err.message}. Allow microphone access in OS settings.`
            : 'Microphone permission denied.',
        );
        return false;
      }
    }
    if (nativeAudioReady) {
      setMicPermState('granted');
      return true;
    }
    setMicPermState('denied');
    setMicPermError('No microphone input detected.');
    return false;
  };

  const handleWakeWordToggle = async (checked: boolean) => {
    if (checked) {
      const kwsInstalled = Boolean(status?.kws_models?.some((m) => m.installed));
      if (!kwsInstalled) {
        toast.error('Download the Wake Word model (~17 MB) below first.');
        return;
      }
      setVoiceEnabled(true);
      setWakeWordEnabled(true);
      try {
        await persistVoice({ enabled: true, wake_word_enabled: true });
        await startWakeWordListener({
          phrase: wakePhrase || 'Prism',
          sensitivity: wakeSensitivity,
          deviceId: micDeviceId || null,
          modelDir: settings.voice.model_dir,
        });
        toast.success(`Listening for "${wakePhrase || 'Prism'}"`);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : 'Unable to start wake-word listener');
      }
      window.setTimeout(() => void loadVoiceStatus(), 350);
      return;
    }
    setWakeWordEnabled(false);
    await persistVoice({ wake_word_enabled: false });
    await stopWakeWordListener().catch(() => undefined);
    window.setTimeout(() => void loadVoiceStatus(), 250);
  };

  const handleLanguageChange = async (nextLang: VoiceLanguage) => {
    setLanguage(nextLang);
    const compatibleAsr =
      nextLang === 'en'
        ? 'sherpa-onnx-streaming-zipformer-en-20M-2023-02-17'
        : 'sherpa-onnx-whisper-tiny';
    const matchingVoice =
      status?.tts_voices.find((v) => v.language === nextLang && v.recommended) ||
      status?.tts_voices.find((v) => v.language === nextLang);
    setAsrModel(compatibleAsr);
    const nextVoiceId = matchingVoice?.id || selectedVoice;
    const nextTtsId = matchingVoice?.model_id || selectedTtsModel;
    if (matchingVoice) {
      setSelectedVoice(nextVoiceId);
      setSelectedTtsModel(nextTtsId);
    }
    await persistVoice({
      language: nextLang,
      asr_model: compatibleAsr,
      voice: nextVoiceId,
      tts_model: nextTtsId,
    });
  };

  const handleVoiceChange = async (voiceId: string) => {
    const spec = status?.tts_voices.find((v) => v.id === voiceId);
    const modelId = spec?.model_id || selectedTtsModel;
    setSelectedVoice(voiceId);
    setSelectedTtsModel(modelId);
    await persistVoice({ voice: voiceId, tts_model: modelId });
  };

  const handleDownloadModel = async (
    kind: 'asr' | 'tts' | 'kws' | 'personaplex',
    id: string,
    tokenOverride?: string,
  ) => {
    try {
      const started = await startVoiceModelInstall(
        kind,
        id,
        settings.voice.model_dir,
        tokenOverride,
      );
      setInstallJob(started);
      if (kind === 'personaplex') {
        setHfToken('');
      }
      toast.success(`Downloading ${started.label}…`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to start download');
    }
  };

  const handleCancelDownload = async () => {
    if (!installJob) return;
    try {
      const cancelled = await cancelVoiceInstallJob(installJob.job_id);
      setInstallJob(cancelled);
      toast.success('Download cancelled');
    } catch {
      // ignore
    }
  };

  const handleDeleteModel = async (kind: 'asr' | 'tts' | 'kws' | 'personaplex', id: string) => {
    try {
      await deleteVoiceModel(kind, id, settings.voice.model_dir);
      await loadVoiceStatus();
      toast.success('Removed local voice model');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to remove model');
    }
  };

  const handleCheckPersonaPlex = async () => {
    setCheckingPersonaPlex(true);
    try {
      const cleanedUrl = (personaplexUrl || 'http://localhost:8998').trim().replace(/\/+$/, '');
      setPersonaplexUrl(cleanedUrl);
      await persistVoice({ personaplex_url: cleanedUrl });
      const snap = await getPersonaPlexStatus(cleanedUrl, settings.voice.model_dir);
      setPersonaplexStatus(snap);
      if (snap.server_reachable) {
        toast.success('PersonaPlex server is reachable');
      } else {
        toast('PersonaPlex weights status refreshed; server not running at ' + cleanedUrl);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not check PersonaPlex');
    } finally {
      setCheckingPersonaPlex(false);
    }
  };

  const stopTestPlayback = () => {
    testAbortRef.current?.abort();
    if (testSrcRef.current) {
      try {
        testSrcRef.current.onended = null;
        testSrcRef.current.stop();
        testSrcRef.current.disconnect();
      } catch {
        // ignore
      }
      testSrcRef.current = null;
    }
    setTestAnalyser(null);
    setTestingVoice(false);
    setPreviewingVoiceId(null);
  };

  const handleTestVoice = async (voiceIdOverride?: string) => {
    const targetVoice = voiceIdOverride || selectedVoice;
    stopTestPlayback();
    setTestError(null);
    const controller = new AbortController();
    testAbortRef.current = controller;
    setTestingVoice(true);
    setPreviewingVoiceId(targetVoice);
    try {
      const targetSpec = status?.tts_voices?.find((v) => v.id === targetVoice);
      const wavBytes = await testVoiceAudio({
        voice: targetVoice,
        language: (targetSpec?.language as VoiceLanguage) || language,
        modelDir: settings.voice.model_dir,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;

      try {
        const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        if (!testCtxRef.current || testCtxRef.current.state === 'closed') {
          testCtxRef.current = new AudioCtx();
        }
        const ctx = testCtxRef.current;
        if (ctx.state === 'suspended') {
          await ctx.resume();
        }
        const buffer = await ctx.decodeAudioData(wavBytes.slice(0));
        if (controller.signal.aborted) return;

        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        const src = ctx.createBufferSource();
        src.buffer = buffer;
        src.connect(analyser);
        analyser.connect(ctx.destination);
        testSrcRef.current = src;
        setTestAnalyser(analyser);
        src.onended = () => {
          testSrcRef.current = null;
          setTestAnalyser(null);
          setTestingVoice(false);
          setPreviewingVoiceId(null);
        };
        src.start(0);
      } catch {
        if (controller.signal.aborted) return;
        await playWavNative(wavBytes);
        setTestingVoice(false);
        setPreviewingVoiceId(null);
      }
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') return;
      setTestingVoice(false);
      setPreviewingVoiceId(null);
      const msg = err instanceof Error ? err.message : 'Voice test failed.';
      setTestError(msg);
      toast.error(msg);
    }
  };

  const filteredVoices = useMemo(() => {
    const all = status?.tts_voices || [];
    const byLang = all.filter((v) => v.language === language);
    return byLang.length > 0 ? byLang : all;
  }, [language, status?.tts_voices]);

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] divide-y divide-white/[0.06]">
        {/* Toggle Header */}
        <div className="flex items-start justify-between gap-4 p-4">
          <div className="flex items-start gap-3">
            <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-[#00df81]/10 text-[#00df81]">
              <Mic className="size-4" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[13px] font-semibold text-white">
                  Local Voice Assistant
                </span>
                {status && !status.runtime.available && (
                  <span className="font-mono text-[10.5px] text-rose-300">
                    Runtime unavailable
                  </span>
                )}
              </div>
              <p className="mt-1 text-xs text-slate-400">
                Push-to-talk speech input and voice replies on this device.
              </p>
            </div>
          </div>
          <AppleSwitch
            checked={voiceEnabled}
            onCheckedChange={(checked) => {
              setVoiceEnabled(checked);
              void persistVoice({ enabled: checked });
            }}
            size="sm"
            aria-label="Enable local voice assistant"
          />
        </div>

        {/* Language, Input Mode, ASR & Voice Selection */}
        <div className="grid grid-cols-1 gap-3 p-4 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Voice Language
            </label>
            <select
              value={language}
              onChange={(e) => void handleLanguageChange(e.target.value as VoiceLanguage)}
              className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 text-xs text-white focus:border-[#00df81] focus:outline-none"
            >
              {(status?.languages || [
                { code: 'en', label: 'English (US)' },
                { code: 'es', label: 'Spanish' },
                { code: 'fr', label: 'French' },
                { code: 'de', label: 'German' },
              ]).map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Push-to-Talk / Input Mode
            </label>
            <select
              value={inputMode}
              onChange={(e) => {
                const mode = e.target.value as VoiceInputMode;
                setInputMode(mode);
                void persistVoice({ input_mode: mode });
              }}
              className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 text-xs text-white focus:border-[#00df81] focus:outline-none"
            >
              <option value="push_to_talk">Push-to-Talk (Hold to speak — Default)</option>
              <option value="toggle_to_talk">Toggle-to-Talk (Click start / stop)</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Speech Recognition Model (ASR)
            </label>
            <select
              value={asrModel}
              onChange={(e) => {
                setAsrModel(e.target.value);
                void persistVoice({ asr_model: e.target.value });
              }}
              className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 text-xs text-white focus:border-[#00df81] focus:outline-none"
            >
              {(status?.asr_models || []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} {m.streaming ? '[Streaming]' : '[Turn]'} —{' '}
                  {m.installed ? 'Installed' : `Not Installed (${m.size_mb} MB)`}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Speech Output Voice (TTS)
            </label>
            <select
              value={selectedVoice}
              onChange={(e) => void handleVoiceChange(e.target.value)}
              className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 text-xs text-white focus:border-[#00df81] focus:outline-none"
            >
              {filteredVoices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} ({v.license}) — {v.installed ? 'Installed' : `${v.size_mb} MB`}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Wake-Word ("Prism") & Microphone Controls */}
        <div className="space-y-3 p-4">
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-start gap-3">
              <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-[#38bdf8]/10 text-[#38bdf8]">
                <Sparkles className="size-4" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-semibold text-white">
                    Wake Word (“{wakePhrase || 'Prism'}”)
                  </span>
                  {status?.wake_word?.state === 'listening' && (
                    <span className="inline-flex items-center gap-1 font-mono text-[10.5px] text-[#00df81]">
                      <span className="size-1.5 animate-pulse rounded-full bg-[#00df81]" />
                      Listening
                    </span>
                  )}
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  Listens in memory while open. Nothing is recorded or saved.
                </p>
              </div>
            </div>
            <AppleSwitch
              checked={wakeWordEnabled}
              onCheckedChange={(checked) => void handleWakeWordToggle(checked)}
              size="sm"
              aria-label="Enable wake-word activation"
            />
          </div>

          {status?.wake_word?.error && (
            <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-2.5 text-xs text-rose-200 flex items-start justify-between gap-2">
              <span className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                <span>{status.wake_word.error}</span>
              </span>
              {wakeWordEnabled && (
                <button
                  type="button"
                  onClick={() => void handleWakeWordToggle(false)}
                  className="shrink-0 rounded bg-rose-500/20 px-2 py-0.5 text-[11px] text-rose-100 hover:bg-rose-500/30 cursor-pointer"
                >
                  Disable
                </button>
              )}
            </div>
          )}

          {micPermError && (
            <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-2.5 text-xs text-amber-200">
              {micPermError}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Wake Phrase
              </label>
              <input
                type="text"
                value={wakePhrase}
                onChange={(e) => setWakePhrase(e.target.value)}
                onBlur={() => void persistVoice({ wake_phrase: wakePhrase.trim() || 'Prism' })}
                placeholder="Prism"
                className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 text-xs text-white focus:border-[#00df81] focus:outline-none"
              />
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-slate-300">
                <span>Wake-Word Sensitivity</span>
                <span className="font-mono text-slate-400">
                  {Math.round(wakeSensitivity * 100)}%
                </span>
              </div>
              <input
                type="range"
                min={0.1}
                max={1.0}
                step={0.05}
                value={wakeSensitivity}
                onChange={(e) => setWakeSensitivity(Number(e.target.value))}
                onMouseUp={() => void persistVoice({ wake_word_sensitivity: wakeSensitivity })}
                onTouchEnd={() => void persistVoice({ wake_word_sensitivity: wakeSensitivity })}
                className="h-9 w-full accent-[#00df81] cursor-pointer"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Microphone Device
              </label>
              <select
                value={micDeviceId}
                onChange={(e) => {
                  setMicDeviceId(e.target.value);
                  void persistVoice({ mic_device_id: e.target.value || null });
                }}
                className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 text-xs text-white focus:border-[#00df81] focus:outline-none"
              >
                <option value="">System Default Microphone</option>
                {micDevices.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.label}
                    {d.is_default ? ' (Default)' : ''}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Microphone Permission
              </label>
              <div className="flex h-9 items-center justify-between rounded-lg border border-white/[0.08] bg-black/30 px-3 text-xs">
                <span
                  className={cn(
                    'font-mono capitalize',
                    micPermState === 'granted' || nativeAudioReady
                      ? 'text-[#00df81]'
                      : micPermState === 'denied'
                      ? 'text-rose-300'
                      : 'text-slate-300',
                  )}
                >
                  {micPermState === 'granted'
                    ? 'granted'
                    : nativeAudioReady
                    ? 'Native Mic Ready'
                    : micPermState}
                </span>
                <button
                  type="button"
                  onClick={() => void handleRequestMicPermission()}
                  className="rounded bg-white/[0.08] px-2 py-1 text-[11px] text-white hover:bg-white/[0.14] cursor-pointer"
                >
                  Check / Allow
                </button>
              </div>
            </div>
          </div>

          {/* Global Keyboard Shortcut & Launch */}
          <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-2">
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
                  <Keyboard className="size-3.5 text-slate-400" />
                  Global Shortcut
                </label>
                <AppleSwitch
                  checked={globalShortcutEnabled}
                  onCheckedChange={(checked) => {
                    setGlobalShortcutEnabled(checked);
                    void persistVoice({ global_shortcut_enabled: checked });
                  }}
                  size="sm"
                  aria-label="Enable global keyboard shortcut"
                />
              </div>
              <select
                value={globalShortcut}
                disabled={!globalShortcutEnabled}
                onChange={(e) => {
                  setGlobalShortcut(e.target.value);
                  void persistVoice({ global_shortcut: e.target.value });
                }}
                className="h-9 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 font-mono text-xs text-white focus:border-[#00df81] focus:outline-none disabled:opacity-50"
              >
                <option value="CommandOrControl+Shift+Space">Ctrl/Cmd + Shift + Space</option>
                <option value="Alt+Shift+Space">Alt + Shift + Space</option>
                <option value="CommandOrControl+Shift+P">Ctrl/Cmd + Shift + P</option>
              </select>
              {shortcutStatus?.platformNote && (
                <p className="mt-1 text-[10.5px] text-amber-200/80">
                  {shortcutStatus.platformNote}
                </p>
              )}
              {shortcutStatus?.error && (
                <p className="mt-1 text-[10.5px] text-rose-300">{shortcutStatus.error}</p>
              )}
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Session Inactivity Timeout (seconds)
              </label>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  min={5}
                  max={300}
                  value={sessionTimeoutSeconds}
                  onChange={(e) =>
                    setSessionTimeoutSeconds(
                      Math.max(5, Math.min(300, Number(e.target.value) || 30)),
                    )
                  }
                  onBlur={() =>
                    void persistVoice({ session_timeout_seconds: sessionTimeoutSeconds })
                  }
                  className="h-9 w-24 rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 font-mono text-xs text-white focus:border-[#00df81] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => void showPrismAssistant('manual')}
                  className="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-lg border border-[#00df81]/35 bg-[#00df81]/15 px-3 text-xs font-medium text-[#00df81] hover:bg-[#00df81]/25 cursor-pointer"
                >
                  <Sparkles className="size-3.5" />
                  Open Floating Prism
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Behavior Settings */}
        {!compact && (
          <div className="space-y-2.5 p-4">
            <div className="text-xs font-medium text-slate-200">
              Prism Assistant Behavior
            </div>
            {[
              {
                label: 'Show simple answers in floating Prism',
                desc: 'Answer quick questions in the floating overlay.',
                checked: answerSimpleInFloating,
                onChange: (v: boolean) => {
                  setAnswerSimpleInFloating(v);
                  void persistVoice({ answer_simple_in_floating: v });
                },
              },
              {
                label: 'Open complex requests in Agent Swarm',
                desc: 'Route multi-step tasks directly to Agent Swarm.',
                checked: openComplexInSwarm,
                onChange: (v: boolean) => {
                  setOpenComplexInSwarm(v);
                  void persistVoice({ open_complex_in_swarm: v });
                },
              },
              {
                label: 'Enable spoken responses',
                desc: 'Speak assistant replies aloud.',
                checked: speakResponses,
                onChange: (v: boolean) => {
                  setSpeakResponses(v);
                  void persistVoice({ speak_responses: v });
                },
              },
              {
                label: 'Automatically speak assistant responses',
                desc: 'Play replies automatically when ready.',
                checked: autoSpeak,
                onChange: (v: boolean) => {
                  setAutoSpeak(v);
                  void persistVoice({ auto_speak: v });
                },
              },
              {
                label: 'Keep conversation active for follow-ups',
                desc: 'Continue voice turns without repeating the wake phrase.',
                checked: keepConversationActive,
                onChange: (v: boolean) => {
                  setKeepConversationActive(v);
                  void persistVoice({ keep_conversation_active: v });
                },
              },
              {
                label: 'Return to idle after inactivity',
                desc: 'Hide the overlay after the idle timeout.',
                checked: autoIdleReturn,
                onChange: (v: boolean) => {
                  setAutoIdleReturn(v);
                  void persistVoice({ auto_idle_return: v });
                },
              },
              {
                label: 'Show assistant launch indicator',
                desc: 'Show the quick microphone button on the dashboard.',
                checked: showLaunchIndicator,
                onChange: (v: boolean) => {
                  setShowLaunchIndicator(v);
                  void persistVoice({ show_launch_indicator: v });
                },
              },
            ].map((row) => (
              <div
                key={row.label}
                className="flex items-center justify-between gap-4 rounded-lg border border-white/[0.05] bg-black/20 px-3 py-2"
              >
                <div>
                  <div className="text-xs font-medium text-slate-200">{row.label}</div>
                  <div className="text-[11px] text-slate-400">{row.desc}</div>
                </div>
                <AppleSwitch
                  checked={row.checked}
                  onCheckedChange={row.onChange}
                  size="sm"
                  aria-label={row.label}
                />
              </div>
            ))}
          </div>
        )}

        {/* Voice Test with voice-ring animation */}
        <div className="flex flex-wrap items-center justify-between gap-4 p-4">
          <div className="flex items-center gap-3">
            <div className="flex size-16 items-center justify-center rounded-xl border border-white/[0.08] bg-black/40">
              <VoiceRing
                type="ring"
                state={testingVoice ? 'speaking' : 'idle'}
                analyser={testingVoice ? testAnalyser : null}
                emotion={testError ? 'negative' : testingVoice ? 'positive' : 'calm'}
                size={56}
                theme="dark"
              />
            </div>
            <div>
              <div className="text-xs font-medium text-white">Voice Preview</div>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Sample voice: {previewingVoiceId || selectedVoice}
              </p>
              {testError && <p className="mt-1 text-[11px] text-rose-300">{testError}</p>}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {testingVoice ? (
              <button
                type="button"
                onClick={stopTestPlayback}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-amber-400/35 bg-amber-400/15 px-3.5 text-xs font-medium text-amber-200 hover:bg-amber-400/25 cursor-pointer"
              >
                <VolumeX className="size-3.5" />
                Stop Playback
              </button>
            ) : (
              <button
                type="button"
                disabled={loadingStatus}
                onClick={() => void handleTestVoice()}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3.5 text-xs font-medium text-white hover:bg-white/[0.1] cursor-pointer disabled:opacity-50"
              >
                <Volume2 className="size-3.5 text-[#00df81]" />
                Test Voice
              </button>
            )}
          </div>
        </div>

        {/* Explicit Model Downloads & Licenses */}
        <div className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-medium text-slate-200">
                Speech Models
              </div>
              <p className="text-[11px] text-slate-400">
                Downloaded on demand to local app data.
              </p>
            </div>
            <button
              type="button"
              onClick={() => void loadVoiceStatus()}
              className="inline-flex items-center gap-1 text-xs text-slate-300 hover:text-white cursor-pointer"
            >
              <RefreshCw className={cn('size-3', loadingStatus && 'animate-spin')} />
              Refresh
            </button>
          </div>

          {installJob && !installJob.done && (
            <div className="rounded-lg border border-[#00df81]/30 bg-[#00df81]/10 p-3 text-xs space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-white truncate">{installJob.phase}</span>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-[#00df81] tabular-nums">
                    {installJob.percent}%
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCancelDownload()}
                    className="inline-flex items-center gap-1 rounded bg-rose-500/20 px-2 py-0.5 text-[11px] text-rose-200 hover:bg-rose-500/30 cursor-pointer"
                  >
                    <Square className="size-2.5" />
                    Cancel
                  </button>
                </div>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/40">
                <div
                  className="h-full rounded-full bg-[#00df81] transition-all"
                  style={{ width: `${installJob.percent}%` }}
                />
              </div>
            </div>
          )}

          {installJob?.status === 'error' && installJob.error && (
            <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-2.5 text-xs text-rose-200">
              Download error ({installJob.label}): {installJob.error}
            </div>
          )}

          <div className="space-y-2">
            {(status?.kws_models || []).map((k) => (
              <div
                key={k.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-black/25 px-3 py-2 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="font-medium text-white truncate">{k.name}</div>
                  <div className="mt-0.5 font-mono text-[10.5px] text-slate-400">
                    Wake word · {k.license} · {k.size_mb} MB
                    {k.installed && <span className="text-[#00df81]"> · Installed</span>}
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  {k.installed ? (
                    <button
                      type="button"
                      onClick={() => void handleDeleteModel('kws', k.id)}
                      className="inline-flex items-center gap-1 rounded-md border border-rose-500/25 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-200 hover:bg-rose-500/20 cursor-pointer"
                    >
                      <Trash2 className="size-3" />
                      Remove
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={Boolean(installJob && !installJob.done)}
                      onClick={() => void handleDownloadModel('kws', k.id)}
                      className="inline-flex items-center gap-1 rounded-md bg-[#00df81] px-2.5 py-1 text-[11px] font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                    >
                      <Download className="size-3" />
                      Download
                    </button>
                  )}
                </div>
              </div>
            ))}

            {(status?.asr_models || []).map((m) => (
              <div
                key={m.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-black/25 px-3 py-2 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="font-medium text-white truncate">{m.name}</div>
                  <div className="mt-0.5 font-mono text-[10.5px] text-slate-400">
                    Speech-to-text · {m.license} · {m.size_mb} MB
                    {m.installed && <span className="text-[#00df81]"> · Installed</span>}
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  {m.installed ? (
                    <button
                      type="button"
                      onClick={() => void handleDeleteModel('asr', m.id)}
                      className="inline-flex items-center gap-1 rounded-md border border-rose-500/25 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-200 hover:bg-rose-500/20 cursor-pointer"
                    >
                      <Trash2 className="size-3" />
                      Remove
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={Boolean(installJob && !installJob.done)}
                      onClick={() => void handleDownloadModel('asr', m.id)}
                      className="inline-flex items-center gap-1 rounded-md bg-[#00df81] px-2.5 py-1 text-[11px] font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                    >
                      <Download className="size-3" />
                      Download
                    </button>
                  )}
                </div>
              </div>
            ))}

            {filteredVoices.map((v) => {
              const isPreviewingThis = testingVoice && previewingVoiceId === v.id;
              return (
                <div
                  key={v.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-black/25 px-3 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-white truncate">{v.name}</div>
                    <div className="mt-0.5 font-mono text-[10.5px] text-slate-400">
                      Voice · {v.license} · {v.size_mb} MB
                      {v.installed && <span className="text-[#00df81]"> · Installed</span>}
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    {isPreviewingThis ? (
                      <button
                        type="button"
                        onClick={stopTestPlayback}
                        className="inline-flex items-center gap-1 rounded-md border border-amber-400/35 bg-amber-400/15 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-400/25 cursor-pointer"
                      >
                        <Square className="size-2.5 fill-current" />
                        Stop
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={!v.installed || loadingStatus}
                        onClick={() => void handleTestVoice(v.id)}
                        title={
                          v.installed
                            ? `Play a sample of ${v.name}`
                            : 'Download this voice model first to preview'
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/[0.1] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        <Volume2 className="size-3 text-[#00df81]" />
                        Preview
                      </button>
                    )}

                    {v.installed ? (
                      <button
                        type="button"
                        onClick={() => void handleDeleteModel('tts', v.id)}
                        className="inline-flex items-center gap-1 rounded-md border border-rose-500/25 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-200 hover:bg-rose-500/20 cursor-pointer"
                      >
                        <Trash2 className="size-3" />
                        Remove
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={Boolean(installJob && !installJob.done)}
                        onClick={() => void handleDownloadModel('tts', v.id)}
                        className="inline-flex items-center gap-1 rounded-md bg-[#00df81] px-2.5 py-1 text-[11px] font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                      >
                        <Download className="size-3" />
                        Download
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Two-Way Full-Duplex Communication (NVIDIA PersonaPlex-7B) */}
        <div className="space-y-3 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="text-xs font-medium text-white">
                Two-Way Conversation (NVIDIA PersonaPlex-7B)
              </div>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Full-duplex voice model (~15.4 GB). Recommended: 16GB+ VRAM NVIDIA GPU running Moshi server.
              </p>
            </div>
            <button
              type="button"
              onClick={() =>
                void openExternalUrl(
                  personaplexStatus?.hf_url || 'https://huggingface.co/nvidia/personaplex-7b-v1',
                )
              }
              className="inline-flex items-center gap-1 text-xs text-[#00df81] hover:underline cursor-pointer"
            >
              Hugging Face License
              <ExternalLink className="size-3" />
            </button>
          </div>

          <div className="rounded-lg border border-white/[0.07] bg-black/25 p-3 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="font-medium text-white">
                  {personaplexStatus?.name || 'NVIDIA PersonaPlex-7B'}
                </div>
                <div className="mt-0.5 font-mono text-[10.5px] text-slate-400">
                  {personaplexStatus?.size_mb ? `${(personaplexStatus.size_mb / 1024).toFixed(1)} GB` : '15.4 GB'} ·{' '}
                  {personaplexStatus?.installed ? (
                    <span className="text-[#00df81]">Downloaded</span>
                  ) : (
                    <span>Not downloaded</span>
                  )}
                  {personaplexStatus?.server_reachable ? (
                    <span className="text-[#00df81]"> · Server connected</span>
                  ) : (
                    <span> · Server offline</span>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-1.5">
                {personaplexStatus?.installed ? (
                  <button
                    type="button"
                    onClick={() => void handleDeleteModel('personaplex', 'nvidia/personaplex-7b-v1')}
                    className="inline-flex items-center gap-1 rounded-md border border-rose-500/25 bg-rose-500/10 px-2.5 py-1 text-[11px] text-rose-200 hover:bg-rose-500/20 cursor-pointer"
                  >
                    <Trash2 className="size-3" />
                    Remove
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={Boolean(installJob && !installJob.done)}
                    onClick={() =>
                      void handleDownloadModel(
                        'personaplex',
                        'nvidia/personaplex-7b-v1',
                        hfToken,
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-md bg-[#00df81] px-2.5 py-1 text-[11px] font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                  >
                    <Download className="size-3" />
                    Download PersonaPlex
                  </button>
                )}
              </div>
            </div>

            {!personaplexStatus?.installed && (
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">
                  Hugging Face Token (required after accepting NVIDIA license)
                </label>
                <input
                  type="password"
                  value={hfToken}
                  onChange={(e) => setHfToken(e.target.value)}
                  placeholder="hf_..."
                  autoComplete="off"
                  className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-2.5 font-mono text-xs text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none"
                />
              </div>
            )}

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">
                  Conversation Mode
                </label>
                <select
                  value={duplexMode}
                  onChange={(e) => {
                    const next = e.target.value as VoiceDuplexMode;
                    setDuplexMode(next);
                    void persistVoice({ duplex_mode: next });
                  }}
                  className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#070a0f] px-2.5 text-xs text-white focus:border-[#00df81] focus:outline-none"
                >
                  <option value="turn_based">Turn-Based (Local sherpa-onnx)</option>
                  <option value="personaplex">Two-Way Full-Duplex (NVIDIA PersonaPlex)</option>
                </select>
              </div>

              <div>
                <label className="mb-1 block text-[11px] text-slate-400">
                  PersonaPlex Server URL
                </label>
                <div className="flex items-center gap-1.5">
                  <input
                    type="url"
                    value={personaplexUrl}
                    onChange={(e) => setPersonaplexUrl(e.target.value)}
                    placeholder="http://localhost:8998"
                    className="h-8 min-w-0 flex-1 rounded-lg border border-white/[0.1] bg-[#070a0f] px-2.5 font-mono text-xs text-white focus:border-[#00df81] focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={checkingPersonaPlex}
                    onClick={() => void handleCheckPersonaPlex()}
                    className="h-8 shrink-0 rounded-lg border border-white/[0.1] bg-white/[0.05] px-2.5 text-[11px] text-slate-200 hover:bg-white/[0.1] cursor-pointer disabled:opacity-50"
                  >
                    {checkingPersonaPlex ? 'Checking...' : 'Check'}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <p className="px-1 text-[11px] text-slate-400">
        Audio runs locally in memory. Transcripts are sent only to your active AI provider.
      </p>
    </div>
  );
}
