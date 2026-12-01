import { describe, expect, it } from 'vitest';
import { mergeVariantSpecs, type SpecGroup } from './variantSpecs';

const table: SpecGroup[] = [
  {
    group: 'Processeur',
    specs: [{ name: 'Famille de processeur', value: 'Core Ultra 5', unit: '' }],
  },
  {
    group: 'Mémoire',
    specs: [
      { name: 'Mémoire installée', value: '16', unit: 'Go' },
      { name: 'Type de mémoire', value: 'DDR5', unit: '' },
    ],
  },
];

describe('mergeVariantSpecs', () => {
  it('leaves the table as it is without overrides', () => {
    const merged = mergeVariantSpecs(table, []);
    expect(merged).toEqual(table);
    expect(merged).not.toBe(table);
  });

  it("replaces the parent's rows with the variant's own value", () => {
    const merged = mergeVariantSpecs(table, [
      {
        key: 'memory_gb',
        label: 'Mémoire RAM',
        value: '32 Go',
        replaces: [{ group: 'Mémoire', name: 'Mémoire installée' }],
      },
    ]);
    expect(merged[1]?.specs).toEqual([
      { name: 'Mémoire installée', value: '32 Go', unit: '' },
      { name: 'Type de mémoire', value: 'DDR5', unit: '' },
    ]);
    // The parent's table is not touched.
    expect(table[1]?.specs[0]?.value).toBe('16');
  });

  it('adds what only the variant has to a new general group', () => {
    const merged = mergeVariantSpecs(table, [
      { key: 'gpu_brand', label: 'Marque carte graphique', value: 'Nvidia', replaces: [] },
    ]);
    expect(merged).toHaveLength(3);
    expect(merged[2]).toEqual({
      group: '',
      specs: [{ name: 'Marque carte graphique', value: 'Nvidia', unit: '' }],
    });
  });

  it('adds to the existing general group, and when the named rows are missing', () => {
    const withGeneral: SpecGroup[] = [
      { group: '', specs: [{ name: 'Couleur', value: 'Noir', unit: '' }] },
      ...table,
    ];
    const merged = mergeVariantSpecs(withGeneral, [
      {
        key: 'screen_inches',
        label: "Taille d'écran",
        value: '16 pouces',
        replaces: [{ group: 'Écran', name: 'Diagonale' }],
      },
    ]);
    expect(merged).toHaveLength(3);
    expect(merged[0]?.specs.map((s) => s.name)).toEqual(['Couleur', "Taille d'écran"]);
  });
});
