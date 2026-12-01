/** A product as the configuration editor names it. */
export type PackProductNaming = {
  product_name: string;
  parent_name: string | null;
  variant_options: Record<string, string> | null;
};

/** « Parent — 8 Go / Noir (déclinaison) » for a variant, its name otherwise;
 * ``format`` renders the `packs.variant_label` message. */
export function packProductLabel(
  product: PackProductNaming,
  format: (values: { parent: string; options: string }) => string,
): string {
  if (!product.parent_name) return product.product_name;
  const values = Object.values(product.variant_options ?? {})
    .map((value) => String(value).trim())
    .filter(Boolean)
    .join(' / ');
  return format({ parent: product.parent_name, options: values || product.product_name });
}
