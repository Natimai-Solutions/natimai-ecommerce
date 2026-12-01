/**
 * Who a page was loaded for: `guest`, or `account:<user id>` — the `sub` of
 * the access token, read without checking it (the API does; this is only a
 * key telling one customer's prices from another's). A refreshed token of
 * the same customer keeps the key; signing in to another account changes
 * it, even without signing out first. A token that cannot be read gives
 * `account`.
 */
export function tokenSubject(token: string | null | undefined): string | null {
  const payload = token?.split('.')[1];
  if (!payload) return null;
  try {
    const base64 = payload.replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
    const claims: unknown = JSON.parse(atob(padded));
    const sub = (claims as { sub?: unknown } | null)?.sub;
    return typeof sub === 'string' && sub ? sub : null;
  } catch {
    return null;
  }
}

export function accountKey(token: string | null | undefined): string {
  if (!token) return 'guest';
  const sub = tokenSubject(token);
  return sub ? `account:${sub}` : 'account';
}
