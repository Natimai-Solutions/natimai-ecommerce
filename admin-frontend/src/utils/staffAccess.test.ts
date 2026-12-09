import { describe, expect, it } from 'vitest';

import { canOpen, homeOf } from './staffAccess';

describe('back-office screens by role (lot ROLE)', () => {
  it('opens everything to a superuser', () => {
    expect(canOpen({ is_superuser: true }, '/system-settings')).toBe(true);
    expect(homeOf({ is_superuser: true })).toBe('/');
  });

  it('opens its screens only to a team member', () => {
    const support = { is_superuser: false, staff_role: 'customer_service' };
    expect(canOpen(support, '/messages/abc')).toBe(true);
    expect(canOpen(support, '/orders/42')).toBe(true);
    expect(canOpen(support, '/quote-requests')).toBe(true);
    expect(canOpen(support, '/payments')).toBe(false);
    expect(canOpen(support, '/')).toBe(false);
    expect(homeOf(support)).toBe('/messages');
    expect(canOpen({ staff_role: 'sales' }, '/quote-requests')).toBe(true);
    expect(canOpen({ staff_role: null }, '/orders')).toBe(false);
  });

  it('opens the two-factor enrolment to every team member', () => {
    const seller = { is_superuser: false, staff_role: 'sales' };
    expect(canOpen(seller, '/security')).toBe(true);
    expect(canOpen({ staff_role: 'customer_service' }, '/security')).toBe(true);
  });

  it('never lands a team member on a switched-off screen nor on /', () => {
    const support = { is_superuser: false, staff_role: 'customer_service' };
    const messagingOff = (path: string) => path !== '/messages';
    expect(homeOf(support, messagingOff)).toBe('/orders');
    expect(homeOf({ staff_role: 'unknown' })).toBe('/security');
    expect(homeOf(support, () => false)).toBe('/security');
  });

  it('opens their screens to the preparer and the accountant', () => {
    const preparer = { staff_role: 'preparer' };
    const accountant = { staff_role: 'accountant' };
    expect(homeOf(preparer)).toBe('/shipping');
    expect(canOpen(preparer, '/grouped-departures/x')).toBe(true);
    expect(canOpen(preparer, '/messages')).toBe(false);
    expect(canOpen(preparer, '/payments')).toBe(false);
    expect(homeOf(accountant)).toBe('/payment-validations');
    expect(canOpen(accountant, '/invoices')).toBe(true);
    expect(canOpen(accountant, '/shipping')).toBe(false);
    expect(canOpen(accountant, '/system-settings')).toBe(false);
  });

  it('opens the returns to the customer service, the preparer and the accountant', () => {
    for (const role of ['customer_service', 'preparer', 'accountant']) {
      expect(canOpen({ staff_role: role }, '/returns/0d1c')).toBe(true);
    }
    expect(canOpen({ staff_role: 'sales' }, '/returns')).toBe(false);
    expect(canOpen({ staff_role: 'writer' }, '/returns')).toBe(false);
    // Their landing screen does not change.
    expect(homeOf({ staff_role: 'preparer' })).toBe('/shipping');
    expect(homeOf({ staff_role: 'accountant' })).toBe('/payment-validations');
  });

  it('opens the blog only to the writer and the editor', () => {
    for (const role of ['writer', 'editor']) {
      const member = { is_superuser: false, staff_role: role };
      expect(homeOf(member)).toBe('/blog');
      expect(canOpen(member, '/blog/0d1c')).toBe(true);
      expect(canOpen(member, '/orders')).toBe(false);
      expect(canOpen(member, '/pages')).toBe(false);
      expect(canOpen(member, '/messages')).toBe(false);
      // The blog module off: the security screen, never a loop.
      expect(homeOf(member, (path) => path !== '/blog')).toBe('/security');
    }
    expect(canOpen({ staff_role: 'sales' }, '/blog')).toBe(false);
  });
});
