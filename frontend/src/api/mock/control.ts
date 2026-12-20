/** In-memory stand-in for the control plane, used only in the clearly marked demo mode. */
import { ApiError, httpError } from '../errors';
import type {
  Channel,
  ChannelCreate,
  Config,
  ConfigWrite,
  ControlApi,
  LifecycleAction,
  OperationView,
  Status,
} from '../types';

const OPERATION_MS = 2500;

const NAMES = [
  'Arena 1', 'Arena 2', 'Studio Centar', 'Studio Sever', 'Teren A',
  'Teren B', 'Press sala', 'Dron kamera', 'Rezerva 1', 'Rezerva 2',
];

export const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

const RUNNING: Partial<Status> = {
  desired_state: 'running',
  observed_state: 'listening',
  process_health: 'healthy',
  source: 'simulation',
  reliable: true,
  age_seconds: 2,
  runtime_generation: 1,
  applied_revision: 1,
};

export function status(overrides: Partial<Status> = {}): Status {
  return {
    desired_state: 'stopped',
    observed_state: 'stopped',
    process_health: 'inactive',
    source: 'simulation',
    reliable: true,
    age_seconds: 2,
    runtime_generation: null,
    applied_revision: null,
    last_confirmed_state: null,
    last_confirmed_health: null,
    confirmed_at: null,
    confirmed_generation: null,
    quarantined: false,
    quarantine_reason: null,
    quarantine_since: null,
    quarantine_generation: null,
    exit_confirmed: false,
    ...overrides,
  };
}

/** Ten channels covering the states an operator must be able to tell apart. */
export function seedChannels(): Channel[] {
  return NAMES.map((name, i) => {
    const slot = i + 1;
    const caller = slot === 3 || slot === 4;
    const config: Config = {
      name,
      enabled: slot <= 8,
      mode: caller ? 'caller' : 'listener',
      bind_host: '127.0.0.1',
      bind_port: 12019 + slot,
      remote_host: caller ? '127.0.0.1' : null,
      remote_port: caller ? 9000 + slot : null,
      stream_id_policy: 'disabled',
      expected_stream_id: null,
      outgoing_stream_id: null,
      latency_ms: 120,
      allowed_cidrs: caller ? [] : ['127.0.0.1/32'],
      allow_public_cidr: false,
    };
    let state = slot <= 6 ? status(RUNNING) : status();
    if (slot === 7) {
      state = status({
        desired_state: 'running',
        observed_state: 'unknown',
        process_health: 'unknown',
        reliable: false,
        age_seconds: 48,
        last_confirmed_state: 'listening',
        last_confirmed_health: 'healthy',
        confirmed_at: new Date(Date.now() - 48_000).toISOString(),
      });
    }
    if (slot === 8) {
      state = status({
        desired_state: 'running',
        observed_state: 'orphaned',
        process_health: 'unknown',
        reliable: false,
        quarantined: true,
        quarantine_reason: 'identity',
        quarantine_since: new Date(Date.now() - 300_000).toISOString(),
      });
    }
    return {
      id: uuid(slot),
      slot,
      configuration: config,
      revision: 1,
      passphrase_configured: slot === 2,
      status: state,
    };
  });
}

interface MockOperation {
  view: OperationView;
  done: number;
}

export class MockControlApi implements ControlApi {
  private channels: Channel[];
  private readonly operations = new Map<string, MockOperation>();
  private readonly keys = new Map<string, string>();

  constructor(
    seed: Channel[] = seedChannels(),
    private readonly now: () => number = Date.now,
  ) {
    this.channels = seed;
  }

  private find(id: string): Channel {
    const channel = this.channels.find((c) => c.id === id);
    if (!channel) throw httpError(404);
    return channel;
  }

  /** Complete queued operations whose simulated duration has passed. */
  private advance(): void {
    for (const op of this.operations.values()) {
      if (op.view.state === 'succeeded' || this.now() < op.done) continue;
      op.view.state = 'succeeded';
      op.view.events = [...op.view.events, 'succeeded'];
      const channel = this.find(op.view.channel);
      channel.status =
        op.view.action === 'start'
          ? status({ ...RUNNING, applied_revision: channel.revision })
          : status({ exit_confirmed: true });
    }
  }

  async listChannels() {
    this.advance();
    return structuredClone(this.channels);
  }

  async getChannel(id: string) {
    this.advance();
    return structuredClone(this.find(id));
  }

  async createChannel({ slot, passphrase, ...config }: ChannelCreate) {
    if (this.channels.some((c) => c.slot === slot)) throw httpError(409);
    const channel: Channel = {
      id: uuid(slot),
      slot,
      configuration: { ...config, bind_port: config.bind_port ?? 12019 + slot },
      revision: 1,
      passphrase_configured: !!passphrase,
      status: status(),
    };
    this.channels = [...this.channels, channel].sort((a, b) => a.slot - b.slot);
    return structuredClone(channel);
  }

  async replaceConfig(id: string, { passphrase, ...config }: ConfigWrite, revision: number) {
    const channel = this.find(id);
    if (channel.revision !== revision) throw httpError(412);
    if (!config.enabled && channel.status.desired_state === 'running') throw httpError(409);
    channel.configuration = config;
    channel.revision += 1;
    if (passphrase !== undefined) channel.passphrase_configured = passphrase !== null;
    return structuredClone(channel);
  }

  async telemetry(id: string) {
    this.find(id);
    return { available: false, reason: 'supervisor_not_connected' } as const;
  }

  async lifecycle(id: string, action: LifecycleAction, key: string, revision: number) {
    this.advance();
    const channel = this.find(id);
    const scoped = `${id}:${action}:${key}`;
    let operationId = this.keys.get(scoped);
    if (!operationId) {
      if (action === 'start') {
        if (revision !== channel.revision) throw httpError(412);
        if (!channel.configuration.enabled || channel.status.desired_state === 'running') {
          throw httpError(409);
        }
      }
      if (channel.status.quarantined) throw httpError(409);
      operationId = crypto.randomUUID();
      this.keys.set(scoped, operationId);
      channel.status = status({
        desired_state: action === 'start' ? 'running' : 'stopped',
        observed_state: 'unknown',
        process_health: 'unknown',
        reliable: false,
      });
      this.operations.set(operationId, {
        done: this.now() + OPERATION_MS,
        view: {
          id: operationId,
          channel: id,
          action,
          state: 'queued',
          generation: 1,
          created_at: new Date(this.now()).toISOString(),
          events: ['queued'],
        },
      });
    }
    return { operation_id: operationId, status_url: `/api/v1/operations/${operationId}` };
  }

  async operation(operationId: string) {
    this.advance();
    const op = this.operations.get(operationId);
    if (!op) throw new ApiError(404, 'Operacija nije pronađena.', 'rejected');
    return structuredClone(op.view);
  }

  async health() {
    return { live: true, ready: true };
  }
}
