/**
 * Playback URLs and their session/signature parameters are bearer secrets: anyone who holds one
 * can fetch the stream. Nothing that may reach the screen, a log, telemetry or a screenshot
 * is allowed to carry one, so every such text passes through `redact`.
 */
const MARK = '[uklonjeno]';

const RULES: [RegExp, string][] = [
  // Credentials in a header or an Authorization-like value.
  [/\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi, `$1 ${MARK}`],
  // JWT-looking triples.
  [/\b[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\b/g, MARK],
  // Absolute URLs (any scheme://...) and protocol-relative ones.
  [/\b[a-z][a-z0-9+.-]*:\/\/[^\s"'<>)\]]+/gi, MARK],
  [/(^|[\s"'(=])\/\/[^\s"'<>)\]]+/g, `$1${MARK}`],
  // The fixture/engine signed path prefix, wherever it is cut out of a longer path.
  [/\/(?:[A-Za-z0-9._~-]+\/)*signed\/[^\s"'<>)\]]*/gi, MARK],
  // Any manifest or segment path.
  [/[^\s"'<>)\]]*\.(?:m3u8|ts|m4s|mp4|aac)(?:\?[^\s"'<>)\]]*)?/gi, MARK],
  // Secret-looking parameters left outside a URL (`session=abc`, `sig: abc`) and in JSON text
  // (`"session":"abc"`, where the key is closed by a quote before the colon).
  [
    /\b(session(?:_?id)?|sid|token|access_token|refresh_token|id_token|auth|authorization|sig|signature|expires|key|api_?key|jwt|secret|passphrase|password|cookie|url|uri)("?\s*[=:]\s*"?)(?!\[uklonjeno\])[^\s&;,"'<>)\]}]+/gi,
    `$1$2${MARK}`,
  ],
  // A long opaque value (token, session id, digest) with no key in front of it. UUIDs are
  // identifiers the operator needs, so they stay.
  [
    /(?<![\w-])(?![0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![\w-]))(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{24,}(?![\w-])/g,
    MARK,
  ],
];

export function redact(text: string): string {
  let out = text;
  for (const [pattern, replacement] of RULES) out = out.replace(pattern, replacement);
  return out;
}

/** True when `text` still holds something that looks like a playback URL or secret. */
export const leaks = (text: string): boolean => redact(text) !== text;
