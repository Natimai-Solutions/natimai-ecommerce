import { describe, expect, it } from 'vitest';
import { createI18n } from 'vue-i18n';

import en from '@/i18n/en';
import fr from '@/i18n/fr';

import { resolutionNote } from './supplierTexts';

function translator(locale: 'fr' | 'en') {
  const i18n = createI18n({ legacy: false, locale, messages: { fr, en } });
  const t = (key: string, named: Record<string, unknown> = {}) => i18n.global.t(key, named);
  const te = (key: string) => i18n.global.te(key);
  return [t, te] as const;
}

describe('resolutionNote', () => {
  const [t, te] = translator('fr');

  it('words the reason in the interface language, never the API text', () => {
    const row = {
      reason: 'ambiguous',
      reason_details: { candidates: 'A-1 (x), A-2 (y)' },
      message: 'Several candidate products: A-1 (x), A-2 (y).',
    };
    expect(resolutionNote(row, t, te)).toBe('plusieurs articles candidats : A-1 (x), A-2 (y)');
  });

  it('words the minimums the row was judged on', () => {
    const row = {
      reason: 'below_threshold',
      reason_details: { min_quantity: '5', min_price: '10' },
      message: 'Below the minimum (quantity < 5 or price < 10): not created.',
    };
    expect(resolutionNote(row, t, te)).toBe(
      'sous le seuil (quantité < 5 ou prix < 10) : non créée',
    );
    const [tEn, teEn] = translator('en');
    const hidden = {
      ...row,
      reason: 'below_threshold_hidden',
      reason_details: { min_price: '10' },
    };
    expect(resolutionNote(hidden, tEn, teEn)).toBe(
      'below the minimum (price < 10): updated, then taken off the storefront',
    );
  });

  it('falls back to the English text for an unknown reason, and to nothing', () => {
    const unknown = { reason: 'from_the_future', reason_details: {}, message: 'New reason.' };
    expect(resolutionNote(unknown, t, te)).toBe('New reason.');
    expect(resolutionNote({ reason: null, reason_details: {}, message: null }, t, te)).toBeNull();
  });
});
