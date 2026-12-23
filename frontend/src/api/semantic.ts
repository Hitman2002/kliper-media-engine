/**
 * Semantic checks for single readings. A value that is the right JSON type but impossible
 * (negative bitrate, RTT of an hour, a counter of 1.5) is reported unavailable, never displayed.
 */
import { missing, ok, type Reading } from './monitoring';

/** 10 Gbit/s in kbit/s: far above anything one SRT channel carries. */
export const MAX_BITRATE_KBPS = 10_000_000;
/** One minute: an SRT round trip longer than this is a measurement fault. */
export const MAX_RTT_MS = 60_000;

const finite = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

export const bitrateReading = (v: unknown): Reading<number> =>
  finite(v) && v >= 0 && v <= MAX_BITRATE_KBPS ? ok(v) : missing('invalid_payload');

export const rttReading = (v: unknown): Reading<number> =>
  finite(v) && v >= 0 && v <= MAX_RTT_MS ? ok(v) : missing('invalid_payload');

/** Packet and reconnect counters: whole, non-negative, exactly representable. */
export const counterReading = (v: unknown): Reading<number> =>
  Number.isSafeInteger(v) && (v as number) >= 0 ? ok(v as number) : missing('invalid_payload');

export const percentReading = (v: unknown): Reading<number> =>
  finite(v) && v >= 0 && v <= 100 ? ok(v) : missing('invalid_payload');

/** A loss range is half-open `[start, end)` over sequence numbers. */
export function lossRangeIssues(
  ranges: readonly (readonly [number, number, string])[],
  lastSequence: number | null,
): string[] {
  const issues: string[] = [];
  let previousEnd = 0;
  ranges.forEach(([start, end, reason], i) => {
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || end < 0) {
      issues.push(`losses[${i}]: granice moraju biti nenegativni celi brojevi`);
    } else if (end <= start) {
      issues.push(`losses[${i}]: obrnut ili prazan opseg [${start}, ${end})`);
    } else {
      if (start < previousEnd) issues.push(`losses[${i}]: opsezi se preklapaju ili nisu uzlazni`);
      if (lastSequence === null || end > lastSequence + 1) {
        issues.push(`losses[${i}]: opseg prelazi poslednju poznatu sekvencu`);
      }
      previousEnd = end;
    }
    if (typeof reason !== 'string' || reason.length === 0) issues.push(`losses[${i}]: nedostaje razlog`);
  });
  return issues;
}
