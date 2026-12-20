/**
 * Fixture playback adapter: issues short-lived signed URLs over the locally generated synthetic
 * HLS. The signature is checked by the dev server plugin so expiry and renewal are real.
 */
import { SECRET, SIGNED_PREFIX, sign } from './signing';

const delay = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => {
      clearTimeout(timer);
      reject(new DOMException('aborted', 'AbortError'));
    });
  });
import {
  PlaybackUnavailable,
  type PlaybackApi,
  type PlaybackRequest,
  type PlaybackTicket,
} from '../playback';

/** Fault injection for fixtures only: what a misbehaving backend would do. */
export interface FixtureFaults {
  /** Every request after this many tickets issued in total fails (a renewal that never works). */
  failAfter?: number;
  /** Each answer takes this long (a slow backend). */
  delayMs?: number;
}

export class MockPlaybackApi implements PlaybackApi {
  readonly integrated = true;
  /** Seconds a ticket stays valid. Tests lower it to exercise renewal. */
  constructor(
    private readonly ttlSeconds = 60,
    private readonly now: () => number = Date.now,
    /** Public so a browser test can arm a fault after playback has started. */
    readonly faults: FixtureFaults = {},
  ) {}
  /** Tickets issued, requests failed on purpose, and the most requests ever in flight. */
  issued = 0;
  failed = 0;
  peak = 0;
  private inFlight = 0;
  /** Requests being answered right now (a test waits for a renewal to be in flight). */
  get pending() {
    return this.inFlight;
  }

  async issue(request: PlaybackRequest, signal?: AbortSignal): Promise<PlaybackTicket> {
    this.inFlight++;
    this.peak = Math.max(this.peak, this.inFlight);
    try {
      if (this.faults.delayMs) await delay(this.faults.delayMs, signal);
      return this.ticket(request);
    } finally {
      this.inFlight--;
    }
  }

  private ticket(request: PlaybackRequest): PlaybackTicket {
    if (request.kind === 'proxy-dvr' && !/^dvr-\d+$/.test(request.sessionId)) {
      throw new PlaybackUnavailable('not_found');
    }
    if (this.faults.failAfter !== undefined && this.issued >= this.faults.failAfter) {
      this.failed++;
      throw new PlaybackUnavailable('request_failed');
    }
    this.issued++;
    const expires = Math.floor(this.now() / 1000) + this.ttlSeconds;
    const live = request.kind === 'proxy-live';
    const file = live ? 'live.m3u8' : 'vod.m3u8';
    const token = `${expires}.${sign(SECRET, `${expires}`)}`;
    return {
      url: `${SIGNED_PREFIX}/${token}/proxy/${file}`,
      expires_at: new Date(expires * 1000).toISOString(),
      origin: 'fixture',
      live,
    };
  }
}
