"""Integration tests (real DB, over HTTP): the customer's lists — orders,
invoices and credit notes, addresses, wishlists, reviews — answer one page in
a stable order (the id settling equal dates); the envelopes ``{data, count}``
say how many rows there are in all, not how many the page holds. Someone
else's rows, and archived orders, are never listed."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx2
import pytest
import pytest_asyncio
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.invoice.models.credit_note import CreditNote
from app.features.invoice.models.invoice import Invoice
from app.features.payment.models.refund import Refund
from app.features.user.models.user import User
from app.main import app
from app.tests import factories

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("no_rate_limit")]

START = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def api(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[httpx2.AsyncClient, None]:
    """The application over HTTP, on the test database."""
    monkeypatch.setattr("app.core.db.engine", db_session.bind)
    transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        yield client


async def _orders(session: AsyncSession, user: User, days: list[int]) -> list[str]:
    """Orders of ``user``, one placed ``START + day`` for each day; their ids."""
    return [
        str(
            (
                await factories.make_order(
                    session, user, created_at=START + timedelta(days=day)
                )
            ).id
        )
        for day in days
    ]


async def _list(
    api: httpx2.AsyncClient, path: str, headers: dict[str, str], **params: int
) -> Any:
    response = await api.get(f"/api/v1{path}", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def test_my_orders_answer_a_page_and_how_many_in_all(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    customer = await factories.make_user(db_session)
    neighbour = await factories.make_user(db_session)
    # Days 1 to 4, two on day 3: the id orders those two, on every page.
    ids = await _orders(db_session, customer, [1, 2, 3, 3, 4])
    await factories.make_order(
        db_session, customer, created_at=START + timedelta(days=5), is_active=False
    )
    await _orders(db_session, neighbour, [6])
    headers = factories.bearer(customer)
    await db_session.commit()

    first = await _list(api, "/orders/me", headers, limit=2)
    second = await _list(api, "/orders/me", headers, skip=2, limit=2)
    third = await _list(api, "/orders/me", headers, skip=4, limit=2)

    assert set(first) == {"data", "count"}
    # Every active order of the customer, not the length of the page.
    assert first["count"] == second["count"] == third["count"] == 5
    same_day = sorted(ids[2:4])
    listed = [o["id"] for page in (first, second, third) for o in page["data"]]
    assert listed == [ids[4], *same_day, ids[1], ids[0]]
    assert first["data"][0]["order_status_name"] == "Pending"


async def test_no_order_yet_is_an_empty_page(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    customer = await factories.make_user(db_session)
    headers = factories.bearer(customer)
    await db_session.commit()

    assert await _list(api, "/orders/me", headers) == {"data": [], "count": 0}


async def test_my_orders_refuse_a_page_too_large(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    customer = await factories.make_user(db_session)
    headers = factories.bearer(customer)
    await db_session.commit()

    response = await api.get(
        "/api/v1/orders/me", params={"limit": 201}, headers=headers
    )

    assert response.status_code == 422


async def _invoiced(
    session: AsyncSession, user: User, day: int
) -> tuple[uuid.UUID, uuid.UUID]:
    """An order of ``user`` invoiced and refunded on ``START + day``: the ids
    of its invoice and credit note (bare rows, never rendered here)."""
    order = await factories.make_order(session, user, total="1000")
    payment = await factories.make_payment(session, order)
    issued = START + timedelta(days=day)
    totals: dict[str, Any] = {
        "fiscal_year": issued.year,
        "sequence_number": day,
        "order_id": order.id,
        "user_id": user.id,
        "issued_at": issued,
        "currency": factories.CURRENCY,
        "total_excl_tax": Decimal("1000"),
        "total_tax": Decimal("0"),
        "total_incl_tax": Decimal("1000"),
        "snapshot": {},
    }
    invoice = Invoice(invoice_number=factories.unique("F-").upper(), **totals)
    refund = Refund(payment_id=payment.id, order_id=order.id, amount=Decimal("1000"))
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
    return invoice.id, note.id


async def test_my_invoices_and_credit_notes_page_newest_first(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    customer = await factories.make_user(db_session)
    neighbour = await factories.make_user(db_session)
    documents = [await _invoiced(db_session, customer, day) for day in (1, 2, 3)]
    await _invoiced(db_session, neighbour, 4)
    headers = factories.bearer(customer)
    await db_session.commit()
    invoices = [str(invoice_id) for invoice_id, _note in documents]
    notes = [str(note_id) for _invoice, note_id in documents]

    first = await _list(api, "/invoices/me", headers, limit=2)
    rest = await _list(api, "/invoices/me", headers, skip=2, limit=2)

    assert first["count"] == rest["count"] == 3
    assert [i["id"] for i in first["data"] + rest["data"]] == invoices[::-1]

    # The credit notes are a bare list: the page only.
    first_notes = await _list(api, "/invoices/me/credit-notes", headers, limit=2)
    other_notes = await _list(
        api, "/invoices/me/credit-notes", headers, skip=2, limit=2
    )
    assert [n["id"] for n in first_notes] == [notes[2], notes[1]]
    assert [n["id"] for n in other_notes] == [notes[0]]


async def test_my_addresses_page_oldest_first(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    customer = await factories.make_user(db_session)
    neighbour = await factories.make_user(db_session)
    ids = [
        str(
            (
                await factories.make_address(
                    db_session, customer, created_at=START + timedelta(days=day)
                )
            ).id
        )
        for day in (3, 1, 2)
    ]
    await factories.make_address(db_session, neighbour)
    headers = factories.bearer(customer)
    await db_session.commit()

    # An address the customer adds is dated: it comes last.
    created = await api.post(
        "/api/v1/address/users/me/addresses",
        json={
            "street": "BP 2",
            "city": "Papeete",
            "postal_code": "98714",
            "country": "PF",
            "type": "shipping",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["created_at"] is not None

    first = await _list(api, "/address/users/me/addresses", headers, limit=2)
    rest = await _list(api, "/address/users/me/addresses", headers, skip=2, limit=2)

    assert first["count"] == rest["count"] == 4
    assert [a["id"] for a in first["data"] + rest["data"]] == [
        ids[1],
        ids[2],
        ids[0],
        created.json()["id"],
    ]


async def test_the_public_wishlists_count_every_public_list(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    """The count was the length of the page."""
    owner = await factories.make_user(db_session)
    other = await factories.make_user(db_session)
    public = [
        str(
            (
                await factories.make_wishlist(
                    db_session,
                    user,
                    is_public=True,
                    created_at=START + timedelta(days=day),
                )
            ).id
        )
        for user, day in ((owner, 1), (other, 2), (owner, 3))
    ]
    await factories.make_wishlist(db_session, owner, name="Private", created_at=START)
    owner_id, headers = owner.id, factories.bearer(owner)
    await db_session.commit()

    page = await _list(api, "/wishlist/public", headers, limit=2)
    mine = await _list(api, f"/wishlist/users/{owner_id}/wishlists", headers, limit=1)

    assert page["count"] == 3
    assert [w["id"] for w in page["data"]] == [public[2], public[1]]
    assert mine["count"] == 3 and [w["id"] for w in mine["data"]] == [public[2]]


async def test_my_wishlist_stays_the_first_list_made(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    """A list the customer adds is dated, hence newer than the default one:
    ``/wishlist/me`` keeps answering the first list, an undated one included."""
    customer = await factories.make_user(db_session)
    veteran = await factories.make_user(db_session)
    undated = await factories.make_wishlist(db_session, veteran, name="Favorites")
    customer_id, veteran_id, undated_id = customer.id, veteran.id, str(undated.id)
    headers = factories.bearer(customer)
    veteran_headers = factories.bearer(veteran)
    await db_session.commit()

    default = await _list(api, "/wishlist/me", headers)
    for user_id, user_headers in (
        (customer_id, headers),
        (veteran_id, veteran_headers),
    ):
        created = await api.post(
            f"/api/v1/wishlist/users/{user_id}/wishlists",
            json={"name": "Gifts"},
            headers=user_headers,
        )
        assert created.status_code == 201, created.text

    assert (await _list(api, "/wishlist/me", headers))["id"] == default["id"]
    assert (await _list(api, "/wishlist/me", veteran_headers))["id"] == undated_id
    lists = await _list(api, f"/wishlist/users/{customer_id}/wishlists", headers)
    assert lists["count"] == 2
    assert lists["data"][1]["id"] == default["id"]


async def test_the_review_lists_count_all_their_reviews(
    db_session: AsyncSession, api: httpx2.AsyncClient
) -> None:
    author = await factories.make_user(db_session)
    products = [await factories.make_product(db_session) for _ in range(3)]
    reviews = [
        str(
            (
                await factories.make_review(
                    db_session,
                    author,
                    product,
                    status="approved",
                    created_at=START + timedelta(days=day),
                )
            ).id
        )
        for day, product in enumerate(products)
    ]
    # Two more approved reviews of the first product, by other customers.
    for _ in range(2):
        reader = await factories.make_user(db_session)
        await factories.make_review(db_session, reader, products[0], status="approved")
    author_id, product_id = author.id, products[0].id
    headers = factories.bearer(author)
    await db_session.commit()

    mine = await _list(api, f"/review/users/{author_id}/reviews", headers, limit=2)
    of_product = await _list(
        api, f"/review/products/{product_id}/reviews", headers, limit=1
    )

    assert mine["count"] == 3
    assert [r["id"] for r in mine["data"]] == [reviews[2], reviews[1]]
    assert of_product["count"] == 3 and len(of_product["data"]) == 1
