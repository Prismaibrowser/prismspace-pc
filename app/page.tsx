/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useState, useEffect } from 'react';
import { usePostHog } from '@posthog/react';
import dynamic from 'next/dynamic';
import { AnimatePresence } from 'motion/react';
import { MainContainer } from '@/components/MainContainer';
import { DevSpace } from '@/components/DevSpace';
import { TopLogo } from '@/components/TopLogo';
import { TopQuote } from '@/components/TopQuote';
import { QuickActions } from '@/components/QuickActions';
import { UpdateManagerUI } from '@/components/UpdateManagerUI';
import { usePanelManager } from '@/components/use-panel-manager';
import { getAppSettings, type AppSettings } from '@/lib/desktop-settings';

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

export default function Home() {
  const posthog = usePostHog();
  const [showSettings, setShowSettings] = useState(false);
  const [onboardingSettings, setOnboardingSettings] = useState<AppSettings | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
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
      })
      .catch(() => {});
    return () => {
      mounted = false;
    };
  }, []);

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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Open Agent Swarm panel from SearchBar custom event
  useEffect(() => {
    const handler = () => openPanel('agent-swarm');
    window.addEventListener('prism:open-agent-swarm', handler);
    return () => window.removeEventListener('prism:open-agent-swarm', handler);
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
        onSettingsClick={() => setShowSettings(true)}
        onNotepadClick={() => openPanel('notepad')}
        onTodoClick={() => openPanel('todo')}
      />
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
          <SettingsModal key="settings-modal" onClose={() => setShowSettings(false)} />
        )}
      </AnimatePresence>
      <UpdateManagerUI />
      <PanelManager activePanel={activePanel} onClose={closePanel} />
    </>
  );
}
