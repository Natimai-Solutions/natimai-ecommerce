/**
 * Guard: a list whose rows have an edit button also opens the record from its
 * name (`RowLink`), as the products list does — the shop owner looks for the
 * name, not the pencil. A new list with an edit button and no `RowLink` fails
 * here; a page where the name cannot open anything goes in `EXEMPT`, with why.
 *
 * A heuristic on the source text (vitest here does not mount components): an
 * edit button is a `<q-btn>` whose `icon` or bound `:icon` names
 * `ph:pencil-simple`; the file passes when one of its `RowLink`s calls the
 * same handler as one of its pencils. A `<CrudPage>` table (no `#list`, no
 * `#body-cell-actions` of the page's own) draws a pencil calling the
 * resource's `openEdit`, and its `link-column` is a `RowLink` calling it too.
 * It does not see an edit action in a menu or behind another icon, nor a
 * second list of the same file left without a `RowLink`.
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

/** Literal `ph:pencil-simple`, alone or inside a bound expression. */
const PENCIL = /(^|\s)(icon="ph:pencil-simple"|:icon="[^"]*'ph:pencil-simple'[^"]*")/;
/** The function an event handler calls: `@click.stop="openEdit(row)"` → `openEdit`. */
const handlerOf = (attrs: string, event: string): string | null =>
  new RegExp(String.raw`@${event}(?:\.[\w.]+)?="\s*(?:\(\)\s*=>\s*)?([\w$]+)`).exec(attrs)?.[1] ??
  null;

/** The attributes of the file's `<CrudPage>` tags whose table draws the pencil. */
function crudTables(source: string): string[] {
  if (/#list\b|#body-cell-actions\b/.test(source)) return [];
  const tag = new RegExp(String.raw`<CrudPage\b${ATTRS}>`, 'g');
  return [...source.matchAll(tag)].map((m) => m[1] ?? '');
}

/** The handlers of the file's pencil buttons (`''` for a pencil without `@click`). */
function editHandlers(source: string): string[] {
  const out: string[] = [];
  for (const match of source.matchAll(BUTTON)) {
    const attrs = match[1] ?? '';
    if (PENCIL.test(attrs)) out.push(handlerOf(attrs, 'click') ?? '');
  }
  return [...out, ...crudTables(source).map(() => 'openEdit')];
}

const hasEditButton = (source: string): boolean => editHandlers(source).length > 0;

/** The handlers the file's `RowLink`s call on `open`. */
function rowLinkHandlers(source: string): string[] {
  const tag = new RegExp(String.raw`<RowLink\b${ATTRS}>`, 'g');
  const links = [...source.matchAll(tag)].map((m) => handlerOf(m[1] ?? '', 'open') ?? '');
  for (const attrs of crudTables(source)) {
    if (/(^|\s)link-column="[^"]+"/.test(attrs)) links.push('openEdit');
  }
  return links;
}

const FILES = ['pages', 'components'].flatMap((dir) => walk(join(SRC, dir)));

describe('record names open the record (RowLink)', () => {
  for (const file of FILES) {
    const name = relative(SRC, file);
    const source = readFileSync(file, 'utf8');
    if (!hasEditButton(source) || name in EXEMPT) continue;
    it(name, () => {
      const edits = editHandlers(source);
      const links = rowLinkHandlers(source);
      expect(links.length, `${name}: edit button but the name is not a RowLink`).toBeGreaterThan(0);
      expect(
        links.some((h) => h !== '' && edits.includes(h)),
        `${name}: no RowLink calls the edit button's handler (${edits.join(', ')})`,
      ).toBe(true);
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
