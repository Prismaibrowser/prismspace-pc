/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { Component, useState, useEffect, useRef, useMemo, type ReactNode } from 'react';
import Image from 'next/image';
import { motion, AnimatePresence } from 'motion/react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock as ClockIcon,
  Cpu,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Loader2,
  Mic,
  Monitor,
  Moon,
  Palette,
  RefreshCw,
  SlidersHorizontal,
  Sun,
  Trash2,
  User,
  X,
  Upload,
  Check,
  RotateCcw,
  Plus,
  Zap,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { isTauri } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { ClockStyle, clockStyleClasses } from './Clock';
import { ClockPreview } from './ClockPreview';
import { AvatarPicker } from './AvatarPicker';
import { AppleSwitch } from '@/components/unlumen-ui/apple-switch';
import ExposureSlider from '@/components/ui/smoothui/exposure-slider';
import { db } from '@/lib/db';
import ProfileCard from '@/components/ProfileCard';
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
import { getProviderIcon } from '@/components/ByokModal';
import {
  AVAILABLE_ACCENT_COLORS,
  applyAppearancePreferences,
  checkForAppUpdate,
  downloadAppUpdate,
  formatReleaseDate,
  getAppMeta,
  getAppSettings,
  getStartupState,
  installDownloadedUpdate,
  openExternalUrl,
  setStartupEnabled,
  updateAppSettings,
  type AppMetaInfo,
  type AppSettings,
  type ThemeMode,
  type UpdateCheckResult,
  type UpdateProgressEvent,
} from '@/lib/desktop-settings';
import { ReleaseNotesView } from './ReleaseNotesView';
import { getTodoStats } from '@/lib/indexeddb/todo-db';
import { OllamaSettingsPanel, VoiceSettingsPanel } from '@/components/LocalAiPanels';
import { DecisionEngineSettingsPanel } from '@/components/DecisionEnginePanel';
import { SearchSettingsPanel } from '@/components/SearchSettingsPanel';

class ProfileCardErrorBoundary extends Component<
  { children: ReactNode; fallbackName: string },
  { hasError: boolean }
> {
  constructor(props: { children: ReactNode; fallbackName: string }) {
    super(props);
    this.state = { hasError: false };
  }
  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="flex h-full min-h-[360px] w-full flex-col items-center justify-center gap-2 rounded-xl border border-white/[0.08] bg-[#090d14] p-6 text-center">
          <div className="text-sm font-semibold text-white">{this.props.fallbackName}</div>
          <div className="text-xs text-slate-400">Profile badge preview unavailable</div>
        </div>
      );
    }
    return this.props.children;
  }
}

type SettingsSection =
  | 'general'
  | 'appearance'
  | 'search'
  | 'providers'
  | 'ollama'
  | 'voice'
  | 'decision'
  | 'updates'
  | 'clock'
  | 'profile';
type BackgroundMediaType = 'image' | 'video';

interface BackgroundChoice {
  name: string;
  path: string;
  mediaType: BackgroundMediaType;
}

interface StoredBackgroundSetting {
  source: 'static' | 'custom';
  mediaType: BackgroundMediaType;
  path?: string;
  fileKey?: string;
  name?: string;
}

const BACKGROUND_SETTING_KEY = 'selected_background';
const CUSTOM_WALLPAPER_KEY = 'custom-wallpaper';

const PRESET_CLOCK_COLORS = [
  '#ffffff',
  '#00df81',
  '#38bdf8',
  '#fbbf24',
  '#f43f5e',
  '#cbd5e1',
];

const clockStyles: { name: string; value: ClockStyle }[] = [
  { name: 'Default', value: 'default' },
  { name: 'Minimal', value: 'minimal' },
  { name: 'Serif', value: 'serif' },
  { name: 'Handwritten', value: 'handwritten' },
  { name: 'Permanent Marker', value: 'minimal-light' },
  { name: 'Serif Condensed', value: 'serif-condensed' },
  { name: 'Bitcount Grid', value: 'bitcount' },
  { name: 'Corpta', value: 'corpta' },
  { name: 'Fenotype Wonder', value: 'fenotype' },
  { name: 'NCL Kemgor', value: 'nclkemgor' },
  { name: 'Westiva', value: 'westiva' },
  { name: 'Ammonite', value: 'ammonite' },
  { name: 'Crude', value: 'crude' },
  { name: 'Zombiess', value: 'zombiess' },
  { name: 'Xolonium', value: 'xolonium' },
  { name: 'Nemoy', value: 'nemoy' },
];

const backgrounds: BackgroundChoice[] = [
  { name: 'Default', path: '/bg.png', mediaType: 'image' },
  { name: 'Animated 1', path: '/images/bg-gifs/1.gif', mediaType: 'image' },
  { name: 'Animated 2', path: '/images/bg-gifs/2.gif', mediaType: 'image' },
  { name: 'Wallpaper 1', path: '/images/Wallpapers/1 (1).jpg', mediaType: 'image' },
  { name: 'Wallpaper 2', path: '/images/Wallpapers/1 (1).png', mediaType: 'image' },
  { name: 'Wallpaper 3', path: '/images/Wallpapers/1 (2).jpg', mediaType: 'image' },
  { name: 'Wallpaper 4', path: '/images/Wallpapers/1 (2).png', mediaType: 'image' },
  { name: 'Wallpaper 5', path: '/images/Wallpapers/1 (3).jpg', mediaType: 'image' },
  { name: 'Wallpaper 6', path: '/images/Wallpapers/1 (3).png', mediaType: 'image' },
  { name: 'Wallpaper 7', path: '/images/Wallpapers/1 (4).png', mediaType: 'image' },
];

const navItems: {
  id: SettingsSection;
  label: string;
  description: string;
  icon: typeof SlidersHorizontal;
}[] = [
  { id: 'general', label: 'General', description: 'Startup, updates, greetings, and local storage', icon: SlidersHorizontal },
  { id: 'appearance', label: 'Appearance', description: 'Theme, accent color, wallpaper, and opacity', icon: Palette },
  { id: 'search', label: 'Search Engine', description: 'Obscura default search engine, region, and fallback', icon: Globe },
  { id: 'providers', label: 'Cloud AI (BYOK)', description: 'Connect your AI provider API keys securely', icon: KeyRound },
  { id: 'ollama', label: 'Local AI (Ollama)', description: 'Connect local models downloaded via Ollama', icon: Cpu },
  { id: 'voice', label: 'Voice & Prism', description: 'Prism wake word, floating overlay, and local voice', icon: Mic },
  { id: 'decision', label: 'Decision Engine', description: 'Typed pre-execution optimization & optional local LAYA backend', icon: Zap },
  { id: 'updates', label: 'Updates', description: 'Signed GitHub Releases and version management', icon: Download },
  { id: 'clock', label: 'Clock', description: 'Time format, color, and display typeface', icon: ClockIcon },
  { id: 'profile', label: 'Profile', description: 'Workspace identity and 3D badge details', icon: User },
];

function getMediaTypeFromMime(mimeType: string): BackgroundMediaType {
  return mimeType.startsWith('video/') ? 'video' : 'image';
}

function getMediaTypeFromPath(path: string): BackgroundMediaType {
  return /\.(mp4|webm|ogg)$/i.test(path) ? 'video' : 'image';
}

function toSelectedBackground(value: string): StoredBackgroundSetting {
  if (value === 'custom') {
    return {
      source: 'custom',
      mediaType: 'image',
      fileKey: CUSTOM_WALLPAPER_KEY,
    };
  }

  return {
    source: 'static',
    mediaType: getMediaTypeFromPath(value),
    path: value,
  };
}

function getSelectionId(setting: StoredBackgroundSetting | null | undefined) {
  if (!setting) return '/bg.png';
  if (setting.source === 'custom') return 'custom';
  if (setting.path === '/images/BG.png' || setting.path === '/bg.png') return '/bg.png';
  return setting.path || '/bg.png';
}

export function SettingsModal({
  onClose,
  initialSection,
}: {
  onClose: () => void;
  initialSection?: SettingsSection;
}) {
  const [activeSection, setActiveSection] = useState<SettingsSection>(initialSection || 'general');

  useEffect(() => {
    if (initialSection) {
      setActiveSection(initialSection);
    }
  }, [initialSection]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const isUpdates = activeSection === 'updates';
    window.dispatchEvent(new CustomEvent('prism:settings-updates-visible', { detail: isUpdates }));
    return () => {
      window.dispatchEvent(new CustomEvent('prism:settings-updates-visible', { detail: false }));
    };
  }, [activeSection]);
  const [clockFormat, setClockFormat] = useState<'12' | '24'>('24');
  const [clockStyle, setClockStyle] = useState<ClockStyle>('default');
  const [clockColor, setClockColor] = useState('#ffffff');
  const [colorHistory, setColorHistory] = useState<string[]>([]);
  const [selectedBg, setSelectedBg] = useState('/bg.png');
  const [customPreviewUrl, setCustomPreviewUrl] = useState<string | null>(null);
  const [customMediaType, setCustomMediaType] = useState<BackgroundMediaType>('image');
  const [dynamicGreetings, setDynamicGreetings] = useState(true);
  const [showGreetings, setShowGreetings] = useState(true);
  const [wallpaperOpacity, setWallpaperOpacity] = useState(100);
  const [devtoolsOpacity, setDevtoolsOpacity] = useState(100);

  // Profile states
  const [username, setUsername] = useState('User');
  const [avatar, setAvatar] = useState('modern:cyber');
  const [isEditingUsername, setIsEditingUsername] = useState(false);
  const [tempUsername, setTempUsername] = useState('');
  const [profileDates, setProfileDates] = useState<{ created: string; updated: string }>({
    created: '—',
    updated: '—',
  });
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [workspaceStats, setWorkspaceStats] = useState({
    bookmarks: 0,
    todosPending: 0,
    todosDone: 0,
    notes: 0,
    swarmChats: 0,
    byokConfigured: 0,
  });

  // Desktop App Preferences, Startup, Providers, and Updates
  const [appSettings, setAppSettings] = useState<AppSettings | null>(null);
  const [appMeta, setAppMeta] = useState<AppMetaInfo | null>(null);
  const [themeMode, setThemeMode] = useState<ThemeMode>('dark');
  const [accentColor, setAccentColor] = useState<string>('#00df81');
  const [startupEnabled, setStartupEnabledState] = useState<boolean>(false);
  const [startupSupported, setStartupSupported] = useState<boolean>(true);
  const [startupError, setStartupError] = useState<string | null>(null);
  const [startupBusy, setStartupBusy] = useState<boolean>(false);
  const [runInBackground, setRunInBackground] = useState<boolean>(false);

  const [providerMasked, setProviderMasked] = useState<Record<string, string>>({});
  const [providerInputs, setProviderInputs] = useState<Record<string, string>>({});
  const [providerVisible, setProviderVisible] = useState<Record<string, boolean>>({});
  const [providerBusy, setProviderBusy] = useState<string | null>(null);
  const [providerTests, setProviderTests] = useState<
    Record<string, { loading: boolean; result?: KeyVerificationResult }>
  >({});
  const [keyringWarning, setKeyringWarning] = useState<string | null>(null);

  const [autoCheckUpdates, setAutoCheckUpdates] = useState<boolean>(true);
  const [updateCheck, setUpdateCheck] = useState<UpdateCheckResult | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState<boolean>(false);
  const [downloadingUpdate, setDownloadingUpdate] = useState<boolean>(false);
  const [installingUpdate, setInstallingUpdate] = useState<boolean>(false);
  const [updateProgress, setUpdateProgress] = useState<UpdateProgressEvent | null>(null);
  const [updateError, setUpdateError] = useState<string | null>(null);
  const [activeWorkflowWarning, setActiveWorkflowWarning] = useState<string | null>(null);

  // Profile card extra fields
  const [cardHandle, setCardHandle] = useState(() =>
    typeof window !== 'undefined' ? localStorage.getItem('profile_card_handle') || '' : ''
  );
  const [cardTitle, setCardTitle] = useState(() =>
    typeof window !== 'undefined' ? localStorage.getItem('profile_card_title') || 'PrismSpace User' : 'PrismSpace User'
  );
  const [cardTagline, setCardTagline] = useState(() =>
    typeof window !== 'undefined' ? localStorage.getItem('profile_card_tagline') || 'You code it. Now orchestrate.' : 'You code it. Now orchestrate.'
  );
  const [cardAvatarUrl, setCardAvatarUrl] = useState('');
  const [cardTags, setCardTags] = useState<string[]>(() => {
    if (typeof window !== 'undefined') {
      try {
        const stored = localStorage.getItem('profile_card_tags');
        if (stored) return JSON.parse(stored);
      } catch {
        // ignore
      }
    }
    return ['AI/ML', 'Cybersecurity', 'Full-stack'];
  });
  const [newTagInput, setNewTagInput] = useState('');

  const handleAddTag = (tagToAdd: string) => {
    const trimmed = tagToAdd.trim().replace(/^#/, '');
    if (!trimmed) return;
    if (cardTags.some((t) => t.toLowerCase() === trimmed.toLowerCase())) return;
    if (cardTags.length >= 8) return;
    const updated = [...cardTags, trimmed];
    setCardTags(updated);
    if (typeof window !== 'undefined') {
      localStorage.setItem('profile_card_tags', JSON.stringify(updated));
    }
    setNewTagInput('');
  };

  const handleRemoveTag = (tagToRemove: string) => {
    const updated = cardTags.filter((t) => t !== tagToRemove);
    setCardTags(updated);
    if (typeof window !== 'undefined') {
      localStorage.setItem('profile_card_tags', JSON.stringify(updated));
    }
  };

  const resolvedCardAvatar = cardAvatarUrl || avatar || 'modern:zenith';
  const resolvedCardHandle = cardHandle || username.toLowerCase().replace(/\s+/g, '');

  const contentRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (contentRef.current) {
      contentRef.current.scrollTop = 0;
    }
  }, [activeSection]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !isEditingUsername) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose, isEditingUsername]);

  useEffect(() => {
    return () => {
      if (customPreviewUrl) URL.revokeObjectURL(customPreviewUrl);
    };
  }, [customPreviewUrl]);

  useEffect(() => {
    const savedFormat = (localStorage.getItem('clockFormat') || '24') as '12' | '24';
    const savedStyle = (localStorage.getItem('clockStyle') || 'default') as ClockStyle;
    const savedColor = localStorage.getItem('clockColor') || '#ffffff';
    const savedHistory = JSON.parse(localStorage.getItem('colorHistory') || '[]');
    const savedDynamicGreetings = localStorage.getItem('dynamicGreetings') !== 'false';
    const savedShowGreetings = localStorage.getItem('showGreetings') !== 'false';

    setClockFormat(savedFormat);
    setClockStyle(savedStyle);
    setClockColor(savedColor);
    setColorHistory(savedHistory);
    setDynamicGreetings(savedDynamicGreetings);
    setShowGreetings(savedShowGreetings);

    const savedOpacity = localStorage.getItem('wallpaper_opacity');
    if (savedOpacity !== null) {
      setWallpaperOpacity(Math.max(0, Math.min(100, Number(savedOpacity))));
    }
    const savedDevtoolsOpacity = localStorage.getItem('devtools_opacity');
    if (savedDevtoolsOpacity !== null) {
      setDevtoolsOpacity(Math.max(10, Math.min(100, Number(savedDevtoolsOpacity))));
    }

    const loadProfile = async () => {
      try {
        const profile = await db.user_profile.get('current');
        if (profile) {
          setUsername(profile.username);
          setAvatar(profile.avatar === '👤' ? 'modern:cyber' : profile.avatar);
          setProfileDates({
            created: profile.createdAt ? new Date(profile.createdAt).toLocaleDateString() : '—',
            updated: profile.updatedAt ? new Date(profile.updatedAt).toLocaleDateString() : '—',
          });
        } else {
          const now = new Date();
          await db.user_profile.put({
            key: 'current',
            username: 'User',
            avatar: 'modern:cyber',
            createdAt: now,
            updatedAt: now,
          });
          setProfileDates({
            created: now.toLocaleDateString(),
            updated: now.toLocaleDateString(),
          });
        }
      } catch (err) {
        console.error('Failed to load profile:', err);
      }
    };

    const loadStats = async () => {
      try {
        const [bookmarks, todoStats, swarmChats] = await Promise.all([
          db.bookmarks.count(),
          getTodoStats(),
          db.agent_chat_sessions.count(),
        ]);
        const notesRaw = localStorage.getItem('notepadTabs');
        const notesCount = notesRaw ? (JSON.parse(notesRaw) as unknown[]).length : 1;
        await syncDesktopProviderStatuses();
        const configuredMap = getConfiguredProvidersSnapshot();
        const byokConfigured = Object.keys(configuredMap).length;
        setProviderMasked(configuredMap);
        const kr = getDesktopKeyringState();
        setKeyringWarning(!kr.available ? kr.error : null);

        setWorkspaceStats({
          bookmarks,
          todosPending: todoStats.pending,
          todosDone: todoStats.completed,
          notes: notesCount,
          swarmChats,
          byokConfigured,
        });
      } catch {
        // ignore stats errors
      }
    };

    const loadDesktopState = async () => {
      try {
        const [settings, meta, startup] = await Promise.all([
          getAppSettings(),
          getAppMeta(),
          getStartupState(),
        ]);
        setAppSettings(settings);
        setThemeMode(settings.appearance.theme);
        setAccentColor(settings.appearance.accent_color || '#00df81');
        setAutoCheckUpdates(settings.updates.auto_check);
        setAppMeta(meta);
        setStartupEnabledState(startup.enabled);
        setStartupSupported(startup.supported);
        setStartupError(startup.error);
        setRunInBackground(Boolean(settings.background?.run_in_background));
      } catch {
        // ignore
      }
    };

    loadProfile();
    loadStats();
    void loadDesktopState();

    let isMounted = true;
    let previewUrl: string | null = null;

    const loadBackgroundSetting = async () => {
      try {
        const savedSetting = await db.settings.get(BACKGROUND_SETTING_KEY);
        const parsedSetting = savedSetting
          ? (JSON.parse(savedSetting.value) as StoredBackgroundSetting)
          : null;
        const legacyBg = localStorage.getItem('selectedBackground');
        const nextSetting = parsedSetting || toSelectedBackground(legacyBg || '/bg.png');

        if (!parsedSetting && legacyBg) {
          await db.settings.put({
            key: BACKGROUND_SETTING_KEY,
            value: JSON.stringify(nextSetting),
          });
        }

        if (nextSetting.source === 'custom') {
          const file = await db.files.get(nextSetting.fileKey || CUSTOM_WALLPAPER_KEY);
          if (file?.blob) {
            previewUrl = URL.createObjectURL(file.blob);
            if (isMounted) {
              setCustomPreviewUrl(previewUrl);
              setCustomMediaType(getMediaTypeFromMime(file.mimeType));
            }
          }
        }

        if (isMounted) {
          setSelectedBg(getSelectionId(nextSetting));
        }
      } catch (err) {
        console.error('Failed to load background setting:', err);
      }
    };

    loadBackgroundSetting();

    let unlistenUpdate: (() => void) | undefined;
    let unlistenProgress: (() => void) | undefined;
    if (isTauri()) {
      void listen<UpdateCheckResult>('prismspace-update-status', (evt) => {
        setUpdateCheck(evt.payload);
        if (evt.payload.error) setUpdateError(evt.payload.error);
      }).then((fn) => {
        unlistenUpdate = fn;
      });
      void listen<UpdateProgressEvent>('prismspace-update-progress', (evt) => {
        setUpdateProgress(evt.payload);
        if (evt.payload.phase === 'ready') {
          setDownloadingUpdate(false);
          setUpdateCheck((prev) => (prev ? { ...prev, downloaded: true } : prev));
        }
      }).then((fn) => {
        unlistenProgress = fn;
      });
    }

    return () => {
      isMounted = false;
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      unlistenUpdate?.();
      unlistenProgress?.();
    };
  }, []);

  const refreshProviderMasked = async () => {
    await syncDesktopProviderStatuses();
    const map = getConfiguredProvidersSnapshot();
    setProviderMasked(map);
    setWorkspaceStats((prev) => ({ ...prev, byokConfigured: Object.keys(map).length }));
    const kr = getDesktopKeyringState();
    setKeyringWarning(!kr.available ? kr.error : null);
  };

  const updateBusy = checkingUpdate || downloadingUpdate || installingUpdate;

  const handleThemeAndAccent = async (nextTheme: ThemeMode, nextAccent: string) => {
    setThemeMode(nextTheme);
    setAccentColor(nextAccent);
    const appearance = { theme: nextTheme, accent_color: nextAccent };
    applyAppearancePreferences(appearance);
    try {
      const updated = await updateAppSettings({ appearance });
      setAppSettings(updated);
    } catch {
      // ignore
    }
  };

  const handleStartupToggle = async (checked: boolean) => {
    if (updateBusy) return;
    setStartupBusy(true);
    setStartupError(null);
    try {
      const res = await setStartupEnabled(checked);
      setStartupEnabledState(res.enabled);
      setStartupSupported(res.supported);
      setStartupError(res.error);
      const updated = await updateAppSettings({ startup: { enabled: res.enabled } });
      setAppSettings(updated);
      toast.success(res.enabled ? 'Launch at startup enabled' : 'Launch at startup disabled');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed updating startup registration';
      setStartupError(msg);
      toast.error(msg);
      const actual = await getStartupState();
      setStartupEnabledState(actual.enabled);
    } finally {
      setStartupBusy(false);
    }
  };

  const handleRunInBackgroundToggle = async (checked: boolean) => {
    setRunInBackground(checked);
    try {
      const updated = await updateAppSettings({
        background: { run_in_background: checked },
      });
      setAppSettings(updated);
      toast.success(
        checked
          ? 'PrismSpace will stay in the system tray when closed'
          : 'Closing the window will quit PrismSpace',
      );
    } catch {
      toast.error('Could not save background preference');
    }
  };

  const handleAutoCheckUpdatesToggle = async (checked: boolean) => {
    if (updateBusy) {
      toast.error('Wait for the current update operation to finish first.');
      return;
    }
    setAutoCheckUpdates(checked);
    try {
      const curUpdates = appSettings?.updates ?? {
        auto_check: checked,
        last_check: null,
        dismissed_version: null,
      };
      const updated = await updateAppSettings({
        updates: { ...curUpdates, auto_check: checked },
      });
      setAppSettings(updated);
    } catch {
      toast.error('Could not save automatic update setting');
    }
  };

  const handleCheckUpdatesNow = async () => {
    if (updateBusy) return;
    setCheckingUpdate(true);
    setUpdateError(null);
    try {
      const res = await checkForAppUpdate(true);
      setUpdateCheck(res);
      if (res.error) setUpdateError(res.error);
      const latestSettings = await getAppSettings().catch(() => null);
      if (latestSettings) setAppSettings(latestSettings);
      if (res.available && res.version) {
        toast.success(`Update v${res.version} is available`);
      } else if (res.status === 'up_to_date') {
        toast.success('You are running the latest version');
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not check for updates';
      setUpdateError(msg);
      toast.error(msg);
    } finally {
      setCheckingUpdate(false);
    }
  };

  const handleDownloadUpdate = async () => {
    if (downloadingUpdate || installingUpdate) return;
    setUpdateError(null);
    setActiveWorkflowWarning(null);
    setDownloadingUpdate(true);
    try {
      const res = await downloadAppUpdate();
      setUpdateCheck(res);
      toast.success(`Update v${res.version} downloaded and verified`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Download failed';
      setUpdateError(msg);
      toast.error(msg);
    } finally {
      setDownloadingUpdate(false);
    }
  };

  const handleInstallUpdate = async (forceStop = false) => {
    setUpdateError(null);
    setInstallingUpdate(true);
    try {
      await installDownloadedUpdate(forceStop);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Update installation failed';
      if (msg.startsWith('ACTIVE_WORKFLOWS:')) {
        const parts = msg.split(':');
        setActiveWorkflowWarning(
          parts.slice(2).join(':') ||
            'Active AI workflows are running. Confirm stopping them to restart and install.',
        );
      } else {
        setUpdateError(msg);
        toast.error(msg);
      }
      setInstallingUpdate(false);
    }
  };

  const handleSaveProvider = async (providerId: string) => {
    const val = (providerInputs[providerId] || '').trim();
    if (!val) {
      toast.error('Enter an API key first');
      return;
    }
    setProviderBusy(providerId);
    try {
      await saveProviderApiKeyAsync(providerId, val);
      setProviderInputs((prev) => {
        const next = { ...prev };
        delete next[providerId];
        return next;
      });
      await refreshProviderMasked();
      toast.success('API key saved securely');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to store API key');
    } finally {
      setProviderBusy(null);
    }
  };

  const handleRemoveProvider = async (providerId: string) => {
    setProviderBusy(providerId);
    try {
      await removeProviderApiKeyAsync(providerId);
      setProviderTests((prev) => {
        const next = { ...prev };
        delete next[providerId];
        return next;
      });
      await refreshProviderMasked();
      toast.success('API key removed');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to remove API key');
    } finally {
      setProviderBusy(null);
    }
  };

  const handleTestProvider = async (providerId: string) => {
    const entered = (providerInputs[providerId] || '').trim();
    if (!entered && !providerMasked[providerId]) {
      toast.error('Enter or configure an API key first');
      return;
    }
    setProviderTests((prev) => ({ ...prev, [providerId]: { loading: true } }));
    try {
      const result = await verifyApiKey(providerId, entered || undefined);
      setProviderTests((prev) => ({ ...prev, [providerId]: { loading: false, result } }));
      if (result.valid) toast.success(result.message || 'Connection verified');
      else toast.error(result.error || 'Connection verification failed');
    } catch (err) {
      setProviderTests((prev) => ({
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

  const handleFormatChange = (format: '12' | '24') => {
    setClockFormat(format);
    localStorage.setItem('clockFormat', format);
    window.dispatchEvent(new CustomEvent('prism:clock-settings'));
  };

  const handleStyleChange = (style: ClockStyle) => {
    setClockStyle(style);
    localStorage.setItem('clockStyle', style);
    window.dispatchEvent(new CustomEvent('prism:clock-settings'));
  };

  const handleColorChange = (color: string) => {
    setClockColor(color);
    localStorage.setItem('clockColor', color);

    const newHistory = [color, ...colorHistory.filter((c) => c !== color)].slice(0, 8);
    setColorHistory(newHistory);
    localStorage.setItem('colorHistory', JSON.stringify(newHistory));

    window.dispatchEvent(new CustomEvent('prism:clock-settings'));
  };

  const clearColorHistory = () => {
    setColorHistory([]);
    localStorage.removeItem('colorHistory');
  };

  const handleWallpaperOpacityChange = (val: number) => {
    setWallpaperOpacity(val);
    localStorage.setItem('wallpaper_opacity', val.toString());
    window.dispatchEvent(new CustomEvent('prism:background-change'));
  };

  const handleDevtoolsOpacityChange = (val: number) => {
    setDevtoolsOpacity(val);
    localStorage.setItem('devtools_opacity', val.toString());
    window.dispatchEvent(new CustomEvent('prism:devtools-opacity-change'));
  };

  const handleBackgroundChange = async (bgPath: string) => {
    const background = backgrounds.find((item) => item.path === bgPath);
    const setting: StoredBackgroundSetting = background
      ? {
          source: 'static',
          mediaType: background.mediaType,
          path: background.path,
          name: background.name,
        }
      : toSelectedBackground(bgPath);

    setSelectedBg(getSelectionId(setting));
    localStorage.setItem('selectedBackground', bgPath);
    await db.settings.put({
      key: BACKGROUND_SETTING_KEY,
      value: JSON.stringify(setting),
    });
    window.dispatchEvent(new CustomEvent('prism:background-change'));
  };

  const handleCustomBackgroundSelect = async () => {
    const file = await db.files.get(CUSTOM_WALLPAPER_KEY);
    if (!file?.blob) return;

    const setting: StoredBackgroundSetting = {
      source: 'custom',
      mediaType: getMediaTypeFromMime(file.mimeType),
      fileKey: CUSTOM_WALLPAPER_KEY,
    };

    setSelectedBg('custom');
    localStorage.setItem('selectedBackground', 'custom');
    setCustomMediaType(setting.mediaType);
    await db.settings.put({
      key: BACKGROUND_SETTING_KEY,
      value: JSON.stringify(setting),
    });
    window.dispatchEvent(new CustomEvent('prism:background-change'));
  };

  const handleFileUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    setUploadError(null);
    if (!file.type.startsWith('image/') && !file.type.startsWith('video/')) {
      setUploadError('Please upload an image, GIF, or video file.');
      return;
    }

    if (file.size > 50 * 1024 * 1024) {
      setUploadError('File is too large. Please upload a file smaller than 50MB.');
      return;
    }

    try {
      await db.files.put({
        key: CUSTOM_WALLPAPER_KEY,
        blob: file,
        mimeType: file.type,
      });
      await db.settings.put({
        key: BACKGROUND_SETTING_KEY,
        value: JSON.stringify({
          source: 'custom',
          mediaType: getMediaTypeFromMime(file.type),
          fileKey: CUSTOM_WALLPAPER_KEY,
          name: file.name,
        } satisfies StoredBackgroundSetting),
      });

      localStorage.setItem('selectedBackground', 'custom');
      if (customPreviewUrl) URL.revokeObjectURL(customPreviewUrl);
      setCustomPreviewUrl(URL.createObjectURL(file));
      setCustomMediaType(getMediaTypeFromMime(file.type));
      setSelectedBg('custom');
      window.dispatchEvent(new CustomEvent('prism:background-change'));
    } catch (err) {
      console.error('Failed to save custom wallpaper:', err);
      setUploadError('Failed to save custom wallpaper.');
    }
  };

  const activeNav = navItems.find((n) => n.id === activeSection) || navItems[0];

  return (
    <motion.div
      data-translucent="true"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.18 }}
      className="fixed inset-0 z-[1000] flex items-center justify-center bg-black/75 p-2 backdrop-blur-md sm:p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label="Settings"
        data-motion-sensitive="true"
        initial={{ opacity: 0, scale: 0.94, y: 16 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        exit={{
          opacity: 0,
          scale: 0.96,
          y: 10,
          transition: { duration: 0.15, ease: [0.32, 0, 0.67, 0] },
        }}
        transition={{ type: 'spring', stiffness: 360, damping: 26, mass: 0.8 }}
        style={{ willChange: 'transform, opacity', backfaceVisibility: 'hidden' }}
        onClick={(e) => e.stopPropagation()}
        className="flex h-[min(88vh,720px)] w-full max-w-[960px] flex-col overflow-hidden rounded-2xl border border-white/[0.08] bg-[#0b0f17] text-slate-100 shadow-[0_32px_90px_rgba(0,0,0,0.75)] md:flex-row"
      >
        {/* ── Sidebar Navigation ── */}
        <aside className="flex w-full flex-shrink-0 flex-col border-b border-white/[0.07] bg-[#070a0f] px-3 py-3 md:w-[216px] md:border-b-0 md:border-r md:px-3.5 md:py-5">
          <div className="mb-2.5 flex items-center justify-between px-2 md:mb-6">
            <div className="flex items-center gap-2.5">
              <Image
                src="/Logo/new_logo_wide.png"
                alt="PrismSpace"
                width={116}
                height={28}
                priority
                className="h-[22px] w-auto object-contain"
              />
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close settings"
              className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white md:hidden"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <nav
            aria-label="Settings sections"
            className="flex flex-row gap-1 overflow-x-auto pb-0.5 md:flex-col md:overflow-visible"
            style={{ scrollbarWidth: 'none' }}
          >
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = activeSection === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveSection(item.id)}
                  aria-current={isActive ? 'page' : undefined}
                  className={`relative flex shrink-0 items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] font-medium transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81] ${
                    isActive
                      ? 'text-white'
                      : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-200'
                  }`}
                >
                  {isActive && (
                    <motion.div
                      layoutId="settings-nav-active"
                      transition={{ type: 'spring', stiffness: 460, damping: 32 }}
                      className="pointer-events-none absolute inset-0 rounded-lg bg-white/[0.07] ring-1 ring-inset ring-white/[0.08]"
                    />
                  )}
                  {isActive && (
                    <span
                      aria-hidden="true"
                      className="pointer-events-none absolute left-0 top-1/2 hidden h-4 w-[2px] -translate-y-1/2 rounded-full bg-[#00df81] md:block"
                    />
                  )}
                  <Icon
                    className={`relative z-10 h-4 w-4 shrink-0 transition-colors ${
                      isActive ? 'text-[#00df81]' : 'text-slate-500'
                    }`}
                  />
                  <span className="relative z-10 whitespace-nowrap">{item.label}</span>
                </button>
              );
            })}
          </nav>
        </aside>

        {/* ── Main Settings Pane ── */}
        <div className="flex min-w-0 flex-1 flex-col">
          {/* Persistent Section Header */}
          <header className="flex shrink-0 items-center justify-between border-b border-white/[0.07] px-5 py-4 md:px-7">
            <div className="min-w-0">
              <h2 className="text-[17px] font-semibold tracking-[-0.015em] text-white">
                {activeNav.label}
              </h2>
              <p className="mt-0.5 truncate text-xs text-slate-400">
                {activeNav.description}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              title="Close settings (Esc)"
              aria-label="Close settings"
              className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.07] bg-white/[0.03] text-slate-400 transition-colors hover:bg-white/[0.08] hover:text-white active:scale-95 cursor-pointer md:flex"
            >
              <X className="h-4 w-4" />
            </button>
          </header>

          {/* Scrollable Body */}
          <div
            ref={contentRef}
            className="custom-scrollbar flex-1 overflow-y-auto px-5 py-6 md:px-7"
          >
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={activeSection}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{
                  opacity: 0,
                  y: -6,
                  transition: { duration: 0.11, ease: [0.32, 0, 0.67, 0] },
                }}
                transition={{ type: 'spring', stiffness: 420, damping: 28, mass: 0.7 }}
                style={{ willChange: 'opacity, transform', backfaceVisibility: 'hidden' }}
              >
                {/* ═══════ GENERAL ═══════ */}
                {activeSection === 'general' && (
                  <div className="max-w-[640px] space-y-7">
                    {/* Startup & Updates Group */}
                    <section>
                      <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                        Application &amp; Startup
                      </h3>
                      <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
                        <div className="px-4 py-3.5">
                          <div className="flex items-center justify-between gap-4">
                            <div>
                              <div className="text-[13px] font-medium text-slate-100">
                                Launch PrismSpace at startup
                              </div>
                              <div className="mt-0.5 text-xs text-slate-400">
                                Automatically start when you sign in to your computer
                              </div>
                            </div>
                            <AppleSwitch
                              checked={startupEnabled}
                              disabled={startupBusy || !startupSupported || updateBusy}
                              onCheckedChange={(checked) => void handleStartupToggle(checked)}
                              size="sm"
                              aria-label="Launch PrismSpace at startup"
                            />
                          </div>
                          {startupError && (
                            <p className="mt-2 rounded-lg border border-amber-500/25 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
                              {startupError}
                            </p>
                          )}
                        </div>

                        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">
                              Run in background (System Tray)
                            </div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Keep PrismSpace in the tray for wake words and shortcuts.
                            </div>
                          </div>
                          <AppleSwitch
                            checked={runInBackground}
                            disabled={updateBusy}
                            onCheckedChange={(checked) => void handleRunInBackgroundToggle(checked)}
                            size="sm"
                            aria-label="Run in background"
                          />
                        </div>

                        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">
                              Automatically check for updates
                            </div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Periodically check GitHub Releases for signed updates
                            </div>
                          </div>
                          <AppleSwitch
                            checked={autoCheckUpdates}
                            disabled={updateBusy}
                            onCheckedChange={(checked) => void handleAutoCheckUpdatesToggle(checked)}
                            size="sm"
                            aria-label="Automatically check for updates"
                          />
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                          <div className="text-xs text-slate-400">
                            Version{' '}
                            <span className="font-mono font-semibold text-slate-100">
                              {appMeta?.version || '0.1.0'}
                            </span>
                            {appMeta?.installType && (
                              <span className="ml-2 font-mono text-[11px] uppercase text-slate-500">
                                · {appMeta.installType}
                              </span>
                            )}
                          </div>
                          <button
                            type="button"
                            disabled={updateBusy}
                            onClick={() => {
                              setActiveSection('updates');
                              void handleCheckUpdatesNow();
                            }}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 py-1.5 text-xs font-medium text-slate-100 hover:bg-white/[0.09] cursor-pointer disabled:opacity-50"
                          >
                            <RefreshCw className={`size-3.5 ${checkingUpdate ? 'animate-spin' : ''}`} />
                            Check for updates now
                          </button>
                        </div>
                      </div>
                    </section>

                    {/* Greetings & Quotes Group */}
                    <section>
                      <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                        Dashboard &amp; Greetings
                      </h3>
                      <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
                        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">
                              Show greeting header
                            </div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Display the daily greeting block above the clock
                            </div>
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

                        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">
                              Daily wisdom quote
                            </div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Show rotating quotes in the top-right corner on desktop
                            </div>
                          </div>
                          <AppleSwitch
                            checked={dynamicGreetings}
                            onCheckedChange={(checked) => {
                              setDynamicGreetings(checked);
                              localStorage.setItem('dynamicGreetings', checked.toString());
                              window.dispatchEvent(new CustomEvent('prism:greeting-settings'));
                            }}
                            size="sm"
                            aria-label="Daily wisdom quote"
                          />
                        </div>
                      </div>
                    </section>

                    {/* Local Workspace Summary */}
                    <section>
                      <div className="mb-2.5 flex items-center justify-between">
                        <h3 className="text-xs font-medium text-slate-400">
                          Local Workspace Data
                        </h3>
                        <span className="text-[11px] text-slate-500">
                          Stored in IndexedDB &amp; browser storage
                        </span>
                      </div>
                      <div className="grid grid-cols-2 divide-y divide-white/[0.06] overflow-hidden rounded-xl border border-white/[0.07] bg-white/[0.015] sm:grid-cols-3 sm:divide-y-0">
                        {[
                          { label: 'Bookmarks', value: workspaceStats.bookmarks },
                          { label: 'Pending tasks', value: workspaceStats.todosPending },
                          { label: 'Completed tasks', value: workspaceStats.todosDone },
                          { label: 'Notepad tabs', value: workspaceStats.notes },
                          { label: 'Swarm chats', value: workspaceStats.swarmChats },
                          { label: 'API keys active', value: `${workspaceStats.byokConfigured}/${BYOK_PROVIDERS.length}` },
                        ].map((item, idx) => (
                          <div
                            key={item.label}
                            className={`px-4 py-3 ${
                              idx % 3 !== 2 ? 'sm:border-r sm:border-white/[0.06]' : ''
                            } ${idx < 3 ? 'sm:border-b sm:border-white/[0.06]' : ''}`}
                          >
                            <div className="text-[11px] text-slate-400">{item.label}</div>
                            <div
                              className="mt-0.5 text-base font-semibold text-white"
                              style={{ fontVariantNumeric: 'tabular-nums' }}
                            >
                              {item.value}
                            </div>
                          </div>
                        ))}
                      </div>
                    </section>
                  </div>
                )}

                {/* ═══════ CLOCK ═══════ */}
                {activeSection === 'clock' && (
                  <div className="max-w-[660px] space-y-7">
                    {/* Live Preview Strip */}
                    <div className="flex items-center justify-between rounded-xl border border-white/[0.07] bg-[#070a0f] px-5 py-4">
                      <div>
                        <div className="text-xs font-medium text-slate-400">Live preview</div>
                        <div className="mt-0.5 text-[11px] text-slate-500">
                          {clockStyles.find((s) => s.value === clockStyle)?.name} · {clockFormat}-hour
                        </div>
                      </div>
                      <div
                        className={`text-4xl leading-none ${clockStyleClasses[clockStyle] || clockStyleClasses.default}`}
                        style={{ color: clockColor, fontVariantNumeric: 'tabular-nums' }}
                      >
                        {clockFormat === '12' ? '2:24' : '14:24'}
                      </div>
                    </div>

                    {/* Format & Color Group */}
                    <section>
                      <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                        Format &amp; Color
                      </h3>
                      <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
                        {/* Format Segmented Control */}
                        <div className="flex flex-wrap items-center justify-between gap-4 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">Time format</div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Applies to dashboard clock
                            </div>
                          </div>
                          <div
                            role="radiogroup"
                            aria-label="Time format"
                            className="inline-flex rounded-lg border border-white/[0.08] bg-black/40 p-0.5"
                          >
                            {(['12', '24'] as const).map((fmt) => {
                              const selected = clockFormat === fmt;
                              return (
                                <button
                                  key={fmt}
                                  type="button"
                                  role="radio"
                                  aria-checked={selected}
                                  onClick={() => handleFormatChange(fmt)}
                                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                                    selected
                                      ? 'bg-white/[0.12] text-white'
                                      : 'text-slate-400 hover:text-slate-200'
                                  }`}
                                >
                                  {fmt}-hour
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        {/* Color Picker Row */}
                        <div className="space-y-3 px-4 py-3.5">
                          <div className="flex flex-wrap items-center justify-between gap-3">
                            <div>
                              <div className="text-[13px] font-medium text-slate-100">Clock color</div>
                              <div className="mt-0.5 text-xs text-slate-400">
                                Choose a preset or enter any hex color
                              </div>
                            </div>

                            <div className="flex items-center gap-2">
                              <div className="flex items-center gap-1.5">
                                {PRESET_CLOCK_COLORS.map((preset) => {
                                  const active = clockColor.toLowerCase() === preset.toLowerCase();
                                  return (
                                    <button
                                      key={preset}
                                      type="button"
                                      onClick={() => handleColorChange(preset)}
                                      aria-label={`Set clock color ${preset}`}
                                      className={`h-6 w-6 rounded-full border transition-transform hover:scale-110 cursor-pointer ${
                                        active
                                          ? 'border-white ring-2 ring-[#00df81]/60'
                                          : 'border-white/20'
                                      }`}
                                      style={{ backgroundColor: preset }}
                                    />
                                  );
                                })}
                              </div>

                              <div className="mx-1 h-5 w-px bg-white/[0.08]" />

                              <label className="relative flex h-7 w-7 cursor-pointer items-center justify-center overflow-hidden rounded-md border border-white/15">
                                <input
                                  type="color"
                                  aria-label="Pick custom clock color"
                                  value={clockColor}
                                  onChange={(e) => handleColorChange(e.target.value)}
                                  className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                                />
                                <span
                                  className="h-full w-full"
                                  style={{ backgroundColor: clockColor }}
                                />
                              </label>

                              <input
                                type="text"
                                aria-label="Clock color hex code"
                                value={clockColor}
                                onChange={(e) => handleColorChange(e.target.value)}
                                maxLength={7}
                                placeholder="#ffffff"
                                className="w-[78px] rounded-md border border-white/[0.08] bg-black/40 px-2 py-1 font-mono text-xs text-slate-200 focus:border-[#00df81]/50 focus:outline-none"
                              />

                              <button
                                type="button"
                                onClick={() => handleColorChange('#ffffff')}
                                title="Reset to white"
                                aria-label="Reset clock color"
                                className="flex h-7 w-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.03] text-slate-400 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>

                          {colorHistory.length > 0 && (
                            <div className="flex items-center justify-between border-t border-white/[0.05] pt-2.5">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="mr-1 text-[11px] text-slate-500">Recent</span>
                                {colorHistory.map((color, i) => (
                                  <button
                                    key={`${color}-${i}`}
                                    type="button"
                                    onClick={() => handleColorChange(color)}
                                    title={color}
                                    aria-label={`Use recent color ${color}`}
                                    className="h-5 w-5 rounded border border-white/15 transition-transform hover:scale-110 cursor-pointer"
                                    style={{ backgroundColor: color }}
                                  />
                                ))}
                              </div>
                              <button
                                type="button"
                                onClick={clearColorHistory}
                                className="text-[11px] text-slate-500 transition-colors hover:text-slate-300 cursor-pointer"
                              >
                                Clear
                              </button>
                            </div>
                          )}
                        </div>
                      </div>
                    </section>

                    {/* Typography Grid */}
                    <section>
                      <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                        Typeface
                      </h3>
                      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                        {clockStyles.map((style) => {
                          const isSelected = clockStyle === style.value;
                          return (
                            <button
                              key={style.value}
                              type="button"
                              onClick={() => handleStyleChange(style.value)}
                              className={`group relative aspect-[16/10] overflow-hidden rounded-xl border text-left transition-all cursor-pointer ${
                                isSelected
                                  ? 'border-[#00df81] ring-1 ring-[#00df81]/40'
                                  : 'border-white/[0.08] hover:border-white/25'
                              }`}
                            >
                              <div className="pointer-events-none absolute inset-0">
                                <ClockPreview style={style.value} color={clockColor} />
                              </div>
                              {isSelected && (
                                <span className="absolute right-2 top-2 flex h-5 w-5 items-center justify-center rounded-full bg-[#00df81] text-[#06190e]">
                                  <Check className="h-3 w-3 stroke-[3]" />
                                </span>
                              )}
                              <div
                                className={`absolute inset-x-0 bottom-0 px-2.5 py-1.5 text-[11px] font-medium backdrop-blur-sm ${
                                  isSelected
                                    ? 'bg-black/75 text-[#00df81]'
                                    : 'bg-black/60 text-slate-300'
                                }`}
                              >
                                {style.name}
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    </section>
                  </div>
                )}

                {/* ═══════ APPEARANCE ═══════ */}
                {activeSection === 'appearance' && (
                  <div className="max-w-[660px] space-y-7">
                    {/* Theme & Accent */}
                    <section>
                      <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                        Theme &amp; Accent
                      </h3>
                      <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
                        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">Color theme</div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Match your system appearance or choose Dark / Light
                            </div>
                          </div>
                          <div className="inline-flex rounded-lg border border-white/[0.08] bg-black/40 p-0.5">
                            {(
                              [
                                { id: 'system', label: 'System', icon: Monitor },
                                { id: 'dark', label: 'Dark', icon: Moon },
                                { id: 'light', label: 'Light', icon: Sun },
                              ] as const
                            ).map((opt) => {
                              const Icon = opt.icon;
                              const active = themeMode === opt.id;
                              return (
                                <button
                                  key={opt.id}
                                  type="button"
                                  onClick={() => void handleThemeAndAccent(opt.id, accentColor)}
                                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                                    active
                                      ? 'bg-white/[0.12] text-white'
                                      : 'text-slate-400 hover:text-slate-200'
                                  }`}
                                >
                                  <Icon className="size-3.5" />
                                  {opt.label}
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                          <div>
                            <div className="text-[13px] font-medium text-slate-100">Accent color</div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              Highlights active navigation, switches, and focus borders
                            </div>
                          </div>
                          <div className="flex items-center gap-2">
                            {AVAILABLE_ACCENT_COLORS.map((preset) => {
                              const active = accentColor.toLowerCase() === preset.value.toLowerCase();
                              return (
                                <button
                                  key={preset.value}
                                  type="button"
                                  title={preset.name}
                                  aria-label={`Set accent ${preset.name}`}
                                  onClick={() => void handleThemeAndAccent(themeMode, preset.value)}
                                  className={`size-6 rounded-full border transition-transform hover:scale-110 cursor-pointer ${
                                    active ? 'border-white ring-2 ring-[#00df81]/60' : 'border-white/20'
                                  }`}
                                  style={{ backgroundColor: preset.value }}
                                />
                              );
                            })}
                          </div>
                        </div>
                      </div>
                    </section>

                    {/* Wallpaper Selection */}
                    <section>
                      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                        <h3 className="text-xs font-medium text-slate-400">
                          Wallpaper
                        </h3>
                        <label
                          htmlFor="wallpaperUpload"
                          className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/[0.09] bg-white/[0.04] px-2.5 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.08] hover:text-white"
                        >
                          <Upload className="h-3.5 w-3.5 text-slate-400" />
                          <span>Upload custom</span>
                          <input
                            type="file"
                            accept="image/*,image/gif,video/mp4,video/webm,video/ogg"
                            onChange={handleFileUpload}
                            className="hidden"
                            id="wallpaperUpload"
                          />
                        </label>
                      </div>

                      {uploadError && (
                        <p role="alert" className="mb-3 text-xs text-rose-400">
                          {uploadError}
                        </p>
                      )}

                      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 md:grid-cols-4">
                        {customPreviewUrl && (
                          <button
                            type="button"
                            onClick={handleCustomBackgroundSelect}
                            title="Custom wallpaper"
                            className={`relative aspect-video overflow-hidden rounded-xl border transition-all cursor-pointer ${
                              selectedBg === 'custom'
                                ? 'border-[#00df81] ring-1 ring-[#00df81]/40'
                                : 'border-white/[0.08] hover:border-white/25'
                            }`}
                          >
                            {customMediaType === 'video' ? (
                              <video
                                src={customPreviewUrl}
                                autoPlay
                                muted
                                loop
                                playsInline
                                className="h-full w-full object-cover"
                              />
                            ) : (
                              <Image
                                src={customPreviewUrl}
                                alt="Custom wallpaper"
                                width={160}
                                height={90}
                                unoptimized
                                className="h-full w-full object-cover"
                              />
                            )}
                            <span className="absolute left-1.5 top-1.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-medium text-[#00df81]">
                              Custom
                            </span>
                          </button>
                        )}
                        {backgrounds.map((bg) => {
                          const isSelected = selectedBg === bg.path;
                          return (
                            <button
                              key={bg.path}
                              type="button"
                              onClick={() => handleBackgroundChange(bg.path)}
                              title={bg.name}
                              className={`relative aspect-video overflow-hidden rounded-xl border transition-all cursor-pointer ${
                                isSelected
                                  ? 'border-[#00df81] ring-1 ring-[#00df81]/40'
                                  : 'border-white/[0.08] hover:border-white/25'
                              }`}
                            >
                              {bg.mediaType === 'video' ? (
                                <video
                                  src={bg.path}
                                  muted
                                  loop
                                  playsInline
                                  className="h-full w-full object-cover"
                                />
                              ) : (
                                <Image
                                  src={bg.path}
                                  alt={bg.name}
                                  width={160}
                                  height={90}
                                  className="h-full w-full object-cover"
                                />
                              )}
                              {isSelected && (
                                <span className="absolute right-1.5 top-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-[#00df81] text-[#06190e]">
                                  <Check className="h-2.5 w-2.5 stroke-[3]" />
                                </span>
                              )}
                            </button>
                          );
                        })}
                      </div>
                    </section>

                    {/* Opacity Controls */}
                    <section>
                      <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                        Surface Opacity
                      </h3>
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        <div className="rounded-xl border border-white/[0.07] bg-white/[0.015] p-4">
                          <div className="mb-3 flex items-center justify-between">
                            <div>
                              <div className="text-[13px] font-medium text-slate-100">
                                Wallpaper opacity
                              </div>
                              <div className="text-[11px] text-slate-400">
                                Dim background for higher contrast
                              </div>
                            </div>
                            <span
                              className="font-mono text-xs font-semibold text-slate-200"
                              style={{ fontVariantNumeric: 'tabular-nums' }}
                            >
                              {wallpaperOpacity}%
                            </span>
                          </div>
                          <div className="flex justify-center overflow-hidden">
                            <ExposureSlider
                              min={0}
                              max={100}
                              step={5}
                              value={wallpaperOpacity}
                              onChange={handleWallpaperOpacityChange}
                              accentColor="#00df81"
                              showIndicator={true}
                            />
                          </div>
                        </div>

                        <div className="rounded-xl border border-white/[0.07] bg-white/[0.015] p-4">
                          <div className="mb-3 flex items-center justify-between">
                            <div>
                              <div className="text-[13px] font-medium text-slate-100">
                                Panel opacity
                              </div>
                              <div className="text-[11px] text-slate-400">
                                DevTools &amp; drawer translucency
                              </div>
                            </div>
                            <span
                              className="font-mono text-xs font-semibold text-slate-200"
                              style={{ fontVariantNumeric: 'tabular-nums' }}
                            >
                              {devtoolsOpacity}%
                            </span>
                          </div>
                          <div className="flex justify-center overflow-hidden">
                            <ExposureSlider
                              min={10}
                              max={100}
                              step={5}
                              value={devtoolsOpacity}
                              onChange={handleDevtoolsOpacityChange}
                              accentColor="#00df81"
                              showIndicator={true}
                            />
                          </div>
                        </div>
                      </div>
                    </section>
                  </div>
                )}

                {/* ═══════ SEARCH ENGINE (OBSCURA) ═══════ */}
                {activeSection === 'search' && (
                  <div className="max-w-[680px]">
                    {appSettings ? (
                      <SearchSettingsPanel
                        settings={appSettings}
                        onSettingsUpdated={setAppSettings}
                      />
                    ) : (
                      <div className="flex items-center gap-2 text-xs text-slate-400">
                        <Loader2 className="size-4 animate-spin" />
                        Loading search settings…
                      </div>
                    )}
                  </div>
                )}

                {/* ═══════ AI PROVIDERS (CLOUD BYOK) ═══════ */}
                {activeSection === 'providers' && (
                  <div className="max-w-[680px] space-y-5">
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-white/[0.02] px-4 py-3 text-xs text-slate-300">
                      <span>
                        <strong className="text-white">Cloud API Providers</strong> require BYOK credentials and send prompts over the internet. Looking for key-free local inference?
                      </span>
                      <button
                        type="button"
                        onClick={() => setActiveSection('ollama')}
                        className="inline-flex items-center gap-1 rounded-lg bg-[#00df81]/15 px-2.5 py-1 font-medium text-[#00df81] hover:bg-[#00df81]/25 cursor-pointer"
                      >
                        <Cpu className="size-3.5" />
                        Configure Local Ollama
                      </button>
                    </div>

                    {keyringWarning && (
                      <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
                        {keyringWarning}
                      </div>
                    )}

                    <div className="rounded-xl border border-white/[0.07] bg-white/[0.015] divide-y divide-white/[0.06]">
                      {BYOK_PROVIDERS.map((prov) => {
                        const masked = providerMasked[prov.id];
                        const configured = Boolean(masked);
                        const busy = providerBusy === prov.id;
                        const testState = providerTests[prov.id];

                        return (
                          <div key={prov.id} className="space-y-3 p-4">
                            <div className="flex flex-wrap items-start justify-between gap-3">
                              <div className="flex items-start gap-3">
                                <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                                  {getProviderIcon(prov.id)}
                                </div>
                                <div>
                                  <div className="flex flex-wrap items-center gap-2">
                                    <span className="text-[13px] font-semibold text-white">
                                      {prov.name}
                                    </span>
                                    {configured ? (
                                      <span className="inline-flex items-center gap-1 rounded-md bg-[#00df81]/15 px-2 py-0.5 font-mono text-[10.5px] text-[#00df81]">
                                        <CheckCircle2 className="size-3" />
                                        {masked}
                                      </span>
                                    ) : (
                                      <span className="rounded-md bg-white/[0.06] px-2 py-0.5 font-mono text-[10.5px] text-slate-400">
                                        Not configured
                                      </span>
                                    )}
                                  </div>
                                  <p className="mt-0.5 text-xs text-slate-400">{prov.description}</p>
                                </div>
                              </div>

                              <button
                                type="button"
                                onClick={() => void openExternalUrl(prov.docUrl)}
                                className="inline-flex items-center gap-1 text-xs text-[#00df81] hover:underline cursor-pointer"
                              >
                                API Keys
                                <ExternalLink className="size-3" />
                              </button>
                            </div>

                            <div className="flex flex-wrap items-center gap-2">
                              <div className="relative min-w-[220px] flex-1">
                                <input
                                  type={providerVisible[prov.id] ? 'text' : 'password'}
                                  value={providerInputs[prov.id] || ''}
                                  onChange={(e) =>
                                    setProviderInputs((prev) => ({
                                      ...prev,
                                      [prov.id]: e.target.value,
                                    }))
                                  }
                                  placeholder={
                                    configured
                                      ? `Replace existing key (${masked})`
                                      : prov.placeholder
                                  }
                                  className="h-9 w-full rounded-lg border border-white/[0.1] bg-black/40 px-3 pr-9 font-mono text-xs text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none"
                                />
                                <button
                                  type="button"
                                  onClick={() =>
                                    setProviderVisible((prev) => ({
                                      ...prev,
                                      [prov.id]: !prev[prov.id],
                                    }))
                                  }
                                  aria-label={providerVisible[prov.id] ? 'Hide key' : 'Show key'}
                                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white cursor-pointer"
                                >
                                  {providerVisible[prov.id] ? (
                                    <EyeOff className="size-3.5" />
                                  ) : (
                                    <Eye className="size-3.5" />
                                  )}
                                </button>
                              </div>

                              <button
                                type="button"
                                disabled={testState?.loading || busy}
                                onClick={() => void handleTestProvider(prov.id)}
                                className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:bg-white/[0.09] cursor-pointer disabled:opacity-50"
                              >
                                {testState?.loading ? (
                                  <Loader2 className="size-3.5 animate-spin text-[#00df81]" />
                                ) : (
                                  <Zap className="size-3.5 text-[#38bdf8]" />
                                )}
                                Test connection
                              </button>

                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void handleSaveProvider(prov.id)}
                                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#00df81] px-3.5 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                              >
                                <Check className="size-3.5" />
                                {configured ? 'Replace' : 'Add'}
                              </button>

                              {configured && (
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => void handleRemoveProvider(prov.id)}
                                  className="inline-flex h-9 items-center gap-1 rounded-lg border border-rose-500/25 bg-rose-500/10 px-2.5 text-xs text-rose-300 hover:bg-rose-500/20 cursor-pointer disabled:opacity-50"
                                >
                                  <Trash2 className="size-3.5" />
                                  Remove
                                </button>
                              )}
                            </div>

                            {testState?.result && (
                              <p
                                className={`text-xs ${
                                  testState.result.valid ? 'text-[#00df81]' : 'text-rose-300'
                                }`}
                              >
                                {testState.result.valid
                                  ? testState.result.message
                                  : testState.result.error}
                              </p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {/* ═══════ LOCAL AI (OLLAMA) ═══════ */}
                {activeSection === 'ollama' && (
                  <div className="max-w-[680px]">
                    {appSettings ? (
                      <OllamaSettingsPanel
                        settings={appSettings}
                        onSettingsUpdated={setAppSettings}
                      />
                    ) : (
                      <div className="flex items-center gap-2 text-xs text-slate-400">
                        <Loader2 className="size-4 animate-spin" />
                        Loading Ollama settings…
                      </div>
                    )}
                  </div>
                )}

                {/* ═══════ VOICE ASSISTANT (SHERPA-ONNX) ═══════ */}
                {activeSection === 'voice' && (
                  <div className="max-w-[680px]">
                    {appSettings ? (
                      <VoiceSettingsPanel
                        settings={appSettings}
                        onSettingsUpdated={setAppSettings}
                      />
                    ) : (
                      <div className="flex items-center gap-2 text-xs text-slate-400">
                        <Loader2 className="size-4 animate-spin" />
                        Loading Voice settings…
                      </div>
                    )}
                  </div>
                )}

                {/* ═══════ DECISION ENGINE (TYPED ROUTING & OPTIONAL LAYA) ═══════ */}
                {activeSection === 'decision' && (
                  <div className="max-w-[680px]">
                    {appSettings ? (
                      <DecisionEngineSettingsPanel
                        settings={appSettings}
                        onSettingsUpdated={setAppSettings}
                      />
                    ) : (
                      <div className="flex items-center gap-2 text-xs text-slate-400">
                        <Loader2 className="size-4 animate-spin" />
                        Loading decision engine settings…
                      </div>
                    )}
                  </div>
                )}

                {/* ═══════ UPDATES ═══════ */}
                {activeSection === 'updates' && (
                  <div className="max-w-[640px] space-y-6">
                    <section className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
                      <div className="flex items-center justify-between gap-4 px-4 py-3.5">
                        <div>
                          <div className="text-[13px] font-medium text-slate-100">
                            Automatically check for updates
                          </div>
                          <div className="mt-0.5 text-xs text-slate-400">
                            Checks GitHub Releases every 24 hours without automatically installing
                          </div>
                        </div>
                        <AppleSwitch
                          checked={autoCheckUpdates}
                          disabled={updateBusy}
                          onCheckedChange={(checked) => void handleAutoCheckUpdatesToggle(checked)}
                          size="sm"
                          aria-label="Automatically check for updates"
                        />
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                        <div className="space-y-0.5">
                          <div className="text-[13px] font-medium text-slate-100">
                            Installed Version: <span className="font-mono">{appMeta?.version || '0.1.0'}</span>
                          </div>
                          <div className="text-xs text-slate-400">
                            Package: <span className="font-mono uppercase">{appMeta?.installType || 'web'}</span>
                            {appSettings?.updates.last_check && (
                              <span>
                                {' '}
                                · Last checked {new Date(appSettings.updates.last_check).toLocaleString()}
                              </span>
                            )}
                          </div>
                        </div>
                        <button
                          type="button"
                          disabled={updateBusy}
                          onClick={() => void handleCheckUpdatesNow()}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-3.5 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                        >
                          <RefreshCw className={`size-3.5 ${checkingUpdate ? 'animate-spin' : ''}`} />
                          {checkingUpdate ? 'Checking…' : 'Check for Updates Now'}
                        </button>
                      </div>
                    </section>

                    {updateError && (
                      <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-xs text-rose-200 space-y-2">
                        <p>{updateError}</p>
                        <button
                          type="button"
                          onClick={() => void openExternalUrl(updateCheck?.releaseUrl || appMeta?.releasesUrl || 'https://github.com/Prismaibrowser/prismspace-pc/releases')}
                          className="inline-flex items-center gap-1 text-[#00df81] hover:underline cursor-pointer"
                        >
                          Open GitHub Releases
                          <ExternalLink className="size-3" />
                        </button>
                      </div>
                    )}

                    {updateCheck?.status === 'up_to_date' && !updateError && (
                      <div className="flex items-center gap-2.5 rounded-xl border border-[#00df81]/25 bg-[#00df81]/10 px-4 py-3 text-xs text-[#00df81]">
                        <CheckCircle2 className="size-4 shrink-0" />
                        <span>PrismSpace {updateCheck.currentVersion} is up to date.</span>
                      </div>
                    )}

                    {updateCheck?.available && updateCheck.version && (
                      <section className="space-y-4 rounded-xl border border-white/[0.1] bg-white/[0.025] p-5">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div>
                            <div className="text-sm font-semibold text-white">
                              PrismSpace {updateCheck.version} Available
                            </div>
                            <div className="mt-0.5 text-xs text-slate-400">
                              {(() => {
                                const published = formatReleaseDate(updateCheck.date);
                                return published ? `Published ${published}` : 'Signed GitHub Release';
                              })()}
                              {updateCheck.target ? ` · Target ${updateCheck.target}` : ''}
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => void openExternalUrl(updateCheck.releaseUrl)}
                            className="inline-flex items-center gap-1 text-xs text-[#00df81] hover:underline cursor-pointer"
                          >
                            GitHub Release
                            <ExternalLink className="size-3" />
                          </button>
                        </div>

                        <div className="max-h-52 overflow-y-auto rounded-lg bg-black/30 p-3.5">
                          <ReleaseNotesView
                            notes={updateCheck.body}
                            emptyText="No release notes provided."
                          />
                        </div>

                        {(downloadingUpdate || updateProgress?.phase === 'downloading' || updateProgress?.phase === 'verifying' || updateProgress?.phase === 'installing') && (
                          <div className="space-y-1.5">
                            <div className="flex justify-between text-xs text-slate-300">
                              <span>
                                {updateProgress?.phase === 'verifying'
                                  ? 'Verifying signature…'
                                  : updateProgress?.phase === 'installing'
                                  ? 'Installing update…'
                                  : 'Downloading update…'}
                              </span>
                              <span className="font-mono tabular-nums">
                                {updateProgress?.percent != null ? `${updateProgress.percent}%` : ''}
                              </span>
                            </div>
                            <div className="h-2 w-full overflow-hidden rounded-full bg-white/[0.08]">
                              <div
                                className="h-full rounded-full bg-[#00df81] transition-all duration-150"
                                style={{ width: `${updateProgress?.percent ?? 15}%` }}
                              />
                            </div>
                          </div>
                        )}

                        {activeWorkflowWarning && (
                          <div className="space-y-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
                            <div className="flex items-start gap-2">
                              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                              <span>{activeWorkflowWarning}</span>
                            </div>
                            <div className="flex justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => setActiveWorkflowWarning(null)}
                                className="rounded-md bg-white/[0.08] px-2.5 py-1 text-xs text-white cursor-pointer"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleInstallUpdate(true)}
                                className="rounded-md bg-amber-400 px-3 py-1 text-xs font-semibold text-black cursor-pointer"
                              >
                                Stop Workflows &amp; Install
                              </button>
                            </div>
                          </div>
                        )}

                        <div className="flex flex-wrap items-center gap-2.5">
                          {!updateCheck.downloaded ? (
                            <button
                              type="button"
                              disabled={downloadingUpdate || installingUpdate}
                              onClick={() => void handleDownloadUpdate()}
                              className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-4 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                            >
                              <Download className="size-3.5" />
                              {downloadingUpdate ? 'Downloading…' : 'Download Update'}
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={installingUpdate}
                              onClick={() => void handleInstallUpdate(false)}
                              className="inline-flex items-center gap-1.5 rounded-lg bg-[#00df81] px-4 py-2 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
                            >
                              <RotateCcw className="size-3.5" />
                              {installingUpdate ? 'Installing & Restarting…' : 'Restart to Update'}
                            </button>
                          )}
                        </div>
                      </section>
                    )}
                  </div>
                )}

                {/* ═══════ PROFILE ═══════ */}
                {activeSection === 'profile' && (
                  <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[1fr_320px]">
                    {/* Left Column: Form */}
                    <div className="space-y-6">
                      {/* Identity */}
                      <section>
                        <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                          Identity
                        </h3>
                        <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
                          {/* Avatar */}
                          <div className="flex items-center gap-4 px-4 py-4">
                            <AvatarPicker
                              currentAvatar={avatar}
                              onAvatarChange={async (newAvatar) => {
                                setAvatar(newAvatar);
                                setCardAvatarUrl('');
                                await db.user_profile.update('current', {
                                  avatar: newAvatar,
                                  updatedAt: new Date(),
                                });
                              }}
                            />
                            <div className="min-w-0 flex-1">
                              <div className="text-[13px] font-medium text-slate-100">
                                Profile avatar
                              </div>
                              <p className="mt-0.5 mb-2.5 text-xs text-slate-400">
                                Click the avatar to choose a preset or emoji, or upload a badge photo.
                              </p>
                              <div className="flex flex-wrap items-center gap-2">
                                <label
                                  htmlFor="profile-card-img-upload"
                                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/[0.09] bg-white/[0.04] px-2.5 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.08]"
                                >
                                  <Upload className="h-3.5 w-3.5 text-slate-400" />
                                  <span>Upload badge photo</span>
                                  <input
                                    id="profile-card-img-upload"
                                    type="file"
                                    accept="image/*"
                                    className="hidden"
                                    onChange={(e) => {
                                      const file = e.target.files?.[0];
                                      if (!file) return;
                                      const reader = new FileReader();
                                      reader.onload = (ev) => {
                                        setCardAvatarUrl(ev.target?.result as string);
                                      };
                                      reader.readAsDataURL(file);
                                    }}
                                  />
                                </label>
                                {cardAvatarUrl && (
                                  <button
                                    type="button"
                                    onClick={() => setCardAvatarUrl('')}
                                    className="text-xs text-slate-400 transition-colors hover:text-rose-400 cursor-pointer"
                                  >
                                    Remove photo
                                  </button>
                                )}
                              </div>
                            </div>
                          </div>

                          {/* Display Name */}
                          <div className="px-4 py-3.5">
                            <label className="mb-1.5 block text-xs font-medium text-slate-300">
                              Display name
                            </label>
                            <div className="flex items-center gap-2">
                              {isEditingUsername ? (
                                <>
                                  <input
                                    type="text"
                                    value={tempUsername}
                                    onChange={(e) => setTempUsername(e.target.value)}
                                    onKeyDown={async (e) => {
                                      if (e.key === 'Enter') {
                                        const trimmed = tempUsername.trim();
                                        if (trimmed) {
                                          setUsername(trimmed);
                                          await db.user_profile.update('current', {
                                            username: trimmed,
                                            updatedAt: new Date(),
                                          });
                                          setIsEditingUsername(false);
                                        }
                                      } else if (e.key === 'Escape') {
                                        setIsEditingUsername(false);
                                      }
                                    }}
                                    placeholder="Enter display name"
                                    autoFocus
                                    className="flex-1 rounded-lg border border-white/15 bg-black/40 px-3 py-1.5 text-[13px] text-white outline-none focus:border-[#00df81]"
                                  />
                                  <button
                                    type="button"
                                    onClick={async () => {
                                      const t = tempUsername.trim();
                                      if (t) {
                                        setUsername(t);
                                        await db.user_profile.update('current', {
                                          username: t,
                                          updatedAt: new Date(),
                                        });
                                        setIsEditingUsername(false);
                                      }
                                    }}
                                    className="rounded-lg bg-[#00df81] px-3 py-1.5 text-xs font-semibold text-[#06190e] transition-opacity hover:opacity-90 cursor-pointer"
                                  >
                                    Save
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setIsEditingUsername(false)}
                                    className="rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    Cancel
                                  </button>
                                </>
                              ) : (
                                <>
                                  <div className="flex-1 rounded-lg border border-white/[0.07] bg-black/30 px-3 py-1.5 text-[13px] text-slate-100">
                                    {username}
                                  </div>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setTempUsername(username);
                                      setIsEditingUsername(true);
                                    }}
                                    className="rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    Edit
                                  </button>
                                </>
                              )}
                            </div>
                          </div>
                        </div>
                      </section>

                      {/* Badge Details */}
                      <section>
                        <h3 className="mb-2.5 text-xs font-medium text-slate-400">
                          Badge Details
                        </h3>
                        <div className="space-y-3.5 rounded-xl border border-white/[0.07] bg-white/[0.015] p-4">
                          <div>
                            <label htmlFor="sm-handle" className="mb-1.5 block text-xs font-medium text-slate-300">
                              Handle
                            </label>
                            <div className="flex items-center overflow-hidden rounded-lg border border-white/[0.09] bg-black/40 focus-within:border-[#00df81]">
                              <span className="border-r border-white/[0.07] px-2.5 py-1.5 font-mono text-xs text-slate-500">
                                @
                              </span>
                              <input
                                id="sm-handle"
                                type="text"
                                value={cardHandle}
                                placeholder={username.toLowerCase().replace(/\s+/g, '')}
                                onChange={(e) => {
                                  const next = e.target.value.replace(/\s+/g, '').toLowerCase();
                                  setCardHandle(next);
                                  localStorage.setItem('profile_card_handle', next);
                                }}
                                className="flex-1 bg-transparent px-3 py-1.5 text-[13px] text-white outline-none placeholder:text-slate-600"
                              />
                            </div>
                          </div>

                          <div>
                            <label htmlFor="sm-title" className="mb-1.5 block text-xs font-medium text-slate-300">
                              Role
                            </label>
                            <input
                              id="sm-title"
                              type="text"
                              value={cardTitle}
                              onChange={(e) => {
                                setCardTitle(e.target.value);
                                localStorage.setItem('profile_card_title', e.target.value);
                              }}
                              placeholder="e.g. Software Engineer"
                              className="w-full rounded-lg border border-white/[0.09] bg-black/40 px-3 py-1.5 text-[13px] text-white outline-none placeholder:text-slate-600 focus:border-[#00df81]"
                            />
                          </div>

                          <div>
                            <label htmlFor="sm-tagline" className="mb-1.5 block text-xs font-medium text-slate-300">
                              Tagline
                            </label>
                            <input
                              id="sm-tagline"
                              type="text"
                              value={cardTagline}
                              onChange={(e) => {
                                setCardTagline(e.target.value);
                                localStorage.setItem('profile_card_tagline', e.target.value);
                              }}
                              placeholder="e.g. You code it. Now orchestrate."
                              className="w-full rounded-lg border border-white/[0.09] bg-black/40 px-3 py-1.5 text-[13px] text-white outline-none placeholder:text-slate-600 focus:border-[#00df81]"
                            />
                          </div>
                        </div>
                      </section>

                      {/* Skills & Tags */}
                      <section>
                        <div className="mb-2.5 flex items-center justify-between">
                          <h3 className="text-xs font-medium text-slate-400">
                            Skills &amp; Tags
                          </h3>
                          <span className="font-mono text-[11px] text-slate-500">
                            {cardTags.length}/8
                          </span>
                        </div>
                        <div className="space-y-3 rounded-xl border border-white/[0.07] bg-white/[0.015] p-4">
                          <div className="flex flex-wrap gap-1.5">
                            {cardTags.map((tag) => (
                              <span
                                key={tag}
                                className="inline-flex items-center gap-1.5 rounded-md border border-white/10 bg-white/[0.05] px-2.5 py-1 text-xs text-slate-200"
                              >
                                <span className="text-[#00df81]">#</span>
                                {tag}
                                <button
                                  type="button"
                                  onClick={() => handleRemoveTag(tag)}
                                  title={`Remove ${tag}`}
                                  aria-label={`Remove ${tag}`}
                                  className="ml-0.5 text-slate-400 transition-colors hover:text-rose-400 cursor-pointer"
                                >
                                  <X className="h-3 w-3" />
                                </button>
                              </span>
                            ))}
                            {cardTags.length === 0 && (
                              <span className="text-xs text-slate-500">
                                No tags added yet.
                              </span>
                            )}
                          </div>

                          <div className="flex gap-2">
                            <input
                              type="text"
                              value={newTagInput}
                              onChange={(e) => setNewTagInput(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') {
                                  e.preventDefault();
                                  handleAddTag(newTagInput);
                                }
                              }}
                              placeholder="Add a skill (e.g. Rust, UI/UX)…"
                              maxLength={20}
                              className="flex-1 rounded-lg border border-white/[0.09] bg-black/40 px-3 py-1.5 text-xs text-white outline-none placeholder:text-slate-600 focus:border-[#00df81]"
                            />
                            <button
                              type="button"
                              onClick={() => handleAddTag(newTagInput)}
                              disabled={!newTagInput.trim() || cardTags.length >= 8}
                              className="inline-flex items-center gap-1 rounded-lg bg-[#00df81] px-3 py-1.5 text-xs font-semibold text-[#06190e] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                            >
                              <Plus className="h-3.5 w-3.5" />
                              Add
                            </button>
                          </div>

                          <div className="flex flex-wrap gap-1.5 pt-0.5">
                            {['React', 'Next.js', 'TypeScript', 'AI/ML', 'Full-stack', 'Python', 'Cybersecurity', 'Rust', 'UI/UX', 'Cloud']
                              .filter((s) => !cardTags.some((t) => t.toLowerCase() === s.toLowerCase()))
                              .map((suggestion) => (
                                <button
                                  key={suggestion}
                                  type="button"
                                  onClick={() => handleAddTag(suggestion)}
                                  className="rounded-md border border-dashed border-white/15 px-2 py-0.5 text-[11px] text-slate-400 transition-colors hover:border-[#00df81]/50 hover:text-[#00df81] cursor-pointer"
                                >
                                  + {suggestion}
                                </button>
                              ))}
                          </div>
                        </div>
                      </section>

                      {/* Metadata */}
                      <section className="flex items-center justify-between rounded-xl border border-white/[0.07] bg-white/[0.015] px-4 py-3 text-xs text-slate-400">
                        <span>Created {profileDates.created}</span>
                        <span>Updated {profileDates.updated}</span>
                      </section>
                    </div>

                    {/* Right Column: Live Interactive ID Badge Preview */}
                    <div className="flex flex-col lg:sticky lg:top-0">
                      <div className="mb-2 flex items-center justify-between text-xs text-slate-400">
                        <span>ID Badge Preview</span>
                      </div>
                      <div className="flex min-h-[420px] w-full items-center justify-center rounded-xl border border-white/[0.08] bg-[#070a0f] p-4">
                        <ProfileCardErrorBoundary fallbackName={username || 'User'}>
                          <ProfileCard
                            avatarUrl={resolvedCardAvatar}
                            name={username}
                            title={cardTitle}
                            tagline={cardTagline}
                            handle={resolvedCardHandle}
                            skills={cardTags}
                            links={[]}
                            stats={[
                              { label: 'Tasks Done', value: workspaceStats.todosDone },
                              { label: 'Notes', value: workspaceStats.notes },
                              { label: 'Bookmarks', value: workspaceStats.bookmarks },
                            ]}
                          />
                        </ProfileCardErrorBoundary>
                      </div>
                    </div>
                  </div>
                )}
              </motion.div>
            </AnimatePresence>
          </div>
        </div>
      </motion.div>
    </motion.div>
  );
}
