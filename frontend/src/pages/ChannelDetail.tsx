import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ConfigForm } from '../components/ConfigForm';
import { ExtrasForm } from '../components/ExtrasForm';
import { LifecycleControls } from '../components/LifecycleControls';
import { Preview } from '../components/Preview';
import { Badge, Facts, PageHead } from '../components/ui';
import { desiredLabel, processIndicator, stateLabel } from '../domain/channelStatus';
import { dateTime, DASH, slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';

export function ChannelDetail() {
  const { id } = useParams();
  const { channels } = useEngine();
  const channel = channels.data?.find((c) => c.id === id);
  if (!channel) {
    return <p className="muted">{channels.data ? 'Kanal nije pronađen.' : 'Učitavanje…'}</p>;
  }
  const s = channel.status;
  const value = (v: string | number | null) => v ?? DASH;

  return (
    <>
      <PageHead title={`${slotLabel(channel.slot)} · ${channel.configuration.name}`}>
        <Badge {...processIndicator(s, channels.stale)} />
      </PageHead>
      {s.quarantined && (
        <p className="notice notice-critical" role="alert">
          Kanal je u karantinu (razlog: {value(s.quarantine_reason)}, od{' '}
          {dateTime(s.quarantine_since)}). Panel ne nudi prisilno oslobađanje.
        </p>
      )}
      <div className="detail">
        <section className="card">
          <Preview channel={channel} />
          <LifecycleControls channel={channel} />
        </section>
        <section className="card">
          <h2>Stanje procesa</h2>
          <Facts
            items={[
              ['ID', <code key="id">{channel.id}</code>],
              ['Željeno stanje', desiredLabel(s)],
              ['Opaženo stanje', channels.stale ? 'Nepoznato' : stateLabel(s.observed_state)],
              ['Zdravlje procesa', s.process_health],
              ['Pouzdanost', s.reliable && !channels.stale ? 'Pouzdano' : 'Nepouzdano'],
              ['Izvor opažanja', s.source],
              ['Starost opažanja', s.age_seconds === null ? DASH : `${s.age_seconds.toFixed(0)} s`],
              ['Generacija', value(s.runtime_generation)],
              ['Primenjena revizija', `${value(s.applied_revision)} (konfiguracija ${channel.revision})`],
              ['Poslednje potvrđeno', stateLabel(s.last_confirmed_state)],
              ['Vreme potvrde', dateTime(s.confirmed_at)],
              ['Izlaz procesa potvrđen', s.exit_confirmed ? 'Da' : 'Ne'],
              ['Karantin', s.quarantined ? 'Da' : 'Ne'],
            ]}
          />
        </section>
      </div>
      <ConfigForm key={channel.id} channel={channel} slot={channel.slot} onSaved={() => {}} />
      <ExtrasForm key={`extras-${channel.id}`} slot={channel.slot} />
    </>
  );
}

export function ChannelNew() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { channels } = useEngine();
  const slot = Number(params.get('slot'));
  if (!Number.isInteger(slot) || slot < 1 || slot > 10) {
    return <p>Izaberite slobodan slot na stranici Kanali.</p>;
  }
  if (channels.data?.some((c) => c.slot === slot)) return <p>Slot je već zauzet.</p>;
  return (
    <>
      <PageHead title={`Novi kanal · ${slotLabel(slot)}`} />
      <ConfigForm slot={slot} onSaved={(c) => navigate(`/channels/${c.id}`)} />
    </>
  );
}
