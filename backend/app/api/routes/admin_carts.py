"""Back-office view of open carts and the abandoned-cart reminder (Z3)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import Field

from app.api.deps import CurrentSuperUser, SessionDep, module_required
from app.api.pagination import Pagination, fetch_page, pagination
from app.core import runtime_settings
from app.features.base.page import Page
from app.features.cart.services.abandonment import (
    OPEN_CARTS_ORDER,
    open_carts,
    open_carts_payload,
    reminder_counters,
)

router = APIRouter(
    prefix="/admin/carts",
    tags=["admin-cart"],
    dependencies=[Depends(module_required("abandoned_carts"))],
)


class AbandonedCartsResponse(Page[dict[str, Any]]):
    """A page of the open carts with their owner, plus the reminder counters
    (``counters.open`` is ``count``)."""

    counters: dict[str, int] = Field(default_factory=dict)
    reminder_delay_hours: int
    reminder_max_age_days: int


@router.get("/abandoned", response_model=AbandonedCartsResponse)
async def list_abandoned_carts(
    session: SessionDep,
    _admin: CurrentSuperUser,
    page: Annotated[Pagination, Depends(pagination(default=50, maximum=200))],
) -> AbandonedCartsResponse:
    """Open carts (never ordered, with lines), most recent activity first.

    « Récupérés » counts the reminded carts that were ordered since: the one
    number that tells whether the reminder pays.
    """
    rows, count = await fetch_page(session, open_carts(), page, OPEN_CARTS_ORDER)
    values = await runtime_settings.get_many(
        ["cart_abandonment_reminder_delay_hours", "cart_abandonment_max_age_days"],
        session,
    )
    return AbandonedCartsResponse(
        data=await open_carts_payload(session, rows),
        count=count,
        counters={"open": count, **await reminder_counters(session)},
        reminder_delay_hours=int(values["cart_abandonment_reminder_delay_hours"]),
        reminder_max_age_days=int(values["cart_abandonment_max_age_days"]),
    )
