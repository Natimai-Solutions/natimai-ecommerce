import { http } from '@/boot/api';

/** Invoice metadata as returned by `GET /invoices/me` (`InvoicePublic`). */
export interface Invoice {
  id: string;
  invoice_number: string;
  fiscal_year: number;
  order_id: string;
  issued_at: string;
  currency: string;
  total_excl_tax: string;
  total_tax: string;
  total_incl_tax: string;
  /** Human-readable order reference (CMD-2026-00042), null for pre-M5 orders. */
  order_number: string | null;
}

const PAGE_SIZE = 50;
const MAX_INVOICES = 1000;

/** Invoices issued for the authenticated customer, most recent first. */
export async function listMyInvoices(): Promise<Invoice[]> {
  // Page by page: the first 50 only left older orders without their invoice
  // in « Mes commandes » (audit 2026-11).
  const all: Invoice[] = [];
  for (let skip = 0; skip < MAX_INVOICES; skip += PAGE_SIZE) {
    const rows = await http.list<Invoice>('/invoices/me', { params: { skip, limit: PAGE_SIZE } });
    all.push(...rows);
    if (rows.length < PAGE_SIZE) break;
  }
  return all;
}

/**
 * The invoice of one of my orders, or null when none is issued yet (audit
 * 2026-11: the page used to search the 50 latest invoices for it).
 */
export async function getMyInvoiceForOrder(orderId: string): Promise<Invoice | null> {
  return http.getOrNull<Invoice>(`/invoices/me/by-order/${orderId}`);
}

/** Download an invoice PDF and hand it to the browser as a file. */
export async function downloadInvoicePdf(invoice: Invoice): Promise<void> {
  await http.download(`/invoices/me/${invoice.id}/pdf`, `${invoice.invoice_number}.pdf`);
}
