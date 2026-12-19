/** Fixture signature shared by the dev server and the mock playback adapter. Not a secret. */
export const SECRET = 'kliper-fixture-signature';
export const SIGNED_PREFIX = '/synthetic/signed';

/** Small non-cryptographic hash, enough to tell a tampered fixture URL from a valid one. */
export function sign(secret: string, value: string): string {
  let h = 2166136261;
  for (const ch of `${secret}:${value}`) {
    h ^= ch.charCodeAt(0);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}
