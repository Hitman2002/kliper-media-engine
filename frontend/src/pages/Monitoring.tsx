/** Monitoring sections. In API mode only values derived from real responses are shown. */
import { useCallback } from 'react';
import { useParams } from 'react-router-dom';
import type { MetricKind } from '../api/extras';
import { MONITORING } from '../components/Layout';
import { TrendChart } from '../components/TrendChart';
import { Badge, Facts, PageHead, Unavailable } from '../components/ui';
import { desiredLabel, processIndicator } from '../domain/channelStatus';
import { dateTime, DASH, since, slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';
import { usePoll } from '../state/usePoll';

function Resources({ kind, title }: { kind: MetricKind; title: string }) {
  const { demo, mock } = useEngine();
  const load = useCallback(() => mock.metrics(kind), [mock, kind]);
  const { data } = usePoll(load, 5000);
  if (!demo) {
    return (
      <Unavailable title={title}>
        Control plane još nema API za ovu metriku. Vrednosti se ne prikazuju dok ne postoji izvor.
      </Unavailable>
    );
  }
  return (
    <div className="charts">
      {data?.map((series) => <TrendChart key={series.label} series={series} />)}
    </div>
  );
}

function Srt() {
  const { demo, stats, channels, api } = useEngine();
  const first = channels.data?.[0]?.id;
  const load = useCallback(
    async (signal: AbortSignal) => (first ? api.telemetry(first, signal) : null),
    [api, first],
  );
  const telemetry = usePoll(load, 10_000).data;
  if (!demo) {
    return (
      <Unavailable title="SRT statistika">
        Odgovor telemetrije: <code>available=false</code>
        {telemetry ? `, razlog: ${telemetry.reason}` : ''}.
      </Unavailable>
    );
  }
  return (
    <div className="card table-scroll">
      <table>
        <thead>
          <tr>
            {['Kanal', 'Signal', 'Bitrate kb/s', 'RTT ms', 'Gubitak %', 'Retransmisije'].map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {channels.data?.map((c) => {
            const s = stats?.get(c.slot);
            return (
              <tr key={c.id}>
                <td>
                  {slotLabel(c.slot)} · {c.configuration.name}
                </td>
                <td>{s?.signal === 'present' ? 'Prisutan' : 'Nema'}</td>
                <td>{s?.bitrate_kbps ?? DASH}</td>
                <td>{s?.rtt_ms ?? DASH}</td>
                <td>{s?.loss_percent ?? DASH}</td>
                <td>{s?.retransmissions ?? DASH}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Sessions() {
  const { channels, stats } = useEngine();
  const running = channels.data?.filter((c) => c.status.desired_state === 'running') ?? [];
  return (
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
              <td>{stats ? since(stats.get(c.slot)?.session_started_at ?? null) : 'Nije dostupno'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!running.length && <p>Nema kanala sa željenim stanjem Pokrenut.</p>}
    </div>
  );
}

function Alerts() {
  const { demo, mock, channels } = useEngine();
  const load = useCallback(() => (demo ? mock.alerts() : Promise.resolve([])), [demo, mock]);
  const history = usePoll(load, 10_000).data ?? [];
  const derived = (channels.data ?? []).flatMap((c) => {
    const indicator = processIndicator(c.status, channels.stale);
    return indicator.tone === 'good' || indicator.tone === 'neutral'
      ? []
      : [{ channel: c, indicator }];
  });
  return (
    <>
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
