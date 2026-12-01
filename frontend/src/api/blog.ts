import { api } from '@/boot/api';
import type { components } from '@app/api-types';

/** An article on a card of the « Conseils » list. */
export type BlogPostCard = components['schemas']['BlogPostCard'];
export type BlogPostList = components['schemas']['BlogPostList'];
/** An article page: texts, cover, ids of the products and configurations cited. */
export type BlogPost = components['schemas']['BlogPostPublic'];
export type BlogPostKind = components['schemas']['BlogPostKind'];

/** The visible articles, the latest first: of a section when `kind` is set,
 *  of a brand (`brand_id`), or citing a product or one of its variants
 *  (`product_id`, lot 3). */
export async function listBlogPosts(
  params: {
    kind?: BlogPostKind | null;
    brand_id?: string | null;
    product_id?: string | null;
    page?: number;
    size?: number;
  } = {},
): Promise<BlogPostList> {
  const { data } = await api.get<BlogPostList>('/blog/posts', {
    params: {
      ...(params.kind ? { kind: params.kind } : {}),
      ...(params.brand_id ? { brand_id: params.brand_id } : {}),
      ...(params.product_id ? { product_id: params.product_id } : {}),
      page: params.page ?? 1,
      size: params.size ?? 12,
    },
  });
  return data;
}

/** A visible article by its address (`/conseils/<slug>`). */
export async function getBlogPost(slug: string): Promise<BlogPost> {
  const { data } = await api.get<BlogPost>(`/blog/posts/${encodeURIComponent(slug)}`);
  return data;
}

/** An article as it will look, whatever its state, with the admin's preview
 *  token (header, never in a URL). Never rendered by the server. */
export async function getBlogPostPreview(slug: string, token: string): Promise<BlogPost> {
  const { data } = await api.get<BlogPost>(`/blog/preview/${encodeURIComponent(slug)}`, {
    headers: { 'X-Blog-Preview': token },
  });
  return data;
}

/**
 * Count one view of an article (lot 3). Called from the browser only, like
 * the product pages' counter: the server render (bots included) counts
 * nothing. Fire-and-forget: a failure never reaches the reader.
 */
export async function trackBlogPostView(postId: string): Promise<void> {
  try {
    await api.post(`/blog/posts/${encodeURIComponent(postId)}/view`);
  } catch {
    // ignored on purpose
  }
}
