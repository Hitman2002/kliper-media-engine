export const DASH = '—';

export const slotLabel = (slot: number) => `CH ${String(slot).padStart(2, '0')}`;

export function duration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const part = (n: number) => String(n).padStart(2, '0');
  return `${part(Math.floor(s / 3600))}:${part(Math.floor(s / 60) % 60)}:${part(s % 60)}`;
}

export function since(iso: string | null, end: string | null = null): string {
  if (!iso) return DASH;
  return duration(((end ? Date.parse(end) : Date.now()) - Date.parse(iso)) / 1000);
}

export const dateTime = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('sr-Latn-RS') : DASH;

export function bytes(value: number): string {
  if (value >= 1e9) return `${(value / 1e9).toFixed(2)} GB`;
  return `${(value / 1e6).toFixed(1)} MB`;
}
