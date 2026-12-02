import { describe, expect, it } from 'vitest';

import {
  batchTone,
  batchWaiting,
  budgetPct,
  budgetTone,
  formatDuration,
  indexAfterRemoval,
  moveIndex,
  reviewAction,
  skippedTotal,
} from './aiQueue';

describe('reviewAction', () => {
  it('maps the queue keys', () => {
    expect(reviewAction({ key: 'a' })).toBe('accept');
    expect(reviewAction({ key: 'r' })).toBe('reject');
    expect(reviewAction({ key: 'n' })).toBe('next');
    expect(reviewAction({ key: 'j' })).toBe('next');
    expect(reviewAction({ key: 'ArrowUp' })).toBe('previous');
    expect(reviewAction({ key: 'x' })).toBeNull();
  });

  it('does nothing while typing or with a modifier', () => {
    expect(reviewAction({ key: 'a', target: { tagName: 'textarea' } })).toBeNull();
    expect(reviewAction({ key: 'a', target: { tagName: 'INPUT' } })).toBeNull();
    expect(
      reviewAction({ key: 'r', target: { tagName: 'DIV', isContentEditable: true } }),
    ).toBeNull();
    expect(reviewAction({ key: 'r', ctrlKey: true })).toBeNull();
    expect(reviewAction({ key: 'n', metaKey: true })).toBeNull();
    expect(reviewAction({ key: 'n', target: { tagName: 'DIV' } })).toBe('next');
  });
});

describe('moving in the queue', () => {
  it('clamps to the list', () => {
    expect(moveIndex(0, 3, 'next')).toBe(1);
    expect(moveIndex(2, 3, 'next')).toBe(2);
    expect(moveIndex(0, 3, 'previous')).toBe(0);
    expect(moveIndex(0, 0, 'next')).toBe(-1);
  });

  it('shows the next draft once one is reviewed', () => {
    expect(indexAfterRemoval(1, 3)).toBe(1);
    expect(indexAfterRemoval(3, 3)).toBe(2);
    expect(indexAfterRemoval(0, 0)).toBe(-1);
  });
});

describe('costs', () => {
  it('counts the reservations in the gauge', () => {
    expect(budgetPct('10', '5', '50')).toBe(30);
    expect(budgetPct(60, 0, 50)).toBe(100);
    expect(budgetPct(1, 0, 0)).toBe(100);
  });

  it('warns past the alert threshold', () => {
    expect(budgetTone(50, 80)).toBe('ok');
    expect(budgetTone(80, 80)).toBe('warn');
    expect(budgetTone(100, 80)).toBe('danger');
  });

  it('writes review times for people', () => {
    expect(formatDuration(null)).toBe('—');
    expect(formatDuration(44.6)).toBe('45 s');
    expect(formatDuration(200)).toBe('3 min 20 s');
    expect(formatDuration(120)).toBe('2 min');
    expect(formatDuration(3900)).toBe('1 h 05 min');
  });
});

describe('batches', () => {
  const batch = {
    items_total: 10,
    succeeded_count: 4,
    insufficient_count: 1,
    refused_count: 0,
    failed_count: 1,
    expired_count: 0,
    canceled_count: 0,
  };

  it('counts what is still at Anthropic', () => {
    expect(batchWaiting(batch)).toBe(4);
    expect(batchWaiting({ ...batch, succeeded_count: 20 })).toBe(0);
  });

  it('adds up the skipped products', () => {
    expect(skippedTotal({ insufficient_data: 2, pending_draft: 1, locked: 0 })).toBe(3);
    expect(skippedTotal({})).toBe(0);
  });

  it('gives each status a tone', () => {
    expect(batchTone('ended')).toBe('ok');
    expect(batchTone('submitted')).toBe('warn');
    expect(batchTone('failed')).toBe('danger');
    expect(batchTone('canceled')).toBe('neutral');
  });
});
