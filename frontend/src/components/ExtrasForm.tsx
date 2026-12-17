/** Settings the backend does not store yet. Editable only against the demo mock. */
import { useEffect, useState } from 'react';
import type { ChannelExtrasConfig } from '../api/extras';
import { useEngine } from '../state/engine';
import { MockNotice } from './ui';

export function ExtrasForm({ slot }: { slot: number }) {
  const { demo, mock } = useEngine();
  const [value, setValue] = useState<ChannelExtrasConfig>();
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    void mock.extrasConfig(slot).then(setValue);
  }, [mock, slot]);
  if (!value) return null;
  const change = (next: Partial<ChannelExtrasConfig>) => {
    setValue({ ...value, ...next });
    setSaved(false);
  };

  return (
    <section className="card config-form">
      <h2>Izlazi, preview, proxy, DVR i arhiva</h2>
      <MockNotice>
        {demo
          ? 'Backend ove postavke još ne podržava. Čuvaju se samo u memoriji demo prikaza.'
          : 'Backend ove postavke još ne podržava. Polja su zaključana i ništa se ne šalje.'}
      </MockNotice>
      <fieldset disabled={!demo} className="form-grid">
        <label className="field">
          <span>Opis</span>
          <textarea
            rows={2}
            value={value.description}
            onChange={(e) => change({ description: e.target.value })}
          />
        </label>
        <div className="field">
          <span>Izlazni protokoli</span>
          {(['hls', 'srt'] as const).map((key) => (
            <label className="check" key={key}>
              <input
                type="checkbox"
                checked={value.outputs[key]}
                onChange={(e) => change({ outputs: { ...value.outputs, [key]: e.target.checked } })}
              />
              {key.toUpperCase()}
            </label>
          ))}
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={value.live_preview}
            onChange={(e) => change({ live_preview: e.target.checked })}
          />
          Live preview
        </label>
        <label className="field">
          <span>Proxy profil</span>
          <select
            value={value.proxy_profile}
            onChange={(e) =>
              change({ proxy_profile: e.target.value as ChannelExtrasConfig['proxy_profile'] })
            }
          >
            <option value="off">Isključen</option>
            <option value="360p">360p</option>
            <option value="540p">540p</option>
          </select>
        </label>
        <div className="field">
          <span>DVR</span>
          <label className="check">
            <input
              type="checkbox"
              checked={value.dvr.enabled}
              onChange={(e) => change({ dvr: { ...value.dvr, enabled: e.target.checked } })}
            />
            Snimanje omogućeno
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={value.dvr.archive}
              onChange={(e) => change({ dvr: { ...value.dvr, archive: e.target.checked } })}
            />
            Arhiviranje
          </label>
        </div>
        <label className="field">
          <span>Čuvanje snimaka (dana)</span>
          <input
            type="number"
            min={1}
            value={value.dvr.retention_days}
            onChange={(e) =>
              change({ dvr: { ...value.dvr, retention_days: Number(e.target.value) } })
            }
          />
        </label>
      </fieldset>
      {demo && (
        <div className="button-row">
          <button onClick={() => void mock.saveExtrasConfig(slot, value).then(() => setSaved(true))}>
            Sačuvaj u demo
          </button>
          {saved && <span role="status">Sačuvano u demo memoriji.</span>}
        </div>
      )}
    </section>
  );
}
