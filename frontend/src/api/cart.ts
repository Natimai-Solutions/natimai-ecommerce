import type { components } from '@app/api-types';
import { api } from '@/boot/api';

export type CartDetailPublic = components['schemas']['CartDetailPublic'];
type CartItemAddRequest = components['schemas']['CartItemAddRequest'];
type CartItemQuantityUpdateRequest = components['schemas']['CartItemQuantityUpdateRequest'];
type CartReplaceRequest = components['schemas']['CartReplaceRequest'];
type QuoteRequestSubmit = components['schemas']['QuoteRequestSubmit'];
type QuoteRequestResponse = components['schemas']['QuoteRequestResponse'];
export type DirectQuoteRequestSubmit = components['schemas']['DirectQuoteRequestSubmit'];
// The generated schema lags the backend additions for the single-payment flow
// (payment_method_id/return_url on the request; provider fields on the response).
// Omit the fields we widen so these overrides win over the generated (narrower)
// declarations instead of being intersected with them.
type CheckoutRequest = Omit<
  components['schemas']['CheckoutRequest'],
  'payment_method_id' | 'return_url' | 'delivery_type'
> & {
  /** Initiate this method's provider in the same call (single-payment flow). */
  payment_method_id?: string | null;
  return_url?: string | null;
  /** Last-leg delivery mode: pickup | home_delivery | air_freight. */
  delivery_type?: string | null;
  /** Pickup point chosen when the pickup mode offers several. */
  pickup_place_id?: string | null;
  /** Id of the saved shipping address to link (avoids duplicate creation). */
  shipping_address_id?: string | null;
  /** Promo code validated server-side (the one the quote accepted). */
  discount_code?: string | null;
  /** full | deposit (see DepositTerms). */
  payment_plan?: string | null;
  /** Order an issued quote at its prices and delivery fee. */
  quote_request_id?: string | null;
  /** Spend the customer's store credit on the amount due now. */
  use_store_credit?: boolean;
};
type CheckoutResponse = components['schemas']['CheckoutResponse'] & {
  provider_code?: string | null;
  provider_reference?: string | null;
  form_token?: string | null;
  server_url?: string | null;
  public_key?: string | null;
  redirect_url?: string | null;
  instructions?: string | null;
};

export interface GuestQuoteRequestItem {
  product_id?: string | null;
  product_name: string;
  product_image_url?: string | null;
  quantity: number;
  unit_price: string;
  line_total: string;
  /** Import mode the price was computed on, carried into the quote. */
  import_service_level?: string | null;
}

export interface GuestQuoteRequestSubmit {
  customer_email: string;
  customer_name?: string | null;
  customer_phone?: string | null;
  shipping_address?: string | null;
  notes?: string | null;
  currency?: string;
  items: GuestQuoteRequestItem[];
}

export interface GuestQuoteRequestResponse {
  email_delivered: boolean;
  message: string;
}

export type ImportMode = components['schemas']['ImportModePublic'];

/** The import modes the cart can be priced on, the default one first. */
export async function listImportModes(): Promise<ImportMode[]> {
  const { data } = await api.get<ImportMode[]>('/cart/import-modes');
  return data;
}

export async function getMyCart(): Promise<CartDetailPublic> {
  const { data } = await api.get<CartDetailPublic>('/cart/me');
  return data;
}

export async function addCartItem(payload: CartItemAddRequest): Promise<CartDetailPublic> {
  const { data } = await api.post<CartDetailPublic>('/cart/items', payload);
  return data;
}

export async function updateCartItemQuantity(
  itemId: string,
  payload: CartItemQuantityUpdateRequest,
): Promise<CartDetailPublic> {
  const { data } = await api.patch<CartDetailPublic>(`/cart/items/${itemId}`, payload);
  return data;
}

export async function removeCartItem(itemId: string): Promise<CartDetailPublic> {
  const { data } = await api.delete<CartDetailPublic>(`/cart/items/${itemId}`);
  return data;
}

/**
 * Install the whole cart content in one transaction.
 *
 * Replaces the old clear-then-add-each-line sequence, which was not atomic:
 * a failure midway left a truncated backend cart that the checkout then
 * ordered as if it were complete.
 */
export async function replaceMyCartItems(payload: CartReplaceRequest): Promise<CartDetailPublic> {
  const { data } = await api.put<CartDetailPublic>('/cart/items', payload);
  return data;
}

export async function clearMyCart(): Promise<CartDetailPublic> {
  const { data } = await api.delete<CartDetailPublic>('/cart/items');
  return data;
}

// --- Visitor's server cart (R8 / U9) --------------------------------------- //

/** Header carrying the visitor's cart token (`GuestCartToken` on the API). */
export const CART_TOKEN_HEADER = 'X-Cart-Token';

function guestHeaders(token: string): Record<string, string> {
  return { [CART_TOKEN_HEADER]: token };
}

export async function getGuestCart(token: string): Promise<CartDetailPublic> {
  const { data } = await api.get<CartDetailPublic>('/cart/guest', { headers: guestHeaders(token) });
  return data;
}

/** Mirror the visitor's browser cart into their server cart (whole content). */
export async function replaceGuestCartItems(
  token: string,
  payload: CartReplaceRequest,
): Promise<CartDetailPublic> {
  const { data } = await api.put<CartDetailPublic>('/cart/guest/items', payload, {
    headers: guestHeaders(token),
  });
  return data;
}

export async function clearGuestCart(token: string): Promise<CartDetailPublic> {
  const { data } = await api.delete<CartDetailPublic>('/cart/guest/items', {
    headers: guestHeaders(token),
  });
  return data;
}

/** Keep on the visitor's cart the e-mail they typed (stock alert, quote). */
export async function attachGuestCartEmail(token: string, email: string): Promise<void> {
  await api.patch('/cart/guest', { email }, { headers: guestHeaders(token) });
}

/** « Re-commander » : the articles of a past order go back into the cart. */
export interface ReorderResult {
  cart: CartDetailPublic;
  added: number;
  /** Articles of the order no longer sold. */
  skipped: number;
}

export async function reorderIntoCart(orderId: string): Promise<ReorderResult> {
  const { data } = await api.post<ReorderResult>(`/cart/reorder/${orderId}`);
  return data;
}

/** Fold the visitor's cart into the account's at sign-in; returns the merged cart. */
export async function mergeGuestCart(token: string): Promise<CartDetailPublic> {
  const { data } = await api.post<CartDetailPublic>('/cart/merge', null, {
    headers: guestHeaders(token),
  });
  return data;
}

/**
 * Turn the authenticated user's backend cart into an order (creates the order +
 * order lines + a pending payment, and empties the backend cart). The storefront
 * cart is client-side, so its items must be synced to the backend first.
 */
export async function checkoutMyCart(payload: CheckoutRequest): Promise<CheckoutResponse> {
  const { data } = await api.post<CheckoutResponse>('/cart/checkout', payload);
  return data;
}

/** Where the customer collects a pickup delivery (the route's destination place). */
export interface PickupPlaceInfo {
  place_id: string;
  name: string;
  address_line1: string | null;
  address_line2: string | null;
  postal_code: string | null;
  city: string | null;
  country: string | null;
}

export interface LastLegOption {
  delivery_type: string;
  /** Customer-facing label (route's customer_label); falls back to the mode key. */
  label: string | null;
  amount: string;
  currency: string;
  /** The delivery mode's own delay (last leg). */
  eta_days: number | null;
  /** The whole order with this mode: the slowest line (local stock: the
   * mode's delay only; supplier: its lead time + import transit + the mode). */
  order_eta_days?: number | null;
  route_name: string | null;
  /** Pickup modes only: the place (and its address) shown to the customer. */
  pickup_place?: PickupPlaceInfo | null;
}
interface LastLegOptionsResponse {
  currency: string;
  options: LastLegOption[];
  /** Frais de dédouanement facturés une fois par expédition ('0' si aucun). */
  customs_declaration_fee: string;
}

/** Priced last-leg delivery options for the current cart (shown at checkout).
 *
 * `addressId` filters the modes to those serving the address' destination
 * (île → archipel → pays) — always-available modes (retrait boutique) are
 * returned in every case.
 */
export async function getLastLegOptions(
  addressId?: string | null,
  placeId?: string | null,
): Promise<LastLegOptionsResponse> {
  const params: Record<string, string> = {};
  if (addressId) params.address_id = addressId;
  else if (placeId) params.place_id = placeId;
  const { data } = await api.get<LastLegOptionsResponse>('/cart/me/last-leg-options', {
    params,
  });
  return data;
}

/** The same priced options for a visitor's cart, to the island they picked. */
export async function getGuestLastLegOptions(
  token: string,
  placeId: string | null,
): Promise<LastLegOptionsResponse> {
  const { data } = await api.get<LastLegOptionsResponse>('/cart/guest/last-leg-options', {
    params: placeId ? { place_id: placeId } : {},
    headers: guestHeaders(token),
  });
  return data;
}

/** The delivery price of one product to an island, from its page (no cart).
 * `serviceLevel`: the import mode picked on the page (its transit counts in
 * the delay); the default route when null. */
export async function estimateProductShipping(
  productId: string,
  placeId: string,
  quantity = 1,
  serviceLevel: string | null = null,
): Promise<LastLegOptionsResponse> {
  const { data } = await api.get<LastLegOptionsResponse>(`/cart/estimate/product/${productId}`, {
    params: {
      place_id: placeId,
      quantity,
      ...(serviceLevel ? { service_level: serviceLevel } : {}),
    },
  });
  return data;
}

export type { LastLegOptionsResponse };

/** Deposit part of a quote / checkout response (`DepositTerms`). */
export interface DepositTerms {
  /** full | deposit — the plan the backend settled on. */
  payment_plan: string;
  deposit_available: boolean;
  deposit_required: boolean;
  deposit_pct: string | null;
  deposit_fee_amount: string;
  /** Charged now on a deposit order. */
  deposit_amount: string;
  /** Asked for at reception. */
  balance_amount: string;
  /** Store credit (« avoir ») : the customer's balance, what this checkout spends, what is left to charge. */
  store_credit_available: string;
  store_credit_applied: string;
  amount_due_now: string;
}

export interface CheckoutQuote extends DepositTerms {
  currency: string;
  subtotal_amount: string;
  /** Livraison (tronçon choisi) + frais de dédouanement. */
  shipping_fee_amount: string;
  customs_declaration_fee: string;
  payment_fee_amount: string;
  total_fees_amount: string;
  /** Montant qui sera débité — la seule source de vérité du récapitulatif. */
  total_amount: string;
  delivery_type: string | null;
  shipping_eta_days: number | null;
  free_shipping_applied: boolean;
  /** Code promo appliqué (normalisé), sa remise et son libellé. */
  discount_code?: string | null;
  discount_amount?: string;
  discount_label?: string | null;
  /** Pourquoi le code saisi n'a pas été appliqué (le devis reste valide sans lui) :
   * texte anglais de repli, et le code de la raison à traduire avec ses valeurs. */
  discount_error?: string | null;
  discount_error_code?: string | null;
  discount_error_details?: Record<string, string> | null;
  /** Configurations held whole (lot D2): their discount is in discount_amount,
   * each with what it really takes off (lines a promo code wins excluded). */
  packs?: components['schemas']['CheckoutPackDiscount'][];
  /** The configurations' part of discount_amount; the rest is the code's. */
  pack_discount_amount?: string;
  /** Why a valid code is not used (« overridden_by_configuration »), to translate. */
  discount_notice_code?: string | null;
}

/** What POST /cart/checkout will bill for the backend cart and these choices.
 *
 * Same computation as the checkout: the recap shows the amount debited. The
 * backend cart must be in sync (see replaceMyCartItems) for the quote to
 * cover the storefront cart.
 */
export async function getCheckoutQuote(params: {
  addressId?: string | null;
  deliveryType?: string | null;
  pickupPlaceId?: string | null;
  paymentMethodId?: string | null;
  discountCode?: string | null;
  paymentPlan?: string | null;
  quoteRequestId?: string | null;
  useStoreCredit?: boolean;
}): Promise<CheckoutQuote> {
  const query: Record<string, string> = {};
  if (params.addressId) query.address_id = params.addressId;
  if (params.deliveryType) query.delivery_type = params.deliveryType;
  if (params.pickupPlaceId) query.pickup_place_id = params.pickupPlaceId;
  if (params.paymentMethodId) query.payment_method_id = params.paymentMethodId;
  if (params.discountCode) query.discount_code = params.discountCode;
  if (params.paymentPlan) query.payment_plan = params.paymentPlan;
  if (params.quoteRequestId) query.quote_request_id = params.quoteRequestId;
  if (params.useStoreCredit) query.use_store_credit = 'true';
  const { data } = await api.get<CheckoutQuote>('/cart/me/checkout-quote', { params: query });
  return data;
}

export async function createQuoteRequest(
  payload: QuoteRequestSubmit,
): Promise<QuoteRequestResponse> {
  const { data } = await api.post<QuoteRequestResponse>('/cart/quote-request', payload);
  return data;
}

/**
 * A quote request from a brand, product or configuration page, without a
 * cart (signed in or not). `headers` carries the captcha token of a visitor.
 */
export async function createDirectQuoteRequest(
  payload: DirectQuoteRequestSubmit,
  headers: Record<string, string> = {},
): Promise<QuoteRequestResponse> {
  const { data } = await api.post<QuoteRequestResponse>('/cart/quote-request/direct', payload, {
    headers,
  });
  return data;
}

/** A public form: `headers` carries the captcha token when the shop has one. */
export async function createGuestQuoteRequest(
  payload: GuestQuoteRequestSubmit,
  headers: Record<string, string> = {},
): Promise<GuestQuoteRequestResponse> {
  const { data } = await api.post<GuestQuoteRequestResponse>('/cart/guest-quote-request', payload, {
    headers,
  });
  return data;
}
