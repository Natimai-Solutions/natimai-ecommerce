import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { getMyCart, getGuestCart, mergeGuestCart, replaceMyCartItems, replaceGuestCartItems, auth } =
  vi.hoisted(() => ({
    getMyCart: vi.fn(),
    getGuestCart: vi.fn(),
    mergeGuestCart: vi.fn(),
    replaceMyCartItems: vi.fn(),
    replaceGuestCartItems: vi.fn(),
    auth: { isAuthenticated: true },
  }));
vi.mock('@/api/cart', () => ({
  getMyCart,
  getGuestCart,
  mergeGuestCart,
  attachGuestCartEmail: vi.fn(),
  clearGuestCart: vi.fn(),
  clearMyCart: vi.fn(),
  createGuestQuoteRequest: vi.fn(),
  reorderIntoCart: vi.fn(),
  replaceGuestCartItems,
  replaceMyCartItems,
}));
vi.mock('@/api/products', () => ({
  getProductById: vi.fn(() => Promise.reject(new Error('n/a'))),
}));
vi.mock('@/stores/auth', () => ({ useAuthStore: () => auth }));
vi.mock('@/i18n/global', () => ({ gt: (key: string) => key, currentLocale: () => 'fr' }));

import { useCartStore } from './cart';

const serverCart = {
  currency: 'XPF',
  items: [{ product_id: 'p1', quantity: 2, unit_price: '1500' }],
};

describe('the cart of the account at sign-in', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    getMyCart.mockReset();
    mergeGuestCart.mockReset();
  });

  it('comes back after a sign-out emptied this device', async () => {
    getMyCart.mockResolvedValue(serverCart);
    const store = useCartStore();
    store.forgetLocalCart();

    await store.mergeAfterLogin();

    expect(mergeGuestCart).not.toHaveBeenCalled();
    expect(store.items.map((item) => [item.product_id, item.quantity])).toEqual([['p1', 2]]);
  });

  it('does not replace articles already on this device', async () => {
    getMyCart.mockResolvedValue(serverCart);
    const store = useCartStore();
    store.adoptServerCart({
      currency: 'XPF',
      items: [{ product_id: 'p9', quantity: 1, unit_price: '10' }],
    } as never);

    await store.mergeAfterLogin();

    expect(getMyCart).not.toHaveBeenCalled();
    expect(store.items.map((item) => item.product_id)).toEqual(['p9']);
  });

  it('merges once when two callers ask at the same time', async () => {
    getMyCart.mockResolvedValue(serverCart);
    const store = useCartStore();

    await Promise.all([store.mergeAfterLogin(), store.mergeAfterLogin()]);

    expect(getMyCart).toHaveBeenCalledTimes(1);
  });
});

describe('a visitor cart at sign-in', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    mergeGuestCart.mockReset();
    replaceGuestCartItems.mockReset();
    const memory = new Map<string, string>();
    vi.stubGlobal('window', {});
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => memory.get(key) ?? null,
      setItem: (key: string, value: string) => memory.set(key, value),
      removeItem: (key: string) => memory.delete(key),
    });
    localStorage.setItem('frontend.cart.token.v1', 'g-visitor');
  });

  it('sends the lines added just before, so the merge does not drop them', async () => {
    const calls: string[] = [];
    replaceGuestCartItems.mockImplementation(() => {
      calls.push('replace');
      return Promise.resolve({ currency: 'XPF', items: [] });
    });
    mergeGuestCart.mockImplementation(() => {
      calls.push('merge');
      return Promise.resolve({
        currency: 'XPF',
        items: [
          { product_id: 'p1', quantity: 2, unit_price: '1500' },
          { product_id: 'p-new', quantity: 1, unit_price: '900' },
        ],
      });
    });
    const store = useCartStore();
    // Added a moment ago: its debounced mirror has not run.
    store.adoptServerCart({
      currency: 'XPF',
      items: [{ product_id: 'p-new', quantity: 1, unit_price: '900' }],
    } as never);

    await store.mergeAfterLogin();

    expect(calls).toEqual(['replace', 'merge']);
    expect(replaceGuestCartItems).toHaveBeenCalledWith('g-visitor', {
      items: [{ product_id: 'p-new', quantity: 1, import_service_level: null }],
    });
    expect(store.items.map((item) => item.product_id)).toEqual(['p1', 'p-new']);
    vi.unstubAllGlobals();
  });
});

describe('the import mode of a cart line', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    replaceMyCartItems.mockReset();
  });

  const product = { id: 'p1', name: 'Écran', base_price: '11400' } as never;

  it('takes the mode and the price shown on the product page', async () => {
    const store = useCartStore();

    await store.addItem('p1', 1, product, { serviceLevel: 'economique', unitPrice: 10300 });

    expect(store.items[0]).toMatchObject({
      import_service_level: 'economique',
      unit_price: '10300.00',
    });
  });

  it('keeps the default mode and the listed price from a catalogue card', async () => {
    const store = useCartStore();

    await store.addItem('p1', 1, product);

    expect(store.items[0]).toMatchObject({ import_service_level: null, unit_price: '11400.00' });
  });

  it('keeps the mode of a line already in the cart when no mode is given', async () => {
    const store = useCartStore();
    await store.addItem('p1', 1, product, { serviceLevel: 'express', unitPrice: 12900 });

    await store.addItem('p1', 2, product);

    expect(store.items[0]).toMatchObject({
      quantity: 3,
      import_service_level: 'express',
      unit_price: '12900.00',
    });
  });

  it('reprices the whole cart on the mode chosen in the cart', async () => {
    replaceMyCartItems.mockResolvedValue({
      currency: 'XPF',
      items: [
        { product_id: 'p1', quantity: 2, unit_price: '10300', import_service_level: 'economique' },
      ],
    });
    const store = useCartStore();
    await store.addItem('p1', 2, product);

    expect(await store.setImportMode('economique')).toBe(true);

    expect(replaceMyCartItems).toHaveBeenCalledWith({
      items: [{ product_id: 'p1', quantity: 2, import_service_level: 'economique' }],
    });
    expect(store.items[0]).toMatchObject({
      import_service_level: 'economique',
      unit_price: '10300.00',
    });
    expect(store.totalAmount).toBe(20600);
  });
});

describe('a line gone on quote', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('is marked from the server cart and left out of the total', () => {
    const store = useCartStore();
    store.adoptServerCart({
      currency: 'XPF',
      items: [
        { product_id: 'p1', quantity: 2, unit_price: '1500' },
        {
          product_id: 'p2',
          quantity: 1,
          unit_price: '0',
          unavailable_code: 'cart.item.quote_only',
        },
      ],
    } as never);

    expect(store.unavailableCode('p1')).toBeNull();
    expect(store.unavailableCode('p2')).toBe('cart.item.quote_only');
    expect(store.hasUnavailable).toBe(true);
    expect(store.totalAmount).toBe(3000);
  });

  it('is marked when the product is now sold on quote', () => {
    const store = useCartStore();
    store.adoptServerCart({
      currency: 'XPF',
      items: [{ product_id: 'p3', quantity: 1, unit_price: '900' }],
    } as never);
    store.seedProduct({ id: 'p3', sale_mode: 'quote' } as never);

    expect(store.unavailableCode('p3')).toBe('cart.item.quote_only');
    expect(store.totalAmount).toBe(0);
  });

  it('is not marked when an accepted quote installed it at its price', () => {
    const store = useCartStore();
    store.adoptServerCart(
      {
        currency: 'XPF',
        items: [{ product_id: 'p4', quantity: 2, unit_price: '45000' }],
      } as never,
      { fromQuote: true },
    );
    store.seedProduct({ id: 'p4', sale_mode: 'quote' } as never);

    expect(store.unavailableCode('p4')).toBeNull();
    expect(store.totalAmount).toBe(90000);

    // A later server cart (import mode changed) keeps it, unless it marks it.
    store.adoptServerCart({
      currency: 'XPF',
      items: [{ product_id: 'p4', quantity: 2, unit_price: '45000' }],
    } as never);
    expect(store.unavailableCode('p4')).toBeNull();
    store.adoptServerCart({
      currency: 'XPF',
      items: [
        {
          product_id: 'p4',
          quantity: 2,
          unit_price: '0',
          unavailable_code: 'cart.item.quote_only',
        },
      ],
    } as never);
    expect(store.unavailableCode('p4')).toBe('cart.item.quote_only');
  });
});

describe('whether a line follows the import mode', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('is what the server cart says', () => {
    const store = useCartStore();
    store.adoptServerCart({
      currency: 'XPF',
      items: [
        { product_id: 'p1', quantity: 1, unit_price: '15000', import_priced: true },
        { product_id: 'p2', quantity: 1, unit_price: '15000', import_priced: false },
      ],
    } as never);
    // The product alone would say otherwise: the server knows its origin.
    store.seedProduct({ id: 'p2', pricing_mode: 'import', is_service: false } as never);

    expect(store.isImportPriced('p1')).toBe(true);
    expect(store.isImportPriced('p2')).toBe(false);
  });

  it('follows the pricing mode of the product until the server answers', () => {
    const store = useCartStore();
    store.seedProduct({ id: 'local', pricing_mode: 'domestic', is_service: false } as never);
    store.seedProduct({ id: 'fixed', pricing_mode: 'fixed', is_service: false } as never);
    store.seedProduct({ id: 'service', pricing_mode: 'import', is_service: true } as never);
    store.seedProduct({ id: 'imported', pricing_mode: 'import', is_service: false } as never);

    expect(store.isImportPriced('local')).toBe(false);
    expect(store.isImportPriced('fixed')).toBe(false);
    expect(store.isImportPriced('service')).toBe(false);
    expect(store.isImportPriced('imported')).toBe(true);
    expect(store.isImportPriced('unknown')).toBe(true);
  });
});

describe('a price that moved since the customer last saw the cart', () => {
  const memory = new Map<string, string>();

  beforeEach(() => {
    setActivePinia(createPinia());
    getMyCart.mockReset();
    getGuestCart.mockReset();
    replaceMyCartItems.mockReset();
    auth.isAuthenticated = true;
    memory.clear();
    vi.stubGlobal('window', {});
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => memory.get(key) ?? null,
      setItem: (key: string, value: string) => memory.set(key, value),
      removeItem: (key: string) => memory.delete(key),
    });
  });

  function localCart(
    lines: { product_id: string; unit_price: string; level?: string | null }[],
  ): ReturnType<typeof useCartStore> {
    const store = useCartStore();
    store.adoptServerCart({
      currency: 'XPF',
      items: lines.map((line) => ({
        product_id: line.product_id,
        quantity: 2,
        unit_price: line.unit_price,
        import_service_level: line.level ?? null,
      })),
    } as never);
    return store;
  }

  it('takes the server price on the next visit and says so, once', async () => {
    const store = localCart([
      { product_id: 'p1', unit_price: '12300' },
      { product_id: 'p2', unit_price: '5000' },
    ]);
    getMyCart.mockResolvedValue({
      currency: 'XPF',
      items: [
        { product_id: 'p1', quantity: 2, unit_price: '11900', import_service_level: 'rapide' },
        { product_id: 'p2', quantity: 2, unit_price: '5000', import_service_level: 'rapide' },
      ],
      price_changes: [
        {
          product_id: 'p1',
          product_name: 'Disque',
          previous_unit_price: '12300',
          current_unit_price: '11900',
        },
      ],
    });

    await store.refreshPrices();

    expect(store.items.map((item) => [item.product_id, item.unit_price])).toEqual([
      ['p1', '11900.00'],
      ['p2', '5000.00'],
    ]);
    expect(store.totalAmount).toBe(33800);
    expect(store.priceChanges).toEqual([
      { product_id: 'p1', previous_unit_price: 12300, current_unit_price: 11900 },
    ]);
    // The browser copy keeps the new price for the next visit.
    expect(memory.get('frontend.cart.v1')).toContain('11900.00');

    // A second check within the minute does not call the server again.
    await store.refreshPrices();
    expect(getMyCart).toHaveBeenCalledTimes(1);

    store.dismissPriceChanges();
    expect(store.priceChanges).toEqual([]);
  });

  it('compares with the price this device showed, not the server report', async () => {
    // Another device already saw the new price: nothing to tell here.
    const store = localCart([{ product_id: 'p1', unit_price: '11900' }]);
    getMyCart.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 2, unit_price: '11900' }],
      price_changes: [
        {
          product_id: 'p1',
          product_name: 'Disque',
          previous_unit_price: '12300',
          current_unit_price: '11900',
        },
      ],
    });

    await store.refreshPrices();

    expect(store.priceChanges).toEqual([]);
  });

  it('leaves a quote line, a line gone on quote and another mode alone', async () => {
    const store = useCartStore();
    store.adoptServerCart(
      { currency: 'XPF', items: [{ product_id: 'q', quantity: 1, unit_price: '40000' }] } as never,
      { fromQuote: true },
    );
    await store.addItem('gone', 1, { id: 'gone', base_price: '900' } as never);
    await store.addItem('eco', 1, { id: 'eco', base_price: '1000' } as never, {
      serviceLevel: 'economique',
      unitPrice: 1000,
    });
    getMyCart.mockResolvedValue({
      currency: 'XPF',
      items: [
        { product_id: 'q', quantity: 1, unit_price: '45000' },
        {
          product_id: 'gone',
          quantity: 1,
          unit_price: '0',
          unavailable_code: 'cart.item.quote_only',
        },
        { product_id: 'eco', quantity: 1, unit_price: '1400', import_service_level: 'rapide' },
      ],
    });

    await store.refreshPrices();

    expect(store.items.map((item) => [item.product_id, item.unit_price])).toEqual([
      ['q', '40000.00'],
      ['gone', '900.00'],
      ['eco', '1000.00'],
    ]);
    expect(store.priceChanges).toEqual([]);
  });

  it('checks a visitor cart through its token', async () => {
    auth.isAuthenticated = false;
    memory.set('frontend.cart.token.v1', 'g-visitor');
    const store = localCart([{ product_id: 'p1', unit_price: '12300' }]);
    getGuestCart.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 2, unit_price: '12500' }],
    });

    await store.refreshPrices();

    expect(getGuestCart).toHaveBeenCalledWith('g-visitor');
    expect(getMyCart).not.toHaveBeenCalled();
    expect(store.items[0]?.unit_price).toBe('12500.00');
    expect(store.priceChanges).toEqual([
      { product_id: 'p1', previous_unit_price: 12300, current_unit_price: 12500 },
    ]);
  });

  it('adopts the price a cart mirror returns, keeping the first price seen', async () => {
    const store = localCart([{ product_id: 'p1', unit_price: '12300' }]);
    getMyCart.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 2, unit_price: '11900' }],
    });
    await store.refreshPrices();
    replaceMyCartItems.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 3, unit_price: '11500' }],
    });
    vi.useFakeTimers();
    try {
      store.updateItemQuantity('p1', 3);
      await vi.runAllTimersAsync();
    } finally {
      vi.useRealTimers();
    }

    expect(store.items[0]).toMatchObject({ quantity: 3, unit_price: '11500.00' });
    expect(store.priceChanges).toEqual([
      { product_id: 'p1', previous_unit_price: 12300, current_unit_price: 11500 },
    ]);
  });

  it('does not call the customer price of a merged cart a move', async () => {
    const store = localCart([{ product_id: 'p1', unit_price: '12300' }]);
    memory.set('frontend.cart.token.v1', 'g-visitor');
    replaceGuestCartItems.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 2, unit_price: '12300' }],
    });
    // The customer's group price (or a quoted price): not a catalogue move.
    mergeGuestCart.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 2, unit_price: '11900' }],
      price_changes: [],
    });

    await store.mergeAfterLogin();

    expect(store.items[0]?.unit_price).toBe('11900.00');
    expect(store.priceChanges).toEqual([]);
  });

  it('tells about the moves the sign-in finds, on either cart', async () => {
    const store = localCart([{ product_id: 'p1', unit_price: '12300' }]);
    memory.set('frontend.cart.token.v1', 'g-visitor');
    // The visitor's line moved at the reference price.
    replaceGuestCartItems.mockResolvedValue({
      currency: 'XPF',
      items: [{ product_id: 'p1', quantity: 2, unit_price: '12500' }],
    });
    // A line of the account (another device) moved for the customer.
    mergeGuestCart.mockResolvedValue({
      currency: 'XPF',
      items: [
        { product_id: 'p1', quantity: 2, unit_price: '11900' },
        { product_id: 'p2', quantity: 1, unit_price: '800' },
      ],
      price_changes: [
        {
          product_id: 'p2',
          product_name: 'Câble',
          previous_unit_price: '900',
          current_unit_price: '800',
        },
      ],
    });

    await store.mergeAfterLogin();

    expect(store.items.map((item) => item.unit_price)).toEqual(['11900.00', '800.00']);
    expect(store.priceChanges).toEqual([
      { product_id: 'p1', previous_unit_price: 12300, current_unit_price: 12500 },
      {
        product_id: 'p2',
        product_name: 'Câble',
        previous_unit_price: 900,
        current_unit_price: 800,
      },
    ]);
  });
});
