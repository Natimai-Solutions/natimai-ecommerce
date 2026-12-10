import { afterEach, describe, it, expect, vi } from 'vitest'

import {
  dayBounds,
  formatDate,
  formatDateTime,
  formatLongDate,
  formatRelative,
  fromShopDateTimeInput,
  todayLocal,
  toShopDateTimeInput,
} from '../date'
import { configureFormatting } from '../format'

describe('formatDate', () => {
  it('formats an ISO date as DD/MM/YYYY in Tahiti time', () => {
    // Midday UTC stays the same calendar day in Tahiti (UTC-10).
    expect(formatDate('2026-06-23T12:00:00Z')).toBe('23/06/2026')
  })

  it('returns a placeholder for null / undefined', () => {
    expect(formatDate(null)).toBe('—')
    expect(formatDate(undefined)).toBe('—')
  })

  it('returns the input unchanged on an invalid date', () => {
    expect(formatDate('not-a-date')).toBe('not-a-date')
  })

  it('shows the placeholder given for a missing date (an open end)', () => {
    expect(formatDate(null, { empty: '∞' })).toBe('∞')
    expect(formatDate('2026-06-23T12:00:00Z', { empty: '∞' })).toBe('23/06/2026')
  })
})

describe('formatDateTime', () => {
  afterEach(() => configureFormatting({ timeZone: 'Pacific/Tahiti' }))

  it('returns a placeholder for null', () => {
    expect(formatDateTime(null)).toBe('—')
    expect(formatDateTime('', { empty: '' })).toBe('')
  })

  it('shows the day, hours and minutes on the shop clock, whatever the browser zone', () => {
    // 02:30 UTC on the 10th is 16:30 on the 9th in Tahiti (UTC-10).
    expect(formatDateTime('2026-12-10T02:30:45Z')).toBe('09/12/2026 16:30')
    configureFormatting({ timeZone: 'Europe/Paris' })
    expect(formatDateTime('2026-12-10T02:30:45Z')).toBe('10/12/2026 03:30')
  })

  it('returns the input unchanged on an invalid date', () => {
    expect(formatDateTime('not-a-date')).toBe('not-a-date')
  })
})

describe('formatLongDate', () => {
  afterEach(() => configureFormatting({ locale: 'fr', timeZone: 'Pacific/Tahiti' }))

  it('spells the month in the interface language', () => {
    expect(formatLongDate('2026-12-01T12:00:00Z')).toBe('1 décembre 2026')
    configureFormatting({ locale: 'en' })
    expect(formatLongDate('2026-12-01T12:00:00Z')).toBe('1 December 2026')
  })

  it('takes the day of the shop time zone', () => {
    // 1 December 05:00 UTC is still 30 November in Tahiti.
    expect(formatLongDate('2026-12-01T05:00:00Z')).toBe('30 novembre 2026')
  })

  it('can lead with the day of the week', () => {
    expect(formatLongDate('2026-12-10T12:00:00Z', { weekday: true })).toBe('jeudi 10 décembre 2026')
  })

  it('returns a placeholder for a missing date and the input for an invalid one', () => {
    expect(formatLongDate(null)).toBe('—')
    expect(formatLongDate(undefined, { empty: '' })).toBe('')
    expect(formatLongDate('not-a-date')).toBe('not-a-date')
  })
})

describe('formatRelative', () => {
  it('returns a placeholder for null', () => {
    expect(formatRelative(null)).toBe('—')
  })

  it('produces a relative label across seconds / minutes / hours / days', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-06-23T12:00:00Z'))
    try {
      expect(formatRelative('2026-06-23T11:59:30Z')).not.toBe('—') // ~30s ago
      expect(formatRelative('2026-06-23T11:30:00Z')).not.toBe('—') // ~30 min ago
      expect(formatRelative('2026-06-23T08:00:00Z')).not.toBe('—') // ~4 h ago
      expect(formatRelative('2026-06-20T12:00:00Z')).not.toBe('—') // ~3 days ago
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('todayLocal', () => {
  it('is the Tahiti day, not the UTC one', () => {
    // 01:00 UTC on the 24th is still 15:00 on the 23rd in Tahiti (UTC-10).
    expect(todayLocal(new Date('2026-10-24T01:00:00Z'))).toBe('2026-10-23')
    expect(todayLocal(new Date('2026-10-23T12:00:00Z'))).toBe('2026-10-23')
  })
})

describe('dayBounds', () => {
  it('covers the whole Tahiti day', () => {
    expect(dayBounds('2026-10-23')).toEqual({
      start: '2026-10-23T00:00:00-10:00',
      end: '2026-10-23T23:59:59.999-10:00',
    })
  })
})

describe('datetime-local fields on the shop clock', () => {
  it('shows an instant as the Tahiti wall time', () => {
    expect(toShopDateTimeInput('2026-10-24T01:30:00Z')).toBe('2026-10-23T15:30')
    expect(toShopDateTimeInput(null)).toBeNull()
  })

  it('reads a typed wall time as Tahiti time', () => {
    expect(fromShopDateTimeInput('2026-10-23T15:30')).toBe('2026-10-24T01:30:00.000Z')
    expect(fromShopDateTimeInput('')).toBeNull()
  })

  it('round-trips', () => {
    const iso = '2026-12-31T22:05:00.000Z'
    expect(fromShopDateTimeInput(toShopDateTimeInput(iso))).toBe(iso)
  })
})
