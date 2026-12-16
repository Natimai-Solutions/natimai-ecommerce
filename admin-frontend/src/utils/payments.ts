import { labels } from '@/i18n/global';

/** The types of payment method the back office names itself. */
const METHOD_TYPE_LABELS: Record<string, string> = labels({
  manual_cash: 'method.type_labels.manual_cash',
  manual_check: 'method.type_labels.manual_check',
  manual_transfer: 'method.type_labels.manual_transfer',
  paypal: 'method.type_labels.paypal',
  payzen: 'method.type_labels.payzen',
  po_public: 'method.type_labels.po_public',
});

/**
 * Name of a payment method type (`manual_cash`…) in the interface language;
 * `fallback` (the API's English name) for a type added to the code since.
 */
export function methodTypeLabel(code: string, fallback: string): string {
  return METHOD_TYPE_LABELS[code] ?? fallback;
}

/** How the back office names the payment providers, by family. */
const PROVIDER_LABELS = labels({
  card: 'method.provider_labels.card',
  cash: 'method.provider_labels.cash',
  cheque: 'method.provider_labels.cheque',
  manual: 'method.provider_labels.manual',
  paypal: 'method.provider_labels.paypal',
  purchase_order: 'method.provider_labels.purchase_order',
  transfer: 'method.provider_labels.transfer',
  wallet: 'method.provider_labels.wallet',
});

/** Readable name of a payment provider code, in the interface language. */
export function providerLabel(code: string | null | undefined): string {
  if (!code) return '—';
  if (code === 'payzen') return PROVIDER_LABELS.card;
  if (code === 'paypal') return PROVIDER_LABELS.paypal;
  // Not the credit note (AV-…) shown on the same screens: the wallet.
  if (code === 'store_credit') return PROVIDER_LABELS.wallet;
  if (code === 'manual_cash') return PROVIDER_LABELS.cash;
  if (code.startsWith('document') || code.startsWith('po_')) return PROVIDER_LABELS.purchase_order;
  if (code.includes('check') || code.includes('cheque')) return PROVIDER_LABELS.cheque;
  if (code.includes('transfer') || code.includes('virement')) return PROVIDER_LABELS.transfer;
  if (code.startsWith('manual')) return PROVIDER_LABELS.manual;
  return code;
}
