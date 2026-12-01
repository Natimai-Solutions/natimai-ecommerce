"""Une demande de devis invitée survit à l'envoi d'email (A11).

C'était le vrai trou : les demandes des visiteurs non connectés n'étaient pas
persistées du tout. Elles n'existaient que sous forme d'email vers le support,
et un échec d'envoi les perdait définitivement — alors que l'endpoint répondait
201. Le modèle de lancement étant « vitrine + devis », c'est le flux principal.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import Request
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.core.config import settings
from app.features.cart.models.quote_request import (
    GuestQuoteRequestItem,
    GuestQuoteRequestSubmit,
    QuoteRequest,
    QuoteRequestStatus,
)
from app.features.product.models.product import PricingMode, Product


def _request() -> Request:
    """Un stub de requête : la route n'en lit que l'IP et l'en-tête captcha."""
    return cast(
        Request, SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.1"))
    )


def _payload(product_id: uuid.UUID | None = None) -> GuestQuoteRequestSubmit:
    return GuestQuoteRequestSubmit(
        customer_email="Visiteur@Example.PF",
        customer_name="Visiteur Anonyme",
        customer_phone="+689 40 00 00 00",
        shipping_address="BP 42, Papeete",
        notes="Devis pour un parc de 10 postes",
        currency="XPF",
        items=[
            GuestQuoteRequestItem(
                product_id=product_id,
                product_name="Station de travail",
                quantity=10,
                # What the browser claims: ignored, the server prices it.
                unit_price=Decimal("1.00"),
                line_total=Decimal("10.00"),
            )
        ],
    )


@pytest.mark.asyncio
async def test_a_guest_request_is_persisted(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")

    async def _delivered(**_: object) -> bool:
        return True

    monkeypatch.setattr(cart_routes, "_send_quote_support_email", _delivered)
    station = Product(
        name="Station de travail Z2",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("125000"),
    )
    db_session.add(station)
    await db_session.flush()
    station_id = station.id
    await db_session.commit()

    response = await cart_routes.create_guest_quote_request(
        _payload(station_id), _request(), db_session
    )

    assert response.email_delivered is True

    # Colonnes plutôt qu'entité : l'endpoint a committé, donc les instances de
    # l'identity map sont expirées et les relire déclencherait un rafraîchi
    # synchrone (MissingGreenlet). Deux requêtes courtes plutôt qu'une large :
    # mypy renonce à typer un select() de six colonnes nullables.
    user_id, cart_id, status = (
        await db_session.exec(
            select(
                QuoteRequest.user_id,
                QuoteRequest.cart_id,
                QuoteRequest.status,
            ).where(col(QuoteRequest.email) == "visiteur@example.pf")
        )
    ).one()

    # Ni compte ni panier serveur : c'est précisément ce que le modèle ne
    # savait pas représenter avant.
    assert user_id is None
    assert cart_id is None
    assert status == QuoteRequestStatus.REQUESTED

    full_name, notes, snapshot = (
        await db_session.exec(
            select(
                QuoteRequest.full_name,
                QuoteRequest.notes,
                QuoteRequest.items_snapshot,
            ).where(col(QuoteRequest.email) == "visiteur@example.pf")
        )
    ).one()

    assert full_name == "Visiteur Anonyme"
    assert notes == "Devis pour un parc de 10 postes"
    # Named and priced by the server, not by the browser.
    line = (snapshot or {})["items"][0]
    assert line["product_id"] == str(station_id)
    assert line["product_name"] == "Station de travail Z2"
    assert Decimal(line["unit_price"]) == Decimal("125000")
    assert Decimal((snapshot or {})["subtotal_amount"]) == Decimal("1250000")


@pytest.mark.asyncio
async def test_a_guest_line_outside_the_catalogue_is_kept_unpriced(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line without a catalogue article keeps its name for the team, at no
    price: the browser's price is never trusted."""
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")

    async def _delivered(**_: object) -> bool:
        return True

    monkeypatch.setattr(cart_routes, "_send_quote_support_email", _delivered)
    await cart_routes.create_guest_quote_request(_payload(), _request(), db_session)

    snapshot = (
        await db_session.exec(
            select(QuoteRequest.items_snapshot).where(
                col(QuoteRequest.email) == "visiteur@example.pf"
            )
        )
    ).one()
    line = (snapshot or {})["items"][0]
    assert line["product_id"] == "n/a"
    assert line["product_name"] == "Station de travail"
    assert Decimal(line["unit_price"]) == 0
    assert Decimal((snapshot or {})["subtotal_amount"]) == 0


@pytest.mark.asyncio
async def test_a_failed_email_leaves_the_request_recoverable(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le cas qui justifie l'écran admin : l'email est perdu, pas la demande."""
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")

    async def _failed(**_: object) -> bool:
        return False

    monkeypatch.setattr(cart_routes, "_send_quote_support_email", _failed)

    response = await cart_routes.create_guest_quote_request(
        _payload(), _request(), db_session
    )

    assert response.email_delivered is False

    status = (
        await db_session.exec(
            select(QuoteRequest.status).where(
                col(QuoteRequest.email) == "visiteur@example.pf"
            )
        )
    ).one()
    # Le statut dit exactement ce qui s'est passé, et n'est pas terminal : la
    # demande reste dans la file de travail du back-office.
    assert status == QuoteRequestStatus.EMAIL_FAILED
