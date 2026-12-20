/** Multiview of the ten channel slots: one, four or all ten. */
import { useSearchParams } from 'react-router-dom';
import { ChannelTile, EmptyTile } from '../components/ChannelTile';
import { PageHead } from '../components/ui';
import { processIndicator } from '../domain/channelStatus';
import { slotLabel } from '../domain/format';
import { useEngine } from '../state/engine';

const SLOTS = Array.from({ length: 10 }, (_, i) => i + 1);
const VIEWS = [1, 4, 10] as const;

export function Dashboard() {
  const { channels, metrics } = useEngine();
  const readings = metrics && [...metrics.values()].map((m) => m.signal);
  const withSignal =
    readings && readings.some((r) => r.ok)
      ? readings.filter((r) => r.ok && r.value === 'present').length
      : undefined;
  const [params, setParams] = useSearchParams();
  const view = VIEWS.find((v) => String(v) === params.get('view')) ?? 10;
  const pages = Math.ceil(10 / view);
  const page = Math.min(pages - 1, Math.max(0, Number(params.get('page') ?? 0) || 0));
  const shown = SLOTS.slice(page * view, page * view + view);
  const show = (next: number, nextPage = 0) =>
    setParams({ view: String(next), page: String(nextPage) }, { replace: true });

  const list = channels.data;
  const count = (test: (tone: string) => boolean) =>
    list?.filter((c) => test(processIndicator(c.status, channels.stale).tone)).length ?? 0;

  return (
    <>
      <PageHead title="Pregled kanala">
        <div className="segmented" role="group" aria-label="Broj kanala u prikazu">
          {VIEWS.map((v) => (
            <button key={v} aria-pressed={view === v} onClick={() => show(v)}>
              {v}
            </button>
          ))}
        </div>
        {pages > 1 && (
          <select
            aria-label="Prikazani kanali"
            value={page}
            onChange={(e) => show(view, Number(e.target.value))}
          >
            {Array.from({ length: pages }, (_, i) => (
              <option key={i} value={i}>
                {view === 1
                  ? slotLabel(i + 1)
                  : `${slotLabel(i * view + 1)} – ${slotLabel(Math.min(10, (i + 1) * view))}`}
              </option>
            ))}
          </select>
        )}
      </PageHead>
      {list && (
        <p className="summary">
          <span>Konfigurisano: {list.length}/10</span>
          <span>U redu: {count((t) => t === 'good')}</span>
          <span>Za proveru: {count((t) => t === 'warning' || t === 'serious')}</span>
          <span>Kritično: {count((t) => t === 'critical')}</span>
          <span>
            Sa signalom:{' '}
            {withSignal ?? 'n/d'}
          </span>
        </p>
      )}
      {!list ? (
        <p className="muted">Učitavanje kanala…</p>
      ) : (
        <div className={`multiview multiview-${view}`}>
          {shown.map((slot) => {
            const channel = list.find((c) => c.slot === slot);
            return channel ? (
              <ChannelTile key={slot} channel={channel} compact={view === 10} />
            ) : (
              <EmptyTile key={slot} slot={slot} />
            );
          })}
        </div>
      )}
    </>
  );
}
