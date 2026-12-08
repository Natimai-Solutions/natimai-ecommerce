/**
 * Guard: a list whose rows have an edit button also opens the record from its
 * name (`RowLink`), as the products list does — the shop owner looks for the
 * name, not the pencil. A new list with an edit button and no `RowLink` fails
 * here; a page where the name cannot open anything goes in `EXEMPT`, with why.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = join(__dirname, '../..');

/** Files with an edit pencil but no record name to click, and why. */
const EXEMPT: Record<string, string> = {
  // Rates are an append-only history: the pencil records a new rate for
  // the currency, it does not edit the row.
  'pages/CurrencyRatesPage.vue': 'rate history, the button adds a new rate',
  // Variants have no name, only option values and references.
  'components/ProductVariantsPanel.vue': 'variants have no name',
  // Toggles the manual edition of one AI-proposed field, not a record.
  'components/AiDraftCompare.vue': 'not a record list',
};

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (entry.endsWith('.vue')) out.push(full);
  }
  return out;
}

/** A tag's attributes, quoted values included (a `>` in one does not end it). */
const ATTRS = String.raw`((?:"[^"]*"|'[^']*'|[^>"'])*)`;
const BUTTON = new RegExp(String.raw`<q-btn\b${ATTRS}>`, 'g');

function hasEditButton(source: string): boolean {
  for (const match of source.matchAll(BUTTON)) {
    if (/(^|\s)icon="ph:pencil-simple"/.test(match[1] ?? '')) return true;
  }
  return false;
}

const FILES = ['pages', 'components'].flatMap((dir) => walk(join(SRC, dir)));

describe('record names open the record (RowLink)', () => {
  for (const file of FILES) {
    const name = relative(SRC, file);
    const source = readFileSync(file, 'utf8');
    if (!hasEditButton(source) || name in EXEMPT) continue;
    it(name, () => {
      expect(source, `${name}: edit button but the name is not a RowLink`).toContain('<RowLink');
    });
  }

  it('exempts only files that still have an edit button', () => {
    for (const name of Object.keys(EXEMPT)) {
      expect(hasEditButton(readFileSync(join(SRC, name), 'utf8')), name).toBe(true);
    }
  });

  it('RowLink is a real button, focusable and keyboard-operable', () => {
    const source = readFileSync(join(SRC, 'components/table/RowLink.vue'), 'utf8');
    expect(source).toMatch(/<button\s+type="button"/);
    expect(source).toContain(`@click="emit('open')"`);
    expect(source).toContain('&:focus-visible');
  });
});
