/**
 * Monitoring contract. Every reading is either a value from a source or an explicit
 * "unavailable" with a reason; the UI never substitutes a number for a missing one.
 * Only the control plane's `/telemetry` endpoint exists today (always available=false);
 * everything else is a proposed contract, see docs/admin-frontend-api-contract.md.
 */
export type Reading<T> = { ok: true; value: T } | { ok: false; reason: UnavailableReason };

export type UnavailableReason =
  | 'supervisor_not_connected'
  | 'no_endpoint'
  | 'unsupported_payload'
  | 'request_failed'
  | 'signal_absent'
  | 'invalid_payload'
  | 'stale'
  | 'out_of_order'
  | 'source_down'
  | 'identity_mismatch'
  | 'not_configured';

export const ok = <T>(value: T): Reading<T> => ({ ok: true, value });
export const missing = (reason: UnavailableReason): Reading<never> => ({ ok: false, reason });

export interface VideoInfo {
  width: number;
  height: number;
  fps: number;
  codec: string;
}
export interface AudioTrack {
  index: number;
  codec: string;
  channels: number;
  language: string | null;
}
export interface Alarm {
  code: string;
  severity: 'warning' | 'critical';
  message: string;
  since: string;
}

export interface ChannelMetrics {
  slot: number;
  signal: Reading<'present' | 'absent'>;
  input_bitrate_kbps: Reading<number>;
  output_bitrate_kbps: Reading<number>;
  rtt_ms: Reading<number>;
  loss_percent: Reading<number>;
  retransmissions: Reading<number>;
  video: Reading<VideoInfo>;
  audio_tracks: Reading<AudioTrack[]>;
  uptime_seconds: Reading<number>;
  reconnects: Reading<number>;
  dvr: Reading<'recording' | 'idle'>;
  proxy: Reading<'ready' | 'generating' | 'off'>;
  alarms: Reading<Alarm[]>;
}

export interface Capacity {
  used: number;
  total: number;
}
export interface HostMetrics {
  cpu_percent: Reading<number>;
  ram_bytes: Reading<Capacity>;
  gpu_percent: Reading<number>;
  vram_bytes: Reading<Capacity>;
  disk_bytes: Reading<Capacity>;
}

export interface ActiveSession {
  id: string;
  slot: number;
  started_at: string;
}
export interface ActiveSessions {
  dvr: Reading<ActiveSession[]>;
  proxy: Reading<ActiveSession[]>;
}

export interface MonitoringApi {
  channels(signal?: AbortSignal): Promise<Map<number, ChannelMetrics>>;
  host(signal?: AbortSignal): Promise<HostMetrics>;
  sessions(signal?: AbortSignal): Promise<ActiveSessions>;
}

export function unavailableChannel(slot: number, reason: UnavailableReason): ChannelMetrics {
  const m = missing(reason);
  return {
    slot,
    signal: m,
    input_bitrate_kbps: m,
    output_bitrate_kbps: m,
    rtt_ms: m,
    loss_percent: m,
    retransmissions: m,
    video: m,
    audio_tracks: m,
    uptime_seconds: m,
    reconnects: m,
    dvr: m,
    proxy: m,
    alarms: m,
  };
}

export function unavailableHost(reason: UnavailableReason): HostMetrics {
  const m = missing(reason);
  return { cpu_percent: m, ram_bytes: m, gpu_percent: m, vram_bytes: m, disk_bytes: m };
}

export function unavailableSessions(reason: UnavailableReason): ActiveSessions {
  return { dvr: missing(reason), proxy: missing(reason) };
}

const REASONS: Record<UnavailableReason, string> = {
  supervisor_not_connected: 'Supervisor nije povezan',
  no_endpoint: 'Backend još nema endpoint za ovu metriku',
  unsupported_payload: 'Backend je vratio nepoznat oblik podataka',
  request_failed: 'Zahtev nije uspeo',
  signal_absent: 'Nema ulaznog signala',
  invalid_payload: 'Backend je vratio nevažeću vrednost',
  stale: 'Podatak je zastareo',
  out_of_order: 'Podatak stiže pogrešnim redom',
  source_down: 'Izvor podatka ne radi',
  identity_mismatch: 'Izvor ne pripada ovom kanalu',
  not_configured: 'Izvor nije podešen',
};
export const reasonText = (reason: UnavailableReason) => REASONS[reason];
