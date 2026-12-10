import { describe, expect, it } from 'vitest';

import {
  creditNoteForReturn,
  ibanLooksValid,
  lineMax,
  lineRefusalKey,
  normalizeIban,
  reasonOpen,
  reasonRefusalKey,
  refundStateKey,
  requestedLines,
  returnReasonKey,
  returnStatusKey,
  returnStatusTone,
  shippingPaidBy,
} from './returns';

const eligibility = {
  reasons: ['defect', 'wrong_item'],
  order_refusals: { withdrawal: 'professional', defect: null, wrong_item: null },
};

const line = (id: string, returnable: number, refusals: Record<string, string | null> = {}) => ({
  order_line_id: id,
  returnable_quantity: returnable,
  refusals: { withdrawal: null, defect: null, wrong_item: null, ...refusals },
});

describe('return reasons', () => {
  it('opens only the reasons the server lists', () => {
    expect(reasonOpen(eligibility, 'defect')).toBe(true);
    expect(reasonOpen(eligibility, 'withdrawal')).toBe(false);
  });

  it('explains a closed reason by its order refusal', () => {
    expect(reasonRefusalKey(eligibility, 'withdrawal')).toBe('returns.order_refusal.professional');
    expect(reasonRefusalKey(eligibility, 'defect')).toBeNull();
    expect(reasonRefusalKey({ reasons: [], order_refusals: { defect: null } }, 'defect')).toBe(
      'returns.order_refusal.no_line',
    );
    expect(reasonRefusalKey({ reasons: [], order_refusals: { defect: 'mystery' } }, 'defect')).toBe(
      'returns.order_refusal.no_line',
    );
  });

  it('labels reasons, unknown ones included', () => {
    expect(returnReasonKey('wrong_item')).toBe('returns.reason.wrong_item');
    expect(returnReasonKey('other_thing')).toBe('returns.reason.other');
  });

  it('puts the return shipping on the customer for a withdrawal only', () => {
    expect(shippingPaidBy('withdrawal')).toBe('customer');
    expect(shippingPaidBy('defect')).toBe('shop');
    expect(shippingPaidBy('wrong_item')).toBe('shop');
  });
});

describe('return lines', () => {
  it('bounds a line by its returnable quantity and its refusal', () => {
    expect(lineMax(line('a', 3), 'defect')).toBe(3);
    expect(lineMax(line('a', 3, { withdrawal: 'not_returnable' }), 'withdrawal')).toBe(0);
    expect(lineMax(line('a', 3), null)).toBe(0);
  });

  it('explains a refused line', () => {
    expect(lineRefusalKey(line('a', 0, { defect: 'out_of_warranty' }), 'defect')).toBe(
      'returns.line_refusal.out_of_warranty',
    );
    expect(lineRefusalKey(line('a', 0, { defect: 'weird' }), 'defect')).toBe(
      'returns.line_refusal.other',
    );
    expect(lineRefusalKey(line('a', 0), 'defect')).toBe('returns.line_refusal.already_returned');
    expect(lineRefusalKey(line('a', 2), 'defect')).toBeNull();
  });

  it('sends only positive quantities, capped by the line', () => {
    const lines = [line('a', 2), line('b', 1, { defect: 'not_returnable' }), line('c', 4)];
    expect(requestedLines(lines, { a: 5, b: 1, c: 0 }, 'defect')).toEqual([
      { order_line_id: 'a', quantity: 2 },
    ]);
    expect(requestedLines(lines, { a: 1.7, c: -2 }, 'defect')).toEqual([
      { order_line_id: 'a', quantity: 1 },
    ]);
  });
});

describe('IBAN', () => {
  it('normalises spaces and case', () => {
    expect(normalizeIban(' fr14 2004 1010-0505 ')).toBe('FR14200410100505');
  });

  it('checks the format and the mod-97 checksum', () => {
    expect(ibanLooksValid('FR14 2004 1010 0505 0001 3M02 606')).toBe(true);
    expect(ibanLooksValid('GB82 WEST 1234 5698 7654 32')).toBe(true);
    expect(ibanLooksValid('FR15 2004 1010 0505 0001 3M02 606')).toBe(false);
    expect(ibanLooksValid('1234')).toBe(false);
  });
});

describe('return status', () => {
  it('labels and tones each status', () => {
    expect(returnStatusKey('requested')).toBe('returns.status.requested');
    expect(returnStatusKey('lost')).toBe('returns.status.other');
    expect(returnStatusTone('requested')).toBe('warn');
    expect(returnStatusTone('refunded')).toBe('ok');
    expect(returnStatusTone('rejected')).toBe('danger');
    expect(returnStatusTone('closed')).toBe('neutral');
  });
});

describe('refund of a return', () => {
  it('tells where the refund stands', () => {
    expect(refundStateKey('pending')).toBe('returns.refund_pending_text');
    expect(refundStateKey('refunded')).toBe('returns.refunded_text');
    expect(refundStateKey('none')).toBeNull();
    expect(refundStateKey(null)).toBeNull();
  });

  it('finds the credit note of a return by its number', () => {
    const notes = [
      { id: 'n1', return_number: null },
      { id: 'n2', return_number: 'RET-2026-0002' },
      { id: 'n3' },
    ];
    expect(creditNoteForReturn(notes, 'RET-2026-0002')?.id).toBe('n2');
    expect(creditNoteForReturn(notes, 'RET-2026-0009')).toBeNull();
    expect(creditNoteForReturn([], 'RET-2026-0002')).toBeNull();
  });
});
