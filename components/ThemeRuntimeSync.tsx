/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useEffect } from 'react';
import {
  applyAppearancePreferences,
  getAppSettings,
  type ThemeMode,
} from '@/lib/desktop-settings';
import { migrateLegacyPlaintextByokKeys, syncDesktopProviderStatuses } from '@/lib/byok-storage';
import { clearCachedOllamaModels, fetchOllamaStatus } from '@/lib/ollama-client';

export function ThemeRuntimeSync() {
  useEffect(() => {
    let activeTheme: ThemeMode = 'dark';
    let activeAccent = '#00df81';

    const init = async () => {
      let settings = null;
      try {
        settings = await getAppSettings();
        activeTheme = settings.appearance.theme;
        activeAccent = settings.appearance.accent_color || '#00df81';
        applyAppearancePreferences(settings.appearance);
      } catch {
        applyAppearancePreferences({ theme: activeTheme, accent_color: activeAccent });
      }

      await migrateLegacyPlaintextByokKeys();
      await syncDesktopProviderStatuses();

      if (settings?.ollama?.enabled) {
        try {
          await fetchOllamaStatus(settings.ollama.base_url, {
            publishToCatalogue: true,
            enabled: true,
          });
        } catch {
          clearCachedOllamaModels();
        }
      } else {
        clearCachedOllamaModels();
      }
    };

    void init();

    const media = typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-color-scheme: light)')
      : null;

    const handleSystemChange = () => {
      if (activeTheme === 'system') {
        applyAppearancePreferences({ theme: activeTheme, accent_color: activeAccent });
      }
    };

    const handleAppearanceEvent = (evt: Event) => {
      const detail = (evt as CustomEvent<{ theme?: ThemeMode; accent_color?: string }>).detail;
      if (detail?.theme) activeTheme = detail.theme;
      if (detail?.accent_color) activeAccent = detail.accent_color;
    };

    media?.addEventListener('change', handleSystemChange);
    window.addEventListener('prism:appearance-updated', handleAppearanceEvent);
    return () => {
      media?.removeEventListener('change', handleSystemChange);
      window.removeEventListener('prism:appearance-updated', handleAppearanceEvent);
    };
  }, []);

  return null;
}
