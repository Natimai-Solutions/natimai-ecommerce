import { describe, expect, it } from 'vitest';

import { siteIconId, siteIconPath } from './siteIcon';

const ID = '0b8f2c1e-4d5a-4f6b-9c7d-8e9f0a1b2c3d';

describe('siteIconPath', () => {
  it('relays the icon from the storefront origin', () => {
    const base = `https://api.shop.example/api/v1/branding/${ID}`;
    expect(siteIconId(base)).toBe(ID);
    expect(siteIconPath(base, 48)).toBe(`/branding/${ID}/icon-48.png`);
  });

  it('keeps the API address for a base it does not recognise', () => {
    const base = 'https://cdn.example/icons';
    expect(siteIconId(base)).toBeNull();
    expect(siteIconPath(base, 32)).toBe('https://cdn.example/icons/icon-32.png');
  });
});
