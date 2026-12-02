import { labels } from '@/i18n/global';
import { api } from '@/boot/api';
import type { StatusTone } from '@app/ui/statusTone';

/** Where a request was made from (lot B): the cart, or a page (an article
 *  of the blog « Conseils » since blog lot 2). */
export type QuoteContext = 'cart' | 'brand' | 'product' | 'pack' | 'article';

/** The sources, in the order of the filter. */
export const QUOTE_CONTEXTS: readonly QuoteContext[] = ['cart', 'brand', 'product', 'pack', 'article'];

/** Cycle de vie d'une demande, aligné sur QuoteRequestStatus côté backend. */
export type QuoteRequestStatus =
  'requested' | 'email_failed' | 'in_progress' | 'quoted' | 'won' | 'lost' | 'cancelled';

export interface AdminQuoteRequestListItem {
  quote_request_id: string;
  created_at: string | null;
  email: string;
  full_name: string | null;
  phone: string | null;
  status: QuoteRequestStatus;
  /** Faux pour un visiteur non connecté — il n'a pas de compte à rappeler. */
  is_registered_customer: boolean;
  item_count: number;
  currency: string | null;
  subtotal_amount: string | null;
  handled_at: string | null;
  /** DEV-AAAA-NNNNN une fois le devis émis. */
  quote_number: string | null;
  /** Where it was made from and, for a page, what about (id and name). */
  context_type: QuoteContext;
  context_id: string | null;
  context_name: string | null;
  /** The storefront page it was made from (brand, product, configuration, article). */
  context_url?: string | null;
}

/** Une ligne du panier figé au moment de la demande. */
export interface QuoteRequestItem {
  product_name?: string | null;
  quantity?: string | null;
  unit_price?: string | null;
  line_total?: string | null;
  image_url?: string | null;
}

/** Une ligne du devis émis (ou proposée pour l'émission). */
export interface QuoteLine {
  product_id: string | null;
  product_name: string;
  quantity: number;
  unit_price: string;
  /** Mode d'import du prix demandé ; conservé jusqu'au panier du client. */
  import_service_level?: string | null;
  /**
   * Lecture seule (lignes proposées) : ce qui manque à l'article pour chiffrer
   * la livraison et la douane — `weight_missing`, `customs_rate_unresolved`.
   */
  logistics_warnings?: string[];
  /**
   * Lecture seule : pourquoi la ligne du catalogue ne pourrait pas être
   * commandée (`cart.product.has_variants` : choisir une déclinaison…).
   */
  order_blocker?: string | null;
}

export interface AdminQuoteRequestDetail extends AdminQuoteRequestListItem {
  shipping_address: string | null;
  notes: string | null;
  admin_comment: string | null;
  items: QuoteRequestItem[];
  quoted_at: string | null;
  valid_until: string | null;
  /** Commande créée depuis le devis (statut won). */
  order_id: string | null;
  /** Le devis émis, figé (lignes, livraison, totaux, message). */
  quote_snapshot: {
    lines: QuoteLine[];
    shipping_fee_amount: string;
    subtotal_amount: string;
    total_amount: string;
    customer_message: string;
    valid_until: string;
  } | null;
  /** Lignes pré-remplies : celles du devis émis, sinon le panier de la demande. */
  proposed_lines: QuoteLine[];
  /** Validité appliquée quand « valable jusqu'au » reste vide (réglage). */
  default_validity_days?: number;
}

export interface QuoteIssueBody {
  lines: QuoteLine[];
  shipping_fee_amount: string;
  valid_until?: string | null;
  customer_message?: string | null;
  send_email: boolean;
}

export interface QuoteIssueResponse extends AdminQuoteRequestDetail {
  email_sent: boolean;
}

/** Émettre (ou ré-émettre) le devis : numéro DEV, PDF, e-mail au client. */
export async function issueQuote(id: string, body: QuoteIssueBody): Promise<QuoteIssueResponse> {
  const { data } = await api.post<QuoteIssueResponse>(`/admin/quote-requests/${id}/issue`, body);
  return data;
}

/** An orderable article for a quote line, at the requester's price. */
export interface QuoteCatalogueItem {
  product_id: string;
  name: string;
  reference: string | null;
  image_url: string | null;
  unit_price: string;
  sale_mode: string;
}

/** Search the catalogue for a quote line: orderable articles only. */
export async function searchQuoteCatalogue(
  id: string,
  search: string,
): Promise<QuoteCatalogueItem[]> {
  const { data } = await api.get<QuoteCatalogueItem[]>(`/admin/quote-requests/${id}/catalogue`, {
    params: { search },
  });
  return data;
}

export async function downloadQuotePdf(id: string, quoteNumber: string | null): Promise<void> {
  const { data } = await api.get<Blob>(`/admin/quote-requests/${id}/pdf`, {
    responseType: 'blob',
  });
  const url = URL.createObjectURL(data);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${quoteNumber ?? 'devis'}.pdf`;
  link.click();
  URL.revokeObjectURL(url);
}

export interface QuoteRequestFilters {
  /** Where the requests were made from: the cart, a brand or a product page. */
  contextType?: QuoteContext | null;
  status?: QuoteRequestStatus | undefined;
  search?: string | undefined;
  openOnly?: boolean | undefined;
}

export async function listQuoteRequests(
  filters: QuoteRequestFilters = {},
): Promise<AdminQuoteRequestListItem[]> {
  const params: Record<string, string | boolean> = {};
  if (filters.status) params.status = filters.status;
  const search = filters.search?.trim();
  if (search) params.search = search;
  if (filters.openOnly) params.open_only = true;
  if (filters.contextType) params.context_type = filters.contextType;

  const { data } = await api.get<AdminQuoteRequestListItem[]>('/admin/quote-requests', {
    params,
  });
  return data;
}

export async function getQuoteRequest(id: string): Promise<AdminQuoteRequestDetail> {
  const { data } = await api.get<AdminQuoteRequestDetail>(`/admin/quote-requests/${id}`);
  return data;
}

export async function updateQuoteRequest(
  id: string,
  body: { status?: QuoteRequestStatus; admin_comment?: string },
): Promise<AdminQuoteRequestDetail> {
  const { data } = await api.patch<AdminQuoteRequestDetail>(`/admin/quote-requests/${id}`, body);
  return data;
}

const STATUS_LABELS: Record<QuoteRequestStatus, string> = labels({
  requested: 'api.quote_status.requested',
  email_failed: 'api.quote_status.email_failed',
  in_progress: 'api.quote_status.in_progress',
  quoted: 'api.quote_status.quoted',
  won: 'api.quote_status.won',
  lost: 'api.quote_status.lost',
  cancelled: 'api.quote_status.cancelled',
});

export function quoteStatusLabel(status: QuoteRequestStatus): string {
  return STATUS_LABELS[status] ?? status;
}

export function quoteStatusTone(status: QuoteRequestStatus): StatusTone {
  // `email_failed` en rouge : c'est la demande que personne n'a vue passer,
  // celle qu'il faut rattraper en priorité.
  if (status === 'email_failed') return 'danger';
  if (status === 'won') return 'ok';
  if (status === 'lost' || status === 'cancelled' || status === 'quoted') return 'neutral';
  return 'warn';
}

/** Statuts proposés dans le sélecteur de suivi. */
export const QUOTE_STATUS_OPTIONS: { label: string; value: QuoteRequestStatus }[] = (
  Object.keys(STATUS_LABELS) as QuoteRequestStatus[]
).map((value) => ({ label: STATUS_LABELS[value], value }));
