/** Backend contract of the control plane, mirrored from docs/openapi.json. */

export type Mode = 'caller' | 'listener';
export type StreamIdPolicy = 'disabled' | 'optional' | 'required';
export type DesiredState = 'stopped' | 'running';

export interface Config {
  name: string;
  enabled: boolean;
  mode: Mode;
  bind_host: string;
  bind_port: number | null;
  remote_host: string | null;
  remote_port: number | null;
  stream_id_policy: StreamIdPolicy;
  expected_stream_id: string | null;
  outgoing_stream_id: string | null;
  latency_ms: number;
  allowed_cidrs: string[];
  allow_public_cidr: boolean;
}

/** `passphrase` is write-only: omit to keep, `null` to clear. It is never returned. */
export type ConfigWrite = Config & { passphrase?: string | null };
export type ChannelCreate = ConfigWrite & { slot: number };

export interface Status {
  desired_state: DesiredState;
  observed_state: string;
  process_health: string;
  source: 'simulation' | 'systemd' | 'none';
  reliable: boolean;
  age_seconds: number | null;
  runtime_generation: number | null;
  applied_revision: number | null;
  last_confirmed_state: string | null;
  last_confirmed_health: string | null;
  confirmed_at: string | null;
  confirmed_generation: number | null;
  quarantined: boolean;
  quarantine_reason: string | null;
  quarantine_since: string | null;
  quarantine_generation: number | null;
  exit_confirmed: boolean;
}

export interface Channel {
  id: string;
  slot: number;
  configuration: Config;
  revision: number;
  passphrase_configured: boolean;
  status: Status;
}

/** One reading as the control plane reports it: a value from a named source, or a reason. */
export interface WireReading {
  available: boolean;
  value?: unknown;
  reason?: string;
}

export interface Telemetry {
  available: boolean;
  /** A short code; present when nothing is available. */
  reason?: string;
  /** Present only when the control plane reads real Gateway, DVR and Proxy sources. */
  monitoring?: Record<string, WireReading>;
}

export interface OperationAccepted {
  operation_id: string;
  status_url: string;
}

export interface OperationView {
  id: string;
  channel: string;
  action: string;
  state: string;
  generation: number;
  created_at: string;
  events: string[];
}

export type LifecycleAction = 'start' | 'stop';

export interface Health {
  live: boolean;
  ready: boolean;
}

/** The part of the engine that exists today as a REST API. */
export interface ControlApi {
  listChannels(signal?: AbortSignal): Promise<Channel[]>;
  getChannel(id: string, signal?: AbortSignal): Promise<Channel>;
  createChannel(body: ChannelCreate): Promise<Channel>;
  replaceConfig(id: string, body: ConfigWrite, revision: number): Promise<Channel>;
  telemetry(id: string, signal?: AbortSignal): Promise<Telemetry>;
  lifecycle(
    id: string,
    action: LifecycleAction,
    key: string,
    revision: number,
  ): Promise<OperationAccepted>;
  operation(operationId: string, signal?: AbortSignal): Promise<OperationView>;
  health(signal?: AbortSignal): Promise<Health>;
}
