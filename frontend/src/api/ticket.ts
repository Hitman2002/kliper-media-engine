/**
 * Validation of a playback ticket. The only lifetime the client trusts is the `expires_at`
 * the backend states: no default TTL is assumed and no binding of the URL to this client is
 * assumed, because neither is confirmed by a backend contract.
 */
import type { PlaybackTicket } from './playback';

/** A ticket that lives shorter than this is refused: renewing it would only produce a request loop. */
export const MIN_TICKET_MS = 5000;
const MAX_URL_LENGTH = 4096;

export type TicketProblem = 'invalid' | 'expired' | 'too_short';

export const ticketProblemText: Record<TicketProblem, string> = {
  invalid: 'Backend je izdao neispravan playback tiket.',
  expired: 'Backend je izdao već istekao playback tiket.',
  too_short: 'Backend je izdao tiket sa prekratkim rokom važenja.',
};

export type TicketCheck = { ok: true; ticket: PlaybackTicket; expiresAt: number } | { ok: false; problem: TicketProblem };

function acceptableUrl(url: string): boolean {
  if (url.length === 0 || url.length > MAX_URL_LENGTH || /[\s\u0000-\u001f]/.test(url)) return false;
  if (url.startsWith('//')) return false;
  if (!/^[a-z][a-z0-9+.-]*:/i.test(url)) return true; // same-origin path
  try {
    const parsed = new URL(url);
    // Embedded credentials would send a second secret with every media request.
    return (parsed.protocol === 'https:' || parsed.protocol === 'http:') && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

export function checkTicket(value: unknown, now: number): TicketCheck {
  if (typeof value !== 'object' || value === null) return { ok: false, problem: 'invalid' };
  const t = value as Partial<Record<keyof PlaybackTicket, unknown>>;
  if (
    typeof t.url !== 'string' ||
    !acceptableUrl(t.url) ||
    typeof t.expires_at !== 'string' ||
    typeof t.live !== 'boolean' ||
    (t.origin !== 'engine' && t.origin !== 'fixture')
  ) {
    return { ok: false, problem: 'invalid' };
  }
  const expiresAt = Date.parse(t.expires_at);
  if (!Number.isFinite(expiresAt)) return { ok: false, problem: 'invalid' };
  const left = expiresAt - now;
  if (left <= 0) return { ok: false, problem: 'expired' };
  if (left < MIN_TICKET_MS) return { ok: false, problem: 'too_short' };
  return { ok: true, ticket: t as unknown as PlaybackTicket, expiresAt };
}
