import { describe, expect, it } from 'vitest';

import { categoryHref, footerCategories, isPlainClick, pageQuery } from './catalogueLinks';

describe('categoryHref', () => {
  it('gives the canonical address of a category page', () => {
    expect(categoryHref('abc', 'fr')).toBe('/catalogue?cat=abc');
  });

  it('adds the language of an English page', () => {
    expect(categoryHref('abc', 'en')).toBe('/catalogue?cat=abc&lang=en');
  });

  it('gives the whole catalogue without a category', () => {
    expect(categoryHref(null, 'fr')).toBe('/catalogue');
    expect(categoryHref(null, 'en')).toBe('/catalogue?lang=en');
  });

  it('encodes the identifier', () => {
    expect(categoryHref('a b&c', 'fr')).toBe('/catalogue?cat=a+b%26c');
  });
});

describe('pageQuery', () => {
  it('keeps the filters and the language, sets the page', () => {
    expect(pageQuery({ cat: 'x', lang: 'en', tri: 'newest' }, 3)).toEqual({
      cat: 'x',
      lang: 'en',
      tri: 'newest',
      page: '3',
    });
  });

  it('leaves the page out for the first page', () => {
    expect(pageQuery({ cat: 'x', page: '4' }, 1)).toEqual({ cat: 'x' });
  });

  it('ignores an invalid page', () => {
    expect(pageQuery({ page: '2' }, 0)).toEqual({});
    expect(pageQuery({}, 2.5)).toEqual({});
  });

  it('does not change the query it is given', () => {
    const query = { page: '2' };
    pageQuery(query, 5);
    expect(query).toEqual({ page: '2' });
  });
});

describe('isPlainClick', () => {
  const click = {
    button: 0,
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    defaultPrevented: false,
  };

  it('accepts a plain main-button click', () => {
    expect(isPlainClick(click)).toBe(true);
  });

  it('leaves modified, middle and handled clicks to the browser', () => {
    expect(isPlainClick({ ...click, ctrlKey: true })).toBe(false);
    expect(isPlainClick({ ...click, metaKey: true })).toBe(false);
    expect(isPlainClick({ ...click, shiftKey: true })).toBe(false);
    expect(isPlainClick({ ...click, altKey: true })).toBe(false);
    expect(isPlainClick({ ...click, button: 1 })).toBe(false);
    expect(isPlainClick({ ...click, defaultPrevented: true })).toBe(false);
  });
});

describe('footerCategories', () => {
  const all = [
    { id: 'net', name: 'Réseau', title: 'Réseau' },
    { id: 'wifi', name: 'WiFi', parent_id: 'net' },
    { id: 'lap', name: 'Portables', title: 'Ordinateurs portables' },
    { id: 'empty', name: 'Vide' },
    { id: 'orphan', name: 'Accessoires', parent_id: 'hidden' },
  ];

  it('lists the first level whose page has products, by title', () => {
    const ids = footerCategories(all, ['net', 'wifi', 'lap', 'orphan']).map((c) => c.id);
    expect(ids).toEqual(['orphan', 'lap', 'net']);
  });

  it('lists none while the categories with products are unknown', () => {
    expect(footerCategories(all, null)).toEqual([]);
  });

  it('is capped', () => {
    expect(footerCategories(all, ['net', 'lap', 'orphan'], 'fr', 2)).toHaveLength(2);
  });

  it("sorts by the page language's rules", () => {
    const names = [
      { id: 'z', name: 'Zip' },
      { id: 'a', name: 'Ärm' },
    ];
    const order = (locale: string) => footerCategories(names, ['z', 'a'], locale).map((c) => c.id);
    expect(order('en')).toEqual(['a', 'z']);
    expect(order('sv')).toEqual(['z', 'a']);
  });
});
