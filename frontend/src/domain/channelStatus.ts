/** Turns the backend Status into what an operator may safely conclude from it. */
import type { Status } from '../api/types';

export type Tone = 'good' | 'warning' | 'serious' | 'critical' | 'neutral';

export interface Indicator {
  tone: Tone;
  label: string;
  detail?: string;
}

const STATES: Record<string, string> = {
  listening: 'Čeka signal',
  connecting: 'Povezivanje',
  connected: 'Povezan',
  running: 'Radi',
  stopped: 'Zaustavljen',
  failed: 'Greška',
  orphaned: 'Vlasništvo nepotvrđeno',
  unknown: 'Nepoznato',
};

export const stateLabel = (state: string | null) => (state ? (STATES[state] ?? state) : '—');

export const desiredLabel = (status: Status) =>
  status.desired_state === 'running' ? 'Pokrenut' : 'Zaustavljen';

/** `stale` means the UI could not refresh, so nothing it holds describes the present. */
export function processIndicator(status: Status, stale = false): Indicator {
  if (stale) return { tone: 'warning', label: 'Zastareo prikaz', detail: 'API ne odgovara' };
  if (status.quarantined) {
    return {
      tone: 'critical',
      label: 'Karantin',
      detail: status.quarantine_reason ?? undefined,
    };
  }
  if (!status.reliable) {
    if (status.source === 'none' && status.desired_state === 'stopped') {
      return { tone: 'neutral', label: 'Nema opažanja' };
    }
    return {
      tone: 'warning',
      label: 'Nepouzdano',
      detail: status.last_confirmed_state
        ? `poslednje potvrđeno: ${stateLabel(status.last_confirmed_state)}`
        : 'stanje nije potvrđeno',
    };
  }
  if (status.observed_state === 'failed' || status.process_health === 'exited') {
    return { tone: 'critical', label: stateLabel(status.observed_state) };
  }
  if (status.desired_state === 'running' && status.observed_state === 'stopped') {
    return { tone: 'serious', label: 'Zaustavljen', detail: 'željeno stanje je Pokrenut' };
  }
  if (status.observed_state === 'stopped') return { tone: 'neutral', label: 'Zaustavljen' };
  return { tone: 'good', label: stateLabel(status.observed_state) };
}
