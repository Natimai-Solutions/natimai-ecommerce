"""A customer never reaches another customer's rows, over HTTP on a real
database: on every route reading or changing something its caller owns
(an order, an address, a conversation…), a signed-in intruder asking for the
owner's row gets the 404 a made-up id gets — the same status and code, so
the answer does not even tell the row exists.

The requests go through the whole application (real tokens, the guards,
the module switches, the audit middleware), on the test database: the
application's engine is swapped for the test one, which every session the
request opens (``get_db``, the audit journal, the runtime settings) takes.
The background tasks bind the engine when imported, but no request here
runs one: every request is refused.

As a control, the owner's own reads of the same rows are no 404: the seeded
rows are theirs, so the intruder's 404 comes from the ownership check.

A new route taking an owned id fails :func:`test_every_owner_route_is_listed`
until it is listed in :data:`OWNED`.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx2
import pytest
import pytest_asyncio
from fastapi.routing import RouteContext
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.invoice.models.credit_note import CreditNote
from app.features.invoice.models.invoice import Invoice
from app.features.messaging.models import ConversationAttachment, ConversationMessage
from app.features.payment.models.refund import Refund
from app.features.returns.models import ReturnRequestPhoto
from app.main import app
from app.tests import factories
from app.tests.utils.routes import (
    api_routes,
    example_path,
    guard_names,
    methods,
    route_path,
    sample_body,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("no_rate_limit")]

#: The routes a customer calls on what they own (the scoped generated read
#: of the orders included).
OWNED = frozenset(
    {
        ("POST", "/api/v1/payments/{payment_id}/upload-document"),
        ("POST", "/api/v1/payments/{payment_id}/document-uploaded"),
        ("GET", "/api/v1/payments/me/{payment_id}"),
        ("POST", "/api/v1/payments/me/{payment_id}/confirm"),
        ("POST", "/api/v1/cart/reorder/{order_id}"),
        ("PATCH", "/api/v1/cart/items/{item_id}"),
        ("DELETE", "/api/v1/cart/items/{item_id}"),
        ("GET", "/api/v1/cart/quote-requests/me/{quote_id}/pdf"),
        ("POST", "/api/v1/cart/quote-requests/me/{quote_id}/accept"),
        ("GET", "/api/v1/me/conversations/{conversation_id}"),
        ("POST", "/api/v1/me/conversations/{conversation_id}/messages"),
        ("POST", "/api/v1/me/conversations/{conversation_id}/attachments"),
        (
            "GET",
            "/api/v1/me/conversations/{conversation_id}/attachments/{attachment_id}",
        ),
        ("POST", "/api/v1/me/conversations/{conversation_id}/read"),
        ("POST", "/api/v1/me/conversations/{conversation_id}/resolve"),
        ("POST", "/api/v1/me/conversations/{conversation_id}/keep"),
        ("GET", "/api/v1/me/conversations/{conversation_id}/export"),
        ("GET", "/api/v1/group/users/{user_id}/groups"),
        ("GET", "/api/v1/order/{id}"),
        ("GET", "/api/v1/order/user/{user_id}"),
        ("GET", "/api/v1/orders/me/{order_id}"),
        ("POST", "/api/v1/orders/me/{order_id}/cancel"),
        ("GET", "/api/v1/orders/me/{order_id}/lines"),
        ("GET", "/api/v1/orders/me/{order_id}/tracking"),
        ("GET", "/api/v1/orders/me/{order_id}/returns/eligibility"),
        ("POST", "/api/v1/orders/me/{order_id}/returns"),
        ("GET", "/api/v1/returns/me/{return_id}"),
        ("POST", "/api/v1/returns/me/{return_id}/photos"),
        ("GET", "/api/v1/returns/me/{return_id}/photos/{photo_id}"),
        ("GET", "/api/v1/invoices/me/by-order/{order_id}"),
        ("GET", "/api/v1/invoices/me/{invoice_id}/pdf"),
        ("GET", "/api/v1/invoices/me/credit-notes/by-order/{order_id}"),
        ("GET", "/api/v1/invoices/me/credit-notes/{credit_note_id}/pdf"),
        ("GET", "/api/v1/order-line/order/{order_id}"),
        ("GET", "/api/v1/order-line/order/{order_id}/total"),
        ("GET", "/api/v1/address/users/me/addresses/{address_id}"),
        ("PATCH", "/api/v1/address/users/me/addresses/{address_id}"),
        ("DELETE", "/api/v1/address/users/me/addresses/{address_id}"),
        ("GET", "/api/v1/address/users/{user_id}/addresses"),
        ("GET", "/api/v1/address/users/{user_id}/addresses/{address_id}"),
        ("POST", "/api/v1/address/users/{user_id}/addresses"),
        ("PATCH", "/api/v1/address/users/{user_id}/addresses/{address_id}"),
        ("DELETE", "/api/v1/address/users/{user_id}/addresses/{address_id}"),
        ("GET", "/api/v1/address/users/{user_id}/addresses/by-type/{address_type}"),
        ("GET", "/api/v1/review/users/{user_id}/reviews"),
        ("GET", "/api/v1/review/users/{user_id}/reviews/{review_id}"),
        ("POST", "/api/v1/review/users/{user_id}/reviews"),
        ("PATCH", "/api/v1/review/users/{user_id}/reviews/{review_id}"),
        ("DELETE", "/api/v1/review/users/{user_id}/reviews/{review_id}"),
        ("GET", "/api/v1/review/products/{product_id}/reviews/user/{user_id}"),
        ("GET", "/api/v1/wishlist/users/{user_id}/wishlists"),
        ("POST", "/api/v1/wishlist/users/{user_id}/wishlists"),
        ("GET", "/api/v1/wishlist/users/{user_id}/wishlists/{wishlist_id}"),
        ("DELETE", "/api/v1/stock-alerts/{alert_id}"),
    }
)

#: Path parameters that name no customer's row: a catalogue id, a key.
NOT_OWNED = frozenset(
    {"product_id", "category_id", "slug", "provider", "token", "provider_code"}
)

#: A tiny PNG, for the routes taking an upload.
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01"
    b"\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _owned_ids(route: RouteContext) -> list[str]:
    return [
        name
        for name in re.findall(r"\{(\w+)", route_path(route))
        if name not in NOT_OWNED
    ]


def test_every_owner_route_is_listed() -> None:
    """The routes of a signed-in customer taking an id: each one is in
    :data:`OWNED` (and every entry still exists)."""
    found = {
        (methods(route)[0], route.path)
        for route in api_routes()
        if guard_names(route) & {"get_current_user", "get_current_user_enrolling"}
        and not {name for name in guard_names(route) if name.startswith("get_current_")}
        - {
            "get_current_user",
            "get_current_user_enrolling",
            "get_current_verified_user",
        }
        and _owned_ids(route)
    }
    # The generated read of the orders: open to customers, scoped to theirs.
    found.add(("GET", "/api/v1/order/{id}"))
    assert found == OWNED


@pytest_asyncio.fixture
async def api(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[httpx2.AsyncClient, None]:
    """The application over HTTP, on the test database (a crash answers 500,
    as in production)."""
    monkeypatch.setattr("app.core.db.engine", db_session.bind)
    transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        yield client


async def _attachment(
    session: AsyncSession, conversation_id: uuid.UUID, author_id: uuid.UUID
) -> ConversationAttachment:
    now = datetime.now(UTC)
    message = ConversationMessage(
        conversation_id=conversation_id,
        author_id=author_id,
        side="customer",
        body="The label",
        created_at=now,
    )
    session.add(message)
    await session.flush()
    attachment = ConversationAttachment(
        conversation_id=conversation_id,
        message_id=message.id,
        filename="label.png",
        mime="image/png",
        size=len(PNG),
        sha256="0" * 64,
        object_key=f"messaging/{uuid.uuid4().hex}.png",
        created_at=now,
    )
    session.add(attachment)
    await session.flush()
    return attachment


async def _invoice_and_credit_note(
    session: AsyncSession,
    order_id: uuid.UUID,
    user_id: uuid.UUID,
    payment_id: uuid.UUID,
) -> tuple[Invoice, CreditNote]:
    """Bare rows (numbers, totals, empty snapshot): enough to be owned, never
    rendered here."""
    now = datetime.now(UTC)
    totals: dict[str, Any] = {
        "fiscal_year": now.year,
        "sequence_number": 1,
        "order_id": order_id,
        "user_id": user_id,
        "issued_at": now,
        "currency": factories.CURRENCY,
        "total_excl_tax": Decimal("1000"),
        "total_tax": Decimal("0"),
        "total_incl_tax": Decimal("1000"),
        "snapshot": {},
    }
    invoice = Invoice(invoice_number=factories.unique("F-").upper(), **totals)
    refund = Refund(payment_id=payment_id, order_id=order_id, amount=Decimal("1000"))
    session.add_all([invoice, refund])
    await session.flush()
    note = CreditNote(
        credit_note_number=factories.unique("A-").upper(),
        invoice_id=invoice.id,
        refund_id=refund.id,
        **totals,
    )
    session.add(note)
    await session.flush()
    return invoice, note


async def _seed_owner(
    session: AsyncSession,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """The owner's rows, by path parameter; the owner's and the intruder's
    headers."""
    owner = await factories.make_user(session)
    intruder = await factories.make_user(session)
    product = await factories.make_product(session)
    order = await factories.make_order(
        session, owner, status="Delivered", lines=[(product, 1)]
    )
    payment = await factories.make_payment(session, order)
    conversation = await factories.make_conversation(session, owner)
    attachment = await _attachment(session, conversation.id, owner.id)
    return_request = await factories.make_return(session, order)
    photo = ReturnRequestPhoto(
        return_request_id=return_request.id,
        filename="parcel.png",
        mime="image/png",
        size=len(PNG),
        sha256="0" * 64,
        object_key=f"returns/{uuid.uuid4().hex}.png",
        created_at=datetime.now(UTC),
    )
    session.add(photo)
    invoice, credit_note = await _invoice_and_credit_note(
        session, order.id, owner.id, payment.id
    )
    cart = await factories.make_cart(session, owner)
    rows = {
        "id": order.id,
        "order_id": order.id,
        "payment_id": payment.id,
        "item_id": (await factories.make_cart_item(session, cart, product)).id,
        "quote_id": (await factories.make_quote(session, owner)).id,
        "conversation_id": conversation.id,
        "attachment_id": attachment.id,
        "return_id": return_request.id,
        "photo_id": photo.id,
        "invoice_id": invoice.id,
        "credit_note_id": credit_note.id,
        "address_id": (await factories.make_address(session, owner)).id,
        "review_id": (await factories.make_review(session, owner, product)).id,
        "wishlist_id": (await factories.make_wishlist(session, owner)).id,
        "alert_id": (await factories.make_stock_alert(session, owner, product)).id,
        "user_id": owner.id,
        "product_id": product.id,
    }
    await factories.enable_modules(session, "messaging", "returns", "quotes")
    headers = factories.bearer(owner), factories.bearer(intruder)
    await session.commit()
    values = {name: str(value) for name, value in rows.items()}
    values["address_type"] = "shipping"
    return values, *headers


async def _ask(
    client: httpx2.AsyncClient,
    route: RouteContext,
    values: dict[str, str],
    headers: dict[str, str],
) -> tuple[int, str | None]:
    method = methods(route)[0]
    request: dict[str, Any] = {"headers": headers}
    if any(param.name == "file" for param in route.dependant.body_params):
        request["files"] = {"file": ("photo.png", PNG, "image/png")}
        request["data"] = {"body": "Here it is"}
    elif route.dependant.body_params:
        request["json"] = sample_body(route)
    response = await client.request(
        method, example_path(route_path(route), **values), **request
    )
    json_body = response.headers.get("content-type") == "application/json"
    body = response.json() if json_body else None
    error = body.get("error") if isinstance(body, dict) else None
    return response.status_code, error.get("code") if isinstance(error, dict) else None


async def test_an_intruder_gets_the_404_of_a_made_up_id(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    owner_rows, owner, intruder = await _seed_owner(db_session)
    made_up = {name: str(uuid.uuid4()) for name in owner_rows}
    made_up["address_type"] = "shipping"
    made_up["product_id"] = owner_rows["product_id"]

    deviations = []
    routes = [
        route for route in api_routes() if (methods(route)[0], route.path) in OWNED
    ]
    assert len(routes) == len(OWNED)
    for route in routes:
        theirs = await _ask(api, route, owner_rows, intruder)
        unknown = await _ask(api, route, made_up, intruder)
        if theirs[0] != 404 or theirs != unknown:
            deviations.append(
                f"{methods(route)[0]} {route.path}: {theirs} (made-up id: {unknown})"
            )
    assert not deviations, "\n".join(sorted(deviations))

    # The control, on the reads (the files of the attachments, the photos and
    # the PDFs are not in the test storage: their 500 comes after the check).
    hidden = [
        route.path
        for route in routes
        if methods(route)[0] == "GET"
        and (await _ask(api, route, owner_rows, owner))[0] == 404
    ]
    assert not hidden
