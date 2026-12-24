/**
 * Proxy Live preview. Original video is never requested here. With no integrated playback
 * endpoint the tile says so; the operator may explicitly open a labelled test pattern instead.
 */
import { useEffect, useState } from 'react';
import type { Channel } from '../api/types';
import { useEngine } from '../state/engine';
import { Player } from './Player';

/** How long a player survives a signal that is not `present`. A flicker of the 4-10 s telemetry poll must not tear
 * the player down and request a new ticket; a signal that stays away for this long does. */
export const SIGNAL_HOLD_MS = 15_000;

/** True while the signal is present, and for `holdMs` after it stops being present. Starts false: nothing is
 * mounted for a signal that has not been seen. */
export function useHeldPresence(present: boolean, holdMs = SIGNAL_HOLD_MS): boolean {
  const [held, setHeld] = useState(present);
  useEffect(() => {
    if (present) {
      setHeld(true);
      return;
    }
    const timer = setTimeout(() => setHeld(false), holdMs);
    return () => clearTimeout(timer);
  }, [present, holdMs]);
  return present || held;
}

export function Preview({ channel, compact = false }: { channel: Channel; compact?: boolean }) {
  const { demo, metrics, playback, fixtures } = useEngine();
  const [test, setTest] = useState(false);
  const title = `Preview: ${channel.configuration.name}`;
  const request = { kind: 'proxy-live', slot: channel.slot } as const;
  const signal = metrics?.get(channel.slot)?.signal;
  const present = useHeldPresence(signal?.ok === true && signal.value === 'present');

  if (test) return <Player request={request} playback={fixtures} title={title} compact={compact} />;
  if (playback.integrated) {
    if (present) {
      return <Player request={request} playback={playback} title={title} compact={compact} />;
    }
    if (demo || signal?.ok) {
      return (
        <div className="no-video">
          <strong>{signal ? 'Nema signala' : 'Učitavanje…'}</strong>
        </div>
      );
    }
    // A reading that is unavailable is not "no signal": say that no preview can be offered, and why.
  }
  return (
    <div className="no-video">
      <strong>Preview nije dostupan</strong>
      <span>Backend još ne izdaje Proxy playback URL.</span>
      <button onClick={() => setTest(true)}>Prikaži test signal (nije kanal)</button>
    </div>
  );
}
