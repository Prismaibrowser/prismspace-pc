/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useEffect, useMemo, useState } from 'react';
import Image from 'next/image';
import { motion, AnimatePresence } from 'motion/react';
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Check,
  Eye,
  EyeOff,
  Loader2,
  Monitor,
  Moon,
  Sun,
  Trash2,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { AppleSwitch } from '@/components/unlumen-ui/apple-switch';
import { ClockStyle, clockStyleClasses } from '@/components/Clock';
import { getProviderIcon } from '@/components/ByokModal';
import {
  BYOK_PROVIDERS,
  getConfiguredProvidersSnapshot,
  getDesktopKeyringState,
  removeProviderApiKeyAsync,
  saveProviderApiKeyAsync,
  syncDesktopProviderStatuses,
  verifyApiKey,
  type KeyVerificationResult,
} from '@/lib/byok-storage';
import {
  AVAILABLE_ACCENT_COLORS,
  applyAppearancePreferences,
  completeOnboarding,
  getStartupState,
  openExternalUrl,
  setStartupEnabled,
  updateAppSettings,
  type AppSettings,
  type ThemeMode,
} from '@/lib/desktop-settings';
import { db } from '@/lib/db';
import { OllamaSettingsPanel, VoiceSettingsPanel } from '@/components/LocalAiPanels';
import { cn } from '@/lib/utils';

interface OnboardingWizardProps {
  initialSettings: AppSettings;
  onFinished: (settings: AppSettings) => void;
}

const WALLPAPER_OPTIONS = [
  { name: 'Default', path: '/bg.png' },
  { name: 'Ridge', path: '/images/Wallpapers/1 (1).jpg' },
  { name: 'Dusk', path: '/images/Wallpapers/1 (2).jpg' },
  { name: 'Depth', path: '/images/Wallpapers/1 (3).jpg' },
];

const CLOCK_STYLE_PREVIEW_OPTIONS: { name: string; value: ClockStyle }[] = [
  { name: 'Sans', value: 'default' },
  { name: 'Minimal', value: 'minimal' },
  { name: 'Serif', value: 'serif' },
  { name: 'Script', value: 'handwritten' },
  { name: 'Mono', value: 'bitcount' },
];

const STEPS = [
  { id: 'overview', index: '01', label: 'Overview' },
  { id: 'appearance', index: '02', label: 'Appearance' },
  { id: 'providers', index: '03', label: 'Cloud Keys' },
  { id: 'local', index: '04', label: 'Local AI & Voice' },
  { id: 'system', index: '05', label: 'System' },
  { id: 'review', index: '06', label: 'Review' },
] as const;

export function OnboardingWizard({ initialSettings, onFinished }: OnboardingWizardProps) {
  const [step, setStep] = useState<number>(
    Math.max(0, Math.min(STEPS.length - 1, initialSettings.onboarding.current_step || 0)),
  );
  const [settings, setSettings] = useState<AppSettings>(initialSettings);
  const [localTab, setLocalTab] = useState<'ollama' | 'voice'>('ollama');

  // Appearance (persisted immediately)
  const [theme, setTheme] = useState<ThemeMode>(initialSettings.appearance.theme);
  const [accentColor, setAccentColor] = useState<string>(
    initialSettings.appearance.accent_color || '#00df81',
  );
  const [clockFormat, setClockFormat] = useState<'12' | '24'>(() =>
    typeof window !== 'undefined'
      ? ((localStorage.getItem('clockFormat') || '24') as '12' | '24')
      : '24',
  );
  const [clockStyle, setClockStyle] = useState<ClockStyle>(() =>
    typeof window !== 'undefined'
      ? ((localStorage.getItem('clockStyle') || 'default') as ClockStyle)
      : 'default',
  );
  const [selectedBg, setSelectedBg] = useState<string>(() =>
    typeof window !== 'undefined'
      ? localStorage.getItem('selectedBackground') || '/bg.png'
      : '/bg.png',
  );
  const [wallpaperOpacity, setWallpaperOpacity] = useState<number>(() =>
    typeof window !== 'undefined' && localStorage.getItem('wallpaper_opacity') !== null
      ? Math.max(0, Math.min(100, Number(localStorage.getItem('wallpaper_opacity'))))
      : 100,
  );
  const [showGreetings, setShowGreetings] = useState<boolean>(() =>
    typeof window !== 'undefined' ? localStorage.getItem('showGreetings') !== 'false' : true,
  );

  // Cloud Providers
  const [selectedProviderId, setSelectedProviderId] = useState<string>(BYOK_PROVIDERS[0].id);
  const [configuredMasked, setConfiguredMasked] = useState<Record<string, string>>({});
  const [keyInputs, setKeyInputs] = useState<Record<string, string>>({});
  const [visibleKeys, setVisibleKeys] = useState<Record<string, boolean>>({});
  const [savingProvider, setSavingProvider] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<
    Record<string, { loading: boolean; result?: KeyVerificationResult }>
  >({});
  const [keyringWarning, setKeyringWarning] = useState<string | null>(null);

  // System Behavior
  const [autoCheckUpdates, setAutoCheckUpdates] = useState<boolean>(
    initialSettings.updates.auto_check,
  );
  const [startupEnabled, setStartupEnabledState] = useState<boolean>(
    initialSettings.startup.enabled,
  );
  const [startupSupported, setStartupSupported] = useState<boolean>(true);
  const [startupBusy, setStartupBusy] = useState<boolean>(false);
  const [startupError, setStartupError] = useState<string | null>(null);
  const [finishing, setFinishing] = useState<boolean>(false);

  const refreshProviderStatuses = async () => {
    await syncDesktopProviderStatuses();
    setConfiguredMasked(getConfiguredProvidersSnapshot());
    const kr = getDesktopKeyringState();
    setKeyringWarning(!kr.available ? kr.error : null);
  };

  useEffect(() => {
    void refreshProviderStatuses();
    void getStartupState().then((st) => {
      setStartupEnabledState(st.enabled);
      setStartupSupported(st.supported);
      if (st.error) setStartupError(st.error);
    });
  }, []);

  const persistStep = async (nextStep: number) => {
    const clamped = Math.max(0, Math.min(STEPS.length - 1, nextStep));
    setStep(clamped);
    try {
      const updated = await updateAppSettings({
        onboarding: {
          ...settings.onboarding,
          current_step: clamped,
        },
      });
      setSettings(updated);
    } catch {
      // keep navigation uninterrupted
    }
  };

  const handleAppearanceUpdate = async (nextTheme: ThemeMode, nextAccent: string) => {
    setTheme(nextTheme);
    setAccentColor(nextAccent);
    const appearance = { theme: nextTheme, accent_color: nextAccent };
    applyAppearancePreferences(appearance);
    try {
      const updated = await updateAppSettings({ appearance });
      setSettings(updated);
    } catch {
      // ignore transient storage error
    }
  };

  const handleWallpaperSelect = async (bgPath: string) => {
    setSelectedBg(bgPath);
    localStorage.setItem('selectedBackground', bgPath);
    await db.settings.put({
      key: 'selected_background',
      value: JSON.stringify({
        source: 'static',
        mediaType: 'image',
        path: bgPath,
      }),
    });
    window.dispatchEvent(new CustomEvent('prism:background-change'));
  };

  const handleSkipSetup = async () => {
    setFinishing(true);
    try {
      const finalSettings = await completeOnboarding(true);
      onFinished(finalSettings);
    } finally {
      setFinishing(false);
    }
  };

  const handleFinish = async () => {
    setFinishing(true);
    try {
      const finalSettings = await completeOnboarding(false);
      onFinished(finalSettings);
    } finally {
      setFinishing(false);
    }
  };

  const activeProvider = useMemo(
    () => BYOK_PROVIDERS.find((p) => p.id === selectedProviderId) || BYOK_PROVIDERS[0],
    [selectedProviderId],
  );

  const configuredProviderNames = useMemo(
    () => BYOK_PROVIDERS.filter((p) => Boolean(configuredMasked[p.id])).map((p) => p.name),
    [configuredMasked],
  );

  const handleSaveProviderKey = async (providerId: string) => {
    const raw = (keyInputs[providerId] || '').trim();
    if (!raw) {
      toast.error('Enter an API key first.');
      return;
    }
    setSavingProvider(providerId);
    try {
      await saveProviderApiKeyAsync(providerId, raw);
      setKeyInputs((prev) => {
        const next = { ...prev };
        delete next[providerId];
        return next;
      });
      await refreshProviderStatuses();
      toast.success(`${activeProvider.name} key stored`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to save API key');
    } finally {
      setSavingProvider(null);
    }
  };

  const handleRemoveProviderKey = async (providerId: string) => {
    setSavingProvider(providerId);
    try {
      await removeProviderApiKeyAsync(providerId);
      setTestResults((prev) => {
        const next = { ...prev };
        delete next[providerId];
        return next;
      });
      await refreshProviderStatuses();
      toast.success(`${activeProvider.name} key removed`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to remove API key');
    } finally {
      setSavingProvider(null);
    }
  };

  const handleTestProviderKey = async (providerId: string) => {
    const entered = (keyInputs[providerId] || '').trim();
    if (!entered && !configuredMasked[providerId]) {
      toast.error('Enter or save an API key before testing.');
      return;
    }
    setTestResults((prev) => ({ ...prev, [providerId]: { loading: true } }));
    try {
      const result = await verifyApiKey(providerId, entered || undefined);
      setTestResults((prev) => ({ ...prev, [providerId]: { loading: false, result } }));
      if (result.valid) {
        toast.success(result.message || 'Connection verified');
      } else {
        toast.error(result.error || 'Verification failed');
      }
    } catch (err) {
      setTestResults((prev) => ({
        ...prev,
        [providerId]: {
          loading: false,
          result: {
            valid: false,
            provider: providerId,
            error: err instanceof Error ? err.message : 'Verification failed',
          },
        },
      }));
    }
  };

  const handleAutoUpdateToggle = async (checked: boolean) => {
    setAutoCheckUpdates(checked);
    try {
      const updated = await updateAppSettings({
        updates: {
          ...settings.updates,
          auto_check: checked,
        },
      });
      setSettings(updated);
    } catch {
      toast.error('Could not save update preference');
    }
  };

  const handleStartupToggle = async (checked: boolean) => {
    setStartupBusy(true);
    setStartupError(null);
    try {
      const res = await setStartupEnabled(checked);
      setStartupEnabledState(res.enabled);
      setStartupSupported(res.supported);
      if (res.error) setStartupError(res.error);
      const updated = await updateAppSettings({ startup: { enabled: res.enabled } });
      setSettings(updated);
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Startup registration failed';
      setStartupError(message);
      toast.error(message);
      const actual = await getStartupState();
      setStartupEnabledState(actual.enabled);
    } finally {
      setStartupBusy(false);
    }
  };

  const stepStatusNote = (id: (typeof STEPS)[number]['id']) => {
    switch (id) {
      case 'overview':
        return 'Workspace ready';
      case 'appearance':
        return `${theme[0].toUpperCase()}${theme.slice(1)} · ${clockFormat}h`;
      case 'providers':
        return configuredProviderNames.length > 0
          ? `${configuredProviderNames.length} configured`
          : 'Optional';
      case 'local':
        if (settings.ollama.enabled && settings.voice.enabled) return 'Ollama + Voice';
        if (settings.ollama.enabled) return 'Ollama enabled';
        if (settings.voice.enabled) return 'Voice enabled';
        return 'Optional';
      case 'system':
        return autoCheckUpdates ? 'Updates on' : 'Updates manual';
      case 'review':
        return 'Confirm & launch';
    }
  };

  return (
    <motion.div
      data-translucent="true"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.16 }}
      className="fixed inset-0 z-[1200] flex items-center justify-center bg-[#04060a]/85 p-3 backdrop-blur-md sm:p-6"
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label="PrismSpace First-Run Setup"
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
        className="flex h-[min(88vh,680px)] w-full max-w-[980px] flex-col overflow-hidden rounded-xl border border-white/[0.1] bg-[#0a0d13] text-slate-100 shadow-[0_24px_80px_rgba(0,0,0,0.75)] md:flex-row"
      >
        {/* ── Left Workstation Navigation Rail ──────────────────────────── */}
        <aside className="flex shrink-0 flex-col justify-between border-b border-white/[0.08] bg-[#07090e] md:w-[244px] md:border-b-0 md:border-r">
          <div className="p-4 md:p-5">
            <div className="flex items-center justify-between gap-2 md:mb-6">
              <div className="flex items-center gap-2.5">
                <Image
                  src="/Logo/new_logo.png"
                  alt="PrismSpace"
                  width={22}
                  height={22}
                  priority
                  className="size-[22px] object-contain"
                />
                <span className="text-[13px] font-semibold tracking-[-0.015em] text-white">
                  PrismSpace
                </span>
              </div>
              <span className="rounded border border-white/[0.1] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] font-medium text-slate-400">
                FIRST RUN
              </span>
            </div>

            {/* Responsive compact stepper on mobile, vertical rail on desktop */}
            <nav
              aria-label="Setup steps"
              className="mt-3 flex gap-1 overflow-x-auto pb-1 md:mt-0 md:flex-col md:gap-0.5 md:overflow-visible md:pb-0"
            >
              {STEPS.map((item, idx) => {
                const isActive = step === idx;
                const isDone = idx < step;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-current={isActive ? 'step' : undefined}
                    onClick={() => void persistStep(idx)}
                    className={cn(
                      'group relative flex shrink-0 items-center justify-between gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer',
                      isActive
                        ? 'bg-white/[0.07] text-white'
                        : 'text-slate-400 hover:bg-white/[0.03] hover:text-slate-200',
                    )}
                  >
                    {isActive && (
                      <span
                        aria-hidden="true"
                        className="absolute inset-y-1.5 left-0 hidden w-[2px] rounded-full bg-[#00df81] md:block"
                      />
                    )}
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span
                        className={cn(
                          'flex size-5 shrink-0 items-center justify-center rounded font-mono text-[10px] font-semibold transition-colors',
                          isActive
                            ? 'bg-[#00df81]/15 text-[#00df81]'
                            : isDone
                            ? 'bg-white/[0.08] text-slate-200'
                            : 'bg-white/[0.03] text-slate-500',
                        )}
                      >
                        {isDone ? <Check className="size-3 text-[#00df81]" /> : item.index}
                      </span>
                      <div className="min-w-0">
                        <div className="truncate text-[12.5px] font-medium leading-tight">
                          {item.label}
                        </div>
                        <div className="hidden truncate text-[10.5px] text-slate-500 md:block">
                          {stepStatusNote(item.id)}
                        </div>
                      </div>
                    </div>
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="hidden border-t border-white/[0.07] px-5 py-3.5 md:block">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[10.5px] text-slate-500">
                OS Keyring · SQLite
              </span>
              {step < STEPS.length - 1 && (
                <button
                  type="button"
                  disabled={finishing}
                  onClick={handleSkipSetup}
                  className="text-[11.5px] font-medium text-slate-400 transition-colors hover:text-white cursor-pointer disabled:opacity-50"
                >
                  Skip all
                </button>
              )}
            </div>
          </div>
        </aside>

        {/* ── Right Primary Content Stage ───────────────────────────────── */}
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="custom-scrollbar flex-1 overflow-y-auto px-5 py-6 sm:px-8 sm:py-7">
            <AnimatePresence mode="wait" initial={false}>
              {/* 01: OVERVIEW */}
              {step === 0 && (
                <motion.div
                  key="overview"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.15 }}
                  className="mx-auto flex h-full max-w-2xl flex-col justify-between gap-6"
                >
                  <div>
                    <p className="font-mono text-[11px] uppercase tracking-[0.08em] text-[#00df81]">
                      Workspace Initialization
                    </p>
                    <h1 className="mt-2 text-2xl font-semibold tracking-[-0.025em] text-white sm:text-[26px]">
                      Configure your local workspace
                    </h1>
                    <p className="mt-2 max-w-[58ch] text-[13.5px] leading-relaxed text-slate-400">
                      Set appearance defaults, connect any cloud or local model providers you want to use, and verify startup preferences. Every step is optional and stored locally on this machine.
                    </p>

                    {/* Architectural System Spec Sheet — no filler marketing cards */}
                    <div className="mt-7 divide-y divide-white/[0.07] border-y border-white/[0.08]">
                      {[
                        {
                          label: 'Execution Engine',
                          detail: 'Multi-agent LangGraph runtime & Obscura CDP browser',
                          badge: 'Local sidecar',
                        },
                        {
                          label: 'Credential Storage',
                          detail: 'Provider keys saved in Windows Credential Manager or Linux Secret Service',
                          badge: 'OS Keyring',
                        },
                        {
                          label: 'Offline Models & Speech',
                          detail: 'Ollama model discovery + turn-based sherpa-onnx speech pipeline',
                          badge: 'No API key',
                        },
                        {
                          label: 'State & Traces',
                          detail: 'Run history, checkpoints, and ORPO feedback persisted in local SQLite',
                          badge: 'Local disk',
                        },
                      ].map((row) => (
                        <div
                          key={row.label}
                          className="flex flex-col justify-between gap-1.5 py-3.5 sm:flex-row sm:items-center sm:gap-4"
                        >
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-slate-100">
                              {row.label}
                            </div>
                            <div className="text-[12px] text-slate-400">{row.detail}</div>
                          </div>
                          <span className="w-fit shrink-0 rounded border border-white/[0.08] bg-white/[0.03] px-2 py-0.5 font-mono text-[10.5px] text-slate-300">
                            {row.badge}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <p className="text-[11.5px] text-slate-500">
                    Takes about 1 minute · Preferences can be changed anytime in Settings.
                  </p>
                </motion.div>
              )}

              {/* 02: APPEARANCE */}
              {step === 1 && (
                <motion.div
                  key="appearance"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.15 }}
                  className="space-y-6"
                >
                  <div className="border-b border-white/[0.07] pb-4">
                    <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-white">
                      Appearance
                    </h2>
                    <p className="mt-1 text-[12.5px] text-slate-400">
                      Theme, accent, and dashboard clock apply immediately.
                    </p>
                  </div>

                  <div className="grid grid-cols-1 gap-7 lg:grid-cols-[1.15fr_0.85fr]">
                    <div className="divide-y divide-white/[0.07]">
                      {/* Theme */}
                      <div className="pb-4">
                        <div className="mb-2.5 flex items-center justify-between">
                          <span className="text-[12.5px] font-medium text-slate-200">Theme</span>
                          <span className="font-mono text-[11px] text-slate-500 capitalize">
                            {theme}
                          </span>
                        </div>
                        <div className="grid grid-cols-3 gap-1.5 rounded-lg border border-white/[0.08] bg-[#07090e] p-1">
                          {(
                            [
                              { id: 'system', label: 'System', icon: Monitor },
                              { id: 'dark', label: 'Dark', icon: Moon },
                              { id: 'light', label: 'Light', icon: Sun },
                            ] as const
                          ).map((opt) => {
                            const Icon = opt.icon;
                            const active = theme === opt.id;
                            return (
                              <button
                                key={opt.id}
                                type="button"
                                onClick={() => void handleAppearanceUpdate(opt.id, accentColor)}
                                className={cn(
                                  'flex items-center justify-center gap-1.5 rounded-md py-1.5 text-[12px] font-medium transition-colors cursor-pointer',
                                  active
                                    ? 'bg-white/[0.12] text-white'
                                    : 'text-slate-400 hover:text-slate-200',
                                )}
                              >
                                <Icon className="size-3.5" />
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>

                        <div className="mt-4 flex items-center justify-between gap-3">
                          <span className="text-[12.5px] font-medium text-slate-200">Accent</span>
                          <div className="flex items-center gap-2">
                            {AVAILABLE_ACCENT_COLORS.map((preset) => {
                              const active = accentColor.toLowerCase() === preset.value.toLowerCase();
                              return (
                                <button
                                  key={preset.value}
                                  type="button"
                                  onClick={() => void handleAppearanceUpdate(theme, preset.value)}
                                  title={preset.name}
                                  aria-label={`Accent ${preset.name}`}
                                  className={cn(
                                    'relative size-5 rounded-full border transition-all cursor-pointer',
                                    active
                                      ? 'border-white ring-2 ring-white/25 ring-offset-2 ring-offset-[#0a0d13]'
                                      : 'border-white/20 opacity-80 hover:opacity-100',
                                  )}
                                  style={{ backgroundColor: preset.value }}
                                />
                              );
                            })}
                          </div>
                        </div>
                      </div>

                      {/* Clock & Greeting */}
                      <div className="space-y-3 py-4">
                        <div className="flex items-center justify-between gap-3">
                          <span className="text-[12.5px] font-medium text-slate-200">Clock format</span>
                          <div className="inline-flex rounded-md border border-white/[0.08] bg-[#07090e] p-0.5">
                            {(['12', '24'] as const).map((fmt) => (
                              <button
                                key={fmt}
                                type="button"
                                onClick={() => {
                                  setClockFormat(fmt);
                                  localStorage.setItem('clockFormat', fmt);
                                  window.dispatchEvent(new CustomEvent('prism:clock-settings'));
                                }}
                                className={cn(
                                  'rounded px-2.5 py-1 font-mono text-[11px] font-medium transition-colors cursor-pointer',
                                  clockFormat === fmt
                                    ? 'bg-white/[0.12] text-white'
                                    : 'text-slate-400 hover:text-slate-200',
                                )}
                              >
                                {fmt}h
                              </button>
                            ))}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-[12.5px] font-medium text-slate-200">Typeface</span>
                          <div className="flex flex-wrap gap-1">
                            {CLOCK_STYLE_PREVIEW_OPTIONS.map((opt) => (
                              <button
                                key={opt.value}
                                type="button"
                                onClick={() => {
                                  setClockStyle(opt.value);
                                  localStorage.setItem('clockStyle', opt.value);
                                  window.dispatchEvent(new CustomEvent('prism:clock-settings'));
                                }}
                                className={cn(
                                  'rounded-md border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer',
                                  clockStyle === opt.value
                                    ? 'border-[#00df81]/60 bg-[#00df81]/10 text-white'
                                    : 'border-white/[0.08] bg-transparent text-slate-400 hover:text-white',
                                )}
                              >
                                {opt.name}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div className="flex items-center justify-between gap-3 pt-1">
                          <div>
                            <div className="text-[12.5px] font-medium text-slate-200">Greeting header</div>
                            <div className="text-[11px] text-slate-500">Shown above dashboard clock</div>
                          </div>
                          <AppleSwitch
                            checked={showGreetings}
                            onCheckedChange={(checked) => {
                              setShowGreetings(checked);
                              localStorage.setItem('showGreetings', checked.toString());
                              window.dispatchEvent(new CustomEvent('prism:greeting-settings'));
                            }}
                            size="sm"
                            aria-label="Greeting header"
                          />
                        </div>
                      </div>

                      {/* Wallpaper */}
                      <div className="space-y-2.5 pt-4">
                        <div className="flex items-center justify-between text-[12.5px]">
                          <span className="font-medium text-slate-200">Background</span>
                          <span className="font-mono text-[11px] text-slate-400">
                            {wallpaperOpacity}% opacity
                          </span>
                        </div>
                        <div className="grid grid-cols-4 gap-2">
                          {WALLPAPER_OPTIONS.map((bg) => (
                            <button
                              key={bg.path}
                              type="button"
                              onClick={() => void handleWallpaperSelect(bg.path)}
                              title={bg.name}
                              className={cn(
                                'relative aspect-video overflow-hidden rounded-md border transition-colors cursor-pointer',
                                selectedBg === bg.path
                                  ? 'border-[#00df81] ring-1 ring-[#00df81]/35'
                                  : 'border-white/[0.08] opacity-75 hover:opacity-100',
                              )}
                            >
                              <Image
                                src={bg.path}
                                alt={bg.name}
                                width={140}
                                height={80}
                                className="h-full w-full object-cover"
                              />
                            </button>
                          ))}
                        </div>
                        <input
                          type="range"
                          min={20}
                          max={100}
                          step={5}
                          value={wallpaperOpacity}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setWallpaperOpacity(val);
                            localStorage.setItem('wallpaper_opacity', val.toString());
                            window.dispatchEvent(new CustomEvent('prism:background-change'));
                          }}
                          className="w-full accent-[#00df81]"
                          aria-label="Wallpaper opacity"
                        />
                      </div>
                    </div>

                    {/* Browser-Window Context Preview */}
                    <div className="flex flex-col">
                      <div className="mb-2 font-mono text-[10.5px] uppercase tracking-[0.06em] text-slate-500">
                        Preview
                      </div>
                      <div
                        className={cn(
                          'relative flex min-h-[260px] flex-1 flex-col overflow-hidden rounded-lg border transition-colors',
                          theme === 'light'
                            ? 'border-slate-300 bg-[#f1f5f9] text-slate-900'
                            : 'border-white/[0.09] bg-[#07090e] text-white',
                        )}
                      >
                        {/* Minimal Desktop Window Chrome */}
                        <div
                          className={cn(
                            'relative z-10 flex items-center gap-1.5 border-b px-3 py-2',
                            theme === 'light'
                              ? 'border-slate-200 bg-white/80'
                              : 'border-white/[0.07] bg-black/60',
                          )}
                        >
                          <span className="size-2 rounded-full bg-white/20" />
                          <span className="size-2 rounded-full bg-white/20" />
                          <span className="size-2 rounded-full bg-white/20" />
                          <span className="ml-2 font-mono text-[10px] opacity-50">prismspace</span>
                        </div>

                        <div className="relative flex flex-1 items-center justify-center p-5 text-center">
                          <Image
                            src={selectedBg}
                            alt="Wallpaper preview"
                            fill
                            className="object-cover transition-opacity"
                            style={{ opacity: wallpaperOpacity / 100 }}
                          />
                          <div
                            className={cn(
                              'relative z-10 rounded-lg border px-5 py-4 backdrop-blur-md',
                              theme === 'light'
                                ? 'border-slate-300/70 bg-white/80 text-slate-900'
                                : 'border-white/10 bg-black/60 text-white',
                            )}
                          >
                            {showGreetings && (
                              <div
                                className="mb-1 text-[11px] font-medium"
                                style={{ color: accentColor }}
                              >
                                Good afternoon
                              </div>
                            )}
                            <div
                              className={cn(
                                'text-3xl tabular-nums leading-none',
                                clockStyleClasses[clockStyle] || clockStyleClasses.default,
                              )}
                            >
                              {clockFormat === '12' ? '2:24' : '14:24'}
                            </div>
                            <div className="mt-3 flex justify-center">
                              <span
                                className="rounded-md px-2.5 py-1 text-[10.5px] font-semibold"
                                style={{
                                  backgroundColor: accentColor,
                                  color:
                                    accentColor.toLowerCase() === '#ffffff' ? '#090c12' : '#06190e',
                                }}
                              >
                                Open Swarm
                              </span>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                </motion.div>
              )}

              {/* 03: CLOUD PROVIDERS */}
              {step === 2 && (
                <motion.div
                  key="providers"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.15 }}
                  className="space-y-5"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-white/[0.07] pb-4">
                    <div>
                      <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-white">
                        Cloud Providers
                      </h2>
                      <p className="mt-1 text-[12.5px] text-slate-400">
                        Add keys for providers you already use, or skip and configure anytime in Settings.
                      </p>
                    </div>
                    <span className="font-mono text-[11px] text-slate-400">
                      {configuredProviderNames.length} of {BYOK_PROVIDERS.length} active
                    </span>
                  </div>

                  {keyringWarning && (
                    <div className="rounded-lg border border-amber-400/25 bg-amber-500/10 px-3 py-2 text-[12px] text-amber-200">
                      {keyringWarning}
                    </div>
                  )}

                  <div className="grid grid-cols-1 overflow-hidden rounded-lg border border-white/[0.08] md:grid-cols-[200px_1fr]">
                    {/* Left Provider Master List */}
                    <div className="flex flex-row gap-1 overflow-x-auto border-b border-white/[0.07] bg-[#07090e] p-2 md:flex-col md:border-b-0 md:border-r">
                      {BYOK_PROVIDERS.map((prov) => {
                        const active = prov.id === activeProvider.id;
                        const isSet = Boolean(configuredMasked[prov.id]);
                        return (
                          <button
                            key={prov.id}
                            type="button"
                            onClick={() => setSelectedProviderId(prov.id)}
                            className={cn(
                              'flex shrink-0 items-center justify-between gap-2 rounded-md px-2.5 py-2 text-left text-[12px] transition-colors cursor-pointer',
                              active
                                ? 'bg-white/[0.09] text-white'
                                : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-200',
                            )}
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              {getProviderIcon(prov.id)}
                              <span className="truncate font-medium">{prov.name}</span>
                            </div>
                            <span
                              aria-label={isSet ? 'Configured' : 'Not configured'}
                              className={cn(
                                'size-1.5 shrink-0 rounded-full',
                                isSet ? 'bg-[#00df81]' : 'bg-white/15',
                              )}
                            />
                          </button>
                        );
                      })}
                    </div>

                    {/* Right Detail Surface */}
                    <div className="space-y-4 bg-[#0a0d13] p-5">
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-start gap-2.5">
                          <div className="mt-0.5 flex size-8 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.03]">
                            {getProviderIcon(activeProvider.id)}
                          </div>
                          <div>
                            <div className="flex items-center gap-2">
                              <h3 className="text-[14px] font-semibold text-white">
                                {activeProvider.name}
                              </h3>
                              <span
                                className={cn(
                                  'font-mono text-[10.5px]',
                                  configuredMasked[activeProvider.id]
                                    ? 'text-[#00df81]'
                                    : 'text-slate-500',
                                )}
                              >
                                {configuredMasked[activeProvider.id]
                                  ? `Saved (${configuredMasked[activeProvider.id]})`
                                  : 'Not saved'}
                              </span>
                            </div>
                            <p className="mt-0.5 text-[12px] text-slate-400">
                              {activeProvider.description}
                            </p>
                          </div>
                        </div>

                        <button
                          type="button"
                          onClick={() => void openExternalUrl(activeProvider.docUrl)}
                          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-white/[0.08] px-2.5 py-1 text-[11.5px] font-medium text-slate-300 transition-colors hover:border-white/20 hover:text-white cursor-pointer"
                        >
                          Key Console
                          <ArrowUpRight className="size-3" />
                        </button>
                      </div>

                      <div className="space-y-2">
                        <label
                          htmlFor={`provider-key-${activeProvider.id}`}
                          className="block font-mono text-[11px] text-slate-400"
                        >
                          {activeProvider.envKey}
                        </label>
                        <div className="relative flex items-center">
                          <input
                            id={`provider-key-${activeProvider.id}`}
                            type={visibleKeys[activeProvider.id] ? 'text' : 'password'}
                            value={keyInputs[activeProvider.id] || ''}
                            onChange={(e) =>
                              setKeyInputs((prev) => ({
                                ...prev,
                                [activeProvider.id]: e.target.value,
                              }))
                            }
                            placeholder={
                              configuredMasked[activeProvider.id]
                                ? 'Enter new key to replace saved credential'
                                : activeProvider.placeholder
                            }
                            className="h-9 w-full rounded-md border border-white/[0.12] bg-[#07090e] px-3 pr-9 font-mono text-[12px] text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none"
                          />
                          <button
                            type="button"
                            onClick={() =>
                              setVisibleKeys((prev) => ({
                                ...prev,
                                [activeProvider.id]: !prev[activeProvider.id],
                              }))
                            }
                            aria-label={
                              visibleKeys[activeProvider.id] ? 'Hide API key' : 'Show API key'
                            }
                            className="absolute right-2.5 text-slate-500 hover:text-slate-200 cursor-pointer"
                          >
                            {visibleKeys[activeProvider.id] ? (
                              <EyeOff className="size-3.5" />
                            ) : (
                              <Eye className="size-3.5" />
                            )}
                          </button>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                        <span className="font-mono text-[10.5px] text-slate-500">
                          Encrypted at rest via OS credential store
                        </span>
                        <div className="flex items-center gap-2">
                          {configuredMasked[activeProvider.id] && (
                            <button
                              type="button"
                              disabled={savingProvider === activeProvider.id}
                              onClick={() => void handleRemoveProviderKey(activeProvider.id)}
                              className="inline-flex h-8 items-center gap-1 rounded-md border border-rose-500/25 px-2.5 text-[12px] text-rose-300 hover:bg-rose-500/10 cursor-pointer disabled:opacity-50"
                            >
                              <Trash2 className="size-3" />
                              Remove
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={testResults[activeProvider.id]?.loading}
                            onClick={() => void handleTestProviderKey(activeProvider.id)}
                            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-white/[0.12] bg-white/[0.03] px-3 text-[12px] font-medium text-slate-200 hover:bg-white/[0.07] cursor-pointer disabled:opacity-50"
                          >
                            {testResults[activeProvider.id]?.loading && (
                              <Loader2 className="size-3 animate-spin" />
                            )}
                            Verify
                          </button>
                          <button
                            type="button"
                            disabled={savingProvider === activeProvider.id}
                            onClick={() => void handleSaveProviderKey(activeProvider.id)}
                            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[#00df81] px-3.5 text-[12px] font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                          >
                            {configuredMasked[activeProvider.id] ? 'Replace' : 'Save'}
                          </button>
                        </div>
                      </div>

                      {testResults[activeProvider.id]?.result && (
                        <div
                          className={cn(
                            'rounded-md border px-3 py-2 text-[12px]',
                            testResults[activeProvider.id]?.result?.valid
                              ? 'border-[#00df81]/30 bg-[#00df81]/10 text-[#00df81]'
                              : 'border-rose-500/30 bg-rose-500/10 text-rose-300',
                          )}
                        >
                          {testResults[activeProvider.id]?.result?.valid
                            ? testResults[activeProvider.id]?.result?.message
                            : testResults[activeProvider.id]?.result?.error}
                        </div>
                      )}
                    </div>
                  </div>
                </motion.div>
              )}

              {/* 04: LOCAL AI & VOICE */}
              {step === 3 && (
                <motion.div
                  key="local"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.15 }}
                  className="space-y-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] pb-4">
                    <div>
                      <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-white">
                        Local AI &amp; Voice
                      </h2>
                      <p className="mt-1 text-[12.5px] text-slate-400">
                        Optional — connect local Ollama models or turn-based sherpa-onnx speech.
                      </p>
                    </div>
                    <div className="inline-flex rounded-md border border-white/[0.08] bg-[#07090e] p-0.5">
                      {(
                        [
                          { id: 'ollama', label: 'Ollama Models' },
                          { id: 'voice', label: 'Voice Pipeline' },
                        ] as const
                      ).map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => setLocalTab(t.id)}
                          className={cn(
                            'rounded px-3 py-1 text-[12px] font-medium transition-colors cursor-pointer',
                            localTab === t.id
                              ? 'bg-white/[0.12] text-white'
                              : 'text-slate-400 hover:text-slate-200',
                          )}
                        >
                          {t.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {localTab === 'ollama' ? (
                    <OllamaSettingsPanel
                      settings={settings}
                      onSettingsUpdated={setSettings}
                      compact
                    />
                  ) : (
                    <VoiceSettingsPanel
                      settings={settings}
                      onSettingsUpdated={setSettings}
                      compact
                    />
                  )}
                </motion.div>
              )}

              {/* 05: SYSTEM BEHAVIOR */}
              {step === 4 && (
                <motion.div
                  key="system"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.15 }}
                  className="mx-auto max-w-2xl space-y-5"
                >
                  <div className="border-b border-white/[0.07] pb-4">
                    <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-white">
                      System Behavior
                    </h2>
                    <p className="mt-1 text-[12.5px] text-slate-400">
                      Choose how PrismSpace checks for signed releases and starts on login.
                    </p>
                  </div>

                  <div className="divide-y divide-white/[0.07] border-y border-white/[0.08]">
                    <div className="flex items-start justify-between gap-6 py-4">
                      <div>
                        <div className="text-[13.5px] font-medium text-white">
                          Automatically check for updates
                        </div>
                        <p className="mt-1 max-w-[54ch] text-[12px] leading-relaxed text-slate-400">
                          Periodically checks GitHub Releases for newer signed builds and prompts before installing.
                        </p>
                      </div>
                      <AppleSwitch
                        checked={autoCheckUpdates}
                        onCheckedChange={(checked) => void handleAutoUpdateToggle(checked)}
                        size="sm"
                        aria-label="Automatically check for updates"
                      />
                    </div>

                    <div className="flex items-start justify-between gap-6 py-4">
                      <div>
                        <div className="text-[13.5px] font-medium text-white">
                          Run PrismSpace in the background (System Tray)
                        </div>
                        <p className="mt-1 max-w-[54ch] text-[12px] leading-relaxed text-slate-400">
                          Keeps PrismSpace in the system tray when the window is closed so wake-word activation (“Prism”) and shortcuts stay available. Fully quitting from the tray stops everything.
                        </p>
                      </div>
                      <AppleSwitch
                        checked={Boolean(settings.background?.run_in_background)}
                        onCheckedChange={async (checked) => {
                          try {
                            const updated = await updateAppSettings({
                              background: { run_in_background: checked },
                            });
                            setSettings(updated);
                          } catch {
                            toast.error('Could not save background preference');
                          }
                        }}
                        size="sm"
                        aria-label="Run PrismSpace in background"
                      />
                    </div>

                    <div className="py-4">
                      <div className="flex items-start justify-between gap-6">
                        <div>
                          <div className="text-[13.5px] font-medium text-white">
                            Start PrismSpace when my computer starts
                          </div>
                          <p className="mt-1 max-w-[54ch] text-[12px] leading-relaxed text-slate-400">
                            Registers a native desktop login item (without background daemons when closed).
                          </p>
                        </div>
                        <AppleSwitch
                          checked={startupEnabled}
                          disabled={startupBusy || !startupSupported}
                          onCheckedChange={(checked) => void handleStartupToggle(checked)}
                          size="sm"
                          aria-label="Start PrismSpace when my computer starts"
                        />
                      </div>
                      {startupError && (
                        <p className="mt-3 rounded-md border border-amber-500/25 bg-amber-500/10 px-3 py-2 text-[12px] text-amber-200">
                          {startupError}
                        </p>
                      )}
                    </div>
                  </div>
                </motion.div>
              )}

              {/* 06: REVIEW */}
              {step === 5 && (
                <motion.div
                  key="review"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.15 }}
                  className="mx-auto max-w-2xl space-y-5"
                >
                  <div className="border-b border-white/[0.07] pb-4">
                    <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-white">
                      Review Configuration
                    </h2>
                    <p className="mt-1 text-[12.5px] text-slate-400">
                      Your workspace is ready. Jump back to adjust any section, or launch PrismSpace now.
                    </p>
                  </div>

                  <div className="divide-y divide-white/[0.07] border-y border-white/[0.08] text-[12.5px]">
                    {[
                      {
                        label: 'Appearance',
                        value: (
                          <span className="inline-flex items-center gap-2 capitalize">
                            {theme} · {clockFormat}h
                            <span
                              className="inline-block size-2.5 rounded-full border border-white/25"
                              style={{ backgroundColor: accentColor }}
                            />
                          </span>
                        ),
                        editStep: 1,
                      },
                      {
                        label: 'Cloud Providers',
                        value:
                          configuredProviderNames.length > 0
                            ? configuredProviderNames.join(', ')
                            : 'Skipped (add in Settings)',
                        editStep: 2,
                      },
                      {
                        label: 'Local Ollama',
                        value: settings.ollama.enabled
                          ? `Enabled · ${settings.ollama.default_model || settings.ollama.base_url}`
                          : 'Disabled',
                        editStep: 3,
                      },
                      {
                        label: 'Local Voice',
                        value: settings.voice.enabled
                          ? `${settings.voice.voice} (${settings.voice.input_mode === 'push_to_talk' ? 'Push-to-Talk' : 'Toggle'})`
                          : 'Disabled',
                        editStep: 3,
                      },
                      {
                        label: 'Automatic Updates',
                        value: autoCheckUpdates ? 'Enabled' : 'Disabled',
                        editStep: 4,
                      },
                      {
                        label: 'Launch at Login',
                        value: startupEnabled ? 'Enabled' : 'Disabled',
                        editStep: 4,
                      },
                    ].map((row) => (
                      <div
                        key={row.label}
                        className="flex items-center justify-between gap-4 py-3"
                      >
                        <span className="text-slate-400">{row.label}</span>
                        <div className="flex items-center gap-3">
                          <span className="text-right font-medium text-white">{row.value}</span>
                          <button
                            type="button"
                            onClick={() => void persistStep(row.editStep)}
                            className="text-[11px] font-medium text-slate-500 transition-colors hover:text-[#00df81] cursor-pointer"
                          >
                            Edit
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          {/* Consistent Bottom Action Bar */}
          <footer className="flex items-center justify-between gap-3 border-t border-white/[0.08] bg-[#07090e] px-5 py-3.5 sm:px-8">
            <div className="flex items-center gap-2">
              {step > 0 ? (
                <button
                  type="button"
                  onClick={() => void persistStep(step - 1)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-white/[0.1] px-3 text-[12px] font-medium text-slate-300 transition-colors hover:bg-white/[0.05] hover:text-white cursor-pointer"
                >
                  <ArrowLeft className="size-3.5" />
                  Back
                </button>
              ) : (
                <button
                  type="button"
                  disabled={finishing}
                  onClick={handleSkipSetup}
                  className="inline-flex h-8 items-center rounded-md px-2 text-[12px] font-medium text-slate-400 transition-colors hover:text-white cursor-pointer md:hidden"
                >
                  Skip setup
                </button>
              )}
            </div>

            <div className="flex items-center gap-2">
              {step >= 1 && step <= 4 && (
                <button
                  type="button"
                  onClick={() => void persistStep(step + 1)}
                  className="inline-flex h-8 items-center rounded-md px-3 text-[12px] font-medium text-slate-400 transition-colors hover:text-white cursor-pointer"
                >
                  Skip step
                </button>
              )}

              {step < STEPS.length - 1 ? (
                <button
                  type="button"
                  onClick={() => void persistStep(step + 1)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[#00df81] px-4 text-[12px] font-semibold text-[#06190e] transition-opacity hover:opacity-90 cursor-pointer"
                >
                  {step === 0 ? 'Get Started' : 'Continue'}
                  <ArrowRight className="size-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  disabled={finishing}
                  onClick={handleFinish}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[#00df81] px-4 text-[12px] font-semibold text-[#06190e] transition-opacity hover:opacity-90 cursor-pointer disabled:opacity-50"
                >
                  {finishing ? 'Launching…' : 'Start PrismSpace'}
                  {!finishing && <ArrowRight className="size-3.5" />}
                </button>
              )}
            </div>
          </footer>
        </div>
      </motion.div>
    </motion.div>
  );
}
