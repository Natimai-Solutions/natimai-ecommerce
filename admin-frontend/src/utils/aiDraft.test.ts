import { describe, expect, it } from 'vitest';

import {
  acceptPayload,
  asText,
  canAccept,
  initialReviews,
  isBlocked,
  isSingleLine,
  overLimit,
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
});
