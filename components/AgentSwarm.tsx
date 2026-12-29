/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

/**
 * components/AgentSwarm.tsx
 * ──────────────────────────
 * Centered dialog Agent Swarm orchestration dashboard.
 * Redesigned with PrismSpace High-Voltage design system.
 * Shows live agent status, log streaming, HITL controls, and a task launcher.
 */

import { Component, useState, useEffect, useRef, useCallback, useMemo, type ReactNode } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { BorderBeam } from 'border-beam';
import { AgentSwarmIcon } from '@/components/tools/ToolIcons';
import { useLiveQuery } from 'dexie-react-hooks';
import { prismFetch } from '@/lib/desktop-api';
import { openMediaUrl } from '@/lib/desktop-settings';
import { processMediaActionEvent } from '@/lib/media-client';
import {
  Activity,
  AlertCircle,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  Clipboard,
  Code2,
  Copy,
  Cpu,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  FolderOpen,
  GitBranch,
  Globe,
  History,
  KeyRound,
  Layers,
  ListTree,
  Lock,
  MessageSquare,
  Mic,
  Music2,
  Play,
  Plus,
  Radio,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  TerminalSquare,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { StatefulButton } from '@/components/ui/stateful-button';
import { GradientButton } from '@/components/kokonutui/gradient-button';
import { AIPrompt, type AIPromptModel } from '@/components/kokonutui/ai-prompt';
import {
  BYOK_PROVIDERS,
  getConfiguredProvidersSnapshot,
  getStoredApiKey,
  getAllPromptModels,
  getProviderForModel as getByokProviderForModel,
  isProviderConfigured,
  getIntelligentByokWorkerModels,
  type ByokProviderId,
} from '@/lib/byok-storage';
import { ByokModal, getProviderIcon } from '@/components/ByokModal';
import { SwarmModelSelect } from './SwarmModelSelect';
import { SwarmExecutionPlan, resolveAgentPlanSteps } from './SwarmExecutionPlan';
import { cn } from '@/lib/utils';
import {
  MCP_SERVER_REGISTRY,
  FEATURED_MCP_SERVERS,
  ALL_MCP_SERVERS,
  getMcpServerMeta,
  getMcpServerForEnvKey,
  renderMcpServerIcon,
  type McpServerMeta,
} from '@/lib/mcp-catalog';

// ── Custom dark-themed Select component ─────────────────────────────────────
interface SelectOption { value: string; label: ReactNode; }
interface StyledSelectProps {
  value: string;
  onChange: (val: string) => void;
  options: SelectOption[];
  className?: string;
}

function StyledSelect({ value, onChange, options, className = '' }: StyledSelectProps) {
  return (
    <div className={`relative ${className}`} style={{ userSelect: 'none' }}>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        style={{
          width: '100%',
          appearance: 'none',
          borderRadius: 'var(--prism-radius-lg)',
          border: '1px solid var(--prism-border-card)',
          background: 'var(--prism-board)',
          padding: '10px 36px 10px 12px',
          fontSize: '0.8125rem',
          color: '#fff',
          outline: 'none',
          transition: 'border-color 0.2s',
          fontFamily: "'JetBrains Mono', monospace",
        }}
      >
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {typeof opt.label === 'string' ? opt.label : opt.value}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2 text-white/40" />
    </div>
  );
}

// ── Lightweight inline Markdown renderer ─────────────────────────────────────
function MarkdownRenderer({ content }: { content: string }) {
  const lines = content.split('\n');
  const elements: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.startsWith('```')) {
      const lang = line.slice(3).trim();
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith('```')) {
        codeLines.push(lines[i]);
        i++;
      }
      elements.push(
        <pre key={`cb-${i}`} style={{ background: 'rgba(0,0,0,0.5)', border: '1px solid rgba(255,255,255,0.08)', borderRadius: '8px', padding: '12px 14px', overflowX: 'auto', margin: '8px 0', fontSize: '0.78rem', lineHeight: 1.6, color: '#a5f3c0', fontFamily: 'monospace' }}>
          {lang && <span style={{ display: 'block', fontSize: '0.65rem', color: 'rgba(255,255,255,0.3)', marginBottom: '6px', textTransform: 'uppercase', letterSpacing: '0.08em' }}>{lang}</span>}
          <code>{codeLines.join('\n')}</code>
        </pre>
      );
      i++; continue;
    }

    // Headings
    if (line.startsWith('### ')) { elements.push(<h5 key={`h5-${i}`} style={{ color: '#fff', fontWeight: 700, fontSize: '0.85rem', margin: '12px 0 4px' }}>{inlineMarkdown(line.slice(4))}</h5>); i++; continue; }
    if (line.startsWith('## '))  { elements.push(<h4 key={`h4-${i}`} style={{ color: '#fff', fontWeight: 700, fontSize: '0.95rem', margin: '14px 0 5px' }}>{inlineMarkdown(line.slice(3))}</h4>); i++; continue; }
    if (line.startsWith('# '))   { elements.push(<h3 key={`h3-${i}`} style={{ color: '#fff', fontWeight: 800, fontSize: '1.05rem', margin: '16px 0 6px' }}>{inlineMarkdown(line.slice(2))}</h3>); i++; continue; }

    // Horizontal rule
    if (/^[-*_]{3,}$/.test(line.trim())) {
      elements.push(<hr key={`hr-${i}`} style={{ border: 'none', borderTop: '1px solid rgba(255,255,255,0.1)', margin: '12px 0' }} />);
      i++; continue;
    }

    // Unordered list block
    if (/^[-*+] /.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*+] /.test(lines[i])) { items.push(lines[i].replace(/^[-*+] /, '')); i++; }
      elements.push(
        <ul key={`ul-${i}`} style={{ margin: '6px 0', paddingLeft: '18px', listStyleType: 'disc' }}>
          {items.map((it, idx) => <li key={idx} style={{ color: 'rgba(255,255,255,0.85)', fontSize: '0.82rem', lineHeight: 1.65, marginBottom: '2px' }}>{inlineMarkdown(it)}</li>)}
        </ul>
      );
      continue;
    }

    // Ordered list block
    if (/^\d+\. /.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\. /.test(lines[i])) { items.push(lines[i].replace(/^\d+\. /, '')); i++; }
      elements.push(
        <ol key={`ol-${i}`} style={{ margin: '6px 0', paddingLeft: '18px', listStyleType: 'decimal' }}>
          {items.map((it, idx) => <li key={idx} style={{ color: 'rgba(255,255,255,0.85)', fontSize: '0.82rem', lineHeight: 1.65, marginBottom: '2px' }}>{inlineMarkdown(it)}</li>)}
        </ol>
      );
      continue;
    }

    // Blockquote
    if (line.startsWith('> ')) {
      const qLines: string[] = [];
      while (i < lines.length && lines[i].startsWith('> ')) { qLines.push(lines[i].slice(2)); i++; }
      elements.push(
        <blockquote key={`bq-${i}`} className="my-2 border-l-2 border-white/20 pl-3 text-[13px] italic text-white/65">
          {qLines.map((ql, qi) => <span key={qi}>{inlineMarkdown(ql)}<br /></span>)}
        </blockquote>
      );
      continue;
    }

    // Markdown table block (header row + delimiter row + 0+ body rows)
    const isTableSeparator = (row: string) => {
      const trimmed = row.trim();
      if (!trimmed.includes('|') && !trimmed.includes('-')) return false;
      const cells = trimmed.replace(/^\|/, '').replace(/\|$/, '').split('|');
      return cells.length >= 2 && cells.every((c) => /^\s*:?-{2,}:?\s*$/.test(c));
    };
    const parseTableRow = (row: string) =>
      row
        .trim()
        .replace(/^\|/, '')
        .replace(/\|$/, '')
        .split(/(?<!\\)\|/)
        .map((c) => c.replace(/\\\|/g, '|').trim());

    if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = parseTableRow(line);
      const alignments = parseTableRow(lines[i + 1]).map((c): 'left' | 'center' | 'right' => {
        if (c.startsWith(':') && c.endsWith(':')) return 'center';
        if (c.endsWith(':')) return 'right';
        return 'left';
      });
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim() !== '') {
        bodyRows.push(parseTableRow(lines[i]));
        i++;
      }
      elements.push(
        <div
          key={`tbl-${i}`}
          className="my-3 overflow-x-auto rounded-xl border border-white/[0.08] bg-black/30"
        >
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-white/[0.08] bg-white/[0.03]">
                {headers.map((h, hi) => (
                  <th
                    key={hi}
                    style={{ textAlign: alignments[hi] || 'left' }}
                    className="whitespace-nowrap px-3.5 py-2.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300"
                  >
                    {inlineMarkdown(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06]">
              {bodyRows.map((row, ri) => (
                <tr key={ri} className="transition-colors hover:bg-white/[0.025]">
                  {headers.map((_, ci) => (
                    <td
                      key={ci}
                      style={{ textAlign: alignments[ci] || 'left' }}
                      className="px-3.5 py-2.5 align-top text-slate-200 leading-relaxed"
                    >
                      {inlineMarkdown(row[ci] ?? '')}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Blank line — small gap
    if (line.trim() === '') { elements.push(<div key={`gap-${i}`} style={{ height: '6px' }} />); i++; continue; }

    // Regular paragraph line
    elements.push(
      <p key={`p-${i}`} style={{ margin: '2px 0', color: 'rgba(255,255,255,0.88)', fontSize: '0.82rem', lineHeight: 1.7 }}>
        {inlineMarkdown(line)}
      </p>
    );
    i++;
  }

  return <div style={{ wordBreak: 'break-word' }}>{elements}</div>;
}

function inlineMarkdown(text: string): ReactNode {
  const parts = text.split(/(<br\s*\/?>|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^)]+\))/gi);
  return parts.map((part, idx) => {
    if (/^<br\s*\/?>$/i.test(part))
      return <br key={idx} />;
    if (part.startsWith('**') && part.endsWith('**'))
      return <strong key={idx} style={{ color: '#fff', fontWeight: 700 }}>{part.slice(2, -2)}</strong>;
    if (part.startsWith('*') && part.endsWith('*'))
      return <em key={idx} style={{ color: 'rgba(255,255,255,0.8)' }}>{part.slice(1, -1)}</em>;
    if (part.startsWith('`') && part.endsWith('`'))
      return <code key={idx} className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono text-[0.78rem] text-white/90">{part.slice(1, -1)}</code>;
    const linkMatch = part.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/);
    if (linkMatch) {
      return (
        <a
          key={idx}
          href={linkMatch[2]}
          target="_blank"
          rel="noopener noreferrer"
          className="text-[#00df81] underline underline-offset-2 hover:opacity-80"
        >
          {linkMatch[1]}
        </a>
      );
    }
    return part;
  });
}

import {
  SwarmAgent,
  SwarmSkill,
  CreateAgentPayload,
  ModelProvider,
  createAgent,
  analyzeSwarmIntelligence,
  listAgents,
  listSwarmSkills,
  uploadCustomSkill,
  deleteCustomSkill,
  approveAgent,
  resumeAgent,
  listAgentCheckpoints,
  streamAgentLogs,
  checkSwarmHealth,
  getAgentBrowserState,
  streamAgentBrowserState,
  getAgentDocumentState,
  streamAgentDocumentState,
  getAgentWorkspaceState,
  saveAgentWorkspaceFile,
  listMcpServers,
  pickMcpDirectory,
  saveMcpToken,
  removeMcpToken,
  cancelAgentOperation,
  connectGmail,
  gmailStatus,
  getGmailUserId,
  connectGithub,
  githubStatus,
  getGithubUserId,
  getOrpoStatus,
  listOrpoMistakes,
  replyToAgent,
  stopAgent,
  submitOrpoFeedback,
  STATUS_COLORS,
  STATUS_LABELS,
  isTerminal,
  type AgentBrowserState,
  type AgentDocumentState,
  type AgentWorkspaceState,
  type McpServerStatus,
  type McpTokenStatus,
  type OrpoMistake,
  type OrpoStatus,
  type SwarmAttachment,
  type SwarmCheckpoint,
  type SwarmIntelligence,
} from '@/lib/agent-swarm-client';
import { Toaster } from 'react-hot-toast';
import toast from 'react-hot-toast';
import { AgentCard } from './AgentCard';
import { AgentBotAvatar, getAgentPersona } from './AgentBotAvatar';
import { CodeWorkspace, extractWorkspaceFilesFromMarkdown, type WorkspaceFile } from './CodeWorkspace';
import { DocumentWorkspace } from './DocumentWorkspace';
import { SwarmReplyBar, readAttachmentFile } from './SwarmReplyBar';
import GridLoader from '@/components/ui/smoothui/grid-loader';
import { SwarmDagGraph } from './SwarmDagGraph';
import { SwarmBrowserWindow } from './SwarmBrowserWindow';
import { VoiceAssistantPanel } from './VoiceAssistantPanel';
import { OrpoLoopPanel } from './OrpoLoopPanel';
import { AgentDecisionTelemetryCard } from './DecisionEnginePanel';
import { db, type AgentChatMessage } from '@/lib/db';
import {
  DEFAULT_VOICE_SETTINGS,
  getAppSettings,
  type AppSettings,
  type VoiceSettings,
} from '@/lib/desktop-settings';
import {
  getCachedOllamaBaseUrl,
  getCachedOllamaModels,
  type OllamaModelInfo,
} from '@/lib/ollama-client';

interface AgentSwarmProps {
  onClose: () => void;
}

const MODELS: Record<ModelProvider, string[]> = {
  nvidia: [
    'nvidia/nemotron-3.5-lightning-30b-a3b',
    'nvidia/nemotron-3.5-super-vl-120b-a12b',
    'nvidia/nemotron-3.5-bolt-e4b',
    'qwen/qwen4-35b-a3b',
  ],
  groq: ['openai/gpt-oss-120b', 'openai/gpt-oss-20b', 'qwen/qwen3.8-27b'],
  openai: ['gpt-4o', 'gpt-4o-mini', 'o1-preview', 'o3-mini'],
  anthropic: ['claude-3-7-sonnet-latest', 'claude-3-5-sonnet-latest', 'claude-3-5-haiku-latest'],
  google: ['gemini-2.0-flash', 'gemini-1.5-pro', 'gemini-1.5-flash'],
  openrouter: [
    'anthropic/claude-3.7-sonnet',
    'anthropic/claude-3.5-sonnet',
    'deepseek/deepseek-r1',
    'meta-llama/llama-3.3-70b-instruct',
    'google/gemini-2.0-flash-001',
    'openai/gpt-4o',
    'mistralai/mistral-large-2411',
    'qwen/qwen-2.5-72b-instruct',
  ],
  deepseek: ['deepseek-chat', 'deepseek-reasoner'],
  ollama: [],
};

function getProviderForModel(modelId: string, explicitProvider?: string): ModelProvider {
  return getByokProviderForModel(modelId, explicitProvider) as ModelProvider;
}

const SWARM_MODEL_KEY = 'prism.agentSwarm.selectedModel';
const ACTIVE_SWARM_CHAT_KEY = 'prism.agentSwarm.activeChatId';

function createChatId() {
  return `swarm-chat-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

function titleFromObjective(value: string) {
  const title = value.trim().replace(/\s+/g, ' ');
  return title.length > 42 ? `${title.slice(0, 39)}...` : title || 'New chat';
}

function formatChatTime(timestamp: number) {
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(timestamp));
}

function formatRelativeTime(timestamp: number): string {
  const diff = Date.now() - timestamp;
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return 'Just now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return formatChatTime(timestamp);
}

interface TransferStatus {
  operation: 'copy' | 'move';
  percent: number;
  phase: 'running' | 'complete' | 'failed';
  method: string;
  detail: string;
  command?: string;
}

function getTransferStatus(lines: string[]): TransferStatus | null {
  const transferLines = lines.filter((line) => line.includes('[TRANSFER]'));
  if (!transferLines.length) return null;

  const latest = transferLines[transferLines.length - 1];
  const operationMatch = latest.match(/\[TRANSFER\]\s+(copy|move)\b/);
  if (!operationMatch) return null;

  const operation = operationMatch[1] as TransferStatus['operation'];
  const relevant = transferLines.filter((line) => line.includes(`[TRANSFER] ${operation} `));
  const percent = relevant.reduce((value, line) => {
    const match = line.match(/progress\s+(\d{1,3})%/i);
    return match ? Math.min(100, Number(match[1])) : value;
  }, 0);
  const methodMatch = relevant.join('\n').match(/via\s+([\w.-]+)/i) ?? relevant.join('\n').match(/fallback command:\s+([^\r\n]+)/i);
  const commandMatch = [...relevant].reverse().find((line) => line.includes(' command: '));
  const phase = latest.includes(' failed ') ? 'failed' : latest.includes(' complete ') ? 'complete' : 'running';

  return {
    operation,
    percent: phase === 'complete' ? 100 : percent,
    phase,
    method: methodMatch?.[1] ?? 'native copier',
    detail: latest.replace(/^\[[^\]]+\]\s*\[TRANSFER\]\s*/, ''),
    command: commandMatch?.split(' command: ')[1],
  };
}

function TransferProgress({ status, onCancel }: { status: TransferStatus | null; onCancel?: () => void }) {
  if (!status) return null;
  const color = status.phase === 'failed' ? '#f87171' : status.phase === 'complete' ? '#00df81' : '#38bdf8';
  const label = status.phase === 'failed' ? 'Transfer failed' : status.phase === 'complete' ? 'Transfer complete' : `${status.operation === 'copy' ? 'Copying' : 'Moving'} files`;

  return (
    <div
      className="mb-4 rounded-xl p-3"
      style={{ border: `1px solid ${color}35`, background: `${color}0d` }}
      role="status"
      aria-live="polite"
    >
      <div className="flex items-center gap-2">
        <Copy className="size-3.5" style={{ color }} />
        <span className="text-[11px] font-semibold uppercase tracking-[0.08em]" style={{ color }}>
          {label}
        </span>
        <span className="ml-auto font-mono text-xs" style={{ color }}>
          {status.percent}%
        </span>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full" style={{ background: 'rgba(255,255,255,0.08)' }}>
        <div
          className="h-full rounded-full transition-[width] duration-200"
          style={{ width: `${status.percent}%`, background: color, boxShadow: `0 0 10px ${color}80` }}
        />
      </div>
      <div className="mt-2 flex items-center justify-between gap-3 text-[10px] text-white/45">
        <span className="truncate">{status.method} · {status.detail}</span>
        <div className="flex min-w-0 items-center gap-2">
          {status.command && <code className="max-w-[40%] truncate text-white/35" title={status.command}>{status.command}</code>}
          {status.phase === 'running' && onCancel && (
            <button
              type="button"
              onClick={onCancel}
              className="inline-flex h-6 shrink-0 items-center gap-1 rounded-md px-2 text-[10px] font-semibold text-red-200 transition-colors hover:bg-red-400/10"
              style={{ border: '1px solid rgba(248,113,113,0.25)' }}
              title="Cancel active transfer"
            >
              <X className="size-3" />
              Cancel
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

class OrpoPanelErrorBoundary extends Component<
  { children: ReactNode; onRetry?: () => void },
  { error: Error | null }
> {
  constructor(props: { children: ReactNode; onRetry?: () => void }) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex h-full items-center justify-center p-6">
          <div className="max-w-md rounded-xl border border-rose-400/30 bg-rose-500/10 p-5 text-center space-y-3">
            <AlertCircle className="mx-auto size-6 text-rose-300" />
            <h3 className="text-sm font-semibold text-white">Evaluate view hit an unexpected error</h3>
            <p className="text-xs text-rose-200/80 break-words">
              {this.state.error.message || 'Could not render performance view.'}
            </p>
            <button
              type="button"
              onClick={() => {
                this.setState({ error: null });
                this.props.onRetry?.();
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#00df81] px-3.5 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer"
            >
              <RefreshCw className="size-3.5" />
              Reload Evaluate
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

// ── View types ──────────────────────────────────────────────────────────────
type SwarmView = 'launch' | 'runs' | 'improvements' | 'settings';
type InspectorTab = 'dag' | 'documents' | 'browser' | 'workspace' | 'logs' | 'checkpoints' | 'output';

const VIEW_TABS: { id: SwarmView; label: string; icon: typeof Send }[] = [
  { id: 'launch', label: 'Mission', icon: Send },
  { id: 'runs', label: 'Runs', icon: Radio },
  { id: 'improvements', label: 'Evaluate', icon: Sparkles },
  { id: 'settings', label: 'Settings', icon: Settings },
];



export function AgentSwarm({ onClose }: AgentSwarmProps) {
  // ── State ─────────────────────────────────────────────────────────────────
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null);
  const [agents, setAgents] = useState<SwarmAgent[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [logLines, setLogLines] = useState<string[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [mcpServers, setMcpServers] = useState<McpServerStatus[]>([]);
  const [mcpTokens, setMcpTokens] = useState<McpTokenStatus[]>([]);
  const [mcpEnvFile, setMcpEnvFile] = useState<string | null>(null);
  const [selectedMcpServer, setSelectedMcpServer] = useState('github');
  const [mcpEnvKey, setMcpEnvKey] = useState('GITHUB_PERSONAL_ACCESS_TOKEN');
  const [mcpToken, setMcpToken] = useState('');
  const [allowedDirs, setAllowedDirs] = useState<string[]>([]);
  const [pickingFolder, setPickingFolder] = useState(false);
  const [savingMcpToken, setSavingMcpToken] = useState(false);
  const [mcpMessage, setMcpMessage] = useState<string | null>(null);
  const [showRemoveConfirm, setShowRemoveConfirm] = useState(false);
  const [pendingRemoveKey, setPendingRemoveKey] = useState<string | null>(null);
  const [pendingDeleteChatId, setPendingDeleteChatId] = useState<string | null>(null);
  const [showServerPicker, setShowServerPicker] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [gmailConnected, setGmailConnected] = useState(false);
  const [connectingGmail, setConnectingGmail] = useState(false);
  const [githubConnected, setGithubConnected] = useState(false);
  const [connectingGithub, setConnectingGithub] = useState(false);
  const [showToolsDrawer, setShowToolsDrawer] = useState(false);
  const [showManualGoogleOverride, setShowManualGoogleOverride] = useState(false);
  const [showManualGithubOverride, setShowManualGithubOverride] = useState(false);

  // New agent form & BYOK state
  const [objective, setObjective] = useState('');
  const [provider, setProvider] = useState<ModelProvider>('nvidia');
  const [model, setModel] = useState<string>('nvidia/nemotron-3.5-lightning-30b-a3b');
  const [maxAgents, setMaxAgents] = useState(4);
  const [workerMode, setWorkerMode] = useState<'auto' | 'manual'>('manual');
  const [workerModels, setWorkerModels] = useState<string[]>([
    'nvidia/nemotron-3.5-lightning-30b-a3b',
    'nvidia/nemotron-3.5-lightning-30b-a3b',
    'nvidia/nemotron-3.5-lightning-30b-a3b',
    'nvidia/nemotron-3.5-lightning-30b-a3b',
  ]);
  const [autoSizing, setAutoSizing] = useState(false);
  const [autoRecommendation, setAutoRecommendation] = useState<SwarmIntelligence | null>(null);
  const [hitl, setHitl] = useState(false);
  const autoReqSeqRef = useRef(0);
  const [launching, setLaunching] = useState(false);
  const [runsSubTab, setRunsSubTab] = useState<'agents' | 'chat'>('agents');

  // BYOK & Chat History Launch page state
  const [showByokModal, setShowByokModal] = useState(false);
  const manualNodeOverridesRef = useRef<boolean[]>([false, false, false, false]);
  const [storedKeys, setStoredKeys] = useState<Record<string, string>>({});
  const [ollamaModels, setOllamaModels] = useState<OllamaModelInfo[]>([]);
  const [appSettingsState, setAppSettingsState] = useState<AppSettings | null>(null);
  const [showVoiceDrawer, setShowVoiceDrawer] = useState(false);
  const [voiceTurnAgentId, setVoiceTurnAgentId] = useState<string | null>(null);
  const [chatSearchQuery, setChatSearchQuery] = useState('');
  const [launchRightTab, setLaunchRightTab] = useState<'history' | 'byok' | 'config'>('history');

  // Agent Skills (progressive disclosure + custom SKILL.md upload)
  const [swarmSkills, setSwarmSkills] = useState<SwarmSkill[]>([]);
  const [selectedSkills, setSelectedSkills] = useState<string[]>([]);
  const [showSkillsModal, setShowSkillsModal] = useState(false);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [uploadingSkill, setUploadingSkill] = useState(false);
  const [deletingSkillId, setDeletingSkillId] = useState<string | null>(null);
  const [expandedSkillPreviewId, setExpandedSkillPreviewId] = useState<string | null>(null);
  const skillFileInputRef = useRef<HTMLInputElement | null>(null);
  const [launchAttachments, setLaunchAttachments] = useState<SwarmAttachment[]>([]);
  const launchFileInputRef = useRef<HTMLInputElement | null>(null);

  const refreshSkills = useCallback(async () => {
    setSkillsLoading(true);
    try {
      const list = await listSwarmSkills();
      setSwarmSkills(list);
    } catch {
      // backend offline
    } finally {
      setSkillsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (backendOnline !== false) {
      refreshSkills();
    }
  }, [backendOnline, refreshSkills]);

  const toggleSkillSelection = useCallback((skillId: string) => {
    setSelectedSkills((prev) =>
      prev.includes(skillId) ? prev.filter((id) => id !== skillId) : [...prev, skillId],
    );
  }, []);

  const handleSkillFileUpload = useCallback(
    async (files: FileList | null) => {
      if (!files || files.length === 0) return;
      setUploadingSkill(true);
      try {
        let lastSkills: SwarmSkill[] | null = null;
        const addedIds: string[] = [];
        for (const file of Array.from(files)) {
          const content = await file.text();
          if (!content.trim()) {
            toast.error(`Skipped empty file "${file.name}"`);
            continue;
          }
          const res = await uploadCustomSkill({
            filename: file.name,
            content,
          });
          lastSkills = res.skills;
          addedIds.push(res.skill.id);
          toast.success(`Added skill "${res.skill.name}"`);
        }
        if (lastSkills) {
          setSwarmSkills(lastSkills);
        }
        if (addedIds.length > 0) {
          setSelectedSkills((prev) => Array.from(new Set([...prev, ...addedIds])));
        }
      } catch (err) {
        toast.error(err instanceof Error ? err.message : 'Failed to upload skill');
      } finally {
        setUploadingSkill(false);
        if (skillFileInputRef.current) {
          skillFileInputRef.current.value = '';
        }
      }
    },
    [],
  );

  const handleDeleteCustomSkill = useCallback(async (skillId: string) => {
    setDeletingSkillId(skillId);
    try {
      const updated = await deleteCustomSkill(skillId);
      setSwarmSkills(updated);
      setSelectedSkills((prev) => prev.filter((id) => id !== skillId));
      toast.success('Custom skill removed');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to remove skill');
    } finally {
      setDeletingSkillId(null);
    }
  }, []);

  useEffect(() => {
    setStoredKeys(getConfiguredProvidersSnapshot());
    setOllamaModels(getCachedOllamaModels());
    void getAppSettings()
      .then((s) => setAppSettingsState(s))
      .catch(() => undefined);

    const handleByokUpdated = () => {
      setStoredKeys(getConfiguredProvidersSnapshot());
    };
    const handleOllamaUpdated = () => {
      setOllamaModels(getCachedOllamaModels());
    };
    const handleSettingsUpdated = (evt: Event) => {
      const next = (evt as CustomEvent<AppSettings>).detail;
      if (next) setAppSettingsState(next);
    };

    window.addEventListener('prism:byok-updated', handleByokUpdated);
    window.addEventListener('prism:ollama-updated', handleOllamaUpdated);
    window.addEventListener('prism:settings-updated', handleSettingsUpdated);
    window.addEventListener('storage', handleByokUpdated);
    return () => {
      window.removeEventListener('prism:byok-updated', handleByokUpdated);
      window.removeEventListener('prism:ollama-updated', handleOllamaUpdated);
      window.removeEventListener('prism:settings-updated', handleSettingsUpdated);
      window.removeEventListener('storage', handleByokUpdated);
    };
  }, []);

  const availablePromptModels = useMemo(() => {
    return getAllPromptModels(storedKeys, ollamaModels);
  }, [storedKeys, ollamaModels]);

  const configuredProviderCount = useMemo(() => {
    return BYOK_PROVIDERS.filter((p) => Boolean(storedKeys[p.id]?.trim())).length;
  }, [storedKeys]);

  const ollamaBaseUrl =
    appSettingsState?.ollama?.base_url || getCachedOllamaBaseUrl() || 'http://localhost:11434';

  const voiceSettings: VoiceSettings = appSettingsState?.voice || DEFAULT_VOICE_SETTINGS;

  useEffect(() => {
    if (!availablePromptModels.length) return;
    const configuredSet = new Set(
      BYOK_PROVIDERS.filter((p) => Boolean(storedKeys[p.id]?.trim().length && storedKeys[p.id].trim().length > 3)).map((p) => p.id),
    );
    const smartModels = getIntelligentByokWorkerModels(storedKeys, 4);

    setWorkerModels((current) =>
      Array.from({ length: 4 }, (_, index) => {
        const cur = current[index];
        const curProvider = cur ? getProviderForModel(cur) : 'nvidia';
        if (curProvider === 'ollama' && ollamaModels.some((om) => om.id === cur)) {
          return cur;
        }
        const exists = Boolean(cur && availablePromptModels.some((item) => item.id === cur));
        if (!exists) return smartModels[index];

        // If BYOK keys exist and this node wasn't manually locked (or points at an unconfigured provider), adjust intelligently
        if (configuredSet.size > 0 && (!manualNodeOverridesRef.current[index] || !configuredSet.has(curProvider as any))) {
          return smartModels[index];
        }
        return cur;
      }),
    );

    const activeProv = getProviderForModel(workerModels[0] || model);
    if (configuredSet.size > 0 && !manualNodeOverridesRef.current[0] && activeProv !== 'ollama') {
      setModel(smartModels[0]);
      setProvider(getProviderForModel(smartModels[0]));
    }
  }, [availablePromptModels, ollamaModels, storedKeys]);

  const workerModelOptions = useMemo(() => availablePromptModels.map((item) => ({
    value: item.id,
    label: `${item.name} · ${item.provider || getProviderForModel(item.id)}`,
  })), [availablePromptModels]);

  const handleWorkerModelChange = useCallback((index: number, modelId: string) => {
    manualNodeOverridesRef.current[index] = true;
    setWorkerModels((current) => current.map((item, itemIndex) => itemIndex === index ? modelId : item));
  }, []);

  const applyAutoIntelligence = useCallback(
    async (promptText: string, { silent = false }: { silent?: boolean } = {}): Promise<SwarmIntelligence | null> => {
      const trimmed = promptText.trim();
      if (!trimmed) {
        setAutoRecommendation(null);
        return null;
      }
      const seq = ++autoReqSeqRef.current;
      setAutoSizing(true);
      try {
        const recommendation = await analyzeSwarmIntelligence(trimmed);
        if (seq !== autoReqSeqRef.current) return recommendation;
        const recommendedWorkers = Math.min(4, Math.max(1, recommendation.recommended_workers || 1));
        setMaxAgents(recommendedWorkers);
        setAutoRecommendation(recommendation);
        if (!manualNodeOverridesRef.current.some(Boolean)) {
          const smartModels = getIntelligentByokWorkerModels(storedKeys, 4);
          setWorkerModels(smartModels);
          setModel(smartModels[0]);
          setProvider(getProviderForModel(smartModels[0]));
        }
        return recommendation;
      } catch {
        if (!silent && seq === autoReqSeqRef.current) {
          toast.error('Auto worker sizing needs the Agent Swarm backend online.');
          setWorkerMode('manual');
        }
        return null;
      } finally {
        if (seq === autoReqSeqRef.current) {
          setAutoSizing(false);
        }
      }
    },
    [storedKeys],
  );

  const handleWorkerModeChange = useCallback(async (mode: 'auto' | 'manual') => {
    setWorkerMode(mode);
    if (mode !== 'auto') {
      autoReqSeqRef.current += 1;
      setAutoRecommendation(null);
      return;
    }

    // Re-balance all nodes cleanly from configured BYOK keys
    manualNodeOverridesRef.current = [false, false, false, false];
    const smartModels = getIntelligentByokWorkerModels(storedKeys, 4);
    setWorkerModels(smartModels);
    setModel(smartModels[0]);
    setProvider(getProviderForModel(smartModels[0]));

    if (!objective.trim()) return;
    await applyAutoIntelligence(objective);
  }, [applyAutoIntelligence, objective, storedKeys]);

  // Live-update Auto worker count & task assignments while the prompt changes
  useEffect(() => {
    if (workerMode !== 'auto') return;
    const trimmed = objective.trim();
    if (trimmed.length < 4) {
      setAutoRecommendation(null);
      return;
    }
    const timer = window.setTimeout(() => {
      void applyAutoIntelligence(trimmed, { silent: true });
    }, 280);
    return () => window.clearTimeout(timer);
  }, [workerMode, objective, applyAutoIntelligence]);

  // Load saved model preference (only honor it if user has no conflicting BYOK setup or if its provider has a configured key / local Ollama)
  useEffect(() => {
    try {
      const saved = localStorage.getItem(SWARM_MODEL_KEY);
      if (saved && availablePromptModels.some((m) => m.id === saved)) {
        const savedProv = getProviderForModel(saved);
        if (savedProv === 'ollama') {
          setModel(saved);
          setProvider('ollama');
          return;
        }
        const hasAnyByok = BYOK_PROVIDERS.some((p) => Boolean(storedKeys[p.id]?.trim()));
        const savedHasByok = Boolean(storedKeys[savedProv]?.trim());
        if (!hasAnyByok || savedHasByok) {
          setModel(saved);
          setProvider(savedProv);
        }
      }
    } catch {
      // ignore storage error
    }
  }, [availablePromptModels, storedKeys]);

  const handleModelChange = useCallback((newModelId: string, newProvider?: string) => {
    const prov = (newProvider as ModelProvider) || getProviderForModel(newModelId);
    setModel(newModelId);
    setProvider(prov);
    try {
      localStorage.setItem(SWARM_MODEL_KEY, newModelId);
      window.dispatchEvent(
        new CustomEvent('prism:model-updated', {
          detail: { model: newModelId, provider: prov },
        })
      );
    } catch {
      // ignore
    }
  }, []);

  const [workspaceFiles, setWorkspaceFiles] = useState<WorkspaceFile[] | null>(null);
  const [workspaceSyncKey, setWorkspaceSyncKey] = useState(0);
  const launchedFromWorkspaceRef = useRef(false);
  const syncedRunIdsRef = useRef<Set<string>>(new Set());

  const isPdfGenerationPrompt = useCallback((text?: string | null): boolean => {
    const t = text || '';
    if (/\b(react\s+app|next\.?js\s+app|web\s*app|website|landing\s*page|viewer\s+component|ui\s+component)\b/i.test(t)) {
      return false;
    }
    return /(\.pdf|\.xlsx?)\b|\b(pdf|reportlab|pypdf|fpdf|weasyprint|excel|xlsx|spreadsheet|workbook|literature\s+review|research\s+paper|technical\s+report|study\s+guide|business\s+report|project\s+report|detailed\s+report|polished\s+report)\b/i.test(t);
  }, []);

  useEffect(() => {
    const handleOpenSwarm = (e: Event) => {
      const customEvent = e as CustomEvent<{ query?: string; model?: string; provider?: string }>;
      const q = customEvent.detail?.query || '';
      const isPdfPrompt = isPdfGenerationPrompt(q);
      const isCodePrompt =
        !isPdfPrompt &&
        /\b(code|coding|component|react|next\.?js|typescript|javascript|html|css|landing\s*page|website|design|bug|feature|implement|build|create)\b/i.test(q);
      if (q) {
        setObjective(q);
      }
      if (customEvent.detail?.model) {
        const pickedModel = customEvent.detail.model;
        const pickedProv = customEvent.detail.provider || getProviderForModel(pickedModel);
        handleModelChange(pickedModel, pickedProv);
        setWorkerModels((current) => [pickedModel, ...current.slice(1)]);
      }
      if (isPdfPrompt) {
        setActiveView('runs');
        setInspectorTab('logs');
      } else if (isCodePrompt) {
        setActiveView('runs');
        setInspectorTab('workspace');
      } else {
        setActiveView('launch');
      }
    };

    const handleModelUpdatedFromExternal = (e: Event) => {
      const customEvent = e as CustomEvent<{ model?: string; provider?: string }>;
      if (customEvent.detail?.model && customEvent.detail.model !== model) {
        const targetModel = customEvent.detail.model;
        const targetProv = (customEvent.detail.provider as ModelProvider) || getProviderForModel(targetModel, customEvent.detail.provider);
        setModel(targetModel);
        setProvider(targetProv);
        if (!manualNodeOverridesRef.current[0]) {
          setWorkerModels((current) => [targetModel, ...current.slice(1)]);
        }
      }
    };

    window.addEventListener('prism:open-agent-swarm', handleOpenSwarm);
    window.addEventListener('prism:model-updated', handleModelUpdatedFromExternal);
    return () => {
      window.removeEventListener('prism:open-agent-swarm', handleOpenSwarm);
      window.removeEventListener('prism:model-updated', handleModelUpdatedFromExternal);
    };
  }, [handleModelChange, model]);

  // Per-user Google Workspace OAuth (shared by Gmail, Drive, Docs, Sheets, Calendar)
  const [gmailEmail, setGmailEmail] = useState<string | null>(
    typeof window !== 'undefined' ? localStorage.getItem('prism_gmail_email') : null,
  );
  const [gmailLoading, setGmailLoading] = useState(false);

  // Per-user GitHub OAuth
  const [githubLogin, setGithubLogin] = useState<string | null>(
    typeof window !== 'undefined' ? localStorage.getItem('prism_github_login') : null,
  );
  const [githubLoading, setGithubLoading] = useState(false);

  const isGoogleConnected = Boolean(gmailEmail) || gmailConnected;
  const isGithubConnected = Boolean(githubLogin) || githubConnected;

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const uid = q.get('gmail_user_id');
    const email = q.get('gmail_email');
    if (uid) localStorage.setItem('prism_gmail_user_id', uid);
    if (email) {
      localStorage.setItem('prism_gmail_email', email);
      setGmailEmail(email);
      setGmailConnected(true);
    }
    const stored = uid ?? getGmailUserId();
    if (stored) {
      gmailStatus(stored)
        .then((s) => {
          if (s.connected) {
            setGmailConnected(true);
            setGmailEmail(s.email ?? email ?? null);
            if (s.email) localStorage.setItem('prism_gmail_email', s.email);
          } else {
            setGmailConnected(false);
            setGmailEmail(null);
            localStorage.removeItem('prism_gmail_email');
          }
        })
        .catch(() => {});
    }

    const ghUid = q.get('github_user_id');
    const ghLogin = q.get('github_login');
    const ghError = q.get('github_error');
    if (ghError) {
      toast.error(`GitHub sign-in failed: ${ghError}`);
    }
    if (ghUid) localStorage.setItem('prism_github_user_id', ghUid);
    if (ghLogin) {
      localStorage.setItem('prism_github_login', ghLogin);
      setGithubLogin(ghLogin);
      setGithubConnected(true);
    }
    const storedGh = ghUid ?? getGithubUserId();
    if (storedGh) {
      githubStatus(storedGh)
        .then((s) => {
          if (s.connected) {
            setGithubConnected(true);
            setGithubLogin(s.login ?? ghLogin ?? null);
            if (s.login) localStorage.setItem('prism_github_login', s.login);
          } else {
            setGithubConnected(false);
            setGithubLogin(null);
            localStorage.removeItem('prism_github_login');
          }
        })
        .catch(() => {});
    }

    // Clean OAuth query parameters from the URL bar once stored
    if (uid || email || ghUid || ghLogin || ghError || q.get('gmail_error')) {
      const cleanUrl = new URL(window.location.href);
      ['gmail_user_id', 'gmail_email', 'gmail_error', 'github_user_id', 'github_login', 'github_error'].forEach((k) =>
        cleanUrl.searchParams.delete(k),
      );
      window.history.replaceState({}, '', cleanUrl.pathname + cleanUrl.search + cleanUrl.hash);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // View navigation
  const [activeView, setActiveView] = useState<SwarmView>('launch');
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('dag');
  const [planDrawerOpen, setPlanDrawerOpen] = useState(false);
  const [browserState, setBrowserState] = useState<AgentBrowserState | null>(null);
  const [documentState, setDocumentState] = useState<AgentDocumentState | null>(null);
  const [workspaceState, setWorkspaceState] = useState<AgentWorkspaceState | null>(null);
  const [checkpoints, setCheckpoints] = useState<SwarmCheckpoint[]>([]);
  const [loadingCheckpoints, setLoadingCheckpoints] = useState(false);
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [replyingId, setReplyingId] = useState<string | null>(null);
  const [stoppingId, setStoppingId] = useState<string | null>(null);
  const [orpoFeedbackByRun, setOrpoFeedbackByRun] = useState<Record<string, 'good' | 'bad'>>({});
  const [flaggingRunId, setFlaggingRunId] = useState<string | null>(null);
  const [flagNote, setFlagNote] = useState('');
  const [chatFlagId, setChatFlagId] = useState<string | null>(null);
  const [chatFlagNote, setChatFlagNote] = useState('');
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [memoryStatus, setMemoryStatus] = useState<OrpoStatus | null>(null);
  const [learnedIssues, setLearnedIssues] = useState<OrpoMistake[]>([]);
  const [loadingMemory, setLoadingMemory] = useState(false);

  const refreshRunMemory = useCallback(async () => {
    setLoadingMemory(true);
    try {
      const [statusRes, issuesRes] = await Promise.all([
        getOrpoStatus().catch(() => null),
        listOrpoMistakes(undefined, 5).catch(() => []),
      ]);
      if (statusRes) setMemoryStatus(statusRes);
      setLearnedIssues(issuesRes);
    } finally {
      setLoadingMemory(false);
    }
  }, []);

  const handleRateAgentRun = useCallback(
    async (
      agent: SwarmAgent,
      rating: 'good' | 'bad',
      note = '',
      contentOverride?: string,
    ) => {
      setSubmittingFeedback(true);
      try {
        const text = (contentOverride ?? agent.result ?? '').trim();
        await submitOrpoFeedback({
          prompt: agent.objective || 'Agent Swarm run',
          rating,
          run_id: agent.id,
          note: note.trim(),
          chosen: rating === 'good' ? text : '',
          rejected: rating === 'bad' ? text : '',
          task_mode: agent.semantic_plan?.tab_mode ?? 'general',
          provider: agent.provider,
          model: agent.model,
        });
        setOrpoFeedbackByRun((prev) => ({ ...prev, [agent.id]: rating }));
        setFlaggingRunId(null);
        setFlagNote('');
        setChatFlagId(null);
        setChatFlagNote('');
        toast.success(
          rating === 'good'
            ? 'Saved 👍 to ORPO learning memory'
            : 'Saved 👎 so agents avoid this mistake next time',
        );
        void refreshRunMemory();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : 'Could not save feedback');
      } finally {
        setSubmittingFeedback(false);
      }
    },
    [refreshRunMemory],
  );

  useEffect(() => {
    if (activeView === 'settings') {
      void refreshRunMemory();
    }
  }, [activeView, refreshRunMemory]);
  const autoSwitchedBrowserRef = useRef<string | null>(null);
  const seenAgentMediaRef = useRef<Set<string>>(new Set());
  const hasLoadedAgentsRef = useRef(false);

  const logsEndRef = useRef<HTMLDivElement>(null);
  const dagLogsEndRef = useRef<HTMLDivElement>(null);
  const cleanupLogStream = useRef<(() => void) | null>(null);
  const prevSelectedStatusRef = useRef<{ id: string; status: SwarmAgent['status'] } | null>(null);

  const chatSessions = useLiveQuery(
    () => db.agent_chat_sessions.orderBy('updatedAt').reverse().toArray(),
    [],
  );

  const allChatMessages = useLiveQuery(
    () => db.agent_chat_messages.toArray(),
    [],
  );

  const sessionMessageCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    if (allChatMessages) {
      for (const msg of allChatMessages) {
        counts[msg.sessionId] = (counts[msg.sessionId] || 0) + 1;
      }
    }
    return counts;
  }, [allChatMessages]);

  const previousChatSessions = useMemo(() => {
    if (!chatSessions) return [];
    return chatSessions.filter((s) => (sessionMessageCounts[s.id] || 0) > 0);
  }, [chatSessions, sessionMessageCounts]);

  const filteredChatSessions = useMemo(() => {
    if (!chatSearchQuery.trim()) return previousChatSessions;
    const query = chatSearchQuery.toLowerCase();
    return previousChatSessions.filter((s) => s.title.toLowerCase().includes(query));
  }, [previousChatSessions, chatSearchQuery]);

  const resumeSession = useCallback(
    (sessionId: string) => {
      setActiveSessionId(sessionId);
      localStorage.setItem(ACTIVE_SWARM_CHAT_KEY, sessionId);
      setRunsSubTab('chat');
      setActiveView('runs');

      if (allChatMessages) {
        const latestWithAgent = [...allChatMessages]
          .filter((m) => m.sessionId === sessionId && m.agentId)
          .sort((a, b) => b.createdAt - a.createdAt)[0];
        if (latestWithAgent?.agentId) {
          setSelectedId(latestWithAgent.agentId);
        }
      }
    },
    [allChatMessages],
  );

  const currentSessionMessages = useLiveQuery(
    () =>
      activeSessionId
        ? db.agent_chat_messages
        .where('sessionId')
        .equals(activeSessionId)
        .sortBy('createdAt')
        : Promise.resolve([] as AgentChatMessage[]),
    [activeSessionId],
  );

  const currentSession = chatSessions?.find((session) => session.id === activeSessionId);

  const createNewChat = useCallback(async (seedTitle = 'New chat') => {
    const now = Date.now();
    const id = createChatId();
    await db.agent_chat_sessions.add({
      id,
      title: titleFromObjective(seedTitle),
      createdAt: now,
      updatedAt: now,
    });
    localStorage.setItem(ACTIVE_SWARM_CHAT_KEY, id);
    setActiveSessionId(id);
    setSelectedId(null);
    return id;
  }, []);

  const deleteChatSession = (sessionId: string) => {
    if (!sessionId) return;
    setPendingDeleteChatId(sessionId);
  };

  const confirmDeleteChatSession = async () => {
    const sessionId = pendingDeleteChatId;
    if (!sessionId) return;
    setPendingDeleteChatId(null);

    try {
      await db.agent_chat_messages.where('sessionId').equals(sessionId).delete();
      await db.agent_chat_sessions.delete(sessionId);

      if (activeSessionId === sessionId) {
        localStorage.removeItem(ACTIVE_SWARM_CHAT_KEY);
        setActiveSessionId(null);
      }

      toast.success('Chat deleted');
    } catch (err) {
      console.error('Failed to delete chat session', err);
      toast.error('Failed to delete chat');
    }
  };

  const ensureActiveSession = useCallback(
    async (seedTitle: string) => {
      if (activeSessionId) {
        const existing = await db.agent_chat_sessions.get(activeSessionId);
        if (existing) return activeSessionId;
      }

      const storedId =
        typeof window !== 'undefined'
          ? localStorage.getItem(ACTIVE_SWARM_CHAT_KEY)
          : null;
      if (storedId) {
        const stored = await db.agent_chat_sessions.get(storedId);
        if (stored) {
          setActiveSessionId(storedId);
          return storedId;
        }
      }

      const latest = await db.agent_chat_sessions.orderBy('updatedAt').last();
      if (latest) {
        localStorage.setItem(ACTIVE_SWARM_CHAT_KEY, latest.id);
        setActiveSessionId(latest.id);
        return latest.id;
      }

      return createNewChat(seedTitle);
    },
    [activeSessionId, createNewChat],
  );

  useEffect(() => {
    if (activeSessionId || chatSessions === undefined) return;

    const storedId =
      typeof window !== 'undefined'
        ? localStorage.getItem(ACTIVE_SWARM_CHAT_KEY)
        : null;
    const storedSession = storedId
      ? chatSessions.find((session) => session.id === storedId)
      : null;
    const nextSession = storedSession ?? chatSessions[0];

    if (nextSession) {
      setActiveSessionId(nextSession.id);
      localStorage.setItem(ACTIVE_SWARM_CHAT_KEY, nextSession.id);
    } else {
      createNewChat();
    }
  }, [activeSessionId, chatSessions, createNewChat]);

  // ── Health check ──────────────────────────────────────────────────────────
  useEffect(() => {
    checkSwarmHealth().then(setBackendOnline);
    const interval = setInterval(() => checkSwarmHealth().then(setBackendOnline), 8000);
    return () => clearInterval(interval);
  }, []);

  const refreshMcpServers = useCallback(async () => {
    try {
      const data = await listMcpServers();
      setMcpServers(data.servers);
      setMcpTokens(data.tokens);
      setMcpEnvFile(data.env_file ?? null);
    } catch {
      setMcpServers([]);
      setMcpTokens([]);
      setMcpEnvFile(null);
    }
  }, []);

  useEffect(() => {
    refreshMcpServers();
  }, [refreshMcpServers]);

  useEffect(() => {
    if (!mcpServers.length || mcpServers.some((server) => server.name === selectedMcpServer)) {
      return;
    }

    const fallback = mcpServers.find((server) => server.name === 'github') ?? mcpServers[0];
    setSelectedMcpServer(fallback.name);
    setMcpEnvKey(fallback.env[0]?.key ?? (fallback.name === 'github' ? 'GITHUB_PERSONAL_ACCESS_TOKEN' : ''));
  }, [mcpServers, selectedMcpServer]);

  // ── Fetch agents ──────────────────────────────────────────────────────────
  const refresh = useCallback(async () => {
    try {
      const data = await listAgents();
      hasLoadedAgentsRef.current = true;
      setAgents(data);
    } catch {
      // backend offline
    }
  }, []);

  const handledPrismHandoffsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const applyPrismHandoff = async (payload: {
      agentId?: string;
      transcript?: string;
      agent?: SwarmAgent;
      chatHistory?: Array<{ role: 'user' | 'assistant'; content: string }>;
    }) => {
      if (!payload) return;
      const agentId = (payload.agentId || '').trim();
      const transcriptText = (payload.transcript || '').trim();
      const handoffKey = agentId || `chat:${transcriptText}:${payload.chatHistory?.length || 0}`;
      if (handledPrismHandoffsRef.current.has(handoffKey)) return;
      handledPrismHandoffsRef.current.add(handoffKey);

      try {
        sessionStorage.removeItem('prism_pending_agent_handoff');
      } catch {
        // ignore
      }

      if (agentId) {
        if (payload.agent) {
          setAgents((prev) =>
            prev.some((a) => a.id === agentId) ? prev : [payload.agent!, ...prev],
          );
        }
        const sessionId = await createNewChat(transcriptText || 'Prism Voice Task');
        const baseTs = Date.now();
        for (let i = 0; i < (payload.chatHistory || []).length; i++) {
          const item = payload.chatHistory![i];
          await db.agent_chat_messages.add({
            sessionId,
            role: item.role,
            content: item.content,
            createdAt: baseTs + i,
          });
        }
        if (transcriptText) {
          await db.agent_chat_messages.add({
            sessionId,
            role: 'user',
            content: transcriptText,
            createdAt: baseTs + 100,
          });
        }
        await db.agent_chat_messages.add({
          sessionId,
          role: 'assistant',
          content: 'Swarm is running...',
          agentId,
          status: 'pending',
          createdAt: baseTs + 101,
        });
        setSelectedId(agentId);
        setActiveView('runs');
        setRunsSubTab('agents');
        void refresh();
        return;
      }

      // Floating Q&A conversation promoted to PrismSpace without launching a duplicate task
      if (payload.chatHistory && payload.chatHistory.length > 0) {
        const seed =
          payload.chatHistory.find((m) => m.role === 'user')?.content ||
          transcriptText ||
          'Prism Conversation';
        const sessionId = await createNewChat(seed);
        const baseTs = Date.now();
        for (let i = 0; i < payload.chatHistory.length; i++) {
          const item = payload.chatHistory[i];
          await db.agent_chat_messages.add({
            sessionId,
            role: item.role,
            content: item.content,
            status: item.role === 'assistant' ? 'completed' : undefined,
            createdAt: baseTs + i,
          });
        }
        setActiveView('runs');
        setRunsSubTab('chat');
      } else if (transcriptText) {
        setObjective(transcriptText);
        setActiveView('launch');
      }
    };

    try {
      const pendingRaw = sessionStorage.getItem('prism_pending_agent_handoff');
      if (pendingRaw) {
        const parsed = JSON.parse(pendingRaw);
        void applyPrismHandoff(parsed);
      }
    } catch {
      // ignore
    }

    const onNavigateAgent = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (detail) {
        void applyPrismHandoff(detail);
      }
    };
    window.addEventListener('prism:navigate-agent', onNavigateAgent);
    return () => {
      window.removeEventListener('prism:navigate-agent', onNavigateAgent);
    };
  }, [createNewChat, refresh]);

  const handleResumeRun = useCallback(
    async (agent: SwarmAgent, checkpointId?: string) => {
      setResumingId(agent.id);
      try {
        const apiKey = getStoredApiKey(agent.provider) ?? undefined;
        const workerModelsPayload = agent.worker_models?.map((wm) => ({
          model: wm.model,
          provider: wm.provider,
          api_key: getStoredApiKey(wm.provider) ?? undefined,
        }));
        await resumeAgent(agent.id, {
          checkpoint_id: checkpointId,
          api_key: apiKey,
          worker_models: workerModelsPayload,
        });

        // Sync pending/failed Dexie chat message back to running
        const linkedMsgs = await db.agent_chat_messages
          .where('agentId')
          .equals(agent.id)
          .and((entry) => entry.role === 'assistant')
          .toArray();
        for (const msg of linkedMsgs) {
          if (msg.id) {
            await db.agent_chat_messages.update(msg.id, {
              content: checkpointId
                ? `🕰️ Replaying from LangGraph checkpoint (${checkpointId.slice(0, 8)})...`
                : '🔄 Resuming from last LangGraph checkpoint...',
              status: 'pending',
              createdAt: Date.now(),
            });
          }
        }

        setSelectedId(agent.id);
        setLogReconnectKey((k) => k + 1);
        setActiveView('runs');
        await refresh();
        toast.success(
          checkpointId
            ? 'Time-travel replay started from checkpoint'
            : 'Resuming swarm from last LangGraph checkpoint',
        );
      } catch (err) {
        toast.error(err instanceof Error ? err.message : 'Failed to resume swarm run');
      } finally {
        setResumingId(null);
      }
    },
    [refresh],
  );

  const handleStopRun = useCallback(
    async (agent: SwarmAgent) => {
      if (stoppingId === agent.id) return;
      setStoppingId(agent.id);
      try {
        const updated = await stopAgent(agent.id);
        setAgents((prev) => prev.map((a) => (a.id === agent.id ? updated : a)));
        const linkedMsgs = await db.agent_chat_messages
          .where('agentId')
          .equals(agent.id)
          .and((entry) => entry.role === 'assistant' && entry.status === 'pending')
          .toArray();
        for (const msg of linkedMsgs) {
          if (msg.id) {
            await db.agent_chat_messages.update(msg.id, {
              content: '🛑 Run stopped by user.',
              status: 'failed',
            });
          }
        }
        await refresh();
        toast.success('Run stopped');
      } catch (err) {
        toast.error(err instanceof Error ? err.message : 'Failed to stop run');
      } finally {
        setStoppingId(null);
      }
    },
    [refresh, stoppingId],
  );

  const handleReplyRun = useCallback(
    async (agent: SwarmAgent, message: string, attachments: SwarmAttachment[]) => {
      const trimmed = message.trim();
      if (!trimmed && attachments.length === 0) return;
      setReplyingId(agent.id);
      try {
        const linkedMessage = await db.agent_chat_messages
          .where('agentId')
          .equals(agent.id)
          .first();
        const targetSessionId =
          linkedMessage?.sessionId ?? (await ensureActiveSession(agent.objective || trimmed));
        const now = Date.now();
        if (trimmed) {
          await db.agent_chat_messages.add({
            sessionId: targetSessionId,
            role: 'user',
            content: trimmed,
            createdAt: now,
          });
        }
        await db.agent_chat_sessions.update(targetSessionId, { updatedAt: now });
        setActiveSessionId(targetSessionId);
        if (typeof window !== 'undefined') {
          localStorage.setItem(ACTIVE_SWARM_CHAT_KEY, targetSessionId);
        }

        const apiKey = getStoredApiKey(agent.provider) ?? undefined;
        const workerModelsPayload = agent.worker_models?.map((wm) => ({
          model: wm.model,
          provider: wm.provider,
          api_key: getStoredApiKey(wm.provider) ?? undefined,
        }));
        await replyToAgent(agent.id, {
          message: trimmed,
          attachments,
          api_key: apiKey,
          worker_models: workerModelsPayload,
        });

        await db.agent_chat_messages.add({
          sessionId: targetSessionId,
          role: 'assistant',
          content: 'Applying follow-up instructions...',
          agentId: agent.id,
          status: 'pending',
          createdAt: Date.now(),
        });

        setSelectedId(agent.id);
        setActiveView('runs');
        setLogReconnectKey((k) => k + 1);
        await refresh();
        toast.success('Follow-up sent to the active run');
      } catch (err) {
        toast.error(err instanceof Error ? err.message : 'Could not send follow-up');
        throw err;
      } finally {
        setReplyingId(null);
      }
    },
    [ensureActiveSession, refresh],
  );

  const hasActiveRun = useMemo(
    () => agents.some((a) => !isTerminal(a.status)),
    [agents],
  );

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, hasActiveRun ? 1000 : 3000);
    return () => clearInterval(interval);
  }, [refresh, hasActiveRun]);

  const [logReconnectKey, setLogReconnectKey] = useState(0);

  // ── Log streaming ─────────────────────────────────────────────────────────
  useEffect(() => {
    cleanupLogStream.current?.();
    cleanupLogStream.current = null;

    if (!selectedId) {
      setLogLines([]);
      return;
    }

    setLogLines([]);
    const lineBuffer: string[] = [];

    const stop = streamAgentLogs(
      selectedId,
      (line, index) => {
        lineBuffer[index] = line;
        setLogLines(lineBuffer.filter((v) => v !== undefined));
      },
      () => {},
    );
    cleanupLogStream.current = stop;

    return () => {
      stop();
      cleanupLogStream.current = null;
    };
  }, [selectedId, logReconnectKey]);

  // Auto-scroll logs
  useEffect(() => {
    if (inspectorTab === 'logs') {
      logsEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    } else if (inspectorTab === 'dag') {
      dagLogsEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [logLines, inspectorTab]);

  // ── Launch new agent ──────────────────────────────────────────────────────
  const handleLaunch = async (
    e?: React.FormEvent,
    customPrompt?: string,
    customModel?: string,
    customProvider?: ModelProvider,
  ): Promise<string | null> => {
    e?.preventDefault();
    const textToLaunch = customPrompt !== undefined ? customPrompt : objective;
    const trimmedObjective = textToLaunch.trim();
    if (!trimmedObjective || launching) return null;

    if (backendOnline === false) {
      toast.error('Agent Swarm backend is offline. Start it with: .\\backend\\start.ps1');
      return null;
    }

    setLaunching(true);
    let sessionIdForFailure: string | null = null;
    try {
      let launchMaxAgents = maxAgents;
      if (workerMode === 'auto') {
        const recommendation = await analyzeSwarmIntelligence(trimmedObjective);
        launchMaxAgents = Math.min(4, Math.max(1, recommendation.recommended_workers || 1));
        setMaxAgents(launchMaxAgents);
        setAutoRecommendation(recommendation);
      }
      const sessionId = await ensureActiveSession(trimmedObjective);
      sessionIdForFailure = sessionId;
      const now = Date.now();
      const priorMessages = await db.agent_chat_messages
        .where('sessionId')
        .equals(sessionId)
        .and((message) => message.status !== 'pending')
        .sortBy('createdAt');

      await db.agent_chat_messages.add({
        sessionId,
        role: 'user',
        content: trimmedObjective,
        createdAt: now,
      });

      const session = await db.agent_chat_sessions.get(sessionId);
      await db.agent_chat_sessions.update(sessionId, {
        ...(session?.title === 'New chat'
          ? { title: titleFromObjective(trimmedObjective) }
          : {}),
        updatedAt: now,
      });

      const launchWorkerModels = workerModels.slice(0, launchMaxAgents).map((workerModel, index) => {
        const wModel = index === 0 && customModel ? customModel : workerModel;
        const wProvider = (index === 0 && customProvider ? customProvider : getProviderForModel(wModel)) as ModelProvider;
        return {
          model: wModel,
          provider: wProvider,
          api_key: wProvider === 'ollama' ? undefined : getStoredApiKey(wProvider) || undefined,
        };
      });
      const launchModel = launchWorkerModels[0]?.model || customModel || model;
      const launchProvider = launchWorkerModels[0]?.provider || customProvider || provider || getProviderForModel(launchModel);
      const byokApiKey = launchProvider === 'ollama' ? undefined : getStoredApiKey(launchProvider);
      const usesOllama = launchProvider === 'ollama' || launchWorkerModels.some((wm) => wm.provider === 'ollama');

      const payload: CreateAgentPayload = {
        objective: trimmedObjective,
        provider: launchProvider,
        model: launchModel,
        max_agents: launchMaxAgents,
        worker_mode: workerMode,
        human_in_loop: hitl,
        api_key: byokApiKey || undefined,
        ollama_base_url: usesOllama ? ollamaBaseUrl : undefined,
        chat_history: priorMessages.slice(-16).map((message) => ({
          role: message.role,
          content: message.content,
        })),
        worker_models: launchWorkerModels,
        selected_skills: selectedSkills.length > 0 ? selectedSkills : undefined,
        decision_config: appSettingsState?.decision_engine,
        search_config: appSettingsState?.search,
        attachments: launchAttachments.length > 0 ? launchAttachments : undefined,
      };
      const agent = await createAgent(payload);
      await db.agent_chat_messages.add({
        sessionId,
        role: 'assistant',
        content: 'Swarm is running...',
        agentId: agent.id,
        status: 'pending',
        createdAt: Date.now(),
      });
      setObjective('');
      setLaunchAttachments([]);
      setSelectedId(agent.id);
      setActiveView('runs');
      if (isPdfGenerationPrompt(trimmedObjective)) {
        setInspectorTab('documents');
      }
      await refresh();
      return agent.id;
    } catch (error) {
      console.error('Failed to launch swarm:', error);
      toast.error(error instanceof Error ? error.message : 'Failed to launch swarm');
      if (sessionIdForFailure) {
        await db.agent_chat_messages.add({
          sessionId: sessionIdForFailure,
          role: 'assistant',
          content:
            error instanceof Error
              ? `Launch failed: ${error.message}`
              : 'Launch failed.',
          status: 'failed',
          createdAt: Date.now(),
        });
      }
      return null;
    } finally {
      setLaunching(false);
    }
  };

  const selectedAgent = agents.find((a) => a.id === selectedId);
  const transferStatus = useMemo(() => getTransferStatus(logLines), [logLines]);
  const selectedMcpToken = mcpTokens.find((token) => token.key === mcpEnvKey);
  const visibleMcpTokens = useMemo(
    () => mcpTokens.filter((token) => token.key.toUpperCase() !== 'SQLITE_DB_PATH'),
    [mcpTokens],
  );

  const currentServerMeta = useMemo(
    () => getMcpServerMeta(selectedMcpServer),
    [selectedMcpServer],
  );

  const isServerConfigured = useCallback(
    (server: McpServerMeta): boolean => {
      if (server.id === 'filesystem') return true;
      if ((server.id === 'gmail' || server.id === 'google_drive') && isGoogleConnected) return true;
      if (server.id === 'github' && isGithubConnected) return true;
      return server.envKeys.some((env) =>
        mcpTokens.some((t) => t.key.toUpperCase() === env.key.toUpperCase() && t.configured),
      );
    },
    [mcpTokens, isGoogleConnected, isGithubConnected],
  );

  const handleMcpServerChange = (serverName: string) => {
    const meta = getMcpServerMeta(serverName);
    setSelectedMcpServer(meta.id);
    setMcpEnvKey(meta.primaryEnvKey);
    setMcpToken('');
    setMcpMessage(null);
  };

  const handleSelectMcpToken = (token: McpTokenStatus) => {
    const meta = getMcpServerForEnvKey(token.key) ?? (token.used_by[0] ? getMcpServerMeta(token.used_by[0]) : null);
    if (meta) {
      setSelectedMcpServer(meta.id);
    }
    setMcpEnvKey(token.key);
    setMcpToken('');
    setMcpMessage(null);
  };

  const handleConnectGmail = async () => {
    setConnectingGmail(true);
    try {
      await connectGmail();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Google OAuth connection failed');
      setConnectingGmail(false);
    }
  };

  const handleDisconnectGoogle = () => {
    const uid = getGmailUserId();
    if (uid) {
      prismFetch('/api/auth/google/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: uid }),
      }).catch(() => {});
    }
    localStorage.removeItem('prism_gmail_user_id');
    localStorage.removeItem('prism_gmail_email');
    setGmailEmail(null);
    setGmailConnected(false);
  };

  const handleConnectGithub = async () => {
    setConnectingGithub(true);
    try {
      await connectGithub();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'GitHub OAuth connection failed');
      setConnectingGithub(false);
    }
  };

  const handleDisconnectGithub = () => {
    const uid = getGithubUserId();
    if (uid) {
      prismFetch('/api/auth/github/status', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: uid }),
      }).catch(() => {});
    }
    localStorage.removeItem('prism_github_user_id');
    localStorage.removeItem('prism_github_login');
    setGithubLogin(null);
    setGithubConnected(false);
  };

  const handlePickAllowedDir = async () => {
    if (pickingFolder) return;
    setPickingFolder(true);
    try {
      const result = await pickMcpDirectory();
      if (!result.cancelled && result.path) {
        const picked = result.path.trim();
        if (!picked) return;
        if (allowedDirs.includes(picked)) {
          toast(`Folder already added: ${picked}`);
          return;
        }
        const next = [...allowedDirs, picked];
        setAllowedDirs(next);
        setMcpToken(next.join(','));
        toast.success(`Added folder: ${picked}`);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Unable to open folder picker.');
    } finally {
      setPickingFolder(false);
    }
  };

  const handleRemoveAllowedDir = (dirToRemove: string) => {
    const next = allowedDirs.filter((d) => d !== dirToRemove);
    setAllowedDirs(next);
    setMcpToken(next.join(','));
  };

  const handleSaveMcpToken = async (e: React.FormEvent) => {
    e.preventDefault();
    const isFilesystem = selectedMcpServer === 'filesystem';
    const envKeyToSave = isFilesystem ? 'ALLOWED_DIRECTORIES' : mcpEnvKey.trim().toUpperCase();
    const tokenToSave = isFilesystem ? allowedDirs.join(',') : mcpToken.trim();

    if (!envKeyToSave || !tokenToSave || savingMcpToken) return;

    setSavingMcpToken(true);
    setMcpMessage(null);
    try {
      await saveMcpToken({
        server_name: selectedMcpServer || undefined,
        env_key: envKeyToSave,
        token: tokenToSave,
      });
      if (!isFilesystem) {
        setMcpToken('');
      }
      toast.success(
        selectedMcpServer
          ? `${envKeyToSave} saved for ${getMcpServerMeta(selectedMcpServer).displayName}.`
          : `${envKeyToSave} updated in tools .env.`,
      );
      await refreshMcpServers();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Failed to save MCP token.');
    } finally {
      setSavingMcpToken(false);
    }
  };

  useEffect(() => {
    const syncCompletedMessages = async () => {
      const byId = new Map(agents.map((a) => [a.id, a]));

      for (const agent of agents) {
        if (!isTerminal(agent.status)) continue;

        const pendingMessages = await db.agent_chat_messages
          .where('agentId')
          .equals(agent.id)
          .and((entry) => entry.role === 'assistant' && entry.status === 'pending')
          .toArray();

        if (pendingMessages.length === 0) continue;
        const latestPending = pendingMessages[pendingMessages.length - 1];
        if (!latestPending?.id) continue;

        await db.agent_chat_messages.update(latestPending.id, {
          content: agent.result || `Swarm ${STATUS_LABELS[agent.status].toLowerCase()}.`,
          status: agent.status as AgentChatMessage['status'],
          createdAt: Date.now(),
        });
      }

      // Recover stale pending messages whose run dropped before SQLite persistence
      if (backendOnline && hasLoadedAgentsRef.current && allChatMessages) {
        for (const msg of allChatMessages) {
          if (
            msg.role === 'assistant' &&
            msg.status === 'pending' &&
            msg.agentId &&
            !byId.has(msg.agentId) &&
            Date.now() - msg.createdAt > 15000 &&
            msg.id
          ) {
            await db.agent_chat_messages.update(msg.id, {
              content:
                'Run interrupted before checkpoint persistence (server restarted or cleared). Launch a new run to continue.',
              status: 'failed',
            });
          }
        }
      }
    };

    syncCompletedMessages().catch(console.error);
  }, [agents, backendOnline, allChatMessages]);

  const autoSwitchedWorkspaceRef = useRef<string | null>(null);

  const isCodeModeForRun = useCallback((agent: SwarmAgent): boolean => {
    const obj = agent.objective || '';
    if (isPdfGenerationPrompt(obj)) return false;
    if (agent.semantic_plan?.tab_mode === 'code_workspace') return true;
    const looksCoding = /\b(react(?:\.?js)?|next\.?js|html|css|landing\s*page|website|web\s*app|portfolio|python|java|c\+\+|cpp|javascript|typescript|program|script|algorithm|bug|debug|fix\s+code|build\s+a\s+(?:site|page|app|game|tool))\b/i.test(obj);
    const needsBrowser = /(https?:\/\/|www\.|\b(browser|playwright|scrape|crawl|fetch|search\s+the\s+web|google\s+drive|gmail|github\s+repo|pdf)\b)/i.test(obj);
    return looksCoding && !needsBrowser;
  }, [isPdfGenerationPrompt]);

  // Auto-switch the inspector from Pipeline to Logs/Output/Workspace when a run starts or finishes
  useEffect(() => {
    const prev = prevSelectedStatusRef.current;
    if (!selectedAgent) {
      prevSelectedStatusRef.current = null;
      return;
    }

    const changed = !prev || prev.id !== selectedAgent.id || prev.status !== selectedAgent.status;
    if (changed) {
      const switchedAgent = prev?.id !== selectedAgent.id;
      const justFinished = !!prev && prev.id === selectedAgent.id && !isTerminal(prev.status);
      const isPdfRun = isPdfGenerationPrompt(selectedAgent.objective);

      if (isPdfRun && (switchedAgent || justFinished || !isTerminal(selectedAgent.status))) {
        setInspectorTab('documents');
        prevSelectedStatusRef.current = { id: selectedAgent.id, status: selectedAgent.status };
        return;
      }

      if (isTerminal(selectedAgent.status) && selectedAgent.result && (switchedAgent || justFinished)) {
        const extracted = extractWorkspaceFilesFromMarkdown(selectedAgent.result);
        if (extracted.length > 0) {
          if (switchedAgent || !syncedRunIdsRef.current.has(selectedAgent.id)) {
            syncedRunIdsRef.current.add(selectedAgent.id);
            setWorkspaceFiles(extracted);
            setWorkspaceSyncKey((k) => k + 1);
            if (justFinished && launchedFromWorkspaceRef.current) {
              launchedFromWorkspaceRef.current = false;
              setInspectorTab('workspace');
              toast.success('Generated code loaded into Code Workspace');
              prevSelectedStatusRef.current = { id: selectedAgent.id, status: selectedAgent.status };
              return;
            }
          }
          if (selectedAgent.semantic_plan?.tab_mode === 'code_workspace' || isCodeModeForRun(selectedAgent)) {
            setInspectorTab('workspace');
            prevSelectedStatusRef.current = { id: selectedAgent.id, status: selectedAgent.status };
            return;
          }
        }
        setInspectorTab(
          selectedAgent.semantic_plan?.tab_mode === 'code_workspace' || isCodeModeForRun(selectedAgent)
            ? 'workspace'
            : 'output',
        );
      } else if (switchedAgent && !isTerminal(selectedAgent.status)) {
        const isCodeMode = isCodeModeForRun(selectedAgent);
        if (isCodeMode) {
          setWorkspaceFiles(null);
        }
        setInspectorTab(isCodeMode ? 'workspace' : 'dag');
      }

      prevSelectedStatusRef.current = { id: selectedAgent.id, status: selectedAgent.status };
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedAgent]);

  // Poll live isolated coding workspace state ONLY for coding runs
  useEffect(() => {
    if (!selectedId || !selectedAgent) {
      setWorkspaceState(null);
      return;
    }
    const isCodeMode = isCodeModeForRun(selectedAgent);
    if (!isCodeMode) {
      setWorkspaceState(null);
      return;
    }

    let cancelled = false;
    const isActiveRun = !isTerminal(selectedAgent.status);

    const fetchWorkspace = async () => {
      try {
        const state = await getAgentWorkspaceState(selectedId);
        if (cancelled) return;
        setWorkspaceState(state);
        if (state.enabled && isActiveRun && autoSwitchedWorkspaceRef.current !== selectedId) {
          autoSwitchedWorkspaceRef.current = selectedId;
          setInspectorTab('workspace');
        }
      } catch {
        // ignore transient polling errors
      }
    };

    fetchWorkspace();
    if (!isActiveRun) {
      return () => {
        cancelled = true;
      };
    }

    const timer = setInterval(fetchWorkspace, 1000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [selectedId, selectedAgent?.status, selectedAgent?.objective, selectedAgent?.semantic_plan?.tab_mode]);

  // Stream live Obscura CDP viewport frames & worker cursors for non-coding runs
  useEffect(() => {
    if (!selectedId || (selectedAgent && isCodeModeForRun(selectedAgent))) {
      setBrowserState(null);
      return;
    }

    let cancelled = false;
    const isActiveRun = selectedAgent ? !isTerminal(selectedAgent.status) : true;

    const applyBrowserState = (state: AgentBrowserState) => {
      if (cancelled) return;
      setBrowserState(state);
      if (
        state.browser_used &&
        !isTerminal(selectedAgent?.status ?? 'running') &&
        autoSwitchedBrowserRef.current !== selectedId
      ) {
        autoSwitchedBrowserRef.current = selectedId;
        setInspectorTab('browser');
      }
    };

    if (!isActiveRun) {
      getAgentBrowserState(selectedId)
        .then(applyBrowserState)
        .catch(() => {
          // ignore snapshot error on finished run
        });
      return () => {
        cancelled = true;
      };
    }

    const stopStream = streamAgentBrowserState(selectedId, applyBrowserState);
    return () => {
      cancelled = true;
      stopStream();
    };
  }, [selectedId, selectedAgent?.status]);

  // Immediately execute newly emitted media_actions (external YouTube/DRM browser handoff or in-app playback)
  useEffect(() => {
    if (!selectedAgent?.media_actions?.length) return;
    const isFreshRun =
      !isTerminal(selectedAgent.status) ||
      (prevSelectedStatusRef.current?.id === selectedAgent.id &&
        !isTerminal(prevSelectedStatusRef.current.status));
    for (const ev of selectedAgent.media_actions) {
      const key = `${selectedAgent.id}:${ev.action_id || `${ev.seq ?? ''}:${ev.external_url || ev.stream_url || ev.url || ''}`}`;
      if (seenAgentMediaRef.current.has(key)) continue;
      seenAgentMediaRef.current.add(key);
      if (isFreshRun) {
        void processMediaActionEvent(ev);
      }
    }
  }, [selectedAgent?.id, selectedAgent?.status, selectedAgent?.media_actions]);

  // Stream live Document Intelligence state (Preview, Generation Steps, Research Sources, Output)
  useEffect(() => {
    if (!selectedId || (selectedAgent && isCodeModeForRun(selectedAgent))) {
      setDocumentState(null);
      return;
    }

    let cancelled = false;
    const isActiveRun = selectedAgent ? !isTerminal(selectedAgent.status) : true;
    const applyDocState = (state: AgentDocumentState) => {
      if (cancelled) return;
      setDocumentState(state);
    };

    if (!isActiveRun) {
      getAgentDocumentState(selectedId)
        .then(applyDocState)
        .catch(() => setDocumentState(null));
      return () => {
        cancelled = true;
      };
    }

    const stopDocStream = streamAgentDocumentState(selectedId, applyDocState);
    return () => {
      cancelled = true;
      stopDocStream();
    };
  }, [selectedId, selectedAgent?.status]);

  // Fetch LangGraph checkpoints for selected run (for Resume & Time-Travel UI)
  useEffect(() => {
    if (!selectedId) {
      setCheckpoints([]);
      return;
    }

    let cancelled = false;
    setLoadingCheckpoints(true);
    listAgentCheckpoints(selectedId)
      .then((list) => {
        if (!cancelled) setCheckpoints(list);
      })
      .catch(() => {
        if (!cancelled) setCheckpoints([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingCheckpoints(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedId, selectedAgent?.status, inspectorTab]);

  const activeAgents = agents.filter((agent) => !isTerminal(agent.status)).length;
  const completedAgents = agents.filter((agent) => agent.status === 'completed').length;
  const selectedAgentModelLabel =
    selectedAgent?.model === 'nvidia/nemotron-3.5-lightning-30b-a3b'
      ? 'NVIDIA NIM / Lightning'
      : selectedAgent
      ? selectedAgent.model.startsWith(selectedAgent.provider)
        ? selectedAgent.model
        : `${selectedAgent.provider} / ${selectedAgent.model}`
      : '';

  // ── Shared styles ─────────────────────────────────────────────────────────
  const labelStyle: React.CSSProperties = {
    display: 'block',
    marginBottom: '6px',
    fontSize: '12px',
    fontWeight: 500,
    color: 'rgba(255, 255, 255, 0.65)',
  };

  const inputStyle: React.CSSProperties = {
    width: '100%',
    borderRadius: '10px',
    border: '1px solid rgba(255, 255, 255, 0.1)',
    background: 'rgba(255, 255, 255, 0.04)',
    padding: '9px 12px',
    fontSize: '0.8125rem',
    color: '#fff',
    outline: 'none',
    transition: 'border-color 0.15s',
  };

  // ── Render ────────────────────────────────────────────────────────────────
  return (
    <div
      className="flex h-full min-h-0 w-full max-w-full flex-col overflow-hidden"
      style={{
        fontFamily: '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", system-ui, sans-serif',
        background: 'transparent',
        color: '#fff',
      }}
    >
      <Toaster
        position="bottom-center"
        toastOptions={{
          style: {
            background: 'rgba(28, 31, 38, 0.94)',
            backdropFilter: 'blur(20px)',
            color: 'white',
            border: '1px solid rgba(255,255,255,0.12)',
            borderRadius: '12px',
            fontSize: '13px',
          },
        }}
      />

      {/* ── Header with Integrated Segmented Control ────────────────────── */}
      <header className="relative flex flex-shrink-0 items-center justify-between border-b border-white/[0.08] bg-white/[0.02] px-5 py-2.5 backdrop-blur-xl">
        {/* Left: Agent Swarm Logo & Title */}
        <div className="flex min-w-0 items-center gap-2">
          <AgentSwarmIcon size={20} className="flex-shrink-0" />
          <span className="text-[13.5px] font-semibold tracking-[-0.015em] text-white/95">
            Agent Swarm
          </span>
        </div>

        {/* Center: macOS Segmented Control */}
        <div className="flex gap-0.5 rounded-xl border border-white/[0.08] bg-white/[0.04] p-0.5">
          {VIEW_TABS.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeView === tab.id;
            const count = tab.id === 'runs' ? agents.length : undefined;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveView(tab.id)}
                className={cn(
                  'relative flex h-7 min-w-[84px] items-center justify-center gap-1.5 rounded-[10px] px-3 text-xs font-medium transition-colors duration-150 cursor-pointer active:scale-[0.97]',
                  isActive ? 'text-white' : 'text-white/50 hover:text-white/85'
                )}
              >
                {isActive && (
                  <motion.div
                    layoutId="swarm-tab-pill"
                    className="absolute inset-0 rounded-[10px] bg-white/[0.12] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                    transition={{ type: 'spring', bounce: 0, duration: 0.34 }}
                  />
                )}
                <span className="relative z-10 flex items-center gap-1.5">
                  <Icon className={cn('size-3.5', isActive ? 'text-[#30d158]' : '')} />
                  {tab.label}
                  {count !== undefined && count > 0 && (
                    <span className="tabular-nums text-[11px] text-white/45">
                      {count}
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </div>

        {/* Right: Actions */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowVoiceDrawer((prev) => !prev)}
            className={cn(
              'inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-all active:scale-[0.97] cursor-pointer',
              showVoiceDrawer
                ? 'border-[#00df81]/40 bg-[#00df81]/20 text-[#00df81]'
                : 'border-white/[0.08] bg-white/[0.04] text-white/85 hover:bg-white/[0.08]',
            )}
            title="Turn-based local voice assistant (sherpa-onnx)"
          >
            <Mic className="size-3.5 text-[#00df81]" />
            Voice
          </button>
          <button
            type="button"
            onClick={() => createNewChat()}
            className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/[0.08] bg-white/[0.04] px-2.5 text-xs font-medium text-white/85 transition-all hover:bg-white/[0.08] active:scale-[0.97] cursor-pointer"
          >
            <Plus className="size-3.5 text-[#30d158]" />
            New Chat
          </button>
          <button
            type="button"
            onClick={() => {
              setActiveView('runs');
              setInspectorTab('workspace');
            }}
            className="hidden h-7 items-center gap-1.5 rounded-lg bg-[#30d158]/15 px-2.5 text-xs font-medium text-[#30d158] transition-all hover:bg-[#30d158]/25 active:scale-[0.97] sm:inline-flex cursor-pointer"
            title="Open code workspace"
          >
            <Code2 className="size-3.5" />
            Workspace
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Agent Swarm"
            title="Close Agent Swarm"
            className="grid size-7 place-items-center rounded-lg border border-white/[0.08] bg-white/[0.04] text-white/50 transition-all hover:bg-white/[0.09] hover:text-white active:scale-95 cursor-pointer"
          >
            <X className="size-3.5" />
          </button>
        </div>
      </header>

      {/* ── Backend offline banner ──────────────────────────────────────── */}
      {backendOnline === false && (
        <div
          className="flex flex-shrink-0 items-start gap-3 px-5 py-2.5 text-sm"
          style={{
            borderBottom: '1px solid rgba(248,113,113,0.25)',
            background: 'rgba(248,113,113,0.06)',
          }}
        >
          <Activity className="mt-0.5 size-4 flex-shrink-0" style={{ color: '#f87171' }} />
          <div>
            <p style={{ fontWeight: 600, color: '#fca5a5', fontSize: '13px' }}>Agent Swarm backend is offline</p>
            <p className="mt-0.5" style={{ fontSize: '0.72rem', color: 'rgba(252,165,165,0.7)' }}>
              Start with{' '}
              <code className="terminal-pill" style={{ display: 'inline', padding: '1px 6px', fontSize: '0.68rem' }}>
                <span className="terminal-prompt-char">$</span> .\backend\start.ps1
              </code>
            </p>
          </div>
        </div>
      )}

      {/* ── View Content (GPU cross-fade + subtle lift, keeps tab state mounted) ── */}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        {/* ═══════ LAUNCH VIEW (SCROLL-SAFE 2-COLUMN) ═══════ */}
        <motion.div
          aria-hidden={activeView !== 'launch'}
          initial={false}
          animate={{
            opacity: activeView === 'launch' ? 1 : 0,
            y: activeView === 'launch' ? 0 : 8,
            scale: activeView === 'launch' ? 1 : 0.994,
          }}
          transition={{ duration: 0.24, ease: [0.32, 0.72, 0, 1] }}
          className={`absolute inset-0 h-full min-h-0 overflow-y-auto p-4 ${
            activeView === 'launch' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
          }`}
          style={{ willChange: 'transform, opacity' }}
        >
              <form onSubmit={handleLaunch} className="grid min-h-full lg:h-full grid-cols-1 lg:grid-cols-12 gap-4 min-h-0">
                {/* Left: Mission Brief AI Prompt Toolbar (lg:col-span-7) */}
                <div className="lg:col-span-7 flex flex-col min-h-0 h-full gap-3">
                  {/* Quick-resume recent chat chips if any */}
                  {previousChatSessions.length > 0 && (
                    <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 flex-shrink-0">
                      <span className="text-[11px] text-slate-500 flex-shrink-0">
                        Recent
                      </span>
                      {previousChatSessions.slice(0, 4).map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          onClick={() => resumeSession(s.id)}
                          title={`Resume "${s.title}" (${sessionMessageCounts[s.id] || 0} messages)`}
                          className="inline-flex items-center gap-1.5 rounded-md border border-white/[0.07] bg-white/[0.02] px-2 py-0.5 text-[11px] text-slate-300 transition-colors hover:border-white/20 hover:bg-white/[0.05] hover:text-white max-w-[170px] truncate cursor-pointer"
                        >
                          <span className="truncate">{s.title}</span>
                          <span className="font-mono text-[10px] text-slate-500">
                            {sessionMessageCounts[s.id] || 0}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}

                  <section className="flex-shrink-0 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3.5" aria-labelledby="worker-mesh-title">
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <GitBranch className="size-3.5 text-[#00df81]" />
                        <h2 id="worker-mesh-title" className="text-[13px] font-medium text-slate-100">Workers</h2>
                      </div>

                      <div className="flex items-center gap-2">
                        <div className="flex items-center rounded-lg border border-white/[0.07] bg-black/30 p-0.5" role="group" aria-label="Worker count">
                          {[1, 2, 3, 4].map((count) => (
                            <button
                              key={count}
                              type="button"
                              onClick={() => { setWorkerMode('manual'); setMaxAgents(count); }}
                              className={cn(
                                'h-6 w-7 rounded-md font-mono text-[11px] transition-colors cursor-pointer',
                                maxAgents === count ? 'bg-white/[0.12] text-white font-medium' : 'text-slate-400 hover:text-slate-200'
                              )}
                            >
                              {count}
                            </button>
                          ))}
                        </div>

                        <div className="flex items-center rounded-lg border border-white/[0.07] bg-black/30 p-0.5" role="group" aria-label="Worker sizing mode">
                          <button type="button" onClick={() => handleWorkerModeChange('manual')} className={cn('h-6 rounded-md px-2 text-[11px] transition-colors cursor-pointer', workerMode === 'manual' ? 'bg-white/[0.12] text-white font-medium' : 'text-slate-400 hover:text-slate-200')}>Manual</button>
                          <button type="button" onClick={() => handleWorkerModeChange('auto')} className={cn('h-6 rounded-md px-2 text-[11px] transition-colors cursor-pointer', workerMode === 'auto' ? 'bg-[#00df81]/20 text-[#00df81] font-medium' : 'text-slate-400 hover:text-slate-200')} disabled={autoSizing}>{autoSizing ? 'Sizing…' : 'Auto'}</button>
                        </div>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                      {workerModels.slice(0, maxAgents).map((workerModel, index) => {
                        const persona = getAgentPersona(index);
                        const plannedAssignment =
                          workerMode === 'auto'
                            ? autoRecommendation?.worker_assignments?.[index]
                            : undefined;
                        const roleLabel = plannedAssignment?.role || persona.role;
                        return (
                          <div key={index} className="min-w-0">
                            <div className="mb-1.5 flex items-center gap-1.5">
                              <AgentBotAvatar agent={index} size={20} state="default" />
                              <span className="text-[11.5px] font-medium text-white/90 truncate">
                                {persona.name}
                              </span>
                              <span className="text-[10.5px] text-white/40 truncate">
                                · {roleLabel}
                              </span>
                            </div>
                            <SwarmModelSelect
                              value={workerModel}
                              onChange={(value, prov) => {
                                handleWorkerModelChange(index, value);
                                if (index === 0) {
                                  handleModelChange(value, prov || getProviderForModel(value));
                                }
                              }}
                              models={availablePromptModels}
                              onOpenByok={() => setShowByokModal(true)}
                              className="w-full"
                              align={index === 0 ? 'start' : index === workerModels.slice(0, maxAgents).length - 1 ? 'end' : 'center'}
                            />
                            {plannedAssignment?.subtask && (
                              <p
                                className="mt-1 truncate text-[10px] text-slate-400"
                                title={plannedAssignment.subtask}
                              >
                                {plannedAssignment.subtask}
                              </p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                    {workerMode === 'auto' && autoRecommendation && (
                      <p className="mt-2.5 text-[11px] font-mono text-slate-400">
                        Auto: <span className="text-[#00df81]">{maxAgents} agent{maxAgents > 1 ? 's' : ''}</span>
                        {autoRecommendation.recommended_tab_mode ? ` · ${autoRecommendation.recommended_tab_mode}` : ''}
                        {' · '}intent={autoRecommendation.intent || 'general'}
                        {autoRecommendation.approval_required ? ' · risk approval gated' : ''}
                      </p>
                    )}
                  </section>

                  <BorderBeam
                    size="md"
                    colorVariant="colorful"
                    theme="dark"
                    borderRadius={16}
                    duration={2.2}
                    strength={0.65}
                    className="min-h-[220px] flex-1 flex flex-col"
                  >
                    <AIPrompt
                      value={objective}
                      onChange={setObjective}
                      onSubmit={(val, selectedModelId, modelProvider) => {
                        const targetModel = selectedModelId || workerModels[0] || model;
                        const targetProvider = (modelProvider as ModelProvider) || getProviderForModel(targetModel);
                        handleModelChange(targetModel, targetProvider);
                        handleLaunch(undefined, val, targetModel, targetProvider);
                      }}
                      models={availablePromptModels}
                      selectedModel={workerModels[0] || model}
                      onModelChange={handleModelChange}
                      onOpenByok={() => setShowByokModal(true)}
                      showModelSelector={false}
                      headerText="Prompt"
                      headerAction={
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setShowSkillsModal(true)}
                            className={cn(
                              'inline-flex items-center gap-1.5 rounded-lg border px-2 py-0.5 text-[11px] font-medium transition-colors cursor-pointer',
                              selectedSkills.length > 0
                                ? 'border-[#30d158]/35 bg-[#30d158]/10 text-[#30d158] hover:bg-[#30d158]/15'
                                : 'border-white/[0.08] bg-white/[0.04] text-white/75 hover:border-white/20 hover:text-white',
                            )}
                            title="Manage skills"
                          >
                            <BookOpen className="size-3 text-[#30d158]" />
                            <span>
                              {selectedSkills.length > 0
                                ? `Skills (${selectedSkills.length})`
                                : `Skills (${swarmSkills.length || 6})`}
                            </span>
                          </button>
                          <button
                            type="button"
                            onClick={() => skillFileInputRef.current?.click()}
                            disabled={uploadingSkill}
                            className="inline-flex items-center gap-1 rounded-lg border border-white/[0.08] bg-white/[0.04] px-2 py-0.5 text-[11px] font-medium text-white/75 transition-colors hover:border-white/20 hover:text-white disabled:opacity-50 cursor-pointer"
                            title="Upload SKILL.md"
                          >
                            <Upload className="size-3 text-[#30d158]" />
                            <span>{uploadingSkill ? 'Adding…' : 'Add Skill'}</span>
                          </button>
                          <input
                            ref={launchFileInputRef}
                            type="file"
                            multiple
                            accept=".pdf,.xlsx,.xlsm,.docx,.csv,.tsv,.json,.md,.txt,.png,.jpg,.jpeg,.webp"
                            className="hidden"
                            onChange={async (e) => {
                              const files = e.target.files;
                              if (!files || files.length === 0) return;
                              try {
                                const parsed = await Promise.all(Array.from(files).slice(0, 6).map(readAttachmentFile));
                                setLaunchAttachments((prev) => [...prev, ...parsed].slice(0, 8));
                              } catch {
                                toast.error('Could not read attached file');
                              } finally {
                                e.target.value = '';
                              }
                            }}
                          />
                          <button
                            type="button"
                            onClick={() => launchFileInputRef.current?.click()}
                            className={cn(
                              'inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11px] font-medium transition-colors cursor-pointer',
                              launchAttachments.length > 0
                                ? 'border-[#30d158]/35 bg-[#30d158]/10 text-[#30d158]'
                                : 'border-white/[0.08] bg-white/[0.04] text-white/75 hover:border-white/20 hover:text-white',
                            )}
                            title="Attach PDF, Excel, DOCX, CSV, or images"
                          >
                            <FolderOpen className="size-3 text-[#30d158]" />
                            <span>{launchAttachments.length > 0 ? `Files (${launchAttachments.length})` : 'Attach'}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setShowByokModal(true)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-white/[0.04] px-2 py-0.5 text-[11px] font-medium text-white/75 transition-colors hover:border-white/20 hover:text-white cursor-pointer"
                            title="API Keys"
                          >
                            <KeyRound className="size-3 text-[#30d158]" />
                            <span className="tabular-nums">Keys {configuredProviderCount}/7</span>
                          </button>
                        </div>
                      }
                      placeholder="Describe a task…"
                      loading={launching}
                      minHeight={64}
                      maxHeight={160}
                      submitLabel="Launch"
                      submitLoadingLabel="Launching…"
                      className="h-full w-full flex-1 overflow-hidden flex flex-col"
                    />
                  </BorderBeam>
                  {launchAttachments.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 px-1">
                      {launchAttachments.map((att, idx) => (
                        <span
                          key={`${att.name}-${idx}`}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-[11px] text-white/80"
                        >
                          <FileText className="size-3 text-[#00df81]" />
                          <span className="max-w-[160px] truncate">{att.name}</span>
                          <button
                            type="button"
                            onClick={() =>
                              setLaunchAttachments((prev) => prev.filter((_, i) => i !== idx))
                            }
                            className="text-white/45 hover:text-white cursor-pointer"
                            aria-label={`Remove ${att.name}`}
                          >
                            <X className="size-3" />
                          </button>
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {/* Right: Launch Page Hub with Chat History, BYOK & Config (lg:col-span-5) */}
                <div className="lg:col-span-5 flex flex-col min-h-0 h-full rounded-xl border border-white/[0.08] bg-white/[0.02] overflow-hidden">
                  {/* Segmented Subheader */}
                  <div className="flex items-center justify-between gap-1 border-b border-white/[0.07] bg-black/25 px-2.5 py-2 flex-shrink-0">
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setLaunchRightTab('history')}
                        className={cn(
                          'flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                          launchRightTab === 'history'
                            ? 'bg-white/[0.1] text-white'
                            : 'text-slate-400 hover:text-slate-200'
                        )}
                      >
                        <MessageSquare className="size-3.5" />
                        History
                        {previousChatSessions.length > 0 && (
                          <span className="font-mono text-[10px] text-slate-400">
                            {previousChatSessions.length}
                          </span>
                        )}
                      </button>

                      <button
                        type="button"
                        onClick={() => setLaunchRightTab('byok')}
                        className={cn(
                          'flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                          launchRightTab === 'byok'
                            ? 'bg-white/[0.1] text-white'
                            : 'text-white/50 hover:text-white/85'
                        )}
                      >
                        <KeyRound className="size-3.5" />
                        API Keys
                        <span className="tabular-nums text-[11px] text-white/45">
                          {configuredProviderCount}/7
                        </span>
                      </button>

                      <button
                        type="button"
                        onClick={() => setLaunchRightTab('config')}
                        className={cn(
                          'flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                          launchRightTab === 'config'
                            ? 'bg-white/[0.1] text-white'
                            : 'text-slate-400 hover:text-slate-200'
                        )}
                      >
                        <SlidersHorizontal className="size-3.5" />
                        Config
                      </button>
                    </div>

                    {launchRightTab === 'history' && (
                      <button
                        type="button"
                        onClick={() => createNewChat()}
                        className="flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-slate-300 transition-colors hover:bg-white/[0.06] hover:text-white cursor-pointer"
                        title="Start a new chat session"
                      >
                        <Plus className="size-3" />
                        New
                      </button>
                    )}

                    {launchRightTab === 'byok' && (
                      <button
                        type="button"
                        onClick={() => setShowByokModal(true)}
                        className="flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-slate-300 transition-colors hover:bg-white/[0.06] hover:text-white cursor-pointer"
                      >
                        <ExternalLink className="size-3" />
                        Manage
                      </button>
                    )}
                  </div>

                  {/* Tab 1: Chat History Content */}
                  {launchRightTab === 'history' && (
                    <div className="flex-1 flex flex-col min-h-0">
                      <div className="flex items-center gap-2 border-b border-white/[0.06] bg-black/20 px-3 py-2 flex-shrink-0">
                        <Search className="size-3.5 text-slate-500 flex-none" />
                        <input
                          type="text"
                          placeholder="Filter history…"
                          value={chatSearchQuery}
                          onChange={(e) => setChatSearchQuery(e.target.value)}
                          className="w-full bg-transparent text-xs text-white placeholder:text-slate-600 outline-none"
                        />
                        {chatSearchQuery && (
                          <button
                            type="button"
                            onClick={() => setChatSearchQuery('')}
                            className="text-slate-400 hover:text-white cursor-pointer"
                          >
                            <X className="size-3" />
                          </button>
                        )}
                      </div>

                      <div className="flex-1 min-h-0 overflow-y-auto p-2.5 space-y-1.5">
                        {filteredChatSessions.length === 0 ? (
                          <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-500">
                            <MessageSquare className="size-7 mb-2 opacity-40" />
                            <p className="text-xs font-medium text-slate-300">
                              {chatSearchQuery ? 'No matching chats' : 'No chat sessions yet'}
                            </p>
                            <p className="text-[11px] text-slate-500 mt-1 max-w-[200px]">
                              {chatSearchQuery ? 'Try clearing your filter' : 'Launch a mission to start a conversation'}
                            </p>
                          </div>
                        ) : (
                          filteredChatSessions.map((session) => {
                            const isCurrent = activeSessionId === session.id;
                            const msgCount = sessionMessageCounts[session.id] || 0;
                            return (
                              <div
                                key={session.id}
                                className={cn(
                                  'group relative rounded-lg border p-2.5 transition-colors cursor-pointer',
                                  isCurrent
                                    ? 'border-[#00df81]/40 bg-[#00df81]/[0.05]'
                                    : 'border-white/[0.06] bg-black/25 hover:border-white/15 hover:bg-white/[0.03]'
                                )}
                                onClick={() => resumeSession(session.id)}
                              >
                                <div className="flex items-center justify-between gap-2 mb-1">
                                  <h4 className="text-xs font-medium text-slate-100 group-hover:text-white truncate flex-1">
                                    {session.title}
                                  </h4>
                                  <span className="flex-none font-mono text-[10px] text-slate-500">
                                    {msgCount} {msgCount === 1 ? 'msg' : 'msgs'}
                                  </span>
                                </div>
                                <div className="flex items-center justify-between text-[11px] text-slate-500">
                                  <span className="flex items-center gap-1.5">
                                    {isCurrent && (
                                      <span className="inline-block size-1.5 rounded-full bg-[#00df81]" />
                                    )}
                                    {formatRelativeTime(session.updatedAt || session.createdAt)}
                                  </span>
                                  <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        resumeSession(session.id);
                                      }}
                                      className="rounded px-1.5 py-0.5 text-[11px] text-[#00df81] hover:bg-[#00df81]/10 transition-colors flex items-center gap-0.5 cursor-pointer"
                                    >
                                      Resume <ArrowUpRight className="size-2.5" />
                                    </button>
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        deleteChatSession(session.id);
                                      }}
                                      title="Delete session"
                                      className="rounded p-1 text-rose-400/70 hover:text-rose-400 hover:bg-rose-500/10 transition-colors cursor-pointer"
                                    >
                                      <Trash2 className="size-3" />
                                    </button>
                                  </div>
                                </div>
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>
                  )}

                  {/* Tab 2: API Keys Content */}
                  {launchRightTab === 'byok' && (
                    <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2.5">
                      <p className="text-[11px] text-white/45 px-0.5">
                        API keys are saved securely on this device. Local Ollama works without an API key.
                      </p>

                      <div className="flex items-center justify-between rounded-lg border border-emerald-400/25 bg-emerald-400/10 px-3 py-2 text-xs">
                        <div className="min-w-0">
                          <div className="font-medium text-emerald-200 flex items-center gap-1.5">
                            <Cpu className="size-3.5 text-[#00df81]" />
                            Ollama (Local · No BYOK)
                          </div>
                          <div className="text-[10px] font-mono text-slate-300 truncate">
                            {ollamaModels.length > 0
                              ? `${ollamaModels.length} local model${ollamaModels.length === 1 ? '' : 's'} ready`
                              : appSettingsState?.ollama?.enabled
                              ? 'Enabled — no local models detected yet'
                              : 'Optional local AI — open Settings -> Local AI'}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() =>
                            window.dispatchEvent(
                              new CustomEvent('prism:open-settings', { detail: { section: 'ollama' } }),
                            )
                          }
                          className="rounded-md bg-white/[0.08] px-2.5 py-1 text-[11px] text-white hover:bg-white/[0.14] cursor-pointer"
                        >
                          Configure
                        </button>
                      </div>

                      <div className="divide-y divide-white/[0.06] rounded-lg border border-white/[0.07] bg-black/25">
                        {BYOK_PROVIDERS.map((prov) => {
                          const maskedKey = storedKeys[prov.id];
                          const hasCustom = Boolean(maskedKey && maskedKey.trim().length > 0);
                          const isDefaultAvailable = prov.id === 'nvidia' || prov.id === 'groq';

                          return (
                            <div
                              key={prov.id}
                              className="flex items-center justify-between px-3 py-2.5 text-xs"
                            >
                              <div className="flex items-center gap-2.5 min-w-0 flex-1">
                                <div className="flex size-6 flex-none items-center justify-center rounded-md border border-white/[0.07] bg-white/[0.03] p-1">
                                  {getProviderIcon(prov.id)}
                                </div>
                                <div className="truncate flex-1">
                                  <div className="flex items-center gap-1.5">
                                    <span className="font-medium text-slate-100 text-xs">{prov.name}</span>
                                    <span className="text-[10px] text-slate-500 font-mono">{prov.models.length}</span>
                                  </div>
                                  <div className="text-[10px] font-mono text-slate-500 truncate">
                                    {hasCustom ? (
                                      <span className="text-[#00df81]">{maskedKey}</span>
                                    ) : isDefaultAvailable ? (
                                      <span>Shared default</span>
                                    ) : (
                                      <span>Not configured</span>
                                    )}
                                  </div>
                                </div>
                              </div>

                              <button
                                type="button"
                                onClick={() => setShowByokModal(true)}
                                className="flex-none rounded-md border border-white/[0.08] bg-white/[0.03] px-2.5 py-1 text-[11px] text-slate-300 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
                              >
                                {hasCustom ? 'Edit' : 'Add'}
                              </button>
                            </div>
                          );
                        })}
                      </div>

                      <button
                        type="button"
                        onClick={() => setShowByokModal(true)}
                        className="w-full flex items-center justify-center gap-1.5 rounded-lg bg-[#00df81] py-2 text-xs font-semibold text-[#06190e] transition-opacity hover:opacity-90 cursor-pointer"
                      >
                        <KeyRound className="size-3.5" />
                        Open Key Manager
                      </button>
                    </div>
                  )}

                  {/* Tab 3: Swarm Config Content */}
                  {launchRightTab === 'config' && (
                    <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-3">
                      <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
                        <label className="flex cursor-pointer items-center justify-between">
                          <div>
                            <span className="block text-xs font-medium text-white/95">Always Require Approval</span>
                            <span className="text-[11px] text-white/45">
                              Unchecked: pauses automatically only on risky/destructive tasks
                            </span>
                          </div>
                          <input
                            type="checkbox"
                            checked={hitl}
                            onChange={(e) => setHitl(e.target.checked)}
                            className="size-4 accent-[#30d158]"
                          />
                        </label>
                      </div>

                      <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
                        <div className="flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <p className="text-xs font-medium text-white/95">Skills</p>
                            <p className="text-[11px] text-white/45">
                              {swarmSkills.length} available ·{' '}
                              {selectedSkills.length > 0
                                ? `${selectedSkills.length} pinned`
                                : 'Auto'}
                            </p>
                          </div>
                          <div className="flex items-center gap-1.5 flex-shrink-0">
                            <button
                              type="button"
                              onClick={() => skillFileInputRef.current?.click()}
                              disabled={uploadingSkill}
                              className="inline-flex items-center gap-1 rounded-lg border border-white/[0.09] bg-white/[0.04] px-2 py-1 text-[11px] font-medium text-white/85 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
                            >
                              <Upload className="size-3 text-[#30d158]" />
                              Add
                            </button>
                            <button
                              type="button"
                              onClick={() => setShowSkillsModal(true)}
                              className="inline-flex items-center gap-1 rounded-lg border border-white/[0.09] bg-white/[0.04] px-2.5 py-1 text-[11px] font-medium text-white/85 transition-colors hover:bg-white/[0.08] cursor-pointer"
                            >
                              Manage
                            </button>
                          </div>
                        </div>
                      </div>

                      <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
                        <div className="mb-2.5 flex items-center justify-between">
                          <span className="text-xs font-medium text-white/95">Integrations</span>
                        </div>
                        <div className="space-y-2.5 divide-y divide-white/[0.06]">
                          <div className="flex items-center justify-between gap-3">
                            <div className="flex min-w-0 flex-1 items-center gap-2.5">
                              <div className="flex size-8 flex-shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                                {renderMcpServerIcon('google_workspace', 'size-4')}
                              </div>
                              <div className="min-w-0 flex-1">
                                <p className="text-xs font-medium text-white/90">Google Workspace</p>
                                <p className={cn('text-[11px] truncate', isGoogleConnected ? 'text-[#30d158]' : 'text-white/45')}>
                                  {gmailEmail ? gmailEmail : isGoogleConnected ? 'Connected' : 'Gmail, Drive, Docs, Sheets & Calendar'}
                                </p>
                              </div>
                            </div>
                            {isGoogleConnected ? (
                              <button
                                type="button"
                                onClick={handleDisconnectGoogle}
                                className="rounded-lg px-2.5 py-1 text-[11px] text-rose-400 hover:bg-rose-500/10 transition-colors cursor-pointer"
                              >
                                Disconnect
                              </button>
                            ) : (
                              <GradientButton
                                type="button"
                                loading={gmailLoading}
                                disabled={gmailLoading}
                                variant="emerald"
                                className="h-7 px-3 text-xs"
                                onClick={async () => {
                                  setGmailLoading(true);
                                  try {
                                    await connectGmail();
                                  } catch (e) {
                                    console.error(e);
                                  } finally {
                                    setGmailLoading(false);
                                  }
                                }}
                              >
                                {gmailLoading ? 'Connecting…' : 'Connect'}
                              </GradientButton>
                            )}
                          </div>

                          <div className="flex items-center justify-between gap-3 pt-2.5">
                            <div className="flex min-w-0 flex-1 items-center gap-2.5">
                              <div className="flex size-8 flex-shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                                {renderMcpServerIcon('github', 'size-4')}
                              </div>
                              <div className="min-w-0 flex-1">
                                <p className="text-xs font-medium text-white/90">GitHub</p>
                                <p className={cn('text-[11px] truncate', isGithubConnected ? 'text-[#30d158]' : 'text-white/45')}>
                                  {githubLogin ? `@${githubLogin}` : isGithubConnected ? 'Connected' : 'Repos, issues & code search'}
                                </p>
                              </div>
                            </div>
                            {isGithubConnected ? (
                              <button
                                type="button"
                                onClick={handleDisconnectGithub}
                                className="rounded-lg px-2.5 py-1 text-[11px] text-rose-400 hover:bg-rose-500/10 transition-colors cursor-pointer"
                              >
                                Disconnect
                              </button>
                            ) : (
                              <GradientButton
                                type="button"
                                loading={githubLoading}
                                disabled={githubLoading}
                                variant="emerald"
                                className="h-7 px-3 text-xs"
                                onClick={async () => {
                                  setGithubLoading(true);
                                  try {
                                    await connectGithub();
                                  } catch (e) {
                                    console.error(e);
                                  } finally {
                                    setGithubLoading(false);
                                  }
                                }}
                              >
                                {githubLoading ? 'Connecting…' : 'Connect'}
                              </GradientButton>
                            )}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </form>
        </motion.div>

        {/* ═══════ RUNS VIEW ═══════ */}
        <motion.div
          aria-hidden={activeView !== 'runs'}
          initial={false}
          animate={{
            opacity: activeView === 'runs' ? 1 : 0,
            y: activeView === 'runs' ? 0 : 8,
            scale: activeView === 'runs' ? 1 : 0.994,
          }}
          transition={{ duration: 0.24, ease: [0.32, 0.72, 0, 1] }}
          className={`absolute inset-0 flex h-full min-h-0 ${
            activeView === 'runs' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
          }`}
          style={{ willChange: 'transform, opacity' }}
        >
              {/* Left: Source list sidebar */}
              <div className="flex w-[280px] xl:w-[320px] flex-shrink-0 flex-col min-h-0 border-r border-white/[0.08] bg-white/[0.015]">
                {/* Clean sidebar summary + segmented switcher */}
                <div className="flex flex-col gap-2.5 border-b border-white/[0.08] px-3 py-3 flex-shrink-0">
                  <div className="flex items-center justify-between px-1">
                    <span className="text-xs font-semibold text-white/90">History</span>
                    <span className="text-[11px] text-white/45 tabular-nums">
                      {agents.length} total
                      {activeAgents > 0 ? ` · ${activeAgents} active` : completedAgents > 0 ? ` · ${completedAgents} done` : ''}
                    </span>
                  </div>

                  <div className="flex rounded-lg bg-white/[0.05] p-0.5">
                    <button
                      type="button"
                      onClick={() => setRunsSubTab('agents')}
                      className={cn(
                        'flex flex-1 items-center justify-center gap-1.5 rounded-[7px] py-1 text-[11.5px] font-medium transition-all cursor-pointer',
                        runsSubTab === 'agents'
                          ? 'bg-white/[0.12] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                          : 'text-white/50 hover:text-white/80',
                      )}
                    >
                      Runs
                      <span className="tabular-nums text-[10.5px] text-white/45">{agents.length}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setRunsSubTab('chat')}
                      className={cn(
                        'flex flex-1 items-center justify-center gap-1.5 rounded-[7px] py-1 text-[11.5px] font-medium transition-all cursor-pointer',
                        runsSubTab === 'chat'
                          ? 'bg-white/[0.12] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                          : 'text-white/50 hover:text-white/80',
                      )}
                    >
                      Chat
                      <span className="tabular-nums text-[10.5px] text-white/45">{currentSessionMessages?.length || 0}</span>
                    </button>
                  </div>
                </div>

                {/* SubTab Content */}
                <div className={`min-h-0 flex-1 space-y-1 overflow-y-auto p-2 ${runsSubTab === 'agents' ? 'block' : 'hidden'}`}>
                  {agents.length === 0 && (
                    <div className="py-10 text-center text-xs text-white/40">
                      No runs yet
                    </div>
                  )}
                  <AnimatePresence mode="popLayout">
                    {agents.map((agent) => (
                      <motion.div
                        key={agent.id}
                        layout
                        initial={{ opacity: 0, y: 6 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, scale: 0.97 }}
                        transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                      >
                        <AgentCard
                          agent={agent}
                          isSelected={selectedId === agent.id}
                          onSelect={() => setSelectedId(agent.id)}
                          onRefresh={refresh}
                        />
                      </motion.div>
                    ))}
                  </AnimatePresence>
                </div>

                <div className={`flex min-h-0 flex-1 flex-col ${runsSubTab === 'chat' ? 'flex' : 'hidden'}`}>
                  <div className="px-3 py-2 text-xs font-medium text-white/90 flex items-center justify-between border-b border-white/[0.08]">
                    <span className="truncate">{currentSession?.title ?? 'New chat'}</span>
                    <span className="text-[11px] tabular-nums text-white/40">{currentSessionMessages?.length ?? 0}</span>
                  </div>
                  <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-2.5">
                    {!currentSessionMessages?.length && (
                      <p className="py-8 text-center text-xs text-white/40">
                        No messages yet
                      </p>
                    )}
                    {currentSessionMessages?.map((message) => {
                      const linkedAgent = message.agentId
                        ? agents.find((a) => a.id === message.agentId)
                        : undefined;
                      const canResumeMsg =
                        message.role === 'assistant' &&
                        linkedAgent &&
                        (linkedAgent.status === 'failed' ||
                          linkedAgent.status === 'cancelled' ||
                          linkedAgent.resumable) &&
                        !['initialising', 'planning', 'running'].includes(linkedAgent.status);

                      return (
                        <div
                          key={message.id}
                          className="rounded-lg px-3 py-2 text-xs"
                          style={{
                            border: `1px solid ${message.role === 'user' ? 'rgba(0,223,129,0.18)' : 'var(--prism-border-card)'}`,
                            background: message.role === 'user' ? 'rgba(0,223,129,0.04)' : 'var(--prism-card)',
                          }}
                        >
                          <div className="mb-1 flex items-center justify-between gap-2">
                            <span className="font-semibold" style={{ color: message.role === 'user' ? 'var(--prism-primary)' : '#fff' }}>
                              {message.role === 'user' ? 'You' : 'Swarm'}
                            </span>
                            <div className="flex items-center gap-2">
                              {message.agentId && (
                                <button
                                  type="button"
                                  onClick={() => setSelectedId(message.agentId!)}
                                  className="text-[10px] font-mono text-white/40 hover:text-white/80"
                                  title="Inspect this run"
                                >
                                  Inspect
                                </button>
                              )}
                              <span style={{ fontFamily: "'JetBrains Mono', monospace", fontSize: '10px', color: 'var(--prism-muted)' }}>
                                {message.status === 'pending' ? 'running' : formatChatTime(message.createdAt)}
                              </span>
                            </div>
                          </div>
                          <p className="whitespace-pre-wrap leading-relaxed" style={{ color: 'rgba(255,255,255,0.72)' }}>
                            {message.content}
                          </p>
                          {message.role === 'assistant' && linkedAgent && (
                            <SwarmExecutionPlan agent={linkedAgent} compact className="mt-2" />
                          )}
                          {message.role === 'assistant' && message.status !== 'pending' && (linkedAgent || message.agentId) && (
                            <div className="mt-2 pt-2 border-t border-white/5 space-y-2">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="text-[10px] text-white/40">Rate for ORPO</span>
                                <div className="flex items-center gap-1.5">
                                  <button
                                    type="button"
                                    disabled={submittingFeedback}
                                    onClick={() => {
                                      if (linkedAgent) {
                                        void handleRateAgentRun(linkedAgent, 'good', '', message.content);
                                      }
                                    }}
                                    className={cn(
                                      'inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[10.5px] font-medium transition-colors cursor-pointer',
                                      linkedAgent && orpoFeedbackByRun[linkedAgent.id] === 'good'
                                        ? 'border-[#30d158]/45 bg-[#30d158]/15 text-[#30d158]'
                                        : 'border-white/[0.1] bg-white/[0.04] text-white/70 hover:bg-white/[0.09] hover:text-white',
                                    )}
                                    title="Helpful response (teaches ORPO)"
                                  >
                                    <ThumbsUp className="size-3" />
                                    Good
                                  </button>
                                  <button
                                    type="button"
                                    disabled={submittingFeedback}
                                    onClick={() => {
                                      const key = String(message.id);
                                      setChatFlagId((cur) => (cur === key ? null : key));
                                      setChatFlagNote('');
                                    }}
                                    className={cn(
                                      'inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[10.5px] font-medium transition-colors cursor-pointer',
                                      (linkedAgent && orpoFeedbackByRun[linkedAgent.id] === 'bad') ||
                                        chatFlagId === String(message.id)
                                        ? 'border-[#ff453a]/45 bg-[#ff453a]/15 text-[#ff6961]'
                                        : 'border-white/[0.1] bg-white/[0.04] text-white/70 hover:bg-white/[0.09] hover:text-white',
                                    )}
                                    title="Needs work (saves mistake rule to ORPO)"
                                  >
                                    <ThumbsDown className="size-3" />
                                    Fix
                                  </button>
                                </div>
                              </div>
                              {chatFlagId === String(message.id) && linkedAgent && (
                                <form
                                  onSubmit={(e) => {
                                    e.preventDefault();
                                    void handleRateAgentRun(linkedAgent, 'bad', chatFlagNote, message.content);
                                  }}
                                  className="flex items-center gap-1.5 rounded-md border border-[#ff453a]/25 bg-[#ff453a]/[0.06] p-1.5"
                                >
                                  <input
                                    type="text"
                                    value={chatFlagNote}
                                    onChange={(e) => setChatFlagNote(e.target.value)}
                                    placeholder="What went wrong? (optional)"
                                    className="min-w-0 flex-1 bg-transparent px-1.5 text-[11px] text-white placeholder:text-white/40 focus:outline-none"
                                  />
                                  <button
                                    type="submit"
                                    disabled={submittingFeedback}
                                    className="rounded bg-[#ff453a] px-2 py-0.5 text-[10.5px] font-medium text-white hover:opacity-90 cursor-pointer"
                                  >
                                    Save
                                  </button>
                                </form>
                              )}
                            </div>
                          )}
                          {canResumeMsg && linkedAgent && (
                            <div className="mt-2 pt-2 flex items-center gap-2 border-t border-white/5">
                              <button
                                type="button"
                                onClick={() => handleResumeRun(linkedAgent)}
                                disabled={resumingId === linkedAgent.id}
                                className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-mono font-semibold transition-colors disabled:opacity-50"
                                style={{
                                  background: 'rgba(0,223,129,0.14)',
                                  color: '#00df81',
                                  border: '1px solid rgba(0,223,129,0.35)',
                                }}
                              >
                                <RotateCcw className="size-3" />
                                {resumingId === linkedAgent.id ? 'Resuming...' : 'Resume from Checkpoint'}
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {/* Swarm Interactive Chat Input Bar */}
                  <div className="p-2.5 border-t border-white/[0.08] flex-shrink-0">
                    <AIPrompt
                      compact
                      models={availablePromptModels}
                      selectedModel={model}
                      onModelChange={handleModelChange}
                      onOpenByok={() => setShowByokModal(true)}
                      placeholder="Message…"
                      loading={launching || Boolean(replyingId)}
                      onSubmit={(promptVal, selectedModelId, modelProvider) => {
                        const targetModel = selectedModelId || model;
                        const targetProvider = (modelProvider as ModelProvider) || getProviderForModel(targetModel);
                        handleModelChange(targetModel, targetProvider);
                        const linkedSessionAgentId = [...(currentSessionMessages ?? [])]
                          .reverse()
                          .find((m) => m.agentId)?.agentId;
                        const activeReplyTarget =
                          selectedAgent ??
                          (linkedSessionAgentId
                            ? agents.find((a) => a.id === linkedSessionAgentId)
                            : undefined);
                        if (activeReplyTarget) {
                          void handleReplyRun(activeReplyTarget, promptVal, []);
                          return;
                        }
                        handleLaunch(undefined, promptVal, targetModel, targetProvider);
                      }}
                    />
                  </div>
                </div>
              </div>

              {/* Right: Inspector */}
              <div className="flex min-h-0 min-w-0 flex-1 flex-col">
                {!selectedAgent ? (
                  inspectorTab === 'workspace' ? (
                    <CodeWorkspace
                      objective={objective}
                      onObjectiveChange={setObjective}
                      onRunMission={() => {
                        launchedFromWorkspaceRef.current = true;
                        handleLaunch(undefined);
                      }}
                      onClose={() => setInspectorTab('dag')}
                      onOpenSettings={() => setActiveView('settings')}
                      githubConfigured={isGithubConnected || mcpTokens.some((token) => /github/i.test(token.key) && token.configured)}
                      workspaceFiles={workspaceFiles}
                      workspaceSyncKey={workspaceSyncKey}
                    />
                  ) : (
                    <div className="grid min-h-0 flex-1 place-items-center p-8">
                      <div className="max-w-xs text-center">
                        <div className="mx-auto mb-4 grid size-12 place-items-center rounded-2xl border border-white/[0.08] bg-white/[0.03]">
                          <ListTree className="size-5 text-white/45" />
                        </div>
                        <h3 className="text-sm font-semibold text-white/90">Select a run</h3>
                        <p className="mt-1 text-xs text-white/45">
                          Choose a run from the sidebar.
                        </p>
                      </div>
                    </div>
                  )
                ) : (
                  <>
                    {/* Inspector header */}
                    <div className="flex flex-shrink-0 flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] px-5 py-3.5">
                      <div className="min-w-0 flex-1">
                        <h3 className="truncate text-[15px] font-semibold tracking-[-0.015em] text-white" title={selectedAgent.objective}>
                          {selectedAgent.objective}
                        </h3>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-white/50 tabular-nums">
                          <span
                            className="inline-flex items-center gap-1.5 font-medium"
                            style={{ color: STATUS_COLORS[selectedAgent.status] }}
                          >
                            <span
                              className="size-1.5 rounded-full"
                              style={{ backgroundColor: STATUS_COLORS[selectedAgent.status] }}
                            />
                            {STATUS_LABELS[selectedAgent.status]}
                          </span>
                          <span className="text-white/25">·</span>
                          <span>{selectedAgent.max_agents} worker{selectedAgent.max_agents > 1 ? 's' : ''}</span>
                          {selectedAgent.human_in_loop && (
                            <>
                              <span className="text-white/25">·</span>
                              <span className="text-amber-300/90">Approval gate</span>
                            </>
                          )}
                          {selectedAgentModelLabel && (
                            <>
                              <span className="text-white/25">·</span>
                              <span className="truncate">{selectedAgentModelLabel}</span>
                            </>
                          )}
                          {typeof selectedAgent.reward_score === 'number' && (
                            <>
                              <span className="text-white/25">·</span>
                              <span
                                className="tabular-nums font-medium"
                                style={{
                                  color:
                                    selectedAgent.reward_score >= 0.7
                                      ? '#30d158'
                                      : selectedAgent.reward_score >= 0.45
                                        ? 'rgba(255,255,255,0.65)'
                                        : '#ff453a',
                                }}
                                title="Run quality score"
                              >
                                Score {selectedAgent.reward_score.toFixed(2)}
                              </span>
                            </>
                          )}
                        </div>
                      </div>

                      <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
                        {(() => {
                          const steps = resolveAgentPlanSteps(selectedAgent);
                          if (steps.length === 0) return null;
                          const doneCount = steps.filter((s) => s.status === 'done').length;
                          const hasInProgress = steps.some((s) => s.status === 'in_progress');
                          return (
                            <button
                              type="button"
                              onClick={() => setPlanDrawerOpen((v) => !v)}
                              className={cn(
                                'inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors cursor-pointer active:scale-[0.97]',
                                planDrawerOpen
                                  ? 'border-white/[0.16] bg-white/[0.1] text-white'
                                  : 'border-white/[0.08] bg-white/[0.04] text-white/75 hover:bg-white/[0.08] hover:text-white',
                              )}
                              title="Toggle execution plan checklist"
                            >
                              <ListTree className="size-3.5 text-white/70" />
                              <span>Plan</span>
                              <span className="tabular-nums text-[11px] text-white/50">
                                {doneCount}/{steps.length}
                              </span>
                              {hasInProgress && (
                                <span className="size-1.5 rounded-full bg-white/80 animate-pulse" />
                              )}
                            </button>
                          );
                        })()}
                        {!isTerminal(selectedAgent.status) && (
                          <button
                            type="button"
                            onClick={() => handleStopRun(selectedAgent)}
                            disabled={stoppingId === selectedAgent.id}
                            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[#ff453a]/35 bg-[#ff453a]/15 px-3 text-xs font-semibold text-[#ff6961] transition-all hover:bg-[#ff453a]/25 active:scale-[0.97] disabled:opacity-50 cursor-pointer"
                            title="Stop running agents"
                          >
                            <Square className="size-3 fill-current" />
                            {stoppingId === selectedAgent.id ? 'Stopping…' : 'Stop'}
                          </button>
                        )}
                        {selectedAgent.status === 'awaiting_approval' && (
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => approveAgent(selectedAgent.id, false).then(refresh)}
                              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.05] px-3 text-xs font-medium text-white/85 transition-all hover:bg-white/[0.1] active:scale-[0.97] cursor-pointer"
                            >
                              <X className="size-3.5" />
                              Reject
                            </button>
                            <button
                              type="button"
                              onClick={() => approveAgent(selectedAgent.id, true).then(refresh)}
                              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#30d158] px-3 text-xs font-semibold text-black transition-all hover:opacity-90 active:scale-[0.97] cursor-pointer"
                            >
                              <Check className="size-3.5" />
                              Approve
                            </button>
                          </div>
                        )}
                        {(selectedAgent.status === 'failed' ||
                          selectedAgent.status === 'cancelled' ||
                          (selectedAgent.resumable &&
                            !['initialising', 'planning', 'running', 'awaiting_approval'].includes(selectedAgent.status))) && (
                          <button
                            type="button"
                            onClick={() => handleResumeRun(selectedAgent)}
                            disabled={resumingId === selectedAgent.id}
                            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#30d158] px-3 text-xs font-semibold text-black transition-all hover:opacity-90 active:scale-[0.97] disabled:opacity-50 cursor-pointer"
                            title="Resume from last saved checkpoint"
                          >
                            <RotateCcw className="size-3.5" />
                            {resumingId === selectedAgent.id ? 'Resuming…' : 'Resume'}
                          </button>
                        )}

                        {/* Inspector segmented control */}
                        <div className="flex max-w-full items-center overflow-x-auto rounded-xl border border-white/[0.08] bg-white/[0.04] p-0.5">
                          {([
                            { id: 'dag' as InspectorTab, label: 'Pipeline', icon: GitBranch },
                            {
                              id: 'documents' as InspectorTab,
                              label: 'Documents',
                              icon: FileText,
                              dot: Boolean(documentState?.enabled || documentState?.active || (documentState?.artifacts?.length ?? 0) > 0),
                            },
                            {
                              id: 'browser' as InspectorTab,
                              label: 'Browser',
                              icon: Globe,
                              dot: Boolean(browserState?.browser_used || browserState?.active),
                            },
                            {
                              id: 'workspace' as InspectorTab,
                              label: 'Workspace',
                              icon: Code2,
                              dot: Boolean(workspaceFiles?.length || selectedAgent.semantic_plan?.tab_mode === 'code_workspace'),
                            },
                            { id: 'logs' as InspectorTab, label: 'Logs', icon: TerminalSquare },
                            {
                              id: 'checkpoints' as InspectorTab,
                              label: `Checkpoints${checkpoints.length ? ` (${checkpoints.length})` : ''}`,
                              icon: History,
                            },
                            { id: 'output' as InspectorTab, label: 'Output', icon: Sparkles, dot: !!selectedAgent.result },
                          ]).map((tab) => {
                            const TabIcon = tab.icon;
                            const isActive = inspectorTab === tab.id;
                            return (
                              <button
                                key={tab.id}
                                type="button"
                                onClick={() => setInspectorTab(tab.id)}
                                className={cn(
                                  'relative inline-flex h-7 flex-shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[9px] px-2.5 text-xs font-medium transition-colors cursor-pointer active:scale-[0.97]',
                                  isActive ? 'text-white' : 'text-white/50 hover:text-white/85',
                                )}
                              >
                                {isActive && (
                                  <motion.div
                                    layoutId="inspector-tab-pill"
                                    className="absolute inset-0 rounded-[9px] bg-white/[0.13] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                                    transition={{ type: 'spring', bounce: 0, duration: 0.34 }}
                                  />
                                )}
                                <span className="relative z-10 flex items-center gap-1.5">
                                  <TabIcon className="size-3.5" />
                                  {tab.label}
                                  {tab.dot && (
                                    <span className="size-1.5 rounded-full bg-[#30d158]" />
                                  )}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </div>

                    {planDrawerOpen && (
                      <div className="flex-shrink-0 border-b border-white/[0.08] bg-white/[0.015] px-5 py-3">
                        <SwarmExecutionPlan agent={selectedAgent} />
                      </div>
                    )}

                    {/* Inspector content (smooth cross-fade while keeping views mounted) */}
                    <div className="relative min-h-0 flex-1 overflow-hidden">
                      {/* Pipeline / DAG */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'dag'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'dag' ? 1 : 0,
                          y: inspectorTab === 'dag' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 grid h-full min-h-0 grid-rows-[minmax(250px,48%)_1fr] ${
                          inspectorTab === 'dag' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <div className="flex min-h-0 flex-col overflow-hidden border-b border-white/[0.08] p-4">
                          <div className="mb-2.5 flex flex-shrink-0 items-center justify-between">
                            <span className="text-xs font-semibold text-white/85">Pipeline</span>
                            <button
                              type="button"
                              onClick={() => setInspectorTab('browser')}
                              className="inline-flex items-center gap-1.5 rounded-lg bg-white/[0.06] px-2.5 py-1 text-[11px] font-medium text-white/80 transition-colors hover:bg-white/[0.1] hover:text-white cursor-pointer"
                            >
                              <Globe className="size-3 text-[#30d158]" />
                              Open Browser ({selectedAgent.max_agents})
                            </button>
                          </div>
                          <div className="min-h-0 flex-1 overflow-hidden">
                            <SwarmDagGraph agent={selectedAgent} logLines={logLines} />
                          </div>
                        </div>
                        <div className="min-h-0 overflow-y-auto p-4 font-mono text-xs">
                          <AgentDecisionTelemetryCard agent={selectedAgent} />
                          <SwarmExecutionPlan agent={selectedAgent} className="mb-4 font-sans" />
                          <div className="mb-3 flex items-center justify-between border-b border-white/[0.07] pb-2 font-sans">
                            <span className="text-xs font-medium text-white/50">Logs</span>
                            <span className="text-xs capitalize text-white/70">{selectedAgent.status.replace('_', ' ')}</span>
                          </div>
                          <TransferProgress status={transferStatus} onCancel={() => cancelAgentOperation(selectedAgent.id).catch((err) => toast.error(String(err)))} />
                          {logLines.length === 0 && <p className="font-sans text-xs text-white/35">No logs yet</p>}
                          {logLines.map((line, i) => {
                            const isError = line.includes('❌') || line.includes('⚠️') || line.includes('failed');
                            const isSuccess = line.includes('✅') || line.includes('🎉') || line.includes('completed');
                            const isWarning = line.includes('⏸️') || line.includes('checkpoint');
                            return (
                              <div
                                key={i}
                                className="border-b border-white/[0.04] py-1 leading-relaxed"
                                style={{
                                  color: isError ? '#ff6961' : isSuccess ? '#30d158' : isWarning ? '#ffd60a' : 'rgba(255,255,255,0.72)',
                                }}
                              >
                                {line}
                              </div>
                            );
                          })}
                          {!isTerminal(selectedAgent.status) && (
                            <div className="mt-4 flex items-center gap-3 border-t border-white/[0.07] pt-4 font-sans">
                              <GridLoader color="#30d158" pattern="plus-hollow" size="sm" gap={3} rounded speed="fast" />
                              <span className="text-xs text-white/60">Running…</span>
                            </div>
                          )}
                          <div ref={dagLogsEndRef} />
                        </div>
                      </motion.div>

                      {/* Documents Workspace Tab (PDF & Excel Preview, Generation Steps, Research Sources, Output) */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'documents'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'documents' ? 1 : 0,
                          y: inspectorTab === 'documents' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 h-full min-h-0 ${
                          inspectorTab === 'documents' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <DocumentWorkspace
                          agent={selectedAgent}
                          documentState={documentState}
                          onStateUpdated={setDocumentState}
                          feedbackRating={orpoFeedbackByRun[selectedAgent.id]}
                          submittingFeedback={submittingFeedback}
                          onRateFeedback={(rating, note) =>
                            handleRateAgentRun(selectedAgent, rating, note ?? '')
                          }
                        />
                      </motion.div>

                      {/* Live Multi-Agent Browser Window Tab */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'browser'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'browser' ? 1 : 0,
                          y: inspectorTab === 'browser' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 h-full min-h-0 ${
                          inspectorTab === 'browser' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <SwarmBrowserWindow agent={selectedAgent} browserState={browserState} />
                      </motion.div>

                      {/* Code Workspace Tab (right next to Browser) */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'workspace'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'workspace' ? 1 : 0,
                          y: inspectorTab === 'workspace' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 h-full min-h-0 ${
                          inspectorTab === 'workspace' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <CodeWorkspace
                          objective={objective || selectedAgent.objective}
                          onObjectiveChange={setObjective}
                          onRunMission={() => {
                            launchedFromWorkspaceRef.current = true;
                            handleLaunch(undefined, objective || selectedAgent.objective);
                          }}
                          onOpenSettings={() => setActiveView('settings')}
                          githubConfigured={isGithubConnected || mcpTokens.some((token) => /github/i.test(token.key) && token.configured)}
                          workspaceFiles={workspaceState?.enabled && workspaceState.files.length > 0 ? null : workspaceFiles}
                          workspaceSyncKey={workspaceSyncKey}
                          liveWorkspace={workspaceState}
                          isLiveRun={!isTerminal(selectedAgent.status)}
                          onSaveFile={(filePath, content) => {
                            saveAgentWorkspaceFile(selectedAgent.id, filePath, content)
                              .then((res) => setWorkspaceState(res.workspace))
                              .catch(() => {});
                          }}
                          onReply={(msg, atts) => handleReplyRun(selectedAgent, msg, atts)}
                          replyBusy={replyingId === selectedAgent.id}
                          onStopRun={() => handleStopRun(selectedAgent)}
                          stopBusy={stoppingId === selectedAgent.id}
                        />
                      </motion.div>

                      {/* Logs Tab */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'logs'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'logs' ? 1 : 0,
                          y: inspectorTab === 'logs' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 h-full overflow-y-auto p-5 font-mono text-xs ${
                          inspectorTab === 'logs' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <div className="sticky top-0 z-10 mb-4 flex items-center justify-between border-b border-white/[0.08] bg-[#12141a]/90 pb-3 font-sans backdrop-blur-md">
                          <span className="text-xs font-medium text-white/60">Execution Logs</span>
                          <span className="text-xs capitalize text-white/75">{selectedAgent.status.replace('_', ' ')}</span>
                        </div>
                        <SwarmExecutionPlan agent={selectedAgent} className="mb-4 font-sans" />
                        <TransferProgress status={transferStatus} onCancel={() => cancelAgentOperation(selectedAgent.id).catch((err) => toast.error(String(err)))} />
                        {logLines.length === 0 && <p className="font-sans text-xs text-white/35">No logs yet</p>}
                        {logLines.map((line, i) => {
                          const isError = line.includes('❌') || line.includes('⚠️') || line.includes('failed');
                          const isSuccess = line.includes('✅') || line.includes('🎉') || line.includes('completed');
                          const isWarning = line.includes('⏸️') || line.includes('checkpoint');
                          return (
                            <div
                              key={i}
                              className="border-b border-white/[0.04] py-1.5 leading-relaxed"
                              style={{
                                color: isError ? '#ff6961' : isSuccess ? '#30d158' : isWarning ? '#ffd60a' : 'rgba(255,255,255,0.8)',
                              }}
                            >
                              {line}
                            </div>
                          );
                        })}
                        {!isTerminal(selectedAgent.status) && (
                          <div className="mt-5 flex items-center gap-3 border-t border-white/[0.08] pt-5 font-sans">
                            <GridLoader color="#30d158" pattern="plus-hollow" size="sm" gap={3} rounded speed="fast" />
                            <span className="text-xs text-white/60">Streaming…</span>
                          </div>
                        )}
                        <div ref={logsEndRef} />
                      </motion.div>

                      {/* Output Tab */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'output'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'output' ? 1 : 0,
                          y: inspectorTab === 'output' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 flex h-full min-h-0 flex-col ${
                          inspectorTab === 'output' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <div className="min-h-0 flex-1 overflow-y-auto p-6">
                        <div className="mx-auto max-w-3xl">
                          <div className="mb-5 flex items-center justify-between gap-3 border-b border-white/[0.08] pb-4">
                            <h3 className="text-sm font-semibold text-white">Output</h3>
                            {selectedAgent.result && (() => {
                              const extracted = extractWorkspaceFilesFromMarkdown(selectedAgent.result);
                              return (
                                <div className="flex items-center gap-2">
                                  {(extracted.length > 0 || workspaceState?.enabled) && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        if (extracted.length > 0 && !workspaceState?.files?.length) {
                                          setWorkspaceFiles(extracted);
                                          setWorkspaceSyncKey((k) => k + 1);
                                        }
                                        setInspectorTab('workspace');
                                      }}
                                      className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#30d158] px-3 text-xs font-semibold text-black transition-opacity hover:opacity-90 active:scale-[0.97] cursor-pointer"
                                    >
                                      <Code2 className="size-3.5" />
                                      Open in Workspace{workspaceState?.files?.length ? ` (${workspaceState.files.length})` : extracted.length > 0 ? ` (${extracted.length})` : ''}
                                    </button>
                                  )}
                                  <button
                                    type="button"
                                    disabled={submittingFeedback}
                                    onClick={() => void handleRateAgentRun(selectedAgent, 'good')}
                                    className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-all active:scale-[0.97] cursor-pointer ${
                                      orpoFeedbackByRun[selectedAgent.id] === 'good'
                                        ? 'border-[#30d158]/40 bg-[#30d158]/15 text-[#30d158]'
                                        : 'border-white/[0.1] bg-white/[0.05] text-white/75 hover:bg-white/[0.1] hover:text-white'
                                    }`}
                                    title="Mark output helpful (feeds ORPO)"
                                  >
                                    <ThumbsUp className="size-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    disabled={submittingFeedback}
                                    onClick={() => {
                                      setFlaggingRunId((cur) => (cur === selectedAgent.id ? null : selectedAgent.id));
                                      setFlagNote('');
                                    }}
                                    className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-all active:scale-[0.97] cursor-pointer ${
                                      orpoFeedbackByRun[selectedAgent.id] === 'bad' || flaggingRunId === selectedAgent.id
                                        ? 'border-[#ff453a]/40 bg-[#ff453a]/15 text-[#ff6961]'
                                        : 'border-white/[0.1] bg-white/[0.05] text-white/75 hover:bg-white/[0.1] hover:text-white'
                                    }`}
                                    title="Flag issue so future similar prompts avoid this path"
                                  >
                                    <ThumbsDown className="size-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      navigator.clipboard.writeText(selectedAgent.result ?? '');
                                      toast.success('Copied');
                                    }}
                                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.05] px-3 text-xs font-medium text-white/80 transition-all hover:bg-white/[0.1] hover:text-white active:scale-[0.97] cursor-pointer"
                                  >
                                    <Clipboard className="size-3.5" />
                                    Copy
                                  </button>
                                </div>
                              );
                            })()}
                          </div>
                          {flaggingRunId === selectedAgent.id && (
                            <form
                              onSubmit={(e) => {
                                e.preventDefault();
                                void handleRateAgentRun(selectedAgent, 'bad', flagNote);
                              }}
                              className="mb-4 flex items-center gap-2 rounded-xl border border-[#ff453a]/25 bg-[#ff453a]/[0.06] p-2.5"
                            >
                              <input
                                type="text"
                                value={flagNote}
                                onChange={(e) => setFlagNote(e.target.value)}
                                placeholder="What went wrong? (optional)"
                                className="min-w-0 flex-1 bg-transparent px-2 text-xs text-white placeholder:text-white/40 focus:outline-none"
                              />
                              <button
                                type="submit"
                                disabled={submittingFeedback}
                                className="inline-flex h-7 items-center rounded-lg bg-[#ff453a] px-3 text-xs font-medium text-white transition-opacity hover:opacity-90 active:scale-[0.97] cursor-pointer"
                              >
                                Save issue
                              </button>
                            </form>
                          )}
                          {selectedAgent.media_actions && selectedAgent.media_actions.length > 0 && (
                            <div className="mb-4 space-y-2 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
                              <div className="text-xs font-medium text-slate-300">Media Playback</div>
                              <div className="space-y-1.5">
                                {selectedAgent.media_actions.map((m, idx) => (
                                  <div
                                    key={m.action_id || `${idx}-${m.title}`}
                                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-black/30 px-3 py-2 text-xs"
                                  >
                                    <div className="flex items-center gap-2 min-w-0">
                                      <Music2 className="size-3.5 shrink-0 text-[#00df81]" />
                                      <span className="truncate font-medium text-white">
                                        {m.title || 'Media'}
                                      </span>
                                      <span className="text-[11px] text-slate-400">
                                        {m.mode === 'external_browser' ? 'System Browser' : 'In-App Player'}
                                      </span>
                                    </div>
                                    <div className="flex items-center gap-1.5">
                                      {m.stream_url && (
                                        <button
                                          type="button"
                                          onClick={() => void processMediaActionEvent({ ...m, action: 'play' })}
                                          className="inline-flex h-7 items-center gap-1 rounded-md bg-[#00df81] px-2.5 text-[11px] font-semibold text-[#05180d] hover:bg-[#19e891] cursor-pointer"
                                        >
                                          <Play className="size-3 fill-current" />
                                          Play in PrismSpace
                                        </button>
                                      )}
                                      {(m.external_url || m.url) && (
                                        <button
                                          type="button"
                                          onClick={() => void openMediaUrl(m.external_url || m.url || '')}
                                          className="inline-flex h-7 items-center gap-1 rounded-md bg-white/[0.08] px-2.5 text-[11px] font-medium text-slate-200 hover:bg-white/[0.14] cursor-pointer"
                                        >
                                          <ExternalLink className="size-3" />
                                          Open in Browser
                                        </button>
                                      )}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            </div>
                          )}
                          {selectedAgent.result ? (
                            selectedAgent.status === 'failed' || /^Error:/i.test(selectedAgent.result.trim()) ? (
                              (() => {
                                const raw = selectedAgent.result.trim();
                                const codeMatch = raw.match(/Error code:\s*(\d+)/i);
                                const msgMatch = raw.match(/['"]message['"]\s*:\s*['"]([^'"]+)['"]/i);
                                const cleanMessage = (msgMatch ? msgMatch[1] : raw.replace(/^Error:\s*/i, ''))
                                  .replace(/`/g, '');
                                return (
                                  <div className="rounded-2xl border border-[#ff453a]/25 bg-[#ff453a]/[0.06] p-5">
                                    <div className="flex items-start gap-3">
                                      <AlertCircle className="mt-0.5 size-4 flex-shrink-0 text-[#ff453a]" />
                                      <div className="min-w-0 flex-1 space-y-1">
                                        <p className="text-xs font-semibold text-[#ff6961]">
                                          {codeMatch ? `Request failed (${codeMatch[1]})` : 'Run failed'}
                                        </p>
                                        <p className="text-[13px] leading-relaxed text-white/75 break-words">
                                          {cleanMessage}
                                        </p>
                                      </div>
                                    </div>
                                  </div>
                                );
                              })()
                            ) : (
                              <article className="rounded-2xl border border-white/[0.08] bg-white/[0.02] p-6 text-sm leading-relaxed text-white/85">
                                <MarkdownRenderer content={selectedAgent.result ?? ''} />
                              </article>
                            )
                          ) : (
                            <div className="rounded-2xl border border-white/[0.08] bg-white/[0.02] p-12 text-center">
                              <Sparkles className="mx-auto mb-3 size-6 text-white/35" />
                              <p className="text-sm font-medium text-white/75">
                                Generating output…
                              </p>
                            </div>
                          )}
                          {selectedAgent.result && isTerminal(selectedAgent.status) && (
                            <div className="mt-4 rounded-xl border border-white/[0.08] bg-white/[0.025] p-4 space-y-3">
                              <div className="flex flex-wrap items-center justify-between gap-3">
                                <div>
                                  <p className="text-xs font-semibold text-white">
                                    Rate this result for ORPO learning
                                  </p>
                                  <p className="text-[11px] text-white/50">
                                    Thumbs up reinforces what worked; thumbs down saves mistakes so future agents improve.
                                  </p>
                                </div>
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    disabled={submittingFeedback}
                                    onClick={() => void handleRateAgentRun(selectedAgent, 'good')}
                                    className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-all active:scale-[0.97] cursor-pointer ${
                                      orpoFeedbackByRun[selectedAgent.id] === 'good'
                                        ? 'border-[#30d158]/40 bg-[#30d158]/15 text-[#30d158]'
                                        : 'border-white/[0.1] bg-white/[0.05] text-white/80 hover:bg-white/[0.1] hover:text-white'
                                    }`}
                                  >
                                    <ThumbsUp className="size-3.5" />
                                    Helpful
                                  </button>
                                  <button
                                    type="button"
                                    disabled={submittingFeedback}
                                    onClick={() => {
                                      setFlaggingRunId((cur) => (cur === selectedAgent.id ? null : selectedAgent.id));
                                      setFlagNote('');
                                    }}
                                    className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-all active:scale-[0.97] cursor-pointer ${
                                      orpoFeedbackByRun[selectedAgent.id] === 'bad' || flaggingRunId === selectedAgent.id
                                        ? 'border-[#ff453a]/40 bg-[#ff453a]/15 text-[#ff6961]'
                                        : 'border-white/[0.1] bg-white/[0.05] text-white/80 hover:bg-white/[0.1] hover:text-white'
                                    }`}
                                  >
                                    <ThumbsDown className="size-3.5" />
                                    Needs Work
                                  </button>
                                </div>
                              </div>
                              {flaggingRunId === selectedAgent.id && (
                                <form
                                  onSubmit={(e) => {
                                    e.preventDefault();
                                    void handleRateAgentRun(selectedAgent, 'bad', flagNote);
                                  }}
                                  className="flex items-center gap-2 rounded-lg border border-[#ff453a]/25 bg-[#ff453a]/[0.06] p-2"
                                >
                                  <input
                                    type="text"
                                    value={flagNote}
                                    onChange={(e) => setFlagNote(e.target.value)}
                                    placeholder="What went wrong or should be improved? (optional)"
                                    className="min-w-0 flex-1 bg-transparent px-2 text-xs text-white placeholder:text-white/40 focus:outline-none"
                                  />
                                  <button
                                    type="submit"
                                    disabled={submittingFeedback}
                                    className="inline-flex h-7 items-center rounded-md bg-[#ff453a] px-3 text-xs font-medium text-white transition-opacity hover:opacity-90 cursor-pointer"
                                  >
                                    Save to ORPO
                                  </button>
                                </form>
                              )}
                            </div>
                          )}
                        </div>
                        </div>
                        <SwarmReplyBar
                          onSend={(msg, atts) => handleReplyRun(selectedAgent, msg, atts)}
                          busy={replyingId === selectedAgent.id}
                          disabled={false}
                          onStop={() => handleStopRun(selectedAgent)}
                          stopping={stoppingId === selectedAgent.id}
                          placeholder={
                            !isTerminal(selectedAgent.status)
                              ? 'Send follow-up instructions to agents (updates this run in place)…'
                              : 'Reply to agents with changes or follow up (attach images or files)…'
                          }
                        />
                      </motion.div>

                      {/* Checkpoints Tab */}
                      <motion.div
                        aria-hidden={inspectorTab !== 'checkpoints'}
                        initial={false}
                        animate={{
                          opacity: inspectorTab === 'checkpoints' ? 1 : 0,
                          y: inspectorTab === 'checkpoints' ? 0 : 6,
                        }}
                        transition={{ duration: 0.2, ease: [0.32, 0.72, 0, 1] }}
                        className={`absolute inset-0 h-full overflow-y-auto p-6 ${
                          inspectorTab === 'checkpoints' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
                        }`}
                        style={{ willChange: 'transform, opacity' }}
                      >
                        <div className="mx-auto max-w-3xl space-y-4">
                          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] pb-4">
                            <div>
                              <h3 className="text-sm font-semibold text-white">Checkpoints</h3>
                              <p className="mt-0.5 text-xs text-white/45">
                                Resume or branch from a saved step.
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleResumeRun(selectedAgent)}
                              disabled={
                                resumingId === selectedAgent.id ||
                                ['initialising', 'planning', 'running'].includes(selectedAgent.status)
                              }
                              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#30d158]/15 px-3 text-xs font-medium text-[#30d158] transition-colors hover:bg-[#30d158]/25 disabled:opacity-40 cursor-pointer"
                            >
                              <RotateCcw className="size-3.5" />
                              Resume Latest
                            </button>
                          </div>

                          {loadingCheckpoints ? (
                            <p className="text-xs text-white/45">Loading checkpoints…</p>
                          ) : checkpoints.length === 0 ? (
                            <div className="rounded-2xl border border-white/[0.08] bg-white/[0.02] p-8 text-center text-xs text-white/45">
                              No checkpoints yet.
                            </div>
                          ) : (
                            <div className="space-y-2">
                              {checkpoints.map((cp) => (
                                <div
                                  key={cp.checkpoint_id}
                                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-white/[0.025] px-4 py-3"
                                >
                                  <div className="min-w-0 space-y-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="rounded-md bg-[#30d158]/15 px-2 py-0.5 text-[11px] font-medium text-[#30d158] tabular-nums">
                                        Step {cp.step}
                                      </span>
                                      <span className="text-xs font-medium text-white">
                                        {cp.last_node}
                                      </span>
                                      {cp.next?.length > 0 && (
                                        <span className="text-[11px] text-white/45">
                                          → {cp.next.join(', ')}
                                        </span>
                                      )}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-white/40">
                                      {cp.has_plan && <span>Plan</span>}
                                      {cp.has_out_a && <span>· {getAgentPersona('Agent-A').name}</span>}
                                      {cp.has_out_b && <span>· {getAgentPersona('Agent-B').name}</span>}
                                      {cp.has_out_c && <span>· {getAgentPersona('Agent-C').name}</span>}
                                      {cp.has_out_d && <span>· {getAgentPersona('Agent-D').name}</span>}
                                      {cp.has_final && <span>· Final</span>}
                                    </div>
                                  </div>
                                  <button
                                    type="button"
                                    onClick={() => handleResumeRun(selectedAgent, cp.checkpoint_id)}
                                    disabled={
                                      resumingId === selectedAgent.id ||
                                      ['initialising', 'planning', 'running'].includes(selectedAgent.status)
                                    }
                                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.05] px-3 text-xs font-medium text-white transition-colors hover:bg-white/[0.1] disabled:opacity-40 cursor-pointer"
                                  >
                                    <RotateCcw className="size-3" />
                                    Replay
                                  </button>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      </motion.div>
                    </div>
                  </>
                )}
              </div>
        </motion.div>

        {/* ═══════ IMPROVEMENTS VIEW: TRACE -> EVAL -> REPLAY -> GATE ═══════ */}
        <motion.div
          aria-hidden={activeView !== 'improvements'}
          initial={false}
          animate={{
            opacity: activeView === 'improvements' ? 1 : 0,
            y: activeView === 'improvements' ? 0 : 8,
            scale: activeView === 'improvements' ? 1 : 0.994,
          }}
          transition={{ duration: 0.24, ease: [0.32, 0.72, 0, 1] }}
          className={`absolute inset-0 flex h-full min-h-0 flex-col overflow-hidden ${
            activeView === 'improvements' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
          }`}
          style={{ willChange: 'transform, opacity' }}
        >
          {activeView === 'improvements' && (
            <OrpoPanelErrorBoundary>
              <OrpoLoopPanel
                initialRunId={selectedId}
                backendOnline={backendOnline}
                feedbackByRun={orpoFeedbackByRun}
                onFeedbackRecorded={(runId, rating) =>
                  setOrpoFeedbackByRun((prev) => ({ ...prev, [runId]: rating }))
                }
              />
            </OrpoPanelErrorBoundary>
          )}
        </motion.div>

        {/* ═══════ SETTINGS VIEW: EXTENSIVE MCP HUB ═══════ */}
        <motion.div
          aria-hidden={activeView !== 'settings'}
          initial={false}
          animate={{
            opacity: activeView === 'settings' ? 1 : 0,
            y: activeView === 'settings' ? 0 : 8,
            scale: activeView === 'settings' ? 1 : 0.994,
          }}
          transition={{ duration: 0.24, ease: [0.32, 0.72, 0, 1] }}
          className={`absolute inset-0 flex h-full min-h-0 flex-col gap-3.5 overflow-y-auto p-4 ${
            activeView === 'settings' ? 'pointer-events-auto z-10' : 'pointer-events-none z-0'
          }`}
          style={{ willChange: 'transform, opacity' }}
        >
          {/* Top Row: Primary 5 MCP Servers */}
          <div className="flex-shrink-0">
            <div className="mb-2.5 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white/95">MCP Servers</h3>
            </div>

            {/* 5 Server Cards Grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-2.5">
              {FEATURED_MCP_SERVERS.map((server) => {
                const isSelected = selectedMcpServer === server.id;
                const configured = isServerConfigured(server);
                return (
                  <div
                    key={server.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => handleMcpServerChange(server.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        handleMcpServerChange(server.id);
                      }
                    }}
                    className={cn(
                      'group relative flex flex-col justify-between rounded-xl border p-3 cursor-pointer transition-all select-none active:scale-[0.985]',
                      isSelected
                        ? 'border-white/[0.18] bg-white/[0.08] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                        : 'border-white/[0.07] bg-white/[0.025] hover:border-white/[0.14] hover:bg-white/[0.04]'
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2.5 min-w-0">
                        <div className="flex size-8 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04] flex-shrink-0">
                          {renderMcpServerIcon(server.id, 'size-4')}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="text-xs font-semibold text-white/95 truncate">
                            {server.displayName}
                          </div>
                          <div className="text-[11px] text-white/45 truncate">
                            {server.subtitle}
                          </div>
                        </div>
                      </div>
                      <span
                        className={cn(
                          'size-2 rounded-full mt-1 flex-shrink-0',
                          configured ? 'bg-[#30d158]' : 'bg-amber-400/80'
                        )}
                        title={configured ? 'Connected' : 'Setup required'}
                      />
                    </div>

                    <div className="mt-2.5 flex items-center justify-between text-[11px] text-white/40 tabular-nums">
                      <span>{server.tools.length} tools</span>
                      {!configured && <span className="text-amber-300/80">Setup</span>}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Bottom Grid: 2-Column Split (Vault & Chat on Left, Selected Server Config on Right) */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5 flex-1 min-h-0">
            {/* Left Column: Configured Tokens & Chat Sessions (7 cols) */}
            <div className="lg:col-span-7 flex flex-col gap-2.5 min-h-0">
              <div
                className="flex-1 flex flex-col min-h-0 rounded-xl p-3.5"
                style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
              >
                <div className="mb-2.5 flex items-center justify-between gap-3 flex-shrink-0">
                  <div>
                    <h3 className="text-sm font-semibold text-white flex items-center gap-1.5">
                      <span>Active MCP Tokens</span>
                      <span className="rounded-full bg-white/10 px-1.5 py-0.2 text-[10px] font-mono text-white/70">
                        {visibleMcpTokens.length}
                      </span>
                    </h3>
                    <p className="mt-0.5 text-[11px]" style={{ color: 'var(--prism-muted)' }}>
                      Persisted locally in {mcpEnvFile ?? 'backend/hive/tools/.env'}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    {visibleMcpTokens.length > 0 && (
                      <button
                        type="button"
                        onClick={() => {
                          setPendingRemoveKey('__CLEAR_ALL__');
                          setShowRemoveConfirm(true);
                        }}
                        className="inline-flex h-7 items-center rounded-lg px-2 text-[11px] text-red-400 hover:bg-red-500/10 transition-colors"
                      >
                        Clear All
                      </button>
                    )}
                    <motion.button
                      type="button"
                      onClick={refreshMcpServers}
                      className="inline-flex h-7 items-center gap-1.5 rounded-lg px-2 text-[11px]"
                      style={{
                        border: '1px solid var(--prism-border-card)',
                        background: 'var(--prism-board)',
                        color: 'var(--prism-muted)',
                      }}
                      whileHover={{ borderColor: 'rgba(0,223,129,0.3)', color: '#fff' }}
                      whileTap={{ scale: 0.95 }}
                    >
                      <RefreshCw className="size-3" />
                      Refresh
                    </motion.button>
                  </div>
                </div>

                {/* Token List with Brand Logos */}
                <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
                  {visibleMcpTokens.length === 0 && (
                    <div
                      className="rounded-xl p-6 text-xs text-center flex flex-col items-center justify-center gap-2"
                      style={{
                        border: '1px dashed var(--prism-border-card)',
                        background: 'var(--prism-board)',
                        color: 'var(--prism-muted)',
                      }}
                    >
                      <KeyRound className="size-6 text-white/20" />
                      <p className="font-medium text-white/70">No tokens configured</p>
                      <p className="text-[11px] text-white/40 max-w-xs">
                        Select a provider above to add credentials.
                      </p>
                    </div>
                  )}
                  {visibleMcpTokens.map((token) => {
                    const active = token.key === mcpEnvKey;
                    const tokenServer =
                      getMcpServerForEnvKey(token.key) ??
                      (token.used_by[0] ? getMcpServerMeta(token.used_by[0]) : null);

                    return (
                      <div
                        key={token.key}
                        role="button"
                        tabIndex={0}
                        onClick={() => handleSelectMcpToken(token)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            handleSelectMcpToken(token);
                          }
                        }}
                        className={cn(
                          'rounded-xl border px-3 py-2.5 cursor-pointer transition-colors',
                          active
                            ? 'border-white/[0.18] bg-white/[0.08]'
                            : 'border-white/[0.07] bg-white/[0.02] hover:border-white/[0.12] hover:bg-white/[0.04]'
                        )}
                      >
                        <div className="flex items-center justify-between gap-2.5">
                          <div className="flex items-center gap-2.5 min-w-0 flex-1">
                            <div
                              className="flex size-7 items-center justify-center rounded-lg flex-shrink-0"
                              style={{
                                background: 'rgba(255, 255, 255, 0.06)',
                                border: '1px solid rgba(255, 255, 255, 0.08)',
                              }}
                            >
                              {tokenServer ? (
                                renderMcpServerIcon(tokenServer.id, 'size-4')
                              ) : (
                                <KeyRound className="size-3.5 text-white/50" />
                              )}
                            </div>
                            <div className="min-w-0 flex-1 truncate">
                              <div className="flex items-center gap-1.5 truncate">
                                <span
                                  className="truncate text-xs font-semibold"
                                  style={{
                                    fontFamily: "'JetBrains Mono', monospace",
                                    color: 'rgba(255,255,255,0.92)',
                                  }}
                                >
                                  {token.key}
                                </span>
                                {tokenServer && (
                                  <span className="text-[9px] font-mono px-1 rounded bg-white/10 text-white/50 flex-shrink-0">
                                    {tokenServer.displayName}
                                  </span>
                                )}
                              </div>
                              <div className="text-[10px] font-mono text-white/40 truncate">
                                {token.masked || '••••••••••••'}
                              </div>
                            </div>
                          </div>

                          <div className="flex items-center gap-2 flex-shrink-0">
                            {(() => {
                              const upperKey = token.key.toUpperCase();
                              const coveredByGoogleOauth =
                                isGoogleConnected &&
                                ['GMAIL_CLIENT_SECRET', 'GOOGLE_CLIENT_ID', 'GOOGLE_DRIVE_CREDENTIALS'].includes(
                                  upperKey,
                                );
                              const coveredByGithubOauth =
                                isGithubConnected &&
                                ['GITHUB_PERSONAL_ACCESS_TOKEN', 'GITHUB_TOKEN'].includes(upperKey);
                              const coveredByOauth = coveredByGoogleOauth || coveredByGithubOauth;
                              const isDefaultWorkspace = upperKey === 'ALLOWED_DIRECTORIES' && !token.configured;
                              const isReady = token.configured || coveredByOauth || isDefaultWorkspace;
                              return (
                                <span
                                  className="rounded-full px-2 py-0.5 text-[10px]"
                                  style={{
                                    fontFamily: "'JetBrains Mono', monospace",
                                    background: isReady ? 'rgba(0,223,129,0.1)' : 'rgba(251,191,36,0.1)',
                                    color: isReady ? 'var(--prism-primary)' : '#fbbf24',
                                  }}
                                >
                                  {token.configured
                                    ? 'configured'
                                    : coveredByOauth
                                      ? 'oauth'
                                      : isDefaultWorkspace
                                        ? 'default'
                                        : 'missing'}
                                </span>
                              );
                            })()}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setPendingRemoveKey(token.key);
                                setShowRemoveConfirm(true);
                              }}
                              className="text-white/30 hover:text-red-400 p-1 text-xs transition-colors"
                              title="Delete token"
                            >
                              ✕
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Run Memory (Learned Issues & Quality Stats) */}
              <div
                className="flex-shrink-0 rounded-xl p-3.5"
                style={{ border: '1px solid var(--prism-border-card)', background: 'var(--prism-card)' }}
              >
                <div className="mb-2.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="size-4 text-[#30d158]" />
                    <h3 className="text-sm font-semibold text-white">Run Memory</h3>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setActiveView('improvements')}
                      className="inline-flex h-7 items-center gap-1 rounded-lg border border-emerald-400/25 bg-emerald-500/10 px-2 text-[11px] font-medium text-emerald-200 transition-colors hover:bg-emerald-500/20 cursor-pointer"
                    >
                      <Sparkles className="size-3" />
                      Open Loop
                    </button>
                    <button
                      type="button"
                      onClick={() => void refreshRunMemory()}
                      disabled={loadingMemory}
                      className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.08] bg-white/[0.04] px-2 text-[11px] font-medium text-white/65 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
                    >
                      <RefreshCw className={cn('size-3', loadingMemory && 'animate-spin')} />
                      Refresh
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] px-2.5 py-2">
                    <div className="text-[10px] text-white/45">Issues learned</div>
                    <div className="mt-0.5 text-sm font-semibold text-white tabular-nums">
                      {memoryStatus?.stats?.mistakes ?? 0}
                    </div>
                  </div>
                  <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] px-2.5 py-2">
                    <div className="text-[10px] text-white/45">Comparisons</div>
                    <div className="mt-0.5 text-sm font-semibold text-white tabular-nums">
                      {memoryStatus?.stats?.preference_pairs ?? 0}
                    </div>
                  </div>
                  <div className="rounded-lg border border-white/[0.07] bg-white/[0.025] px-2.5 py-2">
                    <div className="text-[10px] text-white/45">Avg score</div>
                    <div className="mt-0.5 text-sm font-semibold text-white tabular-nums">
                      {typeof memoryStatus?.stats?.avg_reward === 'number'
                        ? memoryStatus.stats.avg_reward.toFixed(2)
                        : '—'}
                    </div>
                  </div>
                </div>

                {learnedIssues.length > 0 ? (
                  <div className="mt-2.5 space-y-1.5">
                    {learnedIssues.slice(0, 3).map((item) => (
                      <div
                        key={item.id}
                        className="flex items-start justify-between gap-2 rounded-lg border border-white/[0.06] bg-white/[0.02] px-2.5 py-2"
                      >
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-[11px] font-medium text-white/85">
                            {item.prompt}
                          </p>
                          <p className="truncate text-[10px] text-white/45">
                            {item.error_summary}
                          </p>
                        </div>
                        <span className="flex-shrink-0 text-[10px] text-white/40 tabular-nums">
                          {item.hits}x
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="mt-2.5 text-[11px] text-white/40">
                    No issues recorded yet. Failed runs and flagged outputs appear here so future prompts avoid repeating them.
                  </p>
                )}
              </div>
            </div>

            {/* Right Column: Configure MCP Server Form (5 cols) */}
            <div className="lg:col-span-5 flex flex-col justify-between rounded-xl border border-white/[0.08] bg-white/[0.02] p-3.5 min-h-0">
              <div>
                {/* Server Header with Brand Logo */}
                <div className="mb-3 flex items-start justify-between gap-2 border-b border-white/[0.07] pb-3">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div className="flex size-9 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.04] flex-shrink-0">
                      {renderMcpServerIcon(currentServerMeta.id, 'size-5')}
                    </div>
                    <div className="min-w-0">
                      <h4 className="text-sm font-semibold text-white">
                        {currentServerMeta.displayName}
                      </h4>
                      <p className="text-[11px] text-white/45 truncate">
                        {currentServerMeta.subtitle}
                      </p>
                    </div>
                  </div>

                  {currentServerMeta.docsUrl && (
                    <a
                      href={currentServerMeta.docsUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[10px] text-white/40 hover:text-emerald-400 hover:bg-white/5 transition-colors flex-shrink-0"
                      title="Open setup documentation"
                    >
                      Docs <ExternalLink className="size-3" />
                    </a>
                  )}
                </div>

                <form onSubmit={handleSaveMcpToken} className="space-y-3">
                  {/* Target Server Selector with Brand Icons */}
                  <div className="relative">
                    <label style={labelStyle}>Target MCP Server</label>
                    <button
                      type="button"
                      onClick={() => setShowServerPicker(!showServerPicker)}
                      className="flex w-full items-center justify-between rounded-xl px-3 py-2 text-left transition-all"
                      style={{
                        border: '1px solid var(--prism-border-card)',
                        background: 'var(--prism-board)',
                      }}
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <div className="flex size-6 items-center justify-center rounded-md" style={{ background: 'rgba(255,255,255,0.06)' }}>
                          {renderMcpServerIcon(currentServerMeta.id, 'size-3.5')}
                        </div>
                        <div className="truncate">
                          <span className="text-xs font-semibold text-white">
                            {currentServerMeta.displayName}
                          </span>
                          <span className="ml-2 text-[10px] font-mono text-white/40">
                            ({currentServerMeta.transport})
                          </span>
                        </div>
                      </div>
                      <ChevronDown className={`size-4 text-white/40 transition-transform ${showServerPicker ? 'rotate-180' : ''}`} />
                    </button>

                    {/* Server Picker Dropdown */}
                    {showServerPicker && (
                      <div
                        className="absolute left-0 right-0 top-full z-40 mt-1 max-h-64 overflow-y-auto rounded-xl p-1 shadow-2xl backdrop-blur-xl"
                        style={{
                          border: '1px solid var(--prism-border-card)',
                          background: '#0d1117',
                        }}
                      >
                        <div className="px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-white/40">
                          Available Integrations
                        </div>
                        {ALL_MCP_SERVERS.map((server) => {
                          const configured = isServerConfigured(server);
                          const active = selectedMcpServer === server.id;
                          return (
                            <button
                              key={server.id}
                              type="button"
                              onClick={() => {
                                handleMcpServerChange(server.id);
                                setShowServerPicker(false);
                              }}
                              className={`flex w-full items-center justify-between gap-2.5 rounded-lg px-2.5 py-1.5 text-left transition-colors ${
                                active
                                  ? 'bg-emerald-500/15 text-white'
                                  : 'hover:bg-white/5 text-white/80'
                              }`}
                            >
                              <div className="flex items-center gap-2.5 min-w-0">
                                <div className="flex size-6 items-center justify-center rounded-md" style={{ background: 'rgba(255,255,255,0.06)' }}>
                                  {renderMcpServerIcon(server.id, 'size-3.5')}
                                </div>
                                <div className="min-w-0">
                                  <div className="text-xs font-semibold text-white truncate">
                                    {server.displayName}
                                  </div>
                                  <div className="text-[10px] text-white/40 truncate">
                                    {server.subtitle}
                                  </div>
                                </div>
                              </div>
                              {!configured && (
                                <span className="font-mono text-[10px] text-white/45">
                                  Setup
                                </span>
                              )}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Shared Google Workspace 1-Click OAuth (Gmail, Drive, Docs, Sheets, Calendar) */}
                  {(selectedMcpServer === 'gmail' || selectedMcpServer === 'google_drive') && (
                    <div
                      className={cn(
                        'rounded-xl border p-3 text-xs',
                        isGoogleConnected
                          ? 'border-[#00df81]/30 bg-[#00df81]/[0.05]'
                          : 'border-white/[0.1] bg-white/[0.03]'
                      )}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1.5">
                        <span className="font-semibold text-slate-100 flex items-center gap-1.5">
                          {renderMcpServerIcon(selectedMcpServer, 'size-4')}
                          Google Workspace OAuth
                        </span>
                        {isGoogleConnected && (
                          <span className="text-[11px] font-mono text-[#00df81]">
                            Connected
                          </span>
                        )}
                      </div>
                      <p className="text-[11px] text-slate-400 mb-2.5 leading-relaxed">
                        {isGoogleConnected
                          ? `Signed in${gmailEmail ? ` as ${gmailEmail}` : ''} for Gmail, Drive, Docs, Sheets & Calendar.`
                          : 'Sign in once for Gmail, Drive, Docs, Sheets & Calendar.'}
                      </p>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={handleConnectGmail}
                          disabled={connectingGmail}
                          className={cn(
                            'inline-flex flex-1 items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50',
                            isGoogleConnected
                              ? 'border border-white/[0.12] bg-white/[0.05] text-slate-100 hover:bg-white/[0.1]'
                              : 'bg-[#00df81] text-[#06190e] hover:opacity-90'
                          )}
                        >
                          {connectingGmail ? (
                            <RefreshCw className="size-3.5 animate-spin" />
                          ) : (
                            renderMcpServerIcon(selectedMcpServer, 'size-3.5')
                          )}
                          <span>{isGoogleConnected ? 'Reconnect' : 'Connect Google Account'}</span>
                        </button>
                        {isGoogleConnected && (
                          <button
                            type="button"
                            onClick={handleDisconnectGoogle}
                            className="rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-400 transition-colors hover:bg-rose-500/20 cursor-pointer"
                          >
                            Disconnect
                          </button>
                        )}
                      </div>

                      <button
                        type="button"
                        onClick={() => setShowManualGoogleOverride((prev) => !prev)}
                        className="mt-2.5 text-[11px] text-slate-500 hover:text-slate-300 transition-colors cursor-pointer"
                      >
                        {showManualGoogleOverride ? 'Hide manual key override' : 'Use manual key override (optional)'}
                      </button>
                    </div>
                  )}

                  {/* GitHub 1-Click OAuth */}
                  {selectedMcpServer === 'github' && (
                    <div
                      className={cn(
                        'rounded-xl border p-3 text-xs',
                        isGithubConnected
                          ? 'border-[#00df81]/30 bg-[#00df81]/[0.05]'
                          : 'border-white/[0.1] bg-white/[0.03]'
                      )}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1.5">
                        <span className="font-semibold text-slate-100 flex items-center gap-1.5">
                          {renderMcpServerIcon('github', 'size-4')}
                          GitHub OAuth
                        </span>
                        {isGithubConnected && (
                          <span className="text-[11px] font-mono text-[#00df81]">
                            Connected
                          </span>
                        )}
                      </div>
                      <p className="text-[11px] text-slate-400 mb-2.5 leading-relaxed">
                        {isGithubConnected
                          ? `Signed in${githubLogin ? ` as @${githubLogin}` : ''}.`
                          : 'Sign in with GitHub without creating a personal token.'}
                      </p>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={handleConnectGithub}
                          disabled={connectingGithub}
                          className={cn(
                            'inline-flex flex-1 items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50',
                            isGithubConnected
                              ? 'border border-white/[0.12] bg-white/[0.05] text-slate-100 hover:bg-white/[0.1]'
                              : 'bg-[#00df81] text-[#06190e] hover:opacity-90'
                          )}
                        >
                          {connectingGithub ? (
                            <RefreshCw className="size-3.5 animate-spin" />
                          ) : (
                            renderMcpServerIcon('github', 'size-3.5')
                          )}
                          <span>{isGithubConnected ? 'Reconnect' : 'Connect GitHub Account'}</span>
                        </button>
                        {isGithubConnected && (
                          <button
                            type="button"
                            onClick={handleDisconnectGithub}
                            className="rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-400 transition-colors hover:bg-rose-500/20 cursor-pointer"
                          >
                            Disconnect
                          </button>
                        )}
                      </div>

                      <button
                        type="button"
                        onClick={() => setShowManualGithubOverride((prev) => !prev)}
                        className="mt-2.5 text-[11px] text-slate-500 hover:text-slate-300 transition-colors cursor-pointer"
                      >
                        {showManualGithubOverride ? 'Hide manual token override' : 'Use manual token override (optional)'}
                      </button>
                    </div>
                  )}

                  {/* Manual Secret Token / Allowed Directories (hidden by default for OAuth servers) */}
                  {(
                    (selectedMcpServer !== 'gmail' && selectedMcpServer !== 'google_drive' && selectedMcpServer !== 'github') ||
                    ((selectedMcpServer === 'gmail' || selectedMcpServer === 'google_drive') && showManualGoogleOverride) ||
                    (selectedMcpServer === 'github' && showManualGithubOverride)
                  ) && (
                    <div>
                      <div className="flex items-center justify-between mb-1">
                        <label style={{ ...labelStyle, marginBottom: 0 }}>
                          {selectedMcpServer === 'filesystem' ? 'Allowed Directories' : 'Secret API Token / Credential'}
                        </label>
                        {selectedMcpServer !== 'filesystem' && (
                          <button
                            type="button"
                            onClick={() => setShowPassword(!showPassword)}
                            className="flex items-center gap-1 text-[10px] text-white/40 hover:text-white transition-colors"
                          >
                            {showPassword ? <EyeOff className="size-3" /> : <Eye className="size-3" />}
                            <span>{showPassword ? 'Hide' : 'Reveal'}</span>
                          </button>
                        )}
                      </div>

                      {selectedMcpServer === 'filesystem' ? (
                        <div className="space-y-2">
                          <button
                            type="button"
                            onClick={handlePickAllowedDir}
                            disabled={pickingFolder}
                            className="inline-flex h-[42px] w-full items-center justify-center gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/12 px-4 text-xs font-semibold text-emerald-300 transition-colors hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                          >
                            <FolderOpen className="size-4" />
                            {pickingFolder ? 'Waiting for Folder Selection...' : 'Open Folder to Allow'}
                          </button>

                          {allowedDirs.length > 0 && (
                            <div className="flex flex-wrap gap-1.5">
                              {allowedDirs.map((dir) => (
                                <span
                                  key={dir}
                                  className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] font-mono text-white/85"
                                >
                                  <span className="truncate">{dir}</span>
                                  <button
                                    type="button"
                                    onClick={() => handleRemoveAllowedDir(dir)}
                                    aria-label={`Remove ${dir}`}
                                    className="text-white/40 hover:text-red-400 transition-colors cursor-pointer"
                                  >
                                    <X className="size-3" />
                                  </button>
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      ) : (
                        <input
                          type={showPassword ? 'text' : 'password'}
                          value={mcpToken}
                          onChange={(e) => setMcpToken(e.target.value)}
                          placeholder={
                            currentServerMeta.envKeys[0]?.placeholder ||
                            'Paste secret credentials or API token...'
                          }
                          style={inputStyle}
                        />
                      )}
                    </div>
                  )}

                  {/* Filesystem Special */}
                  {selectedMcpServer === 'filesystem' && (
                    <div className="rounded-xl border border-white/[0.08] bg-white/[0.025] p-3 text-[11.5px] leading-relaxed text-white/65">
                      Repository files are accessible by default. Add paths above to restrict access.
                    </div>
                  )}

                  {/* Collapsible Tool Capabilities */}
                  <div className="border-t border-white/[0.07] pt-2.5">
                    <button
                      type="button"
                      onClick={() => setShowToolsDrawer(!showToolsDrawer)}
                      className="flex w-full items-center justify-between text-xs text-white/60 hover:text-white transition-colors cursor-pointer"
                    >
                      <span className="flex items-center gap-1.5 font-medium">
                        <Layers className="size-3.5 text-[#30d158]" />
                        Tools ({currentServerMeta.tools.length})
                      </span>
                      <span className="text-[11px] text-white/40">
                        {showToolsDrawer ? 'Hide' : 'Show'}
                      </span>
                    </button>

                    {showToolsDrawer && (
                      <div className="mt-2 space-y-1.5 max-h-40 overflow-y-auto pr-1">
                        {currentServerMeta.tools.map((t) => (
                          <div
                            key={t.name}
                            className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-2.5 text-[11px]"
                          >
                            <div className="font-mono font-medium text-[#30d158] truncate">
                              {t.name}
                            </div>
                            <div className="text-white/55 mt-0.5 truncate">{t.description}</div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {mcpMessage && (
                    <p
                      className="rounded-lg p-2 text-xs"
                      style={{
                        fontFamily: "'JetBrains Mono', monospace",
                        border: '1px solid rgba(0,223,129,0.2)',
                        background: 'rgba(0,223,129,0.06)',
                        color: 'var(--prism-primary)',
                      }}
                    >
                      {mcpMessage}
                    </p>
                  )}

                  {(
                    (selectedMcpServer !== 'gmail' && selectedMcpServer !== 'google_drive' && selectedMcpServer !== 'github') ||
                    ((selectedMcpServer === 'gmail' || selectedMcpServer === 'google_drive') && showManualGoogleOverride) ||
                    (selectedMcpServer === 'github' && showManualGithubOverride)
                  ) && (
                    <GradientButton
                      type="submit"
                      loading={savingMcpToken}
                      disabled={
                        savingMcpToken ||
                        (selectedMcpServer === 'filesystem'
                          ? allowedDirs.length === 0
                          : !mcpEnvKey.trim() || !mcpToken.trim())
                      }
                      variant="emerald"
                      className="h-10 w-full text-xs font-bold mt-1"
                      icon={<KeyRound className="size-3.5" />}
                    >
                      {savingMcpToken
                        ? 'Saving Credentials...'
                        : `Save ${currentServerMeta.displayName} Credentials`}
                    </GradientButton>
                  )}
                </form>
              </div>
            </div>
          </div>
        </motion.div>
      </div>

      {/* ── Remove Confirm Dialog ──────────────────────────────────────── */}
      {showRemoveConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4" style={{ background: 'rgba(0,0,0,0.65)' }}>
          <div
            className="w-full max-w-sm rounded-xl p-4"
            style={{
              border: '1px solid var(--prism-border-card)',
              background: 'var(--prism-board)',
            }}
          >
            <h3 className="text-sm font-semibold text-white">Confirm removal</h3>
            <p className="mt-2 text-xs leading-relaxed" style={{ color: 'var(--prism-muted)' }}>
              {pendingRemoveKey === '__CLEAR_ALL__'
                ? 'This will remove all saved MCP tokens from the tools .env. This action cannot be undone.'
                : `Remove token ${pendingRemoveKey}? This will delete it from ${mcpEnvFile ?? 'tools .env'}.`}
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setShowRemoveConfirm(false);
                  setPendingRemoveKey(null);
                }}
                className="h-9 rounded-lg px-3 text-xs font-semibold transition-colors"
                style={{
                  border: '1px solid var(--prism-border-card)',
                  background: 'var(--prism-card)',
                  color: 'var(--prism-muted)',
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  if (!pendingRemoveKey) return;
                  setShowRemoveConfirm(false);
                  const key = pendingRemoveKey;
                  setPendingRemoveKey(null);
                  try {
                    if (key === '__CLEAR_ALL__') {
                      for (const t of mcpTokens) {
                        try {
                          await removeMcpToken({ env_key: t.key });
                        } catch {
                          // Continue removing the rest of the configured tokens.
                        }
                      }
                      toast.success('All tokens removed');
                    } else {
                      await removeMcpToken({ env_key: key });
                      toast.success(`${key} removed`);
                    }
                    await refreshMcpServers();
                  } catch (err) {
                    toast.error(err instanceof Error ? err.message : 'Remove failed');
                  }
                }}
                className="h-9 rounded-lg px-3 text-xs font-semibold transition-colors"
                style={{ background: 'rgba(248,113,113,0.12)', color: '#fca5a5' }}
              >
                Remove
              </button>
            </div>
          </div>
        </div>
      )}
      {/* ── Delete Chat Confirm Dialog ───────────────────────────────── */}
      {pendingDeleteChatId && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: 'rgba(0,0,0,0.65)', backdropFilter: 'blur(8px)' }}
          onClick={() => setPendingDeleteChatId(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Confirm chat deletion"
            className="w-full max-w-sm rounded-xl p-4"
            style={{
              border: '1px solid var(--prism-border-card)',
              background: 'var(--prism-board)',
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-sm font-semibold text-white">Delete chat session?</h3>
            <p className="mt-2 text-xs leading-relaxed" style={{ color: 'var(--prism-muted)' }}>
              This will permanently remove this chat and all its messages. This action cannot be undone.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setPendingDeleteChatId(null)}
                className="h-9 rounded-lg px-3 text-xs font-semibold transition-colors cursor-pointer"
                style={{
                  border: '1px solid var(--prism-border-card)',
                  background: 'var(--prism-card)',
                  color: 'var(--prism-muted)',
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={confirmDeleteChatSession}
                className="h-9 rounded-lg px-3 text-xs font-semibold transition-colors cursor-pointer"
                style={{ background: 'rgba(248,113,113,0.16)', color: '#fca5a5', border: '1px solid rgba(248,113,113,0.3)' }}
              >
                Delete Chat
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Hidden File Input for Custom SKILL.md Upload ── */}
      <input
        ref={skillFileInputRef}
        type="file"
        accept=".md,.markdown,.txt"
        multiple
        className="hidden"
        onChange={(e) => handleSkillFileUpload(e.target.files)}
      />

      {/* ── Agent Skills Manager Dialog ── */}
      {showSkillsModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: 'rgba(0,0,0,0.68)', backdropFilter: 'blur(8px)' }}
          onClick={() => setShowSkillsModal(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Agent Skills"
            className="flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-white/[0.1] bg-[#0b1018] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-start justify-between gap-3 border-b border-white/[0.07] px-5 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <BookOpen className="size-4 text-[#00df81]" />
                  <h3 className="text-sm font-semibold text-white">Agent Skills</h3>
                  <span className="rounded-full bg-white/[0.06] px-2 py-0.5 font-mono text-[10px] text-slate-300">
                    {swarmSkills.length} loaded
                  </span>
                </div>
                <p className="mt-1 text-xs text-white/50">
                  Matched skills load automatically; workers read full instructions on demand.
                </p>
              </div>
              <div className="flex items-center gap-2 flex-shrink-0">
                <button
                  type="button"
                  onClick={() => skillFileInputRef.current?.click()}
                  disabled={uploadingSkill}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#00df81] px-3 text-xs font-semibold text-[#06190e] transition-opacity hover:opacity-90 disabled:opacity-50 cursor-pointer"
                >
                  <Upload className="size-3.5" />
                  {uploadingSkill ? 'Uploading…' : 'Add SKILL.md'}
                </button>
                <button
                  type="button"
                  onClick={() => setShowSkillsModal(false)}
                  className="rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white cursor-pointer"
                  aria-label="Close skills dialog"
                >
                  <X className="size-4" />
                </button>
              </div>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-5">
              <div className="flex items-center justify-between rounded-xl border border-white/[0.08] bg-white/[0.025] px-3.5 py-2.5">
                <div className="min-w-0">
                  <p className="text-xs font-medium text-white/95">
                    {selectedSkills.length === 0
                      ? 'Auto-match'
                      : `${selectedSkills.length} pinned`}
                  </p>
                  <p className="text-[11px] text-white/45">
                    Select skills to pin them to the next run.
                  </p>
                </div>
                <div className="flex items-center gap-2 flex-shrink-0">
                  {selectedSkills.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setSelectedSkills([])}
                      className="rounded-md px-2.5 py-1 text-[11px] font-medium text-slate-300 hover:bg-white/[0.07] hover:text-white transition-colors cursor-pointer"
                    >
                      Reset to Auto
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={refreshSkills}
                    disabled={skillsLoading}
                    className="rounded-md p-1.5 text-slate-400 hover:bg-white/[0.07] hover:text-white transition-colors cursor-pointer"
                    title="Refresh skills"
                  >
                    <RefreshCw className={cn('size-3.5', skillsLoading && 'animate-spin')} />
                  </button>
                </div>
              </div>

              {(['custom', 'builtin'] as const).map((group) => {
                const items = swarmSkills.filter((s) => s.source === group);
                if (group === 'custom' && items.length === 0) {
                  return (
                    <div key={group} className="space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                          Custom Skills
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => skillFileInputRef.current?.click()}
                        className="flex w-full items-center justify-center gap-2 rounded-xl border border-dashed border-white/[0.12] bg-white/[0.015] py-5 text-xs text-slate-400 transition-colors hover:border-[#00df81]/40 hover:text-slate-200 cursor-pointer"
                      >
                        <FileText className="size-4 text-[#00df81]" />
                        <span>Upload a custom <span className="font-mono text-slate-200">.md</span> or <span className="font-mono text-slate-200">SKILL.md</span> file from your computer</span>
                      </button>
                    </div>
                  );
                }
                if (items.length === 0) return null;
                return (
                  <div key={group} className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        {group === 'custom' ? 'Custom Skills' : 'Built-in Skills'}
                      </span>
                      <span className="font-mono text-[10px] text-slate-500">{items.length}</span>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {items.map((skill) => {
                        const isPinned = selectedSkills.includes(skill.id);
                        const isExpanded = expandedSkillPreviewId === skill.id;
                        return (
                          <div
                            key={skill.id}
                            className={cn(
                              'rounded-xl border p-3 transition-colors',
                              isPinned
                                ? 'border-[#00df81]/45 bg-[#00df81]/[0.06]'
                                : 'border-white/[0.07] bg-white/[0.02] hover:border-white/[0.14]',
                            )}
                          >
                            <div className="flex items-start justify-between gap-2">
                              <button
                                type="button"
                                onClick={() => toggleSkillSelection(skill.id)}
                                className="min-w-0 flex-1 text-left cursor-pointer"
                              >
                                <div className="flex items-center gap-1.5">
                                  <span
                                    className={cn(
                                      'inline-flex size-3.5 items-center justify-center rounded border flex-none',
                                      isPinned
                                        ? 'border-[#00df81] bg-[#00df81] text-[#06190e]'
                                        : 'border-white/20 bg-transparent',
                                    )}
                                  >
                                    {isPinned && <Check className="size-2.5 stroke-[3]" />}
                                  </span>
                                  <span className="truncate text-xs font-semibold text-white">
                                    {skill.name}
                                  </span>
                                  <span className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                                    {skill.category}
                                  </span>
                                </div>
                                <p className="mt-1.5 line-clamp-2 text-[11px] leading-relaxed text-slate-400">
                                  {skill.description || 'Workflow skill instructions'}
                                </p>
                              </button>
                              <div className="flex items-center gap-1 flex-shrink-0">
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedSkillPreviewId((prev) =>
                                      prev === skill.id ? null : skill.id,
                                    )
                                  }
                                  className="rounded p-1 text-slate-500 hover:bg-white/[0.06] hover:text-slate-200 transition-colors cursor-pointer"
                                  title="Preview skill excerpt"
                                >
                                  <Eye className="size-3.5" />
                                </button>
                                {skill.source === 'custom' && (
                                  <button
                                    type="button"
                                    disabled={deletingSkillId === skill.id}
                                    onClick={() => handleDeleteCustomSkill(skill.id)}
                                    className="rounded p-1 text-white/45 hover:bg-red-500/15 hover:text-red-400 transition-colors cursor-pointer"
                                    title="Delete custom skill"
                                  >
                                    <Trash2 className="size-3.5" />
                                  </button>
                                )}
                              </div>
                            </div>
                            {isExpanded && skill.preview && (
                              <pre className="mt-2.5 max-h-28 overflow-y-auto whitespace-pre-wrap rounded-lg border border-white/[0.06] bg-black/40 p-2 font-mono text-[10px] leading-relaxed text-slate-300">
                                {skill.preview}
                              </pre>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* ── BYOK API Key Manager Dialog ── */}
      <ByokModal
        isOpen={showByokModal}
        onClose={() => setShowByokModal(false)}
        initialProvider={getProviderForModel(model)}
      />

      {/* ── Floating Turn-Based Local Voice Assistant Drawer ── */}
      {showVoiceDrawer && (
        <div className="fixed bottom-5 right-5 z-[1200] w-[420px] max-w-[calc(100vw-24px)]">
          <VoiceAssistantPanel
            voiceSettings={voiceSettings}
            selectedModel={workerModels[0] || model}
            selectedProvider={getProviderForModel(workerModels[0] || model, provider)}
            activeAgentId={voiceTurnAgentId || selectedAgent?.id || null}
            activeAgentStatus={
              (agents.find((a) => a.id === voiceTurnAgentId) || selectedAgent)?.status || null
            }
            activeAgentResult={
              (agents.find((a) => a.id === voiceTurnAgentId) || selectedAgent)?.result || null
            }
            onLaunchVoicePrompt={async (transcript) => {
              const targetModel = workerModels[0] || model;
              const targetProvider = getProviderForModel(targetModel, provider);
              const id = await handleLaunch(undefined, transcript, targetModel, targetProvider);
              if (id) setVoiceTurnAgentId(id);
              return id;
            }}
            onCancelActiveAgent={async () => {
              const target =
                agents.find((a) => a.id === voiceTurnAgentId) || selectedAgent;
              if (target) {
                await handleStopRun(target);
              }
            }}
            onOpenVoiceSettings={() => {
              window.dispatchEvent(
                new CustomEvent('prism:open-settings', { detail: { section: 'voice' } }),
              );
            }}
            onClose={() => setShowVoiceDrawer(false)}
          />
        </div>
      )}
    </div>
  );
}
