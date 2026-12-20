/**
 * Central handling of anything a server says before it reaches a component or storage.
 * A server error body is untrusted text: it may echo a token, a session value or a submitted
 * field. Nothing is shown "as is"; structured JSON is walked by key, not only searched by regex.
 */
import { redact } from './redact';

export const REDACTED = '[uklonjeno]';
const MAX_TEXT = 160;
const MAX_ITEMS = 5;

/** Key names whose value is never shown, whatever it looks like. */
const SECRET_KEY =
  /(^|[_-])(url|uri|href|src|session|sid|token|auth|authorization|cookie|password|passphrase|secret|signature|sig|credentials?|key|jwt|input|ctx|context|body|value)($|[_-])/i;

/** Plain text that is safe to show: no control characters, no URL or secret, bounded length. */
export function safeText(value: unknown, max = MAX_TEXT): string {
  const text = String(value ?? '')
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u001f\u007f]+/g, ' ')
    .trim();
  const clean = redact(text);
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

/** A JSON value with secret-keyed fields replaced and every string redacted. Bounded in size. */
export function sanitizeJson(value: unknown, depth = 0): unknown {
  if (typeof value === 'string') return safeText(value);
  if (typeof value === 'number' || typeof value === 'boolean' || value === null) return value;
  if (depth >= 4) return '…';
  if (Array.isArray(value)) return value.slice(0, 20).map((v) => sanitizeJson(v, depth + 1));
  if (typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>).slice(0, 20)) {
      out[safeText(k, 40)] = SECRET_KEY.test(k) ? REDACTED : sanitizeJson(v, depth + 1);
    }
    return out;
  }
  return undefined;
}

const location = (loc: unknown): string =>
  Array.isArray(loc)
    ? loc
        .filter((p): p is string | number => typeof p === 'string' || typeof p === 'number')
        .filter((p) => p !== 'body' && p !== 'query')
        .map((p) => safeText(p, 40))
        .join('.')
    : '';

/**
 * The operator-readable part of an error `detail`, or nothing. A FastAPI validation list keeps
 * only field path and message (the echoed `input` is dropped); text that is really JSON is
 * parsed and handled as structure; anything else is redacted text.
 */
export function safeDetail(detail: unknown, depth = 0): string | undefined {
  if (detail === null || detail === undefined || depth > 2) return undefined;
  if (typeof detail === 'string') {
    const trimmed = detail.trim();
    if (/^[[{]/.test(trimmed)) {
      try {
        return safeDetail(JSON.parse(trimmed), depth + 1);
      } catch {
        // Looks like JSON but is not: fall through and treat it as text.
      }
    }
    return safeText(detail) || undefined;
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .slice(0, MAX_ITEMS)
      .map((item) => {
        if (typeof item === 'string') return safeText(item);
        if (typeof item === 'object' && item !== null) {
          const entry = item as Record<string, unknown>;
          const msg = typeof entry.msg === 'string' ? safeText(entry.msg, 100) : '';
          const where = location(entry.loc);
          return [where, msg].filter(Boolean).join(': ');
        }
        return '';
      })
      .filter(Boolean);
    return parts.length > 0 ? parts.join('; ') : undefined;
  }
  if (typeof detail === 'object') {
    const entry = detail as Record<string, unknown>;
    for (const key of ['msg', 'message', 'detail', 'error']) {
      if (typeof entry[key] === 'string') return safeText(entry[key]) || undefined;
    }
  }
  return undefined;
}
