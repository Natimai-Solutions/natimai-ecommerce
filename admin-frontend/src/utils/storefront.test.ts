import { describe, expect, it } from 'vitest';

import { storefrontIssue, storefrontLabel } from './storefront';

const at = (url: string) => {
  const u = new URL(url);
  return { origin: u.origin, hostname: u.hostname };
};

describe('storefrontIssue', () => {
  it('accepts a local storefront from a local back office', () => {
    expect(storefrontIssue('http://localhost:3000', at('http://localhost:3001'))).toBeNull();
    expect(storefrontIssue('http://127.0.0.1:9000', at('http://localhost:9001'))).toBeNull();
  });

  it('flags a local storefront from a deployed back office', () => {
    expect(storefrontIssue('http://localhost:5173', at('https://admin.shop.example'))).toBe(
      'localhost',
    );
  });

  it('flags the back office itself', () => {
    expect(storefrontIssue('http://localhost:3001/', at('http://localhost:3001'))).toBe(
      'same_origin',
    );
  });

  it('accepts the bare domain or a subdomain of the admin route', () => {
    expect(storefrontIssue('https://shop.example', at('https://admin.shop.example'))).toBeNull();
    expect(
      storefrontIssue('https://www.shop.example', at('https://admin.shop.example')),
    ).toBeNull();
  });

  it('flags another domain than the admin route', () => {
    expect(storefrontIssue('https://other.example', at('https://admin.shop.example'))).toBe(
      'other_domain',
    );
  });

  it('does not guess when the back office is served elsewhere', () => {
    expect(storefrontIssue('https://shop.example', at('https://bo.example.net'))).toBeNull();
  });

  it('flags an address that is not a web address', () => {
    expect(storefrontIssue('shop.example', at('https://admin.shop.example'))).toBe('invalid');
    expect(storefrontIssue('ftp://shop.example', at('https://admin.shop.example'))).toBe(
      'invalid',
    );
  });
});

describe('storefrontLabel', () => {
  it('drops the trailing slash', () => {
    expect(storefrontLabel('https://shop.example/')).toBe('https://shop.example');
  });
});
