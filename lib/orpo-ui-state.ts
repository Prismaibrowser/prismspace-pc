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
    (params.data.runs?.length ?? 0) > 0 ||
    (params.data.candidates?.length ?? 0) > 0 ||
    (params.data.mistakes?.length ?? 0) > 0 ||
    (params.data.preferences?.length ?? 0) > 0;
  return hasAnyActivity ? 'ready' : 'empty';
}

export interface BeginnerProjectionSummary {
  avgScorePct: number | null;
  passRatePct: number | null;
  evaluatedCount: number;
  ratedGood: number;
  ratedBad: number;
  totalRatings: number;
  learningPairs: number;
  goalPairs: number;
  projectedPct: number | null;
  projectedLabel: string;
  projectedIsVerified: boolean;
  nextStepHint: string;
}

export function computeBeginnerProjection(data: OrpoDashboardData | null): BeginnerProjectionSummary {
  const runs = Array.isArray(data?.runs) ? data!.runs : [];
  const candidates = Array.isArray(data?.candidates) ? data!.candidates : [];
  const lc = data?.lifecycle;
  const splits = lc?.splits;
  const learningPairs = Number(
    splits?.validated_total ??
      (Number(splits?.train ?? 0) + Number(splits?.validation ?? 0) + Number(splits?.holdout ?? 0)),
  );
  const goalPairs = 2;

  const scoredRuns = runs.filter(
    (r) => typeof r?.latest_evaluation?.score === 'number' && !Number.isNaN(r.latest_evaluation.score),
  );
  const evaluatedCount = scoredRuns.length;
  const avgScorePct =
    evaluatedCount > 0
      ? Math.round(
          (scoredRuns.reduce((sum, r) => sum + Number(r.latest_evaluation?.score ?? 0), 0) / evaluatedCount) * 100,
        )
      : null;
  const passedCount = scoredRuns.filter((r) => Boolean(r.latest_evaluation?.passed)).length;
  const passRatePct = evaluatedCount > 0 ? Math.round((passedCount / evaluatedCount) * 100) : null;

  const ratedGood = Number(lc?.good_feedback_count ?? 0);
  const ratedBad = Number(lc?.bad_feedback_count ?? 0);
  const totalRatings = ratedGood + ratedBad;

  const activeOrBestCand =
    candidates.find((c) => c?.status === 'promoted') ??
    candidates.find((c) => c?.status === 'candidate_available' && c?.gate_passed);
  const verifiedCandPct =
    typeof activeOrBestCand?.candidate_score === 'number' && !Number.isNaN(activeOrBestCand.candidate_score)
      ? Math.round(Math.max(0, Math.min(1, activeOrBestCand.candidate_score)) * 100)
      : null;

  let projectedPct: number | null = verifiedCandPct;
  let projectedIsVerified = verifiedCandPct !== null;
  let projectedLabel = 'Verified in offline replay';
  if (projectedPct === null && avgScorePct !== null) {
    projectedIsVerified = false;
    const headroom = Math.max(0, 92 - avgScorePct);
    projectedPct = Math.min(95, avgScorePct + Math.max(4, Math.round(headroom * 0.45)));
    projectedLabel = 'Estimated target once rated updates are applied';
  }

  let nextStepHint = 'Run an agent task and rate the answer 👍 or 👎 so PrismSpace learns what you prefer.';
  if (lc?.active_candidate_id || lc?.lifecycle_state === 'promoted') {
    nextStepHint = 'Your approved improvement rules are active. Keep rating answers 👍 / 👎 to sharpen accuracy further.';
  } else if (lc?.lifecycle_state === 'candidate_available') {
    nextStepHint = 'An improvement passed offline safety tests! Review it below and click Apply Update.';
  } else if (learningPairs >= goalPairs || runs.length >= 2) {
    nextStepHint = 'Click Improve Agents above to safely test whether new rules improve past results.';
  } else if (runs.length > 0) {
    nextStepHint = `Rate ${Math.max(1, goalPairs - totalRatings)} more answer(s) with 👍 or 👎 to unlock personalized ORPO updates.`;
  }

  return {
    avgScorePct,
    passRatePct,
    evaluatedCount,
    ratedGood,
    ratedBad,
    totalRatings,
    learningPairs,
    goalPairs,
    projectedPct,
    projectedLabel,
    projectedIsVerified,
    nextStepHint,
  };
}
