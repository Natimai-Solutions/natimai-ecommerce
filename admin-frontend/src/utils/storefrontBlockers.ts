/**
 * Why the storefront hides a product, as the API names it
 * (`ProductPublic.storefront_blockers`, the storefront's own gates).
 */

type Translate = (key: string) => string;

export const STOREFRONT_BLOCKERS = [
  'inactive',
  'not_enriched',
  'draft',
  'weight_missing',
  'customs_rate_unresolved',
  'fixed_price_missing',
  'currency_rate_missing',
  'parent_hidden',
] as const;

export type StorefrontBlocker = (typeof STOREFRONT_BLOCKERS)[number];

/** The reason in words, with what to do; an unknown code shows as it came. */
export function storefrontBlockerLabel(t: Translate, code: string): string {
  return (STOREFRONT_BLOCKERS as readonly string[]).includes(code)
    ? t(`products.blocker.${code}`)
    : code;
}
