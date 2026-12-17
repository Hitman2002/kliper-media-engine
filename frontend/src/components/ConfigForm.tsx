/** Channel configuration backed by the real contract. The stored passphrase is never loaded. */
import { useState, type FormEvent, type ReactNode } from 'react';
import { ApiError, errorMessage } from '../api/errors';
import type { Channel } from '../api/types';
import { toForm, toWrite, validate, type ConfigFormValues } from '../domain/configForm';
import { useEngine } from '../state/engine';

function Field({
  label,
  error,
  hint,
  children,
}: {
  label: string;
  error?: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
      {error && <small className="field-error">{error}</small>}
    </label>
  );
}

export function ConfigForm({
  channel,
  slot,
  onSaved,
}: {
  channel?: Channel;
  slot: number;
  onSaved: (channel: Channel) => void;
}) {
  const { api, adopt } = useEngine();
  // The revision is pinned to the values being edited, so a background poll cannot overwrite them.
  const [base, setBase] = useState(channel);
  const [form, setForm] = useState<ConfigFormValues>(() => toForm(channel?.configuration));
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string }>();
  const errors = touched ? validate(form, !base) : {};
  const outdated = !!base && !!channel && channel.revision > base.revision;
  const caller = form.mode === 'caller';

  const set = <K extends keyof ConfigFormValues>(key: K, value: ConfigFormValues[K]) =>
    setForm((f) => ({ ...f, [key]: value }));
  const text = (key: keyof ConfigFormValues) => ({
    value: form[key] as string,
    onChange: (e: { target: { value: string } }) => set(key, e.target.value),
    'aria-invalid': !!errors[key],
  });

  const reload = async () => {
    if (!base) return;
    try {
      const fresh = await api.getChannel(base.id);
      adopt(fresh);
      setBase(fresh);
      setForm(toForm(fresh.configuration));
      setResult(undefined);
    } catch (error) {
      setResult({ ok: false, text: errorMessage(error) });
    }
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setTouched(true);
    setResult(undefined);
    if (Object.keys(validate(form, !base)).length) return;
    setBusy(true);
    try {
      const body = toWrite(form);
      const saved = base
        ? await api.replaceConfig(base.id, body, base.revision)
        : await api.createChannel({ ...body, slot });
      setBase(saved);
      setForm(toForm(saved.configuration));
      setTouched(false);
      setResult({ ok: true, text: `Sačuvano, revizija ${saved.revision}.` });
      adopt(saved);
      onSaved(saved);
    } catch (error) {
      const unknown = error instanceof ApiError && error.outcome === 'unknown';
      setResult({
        ok: false,
        text: unknown
          ? `Ishod čuvanja nije poznat. Učitajte konfiguraciju pre novog pokušaja. ${errorMessage(error)}`
          : errorMessage(error),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card config-form" onSubmit={save} noValidate>
      <h2>Ulaz (SRT)</h2>
      {outdated && (
        <p className="notice notice-warning" role="alert">
          Na serveru postoji novija revizija ({channel.revision}).{' '}
          <button type="button" onClick={() => void reload()}>
            Učitaj novu reviziju
          </button>
        </p>
      )}
      <div className="form-grid">
        <Field label="Naziv" error={errors.name}>
          <input {...text('name')} maxLength={80} />
        </Field>
        <Field label="Ulazni protokol" hint="Backend trenutno podržava samo SRT.">
          <select value="srt" disabled>
            <option value="srt">SRT</option>
          </select>
        </Field>
        <Field label="SRT režim">
          <select {...text('mode')}>
            <option value="listener">Listener</option>
            <option value="caller">Caller</option>
          </select>
        </Field>
        <Field label="Latency (ms)" error={errors.latency_ms}>
          <input {...text('latency_ms')} inputMode="numeric" />
        </Field>
        <Field label="Lokalna bind adresa" error={errors.bind_host} hint="IPv4">
          <input {...text('bind_host')} />
        </Field>
        <Field
          label="Lokalni port"
          error={errors.bind_port}
          hint={base ? 'Lokalni profil: 12020–12029.' : 'Prazno: podrazumevani port slota.'}
        >
          <input {...text('bind_port')} inputMode="numeric" />
        </Field>
        {caller ? (
          <>
            <Field label="Udaljeni host / IP" error={errors.remote_host}>
              <input {...text('remote_host')} />
            </Field>
            <Field label="Udaljeni port" error={errors.remote_port}>
              <input {...text('remote_port')} inputMode="numeric" />
            </Field>
            <Field label="Stream ID (odlazni)" error={errors.outgoing_stream_id}>
              <input {...text('outgoing_stream_id')} autoComplete="off" />
            </Field>
          </>
        ) : (
          <>
            <Field label="Stream ID politika">
              <select {...text('stream_id_policy')}>
                <option value="disabled">Disabled</option>
                <option value="optional">Optional</option>
                <option value="required">Required</option>
              </select>
            </Field>
            {form.stream_id_policy !== 'disabled' && (
              <Field label="Očekivani Stream ID" error={errors.expected_stream_id}>
                <input {...text('expected_stream_id')} autoComplete="off" />
              </Field>
            )}
            <Field
              label="ACL (dozvoljene IPv4 mreže)"
              error={errors.allowed_cidrs}
              hint="Jedan CIDR po redu. Prazna lista odbija sve izvore."
            >
              <textarea {...text('allowed_cidrs')} rows={3} />
            </Field>
            <div className="field">
              <label className="check">
                <input
                  type="checkbox"
                  checked={form.allow_public_cidr}
                  onChange={(e) => set('allow_public_cidr', e.target.checked)}
                />
                Dozvoli javni pristup (/0)
              </label>
              {errors.allow_public_cidr && (
                <small className="field-error">{errors.allow_public_cidr}</small>
              )}
            </div>
          </>
        )}
        <Field
          label="Passphrase"
          error={errors.passphrase}
          hint={
            base?.passphrase_configured
              ? 'Passphrase je postavljen. Vrednost se ne prikazuje.'
              : 'Passphrase nije postavljen.'
          }
        >
          <select {...text('passphrase_action')}>
            <option value="keep">Bez promene</option>
            <option value="set">Postavi novi</option>
            {base?.passphrase_configured && <option value="clear">Ukloni</option>}
          </select>
          {form.passphrase_action === 'set' && (
            <input
              type="password"
              aria-label="Novi passphrase"
              autoComplete="new-password"
              {...text('passphrase')}
            />
          )}
        </Field>
        <label className="check">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(e) => set('enabled', e.target.checked)}
          />
          Kanal omogućen
        </label>
      </div>
      <div className="button-row">
        <button className="primary" disabled={busy}>
          {base ? 'Sačuvaj konfiguraciju' : 'Kreiraj kanal'}
        </button>
        {base && (
          <button type="button" onClick={() => void reload()} disabled={busy}>
            Odbaci izmene
          </button>
        )}
      </div>
      {result && (
        <p className={`notice notice-${result.ok ? 'good' : 'critical'}`} role="alert">
          {result.text}
        </p>
      )}
    </form>
  );
}
