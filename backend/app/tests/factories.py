"""Shared factories of the tests: the rows a test needs, built in one call.

Rules, the same for every factory:

- ``build_*`` returns an instance that is not added to any session (a unit
  test's input, or a row to tweak before adding it);
- ``make_*`` adds the row and flushes, never commits: the test owns the
  transaction, and the returned instance stays live. A route the test calls
  commits and expires it: read the ``id`` (and anything else needed) before,
  or pass the route a detached :func:`actor`;
- unique columns get a random value (an e-mail, an order number, a code), so
  two calls never collide; any field can be passed to override a default;
- status rows go through the application's own get-or-create
  (:func:`app.features.base.status.get_or_create_status`), as the flows
  create them.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, TypeVar, cast

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.features.base.status import get_or_create_status
from app.features.cart.models.cart import Cart, CartItem
from app.features.cart.models.quote_request import QuoteRequest
from app.features.departure.models import GroupedDeparture
from app.features.integrations.models.supplier import Supplier
from app.features.inventory.models.inventory import Inventory
from app.features.messaging.models import Conversation
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment import Payment
from app.features.payment.models.payment_status import PaymentStatus
from app.features.place.models import Place
from app.features.product.models.brand import Brand
from app.features.product.models.category import Category
from app.features.product.models.price_group import PriceGroup
from app.features.product.models.product import PricingMode, Product
from app.features.product.models.stock_alert import StockAlert
from app.features.product.models.tax_rate import TaxRate
from app.features.returns.models import ReturnRequest
from app.features.shipping.crud.status import crud_status_definition
from app.features.shipping.models.route import ShippingRoute
from app.features.shipping.models.route_tracking import (
    ShippingRouteTracking,
    ShippingRouteTrackingConsolidation,
)
from app.features.shipping.models.status import StatusDefinition
from app.features.system.modules import set_module
from app.features.user.models.address import Address
from app.features.user.models.review import Review
from app.features.user.models.user import User
from app.features.user.models.wishlist import Wishlist
from app.features.user.staff import STAFF_ROLES

#: The shop's currency: every amount a factory writes is in it.
CURRENCY = settings.REFERENCE_CURRENCY

RowType = TypeVar("RowType")


def unique(prefix: str, length: int = 8) -> str:
    """``prefix`` and a random suffix: a value no other call returns."""
    return f"{prefix}{uuid.uuid4().hex[:length]}"


async def _saved(session: AsyncSession, row: RowType) -> RowType:
    session.add(row)
    await session.flush()
    return row


# -- users and authentication ----------------------------------------------


def build_user(
    *,
    email: str | None = None,
    superuser: bool = False,
    staff_role: str | None = None,
    active: bool = True,
    verified: bool = True,
    password: str | None = None,
    totp_enabled: bool = False,
    **fields: Any,
) -> User:
    """A verified, active customer (a superuser or a team member when
    asked). ``password`` is hashed for the tests that sign in; any other
    user gets a placeholder hash no password matches."""
    if staff_role is not None and staff_role not in STAFF_ROLES:
        raise ValueError(f"unknown staff role {staff_role!r}")
    return User(
        email=email or f"{unique('user+')}@test.local",
        hashed_password=get_password_hash(password) if password else "x",
        is_superuser=superuser,
        staff_role=staff_role,
        is_active=active,
        is_verified=verified,
        totp_enabled=totp_enabled,
        **fields,
    )


async def make_user(session: AsyncSession, **fields: Any) -> User:
    """:func:`build_user`, added and flushed."""
    return await _saved(session, build_user(**fields))


async def make_admin(session: AsyncSession, **fields: Any) -> User:
    """A superuser."""
    return await make_user(session, superuser=True, **fields)


async def make_staff(session: AsyncSession, role: str, **fields: Any) -> User:
    """A team member of ``role`` (one of ``STAFF_ROLES``), two-factor
    authentication set up as the back office requires."""
    fields.setdefault("totp_enabled", True)
    return await make_user(session, staff_role=role, **fields)


def actor(user: User) -> User:
    """A detached copy of ``user``, for the route functions a test calls
    directly: a route that commits expires the session's instances, and
    reading an expired attribute outside the session fails."""
    return cast(
        User,
        SimpleNamespace(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            is_superuser=user.is_superuser,
            staff_role=user.staff_role,
            is_active=user.is_active,
            is_verified=user.is_verified,
            is_guest=user.is_guest,
            price_group_id=user.price_group_id,
            security_stamp=user.security_stamp,
            totp_enabled=user.totp_enabled,
        ),
    )


def bearer(user: User, *, minutes: int = 15) -> dict[str, str]:
    """The ``Authorization`` header of ``user``: a real access token (the
    one the sign-in issues), accepted while the user's security stamp is
    unchanged."""
    token = create_access_token(
        user.id, timedelta(minutes=minutes), stamp=user.security_stamp
    )
    return {"Authorization": f"Bearer {token}"}


# -- statuses ----------------------------------------------------------------


async def order_status(session: AsyncSession, name: str = "Pending") -> OrderStatus:
    """The order status ``name``, created when missing."""
    return await get_or_create_status(session, crud_order_status, name)


async def payment_status(
    session: AsyncSession, name: str = "Completed"
) -> PaymentStatus:
    """The payment status ``name`` (one of the catalogue's), created when
    missing."""
    return await get_or_create_status(session, crud_payment_status, name)


async def status_definition(
    session: AsyncSession, entity: str, code: str
) -> StatusDefinition:
    """The shipping status ``code`` of ``entity`` (``route_tracking`` or
    ``consolidation``), created from the catalogue when missing."""
    return await get_or_create_status(session, crud_status_definition, (entity, code))


# -- catalogue ---------------------------------------------------------------


def build_product(
    name: str | None = None, *, price: str = "1000", **fields: Any
) -> Product:
    """A product the storefront shows: a fixed price, in stock at its
    supplier, not supplier-managed (no enrichment needed)."""
    values: dict[str, Any] = {
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal(price),
        "is_supplier_managed": False,
        "supplier_name": "shop",
        "supplier_sku": unique("s-"),
        "supplier_quantity": Decimal("5"),
        "weight": 1.0,
        "customs_rate_pct": Decimal("0"),
    }
    values.update(fields)
    return Product(name=name or unique("Product "), **values)


async def make_product(
    session: AsyncSession,
    name: str | None = None,
    *,
    price: str = "1000",
    **fields: Any,
) -> Product:
    """:func:`build_product`, added and flushed."""
    return await _saved(session, build_product(name, price=price, **fields))


async def make_category(
    session: AsyncSession,
    name: str | None = None,
    *,
    parent: Category | None = None,
    **fields: Any,
) -> Category:
    """A category, under ``parent`` when given."""
    return await _saved(
        session,
        Category(
            name=name or unique("Category "),
            parent_id=parent.id if parent is not None else None,
            **fields,
        ),
    )


async def make_brand(
    session: AsyncSession, name: str | None = None, **fields: Any
) -> Brand:
    """A validated brand with a unique slug."""
    fields.setdefault("slug", unique("brand-"))
    return await _saved(session, Brand(name=name or unique("Brand "), **fields))


async def make_inventory(
    session: AsyncSession,
    product: Product,
    quantity: str = "5",
    *,
    place: Place | None = None,
) -> Inventory:
    """``quantity`` units of ``product`` in stock (at ``place``, or in the
    shop's stock without a place)."""
    return await _saved(
        session,
        Inventory(
            product_id=product.id,
            place_id=place.id if place is not None else None,
            quantity=Decimal(quantity),
        ),
    )


async def make_price_group(
    session: AsyncSession, code: str | None = None, **fields: Any
) -> PriceGroup:
    """A price group (no margin, no discount unless given)."""
    code = code or unique("group-")
    fields.setdefault("label", code)
    return await _saved(session, PriceGroup(code=code, **fields))


async def make_tax_rate(
    session: AsyncSession, rate: str = "16", *, code: str | None = None, **fields: Any
) -> TaxRate:
    """A tax rate of ``rate`` %, valid since 2020."""
    code = code or unique("TVA-", 6)
    fields.setdefault("label", code)
    fields.setdefault("valid_from", date(2020, 1, 1))
    return await _saved(session, TaxRate(code=code, rate_pct=Decimal(rate), **fields))


async def make_supplier(
    session: AsyncSession, code: str | None = None, **fields: Any
) -> Supplier:
    """A supplier (``manual`` kind unless given)."""
    code = code or unique("supplier_")
    fields.setdefault("name", code)
    return await _saved(session, Supplier(code=code, **fields))


# -- logistics ---------------------------------------------------------------


async def make_place(
    session: AsyncSession,
    name: str | None = None,
    *,
    type: str = "warehouse",
    **fields: Any,
) -> Place:
    """A place (a warehouse unless ``type`` says otherwise)."""
    return await _saved(
        session, Place(name=name or unique("Place "), type=type, **fields)
    )


async def make_route(
    session: AsyncSession,
    from_place: Place,
    to_place: Place,
    *,
    name: str | None = None,
    mode: str = "sea",
    **fields: Any,
) -> ShippingRoute:
    """A shipping route from ``from_place`` to ``to_place``."""
    return await _saved(
        session,
        ShippingRoute(
            from_place_id=from_place.id,
            to_place_id=to_place.id,
            name=name or f"{from_place.name} → {to_place.name}",
            mode=mode,
            **fields,
        ),
    )


async def make_departure(
    session: AsyncSession,
    name: str | None = None,
    *,
    cutoff_in_days: int = 7,
    **fields: Any,
) -> GroupedDeparture:
    """An open grouped departure whose orders close in ``cutoff_in_days``."""
    cutoff = datetime.now(UTC) + timedelta(days=cutoff_in_days)
    return await _saved(
        session,
        GroupedDeparture(
            name=name or unique("Departure "), order_cutoff_at=cutoff, **fields
        ),
    )


# -- orders and payments -----------------------------------------------------


async def make_address(session: AsyncSession, user: User, **fields: Any) -> Address:
    """A shipping address of ``user`` in Papeete."""
    values: dict[str, Any] = {
        "street": "BP 1",
        "city": "Papeete",
        "postal_code": "98714",
        "country": "PF",
        "type": "shipping",
    }
    values.update(fields)
    return await _saved(session, Address(user_id=user.id, **values))


async def make_order(
    session: AsyncSession,
    user: User,
    *,
    status: str = "Pending",
    lines: Sequence[tuple[Product, int]] = (),
    total: str | None = None,
    **fields: Any,
) -> Order:
    """An order of ``user`` in ``status``, with one line per (product,
    quantity) at the product's price. Its subtotal and total are the lines'
    sum unless ``total`` is given."""
    subtotal = sum(
        (product.base_price * quantity for product, quantity in lines), Decimal("0")
    )
    amount = Decimal(total) if total is not None else subtotal
    fields.setdefault("currency", CURRENCY)
    order = await _saved(
        session,
        Order(
            user_id=user.id,
            order_status_id=(await order_status(session, status)).id,
            order_number=unique("CMD-", 6).upper(),
            subtotal_amount=subtotal,
            total_amount=amount,
            **fields,
        ),
    )
    for product, quantity in lines:
        await make_order_line(session, order, product, quantity=quantity)
    return order


async def make_order_line(
    session: AsyncSession,
    order: Order,
    product: Product,
    *,
    quantity: int = 1,
    unit_price: Decimal | None = None,
    **fields: Any,
) -> OrderLine:
    """A line of ``order``, at the product's price unless given."""
    return await _saved(
        session,
        OrderLine(
            order_id=order.id,
            product_id=product.id,
            quantity=quantity,
            unit_price=product.base_price if unit_price is None else unit_price,
            **fields,
        ),
    )


async def make_payment(
    session: AsyncSession,
    order: Order,
    *,
    amount: Decimal | None = None,
    status: str = "Completed",
    **fields: Any,
) -> Payment:
    """A payment of ``order`` by its customer (the order's total unless
    ``amount`` is given) in ``status``."""
    fields.setdefault("currency", order.currency or CURRENCY)
    return await _saved(
        session,
        Payment(
            order_id=order.id,
            user_id=order.user_id,
            amount=order.total_amount if amount is None else amount,
            payment_status_id=(await payment_status(session, status)).id,
            **fields,
        ),
    )


async def make_cart(
    session: AsyncSession,
    user: User | None = None,
    *,
    items: Sequence[tuple[Product, int]] = (),
    **fields: Any,
) -> Cart:
    """The cart of ``user`` (a guest's, with a token, without one) holding
    one item per (product, quantity) at the product's price."""
    if user is None:
        fields.setdefault("guest_token", unique("guest-", 16))
    cart = await _saved(
        session, Cart(user_id=user.id if user is not None else None, **fields)
    )
    for product, quantity in items:
        await make_cart_item(session, cart, product, quantity)
    return cart


async def make_cart_item(
    session: AsyncSession, cart: Cart, product: Product, quantity: int = 1
) -> CartItem:
    """``quantity`` units of ``product`` in ``cart``, at the product's price."""
    return await _saved(
        session,
        CartItem(
            cart_id=cart.id,
            product_id=product.id,
            quantity=quantity,
            unit_price=product.base_price,
        ),
    )


# -- what a customer owns ----------------------------------------------------


async def make_conversation(
    session: AsyncSession, customer: User, **fields: Any
) -> Conversation:
    """An open conversation of ``customer`` with the customer service."""
    values: dict[str, Any] = {
        "number": unique("C-", 10).upper(),
        "channel": "customer_service",
        "topic": "delivery",
        "subject": "Where is my parcel?",
    }
    values.update(fields)
    return await _saved(session, Conversation(customer_id=customer.id, **values))


async def make_return(
    session: AsyncSession, order: Order, **fields: Any
) -> ReturnRequest:
    """A return request of ``order``'s customer (a withdrawal), just made."""
    values: dict[str, Any] = {
        "number": unique("RET-", 10).upper(),
        "reason": "withdrawal",
        "requested_at": datetime.now(UTC),
    }
    values.update(fields)
    return await _saved(
        session, ReturnRequest(order_id=order.id, user_id=order.user_id, **values)
    )


async def make_quote(session: AsyncSession, user: User, **fields: Any) -> QuoteRequest:
    """A quote request of ``user``, numbered."""
    fields.setdefault("quote_number", unique("DEV-", 8).upper())
    return await _saved(
        session, QuoteRequest(user_id=user.id, email=user.email, **fields)
    )


async def make_stock_alert(
    session: AsyncSession, user: User, product: Product, **fields: Any
) -> StockAlert:
    """``user``'s alert on ``product`` coming back in stock."""
    return await _saved(
        session,
        StockAlert(product_id=product.id, user_id=user.id, email=user.email, **fields),
    )


async def make_wishlist(
    session: AsyncSession, user: User, name: str = "My list", **fields: Any
) -> Wishlist:
    """A wishlist of ``user``."""
    return await _saved(session, Wishlist(user_id=user.id, name=name, **fields))


async def make_review(
    session: AsyncSession, user: User, product: Product, rating: int = 5, **fields: Any
) -> Review:
    """``user``'s review of ``product`` (pending moderation unless given)."""
    return await _saved(
        session,
        Review(user_id=user.id, product_id=product.id, rating=rating, **fields),
    )


# -- switches ----------------------------------------------------------------


async def enable_modules(session: AsyncSession, *keys: str) -> None:
    """Switch the modules ``keys`` on (stored like Admin → Modules does)."""
    for key in keys:
        await set_module(session, key, True)


# -- scenarios ---------------------------------------------------------------


async def seed_shipping_scenario(
    session: AsyncSession, *, n_trackings: int = 2, status: str = "Paid"
) -> SimpleNamespace:
    """A superuser's order (paid unless ``status``) on a route, and a consolidation holding
    ``n_trackings`` pending legs of it. Returns the live admin and the ids."""
    admin = await make_admin(session)
    route = await make_route(
        session,
        await make_place(session, "Métropole"),
        await make_place(session, "Tahiti"),
        name="FR → PF",
    )
    order = await make_order(session, admin, status=status, currency=None)
    address = await make_address(session, admin)
    pending_leg = await status_definition(session, "route_tracking", "pending")
    pending_lot = await status_definition(session, "consolidation", "pending")
    consolidation = await _saved(
        session,
        ShippingRouteTrackingConsolidation(
            route_id=route.id,
            name="Lot 1",
            consolidation_code=unique("CONS-").upper(),
            status_id=pending_lot.id,
            total_orders=n_trackings,
        ),
    )
    now = datetime.now(UTC)
    trackings = [
        ShippingRouteTracking(
            order_id=order.id,
            route_id=route.id,
            status_id=pending_leg.id,
            address_id=address.id,
            consolidation_id=consolidation.id,
            sequence_order=i + 1,
            selected_at=now,
        )
        for i in range(n_trackings)
    ]
    session.add_all(trackings)
    await session.flush()
    return SimpleNamespace(
        admin=admin,
        route_id=route.id,
        order_id=order.id,
        address_id=address.id,
        consolidation_id=consolidation.id,
        tracking_ids=[tracking.id for tracking in trackings],
    )
