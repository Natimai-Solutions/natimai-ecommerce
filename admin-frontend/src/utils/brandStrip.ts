/**
 * The homepage brand strip, as the admin explains it: the per-brand status
 * the server computes (`strip_status`, from the storefront's own rule) and
 * what flags a brand chosen by hand that the strip will leave out.
 */
import type { StatusTone } from '@app/ui/statusTone';

import type { AdminBrand } from '@/api/brands';

export type BrandStripStatus = AdminBrand['strip_status'];

/** Reasons that come from the brand sheet or its products: fixed on Brands. */
const SHEET_REASONS: readonly BrandStripStatus[] = [
  'not_validated',
  'hidden',
  'no_slug',
  'no_storefront_product',
];

/** Shown: ok; left out because of the brand itself: warn; else neutral. */
export function stripStatusTone(status: BrandStripStatus): StatusTone {
  if (status === 'shown') return 'ok';
  return SHEET_REASONS.includes(status) ? 'warn' : 'neutral';
}

/**
 * Why a brand chosen in a manual strip will not show, whatever the strip's
 * own settings (`null`: it can show). The same order as the server's.
 */
export function chosenBrandProblem(
  brand: Pick<AdminBrand, 'is_validated' | 'is_active' | 'slug' | 'storefront_product_count'>,
): BrandStripStatus | null {
  if (!brand.is_validated) return 'not_validated';
  if (!brand.is_active) return 'hidden';
  if (!brand.slug) return 'no_slug';
  if (!brand.storefront_product_count) return 'no_storefront_product';
  return null;
}
