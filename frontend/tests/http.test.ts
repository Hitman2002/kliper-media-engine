import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../src/api/errors';
import { HttpControlApi } from '../src/api/http';
import type { ConfigWrite } from '../src/api/types';

const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function client(...responses: (Response | Error)[]) {
  const fetcher = vi.fn<typeof fetch>(async () => {
    const next = responses.shift()!;
    if (next instanceof Error) throw next;
    return next;
  });
  return { api: new HttpControlApi('secret-token', fetcher), fetcher };
}

const sent = (fetcher: ReturnType<typeof client>['fetcher'], call = 0) => {
  const [path, init] = fetcher.mock.calls[call]!;
  return { path, init: init!, headers: init!.headers as Record<string, string> };
};

const OP = '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90';
const CH = '7a1d2c3e-4b5f-4a6b-8c7d-9e0f1a2b3c4d';
const channelBody = (id: string) => ({
  id, slot: 1, revision: 7, passphrase_configured: false,
  configuration: {
    name: 'Kanal', enabled: false, mode: 'listener', bind_host: '127.0.0.1', bind_port: 12020, remote_host: null,
    remote_port: null, stream_id_policy: 'disabled', expected_stream_id: null, outgoing_stream_id: null,
    latency_ms: 120, allowed_cidrs: [], allow_public_cidr: false,
  },
  status: {
    desired_state: 'stopped', observed_state: 'stopped', process_health: 'inactive', source: 'none', reliable: false,
    age_seconds: null, runtime_generation: null, applied_revision: null, last_confirmed_state: null,
    last_confirmed_health: null, confirmed_at: null, confirmed_generation: null, quarantined: false,
    quarantine_reason: null, quarantine_since: null, quarantine_generation: null, exit_confirmed: false,
  },
});
const accepted = () => reply(202, { operation_id: OP, status_url: `/api/v1/operations/${OP}` });

describe('HttpControlApi', () => {
  it('sends the bearer token in a header, never in the URL', async () => {
    const { api, fetcher } = client(reply(200, []));
    await api.listChannels();
    expect(sent(fetcher).path).toBe('/api/v1/channels');
    expect(sent(fetcher).headers.Authorization).toBe('Bearer secret-token');
  });

  it('replaces configuration with PUT and a quoted If-Match revision', async () => {
    const { api, fetcher } = client(reply(200, channelBody(CH)));
    await api.replaceConfig(CH, { name: 'x' } as ConfigWrite, 7);
    const call = sent(fetcher);
    expect(call.path).toBe(`/api/v1/channels/${CH}/configuration`);
    expect(call.init.method).toBe('PUT');
    expect(call.headers['If-Match']).toBe('"7"');
  });

  it('sends Idempotency-Key for Start and Stop and If-Match only for Start', async () => {
    const { api, fetcher } = client(accepted(), accepted());
    await api.lifecycle(CH, 'start', 'key-1', 3);
    await api.lifecycle(CH, 'stop', 'key-2', 3);
    expect(sent(fetcher, 0).headers).toMatchObject({ 'Idempotency-Key': 'key-1', 'If-Match': '"3"' });
    expect(sent(fetcher, 1).headers['Idempotency-Key']).toBe('key-2');
    expect(sent(fetcher, 1).headers['If-Match']).toBeUndefined();
  });

  it.each([
    [401, 'rejected'],
    [409, 'rejected'],
    [412, 'rejected'],
    [422, 'rejected'],
    [501, 'rejected'],
    [500, 'unknown'],
    [503, 'unknown'],
  ])('classifies HTTP %i as %s', async (status, outcome) => {
    const { api } = client(reply(status, { detail: 'x' }));
    await expect(api.lifecycle('a', 'start', 'k', 1)).rejects.toMatchObject({ status, outcome });
  });

  it('reports a network failure as unknown and does not retry', async () => {
    const { api, fetcher } = client(new TypeError('offline'));
    const error = await api.lifecycle('a', 'start', 'k', 1).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ outcome: 'unknown' });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('treats an unreadable success body as an unknown outcome', async () => {
    const { api } = client(new Response('<html>', { status: 202 }));
    await expect(api.lifecycle('a', 'stop', 'k', 1)).rejects.toMatchObject({ outcome: 'unknown' });
  });

  it('reports liveness and readiness separately', async () => {
    const { api } = client(reply(200, {}), reply(503, {}));
    await expect(api.health()).resolves.toEqual({ live: true, ready: false });
  });
});
