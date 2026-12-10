import { http } from '@/boot/api';

/** Allowed address types (backend `validate_address_type`). */
export type AddressType = 'billing' | 'shipping' | 'other';

/**
 * Address as returned by the backend (`AddressPublic`).
 *
 * `is_validated` is server-managed: a freshly created address starts at
 * `false` and is flipped by an admin before it can be selected at checkout.
 */
export interface Address {
  id: string;
  user_id: string;
  recipient_name?: string | null;
  company?: string | null;
  phone?: string | null;
  /** Business id printed on the invoice (n° TAHITI, SIRET…). */
  tax_id?: string | null;
  street: string;
  city: string;
  state: string | null;
  postal_code: string;
  country: string;
  type: string;
  place_id: string | null;
  is_validated: boolean;
}

/** Create payload for `POST /address/users/me/addresses` (`AddressMeCreate`). */
export interface AddressInput {
  /** Who receives the parcel, a company, a phone for the carrier. */
  recipient_name?: string | null;
  company?: string | null;
  phone?: string | null;
  tax_id?: string | null;
  street: string;
  city: string;
  state?: string | null;
  postal_code: string;
  country: string;
  type: AddressType;
  /**
   * Geographic zone (island…) of the address. Omit to let the backend deduce
   * it from country + postal code; set it only for an explicit manual choice.
   */
  place_id?: string | null;
}

export async function listMyAddresses(): Promise<Address[]> {
  return http.list<Address>('/address/users/me/addresses');
}

export async function createMyAddress(payload: AddressInput): Promise<Address> {
  return http.post<Address>('/address/users/me/addresses', payload);
}

export async function updateMyAddress(
  id: string,
  payload: Partial<AddressInput>,
): Promise<Address> {
  return http.patch<Address>(`/address/users/me/addresses/${id}`, payload);
}

export async function deleteMyAddress(id: string): Promise<void> {
  await http.delete(`/address/users/me/addresses/${id}`);
}

// ---------------------------------------------------------------------------
// Geographic zones (island deduction from postal code, manual fallback)
// ---------------------------------------------------------------------------

export interface PlaceSummary {
  id: string;
  name: string;
  type: string;
  code: string | null;
}

export interface ResolvePostalResponse {
  place: PlaceSummary | null;
  /** Parent chain of the resolved place, nearest first (île → archipel → pays). */
  ancestors: PlaceSummary[];
}

/** Deduce the delivery zone (island…) from an exact postal code. */
export async function resolvePostalZone(
  country: string,
  postalCode: string,
): Promise<ResolvePostalResponse> {
  return http.get<ResolvePostalResponse>('/place/geo/resolve-postal', {
    params: { country, postal_code: postalCode },
  });
}

export interface PostalCodeEntry {
  postal_code: string;
  place_id: string;
  place_name: string;
  place_type: string;
}

/** Every registered postal code of a country (address-form autocomplete). */
export async function listPostalCodes(country: string): Promise<PostalCodeEntry[]> {
  const data = await http.get<{ country: string; entries: PostalCodeEntry[] }>(
    '/place/geo/postal-codes',
    { params: { country } },
  );
  return data.entries;
}

export interface PlaceTreeNode {
  id: string;
  name: string;
  type: string;
  code: string | null;
  children: PlaceTreeNode[];
}

/** Geographic zone tree of a country (empty when none is defined). */
export async function getGeoTree(country: string): Promise<PlaceTreeNode[]> {
  const data = await http.get<{ roots: PlaceTreeNode[] }>('/place/geo/tree', {
    params: { country },
  });
  return data.roots;
}
