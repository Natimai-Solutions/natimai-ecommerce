"""Pricing parameters the owner edits in the back-office (``system_settings``).

The price formula (``pricing.py``) reads its referentials from tables — tax
rates, currency rates, categories, price groups. A few knobs are single
numbers with no table of their own; they live in ``system_settings`` so they
are editable without a deployment, and a change re-prices the catalogue.

* ``pricing_payment_commission_pct`` — the card / PSP commission, taken as a
  percentage of what the customer pays. Integrated *in* the price rather
  than added as a fee at checkout: ``price = price_before / (1 − c)``, so
  the shop nets ``price_before`` after the commission. Applies to the
  domestic and import modes (a fixed price is what the admin typed).
* ``pricing_fx_safety_margin_pct`` — a cushion on costs quoted in a foreign
  currency: the converted cost is raised by this percentage before the
  formula runs, so a rate that moves between the sale and the supplier
  invoice does not eat the margin. A cost already in the reference
  currency carries no exchange risk and is left alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from sqlmodel.ext.asyncio.session import AsyncSession

from app.utils.money import reference_price


@dataclass(frozen=True)
class PricingParameterSpec:
    """One numeric setting: its key, admin help text, default and bounds."""

    key: str
    description: str
    default: Decimal
    minimum: Decimal
    #: Exclusive upper bound (a 100 % commission would divide by zero).
    below: Decimal


PAYMENT_COMMISSION_KEY = "pricing_payment_commission_pct"
FX_SAFETY_MARGIN_KEY = "pricing_fx_safety_margin_pct"
INSURANCE_RATE_KEY = "insurance_rate_pct"
ROUNDING_STEP_KEY = "pricing_rounding_step"
ROUNDING_MODE_KEY = "pricing_rounding_mode"

#: Steps offered for the rounding, in reference-currency units ("0" = off).
ROUNDING_STEP_CHOICES: tuple[str, ...] = ("0", "10", "50", "100", "500", "1000")
#: ``up``: never below the computed price (the margin is kept);
#: ``nearest``: closest multiple, half up (may lose up to half a step).
ROUNDING_MODE_CHOICES: tuple[str, ...] = ("up", "nearest")
ROUNDING_UP = "up"
ROUNDING_NEAREST = "nearest"
#: Guard for cheap items: the step used is at most this share of the price,
#: so rounding never moves a price by more than about 1 % (a 150 F cable is
#: not rounded up to 1 000 F; a 4 990 F item with step 100 uses step 10).
ROUNDING_MAX_SHARE = Decimal("0.01")

PRICING_SETTINGS: tuple[PricingParameterSpec, ...] = (
    PricingParameterSpec(
        PAYMENT_COMMISSION_KEY,
        "Commission de paiement (CB / prestataire) en % du prix payé, intégrée "
        "dans le prix de vente : prix = prix hors commission ÷ (1 − c). "
        "0 = aucune. Modifier cette valeur recalcule tous les prix.",
        default=Decimal("0"),
        minimum=Decimal("0"),
        below=Decimal("100"),
    ),
    PricingParameterSpec(
        FX_SAFETY_MARGIN_KEY,
        "Marge de sécurité sur le change en % : les coûts fournisseur en devise "
        "étrangère (USD, EUR…) sont majorés de ce pourcentage après conversion, "
        "avant le calcul du prix. 0 = aucune. Modifier cette valeur recalcule "
        "tous les prix.",
        default=Decimal("0"),
        minimum=Decimal("0"),
        below=Decimal("100"),
    ),
)

PRICING_SETTING_KEYS: frozenset[str] = frozenset(s.key for s in PRICING_SETTINGS)
_SPEC_BY_KEY = {s.key: s for s in PRICING_SETTINGS}


def parse_pricing_value(key: str, raw: str) -> Decimal:
    """The number behind a pricing setting; ``ValueError`` when unusable."""
    spec = _SPEC_BY_KEY[key]
    text = (raw or "").strip().replace(",", ".").replace("%", "").strip()
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{key}: « {raw} » n'est pas un nombre") from exc
    if not value.is_finite() or value < spec.minimum or value >= spec.below:
        raise ValueError(
            f"{key}: la valeur doit être comprise entre {spec.minimum} et "
            f"{spec.below} (exclu), reçu {value}"
        )
    return value


@dataclass(frozen=True)
class PricingParameters:
    """The knobs the formula reads, already parsed.

    Built by :func:`load_pricing_parameters`, which always fills every field
    from the runtime settings (an absent row is the setting's default, e.g.
    rounding step 100). The field defaults are only the neutral value of the
    value object (no commission, no margin, no rounding), for code and tests
    that build one by hand; they are not the shop's defaults."""

    payment_commission_pct: Decimal = Decimal("0")
    fx_safety_margin_pct: Decimal = Decimal("0")
    #: Transport insurance, % of the goods + freight (runtime setting
    #: ``insurance_rate_pct``, fallback ``INSURANCE_RATE_PCT``).
    insurance_rate_pct: Decimal = Decimal("0")
    #: Rounding of computed prices (0 = off) and its direction. The shipped
    #: setting default (step 100) lives in the settings catalogue only.
    rounding_step: Decimal = Decimal("0")
    rounding_mode: str = ROUNDING_UP


def _parse_rounding_step(raw: object) -> Decimal:
    try:
        step = Decimal(str(raw or "0").strip())
    except (InvalidOperation, ValueError):
        return Decimal("0")
    return step if step.is_finite() and step > 0 else Decimal("0")


async def load_pricing_parameters(session: AsyncSession) -> PricingParameters:
    """Read the pricing settings (runtime registry); an absent or unparsable
    row is its default."""
    from app.core import runtime_settings

    values = await runtime_settings.get_many(
        [
            *PRICING_SETTING_KEYS,
            INSURANCE_RATE_KEY,
            ROUNDING_STEP_KEY,
            ROUNDING_MODE_KEY,
        ],
        session,
    )
    mode = str(values[ROUNDING_MODE_KEY] or ROUNDING_UP)
    return PricingParameters(
        insurance_rate_pct=Decimal(str(values[INSURANCE_RATE_KEY] or 0)),
        payment_commission_pct=values[PAYMENT_COMMISSION_KEY],
        fx_safety_margin_pct=values[FX_SAFETY_MARGIN_KEY],
        rounding_step=_parse_rounding_step(values[ROUNDING_STEP_KEY]),
        rounding_mode=mode if mode in ROUNDING_MODE_CHOICES else ROUNDING_UP,
    )


def apply_fx_safety_margin(
    cost_in_reference: Decimal, margin_pct: Decimal, *, converted: bool
) -> Decimal:
    """Raise a converted cost by the safety margin; untouched when the cost
    was already in the reference currency (no exchange risk)."""
    if not converted or margin_pct <= 0:
        return cost_in_reference
    raised = cost_in_reference * (Decimal("1") + margin_pct / Decimal("100"))
    return raised.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def apply_payment_commission(price: Decimal, commission_pct: Decimal) -> Decimal:
    """Gross the price up so that ``price`` is what remains after the
    commission. The last step of the sale price: the result is rounded to the
    reference currency's unit (whole francs in XPF — audit 2026-11)."""
    if commission_pct <= 0:
        return reference_price(price)
    grossed = price / (Decimal("1") - commission_pct / Decimal("100"))
    return reference_price(grossed)


def effective_rounding_step(price: Decimal, step: Decimal) -> Decimal:
    """The step actually used for ``price``: the largest offered step not
    above ``step`` and not above 1 % of the price (0: no rounding)."""
    if step <= 0 or price <= 0:
        return Decimal("0")
    cap = price * ROUNDING_MAX_SHARE
    candidates = sorted(
        (Decimal(c) for c in ROUNDING_STEP_CHOICES if Decimal(c) > 0), reverse=True
    )
    for candidate in candidates:
        if candidate <= step and candidate <= cap:
            return candidate
    return Decimal("0")


def round_price(price: Decimal, step: Decimal, mode: str = ROUNDING_UP) -> Decimal:
    """Round a computed (tax-inclusive) price to a multiple of ``step``.

    ``up`` never goes below ``price``; ``nearest`` takes the closest multiple
    (half up). ``step`` 0 (off), a zero price or a price too small for the
    step (:func:`effective_rounding_step`) leave the price unchanged."""
    used = effective_rounding_step(price, step)
    if used <= 0:
        return price
    rounding = ROUND_HALF_UP if mode == ROUNDING_NEAREST else ROUND_CEILING
    quotient = (price / used).quantize(Decimal("1"), rounding=rounding)
    return reference_price(quotient * used)


def finalize_computed_price(
    price: Decimal,
    *,
    commission_pct: Decimal,
    rounding_step: Decimal,
    rounding_mode: str,
    rounded: bool = True,
) -> Decimal:
    """Last step of a computed (domestic / import) price: the commission is
    grossed in, then the owner's rounding applies (``rounded=False`` gives the
    raw figure, for the admin preview)."""
    price = apply_payment_commission(price, commission_pct)
    if not rounded:
        return price
    return round_price(price, rounding_step, rounding_mode)


__all__ = [
    "FX_SAFETY_MARGIN_KEY",
    "PAYMENT_COMMISSION_KEY",
    "PRICING_SETTINGS",
    "PRICING_SETTING_KEYS",
    "PricingParameterSpec",
    "PricingParameters",
    "ROUNDING_MODE_CHOICES",
    "ROUNDING_MODE_KEY",
    "ROUNDING_STEP_CHOICES",
    "ROUNDING_STEP_KEY",
    "apply_fx_safety_margin",
    "apply_payment_commission",
    "effective_rounding_step",
    "finalize_computed_price",
    "load_pricing_parameters",
    "parse_pricing_value",
    "round_price",
]
