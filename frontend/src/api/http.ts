/** REST client for the control plane. It never retries a request on its own. */
import { ApiError, httpError } from './errors';
import * as valid from './validate';
import type {
  ChannelCreate,
  ConfigWrite,
  ControlApi,
  LifecycleAction,
} from './types';

const API = '/api/v1';

/** A channel answer must be the channel that was asked for. */
const sameChannel = (id: string) => (raw: unknown) => {
  const found = valid.channel(raw);
  if (found.id.toLowerCase() !== id.toLowerCase()) throw new valid.Invalid();
  return found;
};
const sameOperation = (id: string) => (raw: unknown) => {
  const found = valid.operation(raw);
  if (found.id.toLowerCase() !== id.toLowerCase()) throw new valid.Invalid();
  return found;
};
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

  /** Request, then validate the body at the boundary: nothing unvalidated leaves this class. */
  private async checked<T>(
    path: string,
    read: (raw: unknown) => T,
    options: RequestOptions = {},
  ): Promise<T> {
    const response = await this.request<unknown>(path, options);
    return valid.parse(read, response.body, response.status);
  }

  private async request<T>(path: string, options: RequestOptions = {}): Promise<{ body: T; status: number }> {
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
      throw httpError(response.status, (data as { detail?: unknown } | null)?.detail);
    }
    try {
      return { body: (await response.json()) as T, status: response.status };
    } catch {
      throw new ApiError(response.status, 'Odgovor servisa nije čitljiv.', 'unknown');
    }
  }

  listChannels(signal?: AbortSignal) {
    return this.checked(`${API}/channels`, valid.channels, { signal });
  }

  getChannel(id: string, signal?: AbortSignal) {
    return this.checked(`${API}/channels/${encodeURIComponent(id)}`, sameChannel(id), { signal });
  }

  createChannel(body: ChannelCreate) {
    return this.checked(`${API}/channels`, valid.channel, { method: 'POST', body });
  }

  replaceConfig(id: string, body: ConfigWrite, revision: number) {
    return this.checked(`${API}/channels/${encodeURIComponent(id)}/configuration`, sameChannel(id), {
      method: 'PUT',
      body,
      headers: { 'If-Match': `"${revision}"` },
    });
  }

  telemetry(id: string, signal?: AbortSignal) {
    return this.checked(`${API}/channels/${encodeURIComponent(id)}/telemetry`, valid.telemetry, {
      signal,
    });
  }

  lifecycle(id: string, action: LifecycleAction, key: string, revision: number) {
    const headers: Record<string, string> = { 'Idempotency-Key': key };
    // The backend stores the expected revision with the key. Stop is queued without one.
    if (action === 'start') headers['If-Match'] = `"${revision}"`;
    return this.checked(`${API}/channels/${encodeURIComponent(id)}/${action}`, valid.accepted, {
      method: 'POST',
      headers,
    });
  }

  operation(operationId: string, signal?: AbortSignal) {
    return this.checked(`${API}/operations/${encodeURIComponent(operationId)}`, sameOperation(operationId), {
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
