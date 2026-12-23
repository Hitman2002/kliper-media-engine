/**
 * F-1 (2D.2.3): once the demo adapter is deactivated, no request that began earlier may still
 * produce a ticket, with or without a caller AbortSignal.
 */
import { describe, expect, it } from 'vitest';
import { MockPlaybackApi } from '../src/api/mock/playback';

const live = { kind: 'proxy-live', slot: 1 } as const;
const settle = (ms: number) => new Promise((r) => setTimeout(r, ms));

describe('MockPlaybackApi deactivation', () => {
  it('a direct issue() without a signal, deactivated while delayed, yields no ticket', async () => {
    const api = new MockPlaybackApi(60, Date.now, { delayMs: 60 });
    const request = api.issue(live); // no AbortSignal at all
    const outcome = request.then(() => 'ticket', () => 'refused');
    await settle(10);
    expect(api.pending).toBe(1);
    api.deactivate();
    expect(await outcome).toBe('refused');
    await settle(80); // longer than the delay the request was waiting for
    expect(api.issued).toBe(0); // no ticket was counted, none returned
    expect(api.pending).toBe(0);
    expect(api.log[0]).toMatchObject({ outcome: 'inactive', abortedOnArrival: false, inactiveOnArrival: false });
  });

  it('stops waiting at once instead of running the delay out', async () => {
    const api = new MockPlaybackApi(60, Date.now, { delayMs: 5_000 });
    const started = Date.now();
    const outcome = api.issue(live).then(() => 'ticket', () => 'refused');
    await settle(10);
    api.deactivate();
    expect(await outcome).toBe('refused');
    expect(Date.now() - started).toBeLessThan(1_000);
  });

  it('a request begun under an earlier generation stays void after the adapter is activated again', async () => {
    const api = new MockPlaybackApi(60, Date.now, { delayMs: 40 });
    const old = api.issue(live).then(() => 'ticket', () => 'refused');
    await settle(5);
    api.deactivate();
    api.activate(); // React re-runs effects: same instance, new generation
    expect(await old).toBe('refused');
    expect(api.issued).toBe(0);
  });

  it('with a caller signal, an abort and a deactivation both end the request without a ticket', async () => {
    const api = new MockPlaybackApi(60, Date.now, { delayMs: 40 });
    const controller = new AbortController();
    const withSignal = api.issue(live, controller.signal).then(() => 'ticket', (e: unknown) => (e as Error).name);
    await settle(5);
    api.deactivate();
    expect(await withSignal).not.toBe('ticket');
    expect(api.issued).toBe(0);
  });

  it('no request is served while inactive, and none starts a ticket afterwards', async () => {
    const api = new MockPlaybackApi(60, Date.now, { delayMs: 20 });
    api.deactivate();
    await expect(api.issue(live)).rejects.toBeDefined();
    expect(api.log[0]).toMatchObject({ inactiveOnArrival: true, outcome: 'inactive' });
    expect(api.issued).toBe(0);
  });

  it('an active adapter keeps working: delayed requests complete, faults and counters behave', async () => {
    const api = new MockPlaybackApi(60, Date.now, { delayMs: 20 });
    const ticket = await api.issue(live);
    expect(ticket.live).toBe(true);
    expect(api.issued).toBe(1);
    // An abort by the caller alone still works and does not switch the adapter off.
    const controller = new AbortController();
    const aborted = api.issue(live, controller.signal).then(() => 'ticket', (e: unknown) => (e as Error).name);
    await settle(5);
    controller.abort();
    expect(await aborted).toBe('AbortError');
    expect((await api.issue(live)).live).toBe(true);
    expect(api.issued).toBe(2);
    expect(api.log.map((r) => r.outcome)).toEqual(['ticket', 'aborted', 'ticket']);
    // Re-activation restores the armed faults of the same instance.
    api.deactivate();
    api.activate();
    expect(api.faults).toEqual({ delayMs: 20 });
    expect((await api.issue(live)).live).toBe(true);
  });
});
