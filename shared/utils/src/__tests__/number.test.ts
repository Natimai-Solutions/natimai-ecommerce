import { afterEach, describe, expect, it } from 'vitest'

import { configureFormatting } from '../format'
import { formatNumber, formatPercent } from '../number'

// French separates thousands and the percent sign with (narrow) no-break
// spaces, depending on the ICU version: compare with plain spaces.
const norm = (s: string) => s.replace(/\s/g, ' ')

afterEach(() => configureFormatting({ locale: 'fr', timeZone: 'Pacific/Tahiti' }))

describe('formatNumber', () => {
  it('groups thousands and rounds to the decimals asked', () => {
    expect(norm(formatNumber(12500.456))).toBe('12 500,46')
    expect(formatNumber('4.5', 0)).toBe('5')
    expect(formatNumber(3)).toBe('3')
  })

  it('follows the interface language', () => {
    configureFormatting({ locale: 'en' })
    expect(formatNumber(12500.5)).toBe('12,500.5')
  })

  it('returns a placeholder when there is no number', () => {
    expect(formatNumber(null)).toBe('—')
    expect(formatNumber(undefined)).toBe('—')
    expect(formatNumber('')).toBe('—')
    expect(formatNumber('abc')).toBe('—')
    expect(formatNumber(Number.POSITIVE_INFINITY)).toBe('—')
  })
})

describe('formatPercent', () => {
  it('takes a percentage, not a ratio', () => {
    expect(norm(formatPercent(40))).toBe('40 %')
    expect(norm(formatPercent('16.00'))).toBe('16 %')
  })

  it('keeps at most the decimals asked (2 by default)', () => {
    expect(norm(formatPercent('12.345'))).toBe('12,35 %')
    expect(norm(formatPercent(12.345, 1))).toBe('12,3 %')
    expect(norm(formatPercent(0.125, 3))).toBe('0,125 %')
  })

  it('sticks the sign to the number with a no-break space in French', () => {
    expect(formatPercent(40)).toMatch(/^40[  ]%$/)
  })

  it('follows the interface language', () => {
    configureFormatting({ locale: 'en' })
    expect(formatPercent(40)).toBe('40%')
    expect(formatPercent(12.5)).toBe('12.5%')
  })

  it('returns a placeholder when there is no number', () => {
    expect(formatPercent(null)).toBe('—')
    expect(formatPercent(undefined)).toBe('—')
    expect(formatPercent('')).toBe('—')
    expect(formatPercent('n/a')).toBe('—')
  })
})
