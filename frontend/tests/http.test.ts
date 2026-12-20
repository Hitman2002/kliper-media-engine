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

const accepted = () => reply(202, { operation_id: 'op-1', status_url: '/api/v1/operations/op-1' });

describe('HttpControlApi', () => {
  it('sends the bearer token in a header, never in the URL', async () => {
    const { api, fetcher } = client(reply(200, []));
    await api.listChannels();
    expect(sent(fetcher).path).toBe('/api/v1/channels');
    expect(sent(fetcher).headers.Authorization).toBe('Bearer secret-token');
  });

  it('replaces configuration with PUT and a quoted If-Match revision', async () => {
    const { api, fetcher } = client(reply(200, {}));
    await api.replaceConfig('abc', { name: 'x' } as ConfigWrite, 7);
    const call = sent(fetcher);
    expect(call.path).toBe('/api/v1/channels/abc/configuration');
    expect(call.init.method).toBe('PUT');
    expect(call.headers['If-Match']).toBe('"7"');
  });

  it('sends Idempotency-Key for Start and Stop and If-Match only for Start', async () => {
    const { api, fetcher } = client(accepted(), accepted());
    await api.lifecycle('abc', 'start', 'key-1', 3);
    await api.lifecycle('abc', 'stop', 'key-2', 3);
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
