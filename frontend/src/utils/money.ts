import { formatMoney } from '@app/utils';

/**
 * Montant « qui fait foi » (commande, facture, solde) dans la devise figée sur
 * la commande, jamais dans la devise d'affichage choisie par le visiteur.
 * Les commandes antérieures à la colonne `currency` retombent sur la devise
 * de référence de la boutique.
 */
export function orderMoney(
  raw: string | number | null | undefined,
  currency: string | null | undefined,
  referenceCurrency = 'XPF',
): string {
  const value = typeof raw === 'number' ? raw : Number.parseFloat(raw ?? '');
  return formatMoney(Number.isFinite(value) ? value : Number.NaN, currency || referenceCurrency);
}

/**
 * `a − b` for two decimal amounts of the API (never below zero), as a decimal
 * string: e.g. the promo code's part of a discount, the total less the
 * configurations' part.
 */
export function amountMinus(
  a: string | number | null | undefined,
  b: string | number | null | undefined,
): string {
  const left = typeof a === 'number' ? a : Number.parseFloat(a ?? '');
  const right = typeof b === 'number' ? b : Number.parseFloat(b ?? '');
  const diff = (Number.isFinite(left) ? left : 0) - (Number.isFinite(right) ? right : 0);
  return Math.max(diff, 0).toFixed(2);
}

/** Vrai si le montant décimal renvoyé par l'API est strictement positif. */
export function isPositiveAmount(raw: string | number | null | undefined): boolean {
  const value = typeof raw === 'number' ? raw : Number.parseFloat(raw ?? '');
  return Number.isFinite(value) && value > 0;
}
