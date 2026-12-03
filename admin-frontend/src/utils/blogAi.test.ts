import { describe, expect, it } from 'vitest';

import {
  applySuggestion,
  canAsk,
  markKey,
  markedFields,
  proposedFields,
  warningTone,
  warningsFor,
} from './blogAi';

describe('blog assist helpers', () => {
  it('applies a suggestion to the first occurrence only', () => {
    expect(applySuggestion('<p>un test, un test</p>', 'un test', 'un essai')).toBe(
      '<p>un essai, un test</p>',
    );
    expect(applySuggestion('<p>autre</p>', 'un test', 'un essai')).toBeNull();
    expect(applySuggestion('texte', '', 'x')).toBeNull();
  });

  it('knows when a mode has something to work from', () => {
    expect(canAsk('outline', {}, '')).toBe(false);
    expect(canAsk('outline', {}, 'Guide NAS')).toBe(true);
    expect(canAsk('outline', { title: 'Titre' })).toBe(true);
    expect(canAsk('summary', { title: 'Titre', body_html: '<p> </p>' })).toBe(false);
    expect(canAsk('proofread', { body_html: '<p>Texte</p>' })).toBe(true);
    expect(canAsk('translate', { excerpt: 'Chapeau' })).toBe(true);
    expect(canAsk('translate', {})).toBe(false);
  });

  it('sorts the warnings by field and suggestion', () => {
    const warnings = [
      { field: 'excerpt', code: 'price', blocking: true },
      { field: 'suggestion:1', code: 'contact', blocking: true },
      { field: 'excerpt', code: 'unsupported_claim', blocking: false },
    ];
    expect(warningsFor(warnings, 'excerpt').map((w) => w.code)).toEqual([
      'price',
      'unsupported_claim',
    ]);
    expect(warningsFor(warnings, 1).map((w) => w.code)).toEqual(['contact']);
    expect(warningsFor(warnings, 0)).toEqual([]);
    expect(warningTone(warnings[0]!)).toBe('danger');
    expect(warningTone(warnings[2]!)).toBe('warn');
  });

  it('marks generated fields per language, in form order', () => {
    const marks = new Set([
      markKey('fr', 'seo_title'),
      markKey('fr', 'excerpt'),
      markKey('en', 'title'),
    ]);
    expect(markedFields(marks, 'fr')).toEqual(['excerpt', 'seo_title']);
    expect(markedFields(marks, 'en')).toEqual(['title']);
  });

  it('keeps the known proposed fields only', () => {
    expect(proposedFields({ seo_title: 'SEO', slug: 'x', title: ' ', excerpt: 'Ch' })).toEqual([
      'excerpt',
      'seo_title',
    ]);
    expect(proposedFields(null)).toEqual([]);
  });
});
