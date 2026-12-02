import { describe, expect, it } from 'vitest';

import {
  ROW_CLICK_IGNORE,
  choosableColumns,
  columnsStorageKey,
  parseHiddenColumns,
  readHiddenColumns,
  setColumnHidden,
  shouldOpenRow,
  visibleColumnNames,
  wantsNewTab,
  writeHiddenColumns,
  type ClosestLike,
  type StorageLike,
} from './tableView';

/** A click target whose ancestors match the given selectors. */
function target(...matching: string[]): ClosestLike {
  return {
    closest: (selector: string) =>
      selector
        .split(',')
        .map((s) => s.trim())
        .some((s) => matching.includes(s))
        ? {}
        : null,
  };
}

describe('shouldOpenRow', () => {
  it('opens on a plain cell', () => {
    expect(shouldOpenRow(target())).toBe(true);
  });

  it.each(['button', '.q-checkbox', '.q-toggle', '.q-field', 'a', '[data-row-click-ignore]'])(
    'keeps the own action of %s',
    (selector) => {
      expect(ROW_CLICK_IGNORE).toContain(selector);
      expect(shouldOpenRow(target(selector))).toBe(false);
    },
  );

  it('ignores the selection cell around the checkbox', () => {
    expect(shouldOpenRow(target('.q-table--col-auto-width'))).toBe(false);
  });

  it('does not open while text is being selected', () => {
    expect(shouldOpenRow(target(), 'SKU-123')).toBe(false);
    expect(shouldOpenRow(target(), '  ')).toBe(true);
  });

  it('opens when the target cannot be inspected', () => {
    expect(shouldOpenRow(null)).toBe(true);
  });
});

const COLUMNS = [
  { name: 'name', label: 'Name', required: true },
  { name: 'sku', label: 'SKU' },
  { name: 'price', label: 'Price' },
  { name: 'actions', label: '', required: true },
];
const NAMES = COLUMNS.map((c) => c.name);

describe('column chooser helpers', () => {
  it('keys the choice per user and per table', () => {
    expect(columnsStorageKey('u1', 'products')).toBe('natimai-admin-columns:u1:products');
    expect(columnsStorageKey(null, 'products')).toBe('natimai-admin-columns:anonymous:products');
  });

  it('parses the stored list, dropping unknown and duplicate names', () => {
    expect(parseHiddenColumns('["sku","gone","sku"]', NAMES)).toEqual(['sku']);
    expect(parseHiddenColumns('[]', NAMES)).toEqual([]);
  });

  it('falls back to the defaults on nothing or garbage', () => {
    expect(parseHiddenColumns(null, NAMES)).toBeNull();
    expect(parseHiddenColumns('{', NAMES)).toBeNull();
    expect(parseHiddenColumns('{"a":1}', NAMES)).toBeNull();
  });

  it('always shows required columns', () => {
    expect(visibleColumnNames(COLUMNS, ['sku', 'name', 'actions'])).toEqual([
      'name',
      'price',
      'actions',
    ]);
  });

  it('offers only the optional columns', () => {
    expect(choosableColumns(COLUMNS).map((c) => c.name)).toEqual(['sku', 'price']);
  });

  it('hides and shows a column', () => {
    const hidden = setColumnHidden(COLUMNS, [], 'price', true);
    expect(hidden).toEqual(['price']);
    expect(setColumnHidden(COLUMNS, hidden, 'price', false)).toEqual([]);
  });

  it('keeps one column when none is required', () => {
    const optional = [{ name: 'a' }, { name: 'b' }];
    expect(setColumnHidden(optional, ['a'], 'b', true)).toEqual(['a']);
  });

  it('reads and writes through a storage, surviving a blocked one', () => {
    const data = new Map<string, string>();
    const storage: StorageLike = {
      getItem: (k) => data.get(k) ?? null,
      setItem: (k, v) => void data.set(k, v),
      removeItem: (k) => void data.delete(k),
    };
    writeHiddenColumns(storage, 'k', ['sku']);
    expect(readHiddenColumns(storage, 'k', NAMES)).toEqual(['sku']);
    writeHiddenColumns(storage, 'k', null);
    expect(readHiddenColumns(storage, 'k', NAMES)).toBeNull();

    const blocked: StorageLike = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
      removeItem: () => {
        throw new Error('blocked');
      },
    };
    expect(readHiddenColumns(blocked, 'k', NAMES)).toBeNull();
    expect(() => writeHiddenColumns(blocked, 'k', ['sku'])).not.toThrow();
  });
});

describe('wantsNewTab', () => {
  it('follows the modifier keys of a link click', () => {
    expect(wantsNewTab({ ctrlKey: true })).toBe(true);
    expect(wantsNewTab({ metaKey: true })).toBe(true);
    expect(wantsNewTab({ shiftKey: true })).toBe(true);
    expect(wantsNewTab({})).toBe(false);
    expect(wantsNewTab(null)).toBe(false);
  });
});
