"""The variant options referential at work.

* **writing a variant**: :func:`canonical_options` turns what the back
  office sent into the referential's spelling (« couleur = noir » →
  « Couleur = Noir »), in the referential's order, and refuses an option or
  a value the referential does not hold;
* **showing variants**: :func:`ordered_axes` and :func:`storefront_axes`
  give the selectors in the referential's order, translated;
* **renaming or merging** an option or a value rewrites the text the
  variants store (:func:`rewrite_variants`), and the names composed from it.
  Invoices and quotes keep the text they froze: documents are never
  rewritten.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    VARIANT_OPTION_FIELDS,
    VARIANT_OPTION_VALUE_FIELDS,
    translated_values,
)
from app.core.errors import AppError
from app.features.product.models.product import Product
from app.features.product.models.variant_option import (
    VariantAxis,
    VariantAxisValue,
    VariantOption,
    VariantOptionValue,
)
from app.features.product.services.variants import variant_display_name

#: Option names that are colours (their values get a swatch).
COLOR_NAMES = frozenset({"couleur", "couleurs", "coloris", "color", "colour"})


def fold(text: str) -> str:
    """The comparison form: spaces collapsed, case ignored."""
    return " ".join(str(text).split()).casefold()


def clean(text: str) -> str:
    """The stored form: spaces collapsed and trimmed."""
    return " ".join(str(text).split())


@dataclass
class Referential:
    """Every option, ordered, with its values ordered."""

    options: list[VariantOption] = field(default_factory=list)
    values: dict[uuid.UUID, list[VariantOptionValue]] = field(default_factory=dict)

    def option(self, name: str) -> VariantOption | None:
        folded = fold(name)
        return next((o for o in self.options if fold(o.name) == folded), None)

    def value(self, option: VariantOption, text: str) -> VariantOptionValue | None:
        folded = fold(text)
        return next(
            (v for v in self.values.get(option.id, []) if fold(v.value) == folded),
            None,
        )


async def load_referential(session: AsyncSession) -> Referential:
    """The referential, options and values in their display order."""
    options = list(
        (
            await session.exec(
                select(VariantOption).order_by(
                    col(VariantOption.position), col(VariantOption.name)
                )
            )
        ).all()
    )
    values: dict[uuid.UUID, list[VariantOptionValue]] = {}
    rows = (
        await session.exec(
            select(VariantOptionValue).order_by(
                col(VariantOptionValue.position), col(VariantOptionValue.value)
            )
        )
    ).all()
    for value in rows:
        values.setdefault(value.option_id, []).append(value)
    return Referential(options=options, values=values)


async def register_options(
    session: AsyncSession, options: dict[str, str]
) -> dict[str, str]:
    """Add to the referential the options and values it lacks (the demo
    data, imports); returns ``options`` in its spelling. Flushes."""
    ref = await load_referential(session)
    out: dict[str, str] = {}
    for name, text in options.items():
        option = ref.option(name)
        if option is None:
            option = VariantOption(
                name=clean(name),
                position=len(ref.options),
                is_color=fold(name) in COLOR_NAMES,
            )
            session.add(option)
            await session.flush()
            ref.options.append(option)
        value = ref.value(option, text)
        if value is None:
            known = ref.values.setdefault(option.id, [])
            value = VariantOptionValue(
                option_id=option.id, value=clean(text), position=len(known)
            )
            session.add(value)
            await session.flush()
            known.append(value)
        out[option.name] = value.value
    return out


def canonical_options(ref: Referential, options: dict[str, str]) -> dict[str, str]:
    """``options`` in the referential's spelling and order.

    Refuses an empty pair (``product.variant.options_invalid``), an option
    the referential does not hold (``product.variant.option_unknown``) and a
    value its option does not allow (``product.variant.value_unknown``)."""
    cleaned = {clean(k): clean(v) for k, v in options.items()}
    if not cleaned or any(not k or not v for k, v in cleaned.items()):
        raise AppError(
            code="product.variant.options_invalid",
            status_code=400,
            message="Each option needs a name and a value.",
            details={"options": options},
        )
    out: list[tuple[int, str, str]] = []
    seen: set[uuid.UUID] = set()
    for name, text in cleaned.items():
        option = ref.option(name)
        if option is None:
            raise AppError(
                code="product.variant.option_unknown",
                status_code=400,
                message=(
                    'Unknown option "{name}": add it to the variant options first.'
                ),
                details={"name": name},
            )
        if option.id in seen:
            raise AppError(
                code="product.variant.options_invalid",
                status_code=400,
                message="Each option needs a name and a value.",
                details={"options": options},
            )
        seen.add(option.id)
        value = ref.value(option, text)
        if value is None:
            raise AppError(
                code="product.variant.value_unknown",
                status_code=400,
                message=(
                    'Unknown value "{value}" for the option "{name}": add it to '
                    "the variant options first."
                ),
                details={"name": option.name, "value": text},
            )
        position = ref.options.index(option)
        out.append((position, option.name, value.value))
    return {name: value for _, name, value in sorted(out, key=lambda t: t[0])}


async def checked_variant_options(
    session: AsyncSession,
    parent_id: uuid.UUID,
    options: dict[str, str],
    *,
    own_id: uuid.UUID | None = None,
) -> dict[str, str]:
    """``options`` for a variant of ``parent_id``, in the referential's
    spelling (:func:`canonical_options`), refused when another active
    variant of the parent already has them (``product.variant.duplicate``)."""
    canonical = canonical_options(await load_referential(session), options)
    siblings = (
        await session.exec(
            select(Product).where(
                col(Product.parent_product_id) == parent_id,
                col(Product.is_active).is_(True),
            )
        )
    ).all()
    # Compared whatever the case and spaces: a sibling kept in an older
    # spelling (« noir », left by the migration) is the same variant.
    wanted = _folded(canonical)
    if any(
        v.id != own_id and _folded(v.variant_options or {}) == wanted for v in siblings
    ):
        raise AppError(
            code="product.variant.duplicate",
            status_code=409,
            message="A variant with these options already exists.",
            details={"options": canonical},
        )
    return canonical


def _folded(options: dict[str, str]) -> dict[str, str]:
    return {fold(k): fold(v) for k, v in options.items()}


def ordered_axes(ref: Referential, variants: Iterable[Any]) -> list[str]:
    """The option names the variants use: the referential's first, in its
    order, then any other in first-seen order."""
    seen: list[str] = []
    for variant in variants:
        for key in getattr(variant, "variant_options", None) or {}:
            if key not in seen:
                seen.append(key)
    known = [o.name for o in ref.options if o.name in seen]
    return known + [k for k in seen if k not in known]


def storefront_axes(
    ref: Referential, variants: Iterable[Any], lang: str
) -> list[VariantAxis]:
    """The product page selectors: options and values the variants use, in
    the referential's order and the visitor's language. Text outside the
    referential (written before it) shows as stored, after the rest."""
    variants = list(variants)
    axes: list[VariantAxis] = []
    for key in ordered_axes(ref, variants):
        used: list[str] = []
        for variant in variants:
            text = (getattr(variant, "variant_options", None) or {}).get(key)
            if text is not None and text not in used:
                used.append(text)
        option = next((o for o in ref.options if o.name == key), None)
        if option is None:
            axes.append(
                VariantAxis(
                    key=key,
                    label=key,
                    values=[VariantAxisValue(value=v, label=v) for v in used],
                )
            )
            continue
        known = [v for v in ref.values.get(option.id, []) if v.value in used]
        values = [
            VariantAxisValue(
                value=v.value,
                label=translated_values(
                    v.translations, VARIANT_OPTION_VALUE_FIELDS, lang
                ).get("value")
                or v.value,
                swatch=v.swatch if option.is_color else None,
            )
            for v in known
        ]
        values += [
            VariantAxisValue(value=v, label=v)
            for v in used
            if v not in {k.value for k in known}
        ]
        axes.append(
            VariantAxis(
                key=key,
                label=translated_values(
                    option.translations, VARIANT_OPTION_FIELDS, lang
                ).get("name")
                or option.name,
                is_color=option.is_color,
                values=values,
            )
        )
    return axes


# -- rewriting the variants ----------------------------------------------------


def _duplicate_conflict(parent_id: uuid.UUID) -> AppError:
    return AppError(
        code="variant_option.merge.conflict",
        status_code=409,
        message=(
            "Two variants of the same product would end up with the same options: "
            "change one of them first."
        ),
        details={"product_id": str(parent_id)},
    )


async def rewrite_variants(
    session: AsyncSession,
    transform: Callable[[dict[str, str]], dict[str, str] | None],
) -> int:
    """Apply ``transform`` to every variant's options (retired ones too).

    ``transform`` returns the new options, or ``None`` to leave a variant
    as it is. A name composed from the old options is composed again. Two
    active variants of one product left with the same options refuse the
    whole rewrite (``variant_option.merge.conflict``, with the
    product). Flushes, no commit; returns how many variants changed."""
    variants = list(
        (
            await session.exec(
                select(Product).where(
                    col(Product.parent_product_id).is_not(None),
                    col(Product.variant_options).is_not(None),
                )
            )
        ).all()
    )
    changed: list[tuple[Product, dict[str, str], dict[str, str]]] = []
    for variant in variants:
        before = dict(variant.variant_options or {})
        after = transform(before)
        if after is not None and after != before:
            changed.append((variant, before, after))
    if not changed:
        return 0
    # Only the products whose variants change are checked, and only for a
    # clash a changed variant takes part in: a duplicate elsewhere (left by
    # older data) does not block every rename of the referential.
    changed_ids = {v.id for v, _, _ in changed}
    parent_ids = {v.parent_product_id for v, _, _ in changed}
    final = {v.id: dict(v.variant_options or {}) for v in variants}
    for variant, _, after in changed:
        final[variant.id] = after
    holders: dict[tuple[uuid.UUID, tuple[tuple[str, str], ...]], list[uuid.UUID]] = {}
    for variant in variants:
        parent_id = variant.parent_product_id
        if not variant.is_active or parent_id is None or parent_id not in parent_ids:
            continue
        key = (parent_id, tuple(sorted(final[variant.id].items())))
        holders.setdefault(key, []).append(variant.id)
    for (clashing, _), ids in holders.items():
        if len(ids) > 1 and changed_ids.intersection(ids):
            raise _duplicate_conflict(clashing)
    parents = {
        p.id: p
        for p in (
            await session.exec(select(Product).where(col(Product.id).in_(parent_ids)))
        ).all()
    }
    for variant, before, after in changed:
        parent = parents.get(variant.parent_product_id)  # type: ignore[arg-type]
        if parent is not None and is_composed_name(variant.name, parent.name, before):
            variant.name = variant_display_name(parent.name, after)[:100]
        variant.variant_options = after
        session.add(variant)
    await session.flush()
    return len(changed)


def is_composed_name(
    name: str | None, parent_name: str, options: dict[str, str]
) -> bool:
    """Whether ``name`` is the one composed from the parent's and the
    options (kept 100 characters long), not one the operator wrote."""
    return name == variant_display_name(parent_name, options)[:100]


def rename_key(old: str, new: str) -> Callable[[dict[str, str]], dict[str, str] | None]:
    """Options with ``old`` carry ``new`` instead, at the same place."""

    def transform(options: dict[str, str]) -> dict[str, str] | None:
        if old not in options:
            return None
        return {(new if k == old else k): v for k, v in options.items()}

    return transform


def rename_value(
    key: str, old: str, new: str
) -> Callable[[dict[str, str]], dict[str, str] | None]:
    """Options with ``key = old`` carry ``key = new`` instead."""

    def transform(options: dict[str, str]) -> dict[str, str] | None:
        if options.get(key) != old:
            return None
        return {**options, key: new}

    return transform


def merge_key(
    source: str, target: str, values: dict[str, str]
) -> Callable[[dict[str, str]], dict[str, str] | None]:
    """Options with ``source`` carry ``target`` instead, the value mapped
    through ``values``. A variant holding both keeps the target's value when
    they agree, and refuses the merge otherwise."""

    def transform(options: dict[str, str]) -> dict[str, str] | None:
        if source not in options:
            return None
        value = values.get(options[source], options[source])
        if target in options:
            if fold(options[target]) != fold(value):
                raise AppError(
                    code="variant_option.merge.both",
                    status_code=409,
                    message=(
                        'A variant has both "{source}" and "{target}" with '
                        "different values: change it first."
                    ),
                    details={"source": source, "target": target},
                )
            return {k: v for k, v in options.items() if k != source}
        return {
            (target if k == source else k): (value if k == source else v)
            for k, v in options.items()
        }

    return transform


async def usage_counts(
    session: AsyncSession,
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    """How many variants (retired ones included) store each option name,
    and each (option, value) pair."""
    rows = (
        await session.exec(
            select(Product.variant_options).where(
                col(Product.parent_product_id).is_not(None),
                col(Product.variant_options).is_not(None),
            )
        )
    ).all()
    by_name: dict[str, int] = {}
    by_value: dict[tuple[str, str], int] = {}
    for options in rows:
        for key, value in (options or {}).items():
            by_name[key] = by_name.get(key, 0) + 1
            by_value[(key, value)] = by_value.get((key, value), 0) + 1
    return by_name, by_value


__all__ = [
    "Referential",
    "canonical_options",
    "checked_variant_options",
    "clean",
    "fold",
    "is_composed_name",
    "load_referential",
    "merge_key",
    "ordered_axes",
    "rename_key",
    "register_options",
    "rename_value",
    "rewrite_variants",
    "storefront_axes",
    "usage_counts",
]
