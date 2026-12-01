import { describe, expect, it } from 'vitest';

import { accountKey, tokenSubject } from './accountKey';

/** A token as the API signs it; the signature is not read here. */
function token(claims: Record<string, unknown>): string {
  const part = (value: unknown) =>
    btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `${part({ alg: 'HS256', typ: 'JWT' })}.${part(claims)}.signature`;
}

describe('whose prices a page shows', () => {
  it('tells two accounts apart, not two tokens of the same account', () => {
    const first = token({ sub: 'user-1', exp: 1 });
    const refreshed = token({ sub: 'user-1', exp: 2 });
    const other = token({ sub: 'user-2', exp: 1 });
    expect(accountKey(first)).toBe('account:user-1');
    expect(accountKey(refreshed)).toBe(accountKey(first));
    expect(accountKey(other)).not.toBe(accountKey(first));
  });

  it('is « guest » without a token, « account » when it cannot be read', () => {
    expect(accountKey(null)).toBe('guest');
    expect(accountKey('')).toBe('guest');
    expect(accountKey('opaque')).toBe('account');
    expect(accountKey('a.%%%.c')).toBe('account');
    expect(tokenSubject(token({ exp: 1 }))).toBeNull();
  });
});
