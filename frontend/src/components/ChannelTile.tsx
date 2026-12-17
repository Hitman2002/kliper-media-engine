import { Link } from 'react-router-dom';
import type { Channel } from '../api/types';
import { desiredLabel, processIndicator, stateLabel } from '../domain/channelStatus';
import { DASH, since, slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';
import { LifecycleControls } from './LifecycleControls';
import { Preview } from './Preview';
import { Badge, Facts } from './ui';

export function ChannelTile({ channel, compact }: { channel: Channel; compact: boolean }) {
  const { stats, channels } = useEngine();
  const data = stats?.get(channel.slot);
  const { configuration: config, status } = channel;
  const na = <span className="na">{stats ? DASH : 'n/d'}</span>;
  const value = (v: number | string | null | undefined, unit = '') =>
    v === null || v === undefined ? na : `${v}${unit}`;

  return (
    <article className="card tile" aria-label={config.name}>
      <header>
        <span className="slot">{slotLabel(channel.slot)}</span>
        <Link to={`/channels/${channel.id}`}>{config.name}</Link>
        <code title={channel.id}>{channel.id.slice(-6)}</code>
      </header>
      <Preview channel={channel} compact={compact} />
      <div className="badges">
        {data ? (
          <Badge
            tone={data.signal === 'present' ? 'good' : 'neutral'}
            label={data.signal === 'present' ? 'Signal' : 'Bez signala'}
          />
        ) : (
          <Badge tone="neutral" label="Signal n/d" />
        )}
        <Badge {...processIndicator(status, channels.stale)} />
      </div>
      <Facts
        items={[
          ['Željeno', desiredLabel(status)],
          ['Opaženo', channels.stale ? 'Nepoznato' : stateLabel(status.observed_state)],
          ['Režim', config.mode === 'caller' ? 'Caller' : 'Listener'],
          ['Bitrate', value(data?.bitrate_kbps, ' kb/s')],
          ['RTT', value(data?.rtt_ms, ' ms')],
          ['Gubitak', value(data?.loss_percent, ' %')],
          ['Retransmisije', value(data?.retransmissions)],
          ['Rezolucija', data?.width ? `${data.width}×${data.height}` : na],
          ['FPS', value(data?.fps)],
          ['Video', value(data?.video_codec)],
          ['Audio', value(data?.audio_codec)],
          ['Sesija', data?.session_started_at ? since(data.session_started_at) : na],
          ['DVR', data ? (data.recording === 'recording' ? '● Snima' : 'Ne snima') : na],
          [
            'Proxy',
            data ? { ready: 'Spreman', generating: 'Generiše se', off: 'Isključen' }[data.proxy] : na,
          ],
        ]}
      />
      <LifecycleControls channel={channel} />
    </article>
  );
}

export function EmptyTile({ slot }: { slot: number }) {
  return (
    <article className="card tile tile-empty">
      <header>
        <span className="slot">{slotLabel(slot)}</span>
        <span>Nije konfigurisan</span>
      </header>
      <Link className="button" to={`/channels/new?slot=${slot}`}>
        Konfiguriši
      </Link>
    </article>
  );
}
