import type { components } from '@app/api-types';

type ProductPublic = components['schemas']['ProductPublic'];

export function slugifyProductName(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 90);
}

/** Query parameter of a product page that preselects one of its variants
 * (`/produit/<parent>/<slug>?variante=<variant id>`). */
export const VARIANT_QUERY = 'variante';

/** A product page's route. `slug`: the one the API gives (from the name in
 *  the shop's source language, the same in every language); without it, the
 *  slug of `name`. */
export function getProductRouteByIdAndName(id: string, name: string, slug?: string | null) {
  const shown = slug || slugifyProductName(name);
  if (!shown) return { name: 'product-detail', params: { id } };
  return { name: 'product-detail', params: { id, slug: shown } };
}

export function getProductRoute(product: Pick<ProductPublic, 'id' | 'name' | 'slug'>) {
  return getProductRouteByIdAndName(product.id, product.name, product.slug);
}

/** `/produit/<id>/<slug>`: a product page's path, for canonical links. */
export function productPath(product: Pick<ProductPublic, 'id' | 'name' | 'slug'>): string {
  const slug = product.slug || slugifyProductName(product.name);
  return `/produit/${encodeURIComponent(product.id)}${slug ? `/${slug}` : ''}`;
}

type RouteQuery = Record<string, unknown>;

/** The option values of the variant a link names (`?variante=<id>`), or null
 * when it names none, or a variant this product does not have. */
export function variantOptionsFromQuery(
  query: RouteQuery,
  variants: readonly { id: string; variant_options?: Record<string, string> | null }[],
): Record<string, string> | null {
  const wanted = query[VARIANT_QUERY];
  if (typeof wanted !== 'string') return null;
  const variant = variants.find((v) => v.id === wanted);
  return variant?.variant_options ? { ...variant.variant_options } : null;
}

/** The product's canonical address when the slug shown is not its own, its
 * query (`?variante=`…, `?lang=`) kept; null when the slug is already right.
 * `slug`: the API's (source-language name), so an English page keeps the
 * address of the French one. */
export function canonicalProductRoute<Q extends RouteQuery>(
  id: string,
  name: string,
  currentSlug: string,
  query: Q,
  slug?: string | null,
) {
  const expectedSlug = slug || slugifyProductName(name);
  if (!expectedSlug || expectedSlug === currentSlug) return null;
  return { ...getProductRouteByIdAndName(id, name, slug), query };
}

/** A configuration's line: a variant is sold on its parent's page, the link
 * preselects it. */
export function packLineRoute(line: {
  product: ProductPublic;
  parent_id?: string | null;
  parent_name?: string | null;
}) {
  if (!line.parent_id) return getProductRoute(line.product);
  return {
    ...getProductRouteByIdAndName(line.parent_id, line.parent_name ?? line.product.name),
    query: { [VARIANT_QUERY]: line.product.id },
  };
}
