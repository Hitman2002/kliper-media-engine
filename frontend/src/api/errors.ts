import { redact } from './redact';
import { safeDetail } from './sanitize';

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
    // Whoever builds an ApiError, its text never carries a URL, token or session value.
    super(redact(message));
    this.name = 'ApiError';
  }
}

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

/** 501 and every 4xx are definite refusals. Other 5xx answers to a write leave the outcome open. */
export function httpError(status: number, detail?: unknown): ApiError {
  const outcome = status < 500 || status === 501 ? 'rejected' : 'unknown';
  const base = MESSAGES[status] ?? `Greška servisa (HTTP ${status}).`;
  // A 401 body is never shown: servers tend to echo the rejected credential in it.
  const safe = status === 401 ? undefined : safeDetail(detail);
  return new ApiError(status, safe ? `${base} (${safe})` : base, outcome);
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? redact(error.message) : 'Nepoznata greška.';
}
