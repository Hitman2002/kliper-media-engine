/**
 * B-1 (2D.2.3): the boundary between an untrusted HTTP response and the application model.
 * In API mode identifiers must be UUIDs; demo/fixture ids (op-123) and any other value are
 * rejected before they reach the UI, navigation, storage or a stored operation.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, errorMessage, isControlled } from '../src/api/errors';
import { HttpControlApi } from '../src/api/http';
import { MockControlApi } from '../src/api/mock/control';
import type { ControlApi } from '../src/api/types';
import * as lifecycle from '../src/domain/lifecycle';
import { EngineProvider, useEngine } from '../src/state/engine';

const CHANNEL_CANARY = 'CHANNEL_CANARY-SYNTH-7f3a91c2d8e4b6a1';
const KEY_CANARY = 'KEY_CANARY-SYNTH-5d2e8b4a9c1f7e03';
const OP_CANARY = 'OPERATION_CANARY-SYNTH-2b6c9e1d4a8f3c57';
const CANARIES = [CHANNEL_CANARY, KEY_CANARY, OP_CANARY];
const clean = (text: string) => CANARIES.forEach((c) => expect(text).not.toContain(c));

const CH = '7a1d2c3e-4b5f-4a6b-8c7d-9e0f1a2b3c4d';
const OP = '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90';
const KEY = '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01';
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const channelBody = (over: Record<string, unknown> = {}, id: string = CH, slot = 1) => ({
  id, slot, revision: 7, passphrase_configured: false,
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
  ...over,
});
const view = (over: Record<string, unknown> = {}) => ({
  id: OP, channel: CH, action: 'start', state: 'queued', generation: 1, created_at: '2026-12-20T10:00:00Z', events: ['queued'], ...over,
});
const clientFor = (...responses: Response[]) => {
  const fetcher = vi.fn<typeof fetch>(async () => responses.shift()!);
  return { api: new HttpControlApi('t', fetcher), fetcher };
};
const UNRECOGNISED = 'Odgovor servisa nije prepoznat.';

describe('a well-formed answer passes unchanged', () => {
  it('channel list, one channel, operation, accepted', async () => {
    const list = await clientFor(reply(200, [channelBody()])).api.listChannels();
    expect(list[0]!.id).toBe(CH);
    expect((await clientFor(reply(200, channelBody())).api.getChannel(CH)).slot).toBe(1);
    expect((await clientFor(reply(200, view())).api.operation(OP)).state).toBe('queued');
    expect((await clientFor(reply(202, { operation_id: OP, status_url: 'x' })).api.lifecycle(CH, 'stop', KEY, 1)).operation_id).toBe(OP);
  });
});

describe('an identifier that is not a UUID never leaves the HTTP client', () => {
  const badIds = [CHANNEL_CANARY, 'op-123', 'ch-1', 'op', '', '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a9', `${CH}x`, 12345, null, `/channels/${CH}`];

  it.each(badIds)('channel.id %j is refused in a list, a single channel, a create and a replace', async (id) => {
    const body = channelBody({ id });
    const calls: [(c: HttpControlApi) => Promise<unknown>, unknown][] = [
      [(c) => c.listChannels(), [body]],
      [(c) => c.getChannel(CH), body],
      [(c) => c.createChannel({} as never), body],
      [(c) => c.replaceConfig(CH, {} as never, 1), body],
    ];
    for (const [call, answer] of calls) {
      const error = await call(clientFor(reply(200, answer)).api).catch((e: unknown) => e);
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).message).toBe(UNRECOGNISED);
      expect((error as ApiError).outcome).toBe('unknown');
      clean(errorMessage(error));
    }
  });

  it.each(badIds)('operation_id %j of an accepted request is refused', async (id) => {
    const error = await clientFor(reply(202, { operation_id: id, status_url: `/api/v1/operations/${String(id)}` }))
      .api.lifecycle(CH, 'start', KEY, 1).catch((e: unknown) => e);
    expect((error as ApiError).message).toBe(UNRECOGNISED);
    expect((error as ApiError).outcome).toBe('unknown');
  });

  it.each([OP_CANARY, 'op-123', 'op'])('operation view id %j and channel %j are refused', async (bad) => {
    for (const body of [view({ id: bad }), view({ channel: bad })]) {
      const error = await clientFor(reply(200, body)).api.operation(OP).catch((e: unknown) => e);
      expect((error as ApiError).message).toBe(UNRECOGNISED);
    }
  });

  it('a channel or operation answer for a different id than asked is refused', async () => {
    const other = '11111111-2222-4333-8444-555555555555';
    expect(((await clientFor(reply(200, channelBody({}, other))).api.getChannel(CH).catch((e: unknown) => e)) as ApiError).message).toBe(UNRECOGNISED);
    expect(((await clientFor(reply(200, view({ id: other }))).api.operation(OP).catch((e: unknown) => e)) as ApiError).message).toBe(UNRECOGNISED);
  });

  it('one bad entry rejects the whole list; duplicate ids or slots too', async () => {
    const good = channelBody();
    const second = '22222222-3333-4444-8555-666666666666';
    for (const list of [
      [good, channelBody({}, 'op-123', 2)],
      [good, channelBody({}, CH, 2)],
      [good, channelBody({}, second, 1)],
    ]) {
      const error = await clientFor(reply(200, list)).api.listChannels().catch((e: unknown) => e);
      expect((error as ApiError).message).toBe(UNRECOGNISED);
    }
  });
});

describe('the other fields that are shown or stored are checked against the contract', () => {
  const patched = (path: string[], value: unknown) => {
    const body = channelBody() as Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
    let target = body;
    for (const part of path.slice(0, -1)) target = target[part];
    target[path[path.length - 1]!] = value;
    return body;
  };
  const cases: [string, string[], unknown][] = [
    ['slot out of range', ['slot'], 11],
    ['revision negative', ['revision'], -1],
    ['name with a control character', ['configuration', 'name'], 'a\u0000b'],
    ['name too long', ['configuration', 'name'], 'x'.repeat(81)],
    ['mode unknown', ['configuration', 'mode'], 'both'],
    ['bind_host not IPv4', ['configuration', 'bind_host'], `http://${CHANNEL_CANARY}`],
    ['latency out of range', ['configuration', 'latency_ms'], 9],
    ['cidr not a CIDR', ['configuration', 'allowed_cidrs'], [CHANNEL_CANARY]],
    ['observed_state free text', ['status', 'observed_state'], `running ${CHANNEL_CANARY} now`],
    ['quarantine_reason free text', ['status', 'quarantine_reason'], `Bearer ${KEY_CANARY} and more words`],
    ['confirmed_at not a time', ['status', 'confirmed_at'], CHANNEL_CANARY],
    ['desired_state unknown', ['status', 'desired_state'], 'exploded'],
    ['reliable not a boolean', ['status', 'reliable'], 'yes'],
  ];
  it.each(cases)('%s', async (_name, path, value) => {
    const error = await clientFor(reply(200, [patched(path, value)])).api.listChannels().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).message).toBe(UNRECOGNISED);
    clean((error as ApiError).message);
  });
  it('operation state, action, time and events are checked', async () => {
    for (const body of [
      view({ state: 'exploded' }), view({ action: 'detonate' }), view({ created_at: CHANNEL_CANARY }),
      view({ events: [`${OP_CANARY} and Bearer x y`] }), view({ generation: 'one' }),
    ]) {
      const error = await clientFor(reply(200, body)).api.operation(OP).catch((e: unknown) => e);
      expect((error as ApiError).message).toBe(UNRECOGNISED);
    }
  });
});

describe('an unrecognised answer to a Start is an unknown outcome, never success and never repeated', () => {
  it('keeps a safe record that can be resent only by the operator', async () => {
    const { api, fetcher } = clientFor(reply(202, { operation_id: 'op-123', status_url: '/api/v1/operations/op-123' }));
    const tracked = await lifecycle.submit(api, CH, { action: 'start', key: KEY, revision: 4 });
    expect(tracked).toMatchObject({ phase: 'unknown', key: KEY, revision: 4, message: UNRECOGNISED });
    expect(tracked.operationId).toBeUndefined();
    expect(isControlled(tracked.message)).toBe(true);
    expect(fetcher).toHaveBeenCalledTimes(1); // no automatic second request
    expect(lifecycle.canRequest('start', tracked)).toBe(false); // blocked until the operator decides
    expect(lifecycle.canRequest('stop', tracked)).toBe(false);
  });
});

describe('legacy snapshots in sessionStorage', () => {
  beforeEach(() => sessionStorage.clear());
  afterEach(cleanup);
  function Probe() {
    const { operations } = useEngine();
    return <pre data-testid="ops">{JSON.stringify(operations)}</pre>;
  }
  const mount = () =>
    render(
      <MemoryRouter>
        <EngineProvider
          session={{ mode: 'api', token: 'unused' }}
          api={{ ...new MockControlApi(), listChannels: async () => [] } as unknown as ControlApi}
          onDisconnect={() => {}}
        >
          <Probe />
        </EngineProvider>
      </MemoryRouter>,
    );

  it('drops invalid keys and values (CHANNEL_CANARY, KEY_CANARY, op-123), keeps the unknown outcome', async () => {
    const good = { action: 'start', key: KEY, revision: 2 };
    sessionStorage.setItem(
      'kliper.operations.api',
      JSON.stringify({
        [CHANNEL_CANARY]: { ...good, phase: 'accepted', operationId: OP },
        'op-123': { ...good, phase: 'unknown' },
        [CH]: { ...good, key: KEY_CANARY, phase: 'unknown' },
        '11111111-2222-4333-8444-555555555555': { ...good, phase: 'accepted', operationId: 'op-123' },
        '22222222-3333-4444-8555-666666666666': { ...good, phase: 'accepted', operationId: OP_CANARY, operationState: OP_CANARY },
        '33333333-4444-4555-8666-777777777777': { ...good, phase: 'unknown' },
        '44444444-5555-4666-8777-888888888888': { ...good, phase: 'accepted', operationId: OP, operationState: 'running' },
      }),
    );
    mount();
    await act(async () => {});
    const stored = JSON.parse(sessionStorage.getItem('kliper.operations.api')!) as Record<string, Record<string, unknown>>;
    for (const text of [JSON.stringify(stored), screen.getByTestId('ops').textContent!, document.body.textContent!]) clean(text);
    expect(stored).not.toHaveProperty(CHANNEL_CANARY);
    expect(stored).not.toHaveProperty('op-123');
    expect(stored).not.toHaveProperty(CH); // its idempotency key was not ours
    // An accepted operation whose id is not a UUID is kept only as an unknown outcome, with no id.
    expect(stored['11111111-2222-4333-8444-555555555555']).toMatchObject({ phase: 'unknown', key: KEY });
    expect(stored['11111111-2222-4333-8444-555555555555']!.operationId).toBeUndefined();
    expect(stored['22222222-3333-4444-8555-666666666666']).toMatchObject({ phase: 'unknown' });
    expect(stored['22222222-3333-4444-8555-666666666666']).not.toHaveProperty('operationId');
    expect(stored['33333333-4444-4555-8666-777777777777']).toMatchObject({ phase: 'unknown', key: KEY });
    expect(stored['44444444-5555-4666-8777-888888888888']).toMatchObject({ phase: 'accepted', operationId: OP, operationState: 'running' });
  });

  it('a demo identifier is accepted only by the demo policy, and is never stored', () => {
    const entry = { action: 'start', key: KEY, revision: 1, phase: 'accepted', operationId: 'op-123' };
    expect(lifecycle.sanitizeTracked(entry, 'demo')).toMatchObject({ phase: 'accepted', operationId: 'op-123' });
    expect(lifecycle.sanitizeTracked(entry, 'api')).toMatchObject({ phase: 'unknown' });
    expect(lifecycle.sanitizeOperations({ 'ch-1': entry }, 'demo')).toHaveProperty('ch-1');
    expect(lifecycle.sanitizeOperations({ 'ch-1': entry }, 'api')).toEqual({});
  });

  it('poll makes no request for an entry that is not ours', async () => {
    const operation = vi.fn();
    const api = { ...new MockControlApi(), operation } as unknown as ControlApi;
    const hostile = { action: 'stop', key: KEY_CANARY, revision: 1, phase: 'accepted', operationId: 'op-123' } as const;
    const out = await lifecycle.poll(api, hostile as never);
    expect(operation).not.toHaveBeenCalled();
    expect(out).toBe(hostile);
  });
});
