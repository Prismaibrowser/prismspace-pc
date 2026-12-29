/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import toast from 'react-hot-toast';
import { prismFetch, resolveDesktopUrl } from '@/lib/desktop-api';
import { openMediaUrl } from '@/lib/desktop-settings';

export interface MediaActionEvent {
  seq?: number;
  action_id?: string;
  action: 'play' | 'open_external' | 'control';
  mode?: 'in_app' | 'external_browser';
  media_type?: 'audio' | 'video' | 'embed' | 'external';
  stream_url?: string;
  external_url?: string;
  url?: string;
  local_path?: string;
  mime_type?: string;
  title?: string;
  source_label?: string;
  reason?: string;
  command?: string;
  target?: string;
  run_id?: string;
  created_at?: string;
}

const handledExternalActionIds = new Set<string>();
const handledPlayActionIds = new Set<string>();

export async function fetchMediaEvents(afterSeq = 0): Promise<{
  latest_seq: number;
  events: MediaActionEvent[];
}> {
  const res = await prismFetch(`/api/agent-swarm/media/events?after_seq=${afterSeq}`, {
    cache: 'no-store',
  });
  if (!res.ok) return { latest_seq: afterSeq, events: [] };
  return (await res.json()) as { latest_seq: number; events: MediaActionEvent[] };
}

export async function openMediaSource(payload: {
  source: string;
  title?: string;
  media_type?: 'audio' | 'video' | 'embed';
  open_externally?: boolean;
}): Promise<MediaActionEvent> {
  const res = await prismFetch('/api/agent-swarm/media/open', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string;
    event?: MediaActionEvent;
  };
  if (!res.ok || !data.event) {
    throw new Error(data.detail || `Could not open media (${res.status})`);
  }
  return data.event;
}

export async function sendMediaControl(
  command:
    | 'play_pause'
    | 'play'
    | 'pause'
    | 'next'
    | 'previous'
    | 'stop'
    | 'volume_up'
    | 'volume_down'
    | 'mute',
  target: 'auto' | 'in_app' | 'os' = 'auto',
): Promise<{ ok: boolean; os_result?: { ok?: boolean; message?: string } | null }> {
  const res = await prismFetch('/api/agent-swarm/media/control', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ command, target }),
  });
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string;
    ok?: boolean;
    os_result?: { ok?: boolean; message?: string } | null;
  };
  if (!res.ok) {
    throw new Error(data.detail || `Media control failed (${res.status})`);
  }
  return { ok: Boolean(data.ok), os_result: data.os_result ?? null };
}

export async function resolvePlayableStreamUrl(streamUrl: string): Promise<string> {
  return resolveDesktopUrl(streamUrl);
}

export async function processMediaActionEvent(ev: MediaActionEvent): Promise<void> {
  if (ev.action === 'open_external') {
    const targetUrl = ev.external_url || ev.url;
    if (!targetUrl) return;
    const dedupKey = ev.action_id || `${ev.seq ?? ''}:${targetUrl}`;
    if (handledExternalActionIds.has(dedupKey)) return;
    handledExternalActionIds.add(dedupKey);
    if (handledExternalActionIds.size > 200) {
      const first = handledExternalActionIds.values().next().value;
      if (first) handledExternalActionIds.delete(first);
    }
    try {
      await openMediaUrl(targetUrl);
      toast.success(`Opened "${ev.title || 'media'}" in your browser`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not open browser for media');
    }
    return;
  }

  if (ev.action === 'play') {
    const dedupKey = ev.action_id || `${ev.seq ?? ''}:${ev.stream_url || ev.url || ''}`;
    if (dedupKey && handledPlayActionIds.has(dedupKey)) return;
    if (dedupKey) {
      handledPlayActionIds.add(dedupKey);
      if (handledPlayActionIds.size > 200) {
        const first = handledPlayActionIds.values().next().value;
        if (first) handledPlayActionIds.delete(first);
      }
    }
  }

  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent<MediaActionEvent>('prism:media-event', { detail: ev }));
  }
}
