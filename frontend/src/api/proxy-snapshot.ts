/**
 * Consumer side of the accepted Proxy monitoring contract (`proxy/prep/monitor.schema.json`,
 * Contract 2.0, PR #22). The schema is structural only; its description leaves ordering, ranges
 * and the shared memory budget to the consumer, so they are checked here.
 *
 * There is no endpoint that serves these snapshots yet. This module is the validated input
 * stage for the day there is one; until then no screen feeds it real data.
 */
import { lossRangeIssues } from './semantic';
import { missing, ok, type Reading } from './monitoring';
import { redact } from './redact';

export type EncoderState = 'STARTING' | 'RUNNING' | 'DRAINING' | 'COMPLETED' | 'FAILED' | 'UNKNOWN';

export interface ProxySnapshot {
  version: '1.0';
  contract_version: '2.0';
  channel_id: string;
  recording_session_id: string;
  observed_at_us: number;
  window_ms: number;
  original_timeline_id: number;
  proxy_generation: number;
  reconnects: number;
  backend: 'cpu' | 'nvenc';
  nvdec: boolean;
  encoder_state: EncoderState;
  failure: string | null;
  input_fps: number | null;
  output_fps: number | null;
  ts_kbps: number | null;
  cpu_pct: number | null;
  encode_mean_ms: number | null;
  rss_bytes: number | null;
  gpu: { device: string | null; encode_pct: number | null; decode_pct: number | null; vram_mib: number | null };
  queue: {
    input_chunks: number;
    pending: number;
    pending_bytes: number;
    shared_used_bytes: number;
    shared_limit_bytes: number;
  };
  ack: { confirmed: number; retries: number; last_ack_us: number | null };
  last_sequence: number | null;
  confirmed_end: boolean;
  dropped: number;
  losses: [number, number, string][];
}

/** Keys the schema requires, in schema order. A test compares this list with the schema file. */
export const SNAPSHOT_KEYS = [
  'version', 'contract_version', 'channel_id', 'recording_session_id', 'observed_at_us', 'window_ms',
  'original_timeline_id', 'proxy_generation', 'reconnects', 'backend', 'nvdec', 'encoder_state', 'failure',
  'input_fps', 'output_fps', 'ts_kbps', 'cpu_pct', 'encode_mean_ms', 'rss_bytes', 'gpu', 'queue', 'ack',
  'last_sequence', 'confirmed_end', 'dropped', 'losses',
] as const;
const GPU_KEYS = ['device', 'encode_pct', 'decode_pct', 'vram_mib'];
const QUEUE_KEYS = ['input_chunks', 'pending', 'pending_bytes', 'shared_used_bytes', 'shared_limit_bytes'];
const ACK_KEYS = ['confirmed', 'retries', 'last_ack_us'];

const STATES: readonly string[] = ['STARTING', 'RUNNING', 'DRAINING', 'COMPLETED', 'FAILED', 'UNKNOWN'];
/** Limits that make a number physically implausible, far above anything a real encoder reports. */
const LIMITS = {
  fps: 480,
  kbps: 10_000_000,
  cpuPct: 100 * 256, // 100 % is one core
  encodeMs: 60_000,
  bytes: 2 ** 40,
  futureSkewMs: 5_000,
  failureLength: 120,
};

/** A snapshot older than this is stale: three windows, but never under 15 s. */
export const staleAfterMs = (windowMs: number) => Math.max(15_000, 3 * windowMs);

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);

function exactKeys(o: Obj, keys: readonly string[], where: string, issues: string[]) {
  for (const k of keys) if (!(k in o)) issues.push(`${where}.${k}: nedostaje`);
  for (const k of Object.keys(o)) if (!keys.includes(k)) issues.push(`${where}.${k}: nepoznato polje`);
}

function number(
  o: Obj,
  key: string,
  where: string,
  issues: string[],
  { max = Infinity, int = false, nullable = false } = {},
) {
  const v = o[key];
  if (v === null && nullable) return;
  const label = `${where}.${key}`;
  if (typeof v !== 'number' || !Number.isFinite(v)) issues.push(`${label}: nije konačan broj`);
  else if (v < 0) issues.push(`${label}: negativna vrednost`);
  else if (int && !Number.isSafeInteger(v)) issues.push(`${label}: mora biti ceo broj`);
  else if (v > max) issues.push(`${label}: nemoguće velika vrednost`);
}

/** Structure and value checks. Returns every problem found, not just the first. */
export function snapshotIssues(payload: unknown, now: number): string[] {
  if (!isObj(payload)) return ['snapshot: nije objekat'];
  const issues: string[] = [];
  exactKeys(payload, SNAPSHOT_KEYS, 'snapshot', issues);
  const o = payload;
  if (o.version !== '1.0') issues.push('version: očekivano "1.0"');
  if (o.contract_version !== '2.0') issues.push('contract_version: očekivano "2.0"');
  for (const k of ['channel_id', 'recording_session_id'] as const) {
    if (typeof o[k] !== 'string' || o[k].length === 0) issues.push(`${k}: prazan ili nije tekst`);
  }
  for (const k of ['observed_at_us', 'window_ms', 'original_timeline_id', 'proxy_generation', 'reconnects', 'dropped']) {
    number(o, k, 'snapshot', issues, { int: true });
  }
  if (o.backend !== 'cpu' && o.backend !== 'nvenc') issues.push('backend: očekivano cpu ili nvenc');
  if (typeof o.nvdec !== 'boolean') issues.push('nvdec: nije boolean');
  if (typeof o.confirmed_end !== 'boolean') issues.push('confirmed_end: nije boolean');
  if (typeof o.encoder_state !== 'string' || !STATES.includes(o.encoder_state)) issues.push('encoder_state: nepoznato stanje');
  if (o.failure !== null && (typeof o.failure !== 'string' || o.failure.length === 0)) issues.push('failure: mora biti null ili kratak kod');
  const n = { nullable: true };
  number(o, 'input_fps', 'snapshot', issues, { ...n, max: LIMITS.fps });
  number(o, 'output_fps', 'snapshot', issues, { ...n, max: LIMITS.fps });
  number(o, 'ts_kbps', 'snapshot', issues, { ...n, max: LIMITS.kbps });
  number(o, 'cpu_pct', 'snapshot', issues, { ...n, max: LIMITS.cpuPct });
  number(o, 'encode_mean_ms', 'snapshot', issues, { ...n, max: LIMITS.encodeMs });
  number(o, 'rss_bytes', 'snapshot', issues, { ...n, int: true, max: LIMITS.bytes });
  number(o, 'last_sequence', 'snapshot', issues, { ...n, int: true });

  const gpu = o.gpu;
  if (!isObj(gpu)) issues.push('gpu: nije objekat');
  else {
    exactKeys(gpu, GPU_KEYS, 'gpu', issues);
    if (gpu.device !== null && (typeof gpu.device !== 'string' || gpu.device.length === 0)) issues.push('gpu.device: prazan ili nije tekst');
    number(gpu, 'encode_pct', 'gpu', issues, { ...n, max: 100 });
    number(gpu, 'decode_pct', 'gpu', issues, { ...n, max: 100 });
    number(gpu, 'vram_mib', 'gpu', issues, { ...n, int: true, max: LIMITS.bytes });
  }
  const queue = o.queue;
  if (!isObj(queue)) issues.push('queue: nije objekat');
  else {
    exactKeys(queue, QUEUE_KEYS, 'queue', issues);
    number(queue, 'input_chunks', 'queue', issues, { int: true, max: 128 });
    number(queue, 'pending', 'queue', issues, { int: true, max: 8 });
    number(queue, 'pending_bytes', 'queue', issues, { int: true, max: 33_554_432 });
    number(queue, 'shared_used_bytes', 'queue', issues, { int: true });
    number(queue, 'shared_limit_bytes', 'queue', issues, { int: true });
  }
  const ack = o.ack;
  if (!isObj(ack)) issues.push('ack: nije objekat');
  else {
    exactKeys(ack, ACK_KEYS, 'ack', issues);
    number(ack, 'confirmed', 'ack', issues, { int: true });
    number(ack, 'retries', 'ack', issues, { int: true });
    number(ack, 'last_ack_us', 'ack', issues, { ...n, int: true });
  }
  const losses = o.losses;
  if (!Array.isArray(losses)) issues.push('losses: nije niz');
  else if (losses.length > 128) issues.push('losses: više od 128 opsega');
  else if (!losses.every((r) => Array.isArray(r) && r.length === 3 && typeof r[0] === 'number' && typeof r[1] === 'number' && typeof r[2] === 'string')) {
    issues.push('losses: svaki opseg mora biti [početak, kraj, razlog]');
  }
  if (issues.length > 0) return issues; // semantic checks need a well-formed value

  const s = payload as unknown as ProxySnapshot;
  // Semantics the schema leaves to the consumer.
  if (s.backend === 'cpu' && s.nvdec) issues.push('nvdec je uključen uz cpu backend: nevažeća kombinacija');
  if (s.queue.shared_limit_bytes === 0) issues.push('queue.shared_limit_bytes: limit ne može biti 0');
  if (s.queue.shared_used_bytes > s.queue.shared_limit_bytes) {
    issues.push('queue.shared_used_bytes: prekoračen zajednički memorijski budžet');
  }
  if (s.queue.pending_bytes > s.queue.shared_limit_bytes) {
    issues.push('queue.pending_bytes: veće od zajedničkog memorijskog budžeta');
  }
  if (s.window_ms === 0 && [s.input_fps, s.output_fps, s.ts_kbps, s.cpu_pct, s.encode_mean_ms].some((v) => v !== null)) {
    issues.push('window_ms je 0, a merenja po prozoru nisu null');
  }
  issues.push(...lossRangeIssues(s.losses, s.last_sequence));
  if (s.confirmed_end) {
    const expected = s.last_sequence === null ? 0 : s.last_sequence + 1;
    if (s.ack.confirmed + s.dropped !== expected) {
      issues.push('confirmed_end: confirmed + dropped mora biti last_sequence + 1 (ili 0 bez parova)');
    }
  }
  const observedMs = s.observed_at_us / 1000;
  if (observedMs > now + LIMITS.futureSkewMs) issues.push('observed_at_us je u budućnosti');
  if (s.ack.last_ack_us !== null && s.ack.last_ack_us > s.observed_at_us) {
    issues.push('ack.last_ack_us je posle trenutka posmatranja');
  }
  return issues;
}

export interface SnapshotResult {
  reading: Reading<ProxySnapshot>;
  /** Why the reading is unavailable, for diagnostics. Never shown as a value. */
  issues: string[];
}

const unavailable = (reason: 'invalid_payload' | 'stale' | 'out_of_order', issues: string[]): SnapshotResult => ({
  reading: missing(reason),
  issues,
});

/**
 * Checks snapshots one by one and remembers the last accepted one per channel and recording
 * session, so a snapshot that goes back in time or loses a counter is rejected.
 */
export class ProxySnapshotGuard {
  private readonly last = new Map<string, ProxySnapshot>();

  /** `now` is in milliseconds, like `Date.now()`. */
  accept(payload: unknown, now: number): SnapshotResult {
    const issues = snapshotIssues(payload, now);
    if (issues.length > 0) return unavailable('invalid_payload', issues);
    const raw = payload as ProxySnapshot;
    // `failure` is a code, but a backend slip must not put a URL on screen.
    const snapshot: ProxySnapshot = {
      ...raw,
      failure: raw.failure === null ? null : redact(raw.failure).slice(0, LIMITS.failureLength),
    };
    const age = now - snapshot.observed_at_us / 1000;
    if (age > staleAfterMs(snapshot.window_ms)) {
      return unavailable('stale', [`snapshot je star ${Math.round(age / 1000)} s`]);
    }
    const key = `${snapshot.channel_id}|${snapshot.recording_session_id}`;
    const previous = this.last.get(key);
    if (previous) {
      const order = orderIssues(previous, snapshot);
      if (order.length > 0) return unavailable('out_of_order', order);
    }
    this.last.set(key, snapshot);
    return { reading: ok(snapshot), issues: [] };
  }

  forget(channelId: string) {
    for (const key of [...this.last.keys()]) if (key.startsWith(`${channelId}|`)) this.last.delete(key);
  }
}

const stable = (v: unknown): string =>
  JSON.stringify(v, (_k, x: unknown) =>
    x && typeof x === 'object' && !Array.isArray(x)
      ? Object.fromEntries(Object.entries(x).sort(([a], [b]) => a.localeCompare(b)))
      : x,
  );

/**
 * `a` is the last accepted snapshot of this recording session, `b` the new one. Time never goes
 * backwards, not even across a generation change; counters restart only in a new generation.
 */
function orderIssues(a: ProxySnapshot, b: ProxySnapshot): string[] {
  const issues: string[] = [];
  if (b.proxy_generation < a.proxy_generation) issues.push('proxy_generation se vratio unazad (zakasneo snapshot starije generacije)');
  if (b.observed_at_us < a.observed_at_us) issues.push('observed_at_us je stariji od poslednjeg prihvaćenog');
  if (b.reconnects < a.reconnects) issues.push('reconnects se smanjio u istoj sesiji');
  if (b.proxy_generation === a.proxy_generation) {
    if (b.observed_at_us === a.observed_at_us && stable(a) !== stable(b)) {
      issues.push('isti trenutak posmatranja, a sadržaj je drugačiji');
    }
    if (b.ack.confirmed < a.ack.confirmed) issues.push('ack.confirmed se smanjio');
    if (b.ack.retries < a.ack.retries) issues.push('ack.retries se smanjio');
    if (b.dropped < a.dropped) issues.push('dropped se smanjio');
    if (a.confirmed_end && !b.confirmed_end) issues.push('confirmed_end se povukao');
  }
  return issues;
}
