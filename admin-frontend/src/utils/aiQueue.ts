/**
 * Pure helpers of the « Rédaction IA » screen (review queue, batches, costs),
 * kept apart from the page so they are unit-tested.
 */

/** What a key does in the review queue. */
export type ReviewAction = 'accept' | 'reject' | 'next' | 'previous';

const REVIEW_KEYS: Record<string, ReviewAction> = {
  a: 'accept',
  r: 'reject',
  n: 'next',
  j: 'next',
  ArrowDown: 'next',
  p: 'previous',
  k: 'previous',
  ArrowUp: 'previous',
};

interface KeyLike {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  target?: unknown;
}

function isTyping(target: unknown): boolean {
  if (!target || typeof target !== 'object') return false;
  const el = target as { tagName?: string; isContentEditable?: boolean };
  const tag = (el.tagName ?? '').toUpperCase();
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!el.isContentEditable;
}

/**
 * The queue action of a key press, or `null`: never while typing (a field
 * being edited, a filter) nor with a modifier (the browser's shortcuts).
 */
export function reviewAction(event: KeyLike): ReviewAction | null {
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  if (isTyping(event.target)) return null;
  return REVIEW_KEYS[event.key] ?? null;
}

/** The index to show after `action` in a list of `length` (clamped). */
export function moveIndex(index: number, length: number, action: 'next' | 'previous'): number {
  if (length <= 0) return -1;
  const next = action === 'next' ? index + 1 : index - 1;
  return Math.min(Math.max(next, 0), length - 1);
}

/**
 * After the draft at `index` left the list (accepted or rejected), the one
 * to show: the one that took its place, else the new last one.
 */
export function indexAfterRemoval(index: number, remaining: number): number {
  if (remaining <= 0) return -1;
  return Math.min(index, remaining - 1);
}

/** Monthly gauge: spent + reserved against the budget, in percent (0–100). */
export function budgetPct(
  spent: number | string,
  reserved: number | string,
  budget: number | string,
): number {
  const total = Number(budget);
  if (!Number.isFinite(total) || total <= 0) return 100;
  const used = Number(spent) + Number(reserved);
  return Math.min(100, Math.max(0, Math.round((used / total) * 100)));
}

/** Gauge tone: past the alert threshold it warns, full it is danger. */
export function budgetTone(pct: number, alertPct: number): 'ok' | 'warn' | 'danger' {
  if (pct >= 100) return 'danger';
  return pct >= alertPct ? 'warn' : 'ok';
}

/** A review time for people: « 45 s », « 3 min 20 s », « 1 h 05 min ». */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—';
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const minutes = Math.floor(s / 60);
  if (minutes < 60) {
    const rest = s % 60;
    return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
  }
  const hours = Math.floor(minutes / 60);
  return `${hours} h ${String(minutes % 60).padStart(2, '0')} min`;
}

/** Items of a batch still without an outcome (in progress at Anthropic). */
export function batchWaiting(batch: {
  items_total: number;
  succeeded_count: number;
  insufficient_count: number;
  refused_count: number;
  failed_count: number;
  expired_count: number;
  canceled_count: number;
}): number {
  const done =
    batch.succeeded_count +
    batch.insufficient_count +
    batch.refused_count +
    batch.failed_count +
    batch.expired_count +
    batch.canceled_count;
  return Math.max(0, batch.items_total - done);
}

/** Products left out of a batch, all reasons together. */
export function skippedTotal(skipped: Record<string, number | undefined>): number {
  return Object.values(skipped).reduce<number>((sum, n) => sum + (n ?? 0), 0);
}

/** Status tag tone of a batch. */
export function batchTone(status: string): 'ok' | 'warn' | 'danger' | 'neutral' {
  if (status === 'ended') return 'ok';
  if (status === 'failed') return 'danger';
  if (status === 'building' || status === 'submitted') return 'warn';
  return 'neutral';
}
