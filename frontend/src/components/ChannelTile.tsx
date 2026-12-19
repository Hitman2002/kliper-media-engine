import { Link } from 'react-router-dom';
import type { Channel } from '../api/types';
import { desiredLabel, processIndicator, stateLabel } from '../domain/channelStatus';
import { duration, slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';
import { LifecycleControls } from './LifecycleControls';
import { Preview } from './Preview';
import { Badge, Facts, Metric } from './ui';

const PROXY = { ready: 'Spreman', generating: 'Generiše se', off: 'Isključen' } as const;

export function ChannelTile({ channel, compact }: { channel: Channel; compact: boolean }) {
  const { metrics, channels } = useEngine();
  const m = metrics?.get(channel.slot);
  const { configuration: config, status } = channel;
  const number = (unit: string) => (v: number) => `${v}${unit}`;

  return (
    <article className="card tile" aria-label={config.name}>
      <header>
        <span className="slot">{slotLabel(channel.slot)}</span>
        <Link to={`/channels/${channel.id}`}>{config.name}</Link>
        <code title={channel.id}>{channel.id.slice(-6)}</code>
      </header>
      <Preview channel={channel} compact={compact} />
      <div className="badges">
        {m?.signal.ok ? (
          <Badge
            tone={m.signal.value === 'present' ? 'good' : 'neutral'}
            label={m.signal.value === 'present' ? 'Signal' : 'Bez signala'}
          />
        ) : (
          <Badge tone="neutral" label="Signal n/d" detail="Backend ne izdaje stanje signala." />
        )}
        <Badge {...processIndicator(status, channels.stale)} />
        {m?.alarms.ok &&
          m.alarms.value.map((a) => (
            <Badge key={a.code} tone={a.severity} label={a.message} />
          ))}
      </div>
      <Facts
        items={[
          ['Željeno', desiredLabel(status)],
          ['Opaženo', channels.stale ? 'Nepoznato' : stateLabel(status.observed_state)],
          ['Režim', config.mode === 'caller' ? 'Caller' : 'Listener'],
          ['Ulaz', <Metric key="in" reading={m?.input_bitrate_kbps} format={number(' kb/s')} />],
          ['Izlaz (Proxy)', <Metric key="out" reading={m?.output_bitrate_kbps} format={number(' kb/s')} />],
          ['RTT', <Metric key="rtt" reading={m?.rtt_ms} format={number(' ms')} />],
          ['Gubitak', <Metric key="loss" reading={m?.loss_percent} format={number(' %')} />],
          ['Retransmisije', <Metric key="re" reading={m?.retransmissions} format={String} />],
          [
            'Video',
            <Metric
              key="video"
              reading={m?.video}
              format={(v) => `${v.width}×${v.height} · ${v.fps} fps · ${v.codec}`}
            />,
          ],
          [
            'Audio',
            <Metric
              key="audio"
              reading={m?.audio_tracks}
              format={(t) => (t.length ? t.map((a) => `${a.codec} ${a.channels}ch`).join(', ') : 'Nema traka')}
            />,
          ],
          ['Rad kanala', <Metric key="up" reading={m?.uptime_seconds} format={duration} />],
          ['Reconnect', <Metric key="rc" reading={m?.reconnects} format={String} />],
          [
            'DVR',
            <Metric key="dvr" reading={m?.dvr} format={(v) => (v === 'recording' ? '● Snima' : 'Ne snima')} />,
          ],
          ['Proxy', <Metric key="proxy" reading={m?.proxy} format={(v) => PROXY[v]} />],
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
