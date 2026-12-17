/** HLS monitor with explicit connection and error states. The first source is the default. */
import { useCallback, useEffect, useRef, useState } from 'react';
import { duration } from '../domain/format';
import { attachHls } from './hlsEngine';
import type { VideoSource } from './sources';

type Connection = 'connecting' | 'playing' | 'paused' | 'buffering' | 'error';

const LABELS: Record<Connection, string> = {
  connecting: 'Povezivanje…',
  playing: 'Reprodukcija',
  paused: 'Pauzirano',
  buffering: 'Baferovanje…',
  error: 'Greška',
};
const LIVE_EDGE_SECONDS = 8;

export function Player({
  sources,
  title,
  compact = false,
}: {
  sources: VideoSource[];
  title: string;
  compact?: boolean;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState(sources[0]?.id);
  const source = sources.find((s) => s.id === selected) ?? sources[0];
  const [connection, setConnection] = useState<Connection>('connecting');
  const [error, setError] = useState<string>();
  const [muted, setMuted] = useState(true);
  const [time, setTime] = useState({ position: 0, end: 0 });
  const [attempt, setAttempt] = useState(0);

  const url = source?.url;
  useEffect(() => {
    const element = video.current;
    if (!element || !url) return;
    setError(undefined);
    setConnection('connecting');
    element.muted = true;
    setMuted(true);
    const detach = attachHls(element, url, (message) => {
      setError(message);
      setConnection('error');
    });
    void element.play()?.catch(() => setConnection('paused'));
    return detach;
  }, [url, attempt]);

  const update = useCallback(() => {
    const element = video.current;
    if (!element) return;
    const range = element.seekable;
    const end = range.length ? range.end(range.length - 1) : 0;
    setTime({ position: element.currentTime, end });
  }, []);

  if (!source) return null;
  const behind = time.end - time.position;
  const atEdge = source.live && connection === 'playing' && behind <= LIVE_EDGE_SECONDS;

  const toggle = () => {
    const element = video.current;
    if (!element) return;
    if (element.paused) void element.play()?.catch(() => setConnection('paused'));
    else element.pause();
  };
  const toLive = () => {
    const element = video.current;
    if (!element || !time.end) return;
    element.currentTime = Math.max(0, time.end - 4);
    void element.play()?.catch(() => setConnection('paused'));
  };

  return (
    <div className={`player${compact ? ' player-compact' : ''}`} ref={box}>
      <div className="player-screen">
        <video
          ref={video}
          playsInline
          aria-label={title}
          onPlaying={() => setConnection('playing')}
          onPause={() => setConnection((c) => (c === 'error' ? c : 'paused'))}
          onWaiting={() => setConnection((c) => (c === 'error' ? c : 'buffering'))}
          onTimeUpdate={update}
        />
        {source.live && (
          <span className={`live-flag${atEdge ? ' live-on' : ''}`}>
            {atEdge ? '● LIVE' : '○ LIVE'}
          </span>
        )}
        <span className="source-flag">SINTETIČKI SIGNAL</span>
        {error && (
          <div className="player-error" role="alert">
            <p>Reprodukcija nije uspela.</p>
            {!compact && <small>{error}</small>}
            <button onClick={() => setAttempt((n) => n + 1)}>Pokušaj ponovo</button>
          </div>
        )}
      </div>
      {!source.live && (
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
        <button onClick={toggle}>{connection === 'paused' ? '▶ Play' : '❚❚ Pause'}</button>
        <button
          onClick={() => {
            if (video.current) video.current.muted = !muted;
            setMuted(!muted);
          }}
        >
          {muted ? 'Unmute' : 'Mute'}
        </button>
        <button onClick={() => void box.current?.requestFullscreen?.()}>Fullscreen</button>
        {source.live && !compact && <button onClick={toLive}>Na Live</button>}
        {!source.live && (
          <span className="mono">
            {duration(time.position)} / {duration(time.end)}
          </span>
        )}
        <span className="connection" role="status">
          {LABELS[connection]}
        </span>
        {!compact && sources.length > 1 && (
          <select
            aria-label="Video izvor"
            value={source.id}
            onChange={(e) => setSelected(e.target.value)}
          >
            {sources.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        )}
      </div>
    </div>
  );
}
