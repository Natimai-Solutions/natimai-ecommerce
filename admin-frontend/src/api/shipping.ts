import { api } from '@/boot/api';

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
  /** Statut de la commande (« Cancelled », « Refunded »…). */
  order_status: string | null;
}

/** Colis d'un lot dont la commande est annulée ou remboursée, pas terminé. */
export interface EndedOrderLeg {
  tracking_id: string;
  order_id: string;
  order_status: string;
  status_code: string | null;
}

/** Statuts de commande après lesquels un colis s'annule à la main. */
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
  /** Colis du lot à récupérer puis annuler (commande annulée ou remboursée). */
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
  const { data } = await api.get<PendingTracking[]>('/admin/shipping/pending-grouping');
  return data;
}

export async function listCarriers(includeInactive = false): Promise<Carrier[]> {
  const { data } = await api.get<Carrier[]>('/admin/shipping/carriers', {
    params: includeInactive ? { include_inactive: true } : undefined,
  });
  return data;
}

export async function createCarrier(payload: CarrierWrite): Promise<Carrier> {
  const { data } = await api.post<Carrier>('/admin/shipping/carriers', payload);
  return data;
}

export async function updateCarrier(
  carrierId: string,
  payload: Partial<CarrierWrite> & { is_active?: boolean },
): Promise<Carrier> {
  const { data } = await api.patch<Carrier>(`/admin/shipping/carriers/${carrierId}`, payload);
  return data;
}

/** Soft: past shipments keep their carrier and tracking link. */
export async function retireCarrier(carrierId: string): Promise<void> {
  await api.delete(`/admin/shipping/carriers/${carrierId}`);
}

export async function listConsolidations(): Promise<Consolidation[]> {
  const { data } = await api.get<Consolidation[]>('/admin/shipping/consolidations');
  return data;
}

export async function createConsolidation(payload: {
  route_id: string;
  name: string;
  notes?: string | null;
}): Promise<Consolidation> {
  const { data } = await api.post<Consolidation>('/admin/shipping/consolidations', payload);
  return data;
}

export async function addTrackings(consolidationId: string, trackingIds: string[]): Promise<void> {
  await api.post(`/admin/shipping/consolidations/${consolidationId}/add-trackings`, {
    tracking_ids: trackingIds,
  });
}

export async function shipConsolidation(
  consolidationId: string,
  trackingRef: string | null,
  carrierId: string | null,
): Promise<void> {
  await api.post(`/admin/shipping/consolidations/${consolidationId}/ship-all`, {
    tracking_ref: trackingRef,
    carrier_id: carrierId,
  });
}

export async function shipTracking(
  trackingId: string,
  trackingRef: string | null,
  carrierId: string | null,
): Promise<void> {
  await api.post(`/admin/shipping/trackings/${trackingId}/ship`, {
    tracking_ref: trackingRef,
    carrier_id: carrierId,
  });
}

export async function deliverTracking(trackingId: string): Promise<void> {
  await api.post(`/admin/shipping/trackings/${trackingId}/deliver`);
}

/**
 * Cancel a leg of a cancelled or refunded order by hand (parcel recovered or
 * stopped), even one with a carrier. Resolves false when it was already
 * cancelled.
 */
export async function cancelTracking(trackingId: string, reason: string | null): Promise<boolean> {
  const { data } = await api.post<{ cancelled: boolean }>(
    `/admin/shipping/trackings/${trackingId}/cancel`,
    { reason: reason || null },
  );
  return data.cancelled;
}

export interface AdvanceResult {
  has_next: boolean;
  next_tracking_id: string | null;
  message: string;
}

/** Complete this leg and activate the next one in the order's multi-hop journey. */
export async function advanceTracking(trackingId: string): Promise<AdvanceResult> {
  const { data } = await api.post<AdvanceResult>(`/admin/shipping/trackings/${trackingId}/advance`);
  return data;
}

/** Advance every parcel of a consolidation to its next leg. */
export async function advanceConsolidation(
  consolidationId: string,
  ungroup: boolean,
): Promise<{ message: string }> {
  const { data } = await api.post<{ message: string }>(
    `/admin/shipping/consolidations/${consolidationId}/advance-all`,
    { ungroup },
  );
  return data;
}

export async function deliverConsolidation(consolidationId: string): Promise<{ message: string }> {
  const { data } = await api.post<{ message: string }>(
    `/admin/shipping/consolidations/${consolidationId}/deliver-all`,
  );
  return data;
}

export async function getUngroupHint(consolidationId: string): Promise<boolean> {
  const { data } = await api.get<{ suggest_ungroup: boolean }>(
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
  /** Commande annulée ou remboursée, tronçon pas terminé : « Annuler l'expédition ». */
  can_cancel_by_hand: boolean;
}

/** Ordered legs (tronçons 1..N) of an order's journey, names resolved. */
export async function getOrderJourney(orderId: string): Promise<JourneyLeg[]> {
  const { data } = await api.get<JourneyLeg[]>(`/admin/shipping/orders/${orderId}/journey`);
  return data;
}
