import { api } from '@/boot/api';

/** Order summary as returned by `GET /orders/me` (`OrderPublic`). */
export interface Order {
  id: string;
  user_id: string;
  order_status_id: string;
  /** Human-readable reference (CMD-2026-00042). Null for orders placed before M5. */
  order_number: string | null;
  /** Human-readable status name (Pending / AwaitingPayment / Paid / PaymentFailed…). */
  order_status_name: string | null;
  total_amount: string;
  /** Billing currency frozen at checkout (null on orders placed before it existed). */
  currency: string | null;
  subtotal_amount: string;
  shipping_fee_amount: string;
  payment_fee_amount: string;
  total_fees_amount: string;
  /** Code promo appliqué au checkout et remise déduite des articles. */
  discount_code?: string | null;
  /** Total discount: the code's part plus the configurations' part. */
  discount_amount?: string;
  /** The configurations' part of discount_amount (lot D2). */
  pack_discount_amount?: string;
  /** Configurations bought whole, named in the customer's language. */
  pack_discounts?: { name: string; times: number; amount: string }[] | null;
  shipping_address: string | null;
  /** Who receives the parcel and their phone (orders since 18/11/2026). */
  shipping_recipient?: string | null;
  shipping_phone?: string | null;
  /** Last-leg delivery mode chosen at checkout: pickup | home_delivery | air_freight. */
  delivery_type: string | null;
  /** Grouped departure the order is attached to (null = classic order). */
  grouped_departure_id: string | null;
  notes: string | null;
  created_at: string | null;
  /** Deposit order (« acompte ») : full | deposit, amounts and balance state. */
  payment_plan: string;
  deposit_amount: string;
  deposit_fee_amount: string;
  balance_amount: string;
  /** The balance has been asked for (goods received) and is not paid yet. */
  balance_due: boolean;
  balance_requested_at: string | null;
  balance_paid_at: string | null;
}

/** One shipping segment of an order (`ShippingRouteTrackingPublic`). */
export interface OrderTrackingSegment {
  id: string;
  order_id: string;
  route_id: string;
  status_id: string;
  sequence_order: number;
  tracking_ref: string | null;
  estimated_delivery: string | null;
  last_status_update: string | null;
  selected_at: string | null;
  consolidation_id: string | null;
  notes: string | null;
  /** Leg details for display, e.g. "France → Papeete (avion)". */
  from_place_name: string | null;
  to_place_name: string | null;
  mode: string | null;
  route_label: string | null;
  /** External carrier name + clickable tracking link (null when self-managed). */
  carrier_name: string | null;
  tracking_url: string | null;
}

/** Consolidation grouping (`ShippingRouteTrackingConsolidationPublic`). */
export interface OrderConsolidation {
  id: string;
  name: string;
  consolidation_code: string;
  status_id: string;
}

/** Aggregated tracking view (`CustomerOrderTrackingResponse`). */
export interface OrderTracking {
  order_id: string;
  trackings: OrderTrackingSegment[];
  current_route_sequence: number | null;
  /** Status code of the relevant segment, or `"unknown"`. */
  overall_status: string;
  /** e.g. `supplier_delay` | `parcel_split` | `segment_failure`. */
  exception_scenarios: string[];
  consolidations: OrderConsolidation[];
}

/** One order for its detail page (`MyOrderDetail`): adds the payment method. */
export interface OrderDetail extends Order {
  payment_method_name: string | null;
  /** A transfer / cheque / cash payment announced and still waiting. */
  pending_manual_method_name?: string | null;
  pending_manual_amount?: string | null;
  /** Money already received (instalments included) and what is left to pay. */
  amount_paid?: string;
  amount_due?: string;
  /** « Annuler la commande » is offered: nothing paid yet. */
  can_cancel?: boolean;
  /** « Retourner un article » is offered: the returns module is on and a return reason is open. */
  can_return?: boolean;
  /**
   * What the customer can pay online right now: `full` or `deposit` for an
   * order still unpaid (refused card, abandoned PayPal…), `balance` once the
   * balance of a deposit order is asked for. Null: nothing to pay.
   */
  pay_now_kind?: 'full' | 'deposit' | 'balance' | null;
  pay_now_amount?: string;
  /** The method chosen at checkout: the order's fee is this method's. */
  payment_method_id?: string | null;
}

/** My orders, most recent first, one page at a time. */
export async function listMyOrders(
  options: { skip?: number; limit?: number } = {},
): Promise<Order[]> {
  const { data } = await api.get<Order[]>('/orders/me', {
    params: { skip: options.skip ?? 0, limit: options.limit ?? 100 },
  });
  return data;
}

/** A single order of the current user (`GET /orders/me/{id}`). */
export async function getMyOrder(orderId: string): Promise<OrderDetail> {
  const { data } = await api.get<OrderDetail>(`/orders/me/${orderId}`);
  return data;
}

/** Cancel an order that received no money yet; returns it updated. */
export async function cancelMyOrder(orderId: string): Promise<OrderDetail> {
  const { data } = await api.post<OrderDetail>(`/orders/me/${orderId}/cancel`);
  return data;
}

export async function getMyOrderTracking(orderId: string): Promise<OrderTracking> {
  const { data } = await api.get<OrderTracking>(`/orders/me/${orderId}/tracking`);
  return data;
}

/** A line of the order as the customer sees it (`MyOrderLine`). */
export interface OrderLine {
  /** The order line itself (a return names it; one product may sit on two lines). */
  order_line_id: string;
  product_id: string;
  product_name: string;
  quantity: number;
  unit_price: string;
  /** Serial numbers of the units handed over (filled at reception). */
  serial_numbers: string[];
  warranty_months: number | null;
  /** Warranty end, counted from the day the goods were received. */
  warranty_until: string | null;
  /** Picture and brand, for the order screens. */
  image_url: string | null;
  manufacturer: string | null;
  /** The product page still exists (active product): the line can link to it. */
  product_available: boolean;
  /** Import mode the line was paid on (rapide, économique…); null = no import leg. */
  import_service_level?: string | null;
  import_mode_label?: string | null;
}

export async function getMyOrderLines(orderId: string): Promise<OrderLine[]> {
  const { data } = await api.get<OrderLine[]>(`/orders/me/${orderId}/lines`);
  return data;
}

/** What the signed « suivre ma commande » link opens, without an account. */
export interface TrackedOrder {
  order: Order;
  tracking: OrderTracking;
  lines: OrderLine[];
}

export async function trackOrderByLink(orderId: string, token: string): Promise<TrackedOrder> {
  const { data } = await api.get<TrackedOrder>(`/orders/track/${orderId}`, {
    params: { t: token },
  });
  return data;
}
