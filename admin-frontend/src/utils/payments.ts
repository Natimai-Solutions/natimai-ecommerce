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

/** Libellé lisible d'un code de prestataire de paiement. */
export function providerLabel(code: string | null | undefined): string {
  if (!code) return '—';
  if (code === 'payzen') return 'Carte bancaire';
  if (code === 'paypal') return 'PayPal';
  // Not « Avoir »: that word is the credit note (AV-…) on the same screens.
  if (code === 'store_credit') return 'Porte-monnaie';
  if (code === 'manual_cash') return 'Espèces';
  if (code.startsWith('document') || code.startsWith('po_')) return 'Bon de commande';
  if (code.includes('check') || code.includes('cheque')) return 'Chèque';
  if (code.includes('transfer') || code.includes('virement')) return 'Virement';
  if (code.startsWith('manual')) return 'Paiement manuel';
  return code;
}
