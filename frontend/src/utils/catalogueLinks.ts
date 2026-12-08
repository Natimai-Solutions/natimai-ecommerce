/**
 * Links of the catalogue that search engines can follow: category chips,
 * pagination, the footer's categories and the product breadcrumb all point
 * at the same address of a category page (`/catalogue?cat=<id>`, its
 * canonical), in the language of the page they sit on.
 */
import { localizedPath } from '@/i18n/locale';
import { categoryChildren } from '@/utils/categories';
import { cataloguePath } from '@/utils/seo';

/** Categories listed in the footer. */
export const FOOTER_CATEGORIES = 8;

/** Page-number parameter of the catalogue's address. */
export const PAGE_QUERY = 'page';

/**
 * The address of a category page (the whole catalogue without one) in a
 * language: `?lang=en` added for English, nothing for the default one.
 */
export function categoryHref(categoryId: string | null | undefined, locale: string): string {
  return localizedPath(cataloguePath(categoryId), locale);
}

/**
 * The query of another page of the same listing: the filters (and `lang`)
 * kept, `page` replaced — and left out for the first page, so page 1 has a
 * single address.
 */
export function pageQuery(query: Record<string, string>, page: number): Record<string, string> {
  const next = { ...query };
  delete next[PAGE_QUERY];
  if (Number.isInteger(page) && page > 1) next[PAGE_QUERY] = String(page);
  return next;
}

/**
 * A click the page handles itself (the main button, no modifier key): a
 * ctrl-, shift- or middle-click keeps the browser's own behaviour (new tab,
 * new window) on the link.
 */
export function isPlainClick(event: {
  button: number;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  defaultPrevented: boolean;
}): boolean {
  return (
    event.button === 0 &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey &&
    !event.altKey &&
    !event.defaultPrevented
  );
}

type FooterCategoryLike = {
  id: string;
  name: string;
  title?: string | null;
  parent_id?: string | null;
};

/**
 * The footer's main categories: the first level of the storefront's tree
 * (as the catalogue shows it), only those whose page lists products
 * (`withProducts`, the ids of `GET /category/sitemap`), by title, capped.
 * None while that list is unknown: an empty page is never linked. Titles
 * are sorted by the rules of `locale`, the page's language.
 */
export function footerCategories<T extends FooterCategoryLike>(
  all: T[],
  withProducts: readonly string[] | null,
  locale?: string,
  limit: number = FOOTER_CATEGORIES,
): T[] {
  if (!withProducts) return [];
  const listed = new Set(withProducts);
  return categoryChildren(all, null)
    .filter((c) => listed.has(c.id))
    .sort((a, b) => (a.title ?? a.name).localeCompare(b.title ?? b.name, locale))
    .slice(0, limit);
}
