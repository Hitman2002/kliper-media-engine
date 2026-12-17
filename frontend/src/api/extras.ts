/**
 * Contracts for functions the engine does not implement yet. Only the mock provider satisfies
 * them today; a screen showing this data must carry the MOCK marking.
 */
export interface StreamStats {
  signal: 'present' | 'absent';
  bitrate_kbps: number | null;
  rtt_ms: number | null;
  loss_percent: number | null;
  retransmissions: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  session_started_at: string | null;
  recording: 'recording' | 'idle';
  proxy: 'ready' | 'generating' | 'off';
}

export interface DvrSession {
  id: string;
  slot: number;
  channel_name: string;
  state: 'recording' | 'completed';
  started_at: string;
  ended_at: string | null;
  size_bytes: number;
  archive: 'none' | 'pending' | 'archived' | 'failed';
}

export interface ChannelExtrasConfig {
  description: string;
  outputs: { hls: boolean; srt: boolean };
  live_preview: boolean;
  proxy_profile: 'off' | '360p' | '540p';
  dvr: { enabled: boolean; retention_days: number; archive: boolean };
}

export type MetricKind = 'cpu' | 'ram' | 'gpu' | 'disk' | 'network';

export interface MetricSeries {
  label: string;
  unit: string;
  /** Upper bound of the scale, or null to scale to the data. */
  max: number | null;
  points: { at: string; value: number }[];
}

export interface AlertItem {
  id: string;
  severity: 'warning' | 'critical';
  at: string;
  slot: number | null;
  message: string;
}

export interface AuditEntry {
  at: string;
  actor: string;
  action: string;
  target: string;
}

export interface ExtrasApi {
  streamStats(): Promise<Map<number, StreamStats>>;
  sessions(): Promise<DvrSession[]>;
  startRecording(slot: number, name: string): Promise<void>;
  stopRecording(sessionId: string): Promise<void>;
  extrasConfig(slot: number): Promise<ChannelExtrasConfig>;
  saveExtrasConfig(slot: number, value: ChannelExtrasConfig): Promise<void>;
  metrics(kind: MetricKind): Promise<MetricSeries[]>;
  alerts(): Promise<AlertItem[]>;
  audit(): Promise<AuditEntry[]>;
}
