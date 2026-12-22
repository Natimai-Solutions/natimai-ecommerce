import type { components } from '@app/api-types';
import type { Page } from '@app/api-client';
import { http } from '@/boot/api';

/** Invoice metadata as returned by `GET /admin/invoices` (`InvoicePublic`). */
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

export async function listInvoices(params?: {
  fiscal_year?: number;
  skip?: number;
  limit?: number;
}): Promise<Page<Invoice>> {
  return http.page<Invoice>('/admin/invoices', { params });
}

export async function downloadInvoicePdf(invoice: Invoice): Promise<void> {
  await http.download(`/admin/invoices/${invoice.id}/pdf`, `${invoice.invoice_number}.pdf`);
}

/** Accounting export (CSV), optionally restricted to one fiscal year. */
export async function downloadInvoicesCsv(fiscalYear: number | null): Promise<void> {
  const filename = fiscalYear ? `factures-${fiscalYear}.csv` : 'factures.csv';
  await http.download('/admin/invoices/export.csv', filename, {
    params: fiscalYear ? { fiscal_year: fiscalYear } : undefined,
  });
}

export type IntegrityReport = components['schemas']['IntegrityReportPublic'];

/** Recompute the integrity chain of every invoice and credit note. */
export async function checkInvoicesIntegrity(): Promise<IntegrityReport> {
  return http.get<IntegrityReport>('/admin/invoices/integrity');
}
