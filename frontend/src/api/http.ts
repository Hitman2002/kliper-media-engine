/** REST client for the control plane. It never retries a request on its own. */
import { ApiError, httpError } from './errors';
import type {
  Channel,
  ChannelCreate,
  ConfigWrite,
  ControlApi,
  LifecycleAction,
  OperationAccepted,
  OperationView,
  Telemetry,
} from './types';

const API = '/api/v1';
const TIMEOUT_MS = 8000;

interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export class HttpControlApi implements ControlApi {
  constructor(
    private readonly token: string,
    private readonly fetcher: typeof fetch = (input, init) => fetch(input, init),
  ) {}

  private async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const timeout = AbortSignal.timeout(TIMEOUT_MS);
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.token}`,
      ...options.headers,
    };
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    let response: Response;
    try {
      response = await this.fetcher(path, {
        method: options.method ?? 'GET',
        headers,
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
        signal: options.signal ? AbortSignal.any([options.signal, timeout]) : timeout,
        cache: 'no-store',
      });
    } catch (error) {
      if (options.signal?.aborted) throw error;
      throw new ApiError(0, 'Nema odgovora od servisa.', 'unknown');
    }
    if (!response.ok) {
      const data: unknown = await response.json().catch(() => null);
      const detail = (data as { detail?: unknown } | null)?.detail;
      throw httpError(response.status, typeof detail === 'string' ? detail : undefined);
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiError(response.status, 'Odgovor servisa nije čitljiv.', 'unknown');
    }
  }

  listChannels(signal?: AbortSignal) {
    return this.request<Channel[]>(`${API}/channels`, { signal });
  }

  getChannel(id: string, signal?: AbortSignal) {
    return this.request<Channel>(`${API}/channels/${encodeURIComponent(id)}`, { signal });
  }

  createChannel(body: ChannelCreate) {
    return this.request<Channel>(`${API}/channels`, { method: 'POST', body });
  }

  replaceConfig(id: string, body: ConfigWrite, revision: number) {
    return this.request<Channel>(`${API}/channels/${encodeURIComponent(id)}/configuration`, {
      method: 'PUT',
      body,
      headers: { 'If-Match': `"${revision}"` },
    });
  }

  telemetry(id: string, signal?: AbortSignal) {
    return this.request<Telemetry>(`${API}/channels/${encodeURIComponent(id)}/telemetry`, {
      signal,
    });
  }

  lifecycle(id: string, action: LifecycleAction, key: string, revision: number) {
    const headers: Record<string, string> = { 'Idempotency-Key': key };
    // The backend stores the expected revision with the key. Stop is queued without one.
    if (action === 'start') headers['If-Match'] = `"${revision}"`;
    return this.request<OperationAccepted>(
      `${API}/channels/${encodeURIComponent(id)}/${action}`,
      { method: 'POST', headers },
    );
  }

  operation(operationId: string, signal?: AbortSignal) {
    return this.request<OperationView>(`${API}/operations/${encodeURIComponent(operationId)}`, {
      signal,
    });
  }

  async health(signal?: AbortSignal) {
    const probe = async (path: string) => {
      try {
        return (await this.fetcher(path, { signal, cache: 'no-store' })).ok;
      } catch (error) {
        if (signal?.aborted) throw error;
        return false;
      }
    };
    const [live, ready] = await Promise.all([probe('/health/live'), probe('/health/ready')]);
    return { live, ready };
  }
}
