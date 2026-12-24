import { invoke, isTauri } from '@tauri-apps/api/core';

interface DesktopBackendConfig {
  endpoint: string;
  token: string;
}

let backendConfigPromise: Promise<DesktopBackendConfig> | undefined;
let backendReadyPromise: Promise<void> | undefined;

async function getDesktopBackendConfig(): Promise<DesktopBackendConfig> {
  if (!backendConfigPromise) {
    backendConfigPromise = invoke<DesktopBackendConfig>('backend_config').catch((error) => {
      backendConfigPromise = undefined;
      throw error;
    });
  }
  return backendConfigPromise;
}

async function ensureDesktopBackendReady(): Promise<void> {
  if (!backendReadyPromise) {
    backendReadyPromise = invoke<void>('wait_for_backend_ready').catch((error) => {
      backendReadyPromise = undefined;
      throw error;
    });
  }
  return backendReadyPromise;
}

function mapBackendRoute(url: URL): string {
  const path = url.pathname;

  if (path === '/api/agent-swarm/health') return `/health${url.search}`;
  if (path.startsWith('/api/agent-swarm/')) {
    const backendPath = path.slice('/api/agent-swarm'.length);
    if (backendPath === '/orpo') {
      const view = url.searchParams.get('view') ?? 'status';
      const limit = url.searchParams.get('limit') ?? '20';
      if (view === 'mistakes') {
        const query = new URLSearchParams({ limit });
        const search = url.searchParams.get('q')?.trim();
        if (search) query.set('q', search);
        return `/api/orpo/mistakes?${query.toString()}`;
      }
      if (view === 'preferences') return `/api/orpo/preferences?limit=${encodeURIComponent(limit)}`;
      return `/api/orpo/status${url.search}`;
    }
    if (/^\/agents\/[^/]+\/logs$/.test(backendPath) && url.searchParams.get('format') === 'json') {
      const params = new URLSearchParams(url.searchParams);
      params.delete('format');
      const query = params.toString();
      return `/api${backendPath}/snapshot${query ? `?${query}` : ''}`;
    }
    return `/api${backendPath}${url.search}`;
  }

  if (path === '/api/auth/google/status') {
    if (url.search) return `/api/gmail/status${url.search}`;
    return '/api/gmail/disconnect';
  }
  if (path === '/api/auth/github/status') {
    if (url.search) return `/api/github/status${url.search}`;
    return '/api/github/disconnect';
  }

  return `${path}${url.search}`;
}

/** Keep the existing same-origin web API path while routing Tauri requests to FastAPI. */
export async function prismFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (!isTauri()) return fetch(input, init);

  const source = new URL(input instanceof Request ? input.url : String(input), window.location.href);
  const [config] = await Promise.all([
    getDesktopBackendConfig(),
    ensureDesktopBackendReady(),
  ]);
  const headers = new Headers(input instanceof Request ? input.headers : undefined);
  new Headers(init?.headers).forEach((value, key) => headers.set(key, value));
  headers.set('Authorization', `Bearer ${config.token}`);

  return fetch(`${config.endpoint}${mapBackendRoute(source)}`, {
    ...init,
    method: init?.method ?? (input instanceof Request ? input.method : undefined),
    headers,
    body: init?.body ?? (input instanceof Request ? input.body : undefined),
    cache: init?.cache ?? (input instanceof Request ? input.cache : undefined),
    credentials: 'omit',
  });
}
