import type { StatusTone } from '@app/ui/statusTone';

/**
 * Pure helpers of the return form (chantier « Retours », lot 2). The server
 * decides; these only shape what the form offers and sends. Labels are
 * message keys under `returns.*`.
 */

export const RETURN_REASONS = ['withdrawal', 'defect', 'wrong_item'] as const;
export type ReturnReasonCode = (typeof RETURN_REASONS)[number];

/** Order-level refusal codes the storefront knows how to explain. */
const ORDER_REFUSALS = new Set([
  'closed',
  'not_delivered',
  'professional',
  'no_withdrawal',
  'expired',
]);
/** Line-level refusal codes the storefront knows how to explain. */
const LINE_REFUSALS = new Set(['not_returnable', 'already_returned', 'out_of_warranty']);
const STATUSES = new Set([
  'requested',
  'accepted',
  'rejected',
  'received',
  'refund_pending',
  'refunded',
  'closed',
]);

interface EligibilityLike {
  reasons: string[];
  order_refusals: Record<string, string | null>;
}

interface LineLike {
  order_line_id: string;
  returnable_quantity: number;
  refusals: Record<string, string | null>;
}

/** The reason may be chosen now (the server listed it as open). */
export function reasonOpen(eligibility: EligibilityLike, reason: string): boolean {
  return eligibility.reasons.includes(reason);
}

/** Message key explaining why a reason is closed for the whole order, or null. */
export function reasonRefusalKey(eligibility: EligibilityLike, reason: string): string | null {
  if (reasonOpen(eligibility, reason)) return null;
  const code = eligibility.order_refusals[reason];
  if (code && ORDER_REFUSALS.has(code)) return `returns.order_refusal.${code}`;
  // Open at order level but no line qualifies (all refused or returned).
  return 'returns.order_refusal.no_line';
}

/** How many units of the line may be asked for under this reason. */
export function lineMax(line: LineLike, reason: string | null): number {
  if (!reason || line.refusals[reason]) return 0;
  return Math.max(0, line.returnable_quantity);
}

/** Message key explaining why the line cannot be returned for the reason, or null. */
export function lineRefusalKey(line: LineLike, reason: string | null): string | null {
  if (!reason) return null;
  const code = line.refusals[reason];
  if (code)
    return LINE_REFUSALS.has(code) ? `returns.line_refusal.${code}` : 'returns.line_refusal.other';
  return line.returnable_quantity > 0 ? null : 'returns.line_refusal.already_returned';
}

/** Who pays the return shipping: the customer for a withdrawal, the shop otherwise. */
export function shippingPaidBy(reason: string): 'customer' | 'shop' {
  return reason === 'withdrawal' ? 'customer' : 'shop';
}

/** Spaces out, upper case: what the customer typed, comparable. */
export function normalizeIban(raw: string): string {
  return raw.replace(/[\s-]+/g, '').toUpperCase();
}

/**
 * Format and ISO 13616 checksum (mod 97), for an early hint in the form.
 * The server checks again and has the last word.
 */
export function ibanLooksValid(raw: string): boolean {
  const iban = normalizeIban(raw);
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(iban)) return false;
  const rearranged = iban.slice(4) + iban.slice(0, 4);
  let remainder = 0;
  for (const char of rearranged) {
    const value = /\d/.test(char) ? char : String(char.charCodeAt(0) - 55);
    for (const digit of value) remainder = (remainder * 10 + Number(digit)) % 97;
  }
  return remainder === 1;
}

/** Lines with a positive quantity, bounded by what each line allows. */
export function requestedLines(
  lines: LineLike[],
  quantities: Record<string, number>,
  reason: string | null,
): { order_line_id: string; quantity: number }[] {
  return lines
    .map((line) => {
      const asked = Math.floor(Number(quantities[line.order_line_id] ?? 0) || 0);
      return {
        order_line_id: line.order_line_id,
        quantity: Math.min(Math.max(asked, 0), lineMax(line, reason)),
      };
    })
    .filter((line) => line.quantity > 0);
}

/** Message key of a return status (unknown statuses fall back to `other`). */
export function returnStatusKey(status: string): string {
  return STATUSES.has(status) ? `returns.status.${status}` : 'returns.status.other';
}

export function returnStatusTone(status: string): StatusTone {
  switch (status) {
    case 'requested':
      return 'warn';
    case 'accepted':
    case 'refunded':
      return 'ok';
    case 'rejected':
      return 'danger';
    default:
      return 'neutral';
  }
}

/**
 * Message key telling the customer where the refund of a return stands
 * (`refund_state` of the API), or null when no refund was made.
 */
export function refundStateKey(refundState: string | null | undefined): string | null {
  if (refundState === 'pending') return 'returns.refund_pending_text';
  if (refundState === 'refunded') return 'returns.refunded_text';
  return null;
}

/** The credit note issued for a return, found by the return's number. */
export function creditNoteForReturn<T extends { return_number?: string | null }>(
  notes: readonly T[],
  returnNumber: string,
): T | null {
  return notes.find((note) => !!note.return_number && note.return_number === returnNumber) ?? null;
}

/** Message key of a return reason. */
export function returnReasonKey(reason: string): string {
  return (RETURN_REASONS as readonly string[]).includes(reason)
    ? `returns.reason.${reason}`
    : 'returns.reason.other';
}
