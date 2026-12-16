"""Modules switched on and off from the database (R4 / S6-S7).

``SHOP_MODE`` used to decide, at start-up, which parts of the shop existed: in
``simple`` mode the supplier crons were never scheduled, Icecat never ran and
the admin hid six menus — and going back to ``full`` meant a restart. The
real state now lives in ``system_settings`` (``module.<key>``), one switch per
module, editable from Admin → Système → Modules and read on every use, so a
module comes back **without a restart**.

``SHOP_MODE`` is only a **preset**: it gives the value of a switch that was
never stored, and the seed writes that value once on the first start
(:func:`seed_rows`). After that the stored value wins, whatever the mode.

A switch never deletes anything: a module turned off hides its screens,
refuses its admin routes and makes its crons idle; its data stays in place
for the day it is turned back on.

Reads go through a short per-process cache (:data:`CACHE_TTL_SECONDS`): a
write through :func:`set_module` invalidates it locally, other processes see
the change within the TTL. Until the typed registry of R5 exists, this module
is the registry of the switches.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.features.system.models.system_setting import SystemSetting

SETTING_PREFIX = "module."
CACHE_TTL_SECONDS = 15.0

_TRUE = {"true", "1", "yes", "oui", "on"}
_FALSE = {"false", "0", "no", "non", "off"}


def _icecat_env_allows() -> bool:
    return bool(settings.ICECAT_ENABLED)


def _anthropic_key_present() -> bool:
    return bool((settings.ANTHROPIC_API_KEY or "").strip())


@dataclass(frozen=True)
class ModuleSpec:
    """One switchable module."""

    key: str
    label: str
    description: str
    group: str
    #: Value in ``SHOP_MODE=simple`` (``full`` turns every module on).
    simple_default: bool = False
    #: Value in ``SHOP_MODE=full`` (a module most shops do not want, such as
    #: the blog, stays off until switched on).
    full_default: bool = True
    #: What an **existing** simple shop showed before the switches existed
    #: (the seed keeps it, so an upgrade hides nothing that was in use).
    legacy_simple: bool = False
    #: Environment kill switch above the stored value (``None`` = none).
    env_gate: Callable[[], bool] | None = field(default=None, compare=False)
    #: Environment variable named by the admin screen when the gate is closed.
    env_gate_name: str | None = None

    @property
    def setting_key(self) -> str:
        return f"{SETTING_PREFIX}{self.key}"

    @property
    def preset(self) -> bool:
        """The value ``SHOP_MODE`` gives a switch that was never stored."""
        return self.simple_default if settings.is_simple_shop else self.full_default

    def env_allows(self) -> bool:
        return self.env_gate is None or bool(self.env_gate())


MODULES: tuple[ModuleSpec, ...] = (
    ModuleSpec(
        key="suppliers",
        label="Suppliers and synchronisations",
        description=(
            "Declare suppliers, synchronise their catalogues and attach items to "
            "their references. Off: Suppliers screen and Supply block hidden, "
            "scheduled synchronisations paused."
        ),
        group="supply",
        simple_default=True,
        legacy_simple=True,
    ),
    ModuleSpec(
        key="file_import",
        label="Catalogue import (CSV / Excel)",
        description="Import a supplier's catalogue from a file.",
        group="supply",
        simple_default=True,
        legacy_simple=True,
    ),
    ModuleSpec(
        key="supplier_orders",
        label="Supplier orders",
        description=(
            "Orders placed automatically with suppliers when payment is "
            "received, and their follow-up."
        ),
        group="supply",
    ),
    ModuleSpec(
        key="icecat",
        label="Icecat enrichment",
        description=(
            "Data sheets, images and specifications fetched from Icecat for "
            "supplier items. Off: no call to Icecat, imported items keep the "
            "supplier's content."
        ),
        group="integrations",
        simple_default=False,
        env_gate=_icecat_env_allows,
        env_gate_name="ICECAT_ENABLED",
    ),
    ModuleSpec(
        key="specs",
        label="Filterable specifications",
        description=(
            "Technical specifications (processor, memory…) as catalogue filters, "
            "and their settings screen."
        ),
        group="catalogue",
    ),
    ModuleSpec(
        key="quotes",
        label="Quotes",
        description=(
            "Customers' quote requests, quotes issued and ordering at the quoted "
            "price. Off: no new request, Quotes tab hidden."
        ),
        group="sales",
        legacy_simple=True,
    ),
    ModuleSpec(
        key="messaging",
        label="Messaging",
        description=(
            "Customers write to customer service, technical support or the sales "
            "department from their account, and the team answers them in the "
            "back office. Off: Messages tab and “Write to us” button hidden, "
            "Messaging screen closed."
        ),
        group="sales",
    ),
    ModuleSpec(
        key="deposits",
        label="Deposit at order",
        description=(
            "Payment of a deposit at order and of the balance on receipt, "
            "depending on the price group. Off: everything is paid at order."
        ),
        group="sales",
        legacy_simple=True,
    ),
    ModuleSpec(
        key="returns",
        label="Returns and withdrawal",
        description=(
            "Return request from “My orders” (withdrawal of private customers, "
            "defect, delivery error), handling in the Returns screen, refund and "
            "credit note. Set the period and the return address first (Settings "
            "→ Orders and stock)."
        ),
        group="sales",
        full_default=False,
    ),
    ModuleSpec(
        key="abandoned_carts",
        label="Abandoned cart reminders",
        description="Follow-up of abandoned carts and reminder e-mail.",
        group="sales",
        legacy_simple=True,
    ),
    ModuleSpec(
        key="price_groups",
        label="Price groups on the customer side",
        description=(
            "“Price group” tab of the customer account and requests to change "
            "group. Groups and their prices stay active."
        ),
        group="pricing",
        legacy_simple=True,
    ),
    ModuleSpec(
        key="customs",
        label="Customs by category",
        description="Customs rate by category for imported items.",
        group="pricing",
    ),
    ModuleSpec(
        key="currencies",
        label="Currencies and exchange rates",
        description="Exchange rates screen (supplier prices in foreign currencies).",
        group="pricing",
    ),
    ModuleSpec(
        key="logistics_multileg",
        label="Routes and places",
        description=(
            "Multi-step logistics: places, routes, transport legs. Off: screen "
            "hidden (delivery goes on)."
        ),
        group="logistics",
    ),
    ModuleSpec(
        key="grouped_departures",
        label="Grouped departures",
        description=(
            "Grouped departures: orders attached to a departure, banner of the "
            "next departure on the storefront, reminders. Off: no more "
            "attachment or banner."
        ),
        group="logistics",
        legacy_simple=True,
    ),
    ModuleSpec(
        key="blog",
        label="Advice",
        description=(
            "Advice articles (guides, comparisons, news, customer cases) at "
            "/conseils, which cite products and configurations; roles « "
            "Rédacteur » and « Responsable éditorial ». Off: Advice pages and "
            "administration screen closed."
        ),
        group="storefront",
        full_default=False,
    ),
    ModuleSpec(
        key="ai_writing",
        label="AI writing",
        description=(
            "Drafts of product sheets proposed by Claude from the data of the "
            "database only (supplier, Icecat, specifications), reviewed and "
            "accepted field by field: nothing is published without a click. "
            "Requires the ANTHROPIC_API_KEY key; every call is charged (monthly "
            "cap in Settings → AI)."
        ),
        group="catalogue",
        simple_default=False,
        full_default=False,
        env_gate=_anthropic_key_present,
        env_gate_name="ANTHROPIC_API_KEY",
    ),
)

_BY_KEY: dict[str, ModuleSpec] = {spec.key: spec for spec in MODULES}


@dataclass
class _SwitchCache:
    loaded_at: float = 0.0
    state: dict[str, bool] | None = None


_cache = _SwitchCache()


def invalidate_cache() -> None:
    """Forget the cached switches (after a write, and in tests)."""
    _cache.state = None


def spec_for(key: str) -> ModuleSpec:
    try:
        return _BY_KEY[key]
    except KeyError:
        raise AppError(
            code="module.unknown",
            status_code=404,
            message="Unknown module.",
            details={"key": key, "available": sorted(_BY_KEY)},
        ) from None


def parse_switch(raw: str | None, default: bool) -> bool:
    value = (raw or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return default


async def stored_switches(session: AsyncSession) -> dict[str, bool]:
    """The value of every switch (stored, else its preset), env gates aside."""
    now = time.monotonic()
    if _cache.state is not None and now - _cache.loaded_at < CACHE_TTL_SECONDS:
        return dict(_cache.state)
    rows = await session.exec(
        select(SystemSetting).where(
            col(SystemSetting.key).in_([spec.setting_key for spec in MODULES])
        )
    )
    stored = {row.key: row.value for row in rows.all()}
    state = {
        spec.key: parse_switch(stored.get(spec.setting_key), spec.preset)
        for spec in MODULES
    }
    _cache.loaded_at, _cache.state = now, state
    return dict(state)


async def enabled_modules(session: AsyncSession) -> dict[str, bool]:
    """Effective state of every module: its switch AND its environment gate."""
    state = await stored_switches(session)
    return {spec.key: state[spec.key] and spec.env_allows() for spec in MODULES}


async def module_enabled(session: AsyncSession, key: str) -> bool:
    """Whether module ``key`` is on right now."""
    spec = spec_for(key)
    if not spec.env_allows():
        return False
    return (await stored_switches(session))[key]


async def require_module(session: AsyncSession, key: str) -> None:
    """Raise an explicit 404 when module ``key`` is off."""
    if not await module_enabled(session, key):
        spec_for(key)  # an unknown key raises here
        raise AppError(
            code="module.disabled",
            status_code=404,
            message="This feature is switched off.",
            details={"module": key},
        )


async def set_module(session: AsyncSession, key: str, enabled: bool) -> None:
    """Store a switch. Flushes, no commit; invalidates the local cache."""
    spec = spec_for(key)
    row = (
        await session.exec(
            select(SystemSetting).where(SystemSetting.key == spec.setting_key)
        )
    ).first()
    if row is None:
        row = SystemSetting(key=spec.setting_key, value="", description=spec.label)
    row.value = "true" if enabled else "false"
    session.add(row)
    await session.flush()
    invalidate_cache()


def seed_rows(*, existing_shop: bool = False) -> list[SystemSetting]:
    """One row per switch, at the value of the current ``SHOP_MODE`` preset.

    ``existing_shop``: a simple shop that already took orders keeps what it
    showed before the switches existed (:attr:`ModuleSpec.legacy_simple`).
    """

    def _value(spec: ModuleSpec) -> bool:
        if existing_shop and settings.is_simple_shop:
            return spec.legacy_simple
        return spec.preset

    return [
        SystemSetting(
            key=spec.setting_key,
            value="true" if _value(spec) else "false",
            description=f"Module “{spec.label}” (true / false)",
        )
        for spec in MODULES
    ]


__all__ = [
    "CACHE_TTL_SECONDS",
    "MODULES",
    "ModuleSpec",
    "SETTING_PREFIX",
    "enabled_modules",
    "invalidate_cache",
    "module_enabled",
    "parse_switch",
    "require_module",
    "seed_rows",
    "set_module",
    "spec_for",
    "stored_switches",
]
