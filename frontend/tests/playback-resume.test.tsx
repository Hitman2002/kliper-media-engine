/**
 * B-2: after a fatal network event the new stream must continue what the operator was doing:
 * resume if it was playing, stay paused if the operator paused, return to the DVR position,
 * keep Live behaviour, and say so when the position is gone. The harness models the worst
 * case of `hls.destroy()`: the element is left paused at 0, so any intent read AFTER the
 * release is wrong. Real hls.js is covered by e2e/resume.spec.ts.
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PlaybackApi, PlaybackTicket } from '../src/api/playback';
import type { AttachHls, HlsFatal } from '../src/components/hlsEngine';
import { Player } from '../src/components/Player';
import { RETRY } from '../src/components/playbackSession';

const live = { kind: 'proxy-live', slot: 1 } as const;
const dvr = { kind: 'proxy-dvr', sessionId: 'dvr-0001', slot: 1 } as const;
const ticket = (ms: number, n: number, isLive: boolean): PlaybackTicket => ({
  url: `/signed/${n}/x.m3u8`, expires_at: new Date(Date.now() + ms).toISOString(), origin: 'engine', live: isLive,
});

interface Media { paused: boolean; currentTime: number; ranges: [number, number][]; plays: number }
function modelElement(video: HTMLVideoElement, media: Media) {
  Object.defineProperty(video, 'paused', { get: () => media.paused, configurable: true });
  Object.defineProperty(video, 'currentTime', { get: () => media.currentTime, set: (v: number) => void (media.currentTime = v), configurable: true });
  Object.defineProperty(video, 'seekable', {
    get: () => ({ length: media.ranges.length, start: (i: number) => media.ranges[i]![0], end: (i: number) => media.ranges[i]![1] }),
    configurable: true,
  });
  video.play = vi.fn(async () => { media.plays++; media.paused = false; }) as never;
  video.pause = vi.fn(() => void (media.paused = true)) as never;
}

function setup(request: typeof live | typeof dvr, step: (n: number) => Promise<PlaybackTicket> | PlaybackTicket, ttlMs = 60_000) {
  const media: Media = { paused: true, currentTime: 0, ranges: [[0, 600]], plays: 0 };
  const calls: number[] = [];
  const handles: { url: string; destroyed: boolean; fail: (e: HlsFatal) => void; start?: number }[] = [];
  const attach: AttachHls = (_v, url, { onFatal, startPosition }) => {
    const h = { url, destroyed: false, fail: onFatal, start: startPosition };
    handles.push(h);
    return {
      destroy: () => {
        h.destroyed = true;
        media.paused = true; // pessimistic model of hls.destroy(): detached media is left paused at 0
        media.currentTime = 0;
      },
    };
  };
  const api: PlaybackApi = { integrated: true, issue: async () => { calls.push(Date.now()); return step(calls.length); } };
  void ttlMs;
  render(<Player request={request} playback={api} title="t" attach={attach} />);
  const video = screen.getByLabelText('t') as HTMLVideoElement;
  modelElement(video, media);
  return { media, calls, handles, video, open: () => handles.filter((h) => !h.destroyed) };
}

const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const status = () => document.querySelector('[data-phase]')!.getAttribute('data-phase');
const net = (code = 403): HlsFatal => ({ kind: 'network', httpStatus: code, detail: 'x' });
const fatal = (h: { fail: (e: HlsFatal) => void }) => act(() => h.fail(net()));
const startPlaying = async (s: ReturnType<typeof setup>, position = 0) => {
  await advance(0);
  s.media.paused = false;
  s.media.currentTime = position;
  fireEvent.playing(s.video);
};
const userPause = (s: ReturnType<typeof setup>) => {
  s.media.paused = true;
  fireEvent.pause(s.video);
};

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-20T10:00:00Z') });
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('fatal network event during a ticket renewal', () => {
  const slowRenewal = (isLive: boolean) => (n: number) =>
    n === 1 ? ticket(40_000, 1, isLive) : new Promise<PlaybackTicket>((r) => setTimeout(() => r(ticket(40_000, n, isLive)), 6_000));

  it('Live: playback continues on the replacement stream', async () => {
    const s = setup(live, slowRenewal(true));
    await startPlaying(s);
    await advance(30_100); // renewal in flight
    expect(s.calls).toHaveLength(2);
    const before = s.media.plays;
    await fatal(s.handles[0]!); // the old stream dies while the renewal is pending
    await advance(6_000);
    expect(s.open()).toHaveLength(1);
    expect(s.media.plays).toBeGreaterThan(before); // resumed
    expect(s.open()[0]!.start).toBeUndefined(); // Live keeps Live behaviour
    expect(s.calls).toHaveLength(2); // no extra request
  });

  it('DVR: returns to the position the operator was at', async () => {
    const s = setup(dvr, (n) => (n === 1 ? ticket(40_000, 1, false) : new Promise<PlaybackTicket>((r) => setTimeout(() => r(ticket(40_000, n, false)), 6_000))));
    await startPlaying(s, 77);
    await advance(30_100);
    await fatal(s.handles[0]!);
    await advance(6_000);
    expect(s.open()[0]!.start).toBe(77);
    expect(s.media.plays).toBeGreaterThan(0);
  });

  it('a deliberate pause survives', async () => {
    const s = setup(dvr, slowRenewal(false));
    await startPlaying(s, 12);
    userPause(s);
    await advance(30_100);
    const before = s.media.plays;
    await fatal(s.handles[0]!);
    await advance(6_000);
    expect(s.open()[0]!.start).toBe(12);
    expect(s.media.plays).toBe(before); // not resumed
    expect(status()).toBe('paused');
  });
});

describe('fatal network event without a renewal in flight (hard reconnect)', () => {
  const steady = (isLive: boolean) => (n: number) => ticket(60_000, n, isLive);

  it('DVR: reconnect keeps the position', async () => {
    const s = setup(dvr, steady(false));
    await startPlaying(s, 123);
    await fatal(s.handles[0]!);
    await advance(RETRY.baseMs + 50);
    expect(s.open()).toHaveLength(1);
    expect(s.open()[0]!.start).toBe(123);
    expect(s.media.plays).toBeGreaterThan(1);
  });

  it('a deliberate pause is not undone by the reconnect', async () => {
    const s = setup(live, steady(true));
    await startPlaying(s);
    userPause(s);
    const before = s.media.plays;
    await fatal(s.handles[0]!);
    await advance(RETRY.baseMs + 50);
    expect(s.open()).toHaveLength(1);
    expect(s.media.plays).toBe(before);
    expect(status()).toBe('paused');
  });

  it('Live: reconnect plays at the live edge, never at an old position', async () => {
    const s = setup(live, steady(true));
    await startPlaying(s, 300);
    await fatal(s.handles[0]!);
    await advance(RETRY.baseMs + 50);
    expect(s.open()[0]!.start).toBeUndefined();
    expect(s.media.plays).toBeGreaterThan(1);
  });

  it('keeps the intent through several failed attempts', async () => {
    let n = 0;
    const s = setup(dvr, () => {
      n++;
      if (n === 2 || n === 3) throw new Error('down');
      return ticket(60_000, n, false);
    });
    await startPlaying(s, 55);
    await fatal(s.handles[0]!);
    await advance(20_000);
    expect(s.open()).toHaveLength(1);
    expect(s.open()[0]!.start).toBe(55);
    expect(s.calls.length).toBeLessThanOrEqual(1 + 1 + RETRY.max);
  });
});

describe('DVR position that is no longer available', () => {
  it('shows a clear state instead of silently jumping to another frame', async () => {
    const s = setup(dvr, (n) => ticket(60_000, n, false));
    await startPlaying(s, 400);
    await fatal(s.handles[0]!);
    s.media.ranges = [[0, 100]]; // the recording no longer reaches 400 s
    await advance(RETRY.baseMs + 50);
    fireEvent.loadedMetadata(s.video);
    expect(status()).toBe('error');
    expect(screen.getByRole('alert').textContent).toMatch(/pozicij/i);
    expect(s.open()).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('accepts a position that is still inside the recording', async () => {
    const s = setup(dvr, (n) => ticket(60_000, n, false));
    await startPlaying(s, 50);
    await fatal(s.handles[0]!);
    await advance(RETRY.baseMs + 50);
    fireEvent.loadedMetadata(s.video);
    expect(status()).not.toBe('error');
    expect(s.open()).toHaveLength(1);
  });
});

describe('late callbacks of a previous generation', () => {
  it('a late autoplay refusal of an old stream does not pause the new one', async () => {
    const s = setup(live, (n) => ticket(60_000, n, true));
    let refuse!: (e: unknown) => void;
    s.video.play = vi.fn(() => new Promise<void>((_ok, bad) => (refuse = bad))) as never;
    await advance(0);
    const refuseOld = refuse; // the pending play() of the first stream
    const first = s.handles[0]!;
    // The old stream is replaced (hard reconnect) while its play() promise is still pending.
    await act(async () => first.fail(net()));
    await advance(RETRY.baseMs + 50);
    s.video.play = vi.fn(async () => { s.media.plays++; s.media.paused = false; }) as never;
    fireEvent.playing(s.video);
    expect(status()).toBe('playing');
    await act(async () => refuseOld(new DOMException('late', 'NotAllowedError')));
    expect(status()).toBe('playing');
  });

  it('a fatal event of a replaced stream is ignored', async () => {
    const s = setup(live, (n) => ticket(60_000, n, true));
    await startPlaying(s);
    const old = s.handles[0]!;
    await fatal(old);
    await advance(RETRY.baseMs + 50);
    const calls = s.calls.length;
    await fatal(old); // zombie callback from the previous generation
    await advance(RETRY.capMs + 100);
    expect(s.calls.length).toBe(calls);
    expect(s.open()).toHaveLength(1);
  });

  it('never has more than one request in flight through the whole sequence', async () => {
    let inFlight = 0;
    let peak = 0;
    const s = setup(live, async (n) => {
      inFlight++;
      peak = Math.max(peak, inFlight);
      await new Promise((r) => setTimeout(r, 2_000));
      inFlight--;
      return ticket(20_000, n, true);
    });
    await startPlaying(s);
    for (let i = 0; i < 4; i++) {
      await advance(15_000);
      const open = s.open().at(-1);
      if (open) await fatal(open);
    }
    await advance(60_000);
    expect(peak).toBe(1);
  });
});
