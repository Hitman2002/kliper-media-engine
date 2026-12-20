/**
 * Proxy HLS monitor. It asks a PlaybackApi for a short-lived URL, renews it before it expires,
 * and reconnects with a bounded back-off. Every state is visible; nothing fails silently.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  PlaybackUnavailable,
  playbackReason,
  type PlaybackApi,
  type PlaybackFailure,
  type PlaybackRequest,
  type PlaybackTicket,
} from '../api/playback';
import { duration } from '../domain/format';
import { attachHls, type AttachHls, type HlsFatal, type HlsHandle } from './hlsEngine';

export type Phase =
  | 'loading'
  | 'connecting'
  | 'playing'
  | 'paused'
  | 'buffering'
  | 'reconnecting'
  | 'unavailable'
  | 'error';

const LABELS: Record<Phase, string> = {
  loading: 'Traženje adrese…',
  connecting: 'Povezivanje…',
  playing: 'Reprodukcija',
  paused: 'Pauzirano',
  buffering: 'Baferovanje…',
  reconnecting: 'Ponovno povezivanje…',
  unavailable: 'Nije dostupno',
  error: 'Greška',
};
const LIVE_EDGE_SECONDS = 8;
/** Renew when this share of the lifetime is left, but never later than `MIN_MARGIN_MS` before. */
const RENEW_SHARE = 0.25;
const MIN_MARGIN_MS = 3000;
export const RETRY = { max: 4, baseMs: 1000, capMs: 8000 };

/** Only a refused autoplay means "paused"; an interrupted play() is a normal reload. */
const refused = (set: (phase: Phase) => void) => (e: unknown) => {
  if ((e as DOMException | undefined)?.name === 'NotAllowedError') set('paused');
};

export const requestKey = (r: PlaybackRequest) =>
  r.kind === 'proxy-live' ? `live:${r.slot}` : `dvr:${r.sessionId}`;

/** Milliseconds until a ticket should be replaced. */
export function renewDelay(ticket: PlaybackTicket, now: number): number {
  const left = Date.parse(ticket.expires_at) - now;
  return Math.max(0, left - Math.max(MIN_MARGIN_MS, left * RENEW_SHARE));
}

const renewable = (e: HlsFatal) => e.kind === 'network';

export function Player({
  request,
  playback,
  title,
  compact = false,
  attach = attachHls,
}: {
  request: PlaybackRequest;
  playback: PlaybackApi;
  title: string;
  compact?: boolean;
  attach?: AttachHls;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [phase, setPhase] = useState<Phase>('loading');
  const [detail, setDetail] = useState<string>();
  const [muted, setMuted] = useState(true);
  const [time, setTime] = useState({ position: 0, end: 0 });
  const [attempt, setAttempt] = useState(0);
  const [info, setInfo] = useState<Pick<PlaybackTicket, 'live' | 'origin'>>();

  const key = requestKey(request);
  useEffect(() => {
    const element = video.current;
    if (!element) return;
    const controller = new AbortController();
    let handle: HlsHandle | undefined;
    let timer: number | undefined;
    let failures = 0;
    let alive = true;

    const clear = () => {
      window.clearTimeout(timer);
      timer = undefined;
    };
    const release = () => {
      handle?.destroy();
      handle = undefined;
    };
    const fail = (reason: string) => {
      failures++;
      release();
      if (failures > RETRY.max) {
        setDetail(reason);
        setPhase('error');
        return;
      }
      setDetail(`${reason} (pokušaj ${failures}/${RETRY.max})`);
      setPhase('reconnecting');
      clear();
      timer = window.setTimeout(
        () => void open(false),
        Math.min(RETRY.capMs, RETRY.baseMs * 2 ** (failures - 1)),
      );
    };
    const unavailable = (reason: PlaybackFailure) => {
      release();
      clear();
      setDetail(playbackReason[reason]);
      setPhase('unavailable');
    };

    async function open(first: boolean, silent = false) {
      if (!alive) return;
      const position = silent ? element!.currentTime : undefined;
      // A swap detaches the media; playback resumes only if it was running before.
      const resume = !silent || !element!.paused;
      if (!silent) setPhase(first ? 'loading' : 'reconnecting');
      let ticket: PlaybackTicket;
      try {
        ticket = await playback.issue(request, controller.signal);
      } catch (error) {
        if (!alive) return;
        if (error instanceof PlaybackUnavailable && error.reason !== 'request_failed') {
          unavailable(error.reason);
        } else {
          fail(playbackReason.request_failed);
        }
        return;
      }
      if (!alive) return;
      release();
      setInfo({ live: ticket.live, origin: ticket.origin });
      if (!silent) setPhase('connecting');
      handle = attach(element!, ticket.url, {
        startPosition: ticket.live ? undefined : position,
        onFatal: (e) => {
          if (!alive) return;
          // A refused or dropped request is most often an expired signature: ask for a new one.
          if (renewable(e)) fail(e.httpStatus ? `HTTP ${e.httpStatus}` : e.detail);
          else {
            release();
            clear();
            setDetail(e.detail);
            setPhase('error');
          }
        },
      });
      clear();
      timer = window.setTimeout(() => void open(false, true), renewDelay(ticket, Date.now()));
      if (resume) void element!.play()?.catch(refused(setPhase));
    }

    setInfo(undefined);
    setDetail(undefined);
    element.muted = true;
    setMuted(true);
    const onPlaying = () => {
      failures = 0;
      setDetail(undefined);
      setPhase('playing');
    };
    element.addEventListener('playing', onPlaying);
    void open(true);

    return () => {
      alive = false;
      element.removeEventListener('playing', onPlaying);
      controller.abort();
      clear();
      release();
      element.removeAttribute('src');
      element.load();
    };
  }, [key, attempt, playback, attach]); // eslint-disable-line react-hooks/exhaustive-deps

  const update = useCallback(() => {
    const element = video.current;
    if (!element) return;
    const range = element.seekable;
    setTime({
      position: element.currentTime,
      end: range.length ? range.end(range.length - 1) : 0,
    });
  }, []);

  const live = info?.live ?? request.kind === 'proxy-live';
  const atEdge = live && phase === 'playing' && time.end - time.position <= LIVE_EDGE_SECONDS;
  const failed = phase === 'error' || phase === 'unavailable';

  const toggle = () => {
    const element = video.current;
    if (!element) return;
    if (element.paused) void element.play()?.catch(refused(setPhase));
    else element.pause();
  };
  const toLive = () => {
    const element = video.current;
    if (!element || !time.end) return;
    element.currentTime = Math.max(0, time.end - 4);
    void element.play()?.catch(refused(setPhase));
  };

  return (
    <div className={`player${compact ? ' player-compact' : ''}`} ref={box}>
      <div className="player-screen">
        <video
          ref={video}
          playsInline
          aria-label={title}
          onPause={() => setPhase((p) => (p === 'playing' || p === 'buffering' ? 'paused' : p))}
          onWaiting={() => setPhase((p) => (p === 'playing' ? 'buffering' : p))}
          onTimeUpdate={update}
        />
        {live && (
          <span className={`live-flag${atEdge ? ' live-on' : ''}`}>
            {atEdge ? '● LIVE' : '○ LIVE'}
          </span>
        )}
        {info?.origin === 'fixture' && <span className="source-flag">SINTETIČKI SIGNAL</span>}
        {(phase === 'loading' || phase === 'connecting' || phase === 'reconnecting') && (
          <div className="player-wait" role="status">
            {LABELS[phase]}
          </div>
        )}
        {failed && (
          <div className="player-error" role="alert">
            <p>{phase === 'unavailable' ? 'Proxy video nije dostupan.' : 'Reprodukcija nije uspela.'}</p>
            {!compact && detail && <small>{detail}</small>}
            <button onClick={() => setAttempt((n) => n + 1)}>Pokušaj ponovo</button>
          </div>
        )}
      </div>
      {!live && (
        <input
          type="range"
          aria-label="Pozicija u snimku"
          min={0}
          max={time.end || 1}
          step={0.5}
          value={Math.min(time.position, time.end || 0)}
          onChange={(e) => {
            if (video.current) video.current.currentTime = Number(e.target.value);
          }}
        />
      )}
      <div className="player-bar">
        <button onClick={toggle} disabled={failed}>
          {phase === 'paused' ? '▶ Play' : '❚❚ Pause'}
        </button>
        <button
          onClick={() => {
            if (video.current) video.current.muted = !muted;
            setMuted(!muted);
          }}
        >
          {muted ? 'Unmute' : 'Mute'}
        </button>
        <button onClick={() => void box.current?.requestFullscreen?.()}>Fullscreen</button>
        {live && !compact && <button onClick={toLive}>Na Live</button>}
        {!live && (
          <span className="mono">
            {duration(time.position)} / {duration(time.end)}
          </span>
        )}
        <span className="connection" role="status" data-phase={phase}>
          {LABELS[phase]}
        </span>
      </div>
    </div>
  );
}
