import { http } from '@/boot/api';

export type SupplierOrderStatus = 'pending' | 'submitted' | 'error' | 'skipped';

export interface SupplierOrder {
  id: string;
  supplier_name: string;
  local_order_id: string;
  customer_order_number: string;
  supplier_order_number: string | null;
  status: SupplierOrderStatus;
  supplier_status_label: string | null;
  /** English text of the recorded error: the fallback of `error_code`. */
  error_message: string | null;
  /** Stable code of the recorded error, translated from the shared catalogue. */
  error_code?: string | null;
  error_details?: Record<string, unknown> | null;
  attempts: number;
  estimated_delivery: string | null;
  created_at: string;
  updated_at: string;
}

interface SupplierOrdersResponse {
  data: SupplierOrder[];
  count: number;
}

export async function listSupplierOrders(params?: {
  status?: SupplierOrderStatus;
  supplier_name?: string;
  skip?: number;
  limit?: number;
}): Promise<SupplierOrdersResponse> {
  return http.get<SupplierOrdersResponse>('/admin/supplier-orders', {
    params,
  });
}

export async function retrySupplierOrder(id: string): Promise<SupplierOrder> {
  return http.post<SupplierOrder>(`/admin/supplier-orders/${id}/retry`);
}
