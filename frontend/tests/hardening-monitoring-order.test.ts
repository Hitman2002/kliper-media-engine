// @vitest-environment node
/** M-1: ordering of Proxy snapshots across generations of one recording session. */
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { missing } from '../src/api/monitoring';
import { ProxySnapshotGuard, type ProxySnapshot } from '../src/api/proxy-snapshot';

const base = JSON.parse(readFileSync(new URL('../../proxy/prep/monitor.json', import.meta.url), 'utf8')) as ProxySnapshot;
const T0 = base.observed_at_us;
const snap = (patch: Partial<ProxySnapshot>): ProxySnapshot => ({ ...structuredClone(base), ...patch });
const NOW = T0 / 1000 + 20_000; // everything below is observed within the stale limit
const at = (seconds: number) => T0 + seconds * 1_000_000;
const gen = (g: number, seconds: number, patch: Partial<ProxySnapshot> = {}) =>
  snap({ proxy_generation: g, observed_at_us: at(seconds), ...patch });

describe('generation transitions keep time order', () => {
  it('rejects generation 3 observed before the last accepted generation 2 snapshot', () => {
    const guard = new ProxySnapshotGuard();
    expect(guard.accept(gen(2, 10), NOW).reading.ok).toBe(true);
    expect(guard.accept(gen(3, 5, { dropped: 0, ack: { confirmed: 0, retries: 0, last_ack_us: null } }), NOW).reading).toEqual(
      missing('out_of_order'),
    );
  });

  it('rejects a late snapshot of the previous generation', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(gen(2, 10), NOW);
    guard.accept(gen(3, 12, { dropped: 0, ack: { confirmed: 0, retries: 0, last_ack_us: null } }), NOW);
    expect(guard.accept(gen(2, 11), NOW).reading).toEqual(missing('out_of_order'));
  });

  it('accepts generation 2 to 3 with a later time and fresh counters', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(gen(2, 10), NOW);
    expect(guard.accept(gen(3, 11, { dropped: 0, ack: { confirmed: 0, retries: 0, last_ack_us: null } }), NOW).reading.ok).toBe(true);
  });

  it('does not let a rejected snapshot move the baseline', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(gen(2, 10), NOW);
    guard.accept(gen(3, 5), NOW); // rejected
    expect(guard.accept(gen(2, 10.5), NOW).reading.ok).toBe(true);
  });
});

describe('duplicates', () => {
  it('treats an identical redelivery as harmless', () => {
    const guard = new ProxySnapshotGuard();
    const first = gen(2, 10);
    expect(guard.accept(first, NOW).reading.ok).toBe(true);
    expect(guard.accept(structuredClone(first), NOW).reading.ok).toBe(true);
  });
  it('rejects a different snapshot claiming the same instant', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(gen(2, 10), NOW);
    expect(guard.accept(gen(2, 10, { dropped: 5 }), NOW).reading).toEqual(missing('out_of_order'));
  });
  it('treats a duplicate of an older generation as late', () => {
    const guard = new ProxySnapshotGuard();
    const old = gen(2, 10);
    guard.accept(old, NOW);
    guard.accept(gen(3, 12, { dropped: 0, ack: { confirmed: 0, retries: 0, last_ack_us: null } }), NOW);
    expect(guard.accept(structuredClone(old), NOW).reading).toEqual(missing('out_of_order'));
  });
});

describe('sessions', () => {
  it('a legitimate new recording session starts its own order', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(gen(5, 15), NOW);
    const next = snap({ recording_session_id: 'fixture-B', proxy_generation: 0, observed_at_us: at(16), reconnects: 0, dropped: 0, ack: { confirmed: 0, retries: 0, last_ack_us: null } });
    expect(guard.accept(next, NOW).reading.ok).toBe(true);
    // and the old session still cannot go backwards
    expect(guard.accept(gen(5, 14), NOW).reading).toEqual(missing('out_of_order'));
  });
});
