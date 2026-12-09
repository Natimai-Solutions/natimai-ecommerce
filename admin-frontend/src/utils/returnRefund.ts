/**
 * Refund of a received return (chantier « Retours », lot 4): what the screen
 * shows while the accountant enters a deduction, the fees and the return
 * postage. It mirrors the server's computation (`compute_amounts`,
 * `plan_allocation`) so the total and its spread are right before sending;
 * the server checks again and refuses a total that changed
 * (`expected_total`). Amounts are worked in minor units (whole francs, cents)
 * to avoid float drift.
 */

export type RefundKind = 'provider' | 'manual' | 'store_credit';

/** Payments refunded by a transfer to the customer's IBAN (the server's
 *  `MANUAL_REFUND_PROVIDERS`); a purchase order is refunded by hand too, but
 *  without bank details. */
export const IBAN_REFUND_PROVIDERS: readonly string[] = [
  'manual_transfer',
  'manual_check',
  'manual_cash',
];

export interface ProposalLineLike {
  order_line_id: string;
  amount: string;
}

export interface PaymentPlanLike {
  payment_id: string;
  provider_code: string;
  kind: string;
  amount: string;
}

export interface ProposalLike {
  lines: ProposalLineLike[];
  lines_amount: string;
  fees_available: string;
  return_shipping_allowed: boolean;
  refundable: string;
  invoice_available?: string | null;
  payments: PaymentPlanLike[];
  sources?: PaymentPlanLike[];
  balance_given_up?: boolean;
  /** Given-up balance, other returns still to refund: this share of the
   *  return's worth goes back (the last return gives back the rest). */
  balance_share_ratio?: string | null;
}

export interface RefundFormValues {
  /** Deduction per order line, in currency units (null or empty: none). */
  deductions: Record<string, number | string | null | undefined>;
  deductionReason: string;
  includeFees: boolean;
  returnShipping: number | string | null | undefined;
}

/** An error code of the shared catalogue, with its placeholders. */
export interface RefundIssue {
  code: string;
  details?: Record<string, string>;
  orderLineId?: string;
}

export interface PlannedRefund {
  payment_id: string;
  provider_code: string;
  kind: string;
  /** Minor units. */
  amount: number;
}

export interface RefundPreview {
  /** Every amount in minor units. */
  deduction: number;
  fees: number;
  returnShipping: number;
  /** What the credit note credits. */
  credited: number;
  /** What goes back to the customer. */
  total: number;
  /** The return postage the payments cannot give back: to the wallet. */
  postageToWallet: number;
  allocation: PlannedRefund[];
  /** A transfer, cheque or cash payment takes part: the team transfers. */
  usesManual: boolean;
  issues: RefundIssue[];
}

/** A decimal amount (string from the API or number typed) in minor units. */
export function toMinor(value: number | string | null | undefined, decimals: number): number {
  if (value === null || value === undefined || value === '') return 0;
  const n = typeof value === 'number' ? value : Number(String(value).replace(',', '.'));
  if (!Number.isFinite(n)) return Number.NaN;
  const scale = 10 ** decimals;
  // Half away from zero, as the server's ROUND_HALF_UP on positive amounts.
  return Math.sign(n) * Math.round(Math.abs(n) * scale + 1e-9);
}

/** Minor units back to a decimal string the API accepts. */
export function fromMinor(value: number, decimals: number): string {
  if (decimals <= 0) return String(Math.round(value));
  const sign = value < 0 ? '-' : '';
  const abs = Math.abs(Math.round(value));
  const scale = 10 ** decimals;
  const units = Math.floor(abs / scale);
  const rest = String(abs % scale).padStart(decimals, '0');
  return `${sign}${units}.${rest}`;
}

/**
 * Spread ``total`` over the payments in their order (card and PayPal first,
 * then the manual payments, then the store credit): each takes what it can
 * still give back, as the server does.
 */
export function allocateRefund(
  sources: readonly PaymentPlanLike[],
  total: number,
  decimals: number,
): PlannedRefund[] {
  const planned: PlannedRefund[] = [];
  let left = total;
  for (const source of sources) {
    if (left <= 0) break;
    const take = Math.min(left, toMinor(source.amount, decimals));
    if (!(take > 0)) continue;
    planned.push({
      payment_id: source.payment_id,
      provider_code: source.provider_code,
      kind: source.kind,
      amount: take,
    });
    left -= take;
  }
  return planned;
}

/** Whether a deduction may be entered on any line (one is worth something). */
export function hasRefundableLine(proposal: ProposalLike): boolean {
  return proposal.lines.some((line) => Number(line.amount) > 0);
}

/**
 * The refund the accountant is about to make, with what would make the
 * server refuse it (codes of the shared error catalogue). ``format`` renders
 * minor units as money for the placeholders of those messages.
 */
export function previewRefund(
  proposal: ProposalLike,
  form: RefundFormValues,
  options: { decimals: number; hasIban: boolean; format: (minor: number) => string },
): RefundPreview {
  const { decimals } = options;
  const issues: RefundIssue[] = [];

  let deduction = 0;
  for (const line of proposal.lines) {
    const amount = toMinor(line.amount, decimals);
    const value = toMinor(form.deductions[line.order_line_id], decimals);
    if (!Number.isFinite(value) || value < 0 || value > amount) {
      issues.push({ code: 'return.refund.deduction_invalid', orderLineId: line.order_line_id });
      continue;
    }
    deduction += value;
  }
  if (deduction > 0 && !form.deductionReason.trim()) {
    issues.push({ code: 'return.refund.deduction_reason_required' });
  }

  const feesAvailable = toMinor(proposal.fees_available, decimals);
  const fees = form.includeFees && feesAvailable > 0 ? feesAvailable : 0;

  let returnShipping = toMinor(form.returnShipping, decimals);
  if (!Number.isFinite(returnShipping) || returnShipping < 0) {
    issues.push({ code: 'return.refund.return_shipping_refused' });
    returnShipping = 0;
  } else if (returnShipping > 0 && !proposal.return_shipping_allowed) {
    issues.push({ code: 'return.refund.return_shipping_refused' });
  }

  const refundable = toMinor(proposal.refundable, decimals);
  const linesAmount = toMinor(proposal.lines_amount, decimals);
  const credited = linesAmount - deduction + fees;
  // What the payments give back for the goods and the fees.
  let goods = credited;
  if (proposal.balance_given_up) {
    // Only the deposit was collected: it goes back less what the shop keeps.
    const ratio =
      proposal.balance_share_ratio === null || proposal.balance_share_ratio === undefined
        ? null
        : Number(proposal.balance_share_ratio);
    if (ratio === null) {
      const kept = deduction + (feesAvailable - fees);
      goods = Math.max(0, refundable - kept);
    } else {
      // Half away from zero, as the server rounds.
      goods = Math.max(0, Math.round((linesAmount + fees) * ratio + 1e-9) - deduction);
    }
    goods = Math.min(goods, refundable);
  }
  const total = goods + returnShipping;

  if (total <= 0) {
    issues.push({ code: 'return.refund.nothing_to_refund' });
  } else if (goods > refundable) {
    issues.push({
      code: 'return.refund.exceeds_refundable',
      details: { requested: options.format(goods), refundable: options.format(refundable) },
    });
  }
  // The postage the payments cannot give back goes to the wallet.
  const postageToWallet = Math.max(0, total - refundable);
  if (proposal.invoice_available !== null && proposal.invoice_available !== undefined) {
    const available = toMinor(proposal.invoice_available, decimals);
    if (credited > available) {
      issues.push({
        code: 'return.refund.exceeds_invoice',
        details: {
          requested: options.format(credited),
          available: options.format(Math.max(0, available)),
        },
      });
    }
  }

  const sources = proposal.sources?.length ? proposal.sources : proposal.payments;
  const allocation =
    total > 0
      ? allocateRefund(sources, Math.min(total - postageToWallet, refundable), decimals)
      : [];
  const usesManual = allocation.some((plan) => plan.kind === 'manual');
  const needsIban = allocation.some(
    (plan) => plan.kind === 'manual' && IBAN_REFUND_PROVIDERS.includes(plan.provider_code),
  );
  if (needsIban && !options.hasIban) issues.push({ code: 'return.refund.iban_missing' });

  return {
    deduction,
    fees,
    returnShipping,
    credited,
    total,
    postageToWallet,
    allocation,
    usesManual,
    issues,
  };
}

/** The body of `POST /admin/returns/{id}/refund`. */
export function refundBody(
  proposal: ProposalLike,
  form: RefundFormValues,
  preview: RefundPreview,
  decimals: number,
): {
  line_deductions: { order_line_id: string; amount: string }[];
  deduction_reason: string | null;
  include_fees: boolean;
  return_shipping_amount: string;
  expected_total: string;
} {
  const lineDeductions = proposal.lines
    .map((line) => ({
      order_line_id: line.order_line_id,
      minor: toMinor(form.deductions[line.order_line_id], decimals),
    }))
    .filter((line) => line.minor > 0)
    .map((line) => ({
      order_line_id: line.order_line_id,
      amount: fromMinor(line.minor, decimals),
    }));
  return {
    line_deductions: lineDeductions,
    deduction_reason: preview.deduction > 0 ? form.deductionReason.trim() || null : null,
    include_fees: preview.fees > 0,
    return_shipping_amount: fromMinor(preview.returnShipping, decimals),
    expected_total: fromMinor(preview.total, decimals),
  };
}

/** Amount of the refunds of a kind still waiting (e.g. the transfer to make). */
export function pendingAmount(
  refunds: readonly { kind: string; status: string; amount: string }[],
  kind: RefundKind,
  decimals: number,
): number {
  return refunds
    .filter((refund) => refund.kind === kind && refund.status === 'pending')
    .reduce((sum, refund) => sum + toMinor(refund.amount, decimals), 0);
}
