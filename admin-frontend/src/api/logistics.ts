import { http } from '@/boot/api';

export interface Place {
  id: string;
  name: string;
  type: string;
  code: string | null;
  country: string | null;
  city: string | null;
  /** Postal address — shown to the customer when the place is a pickup point. */
  address_line1: string | null;
  address_line2: string | null;
  postal_code: string | null;
  parent_id: string | null;
  is_warehouse: boolean;
  /** The one warehouse supplier goods converge to (set via setMainWarehouse). */
  is_main_warehouse: boolean;
  customs_clearance: boolean;
  /** Fixed fee billed once per customs declaration made here; null = not set. */
  customs_declaration_fee: string | null;
  /** Supplier origin: 'domestic' | 'import' override, null = by country. */
  customs_regime: string | null;
  /** Supplier ships straight to the customer (dropshipping). */
  dropship_enabled: boolean;
}

export interface PlaceCreate {
  name: string;
  type: string;
  code?: string | null;
  country?: string | null;
  city?: string | null;
  address_line1?: string | null;
  address_line2?: string | null;
  postal_code?: string | null;
  parent_id?: string | null;
  is_warehouse?: boolean;
  customs_clearance?: boolean;
  customs_declaration_fee?: string | null;
  customs_regime?: string | null;
  dropship_enabled?: boolean;
}

/** One row of a carrier's weight grid: `price` up to `max_kg` (null = and above). */
export interface WeightBand {
  max_kg: string | null;
  price: string;
}

export interface ShippingRoute {
  id: string;
  name: string;
  from_place_id: string;
  to_place_id: string;
  mode: string;
  service_level: string | null;
  customer_label: string | null;
  eta_days: number | null;
  price_per_kg: string | null;
  base_price: string | null;
  /** Route d'import : poids facturé d'un départ au seuil (répartition du forfait). */
  import_fixed_basis_kg?: string | null;
  weight_bands: WeightBand[] | null;
  free_shipping_threshold: string | null;
  /** Free-form; the freight reads `billing_basis` and `dim_factor_kg_per_m3`. */
  route_metadata?: Record<string, unknown> | null;
  is_to_customer: boolean;
  last_leg_delivery_type: string | null;
  always_available: boolean;
  /** Off = kept but no longer offered (checkout) nor routed. */
  is_active: boolean;
  status_code: string | null;
}

export interface ShippingRouteCreate {
  name: string;
  from_place_id: string;
  to_place_id: string;
  mode: string;
  service_level?: string | null;
  customer_label?: string | null;
  eta_days?: number | null;
  price_per_kg?: string | null;
  base_price?: string | null;
  import_fixed_basis_kg?: string | null;
  weight_bands?: WeightBand[] | null;
  free_shipping_threshold?: string | null;
  route_metadata?: Record<string, unknown> | null;
  is_to_customer?: boolean;
  last_leg_delivery_type?: string | null;
  always_available?: boolean;
  is_active?: boolean;
}

export interface PlaceTreeNode {
  id: string;
  name: string;
  type: string;
  children: PlaceTreeNode[];
}

/** Geographic zones (country → archipelago → island): the public tree. */
export async function getGeoTree(): Promise<PlaceTreeNode[]> {
  const data = await http.get<{ roots: PlaceTreeNode[] }>('/place/geo/tree');
  return data.roots;
}

// --- Places --------------------------------------------------------------- //
export async function listPlaces(): Promise<Place[]> {
  return http.list<Place>('/place/', { params: { limit: 500 } });
}

export async function createPlace(payload: PlaceCreate): Promise<Place> {
  return http.post<Place>('/place/', payload);
}

export async function updatePlace(id: string, payload: Partial<PlaceCreate>): Promise<Place> {
  return http.put<Place>(`/place/${id}`, payload);
}

/** Flag `id` as the single main warehouse (the previous one is unflagged). */
export async function setMainWarehouse(id: string): Promise<Place> {
  return http.post<Place>(`/place/${id}/set-main-warehouse`);
}

// Codes postaux rattachés à une zone (déduction île/commune à l'adresse).
export async function getPlacePostalCodes(id: string): Promise<string[]> {
  return http.get<string[]>(`/place/${id}/postal-codes`);
}

export async function setPlacePostalCodes(
  id: string,
  country: string,
  postalCodes: string[],
): Promise<string[]> {
  return http.put<string[]>(`/place/${id}/postal-codes`, {
    country,
    postal_codes: postalCodes,
  });
}

// --- Routes (tronçons) ---------------------------------------------------- //
/** Active routes; `includeInactive` adds the switched-off ones (delivery modes screen). */
export async function listRoutes(includeInactive = false): Promise<ShippingRoute[]> {
  return http.list<ShippingRoute>('/shipping/route/', {
    params: includeInactive ? { limit: 500, include_archived: true } : { limit: 500 },
  });
}

export async function createRoute(payload: ShippingRouteCreate): Promise<ShippingRoute> {
  return http.post<ShippingRoute>('/shipping/route/', payload);
}

export async function updateRoute(
  id: string,
  payload: Partial<ShippingRouteCreate>,
): Promise<ShippingRoute> {
  return http.put<ShippingRoute>(`/shipping/route/${id}`, payload);
}

// Zones desservies par un trajet (une zone parente couvre ses enfants).
interface ServedPlacesResponse {
  route_id: string;
  places: Place[];
}

export async function getRouteServedPlaces(routeId: string): Promise<Place[]> {
  const data = await http.get<ServedPlacesResponse>(`/shipping/route/${routeId}/served-places`);
  return data.places;
}

export async function setRouteServedPlaces(routeId: string, placeIds: string[]): Promise<Place[]> {
  const data = await http.put<ServedPlacesResponse>(`/shipping/route/${routeId}/served-places`, {
    place_ids: placeIds,
  });
  return data.places;
}
