import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MockPlaybackApi } from '../src/api/mock/playback';
import {
  PlaybackUnavailable,
  UnavailablePlaybackApi,
  type PlaybackApi,
  type PlaybackFailure,
  type PlaybackRequest,
  type PlaybackTicket,
} from '../src/api/playback';
import type { AttachHls, HlsFatal } from '../src/components/hlsEngine';
import { Player, RETRY, renewDelay } from '../src/components/Player';
import { signedPath } from '../scripts/synthetic-live';

const live: PlaybackRequest = { kind: 'proxy-live', slot: 1 };
const dvr: PlaybackRequest = { kind: 'proxy-dvr', sessionId: 'dvr-0001', slot: 1 };

/** Records every attach/destroy so tests can prove nothing is left running. */
function harness() {
  const handles: { url: string; destroyed: boolean; fail: (e: HlsFatal) => void; start?: number }[] = [];
  const attach: AttachHls = (_video, url, { onFatal, startPosition }) => {
    const handle = { url, destroyed: false, fail: onFatal, start: startPosition };
    handles.push(handle);
    return { destroy: () => void (handle.destroyed = true) };
  };
  return { attach, handles, open: () => handles.filter((h) => !h.destroyed) };
}

const video = () => screen.getByLabelText('t') as HTMLVideoElement;
/** A real `playing` event means the element is not paused; jsdom does not model that. */
const markPlaying = (v: HTMLVideoElement) => {
  Object.defineProperty(v, 'paused', { value: false, configurable: true });
  fireEvent.playing(v);
};

const status = () => document.querySelector('[data-phase]')!.getAttribute('data-phase');

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-19T10:00:00Z') });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const fail = (handle: { fail: (e: HlsFatal) => void }, e: HlsFatal) => act(() => handle.fail(e));
const settle = () => act(() => vi.advanceTimersByTimeAsync(0));
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

function mount(playback: PlaybackApi, h = harness(), request = live) {
  const view = render(<Player request={request} playback={playback} title="t" attach={h.attach} />);
  return { h, ...view };
}

describe('Proxy player', () => {
  it('asks for a ticket, attaches only the returned URL and reports playing', async () => {
    const playback = new MockPlaybackApi(60);
    const { h } = mount(playback);
    expect(status()).toBe('loading');
    await settle();
    expect(h.handles).toHaveLength(1);
    expect(h.handles[0]!.url).toMatch(/^\/synthetic\/signed\/\d+\.[0-9a-f]{8}\/proxy\/live\.m3u8$/);
    expect(status()).toBe('connecting');
    markPlaying(video());
    expect(status()).toBe('playing');
    expect(screen.getByText('SINTETIČKI SIGNAL')).toBeDefined();
  });

  it('never requests original video: only Proxy kinds exist', async () => {
    const issue = vi.fn(async (r: PlaybackRequest): Promise<PlaybackTicket> => {
      expect(['proxy-live', 'proxy-dvr']).toContain(r.kind);
      return { url: '/x.m3u8', expires_at: new Date(Date.now() + 60_000).toISOString(), origin: 'engine', live: true };
    });
    mount({ integrated: true, issue });
    await settle();
    expect(issue).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(issue.mock.calls[0])).not.toMatch(/token|authorization|bearer/i);
  });

  it('renews a short-lived URL before it expires and releases the old one', async () => {
    const playback = new MockPlaybackApi(20);
    const { h } = mount(playback);
    await settle();
    markPlaying(video());
    const first = h.handles[0]!.url;
    await advance(10_000);
    expect(playback.issued).toBe(1);
    await advance(6_000); // past the renewal point (25 % of 20 s = 5 s before expiry)
    expect(playback.issued).toBe(2);
    expect(h.handles).toHaveLength(2);
    expect(h.handles[0]!.destroyed).toBe(true);
    expect(h.handles[1]!.url).not.toBe(first);
    expect(h.open()).toHaveLength(1);
    expect(status()).toBe('playing');
  });

  it('keeps the position when a recording ticket is renewed', async () => {
    const { h } = mount(new MockPlaybackApi(20), harness(), dvr);
    await settle();
    Object.defineProperty(video(), 'currentTime', { value: 42, configurable: true });
    await advance(16_000);
    expect(h.handles[1]!.start).toBe(42);
  });

  it('reconnects with a new ticket after a refused request, then recovers', async () => {
    const playback = new MockPlaybackApi(60);
    const { h } = mount(playback);
    await settle();
    fail(h.handles[0]!, { kind: 'network', httpStatus: 403, detail: 'x' });
    await settle();
    expect(status()).toBe('reconnecting');
    await advance(RETRY.baseMs + 10);
    expect(playback.issued).toBe(2);
    expect(h.open()).toHaveLength(1);
    markPlaying(video());
    expect(status()).toBe('playing');
  });

  it('gives up with an error after the bounded retries and retries on request', async () => {
    const playback = new MockPlaybackApi(60);
    const { h } = mount(playback);
    await settle();
    for (let i = 0; i <= RETRY.max; i++) {
      fail(h.open().at(-1)!, { kind: 'network', httpStatus: 500, detail: 'x' });
      await advance(RETRY.capMs + 10);
    }
    expect(status()).toBe('error');
    expect(screen.getByRole('alert').textContent).toContain('HTTP 500');
    expect(h.open()).toHaveLength(0);
    const issued = playback.issued;
    fireEvent.click(screen.getByText('Pokušaj ponovo'));
    await settle();
    expect(playback.issued).toBe(issued + 1);
    expect(status()).toBe('connecting');
  });

  it('does not retry an unrecoverable media error', async () => {
    const { h } = mount(new MockPlaybackApi(60));
    await settle();
    fail(h.handles[0]!, { kind: 'media', detail: 'bufferAppendError' });
    expect(status()).toBe('error');
    await advance(30_000);
    expect(h.handles).toHaveLength(1);
  });

  it.each<PlaybackFailure>(['no_endpoint', 'proxy_not_ready', 'not_found'])(
    'shows unavailable for %s without attaching or retrying',
    async (reason) => {
      const issue = vi.fn().mockRejectedValue(new PlaybackUnavailable(reason));
      const { h } = mount({ integrated: true, issue });
      await settle();
      expect(status()).toBe('unavailable');
      expect(screen.getByRole('alert').textContent).toContain('Proxy video nije dostupan');
      await advance(60_000);
      expect(issue).toHaveBeenCalledTimes(1);
      expect(h.handles).toHaveLength(0);
    },
  );

  it('retries when the URL request itself fails, with back-off', async () => {
    const issue = vi
      .fn<PlaybackApi['issue']>()
      .mockRejectedValueOnce(new PlaybackUnavailable('request_failed'))
      .mockResolvedValue({
        url: '/ok.m3u8',
        expires_at: new Date(Date.now() + 60_000).toISOString(),
        origin: 'engine',
        live: true,
      });
    const { h } = mount({ integrated: true, issue });
    await settle();
    expect(status()).toBe('reconnecting');
    await advance(RETRY.baseMs + 10);
    expect(h.handles[0]!.url).toBe('/ok.m3u8');
  });

  it('the unavailable API used in real mode never produces a URL', async () => {
    const { h } = mount(new UnavailablePlaybackApi());
    await settle();
    expect(status()).toBe('unavailable');
    expect(h.handles).toHaveLength(0);
  });

  it('labels only fixture playback as synthetic', async () => {
    const issue = vi.fn().mockResolvedValue({
      url: '/e.m3u8', expires_at: new Date(Date.now() + 60_000).toISOString(), origin: 'engine', live: true,
    });
    mount({ integrated: true, issue });
    await settle();
    expect(screen.queryByText('SINTETIČKI SIGNAL')).toBeNull();
  });
});

describe('player resources', () => {
  it('releases the stream, timers and pending request when closed', async () => {
    const signals: AbortSignal[] = [];
    const inner = new MockPlaybackApi(60);
    const playback: PlaybackApi = {
      integrated: true,
      issue: (r, s) => {
        if (s) signals.push(s);
        return inner.issue(r);
      },
    };
    const { h, unmount } = mount(playback);
    await settle();
    expect(vi.getTimerCount()).toBeGreaterThan(0); // renewal timer
    unmount();
    expect(h.open()).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
    expect(signals.every((s) => s.aborted)).toBe(true);
  });

  it('leaves nothing behind after many open/close cycles, including mid-reconnect', async () => {
    const playback = new MockPlaybackApi(60);
    const h = harness();
    for (let i = 0; i < 25; i++) {
      const { unmount } = render(<Player request={live} playback={playback} title="t" attach={h.attach} />);
      await settle();
      if (i % 3 === 0) await fail(h.open().at(-1)!, { kind: 'network', httpStatus: 403, detail: 'x' });
      if (i % 5 === 0) await advance(500);
      unmount();
    }
    expect(h.open()).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
    expect(h.handles.every((x) => x.destroyed)).toBe(true);
  });

  it('does not attach when closed before the ticket arrives', async () => {
    let resolve!: (t: PlaybackTicket) => void;
    const issue = vi.fn(() => new Promise<PlaybackTicket>((r) => (resolve = r)));
    const { h, unmount } = mount({ integrated: true, issue });
    unmount();
    resolve({ url: '/late.m3u8', expires_at: new Date(Date.now() + 9e4).toISOString(), origin: 'engine', live: true });
    await settle();
    expect(h.handles).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('signed URL helpers', () => {
  it('renews with a margin and never later than expiry', () => {
    const ticket = (s: number): PlaybackTicket => ({
      url: '', origin: 'engine', live: true, expires_at: new Date(Date.now() + s * 1000).toISOString(),
    });
    expect(renewDelay(ticket(100), Date.now())).toBe(75_000);
    expect(renewDelay(ticket(8), Date.now())).toBe(5_000);
    // Never sooner than the minimum gap, so a very short ticket cannot make a request loop.
    expect(renewDelay(ticket(1), Date.now())).toBe(1_000);
  });

  it('serves fixture paths only while the signature is valid', async () => {
    const api = new MockPlaybackApi(30);
    const ticket = await api.issue(live);
    const now = Date.now();
    expect(signedPath(ticket.url, now)).toEqual({ rest: '/synthetic/proxy/live.m3u8' });
    expect(signedPath(ticket.url, now + 31_000)).toEqual({ status: 403 });
    expect(signedPath(ticket.url.replace(/\.[0-9a-f]{8}\//, '.deadbeef/'), now)).toEqual({ status: 403 });
    expect(signedPath('/synthetic/proxy/live.m3u8', now)).toBeNull();
  });

  it('refuses a malformed recording id', async () => {
    await expect(new MockPlaybackApi().issue({ kind: 'proxy-dvr', sessionId: '../x', slot: 1 })).rejects.toBeInstanceOf(
      PlaybackUnavailable,
    );
  });
});
