/**
 * Fail-closed handling of anything a server says. A server error body is untrusted text: it may
 * echo a token, a passphrase, a session URL or a submitted field, in any encoding. Instead of
 * trying to recognise every secret, nothing is shown unless it is on a closed list:
 *
 *   - a known server message (exact match) is shown as its own, fixed translation;
 *   - a validation entry is shown as `<known field>: <known category>`;
 *   - everything else (unknown text, unparsable or malformed bodies, free-form values) is dropped
 *     and the caller falls back to the generic message of the HTTP status.
 *
 * Both the screen and `sessionStorage` use only strings produced here or in `errors.ts`.
 */

/** Every `detail` string the control plane sends today (control_plane/app.py), and its text. */
const SERVER_MESSAGES: Record<string, string> = {
  'Authentication required': 'Potrebna je autentifikacija.',
  'Management permission required': 'Potrebna je uloga manage.',
  'Invalid request configuration': 'Neispravna konfiguracija zahteva.',
  'Runtime reservation or lifecycle conflict': 'Konflikt rezervacije ili životnog ciklusa.',
  'Channel slot or enabled UDP binding already reserved': 'Slot kanala ili UDP port je već rezervisan.',
  'Database operation unavailable': 'Operacija nad bazom nije dostupna.',
  'Database transaction contention': 'Konflikt transakcija u bazi.',
  'Stored configuration unavailable': 'Sačuvana konfiguracija nije dostupna.',
  'Invalid merged configuration or destination policy violation': 'Spojena konfiguracija nije ispravna ili odredište krši politiku.',
  'Local mode requires a loopback bind and UDP 12020–12029': 'Lokalni režim traži loopback adresu i UDP 12020–12029.',
  'Configuration revision no longer current': 'Revizija konfiguracije više nije aktuelna.',
  'Channel not found': 'Kanal nije pronađen.',
  'If-Match required': 'Nedostaje If-Match.',
  'Provide at least one configuration field': 'Navedite bar jedno polje konfiguracije.',
  'Process control is scheduled for Phase 1B.2': 'Upravljanje procesima nije dostupno u ovoj fazi.',
  'Lab lifecycle is limited to slot 01': 'Laboratorijski životni ciklus je ograničen na slot 01.',
  'Idempotency-Key required': 'Nedostaje Idempotency-Key.',
  'Stale revision': 'Revizija je zastarela.',
  'Operation not found': 'Operacija nije pronađena.',
};

/** Configuration fields a validation entry may name. Any other path element is not shown. */
export const FIELDS = [
  'name', 'enabled', 'mode', 'bind_host', 'bind_port', 'remote_host', 'remote_port',
  'stream_id_policy', 'expected_stream_id', 'outgoing_stream_id', 'latency_ms',
  'allowed_cidrs', 'allow_public_cidr', 'passphrase', 'slot',
] as const;
const FIELD_SET = new Set<string>(FIELDS);

/** Validation categories, keyed by pydantic error `type` (and its prefixes). */
export const CATEGORIES = {
  missing: 'obavezno polje',
  type: 'pogrešan tip vrednosti',
  range: 'vrednost van dozvoljenog opsega',
  choice: 'nedozvoljena vrednost',
  extra: 'nepoznato polje',
  invalid: 'neispravna vrednost',
} as const;

function category(type: unknown): string {
  if (typeof type !== 'string') return CATEGORIES.invalid;
  if (type === 'missing') return CATEGORIES.missing;
  if (type === 'extra_forbidden') return CATEGORIES.extra;
  if (type === 'literal_error' || type === 'enum') return CATEGORIES.choice;
  if (/^(greater_than|less_than|too_short|too_long|string_too_short|string_too_long)/.test(type)) return CATEGORIES.range;
  if (/(_type|_parsing)$/.test(type)) return CATEGORIES.type;
  return CATEGORIES.invalid;
}

/** The last path element that is a known field. Index numbers and unknown names never count. */
function field(loc: unknown): string | undefined {
  if (!Array.isArray(loc)) return undefined;
  for (let i = loc.length - 1; i >= 0; i -= 1) {
    const part: unknown = loc[i];
    if (typeof part === 'string' && FIELD_SET.has(part)) return part;
  }
  return undefined;
}

const MAX_ITEMS = 5;
const MAX_DEPTH = 6;

/**
 * The operator-readable part of an error `detail`, built only from the closed lists above, or
 * `undefined`. Text that is really JSON (also serialised several times) is parsed and handled as
 * structure; anything that does not parse, or is not on a list, yields nothing.
 */
export function safeDetail(detail: unknown, depth = 0): string | undefined {
  if (detail === null || detail === undefined || depth > MAX_DEPTH) return undefined;
  if (typeof detail === 'string') {
    const text = detail.trim();
    if (Object.hasOwn(SERVER_MESSAGES, text)) return SERVER_MESSAGES[text];
    if (/^[[{"]/.test(text)) {
      try {
        return safeDetail(JSON.parse(text), depth + 1);
      } catch {
        return undefined; // malformed
      }
    }
    return undefined;
  }
  if (Array.isArray(detail)) {
    const items = new Set<string>();
    for (const entry of detail.slice(0, MAX_ITEMS)) {
      if (typeof entry === 'string') {
        const known = safeDetail(entry, depth + 1);
        if (known) items.add(known);
      } else if (typeof entry === 'object' && entry !== null) {
        const e = entry as Record<string, unknown>;
        const name = field(e.loc);
        items.add(name ? `${name}: ${category(e.type)}` : category(e.type));
      }
    }
    return items.size > 0 ? [...items].join('; ') : undefined;
  }
  if (typeof detail === 'object') {
    const entry = detail as Record<string, unknown>;
    for (const key of ['detail', 'error', 'message', 'msg']) {
      const found = safeDetail(entry[key], depth + 1);
      if (found) return found;
    }
  }
  return undefined;
}

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const any = (items: readonly string[]) => items.map(escape).join('|');
const ITEM = `(?:(?:${any(FIELDS)}): )?(?:${any(Object.values(CATEGORIES))})`;
/** `(…)` suffix a controlled message may carry: known server texts or validation entries. */
export const DETAIL = `(?:${any(Object.values(SERVER_MESSAGES))}|${ITEM}(?:; ${ITEM}){0,4})`;
