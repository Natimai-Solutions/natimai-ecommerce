import { http } from '@/boot/api';

export interface TaxRate {
  id: string;
  code: string;
  label: string;
  rate_pct: string;
  territory_code: string;
  valid_from: string;
  valid_until: string | null;
}

export interface TaxRateCreate {
  code: string;
  label: string;
  rate_pct: string;
  territory_code: string;
  valid_from: string;
  valid_until?: string | null;
}

export async function listTaxRates(params?: {
  territory_code?: string;
  valid?: boolean;
}): Promise<TaxRate[]> {
  return http.list<TaxRate>('/admin/tax-rates', { params });
}

export async function createTaxRate(payload: TaxRateCreate): Promise<TaxRate> {
  return http.post<TaxRate>('/admin/tax-rates', payload);
}

/** Only `label` and `valid_until` are mutable on an existing rate. */
export async function updateTaxRate(
  id: string,
  payload: { label?: string; valid_until?: string | null },
): Promise<TaxRate> {
  return http.put<TaxRate>(`/admin/tax-rates/${id}`, payload);
}

// --- Shop choices: default rate and fees rate --------------------------------

/** Rate codes applied by default and to fees, with today's rate of each. */
export interface TaxSettings {
  default_code: string;
  fees_code: string;
  default_rate: TaxRate | null;
  fees_rate: TaxRate | null;
  territory_code: string;
}

export async function getTaxSettings(): Promise<TaxSettings> {
  return http.get<TaxSettings>('/admin/tax-settings');
}

export async function updateTaxSettings(payload: {
  default_code: string;
  fees_code: string;
}): Promise<TaxSettings> {
  return http.put<TaxSettings>('/admin/tax-settings', payload);
}

/** Default tax rate of a category (`null` = the shop's default rate). */
export async function setCategoryTaxRate(
  categoryId: string,
  taxRateId: string | null,
): Promise<void> {
  await http.put(`/admin/categories/${categoryId}/tax-rate`, { tax_rate_id: taxRateId });
}

// --- Customs (CAF price input, resolved product → category) -----------------

export interface CategoryPublicationRow {
  category_id: string | null;
  category_name: string | null;
  default_customs_rate_pct: string | null;
  default_tax_rate_id: string | null;
  product_count: number;
  blocked_count: number;
}

export interface PublicationReport {
  enriched_count: number;
  publishable_count: number;
  blocked_customs_rate_unresolved: number;
  blocked_weight_missing: number;
  categories: CategoryPublicationRow[];
}

export async function getPublicationReport(): Promise<PublicationReport> {
  return http.get<PublicationReport>('/admin/catalog/publication-report');
}

/** `null` clears the rate; products then resolve nothing and stay unpublished. */
export async function setCategoryCustomsRate(
  categoryId: string,
  customsRatePct: string | null,
): Promise<void> {
  await http.put(`/admin/categories/${categoryId}/customs-rate`, {
    customs_rate_pct: customsRatePct,
  });
}
