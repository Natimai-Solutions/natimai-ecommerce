import { http } from '@/boot/api';
import type { components } from '@app/api-types';

/** The blog « Conseils » (chantier blog, lot 1): articles, their review. */
export type AdminBlogPost = components['schemas']['AdminBlogPost'];
export type AdminBlogPostRow = components['schemas']['AdminBlogPostRow'];
export type AdminBlogPostList = components['schemas']['AdminBlogPostList'];
export type AdminBlogAuthor = components['schemas']['AdminBlogAuthor'];
export type BlogPostWrite = components['schemas']['BlogPostWrite'];
export type BlogPostKind = components['schemas']['BlogPostKind'];
export type BlogPreviewLink = components['schemas']['BlogPreviewLink'];
export type BlogPostState = AdminBlogPostRow['state'];

export interface BlogPostFilters {
  search?: string | null;
  kind?: BlogPostKind | null;
  state?: BlogPostState | null;
  author_id?: string | null;
  lang_status?: 'missing' | 'stale' | null;
  needs_review?: boolean | null;
  /** What the daily check flags (lot 3): products no longer shown, to read
   *  again, translation to review. */
  issues?: boolean | null;
  page?: number;
  size?: number;
}

export async function listBlogPosts(filters: BlogPostFilters): Promise<AdminBlogPostList> {
  const { page = 1, size = 25, ...rest } = filters;
  const params = Object.fromEntries(
    Object.entries({ ...rest, skip: (page - 1) * size, limit: size }).filter(
      ([, value]) => value !== null && value !== undefined && value !== '',
    ),
  );
  return http.get<AdminBlogPostList>('/admin/blog/posts', { params });
}

export async function listBlogAuthors(): Promise<AdminBlogAuthor[]> {
  return http.get<AdminBlogAuthor[]>('/admin/blog/authors');
}

export async function getBlogPost(id: string): Promise<AdminBlogPost> {
  return http.get<AdminBlogPost>(`/admin/blog/posts/${id}`);
}

export async function saveBlogPost(
  body: BlogPostWrite,
  id?: string | null,
): Promise<AdminBlogPost> {
  return http.save<AdminBlogPost>('/admin/blog/posts', body, id);
}

export async function deleteBlogPost(id: string): Promise<void> {
  await http.delete(`/admin/blog/posts/${id}`);
}

/** Draft → in review (its author or an editor). */
export async function submitBlogPost(id: string): Promise<AdminBlogPost> {
  return http.post<AdminBlogPost>(`/admin/blog/posts/${id}/submit`);
}

/** Publish now, or schedule with a future date (editors only). */
export async function publishBlogPost(
  id: string,
  publishedAt: string | null,
): Promise<AdminBlogPost> {
  return http.post<AdminBlogPost>(`/admin/blog/posts/${id}/publish`, {
    published_at: publishedAt,
  });
}

/** In review → draft, with a comment to the author (editors only). */
export async function returnBlogPost(id: string, comment: string): Promise<AdminBlogPost> {
  return http.post<AdminBlogPost>(`/admin/blog/posts/${id}/return-to-draft`, {
    comment,
  });
}

/** Published or scheduled → draft (editors only). */
export async function unpublishBlogPost(id: string): Promise<AdminBlogPost> {
  return http.post<AdminBlogPost>(`/admin/blog/posts/${id}/unpublish`);
}

/** A 15-minute link to see the article on the storefront, whatever its state. */
export async function createBlogPreviewLink(id: string): Promise<BlogPreviewLink> {
  return http.post<BlogPreviewLink>(`/admin/blog/posts/${id}/preview-token`);
}

export interface BrandOption {
  id: string;
  name: string;
}

/** The API's largest page of brands (`limit`). */
const BRAND_PAGE = 500;
/** A bound on the pages read (100 000 brands): never an endless loop. */
const BRAND_MAX_PAGES = 200;

/** The brands an article may point to (the public list: open to every role),
 *  every page of it: a supplier catalogue can hold more than one page. */
export async function listBrandOptions(): Promise<BrandOption[]> {
  const all: BrandOption[] = [];
  for (let page = 0; page < BRAND_MAX_PAGES; page += 1) {
    const data = await http.get<{ data?: BrandOption[]; count?: number }>('/brand/', {
      params: { skip: page * BRAND_PAGE, limit: BRAND_PAGE },
    });
    const rows = data.data ?? [];
    all.push(...rows.map((brand) => ({ id: brand.id, name: brand.name })));
    if (rows.length < BRAND_PAGE || (data.count !== undefined && all.length >= data.count)) break;
  }
  return all.sort((a, b) => a.name.localeCompare(b.name, 'fr'));
}
