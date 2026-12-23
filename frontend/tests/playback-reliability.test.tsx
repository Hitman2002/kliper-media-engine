/** UI-1 and UI-2 regression tests. Time is fake, so every count and delay is deterministic. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PlaybackUnavailable, type PlaybackApi, type PlaybackTicket } from '../src/api/playback';
import { MIN_TICKET_MS, checkTicket } from '../src/api/ticket';
import type { AttachHls, HlsFatal } from '../src/components/hlsEngine';
import { Player } from '../src/components/Player';
import { RENEW, RETRY, renewDelayAt } from '../src/components/playbackSession';

const live = { kind: 'proxy-live', slot: 1 } as const;
const dvr = { kind: 'proxy-dvr', sessionId: 'dvr-0001', slot: 1 } as const;
const lifetime = (ms: number, n = 0): PlaybackTicket => ({
  url: `/signed/${n}/live.m3u8`,
  expires_at: new Date(Date.now() + ms).toISOString(),
  origin: 'engine',
  live: true,
});

function harness() {
  const handles: { url: string; destroyed: boolean; fail: (e: HlsFatal) => void; start?: number }[] = [];
  const attach: AttachHls = (_v, url, { onFatal, startPosition }) => {
    const handle = { url, destroyed: false, fail: onFatal, start: startPosition };
    handles.push(handle);
    return { destroy: () => void (handle.destroyed = true) };
  };
  return { attach, handles, open: () => handles.filter((h) => !h.destroyed) };
}

type Step = (n: number) => Promise<PlaybackTicket> | PlaybackTicket;
/** A scripted backend: each call runs the step for that call number. */
function scripted(step: Step) {
  const calls: { at: number; signal?: AbortSignal }[] = [];
  const api: PlaybackApi = {
    integrated: true,
    issue: async (_r, signal) => {
      calls.push({ at: Date.now(), signal });
      return step(calls.length);
    },
  };
  return { api, calls };
}

const video = () => screen.getByLabelText('t') as HTMLVideoElement;
/** A real `playing` event means the element is not paused; jsdom does not model that. */
const markPlaying = (v: HTMLVideoElement) => {
  Object.defineProperty(v, 'paused', { value: false, configurable: true });
  fireEvent.playing(v);
};

const status = () => document.querySelector('[data-phase]')!.getAttribute('data-phase');
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const settle = () => advance(0);
const failWith = (h: { fail: (e: HlsFatal) => void }, e: HlsFatal) => act(() => h.fail(e));
const net = (code = 403): HlsFatal => ({ kind: 'network', httpStatus: code, detail: 'x' });

function mount(api: PlaybackApi, request: typeof live | typeof dvr = live, h = harness()) {
  return { h, ...render(<Player request={request} playback={api} title="t" attach={h.attach} />) };
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-20T10:00:00Z') });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('UI-1: no request loop, no uncontrolled reattach', () => {
  it.each([
    ['2 s', 2_000],
    ['0.5 s', 500],
    [`just under the minimum (${MIN_TICKET_MS - 1} ms)`, MIN_TICKET_MS - 1],
  ])('refuses a ticket that lives only %s and stops after the bounded retries', async (_n, ms) => {
    const { api, calls } = scripted((n) => lifetime(ms, n));
    const { h } = mount(api);
    await advance(10 * 60_000);
    expect(h.handles).toHaveLength(0); // never attached
    expect(calls).toHaveLength(1 + RETRY.max);
    expect(status()).toBe('error');
    expect(screen.getByRole('alert').textContent).toContain('prekratkim rokom');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('refuses an already expired and a malformed ticket the same way', async () => {
    for (const bad of [
      { ...lifetime(10_000), expires_at: new Date(Date.now() - 1000).toISOString() },
      { ...lifetime(10_000), expires_at: 'not a date' },
      { ...lifetime(10_000), url: '' },
      { ...lifetime(10_000), url: 'javascript:alert(1)' },
      { ...lifetime(10_000), url: 'https://user:pw@host/x.m3u8' },
      { ...lifetime(10_000), live: 'yes' },
      null,
    ]) {
      cleanup();
      const { api, calls } = scripted(() => bad as unknown as PlaybackTicket);
      const { h } = mount(api);
      await advance(5 * 60_000);
      expect(h.handles).toHaveLength(0);
      expect(calls).toHaveLength(1 + RETRY.max);
      expect(status()).toBe('error');
    }
  });

  it('keeps every pair of requests at least the minimum gap apart, even for the shortest valid ticket', async () => {
    const { api, calls } = scripted((n) => lifetime(MIN_TICKET_MS, n));
    const { h } = mount(api);
    await advance(60_000);
    expect(calls.length).toBeGreaterThan(5); // it does keep renewing a valid ticket...
    for (let i = 1; i < calls.length; i++) {
      expect(calls[i]!.at - calls[i - 1]!.at).toBeGreaterThanOrEqual(RENEW.minGapMs);
    }
    // ...but one stream at a time, and one attach per issued ticket.
    expect(h.open()).toHaveLength(1);
    expect(h.handles).toHaveLength(calls.length);
  });

  it('renewDelayAt never returns less than the minimum gap', () => {
    const now = Date.now();
    for (const left of [0, 1, 999, 2_000, 5_000, 8_000, 100_000]) {
      expect(renewDelayAt(now + left, now)).toBeGreaterThanOrEqual(RENEW.minGapMs);
    }
  });

  it('never has two requests in flight: a slow renewal is not joined by another', async () => {
    let concurrent = 0;
    let peak = 0;
    const api: PlaybackApi = {
      integrated: true,
      issue: async () => {
        concurrent++;
        peak = Math.max(peak, concurrent);
        try {
          await new Promise((r) => setTimeout(r, 4_000)); // slower than the renewal cadence
          return lifetime(8_000);
        } finally {
          concurrent--;
        }
      },
    };
    const { h } = mount(api);
    await advance(120_000);
    expect(peak).toBe(1);
    expect(h.open().length).toBeLessThanOrEqual(1);
  });

  it('a stream failing during a renewal does not start a second request', async () => {
    let release!: (t: PlaybackTicket) => void;
    const { api, calls } = scripted((n) => (n === 1 ? lifetime(20_000, 1) : new Promise<PlaybackTicket>((r) => (release = r))));
    const { h } = mount(api);
    await settle();
    await advance(15_100); // renewal point of a 20 s ticket: request 2 is in flight
    expect(calls).toHaveLength(2);
    failWith(h.handles[0]!, net(403)); // the current stream dies meanwhile
    await advance(2_000);
    expect(calls).toHaveLength(2); // no extra request: the renewal in flight decides
    release(lifetime(20_000, 2));
    await settle();
    expect(h.open()).toHaveLength(1);
    expect(h.open()[0]!.url).toBe('/signed/2/live.m3u8');
  });

  it('a hard reconnect replaces a silent renewal instead of racing it', async () => {
    const { api, calls } = scripted((n) => (n === 2 ? new Promise<PlaybackTicket>(() => {}) : lifetime(20_000, n)));
    const { h } = mount(api);
    await settle();
    await advance(15_100); // renewal point of a 20 s ticket; request 2 hangs
    expect(calls).toHaveLength(2);
    // The old stream expires while the hung renewal is still open.
    await advance(5_000);
    expect(calls[1]!.signal?.aborted).toBe(true);
    expect(h.open().length).toBeLessThanOrEqual(1);
  });
});

describe('UI-2: a failed silent renewal does not destroy a valid playback', () => {
  async function playing(api: PlaybackApi, request: typeof live | typeof dvr = live) {
    const view = mount(api, request);
    await settle();
    markPlaying(video());
    return view;
  }

  it('keeps the stream while the URL is valid, retries within its lifetime and recovers', async () => {
    const { api, calls } = scripted((n) => {
      if (n === 2 || n === 3) throw new PlaybackUnavailable('request_failed');
      return lifetime(30_000, n);
    });
    const { h } = await playing(api);
    await advance(23_000); // renewal point (25 % of 30 s = 7.5 s before expiry)
    expect(calls).toHaveLength(2);
    expect(h.handles[0]!.destroyed).toBe(false); // not torn down by the failure
    expect(status()).toBe('playing');
    await advance(RETRY.baseMs + 10);
    expect(calls).toHaveLength(3);
    expect(h.handles[0]!.destroyed).toBe(false);
    await advance(2 * RETRY.baseMs + 10);
    expect(calls).toHaveLength(4); // third try succeeds
    expect(h.handles[0]!.destroyed).toBe(true);
    expect(h.handles).toHaveLength(2);
    expect(h.open()).toHaveLength(1);
    expect(status()).toBe('playing');
  });

  it('a slow renewal times out before the old URL expires and the old stream keeps playing', async () => {
    const { api, calls } = scripted((n) => (n === 1 ? lifetime(30_000, 1) : new Promise<PlaybackTicket>(() => {})));
    const { h } = await playing(api);
    await advance(30_000 - 7_500 + 100);
    expect(calls).toHaveLength(2);
    expect(calls[1]!.signal?.aborted).toBe(false);
    await advance(7_100); // the request gives up 0.5 s before the old URL expires
    expect(calls[1]!.signal?.aborted).toBe(true);
    expect(h.handles[0]!.destroyed).toBe(false);
    expect(status()).toBe('playing');
    await advance(1_000); // and only the expiry itself ends the old stream
    expect(h.handles[0]!.destroyed).toBe(true);
    expect(status()).toBe('reconnecting');
  });

  it('when the URL expires with no replacement it reconnects, then reports an error — never a silent stall', async () => {
    const { api, calls } = scripted((n) => {
      if (n === 1) return lifetime(10_000, 1);
      throw new PlaybackUnavailable('request_failed');
    });
    const { h } = await playing(api);
    await advance(10_000 + 100);
    expect(h.handles[0]!.destroyed).toBe(true); // gone only once the URL is no longer valid
    expect(status()).toBe('reconnecting');
    await advance(5 * 60_000);
    expect(status()).toBe('error');
    expect(h.open()).toHaveLength(0);
    expect(calls.length).toBeLessThanOrEqual(2 + 2 * RETRY.max);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('stops asking after the bounded retries but lets the valid URL play to its end', async () => {
    const { api, calls } = scripted((n) => {
      if (n === 1) return lifetime(120_000, 1);
      throw new PlaybackUnavailable('request_failed');
    });
    const { h } = await playing(api);
    await advance(120_000 - 29_000);
    const before = calls.length;
    await advance(25_000);
    expect(calls.length - before).toBeLessThanOrEqual(RETRY.max + 1);
    const settled = calls.length;
    await advance(3_000);
    expect(calls).toHaveLength(settled); // no more attempts
    expect(h.handles[0]!.destroyed).toBe(false);
    await advance(10_000); // now it has expired
    expect(h.handles[0]!.destroyed).toBe(true);
  });

  it('an expired ticket in a renewal is a failure, not a swap', async () => {
    const { api } = scripted((n) => (n === 1 ? lifetime(30_000, 1) : lifetime(-1000, n)));
    const { h } = await playing(api);
    await advance(30_000 - 7_500 + 100);
    expect(h.handles).toHaveLength(1);
    expect(h.handles[0]!.destroyed).toBe(false);
  });

  it('recording playback keeps its position across a recovered renewal', async () => {
    let calls = 0;
    const api: PlaybackApi = {
      integrated: true,
      issue: async () => {
        calls++;
        if (calls === 2) throw new PlaybackUnavailable('request_failed');
        return { ...lifetime(30_000, calls), live: false };
      },
    };
    const { h } = await playing(api, dvr);
    Object.defineProperty(video(), 'currentTime', { value: 77, configurable: true });
    await advance(30_000 - 7_500 + 100 + 1_100);
    expect(h.handles[1]!.start).toBe(77);
  });

  it('changing channel releases timers, requests and the stream', async () => {
    const { api, calls } = scripted((n) => lifetime(30_000, n));
    const h = harness();
    const view = render(<Player request={live} playback={api} title="t" attach={h.attach} />);
    await settle();
    await advance(23_000); // a renewal is now pending/in progress
    view.rerender(<Player request={{ kind: 'proxy-live', slot: 2 }} playback={api} title="t" attach={h.attach} />);
    await settle();
    expect(h.handles.slice(0, -1).every((x) => x.destroyed)).toBe(true);
    view.unmount();
    expect(h.open()).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
    expect(calls.at(-1)!.signal?.aborted).toBe(true);
  });

  it('closing during a slow renewal leaves no timer and ignores the late answer', async () => {
    let release!: (t: PlaybackTicket) => void;
    const { api } = scripted((n) => (n === 1 ? lifetime(30_000, 1) : new Promise<PlaybackTicket>((r) => (release = r))));
    const { h, unmount } = await playing(api);
    await advance(30_000 - 7_500 + 100);
    unmount();
    release(lifetime(30_000, 2));
    await settle();
    expect(h.handles).toHaveLength(1);
    expect(h.open()).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('a renewal that fails while the stream is already dead', () => {
  it('falls back to one bounded reconnect, not a second parallel request', async () => {
    const { api, calls } = scripted((n) => (n === 2 ? new Promise<PlaybackTicket>(() => {}) : lifetime(20_000, n)));
    const { h } = mount(api);
    await settle();
    await advance(15_100);
    failWith(h.handles[0]!, net(403));
    await advance(7_000); // the renewal gives up at its own deadline, then one bounded reconnect follows
    expect(calls.length).toBeGreaterThanOrEqual(3);
    expect(calls[1]!.signal?.aborted).toBe(true);
    expect(h.open().length).toBeLessThanOrEqual(1);
  });
});

describe('ticket validation', () => {
  const now = Date.parse('2026-12-20T10:00:00Z');
  const t = (patch: object, ms = 60_000) => ({ ...lifetime(ms), expires_at: new Date(now + ms).toISOString(), ...patch });
  it.each([
    [t({}), true],
    [t({ url: 'https://media.example/a.m3u8' }), true],
    [t({ url: '//evil/a.m3u8' }), false],
    [t({ url: 'ftp://x/a.m3u8' }), false],
    [t({ url: 'a b' }), false],
    [t({ url: `/${'x'.repeat(5000)}` }), false],
    [t({ origin: 'other' }), false],
    [t({}, MIN_TICKET_MS - 1), false],
    [t({}, MIN_TICKET_MS), true],
  ])('classifies ticket #%# as ok=%s', (ticket, ok) => {
    expect(checkTicket(ticket, now).ok).toBe(ok);
  });
});
