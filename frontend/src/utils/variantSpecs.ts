import type { components } from '@app/api-types';

export type VariantSpecOverride = components['schemas']['VariantSpecOverride'];

/** A row of the product page's characteristics table. */
export interface SpecRow {
  name: string;
  value: string;
  unit: string;
}

export interface SpecGroup {
  /** Empty: the « Général » group. */
  group: string;
  specs: SpecRow[];
}

function rowKey(group: string, name: string): string {
  return `${group.trim()}\u0000${name.trim()}`;
}

/**
 * The parent's characteristics table as the picked variant has it: the rows
 * the variant has a value of its own for show that value, the
 * characteristics only the variant has are added to the general group
 * (created last when the table has none). No override: the table unchanged.
 */
export function mergeVariantSpecs(
  groups: readonly SpecGroup[],
  overrides: readonly VariantSpecOverride[],
): SpecGroup[] {
  if (overrides.length === 0) return groups.map((g) => ({ ...g, specs: [...g.specs] }));

  const byRow = new Map<string, VariantSpecOverride>();
  for (const override of overrides) {
    for (const ref of override.replaces ?? []) byRow.set(rowKey(ref.group, ref.name), override);
  }

  const used = new Set<string>();
  const merged = groups.map((g) => ({
    group: g.group,
    specs: g.specs.map((spec) => {
      const override = byRow.get(rowKey(g.group, spec.name));
      if (!override) return spec;
      used.add(override.key);
      return { name: spec.name, value: override.value, unit: '' };
    }),
  }));

  // Only the variant has them, or the table no longer has the rows named.
  const added = overrides
    .filter((o) => !used.has(o.key))
    .map((o) => ({ name: o.label, value: o.value, unit: '' }));
  if (added.length === 0) return merged;
  const general = merged.find((g) => g.group === '');
  if (general) general.specs.push(...added);
  else merged.push({ group: '', specs: added });
  return merged;
}
