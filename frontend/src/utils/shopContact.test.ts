import { describe, expect, it } from 'vitest';

import { shopContactLink } from './shopContact';

describe('reaching the shop without quotes nor messaging', () => {
  it('prefers the contact e-mail, with the subject', () => {
    expect(shopContactLink('contact@shop.pf', '40 50 60 70', 'Baie 42U')).toEqual({
      kind: 'mail',
      href: 'mailto:contact@shop.pf?subject=Baie%2042U',
    });
  });

  it('falls back to the contact phone', () => {
    expect(shopContactLink('', '+689 40 50 60 70')).toEqual({
      kind: 'phone',
      href: 'tel:+68940506070',
      phone: '+689 40 50 60 70',
    });
  });

  it('ignores the placeholders of a value never typed', () => {
    expect(
      shopContactLink('[À COMPLÉTER : email de contact]', '[À COMPLÉTER : téléphone]'),
    ).toBeNull();
    expect(shopContactLink('', '  ')).toBeNull();
    expect(shopContactLink(null, 'n/a')).toBeNull();
  });
});
