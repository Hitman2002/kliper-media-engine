/**
 * Proxy HLS monitor. The playback lifecycle (URL request, silent renewal, reconnect) lives in
 * `PlaybackSession`; this component shows its state and the transport controls.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { PlaybackApi, PlaybackRequest, PlaybackTicket } from '../api/playback';
import { redact } from '../api/redact';
import { duration } from '../domain/format';
import { attachHls, type AttachHls, type AudioOption } from './hlsEngine';
import { PlaybackSession, RETRY, refusedAutoplay, renewDelay, type Phase } from './playbackSession';

export { RETRY, renewDelay, type Phase };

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

export const requestKey = (r: PlaybackRequest) =>
  r.kind === 'proxy-live' ? `live:${r.slot}` : `dvr:${r.sessionId}`;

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
  const [audio, setAudio] = useState<AudioOption[]>([]);
  const session = useRef<PlaybackSession | undefined>(undefined);

  const key = requestKey(request);
  useEffect(() => {
    const element = video.current;
    if (!element) return;
    setInfo(undefined);
    setAudio([]);
    setDetail(undefined);
    setMuted(true);
    const next = new PlaybackSession(element, request, playback, attach, {
      state: (next, text) => {
        setPhase(next);
        // Text that reaches the screen never carries a URL or session parameter.
        setDetail(text === undefined ? undefined : redact(text));
      },
      info: setInfo,
      audio: setAudio,
    });
    session.current = next;
    next.start();
    return () => {
      next.dispose();
      session.current = undefined;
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
    if (element.paused) void element.play()?.catch(refusedAutoplay(() => setPhase('paused')));
    else element.pause();
  };
  const toLive = () => {
    const element = video.current;
    if (!element || !time.end) return;
    element.currentTime = Math.max(0, time.end - 4);
    void element.play()?.catch(refusedAutoplay(() => setPhase('paused')));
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
        {audio.length > 1 && !compact && (
          <label className="audio-track">
            Audio traka
            <select
              aria-label="Audio traka"
              value={audio.find((o) => o.selected)?.key ?? ''}
              onChange={(e) => session.current?.selectAudio(e.target.value)}
            >
              {audio.map((o) => (
                <option key={o.key} value={o.key}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        )}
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
