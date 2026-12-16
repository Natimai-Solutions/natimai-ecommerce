import { http } from '@/boot/api';
import type { CartDetailPublic } from '@/api/cart';

/** A quote request / issued quote of the customer (`MyQuoteItem`). */
export interface MyQuote {
  id: string;
  /** DEV-AAAA-NNNNN once issued, null while the request is being handled. */
  quote_number: string | null;
  status: string;
  created_at: string | null;
  quoted_at: string | null;
  valid_until: string | null;
  currency: string | null;
  total_amount: string | null;
  /** The order created from the quote, once ordered. */
  order_id: string | null;
  /** Issued, in date, not converted, made of catalogue products. */
  can_order: boolean;
  /** Sales conversation about this request (messaging), if any. */
  conversation_id?: string | null;
}

export async function listMyQuotes(): Promise<MyQuote[]> {
  return http.get<MyQuote[]>('/cart/quote-requests/me');
}

export async function downloadMyQuotePdf(quote: MyQuote): Promise<void> {
  await http.download(
    `/cart/quote-requests/me/${quote.id}/pdf`,
    `${quote.quote_number ?? 'devis'}.pdf`,
  );
}

/** Load the quote into the backend cart at the quoted prices. */
export async function acceptMyQuote(quoteId: string): Promise<CartDetailPublic> {
  return http.post<CartDetailPublic>(`/cart/quote-requests/me/${quoteId}/accept`);
}
