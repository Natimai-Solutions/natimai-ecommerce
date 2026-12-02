"""What a call to Claude costs, in US dollars (the invoice's currency).

Prices per million tokens, Anthropic list prices of November 2026 (to check
every quarter, docs/internal/ecommerce/chantiers/CHANTIER_IA_REDACTION.md §15). Cache writes are
billed 1.25 × the input price (5-minute cache), cache reads at the listed
price; the Batches API halves everything. Thinking is billed as output.

The models the owner may choose (settings ``ai_model`` / ``ai_batch_model``)
are exactly the keys of :data:`PRICES`: a test checks no choice is unpriced.
A model served that the table does not know (a fallback, a new model) is
counted at the most expensive price and reported (``ai.price_unknown``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

MILLION = Decimal(1_000_000)
CACHE_WRITE_FACTOR = Decimal("1.25")
BATCH_FACTOR = Decimal("0.5")


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal

    @property
    def cache_write(self) -> Decimal:
        return self.input * CACHE_WRITE_FACTOR


#: List prices, 2026-11 (USD per million tokens).
PRICES: dict[str, Price] = {
    "claude-opus-5-5": Price(Decimal("4"), Decimal("20"), Decimal("0.20")),
    "claude-sonnet-5-5": Price(Decimal("2"), Decimal("10"), Decimal("0.10")),
    "claude-haiku-5-5": Price(Decimal("0.10"), Decimal("0.50"), Decimal("0.01")),
}

#: The models the settings offer, cheapest last (labels on the admin screen).
MODEL_CHOICES: tuple[str, ...] = tuple(PRICES)

#: Models refusing the server-side fallback parameter (a 400): Haiku 5.5.
NO_FALLBACK_MODELS: frozenset[str] = frozenset({"claude-haiku-5-5"})

#: The price used for a model the table does not know: the most expensive.
MOST_EXPENSIVE: Price = max(PRICES.values(), key=lambda p: (p.output, p.input))

SIX_PLACES = Decimal("0.000001")


@dataclass(frozen=True)
class Tokens:
    """Token counts of one sampling (or the sum of several)."""

    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0

    def __add__(self, other: Tokens) -> Tokens:
        return Tokens(
            self.input + other.input,
            self.output + other.output,
            self.cache_write + other.cache_write,
            self.cache_read + other.cache_read,
        )


def price_of(model: str | None) -> tuple[Price, bool]:
    """``(price, known)`` of ``model``; unknown → the most expensive price."""
    price = PRICES.get(model or "")
    if price is None:
        return MOST_EXPENSIVE, False
    return price, True


def tokens_cost(tokens: Tokens, model: str | None, *, batch: bool = False) -> Decimal:
    price, _ = price_of(model)
    total = (
        price.input * tokens.input
        + price.output * tokens.output
        + price.cache_write * tokens.cache_write
        + price.cache_read * tokens.cache_read
    ) / MILLION
    if batch:
        total *= BATCH_FACTOR
    return total.quantize(SIX_PLACES, rounding=ROUND_HALF_UP)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def tokens_of(usage: Any) -> Tokens:
    """The four counts of an SDK ``usage`` object (or one iteration)."""
    return Tokens(
        input=_int(getattr(usage, "input_tokens", 0)),
        output=_int(getattr(usage, "output_tokens", 0)),
        cache_write=_int(getattr(usage, "cache_creation_input_tokens", 0)),
        cache_read=_int(getattr(usage, "cache_read_input_tokens", 0)),
    )


@dataclass(frozen=True)
class Cost:
    """The cost of one response and what it is made of."""

    usd: Decimal
    tokens: Tokens
    #: Every model that sampled (the requested one, then fallbacks).
    models: tuple[str, ...]
    #: Models of the response missing from :data:`PRICES`.
    unknown_models: tuple[str, ...]


def cost_of(usage: Any, model_served: str | None, *, batch: bool = False) -> Cost:
    """The cost of a response, from its ``usage`` and the model that served it.

    When a server-side fallback ran, ``usage.iterations`` lists each sampling
    with its own model (``message`` entries of the requested model,
    ``fallback_message`` of the model that took over): each one is priced at
    its model. Otherwise the top-level counts are priced at ``model_served``
    (``response.model``, never the model requested).
    """
    iterations = [
        it
        for it in (getattr(usage, "iterations", None) or [])
        if getattr(it, "type", None) in {"message", "fallback_message"}
    ]
    entries: list[tuple[Tokens, str | None]]
    if iterations:
        entries = [
            (tokens_of(it), getattr(it, "model", None) or model_served)
            for it in iterations
        ]
    else:
        entries = [(tokens_of(usage), model_served)]
    total = Decimal(0)
    tokens = Tokens()
    models: list[str] = []
    unknown: list[str] = []
    for counts, model in entries:
        total += tokens_cost(counts, model, batch=batch)
        tokens = tokens + counts
        name = str(model or "")
        if name and name not in models:
            models.append(name)
        if not price_of(model)[1] and name not in unknown:
            unknown.append(name)
    return Cost(
        usd=total.quantize(SIX_PLACES, rounding=ROUND_HALF_UP),
        tokens=tokens,
        models=tuple(models),
        unknown_models=tuple(unknown),
    )


#: Rough size of a product sheet call, for the reservation before the call
#: (§7: ≈ 3 000 input tokens, 1 000 to 2 000 output; thinking counts as
#: output, so the estimate is generous).
ESTIMATE_INPUT_TOKENS = 6_000
ESTIMATE_OUTPUT_TOKENS = 6_000


def estimate(
    model: str,
    *,
    batch: bool = False,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    image_tokens: int = 0,
) -> Decimal:
    """A generous upper estimate of one call, reserved against the budget
    (``image_tokens``: the images sent, counted as input; lot 6)."""
    return tokens_cost(
        Tokens(
            input=(input_tokens if input_tokens is not None else ESTIMATE_INPUT_TOKENS)
            + max(0, image_tokens),
            output=(
                output_tokens if output_tokens is not None else ESTIMATE_OUTPUT_TOKENS
            ),
        ),
        model,
        batch=batch,
    )


#: Image tokens (lot 6, step 3): one token per tile of
#: ``IMAGE_TILE_PX`` × ``IMAGE_TILE_PX`` pixels of the image as sent (after
#: the server-side reduction), at most ``IMAGE_TOKENS_MAX`` per image (the
#: high-resolution models: 2 576 px on the long side, about 3.75 million
#: pixels, « up to 4 784 tokens per image »). To re-check against the
#: official Vision page before merging, and against ``usage.input_tokens``
#: (the gap is logged after every image call).
IMAGE_TILE_PX = 28
IMAGE_TOKENS_MAX = 4_784
#: Margin on the image tokens reserved before the call.
IMAGE_TOKEN_MARGIN = Decimal("1.2")


def image_tokens(width: int, height: int) -> int:
    """The input tokens of one image of ``width`` × ``height`` pixels."""
    if width <= 0 or height <= 0:
        return 0
    tiles = math.ceil(width / IMAGE_TILE_PX) * math.ceil(height / IMAGE_TILE_PX)
    return min(tiles, IMAGE_TOKENS_MAX)


def images_estimate(sizes: list[tuple[int, int]]) -> int:
    """The image tokens reserved for images of these sizes (with the
    margin)."""
    total = sum(image_tokens(w, h) for w, h in sizes)
    return int((Decimal(total) * IMAGE_TOKEN_MARGIN).to_integral_value(ROUND_HALF_UP))


#: Rough size of the English translation of an accepted French sheet (lot 4):
#: the French text in, the English text out, effort ``low``.
TRANSLATION_INPUT_TOKENS = 4_000
TRANSLATION_OUTPUT_TOKENS = 3_000


def translation_estimate(model: str, *, batch: bool = True) -> Decimal:
    """The chained cost of one sheet: accepting a French text makes its
    English translation stale (docs/internal/ecommerce/chantiers/CHANTIER_IA_REDACTION.md §7)."""
    return estimate(
        model,
        batch=batch,
        input_tokens=TRANSLATION_INPUT_TOKENS,
        output_tokens=TRANSLATION_OUTPUT_TOKENS,
    )


__all__ = [
    "IMAGE_TILE_PX",
    "IMAGE_TOKENS_MAX",
    "IMAGE_TOKEN_MARGIN",
    "MODEL_CHOICES",
    "NO_FALLBACK_MODELS",
    "PRICES",
    "Cost",
    "Price",
    "Tokens",
    "cost_of",
    "estimate",
    "image_tokens",
    "images_estimate",
    "price_of",
    "tokens_cost",
    "tokens_of",
    "translation_estimate",
]
