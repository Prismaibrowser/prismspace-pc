/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { invoke, isTauri } from '@tauri-apps/api/core';
export {
  mapPhaseToOrbProps,
  type PrismAssistantPhase,
  type SignalOrbState,
} from './prism-voice-helpers';

export interface GlobalShortcutStatus {
  supported: boolean;
  registered: boolean;
  shortcut: string;
  enabled: boolean;
  platformNote: string | null;
  error: string | null;
}

export interface PrismAgentHandoffPayload {
  agentId: string;
  transcript: string;
  agent?: unknown;
  chatHistory?: Array<{ role: 'user' | 'assistant'; content: string }>;
}

export async function showPrismAssistant(trigger = 'manual'): Promise<void> {
  if (isTauri()) {
    await invoke<void>('show_prism_assistant_cmd', { trigger });
    return;
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:assistant-activated', { detail: { trigger } }));
  }
}

export async function hidePrismAssistant(): Promise<void> {
  if (isTauri()) {
    await invoke<void>('hide_prism_assistant_cmd');
    return;
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:assistant-deactivated'));
  }
}

export async function resizePrismAssistant(width: number, height: number): Promise<void> {
  if (isTauri()) {
    await invoke<void>('resize_prism_assistant_cmd', { width, height }).catch(() => undefined);
  }
}

export async function openMainToAgent(payload: PrismAgentHandoffPayload): Promise<void> {
  if (isTauri()) {
    await invoke<void>('open_main_to_agent_cmd', { payload });
    return;
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:assistant-deactivated'));
    window.dispatchEvent(new CustomEvent('prism:open-agent-swarm'));
    window.dispatchEvent(new CustomEvent('prism:navigate-agent', { detail: payload }));
  }
}

export async function openMainToSettings(section = 'voice'): Promise<void> {
  if (isTauri()) {
    await invoke<void>('open_main_to_settings_cmd', { section });
    return;
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:assistant-deactivated'));
    window.dispatchEvent(new CustomEvent('prism:open-settings', { detail: { section } }));
  }
}

export async function getPrismShortcutStatus(): Promise<GlobalShortcutStatus> {
  if (isTauri()) {
    return invoke<GlobalShortcutStatus>('get_prism_shortcut_status');
  }
  return {
    supported: false,
    registered: false,
    shortcut: 'CommandOrControl+Shift+Space',
    enabled: false,
    platformNote: 'Global OS keyboard shortcuts require the PrismSpace desktop app.',
    error: null,
  };
}
