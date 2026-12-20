/**
 * Proxy Live preview. Original video is never requested here. With no integrated playback
 * endpoint the tile says so; the operator may explicitly open a labelled test pattern instead.
 */
import { useState } from 'react';
import type { Channel } from '../api/types';
import { useEngine } from '../state/engine';
import { Player } from './Player';

export function Preview({ channel, compact = false }: { channel: Channel; compact?: boolean }) {
  const { demo, metrics, playback, fixtures } = useEngine();
  const [test, setTest] = useState(false);
  const title = `Preview: ${channel.configuration.name}`;
  const request = { kind: 'proxy-live', slot: channel.slot } as const;
  const signal = metrics?.get(channel.slot)?.signal;

  if (test) return <Player request={request} playback={fixtures} title={title} compact={compact} />;
  if (playback.integrated) {
    if (demo && !(signal?.ok && signal.value === 'present')) {
      return (
        <div className="no-video">
          <strong>{signal ? 'Nema signala' : 'Učitavanje…'}</strong>
        </div>
      );
    }
    return <Player request={request} playback={playback} title={title} compact={compact} />;
  }
  return (
    <div className="no-video">
      <strong>Preview nije dostupan</strong>
      <span>Backend još ne izdaje Proxy playback URL.</span>
      <button onClick={() => setTest(true)}>Prikaži test signal (nije kanal)</button>
    </div>
  );
}
