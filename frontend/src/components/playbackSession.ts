/**
 * Lifecycle of one Proxy playback: it gets a short-lived URL, plays it, renews it before it
 * expires and reconnects when it fails. It is plain TypeScript (no React) so the whole state
 * machine can be driven deterministically with a fake clock.
 *
 * Rules the machine enforces:
 *  - at most one URL request is in flight; a silent renewal never runs beside another request;
 *  - two requests are never closer than `RENEW.minGapMs`, and a ticket that lives shorter than
 *    `MIN_TICKET_MS` (or is expired or malformed) is refused instead of renewed in a loop;
 *  - a failed silent renewal keeps the stream that still holds a valid URL; only when that
 *    URL has expired does the session reconnect (bounded by `RETRY.max`) or report an error;
 *  - every timer, request and stream is released by `dispose()`.
 */
import {
  PlaybackUnavailable,
  playbackReason,
  type PlaybackApi,
  type PlaybackFailure,
  type PlaybackRequest,
  type PlaybackTicket,
} from '../api/playback';
import { redact } from '../api/redact';
import { checkTicket, ticketProblemText } from '../api/ticket';
import type { AttachHls, AudioOption, HlsFatal, HlsHandle } from './hlsEngine';

export type Phase =
  | 'loading'
  | 'connecting'
  | 'playing'
  | 'paused'
  | 'buffering'
  | 'reconnecting'
  | 'unavailable'
  | 'error';

export const RETRY = { max: 4, baseMs: 1000, capMs: 8000 };
export const RENEW = {
  /** Renew when this share of the lifetime is left, but never later than `marginMs` before. */
  share: 0.25,
  marginMs: 3000,
  /** Minimum time between two URL requests of one session. */
  minGapMs: 1000,
  /** A URL request that takes longer than this counts as failed. */
  issueTimeoutMs: 8000,
  /** A silent renewal gives up this long before the current URL expires. */
  expiryGuardMs: 500,
};

/** Milliseconds from `now` until a URL that expires at `expiresAt` should be replaced. */
export const renewDelayAt = (expiresAt: number, now: number): number => {
  const left = expiresAt - now;
  return Math.max(RENEW.minGapMs, left - Math.max(RENEW.marginMs, left * RENEW.share));
};
export const renewDelay = (ticket: PlaybackTicket, now: number): number =>
  renewDelayAt(Date.parse(ticket.expires_at), now);

const backoff = (failures: number) => Math.min(RETRY.capMs, RETRY.baseMs * 2 ** (failures - 1));

/** Only a refused autoplay means "paused"; an interrupted play() is a normal reload. */
export const refusedAutoplay = (set: () => void) => (e: unknown) => {
  if ((e as DOMException | undefined)?.name === 'NotAllowedError') set();
};

export interface SessionEvents {
  state(phase: Phase, detail?: string): void;
  info(info: Pick<PlaybackTicket, 'live' | 'origin'>): void;
  /** The audio tracks the stream offers (empty when there is no choice) and which one plays. */
  audio?(options: AudioOption[]): void;
}

type Slot = 'renew' | 'retry' | 'expiry';

/** What the operator was doing when a stream was released; the next stream continues it. */
interface Intent {
  /** False only when the operator paused a stream that had already been playing. */
  playing: boolean;
  /** Recording position in seconds. Never used for Live. */
  position?: number;
}
/** How far the picture may be from the requested position before we call it a silent jump. */
const JUMP_TOLERANCE_S = 5;
const SEEKABLE_TOLERANCE_S = 0.5;

const clock = (seconds: number) => {
  const total = Math.max(0, Math.round(seconds));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
};

export class PlaybackSession {
  private disposed = false;
  private serial = 0;
  private flight?: { serial: number; controller: AbortController; timeout: number; silent: boolean };
  private current?: { handle: HlsHandle; expiresAt: number };
  /** The operator's audio choice. It survives renewal and reconnect because the key is stable. */
  private chosenAudio?: string;
  private token?: object;
  private intent?: Intent;
  private streamStarted = false;
  /** Position the current stream was asked to start at, still to be verified. */
  private requested?: number;
  private unverify?: () => void;
  private readonly controllers = new Set<AbortController>();
  private hardFailures = 0;
  private softFailures = 0;
  private lastIssueAt = -Infinity;
  private timers: Partial<Record<Slot, number>> = {};
  private readonly onPlaying = () => {
    if (!this.current) return; // a leftover event of a stream that was already released
    this.streamStarted = true;
    this.hardFailures = 0;
    if (this.requested !== undefined) {
      const wanted = this.requested;
      this.requested = undefined;
      if (Math.abs(this.element.currentTime - wanted) > JUMP_TOLERANCE_S) {
        this.positionLost(wanted);
        return;
      }
    }
    this.events.state('playing');
  };

  constructor(
    private readonly element: HTMLVideoElement,
    private readonly request: PlaybackRequest,
    private readonly playback: PlaybackApi,
    private readonly attach: AttachHls,
    private readonly events: SessionEvents,
  ) {}

  start(): void {
    this.element.muted = true;
    this.element.addEventListener('playing', this.onPlaying);
    this.events.state('loading');
    void this.acquire(false);
  }

  /** The operator picks an audio track; the pick is kept for every later stream of this session. */
  selectAudio(key: string): void {
    if (this.disposed) return;
    this.chosenAudio = key;
    this.current?.handle.selectAudio?.(key);
  }

  dispose(): void {
    this.disposed = true;
    this.abortFlight();
    for (const slot of ['renew', 'retry', 'expiry'] as const) this.clear(slot);
    this.release();
    for (const controller of this.controllers) controller.abort();
    this.controllers.clear();
    this.element.removeEventListener('playing', this.onPlaying);
    this.element.removeAttribute('src');
    this.element.load();
  }

  private schedule(slot: Slot, ms: number, run: () => void) {
    this.clear(slot);
    this.timers[slot] = window.setTimeout(() => {
      this.timers[slot] = undefined;
      if (!this.disposed) run();
    }, ms);
  }
  private clear(slot: Slot) {
    window.clearTimeout(this.timers[slot]);
    this.timers[slot] = undefined;
  }
  /** Reads what the operator was doing. It must run BEFORE the stream is destroyed. */
  private capture() {
    if (!this.current) return; // no stream to read: keep the earlier intent
    const time = this.element.currentTime;
    this.intent = {
      // Only a stream that has really played can have been paused by the operator; one that was
      // still connecting keeps the default (play) or the earlier intent.
      playing: this.streamStarted ? !this.element.paused : (this.intent?.playing ?? true),
      position: Number.isFinite(time) && time > 0 ? time : this.intent?.position,
    };
  }
  private release() {
    this.capture();
    this.unverify?.();
    this.unverify = undefined;
    this.requested = undefined;
    this.streamStarted = false;
    this.token = undefined;
    this.current?.handle.destroy();
    this.current = undefined;
  }
  private abortFlight() {
    if (!this.flight) return;
    window.clearTimeout(this.flight.timeout);
    this.flight.controller.abort();
    this.flight = undefined;
    this.serial++;
  }

  private async acquire(silent: boolean): Promise<void> {
    if (this.disposed) return;
    if (this.flight) {
      if (silent) return; // never a second request beside one in flight
      this.abortFlight(); // a reconnect replaces a silent renewal
    }
    const wait = this.lastIssueAt + RENEW.minGapMs - Date.now();
    if (wait > 0) {
      this.schedule(silent ? 'renew' : 'retry', wait, () => void this.acquire(silent));
      return;
    }
    const serial = ++this.serial;
    const controller = new AbortController();
    this.controllers.clear(); // finished requests need no tracking; an open one lives in `flight`
    this.controllers.add(controller);
    // A silent renewal must answer before the URL it replaces expires.
    const budget = silent && this.current
      ? this.current.expiresAt - Date.now() - RENEW.expiryGuardMs
      : RENEW.issueTimeoutMs;
    if (budget <= 0) {
      this.issueFailed(true, 'Rok važenja je istekao pre odgovora.');
      return;
    }
    const timeout = window.setTimeout(() => {
      if (this.flight?.serial !== serial) return;
      this.flight = undefined;
      this.serial++; // a late answer is ignored
      controller.abort();
      this.issueFailed(silent, `${playbackReason.request_failed} (istek vremena)`);
    }, Math.min(budget, RENEW.issueTimeoutMs));
    this.flight = { serial, controller, timeout, silent };
    this.lastIssueAt = Date.now();

    let raw: unknown;
    try {
      raw = await this.playback.issue(this.request, controller.signal);
    } catch (error) {
      if (this.disposed || this.flight?.serial !== serial) return;
      window.clearTimeout(timeout);
      this.flight = undefined;
      if (!silent && error instanceof PlaybackUnavailable && error.reason !== 'request_failed') {
        this.unavailable(error.reason);
      } else {
        this.issueFailed(silent, playbackReason.request_failed);
      }
      return;
    }
    if (this.disposed || this.flight?.serial !== serial) return;
    window.clearTimeout(timeout);
    this.flight = undefined;
    const checked = checkTicket(raw, Date.now());
    if (!checked.ok) {
      this.issueFailed(silent, ticketProblemText[checked.problem]);
      return;
    }
    this.install(checked.ticket, checked.expiresAt, silent);
  }

  private issueFailed(silent: boolean, reason: string) {
    const now = Date.now();
    if (silent && this.current && now < this.current.expiresAt) {
      // UI-2: the stream still holds a valid URL. Keep it and try again, within its lifetime.
      this.softFailures++;
      if (this.softFailures > RETRY.max) return;
      const delay = backoff(this.softFailures);
      if (now + delay < this.current.expiresAt - RENEW.expiryGuardMs) {
        this.schedule('renew', delay, () => void this.acquire(true));
      }
      return;
    }
    this.failHard(reason);
  }

  private install(ticket: PlaybackTicket, expiresAt: number, silent: boolean) {
    const element = this.element;
    // Releasing the old stream first records what the operator was doing (playing, paused,
    // position); reading the element afterwards would see a detached, paused one.
    this.release();
    const intent = this.intent ?? { playing: true };
    const start = ticket.live ? undefined : intent.position;
    this.softFailures = 0;
    this.events.info({ live: ticket.live, origin: ticket.origin });
    if (!silent) this.events.state('connecting');
    const token = {};
    this.token = token;
    const handle = this.attach(element, ticket.url, {
      startPosition: start,
      onFatal: (error) => this.fatal(token, error),
      onAudio: (options) => {
        if (this.token !== token) return;
        const wanted = this.chosenAudio;
        const chosen = options.find((o) => o.key === wanted);
        if (chosen && !chosen.selected) return this.current?.handle.selectAudio?.(chosen.key);
        this.events.audio?.(options);
      },
    });
    if (this.token !== token) {
      handle.destroy(); // failed while attaching
      return;
    }
    this.current = { handle, expiresAt };
    if (start !== undefined && start > 0) this.expectPosition(token, start);
    const now = Date.now();
    this.schedule('renew', renewDelayAt(expiresAt, now), () => void this.acquire(true));
    this.schedule('expiry', expiresAt - now, () => this.expired());
    if (intent.playing) {
      void element.play()?.catch(
        refusedAutoplay(() => {
          if (this.token === token) this.events.state('paused'); // not a stream we have since replaced
        }),
      );
    } else {
      this.events.state('paused'); // the operator paused: stay paused on the new stream
    }
  }

  /** The recording must still hold the position we return to; otherwise say so, do not jump. */
  private expectPosition(token: object, position: number) {
    this.requested = position;
    const element = this.element;
    const check = () => {
      element.removeEventListener('loadedmetadata', check);
      this.unverify = undefined;
      if (this.token !== token) return;
      const ranges = element.seekable;
      if (ranges.length === 0) return; // not known yet: the first picture is checked instead
      for (let i = 0; i < ranges.length; i++) {
        if (position >= ranges.start(i) - SEEKABLE_TOLERANCE_S && position <= ranges.end(i) + SEEKABLE_TOLERANCE_S) return;
      }
      this.positionLost(position);
    };
    element.addEventListener('loadedmetadata', check);
    this.unverify = () => element.removeEventListener('loadedmetadata', check);
  }

  private positionLost(position: number) {
    this.release();
    this.abortFlight();
    for (const slot of ['renew', 'retry', 'expiry'] as const) this.clear(slot);
    this.events.state('error', `Prethodna pozicija u snimku (${clock(position)}) više nije dostupna.`);
  }

  /** The URL ran out without a replacement. */
  private expired() {
    this.abortFlight();
    this.failHard('Playback adresa je istekla bez obnove.');
  }

  private fatal(token: object, error: HlsFatal) {
    if (this.disposed || this.token !== token) return;
    if (error.kind === 'network') {
      // A refused or dropped request is most often an expired signature: ask for a new one.
      const reason = error.httpStatus ? `HTTP ${error.httpStatus}` : error.detail;
      if (this.flight?.silent) {
        // The renewal already in flight decides what happens next.
        this.release();
        this.clear('expiry');
        this.clear('renew');
        this.events.state('reconnecting', redact(reason));
        return;
      }
      this.failHard(reason);
      return;
    }
    this.release();
    this.abortFlight();
    for (const slot of ['renew', 'retry', 'expiry'] as const) this.clear(slot);
    this.events.state('error', redact(error.detail));
  }

  private failHard(reason: string) {
    this.hardFailures++;
    this.release();
    this.abortFlight();
    for (const slot of ['renew', 'retry', 'expiry'] as const) this.clear(slot);
    if (this.hardFailures > RETRY.max) {
      this.events.state('error', redact(reason));
      return;
    }
    this.events.state('reconnecting', `${redact(reason)} (pokušaj ${this.hardFailures}/${RETRY.max})`);
    this.schedule('retry', backoff(this.hardFailures), () => void this.acquire(false));
  }

  private unavailable(reason: PlaybackFailure) {
    this.release();
    for (const slot of ['renew', 'retry', 'expiry'] as const) this.clear(slot);
    this.events.state('unavailable', playbackReason[reason]);
  }
}
