/** Brand helpers shared by the brand index (`/marques`) and the catalogue. */

export interface NamedBrand {
  name: string;
  slug: string;
}

/** A brand name compared without case, accents or surrounding spaces. */
export function brandNameKey(name: string): string {
  return name.normalize('NFD').replace(/[̀-ͯ]/g, '').trim().toLowerCase();
}

/**
 * The brand page of a catalogue manufacturer filter (`?mfr=`): the listed
 * brand of that name, or null (a brand still to validate, hidden, or a
 * manufacturer without a sheet has no page to show).
 */
export function brandForName<T extends NamedBrand>(
  name: string | null | undefined,
  brands: readonly T[],
): T | null {
  if (!name) return null;
  const key = brandNameKey(name);
  if (!key) return null;
  return brands.find((brand) => brand.slug && brandNameKey(brand.name) === key) ?? null;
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
