/** F-1: fault injection exists only in explicit demo mode, never in API mode. */
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { MockControlApi } from '../src/api/mock/control';
import type { ControlApi } from '../src/api/types';
import type { PlaybackApi } from '../src/api/playback';
import { EngineProvider, useEngine } from '../src/state/engine';

let captured: PlaybackApi | undefined;
function Grab() {
  captured = useEngine().fixtures;
  return null;
}
const FAULTS = '?fixture-ttl=1&fixture-fail-after=0&fixture-delay=20000';
const mount = (mode: 'demo' | 'api') =>
  render(
    <EngineProvider
      session={mode === 'demo' ? { mode: 'demo' } : { mode: 'api', token: 'unused' }}
      api={mode === 'api' ? ({ ...new MockControlApi(), listChannels: async () => [] } as unknown as ControlApi) : undefined}
      onDisconnect={() => {}}
    >
      <Grab />
    </EngineProvider>,
  );

describe('fixture fault injection', () => {
  beforeEach(() => {
    captured = undefined;
    delete (window as unknown as Record<string, unknown>).__fixturePlayback;
    window.history.pushState({}, '', `/${FAULTS}`);
  });
  afterEach(() => {
    cleanup();
    window.history.pushState({}, '', '/');
  });

  it('API mode ignores fixture-ttl, fixture-fail-after and fixture-delay', async () => {
    mount('api');
    const started = Date.now();
    const ticket = await captured!.issue({ kind: 'proxy-dvr', sessionId: 'dvr-0001', slot: 1 });
    expect(Date.now() - started).toBeLessThan(2_000); // not delayed by 20 s
    expect(Date.parse(ticket.expires_at) - Date.now()).toBeGreaterThan(30_000); // not 1 s
    await expect(captured!.issue({ kind: 'proxy-live', slot: 1 })).resolves.toBeDefined(); // not failing
  });

  it('API mode leaves no test hook on window', async () => {
    mount('api');
    await act(async () => {});
    expect(window).not.toHaveProperty('__fixturePlayback');
  });

  it('demo mode still honours the parameters', async () => {
    window.history.pushState({}, '', '/?fixture-fail-after=0');
    mount('demo');
    await act(async () => {});
    expect(window).toHaveProperty('__fixturePlayback');
    await expect(captured!.issue({ kind: 'proxy-live', slot: 1 })).rejects.toBeDefined();
  });

  it('leaving demo mode removes the hook, disarms the faults and switches the adapter off', async () => {
    const hooks = window as unknown as { __fixturePlayback?: { faults: object; log: unknown[] } };
    window.history.pushState({}, '', '/?fixture-fail-after=0&fixture-delay=50');
    const view = mount('demo');
    await act(async () => {});
    const demoAdapter = captured as unknown as { faults: Record<string, unknown>; deactivate: () => void };
    expect(hooks.__fixturePlayback).toBeDefined();
    expect(demoAdapter.faults).toMatchObject({ failAfter: 0, delayMs: 50 });
    view.unmount(); // sign-out
    expect(hooks.__fixturePlayback).toBeUndefined();
    expect(demoAdapter.faults).toEqual({});
    await expect(captured!.issue({ kind: 'proxy-live', slot: 1 })).rejects.toBeDefined(); // no longer served
  });

  it('demo -> sign-out -> API without a reload leaves nothing of the fixture active', async () => {
    window.history.pushState({}, '', FAULTS);
    const view = mount('demo');
    await act(async () => {});
    const demoAdapter = captured;
    view.unmount();
    mount('api'); // same page, same address bar: the parameters are still there
    await act(async () => {});
    expect(window).not.toHaveProperty('__fixturePlayback');
    expect(captured).not.toBe(demoAdapter);
    const ticket = await captured!.issue({ kind: 'proxy-dvr', sessionId: 'dvr-0001', slot: 1 });
    expect(Date.parse(ticket.expires_at) - Date.now()).toBeGreaterThan(30_000);
  });

  it('a request that began before the adapter was switched off is told apart from one after it', async () => {
    window.history.pushState({}, '', '/?fixture-delay=30');
    const view = mount('demo');
    await act(async () => {});
    const adapter = captured as unknown as {
      log: { abortedOnArrival: boolean; inactiveOnArrival: boolean; outcome?: string; abortedAt?: number }[];
    } & PlaybackApi;
    const controller = new AbortController();
    const early = adapter.issue({ kind: 'proxy-live', slot: 1 }, controller.signal).catch(() => undefined);
    controller.abort();
    await early;
    expect(adapter.log[0]).toMatchObject({ abortedOnArrival: false, inactiveOnArrival: false, outcome: 'aborted' });
    expect(adapter.log[0]!.abortedAt).toBeDefined();
    view.unmount();
    await adapter.issue({ kind: 'proxy-live', slot: 1 }).catch(() => undefined);
    expect(adapter.log[1]).toMatchObject({ inactiveOnArrival: true, outcome: 'inactive' });
    await adapter.issue({ kind: 'proxy-live', slot: 1 }, controller.signal).catch(() => undefined);
    expect(adapter.log[2]).toMatchObject({ abortedOnArrival: true });
  });
});
