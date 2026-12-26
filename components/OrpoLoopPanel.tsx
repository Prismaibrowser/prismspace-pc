/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  FlaskConical,
  GitCompare,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import {
  getAgentRunTrace,
  getOrpoDashboard,
  promoteOrpoCandidate,
  proposeOrpoCandidate,
  rejectOrpoCandidate,
  runOrpoEvaluation,
  runOrpoReplaySimulation,
  validateOrpoTrainingDryRun,
  type OrpoCandidateRecord,
  type OrpoDashboardData,
  type OrpoReplayReport,
  type OrpoRunTraceDetail,
} from '@/lib/agent-swarm-client';
import {
  deriveDashboardViewStatus,
  formatOptionalMetric,
  getLifecycleBadgeMeta,
} from '@/lib/orpo-ui-state';
import { cn } from '@/lib/utils';

const TONE_CLASSES: Record<string, string> = {
  neutral: 'border-white/15 bg-white/[0.06] text-white/75',
  amber: 'border-amber-400/35 bg-amber-400/15 text-amber-200',
  blue: 'border-sky-400/35 bg-sky-400/15 text-sky-200',
  red: 'border-red-400/35 bg-red-400/15 text-red-200',
  emerald: 'border-emerald-400/35 bg-emerald-400/15 text-emerald-200',
};

interface OrpoLoopPanelProps {
  initialRunId?: string | null;
  backendOnline: boolean | null;
}

export function OrpoLoopPanel({ initialRunId = null, backendOnline }: OrpoLoopPanelProps) {
  const [data, setData] = useState<OrpoDashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fetchedAtMs, setFetchedAtMs] = useState<number | null>(null);

  const [selectedRunId, setSelectedRunId] = useState<string | null>(initialRunId);
  const [traceDetail, setTraceDetail] = useState<OrpoRunTraceDetail | null>(null);
  const [traceLoading, setTraceLoading] = useState(false);

  const [adHocReplay, setAdHocReplay] = useState<OrpoReplayReport | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const refreshDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const next = await getOrpoDashboard(15, 10);
      setData(next);
      setError(null);
      setFetchedAtMs(Date.now());
      if (!selectedRunId && next.runs.length > 0) {
        setSelectedRunId(next.runs[0].run_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [selectedRunId]);

  useEffect(() => {
    void refreshDashboard();
  }, [refreshDashboard]);

  useEffect(() => {
    if (initialRunId) setSelectedRunId(initialRunId);
  }, [initialRunId]);

  useEffect(() => {
    if (!selectedRunId) {
      setTraceDetail(null);
      return;
    }
    let cancelled = false;
    setTraceLoading(true);
    getAgentRunTrace(selectedRunId)
      .then((res) => {
        if (!cancelled) setTraceDetail(res);
      })
      .catch(() => {
        if (!cancelled) setTraceDetail(null);
      })
      .finally(() => {
        if (!cancelled) setTraceLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRunId]);

  const handleEvaluateRun = async (runId: string) => {
    setBusyAction(`eval:${runId}`);
    try {
      await runOrpoEvaluation(runId);
      toast.success('Deterministic evaluation recorded');
      await refreshDashboard();
      const updatedTrace = await getAgentRunTrace(runId);
      setTraceDetail(updatedTrace);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Evaluation failed');
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunReplay = async () => {
    setBusyAction('replay');
    try {
      const rep = await runOrpoReplaySimulation();
      setAdHocReplay(rep);
      toast.success(`Isolated replay finished across ${rep.total_cases} case(s)`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Replay simulation failed');
    } finally {
      setBusyAction(null);
    }
  };

  const handleProposeCandidate = async () => {
    setBusyAction('propose');
    try {
      const res = await proposeOrpoCandidate({
        title: `Policy & Avoidance Candidate (${new Date().toLocaleTimeString()})`,
      });
      if (res.gate_passed) {
        toast.success(`Candidate ${res.candidate_id} passed evaluation gates and awaits approval`);
      } else {
        toast.error(`Candidate ${res.candidate_id} failed gate: ${res.gate_reasons.join('; ')}`);
      }
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to propose candidate');
    } finally {
      setBusyAction(null);
    }
  };

  const handlePromote = async (cand: OrpoCandidateRecord) => {
    setBusyAction(`promote:${cand.candidate_id}`);
    try {
      await promoteOrpoCandidate(cand.candidate_id, {
        approved_by: 'operator',
        note: 'Approved after replay & regression verification in UI.',
      });
      toast.success(`Promoted ${cand.candidate_id}`);
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Promotion blocked');
    } finally {
      setBusyAction(null);
    }
  };

  const handleReject = async (cand: OrpoCandidateRecord) => {
    setBusyAction(`reject:${cand.candidate_id}`);
    try {
      await rejectOrpoCandidate(cand.candidate_id, 'Rejected during operator inspection.');
      toast.success(`Rejected ${cand.candidate_id}`);
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Rejection failed');
    } finally {
      setBusyAction(null);
    }
  };

  const handleDryRunTrain = async () => {
    setBusyAction('dry-run');
    try {
      const res = await validateOrpoTrainingDryRun(2);
      if (res.ok) {
        toast.success(`Dry-run manifest verified (${res.job_id})`);
      } else {
        toast.error(res.error || 'Dry-run validation failed');
      }
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Dry-run validation failed');
    } finally {
      setBusyAction(null);
    }
  };

  const viewStatus = deriveDashboardViewStatus({
    loading,
    error,
    data,
    fetchedAtMs,
  });
  const lifecycleMeta = getLifecycleBadgeMeta(data?.lifecycle?.lifecycle_state);

  return (
    <div className="flex h-full min-h-0 flex-col gap-3.5 overflow-y-auto p-4">
      {/* Top Banner: Lifecycle State, Hardware Truthfulness, Actions */}
      <div
        className="rounded-xl p-4"
        style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles className="size-4 text-[#30d158]" />
              <h3 className="text-sm font-semibold text-white">
                Agent Swarm Improvement Loop &amp; ORPO Governance
              </h3>
              <span
                className={cn(
                  'inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium',
                  TONE_CLASSES[lifecycleMeta.tone],
                )}
              >
                {lifecycleMeta.label}
              </span>
              {viewStatus === 'stale' && (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/35 bg-amber-400/15 px-2 py-0.5 text-[10px] font-medium text-amber-200">
                  <AlertTriangle className="size-3" />
                  Stale data
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-white/60">{lifecycleMeta.description}</p>
            {data?.lifecycle?.state_updated_at && (
              <p className="mt-0.5 text-[11px] text-white/40">
                Last state update: {new Date(data.lifecycle.state_updated_at).toLocaleString()}
                {data.lifecycle.active_candidate_id
                  ? ` · Active policy: ${data.lifecycle.active_candidate_id}`
                  : ''}
              </p>
            )}
            {data?.lifecycle?.last_error && (
              <p className="mt-1.5 rounded-lg border border-red-400/25 bg-red-500/10 px-2.5 py-1.5 text-[11px] text-red-200">
                Latest failure / gate block: {data.lifecycle.last_error}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleRunReplay()}
              disabled={busyAction !== null || backendOnline === false}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.05] px-3 text-xs font-medium text-white/85 transition-colors hover:bg-white/[0.1] disabled:opacity-45 cursor-pointer"
            >
              <Play className="size-3.5 text-sky-400" />
              {busyAction === 'replay' ? 'Replaying...' : 'Run Replay'}
            </button>
            <button
              type="button"
              onClick={() => void handleProposeCandidate()}
              disabled={busyAction !== null || backendOnline === false}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-emerald-400/35 bg-emerald-500/15 px-3 text-xs font-medium text-emerald-200 transition-colors hover:bg-emerald-500/25 disabled:opacity-45 cursor-pointer"
            >
              <GitCompare className="size-3.5" />
              {busyAction === 'propose' ? 'Evaluating...' : 'Propose & Gate Candidate'}
            </button>
            <button
              type="button"
              onClick={() => void handleDryRunTrain()}
              disabled={busyAction !== null || backendOnline === false}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.05] px-3 text-xs font-medium text-white/80 transition-colors hover:bg-white/[0.1] disabled:opacity-45 cursor-pointer"
            >
              <FlaskConical className="size-3.5 text-amber-300" />
              {busyAction === 'dry-run' ? 'Validating...' : 'Validate ORPO Split (Dry-Run)'}
            </button>
            <button
              type="button"
              onClick={() => void refreshDashboard()}
              disabled={loading}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.05] px-2.5 text-xs font-medium text-white/75 transition-colors hover:bg-white/[0.1] cursor-pointer"
              title="Refresh ORPO dashboard"
            >
              <RefreshCw className={cn('size-3.5', loading && 'animate-spin')} />
            </button>
          </div>
        </div>

        {/* Truthful Hardware & Adapter Capability Bar */}
        {data?.capabilities && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.07] bg-black/25 px-3 py-2 text-[11px] text-white/65">
            <div className="flex flex-wrap items-center gap-2">
              <Cpu className="size-3.5 text-white/50" />
              <span>
                Runtime Scorer: <strong className="text-white/90">{data.capabilities.runtime_scorer_mode}</strong>
              </span>
              <span className="text-white/30">|</span>
              <span>
                Live LoRA Inference:{' '}
                <strong className={data.capabilities.live_lora_inference ? 'text-emerald-300' : 'text-amber-300'}>
                  {data.capabilities.live_lora_inference ? 'Active' : 'Inactive (CPU heuristic + deterministic checks)'}
                </strong>
              </span>
              <span className="text-white/30">|</span>
              <span>
                CUDA Training Ready:{' '}
                <strong className={data.capabilities.live_training_ready ? 'text-emerald-300' : 'text-white/80'}>
                  {data.capabilities.live_training_ready ? 'Yes (GPU + TRL)' : 'No (CPU-only host)'}
                </strong>
              </span>
            </div>
            <span className="text-white/45">{data.capabilities.limitation_note}</span>
          </div>
        )}
      </div>

      {/* Loading / Error / Empty states */}
      {viewStatus === 'loading' && (
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-6 text-center text-xs text-white/60">
          Loading trace telemetry, evaluation splits, and replay candidates...
        </div>
      )}

      {viewStatus === 'error' && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-400/30 bg-red-500/10 p-4 text-xs text-red-200">
          <div className="flex items-center gap-2">
            <ShieldAlert className="size-4 shrink-0" />
            <span>Backend ORPO API error: {error}</span>
          </div>
          <button
            type="button"
            onClick={() => void refreshDashboard()}
            className="rounded-lg border border-red-300/30 bg-red-500/20 px-3 py-1.5 text-xs font-medium hover:bg-red-500/30 cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {data && (
        <>
          {/* Summary Metrics & Leakage-Free Dataset Split Cards */}
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
              <div className="text-[11px] text-white/45">Traced Runs</div>
              <div className="mt-1 text-lg font-semibold text-white tabular-nums">
                {data.lifecycle.runs_traced}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
              <div className="text-[11px] text-white/45">Evaluations</div>
              <div className="mt-1 text-lg font-semibold text-white tabular-nums">
                {data.lifecycle.evaluations_recorded}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
              <div className="text-[11px] text-white/45">Train Split</div>
              <div className="mt-1 text-lg font-semibold text-emerald-300 tabular-nums">
                {data.lifecycle.splits.train}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
              <div className="text-[11px] text-white/45">Validation Split</div>
              <div className="mt-1 text-lg font-semibold text-sky-300 tabular-nums">
                {data.lifecycle.splits.validation}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
              <div className="text-[11px] text-white/45">Holdout Split</div>
              <div className="mt-1 text-lg font-semibold text-amber-300 tabular-nums">
                {data.lifecycle.splits.holdout}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-3">
              <div className="text-[11px] text-white/45">Excluded Invalid</div>
              <div className="mt-1 text-lg font-semibold text-white/75 tabular-nums">
                {data.lifecycle.splits.invalid_excluded}
              </div>
            </div>
          </div>

          {viewStatus === 'empty' && (
            <div className="rounded-xl border border-white/10 bg-white/[0.025] p-6 text-center text-xs text-white/55">
              No traced runs, preference comparisons, or replay candidates recorded yet. Launch an Agent Swarm task to populate structured traces and evaluations.
            </div>
          )}

          {/* Ad-Hoc Isolated Replay Output (if run cleanly before proposing candidate) */}
          {adHocReplay && (
            <div className="rounded-xl border border-sky-400/25 bg-sky-500/[0.06] p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-sky-200">
                  <ShieldCheck className="size-4" />
                  Isolated Replay Preview (Mocked Tools Only · {adHocReplay.total_cases} case(s))
                </div>
                <span
                  className={cn(
                    'rounded-full px-2 py-0.5 text-[10px] font-medium',
                    adHocReplay.gate_passed
                      ? 'bg-emerald-500/20 text-emerald-200'
                      : 'bg-red-500/20 text-red-200',
                  )}
                >
                  {adHocReplay.gate_passed ? 'Gate Passed' : 'Gate Failed'} · Δ{' '}
                  {adHocReplay.metrics.score_delta >= 0 ? '+' : ''}
                  {adHocReplay.metrics.score_delta.toFixed(3)}
                </span>
              </div>
              <p className="mt-1 text-[11px] text-white/65">
                {adHocReplay.gate_reasons.join(' ')}
              </p>
            </div>
          )}

          {/* Two-Column Responsive Grid: Recent Traced Runs + Trace Timeline / Candidates */}
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
            {/* Left: Recent Traced Runs */}
            <div
              className="lg:col-span-5 rounded-xl p-3.5"
              style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
            >
              <div className="mb-2.5 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Activity className="size-4 text-[#30d158]" />
                  <h4 className="text-xs font-semibold text-white">Recent Traced Runs</h4>
                </div>
                <span className="text-[11px] text-white/40">{data.runs.length} shown</span>
              </div>

              {data.runs.length === 0 ? (
                <p className="py-6 text-center text-xs text-white/45">
                  No runs traced yet.
                </p>
              ) : (
                <div className="max-h-[340px] space-y-2 overflow-y-auto pr-1">
                  {data.runs.map((run) => {
                    const isSelected = run.run_id === selectedRunId;
                    const ev = run.latest_evaluation;
                    return (
                      <div
                        key={run.run_id}
                        role="button"
                        tabIndex={0}
                        onClick={() => setSelectedRunId(run.run_id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            setSelectedRunId(run.run_id);
                          }
                        }}
                        className={cn(
                          'w-full rounded-lg border p-2.5 text-left transition-colors cursor-pointer',
                          isSelected
                            ? 'border-[#30d158]/45 bg-[#30d158]/[0.08]'
                            : 'border-white/[0.07] bg-white/[0.025] hover:bg-white/[0.05]',
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-xs font-medium text-white">
                            {run.objective || run.run_id}
                          </span>
                          <span
                            className={cn(
                              'shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium',
                              run.status === 'completed'
                                ? 'bg-emerald-500/15 text-emerald-300'
                                : run.status === 'failed'
                                ? 'bg-red-500/15 text-red-300'
                                : 'bg-white/10 text-white/70',
                            )}
                          >
                            {run.status}
                          </span>
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[10px] text-white/50">
                          <span>{run.provider}/{run.model}</span>
                          <span>{run.trace_count} steps</span>
                          <span>{formatOptionalMetric(run.duration_ms, { decimals: 0, suffix: 'ms' })}</span>
                          <span>
                            Tokens: {formatOptionalMetric(
                              typeof run.tokens_input === 'number' || typeof run.tokens_output === 'number'
                                ? (run.tokens_input ?? 0) + (run.tokens_output ?? 0)
                                : null,
                            )}
                          </span>
                        </div>
                        {ev && (
                          <div className="mt-1.5 flex items-center justify-between gap-2 text-[10px]">
                            <span className={ev.passed ? 'text-emerald-300' : 'text-red-300'}>
                              {ev.passed ? 'PASS' : 'FAIL'} · {ev.score?.toFixed(2) ?? 'n/a'} ({ev.provenance_kind})
                            </span>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                void handleEvaluateRun(run.run_id);
                              }}
                              disabled={busyAction === `eval:${run.run_id}`}
                              className="rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 text-[10px] text-white/70 hover:bg-white/10 cursor-pointer"
                            >
                              Re-eval
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Right: Selected Run Trace Steps + Evaluation Provenance */}
            <div
              className="lg:col-span-7 rounded-xl p-3.5"
              style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
            >
              <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-xs font-semibold text-white">
                  Ordered Trace &amp; Evaluation Provenance
                </h4>
                {selectedRunId && (
                  <code className="rounded bg-black/30 px-2 py-0.5 text-[10px] text-white/60">
                    {selectedRunId}
                  </code>
                )}
              </div>

              {traceLoading ? (
                <p className="py-6 text-center text-xs text-white/50">Loading ordered trace steps...</p>
              ) : !traceDetail || traceDetail.steps.length === 0 ? (
                <p className="py-6 text-center text-xs text-white/45">
                  Select a traced run on the left to inspect step ordering, redacted tool inputs/outputs, and evaluation signals.
                </p>
              ) : (
                <div className="space-y-3">
                  {traceDetail.latest_evaluation && (
                    <div className="rounded-lg border border-white/[0.08] bg-black/25 p-2.5 text-[11px]">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-white">
                          Latest Evaluation: {traceDetail.latest_evaluation.evaluator} v
                          {traceDetail.latest_evaluation.evaluator_version}
                        </span>
                        <span
                          className={cn(
                            'rounded px-2 py-0.5 text-[10px] font-medium',
                            traceDetail.latest_evaluation.passed
                              ? 'bg-emerald-500/20 text-emerald-200'
                              : 'bg-red-500/20 text-red-200',
                          )}
                        >
                          {traceDetail.latest_evaluation.provenance_kind} ·{' '}
                          {traceDetail.latest_evaluation.passed ? 'PASS' : 'FAIL'} (
                          {traceDetail.latest_evaluation.score?.toFixed(2) ?? 'n/a'})
                        </span>
                      </div>
                      <p className="mt-1 text-white/65">{traceDetail.latest_evaluation.reason}</p>
                    </div>
                  )}

                  <div className="max-h-[260px] space-y-1.5 overflow-y-auto pr-1">
                    {traceDetail.steps.map((step) => (
                      <div
                        key={step.seq}
                        className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-2.5 py-2 text-[11px]"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-[10px] text-white/80">
                              #{step.seq}
                            </span>
                            <span className="font-medium text-white">{step.event_type}</span>
                            {step.tool_name && (
                              <code className="text-[10px] text-emerald-300">{step.tool_name}</code>
                            )}
                            {step.worker && (
                              <span className="text-[10px] text-white/50">[{step.worker}]</span>
                            )}
                          </div>
                          <div className="flex items-center gap-2 text-[10px] text-white/45">
                            <span>{formatOptionalMetric(step.latency_ms, { suffix: 'ms' })}</span>
                            <span>{new Date(step.ts).toLocaleTimeString()}</span>
                          </div>
                        </div>
                        {(step.error_text || step.output_summary || step.input_summary) && (
                          <p className="mt-1 truncate text-[10.5px] text-white/60">
                            {step.error_text || step.output_summary || step.input_summary}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Improvement Candidates & Human Promotion Gate */}
          <div
            className="rounded-xl p-4"
            style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
          >
            <div className="mb-3 flex items-center justify-between gap-2">
              <div>
                <h4 className="text-xs font-semibold text-white">
                  Improvement Candidates &amp; Human Promotion Gate
                </h4>
                <p className="text-[11px] text-white/50">
                  Candidates must pass isolated failure replay, regression checks, and holdout comparisons before human approval.
                </p>
              </div>
              <span className="text-[11px] text-white/40">{data.candidates.length} candidate(s)</span>
            </div>

            {data.candidates.length === 0 ? (
              <p className="py-4 text-center text-xs text-white/45">
                No improvement candidates evaluated yet. Use &ldquo;Propose &amp; Gate Candidate&rdquo; to benchmark baseline vs candidate on recent failures and regressions.
              </p>
            ) : (
              <div className="space-y-2.5">
                {data.candidates.map((cand) => {
                  const m = cand.replay_summary.metrics;
                  return (
                    <div
                      key={cand.candidate_id}
                      className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-semibold text-white">{cand.title}</span>
                            <code className="rounded bg-black/35 px-1.5 py-0.5 text-[10px] text-white/60">
                              {cand.candidate_id}
                            </code>
                            <span
                              className={cn(
                                'rounded-full px-2 py-0.5 text-[10px] font-medium',
                                cand.status === 'promoted'
                                  ? 'bg-emerald-500/20 text-emerald-200'
                                  : cand.status === 'candidate_available'
                                  ? 'bg-amber-500/20 text-amber-200'
                                  : cand.status === 'evaluation_failed'
                                  ? 'bg-red-500/20 text-red-200'
                                  : 'bg-white/10 text-white/65',
                              )}
                            >
                              {cand.status}
                            </span>
                          </div>
                          <p className="mt-1 text-[11px] text-white/55">{cand.description}</p>
                        </div>

                        {cand.status === 'candidate_available' && (
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => void handlePromote(cand)}
                              disabled={busyAction !== null}
                              className="inline-flex h-7 items-center gap-1 rounded-lg bg-emerald-500/20 px-2.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/30 cursor-pointer"
                            >
                              <CheckCircle2 className="size-3.5" />
                              Approve &amp; Promote
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleReject(cand)}
                              disabled={busyAction !== null}
                              className="inline-flex h-7 items-center gap-1 rounded-lg bg-red-500/15 px-2.5 text-[11px] font-medium text-red-200 hover:bg-red-500/25 cursor-pointer"
                            >
                              <XCircle className="size-3.5" />
                              Reject
                            </button>
                          </div>
                        )}
                      </div>

                      <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
                        <div className="rounded-lg bg-black/25 px-2.5 py-1.5">
                          <span className="text-white/45">Score Delta</span>
                          <div className="font-semibold text-white">
                            {m.baseline_score?.toFixed(2) ?? '0.00'} → {m.candidate_score?.toFixed(2) ?? '0.00'} (
                            {m.score_delta >= 0 ? '+' : ''}
                            {m.score_delta?.toFixed(3) ?? '0.000'})
                          </div>
                        </div>
                        <div className="rounded-lg bg-black/25 px-2.5 py-1.5">
                          <span className="text-white/45">Regression Rate</span>
                          <div className="font-semibold text-white">
                            {m.regression_pass_candidate !== null
                              ? `${Math.round(m.regression_pass_candidate * 100)}%`
                              : 'N/A'}
                          </div>
                        </div>
                        <div className="rounded-lg bg-black/25 px-2.5 py-1.5">
                          <span className="text-white/45">Holdout Win Rate</span>
                          <div className="font-semibold text-white">
                            {m.holdout_win_candidate !== null
                              ? `${Math.round(m.holdout_win_candidate * 100)}%`
                              : 'N/A'}
                          </div>
                        </div>
                        <div className="rounded-lg bg-black/25 px-2.5 py-1.5">
                          <span className="text-white/45">Replay Isolation</span>
                          <div className="font-semibold text-emerald-300">
                            {cand.replay_summary.isolated ? 'Mocked Tools Only' : 'Unverified'}
                          </div>
                        </div>
                      </div>

                      <p className="mt-2 text-[11px] text-white/60">
                        Gate verdict: {cand.gate_reasons.join('; ')}
                        {cand.approved_at ? ` · Approved by ${cand.approved_by} at ${new Date(cand.approved_at).toLocaleString()}` : ''}
                        {cand.rejected_at ? ` · Rejected at ${new Date(cand.rejected_at).toLocaleString()}` : ''}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
