import { describe, expect, it } from 'vitest';

import {
  allocateRefund,
  fromMinor,
  hasRefundableLine,
  pendingAmount,
  previewRefund,
  refundBody,
  toMinor,
  type ProposalLike,
  type RefundFormValues,
} from './returnRefund';

const format = (minor: number) => `${minor}`;

function proposal(overrides: Partial<ProposalLike> = {}): ProposalLike {
  return {
    lines: [
      { order_line_id: 'a', amount: '3000' },
      { order_line_id: 'b', amount: '19000' },
    ],
    lines_amount: '22000',
    fees_available: '1000',
    return_shipping_allowed: false,
    refundable: '23000',
    invoice_available: '23000',
    payments: [{ payment_id: 'p1', provider_code: 'payzen', kind: 'provider', amount: '23000' }],
    sources: [{ payment_id: 'p1', provider_code: 'payzen', kind: 'provider', amount: '23000' }],
    balance_given_up: false,
    ...overrides,
  };
}

function form(overrides: Partial<RefundFormValues> = {}): RefundFormValues {
  return {
    deductions: {},
    deductionReason: '',
    includeFees: true,
    returnShipping: null,
    ...overrides,
  };
}

describe('toMinor / fromMinor', () => {
  it('works in whole francs and in cents', () => {
    expect(toMinor('3000', 0)).toBe(3000);
    expect(toMinor('12.345', 2)).toBe(1235);
    expect(toMinor('0.29', 2)).toBe(29);
    expect(toMinor('1,5', 2)).toBe(150);
    expect(toMinor(null, 2)).toBe(0);
    expect(toMinor('', 2)).toBe(0);
    expect(toMinor('abc', 2)).toBeNaN();
    expect(fromMinor(1235, 2)).toBe('12.35');
    expect(fromMinor(5, 2)).toBe('0.05');
    expect(fromMinor(3000, 0)).toBe('3000');
  });
});

describe('allocateRefund', () => {
  const sources = [
    { payment_id: 'card', provider_code: 'payzen', kind: 'provider', amount: '7000' },
    { payment_id: 'wire', provider_code: 'manual_transfer', kind: 'manual', amount: '2000' },
    { payment_id: 'wallet', provider_code: 'store_credit', kind: 'store_credit', amount: '3000' },
  ];

  it('fills the payments in their order, each up to what it can give back', () => {
    expect(allocateRefund(sources, 8000, 0).map((p) => [p.payment_id, p.amount])).toEqual([
      ['card', 7000],
      ['wire', 1000],
    ]);
    expect(allocateRefund(sources, 12000, 0).map((p) => p.amount)).toEqual([7000, 2000, 3000]);
    expect(allocateRefund(sources, 0, 0)).toEqual([]);
  });
});

describe('previewRefund', () => {
  const options = { decimals: 0, hasIban: true, format };

  it('gives the default total: lines and fees', () => {
    const preview = previewRefund(proposal(), form(), options);
    expect(preview.total).toBe(23000);
    expect(preview.credited).toBe(23000);
    expect(preview.fees).toBe(1000);
    expect(preview.issues).toEqual([]);
    expect(preview.allocation).toEqual([
      { payment_id: 'p1', provider_code: 'payzen', kind: 'provider', amount: 23000 },
    ]);
  });

  it('lowers the total by a deduction, which needs a reason', () => {
    const without = previewRefund(proposal(), form({ deductions: { b: '4000' } }), options);
    expect(without.total).toBe(19000);
    expect(without.issues.map((i) => i.code)).toEqual(['return.refund.deduction_reason_required']);
    const withReason = previewRefund(
      proposal(),
      form({ deductions: { b: 4000 }, deductionReason: 'Scratched' }),
      options,
    );
    expect(withReason.issues).toEqual([]);
    expect(withReason.deduction).toBe(4000);
  });

  it('refuses a deduction above its line or negative', () => {
    const preview = previewRefund(
      proposal(),
      form({ deductions: { a: '3001', b: -1 }, deductionReason: 'x' }),
      options,
    );
    expect(preview.issues.filter((i) => i.code === 'return.refund.deduction_invalid')).toEqual([
      { code: 'return.refund.deduction_invalid', orderLineId: 'a' },
      { code: 'return.refund.deduction_invalid', orderLineId: 'b' },
    ]);
  });

  it('keeps the fees out when not ticked', () => {
    const preview = previewRefund(proposal(), form({ includeFees: false }), options);
    expect(preview.total).toBe(22000);
    expect(preview.fees).toBe(0);
  });

  it('adds the return postage when the shop pays it, outside the credit note', () => {
    const p = proposal({ return_shipping_allowed: true, refundable: '30000' });
    const preview = previewRefund(p, form({ returnShipping: '800' }), options);
    expect(preview.total).toBe(23800);
    expect(preview.credited).toBe(23000);
    expect(preview.issues).toEqual([]);
    const refused = previewRefund(proposal(), form({ returnShipping: 800 }), options);
    expect(refused.issues.map((i) => i.code)).toContain('return.refund.return_shipping_refused');
  });

  it('flags a total above what the payments or the invoice can give back', () => {
    // The goods and the fees are capped by the payments (the return postage
    // beyond them goes to the wallet).
    const p = proposal({ return_shipping_allowed: true, refundable: '20000' });
    const preview = previewRefund(p, form({ returnShipping: 500 }), options);
    expect(preview.issues).toEqual([
      {
        code: 'return.refund.exceeds_refundable',
        details: { requested: '23000', refundable: '20000' },
      },
    ]);
    const invoice = previewRefund(
      proposal({ invoice_available: '20000', refundable: '30000' }),
      form(),
      options,
    );
    expect(invoice.issues.map((i) => i.code)).toEqual(['return.refund.exceeds_invoice']);
  });

  it('says when nothing would go back', () => {
    const p = proposal({
      lines: [{ order_line_id: 'a', amount: '3000' }],
      lines_amount: '3000',
      fees_available: '0',
    });
    const preview = previewRefund(
      p,
      form({ deductions: { a: 3000 }, deductionReason: 'Broken' }),
      options,
    );
    expect(preview.issues.map((i) => i.code)).toEqual(['return.refund.nothing_to_refund']);
    expect(preview.allocation).toEqual([]);
  });

  it('gives back the deposit less what the shop keeps when the balance is given up', () => {
    const p = proposal({
      lines: [{ order_line_id: 'a', amount: '10000' }],
      lines_amount: '10000',
      fees_available: '500',
      refundable: '3000',
      invoice_available: null,
      balance_given_up: true,
    });
    expect(previewRefund(p, form({ includeFees: false }), options).total).toBe(2500);
    expect(
      previewRefund(p, form({ deductions: { a: 1000 }, deductionReason: 'Dented' }), options).total,
    ).toBe(2000);
  });

  it('spreads a changed total over every source and asks for an IBAN for a transfer', () => {
    const p = proposal({
      sources: [
        { payment_id: 'card', provider_code: 'payzen', kind: 'provider', amount: '20000' },
        { payment_id: 'wire', provider_code: 'manual_transfer', kind: 'manual', amount: '3000' },
      ],
    });
    const preview = previewRefund(p, form(), { ...options, hasIban: false });
    expect(preview.allocation.map((a) => [a.payment_id, a.amount])).toEqual([
      ['card', 20000],
      ['wire', 3000],
    ]);
    expect(preview.usesManual).toBe(true);
    expect(preview.issues.map((i) => i.code)).toEqual(['return.refund.iban_missing']);
    // Without the sources (older server) the default plan is used.
    const fallback = previewRefund(proposal({ sources: [] }), form(), options);
    expect(fallback.allocation.map((a) => a.payment_id)).toEqual(['p1']);
  });
});

describe('previewRefund, review fixes', () => {
  const options = { decimals: 0, hasIban: false, format };

  it('needs no IBAN for a purchase order, as the server', () => {
    const p = proposal({
      sources: [{ payment_id: 'po', provider_code: 'po_public', kind: 'manual', amount: '23000' }],
    });
    const preview = previewRefund(p, form(), options);
    expect(preview.usesManual).toBe(true);
    expect(preview.issues).toEqual([]);
  });

  it('gives back only its share of the deposit while another return waits', () => {
    const p = proposal({
      lines: [{ order_line_id: 'a', amount: '6000' }],
      lines_amount: '6000',
      fees_available: '0',
      refundable: '3000',
      invoice_available: null,
      balance_given_up: true,
      balance_share_ratio: '0.3',
    });
    expect(previewRefund(p, form(), options).total).toBe(1800);
    expect(
      previewRefund(p, form({ deductions: { a: 1000 }, deductionReason: 'Dented' }), options).total,
    ).toBe(800);
  });

  it('sends the return postage the payments cannot give back to the wallet', () => {
    const p = proposal({
      lines: [{ order_line_id: 'a', amount: '10000' }],
      lines_amount: '10000',
      fees_available: '0',
      refundable: '10000',
      invoice_available: '10000',
      return_shipping_allowed: true,
      sources: [{ payment_id: 'p1', provider_code: 'payzen', kind: 'provider', amount: '10000' }],
    });
    const preview = previewRefund(p, form({ returnShipping: 800 }), options);
    expect(preview.issues).toEqual([]);
    expect(preview.total).toBe(10800);
    expect(preview.postageToWallet).toBe(800);
    expect(preview.allocation.map((a) => a.amount)).toEqual([10000]);
  });
});

describe('refundBody', () => {
  it('sends only the lines with a deduction, and the total shown', () => {
    const f = form({ deductions: { a: '0', b: '1234.5' }, deductionReason: '  Scratched ' });
    const p = proposal({ lines_amount: '22000.00' });
    const preview = previewRefund(p, f, { decimals: 2, hasIban: true, format });
    expect(refundBody(p, f, preview, 2)).toEqual({
      line_deductions: [{ order_line_id: 'b', amount: '1234.50' }],
      deduction_reason: 'Scratched',
      include_fees: true,
      return_shipping_amount: '0.00',
      expected_total: '21765.50',
    });
  });

  it('drops the reason without a deduction and the fees when none are left', () => {
    const p = proposal({ fees_available: '0' });
    const f = form({ deductionReason: 'unused' });
    const preview = previewRefund(p, f, { decimals: 0, hasIban: true, format });
    expect(refundBody(p, f, preview, 0)).toMatchObject({
      deduction_reason: null,
      include_fees: false,
      expected_total: '22000',
    });
  });
});

describe('hasRefundableLine / pendingAmount', () => {
  it('reads the proposal and the refunds', () => {
    expect(hasRefundableLine(proposal())).toBe(true);
    expect(hasRefundableLine(proposal({ lines: [{ order_line_id: 'a', amount: '0' }] }))).toBe(
      false,
    );
    const refunds = [
      { kind: 'manual', status: 'pending', amount: '1200' },
      { kind: 'manual', status: 'completed', amount: '300' },
      { kind: 'provider', status: 'pending', amount: '50' },
    ];
    expect(pendingAmount(refunds, 'manual', 0)).toBe(1200);
    expect(pendingAmount(refunds, 'provider', 0)).toBe(50);
  });
});
