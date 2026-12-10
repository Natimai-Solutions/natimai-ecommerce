import { http } from '@/boot/api';
import type { StoreCreditBalance } from '@/api/storeCredit';

/**
 * Turn a gift card or voucher code into store credit (R8 / confort). The
 * balance comes back, ready to be spent at checkout.
 */
export async function redeemGiftCard(code: string): Promise<StoreCreditBalance> {
  return http.post<StoreCreditBalance>('/gift-cards/redeem', { code });
}
