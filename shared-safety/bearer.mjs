// Tiny Authorization helper. Token compare is constant-time over SHA-256
// digests so unequal lengths do not take a different branch in timingSafeEqual.
import { createHash, timingSafeEqual } from 'node:crypto';

function digest(value) {
  return createHash('sha256').update(String(value ?? ''), 'utf8').digest();
}

/** Constant-time equality for two token strings. Empty expected tokens never match. */
export function tokensEqual(given, expected) {
  if (typeof expected !== 'string' || expected.length === 0) return false;
  if (typeof given !== 'string') return false;
  return timingSafeEqual(digest(given), digest(expected));
}

/** Extract the bearer token from an Authorization header, or null. */
export function parseBearer(header) {
  const match = /^Bearer\s+(\S+)\s*$/i.exec(String(header ?? ''));
  return match ? match[1] : null;
}

/** True only when the header is a Bearer token that matches `expected`. */
export function bearerMatches(header, expected) {
  const token = parseBearer(header);
  if (token == null) return false;
  return tokensEqual(token, expected);
}
