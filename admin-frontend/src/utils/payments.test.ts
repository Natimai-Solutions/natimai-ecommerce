import { describe, expect, it } from 'vitest';

import { methodTypeLabel, providerLabel } from './payments';

describe('providerLabel', () => {
  // Without the i18n boot the message key itself comes back: the test reads
  // which name of the interface a code gets, whatever the language.
  const key = (name: string) => `method.provider_labels.${name}`;

  it('names the known providers', () => {
    expect(providerLabel('payzen')).toBe(key('card'));
    expect(providerLabel('paypal')).toBe(key('paypal'));
    expect(providerLabel('store_credit')).toBe(key('wallet'));
    expect(providerLabel('manual_cash')).toBe(key('cash'));
  });

  it('reads the manual methods from their code', () => {
    expect(providerLabel('manual_check')).toBe(key('cheque'));
    expect(providerLabel('manual_cheque_bank')).toBe(key('cheque'));
    expect(providerLabel('manual_transfer')).toBe(key('transfer'));
    expect(providerLabel('virement_sepa')).toBe(key('transfer'));
    expect(providerLabel('document_upload')).toBe(key('purchase_order'));
    expect(providerLabel('po_validation')).toBe(key('purchase_order'));
    expect(providerLabel('manual_other')).toBe(key('manual'));
  });

  it('shows a dash for nothing and echoes an unknown code', () => {
    expect(providerLabel(null)).toBe('—');
    expect(providerLabel(undefined)).toBe('—');
    expect(providerLabel('')).toBe('—');
    expect(providerLabel('stripe')).toBe('stripe');
  });
});

describe('methodTypeLabel', () => {
  it('words a known type from the interface, not from the API', () => {
    // Without the i18n boot the key itself comes back: it is the key that is
    // read, whatever the API named the type.
    expect(methodTypeLabel('manual_cash', 'Cash')).toBe('method.type_labels.manual_cash');
  });

  it('falls back on the API name for a type it does not know', () => {
    expect(methodTypeLabel('crypto', 'Crypto')).toBe('Crypto');
  });
});
