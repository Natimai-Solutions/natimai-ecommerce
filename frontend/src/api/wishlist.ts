import { http } from '@/boot/api';

/** Un article de la liste de favoris (`WishlistItemDetail`). */
export interface WishlistItem {
  id: string;
  product_id: string;
  notes: string | null;
  created_at: string | null;
}

export interface Wishlist {
  id: string;
  name: string;
  items: WishlistItem[];
}

export async function getMyWishlist(): Promise<Wishlist> {
  return http.get<Wishlist>('/wishlist/me');
}

export async function addToMyWishlist(productId: string): Promise<Wishlist> {
  return http.post<Wishlist>('/wishlist/me/items', { product_id: productId });
}

export async function removeFromMyWishlist(productId: string): Promise<Wishlist> {
  return http.delete<Wishlist>(`/wishlist/me/items/${productId}`);
}
