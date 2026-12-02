import { describe, expect, it } from 'vitest';

import { brandNameKey, groupBrandsByLetter } from './brands';

const brands = [
  { name: 'HP', slug: 'hp' },
  { name: 'Épson', slug: 'epson' },
  { name: '3M', slug: '3m' },
  { name: 'Asus', slug: 'asus' },
  { name: 'Acer', slug: 'acer' },
];

describe('brand helpers', () => {
  it('compares names without case, accents or spaces', () => {
    expect(brandNameKey('  Épson ')).toBe('epson');
  });

  it('groups the index by initial, letters first and the rest last', () => {
    const groups = groupBrandsByLetter(brands);
    expect(groups.map((g) => g.letter)).toEqual(['A', 'E', 'H', '#']);
    expect(groups[0]!.brands.map((b) => b.slug)).toEqual(['asus', 'acer']);
    expect(groups[3]!.brands.map((b) => b.slug)).toEqual(['3m']);
    expect(groupBrandsByLetter([])).toEqual([]);
  });
});
