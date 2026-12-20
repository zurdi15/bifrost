/** The hub's REST API: base URL + bearer, timeouts, and errors the screens can say. */

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
  ) {
    super(detail || `HTTP ${status}`);
    this.name = 'ApiError';
  }
}

/** The hub could not be reached: no network, the VPN is down, or it timed out. */
export class OfflineError extends Error {
  constructor(readonly timedOut = false) {
    super(timedOut ? 'timeout' : 'offline');
    this.name = 'OfflineError';
  }
}

export interface ClientConfig {
  baseUrl: string;
  token: string | null;
}

const config: ClientConfig = { baseUrl: '', token: null };
let onUnauthorized: (() => void) | null = null;

export function configure(next: Partial<ClientConfig>): void {
  Object.assign(config, next);
}

export function baseUrl(): string {
  return config.baseUrl;
}

export function token(): string | null {
  return config.token;
}

/** Called once when an authenticated request answers 401: the token was revoked. */
export function whenUnauthorized(handler: () => void): void {
  onUnauthorized = handler;
}

/** "hub.example/" → "https://hub.example"; keeps an explicit http:// and a path prefix. */
export function normalizeHubUrl(raw: string): string | null {
  let text = raw.trim();
  if (!text) return null;
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) text = `https://${text}`;
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
  if (url.username || url.password) return null;
  return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined>;
  timeoutMs?: number;
  /** Send the bearer (default true). */
  auth?: boolean;
  /** Another hub than the configured one: onboarding checks a URL before saving it. */
  base?: string;
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  // A race, not an AbortSignal: the native HTTP bridge does not honour aborts.
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new OfflineError(true)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error: unknown) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

async function detailOf(response: Response): Promise<string> {
  const text = await response.text().catch(() => '');
  try {
    const body = JSON.parse(text) as { detail?: unknown };
    if (typeof body.detail === 'string') return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail.map((item: { msg?: string }) => item.msg ?? String(item)).join('; ');
    }
  } catch {
    // not JSON: the text itself, cut
  }
  return text.slice(0, 200);
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const base = options.base ?? config.baseUrl;
  const url = new URL(`${base}/api/v1${path}`);
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== null && value !== undefined) url.searchParams.set(key, String(value));
  }
  const headers: Record<string, string> = { Accept: 'application/json' };
  const authed = options.auth !== false && !!config.token && options.base === undefined;
  if (authed) headers.Authorization = `Bearer ${config.token}`;
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';

  let response: Response;
  try {
    response = await withTimeout(
      fetch(url, {
        method: options.method ?? 'GET',
        headers,
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
      }),
      options.timeoutMs ?? 15_000,
    );
  } catch (error) {
    if (error instanceof OfflineError) throw error;
    throw new OfflineError();
  }
  if (!response.ok) {
    if (response.status === 401 && authed) onUnauthorized?.();
    throw new ApiError(response.status, await detailOf(response));
  }
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  if (!text) return undefined as T;
  const type = response.headers.get('content-type') ?? '';
  return (type.includes('json') ? JSON.parse(text) : text) as T;
}

/** The URL of a hub socket: http(s) → ws(s). */
export function socketUrl(path: string, base = config.baseUrl): string {
  return `${base.replace(/^http/, 'ws')}${path}`;
}
