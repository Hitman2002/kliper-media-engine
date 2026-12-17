/** Single-series line with a hover readout and a table view. One series needs no legend. */
import { useState } from 'react';
import type { MetricSeries } from '../api/extras';

const W = 600;
const H = 140;

export function TrendChart({ series }: { series: MetricSeries }) {
  const [hover, setHover] = useState<number>();
  const { points, unit, label } = series;
  const values = points.map((p) => p.value);
  const max = series.max ?? Math.max(1, Math.ceil(Math.max(...values) * 1.2));
  const x = (i: number) => (i / Math.max(1, points.length - 1)) * W;
  const y = (v: number) => H - (v / max) * H;
  const shown = points[hover ?? points.length - 1];
  const time = (iso: string) => new Date(iso).toLocaleTimeString('sr-Latn-RS');

  return (
    <section className="card chart">
      <h2>{label}</h2>
      <p className="hero">
        {shown ? shown.value : '—'} <small>{unit}</small>
      </p>
      <p className="muted">{shown ? time(shown.at) : ''}</p>
      <div className="plot">
        <span className="axis axis-max">
          {max} {unit}
        </span>
        <span className="axis axis-min">0</span>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`${label}, poslednja vrednost ${values.at(-1)} ${unit}`}
          onPointerMove={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            const ratio = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
            setHover(Math.round(ratio * (points.length - 1)));
          }}
          onPointerLeave={() => setHover(undefined)}
        >
          {[0, 0.5, 1].map((f) => (
            <line key={f} className="grid" x1={0} x2={W} y1={H * f} y2={H * f} />
          ))}
          <polyline className="series" points={points.map((p, i) => `${x(i)},${y(p.value)}`).join(' ')} />
          {hover !== undefined && <line className="cursor" x1={x(hover)} x2={x(hover)} y1={0} y2={H} />}
        </svg>
      </div>
      <details>
        <summary>Tabela</summary>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Vreme</th>
                <th>{unit}</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.at}>
                  <td>{time(p.at)}</td>
                  <td>{p.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
