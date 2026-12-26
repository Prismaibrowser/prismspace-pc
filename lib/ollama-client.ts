/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { prismFetch } from '@/lib/desktop-api';

export interface OllamaModelInfo {
  id: string;
  name: string;
  provider: 'ollama';
  local: true;
  requires_api_key: false;
  size: number;
  modified_at: string;
  family?: string | null;
  parameter_size?: string | null;
  quantization_level?: string | null;
  format?: string | null;
  is_embedding?: boolean;
  supports_tools?: boolean | null;
}

export interface OllamaStatusResponse {
  status: 'connected' | 'disconnected' | 'connecting' | 'error';
  reachable: boolean;
  base_url: string;
  version: string | null;
  models: OllamaModelInfo[];
  models_count: number;
  error: string | null;
  setup_guidance: string | null;
}

export interface OllamaPullJob {
  job_id: string;
  model: string;
  base_url: string;
  status: 'starting' | 'downloading' | 'completed' | 'cancelled' | 'error';
  phase: string;
  completed: number;
  total: number;
  percent: number;
  done: boolean;
  cancelled: boolean;
  error: string | null;
}

export const OLLAMA_PROVIDER_META = {
  id: 'ollama' as const,
  name: 'Ollama (Local)',
  company: 'Ollama',
  description: 'Run local open-weight models on your computer with zero API keys.',
  defaultBaseUrl: 'http://localhost:11434',
  downloadUrl: 'https://ollama.com/download',
  color: '#00df81',
  requiresApiKey: false,
  isLocal: true,
};

let cachedModels: OllamaModelInfo[] = [];
let cachedStatus: OllamaStatusResponse | null = null;
let cachedBaseUrl = OLLAMA_PROVIDER_META.defaultBaseUrl;

export function getCachedOllamaModels(): OllamaModelInfo[] {
  return cachedModels;
}

export function getCachedOllamaStatus(): OllamaStatusResponse | null {
  return cachedStatus;
}

export function getCachedOllamaBaseUrl(): string {
  return cachedBaseUrl;
}

export function setCachedOllamaSnapshot(
  status: OllamaStatusResponse,
  enabled = true,
): void {
  cachedStatus = status;
  cachedBaseUrl = status.base_url || cachedBaseUrl;
  cachedModels = enabled && status.reachable ? status.models : [];
  if (typeof window !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent('prism:ollama-updated', {
        detail: { status, enabled, models: cachedModels },
      }),
    );
  }
}

export function clearCachedOllamaModels(): void {
  cachedModels = [];
  if (typeof window !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent('prism:ollama-updated', {
        detail: { status: cachedStatus, enabled: false, models: [] },
      }),
    );
  }
}

export function isValidOllamaUrlInput(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return 'http://localhost:11434';
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null;
    }
    if (!parsed.hostname) return null;
    return `${parsed.protocol}//${parsed.host}${parsed.pathname.replace(/\/+$/, '')}`;
  } catch {
    return null;
  }
}

export async function fetchOllamaStatus(
  baseUrl?: string,
  { publishToCatalogue = true, enabled = true }: { publishToCatalogue?: boolean; enabled?: boolean } = {},
): Promise<OllamaStatusResponse> {
  const params = new URLSearchParams();
  if (baseUrl?.trim()) params.set('base_url', baseUrl.trim());
  const qs = params.toString();
  const res = await prismFetch(`/api/agent-swarm/ollama/status${qs ? `?${qs}` : ''}`, {
    cache: 'no-store',
  });
  const data = (await res.json()) as OllamaStatusResponse;
  if (publishToCatalogue) {
    setCachedOllamaSnapshot(data, enabled);
  }
  return data;
}

export async function testOllamaConnection(
  baseUrl?: string,
  { publishToCatalogue = true, enabled = true }: { publishToCatalogue?: boolean; enabled?: boolean } = {},
): Promise<OllamaStatusResponse> {
  const res = await prismFetch('/api/agent-swarm/ollama/test', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ base_url: baseUrl?.trim() || undefined }),
    cache: 'no-store',
  });
  const data = (await res.json()) as OllamaStatusResponse;
  if (publishToCatalogue) {
    setCachedOllamaSnapshot(data, enabled);
  }
  return data;
}

export async function startOllamaPull(model: string, baseUrl?: string): Promise<OllamaPullJob> {
  const res = await prismFetch('/api/agent-swarm/ollama/pull', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: model.trim(), base_url: baseUrl?.trim() || undefined }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || data?.error || `Failed to start Ollama pull (${res.status})`);
  }
  return data as OllamaPullJob;
}

export async function getOllamaPullStatus(jobId: string): Promise<OllamaPullJob> {
  const res = await prismFetch(`/api/agent-swarm/ollama/pull/${encodeURIComponent(jobId)}`, {
    cache: 'no-store',
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Pull job lookup failed (${res.status})`);
  }
  return data as OllamaPullJob;
}

export async function cancelOllamaPull(jobId: string): Promise<OllamaPullJob> {
  const res = await prismFetch(`/api/agent-swarm/ollama/pull/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || `Failed to cancel pull (${res.status})`);
  }
  return data as OllamaPullJob;
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / Math.pow(1024, idx);
  return `${val >= 10 ? val.toFixed(1) : val.toFixed(2)} ${units[idx]}`;
}
