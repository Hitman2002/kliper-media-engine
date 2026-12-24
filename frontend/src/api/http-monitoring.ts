/**
 * Real-mode monitoring. It asks only what the control plane serves (`/telemetry`) and turns the
 * answer into readings. Anything the backend does not offer is reported unavailable, never guessed.
 */
import {
  missing,
  ok,
  unavailableChannel,
  unavailableHost,
  unavailableSessions,
  type ChannelMetrics,
  type MonitoringApi,
  type Reading,
  type UnavailableReason,
} from './monitoring';
import type { Channel, ControlApi, Telemetry, WireReading } from './types';

const KNOWN: UnavailableReason[] = [
  'supervisor_not_connected',
  'no_endpoint',
  'unsupported_payload',
  'request_failed',
  'signal_absent',
  'stale',
  'source_down',
  'identity_mismatch',
  'not_configured',
];

const reasonOf = (reason: unknown): UnavailableReason =>
  KNOWN.find((r) => r === reason) ?? 'unsupported_payload';

/** A wire reading becomes a value only when it is present and passes the field's own check. */
function read<T>(
  reading: WireReading | undefined,
  accept: (value: unknown) => T | undefined,
): Reading<T> {
  if (!reading) return missing('unsupported_payload');
  if (!reading.available) return missing(reasonOf(reading.reason));
  const value = accept(reading.value);
  return value === undefined ? missing('invalid_payload') : ok(value);
}

const finite = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : undefined);

/**
 * The control plane's answer for one channel. `available:false` without a monitoring object carries one
 * reason for every field; with a monitoring object each field is its own value or reason. Nothing is guessed.
 */
export function fromTelemetry(slot: number, payload: unknown): ChannelMetrics {
  if (typeof payload !== 'object' || payload === null || !('available' in payload)) {
    return unavailableChannel(slot, 'unsupported_payload');
  }
  const { available, reason, monitoring } = payload as Telemetry;
  if (!monitoring) {
    return available === false
      ? unavailableChannel(slot, reasonOf(reason))
      : unavailableChannel(slot, 'unsupported_payload');
  }
  return {
    ...unavailableChannel(slot, 'no_endpoint'),
    signal: read(monitoring.signal, (v) => (v === 'present' || v === 'absent' ? v : undefined)),
    input_bitrate_kbps: read(monitoring.input_bitrate_kbps, finite),
    rtt_ms: read(monitoring.rtt_ms, finite),
    loss_percent: read(monitoring.loss_percent, finite),
    retransmissions: read(monitoring.retransmissions, finite),
    uptime_seconds: read(monitoring.uptime_seconds, finite),
    reconnects: read(monitoring.reconnects, finite),
    dvr: read(monitoring.dvr, (v) => (v === 'recording' || v === 'idle' ? v : undefined)),
    proxy: read(monitoring.proxy, (v) =>
      v === 'running' || v === 'starting' || v === 'draining'
        ? 'generating'
        : v === 'completed'
          ? 'ready'
          : undefined,
    ),
  };
}

export class HttpMonitoringApi implements MonitoringApi {
  constructor(
    private readonly api: ControlApi,
    private readonly channels_: () => Channel[] | undefined,
  ) {}

  async channels(signal?: AbortSignal) {
    const list = this.channels_() ?? [];
    const entries = await Promise.all(
      list.map(async (c): Promise<[number, ChannelMetrics]> => {
        try {
          return [c.slot, fromTelemetry(c.slot, await this.api.telemetry(c.id, signal))];
        } catch {
          return [c.slot, unavailableChannel(c.slot, 'request_failed')];
        }
      }),
    );
    return new Map(entries);
  }

  async host() {
    return unavailableHost('no_endpoint');
  }

  async sessions() {
    return unavailableSessions('no_endpoint');
  }
}
