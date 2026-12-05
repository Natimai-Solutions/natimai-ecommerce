import { api } from '@/boot/api';

export interface InventoryItem {
  product_id: string;
  product_name: string;
  is_supplier_managed: boolean;
  supplier_name: string | null;
  /** Dispo fournisseur — alimentée par la sync, lecture seule ici. */
  supplier_quantity: string;
  /** Stock physiquement détenu à l'entrepôt local. */
  local_quantity: string;
  inventory_id: string | null;
  place_id: string | null;
}

interface InventoryListResponse {
  data: InventoryItem[];
  count: number;
}

export async function listInventory(params: {
  search?: string | undefined;
  only_local?: boolean | undefined;
  skip?: number | undefined;
  limit?: number | undefined;
}): Promise<InventoryListResponse> {
  const { data } = await api.get<InventoryListResponse>('/admin/inventory', { params });
  return data;
}

export async function adjustInventory(payload: {
  product_id: string;
  place_id?: string | null;
  quantity: string;
  reason: string;
}): Promise<InventoryItem> {
  const { data } = await api.post<InventoryItem>('/admin/inventory/adjust', payload);
  return data;
}

/** A product whose local stock is at or below its restock threshold. */
export interface RestockItem {
  product_id: string;
  product_name: string;
  supplier_name: string | null;
  local_quantity: string;
  /** The product's own threshold, else the shop's default. */
  threshold: number;
  threshold_is_default: boolean;
  /** The product's own target, else twice the threshold. */
  target: number;
  target_is_default: boolean;
  /** Restock purchases not received yet (not recorded yet: 0). */
  on_order: string;
  to_order: string;
  sold_90d: number;
  alerted_at: string | null;
}

interface RestockListResponse {
  data: RestockItem[];
  count: number;
  sales_window_days: number;
}

export async function listRestock(params: {
  search?: string | undefined;
  skip?: number | undefined;
  limit?: number | undefined;
}): Promise<RestockListResponse> {
  const { data } = await api.get<RestockListResponse>('/admin/inventory/restock', { params });
  return data;
}

/** How many products to restock (the menu badge). */
export async function countRestock(): Promise<number> {
  const { data } = await api.get<{ count: number }>('/admin/inventory/restock/count');
  return data.count;
}
