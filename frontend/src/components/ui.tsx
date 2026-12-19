/** Small shared presentation pieces. Status never relies on color alone. */
import type { ReactNode } from 'react';
import { reasonText, type Reading } from '../api/monitoring';
import type { Indicator, Tone } from '../domain/channelStatus';

const ICONS: Record<Tone, string> = {
  good: '●',
  warning: '▲',
  serious: '◆',
  critical: '✖',
  neutral: '○',
};

export function Badge({ tone, label, detail, icon }: Indicator & { icon?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={detail}>
      <span aria-hidden="true">{icon ?? ICONS[tone]}</span> {label}
    </span>
  );
}

export const MockTag = () => <span className="tag-mock">MOCK</span>;

export function MockNotice({ children }: { children: ReactNode }) {
  return (
    <p className="notice notice-mock" role="note">
      <MockTag /> {children}
    </p>
  );
}

export function Unavailable({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="card unavailable">
      <h2>{title}</h2>
      <p>
        <Badge tone="neutral" label="Nije dostupno" />
      </p>
      <p>{children}</p>
    </div>
  );
}

export function PageHead({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="page-head">
      <h1>{title}</h1>
      <div className="page-actions">{children}</div>
    </header>
  );
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="facts">
      {items.map(([term, value]) => (
        <div key={term}>
          <dt>{term}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A reading, or an explicit "n/d" with the reason as tooltip. A missing value is never replaced. */
export function Metric<T>({
  reading,
  format,
}: {
  reading: Reading<T> | undefined;
  format: (value: T) => ReactNode;
}) {
  if (!reading) return <span className="metric-na">n/d</span>;
  if (!reading.ok) {
    return (
      <span className="metric-na" title={reasonText(reading.reason)} data-unavailable={reading.reason}>
        n/d
      </span>
    );
  }
  return <>{format(reading.value)}</>;
}
