/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { invoke, isTauri } from '@tauri-apps/api/core';

export type ThemeMode = 'dark' | 'light' | 'system';

export interface OnboardingSettings {
  completed: boolean;
  completed_at: string | null;
  skipped: boolean;
  current_step: number;
  version: number;
}

export interface AppearanceSettings {
  theme: ThemeMode;
  accent_color: string;
}

export interface UpdatesSettings {
  auto_check: boolean;
  last_check: string | null;
  dismissed_version: string | null;
}

export interface StartupSettings {
  enabled: boolean;
}

export interface BackgroundSettings {
  run_in_background: boolean;
}

export interface ProvidersSettings {
  configured: string[];
}

export type VoiceLanguage = 'en' | 'es' | 'fr' | 'de';
export type VoiceInputMode = 'push_to_talk' | 'toggle_to_talk';
export type VoiceDuplexMode = 'turn_based' | 'personaplex';

export interface OllamaSettings {
  enabled: boolean;
  base_url: string;
  default_model: string | null;
}

export interface VoiceSettings {
  enabled: boolean;
  language: VoiceLanguage;
  input_mode: VoiceInputMode;
  asr_model: string;
  tts_model: string;
  voice: string;
  model_dir: string | null;
  save_recordings: boolean;
  wake_word_enabled: boolean;
  wake_phrase: string;
  wake_word_model: string;
  wake_word_sensitivity: number;
  mic_device_id: string | null;
  global_shortcut: string;
  global_shortcut_enabled: boolean;
  speak_responses: boolean;
  auto_speak: boolean;
  keep_conversation_active: boolean;
  session_timeout_seconds: number;
  auto_idle_return: boolean;
  answer_simple_in_floating: boolean;
  open_complex_in_swarm: boolean;
  show_launch_indicator: boolean;
  duplex_mode: VoiceDuplexMode;
  personaplex_url: string;
}

export interface DecisionEngineSettings {
  enabled: boolean;
  laya_enabled: boolean;
  laya_checkpoint_path: string | null;
  max_input_chars: number;
  cpu_threads: number;
  timeout_ms: number;
  min_confidence: number;
  cache_enabled: boolean;
}

export type SearchEngineId =
  | 'duckduckgo'
  | 'brave'
  | 'bing'
  | 'yahoo'
  | 'yandex'
  | 'baidu'
  | 'startpage'
  | 'bing_news'
  | 'youtube';

export interface SearchSettings {
  default_engine: SearchEngineId;
  alternative_engines: SearchEngineId[];
  auto_fallback: boolean;
  multi_engine_enabled: boolean;
  max_concurrent_searches: number;
  language: string;
  region: string;
  safe_search: 'off' | 'moderate' | 'strict';
  result_limit: number;
}

export interface AppSettings {
  schema_version: number;
  onboarding: OnboardingSettings;
  appearance: AppearanceSettings;
  updates: UpdatesSettings;
  startup: StartupSettings;
  background: BackgroundSettings;
  providers: ProvidersSettings;
  ollama: OllamaSettings;
  voice: VoiceSettings;
  decision_engine: DecisionEngineSettings;
  search: SearchSettings;
}

export interface AppSettingsPatch {
  onboarding?: OnboardingSettings;
  appearance?: AppearanceSettings;
  updates?: UpdatesSettings;
  startup?: StartupSettings;
  background?: Partial<BackgroundSettings>;
  providers?: ProvidersSettings;
  ollama?: OllamaSettings;
  voice?: Partial<VoiceSettings>;
  decision_engine?: Partial<DecisionEngineSettings>;
  search?: Partial<SearchSettings>;
}

export interface AppMetaInfo {
  version: string;
  productName: string;
  os: string;
  arch: string;
  installType: string;
  updaterTarget: string | null;
  supportsInAppUpdates: boolean;
  releasesUrl: string;
  settingsPath: string;
}

export interface AiProviderCredentialStatus {
  provider: string;
  envKey: string;
  configured: boolean;
  masked: string;
  source: 'os_keyring' | 'session_memory' | 'none';
}

export interface AiProviderStatusSnapshot {
  keyringAvailable: boolean;
  keyringError: string | null;
  providers: AiProviderCredentialStatus[];
}

export interface StartupStatePayload {
  enabled: boolean;
  supported: boolean;
  error: string | null;
}

export interface UpdateCheckResult {
  status: 'available' | 'up_to_date' | 'unsupported' | 'error' | 'skipped';
  available: boolean;
  currentVersion: string;
  version: string | null;
  date: string | null;
  body: string | null;
  target: string | null;
  releaseUrl: string;
  checkedAt: string | null;
  downloaded: boolean;
  error: string | null;
}

export interface UpdateProgressEvent {
  phase: 'downloading' | 'verifying' | 'ready' | 'installing';
  downloadedBytes: number;
  totalBytes: number | null;
  percent: number | null;
  version: string;
}

const WEB_SETTINGS_STORAGE_KEY = 'prism_app_settings_v1';
const GITHUB_RELEASES_URL = 'https://github.com/Prismaibrowser/prismspace-pc/releases';

export const AVAILABLE_ACCENT_COLORS: { name: string; value: string }[] = [
  { name: 'Emerald', value: '#00df81' },
  { name: 'Sky', value: '#38bdf8' },
  { name: 'Amber', value: '#fbbf24' },
  { name: 'Rose', value: '#f43f5e' },
  { name: 'Monochrome', value: '#ffffff' },
];

export const DEFAULT_VOICE_SETTINGS: VoiceSettings = {
  enabled: false,
  language: 'en',
  input_mode: 'push_to_talk',
  asr_model: 'sherpa-onnx-streaming-zipformer-en-20M-2023-02-17',
  tts_model: 'vits-piper-en_US-kristin-medium',
  voice: 'kristin',
  model_dir: null,
  save_recordings: false,
  wake_word_enabled: false,
  wake_phrase: 'Prism',
  wake_word_model: 'sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01',
  wake_word_sensitivity: 0.6,
  mic_device_id: null,
  global_shortcut: 'CommandOrControl+Shift+Space',
  global_shortcut_enabled: true,
  speak_responses: true,
  auto_speak: true,
  keep_conversation_active: true,
  session_timeout_seconds: 30,
  auto_idle_return: true,
  answer_simple_in_floating: true,
  open_complex_in_swarm: true,
  show_launch_indicator: true,
  duplex_mode: 'turn_based',
  personaplex_url: 'http://localhost:8998',
};

function defaultSettings(): AppSettings {
  return {
    schema_version: 2,
    onboarding: {
      completed: false,
      completed_at: null,
      skipped: false,
      current_step: 0,
      version: 1,
    },
    appearance: {
      theme: 'dark',
      accent_color: '#00df81',
    },
    updates: {
      auto_check: true,
      last_check: null,
      dismissed_version: null,
    },
    startup: {
      enabled: false,
    },
    background: {
      run_in_background: false,
    },
    providers: {
      configured: [],
    },
    ollama: {
      enabled: false,
      base_url: 'http://localhost:11434',
      default_model: null,
    },
    voice: { ...DEFAULT_VOICE_SETTINGS },
    decision_engine: {
      enabled: true,
      laya_enabled: false,
      laya_checkpoint_path: null,
      max_input_chars: 2000,
      cpu_threads: 2,
      timeout_ms: 800,
      min_confidence: 0.58,
      cache_enabled: true,
    },
    search: {
      default_engine: 'duckduckgo',
      alternative_engines: ['brave', 'bing', 'yahoo'],
      auto_fallback: true,
      multi_engine_enabled: true,
      max_concurrent_searches: 3,
      language: 'en',
      region: 'us',
      safe_search: 'moderate',
      result_limit: 10,
    },
  };
}

function readWebSettings(): AppSettings {
  if (typeof window === 'undefined') return defaultSettings();
  try {
    const raw = localStorage.getItem(WEB_SETTINGS_STORAGE_KEY);
    if (!raw) {
      // Existing web sessions with saved preferences should not abruptly force onboarding
      const hasLegacyPrefs = Boolean(
        localStorage.getItem('clockStyle') ||
          localStorage.getItem('selectedBackground') ||
          localStorage.getItem('clockFormat'),
      );
      const initial = defaultSettings();
      if (hasLegacyPrefs) {
        initial.onboarding.completed = true;
        initial.onboarding.completed_at = new Date().toISOString();
      }
      return initial;
    }
    const parsed = JSON.parse(raw) as Partial<AppSettings>;
    const base = defaultSettings();
    return {
      ...base,
      ...parsed,
      schema_version: Math.max(2, Number(parsed.schema_version) || 2),
      onboarding: { ...base.onboarding, ...(parsed.onboarding || {}) },
      appearance: { ...base.appearance, ...(parsed.appearance || {}) },
      updates: { ...base.updates, ...(parsed.updates || {}) },
      startup: { ...base.startup, ...(parsed.startup || {}) },
      background: { ...base.background, ...(parsed.background || {}) },
      providers: { ...base.providers, ...(parsed.providers || {}) },
      ollama: { ...base.ollama, ...(parsed.ollama || {}) },
      voice: { ...base.voice, ...(parsed.voice || {}) },
      decision_engine: { ...base.decision_engine, ...(parsed.decision_engine || {}) },
      search: (() => {
        const merged = { ...base.search, ...(parsed.search || {}) };
        const defStr = String(merged.default_engine || 'duckduckgo').toLowerCase();
        if (defStr === 'google' || defStr.startsWith('google_')) {
          merged.default_engine = defStr === 'google_news' ? 'bing_news' : defStr === 'google_videos' ? 'youtube' : 'duckduckgo';
        }
        if (Array.isArray(merged.alternative_engines)) {
          merged.alternative_engines = merged.alternative_engines.filter(
            (e) => e && !String(e).startsWith('google')
          );
        }
        return merged;
      })(),
    };
  } catch {
    return defaultSettings();
  }
}

function writeWebSettings(next: AppSettings): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.setItem(WEB_SETTINGS_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore quota errors
  }
}

export function resolveEffectiveTheme(mode: ThemeMode): 'dark' | 'light' {
  if (mode === 'light') return 'light';
  if (mode === 'system' && typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  return 'dark';
}

export function applyAppearancePreferences(appearance: AppearanceSettings): void {
  if (typeof document === 'undefined') return;
  const effective = resolveEffectiveTheme(appearance.theme);
  const root = document.documentElement;
  root.classList.remove('dark', 'light');
  root.classList.add(effective);
  root.dataset.theme = effective;
  root.dataset.themePreference = appearance.theme;

  const accent = appearance.accent_color || '#00df81';
  root.style.setProperty('--prism-primary', accent);
  root.style.setProperty('--prism-accent', accent);
  root.style.setProperty('--prism-border-active', accent);
  root.style.setProperty('--primary', accent);
  root.style.setProperty('--accent', accent);

  try {
    localStorage.setItem('prism_theme_mode', appearance.theme);
    localStorage.setItem('prism_accent_color', accent);
  } catch {
    // ignore
  }
  window.dispatchEvent(new CustomEvent('prism:appearance-updated', { detail: appearance }));
}

export async function getAppSettings(): Promise<AppSettings> {
  if (isTauri()) {
    return invoke<AppSettings>('get_app_settings');
  }
  return readWebSettings();
}

export async function updateAppSettings(patch: AppSettingsPatch): Promise<AppSettings> {
  if (isTauri()) {
    let resolvedPatch: Record<string, unknown> = { ...patch };
    if (patch.voice || patch.background || patch.decision_engine) {
      const current = await invoke<AppSettings>('get_app_settings');
      if (patch.voice) {
        resolvedPatch.voice = { ...current.voice, ...patch.voice };
      }
      if (patch.background) {
        resolvedPatch.background = { ...current.background, ...patch.background };
      }
      if (patch.decision_engine) {
        resolvedPatch.decision_engine = {
          ...current.decision_engine,
          ...patch.decision_engine,
        };
      }
    }
    const next = await invoke<AppSettings>('update_app_settings', { patch: resolvedPatch });
    applyAppearancePreferences(next.appearance);
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('prism:settings-updated', { detail: next }));
    }
    return next;
  }
  const current = readWebSettings();
  const next: AppSettings = {
    ...current,
    schema_version: Math.max(2, current.schema_version || 2),
    onboarding: patch.onboarding ? { ...current.onboarding, ...patch.onboarding } : current.onboarding,
    appearance: patch.appearance ? { ...current.appearance, ...patch.appearance } : current.appearance,
    updates: patch.updates ? { ...current.updates, ...patch.updates } : current.updates,
    startup: patch.startup ? { ...current.startup, ...patch.startup } : current.startup,
    background: patch.background ? { ...current.background, ...patch.background } : current.background,
    providers: patch.providers ? { ...current.providers, ...patch.providers } : current.providers,
    ollama: patch.ollama ? { ...current.ollama, ...patch.ollama } : current.ollama,
    voice: patch.voice ? { ...current.voice, ...patch.voice } : current.voice,
    decision_engine: patch.decision_engine
      ? { ...current.decision_engine, ...patch.decision_engine }
      : current.decision_engine,
  };
  writeWebSettings(next);
  applyAppearancePreferences(next.appearance);
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:settings-updated', { detail: next }));
  }
  return next;
}

export async function completeOnboarding(skipped: boolean): Promise<AppSettings> {
  if (isTauri()) {
    return invoke<AppSettings>('complete_onboarding', { skipped });
  }
  return updateAppSettings({
    onboarding: {
      ...readWebSettings().onboarding,
      completed: true,
      completed_at: new Date().toISOString(),
      skipped,
      current_step: 5,
    },
  });
}

export async function resetOnboarding(): Promise<AppSettings> {
  if (isTauri()) {
    return invoke<AppSettings>('reset_onboarding');
  }
  return updateAppSettings({
    onboarding: {
      completed: false,
      completed_at: null,
      skipped: false,
      current_step: 0,
      version: 1,
    },
  });
}

export async function getAppMeta(): Promise<AppMetaInfo> {
  if (isTauri()) {
    return invoke<AppMetaInfo>('get_app_meta');
  }
  return {
    version: '0.1.0',
    productName: 'PrismSpace',
    os: typeof navigator !== 'undefined' ? navigator.platform : 'web',
    arch: 'x86_64',
    installType: 'web',
    updaterTarget: null,
    supportsInAppUpdates: false,
    releasesUrl: GITHUB_RELEASES_URL,
    settingsPath: 'Browser storage',
  };
}

export async function getAiProviderStatus(): Promise<AiProviderStatusSnapshot> {
  if (isTauri()) {
    return invoke<AiProviderStatusSnapshot>('ai_provider_list_status');
  }
  return {
    keyringAvailable: false,
    keyringError: null,
    providers: [],
  };
}

export async function setAiProviderKey(
  provider: string,
  apiKey: string,
): Promise<AiProviderCredentialStatus> {
  return invoke<AiProviderCredentialStatus>('ai_provider_set_key', {
    provider,
    apiKey,
  });
}

export async function removeAiProviderKey(
  provider: string,
): Promise<AiProviderCredentialStatus> {
  return invoke<AiProviderCredentialStatus>('ai_provider_remove_key', {
    provider,
  });
}

export async function testAiProviderKey(
  provider: string,
  apiKey?: string,
): Promise<{ valid: boolean; provider: string; message?: string; error?: string; details?: Record<string, unknown> }> {
  return invoke('ai_provider_test_key', {
    provider,
    apiKey: apiKey?.trim() ? apiKey.trim() : null,
  });
}

export async function getStartupState(): Promise<StartupStatePayload> {
  if (isTauri()) {
    return invoke<StartupStatePayload>('get_startup_state');
  }
  return {
    enabled: false,
    supported: false,
    error: 'System startup registration is only available in the native desktop app.',
  };
}

export async function setStartupEnabled(enabled: boolean): Promise<StartupStatePayload> {
  if (!isTauri()) {
    return {
      enabled: false,
      supported: false,
      error: 'System startup registration is only available in the native desktop app.',
    };
  }
  return invoke<StartupStatePayload>('set_startup_enabled', { enabled });
}

export async function checkForAppUpdate(manual = true): Promise<UpdateCheckResult> {
  if (!isTauri()) {
    return {
      status: 'unsupported',
      available: false,
      currentVersion: '0.1.0',
      version: null,
      date: null,
      body: null,
      target: null,
      releaseUrl: GITHUB_RELEASES_URL,
      checkedAt: null,
      downloaded: false,
      error: 'In-app signed updates require the desktop application.',
    };
  }
  return invoke<UpdateCheckResult>('check_for_app_update', { manual });
}

export async function downloadAppUpdate(): Promise<UpdateCheckResult> {
  return invoke<UpdateCheckResult>('download_app_update');
}

export async function installDownloadedUpdate(forceStopActiveRuns = false): Promise<void> {
  return invoke<void>('install_downloaded_update', { forceStopActiveRuns });
}

export async function dismissUpdateVersion(version: string): Promise<AppSettings> {
  if (isTauri()) {
    return invoke<AppSettings>('dismiss_update_version', { version });
  }
  const cur = readWebSettings();
  return updateAppSettings({
    updates: { ...cur.updates, dismissed_version: version },
  });
}

export async function openExternalUrl(url: string): Promise<void> {
  if (isTauri()) {
    try {
      await invoke<void>('open_external_url', { url });
      return;
    } catch {
      // Fallback below if URL isn't in Tauri's external domain allowlist
    }
  }
  if (typeof window !== 'undefined') {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

export async function openSearchUrl(url: string): Promise<void> {
  if (isTauri()) {
    await invoke<void>('open_search_url', { url });
    return;
  }
  if (typeof window !== 'undefined') {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

export async function openMediaUrl(url: string): Promise<void> {
  if (isTauri()) {
    await invoke<void>('open_media_url', { url });
    return;
  }
  if (typeof window !== 'undefined') {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

/**
 * Formats release timestamps from ISO-8601 or Rust `time::OffsetDateTime::to_string()`
 * (e.g. "2026-12-26 17:45:00.0 +00:00:00"). Returns null when unparseable.
 */
export function formatReleaseDate(raw?: string | null): string | null {
  if (!raw || typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;

  let normalized = trimmed;
  // Convert Rust time crate display format "YYYY-MM-DD HH:MM:SS(.f) +HH:MM(:SS)"
  const rustMatch = trimmed.match(
    /^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})(?:\.\d+)?\s+([+-]\d{2}:\d{2})(?::\d{2})?$/,
  );
  if (rustMatch) {
    normalized = `${rustMatch[1]}T${rustMatch[2]}${rustMatch[3]}`;
  } else if (/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}/.test(trimmed)) {
    normalized = trimmed.replace(' ', 'T');
  }

  const parsed = new Date(normalized);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}
