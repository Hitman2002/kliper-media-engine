/**
 * B-1 (2D.2.2): server text is fail-closed. Nothing reaches the DOM, sessionStorage or a stored
 * operation unless it is on a closed list; unknown or unverifiable text becomes a generic message.
 * Every canary below is synthetic.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ApiError, errorMessage, isControlled } from '../src/api/errors';
import { HttpControlApi } from '../src/api/http';
import { MockControlApi } from '../src/api/mock/control';
import { safeDetail } from '../src/api/sanitize';
import type { ControlApi } from '../src/api/types';
import * as lifecycle from '../src/domain/lifecycle';
import { EngineProvider, useEngine } from '../src/state/engine';

const TOKEN = 'SYNTH-TOKEN-0123456789abcdefABCDEF';
const SESSION = 'SYNTHSESSION-9f3a1c77d2e4b5a6';
const WORDS = 'correct horse battery staple zebra';
const CAP_URL = `https://media.example.test/signed/${SESSION}/proxy/live.m3u8?session=${SESSION}&sig=ab12`;
const CANARIES = [TOKEN, SESSION, WORDS, 'horse battery', 'media.example.test', 'signed/'];
const clean = (text: string) => CANARIES.forEach((c) => expect(text).not.toContain(c));

const j = JSON.stringify;
const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const BODIES: [string, unknown][] = [
  ['double serialised JSON', j({ detail: j({ detail: j([{ loc: ['body', 'passphrase'], msg: `bad ${WORDS}`, type: 'x', input: WORDS }]) }) })],
  ['triple serialised string', j(j(j({ token: TOKEN, passphrase: WORDS })))],
  ['nested objects', { detail: { a: { b: { c: { msg: `x ${WORDS}`, token: TOKEN } } } } }],
  ['nested detail strings', { detail: { detail: { message: `leaked ${WORDS}` } } }],
  ['multi-word passphrase in text', { detail: `passphrase is ${WORDS}` }],
  ['multi-word passphrase in JSON text', { detail: `{"passphrase": "${WORDS}"}` }],
  ['single-quoted structure', { detail: `{'passphrase': '${WORDS}', 'session': '${SESSION}'}` }],
  ['python repr of validation list', { detail: `[{'type': 'x', 'loc': ('body', 'passphrase'), 'msg': 'x', 'input': '${WORDS}'}]` }],
  ['Bearer token', { detail: `Authorization: Bearer ${TOKEN}` }],
  ['capability URL', { detail: `refused ${CAP_URL}` }],
  ['URL as only value', { detail: CAP_URL }],
  ['canary as a path element', { detail: [{ loc: ['body', WORDS, SESSION], msg: 'x', type: 'value_error' }] }],
  ['canary as an object key', { detail: { [WORDS]: 1, [SESSION]: { token: TOKEN } } }],
  ['known message plus a suffix', { detail: `Channel not found ${TOKEN}` }],
  ['malformed JSON text', { detail: `{"passphrase": "${WORDS}` }],
  ['malformed body', `{"detail": "${WORDS}`],
  ['plain text body', `upstream said ${TOKEN} ${WORDS}`],
  ['unknown format: numbers', { detail: [1, 2, 3] }],
  ['unknown format: number msg', { detail: { msg: 123, token: TOKEN } }],
  ['unknown format: null', { detail: null, token: TOKEN }],
  ['very long text', { detail: `${'a'.repeat(5000)} ${TOKEN}` }],
];
const STATUSES = [400, 401, 403, 409, 422, 500, 502, 503];

const reply = (status: number, body: unknown) =>
  new Response(typeof body === 'string' ? body : j(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('a server error carries no server text that is not on the list', () => {
  for (const [name, body] of BODIES) {
    it.each(STATUSES)(`${name} (HTTP %i)`, async (status) => {
      const api = new HttpControlApi('t', async () => reply(status, body));
      const error = await api.listChannels().catch((e: unknown) => e);
      expect(error).toBeInstanceOf(ApiError);
      for (const text of [(error as ApiError).message, errorMessage(error)]) {
        clean(text);
        expect(isControlled(text)).toBe(true);
      }
    });
  }

  it('shows nothing from the body of a 401', async () => {
    const api = new HttpControlApi('t', async () => reply(401, { detail: 'Authentication required' }));
    expect(errorMessage(await api.listChannels().catch((e: unknown) => e))).toBe('Token nije prihvaćen.');
  });

  it('turns an unknown error into a generic message with the HTTP status', async () => {
    const api = new HttpControlApi('t', async () => reply(502, { detail: `bad gateway ${TOKEN}` }));
    expect(errorMessage(await api.listChannels().catch((e: unknown) => e))).toBe('Greška servisa (HTTP 502).');
    expect(errorMessage(new Error(`boom ${TOKEN}`))).toBe('Neočekivana greška.');
    expect(errorMessage(`boom ${TOKEN}`)).toBe('Neočekivana greška.');
  });

  it('refuses an ApiError whose text is not ours, whoever builds it', () => {
    for (const text of [`x ${TOKEN}`, `Token nije prihvaćen. (${WORDS})`, `Greška servisa (HTTP 500). ${TOKEN}`]) {
      const message = new ApiError(500, text, 'unknown').message;
      clean(message);
      expect(message).toBe('Greška servisa (HTTP 500).');
    }
  });
});

describe('the safe, useful information is kept', () => {
  const get = async (status: number, body: unknown) =>
    errorMessage(await new HttpControlApi('t', async () => reply(status, body)).listChannels().catch((e: unknown) => e));

  it('keeps the category of the error and its HTTP status', async () => {
    expect(await get(412, { detail: 'Configuration revision no longer current' })).toContain('Konfiguracija je u međuvremenu promenjena');
    expect(await get(500, null)).toBe('Greška servisa (HTTP 500).');
    expect(await get(418, {})).toBe('Greška servisa (HTTP 418).');
  });
  it('keeps a known server message as its fixed translation', async () => {
    expect(await get(409, { detail: 'Channel slot or enabled UDP binding already reserved' })).toContain('UDP port je već rezervisan');
  });
  it('keeps the known field and a category of a validation error, never its message or input', async () => {
    const text = await get(422, {
      detail: [
        { loc: ['body', 'latency_ms'], msg: `Input should be ≥ 20 ${WORDS}`, type: 'greater_than_equal', input: WORDS },
        { loc: ['body', 'passphrase'], msg: 'x', type: 'string_too_short', input: WORDS },
        { loc: ['body', 'name'], type: 'missing' },
      ],
    });
    expect(text).toContain('latency_ms: vrednost van dozvoljenog opsega');
    expect(text).toContain('passphrase: vrednost van dozvoljenog opsega');
    expect(text).toContain('name: obavezno polje');
    clean(text);
  });
  it('safeDetail reads a known message through several layers of JSON', () => {
    const layered = j(j({ detail: j('Stale revision') }));
    expect(safeDetail(layered)).toBe('Revizija je zastarela.');
    expect(safeDetail('not json at all')).toBeUndefined();
  });
});

describe('the DOM, sessionStorage and stored operations', () => {
  beforeEach(() => sessionStorage.clear());
  afterEach(cleanup);

  function Probe() {
    const { operations, channels: list } = useEngine();
    return (
      <>
        <p data-testid="err">{list.error}</p>
        <pre data-testid="ops">{JSON.stringify(operations)}</pre>
      </>
    );
  }

  it.each(BODIES)('%s: nothing from the body reaches the page or storage', async (_n, body) => {
    const api = new HttpControlApi('t', async () => reply(409, body));
    render(
      <EngineProvider session={{ mode: 'api', token: 'unused' }} api={api} onDisconnect={() => {}}>
        <Probe />
      </EngineProvider>,
    );
    await act(async () => {});
    clean(document.body.textContent ?? '');
    clean(JSON.stringify({ ...sessionStorage }));
  });

  it('a lifecycle request rejected with a hostile body stores only controlled text', async () => {
    const channel = (await new MockControlApi().listChannels())[0]!;
    const fetcher = async (_path: RequestInfo | URL, init?: RequestInit) =>
      init?.method === 'POST' ? reply(409, { detail: j(j({ detail: `x ${WORDS} ${TOKEN} ${CAP_URL}` })) }) : reply(200, [channel]);
    const api = new HttpControlApi('t', fetcher);
    function Starter() {
      const { request, channels: list } = useEngine();
      return <button onClick={() => list.data && request(list.data[0]!, 'start')}>go</button>;
    }
    render(
      <EngineProvider session={{ mode: 'api', token: 'unused' }} api={api} onDisconnect={() => {}}>
        <Starter />
        <Probe />
      </EngineProvider>,
    );
    await act(async () => {});
    await act(async () => screen.getByText('go').click());
    await act(async () => {});
    clean(document.body.textContent ?? '');
    const stored = sessionStorage.getItem('kliper.operations.api') ?? '';
    clean(stored);
    const entry = Object.values(JSON.parse(stored || '{}') as Record<string, { message?: string }>)[0];
    expect(entry?.message).toBe(
      'Konflikt: zauzet port ili slot, nedozvoljen prelaz stanja ili karantin.',
    );
  });

  it('cleans every kind of legacy snapshot on load and keeps only what is on the list', async () => {
    const legit = 'Konflikt: zauzet port ili slot, nedozvoljen prelaz stanja ili karantin.';
    sessionStorage.setItem(
      'kliper.operations.api',
      j({
        [uuid(1)]: { action: 'start', key: uuid(101), revision: 1, phase: 'rejected', message: `${legit} (${WORDS})` },
        [uuid(2)]: { action: 'start', key: uuid(102), revision: 1, phase: 'rejected', message: `Bearer ${TOKEN}` },
        [uuid(3)]: { action: 'stop', key: uuid(103), revision: 2, phase: 'rejected', message: legit },
        [uuid(4)]: { action: 'stop', key: uuid(104), revision: 2, phase: 'unknown', message: `Status operacije nije dostupan: ${legit}` },
        [uuid(5)]: { action: 'stop', key: uuid(105), revision: 2, phase: 'unknown', message: j({ message: j({ token: TOKEN }) }), operationId: CAP_URL },
        [uuid(6)]: { action: 'stop', key: uuid(106), revision: 2, phase: 'rejected', message: `Status operacije nije dostupan: ${WORDS}` },
        [uuid(7)]: { action: 'start', key: uuid(107), revision: 1, phase: 'accepted', operationId: '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90', operationState: 'running' },
      }),
    );
    const api = { ...new MockControlApi(), listChannels: async () => [] } as unknown as ControlApi;
    render(
      <EngineProvider session={{ mode: 'api', token: 'unused' }} api={api} onDisconnect={() => {}}>
        <Probe />
      </EngineProvider>,
    );
    await act(async () => {});
    const shown = screen.getByTestId('ops').textContent!;
    const stored = sessionStorage.getItem('kliper.operations.api')!;
    for (const text of [shown, stored, document.body.textContent ?? '']) clean(text);
    const ops = JSON.parse(stored) as Record<string, { message?: string; operationId?: string; phase: string }>;
    expect(ops[uuid(1)]!.message).toBeUndefined();
    expect(ops[uuid(2)]!.message).toBeUndefined();
    expect(ops[uuid(3)]!.message).toBe(legit);
    expect(ops[uuid(4)]!.message).toContain(legit);
    expect(ops[uuid(5)]!.message).toBeUndefined();
    expect(ops[uuid(5)]!.operationId).toBeUndefined();
    expect(ops[uuid(6)]!.message).toBeUndefined();
    expect(ops[uuid(7)]).toMatchObject({ phase: 'accepted', operationId: '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90', operationState: 'running' });
  });

  it('poll keeps polling after cleaning a hostile stored state', async () => {
    const api = { ...new MockControlApi(), operation: async () => { throw new ApiError(500, `x ${WORDS}`, 'unknown'); } } as unknown as ControlApi;
    const tracked = await lifecycle.poll(api, { action: 'stop', key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', revision: 1, phase: 'accepted', operationId: '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90', message: `Bearer ${TOKEN}` });
    clean(j(tracked));
    expect(tracked.phase).toBe('accepted');
  });
});
