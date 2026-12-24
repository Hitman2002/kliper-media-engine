/**
 * Runtime validation at the boundary between an untrusted HTTP response and the application
 * model. TypeScript types say what the contract promises, not what arrived. In API mode an
 * identifier must be a UUID (the contract: `channel.id`, `operation_id`); demo and fixture
 * identifiers such as `op-123` are not accepted here. A response that does not match is rejected
 * as a whole with a controlled error, never partially used.
 */
import { ApiError } from './errors';
import type { Channel, Config, OperationAccepted, OperationView, Status, Telemetry, WireReading } from './types';

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isUuid = (value: unknown): value is string => typeof value === 'string' && UUID.test(value);

/** Terminal states of an operation and the others migration 003 defines. */
export const OPERATION_STATES = ['queued', 'claimed', 'running', 'failed', 'succeeded', 'superseded'] as const;

export class Invalid extends Error {}
const fail = (): never => {
  throw new Invalid();
};

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const object = (v: unknown) => (isObject(v) ? v : fail());
const bool = (v: unknown) => (typeof v === 'boolean' ? v : fail());
const int = (v: unknown, min: number, max: number) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= min && v <= max ? v : fail();
const nullable = <T,>(v: unknown, read: (x: unknown) => T): T | null => (v === null ? null : read(v));
const oneOf = <T extends string>(v: unknown, list: readonly T[]): T =>
  typeof v === 'string' && (list as readonly string[]).includes(v) ? (v as T) : fail();
/** Text with no control characters, within a length bound, optionally restricted to a pattern. */
const text = (v: unknown, max: number, pattern?: RegExp) => {
  // eslint-disable-next-line no-control-regex
  if (typeof v !== 'string' || v.length === 0 || v.length > max || /[\u0000-\u001f\u007f]/.test(v)) return fail();
  return pattern && !pattern.test(v) ? fail() : v;
};
const TOKEN = /^[A-Za-z0-9_.:-]+$/;
const IPV4 = /^(?:\d{1,3}\.){3}\d{1,3}$/;
const HOST = /^[A-Za-z0-9._:-]+$/;
const CIDR = /^[0-9A-Fa-f:.]{2,45}\/\d{1,3}$/;
const TIME = /^\d{4}-\d{2}-\d{2}T[0-9:.+\-Z]{6,32}$/;

function config(raw: unknown): Config {
  const c = object(raw);
  return {
    name: text(c.name, 80),
    enabled: bool(c.enabled),
    mode: oneOf(c.mode, ['caller', 'listener'] as const),
    bind_host: text(c.bind_host, 15, IPV4),
    bind_port: nullable(c.bind_port, (v) => int(v, 1024, 65535)),
    remote_host: nullable(c.remote_host, (v) => text(v, 253, HOST)),
    remote_port: nullable(c.remote_port, (v) => int(v, 1, 65535)),
    stream_id_policy: oneOf(c.stream_id_policy, ['disabled', 'optional', 'required'] as const),
    expected_stream_id: nullable(c.expected_stream_id, (v) => text(v, 512)),
    outgoing_stream_id: nullable(c.outgoing_stream_id, (v) => text(v, 512)),
    latency_ms: int(c.latency_ms, 20, 8000),
    allowed_cidrs: Array.isArray(c.allowed_cidrs) && c.allowed_cidrs.length <= 32
      ? c.allowed_cidrs.map((x: unknown) => text(x, 49, CIDR))
      : fail(),
    allow_public_cidr: bool(c.allow_public_cidr),
  };
}

function status(raw: unknown): Status {
  const s = object(raw);
  const count = (v: unknown) => nullable(v, (x) => int(x, 0, Number.MAX_SAFE_INTEGER));
  return {
    desired_state: oneOf(s.desired_state, ['stopped', 'running'] as const),
    observed_state: text(s.observed_state, 64, TOKEN),
    process_health: text(s.process_health, 64, TOKEN),
    source: oneOf(s.source, ['simulation', 'systemd', 'none'] as const),
    reliable: bool(s.reliable),
    age_seconds: nullable(s.age_seconds, (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : fail())),
    runtime_generation: count(s.runtime_generation),
    applied_revision: count(s.applied_revision),
    last_confirmed_state: nullable(s.last_confirmed_state, (v) => text(v, 64, TOKEN)),
    last_confirmed_health: nullable(s.last_confirmed_health, (v) => text(v, 64, TOKEN)),
    confirmed_at: nullable(s.confirmed_at, (v) => text(v, 40, TIME)),
    confirmed_generation: count(s.confirmed_generation),
    quarantined: bool(s.quarantined),
    // A reason is a short code (`identity`), shown to the operator; free-form text is refused.
    quarantine_reason: nullable(s.quarantine_reason, (v) => text(v, 64, TOKEN)),
    quarantine_since: nullable(s.quarantine_since, (v) => text(v, 40, TIME)),
    quarantine_generation: count(s.quarantine_generation),
    exit_confirmed: bool(s.exit_confirmed),
  };
}

export function channel(raw: unknown): Channel {
  const c = object(raw);
  if (!isUuid(c.id)) fail();
  return {
    id: c.id as string,
    slot: int(c.slot, 1, 10),
    configuration: config(c.configuration),
    revision: int(c.revision, 0, Number.MAX_SAFE_INTEGER),
    passphrase_configured: bool(c.passphrase_configured),
    status: status(c.status),
  };
}

export function channels(raw: unknown): Channel[] {
  if (!Array.isArray(raw) || raw.length > 100) return fail();
  const list = raw.map(channel);
  // One slot, one channel: a repeated id or slot means the answer cannot be trusted.
  if (new Set(list.map((c) => c.id)).size !== list.length || new Set(list.map((c) => c.slot)).size !== list.length) fail();
  return list;
}

export function accepted(raw: unknown): OperationAccepted {
  const a = object(raw);
  if (!isUuid(a.operation_id)) fail();
  // The status address is rebuilt from the id; the server's own string is not kept.
  return { operation_id: a.operation_id as string, status_url: `/api/v1/operations/${a.operation_id as string}` };
}

export function operation(raw: unknown): OperationView {
  const o = object(raw);
  if (!isUuid(o.id) || !isUuid(o.channel)) fail();
  const events = Array.isArray(o.events) ? o.events.slice(0, 20) : fail();
  return {
    id: o.id as string,
    channel: o.channel as string,
    action: oneOf(o.action, ['start', 'stop'] as const),
    state: oneOf(o.state, OPERATION_STATES),
    generation: int(o.generation, 0, Number.MAX_SAFE_INTEGER),
    created_at: text(o.created_at, 40, TIME),
    events: events.map((e) => text(e, 64, TOKEN)),
  };
}

const READING_KEYS = [
  'gateway_state',
  'signal',
  'input_bitrate_kbps',
  'rtt_ms',
  'loss_percent',
  'retransmissions',
  'uptime_seconds',
  'reconnects',
  'dvr',
  'proxy',
  'video',
  'audio_tracks',
] as const;

/**
 * Telemetry is either the legacy "supervisor not connected" answer or a real monitoring object.
 * A reading is a value or a reason, never both and never neither; anything else is refused whole.
 */
export function telemetry(raw: unknown): Telemetry {
  const t = object(raw);
  if (typeof t.available !== 'boolean') fail();
  const reason = t.reason === undefined ? undefined : text(t.reason, 64, TOKEN);
  if (t.monitoring === undefined) {
    if (t.available !== false || reason !== 'supervisor_not_connected') fail();
    return { available: false, reason };
  }
  if (t.available === (reason !== undefined)) fail();
  const m = object(t.monitoring);
  const monitoring: Record<string, WireReading> = {};
  for (const key of READING_KEYS) {
    const r = object(m[key]);
    if (typeof r.available !== 'boolean') fail();
    if (r.available) {
      if (r.value === undefined || r.value === null || r.reason !== undefined) fail();
      monitoring[key] = { available: true, value: r.value };
    } else {
      monitoring[key] = { available: false, reason: text(r.reason, 64, TOKEN) };
    }
  }
  return { available: bool(t.available), reason, monitoring };
}

/** Runs a parser on a response; any mismatch becomes one controlled error. */
export function parse<T>(read: (raw: unknown) => T, raw: unknown, status: number): T {
  try {
    return read(raw);
  } catch (error) {
    if (error instanceof Invalid) throw new ApiError(status, 'Odgovor servisa nije prepoznat.', 'unknown');
    throw error;
  }
}
