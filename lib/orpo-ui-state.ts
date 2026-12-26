/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */

import type { OrpoDashboardData, OrpoLifecycleState } from './agent-swarm-client';

export interface LifecycleBadgeMeta {
  state: OrpoLifecycleState;
  label: string;
  tone: 'neutral' | 'amber' | 'blue' | 'red' | 'emerald';
  description: string;
}

const LIFECYCLE_META: Record<OrpoLifecycleState, LifecycleBadgeMeta> = {
  insufficient_data: {
    state: 'insufficient_data',
    label: 'Insufficient Data',
    tone: 'neutral',
    description: 'Run agents and record verified checks or feedback before proposing a candidate.',
  },
  collecting_data: {
    state: 'collecting_data',
    label: 'Collecting Data',
    tone: 'blue',
    description: 'Traced runs and signals are accumulating. Need >= 2 valid cases/pairs to evaluate.',
  },
  ready_to_evaluate: {
    state: 'ready_to_evaluate',
    label: 'Ready to Evaluate',
    tone: 'amber',
    description: 'Enough valid traces or preference pairs exist to run an isolated replay comparison.',
  },
  training: {
    state: 'training',
    label: 'Training',
    tone: 'blue',
    description: 'An explicit ORPO job is currently running.',
  },
  evaluation_failed: {
    state: 'evaluation_failed',
    label: 'Evaluation Failed',
    tone: 'red',
    description: 'Latest candidate failed replay improvement or regression gates and cannot be promoted.',
  },
  candidate_available: {
    state: 'candidate_available',
    label: 'Candidate Available',
    tone: 'amber',
    description: 'Candidate passed isolated replay and regression checks; awaiting human approval.',
  },
  promoted: {
    state: 'promoted',
    label: 'Promoted',
    tone: 'emerald',
    description: 'Human-approved candidate policy is active for runtime avoidance & scoring.',
  },
};

export function getLifecycleBadgeMeta(state?: string | null): LifecycleBadgeMeta {
  if (state && state in LIFECYCLE_META) {
    return LIFECYCLE_META[state as OrpoLifecycleState];
  }
  return LIFECYCLE_META.insufficient_data;
}

export function isDashboardStale(
  fetchedAtMs: number | null,
  nowMs: number = Date.now(),
  staleThresholdMs: number = 90_000,
): boolean {
  if (fetchedAtMs === null) return false;
  return Math.max(0, nowMs - fetchedAtMs) > staleThresholdMs;
}

export function formatOptionalMetric(
  value: number | null | undefined,
  opts: { decimals?: number; suffix?: string; prefix?: string } = {},
): string {
  if (typeof value !== 'number' || Number.isNaN(value)) {
    return 'Not reported';
  }
  const decimals = opts.decimals ?? 0;
  const formatted = decimals > 0 ? value.toFixed(decimals) : String(Math.round(value));
  return `${opts.prefix ?? ''}${formatted}${opts.suffix ?? ''}`;
}

export function deriveDashboardViewStatus(params: {
  loading: boolean;
  error: string | null;
  data: OrpoDashboardData | null;
  fetchedAtMs: number | null;
  nowMs?: number;
}): 'loading' | 'error' | 'empty' | 'stale' | 'ready' {
  if (params.loading && !params.data) return 'loading';
  if (params.error && !params.data) return 'error';
  if (!params.data) return 'empty';
  if (params.error || isDashboardStale(params.fetchedAtMs, params.nowMs)) return 'stale';
  const hasAnyActivity =
    params.data.runs.length > 0 ||
    params.data.candidates.length > 0 ||
    params.data.mistakes.length > 0 ||
    params.data.preferences.length > 0;
  return hasAnyActivity ? 'ready' : 'empty';
}
