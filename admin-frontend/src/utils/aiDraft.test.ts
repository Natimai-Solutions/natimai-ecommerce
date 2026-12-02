import { describe, expect, it } from 'vitest';

import {
  AI_LIMITS,
  DEFAULT_DESCRIPTORS,
  acceptPayload,
  asText,
  canAccept,
  fieldOf,
  initialReviews,
  isBlocked,
  isHtmlField,
  isSingleLine,
  limitOf,
  overLimit,
  setDescriptors,
  textToFeatures,
} from './aiDraft';

const fields = {
  seo_title: 'ASUS ExpertBook B1',
  name: 'ASUS ExpertBook B1 15,6″',
  features: ['Écran 15,6″', 'Wi-Fi 6', '16 Go'],
  unknown_column: 'ignored',
};
const current = { name: 'ASUS EXPERTBOOK B1', features: null };

describe('AI draft review', () => {
  it('lists the proposed fields in display order, all kept', () => {
    const reviews = initialReviews(fields, current);
    expect(reviews.map((r) => r.field)).toEqual(['name', 'features', 'seo_title']);
    expect(reviews.every((r) => r.choice === 'keep')).toBe(true);
    expect(reviews[0]!.current).toBe('ASUS EXPERTBOOK B1');
    expect(reviews[1]!.text).toBe('Écran 15,6″\nWi-Fi 6\n16 Go');
  });

  it('builds the accept payload: edited text, features as lines, null when ignored', () => {
    const reviews = initialReviews(fields, current);
    reviews[0]!.text = '  Titre relu  ';
    reviews[1]!.text = 'Un\n\n  Deux \nTrois';
    reviews[2]!.choice = 'ignore';
    expect(acceptPayload(reviews)).toEqual({
      name: 'Titre relu',
      features: ['Un', 'Deux', 'Trois'],
      seo_title: null,
    });
  });

  it('blocks a field with a blocking warning until it is edited or ignored', () => {
    const warnings = [{ field: 'name', code: 'price', blocking: true, detail: '12 000 F' }];
    const reviews = initialReviews(fields, current);
    expect(isBlocked(reviews[0]!, warnings)).toBe(true);
    expect(canAccept(reviews, warnings)).toBe(false);
    reviews[0]!.text = 'ASUS ExpertBook B1';
    expect(canAccept(reviews, warnings)).toBe(true);
    reviews[0]!.text = reviews[0]!.proposed;
    reviews[0]!.choice = 'ignore';
    expect(canAccept(reviews, warnings)).toBe(true);
  });

  it('measures what is over the limit', () => {
    const [name, features, seo] = initialReviews(fields, current);
    seo!.text = 'x'.repeat(75);
    expect(overLimit(seo!)).toBe(5);
    features!.text = `ok\n${'y'.repeat(130)}`;
    expect(overLimit(features!)).toBe(10);
    expect(overLimit(name!)).toBe(0);
    expect(canAccept([seo!], [])).toBe(false);
  });

  it('needs at least one kept field', () => {
    const reviews = initialReviews(fields, current).map((r) => ({
      ...r,
      choice: 'ignore' as const,
    }));
    expect(canAccept(reviews, [])).toBe(false);
  });

  it('converts values to text and back', () => {
    expect(asText(null)).toBe('');
    expect(asText(['a', ' b '])).toBe('a\nb');
    expect(textToFeatures(' a \n\nb')).toEqual(['a', 'b']);
  });

  it('reviews a brand draft and a selection hook with their own limits', () => {
    const brand = initialReviews(
      {
        quote_text: 'Texte',
        description: 'Résumé',
        quote_title: 'Équiper votre équipe',
        long_description: '<p>Long</p>',
      },
      { description: 'Ancien' },
    );
    expect(brand.map((r) => r.field)).toEqual([
      'description',
      'long_description',
      'quote_title',
      'quote_text',
    ]);
    const title = { ...brand[2]!, text: 'x'.repeat(125) };
    expect(overLimit(title)).toBe(5);
    expect(isSingleLine('quote_title')).toBe(true);
    expect(isSingleLine('quote_text')).toBe(false);

    const hook = initialReviews({ pitch: 'p', label: 'TPE, 5 postes' }, null);
    expect(hook.map((r) => r.field)).toEqual(['label', 'pitch']);
    expect(overLimit({ ...hook[0]!, text: 'x'.repeat(61) })).toBe(1);
    expect(overLimit({ ...hook[1]!, text: 'x'.repeat(240) })).toBe(0);
    expect(acceptPayload([{ ...hook[0]!, choice: 'ignore' }, hook[1]!])).toEqual({
      label: null,
      pitch: 'p',
    });
  });

  it('reviews a translation beside its source, with the target limits', () => {
    const label = 'product_label:7f1c';
    const reviews = initialReviews(
      { [label]: 'For 10 seats', features: ['15.6-inch screen'], title: 'Choosing a laptop' },
      { title: 'Old title' },
      {
        kind: 'translate',
        source: {
          title: 'Choisir un portable',
          features: ['Écran 15,6 pouces'],
          [label]: 'Pour 10 postes',
        },
      },
    );
    expect(reviews.map((r) => r.field)).toEqual(['title', 'features', label]);
    expect(reviews[0]!.source).toBe('Choisir un portable');
    expect(reviews[0]!.current).toBe('Old title');
    expect(reviews[2]!.source).toBe('Pour 10 postes');
    expect(isSingleLine(label)).toBe(true);
    expect(limitOf(label, 'translate')).toBe(80);
    // A translated highlight may run longer than a written one (300, not 120).
    expect(overLimit({ ...reviews[1]!, text: 'x'.repeat(200) })).toBe(0);
    expect(overLimit({ ...reviews[1]!, text: 'x'.repeat(301) })).toBe(1);
    expect(overLimit({ ...reviews[0]!, text: 'x'.repeat(201) })).toBe(1);
    expect(acceptPayload(reviews)).toEqual({
      title: 'Choosing a laptop',
      features: ['15.6-inch screen'],
      [label]: 'For 10 seats',
    });
    // A writing draft keeps its own limits and no source.
    const written = initialReviews({ features: ['x'.repeat(121)] }, null);
    expect(written[0]!.source).toBeUndefined();
    expect(overLimit(written[0]!)).toBe(1);
  });
});

describe('AI field descriptors (lot 6)', () => {
  it('derives the lots 1-5 views from the descriptors', () => {
    expect(AI_LIMITS).toEqual({
      name: 100,
      description: 500,
      features: 120,
      seo_title: 70,
      seo_description: 160,
      quote_title: 120,
      quote_text: 300,
      label: 60,
      pitch: 240,
    });
    // The lots 1-5 tables, now derived from the descriptors.
    const translate = Object.fromEntries(
      ['features', 'title', 'excerpt', 'name', 'seo_description', 'pitch'].map((f) => [
        f,
        limitOf(f as 'name', 'translate'),
      ]),
    );
    expect(translate).toEqual({
      features: 300,
      title: 200,
      excerpt: 300,
      name: 100,
      seo_description: 160,
      pitch: 240,
    });
    expect(limitOf('long_description')).toBeUndefined();
    const single = ['name', 'seo_title', 'quote_title', 'label', 'title'] as const;
    expect(single.every((f) => isSingleLine(f))).toBe(true);
    expect(isSingleLine('description')).toBe(false);
    expect(isHtmlField('long_description') && isHtmlField('body_html')).toBe(true);
    expect(isHtmlField('description')).toBe(false);
  });

  it('reads a field of a type, with the server descriptors first', () => {
    expect(fieldOf('brand', 'quote_title')?.limit).toBe(120);
    expect(fieldOf('product', 'quote_title')).toBeUndefined();
    setDescriptors([
      { entity_type: 'category', fields: [{ name: 'description', limit: 800, html: false }] },
    ]);
    try {
      expect(limitOf('description', 'write', 'category')).toBe(800);
      // Unknown to the server's list: the defaults stay.
      expect(limitOf('description', 'write', 'brand')).toBe(500);
      expect(isSingleLine('description', 'category')).toBe(false);
      expect(isHtmlField('long_description', 'product')).toBe(true);
    } finally {
      setDescriptors(DEFAULT_DESCRIPTORS);
    }
  });
});
