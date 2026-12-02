/**
 * A base product sold as is (`variants_optional`) is published only with a
 * price of its own: at a fixed price of 0 the publication rules refuse it,
 * and its page — variants included — is not on the storefront. A product
 * sold on quote needs no price.
 */
export function baseProductUnpriced(form: {
  variants_optional: boolean;
  pricing_mode: string;
  base_price: string | number | null | undefined;
  sale_mode?: string;
}): boolean {
  if (!form.variants_optional || form.pricing_mode !== 'fixed') return false;
  if (form.sale_mode === 'quote') return false;
  const price = Number(form.base_price);
  return !Number.isFinite(price) || price <= 0;
}

/**
 * The notice under the « base product orderable » option. None while the
 * item is being created: it has no variants yet (they are added once it is
 * created) and its price is still to be typed, so the warning would greet
 * every new item; the option and its hint are enough there.
 */
export function variantsOptionalNotice(
  form: Parameters<typeof baseProductUnpriced>[0],
  isEdit: boolean,
): 'unpriced' | 'reminder' | null {
  if (!isEdit) return null;
  if (baseProductUnpriced(form)) return 'unpriced';
  return form.variants_optional ? 'reminder' : null;
}
