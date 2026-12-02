/** Brand helpers of the brand index (`/marques`). */

export interface NamedBrand {
  name: string;
  slug: string;
}

/** A brand name compared without case, accents or surrounding spaces. */
export function brandNameKey(name: string): string {
  return name.normalize('NFD').replace(/[̀-ͯ]/g, '').trim().toLowerCase();
}

export interface BrandLetterGroup<T> {
  /** `A`…`Z`, or `#` for a name that does not start with a letter. */
  letter: string;
  brands: T[];
}

/**
 * The brands of the index grouped by initial, letters in order and `#`
 * (digits, signs) last; the brands keep their order within a letter.
 */
export function groupBrandsByLetter<T extends NamedBrand>(
  brands: readonly T[],
): BrandLetterGroup<T>[] {
  const groups = new Map<string, T[]>();
  for (const brand of brands) {
    const first = brandNameKey(brand.name).charAt(0).toUpperCase();
    const letter = first >= 'A' && first <= 'Z' ? first : '#';
    const group = groups.get(letter);
    if (group) group.push(brand);
    else groups.set(letter, [brand]);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => (a === '#' ? 1 : b === '#' ? -1 : a.localeCompare(b)))
    .map(([letter, list]) => ({ letter, brands: list }));
}
