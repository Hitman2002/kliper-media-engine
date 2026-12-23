// @vitest-environment node
/** The accepted Proxy monitoring contract (PR #22), checked on the consumer side. */
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { missing, reasonText } from '../src/api/monitoring';
import { ProxySnapshotGuard, SNAPSHOT_KEYS, snapshotIssues, staleAfterMs, type ProxySnapshot } from '../src/api/proxy-snapshot';
import { MAX_BITRATE_KBPS, MAX_RTT_MS, bitrateReading, counterReading, lossRangeIssues, percentReading, rttReading } from '../src/api/semantic';

const read = (name: string) => JSON.parse(readFileSync(new URL(`../../proxy/prep/${name}`, import.meta.url), 'utf8')) as Record<string, unknown>;
const fixture = read('monitor.json') as unknown as ProxySnapshot;
const schema = read('monitor.schema.json') as { required: string[]; additionalProperties: boolean; properties: Record<string, { properties?: object }> };
const NOW = fixture.observed_at_us / 1000 + 2_000; // two seconds after the fixture was observed

/** A deep copy with edits applied by path, e.g. edit('queue.pending', 99). */
function edit(path: string, value: unknown, base: object = fixture): unknown {
  const copy = structuredClone(base) as Record<string, unknown>;
  const keys = path.split('.');
  let node = copy;
  for (const k of keys.slice(0, -1)) node = node[k] as Record<string, unknown>;
  if (value === undefined) delete node[keys.at(-1)!];
  else node[keys.at(-1)!] = value;
  return copy;
}

describe('consumer mirrors the committed schema', () => {
  it('requires exactly the keys the schema requires', () => {
    expect([...SNAPSHOT_KEYS].sort()).toEqual([...schema.required].sort());
    expect(schema.additionalProperties).toBe(false);
  });
  it('accepts the committed example', () => {
    expect(snapshotIssues(fixture, NOW)).toEqual([]);
  });
  it('knows the same nested keys as the schema', () => {
    for (const [name, keys] of [
      ['gpu', ['device', 'encode_pct', 'decode_pct', 'vram_mib']],
      ['queue', ['input_chunks', 'pending', 'pending_bytes', 'shared_used_bytes', 'shared_limit_bytes']],
      ['ack', ['confirmed', 'retries', 'last_ack_us']],
    ] as const) {
      expect(Object.keys(schema.properties[name]!.properties!).sort()).toEqual([...keys].sort());
    }
  });
});

describe('structure', () => {
  it.each([null, 'x', [], 5])('rejects %j', (payload) => {
    expect(snapshotIssues(payload, NOW).length).toBeGreaterThan(0);
  });
  it.each(SNAPSHOT_KEYS.map((k) => [k]))('rejects a snapshot without %s', (key) => {
    expect(snapshotIssues(edit(key, undefined), NOW).join()).toContain(key);
  });
  it('rejects an unknown field and a wrong version', () => {
    expect(snapshotIssues({ ...fixture, extra: 1 }, NOW).join()).toContain('nepoznato polje');
    expect(snapshotIssues(edit('contract_version', '1.0'), NOW).length).toBeGreaterThan(0);
  });
});

describe('semantic validation', () => {
  const bad: [string, string, unknown][] = [
    ['negative bitrate', 'ts_kbps', -1],
    ['NaN bitrate', 'ts_kbps', Number.NaN],
    ['absurd bitrate', 'ts_kbps', MAX_BITRATE_KBPS + 1],
    ['negative fps', 'input_fps', -25],
    ['negative cpu', 'cpu_pct', -0.1],
    ['negative reconnects', 'reconnects', -1],
    ['fractional reconnects', 'reconnects', 1.5],
    ['negative dropped', 'dropped', -3],
    ['negative ack counter', 'ack.confirmed', -1],
    ['negative retries', 'ack.retries', -1],
    ['gpu percent above 100', 'gpu.encode_pct', 101],
    ['negative rss', 'rss_bytes', -1],
    ['pending above 8', 'queue.pending', 9],
    ['unknown encoder state', 'encoder_state', 'BROKEN'],
    ['unknown backend', 'backend', 'qsv'],
  ];
  it.each(bad)('rejects %s', (_name, path, value) => {
    expect(snapshotIssues(edit(path, value), NOW).length).toBeGreaterThan(0);
  });

  it('rejects a shared budget that is exceeded', () => {
    const issues = snapshotIssues(edit('queue.shared_used_bytes', 67_108_865), NOW);
    expect(issues.join()).toContain('prekoračen zajednički memorijski budžet');
  });
  it('rejects pending bytes above the shared limit and a zero limit', () => {
    expect(snapshotIssues(edit('queue.shared_limit_bytes', 0), NOW).join()).toContain('limit');
    expect(snapshotIssues({ ...(edit('queue.shared_limit_bytes', 50_000) as object) }, NOW).length).toBeGreaterThan(0);
  });
  it('rejects NVDEC on the CPU backend, but not on NVENC', () => {
    expect(snapshotIssues(edit('nvdec', true), NOW).join()).toContain('nevažeća kombinacija');
    expect(snapshotIssues({ ...fixture, backend: 'nvenc', nvdec: true }, NOW)).toEqual([]);
    expect(snapshotIssues({ ...fixture, backend: 'cpu', nvdec: false }, NOW)).toEqual([]);
  });
  it('rejects reversed, empty, overlapping and out-of-range loss ranges', () => {
    for (const losses of [[[3, 1, 'x']], [[2, 2, 'x']], [[0, 2, 'a'], [1, 3, 'b']], [[0, 99, 'x']], [[1, 2, '']]]) {
      expect(snapshotIssues(edit('losses', losses), NOW).length).toBeGreaterThan(0);
    }
    expect(lossRangeIssues([[1, 2, 'a'], [2, 3, 'b']], 3)).toEqual([]);
  });
  it('rejects more than 128 ranges', () => {
    const many = Array.from({ length: 129 }, (_, i) => [i, i + 1, 'x']);
    expect(snapshotIssues(edit('losses', many), NOW).join()).toContain('128');
  });
  it('checks confirmed + dropped against the last sequence once the end is confirmed', () => {
    const ended = { ...fixture, confirmed_end: true };
    expect(snapshotIssues(ended, NOW).join()).toContain('confirmed_end'); // 2 + 1 != 4
    expect(snapshotIssues({ ...ended, ack: { ...fixture.ack, confirmed: 3 } }, NOW)).toEqual([]);
    expect(snapshotIssues({ ...ended, last_sequence: null, dropped: 0, losses: [], ack: { ...fixture.ack, confirmed: 0 } }, NOW)).toEqual([]);
  });
  it('rejects timestamps from the future and an ACK later than the observation', () => {
    expect(snapshotIssues(fixture, NOW - 60_000).join()).toContain('budućnosti');
    expect(snapshotIssues(edit('ack.last_ack_us', fixture.observed_at_us + 1), NOW).join()).toContain('last_ack_us');
  });
  it('requires window measurements to be null when the window is zero', () => {
    expect(snapshotIssues(edit('window_ms', 0), NOW).join()).toContain('window_ms');
  });
});

describe('guard: stale, out-of-order and unavailable data', () => {
  const at = (patch: object) => ({ ...fixture, ...patch });

  it('accepts a good snapshot as a value and marks nothing else', () => {
    const { reading, issues } = new ProxySnapshotGuard().accept(fixture, NOW);
    expect(reading.ok).toBe(true);
    expect(issues).toEqual([]);
  });
  it('reports a stale snapshot as unavailable, never as a value', () => {
    const late = NOW + staleAfterMs(fixture.window_ms) + 1;
    const { reading } = new ProxySnapshotGuard().accept(fixture, late);
    expect(reading).toEqual(missing('stale'));
    expect(reasonText('stale')).toBe('Podatak je zastareo');
  });
  it('treats an invalid snapshot as unavailable and shows nothing from it', () => {
    const { reading, issues } = new ProxySnapshotGuard().accept(edit('ts_kbps', -5), NOW);
    expect(reading).toEqual(missing('invalid_payload'));
    expect(issues.length).toBeGreaterThan(0);
    expect(JSON.stringify(reading)).not.toContain('-5');
  });
  it('rejects snapshots that go back in time or lose a counter within a generation', () => {
    const guard = new ProxySnapshotGuard();
    expect(guard.accept(at({ observed_at_us: fixture.observed_at_us + 1_000_000 }), NOW + 1_000).reading.ok).toBe(true);
    for (const patch of [
      { observed_at_us: fixture.observed_at_us },
      { dropped: 0 },
      { ack: { ...fixture.ack, confirmed: 0 } },
      { ack: { ...fixture.ack, retries: 0 } },
      { reconnects: 0 },
    ]) {
      const { reading } = guard.accept(at(patch), NOW + 1_000);
      expect(reading).toEqual(missing('out_of_order'));
    }
  });
  it('allows counters to restart in a new generation but not a generation going back', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(at({ proxy_generation: 3 }), NOW);
    const next = at({ proxy_generation: 4, dropped: 0, ack: { confirmed: 0, retries: 0, last_ack_us: null }, observed_at_us: fixture.observed_at_us + 1_000_000 });
    expect(guard.accept(next, NOW + 1_000).reading.ok).toBe(true);
    expect(guard.accept(at({ proxy_generation: 3 }), NOW + 1_000).reading).toEqual(missing('out_of_order'));
  });
  it('keeps recording sessions and channels apart', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(at({ observed_at_us: fixture.observed_at_us + 5_000_000 }), NOW + 5_000);
    expect(guard.accept(at({ recording_session_id: 'other' }), NOW).reading.ok).toBe(true);
    expect(guard.accept(at({ channel_id: 'local-02' }), NOW).reading.ok).toBe(true);
  });
  it('does not let a rejected snapshot become the new baseline', () => {
    const guard = new ProxySnapshotGuard();
    guard.accept(fixture, NOW);
    guard.accept(edit('ts_kbps', -1), NOW);
    expect(guard.accept(at({ observed_at_us: fixture.observed_at_us + 1_000_000 }), NOW + 1_000).reading.ok).toBe(true);
  });
  it('redacts a URL or session parameter that a backend puts into `failure`', () => {
    const leaky = at({ encoder_state: 'FAILED', failure: 'open failed https://h/x.m3u8?session=SECRET123' });
    const { reading } = new ProxySnapshotGuard().accept(leaky, NOW);
    expect(reading.ok && reading.value.failure).not.toMatch(/SECRET123|https?:/);
  });
});

describe('single readings', () => {
  it.each([[-1], [Number.NaN], [Infinity], ['5'], [null], [MAX_BITRATE_KBPS + 1]])('bitrate %j is unavailable', (v) => {
    expect(bitrateReading(v)).toEqual(missing('invalid_payload'));
  });
  it.each([[-3], [Number.NaN], [MAX_RTT_MS + 1], [undefined]])('RTT %j is unavailable', (v) => {
    expect(rttReading(v)).toEqual(missing('invalid_payload'));
  });
  it.each([[-1], [1.5], [2 ** 60], ['3']])('counter %j is unavailable', (v) => {
    expect(counterReading(v)).toEqual(missing('invalid_payload'));
  });
  it('accepts plausible values and zero', () => {
    expect(bitrateReading(0).ok && bitrateReading(5980).ok && rttReading(0).ok && rttReading(42.5).ok).toBe(true);
    expect(counterReading(0).ok && percentReading(100).ok).toBe(true);
    expect(percentReading(100.1).ok).toBe(false);
  });
});
