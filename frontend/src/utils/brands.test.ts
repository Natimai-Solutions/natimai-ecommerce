import { describe, expect, it } from 'vitest';

import { brandForName, brandNameKey, groupBrandsByLetter } from './brands';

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

  it('finds the brand page of a catalogue manufacturer filter', () => {
    expect(brandForName('hp', brands)?.slug).toBe('hp');
    expect(brandForName('EPSON', brands)?.slug).toBe('epson');
    expect(brandForName('Lenovo', brands)).toBeNull();
    expect(brandForName(null, brands)).toBeNull();
    expect(brandForName('  ', brands)).toBeNull();
    expect(brandForName('HP', [{ name: 'HP', slug: '' }])).toBeNull();
  });

  it('groups the index by initial, letters first and the rest last', () => {
    const groups = groupBrandsByLetter(brands);
    expect(groups.map((g) => g.letter)).toEqual(['A', 'E', 'H', '#']);
    expect(groups[0]!.brands.map((b) => b.slug)).toEqual(['asus', 'acer']);
    expect(groups[3]!.brands.map((b) => b.slug)).toEqual(['3m']);
    expect(groupBrandsByLetter([])).toEqual([]);
  });
});
