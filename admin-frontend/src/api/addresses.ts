import type { Page } from '@app/api-client';
import { http } from '@/boot/api';

export interface AdminAddress {
  id: string;
  user_id: string;
  user_email: string | null;
  street: string;
  city: string;
  state: string | null;
  postal_code: string;
  country: string;
  type: string;
  is_validated: boolean;
}

export async function listAddresses(params: {
  validated?: boolean | null;
  skip?: number;
  limit?: number;
}): Promise<Page<AdminAddress>> {
  const query: Record<string, unknown> = {
    skip: params.skip ?? 0,
    limit: params.limit ?? 100,
  };
  if (params.validated != null) query.validated = params.validated;
  // The address router is mounted under the `/address` prefix (BaseRouter), so
  // its admin endpoints live at `/address/admin/addresses…`.
  return http.page<AdminAddress>('/address/admin/addresses', { params: query });
}

export async function validateAddress(id: string): Promise<AdminAddress> {
  return http.post<AdminAddress>(`/address/admin/addresses/${id}/validate`);
}
