"""Fact sheets: the only thing the model sees of a product.

A sheet is built on a **whitelist** of fields (identity, category, condition,
supplier and Icecat texts, highlights, characteristics, variants, links…):
never a price, a cost, a margin, a stock or a sale mode. Lines are numbered
``F1…Fn`` (``H1…Hn`` for the facts a human typed), compact ``label: value``,
in a deterministic order; the model cites the ids it uses and the checker
(:mod:`.validate`) compares the draft with the normalised index of the values.

Supplier and Icecat texts are untrusted data: angle brackets are neutralised
and a text that reads like instructions to a model raises the
``source_suspicious`` warning.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.product import Product
from app.features.product.models.product_link import ProductLink
from app.features.product.models.product_spec import ProductSpec

#: Characters kept from one Icecat / supplier text.
SOURCE_TEXT_MAX = 1500
#: Lines kept from ``technical_specifications``.
TECH_SPECS_MAX = 120
#: Characters of the facts a human types for one request.
HUMAN_FACTS_MAX = 2000

#: Characteristic groups / names that are not product facts (logistics,
#: packaging, classification codes, certificates).
_TECH_EXCLUDED = re.compile(
    r"unspsc|emballage|packag|logisti|palette|pallet|carton|certificat|"
    r"certification|conformit|douan|customs|code\s+du\s+système|hs\s*code|"
    r"\bprix\b|\bprice\b|tarif",
    re.IGNORECASE,
)
#: A source text that talks to a model.
#: (Phrases, not single words: « Operating System » or « Google Assistant »
#: are product facts.)
_SUSPICIOUS = re.compile(
    r"\b(?:ignore[sz]?|disregard|oubliez|forget)\b[^.\n]{0,40}?"
    r"\b(?:instructions?|consignes?|previous|pr[ée]c[ée]dentes?|above|"
    r"ci-dessus|rules?|r[èe]gles?)\b"
    r"|\bsystem\s+prompt\b|\bprompt\s+syst[eè]me\b"
    r"|\byou\s+are\s+(?:now\s+)?(?:an?\s+|the\s+)?(?:ai|assistant|chatbot|"
    r"language\s+model)\b"
    r"|\bas\s+an\s+ai\b|\btu\s+es\s+(?:un|une)\s+(?:ia|assistant)",
    re.IGNORECASE,
)
_TAG = re.compile(r"<[^>]*>")
_SPACES = re.compile(r"\s+")


def neutralise(text: str | None, *, limit: int | None = None) -> str:
    """A source text as one safe line: HTML dropped, entities decoded,
    angle brackets replaced, whitespace collapsed, cut at ``limit``."""
    if not text:
        return ""
    value = _TAG.sub(" ", str(text))
    value = html.unescape(value)
    value = value.replace("<", "‹").replace(">", "›")
    value = _SPACES.sub(" ", value).strip()
    if limit is not None and len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def looks_like_instructions(text: str | None) -> bool:
    return bool(text and _SUSPICIOUS.search(text))


# --------------------------------------------------------------------------
# Normalised index of the values (what the checker compares against)

_NUMBER_UNIT = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(go|gb|to|tb|mo|mb|ko|kb|ghz|mhz|hz|w|wh|mah|v|"
    r"mm|cm|m|kg|g|ms|ns|dpi|ppm|bits?|cores?|c[œo]urs?|threads?|"
    r"pouces?|inch(?:es)?|po|″|\"|''|%|mp|mpx|ips|nits?|cd/m²|rpm|tr/min|"
    r"gbit/s|mbit/s|gb/s|mb/s|gbps|mbps|go/s|mo/s|w?h|ans?|mois|ports?|k)\b",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)(?![\w.])")
_REFERENCE = re.compile(
    r"\b(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]{2,}\b"
)

_UNIT_ALIASES = {
    "go": "gb",
    "to": "tb",
    "mo": "mb",
    "ko": "kb",
    "pouce": "in",
    "pouces": "in",
    "inch": "in",
    "inches": "in",
    "po": "in",
    "″": "in",
    '"': "in",
    "''": "in",
    "go/s": "gb/s",
    "mo/s": "mb/s",
    "cœur": "core",
    "cœurs": "core",
    "coeur": "core",
    "coeurs": "core",
    "cores": "core",
    "threads": "thread",
    "nit": "nits",
    "an": "ans",
    "bit": "bits",
}


def norm_number(raw: str) -> str:
    """``15,6`` → ``15.6``; ``16.0`` → ``16``."""
    text = raw.replace(",", ".")
    try:
        value = Decimal(text)
    except ArithmeticError:
        return text
    return format(value.normalize(), "f")


def norm_unit(raw: str) -> str:
    unit = raw.lower()
    return _UNIT_ALIASES.get(unit, unit)


def norm_reference(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", raw.upper())


def numbers_with_units(text: str) -> list[tuple[str, str, str]]:
    """``(number, unit, as written)`` for every « number + unit » of ``text``."""
    return [
        (norm_number(m.group(1)), norm_unit(m.group(2)), m.group(0))
        for m in _NUMBER_UNIT.finditer(text or "")
    ]


def references(text: str) -> list[str]:
    """Alphanumeric references (letters and digits mixed: MPN, model codes)."""
    return [m.group(0) for m in _REFERENCE.finditer(text or "")]


@dataclass
class FactIndex:
    """What the facts say, normalised for the checker."""

    numbers: set[str] = field(default_factory=set)
    number_units: set[tuple[str, str]] = field(default_factory=set)
    references: set[str] = field(default_factory=set)
    #: Lower-cased words of the facts (brands, compatibilities…).
    text: str = ""

    def add(self, value: str) -> None:
        for number, unit, _ in numbers_with_units(value):
            self.number_units.add((number, unit))
            self.numbers.add(number)
        for match in _NUMBER.finditer(value):
            self.numbers.add(norm_number(match.group(1)))
        for ref in references(value):
            self.references.add(norm_reference(ref))
        # « 16 Go RAM » and « 16Go » are the same fact.
        self.text += " " + value.lower()


# --------------------------------------------------------------------------
# The sheet


@dataclass(frozen=True)
class Fact:
    id: str
    label: str
    value: str
    #: ``supplier`` / ``icecat`` / ``admin`` / ``catalogue`` / ``human``.
    source: str = "catalogue"
    #: Language of a text (``en`` for supplier texts, ``fr`` for Icecat).
    lang: str | None = None
    #: The value belongs to one variant only.
    variant: bool = False
    #: Identity line (name, brand, MPN…): not counted as content.
    identity: bool = False

    def render(self) -> str:
        tags = [self.source]
        if self.lang:
            tags.append(self.lang)
        if self.variant:
            tags.append("variant-only")
        return f"{self.id} [{', '.join(tags)}] {self.label}: {self.value}"


@dataclass
class FactSheet:
    facts: list[Fact]
    human: list[Fact]
    has_icecat: bool
    #: Names (and MPN) of the linked products: the only admitted compatibilities.
    linked: list[str]
    #: A source text reads like instructions to a model.
    suspicious: bool
    #: The Icecat texts, for the « too close to the source » check.
    source_texts: list[str]
    #: The variant-only values (``variant_specific`` warning).
    variant_values: list[str]
    #: Current values of the draft fields (conflict detection).
    current: dict[str, Any]
    index: FactIndex = field(default_factory=FactIndex)

    @property
    def content_count(self) -> int:
        """Facts beyond the bare identity (the « insufficient data » rule)."""
        return sum(1 for f in self.facts if not f.identity)

    def render(self) -> str:
        return "\n".join(f.render() for f in self.facts)

    def render_human(self) -> str:
        return "\n".join(f.render() for f in self.human)

    @property
    def digest(self) -> str:
        """Fingerprint of the catalogue facts (the H lines typed for one
        request are kept on the generation, not here)."""
        return hashlib.sha256(self.render().encode("utf-8")).hexdigest()[:32]

    def by_id(self) -> dict[str, Fact]:
        return {f.id: f for f in (*self.facts, *self.human)}


@dataclass
class ProductFactInput:
    """Everything the sheet may contain, read from the base (whitelist)."""

    product: Product
    category_path: list[str] = field(default_factory=list)
    key_specs: list[tuple[str, str]] = field(default_factory=list)
    specs: list[tuple[str, str]] = field(default_factory=list)
    #: ``(name, mpn, kind)`` of the linked products.
    links: list[tuple[str, str | None, str]] = field(default_factory=list)
    #: Variant option names and, per variant, its options.
    variant_axes: list[str] = field(default_factory=list)
    variant_options: list[dict[str, str]] = field(default_factory=list)
    human_facts: str | None = None


def _text_source(product: Product, column: str) -> tuple[str, str | None]:
    """Who wrote the current text of ``column``, and in which language."""
    if column in (product.overridden_fields or []):
        return "admin", "fr"
    if product.is_enriched and column in {"description", "long_description"}:
        return "icecat", "fr"
    if product.is_supplier_managed:
        return "supplier", "en"
    return "admin", "fr"


def _fmt_number(value: Any) -> str:
    if value is None:
        return ""
    try:
        number = Decimal(str(value)).normalize()
    except ArithmeticError:
        return str(value)
    text = format(number, "f")
    return text.replace(".", ",")


def build_product_facts(data: ProductFactInput) -> FactSheet:
    """The numbered fact sheet of a product (pure: no database)."""
    p = data.product
    facts: list[Fact] = []
    source_texts: list[str] = []
    variant_values: list[str] = []
    suspicious = False

    def add(label: str, value: Any, **kw: Any) -> None:
        text = neutralise(str(value)) if value not in (None, "") else ""
        if text:
            facts.append(Fact(id=f"F{len(facts) + 1}", label=label, value=text, **kw))

    # Identity
    source, lang = _text_source(p, "name")
    add("Titre actuel", p.name, source=source, lang=lang, identity=True)
    add("Marque", p.manufacturer, identity=True)
    add("Référence fabricant (MPN)", p.vendor_part_number, identity=True)
    add("EAN", p.ean, identity=True)
    if data.category_path:
        add("Catégorie", " > ".join(data.category_path), identity=True)
    supplier_cat = " > ".join(
        x for x in (p.supplier_category, p.supplier_subcategory) if x
    )
    add("Catégorie fournisseur", supplier_cat, source="supplier", identity=True)

    # Condition
    condition = str(getattr(p, "condition", "") or "")
    if condition == "refurbished":
        add("État", "reconditionné")
        add("Grade de reconditionnement", p.condition_grade)
        if p.battery_health_pct is not None:
            add("Santé de la batterie", f"{p.battery_health_pct} %")
        add("Licence du système", p.os_licence)
    else:
        add("État", "neuf")
    if p.warranty_months:
        add("Garantie", f"{p.warranty_months} mois")

    # Texts
    for column, label, limit in (
        ("description", "Texte court actuel", 500),
        ("long_description", "Texte long actuel", SOURCE_TEXT_MAX),
    ):
        raw = getattr(p, column, None)
        if not raw:
            continue
        source, lang = _text_source(p, column)
        suspicious = suspicious or looks_like_instructions(neutralise(raw))
        text = neutralise(raw, limit=limit)
        add(label, text, source=source, lang=lang)
        if source == "icecat":
            source_texts.append(neutralise(raw))
    for bullet in (p.features or [])[:12]:
        suspicious = suspicious or looks_like_instructions(str(bullet))
        add("Point fort", neutralise(str(bullet), limit=300), source="icecat")

    # Characteristics
    seen: set[tuple[str, str]] = set()
    for label, value in data.key_specs:
        seen.add((label.lower(), value.lower()))
        add(label, value)
    for label, value in data.specs:
        if (label.lower(), value.lower()) in seen:
            continue
        seen.add((label.lower(), value.lower()))
        add(label, value)
    kept = 0
    for row in p.technical_specifications or []:
        if kept >= TECH_SPECS_MAX or not isinstance(row, dict):
            break
        group = str(row.get("group") or "").strip()
        name = str(row.get("name") or row.get("label") or "").strip()
        value = str(row.get("value") or row.get("presentation_value") or "").strip()
        unit = str(row.get("unit") or "").strip()
        if not name or not value or _TECH_EXCLUDED.search(f"{group} {name}"):
            continue
        shown = f"{value} {unit}".strip() if unit and unit not in value else value
        label = f"{group} / {name}" if group else name
        if (name.lower(), shown.lower()) in seen:
            continue
        seen.add((name.lower(), shown.lower()))
        add(label, shown, source="icecat")
        kept += 1

    # Physical
    if p.weight:
        add("Poids", f"{_fmt_number(p.weight)} kg")
    dims = [p.dimensions_length, p.dimensions_width, p.dimensions_height]
    if all(d for d in dims):
        add("Dimensions (L × l × h)", " × ".join(_fmt_number(d) for d in dims) + " cm")
    add("Date de sortie", p.release_date)

    # Variants (texts are written for the parent: variant values are marked)
    if data.variant_axes:
        add("Options proposées", ", ".join(data.variant_axes))
    for options in data.variant_options:
        if not options:
            continue
        text = ", ".join(f"{k} = {v}" for k, v in options.items())
        add("Variante", text, variant=True)
        variant_values.extend(str(v) for v in options.values() if v)
    if p.variant_options:
        text = ", ".join(f"{k} = {v}" for k, v in p.variant_options.items())
        add("Option de cette déclinaison", text, variant=True)
        variant_values.extend(str(v) for v in p.variant_options.values() if v)

    # Links: the only admitted source of a compatibility
    linked: list[str] = []
    for name, mpn, kind in data.links:
        label = "Accessoire lié" if kind == "accessory" else "Alternative liée"
        add(label, f"{name} ({mpn})" if mpn else name)
        linked.append(name)
        if mpn:
            linked.append(mpn)

    locked = sorted(
        set(p.overridden_fields or [])
        & {
            "name",
            "description",
            "long_description",
            "features",
            "seo_title",
            "seo_description",
        }
    )
    if locked:
        add("Champs déjà relus par un humain", ", ".join(locked), identity=True)

    # Facts typed by a human for this request
    human: list[Fact] = []
    for line in (data.human_facts or "")[:HUMAN_FACTS_MAX].splitlines():
        text = neutralise(line)
        if text:
            suspicious = suspicious or looks_like_instructions(text)
            human.append(
                Fact(
                    id=f"H{len(human) + 1}",
                    label="Fait fourni",
                    value=text,
                    source="human",
                )
            )

    sheet = FactSheet(
        facts=facts,
        human=human,
        has_icecat=bool(p.is_enriched),
        linked=linked,
        suspicious=suspicious,
        source_texts=source_texts,
        variant_values=variant_values,
        current={
            "name": p.name,
            "description": p.description,
            "long_description": p.long_description,
            "features": list(p.features or []),
            "seo_title": getattr(p, "seo_title", None),
            "seo_description": getattr(p, "seo_description", None),
        },
    )
    for fact in (*facts, *human):
        sheet.index.add(f"{fact.label} {fact.value}")
    return sheet


# --------------------------------------------------------------------------
# Reading the base


async def _spec_rows(
    session: AsyncSession, product: Product
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    from app.features.product.services.key_specs import (
        compute_key_specs,
        format_numeric,
    )
    from app.features.product.services.spec_projection import (
        get_effective_spec_definitions,
    )

    key = [(s.label, s.value) for s in await compute_key_specs(session, product)]
    defs = {
        str(d.get("key")): str(d.get("label_fr") or d.get("label") or d.get("key"))
        for d in await get_effective_spec_definitions(session)
    }
    rows = (
        await session.exec(
            select(ProductSpec)
            .where(ProductSpec.product_id == product.id)
            .order_by(col(ProductSpec.spec_key))
        )
    ).all()
    specs: list[tuple[str, str]] = []
    for row in rows:
        if row.value_numeric is not None:
            value = format_numeric(row.value_numeric, row.unit)
        else:
            value = str(row.value_text or "")
        if value:
            specs.append((defs.get(row.spec_key, row.spec_key), value))
    return key, specs


async def _links(
    session: AsyncSession, product: Product
) -> list[tuple[str, str | None, str]]:
    rows = (
        await session.exec(
            select(ProductLink, Product)
            .join(Product, col(Product.id) == col(ProductLink.linked_product_id))
            .where(ProductLink.product_id == product.id)
            .order_by(col(ProductLink.position))
        )
    ).all()
    return [
        (linked.name, linked.vendor_part_number, link.kind) for link, linked in rows
    ]


async def load_product_facts(
    session: AsyncSession, product: Product, *, human_facts: str | None = None
) -> FactSheet:
    """Read the whitelisted data of ``product`` and build its sheet."""
    from app.features.product.services.category_tree import load_tree, path_titles
    from app.features.product.services.variants import list_variants, option_axes

    path: list[str] = []
    if product.category_id is not None:
        path = path_titles(await load_tree(session), product.category_id)
    key, specs = await _spec_rows(session, product)
    variants: list[Product] = []
    if product.has_variants:
        variants = await list_variants(session, product.id)
    return build_product_facts(
        ProductFactInput(
            product=product,
            category_path=path,
            key_specs=key,
            specs=specs,
            links=await _links(session, product),
            variant_axes=option_axes(variants),
            variant_options=[dict(v.variant_options or {}) for v in variants],
            human_facts=human_facts,
        )
    )


def cited_facts(sheet: FactSheet, ids: Iterable[str]) -> list[Fact]:
    """The facts behind ``ids`` (unknown ids skipped), in sheet order."""
    wanted = {str(i).upper() for i in ids}
    return [f for f in (*sheet.facts, *sheet.human) if f.id in wanted]


__all__ = [
    "Fact",
    "FactIndex",
    "FactSheet",
    "ProductFactInput",
    "build_product_facts",
    "cited_facts",
    "load_product_facts",
    "looks_like_instructions",
    "neutralise",
    "norm_number",
    "norm_reference",
    "norm_unit",
    "numbers_with_units",
    "references",
]
