import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import type { components } from '@app/api-types';
import {
  getMyCart,
  getGuestCart,
  attachGuestCartEmail,
  clearGuestCart,
  clearMyCart,
  createGuestQuoteRequest,
  mergeGuestCart,
  reorderIntoCart,
  replaceGuestCartItems,
  replaceMyCartItems,
  type CartDetailPublic,
  type GuestQuoteRequestResponse,
} from '@/api/cart';
import { useAuthStore } from '@/stores/auth';
import { getProductById } from '@/api/products';
import { gt } from '@/i18n/global';
import { apiErrorMessage } from '@/utils/errors';

type ProductPublic = components['schemas']['ProductPublic'];

type LocalCartItem = {
  id: string;
  product_id: string;
  quantity: number;
  unit_price: string;
  line_total: string;
  /** Import mode the unit price is computed on (null: the default one). */
  import_service_level?: string | null;
  /**
   * Installed from an accepted quote (« Commander » on a quote), at its
   * quoted price: an article sold on quote is then orderable on this line.
   */
  from_quote?: boolean;
};

type LocalCart = {
  currency: string;
  total_amount: string;
  is_checked_out: boolean;
  items: LocalCartItem[];
};

/**
 * A line whose unit price moved since the customer last saw it: the cart
 * adopted the server's price and tells the customer (amounts in the cart
 * currency, XPF; the notice formats them).
 */
export type CartPriceChange = {
  product_id: string;
  /** The server's name, used when the product is not loaded on this page. */
  product_name?: string;
  previous_unit_price: number;
  current_unit_price: number;
};

type ServerCartLine = NonNullable<CartDetailPublic['items']>[number];

type CartItemWithProduct = {
  item: LocalCartItem;
  product: ProductPublic | null;
};

const STORAGE_KEY = 'frontend.cart.v1';
/** A line whose article went on quote since it was added (shared catalogue). */
export const QUOTE_ONLY_CODE = 'cart.item.quote_only';
/** The visitor's server-cart token (R8 / U9); removed once merged at sign-in. */
const TOKEN_KEY = 'frontend.cart.token.v1';
/** Debounce of the server mirror: one PUT per burst of clicks, not per click. */
const MIRROR_DELAY_MS = 1500;
/** The cart's prices are checked against the server at most this often. */
const PRICE_REFRESH_INTERVAL_MS = 60_000;

export const useCartStore = defineStore('cart', () => {
  const cart = ref<LocalCart>(emptyCart());
  const productsById = ref<Record<string, ProductPublic>>({});
  const loading = ref(false);
  const mutating = ref(false);
  const quoteSubmitting = ref(false);
  const error = ref<string | null>(null);
  const requiresAuth = ref(false); // kept for UI compatibility; guest mode does not require auth
  const quoteMessage = ref<string | null>(null);
  const quoteEmailDelivered = ref<boolean | null>(null);
  /**
   * `product_id → error code` of the lines the server says cannot be ordered
   * as they stand (`unavailable_code` of its cart): an article gone on quote
   * since it was added (`cart.item.quote_only`). Read from each server cart
   * this store receives; the line stays, the checkout is closed to it.
   */
  const serverUnavailable = ref<Record<string, string>>({});
  /** `product_id → ` whether the line's price follows the import mode, as the
   * server last said (an article of the shop's warehouse does not). */
  const serverImportPriced = ref<Record<string, boolean>>({});
  /**
   * The lines whose price moved since the customer last saw it, until they
   * dismiss the notice. Not persisted: a later visit compares again.
   */
  const priceChanges = ref<CartPriceChange[]>([]);

  const items = computed(() => cart.value.items);

  /** Why the line cannot be ordered, as an error code; null when it can. */
  function unavailableCode(productId: string): string | null {
    const fromServer = serverUnavailable.value[productId];
    if (fromServer) return fromServer;
    // A line of an accepted quote is ordered through the quote, at its price.
    if (cart.value.items.some((item) => item.product_id === productId && item.from_quote)) {
      return null;
    }
    // The product as the server last described it: sold on quote now.
    return productsById.value[productId]?.sale_mode === 'quote' ? QUOTE_ONLY_CODE : null;
  }

  /**
   * Whether the line's price depends on the import mode (rapide, économique…).
   * The server says so with each cart it returns; until then, the product's
   * pricing mode: only an `import` article that is not a service can be.
   */
  function isImportPriced(productId: string): boolean {
    const fromServer = serverImportPriced.value[productId];
    if (fromServer !== undefined) return fromServer;
    const product = productsById.value[productId];
    if (!product) return true;
    return product.pricing_mode === 'import' && !product.is_service;
  }

  const hasUnavailable = computed(() =>
    items.value.some((item) => unavailableCode(item.product_id) !== null),
  );

  function noteServerCart(detail: CartDetailPublic) {
    const marks: Record<string, string> = {};
    for (const item of detail.items ?? []) {
      if (item.unavailable_code) marks[item.product_id] = item.unavailable_code;
    }
    serverUnavailable.value = marks;
    const priced: Record<string, boolean> = {};
    for (const item of detail.items ?? []) {
      if (typeof item.import_priced === 'boolean') priced[item.product_id] = item.import_priced;
    }
    serverImportPriced.value = priced;
  }

  /**
   * Mirror the local cart into its server cart: the account's when logged
   * in, the visitor's (identified by a random token the browser keeps, R8 /
   * U9) otherwise.
   *
   * The cart lives in the browser; the server only saw it at checkout, so a
   * customer who added items and left was invisible to the abandoned-cart
   * reminder. Best effort and silent: a refused line (product gone) must not
   * disturb the local cart, the checkout re-validates everything anyway. A
   * line gone on quote is kept by the server and marked: its answer says
   * which lines cannot be ordered.
   */
  let mirrorTimer: ReturnType<typeof setTimeout> | null = null;
  function scheduleServerMirror() {
    if (typeof window === 'undefined') return;
    if (mirrorTimer !== null) clearTimeout(mirrorTimer);
    mirrorTimer = setTimeout(() => {
      mirrorTimer = null;
      void mirrorToServer();
    }, MIRROR_DELAY_MS);
  }
  function localLines() {
    return cart.value.items.map((item) => ({
      product_id: item.product_id,
      quantity: item.quantity,
      import_service_level: item.import_service_level ?? null,
    }));
  }
  async function mirrorToServer() {
    const auth = useAuthStore();
    const payload = { items: localLines() };
    try {
      if (auth.isAuthenticated) {
        if (payload.items.length === 0) await clearMyCart();
        else adoptServerPrices(await replaceMyCartItems(payload));
        return;
      }
      // A visitor: no token and nothing to send means no server cart at all.
      const token = guestToken(payload.items.length > 0);
      if (!token) return;
      if (payload.items.length === 0) await clearGuestCart(token);
      else adoptServerPrices(await replaceGuestCartItems(token, payload));
    } catch {
      // ignored on purpose: the local cart is the source of truth until checkout
    }
  }

  /**
   * At sign-in (R8 / U9): fold the visitor's server cart into the account's
   * and adopt the result — the account's lines from another device join the
   * ones added here. Silent on failure: the local cart then simply mirrors
   * itself as before.
   */
  let mergeInFlight: Promise<void> | null = null;
  function mergeAfterLogin(): Promise<void> {
    // One at a time: the boot and the OAuth return both call it, and two
    // merges of the same visitor cart raced each other.
    mergeInFlight ??= mergeOnce().finally(() => {
      mergeInFlight = null;
    });
    return mergeInFlight;
  }
  /**
   * Price the whole cart on another import mode (rapide, économique…): the
   * server reprices each line freight included and its answer becomes the
   * cart. False when it could not be done (the cart is left as it was).
   */
  async function setImportMode(serviceLevel: string): Promise<boolean> {
    if (cart.value.items.length === 0) return true;
    mutating.value = true;
    error.value = null;
    const payload = {
      items: cart.value.items.map((item) => ({
        product_id: item.product_id,
        quantity: item.quantity,
        import_service_level: serviceLevel,
      })),
    };
    try {
      const auth = useAuthStore();
      const token = auth.isAuthenticated ? null : guestToken(true);
      if (!auth.isAuthenticated && !token) return false;
      const repriced = auth.isAuthenticated
        ? await replaceMyCartItems(payload)
        : await replaceGuestCartItems(token as string, payload);
      adoptServerCart(repriced);
      return true;
    } catch (err) {
      handleError(err, gt('cart.import_mode_failed'));
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function mergeOnce(): Promise<void> {
    const token = guestToken(false);
    if (!token) {
      // Nothing to fold in. An empty local cart (first visit on this device,
      // or after a sign-out, which empties it) takes the account's: it was
      // never read back, and the first article added then replaced it.
      if (cart.value.items.length > 0) return;
      try {
        const mine = await getMyCart();
        if (cart.value.items.length === 0 && (mine.items ?? []).length > 0) {
          adoptServerCart(mine, { notifyPrices: true });
        }
      } catch {
        // no server cart, or offline: the local one stays the truth
      }
      return;
    }
    try {
      // The visitor's server cart first catches up with the local one: its
      // mirror is debounced, and an article added just before the session
      // came back was not on it yet — the merge answered without it and
      // that answer replaced the local cart (review of 17/11/2026).
      if (mirrorTimer !== null) {
        clearTimeout(mirrorTimer);
        mirrorTimer = null;
      }
      const local = localLines();
      if (local.length === 0) await clearGuestCart(token);
      else await replaceGuestCartItems(token, { items: local });
      const merged = await mergeGuestCart(token);
      adoptServerCart(merged, { notifyPrices: true });
      forgetGuestToken();
    } catch {
      scheduleServerMirror();
    }
  }

  /**
   * « Re-commander » : the server adds the order's articles to the account's
   * cart (today's prices), which then becomes the local cart. Returns how
   * many articles came back and how many are no longer sold.
   */
  async function reorder(orderId: string): Promise<{ added: number; skipped: number }> {
    const result = await reorderIntoCart(orderId);
    adoptServerCart(result.cart);
    return { added: result.added, skipped: result.skipped };
  }

  /** The e-mail a visitor typed (stock alert, quote): kept on their server cart. */
  async function attachGuestEmail(email: string): Promise<void> {
    const auth = useAuthStore();
    if (auth.isAuthenticated || cart.value.items.length === 0) return;
    const token = guestToken(true);
    if (!token) return;
    try {
      await attachGuestCartEmail(token, email.trim().toLowerCase());
    } catch {
      // best effort: a reminder is a nicety, not a promise
    }
  }

  /**
   * `fromQuote`: the cart an accepted quote installed (« Commander » on a
   * quote) — its lines are ordered through the quote, at the quoted prices.
   * A line already from a quote stays so while the server does not mark it.
   *
   * `notifyPrices`: tell the customer about the lines whose price moved —
   * against the price this device showed, or, for a line it did not hold,
   * as the server reports it (`price_changes`).
   */
  function adoptServerCart(
    detail: CartDetailPublic,
    options: { fromQuote?: boolean; notifyPrices?: boolean } = {},
  ) {
    // The server's cart wins: a mirror still pending would overwrite it.
    if (mirrorTimer !== null) {
      clearTimeout(mirrorTimer);
      mirrorTimer = null;
    }
    if (options.notifyPrices === true && options.fromQuote !== true) {
      const moved: CartPriceChange[] = [];
      for (const line of detail.items ?? []) {
        const local = cart.value.items.find((item) => item.product_id === line.product_id);
        if (local) {
          const change = priceMove(local, line);
          if (change) moved.push(change);
        }
      }
      const held = new Set(cart.value.items.map((item) => item.product_id));
      moved.push(...reportedChanges(detail).filter((change) => !held.has(change.product_id)));
      notePriceChanges(moved);
    }
    noteServerCart(detail);
    const quoted = new Set(
      cart.value.items.filter((item) => item.from_quote).map((item) => item.product_id),
    );
    cart.value = {
      currency: detail.currency || cart.value.currency,
      total_amount: '0.00',
      is_checked_out: false,
      items: (detail.items ?? []).map((item) => ({
        id: item.product_id,
        product_id: item.product_id,
        quantity: item.quantity,
        unit_price: toMoneyString(parseMoney(item.unit_price)),
        line_total: toMoneyString(parseMoney(item.unit_price) * item.quantity),
        import_service_level: item.import_service_level ?? null,
        ...(options.fromQuote === true || (quoted.has(item.product_id) && !item.unavailable_code)
          ? { from_quote: true }
          : {}),
      })),
    };
    recomputeTotals();
    persistCart(cart.value);
    void hydrateProducts(cart.value.items);
  }

  const totalItems = computed(() => items.value.reduce((sum, item) => sum + item.quantity, 0));

  /** What the cart can order: a line that cannot (gone on quote) is left out. */
  const totalAmount = computed(() =>
    items.value.reduce(
      (sum, item) =>
        unavailableCode(item.product_id) === null ? sum + parseMoney(item.line_total) : sum,
      0,
    ),
  );

  const detailedItems = computed<CartItemWithProduct[]>(() =>
    items.value.map((item) => ({
      item,
      product: productsById.value[item.product_id] ?? null,
    })),
  );

  function seedProduct(product: ProductPublic) {
    productsById.value[product.id] = product;
  }

  async function loadCart() {
    loading.value = true;
    error.value = null;
    try {
      cart.value = readPersistedCart();
      recomputeTotals();
      await hydrateProducts(cart.value.items);
      requiresAuth.value = false;
      void refreshPrices();
    } catch (err) {
      handleError(err, gt('stores.cart_load'));
    } finally {
      loading.value = false;
    }
  }

  /**
   * `mode`: the import mode shown on the product page and its price. The
   * line is billed on it; a card of the catalogue gives none — the default
   * mode, whose price the card shows, for a new line; a line already in the
   * cart then keeps its mode and price and only gains the quantity.
   */
  async function addItem(
    productId: string,
    quantity = 1,
    seed?: ProductPublic,
    mode?: { serviceLevel: string | null; unitPrice: number } | null,
  ) {
    mutating.value = true;
    error.value = null;
    quoteMessage.value = null;
    if (seed) seedProduct(seed);

    try {
      const normalizedQuantity = Math.max(1, Math.floor(quantity));
      let product = seed ?? productsById.value[productId] ?? null;
      if (!product) {
        product = await getProductById(productId);
      }
      seedProduct(product);

      const unitPrice = toMoneyString(
        mode && mode.unitPrice > 0 ? mode.unitPrice : parseMoney(product.base_price),
      );
      const serviceLevel = mode?.serviceLevel ?? null;
      const existing = cart.value.items.find((item) => item.product_id === productId);

      if (existing) {
        existing.quantity += normalizedQuantity;
        // Without a mode (a card, a configuration), the line keeps the mode
        // and the price the customer chose on the product page.
        if (mode) {
          existing.unit_price = unitPrice;
          existing.import_service_level = serviceLevel;
        }
      } else {
        cart.value.items.push({
          id: productId,
          product_id: productId,
          quantity: normalizedQuantity,
          unit_price: unitPrice,
          line_total: toMoneyString(parseMoney(unitPrice) * normalizedQuantity),
          import_service_level: serviceLevel,
        });
      }

      recomputeTotals();
      persistCart(cart.value);
      scheduleServerMirror();
      requiresAuth.value = false;
      return true;
    } catch (err) {
      handleError(err, gt('stores.cart_add'));
      return false;
    } finally {
      mutating.value = false;
    }
  }

  function updateItemQuantity(itemId: string, quantity: number) {
    mutating.value = true;
    error.value = null;
    quoteMessage.value = null;
    try {
      const nextQuantity = Math.max(1, Math.floor(quantity));
      const item = cart.value.items.find((entry) => entry.id === itemId);
      if (!item) {
        error.value = gt('stores.cart_item_missing');
        return false;
      }

      item.quantity = nextQuantity;
      recomputeTotals();
      persistCart(cart.value);
      scheduleServerMirror();
      requiresAuth.value = false;
      return true;
    } catch (err) {
      handleError(err, gt('stores.cart_qty'));
      return false;
    } finally {
      mutating.value = false;
    }
  }

  function removeItem(itemId: string) {
    mutating.value = true;
    error.value = null;
    quoteMessage.value = null;
    try {
      cart.value.items = cart.value.items.filter((entry) => entry.id !== itemId);
      recomputeTotals();
      persistCart(cart.value);
      scheduleServerMirror();
      requiresAuth.value = false;
      return true;
    } catch (err) {
      handleError(err, gt('stores.cart_remove'));
      return false;
    } finally {
      mutating.value = false;
    }
  }

  function clearCart() {
    mutating.value = true;
    error.value = null;
    quoteMessage.value = null;
    try {
      cart.value = emptyCart(cart.value.currency);
      persistCart(cart.value);
      scheduleServerMirror();
      requiresAuth.value = false;
      return true;
    } catch (err) {
      handleError(err, gt('stores.cart_clear'));
      return false;
    } finally {
      mutating.value = false;
    }
  }

  async function sendQuoteByEmail(payload: {
    customer_email: string;
    customer_name?: string | null;
    customer_phone?: string | null;
    shipping_address?: string | null;
    notes?: string | null;
    /** Captcha headers of the form (`useTurnstile().headers()`). */
    headers?: Record<string, string>;
  }): Promise<GuestQuoteRequestResponse | null> {
    quoteSubmitting.value = true;
    error.value = null;
    quoteMessage.value = null;
    quoteEmailDelivered.value = null;

    try {
      const customerEmail = payload.customer_email.trim().toLowerCase();
      if (!isValidEmail(customerEmail)) {
        error.value = gt('stores.cart_email');
        return null;
      }

      if (cart.value.items.length === 0) {
        error.value = gt('stores.cart_empty');
        return null;
      }

      const response = await createGuestQuoteRequest(
        {
          customer_email: customerEmail,
          customer_name: payload.customer_name ?? null,
          customer_phone: payload.customer_phone ?? null,
          shipping_address: payload.shipping_address ?? null,
          notes: payload.notes ?? null,
          currency: cart.value.currency,
          items: detailedItems.value.map((entry) => ({
            product_id: entry.item.product_id,
            product_name:
              entry.product?.name ??
              gt('cart.product_n', { id: entry.item.product_id.slice(0, 8) }),
            product_image_url:
              entry.product?.image_url ?? entry.product?.supplier_image_url ?? null,
            quantity: entry.item.quantity,
            unit_price: entry.item.unit_price,
            line_total: entry.item.line_total,
            import_service_level: entry.item.import_service_level ?? null,
          })),
        },
        payload.headers ?? {},
      );

      quoteMessage.value = response.message;
      quoteEmailDelivered.value = response.email_delivered;
      requiresAuth.value = false;
      void attachGuestEmail(customerEmail);
      return response;
    } catch (err) {
      handleError(err, gt('stores.cart_quote'));
      return null;
    } finally {
      quoteSubmitting.value = false;
    }
  }

  function clearMessages() {
    error.value = null;
    quoteMessage.value = null;
    quoteEmailDelivered.value = null;
  }

  async function hydrateProducts(cartItems: LocalCartItem[]) {
    const missingIds = cartItems
      .map((item) => item.product_id)
      .filter((id) => !(id in productsById.value));

    if (missingIds.length === 0) return;

    const loaded = await Promise.all(
      missingIds.map(async (id) => {
        try {
          const product = await getProductById(id);
          return { id, product };
        } catch {
          return { id, product: null };
        }
      }),
    );

    for (const entry of loaded) {
      if (entry.product) {
        productsById.value[entry.id] = entry.product;
      }
    }
  }

  /**
   * How a local line's price compares to the server's line, when the server
   * priced the same thing: not a line of an accepted quote (billed at its
   * quoted price), not one the server cannot order (gone on quote,
   * unpriced), and on the import mode this device holds (a mode switched
   * here while the request was in flight is not a price move).
   */
  function priceMove(local: LocalCartItem, line: ServerCartLine): CartPriceChange | null {
    if (local.from_quote || line.unavailable_code) return null;
    const localLevel = local.import_service_level ?? null;
    if (localLevel !== null && localLevel !== (line.import_service_level ?? null)) return null;
    const previous = parseMoney(local.unit_price);
    const current = parseMoney(line.unit_price);
    if (toMoneyString(previous) === toMoneyString(current)) return null;
    return {
      product_id: line.product_id,
      previous_unit_price: previous,
      current_unit_price: current,
    };
  }

  /** The moves the server reports in its answer (`price_changes`). */
  function reportedChanges(detail: CartDetailPublic): CartPriceChange[] {
    return (detail.price_changes ?? []).map((change) => ({
      product_id: change.product_id,
      product_name: change.product_name,
      previous_unit_price: parseMoney(change.previous_unit_price),
      current_unit_price: parseMoney(change.current_unit_price),
    }));
  }

  /**
   * Add moves to the notice: a line already listed keeps the price the
   * customer first saw and takes the latest one; a line back at that price
   * leaves the notice.
   */
  function notePriceChanges(moves: CartPriceChange[]) {
    if (moves.length === 0) return;
    const next = [...priceChanges.value];
    for (const move of moves) {
      const index = next.findIndex((entry) => entry.product_id === move.product_id);
      const earlier = index >= 0 ? next[index] : undefined;
      const merged: CartPriceChange = earlier
        ? {
            ...earlier,
            ...move,
            previous_unit_price: earlier.previous_unit_price,
          }
        : move;
      if (index >= 0) next.splice(index, 1);
      if (toMoneyString(merged.previous_unit_price) !== toMoneyString(merged.current_unit_price)) {
        next.push(merged);
      }
    }
    priceChanges.value = next;
  }

  /** The customer closed the notice. */
  function dismissPriceChanges() {
    priceChanges.value = [];
  }

  /**
   * Take the server's prices for the lines this device holds, and tell the
   * customer about those that moved. Quantities, lines and modes stay the
   * local ones (the browser is the source of truth until checkout); only
   * the price, which the server owns, is adopted.
   */
  function adoptServerPrices(detail: CartDetailPublic) {
    noteServerCart(detail);
    const moved: CartPriceChange[] = [];
    for (const line of detail.items ?? []) {
      const local = cart.value.items.find((item) => item.product_id === line.product_id);
      if (!local) continue;
      const change = priceMove(local, line);
      if (!change) continue;
      local.unit_price = toMoneyString(change.current_unit_price);
      moved.push(change);
    }
    if (moved.length > 0) {
      recomputeTotals();
      persistCart(cart.value);
      notePriceChanges(moved);
    }
  }

  /**
   * Check the cart's prices against the server's (a customer back after a
   * while: the catalogue moved). The server re-prices its copy of the cart
   * when it is read; the lines this device holds take those prices and the
   * customer is told. Silent on failure: the checkout re-checks every price.
   * Content is not written: a cart left on another device is not replaced.
   */
  let refreshInFlight: Promise<void> | null = null;
  let lastRefreshAt = 0;
  function refreshPrices(): Promise<void> {
    if (typeof window === 'undefined' || cart.value.items.length === 0) {
      return Promise.resolve();
    }
    if (refreshInFlight) return refreshInFlight;
    if (Date.now() - lastRefreshAt < PRICE_REFRESH_INTERVAL_MS) return Promise.resolve();
    refreshInFlight = refreshOnce().finally(() => {
      refreshInFlight = null;
    });
    return refreshInFlight;
  }
  async function refreshOnce(): Promise<void> {
    // The sign-in merge reads and adopts the account's cart itself.
    if (mergeInFlight) await mergeInFlight;
    lastRefreshAt = Date.now();
    try {
      const auth = useAuthStore();
      let detail: CartDetailPublic | null = null;
      if (auth.isAuthenticated) {
        detail = await getMyCart();
      } else {
        const token = guestToken(false);
        if (token) detail = await getGuestCart(token);
      }
      if (detail) adoptServerPrices(detail);
    } catch {
      // offline or refused: the local prices stay, the checkout re-checks
    }
  }

  /**
   * Adopt the server's prices after a `cart.price.changed` checkout refusal.
   *
   * The local cart snapshots the price at the moment the line is added, but
   * the catalog moves under it (supplier sync, FX, customs). The backend
   * refuses to bill a stale price and returns the current one per line; the
   * customer must see that new price before confirming again.
   *
   * Returns true when at least one line actually moved.
   */
  function applyServerPrices(updates: { product_id: string; current_unit_price: string }[]) {
    let changed = false;
    for (const update of updates) {
      const item = cart.value.items.find((entry) => entry.product_id === update.product_id);
      if (!item) continue;
      const nextPrice = toMoneyString(parseMoney(update.current_unit_price));
      if (item.unit_price === nextPrice) continue;
      item.unit_price = nextPrice;
      changed = true;
    }
    if (changed) {
      recomputeTotals();
      persistCart(cart.value);
    }
    return changed;
  }

  function recomputeTotals() {
    for (const item of cart.value.items) {
      item.line_total = toMoneyString(parseMoney(item.unit_price) * item.quantity);
    }

    const subtotal = cart.value.items.reduce((sum, item) => sum + parseMoney(item.line_total), 0);
    cart.value.total_amount = toMoneyString(subtotal);
  }

  /**
   * Sign-out: this device forgets the cart (audit 2026-11). On a shared
   * computer the next person saw — and could order — the previous one's
   * articles. The account's server cart is untouched: it comes back at the
   * next sign-in. A pending mirror is cancelled so it cannot write the old
   * lines back.
   */
  function forgetLocalCart() {
    if (mirrorTimer !== null) {
      clearTimeout(mirrorTimer);
      mirrorTimer = null;
    }
    cart.value = emptyCart(cart.value.currency);
    productsById.value = {};
    serverUnavailable.value = {};
    serverImportPriced.value = {};
    priceChanges.value = [];
    lastRefreshAt = 0;
    error.value = null;
    quoteMessage.value = null;
    persistCart(cart.value);
    forgetGuestToken();
  }

  function handleError(err: unknown, fallback: string) {
    error.value = extractErrorMessage(err, fallback);
  }

  return {
    cart,
    loading,
    mutating,
    mergeAfterLogin,
    setImportMode,
    reorder,
    attachGuestEmail,
    quoteSubmitting,
    error,
    requiresAuth,
    quoteMessage,
    quoteEmailDelivered,
    items,
    detailedItems,
    totalItems,
    totalAmount,
    unavailableCode,
    hasUnavailable,
    isImportPriced,
    seedProduct,
    loadCart,
    addItem,
    updateItemQuantity,
    removeItem,
    clearCart,
    forgetLocalCart,
    adoptServerCart,
    applyServerPrices,
    priceChanges,
    refreshPrices,
    dismissPriceChanges,
    sendQuoteByEmail,
    clearMessages,
  };
});

/** The visitor's cart token, if they have a server cart (read only). */
export function currentGuestToken(): string | null {
  return guestToken(false);
}

/** The visitor's cart token; created on demand when `create` is true. */
function guestToken(create: boolean): string | null {
  if (typeof window === 'undefined') return null;
  try {
    const existing = localStorage.getItem(TOKEN_KEY);
    if (existing) return existing;
    if (!create) return null;
    const token = `g-${crypto.randomUUID().replace(/-/g, '')}-${Date.now().toString(36)}`;
    localStorage.setItem(TOKEN_KEY, token);
    return token;
  } catch {
    return null;
  }
}

function forgetGuestToken(): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    // storage unavailable: nothing kept, nothing to forget
  }
}

function emptyCart(currency = 'XPF'): LocalCart {
  return {
    currency,
    total_amount: '0.00',
    is_checked_out: false,
    items: [],
  };
}

function readPersistedCart(): LocalCart {
  if (typeof window === 'undefined') return emptyCart();

  const raw = localStorage.getItem(STORAGE_KEY);
  if (!raw) return emptyCart();

  try {
    const parsed = JSON.parse(raw) as {
      currency?: unknown;
      items?: unknown;
    };

    const currency =
      typeof parsed.currency === 'string' && parsed.currency.trim().length > 0
        ? parsed.currency.trim().toUpperCase()
        : 'XPF';

    const items = Array.isArray(parsed.items)
      ? parsed.items
          .map((item) => toLocalCartItem(item))
          .filter((item): item is LocalCartItem => item !== null)
      : [];

    return {
      currency,
      total_amount: '0.00',
      is_checked_out: false,
      items,
    };
  } catch {
    return emptyCart();
  }
}

function persistCart(cart: LocalCart) {
  if (typeof window === 'undefined') return;

  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      currency: cart.currency,
      items: cart.items,
    }),
  );
}

function toLocalCartItem(value: unknown): LocalCartItem | null {
  if (!value || typeof value !== 'object') return null;
  const item = value as {
    id?: unknown;
    product_id?: unknown;
    quantity?: unknown;
    unit_price?: unknown;
    line_total?: unknown;
  };

  if (typeof item.product_id !== 'string' || item.product_id.trim().length === 0) {
    return null;
  }

  const quantity = typeof item.quantity === 'number' ? Math.max(1, Math.floor(item.quantity)) : 1;

  const unitPrice = toMoneyString(parseMoney(item.unit_price));
  const lineTotal =
    typeof item.line_total === 'string'
      ? toMoneyString(parseMoney(item.line_total))
      : toMoneyString(parseMoney(unitPrice) * quantity);

  const stored = (value as { import_service_level?: unknown }).import_service_level;
  const fromQuote = (value as { from_quote?: unknown }).from_quote === true;
  return {
    id: typeof item.id === 'string' && item.id.trim().length > 0 ? item.id : item.product_id,
    product_id: item.product_id,
    quantity,
    unit_price: unitPrice,
    line_total: lineTotal,
    import_service_level: typeof stored === 'string' && stored ? stored : null,
    ...(fromQuote ? { from_quote: true } : {}),
  };
}

function parseMoney(value: unknown): number {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : 0;
  }
  if (typeof value === 'string') {
    const parsed = Number.parseFloat(value);
    return Number.isFinite(parsed) ? parsed : 0;
  }
  return 0;
}

function toMoneyString(value: number): string {
  if (!Number.isFinite(value)) return '0.00';
  return value.toFixed(2);
}

function isValidEmail(value: string): boolean {
  return /^(?:[^\s@]+)@(?:[^\s@]+)\.[^\s@]+$/.test(value);
}

function extractErrorMessage(err: unknown, fallback: string): string {
  // The backend's envelope first: `{ error: { code, message } }` (U2).
  const enveloped = apiErrorMessage(err);
  if (enveloped) return enveloped;
  if (typeof err === 'object' && err !== null && 'response' in err) {
    const response = (err as { response?: { data?: unknown } }).response;
    const data = response?.data;

    if (typeof data === 'string' && data.trim().length > 0) {
      return data;
    }

    if (typeof data === 'object' && data !== null) {
      const payload = data as {
        detail?: unknown;
        message?: unknown;
        code?: unknown;
      };

      if (typeof payload.message === 'string' && payload.message.trim().length > 0) {
        return payload.message;
      }

      if (typeof payload.detail === 'string' && payload.detail.trim().length > 0) {
        return payload.detail;
      }

      if (typeof payload.detail === 'object' && payload.detail !== null) {
        const detailMessage = (payload.detail as { message?: unknown }).message;
        if (typeof detailMessage === 'string' && detailMessage.trim().length > 0) {
          return detailMessage;
        }
      }

      if (typeof payload.code === 'string' && payload.code.trim().length > 0) {
        return payload.code;
      }
    }
  }

  // An axios error's own message (« Request failed with status code 503 »,
  // « Network Error ») is English and technical: the caller's fallback says it.
  return fallback;
}
