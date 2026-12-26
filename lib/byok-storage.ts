/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * lib/byok-storage.ts
 * ────────────────────
 * Bring Your Own Key (BYOK) manager for all AI API providers in PrismSpace.
 * Supports secure browser storage, masking, key validation, and model mappings.
 */
import { isTauri } from '@tauri-apps/api/core';
import { prismFetch } from '@/lib/desktop-api';
import {
  getAiProviderStatus,
  removeAiProviderKey,
  setAiProviderKey,
  testAiProviderKey,
  type AiProviderCredentialStatus,
} from '@/lib/desktop-settings';
import { getCachedOllamaModels, type OllamaModelInfo } from '@/lib/ollama-client';

export type ByokProviderId =
  | 'groq'
  | 'nvidia'
  | 'openai'
  | 'anthropic'
  | 'google'
  | 'openrouter'
  | 'deepseek';

export type AiProviderId = ByokProviderId | 'ollama';

export const OLLAMA_LOCAL_PROVIDER = {
  id: 'ollama' as const,
  name: 'Ollama (Local)',
  company: 'Ollama',
  description: 'Local open-weight models running on your device via Ollama — no API key required.',
  color: '#00df81',
  isLocal: true,
  requiresApiKey: false,
};

export interface ByokModelSpec {
  id: string;
  name: string;
  badge?: string;
  description?: string;
  recommended?: boolean;
}

export interface ByokProviderConfig {
  id: ByokProviderId;
  name: string;
  company: string;
  envKey: string;
  keyPrefix: string;
  placeholder: string;
  docUrl: string;
  description: string;
  color: string;
  models: ByokModelSpec[];
}

export const BYOK_PROVIDERS: ByokProviderConfig[] = [
  {
    id: 'groq',
    name: 'Groq Cloud',
    company: 'Groq',
    envKey: 'GROQ_API_KEY',
    keyPrefix: 'gsk_',
    placeholder: 'gsk_...',
    docUrl: 'https://console.groq.com/keys',
    description: 'Ultra-low latency LPU engine for lightning inference.',
    color: '#F55036',
    models: [
      { id: 'openai/gpt-oss-120b', name: 'GPT-OSS 120B (Groq)', badge: 'Recommended', recommended: true, description: 'Fast high-accuracy open-weight model on Groq LPUs' },
      { id: 'openai/gpt-oss-20b', name: 'GPT-OSS 20B (Groq)', badge: 'Ultra-Fast', description: 'Lightweight low-latency model on Groq LPUs' },
      { id: 'qwen/qwen3.8-27b', name: 'Qwen 3.8 27B (Groq)', badge: 'Balanced', description: 'Strong reasoning and tool-calling performance' },
    ],
  },
  {
    id: 'nvidia',
    name: 'NVIDIA NIM',
    company: 'NVIDIA',
    envKey: 'NVIDIA_API_KEY',
    keyPrefix: 'nvapi-',
    placeholder: 'nvapi-...',
    docUrl: 'https://build.nvidia.com/explore/discover',
    description: 'Accelerated cloud microservices with thinking and multi-agent reasoning.',
    color: '#76B900',
    models: [
      { id: 'nvidia/nemotron-3.5-lightning-30b-a3b', name: 'Nemotron 3.5 30B', badge: 'Thinking', recommended: true, description: 'NVIDIA hybrid thinking architecture with reasoning budget' },
      { id: 'nvidia/nemotron-3.5-super-vl-120b-a12b', name: 'Nemotron 3.5 Super 120B', badge: 'High Perf', description: 'High-capacity NVIDIA NIM flagship model' },
      { id: 'nvidia/nemotron-3.5-bolt-e4b', name: 'Nemotron 3.5 Bolt', badge: 'Ultra-Fast', description: 'Low-latency NVIDIA NIM verifier and utility model' },
      { id: 'qwen/qwen4-35b-a3b', name: 'Qwen 4 35B A3B NIM', badge: 'Balanced', description: 'Strong reasoning and code generation on NVIDIA NIM' },
    ],
  },
  {
    id: 'openai',
    name: 'OpenAI',
    company: 'OpenAI',
    envKey: 'OPENAI_API_KEY',
    keyPrefix: 'sk-',
    placeholder: 'sk-proj-...',
    docUrl: 'https://platform.openai.com/api-keys',
    description: 'Industry-standard flagship multimodal and reasoning intelligence.',
    color: '#10A37F',
    models: [
      { id: 'gpt-4o', name: 'GPT-4o Omnimodel', badge: 'Flagship', recommended: true, description: 'High-intelligence flagship multimodal model' },
      { id: 'gpt-4o-mini', name: 'GPT-4o Mini', badge: 'Speed / Cost', description: 'Fast, lightweight agent orchestration model' },
      { id: 'o1-preview', name: 'OpenAI o1 Preview', badge: 'Deep Thought', description: 'Extended reasoning benchmark leader' },
      { id: 'o3-mini', name: 'OpenAI o3-mini', badge: 'STEM Reasoning', description: 'High-speed reasoning model specialized for coding' },
    ],
  },
  {
    id: 'anthropic',
    name: 'Anthropic Claude',
    company: 'Anthropic',
    envKey: 'ANTHROPIC_API_KEY',
    keyPrefix: 'sk-ant-',
    placeholder: 'sk-ant-api03-...',
    docUrl: 'https://console.anthropic.com/settings/keys',
    description: 'Premier developer models recognized for exceptional coding and tool usage.',
    color: '#D97706',
    models: [
      { id: 'claude-3-7-sonnet-latest', name: 'Claude 3.7 Sonnet', badge: 'Hybrid CoT', recommended: true, description: 'Frontier model featuring hybrid thinking and deep coding power' },
      { id: 'claude-3-5-sonnet-latest', name: 'Claude 3.5 Sonnet', badge: 'Exceptional Craft', description: 'The gold standard in software engineering and synthesis' },
      { id: 'claude-3-5-haiku-latest', name: 'Claude 3.5 Haiku', badge: 'Instantaneous', description: 'Near-instant sub-agent execution with high precision' },
    ],
  },
  {
    id: 'google',
    name: 'Google Gemini',
    company: 'Google',
    envKey: 'GEMINI_API_KEY',
    keyPrefix: 'AIza',
    placeholder: 'AIzaSy...',
    docUrl: 'https://aistudio.google.com/app/apikey',
    description: 'Massive 2M context window with lightning-fast multimodal reasoning.',
    color: '#1C7DFF',
    models: [
      { id: 'gemini-2.0-flash', name: 'Gemini 2.0 Flash', badge: 'Next-Gen', recommended: true, description: 'Real-time multi-agent speed with cutting edge latency' },
      { id: 'gemini-1.5-pro', name: 'Gemini 1.5 Pro', badge: '2M Context', description: 'Processes entire repositories and large data dumps in one shot' },
      { id: 'gemini-1.5-flash', name: 'Gemini 1.5 Flash', badge: 'High Throughput', description: 'Quick and economical agent node engine' },
    ],
  },
  {
    id: 'openrouter',
    name: 'OpenRouter',
    company: 'OpenRouter',
    envKey: 'OPENROUTER_API_KEY',
    keyPrefix: 'sk-or-',
    placeholder: 'sk-or-v1-...',
    docUrl: 'https://openrouter.ai/keys',
    description: 'Universal unified API access to hundreds of open-source & proprietary models.',
    color: '#6366F1',
    models: [
      { id: 'anthropic/claude-3.7-sonnet', name: 'Claude 3.7 Sonnet (OpenRouter)', badge: 'Hybrid CoT', recommended: true, description: 'Anthropic frontier hybrid thinking model via OpenRouter' },
      { id: 'anthropic/claude-3.5-sonnet', name: 'Claude 3.5 Sonnet (OpenRouter)', badge: 'Universal', description: 'Routed via OpenRouter infrastructure' },
      { id: 'deepseek/deepseek-r1', name: 'DeepSeek R1 (OpenRouter)', badge: 'Reasoning', description: 'Open weights reasoning accessible without waitlists' },
      { id: 'meta-llama/llama-3.3-70b-instruct', name: 'LLaMA 3.3 70B (OpenRouter)', badge: 'Open Weights', description: 'Full open-weight powerhouse' },
      { id: 'google/gemini-2.0-flash-001', name: 'Gemini 2.0 Flash (OpenRouter)', badge: 'Ultra-Fast', description: 'High-speed multimodal intelligence via OpenRouter' },
      { id: 'openai/gpt-4o', name: 'GPT-4o (OpenRouter)', badge: 'Multimodal', description: 'Flagship OpenAI model through OpenRouter' },
      { id: 'mistralai/mistral-large-2411', name: 'Mistral Large (OpenRouter)', badge: 'Top MoE', description: 'Mistral flagship reasoning and synthesis' },
      { id: 'qwen/qwen-2.5-72b-instruct', name: 'Qwen 2.5 72B (OpenRouter)', badge: 'Coding Leader', description: 'Exceptional open coding and mathematics' },
    ],
  },
  {
    id: 'deepseek',
    name: 'DeepSeek API',
    company: 'DeepSeek',
    envKey: 'DEEPSEEK_API_KEY',
    keyPrefix: 'sk-',
    placeholder: 'sk-...',
    docUrl: 'https://platform.deepseek.com/api_keys',
    description: 'State-of-the-art reasoning and coding models at unmatched cost-efficiency.',
    color: '#4D6BFE',
    models: [
      { id: 'deepseek-chat', name: 'DeepSeek-V3 Chat', badge: 'Economical', recommended: true, description: '671B MoE model rivaling top closed models' },
      { id: 'deepseek-reasoner', name: 'DeepSeek-R1 Reasoner', badge: 'Deep Reasoning', description: 'Reinforcement learning reasoning model with full chain-of-thought' },
    ],
  },
];

const LEGACY_BYOK_STORAGE_KEY = 'prism_byok_api_keys';

// Non-Tauri in-memory session storage (never persisted as plaintext in localStorage/sessionStorage)
const memoryApiKeys: Record<string, string> = {};
let desktopStatusCache: Record<string, AiProviderCredentialStatus> = {};
let desktopKeyringAvailable = true;
let desktopKeyringError: string | null = null;
let legacyMigrationDone = false;

/**
 * Migrate any legacy plaintext BYOK keys from localStorage into OS credential storage
 * (on desktop) or in-memory session storage (on web), then wipe localStorage.
 */
export async function migrateLegacyPlaintextByokKeys(): Promise<void> {
  if (typeof window === 'undefined' || legacyMigrationDone) return;
  legacyMigrationDone = true;

  let legacyRaw: string | null = null;
  try {
    legacyRaw = localStorage.getItem(LEGACY_BYOK_STORAGE_KEY);
  } catch {
    return;
  }
  if (!legacyRaw) return;

  try {
    const parsed = JSON.parse(legacyRaw) as Record<string, unknown>;
    if (parsed && typeof parsed === 'object') {
      for (const [rawProvider, rawValue] of Object.entries(parsed)) {
        if (typeof rawValue !== 'string' || !rawValue.trim()) continue;
        const prov = rawProvider.toLowerCase();
        if (isTauri()) {
          try {
            const st = await setAiProviderKey(prov, rawValue.trim());
            desktopStatusCache[prov] = st;
          } catch {
            memoryApiKeys[prov] = rawValue.trim();
          }
        } else {
          memoryApiKeys[prov] = rawValue.trim();
        }
      }
    }
  } catch {
    // Ignore malformed legacy payload and remove it anyway
  }

  try {
    localStorage.removeItem(LEGACY_BYOK_STORAGE_KEY);
  } catch {
    // ignore
  }
  window.dispatchEvent(new CustomEvent('prism:byok-updated', { detail: { migrated: true } }));
}

/**
 * Refresh masked provider credential statuses from OS credential storage on desktop.
 */
export async function syncDesktopProviderStatuses(): Promise<AiProviderCredentialStatus[]> {
  if (!isTauri()) return [];
  try {
    const snapshot = await getAiProviderStatus();
    desktopKeyringAvailable = snapshot.keyringAvailable;
    desktopKeyringError = snapshot.keyringError;
    const nextCache: Record<string, AiProviderCredentialStatus> = {};
    for (const item of snapshot.providers) {
      nextCache[item.provider.toLowerCase()] = item;
    }
    desktopStatusCache = nextCache;
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('prism:byok-updated', { detail: { synced: true } }));
    }
    return snapshot.providers;
  } catch (err) {
    desktopKeyringAvailable = false;
    desktopKeyringError = err instanceof Error ? err.message : 'OS credential storage unavailable';
    return [];
  }
}

export function getDesktopKeyringState(): {
  available: boolean;
  error: string | null;
} {
  return { available: desktopKeyringAvailable, error: desktopKeyringError };
}

export function getProviderMaskedKey(provider: string): string | null {
  const normalized = provider.toLowerCase();
  if (isTauri()) {
    const status = desktopStatusCache[normalized];
    return status?.configured ? status.masked || '••••••••' : null;
  }
  const raw = memoryApiKeys[normalized];
  return raw ? maskApiKey(raw) : null;
}

export function getConfiguredProvidersSnapshot(): Record<string, string> {
  const result: Record<string, string> = {};
  for (const prov of BYOK_PROVIDERS) {
    const masked = getProviderMaskedKey(prov.id);
    if (masked) {
      result[prov.id] = masked;
    }
  }
  return result;
}

export function getDesktopStatusCache(): Record<string, AiProviderCredentialStatus> {
  return { ...desktopStatusCache };
}

/**
 * Retrieve raw in-memory API keys (Web session only; empty in Tauri desktop where
 * OS keyring + Python runtime env holds credentials safely).
 */
export function getAllStoredApiKeys(): Record<string, string> {
  if (isTauri()) return {};
  return { ...memoryApiKeys };
}

/**
 * Get raw in-memory key for a specific provider (returns null in Tauri desktop so
 * private keys are never exposed back to the WebView after saving).
 */
export function getStoredApiKey(provider: string): string | null {
  if (isTauri()) return null;
  return memoryApiKeys[provider.toLowerCase()] || null;
}

export async function saveProviderApiKeyAsync(
  provider: string,
  key: string,
): Promise<AiProviderCredentialStatus | null> {
  const normalized = provider.toLowerCase();
  const cleanKey = key.trim();
  if (!cleanKey) {
    await removeProviderApiKeyAsync(normalized);
    return null;
  }

  if (isTauri()) {
    const status = await setAiProviderKey(normalized, cleanKey);
    desktopStatusCache[normalized] = status;
    await syncDesktopProviderStatuses();
    return status;
  }

  memoryApiKeys[normalized] = cleanKey;
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:byok-updated', { detail: { provider: normalized } }));
  }
  return {
    provider: normalized,
    envKey: BYOK_PROVIDERS.find((p) => p.id === normalized)?.envKey || '',
    configured: true,
    masked: maskApiKey(cleanKey),
    source: 'session_memory',
  };
}

export async function removeProviderApiKeyAsync(provider: string): Promise<void> {
  const normalized = provider.toLowerCase();
  if (isTauri()) {
    const status = await removeAiProviderKey(normalized);
    desktopStatusCache[normalized] = status;
    await syncDesktopProviderStatuses();
    return;
  }

  delete memoryApiKeys[normalized];
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('prism:byok-updated', { detail: { provider: normalized } }));
  }
}

/**
 * Save or update a BYOK key (fire-and-forget wrapper for synchronous callers).
 */
export function setStoredApiKey(provider: string, key: string): void {
  void saveProviderApiKeyAsync(provider, key).catch((err) => {
    console.error('Failed to store BYOK key', err);
  });
}

/**
 * Remove a stored BYOK key (fire-and-forget wrapper for synchronous callers).
 */
export function removeStoredApiKey(provider: string): void {
  void removeProviderApiKeyAsync(provider).catch((err) => {
    console.error('Failed to remove BYOK key', err);
  });
}

/**
 * Check if a provider has a configured key in OS credential storage (desktop)
 * or current in-memory session (web).
 */
export function isProviderConfigured(provider: string): boolean {
  const normalized = provider.toLowerCase();
  if (isTauri()) {
    return Boolean(desktopStatusCache[normalized]?.configured);
  }
  const key = memoryApiKeys[normalized];
  return Boolean(key && key.trim().length > 3);
}

/**
 * Format a masked preview of an API key (e.g., "sk-ant...8f2a").
 */
export function maskApiKey(key: string): string {
  if (!key) return '';
  const trimmed = key.trim();
  if (trimmed.length <= 8) return '••••••••';
  const prefix = trimmed.slice(0, Math.min(6, Math.floor(trimmed.length / 3)));
  const suffix = trimmed.slice(-4);
  return `${prefix}...${suffix}`;
}

/**
 * Find provider id given a model ID string (or explicit provider hint).
 */
export function getProviderForModel(modelId: string, explicitProvider?: string): AiProviderId {
  if (explicitProvider === 'ollama') return 'ollama';
  const trimmed = (modelId || '').trim();
  const m = trimmed.toLowerCase();
  if (m.startsWith('ollama/')) return 'ollama';

  // 1. Direct exact match in BYOK_PROVIDERS
  for (const provider of BYOK_PROVIDERS) {
    if (provider.models.some((spec) => spec.id === trimmed)) {
      return provider.id;
    }
  }

  // 2. Discovered local Ollama models
  if (getCachedOllamaModels().some((om) => om.id === trimmed)) {
    return 'ollama';
  }

  // 3. OpenRouter explicit prefix always routes to openrouter
  if (m.startsWith('openrouter/')) return 'openrouter';

  // 4. Known vendor-specific prefixes
  if (m.startsWith('nvidia/') || m.includes('nemotron') || m === 'qwen/qwen4-35b-a3b') return 'nvidia';
  if (m.startsWith('openai/') || m.startsWith('gpt-') || m.startsWith('o1') || m.startsWith('o3')) return 'openai';
  if (m.startsWith('claude-') || (m.includes('anthropic') && !m.includes('/'))) return 'anthropic';
  if (m.startsWith('gemini-') || (m.includes('google') && !m.includes('/'))) return 'google';
  if (m.startsWith('deepseek-') && !m.includes('distill') && !m.includes('/')) return 'deepseek';

  // 5. Local Ollama tag style (e.g., "llama3.2:latest", "qwen2.5:7b") not belonging to cloud BYOK
  if (m.includes(':') && !m.includes('/')) return 'ollama';

  // 6. Any slashes from vendor models not owned directly (e.g. "qwen/...", "mistralai/...")
  if (m.includes('/')) {
    if (m.startsWith('meta/') || m.startsWith('deepseek-ai/')) return 'nvidia';
    return 'openrouter';
  }

  return 'groq';
}

/**
 * Get all unified prompt models across cloud BYOK providers and local Ollama models.
 */
export function getAllPromptModels(
  keysMap?: Record<string, string>,
  ollamaModelsOverride?: OllamaModelInfo[],
): {
  id: string;
  name: string;
  provider: AiProviderId;
  badge?: string;
  hasCustomKey?: boolean;
  isLocal?: boolean;
  requiresApiKey?: boolean;
}[] {
  const models: {
    id: string;
    name: string;
    provider: AiProviderId;
    badge?: string;
    hasCustomKey?: boolean;
    isLocal?: boolean;
    requiresApiKey?: boolean;
  }[] = [];

  for (const provider of BYOK_PROVIDERS) {
    const hasKey = keysMap
      ? Boolean(keysMap[provider.id] && keysMap[provider.id].trim().length > 3)
      : isProviderConfigured(provider.id);
    for (const mod of provider.models) {
      models.push({
        id: mod.id,
        name: mod.name,
        provider: provider.id,
        badge: mod.badge || provider.name,
        hasCustomKey: hasKey,
        isLocal: false,
        requiresApiKey: true,
      });
    }
  }

  const localModels = ollamaModelsOverride ?? getCachedOllamaModels();
  for (const localModel of localModels) {
    models.push({
      id: localModel.id,
      name: localModel.name,
      provider: 'ollama',
      badge: localModel.parameter_size
        ? `Local · ${localModel.parameter_size} · No Key`
        : 'Local · No Key',
      hasCustomKey: false,
      isLocal: true,
      requiresApiKey: false,
    });
  }

  return models;
}

const ROLE_PROVIDER_PRIORITY: Record<'planner' | 'analyst' | 'verifier', ByokProviderId[]> = {
  planner: ['anthropic', 'openai', 'google', 'deepseek', 'openrouter', 'nvidia', 'groq'],
  analyst: ['openai', 'google', 'nvidia', 'anthropic', 'openrouter', 'deepseek', 'groq'],
  verifier: ['groq', 'google', 'openai', 'nvidia', 'anthropic', 'openrouter', 'deepseek'],
};

function pickModelForRole(
  providerId: ByokProviderId,
  role: 'planner' | 'analyst' | 'verifier',
  usedModels: Set<string>,
): string | null {
  const cfg = BYOK_PROVIDERS.find((p) => p.id === providerId);
  if (!cfg || cfg.models.length === 0) return null;

  const unused = cfg.models.filter((m) => !usedModels.has(m.id));
  const pool = unused.length > 0 ? unused : cfg.models;

  if (role === 'verifier') {
    const fast = pool.find((m) =>
      /flash|mini|20b|haiku|instant|chat|lightning/i.test(`${m.id} ${m.badge || ''}`),
    );
    if (fast) return fast.id;
  }

  if (role === 'analyst') {
    const secondary = unused.find((m) => !m.recommended) || pool[0];
    if (secondary && usedModels.size > 0 && pool.length > 1) {
      return secondary.id;
    }
  }

  const recommended = pool.find((m) => m.recommended);
  return (recommended || pool[0]).id;
}

/**
 * Intelligently assign distinct, role-matched models across swarm nodes
 * using only providers that already have BYOK keys configured.
 */
export function getIntelligentByokWorkerModels(
  keysMap?: Record<string, string>,
  count = 4,
): string[] {
  const keys = keysMap ?? getConfiguredProvidersSnapshot();
  const configured = BYOK_PROVIDERS
    .filter((p) =>
      keysMap ? Boolean(keys[p.id] && keys[p.id].trim().length > 3) : isProviderConfigured(p.id),
    )
    .map((p) => p.id);

  const fallback = 'nvidia/nemotron-3.5-lightning-30b-a3b';
  if (configured.length === 0) {
    return Array.from({ length: count }, () => fallback);
  }

  const roles: ('planner' | 'analyst' | 'verifier')[] = ['planner', 'analyst', 'analyst', 'verifier'];
  const usedProviders = new Set<ByokProviderId>();
  const usedModels = new Set<string>();
  const assigned: string[] = [];

  for (let i = 0; i < count; i++) {
    const role = roles[i] ?? 'analyst';
    const order = ROLE_PROVIDER_PRIORITY[role];
    const configuredRanked = order.filter((id) => configured.includes(id));

    // Prefer an unused configured provider first so nodes leverage model diversity
    const chosenProvider =
      configuredRanked.find((id) => !usedProviders.has(id)) || configuredRanked[0];

    usedProviders.add(chosenProvider);
    const modelId = pickModelForRole(chosenProvider, role, usedModels) || fallback;
    usedModels.add(modelId);
    assigned.push(modelId);
  }

  return assigned;
}

export interface KeyVerificationResult {
  valid: boolean;
  provider: ByokProviderId | string;
  message?: string;
  error?: string;
  details?: {
    label?: string;
    usage?: string;
    limit?: string;
    is_free_tier?: boolean;
    models_available?: number;
    [key: string]: any;
  };
}

/**
 * Validate an API key for a provider via backend verification route or direct provider auth endpoint.
 */
export async function verifyApiKey(
  provider: ByokProviderId | string,
  key?: string | null,
): Promise<KeyVerificationResult> {
  const cleanKey = (key ?? '').trim();
  const normalized = provider.toLowerCase();

  // In Tauri desktop mode, test either the entered key or the saved OS-keyring key
  // directly through Rust -> loopback Python backend without exposing stored keys to WebView.
  if (isTauri()) {
    try {
      const data = await testAiProviderKey(normalized, cleanKey || undefined);
      return {
        valid: Boolean(data?.valid),
        provider: normalized,
        message: typeof data?.message === 'string' ? data.message : undefined,
        error: typeof data?.error === 'string' ? data.error : undefined,
        details: data?.details,
      };
    } catch (err) {
      return {
        valid: false,
        provider: normalized,
        error: err instanceof Error ? err.message : 'Failed to test API key.',
      };
    }
  }

  if (!cleanKey) {
    return {
      valid: false,
      provider: normalized,
      error: 'Please enter an API key.',
    };
  }

  if (cleanKey.length < 6) {
    return {
      valid: false,
      provider: normalized,
      error: 'API key is too short.',
    };
  }

  // 1. Try server-side verification proxy (/api/byok/verify)
  try {
    const res = await prismFetch('/api/byok/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider: normalized, apiKey: cleanKey }),
    });

    if (res.ok) {
      const data = await res.json();
      return data;
    }

    const errData = await res.json().catch(() => null);
    if (errData?.error) {
      return {
        valid: false,
        provider: normalized,
        error: errData.error,
        details: errData.details,
      };
    }
  } catch {
    // Fall back to direct client check if Next.js proxy unreachable
  }

  // 2. Direct client fallback for OpenRouter
  if (normalized === 'openrouter') {
    try {
      const directRes = await fetch('https://openrouter.ai/api/v1/auth/key', {
        headers: {
          Authorization: `Bearer ${cleanKey}`,
          'HTTP-Referer': 'https://prismspace.app',
          'X-Title': 'PrismSpace',
        },
      });
      const data = await directRes.json();
      if (directRes.ok && data?.data) {
        return {
          valid: true,
          provider: 'openrouter',
          message: 'OpenRouter key active & authorized.',
          details: {
            label: data.data.label || 'Standard Key',
            usage: data.data.usage != null ? `$${Number(data.data.usage).toFixed(4)}` : undefined,
            limit: data.data.limit != null ? `$${Number(data.data.limit).toFixed(2)}` : 'Unlimited',
            is_free_tier: data.data.is_free_tier,
          },
        };
      }
      return {
        valid: false,
        provider: 'openrouter',
        error: data?.error?.message || `OpenRouter rejected key (HTTP ${directRes.status})`,
      };
    } catch (err: any) {
      return {
        valid: false,
        provider: 'openrouter',
        error: `Could not reach OpenRouter API: ${err.message}`,
      };
    }
  }

  // Basic syntax verification fallback for others
  const provConfig = BYOK_PROVIDERS.find((p) => p.id === normalized);
  if (provConfig && provConfig.keyPrefix && !cleanKey.startsWith(provConfig.keyPrefix)) {
    return {
      valid: false,
      provider: normalized,
      error: `Key does not start with standard prefix "${provConfig.keyPrefix}"`,
    };
  }

  return {
    valid: true,
    provider: normalized,
    message: 'Key format verified.',
  };
}
