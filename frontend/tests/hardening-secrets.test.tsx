/**
 * B-1: server details, operation state and browser storage must never carry a secret.
 * Every secret below is synthetic.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, errorMessage } from '../src/api/errors';
import { HttpControlApi } from '../src/api/http';
import { MockControlApi } from '../src/api/mock/control';
import type { ControlApi, OperationView } from '../src/api/types';
import * as lifecycle from '../src/domain/lifecycle';
import { EngineProvider, useEngine } from '../src/state/engine';

const TOKEN = 'SYNTH-TOKEN-0123456789abcdefABCDEF';
const SESSION = 'SYNTHSESSION-9f3a1c77d2e4b5a6';
const PASS = 'synthetic-passphrase-Zx81QqLm04';
const SECRETS = [TOKEN, SESSION, PASS];
const clean = (text: string) => SECRETS.forEach((s) => expect(text).not.toContain(s));

const reply = (status: number, body: unknown) =>
  new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
const clientFor = (response: Response) => new HttpControlApi('t', async () => response);

describe('server errors never show raw server detail', () => {
  const bodies: [string, number, unknown][] = [
    ['401 with the token echoed in text', 401, { detail: `Invalid token ${TOKEN}` }],
    ['401 with a structured detail', 401, { detail: { msg: 'bad', token: TOKEN } }],
    ['401 with a bare Bearer echo', 401, { detail: `Authorization: Bearer ${TOKEN}` }],
    ['403 with a JSON string holding session and url', 403, { detail: `{"session":"${SESSION}","url":"https://h/x.m3u8?s=1"}` }],
    ['409 with a quoted JSON key', 409, { detail: `conflict "session": "${SESSION}"` }],
    ['422 with an echoed input', 422, { detail: [{ loc: ['body', 'passphrase'], msg: 'bad', type: 'x', input: PASS }] }],
    ['422 with a nested input object', 422, { detail: [{ loc: ['body'], msg: 'bad', input: { passphrase: PASS, session: SESSION } }] }],
    ['503 with a plain-text body', 503, `upstream said ${TOKEN}`],
    ['500 with a deep object', 500, { detail: { a: { b: { c: { session: SESSION } } } } }],
    ['502 with a bare opaque value', 502, { detail: `upstream ${SESSION} failed` }],
  ];
  it.each(bodies)('%s', async (_name, status, body) => {
    const error = await clientFor(reply(status, body)).listChannels().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    clean((error as ApiError).message);
    clean(errorMessage(error));
  });

  it('keeps the operator-readable part of a 401 and of a validation error', async () => {
    const e401 = await clientFor(reply(401, { detail: `Invalid token ${TOKEN}` })).listChannels().catch((e: unknown) => e);
    expect((e401 as ApiError).message).toContain('Token nije prihvaćen');
    const e422 = await clientFor(
      reply(422, { detail: [{ loc: ['body', 'latency_ms'], msg: 'Input should be at least 20', type: 'x', input: 5 }] }),
    ).listChannels().catch((e: unknown) => e);
    expect((e422 as ApiError).message).toContain('latency_ms');
  });

  it('sanitises an ApiError built by any other code path', () => {
    clean(errorMessage(new ApiError(500, `boom ${TOKEN} and session=${SESSION}`, 'unknown')));
    clean(errorMessage(new Error(`{"token":"${TOKEN}"}`)));
  });
});

describe('operation state', () => {
  const view = (patch: Partial<OperationView> & Record<string, unknown>): OperationView => ({
    id: 'op-1', channel: 'c', action: 'start', state: 'queued', generation: 1, created_at: '', events: [], ...patch,
  });
  const apiWith = (over: Partial<ControlApi>): ControlApi => ({ ...new MockControlApi(), ...over }) as ControlApi;

  it('does not keep a rejected-request message that carries a secret', async () => {
    const api = apiWith({ lifecycle: async () => { throw new ApiError(409, `conflict ${TOKEN}`, 'rejected'); } });
    const tracked = await lifecycle.submit(api, 'c', { action: 'start', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 1 });
    clean(JSON.stringify(tracked));
  });

  it('does not keep a server-supplied operation state that carries a secret', async () => {
    const api = apiWith({ operation: async () => view({ state: `running ${TOKEN}`, id: SESSION }) });
    const accepted = { action: 'start', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 1, phase: 'accepted', operationId: '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90' } as const;
    const tracked = await lifecycle.poll(api, accepted);
    clean(JSON.stringify(tracked));
    // An unknown state is not terminal: polling continues instead of trusting the text.
    expect(tracked.phase).toBe('accepted');
    expect(tracked.operationState).toBe('unknown_state');
  });

  it('does not follow or keep an operation id that is not an id', async () => {
    const api = apiWith({ operation: async () => view({}) });
    const unsafe = { action: 'start', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 1, phase: 'accepted', operationId: `op-${SESSION}` } as const;
    const tracked = await lifecycle.poll(api, unsafe);
    clean(JSON.stringify(tracked));
    expect(tracked.phase).toBe('unknown'); // never silently treated as a followed operation
    const accepted = await lifecycle.submit(apiWith({ lifecycle: async () => ({ operation_id: SESSION, status_url: '' }) }), 'c', {
      action: 'start', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 1,
    });
    clean(JSON.stringify(accepted));
    expect(accepted.phase).toBe('unknown');
  });

  it('does not keep the error text of a failed status poll', async () => {
    const api = apiWith({ operation: async () => { throw new ApiError(500, `x ${PASS}`, 'unknown'); } });
    const tracked = await lifecycle.poll(api, { action: 'stop', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 1, phase: 'accepted', operationId: '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90' });
    clean(JSON.stringify(tracked));
  });
});

describe('browser storage', () => {
  beforeEach(() => sessionStorage.clear());
  afterEach(cleanup);

  function Probe() {
    const { operations } = useEngine();
    return <pre data-testid="ops">{JSON.stringify(operations)}</pre>;
  }
  const mountWith = (api: ControlApi) =>
    render(
      <EngineProvider session={{ mode: 'api', token: 'unused' }} api={api} onDisconnect={() => {}}>
        <Probe />
      </EngineProvider>,
    );

  it('rewrites a previously saved unsafe snapshot and keeps only the safe fields', async () => {
    sessionStorage.setItem(
      'kliper.operations.api',
      JSON.stringify({
        '00000000-0000-4000-8000-000000000001': {
          action: 'start', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 3, phase: 'unknown',
          message: `Bearer ${TOKEN} session=${SESSION} ${PASS}`,
          operationId: `op-${SESSION}`, operationState: TOKEN,
          extra: { url: `https://h/x.m3u8?session=${SESSION}`, authorization: `Bearer ${TOKEN}` },
        },
        '00000000-0000-4000-8000-000000000002': 'not an object',
        '00000000-0000-4000-8000-000000000003': { action: 'detonate', phase: 'accepted' },
      }),
    );
    const api = { ...new MockControlApi(), listChannels: async () => [] } as unknown as ControlApi;
    mountWith(api);
    await act(async () => {});
    const shown = screen.getByTestId('ops').textContent!;
    const stored = sessionStorage.getItem('kliper.operations.api')!;
    for (const text of [shown, stored]) {
      clean(text);
      expect(text).not.toContain('extra');
      expect(text).not.toContain('authorization');
    }
    expect(JSON.parse(stored)['00000000-0000-4000-8000-000000000001']).toMatchObject({ action: 'start', revision: 3, phase: 'unknown' });
    expect(JSON.parse(stored)).not.toHaveProperty('00000000-0000-4000-8000-000000000002');
    expect(JSON.parse(stored)).not.toHaveProperty('00000000-0000-4000-8000-000000000003');
  });

  it('never writes a secret to storage while a request is rejected', async () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem');
    const channel = (await new MockControlApi().listChannels())[0]!;
    const api = {
      ...new MockControlApi(),
      listChannels: async () => [channel],
      lifecycle: async () => { throw new ApiError(409, `conflict ${TOKEN}`, 'rejected'); },
    } as unknown as ControlApi;
    function Starter() {
      const { request, channels } = useEngine();
      return <button onClick={() => channels.data && request(channels.data[0]!, 'start')}>go</button>;
    }
    render(
      <EngineProvider session={{ mode: 'api', token: 'unused' }} api={api} onDisconnect={() => {}}>
        <Starter />
      </EngineProvider>,
    );
    await act(async () => {});
    await act(async () => screen.getByText('go').click());
    await act(async () => {});
    const writes = spy.mock.calls.filter(([key]) => key === 'kliper.operations.api').map(([, v]) => v);
    expect(writes.length).toBeGreaterThan(0);
    writes.forEach((w) => clean(String(w)));
  });
});
