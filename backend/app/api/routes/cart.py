import uuid
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import func
from sqlalchemy import update as sa_update
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import SQLModel, and_, col, or_, select

from app.api.deps import CurrentUser, SessionDep, module_required
from app.core import runtime_settings
from app.core.captcha import require_captcha
from app.core.config import reference_currency, settings
from app.core.errors import AppError, PriceUnavailableError
from app.core.operator_messages import operator_locale, operator_text
from app.core.rate_limit import rate_limited
from app.features.cart.crud.cart import crud_cart, crud_cart_item
from app.features.cart.crud.quote_request import crud_quote_request
from app.features.cart.models.cart import (
    MAX_LINE_QUANTITY,
    Cart,
    CartDetailPublic,
    CartItem,
    CartItemAddRequest,
    CartItemDetail,
    CartItemQuantityUpdateRequest,
    CartPriceChange,
    CartReplaceRequest,
    CheckoutQuoteResponse,
    CheckoutRequest,
    CheckoutResponse,
    LastLegOptionsResponse,
)
from app.features.cart.models.quote_request import (
    GuestQuoteRequestResponse,
    GuestQuoteRequestSubmit,
    QuoteRequest,
    QuoteRequestCreate,
    QuoteRequestResponse,
    QuoteRequestStatus,
    QuoteRequestSubmit,
)
from app.features.cart.services.line_pricing import (
    get_active_product_or_404,
    levels_of,
    line_level,
    quote_request_line,
    resolve_product,
)
from app.features.cart.services.quote import (
    address_is_proven,
    check_convertible,
    quote_currency,
    quote_pdf_response,
    quoted_levels,
    quoted_prices,
)
from app.features.cart.services.quote_cart import (
    install_quote_in_cart,
    load_convertible_quote,
    my_quote_or_404,
)
from app.features.messaging.links import conversation_about, open_for_quote
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import send_email
from app.features.order.models.order import Order
from app.features.order.services.checkout import place_order
from app.features.order.services.checkout_pricing import cart_checkout_quote
from app.features.order.services.checkout_shipping import (
    destination_chain_for_address,
    destination_chain_for_place,
    load_user_address,
    price_last_legs,
    priced_last_leg_options,
)
from app.features.order.services.customer_actions import (
    order_line_levels,
    order_lines_to_reorder,
)
from app.features.product.models.product import PricingMode, Product, is_service_product
from app.features.product.services.lead_times import EstimateLine
from app.features.product.services.pricing import PricingContext
from app.features.product.services.sale_mode import (
    effective_rules,
    hides_price,
    is_quote,
)
from app.features.shipping.services.import_routes import import_routes
from app.features.user.models.user import User
from app.utils.money import quantize_amount

router = APIRouter(prefix="/cart", tags=["cart"])


def _build_cart_detail(
    cart: Cart,
    items: list[CartItem],
    unavailable: Mapping[uuid.UUID, str] | None = None,
    import_priced: Mapping[uuid.UUID, bool] | None = None,
) -> CartDetailPublic:
    """Build cart detail; ``unavailable``: ``product_id → reason`` of the
    lines that cannot be ordered as they stand (see ``_cart_detail``);
    ``import_priced``: ``product_id → `` whether the price follows the
    import mode (see ``_import_priced``)."""
    item_details = [
        CartItemDetail(
            id=item.id,
            product_id=item.product_id,
            quantity=item.quantity,
            unit_price=item.unit_price,
            line_total=quantize_amount(item.unit_price * item.quantity, cart.currency),
            import_service_level=getattr(item, "import_service_level", None),
            unavailable_code=(unavailable or {}).get(item.product_id),
            import_priced=(import_priced or {}).get(item.product_id, True),
        )
        for item in items
    ]

    return CartDetailPublic(
        id=cart.id,
        user_id=cart.user_id,
        currency=cart.currency,
        total_amount=cart.total_amount,
        is_checked_out=cart.is_checked_out,
        items=item_details,
    )


#: Reason of a cart line whose article went on quote after it was added: the
#: line is kept, at no price, for a quote request; the checkout refuses it.
QUOTE_ONLY_LINE = "cart.item.quote_only"


async def _quoted_unit_prices(
    session: SessionDep, user_id: uuid.UUID | None
) -> dict[uuid.UUID, Decimal]:
    """``product_id → quoted unit price`` over the customer's quotes that can
    still be ordered (issued, in date, not converted): what « Commander » on
    a quote installs in the cart (``install_quote_in_cart``). The newest
    quote wins for a product quoted twice. Empty for a visitor."""
    if user_id is None:
        return {}
    user = await session.get(User, user_id)
    if user is None:
        return {}
    rows = (
        await session.exec(
            select(QuoteRequest)
            .where(
                or_(*_my_quotes_conditions(user)),
                col(QuoteRequest.status) == QuoteRequestStatus.QUOTED.value,
                col(QuoteRequest.order_id).is_(None),
            )
            .order_by(col(QuoteRequest.created_at).asc())
        )
    ).all()
    out: dict[uuid.UUID, Decimal] = {}
    for quote in rows:
        try:
            check_convertible(quote, user=user)
        except AppError:
            continue
        for product_id, (_quantity, price) in quoted_prices(quote).items():
            out[product_id] = price
    return out


async def _unavailable_lines(
    session: SessionDep,
    items: Iterable[CartItem],
    quoted: Mapping[uuid.UUID, Decimal] | None = None,
) -> dict[uuid.UUID, str]:
    """``product_id → reason`` of the lines that cannot be ordered as they
    stand: today, an article sold on quote only (lot C of the brand and quote
    chantier). The server says it; the storefront shows it on the line.

    A line installed from one of the customer's quotes (``quoted``: at the
    quoted price) is not marked: it is ordered through that quote."""
    lines = list(items)
    products: list[Product] = []
    for item in lines:
        product = await session.get(Product, item.product_id)
        if product is not None:
            products.append(product)
    if not products:
        return {}
    from_quote = {
        item.product_id
        for item in lines
        if item.product_id in (quoted or {})
        and Decimal(item.unit_price) == (quoted or {})[item.product_id]
    }
    return {
        product_id: QUOTE_ONLY_LINE
        for product_id, rule in (await effective_rules(session, products)).items()
        if is_quote(rule) and product_id not in from_quote
    }


async def _import_priced(
    session: SessionDep, items: list[CartItem]
) -> dict[uuid.UUID, bool]:
    """``product_id → `` whether the line's price follows the import mode.

    Every line carries a mode (the default route's when none was chosen), but
    only an imported article is priced on it: the effective pricing mode is
    ``import`` (an article of a domestic supplier prices as ``domestic``, a
    service or a fixed price never imports). The storefront offers the mode
    choice only when one line at least is.
    """
    ids = {item.product_id for item in items}
    if not ids:
        return {}
    products = (
        await session.exec(select(Product).where(col(Product.id).in_(ids)))
    ).all()
    context = await PricingContext.for_session(session)
    return {
        product.id: context.effective_mode(product) is PricingMode.IMPORT
        for product in products
    }


async def _cart_detail(
    session: SessionDep, cart: Cart, items: list[CartItem]
) -> CartDetailPublic:
    """``_build_cart_detail`` with the unavailable lines marked."""
    quoted = await _quoted_unit_prices(session, cart.user_id)
    unavailable = await _unavailable_lines(session, items, quoted)
    priced = await _import_priced(session, items)
    return _build_cart_detail(cart, items, unavailable, priced)


async def _repriced_cart_detail(
    session: SessionDep, cart: Cart, items: list[CartItem], user: Any = None
) -> CartDetailPublic:
    """``_cart_detail`` of a cart just read, its lines re-priced first.

    ``CartItem.unit_price`` is the price of the day the line was added; a
    customer coming back later saw that stale price until the checkout
    refused it (``cart.price.changed``) at the last step. Reading the cart
    now prices each line again with the checkout's rule and reports what
    moved (``price_changes``), once.
    """
    changes = await _reprice_cart_lines(session, cart, items, user)
    detail = await _cart_detail(session, cart, items)
    detail.price_changes = changes
    return detail


#: ``product_id → (unit price, import mode)`` of a cart's lines before a
#: mirror rewrites them (``_mirrored_price_changes``).
LineSnapshot = dict[uuid.UUID, tuple[Decimal, str | None]]


def _line_snapshot(items: Iterable[CartItem]) -> LineSnapshot:
    """The lines' prices and modes, copied before a write changes the rows."""
    return {
        item.product_id: (Decimal(item.unit_price), item.import_service_level)
        for item in items
    }


def _mirrored_price_changes(
    detail: CartDetailPublic,
    before: LineSnapshot,
    names: Mapping[uuid.UUID, str],
    quoted: Mapping[uuid.UUID, Decimal] | None = None,
) -> list[CartPriceChange]:
    """The lines a mirror (``PUT``) re-priced on the same import mode.

    A mirror prices every line again; a line that was already in the server
    cart on the same mode and whose price moved is reported like a read
    reports it (``_reprice_cart_lines``). A new line, a mode the customer
    just switched, an article gone on quote (unpriced) and a line at a
    quoted price are not drift.
    """
    changes: list[CartPriceChange] = []
    for line in detail.items:
        previous = before.get(line.product_id)
        if previous is None or line.unavailable_code is not None:
            continue
        price, level = previous
        if level != line.import_service_level:
            continue
        quoted_price = (quoted or {}).get(line.product_id)
        if quoted_price is not None and quoted_price in (price, line.unit_price):
            continue
        old = quantize_amount(price, detail.currency)
        new = quantize_amount(line.unit_price, detail.currency)
        if old == new:
            continue
        changes.append(
            CartPriceChange(
                product_id=line.product_id,
                product_name=names.get(line.product_id, ""),
                previous_unit_price=old,
                current_unit_price=new,
            )
        )
    return changes


async def _reprice_cart_lines(
    session: SessionDep, cart: Cart, items: list[CartItem], user: Any = None
) -> list[CartPriceChange]:
    """Bring the lines' snapshot prices up to date; the lines that moved.

    The rule is the checkout's (``get_active_product_or_404`` then
    ``_revalidate_checkout_prices``): the customer's price on the line's
    import mode. Lines whose price is deliberately fixed keep it: a line of
    one of the customer's issued quotes (at its quoted price), an article
    on quote (marked, unpriced), and a line no longer for sale (left as it
    stands: the cart marks or the checkout refuses it, as before).

    The prices are computed first, with no write and no lock. The drifted
    lines are then written in one short transaction that never waits on a
    lock: the cart row first, then the lines (the checkout's order), each
    taken ``SKIP LOCKED``. A cart the checkout holds (it locks the cart row,
    then calls the suppliers and re-prices the lines itself), a cart ordered
    or retired meanwhile, or a line another write holds is left as it stands
    and nothing is reported for it: the checkout stays the last check, and a
    later read catches up. Each write is also conditional on the snapshot
    read (``unit_price`` unchanged): two tabs reading at once update a line
    once, and only the one whose write landed reports it.
    """
    if not items:
        return []
    cart_id = cart.id
    currency = cart.currency
    quoted = await _quoted_unit_prices(session, cart.user_id)
    drifted: list[tuple[CartItem, Decimal, Decimal, str]] = []
    for item in items:
        stored = Decimal(item.unit_price)
        if item.product_id in quoted and stored == quoted[item.product_id]:
            continue
        try:
            product, quote_only = await resolve_product(
                session,
                product_id=item.product_id,
                user=user,
                service_level=getattr(item, "import_service_level", None),
                allow_quote_only=True,
            )
        except (AppError, PriceUnavailableError):
            # Not priceable now (gone from sale, a missing rate): the line
            # keeps its price; the cart marks it or the checkout refuses it.
            continue
        if quote_only:
            continue
        current = quantize_amount(product.base_price, currency)
        if current == quantize_amount(stored, currency):
            continue
        drifted.append((item, stored, current, product.name))
    if not drifted:
        return []

    # The pricing above took no lock. Never wait on one here: the checkout
    # holds the cart row while it calls the suppliers, then writes these
    # lines; waiting on it (or taking the lines first) would deadlock.
    locked_cart = (
        await session.exec(
            select(Cart.id)
            .where(
                col(Cart.id) == cart_id,
                col(Cart.is_active).is_(True),
                col(Cart.is_checked_out).is_(False),
            )
            .with_for_update(skip_locked=True)
        )
    ).first()
    if locked_cart is None:
        return []
    lockable = set(
        (
            await session.exec(
                select(CartItem.id)
                .where(col(CartItem.id).in_([item.id for item, *_ in drifted]))
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    changes: list[CartPriceChange] = []
    for item, stored, current, name in drifted:
        if item.id not in lockable:
            continue
        written = (
            await session.exec(
                sa_update(CartItem)
                .where(
                    col(CartItem.id) == item.id,
                    col(CartItem.unit_price) == stored,
                    col(CartItem.is_active).is_(True),
                )
                .values(unit_price=current)
                .returning(col(CartItem.id))
            )
        ).first()
        if written is None:
            continue
        changes.append(
            CartPriceChange(
                product_id=item.product_id,
                product_name=name,
                previous_unit_price=quantize_amount(stored, currency),
                current_unit_price=current,
            )
        )
    # The total follows the lines as they stand now (another tab's write
    # included): a sum over the rows, in the same transaction.
    total = (
        await session.exec(
            select(
                func.coalesce(
                    func.sum(col(CartItem.unit_price) * col(CartItem.quantity)), 0
                )
            ).where(
                col(CartItem.cart_id) == cart_id,
                col(CartItem.is_active).is_(True),
                col(CartItem.is_admin_active).is_(True),
            )
        )
    ).one()
    await session.exec(
        sa_update(Cart)
        .where(col(Cart.id) == cart_id)
        .values(total_amount=quantize_amount(Decimal(total), currency))
    )
    await session.commit()
    # The commit expired the rows: read back what the response shows.
    await session.refresh(cart)
    for item in items:
        await session.refresh(item)
    return changes


async def _mirror_line(
    session: SessionDep,
    *,
    product_id: uuid.UUID,
    user: Any = None,
    service_level: str | None = None,
    quoted: Mapping[uuid.UUID, Decimal] | None = None,
) -> Product:
    """The product of a line of a mirrored cart, priced for ``user``.

    An article that went on quote after it was put in the cart is kept, at no
    price (a hidden price is never stored for the cart to read back): the line
    is marked unavailable, the checkout refuses it (``cart.item.quote_only``)
    and a quote request from the cart takes it. Refusing the whole mirror made
    it fail silently, and with it the quote request (review of 01/12/2026).

    An article on quote that one of the customer's quotes prices (``quoted``,
    from ``_quoted_unit_prices``) keeps the quoted price: the cart of an
    accepted quote survives a mirror (a quantity or an import mode changed on
    the cart page) without its lines falling to 0.
    """
    product, quote_only = await resolve_product(
        session,
        product_id=product_id,
        user=user,
        service_level=service_level,
        allow_quote_only=True,
    )
    if quote_only:
        price = (quoted or {}).get(product_id, Decimal("0"))
        set_committed_value(product, "base_price", price)
    return product


class ImportModePublic(SQLModel):
    """An import mode the customer can price the cart on."""

    service_level: str
    label: str
    eta_days: int | None = None
    is_default: bool = False


@router.get("/import-modes", response_model=list[ImportModePublic])
async def list_import_modes(session: SessionDep) -> list[ImportModePublic]:
    """The import modes on offer (rapide, économique…), the default first.

    Each cart line is priced freight included on one of them; the cart lets
    the customer switch — the line then takes that mode's price.
    """
    routes = await import_routes(session)
    return [
        ImportModePublic(
            service_level=route.service_level,
            label=route.customer_label or route.service_level,
            eta_days=route.eta_days,
            is_default=index == 0,
        )
        for index, route in enumerate(routes)
        if route.service_level
    ]


@router.get("/me", response_model=CartDetailPublic)
async def get_my_cart(
    session: SessionDep,
    current_user: CurrentUser,
) -> CartDetailPublic:
    """Get my cart, its lines priced as of now (``price_changes``: what moved)."""
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _repriced_cart_detail(session, cart, items, current_user)


#: The random token a visitor's browser keeps for its server cart (R8 / U9).
GuestCartToken = Annotated[
    str,
    Header(
        alias="X-Cart-Token",
        min_length=16,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Token of the visitor's cart, generated by the storefront",
    ),
]


#: Guest writes: generous for a human, a wall for a script.
_guest_cart_limit = Depends(rate_limited("guest_cart", limit=60, window_seconds=60))


class GuestCartEmail(BaseModel):
    """The e-mail a visitor typed in a form, kept on their cart for the reminder."""

    email: EmailStr


@router.get("/guest", response_model=CartDetailPublic)
async def get_guest_cart(
    session: SessionDep, guest_token: GuestCartToken
) -> CartDetailPublic:
    """The visitor's server cart; empty (and not created) when there is none.

    Its lines are priced as of now, at the reference price (``price_changes``:
    what moved since they were put in the cart)."""
    cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    if cart is None:
        return CartDetailPublic(
            id=uuid.uuid5(uuid.NAMESPACE_URL, guest_token),
            user_id=None,
            currency=settings.REFERENCE_CURRENCY,
            total_amount=Decimal("0.00"),
            is_checked_out=False,
            items=[],
        )
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _repriced_cart_detail(session, cart, items)


@router.put(
    "/guest/items", response_model=CartDetailPublic, dependencies=[_guest_cart_limit]
)
async def replace_guest_cart_items(
    session: SessionDep, guest_token: GuestCartToken, payload: CartReplaceRequest
) -> CartDetailPublic:
    """Mirror the visitor's browser cart into their server cart (R8 / U9).

    Same contract as ``PUT /cart/items`` for an account: whole content, one
    transaction, products validated and priced at the reference price, an
    article on quote kept and marked (``_mirror_line``). The server copy is
    what the abandoned-cart reminder and the merge at sign-in read; the
    browser stays the source of truth until checkout.
    """
    merged: dict[uuid.UUID, int] = {}
    for entry in payload.items:
        merged[entry.product_id] = min(
            merged.get(entry.product_id, 0) + entry.quantity, MAX_LINE_QUANTITY
        )
    cart = await crud_cart.get_or_create_guest_cart(session, guest_token=guest_token)
    cart_id = cart.id
    before = _line_snapshot(
        await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    )
    levels = await levels_of(session, payload.items)
    entries: list[tuple[Product, int]] = []
    for product_id, quantity in merged.items():
        product = await _mirror_line(
            session, product_id=product_id, service_level=levels.get(product_id)
        )
        entries.append((product, quantity))
    # Read before the commits below expire the products.
    names = {product.id: product.name for product, _ in entries}
    await crud_cart_item.replace_cart_items(
        session=session, cart_id=cart_id, entries=entries, levels=levels
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    detail = await _cart_detail(session, cart, items)
    detail.price_changes = _mirrored_price_changes(detail, before, names)
    return detail


@router.delete(
    "/guest/items", response_model=CartDetailPublic, dependencies=[_guest_cart_limit]
)
async def clear_guest_cart(
    session: SessionDep, guest_token: GuestCartToken
) -> CartDetailPublic:
    """Empty the visitor's server cart (nothing is created when there is none)."""
    cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    if cart is None:
        return await get_guest_cart(session, guest_token)
    cart_id = cart.id
    await crud_cart_item.clear_cart(session=session, cart_id=cart_id)
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)
    return _build_cart_detail(cart, [])


@router.patch("/guest", status_code=204, dependencies=[_guest_cart_limit])
async def attach_guest_cart_email(
    session: SessionDep, guest_token: GuestCartToken, payload: GuestCartEmail
) -> None:
    """Keep on the visitor's cart the e-mail they typed in a form (R8 / U9).

    The storefront calls it after a stock alert or a quote request from a
    visitor: it is what lets the « panier oublié » reminder reach them.
    """
    cart = await crud_cart.get_or_create_guest_cart(session, guest_token=guest_token)
    cart.guest_email = str(payload.email).strip().lower()
    session.add(cart)
    await session.commit()


@router.post("/merge", response_model=CartDetailPublic)
async def merge_guest_cart(
    session: SessionDep, current_user: CurrentUser, guest_token: GuestCartToken
) -> CartDetailPublic:
    """Fold the visitor's cart into the account's at sign-in (R8 / U9).

    Lines of both carts are kept; a product present in both takes the larger
    quantity (never the sum: the browser mirrors the same cart as a guest and
    as a customer, summing would double it). A product no longer sellable is
    dropped silently — the sign-in must not fail on a stale line; one gone on
    quote is kept, marked (``_mirror_line``). The guest cart is then retired;
    the storefront forgets its token.
    """
    # Read once: the commits below expire every loaded instance.
    user_id = current_user.id
    account_cart = await crud_cart.get_or_create_active_cart(
        session=session, user_id=user_id
    )
    account_cart_id = account_cart.id
    account_items = await crud_cart_item.get_by_cart_id(
        session=session, cart_id=account_cart_id
    )
    wanted: dict[uuid.UUID, int] = {
        item.product_id: item.quantity for item in account_items
    }
    # The account's lines as they were: those the merge re-prices on the
    # same mode are reported like a read reports them (``price_changes``).
    before = _line_snapshot(account_items)
    names: dict[uuid.UUID, str] = {}
    quoted: Mapping[uuid.UUID, Decimal] = {}
    levels = await levels_of(session, account_items)
    guest_cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    if guest_cart is not None:
        guest_cart_id = guest_cart.id
        guest_items = await crud_cart_item.get_by_cart_id(
            session=session, cart_id=guest_cart_id
        )
        for item in guest_items:
            wanted[item.product_id] = max(wanted.get(item.product_id, 0), item.quantity)
        # The import mode just chosen on this device wins over an older one.
        levels.update(await levels_of(session, guest_items))
        quoted = await _quoted_unit_prices(session, user_id)
        entries: list[tuple[Product, int]] = []
        for product_id, quantity in wanted.items():
            try:
                product = await _mirror_line(
                    session,
                    product_id=product_id,
                    user=current_user,
                    service_level=levels.get(product_id),
                    quoted=quoted,
                )
            except AppError:
                continue
            entries.append((product, quantity))
        # Read before the commits below expire the products.
        names = {product.id: product.name for product, _ in entries}
        await crud_cart_item.replace_cart_items(
            session=session, cart_id=account_cart_id, entries=entries, levels=levels
        )
        await crud_cart.sync_total(session=session, cart_id=account_cart_id)
        await crud_cart_item.clear_cart(session=session, cart_id=guest_cart_id)
        retired = await session.get(Cart, guest_cart_id)
        if retired is not None:
            retired.is_active = False
            session.add(retired)
            await session.commit()
        account_cart = await crud_cart.get_or_create_active_cart(
            session=session, user_id=user_id
        )
    items = await crud_cart_item.get_by_cart_id(
        session=session, cart_id=account_cart_id
    )
    detail = await _cart_detail(session, account_cart, items)
    detail.price_changes = _mirrored_price_changes(detail, before, names, quoted)
    return detail


@router.post(
    "/items",
    response_model=CartDetailPublic,
    status_code=status.HTTP_201_CREATED,
)
async def add_cart_item(
    session: SessionDep,
    current_user: CurrentUser,
    payload: CartItemAddRequest,
) -> CartDetailPublic:
    """Execute add cart item."""
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    # Capture before add_or_increment/sync_total commit (which expire `cart`) —
    # re-reading cart.id from an expired instance triggers a sync lazy-load
    # (MissingGreenlet) in the async session.
    cart_id = cart.id
    level = await line_level(session, payload.import_service_level)
    product = await get_active_product_or_404(
        session, product_id=payload.product_id, user=current_user, service_level=level
    )

    await crud_cart_item.add_or_increment(
        session=session,
        cart_id=cart_id,
        product=product,
        quantity=payload.quantity,
        import_service_level=level,
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    return await _cart_detail(session, cart, items)


class ReorderResponse(SQLModel):
    """The cart after « Re-commander », and what could not be put back."""

    cart: CartDetailPublic
    added: int = 0
    #: Articles of the order that are no longer sold (or no longer visible).
    skipped: int = 0


@router.post("/reorder/{order_id}", response_model=ReorderResponse)
async def reorder_into_cart(
    session: SessionDep,
    current_user: CurrentUser,
    order_id: uuid.UUID,
) -> ReorderResponse:
    """Put the articles of one of the customer's orders back into the cart,
    at today's price; the quantities add to what the cart already holds."""
    user_id = current_user.id
    order = await session.get(Order, order_id)
    if order is None or order.user_id != user_id:
        raise AppError(
            code="order.not_found",
            status_code=404,
            message="Order not found.",
            details={"order_id": str(order_id)},
        )
    wanted = await order_lines_to_reorder(session, order_id=order_id)
    cart = await crud_cart.get_or_create_active_cart(session=session, user_id=user_id)
    cart_id = cart.id
    # What the cart holds now plus the order's quantities, written in one
    # transaction (same path as the sign-in merge: each add would commit and
    # expire the products priced for this customer).
    current_items = await crud_cart_item.get_by_cart_id(
        session=session, cart_id=cart_id
    )
    quantities: dict[uuid.UUID, int] = {
        item.product_id: item.quantity for item in current_items
    }
    levels = await levels_of(session, current_items)
    # An article not already in the cart comes back on the import mode it
    # was paid on (when still on offer, else the default one); one already
    # in the cart keeps the cart's mode.
    for product_id, level in (
        await order_line_levels(session, order_id=order_id)
    ).items():
        if product_id not in levels:
            levels[product_id] = await line_level(session, level)
    added = skipped = 0
    for product_id, quantity in wanted:
        quantities[product_id] = min(
            quantities.get(product_id, 0) + quantity, MAX_LINE_QUANTITY
        )
    entries: list[tuple[Product, int]] = []
    reordered = {product_id for product_id, _ in wanted}
    in_cart = {item.product_id for item in current_items}
    for product_id, quantity in quantities.items():
        try:
            product, quote_only = await resolve_product(
                session,
                product_id=product_id,
                user=current_user,
                service_level=levels.get(product_id),
                allow_quote_only=True,
            )
        except AppError:
            if product_id in reordered:
                skipped += 1
            continue
        if quote_only:
            # Gone on quote: not put back; a line already in the cart stays,
            # marked, as the mirror keeps it.
            if product_id in reordered:
                skipped += 1
            if product_id not in in_cart:
                continue
            quantity = next(
                i.quantity for i in current_items if i.product_id == product_id
            )
            set_committed_value(product, "base_price", Decimal("0"))
        elif product_id in reordered:
            added += 1
        entries.append((product, quantity))
    await crud_cart_item.replace_cart_items(
        session=session, cart_id=cart_id, entries=entries, levels=levels
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    cart = await crud_cart.get_or_create_active_cart(session=session, user_id=user_id)
    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    return ReorderResponse(
        cart=await _cart_detail(session, cart, items), added=added, skipped=skipped
    )


@router.patch("/items/{item_id}", response_model=CartDetailPublic)
async def update_cart_item_quantity(
    session: SessionDep,
    current_user: CurrentUser,
    item_id: uuid.UUID,
    payload: CartItemQuantityUpdateRequest,
) -> CartDetailPublic:
    """Update cart item quantity."""
    item = await crud_cart_item.get_active_item_for_user(
        session=session,
        item_id=item_id,
        user_id=current_user.id,
    )
    if item is None:
        raise AppError(
            code="cart.item.not_found",
            status_code=404,
            message="This line is no longer in your cart.",
            details={"item_id": str(item_id)},
        )

    await crud_cart_item.update_quantity(
        session=session,
        item=item,
        quantity=payload.quantity,
    )
    await crud_cart.sync_total(session=session, cart_id=item.cart_id)

    cart = await session.get(Cart, item.cart_id)
    if cart is None:
        raise AppError(
            code="cart.not_found",
            status_code=404,
            message="Cart not found.",
            details={"cart_id": str(item.cart_id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _cart_detail(session, cart, items)


@router.delete("/items/{item_id}", response_model=CartDetailPublic)
async def remove_cart_item(
    session: SessionDep,
    current_user: CurrentUser,
    item_id: uuid.UUID,
) -> CartDetailPublic:
    """Remove cart item."""
    item = await crud_cart_item.get_active_item_for_user(
        session=session,
        item_id=item_id,
        user_id=current_user.id,
    )
    if item is None:
        raise AppError(
            code="cart.item.not_found",
            status_code=404,
            message="This line is no longer in your cart.",
            details={"item_id": str(item_id)},
        )

    await crud_cart_item.deactivate_item(session=session, item=item)
    await crud_cart.sync_total(session=session, cart_id=item.cart_id)

    cart = await session.get(Cart, item.cart_id)
    if cart is None:
        raise AppError(
            code="cart.not_found",
            status_code=404,
            message="Cart not found.",
            details={"cart_id": str(item.cart_id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    return await _cart_detail(session, cart, items)


@router.put("/items", response_model=CartDetailPublic)
async def replace_my_cart_items(
    session: SessionDep,
    current_user: CurrentUser,
    payload: CartReplaceRequest,
) -> CartDetailPublic:
    """Install a whole cart content in one transaction.

    The storefront cart lives in the browser; mirroring it into the backend
    used to mean a DELETE followed by one POST per line. That sequence is not
    atomic: a failure in the middle left a truncated server cart, which the
    checkout then ordered as if it were complete. It was not a merge either —
    the clear destroyed whatever the account already had, so a cart built on
    one device was wiped by a checkout started on another.

    Products are resolved and validated first (existence, availability,
    sellability, current price), then written in a single transaction. An
    article gone on quote is kept and marked (``_mirror_line``): the quote
    request from the cart, which sends the cart here first, takes it.
    """
    # Merge repeats before touching anything: two lines for the same product
    # would otherwise violate the one-row-per-product invariant of the cart.
    merged: dict[uuid.UUID, int] = {}
    for entry in payload.items:
        merged[entry.product_id] = min(
            merged.get(entry.product_id, 0) + entry.quantity, MAX_LINE_QUANTITY
        )

    # The quoted prices of the customer's open quotes: a line of an accepted
    # quote keeps its price (read before the commit below expires the user).
    quoted = await _quoted_unit_prices(session, current_user.id)
    # Resolve the cart BEFORE the products: get_or_create_active_cart commits,
    # and a commit expires every loaded instance. Resolving products first
    # would leave them expired — and, worse, would discard the sale price
    # get_active_product_or_404 just computed onto product.base_price.
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    # Capture before replace/sync_total commit (which expire `cart`) — reading
    # cart.id from an expired instance triggers a sync lazy-load (MissingGreenlet).
    cart_id = cart.id
    before = _line_snapshot(
        await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    )

    levels = await levels_of(session, payload.items)
    entries: list[tuple[Product, int]] = []
    for product_id, quantity in merged.items():
        product = await _mirror_line(
            session,
            product_id=product_id,
            user=current_user,
            service_level=levels.get(product_id),
            quoted=quoted,
        )
        entries.append((product, quantity))
    # Read before the commits below expire the products.
    names = {product.id: product.name for product, _ in entries}

    await crud_cart_item.replace_cart_items(
        session=session,
        cart_id=cart_id,
        entries=entries,
        levels=levels,
    )
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart_id)
    detail = await _cart_detail(session, cart, items)
    detail.price_changes = _mirrored_price_changes(detail, before, names, quoted)
    return detail


@router.delete("/items", response_model=CartDetailPublic)
async def clear_my_cart(
    session: SessionDep,
    current_user: CurrentUser,
) -> CartDetailPublic:
    """Execute clear my cart."""
    cart = await crud_cart.get_or_create_active_cart(
        session=session,
        user_id=current_user.id,
    )
    # Capture the id before clear_cart/sync_total commit (which expire `cart`);
    # re-reading cart.id from an expired instance triggers a sync lazy-load
    # (MissingGreenlet) in the async session.
    cart_id = cart.id

    await crud_cart_item.clear_cart(session=session, cart_id=cart_id)
    await crud_cart.sync_total(session=session, cart_id=cart_id)
    await session.refresh(cart)

    return _build_cart_detail(cart, [])


def _snapshot_text_value(
    item: dict[str, str | None],
    key: str,
    *,
    fallback: str = "n/a",
) -> str:
    """Get snapshot value normalized for text rendering."""
    value = item.get(key)
    if value is None:
        return fallback

    normalized = str(value).strip()
    if not normalized:
        return fallback
    return normalized


def _quote_items(
    item_snapshots: list[dict[str, str | None]],
) -> list[dict[str, str]]:
    """Normalise cart snapshots into template-friendly item rows."""
    return [
        {
            "product_name": _snapshot_text_value(
                item, "product_name", fallback="Produit"
            ),
            "quantity": _snapshot_text_value(item, "quantity", fallback="0"),
            "unit_price": _snapshot_text_value(item, "unit_price", fallback="0.00"),
            "line_total": _snapshot_text_value(item, "line_total", fallback="0.00"),
            "image_url": _snapshot_text_value(item, "image_url", fallback=""),
        }
        for item in item_snapshots
    ]


def _render_quote_email(
    *,
    subtitle: str,
    contact: str,
    summary: list[tuple[str, str]],
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
) -> tuple[str, str, str]:
    """Render a quote-request support email via the shared email layout."""
    email = render_email(
        "quote_request",
        # Read by the shop's team: the operator's language.
        lang=operator_locale(),
        subtitle=subtitle,
        contact=contact,
        item_count=len(item_snapshots),
        summary=[{"label": label, "value": value} for label, value in summary],
        items=_quote_items(item_snapshots),
        currency=currency.strip().upper() or settings.REFERENCE_CURRENCY,
        subtotal=str(subtotal_amount),
        shop_name=runtime_settings.peek("shop_name"),
    )
    return email.subject, email.text, email.html


def _format_quote_support_email(
    *,
    current_user: User,
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
    shipping_address: str | None,
    notes: str | None,
) -> tuple[str, str, str]:
    """Build subject and body for support quote request emails."""
    return _render_quote_email(
        subtitle=operator_text("quote.subtitle_account"),
        contact=str(current_user.email),
        summary=[
            (operator_text("quote.user"), str(current_user.id)),
            (operator_text("quote.email"), str(current_user.email)),
            (operator_text("quote.name"), current_user.full_name or "n/a"),
            (operator_text("quote.phone"), current_user.phone or "n/a"),
            (operator_text("quote.address"), shipping_address or "n/a"),
            (operator_text("quote.notes"), notes or "n/a"),
        ],
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )


def _format_guest_quote_support_email(
    *,
    customer_email: str,
    customer_name: str | None,
    customer_phone: str | None,
    currency: str,
    item_snapshots: list[dict[str, str | None]],
    subtotal_amount: Decimal,
    shipping_address: str | None,
    notes: str | None,
) -> tuple[str, str, str]:
    """Build subject and body for guest quote request emails."""
    return _render_quote_email(
        subtitle=operator_text("quote.subtitle_public"),
        contact=customer_email,
        summary=[
            (operator_text("quote.email"), customer_email),
            (operator_text("quote.name"), customer_name or "n/a"),
            (operator_text("quote.phone"), customer_phone or "n/a"),
            (operator_text("quote.address"), shipping_address or "n/a"),
            (operator_text("quote.notes"), notes or "n/a"),
        ],
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )


async def _send_quote_support_email(
    *,
    session: SessionDep,
    recipient: str,
    subject: str,
    text: str,
    html: str | None,
    metadata: dict[str, Any],
) -> bool:
    """Send the quote request to the shop, journaled."""
    result = await send_email(
        session,
        recipient=recipient,
        subject=subject,
        text=text,
        html=html,
        event_type=str(metadata.get("event_type") or "quote.requested"),
        metadata=metadata,
    )
    return result.delivered


@router.post(
    "/quote-request",
    dependencies=[
        Depends(module_required("quotes")),
        # R8 / U5: a quote is an e-mail to the shop; 10 per address and 10 min.
        Depends(rate_limited("quote_request", limit=10, window_seconds=600)),
    ],
    response_model=QuoteRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_quote_request(
    session: SessionDep,
    current_user: CurrentUser,
    payload: QuoteRequestSubmit,
) -> QuoteRequestResponse:
    """Create a quote request from the active cart and notify support."""
    support_email = str(
        await runtime_settings.get("email_support", session) or ""
    ).strip()
    if not support_email:
        raise AppError(
            code="cart.quote.unavailable",
            status_code=503,
            message="Quote requests are unavailable at the moment.",
            details={"setting": "EMAIL_SUPPORT"},
        )

    cart = await crud_cart.get_active_cart_by_user(
        session=session,
        user_id=current_user.id,
    )
    if cart is None:
        raise AppError(
            code="cart.active.not_found",
            status_code=400,
            message="Your cart is empty.",
            details={"user_id": str(current_user.id)},
        )

    items = await crud_cart_item.get_by_cart_id(session=session, cart_id=cart.id)
    if not items:
        raise AppError(
            code="cart.empty",
            status_code=400,
            message="Your cart is empty.",
            details={"cart_id": str(cart.id)},
        )

    item_snapshots: list[dict[str, str | None]] = []
    subtotal_amount = Decimal("0.00")
    for item in items:
        product, quote_only = await resolve_product(
            session,
            product_id=item.product_id,
            user=current_user,
            service_level=getattr(item, "import_service_level", None),
            allow_quote_only=True,
        )
        # A line on quote is kept in the cart at no price: the request takes
        # the price the server computes for the customer (0 when it cannot
        # be computed), as a request made from a page does.
        unit_price = (
            quantize_amount(Decimal(str(product.base_price or 0)), cart.currency)
            if quote_only
            else item.unit_price
        )
        line_total = quantize_amount(unit_price * item.quantity, cart.currency)
        subtotal_amount += line_total
        item_snapshots.append(
            {
                "product_id": str(item.product_id),
                "product_name": product.name,
                "image_url": getattr(product, "image_url", None)
                or getattr(product, "supplier_image_url", None),
                "quantity": str(item.quantity),
                "unit_price": str(unit_price),
                "line_total": str(line_total),
                "import_service_level": getattr(item, "import_service_level", None),
            }
        )

    subject, email_body, email_html = _format_quote_support_email(
        current_user=current_user,
        currency=cart.currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
        shipping_address=payload.shipping_address,
        notes=payload.notes,
    )

    quote_request = await crud_quote_request.create_draft(
        session=session,
        data=QuoteRequestCreate(
            user_id=current_user.id,
            cart_id=cart.id,
            email=str(current_user.email),
            phone=current_user.phone,
            full_name=current_user.full_name,
            shipping_address=payload.shipping_address,
            notes=payload.notes,
            status=QuoteRequestStatus.REQUESTED,
            items_snapshot={
                "currency": cart.currency,
                "subtotal_amount": str(subtotal_amount),
                "items": item_snapshots,
            },
        ),
        user=current_user,
    )
    # The customer gets a conversation where the answer will come (MSG5).
    await open_for_quote(session, quote_request, customer=current_user)

    email_delivered = await _send_quote_support_email(
        session=session,
        recipient=support_email,
        subject=subject,
        text=email_body,
        html=email_html,
        metadata={
            "event_type": "quote.requested",
            "quote_request_id": str(quote_request.id),
            "user_id": str(current_user.id),
        },
    )

    if not email_delivered:
        quote_request.status = QuoteRequestStatus.EMAIL_FAILED
        session.add(quote_request)

    await session.commit()
    await session.refresh(quote_request)

    return QuoteRequestResponse(
        quote_request_id=quote_request.id,
        email_delivered=email_delivered,
        message=(
            "Quote request created and support notified"
            if email_delivered
            else "Quote request created but support email failed"
        ),
    )


class MyQuoteItem(BaseModel):
    """An issued (or pending) quote as the customer sees it."""

    id: uuid.UUID
    quote_number: str | None
    status: str
    created_at: datetime | None
    quoted_at: datetime | None
    valid_until: date | None
    currency: str | None
    total_amount: str | None
    order_id: uuid.UUID | None
    #: Issued, in date, not converted, made of catalogue products.
    can_order: bool
    #: The sales conversation about this request (messaging), if any.
    conversation_id: uuid.UUID | None = None


def _my_quote_item(quote: QuoteRequest, *, user: User) -> MyQuoteItem:
    snapshot = quote.quote_snapshot or {}
    try:
        check_convertible(quote, user=user)
        can_order = True
    except AppError:
        can_order = False
    return MyQuoteItem(
        id=quote.id,
        quote_number=quote.quote_number,
        status=quote.status,
        created_at=quote.created_at,
        quoted_at=quote.quoted_at,
        valid_until=quote.valid_until,
        currency=str(snapshot.get("currency") or quote_currency(quote)),
        total_amount=snapshot.get("total_amount"),
        order_id=quote.order_id,
        can_order=can_order,
    )


def _my_quotes_conditions(user: User) -> list[Any]:
    """The account's requests and, for a proven address only, the requests
    made with it before signing up — never another account's request, and
    nothing by e-mail for a guest session (anyone can open one)."""
    conditions: list[Any] = [col(QuoteRequest.user_id) == user.id]
    if address_is_proven(user):
        conditions.append(
            and_(
                col(QuoteRequest.user_id).is_(None),
                func.lower(col(QuoteRequest.email)) == str(user.email).lower(),
            )
        )
    return conditions


@router.get("/quote-requests/me", response_model=list[MyQuoteItem])
async def list_my_quotes(
    session: SessionDep, current_user: CurrentUser
) -> list[MyQuoteItem]:
    """The customer's quote requests and issued quotes, newest first."""
    rows = (
        await session.exec(
            select(QuoteRequest)
            .where(or_(*_my_quotes_conditions(current_user)))
            .order_by(col(QuoteRequest.created_at).desc())
        )
    ).all()
    items = [_my_quote_item(q, user=current_user) for q in rows]
    for item in items:
        conversation = await conversation_about(session, "quote_request", item.id)
        # Only the customer's own conversation (a visitor's stays theirs).
        if conversation is not None and conversation.customer_id == current_user.id:
            item.conversation_id = conversation.id
    return items


@router.get("/quote-requests/me/{quote_id}/pdf")
async def download_my_quote_pdf(
    quote_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> Response:
    """The PDF of one of the customer's issued quotes."""
    return await quote_pdf_response(
        await my_quote_or_404(session, quote_id, current_user)
    )


@router.post(
    "/quote-requests/me/{quote_id}/accept",
    response_model=CartDetailPublic,
    dependencies=[Depends(module_required("quotes"))],
)
async def accept_my_quote(
    quote_id: uuid.UUID, session: SessionDep, current_user: CurrentUser
) -> CartDetailPublic:
    """Load the quote into the cart at the quoted prices; the checkout then
    orders it with ``quote_request_id`` (which rebuilds the cart the same way,
    so nothing typed in between can change the amounts)."""
    quote = await load_convertible_quote(session, quote_id, current_user)
    prices = quoted_prices(quote)  # before the cart commits expire the quote
    levels = quoted_levels(quote)
    cart = await crud_cart.get_or_create_active_cart(
        session=session, user_id=current_user.id
    )
    cart_id = cart.id
    items = await install_quote_in_cart(
        session, cart_id=cart_id, prices=prices, levels=levels
    )
    cart = await crud_cart.get_or_create_active_cart(
        session=session, user_id=current_user.id
    )
    return _build_cart_detail(
        cart, items, import_priced=await _import_priced(session, items)
    )


@router.post(
    "/guest-quote-request",
    dependencies=[
        Depends(module_required("quotes")),
        # R8 / U5: a public form — 5 requests per address and 10 minutes.
        Depends(rate_limited("guest_quote", limit=5, window_seconds=600)),
    ],
    response_model=GuestQuoteRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_guest_quote_request(
    payload: GuestQuoteRequestSubmit,
    request: Request,
    session: SessionDep,
) -> GuestQuoteRequestResponse:
    """Enregistrer puis transmettre une demande de devis d'un visiteur.

    La demande est **persistée avant l'envoi** : auparavant elle n'existait que
    sous forme d'email, et un échec d'envoi la perdait définitivement alors que
    l'endpoint répondait 201. Le back-office (A11) est désormais le filet.
    """
    await require_captcha(request, session)
    support_email = str(
        await runtime_settings.get("email_support", session) or ""
    ).strip()
    if not support_email:
        raise AppError(
            code="cart.quote.unavailable",
            status_code=503,
            message="Quote requests are unavailable at the moment.",
            details={"setting": "EMAIL_SUPPORT"},
        )

    customer_email = payload.customer_email.strip().lower()
    if not customer_email or "@" not in customer_email:
        raise AppError(
            code="cart.quote.invalid_email",
            status_code=400,
            message="Invalid e-mail address.",
            details={"field": "customer_email"},
        )

    if not payload.items:
        raise AppError(
            code="cart.empty",
            status_code=400,
            message="Your cart is empty.",
            details={"reason": "guest_payload_items_empty"},
        )

    # Named and priced by the server, as the page requests are: the prices
    # (and the currency) the browser sends are ignored, the payload keeps its
    # shape for the storefronts already deployed.
    currency = reference_currency()
    item_snapshots: list[dict[str, str | None]] = []
    for item in payload.items:
        line: dict[str, str | None] | None = None
        if item.product_id is not None:
            try:
                line = await quote_request_line(
                    session,
                    product_id=item.product_id,
                    quantity=item.quantity,
                    user=None,
                    currency=currency,
                    service_level=item.import_service_level,
                )
            except AppError as exc:
                if exc.code != "cart.product.not_found":
                    raise
        if line is None:
            # An article gone from the catalogue (or never in it): kept by its
            # name for the team, off catalogue and unpriced.
            line = {
                "product_id": "n/a",
                "product_name": item.product_name,
                "image_url": None,
                "quantity": str(item.quantity),
                "unit_price": "0.00",
                "line_total": "0.00",
                "import_service_level": item.import_service_level,
            }
        item_snapshots.append(line)
    subtotal_amount = quantize_amount(
        sum(
            (Decimal(str(line["line_total"])) for line in item_snapshots), Decimal("0")
        ),
        currency,
    )

    subject, email_body, email_html = _format_guest_quote_support_email(
        customer_email=customer_email,
        customer_name=payload.customer_name,
        customer_phone=payload.customer_phone,
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
        shipping_address=payload.shipping_address,
        notes=payload.notes,
    )

    # Persistée d'abord, et committée : si l'envoi échoue ensuite, la demande
    # reste consultable dans le back-office avec le statut qui le dit.
    quote_request = await crud_quote_request.create_draft(
        session=session,
        data=QuoteRequestCreate(
            user_id=None,
            cart_id=None,
            email=customer_email,
            phone=payload.customer_phone,
            full_name=payload.customer_name,
            shipping_address=payload.shipping_address,
            notes=payload.notes,
            status=QuoteRequestStatus.REQUESTED,
            items_snapshot={
                "currency": currency,
                "subtotal_amount": str(subtotal_amount),
                "items": item_snapshots,
            },
        ),
        user=None,
    )
    # A visitor's conversation: answered by e-mail, nothing sent before (MSG5).
    await open_for_quote(session, quote_request, customer=None)
    # Capturé AVANT le commit : celui-ci expire l'instance, et relire un
    # attribut expiré depuis du code asynchrone lève MissingGreenlet.
    quote_request_id = quote_request.id
    await session.commit()

    email_delivered = await _send_quote_support_email(
        session=session,
        recipient=support_email,
        subject=subject,
        text=email_body,
        html=email_html,
        metadata={
            "event_type": "quote.requested.guest",
            "quote_request_id": str(quote_request_id),
            "customer_email": customer_email,
            "item_count": len(item_snapshots),
        },
    )

    if not email_delivered:
        # Rechargée plutôt que réutilisée, pour la même raison.
        failed = await session.get(QuoteRequest, quote_request_id)
        if failed is not None:
            failed.status = QuoteRequestStatus.EMAIL_FAILED
            session.add(failed)
            await session.commit()

    return GuestQuoteRequestResponse(
        email_delivered=email_delivered,
        message=(
            "Guest quote request sent to support"
            if email_delivered
            else "Guest quote request received but support email failed"
        ),
    )


@router.get("/me/checkout-quote", response_model=CheckoutQuoteResponse)
async def get_checkout_quote(
    session: SessionDep,
    current_user: CurrentUser,
    address_id: uuid.UUID | None = Query(
        default=None, description="Shipping address (must belong to the user)"
    ),
    delivery_type: str | None = Query(
        default=None, description="Chosen last-leg delivery mode"
    ),
    payment_method_id: uuid.UUID | None = Query(
        default=None, description="Chosen payment method (its fee is added)"
    ),
    pickup_place_id: Annotated[
        uuid.UUID | None,
        Query(description="Chosen pickup point, for a mode offering several"),
    ] = None,
    # Annotated so a direct call (tests, other routes) gets real defaults
    # rather than the Query markers for the parameters it omits.
    discount_code: Annotated[
        str | None, Query(max_length=50, description="Promo code to price")
    ] = None,
    payment_plan: Annotated[
        str | None, Query(description="« deposit » to quote a deposit at checkout")
    ] = None,
    quote_request_id: Annotated[
        uuid.UUID | None,
        Query(description="Issued quote being ordered (its delivery fee)"),
    ] = None,
    use_store_credit: Annotated[
        bool, Query(description="Spend the store credit on the amount due now")
    ] = False,
) -> CheckoutQuoteResponse:
    """The amounts ``POST /cart/checkout`` will bill for the current backend
    cart and these choices — same computation, so the recap is the debit.

    Read-only: nothing is reserved, revalidated or written. An empty cart
    quotes zero rather than failing, so the recap can render early.
    """
    return await cart_checkout_quote(
        session,
        current_user=current_user,
        address_id=address_id,
        delivery_type=delivery_type,
        payment_method_id=payment_method_id,
        pickup_place_id=pickup_place_id,
        discount_code=discount_code,
        payment_plan=payment_plan,
        quote_request_id=quote_request_id,
        use_store_credit=use_store_credit,
    )


@router.get("/me/last-leg-options", response_model=LastLegOptionsResponse)
async def get_last_leg_options(
    session: SessionDep,
    current_user: CurrentUser,
    address_id: uuid.UUID | None = Query(
        default=None,
        description=(
            "Shipping address whose destination filters the delivery modes "
            "(must belong to the current user). Without it, only "
            "destination-independent modes are returned."
        ),
    ),
    place_id: uuid.UUID | None = Query(
        default=None,
        description="Destination zone (island) when no address is chosen yet",
    ),
) -> LastLegOptionsResponse:
    """Priced last-leg (zone C) delivery options for the current cart.

    Lets the storefront show each delivery mode's price before checkout. Only
    delivery modes whose route serves the destination appear — plus the
    always-available ones (in-store pickup...).
    """
    cart = await crud_cart.get_active_cart_by_user(
        session=session, user_id=current_user.id
    )
    address = await load_user_address(
        session, user_id=current_user.id, address_id=address_id
    )
    destination_chain = (
        await destination_chain_for_address(session, address=address)
        if address is not None
        else await destination_chain_for_place(
            session, place_id if isinstance(place_id, uuid.UUID) else None
        )
    )
    return await priced_last_leg_options(
        session, cart=cart, user=current_user, destination_chain=destination_chain
    )


@router.get(
    "/guest/last-leg-options",
    response_model=LastLegOptionsResponse,
    dependencies=[_guest_cart_limit],
)
async def get_guest_last_leg_options(
    session: SessionDep,
    guest_token: GuestCartToken,
    place_id: uuid.UUID | None = Query(
        default=None, description="Destination zone (island) picked by the visitor"
    ),
) -> LastLegOptionsResponse:
    """The delivery price to an island before signing in: the visitor picks
    the island, the delivery modes serving it are priced for their cart —
    « le prix final rendu, avant de commander »."""
    cart = await crud_cart.get_active_guest_cart(session, guest_token=guest_token)
    destination_chain = await destination_chain_for_place(
        session, place_id if isinstance(place_id, uuid.UUID) else None
    )
    return await priced_last_leg_options(
        session, cart=cart, user=None, destination_chain=destination_chain
    )


@router.get(
    "/estimate/product/{product_id}",
    response_model=LastLegOptionsResponse,
    dependencies=[Depends(rate_limited("ship_estimate", limit=60, window_seconds=60))],
)
async def estimate_product_shipping(
    session: SessionDep,
    product_id: uuid.UUID,
    place_id: uuid.UUID | None = Query(
        default=None, description="Destination zone (island) picked by the visitor"
    ),
    quantity: int = Query(default=1, ge=1, le=99),
    service_level: str | None = Query(
        default=None,
        max_length=50,
        description=(
            "Import mode picked on the product page; the default route when "
            "empty or unknown"
        ),
    ),
) -> LastLegOptionsResponse:
    """The delivery price of one product to an island, from its page, before
    anything is in the cart: priced like the cart estimate, at the reference
    price (the checkout bills the real shipment). The delay counts the
    import mode picked on the page (``service_level``), as the cart line
    added from it will."""
    product, quote_only = await resolve_product(
        session, product_id=product_id, allow_quote_only=True
    )
    weight = (
        Decimal(str(product.weight))
        if product.weight and not is_service_product(product)
        else Decimal("0")
    )
    if quote_only and weight <= 0 and not is_service_product(product):
        # Sold on quote with no weight (published all the same, decision of
        # 01/12/2026): an estimate would price an empty parcel. Only the
        # quote prices its delivery — no option, as for its shipping modes.
        return LastLegOptionsResponse(currency=settings.REFERENCE_CURRENCY)
    # A hidden price (on quote, « Sur devis ») must not be read back from a
    # value rate or a free-shipping threshold: the estimate then goes on the
    # weight alone (the quote prices the real delivery).
    hidden = hides_price((await effective_rules(session, [product]))[product.id])
    declared_value = (
        Decimal("0")
        if hidden or is_service_product(product)
        else product.base_price * quantity
    )
    return await price_last_legs(
        session,
        products=[product],
        declared_value=declared_value,
        total_weight_kg=(weight * quantity) if weight > 0 else Decimal("0"),
        currency=settings.REFERENCE_CURRENCY,
        destination_chain=await destination_chain_for_place(session, place_id),
        estimate_lines=[
            EstimateLine(
                product=product,
                quantity=quantity,
                # Called directly (tests), the default is the Query marker.
                service_level=service_level if isinstance(service_level, str) else None,
            )
        ],
    )


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    status_code=status.HTTP_201_CREATED,
    # R8 / U5: a checkout reserves stock and may open a payment; 10 per
    # address and minute is far above a customer, far below a script.
    dependencies=[Depends(rate_limited("checkout", limit=10, window_seconds=60))],
)
async def checkout_my_cart(
    session: SessionDep,
    current_user: CurrentUser,
    payload: CheckoutRequest,
) -> CheckoutResponse:
    """Execute checkout my cart."""
    return await place_order(session, current_user=current_user, payload=payload)
