import { labels } from '@/i18n/global';
import { http } from '@/boot/api';

export type DiscountType = 'coupon' | 'promotion';
export type DiscountTarget = 'product' | 'category' | 'order';

export const DISCOUNT_TARGET_LABELS: Record<DiscountTarget, string> = labels({
  order: 'api.discount_target.order',
  product: 'api.discount_target.product',
  category: 'api.discount_target.category',
});

/** `DiscountPublic` — the generic `/discount` CRUD (superuser). */
export interface Discount {
  id: string;
  name: string;
  description: string | null;
  discount_type: DiscountType;
  code: string | null;
  percentage: string | null;
  amount: string | null;
  min_order_amount: string | null;
  max_uses: number | null;
  max_uses_per_customer: number | null;
  current_uses: number;
  target: DiscountTarget;
  product_id: string | null;
  category_id: string | null;
  start_date: string | null;
  end_date: string | null;
  /** Code promo : s'applique aussi aux articles en promotion. */
  applies_to_promoted?: boolean;
  is_active: boolean;
  is_admin_active?: boolean;
  created_at: string | null;
}

export interface DiscountCreate {
  name: string;
  description?: string | null;
  discount_type: DiscountType;
  code: string | null;
  percentage: string | null;
  amount: string | null;
  min_order_amount: string | null;
  max_uses: number | null;
  max_uses_per_customer: number | null;
  target: DiscountTarget;
  product_id: string | null;
  category_id: string | null;
  start_date: string | null;
  end_date: string | null;
  applies_to_promoted?: boolean;
}

export type DiscountUpdate = Partial<DiscountCreate> & { is_active?: boolean };

export async function listDiscounts(): Promise<Discount[]> {
  return http.list<Discount>('/discount/', { params: { limit: 500, include_archived: true } });
}

export async function createDiscount(payload: DiscountCreate): Promise<Discount> {
  return http.post<Discount>('/discount/', payload);
}

export async function updateDiscount(id: string, payload: DiscountUpdate): Promise<Discount> {
  return http.put<Discount>(`/discount/${id}`, payload);
}

/** Un article trouvé par la recherche (nom, SKU, MPN) pour cibler une promotion. */
export interface ProductChoice {
  id: string;
  name: string;
  supplier_sku: string | null;
  sale_price_cached: string | null;
}

export async function searchProducts(term: string): Promise<ProductChoice[]> {
  return http.list<ProductChoice>('/product/', {
    params: { search: term, limit: 20, include_archived: true },
  });
}

/** The name of a targeted product, for its label: best effort, any failure leaves it unnamed. */
export async function getProductName(id: string): Promise<string | null> {
  try {
    const product = await http.get<ProductChoice>(`/product/${id}`);
    return product.name;
  } catch {
    return null;
  }
}
