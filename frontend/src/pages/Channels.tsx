import { Link } from 'react-router-dom';
import { Badge, PageHead } from '../components/ui';
import { desiredLabel, processIndicator } from '../domain/channelStatus';
import { slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';

export function Channels() {
  const { channels } = useEngine();
  return (
    <>
      <PageHead title="Kanali" />
      <div className="card table-scroll">
        <table>
          <thead>
            <tr>
              <th>Slot</th>
              <th>Naziv</th>
              <th>ID</th>
              <th>Režim</th>
              <th>Endpoint</th>
              <th>Željeno</th>
              <th>Proces</th>
              <th>Revizija</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: 10 }, (_, i) => i + 1).map((slot) => {
              const c = channels.data?.find((item) => item.slot === slot);
              if (!c) {
                return (
                  <tr key={slot}>
                    <td>{slotLabel(slot)}</td>
                    <td colSpan={7} className="muted">
                      {channels.data ? 'Nije konfigurisan' : 'Učitavanje…'}
                    </td>
                    <td>{channels.data && <Link to={`/channels/new?slot=${slot}`}>Kreiraj</Link>}</td>
                  </tr>
                );
              }
              const config = c.configuration;
              return (
                <tr key={slot}>
                  <td>{slotLabel(slot)}</td>
                  <td>{config.name}</td>
                  <td>
                    <code>{c.id}</code>
                  </td>
                  <td>{config.mode === 'caller' ? 'Caller' : 'Listener'}</td>
                  <td>
                    <code>
                      {config.mode === 'caller'
                        ? `→ ${config.remote_host}:${config.remote_port}`
                        : `${config.bind_host}:${config.bind_port}`}
                    </code>
                  </td>
                  <td>{desiredLabel(c.status)}</td>
                  <td>
                    <Badge {...processIndicator(c.status, channels.stale)} />
                  </td>
                  <td>{c.revision}</td>
                  <td>
                    <Link to={`/channels/${c.id}`}>Otvori</Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
