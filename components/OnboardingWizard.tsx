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
  Bot,
  Check,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Layers,
  Loader2,
  Monitor,
  Moon,
  Palette,
  Power,
  ShieldCheck,
  Sparkles,
  Sun,
  Trash2,
  Zap,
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
import { cn } from '@/lib/utils';

interface OnboardingWizardProps {
  initialSettings: AppSettings;
  onFinished: (settings: AppSettings) => void;
}

const WALLPAPER_OPTIONS = [
  { name: 'Default', path: '/bg.png' },
  { name: 'Wallpaper 1', path: '/images/Wallpapers/1 (1).jpg' },
  { name: 'Wallpaper 3', path: '/images/Wallpapers/1 (2).jpg' },
  { name: 'Wallpaper 5', path: '/images/Wallpapers/1 (3).jpg' },
];

const CLOCK_STYLE_PREVIEW_OPTIONS: { name: string; value: ClockStyle }[] = [
  { name: 'Default', value: 'default' },
  { name: 'Minimal', value: 'minimal' },
  { name: 'Serif', value: 'serif' },
  { name: 'Handwritten', value: 'handwritten' },
  { name: 'Bitcount', value: 'bitcount' },
];

const STEP_LABELS = ['Welcome', 'Personalize', 'AI Providers', 'Behavior', 'Finish'] as const;

export function OnboardingWizard({ initialSettings, onFinished }: OnboardingWizardProps) {
  const [step, setStep] = useState<number>(
    Math.max(0, Math.min(4, initialSettings.onboarding.current_step || 0)),
  );
  const [settings, setSettings] = useState<AppSettings>(initialSettings);

  // Screen 2: Personalize (persisted progressively)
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

  // Screen 3: AI Providers
  const [selectedProviderId, setSelectedProviderId] = useState<string>(BYOK_PROVIDERS[0].id);
  const [configuredMasked, setConfiguredMasked] = useState<Record<string, string>>({});
  const [keyInputs, setKeyInputs] = useState<Record<string, string>>({});
  const [visibleKeys, setVisibleKeys] = useState<Record<string, boolean>>({});
  const [savingProvider, setSavingProvider] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<
    Record<string, { loading: boolean; result?: KeyVerificationResult }>
  >({});
  const [keyringWarning, setKeyringWarning] = useState<string | null>(null);

  // Screen 4: Application Behavior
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
    const clamped = Math.max(0, Math.min(4, nextStep));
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
      // keep UI moving even if persistence warns transiently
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
      // ignore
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
      toast.success(`${activeProvider.name} key saved securely`);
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
      toast.error('Enter or save an API key to test connection.');
      return;
    }
    setTestResults((prev) => ({ ...prev, [providerId]: { loading: true } }));
    try {
      const result = await verifyApiKey(providerId, entered || undefined);
      setTestResults((prev) => ({ ...prev, [providerId]: { loading: false, result } }));
      if (result.valid) {
        toast.success(result.message || 'Connection verified');
      } else {
        toast.error(result.error || 'Connection check failed');
      }
    } catch (err) {
      setTestResults((prev) => ({
        ...prev,
        [providerId]: {
          loading: false,
          result: {
            valid: false,
            provider: providerId,
            error: err instanceof Error ? err.message : 'Connection test failed',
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
      toast.error('Could not persist automatic update setting');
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

  return (
    <motion.div
      data-translucent="true"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      className="fixed inset-0 z-[1200] flex items-center justify-center bg-black/80 p-3 backdrop-blur-xl sm:p-6"
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label="PrismSpace Setup"
        initial={{ opacity: 0, scale: 0.96, y: 14 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ type: 'spring', stiffness: 360, damping: 28 }}
        className="flex h-[min(90vh,700px)] w-full max-w-[900px] flex-col overflow-hidden rounded-2xl border border-white/[0.1] bg-[#0b0f17] text-slate-100 shadow-[0_32px_90px_rgba(0,0,0,0.85)]"
      >
        {/* Top Progress Header */}
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] bg-[#070a0f] px-6 py-4">
          <div className="flex items-center gap-3">
            <Image
              src="/Logo/new_logo_wide.png"
              alt="PrismSpace"
              width={120}
              height={28}
              priority
              className="h-[22px] w-auto object-contain"
            />
            <span className="hidden rounded-full border border-white/[0.08] bg-white/[0.04] px-2.5 py-0.5 font-mono text-[11px] text-slate-400 sm:inline-block">
              Setup · {step + 1}/{STEP_LABELS.length}
            </span>
          </div>

          <div className="flex items-center gap-1.5">
            {STEP_LABELS.map((label, idx) => (
              <div key={label} className="flex items-center gap-1.5">
                <span
                  className={cn(
                    'h-1.5 rounded-full transition-all',
                    idx === step
                      ? 'w-6 bg-[#00df81]'
                      : idx < step
                      ? 'w-3 bg-[#00df81]/50'
                      : 'w-3 bg-white/15',
                  )}
                  title={label}
                />
              </div>
            ))}
          </div>

          {step < 4 && (
            <button
              type="button"
              disabled={finishing}
              onClick={handleSkipSetup}
              className="text-xs font-medium text-slate-400 transition-colors hover:text-white cursor-pointer disabled:opacity-50"
            >
              Skip Setup
            </button>
          )}
        </header>

        {/* Body */}
        <div className="custom-scrollbar flex-1 overflow-y-auto px-6 py-6 sm:px-8">
          <AnimatePresence mode="wait" initial={false}>
            {/* SCREEN 1: WELCOME */}
            {step === 0 && (
              <motion.div
                key="welcome"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                className="mx-auto flex h-full max-w-xl flex-col items-center justify-center py-4 text-center"
              >
                <div className="mb-5 flex size-16 items-center justify-center rounded-2xl border border-[#00df81]/25 bg-[#00df81]/10 shadow-[0_0_40px_rgba(0,223,129,0.14)]">
                  <Image
                    src="/Logo/new_logo.png"
                    alt="PrismSpace Emblem"
                    width={42}
                    height={42}
                    className="size-10 object-contain"
                  />
                </div>
                <h1 className="text-2xl font-bold tracking-tight text-white sm:text-3xl">
                  Welcome to PrismSpace
                </h1>
                <p className="mt-3 text-sm leading-relaxed text-slate-300">
                  Your local-first developer workspace and multi-agent intelligence cockpit built for fast research, code creation, and verified execution.
                </p>

                <div className="mt-6 grid w-full grid-cols-1 gap-3 text-left sm:grid-cols-3">
                  {[
                    {
                      icon: Layers,
                      title: 'Multi-Agent Swarm',
                      desc: 'Navigator, Builder, MCP Manager, and Verifier agents plan and execute steps in parallel.',
                    },
                    {
                      icon: Bot,
                      title: 'Live Execution & Browser',
                      desc: 'Watch live Obscura CDP browser frames, Code Workspace edits, and step checklists.',
                    },
                    {
                      icon: ShieldCheck,
                      title: 'Local & Encrypted',
                      desc: 'Your data stays in local SQLite while provider API keys stay in OS credential storage.',
                    },
                  ].map((item) => {
                    const Icon = item.icon;
                    return (
                      <div
                        key={item.title}
                        className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-3.5"
                      >
                        <Icon className="mb-2 size-4 text-[#00df81]" />
                        <div className="text-xs font-semibold text-white">{item.title}</div>
                        <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                          {item.desc}
                        </p>
                      </div>
                    );
                  })}
                </div>
              </motion.div>
            )}

            {/* SCREEN 2: PERSONALIZE PRISMSPACE */}
            {step === 1 && (
              <motion.div
                key="personalize"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                className="grid grid-cols-1 gap-6 lg:grid-cols-[1.2fr_0.9fr]"
              >
                <div className="space-y-5">
                  <div>
                    <h2 className="text-lg font-semibold text-white">Personalize PrismSpace</h2>
                    <p className="mt-1 text-xs text-slate-400">
                      Customize appearance and dashboard preferences. Changes apply and save immediately.
                    </p>
                  </div>

                  {/* Theme Selection */}
                  <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
                    <div className="mb-2.5 flex items-center gap-2 text-xs font-medium text-slate-300">
                      <Palette className="size-3.5 text-[#00df81]" />
                      Theme
                    </div>
                    <div className="grid grid-cols-3 gap-2">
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
                              'flex items-center justify-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition-all cursor-pointer',
                              active
                                ? 'border-[#00df81] bg-[#00df81]/12 text-white'
                                : 'border-white/[0.08] bg-black/30 text-slate-400 hover:border-white/20 hover:text-white',
                            )}
                          >
                            <Icon className="size-3.5" />
                            {opt.label}
                          </button>
                        );
                      })}
                    </div>

                    {/* Accent Color */}
                    <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] pt-3.5">
                      <span className="text-xs text-slate-300">Accent color</span>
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
                                'size-6 rounded-full border transition-transform hover:scale-110 cursor-pointer',
                                active ? 'border-white ring-2 ring-[#00df81]/60' : 'border-white/20',
                              )}
                              style={{ backgroundColor: preset.value }}
                            />
                          );
                        })}
                      </div>
                    </div>
                  </div>

                  {/* Clock & Interface Preferences */}
                  <div className="space-y-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-xs font-medium text-slate-300">Clock format</span>
                      <div className="inline-flex rounded-lg border border-white/[0.08] bg-black/40 p-0.5">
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
                              'rounded-md px-3 py-1 text-xs font-medium transition-colors cursor-pointer',
                              clockFormat === fmt
                                ? 'bg-white/[0.12] text-white'
                                : 'text-slate-400 hover:text-slate-200',
                            )}
                          >
                            {fmt}-hour
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] pt-3">
                      <span className="text-xs font-medium text-slate-300">Clock typeface</span>
                      <div className="flex flex-wrap gap-1.5">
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
                              'rounded-md border px-2.5 py-1 text-[11px] transition-colors cursor-pointer',
                              clockStyle === opt.value
                                ? 'border-[#00df81] bg-[#00df81]/12 text-white'
                                : 'border-white/[0.08] bg-black/30 text-slate-400 hover:text-white',
                            )}
                          >
                            {opt.name}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-3 border-t border-white/[0.06] pt-3">
                      <div>
                        <div className="text-xs font-medium text-slate-200">Show greeting header</div>
                        <div className="text-[11px] text-slate-400">Display greeting above the dashboard clock</div>
                      </div>
                      <AppleSwitch
                        checked={showGreetings}
                        onCheckedChange={(checked) => {
                          setShowGreetings(checked);
                          localStorage.setItem('showGreetings', checked.toString());
                          window.dispatchEvent(new CustomEvent('prism:greeting-settings'));
                        }}
                        size="sm"
                        aria-label="Show greeting header"
                      />
                    </div>
                  </div>

                  {/* Wallpaper Presets & Opacity */}
                  <div className="space-y-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-slate-300">Wallpaper &amp; opacity</span>
                      <span className="font-mono text-slate-400">{wallpaperOpacity}%</span>
                    </div>
                    <div className="grid grid-cols-4 gap-2">
                      {WALLPAPER_OPTIONS.map((bg) => (
                        <button
                          key={bg.path}
                          type="button"
                          onClick={() => void handleWallpaperSelect(bg.path)}
                          className={cn(
                            'relative aspect-video overflow-hidden rounded-lg border transition-all cursor-pointer',
                            selectedBg === bg.path
                              ? 'border-[#00df81] ring-1 ring-[#00df81]/40'
                              : 'border-white/[0.08] hover:border-white/25',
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

                {/* Live Preview Card */}
                <div className="flex flex-col">
                  <div className="mb-2 text-xs font-medium text-slate-400">Live Preview</div>
                  <div
                    className={cn(
                      'relative flex flex-1 min-h-[280px] flex-col items-center justify-center overflow-hidden rounded-2xl border p-6 text-center transition-colors',
                      theme === 'light'
                        ? 'border-slate-300 bg-[#f1f5f9] text-slate-900'
                        : 'border-white/[0.09] bg-[#070a0f] text-white',
                    )}
                  >
                    <Image
                      src={selectedBg}
                      alt="Wallpaper preview"
                      fill
                      className="object-cover transition-opacity"
                      style={{ opacity: wallpaperOpacity / 100 }}
                    />
                    <div
                      className={cn(
                        'relative z-10 rounded-xl px-5 py-4 backdrop-blur-md border',
                        theme === 'light'
                          ? 'border-slate-300/70 bg-white/75 text-slate-900'
                          : 'border-white/10 bg-black/55 text-white',
                      )}
                    >
                      {showGreetings && (
                        <div className="mb-1 text-[11px] font-medium" style={{ color: accentColor }}>
                          Ready to orchestrate
                        </div>
                      )}
                      <div
                        className={cn(
                          'text-4xl tabular-nums leading-none',
                          clockStyleClasses[clockStyle] || clockStyleClasses.default,
                        )}
                      >
                        {clockFormat === '12' ? '2:24' : '14:24'}
                      </div>
                      <div className="mt-3 flex items-center justify-center gap-2">
                        <span
                          className="rounded-full px-2.5 py-0.5 text-[10px] font-semibold"
                          style={{
                            backgroundColor: accentColor,
                            color: accentColor.toLowerCase() === '#ffffff' ? '#090c12' : '#06190e',
                          }}
                        >
                          Launch Swarm
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
              </motion.div>
            )}

            {/* SCREEN 3: AI PROVIDER AND API KEY SETUP */}
            {step === 2 && (
              <motion.div
                key="providers"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                className="space-y-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-lg font-semibold text-white">AI Provider &amp; API Key Setup</h2>
                    <p className="mt-1 text-xs text-slate-400">
                      Optional — configure one or more supported providers now, or skip and add them later in Settings.
                    </p>
                  </div>
                  <span className="rounded-full border border-[#00df81]/25 bg-[#00df81]/10 px-2.5 py-1 font-mono text-[11px] text-[#00df81]">
                    {configuredProviderNames.length}/{BYOK_PROVIDERS.length} Configured
                  </span>
                </div>

                {keyringWarning && (
                  <div className="rounded-xl border border-amber-400/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
                    {keyringWarning}
                  </div>
                )}

                <div className="grid grid-cols-1 gap-4 md:grid-cols-[220px_1fr]">
                  {/* Dynamic Provider Selector */}
                  <div className="flex flex-row gap-1.5 overflow-x-auto rounded-xl border border-white/[0.08] bg-black/25 p-2 md:flex-col">
                    {BYOK_PROVIDERS.map((prov) => {
                      const active = prov.id === activeProvider.id;
                      const isSet = Boolean(configuredMasked[prov.id]);
                      return (
                        <button
                          key={prov.id}
                          type="button"
                          onClick={() => setSelectedProviderId(prov.id)}
                          className={cn(
                            'flex shrink-0 items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-xs transition-colors cursor-pointer',
                            active
                              ? 'bg-[#00df81]/15 text-white ring-1 ring-[#00df81]/35'
                              : 'text-slate-300 hover:bg-white/[0.05] hover:text-white',
                          )}
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            {getProviderIcon(prov.id)}
                            <span className="truncate font-medium">{prov.name}</span>
                          </div>
                          {isSet && <CheckCircle2 className="size-3.5 shrink-0 text-[#00df81]" />}
                        </button>
                      );
                    })}
                  </div>

                  {/* Provider Details Card */}
                  <div className="space-y-4 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex items-start gap-2.5">
                        <div className="mt-0.5 flex size-8 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                          {getProviderIcon(activeProvider.id)}
                        </div>
                        <div>
                          <div className="flex items-center gap-2">
                            <h3 className="text-sm font-semibold text-white">{activeProvider.name}</h3>
                            {configuredMasked[activeProvider.id] ? (
                              <span className="rounded-md bg-[#00df81]/15 px-2 py-0.5 font-mono text-[10px] text-[#00df81]">
                                Configured ({configuredMasked[activeProvider.id]})
                              </span>
                            ) : (
                              <span className="rounded-md bg-white/[0.06] px-2 py-0.5 font-mono text-[10px] text-slate-400">
                                Not configured
                              </span>
                            )}
                          </div>
                          <p className="mt-1 text-xs text-slate-400">{activeProvider.description}</p>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => void openExternalUrl(activeProvider.docUrl)}
                        className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[#00df81] hover:underline cursor-pointer"
                      >
                        Get API Key
                        <ExternalLink className="size-3" />
                      </button>
                    </div>

                    <div className="space-y-2.5">
                      <label className="block font-mono text-[11px] text-slate-300">
                        {activeProvider.envKey}
                      </label>
                      <div className="relative flex items-center">
                        <input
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
                              ? `Saved (${configuredMasked[activeProvider.id]}) — enter new key to replace`
                              : activeProvider.placeholder
                          }
                          className="h-10 w-full rounded-lg border border-white/[0.12] bg-[#070a0f] px-3 pr-10 font-mono text-xs text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none"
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
                          className="absolute right-3 text-slate-400 hover:text-white cursor-pointer"
                        >
                          {visibleKeys[activeProvider.id] ? (
                            <EyeOff className="size-4" />
                          ) : (
                            <Eye className="size-4" />
                          )}
                        </button>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                        <span className="font-mono text-[11px] text-slate-500">
                          Stored in OS credential manager
                        </span>
                        <div className="flex items-center gap-2">
                          {configuredMasked[activeProvider.id] && (
                            <button
                              type="button"
                              disabled={savingProvider === activeProvider.id}
                              onClick={() => void handleRemoveProviderKey(activeProvider.id)}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-500/25 bg-rose-500/10 px-2.5 py-1.5 text-xs text-rose-300 hover:bg-rose-500/20 cursor-pointer disabled:opacity-50"
                            >
                              <Trash2 className="size-3.5" />
                              Remove
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={testResults[activeProvider.id]?.loading}
                            onClick={() => void handleTestProviderKey(activeProvider.id)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/[0.08] cursor-pointer disabled:opacity-50"
                          >
                            {testResults[activeProvider.id]?.loading ? (
                              <Loader2 className="size-3.5 animate-spin text-[#00df81]" />
                            ) : (
                              <Zap className="size-3.5 text-[#38bdf8]" />
                            )}
                            Test connection
                          </button>
                          <button
                            type="button"
                            disabled={savingProvider === activeProvider.id}
                            onClick={() => void handleSaveProviderKey(activeProvider.id)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-3.5 py-1.5 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                          >
                            <Check className="size-3.5" />
                            {configuredMasked[activeProvider.id] ? 'Replace' : 'Save'}
                          </button>
                        </div>
                      </div>

                      {testResults[activeProvider.id]?.result && (
                        <div
                          className={cn(
                            'rounded-lg border px-3 py-2 text-xs',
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
                </div>
              </motion.div>
            )}

            {/* SCREEN 4: APPLICATION BEHAVIOR */}
            {step === 3 && (
              <motion.div
                key="behavior"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                className="mx-auto max-w-xl space-y-5"
              >
                <div>
                  <h2 className="text-lg font-semibold text-white">Application Behavior</h2>
                  <p className="mt-1 text-xs text-slate-400">
                    Choose how PrismSpace checks for signed releases and starts on your computer.
                  </p>
                </div>

                <div className="divide-y divide-white/[0.07] rounded-xl border border-white/[0.08] bg-white/[0.02]">
                  {/* A. Automatically check for updates */}
                  <div className="flex items-start justify-between gap-4 p-4">
                    <div className="flex items-start gap-3">
                      <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                        <Download className="size-4 text-[#00df81]" />
                      </div>
                      <div>
                        <div className="text-sm font-medium text-white">
                          Automatically check for updates
                        </div>
                        <p className="mt-1 text-xs leading-relaxed text-slate-400">
                          PrismSpace will periodically check GitHub Releases for newer versions and notify you when an update is available.
                        </p>
                      </div>
                    </div>
                    <AppleSwitch
                      checked={autoCheckUpdates}
                      onCheckedChange={(checked) => void handleAutoUpdateToggle(checked)}
                      size="sm"
                      aria-label="Automatically check for updates"
                    />
                  </div>

                  {/* B. Start PrismSpace when my computer starts */}
                  <div className="p-4">
                    <div className="flex items-start justify-between gap-4">
                      <div className="flex items-start gap-3">
                        <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                          <Power className="size-4 text-[#38bdf8]" />
                        </div>
                        <div>
                          <div className="text-sm font-medium text-white">
                            Start PrismSpace when my computer starts
                          </div>
                          <p className="mt-1 text-xs leading-relaxed text-slate-400">
                            Automatically launch PrismSpace when you sign in to your computer.
                          </p>
                        </div>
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
                      <p className="mt-2.5 rounded-lg border border-amber-500/25 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                        {startupError}
                      </p>
                    )}
                  </div>
                </div>
              </motion.div>
            )}

            {/* SCREEN 5: COMPLETION */}
            {step === 4 && (
              <motion.div
                key="finish"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                className="mx-auto max-w-xl space-y-5"
              >
                <div className="text-center">
                  <div className="mx-auto mb-3 flex size-12 items-center justify-center rounded-full bg-[#00df81]/15 text-[#00df81]">
                    <Sparkles className="size-6" />
                  </div>
                  <h2 className="text-xl font-bold text-white">You&apos;re all set</h2>
                  <p className="mt-1 text-xs text-slate-400">
                    Your PrismSpace workspace preferences are saved. You can change any of these later in Settings.
                  </p>
                </div>

                <div className="divide-y divide-white/[0.07] rounded-xl border border-white/[0.08] bg-white/[0.02] text-xs">
                  <div className="flex items-center justify-between px-4 py-3">
                    <span className="text-slate-400">Theme &amp; Accent</span>
                    <span className="flex items-center gap-2 font-medium capitalize text-white">
                      {theme}
                      <span
                        className="inline-block size-3 rounded-full border border-white/25"
                        style={{ backgroundColor: accentColor }}
                      />
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-4 px-4 py-3">
                    <span className="text-slate-400">Configured AI Providers</span>
                    <span className="text-right font-medium text-white">
                      {configuredProviderNames.length > 0
                        ? configuredProviderNames.join(', ')
                        : 'Configure later in Settings'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between px-4 py-3">
                    <span className="text-slate-400">Automatic Update Checks</span>
                    <span className="font-medium text-white">
                      {autoCheckUpdates ? 'Enabled' : 'Disabled'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between px-4 py-3">
                    <span className="text-slate-400">Launch at Startup</span>
                    <span className="font-medium text-white">
                      {startupEnabled ? 'Enabled' : 'Disabled'}
                    </span>
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Footer Controls */}
        <footer className="flex items-center justify-between gap-3 border-t border-white/[0.08] bg-[#070a0f] px-6 py-4">
          <div>
            {step > 0 && (
              <button
                type="button"
                onClick={() => void persistStep(step - 1)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-white/[0.08] cursor-pointer"
              >
                <ArrowLeft className="size-3.5" />
                Back
              </button>
            )}
          </div>

          <div className="flex items-center gap-2.5">
            {step === 0 && (
              <>
                <button
                  type="button"
                  disabled={finishing}
                  onClick={handleSkipSetup}
                  className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-4 py-2 text-xs font-medium text-slate-300 hover:bg-white/[0.08] cursor-pointer"
                >
                  Skip Setup
                </button>
                <button
                  type="button"
                  onClick={() => void persistStep(1)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-5 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
                >
                  Get Started
                  <ArrowRight className="size-3.5" />
                </button>
              </>
            )}

            {step === 1 && (
              <>
                <button
                  type="button"
                  onClick={() => void persistStep(2)}
                  className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-white/[0.08] cursor-pointer"
                >
                  Skip this step
                </button>
                <button
                  type="button"
                  onClick={() => void persistStep(2)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-4 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
                >
                  Continue
                  <ArrowRight className="size-3.5" />
                </button>
              </>
            )}

            {step === 2 && (
              <>
                <button
                  type="button"
                  onClick={() => void persistStep(3)}
                  className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-white/[0.08] cursor-pointer"
                >
                  Skip this step
                </button>
                <button
                  type="button"
                  onClick={() => void persistStep(3)}
                  className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-white/[0.08] cursor-pointer"
                >
                  Configure later
                </button>
                <button
                  type="button"
                  onClick={() => void persistStep(3)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-4 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
                >
                  Continue
                  <ArrowRight className="size-3.5" />
                </button>
              </>
            )}

            {step === 3 && (
              <>
                <button
                  type="button"
                  onClick={() => void persistStep(4)}
                  className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-white/[0.08] cursor-pointer"
                >
                  Skip this step
                </button>
                <button
                  type="button"
                  onClick={() => void persistStep(4)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-4 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
                >
                  Continue
                  <ArrowRight className="size-3.5" />
                </button>
              </>
            )}

            {step === 4 && (
              <button
                type="button"
                disabled={finishing}
                onClick={handleFinish}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-5 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
              >
                <Cpu className="size-3.5" />
                {finishing ? 'Starting PrismSpace…' : 'Finish'}
              </button>
            )}
          </div>
        </footer>
      </motion.div>
    </motion.div>
  );
}
