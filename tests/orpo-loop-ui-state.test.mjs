import assert from 'node:assert/strict';
import test from 'node:test';

import {
  computeBeginnerProjection,
  deriveDashboardViewStatus,
  formatOptionalMetric,
  getLifecycleBadgeMeta,
  isDashboardStale,
} from '../lib/orpo-ui-state.ts';

test('getLifecycleBadgeMeta exposes truthful state descriptions', () => {
  const promoted = getLifecycleBadgeMeta('promoted');
  assert.equal(promoted.label, 'Promoted');
  assert.equal(promoted.tone, 'emerald');

  const failed = getLifecycleBadgeMeta('evaluation_failed');
  assert.equal(failed.label, 'Evaluation Failed');
  assert.equal(failed.tone, 'red');

  const fallback = getLifecycleBadgeMeta('unknown_state');
  assert.equal(fallback.state, 'insufficient_data');
});

test('formatOptionalMetric renders explicit Not reported for missing telemetry', () => {
  assert.equal(formatOptionalMetric(null), 'Not reported');
  assert.equal(formatOptionalMetric(undefined), 'Not reported');
  assert.equal(formatOptionalMetric(Number.NaN), 'Not reported');
  assert.equal(formatOptionalMetric(124.4, { decimals: 1, suffix: 'ms' }), '124.4ms');
});

test('deriveDashboardViewStatus accurately distinguishes loading, error, empty, stale, and ready', () => {
  assert.equal(
    deriveDashboardViewStatus({ loading: true, error: null, data: null, fetchedAtMs: null }),
    'loading',
  );
  assert.equal(
    deriveDashboardViewStatus({ loading: false, error: 'Backend down', data: null, fetchedAtMs: null }),
    'error',
  );
  assert.equal(
    deriveDashboardViewStatus({ loading: false, error: null, data: null, fetchedAtMs: null }),
    'empty',
  );

  const emptyPayload = {
    generated_at: '2026-12-26T00:00:00Z',
    lifecycle: {
      lifecycle_state: 'insufficient_data',
      state_updated_at: null,
      last_error: null,
      active_candidate_id: null,
      splits: { train: 0, validation: 0, holdout: 0, invalid_excluded: 0, validated_total: 0 },
      runs_traced: 0,
      evaluations_recorded: 0,
    },
    capabilities: {
      torch_installed: false,
      cuda_available: false,
      trl_available: false,
      live_lora_inference: false,
      live_training_ready: false,
      existing_adapter_artifact_present: true,
      existing_adapter_base_model: 'Qwen/Qwen2.5-7B-Instruct',
      runtime_scorer_mode: 'hybrid_local',
      limitation_note: 'CPU fallback',
    },
    status: { active_mode: 'hybrid_local', stats: {} },
    runs: [],
    mistakes: [],
    preferences: [],
    candidates: [],
    training_jobs: [],
  };

  assert.equal(
    deriveDashboardViewStatus({
      loading: false,
      error: null,
      data: emptyPayload,
      fetchedAtMs: 1000,
      nowMs: 2000,
    }),
    'empty',
  );

  assert.equal(isDashboardStale(1000, 100_000, 90_000), true);
  assert.equal(
    deriveDashboardViewStatus({
      loading: false,
      error: null,
      data: emptyPayload,
      fetchedAtMs: 1000,
      nowMs: 200_000,
    }),
    'stale',
  );

  const activePayload = {
    ...emptyPayload,
    runs: [
      {
        run_id: 'r1',
        objective: 'Check tests',
        status: 'completed',
        provider: 'openai',
        model: 'gpt-4o',
        task_mode: 'general',
        started_at: '2026-12-26T00:00:00Z',
        ended_at: '2026-12-26T00:00:05Z',
        duration_ms: 5000,
        tokens_input: null,
        tokens_output: null,
        cost_usd: null,
        tool_calls: 1,
        tool_errors: 0,
        retries: 0,
        trace_count: 2,
        updated_at: '2026-12-26T00:00:05Z',
        latest_evaluation: null,
      },
    ],
  };

  assert.equal(
    deriveDashboardViewStatus({
      loading: false,
      error: null,
      data: activePayload,
      fetchedAtMs: 1000,
      nowMs: 5000,
    }),
    'ready',
  );
});

test('computeBeginnerProjection and partial dashboard payload never throw', () => {
  assert.equal(
    deriveDashboardViewStatus({
      loading: false,
      error: null,
      data: { lifecycle: {} },
      fetchedAtMs: 1000,
      nowMs: 2000,
    }),
    'empty',
  );

  const projNull = computeBeginnerProjection(null);
  assert.equal(projNull.avgScorePct, null);
  assert.equal(projNull.totalRatings, 0);

  const proj = computeBeginnerProjection({
    generated_at: '2026-12-29T00:00:00Z',
    lifecycle: {
      lifecycle_state: 'collecting_data',
      state_updated_at: null,
      last_error: null,
      active_candidate_id: null,
      splits: { train: 1, validation: 0, holdout: 0, invalid_excluded: 0, validated_total: 1 },
      runs_traced: 2,
      evaluations_recorded: 2,
      good_feedback_count: 1,
      bad_feedback_count: 1,
    },
    capabilities: {
      torch_installed: false,
      cuda_available: false,
      trl_available: false,
      live_lora_inference: false,
      live_training_ready: false,
      existing_adapter_artifact_present: false,
      existing_adapter_base_model: null,
      runtime_scorer_mode: 'hybrid_local',
      limitation_note: 'CPU fallback',
    },
    status: { active_mode: 'hybrid_local', stats: {} },
    runs: [
      { run_id: 'r1', objective: 'A', latest_evaluation: { score: 0.8, passed: true } },
      { run_id: 'r2', objective: 'B', latest_evaluation: { score: 0.4, passed: false } },
    ],
    mistakes: [],
    preferences: [],
    candidates: [],
    training_jobs: [],
  });

  assert.equal(proj.avgScorePct, 60);
  assert.equal(proj.passRatePct, 50);
  assert.equal(proj.totalRatings, 2);
  assert.equal(proj.projectedIsVerified, false);
  assert.ok(proj.projectedPct > 60);
});
