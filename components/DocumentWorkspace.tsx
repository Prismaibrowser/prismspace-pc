/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  ExternalLink,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  Globe,
  Layers,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { isTauri, invoke } from '@tauri-apps/api/core';
import { toast } from 'react-hot-toast';
import { cn } from '@/lib/utils';
import type {
  AgentDocumentState,
  DocumentArtifact,
  DocumentGenerationStage,
  DocumentResearchSource,
  ExcelCellPreview,
  SwarmAgent,
} from '@/lib/agent-swarm-client';
import {
  downloadAgentDocument,
  fetchDocumentPageBlobUrl,
  regenerateAgentDocument,
  revealDocumentLocation,
} from '@/lib/agent-swarm-client';

type DocSubtab = 'preview' | 'steps' | 'sources' | 'output';

const PDF_TEMPLATES = [
  { id: 'modern_report', label: 'Modern Report' },
  { id: 'minimal_editorial', label: 'Minimal Editorial' },
  { id: 'academic', label: 'Academic' },
  { id: 'business_report', label: 'Business Report' },
  { id: 'technical_docs', label: 'Technical Docs' },
] as const;

function formatBytes(bytes: number): string {
  if (!bytes || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDuration(ms?: number | null): string {
  if (ms === null || ms === undefined) return '—';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

async function openSourceUrl(url: string) {
  if (!url || url.startsWith('workspace://')) return;
  if (isTauri()) {
    try {
      await invoke('open_external_url', { url });
      return;
    } catch {
      try {
        await invoke('open_media_url', { url });
        return;
      } catch {
        // fallback below
      }
    }
  }
  window.open(url, '_blank', 'noopener,noreferrer');
}

export function DocumentWorkspace({
  agent,
  documentState,
  onStateUpdated,
  feedbackRating,
  onRateFeedback,
  submittingFeedback = false,
}: {
  agent: SwarmAgent;
  documentState: AgentDocumentState | null;
  onStateUpdated?: (next: AgentDocumentState) => void;
  feedbackRating?: 'good' | 'bad';
  onRateFeedback?: (rating: 'good' | 'bad', note?: string) => Promise<void> | void;
  submittingFeedback?: boolean;
}) {
  const [subtab, setSubtab] = useState<DocSubtab>('preview');
  const [flaggingDoc, setFlaggingDoc] = useState(false);
  const [docFlagNote, setDocFlagNote] = useState('');
  const [currentPage, setCurrentPage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const [pageImgUrl, setPageImgUrl] = useState<string | null>(null);
  const [pageLoading, setPageLoading] = useState(false);

  const [activeSheetIdx, setActiveSheetIdx] = useState(0);
  const [selectedCell, setSelectedCell] = useState<ExcelCellPreview | null>(null);

  const [expandedStageIds, setExpandedStageIds] = useState<Record<string, boolean>>({});
  const [sourceFilter, setSourceFilter] = useState<'all' | 'extracted' | 'issues'>('all');
  const [selectedTemplate, setSelectedTemplate] = useState<string>('modern_report');
  const [regenerating, setRegenerating] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const artifacts = documentState?.artifacts ?? [];
  const activeArtifact: DocumentArtifact | null = useMemo(() => {
    if (!artifacts.length) return null;
    if (documentState?.active_document_id) {
      const found = artifacts.find((a) => a.doc_id === documentState.active_document_id);
      if (found) return found;
    }
    return artifacts[artifacts.length - 1];
  }, [artifacts, documentState?.active_document_id]);

  // Auto-show Generation Steps while active and no artifact exists yet
  useEffect(() => {
    if (documentState?.active && !activeArtifact) {
      setSubtab('steps');
    } else if (!documentState?.active && activeArtifact && subtab === 'steps') {
      setSubtab('preview');
    }
  }, [documentState?.active, activeArtifact?.doc_id]);

  useEffect(() => {
    if (activeArtifact?.template) {
      setSelectedTemplate(activeArtifact.template);
    }
    setCurrentPage(1);
    setActiveSheetIdx(0);
    setSelectedCell(null);
  }, [activeArtifact?.doc_id]);

  // Fetch rendered PDF page PNG via authenticated prismFetch
  useEffect(() => {
    let revokedUrl: string | null = null;
    let cancelled = false;
    if (!activeArtifact || activeArtifact.format !== 'pdf') {
      setPageImgUrl(null);
      return;
    }
    setPageLoading(true);
    fetchDocumentPageBlobUrl(agent.id, activeArtifact.doc_id, currentPage)
      .then((blobUrl) => {
        if (cancelled) {
          URL.revokeObjectURL(blobUrl);
          return;
        }
        revokedUrl = blobUrl;
        setPageImgUrl(blobUrl);
      })
      .catch(() => {
        if (!cancelled) setPageImgUrl(null);
      })
      .finally(() => {
        if (!cancelled) setPageLoading(false);
      });
    return () => {
      cancelled = true;
      if (revokedUrl) URL.revokeObjectURL(revokedUrl);
    };
  }, [agent.id, activeArtifact?.doc_id, activeArtifact?.format, currentPage]);

  const stages: DocumentGenerationStage[] = documentState?.stages ?? [];
  const sources: DocumentResearchSource[] = documentState?.research?.sources ?? [];
  const claims = documentState?.research?.claims ?? [];
  const conflicts = documentState?.research?.conflicts ?? [];
  const limitations = documentState?.research?.limitations ?? [];

  const filteredSources = useMemo(() => {
    if (sourceFilter === 'extracted') return sources.filter((s) => s.extraction_status === 'extracted');
    if (sourceFilter === 'issues') {
      return sources.filter(
        (s) => s.extraction_status !== 'extracted' || s.verification_status === 'conflicting' || s.verification_status === 'unverified',
      );
    }
    return sources;
  }, [sources, sourceFilter]);

  const activeSheet = activeArtifact?.workbook_preview?.sheets?.[activeSheetIdx] ?? null;

  const handleDownload = async () => {
    if (!activeArtifact) return;
    setDownloading(true);
    try {
      await downloadAgentDocument(agent.id, activeArtifact.doc_id, activeArtifact.file_name);
      toast.success(`Downloaded ${activeArtifact.file_name}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Download failed');
    } finally {
      setDownloading(false);
    }
  };

  const handleRegenerate = async () => {
    if (!activeArtifact) return;
    setRegenerating(true);
    try {
      const res = await regenerateAgentDocument(
        agent.id,
        activeArtifact.doc_id,
        activeArtifact.format === 'pdf' ? selectedTemplate : undefined,
      );
      if (res.state && onStateUpdated) onStateUpdated(res.state);
      toast.success('Document regenerated');
      setSubtab('preview');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Regeneration failed');
    } finally {
      setRegenerating(false);
    }
  };

  if (!documentState?.enabled && !documentState?.active && artifacts.length === 0) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-center">
        <div className="max-w-sm space-y-2">
          <FileText className="mx-auto size-7 text-white/30" />
          <p className="text-sm font-medium text-white/80">Document Workspace</p>
          <p className="text-xs text-white/45 leading-relaxed">
            Ask the swarm to research a topic and build a PDF report or Excel workbook to view live previews, generation stages, and verified sources here.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#090c12]">
      {/* Compact Header & Subtab Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] px-5 py-2.5">
        <div className="flex items-center gap-2.5 min-w-0">
          {documentState?.generation_type === 'excel' ? (
            <FileSpreadsheet className="size-4 flex-shrink-0 text-[#00df81]" />
          ) : (
            <FileText className="size-4 flex-shrink-0 text-[#00df81]" />
          )}
          <span className="truncate text-xs font-semibold text-white">
            {activeArtifact?.title || (documentState?.generation_type === 'excel' ? 'Excel Workbook' : 'PDF Document')}
          </span>
          {documentState?.active && (
            <span className="inline-flex items-center gap-1 rounded-full bg-[#00df81]/10 px-2 py-0.5 text-[11px] font-medium text-[#00df81]">
              <Loader2 className="size-3 animate-spin" />
              Running
            </span>
          )}
          {activeArtifact && onRateFeedback && (
            <div className="ml-1 flex items-center gap-1">
              <button
                type="button"
                disabled={submittingFeedback}
                onClick={() => {
                  setFlaggingDoc(false);
                  void onRateFeedback('good');
                }}
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[11px] font-medium transition-colors cursor-pointer',
                  feedbackRating === 'good'
                    ? 'border-[#00df81]/45 bg-[#00df81]/15 text-[#00df81]'
                    : 'border-white/[0.1] bg-white/[0.04] text-white/70 hover:bg-white/[0.09] hover:text-white',
                )}
                title="Helpful result (trains ORPO model)"
              >
                <ThumbsUp className="size-3" />
              </button>
              <button
                type="button"
                disabled={submittingFeedback}
                onClick={() => setFlaggingDoc((prev) => !prev)}
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[11px] font-medium transition-colors cursor-pointer',
                  feedbackRating === 'bad' || flaggingDoc
                    ? 'border-[#ff453a]/45 bg-[#ff453a]/15 text-[#ff6961]'
                    : 'border-white/[0.1] bg-white/[0.04] text-white/70 hover:bg-white/[0.09] hover:text-white',
                )}
                title="Needs improvement (saves mistake rule to ORPO)"
              >
                <ThumbsDown className="size-3" />
              </button>
            </div>
          )}
        </div>

        <div className="flex items-center gap-1 rounded-lg border border-white/[0.08] bg-white/[0.03] p-0.5">
          {([
            { id: 'preview' as DocSubtab, label: 'Preview', icon: Layers },
            { id: 'steps' as DocSubtab, label: 'Generation Steps', icon: Clock },
            {
              id: 'sources' as DocSubtab,
              label: `Research Sources${sources.length ? ` (${sources.length})` : ''}`,
              icon: Globe,
            },
            { id: 'output' as DocSubtab, label: 'Output', icon: Download },
          ]).map((tab) => {
            const Icon = tab.icon;
            const active = subtab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setSubtab(tab.id)}
                className={cn(
                  'inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors cursor-pointer',
                  active ? 'bg-white/[0.12] text-white' : 'text-white/55 hover:text-white/85',
                )}
              >
                <Icon className="size-3.5" />
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Subtab Content */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* A. PREVIEW */}
        {subtab === 'preview' && (
          <div className="flex h-full min-h-0 flex-col">
            {!activeArtifact ? (
              <div className="flex flex-1 items-center justify-center p-8 text-center">
                <div className="space-y-2">
                  <Loader2 className="mx-auto size-5 animate-spin text-[#00df81]" />
                  <p className="text-xs text-white/60">
                    Waiting for document rendering to complete. Inspect progress in Generation Steps.
                  </p>
                </div>
              </div>
            ) : activeArtifact.format === 'pdf' ? (
              <>
                <div className="flex items-center justify-between border-b border-white/[0.07] bg-white/[0.02] px-4 py-2">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={currentPage <= 1}
                      onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                      className="inline-flex size-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.04] text-white/75 hover:bg-white/[0.08] disabled:opacity-35 cursor-pointer"
                      aria-label="Previous page"
                    >
                      <ChevronLeft className="size-3.5" />
                    </button>
                    <span className="text-xs text-white/75 tabular-nums">
                      Page {currentPage} / {activeArtifact.page_count}
                    </span>
                    <button
                      type="button"
                      disabled={currentPage >= activeArtifact.page_count}
                      onClick={() => setCurrentPage((p) => Math.min(activeArtifact.page_count, p + 1))}
                      className="inline-flex size-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.04] text-white/75 hover:bg-white/[0.08] disabled:opacity-35 cursor-pointer"
                      aria-label="Next page"
                    >
                      <ChevronRight className="size-3.5" />
                    </button>
                    {activeArtifact.auto_repaired && (
                      <span className="ml-2 rounded-md bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-300">
                        Auto-adjusted margins
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setZoom((z) => Math.max(60, z - 15))}
                      className="inline-flex size-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.04] text-white/75 hover:bg-white/[0.08] cursor-pointer"
                      aria-label="Zoom out"
                    >
                      <ZoomOut className="size-3.5" />
                    </button>
                    <span className="w-11 text-center text-xs text-white/70 tabular-nums">{zoom}%</span>
                    <button
                      type="button"
                      onClick={() => setZoom((z) => Math.min(180, z + 15))}
                      className="inline-flex size-7 items-center justify-center rounded-md border border-white/[0.08] bg-white/[0.04] text-white/75 hover:bg-white/[0.08] cursor-pointer"
                      aria-label="Zoom in"
                    >
                      <ZoomIn className="size-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={handleDownload}
                      disabled={downloading}
                      className="ml-2 inline-flex h-7 items-center gap-1.5 rounded-md bg-[#00df81] px-2.5 text-xs font-semibold text-black hover:opacity-90 cursor-pointer"
                    >
                      <Download className="size-3.5" />
                      Download
                    </button>
                  </div>
                </div>

                <div className="min-h-0 flex-1 overflow-auto bg-[#06080c] p-6">
                  <div className="mx-auto flex justify-center">
                    {pageLoading ? (
                      <div className="flex h-64 items-center gap-2 text-xs text-white/50">
                        <Loader2 className="size-4 animate-spin text-[#00df81]" />
                        Rendering page {currentPage}...
                      </div>
                    ) : pageImgUrl ? (
                      <img
                        src={pageImgUrl}
                        alt={`${activeArtifact.title} page ${currentPage}`}
                        style={{ width: `${Math.round(620 * (zoom / 100))}px` }}
                        className="max-w-none rounded-md border border-white/10 bg-white shadow-2xl"
                      />
                    ) : (
                      <p className="text-xs text-white/45">Unable to load page image.</p>
                    )}
                  </div>
                </div>
              </>
            ) : (
              /* EXCEL WORKBOOK PREVIEW */
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] bg-white/[0.02] px-4 py-2">
                  <div className="flex items-center gap-1 overflow-x-auto">
                    {(activeArtifact.workbook_preview?.sheets ?? []).map((sheet, idx) => (
                      <button
                        key={sheet.name}
                        type="button"
                        onClick={() => {
                          setActiveSheetIdx(idx);
                          setSelectedCell(null);
                        }}
                        className={cn(
                          'inline-flex h-7 items-center rounded-md px-2.5 text-xs font-medium whitespace-nowrap cursor-pointer transition-colors',
                          idx === activeSheetIdx
                            ? 'bg-[#00df81]/15 text-[#00df81]'
                            : 'text-white/60 hover:bg-white/[0.05] hover:text-white',
                        )}
                      >
                        {sheet.name}
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-white/55 tabular-nums">
                      {activeArtifact.formula_count ?? 0} formulas
                      {(activeArtifact.error_count ?? 0) > 0 && (
                        <span className="ml-1.5 text-[#ff6961]">· {activeArtifact.error_count} error(s)</span>
                      )}
                    </span>
                    <button
                      type="button"
                      onClick={handleDownload}
                      disabled={downloading}
                      className="inline-flex h-7 items-center gap-1.5 rounded-md bg-[#00df81] px-2.5 text-xs font-semibold text-black hover:opacity-90 cursor-pointer"
                    >
                      <Download className="size-3.5" />
                      Download XLSX
                    </button>
                  </div>
                </div>

                {/* Formula Inspection Bar */}
                <div className="flex items-center gap-3 border-b border-white/[0.07] bg-[#0d1118] px-4 py-1.5 font-mono text-xs">
                  <span className="rounded bg-white/[0.06] px-1.5 py-0.5 text-[11px] text-white/75 min-w-[44px] text-center">
                    {selectedCell?.address || 'A1'}
                  </span>
                  <span className="text-[#00df81]/80 font-semibold">fx</span>
                  <span className="truncate text-white/80">
                    {selectedCell ? selectedCell.raw || '(empty)' : 'Click any cell to inspect formula and number format'}
                  </span>
                  {selectedCell?.is_formula && (
                    <span className="ml-auto flex-shrink-0 text-[11px] text-white/50">
                      Value: {selectedCell.display} ({selectedCell.number_format})
                    </span>
                  )}
                </div>

                <div className="min-h-0 flex-1 overflow-auto p-3">
                  {activeSheet ? (
                    <div className="space-y-3">
                      <div className="overflow-auto rounded-lg border border-white/[0.08]">
                        <table className="border-collapse text-left text-xs">
                          <thead>
                            <tr className="bg-[#111722] text-white/45">
                              <th className="w-10 border-b border-r border-white/[0.07] px-2 py-1 text-center font-mono text-[10px]" />
                              {(activeSheet.rows[0] ?? []).map((cell) => (
                                <th
                                  key={cell.col}
                                  className="min-w-[110px] border-b border-r border-white/[0.07] px-2.5 py-1 text-center font-mono text-[10px] font-medium"
                                >
                                  {cell.col}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {activeSheet.rows.map((row, rIdx) => (
                              <tr key={rIdx} className="hover:bg-white/[0.02]">
                                <td className="border-b border-r border-white/[0.07] bg-[#111722]/70 px-2 py-1 text-center font-mono text-[10px] text-white/40 tabular-nums">
                                  {rIdx + 1}
                                </td>
                                {row.map((cell) => {
                                  const isSel = selectedCell?.address === cell.address;
                                  return (
                                    <td
                                      key={cell.address}
                                      onClick={() => setSelectedCell(cell)}
                                      className={cn(
                                        'max-w-[260px] truncate border-b border-r border-white/[0.06] px-2.5 py-1.5 cursor-pointer',
                                        cell.is_header && 'bg-[#162032] font-semibold text-white',
                                        cell.bold && !cell.is_header && 'font-semibold text-white/95',
                                        !cell.bold && !cell.is_header && 'text-white/75',
                                        cell.error && 'bg-[#ff453a]/15 text-[#ff6961]',
                                        isSel && 'ring-1 ring-inset ring-[#00df81] bg-[#00df81]/[0.08]',
                                      )}
                                      title={cell.is_formula ? `${cell.raw} → ${cell.display}` : cell.display}
                                    >
                                      {cell.display}
                                    </td>
                                  );
                                })}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>

                      {activeSheet.charts.length > 0 && (
                        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-white/[0.07] bg-white/[0.02] px-3 py-2 text-xs text-white/70">
                          <span className="font-medium text-white/90">Embedded Excel Charts:</span>
                          {activeSheet.charts.map((c, i) => (
                            <span key={i} className="rounded bg-white/[0.06] px-2 py-0.5 text-[11px]">
                              {c.title} ({c.type})
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="p-4 text-xs text-white/50">No worksheet data available.</p>
                  )}
                </div>
              </>
            )}
          </div>
        )}

        {/* B. GENERATION STEPS */}
        {subtab === 'steps' && (
          <div className="mx-auto max-w-3xl p-5">
            <div className="mb-4 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-white">Generation Pipeline</h3>
                <p className="text-xs text-white/45">
                  Live backend execution timeline and diagnostics.
                </p>
              </div>
              {documentState?.generation_type && (
                <span className="rounded-md bg-white/[0.05] px-2.5 py-1 text-xs font-medium text-white/75">
                  {documentState.generation_type.toUpperCase()} Workflow
                </span>
              )}
            </div>

            <div className="space-y-2">
              {stages.map((st, idx) => {
                const isExpanded = !!expandedStageIds[st.stage_id];
                const isRunning = st.status === 'running';
                const isDone = st.status === 'completed';
                const isAttn = st.status === 'needs_attention';
                const isFail = st.status === 'failed';
                const isSkip = st.status === 'skipped';

                return (
                  <div
                    key={st.stage_id}
                    className={cn(
                      'rounded-xl border transition-colors',
                      isRunning
                        ? 'border-[#00df81]/35 bg-[#00df81]/[0.04]'
                        : isFail
                          ? 'border-[#ff453a]/35 bg-[#ff453a]/[0.04]'
                          : 'border-white/[0.07] bg-white/[0.02]',
                    )}
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedStageIds((prev) => ({ ...prev, [st.stage_id]: !prev[st.stage_id] }))
                      }
                      className="flex w-full items-center gap-3 px-4 py-3 text-left cursor-pointer"
                    >
                      <span className="flex size-5 flex-shrink-0 items-center justify-center">
                        {isRunning && <Loader2 className="size-4 animate-spin text-[#00df81]" />}
                        {isDone && <CheckCircle2 className="size-4 text-[#00df81]" />}
                        {isAttn && <AlertTriangle className="size-4 text-amber-400" />}
                        {isFail && <ShieldAlert className="size-4 text-[#ff6961]" />}
                        {(st.status === 'waiting' || isSkip) && (
                          <span className="size-2 rounded-full bg-white/25" />
                        )}
                      </span>

                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-medium text-white">
                            {idx + 1}. {st.stage_name}
                          </span>
                          <span
                            className={cn(
                              'rounded px-1.5 py-0.5 text-[10px] font-medium',
                              isDone && 'bg-[#00df81]/12 text-[#00df81]',
                              isRunning && 'bg-[#00df81]/15 text-[#00df81]',
                              isAttn && 'bg-amber-400/15 text-amber-300',
                              isFail && 'bg-[#ff453a]/15 text-[#ff6961]',
                              isSkip && 'bg-white/[0.05] text-white/40',
                              st.status === 'waiting' && 'bg-white/[0.05] text-white/50',
                            )}
                          >
                            {st.status === 'needs_attention' ? 'Needs attention' : st.status}
                          </span>
                        </div>
                        <p className="mt-0.5 text-xs text-white/50">{st.description}</p>
                      </div>

                      <span className="font-mono text-[11px] text-white/45 tabular-nums">
                        {formatDuration(st.duration_ms)}
                      </span>
                      {(st.diagnostics || st.error_details) && (
                        <ChevronDown
                          className={cn(
                            'size-3.5 text-white/40 transition-transform',
                            isExpanded && 'rotate-180',
                          )}
                        />
                      )}
                    </button>

                    {isExpanded && (st.diagnostics || st.error_details) && (
                      <div className="border-t border-white/[0.06] bg-black/25 px-4 py-2.5 text-xs space-y-1">
                        {st.diagnostics && (
                          <p className="font-mono text-[11px] text-white/70">{st.diagnostics}</p>
                        )}
                        {st.error_details && (
                          <p className="font-mono text-[11px] text-amber-300">{st.error_details}</p>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* C. RESEARCH SOURCES */}
        {subtab === 'sources' && (
          <div className="mx-auto max-w-4xl p-5 space-y-4">
            {!documentState?.research?.required && sources.length === 0 ? (
              <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-6 text-center space-y-1.5">
                <Globe className="mx-auto size-6 text-white/35" />
                <p className="text-sm font-medium text-white/85">No External Web Research Required</p>
                <p className="text-xs text-white/50">
                  This document was generated directly from your request and supplied data without external browsing.
                </p>
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-semibold text-white">Verified Research Sources</h3>
                    <p className="text-xs text-white/45">
                      Retrieved via Obscura Browser · {claims.length} grounded claim(s) · {conflicts.length} conflict(s)
                    </p>
                  </div>
                  <div className="flex items-center gap-1 rounded-lg border border-white/[0.08] bg-white/[0.03] p-0.5">
                    {(['all', 'extracted', 'issues'] as const).map((f) => (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setSourceFilter(f)}
                        className={cn(
                          'rounded-md px-2.5 py-1 text-xs capitalize cursor-pointer',
                          sourceFilter === f ? 'bg-white/[0.12] text-white' : 'text-white/50 hover:text-white/80',
                        )}
                      >
                        {f}
                      </button>
                    ))}
                  </div>
                </div>

                {conflicts.length > 0 && (
                  <div className="rounded-xl border border-amber-400/25 bg-amber-400/[0.05] p-3.5 space-y-1.5">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                      <AlertTriangle className="size-3.5" />
                      Conflicting Figures Preserved ({conflicts.length})
                    </div>
                    {conflicts.map((c, i) => (
                      <p key={i} className="text-xs text-white/75">
                        {c.summary}
                      </p>
                    ))}
                  </div>
                )}

                {limitations.length > 0 && (
                  <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3 text-xs text-white/60 space-y-1">
                    {limitations.map((lim, i) => (
                      <p key={i}>• {lim}</p>
                    ))}
                  </div>
                )}

                <div className="space-y-2">
                  {filteredSources.map((src) => {
                    const isOk = src.extraction_status === 'extracted';
                    const isConflict = src.verification_status === 'conflicting';
                    const isCorrob = src.verification_status === 'corroborated';
                    return (
                      <div
                        key={src.source_id}
                        className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-3.5 space-y-2"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-[11px] font-semibold text-[#00df81]">
                                [{src.source_id}]
                              </span>
                              <span className="text-xs font-semibold text-white truncate max-w-md">
                                {src.title}
                              </span>
                              <span className="rounded bg-white/[0.06] px-1.5 py-0.5 text-[10px] text-white/60">
                                {src.source_type}
                              </span>
                            </div>
                            <div className="flex flex-wrap items-center gap-3 text-[11px] text-white/45">
                              <span>{src.domain}</span>
                              {(src.author || src.organization) && (
                                <span>· {src.author || src.organization}</span>
                              )}
                              {src.publication_date && <span>· {src.publication_date}</span>}
                              <span>· {src.supporting_claims} claim(s)</span>
                            </div>
                          </div>

                          <div className="flex flex-shrink-0 items-center gap-2">
                            <span
                              className={cn(
                                'rounded px-2 py-0.5 text-[10px] font-medium',
                                !isOk && 'bg-[#ff453a]/15 text-[#ff6961]',
                                isOk && isConflict && 'bg-amber-400/15 text-amber-300',
                                isOk && isCorrob && 'bg-[#00df81]/15 text-[#00df81]',
                                isOk && !isConflict && !isCorrob && 'bg-white/[0.08] text-white/75',
                              )}
                            >
                              {isOk ? src.verification_status : src.extraction_status}
                            </span>
                            {src.url && !src.url.startsWith('workspace://') && (
                              <button
                                type="button"
                                onClick={() => void openSourceUrl(src.url)}
                                className="inline-flex h-7 items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2 text-[11px] text-white/75 hover:bg-white/[0.1] hover:text-white cursor-pointer"
                              >
                                <ExternalLink className="size-3" />
                                Open
                              </button>
                            )}
                          </div>
                        </div>

                        {src.error_reason && (
                          <p className="text-[11px] text-[#ff6961]/90">{src.error_reason}</p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        )}

        {/* D. OUTPUT */}
        {subtab === 'output' && (
          <div className="mx-auto max-w-2xl p-6 space-y-5">
            {!activeArtifact ? (
              <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-6 text-center text-xs text-white/55">
                Output file is not ready yet. Check Generation Steps for live status.
              </div>
            ) : (
              <>
                <div className="rounded-xl border border-white/[0.1] bg-white/[0.03] p-5 space-y-4">
                  <div className="flex items-start justify-between gap-4">
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <Sparkles className="size-4 text-[#00df81]" />
                        <h3 className="text-sm font-semibold text-white truncate">
                          {activeArtifact.file_name}
                        </h3>
                      </div>
                      <div className="flex flex-wrap items-center gap-3 text-xs text-white/55 tabular-nums">
                        <span>{activeArtifact.format.toUpperCase()}</span>
                        <span>· {formatBytes(activeArtifact.file_size)}</span>
                        <span>
                          · {activeArtifact.page_count}{' '}
                          {activeArtifact.format === 'pdf' ? 'page(s)' : 'worksheet(s)'}
                        </span>
                        <span>· {new Date(activeArtifact.created_at).toLocaleString()}</span>
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <button
                      type="button"
                      onClick={handleDownload}
                      disabled={downloading}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#00df81] px-3.5 text-xs font-semibold text-black hover:opacity-90 disabled:opacity-50 cursor-pointer"
                    >
                      <Download className="size-3.5" />
                      {downloading ? 'Downloading…' : 'Download File'}
                    </button>

                    {activeArtifact.format === 'pdf' && (
                      <div className="flex items-center gap-1.5">
                        <select
                          value={selectedTemplate}
                          onChange={(e) => setSelectedTemplate(e.target.value)}
                          className="h-8 rounded-lg border border-white/[0.12] bg-[#0e131c] px-2.5 text-xs text-white focus:outline-none"
                          aria-label="PDF template"
                        >
                          {PDF_TEMPLATES.map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.label}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          onClick={handleRegenerate}
                          disabled={regenerating}
                          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 text-xs font-medium text-white hover:bg-white/[0.1] disabled:opacity-50 cursor-pointer"
                        >
                          <RefreshCw className={cn('size-3.5', regenerating && 'animate-spin')} />
                          Regenerate
                        </button>
                      </div>
                    )}

                    {activeArtifact.format === 'excel' && (
                      <button
                        type="button"
                        onClick={handleRegenerate}
                        disabled={regenerating}
                        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 text-xs font-medium text-white hover:bg-white/[0.1] disabled:opacity-50 cursor-pointer"
                      >
                        <RefreshCw className={cn('size-3.5', regenerating && 'animate-spin')} />
                        Regenerate
                      </button>
                    )}

                    {isTauri() && (
                      <button
                        type="button"
                        onClick={() =>
                          void revealDocumentLocation(activeArtifact.file_path).catch((e) =>
                            toast.error(e instanceof Error ? e.message : 'Unable to open location'),
                          )
                        }
                        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 text-xs font-medium text-white/85 hover:bg-white/[0.1] cursor-pointer"
                      >
                        <FolderOpen className="size-3.5" />
                        Open File Location
                      </button>
                    )}
                  </div>
                </div>

                {/* Validation Summary */}
                <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-4 space-y-2.5">
                  <h4 className="text-xs font-semibold text-white/90">Validation Summary</h4>
                  <div className="space-y-1.5">
                    {(activeArtifact.checks ?? []).map((chk, idx) => (
                      <div key={idx} className="flex items-center justify-between text-xs">
                        <span className="flex items-center gap-2 text-white/80">
                          {chk.passed ? (
                            <CheckCircle2 className="size-3.5 text-[#00df81]" />
                          ) : (
                            <AlertTriangle className="size-3.5 text-amber-400" />
                          )}
                          {chk.name}
                        </span>
                        <span className="text-white/50">{chk.detail}</span>
                      </div>
                    ))}
                  </div>
                  {activeArtifact.warnings.length > 0 && (
                    <div className="mt-2 rounded-lg border border-amber-400/25 bg-amber-400/[0.05] p-2.5 text-xs text-amber-200 space-y-1">
                      {activeArtifact.warnings.map((w, i) => (
                        <p key={i}>• {w}</p>
                      ))}
                    </div>
                  )}
                </div>

                {/* ORPO Feedback Card after document output */}
                {onRateFeedback && (
                  <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-4 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <p className="text-xs font-semibold text-white">Was this document helpful?</p>
                        <p className="text-[11px] text-white/50">
                          Your rating feeds directly into ORPO learning so future agent outputs improve.
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={submittingFeedback}
                          onClick={() => {
                            setFlaggingDoc(false);
                            void onRateFeedback('good');
                          }}
                          className={cn(
                            'inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors cursor-pointer',
                            feedbackRating === 'good'
                              ? 'border-[#00df81]/45 bg-[#00df81]/15 text-[#00df81]'
                              : 'border-white/[0.1] bg-white/[0.05] text-white/80 hover:bg-white/[0.1]',
                          )}
                        >
                          <ThumbsUp className="size-3.5" />
                          Helpful
                        </button>
                        <button
                          type="button"
                          disabled={submittingFeedback}
                          onClick={() => setFlaggingDoc((prev) => !prev)}
                          className={cn(
                            'inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors cursor-pointer',
                            feedbackRating === 'bad' || flaggingDoc
                              ? 'border-[#ff453a]/45 bg-[#ff453a]/15 text-[#ff6961]'
                              : 'border-white/[0.1] bg-white/[0.05] text-white/80 hover:bg-white/[0.1]',
                          )}
                        >
                          <ThumbsDown className="size-3.5" />
                          Needs Work
                        </button>
                      </div>
                    </div>

                    {flaggingDoc && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          setFlaggingDoc(false);
                          const note = docFlagNote.trim();
                          setDocFlagNote('');
                          void onRateFeedback('bad', note);
                        }}
                        className="flex items-center gap-2 rounded-lg border border-[#ff453a]/25 bg-[#ff453a]/[0.06] p-2"
                      >
                        <input
                          type="text"
                          value={docFlagNote}
                          onChange={(e) => setDocFlagNote(e.target.value)}
                          placeholder="What went wrong or was missing? (optional)"
                          className="min-w-0 flex-1 bg-transparent px-2 text-xs text-white placeholder:text-white/40 focus:outline-none"
                        />
                        <button
                          type="submit"
                          disabled={submittingFeedback}
                          className="inline-flex h-7 items-center rounded-md bg-[#ff453a] px-3 text-xs font-medium text-white hover:opacity-90 cursor-pointer"
                        >
                          Save to ORPO
                        </button>
                      </form>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
