/**
 * Tracking of asynchronous Start/Stop. HTTP 202 only means "queued"; an unanswered request has an
 * unknown outcome and is never resent without an explicit operator action.
 */
import { ApiError, errorMessage } from '../api/errors';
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
    return {
      action,
      key,
      revision,
      phase: 'accepted',
      operationId: accepted.operation_id,
      operationState: 'queued',
    };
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

export async function poll(api: ControlApi, tracked: Tracked): Promise<Tracked> {
  if (tracked.phase !== 'accepted' || !tracked.operationId) return tracked;
  try {
    const view = await api.operation(tracked.operationId);
    return {
      ...tracked,
      operationState: view.state,
      phase: TERMINAL.has(view.state) ? 'finished' : 'accepted',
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
