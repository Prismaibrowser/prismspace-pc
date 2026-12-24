/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useState } from 'react';
import { RotateCcw, Square, X } from 'lucide-react';
import {
  SwarmAgent,
  AgentStatus,
  STATUS_LABELS,
  STATUS_COLORS,
  isTerminal,
  approveAgent,
  resumeAgent,
  stopAgent,
  deleteAgent,
} from '@/lib/agent-swarm-client';
import { getStoredApiKey } from '@/lib/byok-storage';
import { cn } from '@/lib/utils';

interface AgentCardProps {
  agent: SwarmAgent;
  isSelected: boolean;
  onSelect: () => void;
  onRefresh: () => void;
}

function formatModelShortName(model: string): string {
  const leaf = model.split('/').pop() || model;
  return leaf
    .replace(/-instruct$/i, '')
    .replace(/-latest$/i, '')
    .replace(/-a\d+b$/i, '')
    .replace(/nemotron-3\.5-lightning-30b/i, 'Nemotron 3.5')
    .replace(/nemotron-3\.5-super-vl-120b/i, 'Nemotron VL')
    .replace(/nemotron-3\.5-bolt-e4b/i, 'Nemotron Bolt')
    .replace(/gpt-oss-120b/i, 'GPT-OSS 120B')
    .replace(/gpt-oss-20b/i, 'GPT-OSS 20B');
}

function formatResultPreview(raw: string): string {
  const trimmed = raw.trim();
  const codeMatch = trimmed.match(/Error code:\s*(\d+)/i);
  const msgMatch = trimmed.match(/['"]message['"]\s*:\s*['"]([^'"]+)['"]/i);
  if (msgMatch) {
    return codeMatch ? `Error ${codeMatch[1]} · ${msgMatch[1]}` : msgMatch[1];
  }
  if (codeMatch) {
    return `Request failed (${codeMatch[1]})`;
  }
  return trimmed.replace(/^#+\s*/, '').replace(/[`*_]/g, '');
}

function StatusDot({ status }: { status: AgentStatus }) {
  const isActive = ['initialising', 'planning', 'running'].includes(status);
  const isPaused = status === 'awaiting_approval';
  const color = STATUS_COLORS[status] || '#30d158';

  return (
    <span className="relative flex size-2 flex-shrink-0 items-center justify-center">
      {(isActive || isPaused) && (
        <span
          className="absolute inset-0 rounded-full animate-ping opacity-60"
          style={{ backgroundColor: color }}
        />
      )}
      <span
        className="relative size-2 rounded-full"
        style={{ backgroundColor: color }}
      />
    </span>
  );
}

export function AgentCard({ agent, isSelected, onSelect, onRefresh }: AgentCardProps) {
  const [approving, setApproving] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const handleResume = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setResuming(true);
    try {
      const apiKey = getStoredApiKey(agent.provider) ?? undefined;
      const workerModels = agent.worker_models?.map((wm) => ({
        model: wm.model,
        provider: wm.provider,
        api_key: getStoredApiKey(wm.provider) ?? undefined,
      }));
      await resumeAgent(agent.id, { api_key: apiKey, worker_models: workerModels });
      onSelect();
      onRefresh();
    } finally {
      setResuming(false);
    }
  };

  const handleApprove = async (approved: boolean, e: React.MouseEvent) => {
    e.stopPropagation();
    setApproving(true);
    try {
      await approveAgent(agent.id, approved);
      onRefresh();
    } finally {
      setApproving(false);
    }
  };

  const handleStop = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setStopping(true);
    try {
      await stopAgent(agent.id);
      onRefresh();
    } catch (err) {
      console.error('Failed to stop agent:', err);
      onRefresh();
    } finally {
      setStopping(false);
    }
  };

  const handleDelete = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setDeleting(true);
    try {
      await deleteAgent(agent.id);
      onRefresh();
    } catch (err) {
      console.error('Failed to delete agent:', err);
      onRefresh();
    } finally {
      setDeleting(false);
    }
  };

  const elapsed = Math.max(
    0,
    Math.round((Date.now() - new Date(agent.created_at).getTime()) / 1000),
  );
  const elapsedStr =
    elapsed < 60
      ? `${elapsed}s`
      : elapsed < 3600
      ? `${Math.floor(elapsed / 60)}m`
      : elapsed < 86400
      ? `${Math.floor(elapsed / 3600)}h`
      : `${Math.floor(elapsed / 86400)}d`;

  const statusColor = STATUS_COLORS[agent.status] || '#30d158';
  const statusLabel = STATUS_LABELS[agent.status] || agent.status;
  const terminal = isTerminal(agent.status);
  const isRunning = ['initialising', 'planning', 'running'].includes(agent.status);
  const canResume =
    agent.status === 'failed' ||
    agent.status === 'cancelled' ||
    (agent.resumable && !isRunning && agent.status !== 'awaiting_approval');

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect();
        }
      }}
      className={cn(
        'group relative cursor-pointer rounded-xl px-3 py-2.5 transition-all duration-150 select-none active:scale-[0.985]',
        isSelected
          ? 'bg-white/[0.09] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)] ring-1 ring-white/[0.12]'
          : 'bg-transparent hover:bg-white/[0.04]',
      )}
    >
      {/* Top row: Status dot + Title + Delete */}
      <div className="flex items-center gap-2.5">
        <StatusDot status={agent.status} />
        <p
          className={cn(
            'min-w-0 flex-1 truncate text-[13px] font-medium tracking-[-0.01em]',
            isSelected ? 'text-white' : 'text-white/90',
          )}
          title={agent.objective}
        >
          {agent.objective}
        </p>
        {terminal && (
          <button
            type="button"
            onClick={handleDelete}
            disabled={deleting}
            aria-label="Remove run"
            className="flex size-5 flex-shrink-0 items-center justify-center rounded-md text-white/30 opacity-0 transition-all hover:bg-white/[0.08] hover:text-white/80 group-hover:opacity-100 focus-visible:opacity-100 cursor-pointer"
          >
            <X className="size-3" />
          </button>
        )}
      </div>

      {/* Metadata row */}
      <div className="mt-1 flex items-center gap-1.5 pl-[18px] text-[11px] tabular-nums">
        <span className="font-medium" style={{ color: statusColor }}>
          {statusLabel}
        </span>
        <span className="text-white/25">·</span>
        <span className="truncate text-white/45">
          {formatModelShortName(agent.model)}
        </span>
        <span className="text-white/25">·</span>
        <span className="flex-shrink-0 text-white/40">{elapsedStr}</span>

        {!terminal && (
          <button
            type="button"
            onClick={handleStop}
            disabled={stopping}
            className="ml-auto inline-flex flex-shrink-0 items-center gap-1 rounded-full bg-[#ff453a]/15 px-2 py-0.5 text-[10.5px] font-medium text-[#ff6961] transition-colors hover:bg-[#ff453a]/25 active:scale-95 disabled:opacity-50 cursor-pointer"
            title="Stop run"
          >
            <Square className="size-2 fill-current" />
            {stopping ? 'Stopping…' : 'Stop'}
          </button>
        )}

        {canResume && (
          <button
            type="button"
            onClick={handleResume}
            disabled={resuming}
            className="ml-auto inline-flex flex-shrink-0 items-center gap-1 rounded-full bg-[#30d158]/15 px-2 py-0.5 text-[10.5px] font-medium text-[#30d158] transition-colors hover:bg-[#30d158]/25 active:scale-95 disabled:opacity-50 cursor-pointer"
          >
            <RotateCcw className="size-2.5" />
            {resuming ? 'Resuming…' : 'Resume'}
          </button>
        )}
      </div>

      {/* HITL approval actions */}
      {agent.status === 'awaiting_approval' && (
        <div className="mt-2 pl-[18px]">
          {agent.pending_approval && (
            <p className="mb-2 truncate text-[11px] text-amber-300/90">
              Approve {agent.pending_approval.tool}
            </p>
          )}
          <div className="flex gap-1.5">
            <button
              type="button"
              onClick={(e) => handleApprove(true, e)}
              disabled={approving}
              className="flex-1 rounded-lg bg-[#30d158] py-1 text-[11px] font-semibold text-black transition-opacity hover:opacity-90 active:scale-[0.97] disabled:opacity-50 cursor-pointer"
            >
              Approve
            </button>
            <button
              type="button"
              onClick={(e) => handleApprove(false, e)}
              disabled={approving}
              className="flex-1 rounded-lg bg-white/[0.08] py-1 text-[11px] font-medium text-white/80 transition-colors hover:bg-white/[0.14] active:scale-[0.97] disabled:opacity-50 cursor-pointer"
            >
              Reject
            </button>
          </div>
        </div>
      )}

      {/* Concise single-line preview */}
      {agent.result && terminal && (
        <p className="mt-1 truncate pl-[18px] text-[11px] text-white/40">
          {formatResultPreview(agent.result)}
        </p>
      )}
    </div>
  );
}
