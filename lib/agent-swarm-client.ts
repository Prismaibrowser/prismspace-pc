/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { capturePrismEvent } from '@/lib/posthog-client';
import { invoke, isTauri } from '@tauri-apps/api/core';
import { prismFetch } from '@/lib/desktop-api';
import type { SearchSettings } from '@/lib/desktop-settings';
import type { MediaActionEvent } from '@/lib/media-client';
/**
 * lib/agent-swarm-client.ts
 * ─────────────────────────
 * Typed TypeScript client for the Agent Swarm API.
 * Communicates with Next.js API routes which proxy to the Python backend.
 */

export type AgentStatus =
  | 'initialising'
  | 'planning'
  | 'running'
  | 'awaiting_approval'
  | 'completed'
  | 'failed'
  | 'cancelled';

export type ModelProvider =
  | 'groq'
  | 'nvidia'
  | 'openai'
  | 'anthropic'
  | 'google'
  | 'openrouter'
  | 'deepseek'
  | 'ollama';

export type PlanStepStatus =
  | 'pending'
  | 'in_progress'
  | 'done'
  | 'failed'
  | 'skipped'
  | 'cancelled';

export interface SwarmPlanStep {
  id: string;
  title: string;
  status: PlanStepStatus;
  phase?: 'plan' | 'execute' | 'verify' | string;
  worker?: string | null;
  node?: string | null;
  detail?: string | null;
  updated_at?: string;
}

export interface TypedExecutionDecision {
  schema_version: string;
  task_category: string;
  task_complexity: number;
  requires_parallelization: boolean;
  requires_decomposition: boolean;
  requires_specialist: boolean;
  requires_human_review: boolean;
  retry_recommendation: string;
  decision_path: 'deterministic' | 'lightweight_model' | 'laya' | 'router_fallback' | 'human_review' | 'disabled' | string;
  confidence: number | null;
  confidence_kind: string;
  confidence_calibrated: boolean;
  uncertain: boolean;
  abstained: boolean;
  fallback_occurred: boolean;
  abstention_reason?: string | null;
  human_review_reason?: string | null;
  recommended_workers: number;
  actual_workers: number;
  worker_mode_respected: string;
  needs_browser: boolean;
  needs_tools: boolean;
  skip_planning_overhead: boolean;
  tab_mode_hint: string;
  input_chars: number;
  truncated: boolean;
  decision_latency_ms: number;
  peak_memory_kb?: number | null;
  cache_hit: boolean;
  laya_status: string;
  reasons: string[];
}

export interface DecisionEngineStatusResponse {
  config: Record<string, unknown>;
  distilled_model?: {
    available: boolean;
    path: string;
    is_custom?: boolean;
    size_bytes: number;
    error?: string | null;
    meta?: Record<string, unknown>;
  };
  laya: {
    installed: boolean;
    runtime_installed?: boolean;
    enabled: boolean;
    status: string;
    recommended_version: string;
    license: string;
    checkpoint_configured: boolean;
    checkpoint_available: boolean;
    checkpoint_path?: string | null;
    checkpoint_note?: string | null;
    load_ms?: number | null;
    peak_memory_kb?: number | null;
    last_error?: string | null;
  };
  stats: Record<string, unknown>;
}

export interface LayaModelCatalogItem {
  id: string;
  name: string;
  repo_id?: string;
  hf_url?: string;
  size_mb?: number;
  license?: string;
  recommended?: boolean;
  summary?: string;
  installed: boolean;
  installed_path?: string | null;
  size_bytes: number;
  is_active: boolean;
  source?: string;
}

export interface LayaDistilledModelItem {
  id: string;
  name: string;
  path: string;
  size_bytes: number;
  is_active: boolean;
}

export interface LayaModelsListResponse {
  models_dir: string;
  runtime_installed: boolean;
  recommended_version: string;
  license: string;
  active_checkpoint?: string | null;
  catalog: LayaModelCatalogItem[];
  custom_checkpoints: LayaModelCatalogItem[];
  distilled_active?: DecisionEngineStatusResponse['distilled_model'];
  distilled_models: LayaDistilledModelItem[];
}

export interface LayaDownloadJob {
  job_id: string;
  model_id: string;
  repo_id: string;
  label: string;
  status: 'starting' | 'downloading' | 'completed' | 'cancelled' | 'error' | string;
  phase: string;
  downloaded_bytes: number;
  total_bytes: number;
  percent: number;
  done: boolean;
  cancelled: boolean;
  error?: string | null;
  checkpoint_path?: string | null;
}

export interface LayaImportResult {
  kind: 'checkpoint' | 'distilled' | string;
  name: string;
  path: string;
  size_bytes: number;
  runtime_installed?: boolean;
}

export interface SwarmAgent {
  id: string;
  objective: string;
  model: string;
  provider: ModelProvider;
  max_agents: number;
  worker_mode?: 'auto' | 'manual' | string;
  human_in_loop: boolean;
  status: AgentStatus;
  created_at: string;
  updated_at: string;
  result: string | null;
  approved: boolean | null;
  resumable?: boolean;
  graph_node?: string | null;
  reward_score?: number | null;
  orpo_mode?: string | null;
  reward_feedback?: string | null;
  retry_count?: number;
  tool_errors?: number;
  provider_calls?: number;
  tokens_input?: number | null;
  tokens_output?: number | null;
  typed_decision?: TypedExecutionDecision | null;
  worker_models?: Array<{ model: string; provider: ModelProvider }>;
  execution_plan?: SwarmPlanStep[];
  media_actions?: MediaActionEvent[];
  semantic_plan?: {
    tab_mode?: string;
    program_kind?: string;
    reason?: string;
    assignments?: Array<Record<string, unknown>>;
  };
  pending_approval?: {
    id: string;
    tool: string;
    arguments: Record<string, unknown>;
    reason: string;
  } | null;
}

export interface AgentChatContextMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface McpEnvVarStatus {
  key: string;
  configured: boolean;
}

export interface McpServerStatus {
  name: string;
  transport: string;
  command: string;
  args: string[];
  description: string;
  env: McpEnvVarStatus[];
}

export interface McpTokenStatus {
  key: string;
  configured: boolean;
  masked: string;
  used_by: string[];
}

export interface McpServerListResponse {
  servers: McpServerStatus[];
  tokens: McpTokenStatus[];
  env_file?: string;
}

export interface SwarmSkill {
  id: string;
  slug: string;
  name: string;
  description: string;
  category: string;
  tags: string[];
  source: 'builtin' | 'custom';
  char_count: number;
  preview: string;
}

export interface CreateAgentPayload {
  objective: string;
  model?: string;
  provider?: ModelProvider;
  api_key?: string;
  ollama_base_url?: string;
  max_agents?: number;
  worker_mode?: 'auto' | 'manual';
  human_in_loop?: boolean;
  chat_history?: AgentChatContextMessage[];
  user_id?: string;
  github_user_id?: string;
  worker_models?: Array<{ model: string; provider: ModelProvider; api_key?: string }>;
  selected_skills?: string[];
  decision_config?: {
    enabled?: boolean;
    laya_enabled?: boolean;
    laya_checkpoint_path?: string | null;
    max_input_chars?: number;
    cpu_threads?: number;
    timeout_ms?: number;
    min_confidence?: number;
    cache_enabled?: boolean;
  };
  search_config?: Partial<SearchSettings>;
  attachments?: SwarmAttachment[];
  document_template?: string;
}

export interface SwarmWorkerAssignment {
  worker: string;
  role: string;
  subtask: string;
  tab_label?: string;
}

export interface SwarmIntelligence {
  intent?: string | null;
  recommended_provider?: ModelProvider;
  recommended_agent?: string | null;
  recommended_workers?: number;
  recommended_tab_mode?: 'same_tab' | 'separate_tabs' | 'code_workspace' | null;
  worker_assignments?: SwarmWorkerAssignment[];
  provider_confidence?: number;
  models_loaded?: number;
  approval_required?: boolean;
  approval_reason?: string | null;
}

export interface AgentBrowserCursor {
  id: string;
  role: string;
  color: string;
  tab_id?: string;
  subtask?: string;
  x: number;
  y: number;
  action: string;
  target: string;
  url: string;
  title: string;
  screenshot: string | null;
  frame_seq?: number;
  active: boolean;
  click_seq: number;
  updated_at: string;
}

export interface SemanticTaskAssignment {
  worker: string;
  role: string;
  subtask: string;
  target_url: string | null;
  tab_id: string;
  tab_label: string;
  semantic_top_score?: number;
}

export interface SemanticPlan {
  tab_mode: 'same_tab' | 'separate_tabs';
  reason: string;
  urls: string[];
  clauses: string[];
  assignments: SemanticTaskAssignment[];
  semantic_model: {
    backend: string;
    index_vectors: number;
    top_corpus_score?: number;
    cross_task_similarity?: number;
    faiss_neighbor_overlap?: number;
    semantic_cohesion?: number;
  };
}

export interface AgentBrowserEvent {
  id: string;
  worker: string;
  role: string;
  color: string;
  action: string;
  target: string;
  url: string;
  x: number;
  y: number;
  timestamp: string;
}

export interface AgentBrowserState {
  run_id: string;
  active: boolean;
  browser_used: boolean;
  engine?: string;
  stream_mode?: string;
  screencast_active?: boolean;
  frame_seq?: number;
  state_seq?: number;
  tab_mode?: 'same_tab' | 'separate_tabs';
  tab_reason?: string;
  semantic_plan?: SemanticPlan | null;
  viewport: { width: number; height: number };
  active_worker: string;
  active_url: string;
  active_title: string;
  screenshot: string | null;
  cursors: AgentBrowserCursor[];
  workers: Record<string, AgentBrowserCursor>;
  events: AgentBrowserEvent[];
  updated_at: string;
}

// Per-user Gmail owner stored after OAuth callback (?gmail_user_id=...)
export function getGmailUserId(): string | null {
  if (typeof window === 'undefined') return null;
  const q = new URLSearchParams(window.location.search).get('gmail_user_id');
  if (q) localStorage.setItem('prism_gmail_user_id', q);
  return localStorage.getItem('prism_gmail_user_id');
}

export async function connectGmail(): Promise<void> {
  const res = await prismFetch('/api/auth/google/login', { cache: 'no-store' });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail ?? 'Google login could not be started');
  if (isTauri()) {
    if (!data.url || typeof data.state !== 'string') throw new Error(data.detail ?? 'Google login URL failed');
    await invoke('open_auth_url', { url: data.url });
    const deadline = Date.now() + 10 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => window.setTimeout(resolve, 1500));
      const completion = await prismFetch(`/api/auth/google/complete?state=${encodeURIComponent(data.state)}`, { cache: 'no-store' });
      const result = await completion.json();
      if (completion.status === 202 || result.pending) continue;
      if (!completion.ok) throw new Error(result.detail ?? 'Google authorization failed');
      if (result.user_id) localStorage.setItem('prism_gmail_user_id', String(result.user_id));
      window.location.reload();
      return;
    }
    throw new Error('Google authorization timed out. Please connect again.');
  }
  if (data.url) window.location.href = data.url;
  else throw new Error(data.detail ?? 'Login URL failed');
}

export async function gmailStatus(user_id: string) {
  const res = await prismFetch(`/api/auth/google/status?user_id=${encodeURIComponent(user_id)}`, { cache: 'no-store' });
  return res.json();
}

// Per-user GitHub owner stored after OAuth callback (?github_user_id=...)
export function getGithubUserId(): string | null {
  if (typeof window === 'undefined') return null;
  const q = new URLSearchParams(window.location.search).get('github_user_id');
  if (q) localStorage.setItem('prism_github_user_id', q);
  return localStorage.getItem('prism_github_user_id');
}

export async function connectGithub(): Promise<void> {
  if (isTauri()) {
    const start = await prismFetch('/api/auth/github/device/start', { method: 'POST', cache: 'no-store' });
    const session = await start.json();
    if (!start.ok) throw new Error(session.detail ?? 'GitHub device authorization could not be started');
    if (!session.device_code || !session.user_code || !session.verification_uri) {
      throw new Error('GitHub returned an invalid device authorization response');
    }
    await invoke('open_auth_url', { url: session.verification_uri });
    const copied = await navigator.clipboard?.writeText(session.user_code).then(() => true).catch(() => false);
    if (!copied) window.prompt('Enter this code on the GitHub page to connect PrismSpace:', session.user_code);
    else window.alert(`GitHub opened in your browser. The device code was copied to your clipboard:\n\n${session.user_code}`);

    const deadline = Date.now() + Math.max(1, Number(session.expires_in) || 900) * 1000;
    let interval = Math.max(5, Number(session.interval) || 5) * 1000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => window.setTimeout(resolve, interval));
      const poll = await prismFetch('/api/auth/github/device/poll', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_code: session.device_code }),
        cache: 'no-store',
      });
      const result = await poll.json();
      if (poll.status === 202 || result.pending) {
        if (result.slow_down) interval += 5000;
        continue;
      }
      if (!poll.ok) throw new Error(result.detail ?? 'GitHub authorization failed');
      if (result.user_id) localStorage.setItem('prism_github_user_id', String(result.user_id));
      window.location.reload();
      return;
    }
    throw new Error('GitHub device authorization timed out. Please connect again.');
  }
  const res = await prismFetch('/api/auth/github/login', { cache: 'no-store' });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail ?? 'GitHub login URL failed');
  if (data.url) window.location.href = data.url;
  else throw new Error(data.detail ?? 'GitHub login URL failed');
}

export async function githubStatus(user_id: string) {
  const res = await prismFetch(`/api/auth/github/status?user_id=${encodeURIComponent(user_id)}`, { cache: 'no-store' });
  return res.json();
}

const BASE = '/api/agent-swarm';

// ── CRUD ─────────────────────────────────────────────────────────────────────

export async function listAgents(): Promise<SwarmAgent[]> {
  const res = await prismFetch(`${BASE}/agents`);
  if (!res.ok) throw new Error(`Failed to list agents: ${res.status}`);
  const data = await res.json();
  return data.agents as SwarmAgent[];
}

export async function createAgent(payload: CreateAgentPayload): Promise<SwarmAgent> {
  const res = await prismFetch(`${BASE}/agents`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      objective: payload.objective,
      model: payload.model ?? 'nvidia/nemotron-3.5-lightning-30b-a3b',
      provider: payload.provider ?? 'nvidia',
      api_key: payload.provider === 'ollama' ? undefined : payload.api_key ?? undefined,
      ollama_base_url: payload.ollama_base_url ?? undefined,
      max_agents: payload.max_agents ?? 4,
      worker_mode: payload.worker_mode ?? 'manual',
      human_in_loop: payload.human_in_loop ?? true,
      chat_history: payload.chat_history ?? [],
      user_id: payload.user_id ?? getGmailUserId() ?? undefined,
      github_user_id: payload.github_user_id ?? getGithubUserId() ?? undefined,
      worker_models: payload.worker_models ?? undefined,
      selected_skills: payload.selected_skills?.length ? payload.selected_skills : undefined,
      decision_config: payload.decision_config ?? undefined,
    }),
  });
  if (!res.ok) throw new Error(`Failed to create agent: ${res.status}`);
  return res.json();
}

export async function getDecisionEngineStatus(
  config?: CreateAgentPayload['decision_config'],
): Promise<DecisionEngineStatusResponse> {
  const res = await prismFetch(`${BASE}/decision-engine/status`, {
    method: config ? 'POST' : 'GET',
    headers: config ? { 'Content-Type': 'application/json' } : undefined,
    body: config ? JSON.stringify(config) : undefined,
    cache: 'no-store',
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Decision status failed: ${res.status}`);
  return data as DecisionEngineStatusResponse;
}

export async function listLayaModels(checkpointPath?: string | null): Promise<LayaModelsListResponse> {
  const qs = checkpointPath ? `?checkpoint_path=${encodeURIComponent(checkpointPath)}` : '';
  const res = await prismFetch(`${BASE}/decision-engine/models${qs}`, { cache: 'no-store' });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Failed to list LAYA models: ${res.status}`);
  return data as LayaModelsListResponse;
}

export async function startLayaDownload(modelId: string, hfToken?: string): Promise<LayaDownloadJob> {
  const res = await prismFetch(`${BASE}/decision-engine/download`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: modelId, hf_token: hfToken || undefined }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Failed to start download: ${res.status}`);
  return data as LayaDownloadJob;
}

export async function getLayaDownloadJob(jobId: string): Promise<LayaDownloadJob> {
  const res = await prismFetch(`${BASE}/decision-engine/download/${encodeURIComponent(jobId)}`, {
    cache: 'no-store',
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Download job status failed: ${res.status}`);
  return data as LayaDownloadJob;
}

export async function cancelLayaDownloadJob(jobId: string): Promise<LayaDownloadJob> {
  const res = await prismFetch(`${BASE}/decision-engine/download/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Failed to cancel download: ${res.status}`);
  return data as LayaDownloadJob;
}

export async function importLayaWeightsFromPath(path: string, name?: string): Promise<LayaImportResult> {
  const res = await prismFetch(`${BASE}/decision-engine/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, name: name || undefined }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Import failed: ${res.status}`);
  return data as LayaImportResult;
}

export async function uploadLayaWeightsFile(file: File, name?: string): Promise<LayaImportResult> {
  const buf = await file.arrayBuffer();
  const headers: Record<string, string> = {
    'Content-Type': 'application/octet-stream',
    'X-Filename': file.name,
  };
  if (name) headers['X-Model-Name'] = name;
  const res = await prismFetch(`${BASE}/decision-engine/import-upload`, {
    method: 'POST',
    headers,
    body: buf,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Upload import failed: ${res.status}`);
  return data as LayaImportResult;
}

export async function resetDistilledWeights(): Promise<void> {
  const res = await prismFetch(`${BASE}/decision-engine/distilled/reset`, { method: 'POST' });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Reset failed: ${res.status}`);
}

export async function deleteLayaModel(modelId: string): Promise<void> {
  const res = await prismFetch(`${BASE}/decision-engine/models/${encodeURIComponent(modelId)}`, {
    method: 'DELETE',
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Delete failed: ${res.status}`);
}

export async function getAgent(id: string): Promise<SwarmAgent> {
  const res = await prismFetch(`${BASE}/agents/${id}`);
  if (!res.ok) throw new Error(`Agent not found: ${id}`);
  return res.json();
}

export interface AgentWorkspaceFile {
  path: string;
  language: string;
  content: string;
  updated_by?: string;
  updated_at?: string;
  action?: 'created' | 'updated';
  size?: number;
}

export interface AgentWorkspaceWorker {
  id: string;
  role: string;
  color: string;
  status: string;
  action: string;
  active_file: string | null;
  updated_at: string;
}

export interface AgentWorkspaceEvent {
  id: string;
  timestamp: string;
  worker: string;
  color: string;
  type: 'file' | 'command' | 'check' | 'debug' | 'status';
  summary: string;
  detail?: string | null;
  ok?: boolean | null;
}

export interface AgentWorkspaceTerminalLine {
  id: string;
  timestamp: string;
  worker: string;
  type: 'cmd' | 'stdout' | 'stderr' | 'check' | 'info';
  text: string;
}

export interface AgentWorkspaceState {
  run_id: string;
  enabled: boolean;
  active: boolean;
  objective: string;
  files: AgentWorkspaceFile[];
  workers: AgentWorkspaceWorker[];
  events: AgentWorkspaceEvent[];
  terminal: AgentWorkspaceTerminalLine[];
  active_file: string | null;
  preview_ready: boolean;
  checks_passed: boolean | null;
  updated_at: string;
}

export async function getAgentBrowserState(id: string): Promise<AgentBrowserState> {
  const res = await prismFetch(`${BASE}/agents/${id}/browser`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`Browser state unavailable: ${res.status}`);
  return res.json() as Promise<AgentBrowserState>;
}

async function readSsePayloadStream(
  response: Response,
  isClosed: () => boolean,
  onPayload: (payload: Record<string, unknown>) => boolean | void,
): Promise<void> {
  if (!response.ok || !response.body) {
    throw new Error(`Stream failed: ${response.status}`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (!isClosed()) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? '';
    for (const frame of frames) {
      const data = frame
        .split(/\r?\n/)
        .filter((line) => line.startsWith('data:'))
        .map((line) => line.slice(5).trimStart())
        .join('\n');
      if (!data) continue;
      try {
        const payload = JSON.parse(data) as Record<string, unknown>;
        if (onPayload(payload) === true) {
          await reader.cancel().catch(() => {});
          return;
        }
      } catch {
        // Ignore malformed event data and keep reading the stream.
      }
    }
  }
}

/**
 * Loads the initial browser snapshot and streams live Obscura CDP screencast
 * updates via SSE (with fallback polling only if SSE fails).
 */
export function streamAgentBrowserState(
  agentId: string,
  onState: (state: AgentBrowserState) => void,
  onDone?: () => void,
): () => void {
  let closed = false;
  let lastSeq = -1;
  let es: EventSource | null = null;
  let streamAbort: AbortController | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;

  const emitState = (state: AgentBrowserState | null | undefined) => {
    if (closed || !state) return;
    const seq = typeof state.state_seq === 'number' ? state.state_seq : 0;
    if (seq === lastSeq && lastSeq >= 0) return;
    lastSeq = seq;
    onState(state);
  };

  const stopAll = () => {
    closed = true;
    es?.close();
    es = null;
    streamAbort?.abort();
    streamAbort = null;
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  };

  const startFallbackPolling = () => {
    if (closed || pollTimer) return;
    pollTimer = setInterval(async () => {
      if (closed) return;
      try {
        const state = await getAgentBrowserState(agentId);
        emitState(state);
        if (!state.active && state.browser_used && onDone) {
          stopAll();
          onDone();
        }
      } catch {
        // Retry on next fallback interval while mounted
      }
    }, 2000);
  };

  const openStream = () => {
    if (closed) return;
    if (isTauri()) {
      const controller = new AbortController();
      streamAbort = controller;
      void (async () => {
        try {
          const response = await prismFetch(`${BASE}/agents/${agentId}/browser/stream`, {
            headers: { Accept: 'text/event-stream' },
            cache: 'no-store',
            signal: controller.signal,
          });
          await readSsePayloadStream(response, () => closed, (payload) => {
            if (payload.state) {
              emitState(payload.state as AgentBrowserState);
            }
            if (payload.done) {
              stopAll();
              onDone?.();
              return true;
            }
          });
          if (!closed) startFallbackPolling();
        } catch {
          if (!closed && !controller.signal.aborted) startFallbackPolling();
        }
      })();
      return;
    }

    es = new EventSource(`${BASE}/agents/${agentId}/browser/stream`);
    es.onmessage = (evt) => {
      try {
        const payload = JSON.parse(evt.data) as { state?: AgentBrowserState; done?: boolean };
        if (payload.state) emitState(payload.state);
        if (payload.done) {
          stopAll();
          onDone?.();
        }
      } catch {
        // Ignore malformed SSE frames
      }
    };
    es.onerror = () => {
      es?.close();
      es = null;
      startFallbackPolling();
    };
  };

  getAgentBrowserState(agentId)
    .then((state) => {
      if (closed) return;
      emitState(state);
      openStream();
    })
    .catch(() => {
      if (!closed) openStream();
    });

  return stopAll;
}

export async function getAgentWorkspaceState(id: string): Promise<AgentWorkspaceState> {
  const res = await prismFetch(`${BASE}/agents/${id}/workspace`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`Workspace state unavailable: ${res.status}`);
  return res.json() as Promise<AgentWorkspaceState>;
}

export async function saveAgentWorkspaceFile(
  id: string,
  path: string,
  content: string,
): Promise<{ ok: boolean; workspace: AgentWorkspaceState }> {
  const res = await prismFetch(`${BASE}/agents/${id}/workspace`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, content }),
  });
  if (!res.ok) throw new Error(`Workspace save failed: ${res.status}`);
  return res.json() as Promise<{ ok: boolean; workspace: AgentWorkspaceState }>;
}

export async function analyzeSwarmIntelligence(text: string): Promise<SwarmIntelligence> {
  const res = await prismFetch(`${BASE}/intelligence?text=${encodeURIComponent(text)}`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`Intelligence analysis failed: ${res.status}`);
  return res.json() as Promise<SwarmIntelligence>;
}

export async function approveAgent(
  id: string,
  approved: boolean,
  message?: string,
): Promise<void> {
  const res = await prismFetch(`${BASE}/agents/${id}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved, message }),
  });
  if (!res.ok) throw new Error(`Approval failed: ${res.status}`);
  capturePrismEvent('agent_approval_decided', { approved });
}

export interface SwarmAttachment {
  name: string;
  mime_type: string;
  size: number;
  kind: 'image' | 'text' | 'binary';
  data_url?: string;
  text_content?: string;
  base64?: string;
}

export async function replyToAgent(
  id: string,
  payload: {
    message: string;
    attachments?: SwarmAttachment[];
    api_key?: string;
    worker_models?: Array<{ model: string; provider: ModelProvider; api_key?: string }>;
  },
): Promise<SwarmAgent> {
  const res = await prismFetch(`${BASE}/agents/${id}/reply`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Reply failed: ${res.status}`);
  capturePrismEvent('agent_reply_sent', {
    attachments: payload.attachments?.length ?? 0,
  });
  return data as SwarmAgent;
}

export interface SwarmCheckpoint {
  checkpoint_id: string;
  step: number;
  last_node: string;
  next: string[];
  tab_mode?: string | null;
  has_plan?: boolean;
  has_out_a?: boolean;
  has_out_b?: boolean;
  has_out_c?: boolean;
  has_out_d?: boolean;
  has_final?: boolean;
  created_at?: string | null;
}

export async function resumeAgent(
  id: string,
  payload?: {
    checkpoint_id?: string;
    api_key?: string;
    worker_models?: Array<{ model: string; provider: ModelProvider; api_key?: string }>;
  },
): Promise<SwarmAgent> {
  const res = await prismFetch(`${BASE}/agents/${id}/resume`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? {}),
  });
  if (!res.ok) throw new Error(`Resume failed: ${res.status}`);
  const data = (await res.json()) as SwarmAgent;
  capturePrismEvent('agent_resumed', { time_travel: Boolean(payload?.checkpoint_id) });
  return data;
}

export async function listAgentCheckpoints(id: string): Promise<SwarmCheckpoint[]> {
  const res = await prismFetch(`${BASE}/agents/${id}/checkpoints`, { cache: 'no-store' });
  if (!res.ok) return [];
  const data = (await res.json()) as { checkpoints?: SwarmCheckpoint[] };
  return data.checkpoints ?? [];
}

export async function deleteAgent(id: string): Promise<void> {
  const res = await prismFetch(`${BASE}/agents/${id}`, { method: 'DELETE' });
  if (res.status === 404) return;
  if (!res.ok) throw new Error(`Delete failed: ${res.status}`);
  capturePrismEvent('agent_deleted');
}

export async function cancelAgentOperation(id: string): Promise<boolean> {
  const res = await prismFetch(`${BASE}/agents/${id}/cancel-operation`, { method: 'POST' });
  if (!res.ok) throw new Error(`Operation cancellation failed: ${res.status}`);
  const data = await res.json();
  capturePrismEvent('agent_operation_cancelled', { cancelled: Boolean(data.cancelled) });
  return Boolean(data.cancelled);
}

export async function stopAgent(id: string): Promise<SwarmAgent> {
  const res = await prismFetch(`${BASE}/agents/${id}/stop`, { method: 'POST' });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Failed to stop agent: ${res.status}`);
  }
  const agent = await res.json();
  capturePrismEvent('agent_run_stopped', {
    agent_id: id,
    status: agent?.status,
  });
  return agent;
}

// ── MCP server/token management ─────────────────────────────────────────────

export async function listMcpServers(): Promise<McpServerListResponse> {
  const res = await prismFetch(`${BASE}/mcp`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`Failed to list MCP servers: ${res.status}`);
  const data = (await res.json()) as McpServerListResponse;
  return data;
}

export async function saveMcpToken(payload: {
  server_name?: string;
  env_key: string;
  token: string;
}): Promise<void> {
  const res = await prismFetch(`${BASE}/mcp`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`Failed to save MCP token: ${res.status}`);
}

export async function removeMcpToken(payload: {
  server_name?: string;
  env_key: string;
}): Promise<void> {
  const res = await prismFetch(`${BASE}/mcp`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`Failed to remove MCP token: ${res.status}`);
}

export async function pickMcpDirectory(): Promise<{
  path: string | null;
  cancelled: boolean;
}> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 125_000);
  try {
    const res = await prismFetch(`${BASE}/mcp/pick-directory`, {
      method: 'POST',
      cache: 'no-store',
      signal: controller.signal,
    });
    if (!res.ok) {
      let detail = `Failed to open folder picker: ${res.status}`;
      try {
        const body = (await res.json()) as { detail?: string; error?: string };
        detail = body.detail || body.error || detail;
      } catch {
        // ignore JSON parse errors
      }
      throw new Error(detail);
    }
    return (await res.json()) as { path: string | null; cancelled: boolean };
  } finally {
    clearTimeout(timer);
  }
}

// ── Health ────────────────────────────────────────────────────────────────────

export async function checkSwarmHealth(): Promise<boolean> {
  try {
    const res = await prismFetch(`${BASE}/health`, { cache: 'no-store' });
    return res.ok;
  } catch {
    return false;
  }
}

// ── SSE log streaming ────────────────────────────────────────────────────────

export interface LogSnapshotResponse {
  entries: { index: number; line: string }[];
  next_index: number;
  done: boolean;
  status?: AgentStatus;
}

export async function getAgentLogsSnapshot(agentId: string, since = 0): Promise<LogSnapshotResponse> {
  const res = await prismFetch(`${BASE}/agents/${agentId}/logs?format=json&since=${since}`, {
    cache: 'no-store',
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch logs: ${res.status}`);
  }
  return res.json();
}

/**
 * Loads the current log snapshot immediately, then streams live Server-Sent
 * Events from `next_index` with automatic polling fallback if SSE drops.
 *
 * Returns a cleanup function that closes any active EventSource or timer.
 */
export function streamAgentLogs(
  agentId: string,
  onLine: (line: string, index: number) => void,
  onDone: () => void,
): () => void {
  let closed = false;
  let nextIndex = 0;
  const seen = new Set<number>();
  let es: EventSource | null = null;
  let streamAbort: AbortController | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let syncTimer: ReturnType<typeof setInterval> | null = null;
  let lastSseActivity = Date.now();

  const emitEntry = (line: string, index: number) => {
    if (closed || seen.has(index)) return;
    seen.add(index);
    if (index >= nextIndex) nextIndex = index + 1;
    lastSseActivity = Date.now();
    onLine(line, index);
  };

  const stopAll = () => {
    closed = true;
    es?.close();
    es = null;
    streamAbort?.abort();
    streamAbort = null;
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (syncTimer) {
      clearInterval(syncTimer);
      syncTimer = null;
    }
  };

  const startPollingFallback = () => {
    if (closed || pollTimer) return;
    if (syncTimer) {
      clearInterval(syncTimer);
      syncTimer = null;
    }
    pollTimer = setInterval(async () => {
      if (closed) return;
      try {
        const snap = await getAgentLogsSnapshot(agentId, nextIndex);
        for (const entry of snap.entries ?? []) {
          emitEntry(entry.line, entry.index);
        }
        if (snap.done) {
          stopAll();
          onDone();
        }
      } catch {
        // retry on next tick while mounted
      }
    }, 1500);
  };

  const openStream = () => {
    if (closed) return;
    if (isTauri()) {
      const controller = new AbortController();
      streamAbort = controller;
      lastSseActivity = Date.now();
      if (!syncTimer) {
        // Safety sync if the WebKit fetch stream buffers SSE frames in desktop mode
        syncTimer = setInterval(async () => {
          if (closed || pollTimer) return;
          if (Date.now() - lastSseActivity < 2000) return;
          try {
            const snap = await getAgentLogsSnapshot(agentId, nextIndex);
            for (const entry of snap.entries ?? []) {
              emitEntry(entry.line, entry.index);
            }
            if (snap.done) {
              stopAll();
              onDone();
            }
          } catch {
            // keep waiting on SSE / next sync tick
          }
        }, 2000);
      }
      void (async () => {
        try {
          const response = await prismFetch(`${BASE}/agents/${agentId}/logs?since=${nextIndex}`, {
            headers: { Accept: 'text/event-stream' },
            cache: 'no-store',
            signal: controller.signal,
          });
          if (!response.ok || !response.body) throw new Error(`Log stream failed: ${response.status}`);

          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = '';
          while (!closed) {
            const { value, done } = await reader.read();
            if (done) break;
            lastSseActivity = Date.now();
            buffer += decoder.decode(value, { stream: true });
            const frames = buffer.split(/\r?\n\r?\n/);
            buffer = frames.pop() ?? '';
            for (const frame of frames) {
              const data = frame
                .split(/\r?\n/)
                .filter((line) => line.startsWith('data:'))
                .map((line) => line.slice(5).trimStart())
                .join('\n');
              if (!data) continue;
              try {
                const payload = JSON.parse(data);
                if (payload.done) {
                  stopAll();
                  onDone();
                  return;
                }
                if (payload.line !== undefined && typeof payload.index === 'number') {
                  emitEntry(payload.line as string, payload.index as number);
                }
              } catch {
                // Ignore malformed event data and keep reading the stream.
              }
            }
          }
          if (!closed) startPollingFallback();
        } catch {
          if (!closed && !controller.signal.aborted) startPollingFallback();
        }
      })();
      return;
    }
    es = new EventSource(`${BASE}/agents/${agentId}/logs?since=${nextIndex}`);

    es.onmessage = (evt) => {
      try {
        const payload = JSON.parse(evt.data);
        if (payload.done) {
          stopAll();
          onDone();
        } else if (payload.line !== undefined && typeof payload.index === 'number') {
          emitEntry(payload.line as string, payload.index as number);
        }
      } catch {
        // ignore malformed frames
      }
    };

    es.onerror = () => {
      es?.close();
      es = null;
      startPollingFallback();
    };
  };

  // Fetch immediate snapshot first so existing logs appear instantly even if SSE warms up
  getAgentLogsSnapshot(agentId, 0)
    .then((snap) => {
      if (closed) return;
      for (const entry of snap.entries ?? []) {
        emitEntry(entry.line, entry.index);
      }
      if (snap.next_index > nextIndex) nextIndex = snap.next_index;
      if (snap.done) {
        stopAll();
        onDone();
      } else {
        openStream();
      }
    })
    .catch(() => {
      if (!closed) openStream();
    });

  return stopAll;
}

// ── Status helpers ────────────────────────────────────────────────────────────

export const STATUS_LABELS: Record<AgentStatus, string> = {
  initialising: 'Initialising',
  planning: 'Planning DAG',
  running: 'Running',
  awaiting_approval: 'Awaiting Approval',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

export const STATUS_COLORS: Record<AgentStatus, string> = {
  initialising: '#94a3b8',
  planning: '#60a5fa',
  running: '#34d399',
  awaiting_approval: '#fbbf24',
  completed: '#4ade80',
  failed: '#f87171',
  cancelled: '#6b7280',
};

export function isTerminal(status: AgentStatus): boolean {
  return ['completed', 'failed', 'cancelled'].includes(status);
}

// ── Agent Skills ──────────────────────────────────────────────────────────────

export async function listSwarmSkills(): Promise<SwarmSkill[]> {
  const res = await prismFetch(`${BASE}/skills`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`Failed to list skills: ${res.status}`);
  const data = await res.json();
  return (data.skills ?? []) as SwarmSkill[];
}

export async function uploadCustomSkill(payload: {
  filename: string;
  content: string;
  name?: string;
  description?: string;
}): Promise<{ skill: SwarmSkill; skills: SwarmSkill[] }> {
  const res = await prismFetch(`${BASE}/skills`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Failed to upload skill: ${res.status}`);
  return { skill: data.skill as SwarmSkill, skills: (data.skills ?? []) as SwarmSkill[] };
}

export async function deleteCustomSkill(skillId: string): Promise<SwarmSkill[]> {
  const res = await prismFetch(`${BASE}/skills/${encodeURIComponent(skillId)}`, {
    method: 'DELETE',
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Failed to delete skill: ${res.status}`);
  return (data.skills ?? []) as SwarmSkill[];
}

export interface WorkspaceRunResult {
  ok: boolean;
  exit_code: number;
  language: string;
  entry_file?: string;
  stdout: string;
  stderr: string;
  duration_ms: number;
}

export interface OrpoStatus {
  active_mode: 'hybrid_local' | 'unavailable';
  stats: {
    mistakes?: number;
    total_mistake_hits?: number;
    preference_pairs?: number;
    scored_outputs?: number;
    avg_reward?: number | null;
  };
}

export interface OrpoMistake {
  id: number;
  prompt: string;
  task_mode: string;
  worker: string;
  provider: string;
  model: string;
  failed_path: string;
  error_signature: string;
  error_summary: string;
  fix_hint: string;
  reward_score: number;
  hits: number;
  similarity?: number;
  created_at: string;
  updated_at: string;
}

export async function getOrpoStatus(): Promise<OrpoStatus> {
  const res = await prismFetch(`${BASE}/orpo?view=status`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`ORPO status unavailable: ${res.status}`);
  return res.json() as Promise<OrpoStatus>;
}

export async function listOrpoMistakes(query?: string, limit = 20): Promise<OrpoMistake[]> {
  const params = new URLSearchParams({ view: 'mistakes', limit: String(limit) });
  if (query?.trim()) params.set('q', query.trim());
  const res = await prismFetch(`${BASE}/orpo?${params.toString()}`, { cache: 'no-store' });
  if (!res.ok) return [];
  const data = (await res.json()) as { mistakes?: OrpoMistake[] };
  return data.mistakes ?? [];
}

export async function submitOrpoFeedback(payload: {
  prompt: string;
  rating: 'good' | 'bad';
  run_id?: string;
  note?: string;
  chosen?: string;
  rejected?: string;
  task_mode?: string;
  provider?: string;
  model?: string;
}): Promise<{ ok: boolean; rating?: string; mistake_id?: number | null; preference_pair_id?: number | null }> {
  const res = await prismFetch(`${BASE}/orpo`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Feedback failed: ${res.status}`);
  capturePrismEvent('orpo_feedback_submitted', { rating: payload.rating });
  return data;
}

export async function runCodeWorkspace(payload: {
  files: Array<{ path: string; content: string }>;
  entry_file?: string;
  stdin?: string;
  command?: string;
}): Promise<WorkspaceRunResult> {
  const res = await prismFetch(`${BASE}/workspace/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  return res.json();
}

export type OrpoLifecycleState =
  | 'collecting_data'
  | 'insufficient_data'
  | 'ready_to_evaluate'
  | 'training'
  | 'evaluation_failed'
  | 'candidate_available'
  | 'promoted';

export interface OrpoTraceStep {
  seq: number;
  ts: string;
  event_type: string;
  worker: string;
  provider: string;
  model: string;
  tool_name: string;
  status: string;
  input_summary: string;
  output_summary: string;
  error_text: string;
  latency_ms: number | null;
  tokens_input: number | null;
  tokens_output: number | null;
  cost_usd: number | null;
  metadata: Record<string, unknown>;
}

export interface OrpoEvaluationRecord {
  id?: number;
  created_at: string;
  score: number | null;
  passed: boolean;
  reason: string;
  evaluator: string;
  evaluator_version: string;
  provenance_kind: 'deterministic' | 'user_feedback' | 'hybrid_local' | string;
  signals: Record<string, unknown>;
}

export interface OrpoTracedRunSummary {
  run_id: string;
  objective: string;
  status: string;
  provider: string;
  model: string;
  task_mode: string;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  tokens_input: number | null;
  tokens_output: number | null;
  cost_usd: number | null;
  tool_calls: number;
  tool_errors: number;
  retries: number;
  trace_count: number;
  updated_at: string;
  latest_evaluation: OrpoEvaluationRecord | null;
}

export interface OrpoRunTraceDetail {
  run_id: string;
  summary: OrpoTracedRunSummary | null;
  steps: OrpoTraceStep[];
  step_count: number;
  evaluations: OrpoEvaluationRecord[];
  latest_evaluation: OrpoEvaluationRecord | null;
  telemetry_explicit_nulls?: boolean;
}

export interface OrpoPreferencePair {
  id: number;
  prompt: string;
  chosen: string;
  rejected: string;
  source: string;
  comparison_basis: string;
  split: 'train' | 'validation' | 'holdout' | string;
  validated: number;
  worker: string;
  provider: string;
  model: string;
  reward_chosen: number | null;
  reward_rejected: number | null;
  run_id: string;
  created_at: string;
}

export interface OrpoReplayMetrics {
  baseline_score: number;
  candidate_score: number;
  score_delta: number;
  failure_recovery_baseline: number | null;
  failure_recovery_candidate: number | null;
  regression_pass_baseline: number | null;
  regression_pass_candidate: number | null;
  holdout_win_baseline: number | null;
  holdout_win_candidate: number | null;
}

export interface OrpoReplayCaseResult {
  case_id: string;
  category: 'failure' | 'regression' | 'holdout' | string;
  prompt: string;
  baseline_passed: boolean;
  candidate_passed: boolean;
  baseline_score: number;
  candidate_score: number;
  avoided_failure: boolean;
  blocked_side_effect: boolean;
  mocked_tool: string;
}

export interface OrpoReplayReport {
  isolated: boolean;
  mocked_tools_used: string[];
  blocked_external_calls: string[];
  total_cases: number;
  failure_cases: number;
  regression_cases: number;
  holdout_cases: number;
  metrics: OrpoReplayMetrics;
  gate_passed: boolean;
  gate_reasons: string[];
  cases: OrpoReplayCaseResult[];
}

export interface OrpoCandidateRecord {
  candidate_id: string;
  title: string;
  description: string;
  status: 'candidate_available' | 'evaluation_failed' | 'promoted' | 'rejected' | 'superseded' | string;
  base_model: string;
  baseline_score: number | null;
  candidate_score: number | null;
  regression_passed: boolean;
  gate_passed: boolean;
  gate_reasons: string[];
  split_counts: Record<string, number>;
  replay_summary: {
    isolated: boolean;
    total_cases: number;
    failure_cases: number;
    regression_cases: number;
    holdout_cases: number;
    metrics: OrpoReplayMetrics;
    mocked_tools_used: string[];
    blocked_external_calls: string[];
    cases: OrpoReplayCaseResult[];
  };
  approved_by: string | null;
  approved_at: string | null;
  approval_note: string | null;
  rejected_reason: string | null;
  rejected_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface OrpoDashboardData {
  generated_at: string;
  lifecycle: {
    lifecycle_state: OrpoLifecycleState;
    state_updated_at: string | null;
    last_error: string | null;
    active_candidate_id: string | null;
    splits: {
      train: number;
      validation: number;
      holdout: number;
      invalid_excluded: number;
      validated_total: number;
    };
    runs_traced: number;
    evaluations_recorded: number;
    good_feedback_count?: number;
    bad_feedback_count?: number;
    positive_exemplars_count?: number;
  };
  capabilities: {
    torch_installed: boolean;
    cuda_available: boolean;
    trl_available: boolean;
    live_lora_inference: boolean;
    live_training_ready: boolean;
    existing_adapter_artifact_present: boolean;
    existing_adapter_base_model: string | null;
    runtime_scorer_mode: string;
    limitation_note: string;
  };
  status: OrpoStatus;
  runs: OrpoTracedRunSummary[];
  mistakes: OrpoMistake[];
  preferences: OrpoPreferencePair[];
  candidates: OrpoCandidateRecord[];
  training_jobs: Array<{
    job_id: string;
    mode: string;
    status: string;
    base_model: string;
    output_dir: string;
    error_text: string;
    created_at: string;
    completed_at: string | null;
  }>;
}

export async function getOrpoDashboard(runLimit = 15, candidateLimit = 10): Promise<OrpoDashboardData> {
  const params = new URLSearchParams({
    run_limit: String(runLimit),
    candidate_limit: String(candidateLimit),
  });
  const res = await prismFetch(`${BASE}/orpo/dashboard?${params.toString()}`, { cache: 'no-store' });
  const raw = (await res.json().catch(() => ({}))) as Partial<OrpoDashboardData> & { detail?: string; error?: string };
  if (!res.ok) throw new Error(raw.detail ?? raw.error ?? `ORPO dashboard failed: ${res.status}`);
  const lc = (raw.lifecycle ?? {}) as Partial<OrpoDashboardData['lifecycle']>;
  const sp = (lc.splits ?? {}) as Partial<OrpoDashboardData['lifecycle']['splits']>;
  const caps = (raw.capabilities ?? {}) as Partial<OrpoDashboardData['capabilities']>;
  return {
    generated_at: raw.generated_at ?? new Date().toISOString(),
    lifecycle: {
      lifecycle_state: (lc.lifecycle_state ?? 'insufficient_data') as OrpoLifecycleState,
      state_updated_at: lc.state_updated_at ?? null,
      last_error: lc.last_error ?? null,
      active_candidate_id: lc.active_candidate_id ?? null,
      splits: {
        train: Number(sp.train ?? 0),
        validation: Number(sp.validation ?? 0),
        holdout: Number(sp.holdout ?? 0),
        invalid_excluded: Number(sp.invalid_excluded ?? 0),
        validated_total: Number(sp.validated_total ?? 0),
      },
      runs_traced: Number(lc.runs_traced ?? 0),
      evaluations_recorded: Number(lc.evaluations_recorded ?? 0),
      good_feedback_count: Number(lc.good_feedback_count ?? 0),
      bad_feedback_count: Number(lc.bad_feedback_count ?? 0),
      positive_exemplars_count: Number(lc.positive_exemplars_count ?? 0),
    },
    capabilities: {
      torch_installed: Boolean(caps.torch_installed),
      cuda_available: Boolean(caps.cuda_available),
      trl_available: Boolean(caps.trl_available),
      live_lora_inference: Boolean(caps.live_lora_inference),
      live_training_ready: Boolean(caps.live_training_ready),
      existing_adapter_artifact_present: Boolean(caps.existing_adapter_artifact_present),
      existing_adapter_base_model: caps.existing_adapter_base_model ?? null,
      runtime_scorer_mode: caps.runtime_scorer_mode ?? 'hybrid_local',
      limitation_note: caps.limitation_note ?? 'Running lightweight quality checks and mistake avoidance on CPU.',
    },
    status: raw.status ?? {
      active_mode: 'hybrid_local',
      stats: {
        mistakes: 0,
        total_mistake_hits: 0,
        preference_pairs: 0,
        scored_outputs: 0,
        avg_reward: null,
      },
    },
    runs: Array.isArray(raw.runs) ? raw.runs : [],
    mistakes: Array.isArray(raw.mistakes) ? raw.mistakes : [],
    preferences: Array.isArray(raw.preferences) ? raw.preferences : [],
    candidates: Array.isArray(raw.candidates) ? raw.candidates : [],
    training_jobs: Array.isArray(raw.training_jobs) ? raw.training_jobs : [],
  };
}

export async function getAgentRunTrace(runId: string): Promise<OrpoRunTraceDetail> {
  const res = await prismFetch(`${BASE}/agents/${encodeURIComponent(runId)}/trace`, { cache: 'no-store' });
  const raw = (await res.json().catch(() => ({}))) as Partial<OrpoRunTraceDetail> & { detail?: string; error?: string };
  if (!res.ok) throw new Error(raw.detail ?? raw.error ?? `Trace fetch failed: ${res.status}`);
  const evals = Array.isArray(raw.evaluations) ? raw.evaluations : [];
  return {
    run_id: raw.run_id ?? runId,
    summary: raw.summary ?? null,
    steps: Array.isArray(raw.steps) ? raw.steps : [],
    step_count: Number(raw.step_count ?? (Array.isArray(raw.steps) ? raw.steps.length : 0)),
    evaluations: evals,
    latest_evaluation: raw.latest_evaluation ?? (evals[0] ?? null),
    telemetry_explicit_nulls: Boolean(raw.telemetry_explicit_nulls),
  };
}

export async function runOrpoEvaluation(runId: string): Promise<OrpoEvaluationRecord> {
  const res = await prismFetch(`${BASE}/orpo/evaluate/${encodeURIComponent(runId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Evaluation failed: ${res.status}`);
  return data as OrpoEvaluationRecord;
}

export async function runOrpoReplaySimulation(payload?: {
  title?: string;
  description?: string;
}): Promise<OrpoReplayReport> {
  const res = await prismFetch(`${BASE}/orpo/replay`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Replay simulation failed: ${res.status}`);
  return data as OrpoReplayReport;
}

export async function proposeOrpoCandidate(payload?: {
  title?: string;
  description?: string;
}): Promise<{ candidate_id: string; status: string; gate_passed: boolean; gate_reasons: string[] }> {
  const res = await prismFetch(`${BASE}/orpo/candidates/propose`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Candidate proposal failed: ${res.status}`);
  return data;
}

export async function promoteOrpoCandidate(
  candidateId: string,
  payload?: { approved_by?: string; note?: string },
): Promise<{ ok: boolean; status: string; candidate_id: string }> {
  const res = await prismFetch(`${BASE}/orpo/candidates/${encodeURIComponent(candidateId)}/promote`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload ?? { approved_by: 'operator' }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Promotion rejected: ${res.status}`);
  return data;
}

export async function rejectOrpoCandidate(
  candidateId: string,
  reason?: string,
): Promise<{ ok: boolean; status: string; candidate_id: string }> {
  const res = await prismFetch(`${BASE}/orpo/candidates/${encodeURIComponent(candidateId)}/reject`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason: reason ?? 'Rejected from UI review.' }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Rejection failed: ${res.status}`);
  return data;
}

export async function validateOrpoTrainingDryRun(minTrainRows = 2): Promise<{
  ok: boolean;
  job_id: string;
  status: string;
  error?: string;
}> {
  const res = await prismFetch(`${BASE}/orpo/train/dry-run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ min_train_rows: minTrainRows }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Dry-run validation failed: ${res.status}`);
  return data;
}

// ── Document Intelligence & Generation Workspace API ─────────────────────────

export type DocumentStageStatus =
  | 'waiting'
  | 'running'
  | 'completed'
  | 'needs_attention'
  | 'failed'
  | 'skipped';

export interface DocumentGenerationStage {
  task_id: string;
  generation_type: 'pdf' | 'excel';
  stage_id: string;
  stage_name: string;
  description: string;
  status: DocumentStageStatus;
  started_at?: string | null;
  completed_at?: string | null;
  duration_ms?: number | null;
  diagnostics?: string | null;
  error_details?: string | null;
}

export interface DocumentResearchSource {
  source_id: string;
  title: string;
  url: string;
  domain: string;
  source_type: string;
  author?: string | null;
  organization?: string | null;
  publication_date?: string | null;
  access_date: string;
  extraction_status: 'extracted' | 'blocked_captcha' | 'inaccessible' | 'timeout' | 'empty' | 'snippet_only' | string;
  verification_status: 'verified' | 'corroborated' | 'conflicting' | 'unverified' | 'unavailable' | string;
  supporting_claims: number;
  error_reason?: string | null;
  relevant_passages?: string[];
  from_cache?: boolean;
}

export interface DocumentEvidenceClaim {
  claim_id: string;
  statement: string;
  topic: string;
  source_id: string;
  source_url: string;
  source_title: string;
  supporting_passage: string;
  publication_date?: string | null;
  extraction_status: string;
  verification_status: string;
  evidence_quality: string;
  corroborating_source_ids?: string[];
  conflict_note?: string | null;
}

export interface DocumentPreviewPage {
  page: number;
  width: number;
  height: number;
  file_name: string;
}

export interface ExcelCellPreview {
  col: string;
  row: number;
  address: string;
  raw: string;
  display: string;
  is_formula: boolean;
  error?: string | null;
  number_format: string;
  bold: boolean;
  is_header: boolean;
}

export interface ExcelSheetPreview {
  name: string;
  row_count: number;
  col_count: number;
  col_widths: number[];
  rows: ExcelCellPreview[][];
  charts: Array<{ title: string; type: string }>;
}

export interface DocumentValidationCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface DocumentArtifact {
  doc_id: string;
  format: 'pdf' | 'excel';
  title: string;
  template: string;
  file_name: string;
  file_path: string;
  file_size: number;
  created_at: string;
  page_count: number;
  auto_repaired?: boolean;
  formula_count?: number;
  error_count?: number;
  warnings: string[];
  checks: DocumentValidationCheck[];
  preview_pages: DocumentPreviewPage[];
  workbook_preview?: {
    title: string;
    subtitle: string;
    sheets: ExcelSheetPreview[];
  } | null;
}

export interface AgentDocumentState {
  run_id: string;
  enabled: boolean;
  active: boolean;
  generation_type: 'pdf' | 'excel' | null;
  state_seq: number;
  stages: DocumentGenerationStage[];
  research: {
    required: boolean;
    sources: DocumentResearchSource[];
    claims: DocumentEvidenceClaim[];
    conflicts: Array<{ claim_ids: string[]; source_ids: string[]; summary: string }>;
    limitations: string[];
    stats?: Record<string, number>;
  };
  artifacts: DocumentArtifact[];
  active_document_id: string | null;
  updated_at: string;
}

export async function getAgentDocumentState(agentId: string): Promise<AgentDocumentState> {
  const res = await prismFetch(`${BASE}/agents/${encodeURIComponent(agentId)}/documents`, {
    cache: 'no-store',
  });
  if (!res.ok) throw new Error(`Failed to fetch document state: ${res.status}`);
  return (await res.json()) as AgentDocumentState;
}

export function streamAgentDocumentState(
  agentId: string,
  onState: (state: AgentDocumentState) => void,
): () => void {
  let closed = false;
  let es: EventSource | null = null;
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let streamAbort: AbortController | null = null;

  const stopAll = () => {
    if (es) {
      es.close();
      es = null;
    }
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (streamAbort) {
      streamAbort.abort();
      streamAbort = null;
    }
  };

  const startPollingFallback = () => {
    if (closed || pollTimer) return;
    pollTimer = setInterval(async () => {
      if (closed) return;
      try {
        const st = await getAgentDocumentState(agentId);
        onState(st);
        if (!st.active && (st.artifacts?.length ?? 0) > 0) {
          stopAll();
        }
      } catch {
        // retry on next tick
      }
    }, 1000);
  };

  if (isTauri()) {
    const controller = new AbortController();
    streamAbort = controller;
    void (async () => {
      try {
        const response = await prismFetch(
          `${BASE}/agents/${encodeURIComponent(agentId)}/documents/stream`,
          {
            headers: { Accept: 'text/event-stream' },
            cache: 'no-store',
            signal: controller.signal,
          },
        );
        if (!response.ok || !response.body) throw new Error(`Document stream failed: ${response.status}`);
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (!closed) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() ?? '';
          for (const frame of frames) {
            const data = frame
              .split(/\r?\n/)
              .filter((line) => line.startsWith('data:'))
              .map((line) => line.slice(5).trimStart())
              .join('\n');
            if (!data) continue;
            try {
              const payload = JSON.parse(data) as { state?: AgentDocumentState; done?: boolean };
              if (payload.state) onState(payload.state);
              if (payload.done) {
                stopAll();
                return;
              }
            } catch {
              // ignore malformed SSE chunk
            }
          }
        }
        if (!closed) startPollingFallback();
      } catch {
        if (!closed && !controller.signal.aborted) startPollingFallback();
      }
    })();
  } else {
    es = new EventSource(`${BASE}/agents/${encodeURIComponent(agentId)}/documents/stream`);
    es.onmessage = (evt) => {
      try {
        const payload = JSON.parse(evt.data) as { state?: AgentDocumentState; done?: boolean };
        if (payload.state) onState(payload.state);
        if (payload.done) stopAll();
      } catch {
        // ignore malformed frame
      }
    };
    es.onerror = () => {
      es?.close();
      es = null;
      startPollingFallback();
    };
  }

  getAgentDocumentState(agentId)
    .then((st) => {
      if (!closed) onState(st);
    })
    .catch(() => undefined);

  return () => {
    closed = true;
    stopAll();
  };
}

export async function fetchDocumentPageBlobUrl(
  agentId: string,
  docId: string,
  pageNum: number,
): Promise<string> {
  const res = await prismFetch(
    `${BASE}/agents/${encodeURIComponent(agentId)}/documents/${encodeURIComponent(docId)}/pages/${pageNum}`,
    { cache: 'no-store' },
  );
  if (!res.ok) throw new Error(`Unable to render page ${pageNum}`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export async function downloadAgentDocument(
  agentId: string,
  docId: string,
  fileName: string,
): Promise<void> {
  const res = await prismFetch(
    `${BASE}/agents/${encodeURIComponent(agentId)}/documents/${encodeURIComponent(docId)}/download`,
    { cache: 'no-store' },
  );
  if (!res.ok) throw new Error(`Download failed (${res.status})`);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export async function regenerateAgentDocument(
  agentId: string,
  docId: string,
  template?: string,
): Promise<{ ok: boolean; artifact: DocumentArtifact; state: AgentDocumentState }> {
  const res = await prismFetch(
    `${BASE}/agents/${encodeURIComponent(agentId)}/documents/${encodeURIComponent(docId)}/regenerate`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(template ? { template } : {}),
    },
  );
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `Regenerate failed (${res.status})`);
  return data;
}

export async function revealDocumentLocation(filePath: string): Promise<void> {
  if (!isTauri() || !filePath) return;
  await invoke('reveal_in_file_manager', { path: filePath });
}
