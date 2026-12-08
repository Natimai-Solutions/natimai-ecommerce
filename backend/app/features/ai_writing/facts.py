"""Fact sheets: the only thing the model sees of a product.

A sheet is built on a **whitelist** of fields (identity, category, condition,
supplier and Icecat texts, highlights, characteristics, variants, links…):
never a price, a cost, a margin, a stock or a sale mode. Lines are numbered
``F1…Fn`` (``H1…Hn`` for the facts a human typed, ``C1`` for the shop's
instructions of one request), compact ``label: value``,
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
import unicodedata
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
#: Characters of the shop's instructions for one draft (what the prompt shows).
SHOP_INSTRUCTIONS_MAX = 1000
#: The id the model cites for the shop's instructions of a draft.
SHOP_INSTRUCTIONS_ID = "C1"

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
    #: Page a ``web`` fact was read on (the brand's official website).
    url: str | None = None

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
    #: What the sheet describes: ``product``, ``brand`` or ``brand_highlight``.
    kind: str = "product"
    #: Brand sheet: the products of the brand on sale.
    catalogue_size: int | None = None
    #: The ``W`` lines read on the brand's official website for one request
    #: (kept on the generation, like the ``H`` lines; web_research.py).
    web: list[Fact] = field(default_factory=list)
    #: The shop's instructions for one request (``C1``): written by a person
    #: at the shop, so what they state about the entity is a fact like an
    #: ``H`` line (:func:`add_shop_instructions`).
    shop: list[Fact] = field(default_factory=list)

    @property
    def content_count(self) -> int:
        """Facts beyond the bare identity (the « insufficient data » rule)."""
        return sum(1 for f in self.facts if not f.identity)

    def render(self) -> str:
        return "\n".join(f.render() for f in self.facts)

    def render_human(self) -> str:
        return "\n".join(f.render() for f in self.human)

    def render_web(self) -> str:
        return "\n".join(f.render() for f in self.web)

    @property
    def digest(self) -> str:
        """Fingerprint of the catalogue facts (the H lines typed for one
        request are kept on the generation, not here)."""
        return hashlib.sha256(self.render().encode("utf-8")).hexdigest()[:32]

    def by_id(self) -> dict[str, Fact]:
        return {f.id: f for f in (*self.facts, *self.human, *self.web, *self.shop)}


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

    human = human_fact_lines(data.human_facts)
    suspicious = suspicious or any(looks_like_instructions(h.value) for h in human)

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


def human_fact_lines(raw: str | None) -> list[Fact]:
    """The facts a human typed for one request: one ``H`` line per line,
    neutralised, 2 000 characters at most."""
    human: list[Fact] = []
    for line in (raw or "")[:HUMAN_FACTS_MAX].splitlines():
        text = neutralise(line)
        if text:
            human.append(
                Fact(
                    id=f"H{len(human) + 1}",
                    label="Fait fourni",
                    value=text,
                    source="human",
                )
            )
    return human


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


# --------------------------------------------------------------------------
# Brands and « Notre sélection » (lot 2)
#
# Only the shop's catalogue is known about a brand: its name, its spellings,
# the texts already written, what the shop sells of it (counts, product
# lines, ranges of characteristics, new / refurbished) and a few products.
# Nothing about the brand itself (warranty, after-sales, history) unless a
# person types it as an ``H`` line. Never a price, a cost, a stock, a
# supplier reference or a sale mode.

#: Representative products listed on a brand sheet.
BRAND_SAMPLE_MAX = 8
#: Characteristics summarised as ranges on a brand sheet.
BRAND_SPEC_RANGES_MAX = 12
#: Product lines listed on a brand sheet.
BRAND_LINES_MAX = 10
#: Characters of a highlighted product's summary on a brand sheet.
MINI_TEXT_MAX = 300

_LINE_SPEC = re.compile(r"s[ée]rie|famille|series|family|gamme", re.IGNORECASE)


@dataclass
class ProductMini:
    """A product in a few lines (a brand sheet's « Notre sélection »)."""

    name: str
    category: str | None = None
    condition: str | None = None
    key_specs: list[tuple[str, str]] = field(default_factory=list)
    features: list[str] = field(default_factory=list)
    summary: str | None = None
    #: The current hook of the line (« Notre sélection »).
    label: str | None = None
    pitch: str | None = None


@dataclass
class BrandFactInput:
    """Everything a brand sheet may contain, read from the base (whitelist)."""

    name: str
    aliases: list[str] = field(default_factory=list)
    description: str | None = None
    long_description: str | None = None
    quote_title: str | None = None
    quote_text: str | None = None
    #: Products of the brand on sale.
    product_count: int = 0
    #: ``(category path, count)``, the largest first.
    categories: list[tuple[str, int]] = field(default_factory=list)
    #: Product lines (from the characteristics, else from the names).
    product_lines: list[str] = field(default_factory=list)
    #: ``(label, « 8 Go à 32 Go »)``.
    spec_ranges: list[tuple[str, str]] = field(default_factory=list)
    new_count: int = 0
    refurbished_count: int = 0
    #: One line each: « name — category — key specs ».
    samples: list[str] = field(default_factory=list)
    highlights: list[ProductMini] = field(default_factory=list)
    human_facts: str | None = None


def _mini_line(mini: ProductMini) -> str:
    parts = [mini.name]
    if mini.category:
        parts.append(mini.category)
    if mini.condition == "refurbished":
        parts.append("reconditionné")
    specs = ", ".join(f"{label} {value}" for label, value in mini.key_specs[:4])
    if specs:
        parts.append(specs)
    if mini.features:
        parts.append("points forts : " + " ; ".join(mini.features[:3]))
    if mini.summary:
        parts.append(mini.summary)
    if mini.label:
        parts.append(f"accroche actuelle : {mini.label}")
    if mini.pitch:
        parts.append(f"argument actuel : {mini.pitch}")
    return " — ".join(parts)


def build_brand_facts(data: BrandFactInput) -> FactSheet:
    """The numbered fact sheet of a brand (pure: no database)."""
    facts: list[Fact] = []
    suspicious = False

    def add(label: str, value: Any, **kw: Any) -> None:
        text = neutralise(str(value)) if value not in (None, "") else ""
        if text:
            facts.append(Fact(id=f"F{len(facts) + 1}", label=label, value=text, **kw))

    add("Marque", data.name, identity=True)
    if data.aliases:
        add("Autres graphies", ", ".join(data.aliases), identity=True)
    for column, label, limit in (
        ("description", "Résumé actuel", 500),
        ("long_description", "Texte long actuel", SOURCE_TEXT_MAX),
        ("quote_title", "Titre actuel du bloc devis", 120),
        ("quote_text", "Texte actuel du bloc devis", 300),
    ):
        raw = getattr(data, column)
        if raw:
            suspicious = suspicious or looks_like_instructions(neutralise(raw))
            add(label, neutralise(raw, limit=limit), source="admin", lang="fr")

    add("Produits de la marque en vente", data.product_count or "0")
    for path, count in data.categories:
        add("Produits par catégorie", f"{path} : {count}")
    if data.product_lines:
        add("Gammes", ", ".join(data.product_lines[:BRAND_LINES_MAX]))
    for label, span in data.spec_ranges[:BRAND_SPEC_RANGES_MAX]:
        add(f"Plage — {label}", span)
    if data.product_count:
        add(
            "Neuf / reconditionné",
            f"{data.new_count} neuf(s), {data.refurbished_count} reconditionné(s)",
        )
    for line in data.samples[:BRAND_SAMPLE_MAX]:
        suspicious = suspicious or looks_like_instructions(line)
        add("Produit représentatif", neutralise(line, limit=400), source="catalogue")
    for mini in data.highlights:
        suspicious = suspicious or looks_like_instructions(_mini_line(mini))
        add("Notre sélection", neutralise(_mini_line(mini), limit=600))

    human = human_fact_lines(data.human_facts)
    suspicious = suspicious or any(looks_like_instructions(h.value) for h in human)
    sheet = FactSheet(
        facts=facts,
        human=human,
        has_icecat=False,
        linked=[],
        suspicious=suspicious,
        source_texts=[],
        variant_values=[],
        current={
            "description": data.description,
            "long_description": data.long_description,
            "quote_title": data.quote_title,
            "quote_text": data.quote_text,
        },
        kind="brand",
        catalogue_size=data.product_count,
    )
    for fact in (*facts, *human):
        sheet.index.add(f"{fact.label} {fact.value}")
    return sheet


def build_highlight_facts(
    brand_name: str,
    product_sheet: FactSheet,
    *,
    label: str | None,
    pitch: str | None,
    others: list[str] | None = None,
    human_facts: str | None = None,
) -> FactSheet:
    """The sheet of one « Notre sélection » line: the page's brand, the
    product's own sheet (renumbered after it), the current hook and the
    other lines of the selection (to tell them apart)."""
    facts: list[Fact] = []

    def add(label_: str, value: Any, **kw: Any) -> None:
        text = neutralise(str(value)) if value not in (None, "") else ""
        if text:
            facts.append(Fact(id=f"F{len(facts) + 1}", label=label_, value=text, **kw))

    add("Page de la marque", brand_name, identity=True)
    add("Accroche actuelle", label, source="admin", lang="fr")
    add("Argument actuel", pitch, source="admin", lang="fr")
    for line in others or []:
        add("Autre produit de la sélection", neutralise(line, limit=200))
    for fact in product_sheet.facts:
        if fact.label == "Champs déjà relus par un humain":
            continue
        facts.append(
            Fact(
                id=f"F{len(facts) + 1}",
                label=fact.label,
                value=fact.value,
                source=fact.source,
                lang=fact.lang,
                variant=fact.variant,
                identity=fact.identity,
            )
        )
    human = human_fact_lines(human_facts)
    sheet = FactSheet(
        facts=facts,
        human=human,
        has_icecat=product_sheet.has_icecat,
        linked=list(product_sheet.linked),
        suspicious=product_sheet.suspicious
        or any(looks_like_instructions(h.value) for h in human)
        or looks_like_instructions(f"{label or ''} {pitch or ''}"),
        source_texts=list(product_sheet.source_texts),
        variant_values=list(product_sheet.variant_values),
        current={"label": label, "pitch": pitch},
        kind="brand_highlight",
    )
    for fact in (*facts, *human):
        sheet.index.add(f"{fact.label} {fact.value}")
    return sheet


def _line_from_name(name: str, brand_keys: set[str]) -> str | None:
    """The product line a supplier title names right after the brand
    (« Lenovo ThinkPad E14 » → « ThinkPad »; « HP 250 G10 » → « 250 »)."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[0].lower().strip(",.") in brand_keys:
        words.pop(0)
    if not words:
        return None
    word = words[0].strip(",.()")
    if len(word) < 2 or not re.search(r"[A-Za-z0-9]", word):
        return None
    return word if not word.isupper() or len(word) <= 4 else word.capitalize()


def product_lines(
    names: list[str], line_specs: list[str], brand_keys: set[str]
) -> list[str]:
    """Product lines: the characteristics that name one first, then the word
    most product titles put after the brand (kept when two products or more
    share it)."""
    counts: dict[str, int] = {}
    for value in line_specs:
        key = value.strip()
        if key:
            counts[key] = counts.get(key, 0) + 2
    for name in names:
        line = _line_from_name(name, brand_keys)
        if line:
            counts[line] = counts.get(line, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    return [line for line, n in ranked if n >= 2][:BRAND_LINES_MAX]


def _span(values: list[Decimal], unit: str | None) -> str:
    from app.features.product.services.key_specs import format_numeric

    low, high = min(values), max(values)
    if low == high:
        return format_numeric(low, unit)
    return f"{format_numeric(low, unit)} à {format_numeric(high, unit)}"


async def _brand_products(session: AsyncSession, brand_id: Any) -> list[Product]:
    from app.features.product.crud.product import crud_product

    return list(
        (
            await session.exec(
                select(Product)
                .where(
                    col(Product.brand_id) == brand_id,
                    *crud_product.storefront_conditions(),
                )
                .order_by(col(Product.name), col(Product.id))
            )
        ).all()
    )


async def _spec_ranges(
    session: AsyncSession, product_ids: list[Any]
) -> tuple[list[tuple[str, str]], list[str]]:
    """Ranges of the normalised characteristics shared by two products or
    more, and the values of the « product line » characteristics."""
    from app.features.product.services.spec_projection import (
        get_effective_spec_definitions,
    )

    if not product_ids:
        return [], []
    defs = {str(d.get("key")): d for d in await get_effective_spec_definitions(session)}
    rows = (
        await session.exec(
            select(ProductSpec).where(col(ProductSpec.product_id).in_(product_ids))
        )
    ).all()
    numeric: dict[str, list[Decimal]] = {}
    units: dict[str, str | None] = {}
    texts: dict[str, dict[str, int]] = {}
    lines: list[str] = []
    for row in rows:
        label = str(
            (defs.get(row.spec_key) or {}).get("label_fr")
            or (defs.get(row.spec_key) or {}).get("label")
            or row.spec_key
        )
        if row.value_numeric is not None:
            numeric.setdefault(row.spec_key, []).append(Decimal(row.value_numeric))
            units[row.spec_key] = row.unit
        elif row.value_text:
            bucket = texts.setdefault(row.spec_key, {})
            bucket[row.value_text] = bucket.get(row.value_text, 0) + 1
            if _LINE_SPEC.search(f"{row.spec_key} {label}"):
                lines.append(row.value_text)
    ranges: list[tuple[str, int, str]] = []
    for key, values in numeric.items():
        if len(values) >= 2:
            label = str((defs.get(key) or {}).get("label_fr") or key)
            ranges.append((label, len(values), _span(values, units.get(key))))
    for key, bucket in texts.items():
        total = sum(bucket.values())
        if total >= 2 and not _LINE_SPEC.search(key):
            label = str((defs.get(key) or {}).get("label_fr") or key)
            top = sorted(bucket.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
            ranges.append((label, total, ", ".join(v for v, _ in top)))
    ranges.sort(key=lambda r: (-r[1], r[0].lower()))
    return [(label, span) for label, _n, span in ranges], lines


async def _mini(
    session: AsyncSession, product: Product, category: str | None
) -> ProductMini:
    from app.features.product.services.key_specs import compute_key_specs

    tiles = await compute_key_specs(session, product)
    return ProductMini(
        name=product.name,
        category=category,
        condition=str(getattr(product, "condition", "") or "") or None,
        key_specs=[(t.label, t.value) for t in tiles],
        features=[neutralise(str(f), limit=120) for f in (product.features or [])[:3]],
        summary=neutralise(product.description, limit=MINI_TEXT_MAX) or None,
    )


def _pick_samples(
    products: list[Product], category_of: dict[Any, str | None], limit: int
) -> list[Product]:
    """One product per category in turn, the largest categories first, so
    the sample shows the range of what the shop sells of the brand."""
    by_category: dict[str | None, list[Product]] = {}
    for product in products:
        by_category.setdefault(category_of.get(product.id), []).append(product)
    queues = sorted(by_category.values(), key=lambda q: -len(q))
    picked: list[Product] = []
    while len(picked) < limit and any(queues):
        for queue in queues:
            if queue and len(picked) < limit:
                picked.append(queue.pop(0))
    return picked


async def brand_sheet(
    session: AsyncSession, brand: Any, *, human_facts: str | None = None
) -> FactSheet:
    """Read what the shop's catalogue says about ``brand`` and build its
    sheet (the ``H`` lines typed for this request included)."""
    from app.features.product.models.brand import BrandAlias, BrandHighlight
    from app.features.product.services.category_tree import load_tree, path_titles

    aliases = list(
        (
            await session.exec(
                select(BrandAlias.alias)
                .where(col(BrandAlias.brand_id) == brand.id)
                .order_by(col(BrandAlias.alias))
            )
        ).all()
    )
    products = await _brand_products(session, brand.id)
    tree = await load_tree(session)
    category_of: dict[Any, str | None] = {}
    counts: dict[str, int] = {}
    for product in products:
        path = (
            " > ".join(path_titles(tree, product.category_id)[-2:])
            if product.category_id is not None
            else None
        )
        category_of[product.id] = path
        if path:
            counts[path] = counts.get(path, 0) + 1
    ranges, line_values = await _spec_ranges(session, [p.id for p in products])
    keys = {brand.name.lower(), *(a.lower() for a in aliases)}
    keys |= {k for name in list(keys) for k in name.split()}
    samples = [
        _mini_line(await _mini(session, p, category_of.get(p.id)))
        for p in _pick_samples(products, category_of, BRAND_SAMPLE_MAX)
    ]
    highlights: list[ProductMini] = []
    rows = (
        await session.exec(
            select(BrandHighlight, Product)
            .join(Product, col(Product.id) == col(BrandHighlight.product_id))
            .where(col(BrandHighlight.brand_id) == brand.id)
            .order_by(col(BrandHighlight.position))
        )
    ).all()
    for row, product in rows:
        path = (
            " > ".join(path_titles(tree, product.category_id)[-2:])
            if product.category_id is not None
            else None
        )
        mini = await _mini(session, product, path)
        mini.label, mini.pitch = row.label, row.pitch
        highlights.append(mini)
    refurbished = sum(
        1 for p in products if str(getattr(p, "condition", "")) == "refurbished"
    )
    return build_brand_facts(
        BrandFactInput(
            name=brand.name,
            aliases=aliases,
            description=brand.description,
            long_description=brand.long_description,
            quote_title=brand.quote_title,
            quote_text=brand.quote_text,
            product_count=len(products),
            categories=sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])),
            product_lines=product_lines([p.name for p in products], line_values, keys),
            spec_ranges=ranges,
            new_count=len(products) - refurbished,
            refurbished_count=refurbished,
            samples=samples,
            highlights=highlights,
            human_facts=human_facts,
        )
    )


async def highlight_sheet(
    session: AsyncSession, highlight: Any, *, human_facts: str | None = None
) -> FactSheet:
    """The sheet of one « Notre sélection » line (``brand_highlights`` row)."""
    from app.features.product.models.brand import Brand, BrandHighlight

    brand = await session.get(Brand, highlight.brand_id)
    product = await session.get(Product, highlight.product_id)
    if brand is None or product is None:
        raise LookupError("highlight without its brand or product")
    others = (
        await session.exec(
            select(BrandHighlight, Product)
            .join(Product, col(Product.id) == col(BrandHighlight.product_id))
            .where(
                col(BrandHighlight.brand_id) == brand.id,
                col(BrandHighlight.id) != highlight.id,
            )
            .order_by(col(BrandHighlight.position))
        )
    ).all()
    return build_highlight_facts(
        brand.name,
        await load_product_facts(session, product),
        label=highlight.label,
        pitch=highlight.pitch,
        others=[
            " — ".join(x for x in (other.name, row.label) if x) for row, other in others
        ],
        human_facts=human_facts,
    )


def cited_facts(sheet: FactSheet, ids: Iterable[str]) -> list[Fact]:
    """The facts behind ``ids`` (unknown ids skipped), in sheet order."""
    wanted = {str(i).upper() for i in ids}
    return [
        f
        for f in (*sheet.facts, *sheet.human, *sheet.web, *sheet.shop)
        if f.id in wanted
    ]


def add_shop_instructions(sheet: FactSheet, instructions: str | None) -> FactSheet:
    """``sheet`` with the shop's instructions of one request as the ``C1``
    line: indexed for the checker, so a compatibility, a number or a
    reference the shop gives in them is « in the facts »."""
    text = neutralise((instructions or "").strip()[:SHOP_INSTRUCTIONS_MAX])
    if not text:
        return sheet
    fact = Fact(
        id=SHOP_INSTRUCTIONS_ID,
        label="Consignes de la boutique",
        value=text,
        source="shop",
    )
    sheet.shop = [fact]
    sheet.index.add(fact.value)
    return sheet


#: How a « missing » note may name operating systems.
_OS_NAMES = re.compile(
    r"\bsyst[eè]mes?\s+d[’'\s]\s*exploitation\b|\boperating\s+systems?\b",
    re.IGNORECASE,
)
#: Words of a « missing » note that say nothing of its subject.
_MISSING_FILLER = frozenset(
    {
        "a",
        "au",
        "aux",
        "avec",
        "d",
        "de",
        "des",
        "detail",
        "du",
        "en",
        "et",
        "exact",
        "exacte",
        "information",
        "l",
        "la",
        "le",
        "les",
        "list",
        "liste",
        "of",
        "ou",
        "par",
        "pour",
        "precis",
        "precise",
        "precision",
        "sur",
        "the",
        "un",
        "une",
    }
)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


#: Naming one of these is naming an operating system (« os »).
_OS_STEMS = frozenset(
    {"window", "maco", "linu", "android", "ios", "chromeo", "ipado", "ubuntu"}
)


def _stem(word: str) -> str:
    if word.startswith("compatib"):
        return "compatible"
    return word[:-1] if len(word) > 3 and word[-1] in "sx" else word


def _stems(text: str) -> set[str]:
    """The words of ``text``, accents and plural marks dropped (« systèmes
    d'exploitation » counts as « os », « compatibilité » as « compatible »)."""
    words = re.findall(r"[a-z0-9]+", _fold(_OS_NAMES.sub(" os ", text)))
    return {_stem(w) for w in words if w not in _MISSING_FILLER}


#: A segment of the shop's instructions: a line, or a sentence of one.
_SEGMENT_END = re.compile(r"[\n;]|\.(?:\s|$)")
#: A segment carries a value: a number, a « label : value » pair.
_VALUE = re.compile(r"\d|:\s*\S")


def _instruction_stems(text: str) -> set[str]:
    """The words of the instruction segments that give a value. Naming a
    topic (« parlez de l'autonomie », « ne parlez pas du poids ») does not
    answer a « missing » note about it; « Poids : 1,6 kg », « garantie
    2 ans » or « fonctionne sous Windows 11 » does."""
    given: set[str] = set()
    for segment in _SEGMENT_END.split(text):
        stems = _stems(segment)
        if _VALUE.search(segment) or stems & _OS_STEMS:
            given |= stems
    return given


def provided_by_shop(sheet: FactSheet, missing: Iterable[str]) -> list[str]:
    """The « missing » notes the shop has in fact provided for this request:
    every word of the note is in its ``H`` lines, or in a segment of its
    instructions that gives a value (« liste des OS compatibles » when the
    instructions list them)."""
    given: set[str] = set()
    for fact in sheet.human:
        given |= _stems(fact.value)
    for fact in sheet.shop:
        given |= _instruction_stems(fact.value)
    if not given:
        return []
    if given & _OS_STEMS:
        given.add("os")
    out = []
    for note in missing:
        words = _stems(note)
        if words and words <= given:
            out.append(note)
    return out


__all__ = [
    "BrandFactInput",
    "ProductMini",
    "SHOP_INSTRUCTIONS_ID",
    "SHOP_INSTRUCTIONS_MAX",
    "add_shop_instructions",
    "brand_sheet",
    "build_brand_facts",
    "build_highlight_facts",
    "highlight_sheet",
    "human_fact_lines",
    "product_lines",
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
    "provided_by_shop",
    "references",
]
