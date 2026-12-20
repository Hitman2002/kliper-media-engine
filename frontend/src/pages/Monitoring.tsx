/** Monitoring sections. In API mode only values derived from real responses are shown. */
import { useCallback, type ReactNode } from 'react';
import { useParams } from 'react-router-dom';
import type { MetricKind } from '../api/extras';
import type { Capacity } from '../api/monitoring';
import { MONITORING } from '../components/Layout';
import { TrendChart } from '../components/TrendChart';
import { Badge, Facts, Metric, PageHead, Unavailable } from '../components/ui';
import { desiredLabel, processIndicator } from '../domain/channelStatus';
import { bytes, dateTime, DASH, duration, since, slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';
import { usePoll } from '../state/usePoll';

const pct = (v: number) => `${v.toFixed(0)} %`;
const capacity = (c: Capacity) =>
  `${bytes(c.used)} / ${bytes(c.total)} (${((c.used / c.total) * 100).toFixed(0)} %)`;

function Resources({ kind, title }: { kind: MetricKind; title: string }) {
  const { demo, mock, monitoring } = useEngine();
  const load = useCallback(() => mock.metrics(kind), [mock, kind]);
  const { data } = usePoll(load, 5000);
  const host = usePoll(
    useCallback((signal: AbortSignal) => monitoring.host(signal), [monitoring]),
    5000,
  ).data;
  const items: [string, ReactNode][] =
    kind === 'cpu'
      ? [['CPU opterećenje', <Metric key="c" reading={host?.cpu_percent} format={pct} />]]
      : kind === 'ram'
        ? [['RAM', <Metric key="r" reading={host?.ram_bytes} format={capacity} />]]
        : kind === 'gpu'
          ? [
              ['GPU opterećenje', <Metric key="g" reading={host?.gpu_percent} format={pct} />],
              ['VRAM', <Metric key="v" reading={host?.vram_bytes} format={capacity} />],
            ]
          : kind === 'disk'
            ? [['Disk (snimci)', <Metric key="d" reading={host?.disk_bytes} format={capacity} />]]
            : [];
  const unavailable = items.length === 0 || (host && Object.values(host).every((r) => !r.ok));
  return (
    <>
      {items.length > 0 && (
        <section className="card">
          <Facts items={items} />
          {!demo && unavailable && (
            <p className="muted">
              Control plane još nema API za ove metrike. Vrednosti se ne prikazuju dok ne postoji
              izvor (predlog: GET /api/v1/monitoring/host).
            </p>
          )}
        </section>
      )}
      {demo ? (
        <div className="charts">
          {data?.map((series) => <TrendChart key={series.label} series={series} />)}
        </div>
      ) : (
        items.length === 0 && (
          <Unavailable title={title}>
            Control plane još nema API za ovu metriku. Vrednosti se ne prikazuju dok ne postoji izvor.
          </Unavailable>
        )
      )}
    </>
  );
}

function Srt() {
  const { demo, metrics, channels } = useEngine();
  const header = [
    'Kanal', 'Signal', 'Ulaz kb/s', 'Izlaz kb/s', 'RTT ms', 'Gubitak %', 'Retransmisije',
    'Video', 'Audio', 'Rad', 'Reconnect',
  ];
  return (
    <>
      {!demo && (
        <p className="notice" role="note">
          Telemetrija kanala (<code>GET /api/v1/channels/{'{id}'}/telemetry</code>) trenutno vraća{' '}
          <code>available=false</code>. Polja ispod su zato „n/d“; razlog je u oznaci polja.
        </p>
      )}
      <div className="card table-scroll">
        <table>
          <thead>
            <tr>
              {header.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {channels.data?.map((c) => {
              const m = metrics?.get(c.slot);
              return (
                <tr key={c.id}>
                  <td>
                    {slotLabel(c.slot)} · {c.configuration.name}
                  </td>
                  <td>
                    <Metric reading={m?.signal} format={(v) => (v === 'present' ? 'Prisutan' : 'Nema')} />
                  </td>
                  <td><Metric reading={m?.input_bitrate_kbps} format={String} /></td>
                  <td><Metric reading={m?.output_bitrate_kbps} format={String} /></td>
                  <td><Metric reading={m?.rtt_ms} format={String} /></td>
                  <td><Metric reading={m?.loss_percent} format={String} /></td>
                  <td><Metric reading={m?.retransmissions} format={String} /></td>
                  <td>
                    <Metric reading={m?.video} format={(v) => `${v.width}×${v.height}@${v.fps} ${v.codec}`} />
                  </td>
                  <td>
                    <Metric reading={m?.audio_tracks} format={(t) => t.map((a) => `${a.codec} ${a.channels}ch`).join(', ') || '—'} />
                  </td>
                  <td><Metric reading={m?.uptime_seconds} format={duration} /></td>
                  <td><Metric reading={m?.reconnects} format={String} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Sessions() {
  const { channels, metrics, monitoring } = useEngine();
  const active = usePoll(
    useCallback((signal: AbortSignal) => monitoring.sessions(signal), [monitoring]),
    5000,
  ).data;
  const running = channels.data?.filter((c) => c.status.desired_state === 'running') ?? [];
  const list = (kind: 'dvr' | 'proxy', title: string) => (
    <section className="card">
      <h2>{title}</h2>
      <Metric
        reading={active?.[kind]}
        format={(items) =>
          items.length ? (
            <ul className="recordings">
              {items.map((s) => (
                <li key={s.id}>
                  <code>{s.id}</code>
                  <span>{slotLabel(s.slot)}</span>
                  <span className="mono">{since(s.started_at)}</span>
                </li>
              ))}
            </ul>
          ) : (
            'Nema aktivnih sesija.'
          )
        }
      />
    </section>
  );
  return (
    <>
      <div className="card table-scroll">
        <p className="muted">
          Kanali čije je željeno stanje Pokrenut. To nije dokaz da postoji aktivan ulazni signal.
        </p>
        <table>
          <thead>
            <tr>
              <th>Kanal</th>
              <th>Željeno</th>
              <th>Proces</th>
              <th>Trajanje sesije</th>
            </tr>
          </thead>
          <tbody>
            {running.map((c) => (
              <tr key={c.id}>
                <td>
                  {slotLabel(c.slot)} · {c.configuration.name}
                </td>
                <td>{desiredLabel(c.status)}</td>
                <td>
                  <Badge {...processIndicator(c.status, channels.stale)} />
                </td>
                <td>
                  <Metric reading={metrics?.get(c.slot)?.uptime_seconds} format={duration} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!running.length && <p>Nema kanala sa željenim stanjem Pokrenut.</p>}
      </div>
      {list('dvr', 'Aktivne DVR sesije')}
      {list('proxy', 'Aktivne Proxy sesije')}
    </>
  );
}

function Alerts() {
  const { demo, mock, channels, metrics } = useEngine();
  const load = useCallback(() => (demo ? mock.alerts() : Promise.resolve([])), [demo, mock]);
  const history = usePoll(load, 10_000).data ?? [];
  const derived = (channels.data ?? []).flatMap((c) => {
    const indicator = processIndicator(c.status, channels.stale);
    return indicator.tone === 'good' || indicator.tone === 'neutral'
      ? []
      : [{ channel: c, indicator }];
  });
  const readings = [...(metrics?.values() ?? [])];
  const alarmsKnown = readings.some((m) => m.alarms.ok);
  const alarms = readings.flatMap((m) =>
    m.alarms.ok ? m.alarms.value.map((a) => ({ ...a, slot: m.slot })) : [],
  );
  return (
    <>
      <section className="card table-scroll">
        <h2>Alarmi kanala</h2>
        {!alarmsKnown ? (
          <p className="muted">
            <Badge tone="neutral" label="Nije dostupno" /> Backend još ne izdaje alarme po kanalu.
          </p>
        ) : alarms.length ? (
          <ul className="recordings">
            {alarms.map((a) => (
              <li key={`${a.slot}-${a.code}`}>
                <Badge tone={a.severity} label={a.severity === 'critical' ? 'Kritično' : 'Upozorenje'} />
                <span>{slotLabel(a.slot)}</span>
                <span className="muted">{a.message}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p>Nema aktivnih alarma.</p>
        )}
      </section>
      <section className="card table-scroll">
        <h2>Trenutno stanje kanala</h2>
        {derived.length ? (
          <ul className="recordings">
            {derived.map(({ channel, indicator }) => (
              <li key={channel.id}>
                <Badge {...indicator} />
                <span>
                  {slotLabel(channel.slot)} · {channel.configuration.name}
                </span>
                <span className="muted">{indicator.detail}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p>{channels.data ? 'Nema upozorenja iz statusa kanala.' : 'Učitavanje…'}</p>
        )}
      </section>
      {demo ? (
        <section className="card table-scroll">
          <h2>Istorija</h2>
          <table>
            <thead>
              <tr>
                <th>Vreme</th>
                <th>Nivo</th>
                <th>Kanal</th>
                <th>Poruka</th>
              </tr>
            </thead>
            <tbody>
              {history.map((a) => (
                <tr key={a.id}>
                  <td>{dateTime(a.at)}</td>
                  <td>
                    <Badge
                      tone={a.severity}
                      label={a.severity === 'critical' ? 'Kritično' : 'Upozorenje'}
                    />
                  </td>
                  <td>{a.slot ? slotLabel(a.slot) : DASH}</td>
                  <td>{a.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : (
        <Unavailable title="Istorija grešaka">API za istoriju grešaka ne postoji.</Unavailable>
      )}
    </>
  );
}

function SystemHealth() {
  const { api, channels, demo } = useEngine();
  const load = useCallback((signal: AbortSignal) => api.health(signal), [api]);
  const { data } = usePoll(load, 5000);
  const badge = (ok: boolean | undefined) =>
    ok === undefined ? (
      <Badge tone="neutral" label="Provera…" />
    ) : (
      <Badge tone={ok ? 'good' : 'critical'} label={ok ? 'OK' : 'Nedostupno'} />
    );
  const reliable = channels.data?.filter((c) => c.status.reliable && !channels.stale).length;
  return (
    <section className="card">
      <Facts
        items={[
          ['API proces (/health/live)', badge(data?.live)],
          ['Baza i šema (/health/ready)', badge(data?.ready)],
          ['Kanali sa pouzdanim stanjem', `${reliable ?? '—'} / ${channels.data?.length ?? '—'}`],
          ['Supervisor', 'Nema zaseban health API'],
          ['Media server', 'Nema health API'],
          ['Skladište', 'Nema health API'],
        ]}
      />
      {demo && <p className="muted">U demo režimu i health odgovori su izmišljeni.</p>}
    </section>
  );
}

function Audit() {
  const { demo, mock } = useEngine();
  const load = useCallback(() => mock.audit(), [mock]);
  const { data } = usePoll(load, 10_000);
  if (!demo) {
    return (
      <Unavailable title="Audit log">
        Audit se upisuje u bazu, ali REST API ga još ne izlaže.
      </Unavailable>
    );
  }
  return (
    <div className="card table-scroll">
      <table>
        <thead>
          <tr>
            <th>Vreme</th>
            <th>Akter</th>
            <th>Akcija</th>
            <th>Cilj</th>
          </tr>
        </thead>
        <tbody>
          {data?.map((e) => (
            <tr key={e.at + e.action}>
              <td>{dateTime(e.at)}</td>
              <td>{e.actor}</td>
              <td>{e.action}</td>
              <td>{e.target}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Monitoring() {
  const { section } = useParams();
  const title = MONITORING.find(([path]) => path === section)?.[1];
  if (!title) return <p>Nepoznata stranica.</p>;
  const views: Record<string, React.ReactNode> = {
    srt: <Srt />,
    sessions: <Sessions />,
    alerts: <Alerts />,
    health: <SystemHealth />,
    audit: <Audit />,
  };
  return (
    <>
      <PageHead title={title} />
      {views[section!] ?? <Resources key={section} kind={section as MetricKind} title={title} />}
    </>
  );
}
