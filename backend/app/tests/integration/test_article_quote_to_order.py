"""Integration (real DB): a quote request made from an article of the blog
« Conseils » goes all the way to an order (chantier blog, lot 2).

The reader asks from the article, with the products it cites; the request
names the article (the shop's e-mail, the conversation), only a published
article can be named, the back office lists it under « Article » with a link
to ``/conseils/<slug>``, the admin « Conseils » list counts it, and the
customer orders the issued quote at the quoted price."""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.requests import Request as StarletteRequest

from app.api.pagination import Pagination
from app.api.routes import admin_messaging as staff_routes
from app.api.routes import blog as blog_routes
from app.api.routes import cart as cart_routes
from app.api.routes import messaging as customer_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import (
    get_quote_request,
    issue_quote_request,
    list_quote_requests,
)
from app.api.routes.cart import checkout_my_cart
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.features.blog.models import BlogPost, BlogPostStatus
from app.features.cart.models.cart import CheckoutRequest
from app.features.cart.models.quote_request import QuoteContext, QuoteRequest
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.inventory.models.inventory import Inventory
from app.features.messaging.links import conversation_about
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.product.models.product import PricingMode, Product
from app.features.system.modules import invalidate_cache, set_module
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def mailed(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")
    sent: list[dict[str, Any]] = []

    async def _deliver(**kwargs: Any) -> bool:
        sent.append(kwargs)
        return True

    async def _nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(quote_direct, "send_quote_support_email", _deliver)
    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", _nothing
    )
    invalidate_cache()
    return sent


def _request() -> Request:
    return cast(
        Request, SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.8"))
    )


def _http_request() -> StarletteRequest:
    return StarletteRequest(
        {
            "type": "http",
            "scheme": "http",
            "server": ("testserver", 80),
            "path": "/",
            "headers": [],
            "query_string": b"",
        }
    )


async def _seed(session: AsyncSession) -> SimpleNamespace:
    tag = uuid.uuid4().hex[:6]
    nas = Product(
        name=f"NAS {tag}",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("98000"),
        is_supplier_managed=False,
        supplier_name="shop",
        supplier_sku=f"s-{tag}",
    )
    buyer = User(
        email=f"buyer+{tag}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    admin = User(
        email=f"admin+{tag}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    past = utcnow() - datetime.timedelta(days=1)
    published = BlogPost(
        slug=f"quel-nas-{tag}",
        kind="guide",
        title=f"Quel NAS pour 10 postes {tag}",
        status=BlogPostStatus.PUBLISHED.value,
        published_at=past,
    )
    draft = BlogPost(slug=f"brouillon-{tag}", kind="guide", title="Brouillon")
    scheduled = BlogPost(
        slug=f"demain-{tag}",
        kind="actualite",
        title="Demain",
        status=BlogPostStatus.PUBLISHED.value,
        published_at=utcnow() + datetime.timedelta(days=1),
    )
    session.add_all([nas, buyer, admin, published, draft, scheduled])
    await session.flush()
    session.add(
        Inventory(
            product_id=nas.id, quantity=Decimal("10.00"), compute_from_movements=False
        )
    )
    await set_module(session, "blog", True)
    seed = SimpleNamespace(
        tag=tag,
        nas=nas.id,
        buyer=buyer.id,
        admin_id=admin.id,
        admin=cast(
            User, SimpleNamespace(id=admin.id, email=admin.email, full_name="Admin")
        ),
        post=published.id,
        slug=published.slug,
        title=published.title,
        draft=draft.id,
        scheduled=scheduled.id,
    )
    await session.commit()
    invalidate_cache()
    return seed


async def _buyer(session: AsyncSession, seed: SimpleNamespace) -> User:
    user = await session.get(User, seed.buyer)
    assert user is not None
    return user


async def _stand_in(session: AsyncSession, seed: SimpleNamespace) -> User:
    """A detached copy: the routes commit, which expires an ORM user."""
    buyer = await _buyer(session, seed)
    return cast(
        User,
        SimpleNamespace(
            id=buyer.id,
            email=buyer.email,
            full_name=None,
            phone=None,
            price_group_id=buyer.price_group_id,
            is_superuser=False,
        ),
    )


async def test_from_an_article_request_to_an_order(
    db_session: AsyncSession, mailed: list[dict[str, Any]]
) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.ARTICLE,
            context_id=seed.post,
            items=[DirectQuoteItem(product_id=seed.nas, quantity=2)],
        ),
        _request(),
        db_session,
        await _stand_in(db_session, seed),
    )
    quote_id = response.quote_request_id
    row = (
        await db_session.exec(
            select(QuoteRequest.context_type, QuoteRequest.context_id).where(
                col(QuoteRequest.id) == quote_id
            )
        )
    ).one()
    assert tuple(row) == ("article", seed.post)
    # The shop's e-mail names the article.
    assert len(mailed) == 1 and f"article {seed.title}" in mailed[0]["text"]

    # The conversation names the article, not a cart nor a « page ».
    conversation = await conversation_about(db_session, "quote_request", quote_id)
    assert conversation is not None
    assert seed.title in conversation.subject
    seen = await customer_routes.get_my_conversation(
        conversation.id, db_session, await _buyer(db_session, seed)
    )
    first = seen.messages[0].body
    assert seed.title in first and ("article" in first.lower())
    assert "panier" not in first and "cart" not in first
    # The team's messaging names it too, next to the request.
    admin_user = await db_session.get(User, seed.admin_id)
    assert admin_user is not None
    staff_view = await staff_routes.get_conversation(
        conversation.id, db_session, admin_user
    )
    assert staff_view.context_type == "quote_request"
    assert staff_view.context_label is not None
    assert staff_view.context_label.endswith(f" — {seed.title}")

    # The back office: « Article » filter, name and storefront link.
    listed = await list_quote_requests(
        db_session, seed.admin, Pagination(0, 100), context_type=QuoteContext.ARTICLE
    )
    assert [(q.quote_request_id, q.context_name) for q in listed] == [
        (quote_id, seed.title)
    ]
    detail = await get_quote_request(quote_id, db_session, seed.admin)
    assert detail.context_url == (
        f"{settings.FRONTEND_HOST.rstrip('/')}/conseils/{seed.slug}"
    )
    assert [ln.product_id for ln in detail.proposed_lines] == [seed.nas]

    # The admin « Conseils » list counts the requests per article.
    admin = await db_session.get(User, seed.admin_id)
    assert admin is not None
    page = await blog_routes.admin_list_posts(
        _http_request(),
        db_session,
        admin,
        search=seed.tag,
        page=Pagination(skip=0, limit=100),
    )
    counts = {p.id: p.quote_requests for p in page.data}
    assert counts[seed.post] == 1 and counts[seed.draft] == 0
    post = await blog_routes.admin_get_post(
        seed.post, _http_request(), db_session, admin
    )
    assert post.quote_requests == 1

    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.nas,
                    product_name=f"NAS {seed.tag}",
                    quantity=2,
                    unit_price=Decimal("90000"),
                )
            ],
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    await cart_routes.accept_my_quote(
        quote_id, db_session, await _stand_in(db_session, seed)
    )
    checkout = await checkout_my_cart(
        db_session,
        await _buyer(db_session, seed),
        CheckoutRequest(
            shipping_address="1 rue du Test, Papeete",
            cgv_accepted=True,
            quote_request_id=quote_id,
        ),
    )
    order = await db_session.get(Order, checkout.order_id)
    assert order is not None
    lines = (
        await db_session.exec(
            select(OrderLine).where(col(OrderLine.order_id) == order.id)
        )
    ).all()
    assert [(ln.product_id, ln.quantity, ln.unit_price) for ln in lines] == [
        (seed.nas, 2, Decimal("90000.00"))
    ]
    converted = (
        await db_session.exec(
            select(QuoteRequest.order_id).where(col(QuoteRequest.id) == quote_id)
        )
    ).one()
    assert converted == order.id


@pytest.mark.parametrize(
    "which", ["draft", "scheduled", "unknown", "blog_off", "quote_block_off"]
)
async def test_only_a_published_article_can_be_named(
    db_session: AsyncSession, mailed: list[dict[str, Any]], which: str
) -> None:
    seed = await _seed(db_session)
    if which == "blog_off":
        await set_module(db_session, "blog", False)
        await db_session.commit()
        invalidate_cache()
    if which == "quote_block_off":
        # The editor unticked the article's quote block: the storefront hides
        # it, and the server refuses a request sent all the same.
        post = await db_session.get(BlogPost, seed.post)
        assert post is not None
        post.quote_cta = False
        db_session.add(post)
        await db_session.commit()
    context_id = {
        "quote_block_off": seed.post,
        "draft": seed.draft,
        "scheduled": seed.scheduled,
        "unknown": uuid.uuid4(),
        "blog_off": seed.post,
    }[which]
    with pytest.raises(AppError) as missing:
        await create_direct_quote_request(
            DirectQuoteRequestSubmit(
                context_type=QuoteContext.ARTICLE,
                context_id=context_id,
                notes="Bonjour",
            ),
            _request(),
            db_session,
            await _stand_in(db_session, seed),
        )
    assert missing.value.code == "cart.quote.context_not_found"
    assert mailed == []


async def test_the_conversation_names_the_article_as_the_customer_read_it(
    db_session: AsyncSession,
    mailed: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An English reader saw the English title: their conversation names it;
    the shop's e-mail keeps the default-language title."""
    from app.features.messaging import links

    seed = await _seed(db_session)
    post = await db_session.get(BlogPost, seed.post)
    assert post is not None
    post.translations = {
        "en": {
            "title": "Which NAS for 10 desks",
            "excerpt": "How to choose.",
            "body_html": "<p>Text</p>",
        }
    }
    db_session.add(post)
    await db_session.commit()

    async def _english(*_args: Any, **_kwargs: Any) -> str:
        return "en"

    monkeypatch.setattr(links, "_customer_lang", _english)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.ARTICLE,
            context_id=seed.post,
            items=[DirectQuoteItem(product_id=seed.nas, quantity=1)],
        ),
        _request(),
        db_session,
        await _stand_in(db_session, seed),
    )
    conversation = await conversation_about(
        db_session, "quote_request", response.quote_request_id
    )
    assert conversation is not None
    assert conversation.subject == "Quote request — article « Which NAS for 10 desks »"
    assert seed.title not in conversation.subject
    assert len(mailed) == 1 and seed.title in mailed[0]["text"]
