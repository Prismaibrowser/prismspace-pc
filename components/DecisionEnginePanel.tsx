/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import { open as openDialog } from '@tauri-apps/plugin-dialog';
import {
  CheckCircle2,
  Download,
  ExternalLink,
  FolderOpen,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sliders,
  Trash2,
  Upload,
  X,
  Zap,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { AppleSwitch } from '@/components/unlumen-ui/apple-switch';
import {
  cancelLayaDownloadJob,
  deleteLayaModel,
  getDecisionEngineStatus,
  getLayaDownloadJob,
  importLayaWeightsFromPath,
  listLayaModels,
  resetDistilledWeights,
  startLayaDownload,
  uploadLayaWeightsFile,
  type DecisionEngineStatusResponse,
  type LayaDownloadJob,
  type LayaModelsListResponse,
  type SwarmAgent,
  type TypedExecutionDecision,
} from '@/lib/agent-swarm-client';
import {
  openExternalUrl,
  updateAppSettings,
  type AppSettings,
  type DecisionEngineSettings,
} from '@/lib/desktop-settings';
import { cn } from '@/lib/utils';

const PATH_LABELS: Record<string, string> = {
  deterministic: 'Deterministic',
  lightweight_model: 'Lightweight Model',
  laya: 'LAYA (Local)',
  router_fallback: 'Router Fallback',
  human_review: 'Human Review',
  disabled: 'Optimization Disabled',
};

const LAYA_STATUS_LABELS: Record<string, { label: string; tone: string }> = {
  not_installed: { label: 'Not installed', tone: 'text-slate-400 bg-white/[0.05] border-white/[0.1]' },
  installed_disabled: { label: 'Installed · Disabled', tone: 'text-slate-300 bg-white/[0.05] border-white/[0.12]' },
  enabled: { label: 'Enabled', tone: 'text-sky-300 bg-sky-500/15 border-sky-400/30' },
  checkpoint_available: { label: 'Checkpoint available', tone: 'text-emerald-300 bg-emerald-500/15 border-emerald-400/30' },
  checkpoint_missing: { label: 'Checkpoint missing', tone: 'text-amber-300 bg-amber-500/15 border-amber-400/30' },
  loading: { label: 'Loading', tone: 'text-sky-300 bg-sky-500/15 border-sky-400/30' },
  ready: { label: 'Ready', tone: 'text-emerald-300 bg-emerald-500/15 border-emerald-400/30' },
  inference_error: { label: 'Inference error', tone: 'text-rose-300 bg-rose-500/15 border-rose-400/30' },
};

export function AgentDecisionTelemetryCard({ agent }: { agent: SwarmAgent }) {
  const dec: TypedExecutionDecision | null | undefined = agent.typed_decision;
  if (!dec) return null;

  const layaMeta = LAYA_STATUS_LABELS[dec.laya_status] || LAYA_STATUS_LABELS.not_installed;
  const hasTokenCounts =
    typeof agent.tokens_input === 'number' || typeof agent.tokens_output === 'number';
  const totalTokens = hasTokenCounts
    ? (agent.tokens_input ?? 0) + (agent.tokens_output ?? 0)
    : null;

  return (
    <div className="mb-3.5 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3 font-sans">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] pb-2">
        <div className="flex items-center gap-2">
          <Zap className="size-3.5 text-[#00df81]" />
          <span className="text-[11.5px] font-semibold text-white">Typed Execution Decision</span>
          <span className="rounded border border-white/[0.1] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-200">
            {PATH_LABELS[dec.decision_path] || dec.decision_path}
          </span>
          {dec.uncertain && (
            <span className="rounded border border-amber-400/30 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-200">
              {dec.fallback_occurred ? 'Fallback' : 'Uncertain'}
            </span>
          )}
        </div>
        <span className={cn('rounded border px-1.5 py-0.5 font-mono text-[10px]', layaMeta.tone)}>
          LAYA: {layaMeta.label}
        </span>
      </div>

      <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4 lg:grid-cols-6">
        <div>
          <div className="text-[10px] text-white/45">Category</div>
          <div className="font-mono text-white/90">{dec.task_category}</div>
        </div>
        <div>
          <div className="text-[10px] text-white/45">Complexity · Parallel</div>
          <div className="font-mono text-white/90">
            {dec.task_complexity}/4 · {dec.requires_parallelization ? 'Yes' : 'No'}
          </div>
        </div>
        <div>
          <div className="text-[10px] text-white/45">Workers (Rec / Actual)</div>
          <div className="font-mono text-white/90">
            {dec.recommended_workers} / {agent.max_agents}
            {dec.requires_specialist ? ' · Specialist' : ''}
          </div>
        </div>
        <div>
          <div className="text-[10px] text-white/45">Decision Latency</div>
          <div className="font-mono text-white/90">
            {dec.decision_latency_ms.toFixed(2)} ms{dec.cache_hit ? ' (cached)' : ''}
          </div>
        </div>
        <div>
          <div className="text-[10px] text-white/45">Calls · Retries</div>
          <div className="font-mono text-white/90">
            {typeof agent.provider_calls === 'number' ? agent.provider_calls : 0} ·{' '}
            {typeof agent.retry_count === 'number' ? agent.retry_count : 0}
          </div>
        </div>
        <div>
          <div className="text-[10px] text-white/45">Measured Tokens</div>
          <div className="font-mono text-white/90">
            {totalTokens !== null ? `${totalTokens} tok` : 'Not reported'}
          </div>
        </div>
      </div>

      {(dec.abstention_reason || dec.human_review_reason || dec.reasons.length > 0) && (
        <div className="mt-2 border-t border-white/[0.06] pt-2 text-[10.5px] text-white/55">
          {dec.human_review_reason && <span className="mr-2 text-amber-200">Review: {dec.human_review_reason}.</span>}
          {dec.abstention_reason && <span className="mr-2">{dec.abstention_reason}</span>}
          {!dec.abstention_reason && dec.reasons[0] && <span>{dec.reasons[0]}</span>}
        </div>
      )}
    </div>
  );
}

function formatBytesCompact(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 MB';
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  if (mb >= 1) return `${mb.toFixed(0)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function DecisionEngineSettingsPanel({
  settings,
  onSettingsUpdated,
}: {
  settings: AppSettings;
  onSettingsUpdated: (next: AppSettings) => void;
}) {
  const cfg = settings.decision_engine;
  const [status, setStatus] = useState<DecisionEngineStatusResponse | null>(null);
  const [modelsInfo, setModelsInfo] = useState<LayaModelsListResponse | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(false);
  const [ckptInput, setCkptInput] = useState(cfg.laya_checkpoint_path || '');
  const [saving, setSaving] = useState(false);
  const [importing, setImporting] = useState(false);
  const [activeJob, setActiveJob] = useState<LayaDownloadJob | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const refreshStatus = useCallback(async (overrideCfg?: DecisionEngineSettings) => {
    setLoadingStatus(true);
    const activeCfg = overrideCfg || settings.decision_engine;
    try {
      const [next, mInfo] = await Promise.all([
        getDecisionEngineStatus(activeCfg),
        listLayaModels(activeCfg.laya_checkpoint_path).catch(() => null),
      ]);
      setStatus(next);
      if (mInfo) setModelsInfo(mInfo);
    } catch {
      setStatus(null);
    } finally {
      setLoadingStatus(false);
    }
  }, [settings.decision_engine]);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  useEffect(() => {
    setCkptInput(cfg.laya_checkpoint_path || '');
  }, [cfg.laya_checkpoint_path]);

  const applyPatch = useCallback(async (patch: Partial<DecisionEngineSettings>) => {
    setSaving(true);
    const merged: DecisionEngineSettings = { ...cfg, ...patch };
    try {
      const updated = await updateAppSettings({ decision_engine: merged });
      onSettingsUpdated(updated);
      await refreshStatus(updated.decision_engine);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not update decision engine settings');
    } finally {
      setSaving(false);
    }
  }, [cfg, onSettingsUpdated, refreshStatus]);

  // Poll active Hugging Face LAYA download job until done
  useEffect(() => {
    if (!activeJob || activeJob.done) return;
    let cancelled = false;
    const timer = setInterval(() => {
      void getLayaDownloadJob(activeJob.job_id)
        .then(async (job) => {
          if (cancelled) return;
          setActiveJob(job);
          if (job.done) {
            if (job.status === 'completed' && job.checkpoint_path) {
              toast.success(`${job.label} downloaded cleanly`);
              setCkptInput(job.checkpoint_path);
              const runtimeReady = Boolean(modelsInfo?.runtime_installed || status?.laya?.runtime_installed);
              await applyPatch({
                laya_checkpoint_path: job.checkpoint_path,
                ...(runtimeReady ? { laya_enabled: true } : {}),
              });
            } else if (job.status === 'error') {
              toast.error(job.error || 'Download failed');
              void refreshStatus();
            } else {
              void refreshStatus();
            }
          }
        })
        .catch(() => {
          if (!cancelled) setActiveJob(null);
        });
    }, 900);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeJob, applyPatch, modelsInfo?.runtime_installed, refreshStatus, status?.laya?.runtime_installed]);

  const handleStartDownload = async (modelId: string) => {
    try {
      const job = await startLayaDownload(modelId);
      setActiveJob(job);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not start LAYA weights download');
    }
  };

  const handleCancelDownload = async () => {
    if (!activeJob) return;
    try {
      const next = await cancelLayaDownloadJob(activeJob.job_id);
      setActiveJob(next);
      toast('Download cancelled');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not cancel download');
    }
  };

  const handleImportResult = async (res: { kind: string; name: string; path: string; runtime_installed?: boolean }) => {
    if (res.kind === 'checkpoint') {
      setCkptInput(res.path);
      await applyPatch({
        laya_checkpoint_path: res.path,
        ...(res.runtime_installed ? { laya_enabled: true } : {}),
      });
      toast.success(`Imported checkpoint "${res.name}"`);
    } else {
      await refreshStatus();
      toast.success(`Imported distilled weights "${res.name}" (<2ms CPU ready)`);
    }
  };

  const handleImportPathDialog = async (directoryMode: boolean) => {
    setImporting(true);
    try {
      const selected = await openDialog({
        directory: directoryMode,
        multiple: false,
        title: directoryMode ? 'Import LAYA Checkpoint Folder' : 'Import LAYA Weights File (.npz, .zip, .tar.gz)',
        ...(directoryMode
          ? {}
          : {
              filters: [
                {
                  name: 'LAYA Weights & Archives',
                  extensions: ['npz', 'zip', 'tar', 'gz', 'tgz'],
                },
              ],
            }),
      });
      if (typeof selected === 'string' && selected.trim()) {
        const res = await importLayaWeightsFromPath(selected.trim());
        await handleImportResult(res);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not import weights');
    } finally {
      setImporting(false);
    }
  };

  const handleWebFileUpload = async (file: File | undefined | null) => {
    if (!file) return;
    setImporting(true);
    try {
      const res = await uploadLayaWeightsFile(file);
      await handleImportResult(res);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not upload weights');
    } finally {
      setImporting(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleDeleteModel = async (modelId: string, modelPath?: string | null) => {
    try {
      await deleteLayaModel(modelId);
      if (modelPath && ckptInput === modelPath) {
        setCkptInput('');
        await applyPatch({ laya_checkpoint_path: null, laya_enabled: false });
      } else {
        await refreshStatus();
      }
      toast.success(`Removed "${modelId}"`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not delete model');
    }
  };

  const layaCode = status?.laya?.status || (cfg.laya_enabled ? 'checkpoint_missing' : 'not_installed');
  const layaMeta = LAYA_STATUS_LABELS[layaCode] || LAYA_STATUS_LABELS.not_installed;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-white/[0.02] px-4 py-3">
        <div>
          <div className="flex items-center gap-2">
            <Sliders className="size-4 text-[#00df81]" />
            <span className="text-[13px] font-semibold text-white">Typed Decision Engine &amp; Optional LAYA</span>
          </div>
          <p className="mt-0.5 text-[11.5px] text-slate-400">
            Routes tasks and worker counts before calling an LLM.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="font-mono text-[11px] text-slate-400">
            LAYA: {layaMeta.label}
          </span>
          <button
            type="button"
            onClick={() => void refreshStatus()}
            disabled={loadingStatus}
            className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 text-[11px] text-slate-300 hover:bg-white/[0.08] cursor-pointer"
          >
            <RefreshCw className={cn('size-3', loadingStatus && 'animate-spin')} />
            Refresh
          </button>
        </div>
      </div>

      <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Enable typed decision optimization</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Use fast rules before calling the full router.
            </div>
          </div>
          <AppleSwitch
            checked={cfg.enabled}
            disabled={saving}
            onCheckedChange={(checked) => void applyPatch({ enabled: checked })}
            size="sm"
            aria-label="Enable typed decision optimization"
          />
        </div>

        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Decision result caching</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Reuse decisions for identical prompts.
            </div>
          </div>
          <AppleSwitch
            checked={cfg.cache_enabled}
            disabled={saving || !cfg.enabled}
            onCheckedChange={(checked) => void applyPatch({ cache_enabled: checked })}
            size="sm"
            aria-label="Decision result caching"
          />
        </div>

        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Enable optional local LAYA backend</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Optional local <code className="font-mono text-slate-300">laya==0.6.0</code> checkpoint runtime.
            </div>
          </div>
          <AppleSwitch
            checked={cfg.laya_enabled}
            disabled={saving || !cfg.enabled}
            onCheckedChange={(checked) => void applyPatch({ laya_enabled: checked })}
            size="sm"
            aria-label="Enable optional local LAYA backend"
          />
        </div>

        <div className="space-y-3 px-4 py-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-medium text-slate-200">
                Download &amp; Import LAYA Weights
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                Fast distilled weights run at &lt;2 ms on CPU; download or import full LAYA weights below.
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void openExternalUrl('https://nandhakishorm.github.io/laya/staged-adoption/')}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-[#00df81] hover:underline cursor-pointer"
              >
                LAYA Docs
                <ExternalLink className="size-3" />
              </button>
              <button
                type="button"
                onClick={() => void openExternalUrl('https://huggingface.co/convaiinnovations/laya-typed-decisions')}
                className="inline-flex items-center gap-1 text-[11px] text-slate-300 hover:text-white hover:underline cursor-pointer"
              >
                Hugging Face
                <ExternalLink className="size-3" />
              </button>
            </div>
          </div>

          {status?.distilled_model && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2 text-[11px]">
              <div className="flex items-center gap-2 text-slate-300">
                <CheckCircle2 className="size-3.5 text-[#00df81]" />
                <span>
                  Active fast weights:{' '}
                  <strong className="font-medium text-white">
                    {status.distilled_model.is_custom ? 'Imported distilled (.npz)' : 'Built-in LAYA-distilled (.npz)'}
                  </strong>{' '}
                  <span className="text-slate-500">({formatBytesCompact(status.distilled_model.size_bytes)})</span>
                </span>
              </div>
              {status.distilled_model.is_custom && (
                <button
                  type="button"
                  onClick={async () => {
                    await resetDistilledWeights();
                    await refreshStatus();
                    toast.success('Reverted to built-in distilled weights');
                  }}
                  className="inline-flex items-center gap-1 text-[11px] text-slate-300 hover:text-white cursor-pointer"
                >
                  <RotateCcw className="size-3" />
                  Reset default
                </button>
              )}
            </div>
          )}

          {activeJob && !activeJob.done && (
            <div className="space-y-2 rounded-lg border border-[#00df81]/30 bg-[#00df81]/[0.06] p-3">
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium text-white">{activeJob.phase}</span>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-[11px] text-[#00df81]">
                    {activeJob.percent}%{' '}
                    {activeJob.total_bytes > 0
                      ? `(${formatBytesCompact(activeJob.downloaded_bytes)} / ${formatBytesCompact(activeJob.total_bytes)})`
                      : ''}
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCancelDownload()}
                    className="inline-flex items-center gap-1 rounded border border-white/[0.15] bg-white/[0.06] px-2 py-0.5 text-[11px] text-slate-200 hover:bg-white/[0.12] cursor-pointer"
                  >
                    <X className="size-3" />
                    Cancel
                  </button>
                </div>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]">
                <div
                  className="h-full bg-[#00df81] transition-all duration-300"
                  style={{ width: `${Math.max(4, activeJob.percent)}%` }}
                />
              </div>
            </div>
          )}

          <div className="space-y-2">
            {(modelsInfo?.catalog || []).map((item) => {
              const isDownloadingThis = Boolean(activeJob && !activeJob.done && activeJob.model_id === item.id);
              return (
                <div
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.07] bg-[#070a0f]/80 px-3 py-2.5"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs font-medium text-white">{item.name}</span>
                      {item.size_mb && (
                        <span className="font-mono text-[10px] text-slate-400">~{item.size_mb} MB</span>
                      )}
                      {item.license && (
                        <span className="font-mono text-[10px] text-slate-500">{item.license}</span>
                      )}
                    </div>
                    {item.summary && (
                      <p className="mt-0.5 text-[11px] text-slate-400">{item.summary}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    {item.installed ? (
                      <>
                        <button
                          type="button"
                          disabled={saving || item.is_active}
                          onClick={async () => {
                            if (!item.installed_path) return;
                            setCkptInput(item.installed_path);
                            await applyPatch({
                              laya_checkpoint_path: item.installed_path,
                              ...(modelsInfo?.runtime_installed ? { laya_enabled: true } : {}),
                            });
                          }}
                          className={cn(
                            'h-7 rounded-md px-2.5 text-[11px] font-medium transition-colors cursor-pointer',
                            item.is_active
                              ? 'border border-[#00df81]/35 bg-[#00df81]/15 text-[#00df81]'
                              : 'border border-white/[0.1] bg-white/[0.06] text-white hover:bg-white/[0.12]'
                          )}
                        >
                          {item.is_active ? 'Active' : 'Use'}
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDeleteModel(item.id, item.installed_path)}
                          title="Remove downloaded weights"
                          className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.03] text-slate-400 hover:text-rose-300 cursor-pointer"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        disabled={Boolean(activeJob && !activeJob.done) || isDownloadingThis}
                        onClick={() => void handleStartDownload(item.id)}
                        className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[#00df81]/30 bg-[#00df81]/12 px-2.5 text-[11px] font-medium text-[#00df81] hover:bg-[#00df81]/20 disabled:opacity-45 cursor-pointer"
                      >
                        <Download className="size-3" />
                        Download
                      </button>
                    )}
                  </div>
                </div>
              );
            })}

            {(modelsInfo?.custom_checkpoints || []).map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.07] bg-[#070a0f]/80 px-3 py-2"
              >
                <div className="min-w-0">
                  <div className="text-xs font-medium text-white">{item.name}</div>
                  <div className="font-mono text-[10px] text-slate-400">
                    Imported · {formatBytesCompact(item.size_bytes)}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={saving || item.is_active}
                    onClick={async () => {
                      if (!item.installed_path) return;
                      setCkptInput(item.installed_path);
                      await applyPatch({
                        laya_checkpoint_path: item.installed_path,
                        ...(modelsInfo?.runtime_installed ? { laya_enabled: true } : {}),
                      });
                    }}
                    className={cn(
                      'h-7 rounded-md px-2.5 text-[11px] font-medium cursor-pointer',
                      item.is_active
                        ? 'border border-[#00df81]/35 bg-[#00df81]/15 text-[#00df81]'
                        : 'border border-white/[0.1] bg-white/[0.06] text-white hover:bg-white/[0.12]'
                    )}
                  >
                    {item.is_active ? 'Active' : 'Use'}
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteModel(item.id, item.installed_path)}
                    title="Remove imported weights"
                    className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.03] text-slate-400 hover:text-rose-300 cursor-pointer"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <input
              id="laya-ckpt-input"
              type="text"
              value={ckptInput}
              onChange={(e) => setCkptInput(e.target.value)}
              placeholder="/path/to/local/laya-typed-decisions"
              className="h-9 min-w-0 flex-1 rounded-lg border border-white/[0.1] bg-[#070a0f] px-3 font-mono text-xs text-white placeholder:text-slate-500 focus:border-[#00df81] focus:outline-none"
            />
            {isTauri() ? (
              <>
                <button
                  type="button"
                  disabled={saving || importing}
                  onClick={() => void handleImportPathDialog(true)}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:bg-white/[0.08] cursor-pointer"
                >
                  <FolderOpen className="size-3.5 text-slate-400" />
                  Import Folder
                </button>
                <button
                  type="button"
                  disabled={saving || importing}
                  onClick={() => void handleImportPathDialog(false)}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:bg-white/[0.08] cursor-pointer"
                >
                  <Upload className="size-3.5 text-slate-400" />
                  Import File
                </button>
              </>
            ) : (
              <>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".npz,.zip,.tar,.tar.gz,.tgz"
                  className="hidden"
                  onChange={(e) => void handleWebFileUpload(e.target.files?.[0])}
                />
                <button
                  type="button"
                  disabled={saving || importing}
                  onClick={() => fileInputRef.current?.click()}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:bg-white/[0.08] cursor-pointer"
                >
                  <Upload className="size-3.5 text-slate-400" />
                  Import File
                </button>
              </>
            )}
            <button
              type="button"
              disabled={saving}
              onClick={() => void applyPatch({ laya_checkpoint_path: ckptInput.trim() || null })}
              className="h-9 rounded-lg bg-white/[0.08] px-3 text-xs font-medium text-white hover:bg-white/[0.14] cursor-pointer"
            >
              Save path
            </button>
          </div>

          {!status?.laya?.runtime_installed && (
            <div className="rounded-lg bg-white/[0.025] px-3 py-2 text-[11px] leading-relaxed text-slate-400">
              Built-in distilled LAYA weights handle fast routing (&lt;2 ms) with zero extra runtime dependencies. To execute full neural Hugging Face checkpoints directly, install <code className="font-mono text-slate-300">laya==0.6.0</code> in your Python environment and toggle the LAYA backend above.
            </div>
          )}

          {status?.laya?.checkpoint_note && cfg.laya_enabled && (
            <p className="text-[11px] text-amber-300">{status.laya.checkpoint_note}</p>
          )}
          {status?.laya?.last_error && (
            <p className="text-[11px] text-rose-300">{status.laya.last_error}</p>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3 px-4 py-3.5 sm:grid-cols-4">
          <label className="space-y-1 text-xs">
            <span className="block text-[11px] text-slate-400">Max input chars</span>
            <input
              type="number"
              min={200}
              max={16000}
              value={cfg.max_input_chars}
              onChange={(e) => void applyPatch({ max_input_chars: Math.max(200, Number(e.target.value) || 2000) })}
              className="h-8 w-full rounded-md border border-white/[0.1] bg-[#070a0f] px-2 font-mono text-xs text-white"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="block text-[11px] text-slate-400">CPU threads</span>
            <input
              type="number"
              min={1}
              max={32}
              value={cfg.cpu_threads}
              onChange={(e) => void applyPatch({ cpu_threads: Math.max(1, Number(e.target.value) || 2) })}
              className="h-8 w-full rounded-md border border-white/[0.1] bg-[#070a0f] px-2 font-mono text-xs text-white"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="block text-[11px] text-slate-400">Timeout (ms)</span>
            <input
              type="number"
              min={50}
              max={10000}
              value={cfg.timeout_ms}
              onChange={(e) => void applyPatch({ timeout_ms: Math.max(50, Number(e.target.value) || 800) })}
              className="h-8 w-full rounded-md border border-white/[0.1] bg-[#070a0f] px-2 font-mono text-xs text-white"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="block text-[11px] text-slate-400">Min confidence</span>
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={cfg.min_confidence}
              onChange={(e) => void applyPatch({ min_confidence: Math.min(1, Math.max(0, Number(e.target.value) || 0.58)) })}
              className="h-8 w-full rounded-md border border-white/[0.1] bg-[#070a0f] px-2 font-mono text-xs text-white"
            />
          </label>
        </div>
      </div>

      <div className="flex items-start gap-2 rounded-xl border border-white/[0.06] bg-white/[0.015] px-3.5 py-2.5 text-[11px] text-slate-400">
        <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-[#00df81]" />
        <span>
          Manual worker counts and approval gates always apply.
        </span>
      </div>
    </div>
  );
}
