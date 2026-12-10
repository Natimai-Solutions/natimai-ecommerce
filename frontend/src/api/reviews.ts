import type { components } from '@app/api-types';
import { http } from '@/boot/api';

export type ProductReviewsResponse = components['schemas']['ProductReviewsResponse'];
export type PublishedReview = components['schemas']['PublishedReview'];
export type MyReviewState = components['schemas']['MyReviewState'];

/** Approved reviews of a product, newest first, with their summary. */
export async function getProductReviews(
  productId: string,
  options: { skip?: number; limit?: number } = {},
): Promise<ProductReviewsResponse> {
  return http.get<ProductReviewsResponse>(`/reviews/product/${productId}`, {
    params: { skip: options.skip ?? 0, limit: options.limit ?? 10 },
  });
}

/** May the signed-in customer review this product, and their review if any. */
export async function getMyReview(productId: string): Promise<MyReviewState> {
  return http.get<MyReviewState>(`/reviews/product/${productId}/mine`);
}

/** Write or edit the review; it waits for the shop's moderation. */
export async function putMyReview(
  productId: string,
  payload: { rating: number; comment: string | null },
): Promise<MyReviewState> {
  return http.put<MyReviewState>(`/reviews/product/${productId}/mine`, payload);
}

export async function deleteMyReview(productId: string): Promise<void> {
  await http.delete(`/reviews/product/${productId}/mine`);
}
