import { http } from '@/boot/api';

export interface PendingTracking {
  tracking_id: string;
  order_id: string;
  route_id: string;
  sequence_order: number;
  status_code: string | null;
  status_name: string | null;
  tracking_ref: string | null;
  /** Dernier tronçon du parcours (livraison client) : se clôt par « Livrer ». */
  is_final_leg: boolean;
  /** « Livrer » is accepted now: last leg, its goods arrived, order paid. */
  can_deliver: boolean;
  /** The order is not paid: its parcel can neither leave nor move on. */
  order_unpaid: boolean;
  /** Order status ("Cancelled", "Refunded"…). */
  order_status: string | null;
}

/** Unfinished parcel of a lot whose order is cancelled or refunded. */
export interface EndedOrderLeg {
  tracking_id: string;
  order_id: string;
  order_status: string;
  status_code: string | null;
}

/** Order statuses after which a parcel can be cancelled by hand. */
export const ENDED_ORDER_STATUSES = ['Cancelled', 'Refunded'];

export function isOrderEnded(status: string | null | undefined): boolean {
  return ENDED_ORDER_STATUSES.includes(status ?? '');
}

export interface Consolidation {
  id: string;
  name: string;
  consolidation_code: string;
  route_id: string;
  status_code: string | null;
  status_name: string | null;
  total_orders: number;
  tracking_ref: string | null;
  /** Its route reaches the customer: closed with « Livrer », never « Tronçon suivant ». */
  to_customer: boolean;
  /** « Livrer » is accepted now: last leg of its parcels, goods arrived. */
  can_deliver: boolean;
  /** Parcels of the lot to recover then cancel (order cancelled or refunded). */
  ended_order_legs: EndedOrderLeg[];
}

export interface Carrier {
  id: string;
  name: string;
  code: string;
  /** https URL with a `{ref}` placeholder → « Suivre le colis » link for the customer. */
  tracking_url_template: string | null;
  is_active: boolean;
}

export interface CarrierWrite {
  name: string;
  code: string;
  tracking_url_template?: string | null;
}

export async function listPendingGrouping(): Promise<PendingTracking[]> {
  return http.get<PendingTracking[]>('/admin/shipping/pending-grouping');
}

export async function listCarriers(includeInactive = false): Promise<Carrier[]> {
  return http.get<Carrier[]>('/admin/shipping/carriers', {
    params: includeInactive ? { include_inactive: true } : undefined,
  });
}

export async function createCarrier(payload: CarrierWrite): Promise<Carrier> {
  return http.post<Carrier>('/admin/shipping/carriers', payload);
}

export async function updateCarrier(
  carrierId: string,
  payload: Partial<CarrierWrite> & { is_active?: boolean },
): Promise<Carrier> {
  return http.patch<Carrier>(`/admin/shipping/carriers/${carrierId}`, payload);
}

/** Soft: past shipments keep their carrier and tracking link. */
export async function retireCarrier(carrierId: string): Promise<void> {
  await http.delete(`/admin/shipping/carriers/${carrierId}`);
}

export async function listConsolidations(): Promise<Consolidation[]> {
  return http.get<Consolidation[]>('/admin/shipping/consolidations');
}

export async function createConsolidation(payload: {
  route_id: string;
  name: string;
  notes?: string | null;
}): Promise<Consolidation> {
  return http.post<Consolidation>('/admin/shipping/consolidations', payload);
}

export async function addTrackings(consolidationId: string, trackingIds: string[]): Promise<void> {
  await http.post(`/admin/shipping/consolidations/${consolidationId}/add-trackings`, {
    tracking_ids: trackingIds,
  });
}

/** What handing a whole lot over did (`message`: its English text). */
export interface ShipConsolidationResult {
  message: string;
  shipped: number;
  /** Parcels taken out of the lot: their order is not paid. */
  unpaid: number;
}

export async function shipConsolidation(
  consolidationId: string,
  trackingRef: string | null,
  carrierId: string | null,
): Promise<ShipConsolidationResult> {
  return http.post<ShipConsolidationResult>(
    `/admin/shipping/consolidations/${consolidationId}/ship-all`,
    { tracking_ref: trackingRef, carrier_id: carrierId },
  );
}

export async function shipTracking(
  trackingId: string,
  trackingRef: string | null,
  carrierId: string | null,
): Promise<void> {
  await http.post(`/admin/shipping/trackings/${trackingId}/ship`, {
    tracking_ref: trackingRef,
    carrier_id: carrierId,
  });
}

export async function deliverTracking(trackingId: string): Promise<void> {
  await http.post(`/admin/shipping/trackings/${trackingId}/deliver`);
}

/**
 * Cancel a leg of a cancelled or refunded order by hand (parcel recovered or
 * stopped), even one with a carrier. Resolves false when it was already
 * cancelled.
 */
export async function cancelTracking(trackingId: string, reason: string | null): Promise<boolean> {
  const data = await http.post<{ cancelled: boolean }>(
    `/admin/shipping/trackings/${trackingId}/cancel`,
    { reason: reason || null },
  );
  return data.cancelled;
}

export interface AdvanceResult {
  has_next: boolean;
  next_tracking_id: string | null;
  /** English text: the interface words `has_next` itself. */
  message: string;
}

/** Complete this leg and activate the next one in the order's multi-hop journey. */
export async function advanceTracking(trackingId: string): Promise<AdvanceResult> {
  return http.post<AdvanceResult>(`/admin/shipping/trackings/${trackingId}/advance`);
}

/** What advancing a consolidation did (`message`: its English text). */
export interface AdvanceConsolidationResult {
  message: string;
  advanced: number;
  total: number;
  /** Code of the new consolidation the parcels continue in, if any. */
  regrouped_into: string | null;
  /** The grouping was kept but the next legs differ: parcels not grouped. */
  not_grouped: boolean;
  /** Parcels taken out of the lot: their order is not paid. */
  unpaid: number;
}

/** Advance every parcel of a consolidation to its next leg. */
export async function advanceConsolidation(
  consolidationId: string,
  ungroup: boolean,
): Promise<AdvanceConsolidationResult> {
  return http.post<AdvanceConsolidationResult>(
    `/admin/shipping/consolidations/${consolidationId}/advance-all`,
    { ungroup },
  );
}

/** What delivering a consolidation did (`message`: its English text). */
export interface DeliverConsolidationResult {
  message: string;
  delivered: number;
  /** Parcels taken out of the lot: their order is not paid. */
  unpaid: number;
}

export async function deliverConsolidation(
  consolidationId: string,
): Promise<DeliverConsolidationResult> {
  return http.post<DeliverConsolidationResult>(
    `/admin/shipping/consolidations/${consolidationId}/deliver-all`,
  );
}

export async function getUngroupHint(consolidationId: string): Promise<boolean> {
  const data = await http.get<{ suggest_ungroup: boolean }>(
    `/admin/shipping/consolidations/${consolidationId}/ungroup-hint`,
  );
  return data.suggest_ungroup;
}

export interface JourneyLeg {
  tracking_id: string;
  sequence_order: number;
  route_name: string | null;
  from_place: string | null;
  to_place: string | null;
  mode: string | null;
  status_code: string | null;
  status_name: string | null;
  tracking_ref: string | null;
  is_current: boolean;
  carrier_id: string | null;
  carrier_name: string | null;
  tracking_url: string | null;
  /** Closes with « Livrer » (customer delivery route or last sequence). */
  is_final_leg: boolean;
  is_terminal: boolean;
  /** « Livrer » is accepted now: last leg, its goods arrived, order paid. */
  can_deliver: boolean;
  /** The order is not paid: its parcel can neither leave nor move on. */
  order_unpaid: boolean;
  /** Order cancelled or refunded and leg not finished: can be cancelled by hand. */
  can_cancel_by_hand: boolean;
}

/** Ordered legs (tronçons 1..N) of an order's journey, names resolved. */
export async function getOrderJourney(orderId: string): Promise<JourneyLeg[]> {
  return http.get<JourneyLeg[]>(`/admin/shipping/orders/${orderId}/journey`);
}
