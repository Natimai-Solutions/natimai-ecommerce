/**
 * Wide back-office lists (decision of 01/12/2026): the whole row opens the
 * record, secondary actions sit in one « … » menu, and each staff member
 * picks the columns shown (remembered in this browser).
 *
 * Pure helpers here; `useColumnChooser` and the `ColumnChooser` /
 * `RowActionsMenu` components build on them.
 */

/** What a click inside a row may land on (only `closest` is needed). */
export interface ClosestLike {
  closest(selector: string): unknown;
}

/**
 * Elements that keep their own action inside a clickable row: buttons,
 * links, form fields, toggles, the selection checkbox, anything focusable,
 * and whatever a page marks with `data-row-click-ignore`.
 */
export const ROW_CLICK_IGNORE = [
  'a',
  'button',
  'input',
  'select',
  'textarea',
  'label',
  '[role="button"]',
  '[role="checkbox"]',
  '[role="switch"]',
  '[role="combobox"]',
  '[role="menuitem"]',
  '.q-btn',
  '.q-checkbox',
  '.q-toggle',
  '.q-field',
  '.q-chip--clickable',
  // Quasar's selection cell: a click beside the checkbox still selects nothing.
  '.q-table--col-auto-width',
  '[data-row-click-ignore]',
].join(', ');

/**
 * Whether a click on a table row should open the record: not when it lands
 * on an element with its own action, nor when the user was selecting text
 * (copying a reference must not open a form).
 */
export function shouldOpenRow(target: ClosestLike | null | undefined, selectedText = ''): boolean {
  if (selectedText.trim()) return false;
  if (!target || typeof target.closest !== 'function') return true;
  return !target.closest(ROW_CLICK_IGNORE);
}

/** The modifier keys of a click (only these are read). */
export interface ClickModifiers {
  ctrlKey?: boolean;
  metaKey?: boolean;
  shiftKey?: boolean;
}

/**
 * Whether a row click asks for a new tab or window (Ctrl / Cmd / Shift), as
 * it would on a link: the list the user filtered stays where it is.
 */
export function wantsNewTab(event: ClickModifiers | null | undefined): boolean {
  return !!event && !!(event.ctrlKey || event.metaKey || event.shiftKey);
}

/** The text currently selected in the page (empty outside a browser). */
export function currentSelectionText(): string {
  try {
    return typeof window === 'undefined' ? '' : (window.getSelection()?.toString() ?? '');
  } catch {
    return '';
  }
}

// --- Column chooser ---------------------------------------------------------

export interface ChoosableColumn {
  name: string;
  label?: string;
  /** Always shown (the identifier, the « … » menu): not offered in the chooser. */
  required?: boolean;
}

const STORAGE_PREFIX = 'natimai-admin-columns';

/** One key per staff member and per table. */
export function columnsStorageKey(userId: string | null | undefined, table: string): string {
  return `${STORAGE_PREFIX}:${userId || 'anonymous'}:${table}`;
}

/**
 * Reads the stored hidden columns. `null` when nothing (valid) was stored:
 * the page's defaults apply. Unknown names (a column removed since) are
 * dropped; a column added later is therefore shown by default.
 */
export function parseHiddenColumns(raw: string | null, known: readonly string[]): string[] | null {
  if (raw == null) return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value)) return null;
    const knownSet = new Set(known);
    return [...new Set(value.filter((v): v is string => typeof v === 'string' && knownSet.has(v)))];
  } catch {
    return null;
  }
}

/** Names passed to `q-table`'s `visible-columns` (required ones always kept). */
export function visibleColumnNames(
  columns: readonly ChoosableColumn[],
  hidden: readonly string[],
): string[] {
  const hiddenSet = new Set(hidden);
  return columns.filter((c) => c.required || !hiddenSet.has(c.name)).map((c) => c.name);
}

/** The columns offered in the chooser: every non-required one. */
export function choosableColumns<T extends ChoosableColumn>(columns: readonly T[]): T[] {
  return columns.filter((c) => !c.required);
}

/** Shows or hides one column; at least one optional column stays visible. */
export function setColumnHidden(
  columns: readonly ChoosableColumn[],
  hidden: readonly string[],
  name: string,
  hide: boolean,
): string[] {
  const next = new Set(hidden);
  if (hide) next.add(name);
  else next.delete(name);
  const optional = choosableColumns(columns);
  const anyRequired = columns.some((c) => c.required);
  if (!anyRequired && optional.length && optional.every((c) => next.has(c.name))) {
    return [...hidden];
  }
  return optional.map((c) => c.name).filter((n) => next.has(n));
}

/** Minimal `Storage` surface, so the helpers run (and are tested) anywhere. */
export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export function readHiddenColumns(
  storage: StorageLike | null | undefined,
  key: string,
  known: readonly string[],
): string[] | null {
  try {
    return parseHiddenColumns(storage?.getItem(key) ?? null, known);
  } catch {
    // Storage blocked (private browsing): the defaults apply.
    return null;
  }
}

/** Stores the choice; `null` forgets it (back to the page's defaults). */
export function writeHiddenColumns(
  storage: StorageLike | null | undefined,
  key: string,
  hidden: readonly string[] | null,
): void {
  try {
    if (hidden === null) storage?.removeItem(key);
    else storage?.setItem(key, JSON.stringify(hidden));
  } catch {
    // Storage unavailable: the choice lasts for this page view.
  }
}

/** `window.localStorage` when reachable. */
export function browserStorage(): StorageLike | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}
