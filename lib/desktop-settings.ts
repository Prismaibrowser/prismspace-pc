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

export interface ProvidersSettings {
  configured: string[];
}

export interface AppSettings {
  schema_version: number;
  onboarding: OnboardingSettings;
  appearance: AppearanceSettings;
  updates: UpdatesSettings;
  startup: StartupSettings;
  providers: ProvidersSettings;
}

export interface AppSettingsPatch {
  onboarding?: OnboardingSettings;
  appearance?: AppearanceSettings;
  updates?: UpdatesSettings;
  startup?: StartupSettings;
  providers?: ProvidersSettings;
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

function defaultSettings(): AppSettings {
  return {
    schema_version: 1,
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
    providers: {
      configured: [],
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
      onboarding: { ...base.onboarding, ...(parsed.onboarding || {}) },
      appearance: { ...base.appearance, ...(parsed.appearance || {}) },
      updates: { ...base.updates, ...(parsed.updates || {}) },
      startup: { ...base.startup, ...(parsed.startup || {}) },
      providers: { ...base.providers, ...(parsed.providers || {}) },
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
    const next = await invoke<AppSettings>('update_app_settings', { patch });
    applyAppearancePreferences(next.appearance);
    return next;
  }
  const current = readWebSettings();
  const next: AppSettings = {
    ...current,
    onboarding: patch.onboarding ? { ...current.onboarding, ...patch.onboarding } : current.onboarding,
    appearance: patch.appearance ? { ...current.appearance, ...patch.appearance } : current.appearance,
    updates: patch.updates ? { ...current.updates, ...patch.updates } : current.updates,
    startup: patch.startup ? { ...current.startup, ...patch.startup } : current.startup,
    providers: patch.providers ? { ...current.providers, ...patch.providers } : current.providers,
  };
  writeWebSettings(next);
  applyAppearancePreferences(next.appearance);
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
      current_step: 4,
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
