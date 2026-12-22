import { labels } from '@/i18n/global';
import { http } from '@/boot/api';
import type { components } from '@app/api-types';

/** A customer's loyalty points: balance, value, ledger and rules. */
export type LoyaltyAccount = components['schemas']['LoyaltyAccount'];
export type LoyaltyEntry = components['schemas']['LoyaltyEntryPublic'];

export const LOYALTY_KIND_LABELS: Record<string, string> = labels({
  earn: 'api.loyalty_kind.earn',
  convert: 'api.loyalty_kind.convert',
  revoke: 'api.loyalty_kind.revoke',
  adjust: 'api.loyalty_kind.adjust',
});

export async function getUserLoyalty(userId: string): Promise<LoyaltyAccount> {
  return http.get<LoyaltyAccount>(`/admin/users/${userId}/loyalty`);
}

/** Positive points = bonus, negative = taken back; the reason is required. */
export async function adjustLoyalty(
  userId: string,
  payload: { points: number; reason: string; order_id?: string | null },
): Promise<LoyaltyAccount> {
  return http.post<LoyaltyAccount>(`/admin/users/${userId}/loyalty`, payload);
}
