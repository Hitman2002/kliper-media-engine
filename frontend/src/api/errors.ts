import { DETAIL, safeDetail } from './sanitize';

/**
 * A failed request. `outcome` says what the server did:
 * `rejected` means nothing changed, `unknown` means the request may or may not have been applied.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly outcome: 'rejected' | 'unknown',
  ) {
    // Whoever builds an ApiError, its text is one of ours: a message that is not on the list
    // is replaced by the generic text of its status.
    super(isControlled(message) ? message : generic(status));
    this.name = 'ApiError';
  }
}

const generic = (status: number) => (status > 0 ? `Greška servisa (HTTP ${status}).` : 'Nema odgovora od servisa.');

/** Fixed texts the panel itself produces (no server content). */
const LOCAL_MESSAGES = [
  'Nema odgovora od servisa.',
  'Odgovor servisa nije čitljiv.',
  'Odgovor servisa nije prepoznat.',
  'Operacija nije pronađena.',
  'Neočekivana greška.',
  'Identifikator operacije nije prepoznat. Proverite opaženo stanje.',
  'Odgovor servisa nema prepoznat identifikator operacije.',
];
const PREFIXES = ['', 'Status operacije nije dostupan: '];

const MESSAGES: Record<number, string> = {
  401: 'Token nije prihvaćen.',
  403: 'Nedovoljna prava (potrebna je uloga manage) ili operacija nije dozvoljena za ovaj slot.',
  404: 'Resurs nije pronađen.',
  409: 'Konflikt: zauzet port ili slot, nedozvoljen prelaz stanja ili karantin.',
  412: 'Konfiguracija je u međuvremenu promenjena. Učitajte novu reviziju.',
  413: 'Zahtev je veći od dozvoljenog.',
  422: 'Konfiguracija nije prihvaćena (validacija ili politika odredišta).',
  428: 'Nedostaje obavezno zaglavlje (If-Match ili Idempotency-Key).',
  501: 'Upravljanje procesima nije dostupno u ovom okruženju. Ništa nije pokrenuto ni zaustavljeno.',
  503: 'Servis ili baza trenutno nisu dostupni.',
};

const BASES = [...Object.values(MESSAGES), ...LOCAL_MESSAGES];
const alternatives = (items: string[]) => items.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
const CONTROLLED = new RegExp(
  `^(?:${alternatives(PREFIXES.filter(Boolean))})?(?:Greška servisa \\(HTTP \\d{3}\\)\\.|(?:${alternatives(BASES)})(?: \\(${DETAIL}\\))?)$`,
);

/** True for text this module could have produced: nothing else is shown or persisted. */
export const isControlled = (text: unknown): text is string =>
  typeof text === 'string' && text.length <= 600 && CONTROLLED.test(text);

/** 501 and every 4xx are definite refusals. Other 5xx answers to a write leave the outcome open. */
export function httpError(status: number, detail?: unknown): ApiError {
  const outcome = status < 500 || status === 501 ? 'rejected' : 'unknown';
  const base = MESSAGES[status] ?? `Greška servisa (HTTP ${status}).`;
  // A 401 body is never shown: servers tend to echo the rejected credential in it.
  const safe = status === 401 ? undefined : safeDetail(detail);
  return new ApiError(status, safe ? `${base} (${safe})` : base, outcome);
}

/** Only an `ApiError` (controlled text) is shown; any other error becomes a generic message. */
export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Neočekivana greška.';
}
