/**
 * The homepage brand strip, as the admin explains it. Every rule comes from
 * the server (`strip_eligibility` and `strip_status` on each brand, computed
 * by `strip_statuses` from the storefront's own functions); this module only
 * picks tones, which tags to show and, for a strip being edited (not saved
 * yet), which chosen brands it will leave out.
 */
import type { StatusTone } from '@app/ui/statusTone';

import type { AdminBrand } from '@/api/brands';

export type BrandStripStatus = AdminBrand['strip_status'];
export type BrandStripEligibility = AdminBrand['strip_eligibility'];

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
 * Whether a brand row carries its strip tag. Not for `not_validated` /
 * `hidden` (the row already has that badge) nor `no_live_strip` (one notice
 * for the whole page says no strip is published).
 */
export function showsStripTag(status: BrandStripStatus): boolean {
  return status !== 'not_validated' && status !== 'hidden' && status !== 'no_live_strip';
}

/**
 * For the brands chosen in a manual strip, in their order, why each will
 * be left out (`null`: it shows): the server's eligibility, then the
 * strip's limit counted over the eligible ones (as `strip_brands` does).
 * A brand the list does not know (deleted) is skipped, as on the server.
 */
export function chosenBrandIssues(
  chosen: readonly { id: string }[],
  eligibilityOf: (id: string) => BrandStripEligibility | undefined,
  limit: number,
): (BrandStripStatus | null)[] {
  let shown = 0;
  return chosen.map(({ id }) => {
    const eligibility = eligibilityOf(id);
    if (eligibility === undefined) return null;
    if (eligibility !== 'ok') return eligibility;
    shown += 1;
    return shown > limit ? 'beyond_limit' : null;
  });
}
