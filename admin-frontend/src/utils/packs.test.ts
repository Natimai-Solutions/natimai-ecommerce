import { describe, expect, it } from 'vitest';

import en from '../i18n/en';
import fr from '../i18n/fr';
import { packProductLabel } from './packs';

/** The vue-i18n named interpolation, enough for these messages. */
function render(message: string) {
  return (values: Record<string, string>) =>
    message.replace(/\{(\w+)\}/g, (_, key: string) => values[key] ?? '');
}

describe('packProductLabel', () => {
  it('names a variant by its parent and option values', () => {
    const variant = {
      product_name: 'PC bureau — 8 Go',
      parent_name: 'PC bureau',
      variant_options: { Mémoire: '8 Go', Couleur: ' Noir ' },
    };
    expect(packProductLabel(variant, render(fr.packs.variant_label))).toBe(
      'PC bureau — 8 Go / Noir (déclinaison)',
    );
    expect(packProductLabel(variant, render(en.packs.variant_label))).toBe(
      'PC bureau — 8 Go / Noir (variant)',
    );
  });

  it("falls back to the variant's own name without option values", () => {
    const variant = { product_name: 'PC 8 Go', parent_name: 'PC', variant_options: { a: ' ' } };
    expect(packProductLabel(variant, render(fr.packs.variant_label))).toBe(
      'PC — PC 8 Go (déclinaison)',
    );
  });

  it('keeps the name of a product that is no variant', () => {
    const product = { product_name: 'NAS 4 baies', parent_name: null, variant_options: null };
    expect(packProductLabel(product, render(fr.packs.variant_label))).toBe('NAS 4 baies');
  });
});
