import { describe, expect, it } from 'vitest';
import en from '../i18n/en';
import fr from '../i18n/fr';
import { STOREFRONT_BLOCKERS, storefrontBlockerLabel } from './storefrontBlockers';

describe('storefrontBlockerLabel', () => {
  it('names every reason the API sends, in both languages', () => {
    for (const messages of [fr, en]) {
      const blocker = (messages.products as { blocker: Record<string, string> }).blocker;
      for (const code of STOREFRONT_BLOCKERS) {
        expect(blocker[code], code).toBeTruthy();
      }
    }
  });

  it('translates a known code and shows an unknown one as it came', () => {
    const t = (key: string) => `[${key}]`;
    expect(storefrontBlockerLabel(t, 'weight_missing')).toBe('[products.blocker.weight_missing]');
    expect(storefrontBlockerLabel(t, 'something_new')).toBe('something_new');
  });
});
