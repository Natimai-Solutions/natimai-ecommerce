import { labels } from '@/i18n/global';
import { http } from '@/boot/api';
import type { DepartureLike } from '@app/utils';

/** Admin view of a grouped departure (`GroupedDeparturePublic`). */
export interface Departure extends DepartureLike {
  id: string;
  estimated_delivery_at: string | null;
  departure_at: string | null;
  is_published: boolean;
  is_active: boolean;
  min_amount: string | null;
  min_units: number | null;
  recurrence_days: number | null;
  /** Mode d'import du départ (null = tous modes). */
  service_level?: string | null;
  notes: string | null;
  consolidation_id: string | null;
  /** Real purchase orders placed for this departure (one per supplier). */
  supplier_orders: SupplierOrderEntry[] | null;
  /** Real costs of the shipment (XPF), typed for the margin dashboard. */
  freight_cost: string | null;
  customs_cost: string | null;
  other_costs: string | null;
  created_at: string | null;
  /** Orders attached (active ones) and their total, computed by the backend. */
  orders_count: number;
  orders_total: string | number;
  /** Steps the departure may be moved to from its current one. */
  next_statuses?: string[];
  /** Orders moved by a status change (PATCH response only). */
  orders_updated?: number;
}

export interface DepartureWrite {
  name: string;
  order_cutoff_at: string;
  estimated_delivery_at?: string | null;
  departure_at?: string | null;
  status?: string;
  is_published?: boolean;
  min_amount?: string | null;
  min_units?: number | null;
  recurrence_days?: number | null;
  service_level?: string | null;
  notes?: string | null;
  freight_cost?: string | null;
  customs_cost?: string | null;
  other_costs?: string | null;
}

export async function listDepartures(): Promise<Departure[]> {
  return http.get<Departure[]>('/admin/grouped-departures');
}

export async function createDeparture(payload: DepartureWrite): Promise<Departure> {
  return http.post<Departure>('/admin/grouped-departures', payload);
}

export async function updateDeparture(
  id: string,
  payload: Partial<DepartureWrite>,
): Promise<Departure> {
  return http.patch<Departure>(`/admin/grouped-departures/${id}`, payload);
}

/** Refused (409) while orders are still attached. */
export async function deleteDeparture(id: string): Promise<void> {
  await http.delete(`/admin/grouped-departures/${id}`);
}

/** Attach, move (another departure) or detach (`null`) orders. */
export async function assignOrders(
  orderIds: string[],
  departureId: string | null,
): Promise<number> {
  const data = await http.post<{ updated: number }>('/admin/grouped-departures/assign-orders', {
    order_ids: orderIds,
    departure_id: departureId,
  });
  return data.updated;
}

// --- Lot B: assisted close, supplier orders, reminders ---

export interface Shortage {
  product_id: string;
  product_name: string;
  supplier_name: string | null;
  supplier_sku: string | null;
  ordered_quantity: number;
  available_quantity: number;
  order_ids: string[];
  order_numbers: (string | null)[];
}

export interface CloseResult {
  departure_id: string;
  closed: boolean;
  orders_count: number;
  orders_total: string | number;
  threshold_reached: boolean;
  shortages: Shortage[];
  unpaid_order_ids: string[];
  next_departure_id: string | null;
}

/** Live supplier stock check + thresholds; `force` closes below a threshold. */
export async function closeDeparture(id: string, force = false): Promise<CloseResult> {
  return http.post<CloseResult>(`/admin/grouped-departures/${id}/close`, {
    force,
  });
}

export interface SupplierOrderEntry {
  supplier_name: string;
  order_number: string;
  ordered_at: string;
  total_amount: string | number;
  currency: string;
  notes?: string | null;
}

export async function addSupplierOrder(id: string, entry: SupplierOrderEntry): Promise<Departure> {
  return http.post<Departure>(`/admin/grouped-departures/${id}/supplier-orders`, entry);
}

export async function removeSupplierOrder(id: string, index: number): Promise<Departure> {
  return http.delete<Departure>(`/admin/grouped-departures/${id}/supplier-orders/${index}`);
}

export interface Reminder {
  id: string;
  grouped_departure_id: string;
  offset_days: number;
  anchor: string;
  channel: string;
  message_template: string;
  image_url: string | null;
  status: string;
  scheduled_at: string;
  sent_at: string | null;
  /** English diagnostic of a reminder that did not go. */
  error: string | null;
  /** Its code in the API error catalogue, when the cause is a known one. */
  error_code?: string | null;
  /** The message as it will be posted (template filled in). */
  rendered_text: string;
}

export interface ReminderWrite {
  offset_days: number;
  anchor?: string;
  channel?: string;
  message_template: string;
  image_url?: string | null;
}

export async function listReminders(departureId: string): Promise<Reminder[]> {
  return http.get<Reminder[]>(`/admin/grouped-departures/${departureId}/reminders`);
}

export async function createReminder(
  departureId: string,
  payload: ReminderWrite,
): Promise<Reminder> {
  return http.post<Reminder>(`/admin/grouped-departures/${departureId}/reminders`, payload);
}

export async function updateReminder(id: string, payload: ReminderWrite): Promise<Reminder> {
  return http.patch<Reminder>(`/admin/grouped-departures/reminders/${id}`, payload);
}

export async function deleteReminder(id: string): Promise<void> {
  await http.delete(`/admin/grouped-departures/reminders/${id}`);
}

/** Post the reminder now, whatever its schedule. */
export async function publishReminder(id: string): Promise<Reminder> {
  return http.post<Reminder>(`/admin/grouped-departures/reminders/${id}/publish`);
}

// --- Lot C: goods receipt and margin dashboard ---

export interface ReceiptLine {
  product_id: string;
  product_name: string;
  supplier_sku: string | null;
  /** Σ order lines of the paid orders (never stored). */
  expected_quantity: number;
  quantity_received: number;
  quantity_damaged: number;
  serial_numbers: string[];
  notes: string | null;
  received_at: string | null;
}

export interface ReceiptLineWrite {
  quantity_received: number;
  quantity_damaged?: number;
  serial_numbers?: string[];
  notes?: string | null;
  received_at?: string | null;
}

export interface OrderReconciliation {
  order_id: string;
  order_number: string | null;
  status: string | null;
  /** served | partial | unserved */
  fulfilment: string;
  lines: {
    product_id: string;
    product_name: string;
    quantity: number;
    allocated: number;
    serial_numbers: string[];
  }[];
}

export interface ReceiptReport {
  departure_id: string;
  lines: ReceiptLine[];
  orders: OrderReconciliation[];
  expected_units: number;
  received_units: number;
  damaged_units: number;
  missing_units: number;
}

export async function getReception(departureId: string): Promise<ReceiptReport> {
  return http.get<ReceiptReport>(`/admin/grouped-departures/${departureId}/reception`);
}

/** Upsert the tally of one product; serial numbers flow to the order lines. */
export async function saveReceiptLine(
  departureId: string,
  productId: string,
  payload: ReceiptLineWrite,
): Promise<ReceiptReport> {
  return http.put<ReceiptReport>(
    `/admin/grouped-departures/${departureId}/reception/${productId}`,
    payload,
  );
}

export interface DepartureDashboard {
  departure_id: string;
  orders_count: number;
  units: number;
  revenue: string | number;
  collected: string | number;
  goods_cost_estimated: string | number;
  supplier_paid: string | number;
  unconverted_currencies: string[];
  /** supplier_orders | snapshots */
  goods_cost_source: string;
  freight_cost: string | number;
  customs_cost: string | number;
  other_costs: string | number;
  gross_margin: string | number;
  margin_rate_pct: string | number | null;
}

export async function getDashboard(departureId: string): Promise<DepartureDashboard> {
  return http.get<DepartureDashboard>(`/admin/grouped-departures/${departureId}/dashboard`);
}

export const FULFILMENT_LABELS: Record<string, string> = labels({
  served: 'api.fulfilment.served',
  partial: 'api.fulfilment.partial',
  unserved: 'api.fulfilment.unserved',
});
