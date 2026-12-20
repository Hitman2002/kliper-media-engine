import { useState, type FormEvent } from 'react';
import { errorMessage } from '../api/errors';
import { HttpControlApi } from '../api/http';
import { ThemeButton } from '../components/Layout';
import type { Session } from '../state/session';

export function Connect({
  onConnect,
  reason,
}: {
  onConnect: (session: Session) => void;
  reason?: string;
}) {
  const [token, setToken] = useState('');
  const [error, setError] = useState(reason);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await new HttpControlApi(token.trim()).listChannels();
      onConnect({ mode: 'api', token: token.trim() });
    } catch (failure) {
      setError(errorMessage(failure));
      setBusy(false);
    }
  };

  return (
    <main className="connect">
      <form className="card" onSubmit={submit}>
        <p className="brand">
          KLIPER <span>Media Engine</span>
        </p>
        <h1>Administracija</h1>
        <label className="field">
          <span>API token</span>
          <input
            type="password"
            autoComplete="off"
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
          <small>Čuva se samo do zatvaranja kartice.</small>
        </label>
        {error && (
          <p className="notice notice-critical" role="alert">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy || !token.trim()}>
          Poveži se na API
        </button>
        <hr />
        <p className="muted">Bez backend-a: izmišljeni podaci za razvoj i pregled interfejsa.</p>
        <div className="button-row">
          <button type="button" onClick={() => onConnect({ mode: 'demo' })}>
            Otvori demo režim
          </button>
          <ThemeButton />
        </div>
      </form>
    </main>
  );
}
