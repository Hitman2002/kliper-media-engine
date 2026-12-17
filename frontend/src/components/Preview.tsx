/** Channel preview. The engine issues no HLS URL yet, so API mode never shows video by default. */
import { useState } from 'react';
import type { Channel } from '../api/types';
import { useEngine } from '../state/engine';
import { Player } from './Player';
import { SYNTHETIC_LIVE } from './sources';

export function Preview({ channel, compact = false }: { channel: Channel; compact?: boolean }) {
  const { demo, stats } = useEngine();
  const [test, setTest] = useState(false);
  const title = `Preview: ${channel.configuration.name}`;
  if (demo && stats?.get(channel.slot)?.signal === 'present') {
    return <Player sources={SYNTHETIC_LIVE} title={title} compact={compact} />;
  }
  if (test) return <Player sources={SYNTHETIC_LIVE} title={title} compact={compact} />;
  return (
    <div className="no-video">
      <strong>{demo ? 'Nema signala' : 'Preview nije dostupan'}</strong>
      {!demo && (
        <>
          <span>Backend još ne izdaje Live HLS URL.</span>
          <button onClick={() => setTest(true)}>Prikaži test signal (nije kanal)</button>
        </>
      )}
    </div>
  );
}
