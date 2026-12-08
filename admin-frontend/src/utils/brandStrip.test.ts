import { describe, expect, it } from 'vitest';

import {
  chosenBrandIssues,
  showsStripTag,
  stripStatusTone,
  type BrandStripEligibility,
} from './brandStrip';

describe('stripStatusTone', () => {
  it('tells shown, a sheet to fix and a strip setting apart', () => {
    expect(stripStatusTone('shown')).toBe('ok');
    expect(stripStatusTone('no_storefront_product')).toBe('warn');
    expect(stripStatusTone('not_validated')).toBe('warn');
    expect(stripStatusTone('beyond_limit')).toBe('neutral');
    expect(stripStatusTone('shown_some_visitors')).toBe('neutral');
  });
});

describe('showsStripTag', () => {
  it('leaves out what the row or the page already says', () => {
    expect(showsStripTag('not_validated')).toBe(false);
    expect(showsStripTag('hidden')).toBe(false);
    expect(showsStripTag('no_live_strip')).toBe(false);
    expect(showsStripTag('shown')).toBe(true);
    expect(showsStripTag('no_storefront_product')).toBe(true);
    expect(showsStripTag('beyond_limit')).toBe(true);
  });
});

describe('chosenBrandIssues', () => {
  const eligibility: Record<string, BrandStripEligibility> = {
    a: 'ok',
    b: 'no_storefront_product',
    c: 'ok',
    d: 'not_validated',
    e: 'ok',
  };
  const of = (id: string) => eligibility[id];

  it('gives the server reason of a brand that cannot show', () => {
    expect(chosenBrandIssues([{ id: 'b' }, { id: 'a' }], of, 3)).toEqual([
      'no_storefront_product',
      null,
    ]);
  });

  it('counts the limit over the eligible brands only', () => {
    const chosen = ['b', 'a', 'd', 'c', 'e'].map((id) => ({ id }));
    expect(chosenBrandIssues(chosen, of, 2)).toEqual([
      'no_storefront_product',
      null,
      'not_validated',
      null,
      'beyond_limit',
    ]);
  });

  it('skips a brand the list does not know', () => {
    expect(chosenBrandIssues([{ id: 'x' }, { id: 'a' }], of, 1)).toEqual([null, null]);
  });
});
