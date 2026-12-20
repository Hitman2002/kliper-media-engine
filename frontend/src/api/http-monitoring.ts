/**
 * Real-mode monitoring. It asks only what the control plane serves (`/telemetry`) and turns the
 * answer into readings. Anything the backend does not offer is reported unavailable, never guessed.
 */
import {
  unavailableChannel,
  unavailableHost,
  unavailableSessions,
  type ChannelMetrics,
  type MonitoringApi,
  type UnavailableReason,
} from './monitoring';
import type { Channel, ControlApi } from './types';

const KNOWN: UnavailableReason[] = ['supervisor_not_connected'];

/** `available:false` carries a reason; any other shape is not trusted. */
export function fromTelemetry(slot: number, payload: unknown): ChannelMetrics {
  if (typeof payload === 'object' && payload !== null && 'available' in payload) {
    const { available, reason } = payload as { available: unknown; reason?: unknown };
    if (available === false) {
      const known = KNOWN.find((r) => r === reason);
      return unavailableChannel(slot, known ?? 'unsupported_payload');
    }
  }
  // Even `available:true` is rejected until its fields are specified in the API contract.
  return unavailableChannel(slot, 'unsupported_payload');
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
