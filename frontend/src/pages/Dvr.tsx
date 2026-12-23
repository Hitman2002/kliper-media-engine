/** DVR screen against the isolated mock contract (ExtrasApi). No clipping or export here. */
import { useCallback, useState } from 'react';
import type { DvrSession } from '../api/extras';
import { Player } from '../components/Player';
import { Badge, MockNotice, PageHead } from '../components/ui';
import type { Tone } from '../domain/channelStatus';
import { bytes, dateTime, since, slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';
import { usePoll } from '../state/usePoll';

const ARCHIVE: Record<DvrSession['archive'], [Tone, string]> = {
  none: ['neutral', 'Nije arhivirano'],
  pending: ['warning', 'Na čekanju'],
  archived: ['good', 'Arhivirano'],
  failed: ['critical', 'Neuspelo'],
};

export function Dvr() {
  const { demo, mock, channels, fixtures } = useEngine();
  const load = useCallback(() => mock.sessions(), [mock]);
  const sessions = usePoll(load, 3000);
  const [playing, setPlaying] = useState<DvrSession>();
  const [live, setLive] = useState(false);
  const [slot, setSlot] = useState(1);

  const list = sessions.data ?? [];
  const active = list.filter((s) => s.state === 'recording');
  const names = demo
    ? new Map((channels.data ?? []).map((c) => [c.slot, c.configuration.name]))
    : new Map(Array.from({ length: 10 }, (_, i) => [i + 1, `Demo kanal ${i + 1}`]));

  const start = async () => {
    await mock.startRecording(slot, names.get(slot) ?? slotLabel(slot));
    sessions.refresh();
  };
  const stop = async (id: string) => {
    await mock.stopRecording(id);
    sessions.refresh();
  };

  return (
    <>
      <PageHead title="DVR snimanje" />
      <MockNotice>
        SIMULACIJA. DVR backend još ne postoji: sesije su izmišljene, a Start i Stop ne pokreću
        nikakvo snimanje.
      </MockNotice>
      <section className="card">
        <h2>Aktivna snimanja ({active.length})</h2>
        <div className="button-row">
          <select aria-label="Kanal za snimanje" value={slot} onChange={(e) => setSlot(+e.target.value)}>
            {[...names].map(([n, name]) => (
              <option key={n} value={n}>
                {slotLabel(n)} · {name}
              </option>
            ))}
          </select>
          <button
            className="primary"
            onClick={() => void start()}
            disabled={active.some((s) => s.slot === slot)}
          >
            Start snimanja (mock)
          </button>
        </div>
        <ul className="recordings">
          {active.map((s) => (
            <li key={s.id}>
              <Badge tone="critical" icon="●" label="REC" />
              <span>
                {slotLabel(s.slot)} · {s.channel_name}
              </span>
              <span className="mono">{since(s.started_at)}</span>
              <button onClick={() => void stop(s.id)}>Stop snimanja (mock)</button>
            </li>
          ))}
        </ul>
      </section>
      {playing && (
        <section className="card playback">
          <h2>
            Playback · {slotLabel(playing.slot)} · {playing.channel_name} ·{' '}
            {live ? 'Live' : playing.id}
          </h2>
          <Player
            key={`${playing.id}-${live}`}
            title="DVR playback"
            playback={fixtures}
            request={
              live
                ? { kind: 'proxy-live', slot: playing.slot }
                : { kind: 'proxy-dvr', sessionId: playing.id, slot: playing.slot }
            }
          />
          <div className="button-row">
            <button onClick={() => setLive(!live)}>
              {live ? 'Nazad na snimak' : 'Pređi na Live'}
            </button>
            <button onClick={() => setPlaying(undefined)}>Zatvori</button>
          </div>
        </section>
      )}
      <section className="card table-scroll">
        <h2>DVR sesije</h2>
        <table>
          <thead>
            <tr>
              <th>Sesija</th>
              <th>Kanal</th>
              <th>Početak</th>
              <th>Završetak</th>
              <th>Trajanje</th>
              <th>Veličina</th>
              <th>Arhiva</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {list.map((s) => (
              <tr key={s.id}>
                <td>
                  <code>{s.id}</code>
                </td>
                <td>
                  {slotLabel(s.slot)} · {s.channel_name}
                </td>
                <td>{dateTime(s.started_at)}</td>
                <td>{s.ended_at ? dateTime(s.ended_at) : 'Snima se'}</td>
                <td className="mono">{since(s.started_at, s.ended_at)}</td>
                <td>{bytes(s.size_bytes)}</td>
                <td>
                  <Badge tone={ARCHIVE[s.archive][0]} label={ARCHIVE[s.archive][1]} />
                </td>
                <td>
                  <button
                    onClick={() => {
                      setPlaying(s);
                      setLive(false);
                    }}
                  >
                    Pusti
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
