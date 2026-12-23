/**
 * Tracking of asynchronous Start/Stop. HTTP 202 only means "queued"; an unanswered request has an
 * unknown outcome and is never resent without an explicit operator action.
 */
import { ApiError, errorMessage, isControlled } from '../api/errors';
import { isUuid } from '../api/validate';
import type { ControlApi, LifecycleAction } from '../api/types';

export type Phase = 'submitting' | 'accepted' | 'finished' | 'rejected' | 'unknown';

export interface Tracked {
  action: LifecycleAction;
  /** Idempotency-Key. A manual resend reuses it together with the same revision. */
  key: string;
  revision: number;
  phase: Phase;
  operationId?: string;
  operationState?: string;
  message?: string;
}

const TERMINAL = new Set(['succeeded', 'failed', 'superseded']);
/** States of `lifecycle.operations` (migration 003). Anything else is not trusted. */
const STATES = new Set(['queued', 'claimed', 'running', 'failed', 'succeeded', 'superseded']);
const PHASES = new Set<Phase>(['submitting', 'accepted', 'finished', 'rejected', 'unknown']);

/** A server-supplied operation state, or `unknown_state` (not terminal, so polling goes on). */
export const safeState = (value: unknown): string =>
  typeof value === 'string' && STATES.has(value) ? value : 'unknown_state';
/**
 * Where identifiers come from. `api`: a real control plane, every id is a UUID and nothing else
 * is accepted (not even `op-123`). `demo`: invented data, whose synthetic ids are accepted only
 * here and are never stored.
 */
export type IdPolicy = 'api' | 'demo';
const DEMO_ID = /^(?:op|ch|chan|c)(?:-[A-Za-z0-9]{1,24})?$/;
const validId = (value: unknown, policy: IdPolicy): value is string =>
  isUuid(value) || (policy === 'demo' && typeof value === 'string' && DEMO_ID.test(value));
export const safeOperationId = (value: unknown, policy: IdPolicy = 'api'): string | undefined =>
  validId(value, policy) ? value : undefined;
const safeChannelKey = (value: unknown, policy: IdPolicy): value is string => validId(value, policy);

/**
 * Rebuilds a tracked operation from untrusted data (storage written by an older build, or
 * anything else) using only known fields. Returns nothing for an entry that is not usable.
 */
export function sanitizeTracked(raw: unknown, policy: IdPolicy = 'api'): Tracked | undefined {
  if (typeof raw !== 'object' || raw === null) return undefined;
  const r = raw as Record<string, unknown>;
  if (r.action !== 'start' && r.action !== 'stop') return undefined;
  // The idempotency key is a UUID the panel generated; any other value is not ours.
  if (typeof r.key !== 'string' || !(policy === 'api' ? isUuid(r.key) : /^[A-Za-z0-9_-]{1,64}$/.test(r.key))) return undefined;
  if (typeof r.revision !== 'number' || !Number.isSafeInteger(r.revision) || r.revision < 0) return undefined;
  if (typeof r.phase !== 'string' || !PHASES.has(r.phase as Phase)) return undefined;
  const tracked: Tracked = { action: r.action, key: r.key, revision: r.revision, phase: r.phase as Phase };
  const id = safeOperationId(r.operationId, policy);
  if (id) tracked.operationId = id;
  if (r.operationState !== undefined) tracked.operationState = safeState(r.operationState);
  // Free text from storage is never trusted: only a message this build could have produced stays.
  if (isControlled(r.message)) tracked.message = r.message;
  // An accepted operation without a usable id can never be followed: its outcome is unknown.
  if (tracked.phase === 'accepted' && !tracked.operationId) {
    return { ...tracked, phase: 'unknown', message: 'Identifikator operacije nije prepoznat. Proverite opaženo stanje.' };
  }
  return tracked;
}

export const sanitizeOperations = (raw: unknown, policy: IdPolicy = 'api'): Record<string, Tracked> => {
  const out: Record<string, Tracked> = {};
  if (typeof raw !== 'object' || raw === null) return out;
  for (const [channel, value] of Object.entries(raw as Record<string, unknown>)) {
    const tracked = sanitizeTracked(value, policy);
    if (tracked && safeChannelKey(channel, policy)) out[channel] = tracked;
  }
  return out;
};

export function canRequest(action: LifecycleAction, tracked: Tracked | undefined): boolean {
  if (!tracked || tracked.phase === 'finished' || tracked.phase === 'rejected') return true;
  // A Stop may supersede a Start that is still queued.
  return action === 'stop' && tracked.phase === 'accepted' && tracked.action === 'start';
}

export async function submit(
  api: ControlApi,
  channelId: string,
  request: Pick<Tracked, 'action' | 'key' | 'revision'>,
  policy: IdPolicy = 'api',
): Promise<Tracked> {
  const { action, key, revision } = request;
  try {
    const accepted = await api.lifecycle(channelId, action, key, revision);
    const operationId = safeOperationId(accepted.operation_id, policy);
    if (!operationId) {
      return { action, key, revision, phase: 'unknown', message: 'Odgovor servisa nema prepoznat identifikator operacije.' };
    }
    return { action, key, revision, phase: 'accepted', operationId, operationState: 'queued' };
  } catch (error) {
    const unknown = !(error instanceof ApiError) || error.outcome === 'unknown';
    return {
      action,
      key,
      revision,
      phase: unknown ? 'unknown' : 'rejected',
      message: errorMessage(error),
    };
  }
}

export async function poll(api: ControlApi, input: Tracked, policy: IdPolicy = 'api'): Promise<Tracked> {
  // Whatever state came in (it may have been restored from storage), only known fields go on.
  const tracked = sanitizeTracked(input, policy);
  // An entry that is not ours is never followed: no request is made with an unvalidated id.
  if (!tracked) return input;
  if (tracked.phase !== 'accepted' || !tracked.operationId) return tracked;
  try {
    const view = await api.operation(tracked.operationId);
    const state = safeState(view.state);
    return {
      ...tracked,
      operationState: state,
      phase: TERMINAL.has(state) ? 'finished' : 'accepted',
      message: undefined,
    };
  } catch (error) {
    return { ...tracked, message: `Status operacije nije dostupan: ${errorMessage(error)}` };
  }
}

export function describe(tracked: Tracked): string {
  const name = tracked.action === 'start' ? 'Start' : 'Stop';
  switch (tracked.phase) {
    case 'submitting':
      return `${name}: slanje zahteva…`;
    case 'accepted':
      return `${name}: zahtev primljen (${tracked.operationState}). Ishod još nije potvrđen.`;
    case 'finished':
      return `${name}: operacija ${tracked.operationState}. Proverite opaženo stanje.`;
    case 'rejected':
      return `${name} odbijen. ${tracked.message ?? ''}`;
    case 'unknown':
      return `${name}: ISHOD NEPOZNAT. ${tracked.message ?? ''}`;
  }
}
