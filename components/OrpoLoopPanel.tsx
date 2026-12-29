/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  GitCompare,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  TrendingUp,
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
  submitOrpoFeedback,
  validateOrpoTrainingDryRun,
  type OrpoCandidateRecord,
  type OrpoDashboardData,
  type OrpoReplayReport,
  type OrpoRunTraceDetail,
  type OrpoTracedRunSummary,
} from '@/lib/agent-swarm-client';
import {
  computeBeginnerProjection,
  deriveDashboardViewStatus,
  getLifecycleBadgeMeta,
} from '@/lib/orpo-ui-state';
import { cn } from '@/lib/utils';

interface OrpoLoopPanelProps {
  initialRunId?: string | null;
  backendOnline: boolean | null;
  feedbackByRun?: Record<string, 'good' | 'bad'>;
  onFeedbackRecorded?: (runId: string, rating: 'good' | 'bad') => void;
}

const FRIENDLY_STAGE: Record<
  string,
  { title: string; subtitle: string; dot: string }
> = {
  insufficient_data: {
    title: 'Getting Started',
    subtitle: 'Run a few agent tasks and rate answers with 👍 / 👎 to track quality and learn improvements.',
    dot: 'bg-slate-400',
  },
  collecting_data: {
    title: 'Collecting Feedback',
    subtitle: 'Runs are being recorded. Add at least 2 rated examples before testing new improvements.',
    dot: 'bg-sky-400',
  },
  ready_to_evaluate: {
    title: 'Ready to Test Improvements',
    subtitle: 'You have enough feedback to safely test improvements on past tasks.',
    dot: 'bg-[#00df81]',
  },
  training: {
    title: 'Validating Learning Data',
    subtitle: 'Checking your saved examples and running validation checks.',
    dot: 'bg-sky-400 animate-pulse',
  },
  evaluation_failed: {
    title: 'Last Test Did Not Improve Scores',
    subtitle: 'The suggested change did not beat the current behavior, so nothing was changed.',
    dot: 'bg-amber-400',
  },
  candidate_available: {
    title: 'Improvement Ready for Review',
    subtitle: 'A tested improvement passed safety checks and is waiting for your approval.',
    dot: 'bg-[#00df81]',
  },
  promoted: {
    title: 'Improvement Active',
    subtitle: 'Your approved improvement rules are helping guide new agent runs.',
    dot: 'bg-[#00df81]',
  },
};

const FRIENDLY_TOOL_NAMES: Record<string, string> = {
  browser_navigate: 'Opened webpage',
  browser_extract: 'Read page content',
  browser_click: 'Clicked element',
  browser_type: 'Typed into page',
  browser_scroll: 'Scrolled page',
  browser_screenshot: 'Captured screenshot',
  write_file: 'Saved file',
  read_file: 'Read file',
  run_command: 'Ran command',
  search_web: 'Searched web',
};

function formatDurationHuman(ms: number | null | undefined): string {
  if (typeof ms !== 'number' || Number.isNaN(ms)) return '';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(ms >= 10_000 ? 0 : 1)}s`;
}

function formatScorePct(score: number | null | undefined): string {
  if (typeof score !== 'number' || Number.isNaN(score)) return 'Unscored';
  return `${Math.round(Math.max(0, Math.min(1, score)) * 100)}%`;
}

function formatFriendlyEvent(eventType: string, toolName?: string | null): string {
  if (toolName && FRIENDLY_TOOL_NAMES[toolName]) {
    return eventType === 'tool_call'
      ? `${FRIENDLY_TOOL_NAMES[toolName]}…`
      : FRIENDLY_TOOL_NAMES[toolName];
  }
  switch (eventType) {
    case 'run_start':
      return 'Started task';
    case 'run_end':
      return 'Finished task';
    case 'tool_call':
      return toolName ? `Running ${toolName}` : 'Using tool';
    case 'tool_result':
      return toolName ? `Finished ${toolName}` : 'Tool finished';
    case 'error':
      return 'Hit an issue';
    case 'retry':
      return 'Retrying step';
    default:
      return eventType.replace(/_/g, ' ');
  }
}

function formatStepPreview(
  errorText?: string | null,
  outputSummary?: string | null,
  inputSummary?: string | null,
): string {
  const raw = (errorText || outputSummary || inputSummary || '').trim();
  if (!raw) return '';
  if (raw.startsWith('{') && raw.endsWith('}')) {
    try {
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      if (typeof parsed.url === 'string') return parsed.url;
      if (typeof parsed.selector === 'string') return `Target: ${parsed.selector}`;
      if (typeof parsed.path === 'string') return parsed.path;
      const firstVal = Object.values(parsed).find((v) => typeof v === 'string');
      if (typeof firstVal === 'string') return firstVal;
    } catch {
      // fall through to cleaned string
    }
  }
  return raw;
}

function formatFriendlyBlocker(rawError: string | null | undefined): string | null {
  if (!rawError) return null;
  if (/insufficient training pairs/i.test(rawError)) {
    return 'Need at least 2 rated comparisons (👍 / 👎 on finished runs) before checking training readiness.';
  }
  return rawError;
}

function QualityHistoryChart({
  runs = [],
  selectedRunId,
  onSelectRun,
}: {
  runs?: OrpoTracedRunSummary[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
}) {
  const [hoveredId, setHoveredId] = useState<string | null>(null);

  const safeRuns = Array.isArray(runs) ? runs : [];
  const ordered = useMemo(() => [...safeRuns].slice(0, 12).reverse(), [safeRuns]);
  const evaluated = ordered.filter((r) => typeof r.latest_evaluation?.score === 'number');

  const avgScore = useMemo(() => {
    if (evaluated.length === 0) return null;
    const total = evaluated.reduce((acc, r) => acc + (r.latest_evaluation?.score ?? 0), 0);
    return total / evaluated.length;
  }, [evaluated]);

  const activeHover = ordered.find((r) => r.run_id === hoveredId) || null;

  return (
    <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <BarChart3 className="size-4 text-[#00df81]" />
            <h4 className="text-xs font-semibold text-white">Task Quality Over Recent Runs</h4>
          </div>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Score from 0% to 100% for each task run. Click any bar to inspect its steps.
          </p>
        </div>

        <div className="text-right">
          <div className="text-[11px] text-slate-400">Average Score</div>
          <div className="font-mono text-sm font-semibold text-white tabular-nums">
            {avgScore !== null ? `${Math.round(avgScore * 100)}%` : 'No scores yet'}
          </div>
        </div>
      </div>

      {ordered.length === 0 ? (
        <div className="mt-4 flex h-32 items-center justify-center rounded-lg border border-dashed border-white/[0.08] text-xs text-slate-400">
          Run a task in Agent Swarm to see quality scores here.
        </div>
      ) : (
        <div className="mt-4">
          <div className="relative flex h-36 items-end gap-2 rounded-lg border border-white/[0.06] bg-[#070a0f]/70 px-3 pt-6 pb-7">
            {/* Horizontal 50% & 100% guide lines */}
            <div className="pointer-events-none absolute inset-x-3 top-6 border-t border-dashed border-white/[0.07]">
              <span className=" -top-3.5 right-0 absolute font-mono text-[9.5px] text-slate-500">
                100%
              </span>
            </div>
            <div className="pointer-events-none absolute inset-x-3 top-1/2 border-t border-dashed border-white/[0.06]">
              <span className="-top-3.5 right-0 absolute font-mono text-[9.5px] text-slate-500">
                50%
              </span>
            </div>

            {ordered.map((run, idx) => {
              const ev = run.latest_evaluation;
              const hasScore = typeof ev?.score === 'number' && !Number.isNaN(ev.score);
              const pct = hasScore
                ? Math.max(8, Math.round((ev!.score as number) * 100))
                : 14;
              const isSelected = run.run_id === selectedRunId;
              const passed = ev?.passed;

              return (
                <button
                  key={run.run_id}
                  type="button"
                  onClick={() => onSelectRun(run.run_id)}
                  onMouseEnter={() => setHoveredId(run.run_id)}
                  onMouseLeave={() => setHoveredId(null)}
                  className="group relative flex h-full flex-1 flex-col items-center justify-end cursor-pointer focus:outline-none"
                  aria-label={`${run.objective || `Run ${idx + 1}`}: ${formatScorePct(ev?.score)}`}
                >
                  <span className="mb-1 font-mono text-[9.5px] text-slate-300 opacity-0 transition-opacity group-hover:opacity-100 tabular-nums">
                    {hasScore ? `${Math.round((ev!.score as number) * 100)}%` : '—'}
                  </span>
                  <div
                    className={cn(
                      'w-full max-w-[36px] rounded-t-md transition-all',
                      hasScore
                        ? passed
                          ? 'bg-[#00df81]/80 group-hover:bg-[#00df81]'
                          : 'bg-rose-400/80 group-hover:bg-rose-400'
                        : 'border border-dashed border-slate-500/50 bg-white/[0.04] group-hover:bg-white/[0.08]',
                      isSelected && 'ring-2 ring-white/70 ring-offset-1 ring-offset-[#070a0f]',
                    )}
                    style={{ height: `${pct}%` }}
                  />
                  <span className="absolute -bottom-5 font-mono text-[9.5px] text-slate-500">
                    #{idx + 1}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
            <div className="flex items-center gap-4">
              <span className="inline-flex items-center gap-1.5">
                <span className="size-2 rounded-sm bg-[#00df81]" />
                Passed
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="size-2 rounded-sm bg-rose-400" />
                Needs work
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="size-2 rounded-sm border border-dashed border-slate-400" />
                Not checked yet
              </span>
            </div>

            {activeHover && (
              <span className="truncate font-medium text-slate-200 max-w-[280px]">
                {activeHover.objective || activeHover.run_id} ·{' '}
                {formatScorePct(activeHover.latest_evaluation?.score)}
              </span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function LearningReadinessChart({
  splits,
}: {
  splits?: OrpoDashboardData['lifecycle']['splits'] | null;
}) {
  const train = Number(splits?.train ?? 0);
  const validation = Number(splits?.validation ?? 0);
  const holdout = Number(splits?.holdout ?? 0);
  const invalidExcluded = Number(splits?.invalid_excluded ?? 0);
  const validTotal = train + validation + holdout;
  const totalWithInvalid = validTotal + invalidExcluded;
  const segments = [
    { key: 'train', label: 'Learning examples', value: train, color: '#00df81' },
    { key: 'validation', label: 'Practice check', value: validation, color: '#38bdf8' },
    { key: 'holdout', label: 'Final test', value: holdout, color: '#fbbf24' },
    { key: 'invalid', label: 'Skipped', value: invalidExcluded, color: '#64748b' },
  ];

  const goalPairs = 2;
  const goalPct = Math.min(100, Math.round((validTotal / goalPairs) * 100));

  return (
    <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4 flex flex-col justify-between">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <ThumbsUp className="size-4 text-[#00df81]" />
              <h4 className="text-xs font-semibold text-white">Learning Examples Progress</h4>
            </div>
            <p className="mt-0.5 text-[11px] text-slate-400">
              Rate answers 👍 or 👎 in Runs so PrismSpace learns what works best.
            </p>
          </div>
          <span className="font-mono text-xs font-semibold text-white tabular-nums">
            {validTotal} / {goalPairs}+ pairs
          </span>
        </div>

        {/* Readiness Progress Bar */}
        <div className="mt-4">
          <div className="mb-1.5 flex items-center justify-between text-[11px] text-slate-400">
            <span>Ready to test improvements</span>
            <span className="font-mono text-slate-200 tabular-nums">{goalPct}%</span>
          </div>
          <div className="h-2.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
            {totalWithInvalid > 0 ? (
              <div className="flex h-full w-full">
                {segments.map((seg) => {
                  if (seg.value <= 0) return null;
                  const width = (seg.value / Math.max(goalPairs, totalWithInvalid)) * 100;
                  return (
                    <div
                      key={seg.key}
                      style={{ width: `${width}%`, backgroundColor: seg.color }}
                      className="h-full transition-all"
                      title={`${seg.label}: ${seg.value}`}
                    />
                  );
                })}
              </div>
            ) : (
              <div className="h-full w-0 bg-[#00df81]" />
            )}
          </div>
        </div>
      </div>

      {/* Simple Breakdown Grid */}
      <div className="mt-4 grid grid-cols-2 gap-2 text-[11px]">
        {segments.map((seg) => (
          <div
            key={seg.key}
            className="flex items-center justify-between rounded-lg border border-white/[0.06] bg-black/25 px-2.5 py-1.5"
          >
            <span className="flex items-center gap-1.5 text-slate-300">
              <span
                className="size-2 rounded-full shrink-0"
                style={{ backgroundColor: seg.color }}
              />
              {seg.label}
            </span>
            <span className="font-mono font-semibold text-white tabular-nums">
              {seg.value}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function BeforeAfterComparisonBars({
  baseline,
  candidate,
  regressionPass,
  holdoutWin,
}: {
  baseline: number | null | undefined;
  candidate: number | null | undefined;
  regressionPass: number | null | undefined;
  holdoutWin: number | null | undefined;
}) {
  const basePct = typeof baseline === 'number' ? Math.round(baseline * 100) : 0;
  const candPct = typeof candidate === 'number' ? Math.round(candidate * 100) : 0;
  const improved = candPct >= basePct;

  return (
    <div className="mt-3 grid grid-cols-1 gap-3 rounded-lg border border-white/[0.06] bg-black/25 p-3 sm:grid-cols-2">
      <div className="space-y-2">
        <div className="flex items-center justify-between text-[11px]">
          <span className="text-slate-400">Before (Current)</span>
          <span className="font-mono font-semibold text-slate-200 tabular-nums">{basePct}%</span>
        </div>
        <div className="h-2 w-full overflow-hidden rounded-full bg-white/[0.08]">
          <div
            className="h-full rounded-full bg-slate-400 transition-all"
            style={{ width: `${Math.max(4, basePct)}%` }}
          />
        </div>

        <div className="flex items-center justify-between text-[11px] pt-1">
          <span className="text-slate-300">After (Tested Update)</span>
          <span
            className={cn(
              'font-mono font-semibold tabular-nums',
              improved ? 'text-[#00df81]' : 'text-rose-300',
            )}
          >
            {candPct}%
          </span>
        </div>
        <div className="h-2 w-full overflow-hidden rounded-full bg-white/[0.08]">
          <div
            className={cn(
              'h-full rounded-full transition-all',
              improved ? 'bg-[#00df81]' : 'bg-rose-400',
            )}
            style={{ width: `${Math.max(4, candPct)}%` }}
          />
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 text-[11px]">
        <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-2.5 py-2">
          <div className="text-slate-400">Existing Tasks OK</div>
          <div className="mt-1 font-mono text-sm font-semibold text-white tabular-nums">
            {regressionPass !== null && regressionPass !== undefined
              ? `${Math.round(regressionPass * 100)}%`
              : 'No data'}
          </div>
        </div>
        <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-2.5 py-2">
          <div className="text-slate-400">Test Win Rate</div>
          <div className="mt-1 font-mono text-sm font-semibold text-white tabular-nums">
            {holdoutWin !== null && holdoutWin !== undefined
              ? `${Math.round(holdoutWin * 100)}%`
              : 'No data'}
          </div>
        </div>
      </div>
    </div>
  );
}

function formatTimestampSafe(ts: string | null | undefined): string {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString();
}

export function OrpoLoopPanel({
  initialRunId = null,
  backendOnline,
  feedbackByRun = {},
  onFeedbackRecorded,
}: OrpoLoopPanelProps) {
  const [data, setData] = useState<OrpoDashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fetchedAtMs, setFetchedAtMs] = useState<number | null>(null);

  const [selectedRunId, setSelectedRunId] = useState<string | null>(initialRunId);
  const [traceDetail, setTraceDetail] = useState<OrpoRunTraceDetail | null>(null);
  const [traceLoading, setTraceLoading] = useState(false);

  const [adHocReplay, setAdHocReplay] = useState<OrpoReplayReport | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [showTechDetails, setShowTechDetails] = useState(false);
  const [flaggingRunId, setFlaggingRunId] = useState<string | null>(null);
  const [flagNote, setFlagNote] = useState('');

  const refreshDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const next = await getOrpoDashboard(15, 10);
      setData(next);
      setError(null);
      setFetchedAtMs(Date.now());
      setSelectedRunId((cur) => cur || (next.runs.length > 0 ? next.runs[0].run_id : null));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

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
      toast.success('Quality check updated');
      await refreshDashboard();
      const updatedTrace = await getAgentRunTrace(runId);
      setTraceDetail(updatedTrace);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Quality check failed');
    } finally {
      setBusyAction(null);
    }
  };

  const handleRateRun = async (
    run: OrpoTracedRunSummary,
    rating: 'good' | 'bad',
    note = '',
  ) => {
    setBusyAction(`rate:${run.run_id}`);
    try {
      const stepWithOutput = traceDetail?.run_id === run.run_id
        ? [...(traceDetail.steps ?? [])].reverse().find((s) => s.output_summary)?.output_summary ?? ''
        : '';
      await submitOrpoFeedback({
        prompt: run.objective || run.run_id,
        rating,
        run_id: run.run_id,
        note: note.trim(),
        chosen: rating === 'good' ? (stepWithOutput || `Completed run: ${run.objective}`) : '',
        rejected: rating === 'bad' ? (stepWithOutput || `Run issues on: ${run.objective}`) : '',
        task_mode: run.task_mode || 'general',
        provider: run.provider,
        model: run.model,
      });
      onFeedbackRecorded?.(run.run_id, rating);
      setFlaggingRunId(null);
      setFlagNote('');
      toast.success(
        rating === 'good'
          ? 'Saved 👍 to ORPO learning memory'
          : 'Saved 👎 so agents avoid this mistake next time',
      );
      await refreshDashboard();
      if (selectedRunId === run.run_id) {
        const updatedTrace = await getAgentRunTrace(run.run_id);
        setTraceDetail(updatedTrace);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not save rating');
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunReplay = async () => {
    setBusyAction('replay');
    try {
      const rep = await runOrpoReplaySimulation();
      setAdHocReplay(rep);
      toast.success(`Tested ${rep.total_cases} past task(s) safely offline`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Offline test failed');
    } finally {
      setBusyAction(null);
    }
  };

  const handleProposeCandidate = async () => {
    setBusyAction('propose');
    try {
      const res = await proposeOrpoCandidate({
        title: `Suggested Improvement (${new Date().toLocaleTimeString()})`,
      });
      if (res.gate_passed) {
        toast.success('Improvement passed checks and is ready for your approval');
      } else {
        toast.error(`Improvement did not pass: ${res.gate_reasons.join('; ')}`);
      }
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not test improvement');
    } finally {
      setBusyAction(null);
    }
  };

  const handlePromote = async (cand: OrpoCandidateRecord) => {
    setBusyAction(`promote:${cand.candidate_id}`);
    try {
      await promoteOrpoCandidate(cand.candidate_id, {
        approved_by: 'operator',
        note: 'Approved after safe replay verification.',
      });
      toast.success('Improvement applied');
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not apply improvement');
    } finally {
      setBusyAction(null);
    }
  };

  const handleReject = async (cand: OrpoCandidateRecord) => {
    setBusyAction(`reject:${cand.candidate_id}`);
    try {
      await rejectOrpoCandidate(cand.candidate_id, 'Dismissed by user.');
      toast.success('Improvement dismissed');
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not dismiss improvement');
    } finally {
      setBusyAction(null);
    }
  };

  const handleDryRunTrain = async () => {
    setBusyAction('dry-run');
    try {
      const res = await validateOrpoTrainingDryRun(2);
      if (res.ok) {
        toast.success('Feedback data verified and ready');
      } else {
        toast.error(formatFriendlyBlocker(res.error) || 'Need more rated runs first');
      }
      await refreshDashboard();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Data check failed');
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
  const stageMeta = FRIENDLY_STAGE[lifecycleMeta.state] || FRIENDLY_STAGE.insufficient_data;
  const friendlyBlocker = formatFriendlyBlocker(data?.lifecycle?.last_error);
  const safeRuns = Array.isArray(data?.runs) ? data!.runs : [];
  const safeCandidates = Array.isArray(data?.candidates) ? data!.candidates : [];
  const projection = useMemo(() => computeBeginnerProjection(data), [data]);

  const flowSteps = [
    {
      num: '1',
      label: 'Run Tasks',
      detail: data ? `${data.lifecycle?.runs_traced ?? 0} recorded` : '—',
      done: (data?.lifecycle?.runs_traced ?? 0) > 0,
    },
    {
      num: '2',
      label: 'Rate Output 👍 / 👎',
      detail: data ? `${projection.totalRatings} rated · ${data.lifecycle?.evaluations_recorded ?? 0} checked` : '—',
      done: projection.totalRatings > 0 || (data?.lifecycle?.evaluations_recorded ?? 0) > 0,
    },
    {
      num: '3',
      label: 'Test Upgrades',
      detail: data ? `${safeCandidates.length} tested` : '—',
      done: safeCandidates.length > 0,
    },
    {
      num: '4',
      label: 'Apply & Improve',
      detail: data?.lifecycle?.active_candidate_id ? 'Active' : 'Your approval',
      done: Boolean(data?.lifecycle?.active_candidate_id),
    },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col gap-3.5 overflow-y-auto p-4">
      {/* Header & Beginner Workflow */}
      <div
        className="rounded-xl p-4"
        style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles className="size-4 text-[#00df81]" />
              <h3 className="text-sm font-semibold text-white">
                Evaluate & Improve Agents
              </h3>
              <span className="inline-flex items-center gap-1.5 font-mono text-[11px] text-slate-300">
                <span className={cn('size-2 rounded-full', stageMeta.dot)} />
                {stageMeta.title}
              </span>
              {viewStatus === 'stale' && (
                <span className="inline-flex items-center gap-1 text-[11px] text-amber-300">
                  <AlertTriangle className="size-3" />
                  Outdated view
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-slate-400">{stageMeta.subtitle}</p>

            {friendlyBlocker && (
              <p className="mt-2 rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-1.5 text-[11.5px] text-slate-300">
                {friendlyBlocker}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleRunReplay()}
              disabled={busyAction !== null || backendOnline === false}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.05] px-3 text-xs font-medium text-white/85 transition-colors hover:bg-white/[0.1] disabled:opacity-45 cursor-pointer"
              title="Re-run past tasks safely offline to measure progress"
            >
              <Play className="size-3.5 text-sky-400" />
              {busyAction === 'replay' ? 'Testing...' : 'Test Past Runs'}
            </button>
            <button
              type="button"
              onClick={() => void handleProposeCandidate()}
              disabled={busyAction !== null || backendOnline === false}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#00df81] px-3 text-xs font-semibold text-[#06190e] transition-opacity hover:opacity-90 disabled:opacity-45 cursor-pointer"
              title="Use your 👍 / 👎 ratings to test safer agent rules before applying"
            >
              <GitCompare className="size-3.5" />
              {busyAction === 'propose' ? 'Testing...' : 'Improve Agents'}
            </button>
            <button
              type="button"
              onClick={() => void refreshDashboard()}
              disabled={loading}
              className="inline-flex h-8 items-center justify-center rounded-lg border border-white/10 bg-white/[0.05] px-2.5 text-xs font-medium text-white/75 transition-colors hover:bg-white/[0.1] cursor-pointer"
              title="Refresh"
              aria-label="Refresh performance view"
            >
              <RefreshCw className={cn('size-3.5', loading && 'animate-spin')} />
            </button>
          </div>
        </div>

        {/* 4-Step Visual Guide */}
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {flowSteps.map((step) => (
            <div
              key={step.num}
              className={cn(
                'rounded-lg border px-3 py-2',
                step.done
                  ? 'border-[#00df81]/30 bg-[#00df81]/[0.06]'
                  : 'border-white/[0.07] bg-white/[0.02]',
              )}
            >
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    'flex size-4 items-center justify-center rounded-full font-mono text-[10px] font-semibold',
                    step.done
                      ? 'bg-[#00df81] text-[#06190e]'
                      : 'bg-white/[0.08] text-slate-400',
                  )}
                >
                  {step.num}
                </span>
                <span className="text-xs font-medium text-white">{step.label}</span>
              </div>
              <div className="mt-1 pl-6 text-[11px] text-slate-400">{step.detail}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Loading / Error states */}
      {viewStatus === 'loading' && (
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-6 text-center text-xs text-slate-400">
          Loading run history and quality projection...
        </div>
      )}

      {viewStatus === 'error' && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-400/30 bg-red-500/10 p-4 text-xs text-red-200">
          <div className="flex items-center gap-2">
            <ShieldAlert className="size-4 shrink-0" />
            <span>Could not load performance data: {error}</span>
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
          {/* Beginner Quality Projection Card */}
          <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <TrendingUp className="size-4 text-[#00df81]" />
                  <h4 className="text-xs font-semibold text-white">Simple Quality Projection</h4>
                </div>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  {projection.nextStepHint}
                </p>
              </div>
              <div className="flex items-center gap-3 text-[11px]">
                <span className="inline-flex items-center gap-1 rounded-md border border-[#00df81]/25 bg-[#00df81]/10 px-2 py-1 text-[#00df81]">
                  <ThumbsUp className="size-3" />
                  {projection.ratedGood} Helpful
                </span>
                <span className="inline-flex items-center gap-1 rounded-md border border-rose-400/25 bg-rose-500/10 px-2 py-1 text-rose-300">
                  <ThumbsDown className="size-3" />
                  {projection.ratedBad} Needs Work
                </span>
              </div>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-white/[0.07] bg-black/25 p-3">
                <div className="text-[11px] text-slate-400">Current Average Score</div>
                <div className="mt-1 font-mono text-xl font-semibold text-white tabular-nums">
                  {projection.avgScorePct !== null ? `${projection.avgScorePct}%` : 'No scores yet'}
                </div>
                <div className="mt-1 text-[10.5px] text-slate-400">
                  {projection.passRatePct !== null
                    ? `${projection.passRatePct}% of ${projection.evaluatedCount} checked run(s) passed`
                    : 'Run a task or click Check Quality below'}
                </div>
              </div>

              <div className="rounded-lg border border-white/[0.07] bg-black/25 p-3 sm:col-span-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="text-slate-300 font-medium">
                    Where Your Agents Are Headed
                  </span>
                  <span className="text-[10.5px] text-slate-400">
                    {projection.projectedLabel}
                  </span>
                </div>

                <div className="mt-2.5 space-y-2">
                  <div className="flex items-center gap-2 text-[11px]">
                    <span className="w-20 text-slate-400 shrink-0">Today</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-white/[0.08]">
                      <div
                        className="h-full rounded-full bg-slate-400 transition-all"
                        style={{ width: `${Math.max(4, projection.avgScorePct ?? 10)}%` }}
                      />
                    </div>
                    <span className="w-10 text-right font-mono text-slate-200 tabular-nums">
                      {projection.avgScorePct !== null ? `${projection.avgScorePct}%` : '—'}
                    </span>
                  </div>

                  <div className="flex items-center gap-2 text-[11px]">
                    <span className="w-20 text-[#00df81] shrink-0 flex items-center gap-1">
                      <ArrowRight className="size-3" />
                      {projection.projectedIsVerified ? 'Tested' : 'Projected'}
                    </span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-white/[0.08]">
                      <div
                        className="h-full rounded-full bg-[#00df81] transition-all"
                        style={{ width: `${Math.max(4, projection.projectedPct ?? 25)}%` }}
                      />
                    </div>
                    <span className="w-10 text-right font-mono text-[#00df81] tabular-nums">
                      {projection.projectedPct !== null ? `${projection.projectedPct}%` : '—'}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Visual Graphs Row: Score History + Learning Readiness */}
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
            <div className="lg:col-span-7">
              <QualityHistoryChart
                runs={safeRuns}
                selectedRunId={selectedRunId}
                onSelectRun={setSelectedRunId}
              />
            </div>
            <div className="lg:col-span-5">
              <LearningReadinessChart splits={data.lifecycle?.splits} />
            </div>
          </div>

          {/* Safe Test Preview Card */}
          {adHocReplay && adHocReplay.metrics && (
            <div className="rounded-xl border border-sky-400/25 bg-sky-500/[0.06] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-semibold text-sky-200">
                  Safe Offline Test ({adHocReplay.total_cases ?? 0} case{(adHocReplay.total_cases ?? 0) === 1 ? '' : 's'})
                </div>
                <span
                  className={cn(
                    'font-mono text-xs font-semibold',
                    adHocReplay.gate_passed ? 'text-[#00df81]' : 'text-rose-300',
                  )}
                >
                  {adHocReplay.gate_passed ? 'Passed' : 'Did not pass'} ({(adHocReplay.metrics.score_delta ?? 0) >= 0 ? '+' : ''}
                  {Math.round((adHocReplay.metrics.score_delta ?? 0) * 100)}%)
                </span>
              </div>
              <BeforeAfterComparisonBars
                baseline={adHocReplay.metrics.baseline_score}
                candidate={adHocReplay.metrics.candidate_score}
                regressionPass={adHocReplay.metrics.regression_pass_candidate}
                holdoutWin={adHocReplay.metrics.holdout_win_candidate}
              />
            </div>
          )}

          {/* Runs & Step-by-Step Activity */}
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
            <div
              className="lg:col-span-5 rounded-xl p-3.5"
              style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
            >
              <div className="mb-2.5 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Activity className="size-4 text-[#00df81]" />
                  <h4 className="text-xs font-semibold text-white">Recent Agent Runs</h4>
                </div>
                <span className="text-[11px] text-slate-400">{safeRuns.length} total</span>
              </div>

              {safeRuns.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-400">
                  No runs recorded yet.
                </p>
              ) : (
                <div className="max-h-[360px] space-y-2 overflow-y-auto pr-1">
                  {safeRuns.map((run) => {
                    const isSelected = run.run_id === selectedRunId;
                    const ev = run.latest_evaluation;
                    const duration = formatDurationHuman(run.duration_ms);
                    const userSigRating = ev?.provenance_kind === 'user_feedback'
                      ? (ev.passed ? 'good' : 'bad')
                      : undefined;
                    const currentRating = feedbackByRun[run.run_id] || userSigRating;
                    const isFlagging = flaggingRunId === run.run_id;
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
                            ? 'border-[#00df81]/45 bg-[#00df81]/[0.08]'
                            : 'border-white/[0.07] bg-white/[0.025] hover:bg-white/[0.05]',
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-xs font-medium text-white">
                            {run.objective || run.run_id}
                          </span>
                          <span
                            className={cn(
                              'shrink-0 text-[11px] font-medium capitalize',
                              run.status === 'completed'
                                ? 'text-[#00df81]'
                                : run.status === 'failed'
                                ? 'text-rose-300'
                                : 'text-slate-400',
                            )}
                          >
                            {run.status}
                          </span>
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-x-2 text-[10.5px] text-slate-400">
                          <span>{run.model}</span>
                          <span>· {run.trace_count} steps</span>
                          {duration && <span>· {duration}</span>}
                        </div>
                        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[10.5px]">
                          {ev ? (
                            <span className={ev.passed ? 'text-[#00df81]' : 'text-rose-300'}>
                              {ev.passed ? 'Passed' : 'Needs work'} · {formatScorePct(ev.score)}
                            </span>
                          ) : (
                            <span className="text-slate-500">Not rated yet</span>
                          )}
                          <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                            <button
                              type="button"
                              onClick={() => void handleRateRun(run, 'good')}
                              disabled={busyAction === `rate:${run.run_id}`}
                              className={cn(
                                'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] transition-colors cursor-pointer',
                                currentRating === 'good'
                                  ? 'border-[#00df81]/50 bg-[#00df81]/15 text-[#00df81]'
                                  : 'border-white/10 bg-white/[0.04] text-slate-300 hover:bg-white/10',
                              )}
                              title="Rate helpful (saves to ORPO)"
                            >
                              <ThumbsUp className="size-2.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setFlaggingRunId((cur) => (cur === run.run_id ? null : run.run_id));
                                setFlagNote('');
                              }}
                              disabled={busyAction === `rate:${run.run_id}`}
                              className={cn(
                                'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] transition-colors cursor-pointer',
                                currentRating === 'bad' || isFlagging
                                  ? 'border-rose-400/50 bg-rose-500/15 text-rose-300'
                                  : 'border-white/10 bg-white/[0.04] text-slate-300 hover:bg-white/10',
                              )}
                              title="Rate needs work (saves mistake rule to ORPO)"
                            >
                              <ThumbsDown className="size-2.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleEvaluateRun(run.run_id)}
                              disabled={busyAction === `eval:${run.run_id}`}
                              className="rounded border border-white/10 bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-200 hover:bg-white/10 cursor-pointer"
                            >
                              Check Quality
                            </button>
                          </div>
                        </div>
                        {isFlagging && (
                          <form
                            onClick={(e) => e.stopPropagation()}
                            onSubmit={(e) => {
                              e.preventDefault();
                              void handleRateRun(run, 'bad', flagNote);
                            }}
                            className="mt-2 flex items-center gap-1.5 rounded-md border border-rose-400/25 bg-rose-500/[0.07] p-1.5"
                          >
                            <input
                              type="text"
                              value={flagNote}
                              onChange={(e) => setFlagNote(e.target.value)}
                              placeholder="What went wrong? (optional)"
                              className="min-w-0 flex-1 bg-transparent px-1.5 text-[11px] text-white placeholder:text-white/40 focus:outline-none"
                            />
                            <button
                              type="submit"
                              disabled={busyAction === `rate:${run.run_id}`}
                              className="rounded bg-rose-500 px-2 py-0.5 text-[10px] font-medium text-white hover:opacity-90 cursor-pointer"
                            >
                              Save
                            </button>
                          </form>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Right: Step-by-Step Activity */}
            <div
              className="lg:col-span-7 rounded-xl p-3.5"
              style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
            >
              <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-xs font-semibold text-white">
                  What the Agent Did (Step by Step)
                </h4>
                {traceDetail && (
                  <span className="text-[11px] text-slate-400">
                    {(traceDetail.steps ?? []).length} steps
                  </span>
                )}
              </div>

              {traceLoading ? (
                <p className="py-6 text-center text-xs text-slate-400">Loading steps...</p>
              ) : !traceDetail || (traceDetail.steps ?? []).length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-400">
                  Pick a run on the left to see each action it took.
                </p>
              ) : (
                <div className="space-y-3">
                  {traceDetail.latest_evaluation && (
                    <div className="rounded-lg border border-white/[0.08] bg-black/25 p-2.5 text-[11px]">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-white">
                          Quality Result
                        </span>
                        <span
                          className={cn(
                            'font-mono font-semibold',
                            traceDetail.latest_evaluation.passed
                              ? 'text-[#00df81]'
                              : 'text-rose-300',
                          )}
                        >
                          {traceDetail.latest_evaluation.passed ? 'Passed' : 'Needs work'} (
                          {formatScorePct(traceDetail.latest_evaluation.score)})
                        </span>
                      </div>
                      <p className="mt-1 text-slate-300">{traceDetail.latest_evaluation.reason}</p>
                    </div>
                  )}

                  <div className="max-h-[280px] space-y-1.5 overflow-y-auto pr-1">
                    {(traceDetail.steps ?? []).map((step) => {
                      const stepDur = formatDurationHuman(step.latency_ms);
                      const summary = formatStepPreview(
                        step.error_text,
                        step.output_summary,
                        step.input_summary,
                      );
                      const tsText = formatTimestampSafe(step.ts);
                      return (
                        <div
                          key={step.seq}
                          className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-2.5 py-2 text-[11px]"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-[10px] text-slate-500">
                                {step.seq}.
                              </span>
                              <span className="font-medium text-white">
                                {formatFriendlyEvent(step.event_type, step.tool_name)}
                              </span>
                              {step.worker && (
                                <span className="text-[10px] text-slate-400">
                                  ({step.worker})
                                </span>
                              )}
                            </div>
                            <div className="flex items-center gap-2 text-[10px] text-slate-500">
                              {stepDur && <span>{stepDur}</span>}
                              {tsText && <span>{tsText}</span>}
                            </div>
                          </div>
                          {summary && (
                            <p className="mt-1 truncate pl-5 text-[10.5px] text-slate-400">
                              {summary}
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Suggested Improvements */}
          <div
            className="rounded-xl p-4"
            style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
          >
            <div className="mb-3 flex items-center justify-between gap-2">
              <div>
                <h4 className="text-xs font-semibold text-white">
                  Agent Upgrades (Before & After)
                </h4>
                <p className="text-[11px] text-slate-400">
                  Tested safely offline before you decide to apply them.
                </p>
              </div>
              <span className="text-[11px] text-slate-400">{safeCandidates.length} tested</span>
            </div>

            {safeCandidates.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-400">
                No updates tested yet. Click <strong className="text-white">Improve Agents</strong> above once you have rated a couple of runs.
              </p>
            ) : (
              <div className="space-y-2.5">
                {safeCandidates.map((cand) => {
                  const m = cand.replay_summary?.metrics;
                  const reasons = Array.isArray(cand.gate_reasons) ? cand.gate_reasons : [];
                  const statusLabel =
                    cand.status === 'promoted'
                      ? 'Active'
                      : cand.status === 'candidate_available'
                      ? 'Ready to approve'
                      : cand.status === 'evaluation_failed'
                      ? 'Did not pass'
                      : 'Dismissed';
                  return (
                    <div
                      key={cand.candidate_id}
                      className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-semibold text-white">{cand.title}</span>
                            <span
                              className={cn(
                                'font-mono text-[10.5px] font-medium',
                                cand.status === 'promoted'
                                  ? 'text-[#00df81]'
                                  : cand.status === 'candidate_available'
                                  ? 'text-amber-300'
                                  : cand.status === 'evaluation_failed'
                                  ? 'text-rose-300'
                                  : 'text-slate-400',
                              )}
                            >
                              · {statusLabel}
                            </span>
                          </div>
                          <p className="mt-0.5 text-[11px] text-slate-400">{cand.description}</p>
                        </div>

                        {cand.status === 'candidate_available' && (
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => void handlePromote(cand)}
                              disabled={busyAction !== null}
                              className="inline-flex h-7 items-center gap-1 rounded-lg bg-[#00df81] px-2.5 text-[11px] font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
                            >
                              <CheckCircle2 className="size-3.5" />
                              Apply Update
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleReject(cand)}
                              disabled={busyAction !== null}
                              className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/10 bg-white/[0.05] px-2.5 text-[11px] font-medium text-slate-300 hover:bg-white/[0.1] cursor-pointer"
                            >
                              <XCircle className="size-3.5" />
                              Dismiss
                            </button>
                          </div>
                        )}
                      </div>

                      <BeforeAfterComparisonBars
                        baseline={m?.baseline_score ?? cand.baseline_score}
                        candidate={m?.candidate_score ?? cand.candidate_score}
                        regressionPass={m?.regression_pass_candidate}
                        holdoutWin={m?.holdout_win_candidate}
                      />

                      {reasons.length > 0 && (
                        <p className="mt-2 text-[11px] text-slate-400">
                          {reasons.join(' ')}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Collapsible System Mode Details */}
          {data?.capabilities && (
            <div className="rounded-xl border border-white/[0.07] bg-white/[0.015] px-3.5 py-2.5 text-[11px] text-slate-400">
              <button
                type="button"
                onClick={() => setShowTechDetails((prev) => !prev)}
                className="flex w-full items-center justify-between gap-2 text-left cursor-pointer"
              >
                <span className="inline-flex items-center gap-2">
                  <Cpu className="size-3.5 text-slate-400" />
                  <span>
                    {data.capabilities.live_lora_inference
                      ? 'Custom fine-tuned model active'
                      : 'Running built-in CPU quality checks'}
                    {data.capabilities.live_training_ready ? ' · GPU training ready' : ''}
                  </span>
                </span>
                <span className="inline-flex items-center gap-1 text-slate-500">
                  Technical Details
                  {showTechDetails ? (
                    <ChevronUp className="size-3.5" />
                  ) : (
                    <ChevronDown className="size-3.5" />
                  )}
                </span>
              </button>
              {showTechDetails && (
                <div className="mt-2 border-t border-white/[0.06] pt-2 text-[10.5px] text-slate-400 space-y-2">
                  <div>
                    Scorer: <code className="text-slate-200">{data.capabilities.runtime_scorer_mode}</code> · Live LoRA:{' '}
                    {data.capabilities.live_lora_inference ? 'Yes' : 'No'} · CUDA Training:{' '}
                    {data.capabilities.live_training_ready ? 'Yes' : 'No'}
                  </div>
                  <div>{data.capabilities.limitation_note}</div>
                  <div>
                    <button
                      type="button"
                      onClick={() => void handleDryRunTrain()}
                      disabled={busyAction !== null || backendOnline === false}
                      className="rounded border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[10.5px] text-slate-200 hover:bg-white/10 cursor-pointer"
                    >
                      {busyAction === 'dry-run' ? 'Checking...' : 'Check Training Dataset Readiness'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
