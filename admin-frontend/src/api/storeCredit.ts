import { labels } from '@/i18n/global';
import { http } from '@/boot/api';

export interface StoreCreditEntry {
  id: string;
  /** Signed: positive grant, negative use or revocation. */
  amount: string;
  currency: string;
  /** grant | use | revoke */
  kind: string;
  reason: string | null;
  order_id: string | null;
  created_at: string | null;
}

export interface StoreCreditBalance {
  user_id: string;
  currency: string;
  balance: string;
  entries: StoreCreditEntry[];
}

export const STORE_CREDIT_KIND_LABELS: Record<string, string> = labels({
  grant: 'api.store_credit_kind.grant',
  use: 'api.store_credit_kind.use',
  revoke: 'api.store_credit_kind.revoke',
});

export async function getUserStoreCredit(userId: string): Promise<StoreCreditBalance> {
  return http.get<StoreCreditBalance>(`/admin/users/${userId}/store-credit`);
}

/** Positive amount = grant, negative = take back; the reason is required. */
export async function grantStoreCredit(
  userId: string,
  payload: { amount: string; reason: string; order_id?: string | null },
): Promise<StoreCreditBalance> {
  return http.post<StoreCreditBalance>(`/admin/users/${userId}/store-credit`, payload);
}
