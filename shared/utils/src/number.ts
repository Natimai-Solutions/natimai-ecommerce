/**
 * Numbers and percentages in the language of the interface
 * (`configureFormatting`): "12 500,5" and "40 %" in French, "12,500.5" and
 * "40%" in English. Amounts go through `formatMoney` instead.
 */

import { intlLocale } from './format'

/** The number, or null when there is none (null, undefined, '') or it is not finite. */
function finite(value: number | string | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) ? n : null
}

/**
 * A number with at most `maxDecimals` decimals; no number gives "—".
 *
 * @example (French)
 *   formatNumber(12500.456)  // "12 500,46"
 *   formatNumber('4.5', 0)   // "5"
 */
export function formatNumber(value: number | string | null | undefined, maxDecimals = 2): string {
  const n = finite(value)
  if (n === null) return '—'
  return new Intl.NumberFormat(intlLocale(), { maximumFractionDigits: maxDecimals }).format(n)
}

/**
 * A percentage given as such (40 means 40 %, not 4 000 %), with at most
 * `maxDecimals` decimals; no number gives "—".
 *
 * @example (French)
 *   formatPercent(40)        // "40 %"
 *   formatPercent('12.345')  // "12,35 %"
 * @example (English)
 *   formatPercent(40)        // "40%"
 */
export function formatPercent(value: number | string | null | undefined, maxDecimals = 2): string {
  const n = finite(value)
  if (n === null) return '—'
  return new Intl.NumberFormat(intlLocale(), {
    style: 'unit',
    unit: 'percent',
    maximumFractionDigits: maxDecimals,
  }).format(n)
}
