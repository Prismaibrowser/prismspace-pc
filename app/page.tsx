/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useState, useEffect } from 'react';
import { usePostHog } from '@posthog/react';
import dynamic from 'next/dynamic';
import { AnimatePresence } from 'motion/react';
import { isTauri } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { MainContainer } from '@/components/MainContainer';
import { DevSpace } from '@/components/DevSpace';
import { TopLogo } from '@/components/TopLogo';
import { TopQuote } from '@/components/TopQuote';
import { QuickActions } from '@/components/QuickActions';
import { UpdateManagerUI } from '@/components/UpdateManagerUI';
import { usePanelManager } from '@/components/use-panel-manager';
import { getAppSettings, type AppSettings } from '@/lib/desktop-settings';
import { showPrismAssistant } from '@/lib/prism-assistant';
import { getWakeWordStatus, stopWakeWordListener, type WakeWordStatus } from '@/lib/voice-client';

const OnboardingWizard = dynamic(
  () => import('@/components/OnboardingWizard').then((module) => module.OnboardingWizard),
  { ssr: false },
);

const SettingsModal = dynamic(
  () => import('@/components/SettingsModal').then((module) => module.SettingsModal),
  { ssr: false },
);

const PanelManager = dynamic(
  () => import('@/components/PanelManager').then((module) => module.PanelManager),
  { ssr: false },
);

const PrismFloatingAssistant = dynamic(
  () =>
    import('@/components/PrismFloatingAssistant').then(
      (module) => module.PrismFloatingAssistant,
    ),
  { ssr: false },
);

const MediaPlayerDock = dynamic(
  () => import('@/components/MediaPlayerDock').then((module) => module.MediaPlayerDock),
  { ssr: false },
);

export default function Home() {
  const posthog = usePostHog();
  const [showSettings, setShowSettings] = useState(false);
  const [settingsSection, setSettingsSection] = useState<'general' | 'clock' | 'appearance' | 'providers' | 'ollama' | 'voice' | 'decision' | 'updates' | 'profile' | undefined>(undefined);
  const [onboardingSettings, setOnboardingSettings] = useState<AppSettings | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [showWebPrism, setShowWebPrism] = useState(false);
  const [wakeStatus, setWakeStatus] = useState<WakeWordStatus | null>(null);
  const { activePanel, openPanel, closePanel } = usePanelManager();

  useEffect(() => {
    let mounted = true;
    void getAppSettings()
      .then((settings) => {
        if (!mounted) return;
        setOnboardingSettings(settings);
        if (!settings.onboarding.completed) {
          setShowOnboarding(true);
        }
        if (settings.voice?.enabled && settings.voice?.wake_word_enabled) {
          void getWakeWordStatus()
            .then((st) => {
              if (mounted) setWakeStatus(st);
            })
            .catch(() => {});
        }
      })
      .catch(() => {});
    return () => {
      mounted = false;
    };
  }, []);

  // Web-mode SSE wake-word listener (desktop Tauri handles this via native tray/event bridge)
  useEffect(() => {
    if (
      isTauri() ||
      !onboardingSettings?.voice?.enabled ||
      !onboardingSettings?.voice?.wake_word_enabled
    ) {
      return;
    }
    const es = new EventSource('/api/agent-swarm/voice/wake/events');
    es.onmessage = (msg) => {
      try {
        const ev = JSON.parse(msg.data) as { event?: string; status?: WakeWordStatus };
        if (ev.event === 'wake_detected') {
          void showPrismAssistant('wake');
        } else if (ev.event === 'status' && ev.status) {
          setWakeStatus(ev.status);
        }
      } catch {
        // ignore keepalive / malformed chunk
      }
    };
    return () => {
      es.close();
    };
  }, [onboardingSettings?.voice?.enabled, onboardingSettings?.voice?.wake_word_enabled]);

  // Handle Google OAuth result (redirected back from /api/auth/google/callback)
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const uid = q.get('gmail_user_id');
    const email = q.get('gmail_email');
    const error = q.get('gmail_error');
    if (uid) {
      localStorage.setItem('prism_gmail_user_id', uid);
      if (email) {
        localStorage.setItem('prism_gmail_email', email);
      }
    }
    if (error || uid) window.history.replaceState({}, '', window.location.pathname);
  }, []);

  // Open Agent Swarm panel, Settings modal, or Prism assistant from custom/Tauri events
  useEffect(() => {
    const handler = () => openPanel('agent-swarm');
    const settingsHandler = (evt: Event) => {
      const detail = (evt as CustomEvent<{ section?: typeof settingsSection }>).detail;
      setSettingsSection(detail?.section);
      setShowSettings(true);
    };
    const settingsUpdatedHandler = (evt: Event) => {
      const next = (evt as CustomEvent<AppSettings>).detail;
      if (next) setOnboardingSettings(next);
    };
    const webPrismActivate = () => {
      if (!isTauri()) setShowWebPrism(true);
    };
    const webPrismDeactivate = () => {
      if (!isTauri()) setShowWebPrism(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.code === 'Space') {
        e.preventDefault();
        void showPrismAssistant('shortcut');
      }
    };

    window.addEventListener('prism:open-agent-swarm', handler);
    window.addEventListener('prism:open-settings', settingsHandler);
    window.addEventListener('prism:settings-updated', settingsUpdatedHandler);
    window.addEventListener('prism:assistant-activated', webPrismActivate);
    window.addEventListener('prism:assistant-deactivated', webPrismDeactivate);
    window.addEventListener('keydown', onKeyDown);

    let unlistenNav: (() => void) | null = null;
    let unlistenOpenSettings: (() => void) | null = null;
    let unlistenWakeStatus: (() => void) | null = null;
    let unlistenTauriSettings: (() => void) | null = null;

    if (isTauri()) {
      void listen<Record<string, unknown>>('prism:navigate-agent', (ev) => {
        try {
          sessionStorage.setItem(
            'prism_pending_agent_handoff',
            JSON.stringify(ev.payload || {}),
          );
        } catch {
          // ignore
        }
        openPanel('agent-swarm');
        window.dispatchEvent(
          new CustomEvent('prism:navigate-agent', { detail: ev.payload }),
        );
      }).then((fn) => {
        unlistenNav = fn;
      });

      void listen<{ section?: typeof settingsSection }>(
        'prism:open-settings-native',
        (ev) => {
          setSettingsSection(ev.payload?.section);
          setShowSettings(true);
        },
      ).then((fn) => {
        unlistenOpenSettings = fn;
      });

      void listen<WakeWordStatus>('prism:wake-status', (ev) => {
        if (ev.payload) setWakeStatus(ev.payload);
      }).then((fn) => {
        unlistenWakeStatus = fn;
      });

      void listen<AppSettings>('prism:settings-updated', (ev) => {
        if (ev.payload) setOnboardingSettings(ev.payload);
      }).then((fn) => {
        unlistenTauriSettings = fn;
      });
    }

    return () => {
      window.removeEventListener('prism:open-agent-swarm', handler);
      window.removeEventListener('prism:open-settings', settingsHandler);
      window.removeEventListener('prism:settings-updated', settingsUpdatedHandler);
      window.removeEventListener('prism:assistant-activated', webPrismActivate);
      window.removeEventListener('prism:assistant-deactivated', webPrismDeactivate);
      window.removeEventListener('keydown', onKeyDown);
      unlistenNav?.();
      unlistenOpenSettings?.();
      unlistenWakeStatus?.();
      unlistenTauriSettings?.();
    };
  }, [openPanel]);

  const handleToolAction = (action: string) => {
    posthog.capture('tool_opened', { tool: action });

    // Handle system stats specially
    if (action === 'system-stats') {
      const ramInfo = document.getElementById('ram-usage')?.textContent || 'N/A';
      const screenInfo = document.getElementById('screen-info')?.textContent || 'N/A';
      const stats = `
Browser: PRISM AI Browser
Platform: ${navigator.platform}
Language: ${navigator.language}
Cookies: ${navigator.cookieEnabled ? 'Enabled' : 'Disabled'}
Online: ${navigator.onLine ? 'Yes' : 'No'}
Screen: ${screenInfo}
RAM Usage: ${ramInfo}
Timezone: ${Intl.DateTimeFormat().resolvedOptions().timeZone}
      `.trim();
      
      navigator.clipboard.writeText(stats);
      return;
    }

    // Open panel for other actions
    openPanel(action as any);
  };

  return (
    <>
      <TopLogo />
      <TopQuote />
      <MainContainer />
      <DevSpace onToolAction={handleToolAction} />
      <QuickActions
        onSettingsClick={() => {
          setSettingsSection(undefined);
          setShowSettings(true);
        }}
        onNotepadClick={() => openPanel('notepad')}
        onTodoClick={() => openPanel('todo')}
        onAskPrismClick={() => void showPrismAssistant('manual')}
        showPrismLauncher={onboardingSettings?.voice?.show_launch_indicator ?? true}
        wakeListening={Boolean(
          onboardingSettings?.voice?.enabled &&
            onboardingSettings?.voice?.wake_word_enabled &&
            wakeStatus?.state === 'listening',
        )}
        wakePhrase={onboardingSettings?.voice?.wake_phrase || 'Prism'}
        onStopWakeClick={() => void stopWakeWordListener()}
      />
      {showWebPrism && !isTauri() && (
        <div
          className="fixed inset-0 z-[1150] flex items-start justify-center bg-black/40 pt-10 backdrop-blur-sm"
          onClick={() => setShowWebPrism(false)}
        >
          <div onClick={(e) => e.stopPropagation()}>
            <PrismFloatingAssistant
              open={showWebPrism}
              onRequestClose={() => setShowWebPrism(false)}
            />
          </div>
        </div>
      )}
      <AnimatePresence>
        {showOnboarding && onboardingSettings && (
          <OnboardingWizard
            key="onboarding-wizard"
            initialSettings={onboardingSettings}
            onFinished={(next) => {
              setOnboardingSettings(next);
              setShowOnboarding(false);
            }}
          />
        )}
        {showSettings && (
          <SettingsModal
            key="settings-modal"
            initialSection={settingsSection}
            onClose={() => {
              setShowSettings(false);
              setSettingsSection(undefined);
            }}
          />
        )}
      </AnimatePresence>
      <UpdateManagerUI />
      <MediaPlayerDock />
      <PanelManager activePanel={activePanel} onClose={closePanel} />
    </>
  );
}
