/**
 * Tracking of asynchronous Start/Stop. HTTP 202 only means "queued"; an unanswered request has an
 * unknown outcome and is never resent without an explicit operator action.
 */
import { ApiError, errorMessage, isControlled } from '../api/errors';
import { leaks } from '../api/redact';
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
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A server-supplied operation state, or `unknown_state` (not terminal, so polling goes on). */
export const safeState = (value: unknown): string =>
  typeof value === 'string' && STATES.has(value) ? value : 'unknown_state';
/** Operation ids are UUIDs (`op` or `op-<digits>` in fixtures); anything else is not an id. */
export const safeOperationId = (value: unknown): string | undefined =>
  typeof value === 'string' && (UUID.test(value) || /^op(-\d{1,12})?$/.test(value)) ? value : undefined;

/**
 * Rebuilds a tracked operation from untrusted data (storage written by an older build, or
 * anything else) using only known fields. Returns nothing for an entry that is not usable.
 */
export function sanitizeTracked(raw: unknown): Tracked | undefined {
  if (typeof raw !== 'object' || raw === null) return undefined;
  const r = raw as Record<string, unknown>;
  if (r.action !== 'start' && r.action !== 'stop') return undefined;
  if (typeof r.key !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(r.key) || leaks(r.key)) return undefined;
  if (typeof r.revision !== 'number' || !Number.isSafeInteger(r.revision) || r.revision < 0) return undefined;
  if (typeof r.phase !== 'string' || !PHASES.has(r.phase as Phase)) return undefined;
  const tracked: Tracked = { action: r.action, key: r.key, revision: r.revision, phase: r.phase as Phase };
  const id = safeOperationId(r.operationId);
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

export const sanitizeOperations = (raw: unknown): Record<string, Tracked> => {
  const out: Record<string, Tracked> = {};
  if (typeof raw !== 'object' || raw === null) return out;
  for (const [channel, value] of Object.entries(raw as Record<string, unknown>)) {
    const tracked = sanitizeTracked(value);
    if (tracked && /^[A-Za-z0-9_-]{1,64}$/.test(channel)) out[channel] = tracked;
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
): Promise<Tracked> {
  const { action, key, revision } = request;
  try {
    const accepted = await api.lifecycle(channelId, action, key, revision);
    const operationId = safeOperationId(accepted.operation_id);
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

export async function poll(api: ControlApi, input: Tracked): Promise<Tracked> {
  // Whatever state came in (it may have been restored from storage), only known fields go on.
  const tracked = sanitizeTracked(input) ?? input;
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
