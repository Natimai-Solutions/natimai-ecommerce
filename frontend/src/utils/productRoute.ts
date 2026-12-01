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

export function getProductRouteByIdAndName(id: string, name: string) {
  const slug = slugifyProductName(name);
  if (!slug) return { name: 'product-detail', params: { id } };
  return { name: 'product-detail', params: { id, slug } };
}

export function getProductRoute(product: ProductPublic) {
  return getProductRouteByIdAndName(product.id, product.name);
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
 * query (`?variante=`…) kept; null when the slug is already right. */
export function canonicalProductRoute<Q extends RouteQuery>(
  id: string,
  name: string,
  currentSlug: string,
  query: Q,
) {
  const expectedSlug = slugifyProductName(name);
  if (!expectedSlug || expectedSlug === currentSlug) return null;
  return { ...getProductRouteByIdAndName(id, name), query };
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
