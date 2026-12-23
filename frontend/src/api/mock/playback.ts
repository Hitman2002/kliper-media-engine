/**
 * Fixture playback adapter: issues short-lived signed URLs over the locally generated synthetic
 * HLS. The signature is checked by the dev server plugin so expiry and renewal are real.
 */
import { SECRET, SIGNED_PREFIX, sign } from './signing';

const aborted = () => new DOMException('aborted', 'AbortError');
const delay = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(aborted());
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => {
      clearTimeout(timer);
      reject(aborted());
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
  /** Recordings carry two selectable audio tracks (alternate renditions), as the real streams do. */
  twoAudioTracks?: boolean;
}

/**
 * One `issue()` call, timed on the page clock (`performance.now()`), so a test can tell a request
 * that started before its player was disposed (legitimate, then aborted or answered) from one
 * that started after (a leak).
 */
export interface IssueRecord {
  id: number;
  startedAt: number;
  /** The caller's signal was already aborted when the request arrived. */
  abortedOnArrival: boolean;
  /** The adapter had already been switched off (the demo session ended). */
  inactiveOnArrival: boolean;
  /** When the caller's signal fired, if it did before the request ended. */
  abortedAt?: number;
  endedAt?: number;
  outcome?: 'ticket' | 'failed' | 'aborted' | 'inactive';
}

export class MockPlaybackApi implements PlaybackApi {
  readonly integrated = true;
  /** Seconds a ticket stays valid. Tests lower it to exercise renewal. */
  constructor(
    private readonly ttlSeconds = 60,
    private readonly now: () => number = Date.now,
    /** Public so a browser test can arm a fault after playback has started. */
    readonly faults: FixtureFaults = {},
  ) {
    this.initialFaults = { ...faults };
  }

  /** The demo session that owns this adapter ended: no fault stays armed, no request is served. */
  deactivate() {
    this.active = false;
    this.generation++;
    this.epoch.abort();
    for (const key of Object.keys(this.faults)) delete this.faults[key as keyof FixtureFaults];
  }
  /** Counterpart for the same instance being mounted again (React re-runs effects in dev). */
  activate() {
    if (!this.active) this.epoch = new AbortController();
    this.active = true;
    Object.assign(this.faults, this.initialFaults);
  }
  /** Tickets issued, requests failed on purpose, and the most requests ever in flight. */
  issued = 0;
  failed = 0;
  peak = 0;
  private inFlight = 0;
  /** Every `issue()` call in order; bounded so a long session cannot grow it without limit. */
  readonly log: IssueRecord[] = [];
  private active = true;
  /** Counts deactivations. A request keeps the number it started under; a later one voids it. */
  private generation = 0;
  /** Aborted by `deactivate()`, so a delayed answer stops waiting even when no caller signal exists. */
  private epoch = new AbortController();
  private readonly initialFaults: FixtureFaults;
  /** Requests being answered right now (a test waits for a renewal to be in flight). */
  get pending() {
    return this.inFlight;
  }

  async issue(request: PlaybackRequest, signal?: AbortSignal): Promise<PlaybackTicket> {
    const record: IssueRecord = {
      id: this.log.length === 0 ? 1 : this.log[this.log.length - 1]!.id + 1,
      startedAt: performance.now(),
      abortedOnArrival: signal?.aborted ?? false,
      inactiveOnArrival: !this.active,
    };
    const generation = this.generation;
    const epoch = this.epoch;
    this.log.push(record);
    if (this.log.length > 200) this.log.shift();
    const onAbort = () => void (record.abortedAt ??= performance.now());
    signal?.addEventListener('abort', onAbort);
    this.inFlight++;
    this.peak = Math.max(this.peak, this.inFlight);
    try {
      if (!this.active) throw this.inactive(record);
      if (signal?.aborted) throw aborted();
      if (this.faults.delayMs) {
        // The caller's signal and the adapter's own end of life both stop the wait.
        const stop = signal ? AbortSignal.any([signal, epoch.signal]) : epoch.signal;
        await delay(this.faults.delayMs, stop).catch((error: unknown) => {
          throw epoch.signal.aborted && !signal?.aborted ? this.inactive(record) : error;
        });
      }
      // Whatever ended the wait, a ticket is never issued under a generation that has ended.
      if (!this.active || generation !== this.generation) throw this.inactive(record);
      const before = this.failed;
      const ticket = this.ticket(request);
      record.outcome = this.failed > before ? 'failed' : 'ticket';
      return ticket;
    } catch (error) {
      record.outcome ??= error instanceof DOMException && error.name === 'AbortError' ? 'aborted' : 'failed';
      throw error;
    } finally {
      record.endedAt = performance.now();
      signal?.removeEventListener('abort', onAbort);
      this.inFlight--;
    }
  }

  private inactive(record: IssueRecord) {
    record.outcome = 'inactive';
    return new PlaybackUnavailable('request_failed');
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
    const folder = !live && this.faults.twoAudioTracks ? 'multi' : 'proxy';
    const token = `${expires}.${sign(SECRET, `${expires}`)}`;
    return {
      url: `${SIGNED_PREFIX}/${token}/${folder}/${file}`,
      expires_at: new Date(expires * 1000).toISOString(),
      origin: 'fixture',
      live,
    };
  }
}
