"""Structured outputs asked of the model, and the API schemas of the drafts.

The output models carry **no** length constraint: the SDK would validate them
on the response and a sheet one character too long would be lost (and the
server does not enforce ``maxLength`` anyway). The limits are told to the
model in the field descriptions and checked again by :mod:`.validate`
(blocking: the field cannot be accepted until it is shortened).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, create_model, model_validator

from app.features.ai_writing.registry import FieldSpec
from app.features.ai_writing.selection import BatchSelection

#: Column limits of the product fields a draft may propose (and of their
#: translation: ``long_description`` has none there).
PRODUCT_FIELD_LIMITS: dict[str, int] = {
    "name": 100,
    "description": 500,
    "seo_title": 70,
    "seo_description": 160,
}
#: Highlights (``features``): how many lines and how long each.
FEATURES_MIN, FEATURES_MAX, FEATURE_MAX_LENGTH = 3, 6, 120
#: The fields of a product draft, in display order (lot 6: the registry's
#: field specs; ``long_description`` is checked at 20 000 characters, the
#: limit its name carried since lot 2).
PRODUCT_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("name", 100, single_line=True, forced=True),
    FieldSpec("description", 500, forced=True),
    FieldSpec("long_description", 20000, html=True),
    FieldSpec(
        "features",
        FEATURE_MAX_LENGTH,
        list_=True,
        min_items=FEATURES_MIN,
        max_items=FEATURES_MAX,
    ),
    FieldSpec("seo_title", 70, single_line=True),
    FieldSpec("seo_description", 160),
)
PRODUCT_DRAFT_FIELDS: tuple[str, ...] = tuple(f.name for f in PRODUCT_FIELD_SPECS)
#: What a forced call on thin data may propose (title and summary only).
FORCED_FIELDS: tuple[str, ...] = tuple(f.name for f in PRODUCT_FIELD_SPECS if f.forced)

#: The fields of a brand draft (``brands``, lot 2), in display order.
BRAND_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("description", 500, forced=True),
    FieldSpec("long_description", 20000, html=True),
    FieldSpec("quote_title", 120, single_line=True),
    FieldSpec("quote_text", 300),
)
#: Column limits of the brand fields.
BRAND_FIELD_LIMITS: dict[str, int] = {
    f.name: f.limit for f in BRAND_FIELD_SPECS if f.limit is not None
}
BRAND_DRAFT_FIELDS: tuple[str, ...] = tuple(f.name for f in BRAND_FIELD_SPECS)
#: What a forced call on a brand without data may propose (summary only).
BRAND_FORCED_FIELDS: tuple[str, ...] = tuple(
    f.name for f in BRAND_FIELD_SPECS if f.forced
)
#: A « Notre sélection » line (``brand_highlights``).
HIGHLIGHT_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("label", 60, single_line=True),
    FieldSpec("pitch", 240),
)
HIGHLIGHT_FIELD_LIMITS: dict[str, int] = {
    f.name: f.limit for f in HIGHLIGHT_FIELD_SPECS if f.limit is not None
}
HIGHLIGHT_DRAFT_FIELDS: tuple[str, ...] = tuple(f.name for f in HIGHLIGHT_FIELD_SPECS)

#: Every length the checker enforces when no field spec is given, by field
#: name (a derived view of the specs of lots 1-2: ``description`` is 500 for
#: a product and a brand). Lot 6 passes the adapter's spec instead.
FIELD_LIMITS: dict[str, int] = {}
for _spec in (*PRODUCT_FIELD_SPECS, *BRAND_FIELD_SPECS, *HIGHLIGHT_FIELD_SPECS):
    if _spec.limit is not None and not _spec.list_:
        FIELD_LIMITS.setdefault(_spec.name, _spec.limit)
#: The fields a draft may carry, per entity type (a derived view).
DRAFT_FIELDS: dict[str, tuple[str, ...]] = {
    "product": PRODUCT_DRAFT_FIELDS,
    "brand": BRAND_DRAFT_FIELDS,
    "brand_highlight": HIGHLIGHT_DRAFT_FIELDS,
}

#: The texts of a blog article (the blog assist's fields, lot 5).
BLOG_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("title", 200, single_line=True),
    FieldSpec("excerpt", 300),
    FieldSpec("body_html", html=True),
    FieldSpec("seo_title", 70, single_line=True),
    FieldSpec("seo_description", 160),
)
#: Column limits of a blog article's texts (and of their translation).
BLOG_FIELD_LIMITS: dict[str, int] = {
    f.name: f.limit for f in BLOG_FIELD_SPECS if f.limit is not None
}
#: A translated « product cited by the article » label (``blog_post_products``).
BLOG_PRODUCT_LABEL_MAX = 80
#: A translated highlight line as stored (``clean_features``).
TRANSLATED_FEATURE_MAX_LENGTH = 300
#: Column limits of a translation, per entity type (the source columns').
TRANSLATION_LIMITS: dict[str, dict[str, int]] = {
    "product": PRODUCT_FIELD_LIMITS,
    "brand": BRAND_FIELD_LIMITS,
    "brand_highlight": HIGHLIGHT_FIELD_LIMITS,
    "blog_post": BLOG_FIELD_LIMITS,
}


class ProductFactsUsed(BaseModel):
    """For each field, the fact ids (``F3``, ``H1``, ``C1``) it relies on."""

    name: list[str] = Field(description="Fact ids used by the title.")
    description: list[str] = Field(description="Fact ids used by the summary.")
    long_description: list[str] = Field(
        description="Fact ids used by the long description."
    )
    features: list[str] = Field(description="Fact ids used by the highlights.")
    seo_title: list[str] = Field(description="Fact ids used by the SEO title.")
    seo_description: list[str] = Field(
        description="Fact ids used by the SEO description."
    )


class ProductCopy(BaseModel):
    """A product sheet draft (French unless told otherwise)."""

    insufficient_data: bool = Field(
        description=(
            "True when the facts are too thin to write a useful sheet; the "
            "text fields may then be empty."
        )
    )
    name: str = Field(
        description=(
            "Clean product title, at most 100 characters: brand, product "
            "line, model and the 2-3 defining specs found in the facts."
        )
    )
    description: str = Field(
        description="Plain-text summary, 1-3 sentences, at most 500 characters."
    )
    long_description_html: str = Field(
        description=(
            "Long description in HTML (p, h2, h3, ul, li, strong, em only; no "
            "link, no h1), 120-350 words. Empty string when not asked."
        )
    )
    features: list[str] = Field(
        description=(
            "3 to 6 highlights, plain text, at most 120 characters each. "
            "Empty list when not asked."
        )
    )
    seo_title: str = Field(
        description="Title for search engines, at most 70 characters. Empty when not asked."
    )
    seo_description: str = Field(
        description="Meta description, at most 160 characters. Empty when not asked."
    )
    facts_used: ProductFactsUsed
    missing_facts: list[str] = Field(
        description=(
            "Notes for the shop, never shown to customers: facts a buyer "
            "would need that neither the fact sheet, the H lines nor the "
            "shop's instructions give (short French phrases, e.g. « garantie "
            "constructeur », « poids »). Never something the shop gave."
        )
    )

    def draft_fields(self) -> dict[str, Any]:
        """The proposal keyed by product column (empty values dropped)."""
        raw: dict[str, Any] = {
            "name": self.name.strip(),
            "description": self.description.strip(),
            "long_description": self.long_description_html.strip(),
            "features": [f.strip() for f in self.features if f and f.strip()],
            "seo_title": self.seo_title.strip(),
            "seo_description": self.seo_description.strip(),
        }
        return {k: v for k, v in raw.items() if v}

    def facts_by_field(self) -> dict[str, list[str]]:
        return {
            field: [str(x).strip().upper() for x in ids if str(x).strip()]
            for field, ids in self.facts_used.model_dump().items()
        }


def _ids(values: list[str]) -> list[str]:
    return [str(x).strip().upper() for x in values if str(x).strip()]


class BrandFactsUsed(BaseModel):
    """For each field, the fact ids (``F3``, ``H1``, ``C1``) it relies on."""

    description: list[str] = Field(description="Fact ids used by the summary.")
    long_description: list[str] = Field(
        description="Fact ids used by the page's long text."
    )
    quote_title: list[str] = Field(description="Fact ids used by the quote title.")
    quote_text: list[str] = Field(description="Fact ids used by the quote text.")


class BrandCopy(BaseModel):
    """A brand sheet draft: the summary, the page's long text and the quote
    block (French unless told otherwise)."""

    description: str = Field(
        description="Plain-text summary of the brand at the shop, at most 500 characters."
    )
    long_description_html: str = Field(
        description=(
            "The brand page's long text in HTML (p, h2, h3, ul, li, strong, em "
            "only; no link, no h1), 150-400 words."
        )
    )
    quote_title: str = Field(
        description="Title of the page's quote block, at most 120 characters."
    )
    quote_text: str = Field(
        description="Text of the page's quote block, at most 300 characters."
    )
    facts_used: BrandFactsUsed
    missing_facts: list[str] = Field(
        description=(
            "Notes for the shop, never shown to customers: facts the page "
            "would need that neither the fact sheet, the H lines nor the "
            "shop's instructions give (short French phrases, e.g. « garantie "
            "constructeur », « SAV local »). Never something the shop gave."
        )
    )

    def draft_fields(self) -> dict[str, Any]:
        """The proposal keyed by brand column (empty values dropped)."""
        raw: dict[str, Any] = {
            "description": self.description.strip(),
            "long_description": self.long_description_html.strip(),
            "quote_title": self.quote_title.strip(),
            "quote_text": self.quote_text.strip(),
        }
        return {k: v for k, v in raw.items() if v}

    def facts_by_field(self) -> dict[str, list[str]]:
        return {field: _ids(ids) for field, ids in self.facts_used.model_dump().items()}


class HighlightFactsUsed(BaseModel):
    label: list[str] = Field(description="Fact ids used by the label.")
    pitch: list[str] = Field(description="Fact ids used by the pitch.")


class HighlightCopy(BaseModel):
    """The hook of one product of « Notre sélection »."""

    label: str = Field(
        description=(
            "Who the product is for, at most 60 characters "
            "(« TPE, 5 postes », « Étudiants, usage nomade »)."
        )
    )
    pitch: str = Field(
        description="Why this product, 1-2 sentences, at most 240 characters."
    )
    facts_used: HighlightFactsUsed
    missing_facts: list[str] = Field(
        description=(
            "Notes for the shop: facts the hook would need that neither the "
            "fact sheet, the H lines nor the shop's instructions give (short "
            "French phrases)."
        )
    )

    def draft_fields(self) -> dict[str, Any]:
        raw = {"label": self.label.strip(), "pitch": self.pitch.strip()}
        return {k: v for k, v in raw.items() if v}

    def facts_by_field(self) -> dict[str, list[str]]:
        return {field: _ids(ids) for field, ids in self.facts_used.model_dump().items()}


class TranslatedField(BaseModel):
    """One field of the English translation."""

    field: str = Field(
        description="The id of the source field, exactly as given in <champ id=…>."
    )
    text: str = Field(
        description="The translated text (HTML kept for an HTML field). Empty for a list field."
    )
    items: list[str] = Field(
        description=(
            "For a list field only (`features`): the translated items, one per "
            "source item, in the same order. Empty list otherwise."
        )
    )


class TranslationCopy(BaseModel):
    """An English translation of the shop's accepted French texts (lot 4)."""

    fields: list[TranslatedField] = Field(
        description="Every source field, translated, once each."
    )
    notes: list[str] = Field(
        description=(
            "Short notes for the reviewer (a term kept in French on purpose, "
            "an ambiguous source). Empty when there is nothing to say."
        )
    )

    def draft_fields(
        self, wanted: dict[str, Any], list_fields: frozenset[str]
    ) -> dict[str, Any]:
        """The translation keyed by source field: only the fields asked for
        (``wanted``), list fields as lists, empty values dropped."""
        out: dict[str, Any] = {}
        for item in self.fields:
            key = item.field.strip()
            if key not in wanted or key in out:
                continue
            if key in list_fields:
                lines = item.items or item.text.splitlines()
                values = [str(v).strip() for v in lines if str(v or "").strip()]
                if values:
                    out[key] = values
            elif item.text.strip():
                out[key] = item.text.strip()
        return {k: out[k] for k in wanted if k in out}


# --------------------------------------------------------------------------
# Blog « Conseils » assist (lot 5): the outputs


class BlogOutlineCopy(BaseModel):
    """The outline of an article, from the writer's brief."""

    title: str = Field(
        description="A working title for the article, at most 200 characters."
    )
    outline_html: str = Field(
        description=(
            "The outline in HTML (h2, h3, ul, li, p, em only; no link, no h1): "
            "one h2 per part, under it a short <p><em>…</em></p> saying what "
            "the part covers and the products or facts it would cite."
        )
    )
    facts_used: list[str] = Field(
        description="Fact ids (F3…) of the cited products the outline relies on."
    )
    missing_facts: list[str] = Field(
        description=(
            "What the writer should find out or provide before writing "
            "(short French phrases)."
        )
    )


class BlogSummaryCopy(BaseModel):
    """The standfirst and the search-engine texts, from the article's body."""

    excerpt: str = Field(
        description="Standfirst: one or two plain-text sentences, at most 300 characters."
    )
    seo_title: str = Field(
        description="Title for search engines, at most 70 characters. No shop name."
    )
    seo_description: str = Field(
        description="Meta description: one plain-text sentence, at most 160 characters."
    )
    facts_used: list[str] = Field(
        description="Fact ids (F3…) of the cited products these texts rely on."
    )


class BlogSuggestionOut(BaseModel):
    """One proofreading suggestion."""

    field: str = Field(
        description=(
            "The id of the field it applies to, exactly as given in <champ "
            "id=…> (title, excerpt, body_html, seo_title, seo_description)."
        )
    )
    original: str = Field(
        description=(
            "The exact passage to replace, copied character for character from "
            "the field (HTML included for body_html), short: a word, a phrase, "
            "at most one sentence, never across two paragraphs."
        )
    )
    replacement: str = Field(description="The corrected passage.")
    reason: str = Field(
        description="Why, in a few French words (« accord du participe », « répétition »)."
    )


class BlogProofreadCopy(BaseModel):
    """Proofreading of the article: spelling, grammar, clarity."""

    suggestions: list[BlogSuggestionOut] = Field(
        description="The corrections, in reading order; at most 40."
    )
    notes: list[str] = Field(
        description=(
            "General remarks on clarity or structure (short French sentences); "
            "empty when there is nothing to say."
        )
    )


# --------------------------------------------------------------------------
# The shop's other texts (lot 6, step 2): configurations, categories, pages,
# homepage sections and SEO. One copy model per content type, built from its
# field specs (:func:`text_copy_model`).


class TextCopy(BaseModel):
    """The base of a lot 6 draft: one string per field of the type, the
    facts each relies on, what is missing."""

    missing_facts: list[str] = Field(
        description=(
            "Notes for the shop, never shown to customers: facts the texts "
            "would need that neither the fact sheet, the H lines nor the "
            "shop's instructions give (short French phrases, e.g. « usage "
            "visé », « garantie »)."
        )
    )

    @classmethod
    def text_fields(cls) -> tuple[str, ...]:
        return tuple(
            name
            for name in cls.model_fields
            if name not in {"missing_facts", "facts_used"}
        )

    def draft_fields(self) -> dict[str, Any]:
        """The proposal keyed by column (empty values dropped)."""
        raw = {
            name: str(getattr(self, name) or "").strip() for name in self.text_fields()
        }
        return {k: v for k, v in raw.items() if v}

    def facts_by_field(self) -> dict[str, list[str]]:
        used = getattr(self, "facts_used", None)
        if used is None:
            return {}
        return {field: _ids(ids) for field, ids in used.model_dump().items()}


def _field_description(spec: FieldSpec, hint: str) -> str:
    parts = [hint]
    if spec.html:
        parts.append("HTML with only p, h2, h3, ul, li, strong, em (no link, no h1).")
    elif spec.single_line:
        parts.append("Plain text on one line.")
    else:
        parts.append("Plain text.")
    if spec.limit:
        parts.append(f"At most {spec.limit} characters.")
    parts.append("Empty string when not asked.")
    return " ".join(parts)


def text_copy_model(
    name: str, specs: tuple[FieldSpec, ...], hints: dict[str, str]
) -> type[TextCopy]:
    """The output model of a lot 6 type: a string per field (described with
    its limit: the model carries no length constraint, :mod:`.validate`
    checks it), ``facts_used`` per field, ``missing_facts``."""
    used: Any = create_model(  # type: ignore[call-overload]
        f"{name}FactsUsed",
        **{
            spec.name: (
                list[str],
                Field(description=f"Fact ids used by `{spec.name}`."),
            )
            for spec in specs
        },
    )
    model: type[TextCopy] = create_model(  # type: ignore[call-overload]
        name,
        __base__=TextCopy,
        **{
            spec.name: (
                str,
                Field(description=_field_description(spec, hints.get(spec.name, ""))),
            )
            for spec in specs
        },
        facts_used=(used, Field(description="For each field, the fact ids it uses.")),
    )
    return model


class TextSuggestionOut(BaseModel):
    """One suggestion of an advice on the shop's texts."""

    field: str = Field(
        description="The id of the field it applies to, exactly as given in <champ id=…>."
    )
    original: str = Field(
        description=(
            "Proofreading: the exact passage to replace, copied character for "
            "character from the field (HTML included), short. Missing "
            "information: empty."
        )
    )
    replacement: str = Field(
        description=(
            "Proofreading: the corrected passage. Missing information: what to "
            "add, a short French sentence."
        )
    )
    reason: str = Field(description="Why, in a few French words.")


class TextAdviceCopy(BaseModel):
    """An advice on the shop's texts: suggestions and general remarks."""

    suggestions: list[TextSuggestionOut] = Field(
        description="The suggestions, in reading order; at most 40."
    )
    notes: list[str] = Field(
        description=(
            "General remarks (short French sentences); empty when there is "
            "nothing to say."
        )
    )


class AltCopy(BaseModel):
    """The alternative text of one image, in French and in English (lot 6,
    step 3). The model carries no length constraint: :mod:`.validate`
    checks it."""

    alt_fr: str = Field(
        description=(
            "The French alternative text: what the image shows, aim for 125 "
            "characters, never more than 255; no « image de » at the start."
        )
    )
    alt_en: str = Field(description="The same text in English, same rules.")
    decorative: bool = Field(
        description="True when the image only decorates and says nothing needed."
    )
    notes: list[str] = Field(
        description="At most three short French remarks for the person; else empty."
    )


class ImageSuggestionOut(BaseModel):
    """One suggestion of an advice on images."""

    image: str = Field(
        description="The id of the image it is about (I1…); empty for the page."
    )
    text: str = Field(description="The suggestion: one or two short French sentences.")
    reason: str = Field(description="Why, in a few French words.")
    where: str = Field(
        description="Image plan: where in the text (« après le paragraphe 2 »); else empty."
    )
    severity: Literal["info", "warning"] = Field(
        description="`warning` for a problem to fix before publishing, else `info`."
    )
    facts_used: list[str] = Field(description="The fact ids it relies on (F3, H1…).")
    field: str = Field(
        description="Alternative text only: `alt` (French) or `alt_en`; else empty."
    )


class ImageAdviceCopy(BaseModel):
    """An advice on images: suggestions and general remarks."""

    suggestions: list[ImageSuggestionOut] = Field(
        description="The suggestions, the most useful first; at most 12."
    )
    notes: list[str] = Field(
        description="At most three short French remarks; else empty."
    )


# --------------------------------------------------------------------------
# API

#: Lot 6: the content types and the tasks are plain strings, checked against
#: the registry (422 ``ai.unknown_content_type``, 400 ``ai.task.unsupported``).
EntityType = str
TaskName = str
#: Fill the fields (a draft reviewed field by field) or advise (suggestions
#: the human copies; nothing is saved on the entity).
AssistMode = Literal["fill", "advise"]
#: Characters of one text of the form sent with an advice, at most.
TEXT_MAX = 200_000
#: Characters of a draft's instructions, at most.
INSTRUCTIONS_MAX = 1000
#: Images an advice may look at, at most (lot 6, step 3).
IMAGES_MAX = 6
#: Image ids a request may name (beyond the help's own maximum: 400
#: ``ai.too_many_images``).
IMAGE_IDS_MAX = 12
#: What the blog assist does (lot 5).
BlogAssistMode = Literal["outline", "summary", "proofread", "translate"]
#: Characters of a brief, at most (it is untrusted input, like a fact).
BLOG_BRIEF_MAX = 2000
#: Characters of an article's body sent to the model, at most.
BLOG_BODY_MAX = 60_000
#: What a translation is about (lot 4).
TRANSLATABLE_TYPES: tuple[str, ...] = (
    "product",
    "brand",
    "brand_highlight",
    "blog_post",
)


class BlogAssistTexts(BaseModel):
    """The article's texts as the form holds them (saved or not), in the
    shop's language."""

    title: str = Field(default="", max_length=400)
    excerpt: str = Field(default="", max_length=1000)
    body_html: str = Field(default="", max_length=200_000)
    seo_title: str = Field(default="", max_length=400)
    seo_description: str = Field(default="", max_length=1000)


class BlogAssistRequest(BaseModel):
    """What the blog assist is asked (``task=blog_assist``, lot 5)."""

    mode: BlogAssistMode
    #: The writer's brief (outline): untrusted data, own tag, capped.
    brief: str | None = Field(default=None, max_length=BLOG_BRIEF_MAX)
    #: Who the article is for (outline).
    audience: str | None = Field(default=None, max_length=200)
    #: The article's section (``guide``…); the saved one by default.
    kind: str | None = Field(default=None, max_length=20)
    texts: BlogAssistTexts = Field(default_factory=BlogAssistTexts)


class GenerationCreate(BaseModel):
    """Ask for a draft in the shop's language: a product sheet (lot 1), a
    brand sheet or the hook of a « Notre sélection » line (lot 2; the entity
    is then the ``brand_highlights`` row); or (lot 4, ``task=translate``)
    the translation of an entity's accepted texts into ``lang`` (by default
    the first offered language after the shop's)."""

    #: The journal's task; by default the content type's own (lot 6).
    task: TaskName | None = Field(default=None, max_length=32)
    entity_type: EntityType = Field(default="product", max_length=32)
    entity_id: uuid.UUID
    lang: str | None = Field(default=None, max_length=8)
    #: The shop's instructions for this draft (tone, angle, information to
    #: use): followed by the model; what they state counts as a fact (``C1``).
    #: An advice on a blog article: the writer's brief.
    instructions: str | None = Field(default=None, max_length=BLOG_BRIEF_MAX)
    #: Facts typed by a human (warranty, local after-sales…): ``H`` lines.
    #: For a brand, the only source of a warranty or after-sales claim.
    human_facts: str | None = Field(default=None, max_length=2000)
    #: Call even on thin data (title and summary only).
    force: bool = False
    #: Lot 6: fill the fields or advise.
    mode: AssistMode = "fill"
    #: Lot 6: what advice (``outline``, ``summary``, ``proofread``…).
    advice_kind: str | None = Field(default=None, max_length=32)
    #: Lot 6: the form's texts (saved or not), « the current text to
    #: improve », never facts.
    texts: dict[str, Annotated[str, Field(max_length=TEXT_MAX)]] | None = Field(
        default=None, max_length=20
    )
    #: Lot 6: page-specific inputs (the blog's audience and section).
    context: dict[str, Annotated[str, Field(max_length=200)]] | None = Field(
        default=None, max_length=5
    )
    #: Lot 6: only these fields (a field's own button).
    fields: list[Annotated[str, Field(max_length=64)]] | None = Field(
        default=None, max_length=20
    )
    #: Lot 6, step 3: the images to look at (the entity's own; at most one
    #: for an alternative text or a check, six for an advice).
    image_ids: list[uuid.UUID] = Field(default_factory=list, max_length=IMAGE_IDS_MAX)
    #: ``task=blog_assist`` only (lot 5): the mode and the form's texts.
    blog: BlogAssistRequest | None = None

    @model_validator(mode="after")
    def _instructions_of_a_draft(self) -> GenerationCreate:
        # A draft's instructions stay as short as in lots 1-4; only an
        # advice's brief may be longer.
        if (
            self.mode == "fill"
            and self.task != "blog_assist"
            and len(self.instructions or "") > INSTRUCTIONS_MAX
        ):
            raise ValueError(
                f"instructions: at most {INSTRUCTIONS_MAX} characters for a draft"
            )
        return self


class DraftWarning(BaseModel):
    field: str
    code: str
    blocking: bool
    detail: str | None = None


class FactLine(BaseModel):
    id: str
    label: str
    value: str
    #: ``catalogue`` / ``icecat`` / ``admin`` / ``human`` / ``web``…
    source: str | None = None
    #: The page a ``web`` fact was read on (the brand's official website).
    url: str | None = None


class DraftPublic(BaseModel):
    id: uuid.UUID
    generation_id: uuid.UUID | None
    entity_type: str
    entity_id: uuid.UUID
    lang: str
    kind: str
    status: str
    fields: dict[str, Any]
    facts_used: dict[str, Any]
    missing_facts: list[str]
    warnings: list[DraftWarning]
    base_values: dict[str, Any]
    field_states: dict[str, str]
    created_at: datetime
    reviewed_at: datetime | None = None
    #: Detail view only: the columns as they are now.
    current_values: dict[str, Any] | None = None
    #: Detail view only: the fact lines the draft cites.
    facts: list[FactLine] | None = None
    #: Detail view only: the facts changed since the generation.
    facts_changed: bool | None = None
    #: Detail view only: the model that wrote it and what it cost.
    model_served: str | None = None
    cost_usd: Decimal | None = None
    #: Detail view only: the shop's instructions and facts it was written
    #: from (the review offers them again for a new proposal).
    instructions: str | None = None
    human_facts: str | None = None
    #: List view: the product's or brand's name (the review queue).
    entity_label: str | None = None
    #: List view: what the draft was asked for (``product_sheet``…).
    task: str | None = None
    #: Detail view of a translation: the source texts as they are now.
    source_values: dict[str, Any] | None = None
    #: After an accept asking for it: the translation queued (lot 4)…
    translation_generation_id: uuid.UUID | None = None
    #: …or why it could not be (an API error code, translated by the admin).
    translation_error: str | None = None


class BlogSuggestion(BaseModel):
    """A proofreading suggestion handed back to the form."""

    field: str
    original: str
    replacement: str
    reason: str
    #: ``original`` was found in the field as sent (it can be applied).
    found: bool = True


class BlogAssistResult(BaseModel):
    """The blog assist's answer: proposed texts for the form (never written
    to the article), suggestions and the checker's warnings."""

    mode: str
    #: The language of ``fields`` (``translate``: the target language).
    lang: str
    #: ``{field: text}`` of the form (``title``, ``excerpt``, ``body_html``,
    #: ``seo_title``, ``seo_description``).
    fields: dict[str, str] = {}
    suggestions: list[BlogSuggestion] = []
    warnings: list[DraftWarning] = []
    missing_facts: list[str] = []
    notes: list[str] = []


class AdviceSuggestion(BaseModel):
    """One suggestion of an advice: read, copied or taken into the form by a
    person, never applied by the server."""

    #: The proposed text (a correction's replacement).
    text: str
    reason: str = ""
    #: The form field it is about, when any.
    field: str | None = None
    #: The exact passage it replaces (a correction).
    original: str | None = None
    #: Where in the text (« after paragraph 2 »).
    where: str | None = None
    #: The image it is about (lot 6, step 3).
    image_id: uuid.UUID | None = None
    #: ``info`` / ``warning``.
    severity: str = "info"
    #: The fact ids it relies on.
    facts: list[str] = []
    #: ``original`` was found in the field as sent (it can be applied).
    found: bool = True


class AdviceResult(BaseModel):
    """What an advice gives back to the form (lot 6): proposed texts,
    suggestions, the checker's warnings; never written to the entity."""

    mode: str = "advise"
    #: The advice kind (``outline``, ``summary``, ``proofread``…).
    kind: str
    #: The language of ``fields`` (a translation: the target language).
    lang: str
    fields: dict[str, str] = {}
    suggestions: list[AdviceSuggestion] = []
    warnings: list[DraftWarning] = []
    missing_facts: list[str] = []
    notes: list[str] = []


class GenerationPublic(BaseModel):
    id: uuid.UUID
    task: str
    entity_type: str
    entity_id: uuid.UUID
    lang: str
    mode: str
    status: str
    error_code: str | None
    stop_reason: str | None
    model_requested: str
    model_served: str | None
    effort: str | None
    forced: bool
    #: Amounts: ``None`` for the editorial roles (they never see costs).
    estimated_usd: Decimal | None = None
    cost_usd: Decimal | None = None
    created_at: datetime
    finished_at: datetime | None
    #: Once finished: the draft written (or ``None``).
    draft: DraftPublic | None = None
    #: A blog assist, once finished: its answer for the form (lot 5).
    assist: BlogAssistResult | None = None
    #: An advice, once finished (lot 6; the blog assist's answer too).
    advice: AdviceResult | None = None


class ContentTypeField(BaseModel):
    name: str
    limit: int | None = None
    html: bool = False
    list: bool = False
    single_line: bool = False
    forced: bool = False
    translatable: bool = True
    min_items: int | None = None
    max_items: int | None = None


class ContentType(BaseModel):
    """What the AI help offers on one type, for the current user (lot 6)."""

    entity_type: str
    task: str | None = None
    advise_task: str | None = None
    #: The modes this user may ask for (``fill``, ``advise``).
    modes: list[str]
    advice_kinds: list[str] = []
    fields: list[ContentTypeField]
    translatable: bool = False
    #: The image help offered to this user (lot 6, step 3).
    images: bool = False
    #: The advice on images this user may ask for (``sheet_images``,
    #: ``image_plan``, ``image_check``, ``alt`` for a role that cannot
    #: accept a draft).
    image_kinds: list[str] = []
    #: An alternative text written from the image, as a draft.
    image_alt: bool = False
    can_request: bool
    can_accept: bool


class PreviewImage(BaseModel):
    """An image of the entity the help may look at (lot 6, step 3)."""

    id: uuid.UUID
    role: str
    #: Its size as it would be sent, and its tokens.
    width: int
    height: int
    tokens: int
    #: Its stored width (a small image is reported by the server).
    stored_width: int
    alt: str | None = None
    #: A small variant, for the picker.
    thumb_url: str | None = None
    #: Retained by default (or asked for).
    selected: bool = False


class AiPreview(BaseModel):
    """What a request would send and cost, without calling nor journaling
    (lot 6). Amounts are ``None`` for the editorial roles."""

    entity_type: str
    mode: str
    advice_kind: str | None = None
    task: str
    #: The fact lines the model would see (whitelisted).
    facts: list[FactLine]
    #: The lines a person typed for this request (``H``).
    human_facts: list[FactLine] = []
    #: Why the data is thin (codes): nothing is sent unless forced.
    missing: list[str] = []
    insufficient_data: bool = False
    input_tokens: int
    output_tokens: int
    image_tokens: int = 0
    #: Lot 6, step 3: the entity's library images (``selected``: sent).
    images: list[PreviewImage] = []
    #: Its external images (supplier, Icecat): never sent.
    images_external: int = 0
    estimated_usd: Decimal | None = None
    budget_left_usd: Decimal | None = None
    #: The estimate does not fit what is left of the month's budget.
    budget_reached: bool = False
    #: The official website read before the draft (a brand's, when the
    #: setting ``ai_web_research`` is on): its domain, ``None`` otherwise.
    web_domain: str | None = None


class DraftAccept(BaseModel):
    """The final text of each field kept (edited or not); ``null`` or absent
    = ignored."""

    fields: dict[str, str | list[str] | None]
    #: Accept even though the column changed since the generation (a
    #: translation whose source changed is never accepted: ask for another).
    force: bool = False
    #: Once accepted, queue the translation of the entity's texts into the
    #: other offered languages (a draft in the shop's language only; the
    #: admin ticks it by default).
    translate: bool = False


class DraftPage(BaseModel):
    items: list[DraftPublic]
    total: int
    page: int
    size: int


# --------------------------------------------------------------------------
# Catalogue batches (lot 3)

BatchTaskName = Literal["product_sheet", "translate"]


class BatchCreate(BaseModel):
    """Estimate (``dry_run``, the default) or send a catalogue batch."""

    task: BatchTaskName = "product_sheet"
    selection: BatchSelection
    dry_run: bool = True


class BatchSkipped(BaseModel):
    """Products (or texts to translate) left out, by reason."""

    insufficient_data: int = 0
    #: A draft is already waiting, written from the same facts.
    pending_draft: int = 0
    #: Every target field is locked by a person.
    locked: int = 0
    #: A draft is being written right now.
    in_progress: int = 0
    #: A translation: no source text to translate.
    nothing_to_translate: int = 0


class BatchEstimate(BaseModel):
    """What a batch would send and cost (USD, half price)."""

    items: int
    skipped: BatchSkipped
    model: str
    effort: str
    max_items: int
    estimated_usd: Decimal
    #: The English translations the accepted texts will call for (lot 4).
    translation_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal
    budget_usd: Decimal
    fits_budget: bool


class BatchPublic(BaseModel):
    id: uuid.UUID
    anthropic_batch_id: str | None
    task: str
    selection: dict[str, Any]
    status: str
    model: str
    effort: str | None
    items_total: int
    succeeded_count: int
    insufficient_count: int
    refused_count: int
    failed_count: int
    expired_count: int
    canceled_count: int
    skipped: dict[str, int]
    reserved_usd: Decimal
    cost_usd: Decimal | None
    error_code: str | None
    requested_by_id: uuid.UUID | None
    created_at: datetime
    submitted_at: datetime | None
    ended_at: datetime | None
    cancel_requested_at: datetime | None
    #: Drafts of this batch still waiting for review.
    pending_drafts: int = 0
    #: Items a resubmission would send again (failed, expired, canceled).
    resubmittable: int = 0


class BatchItem(BaseModel):
    generation_id: uuid.UUID
    entity_type: str = "product"
    entity_id: uuid.UUID
    entity_label: str | None
    status: str
    error_code: str | None
    cost_usd: Decimal | None
    draft_id: uuid.UUID | None
    draft_status: str | None


class BatchDetail(BatchPublic):
    items: list[BatchItem] = []


class BatchPage(BaseModel):
    items: list[BatchPublic]
    total: int
    page: int
    size: int


class BatchCreated(BaseModel):
    """The estimate, and the batch once sent (``None`` on a dry run)."""

    estimate: BatchEstimate
    batch: BatchPublic | None = None


class TranslationTodo(BaseModel):
    """A text whose translation is missing or stale (the « Traductions »
    tab)."""

    entity_type: str
    entity_id: uuid.UUID
    label: str
    lang: str
    #: ``missing`` or ``stale``.
    status: str
    #: A translation draft waits for review (« généré, à relire »).
    pending_draft_id: uuid.UUID | None = None
    #: A translation is being written.
    in_progress: bool = False


class TranslationTodoPage(BaseModel):
    items: list[TranslationTodo]
    total: int
    page: int
    size: int
    #: ``{entity_type: n}`` of everything to translate (every type).
    counts: dict[str, int]


class UsageLine(BaseModel):
    key: str
    count: int
    cost_usd: Decimal


class AiUsage(BaseModel):
    """The month's spending and the quality of the review (USD)."""

    month: str
    spent_usd: Decimal
    reserved_usd: Decimal
    budget_usd: Decimal
    alert_pct: int
    by_task: list[UsageLine]
    by_model: list[UsageLine]
    by_mode: list[UsageLine]
    drafts_pending: int
    drafts_reviewed: int
    #: Fields kept as proposed / edited before being kept, this month.
    fields_accepted: int
    fields_edited: int
    #: Share of the kept fields a person edited (``None``: nothing kept yet).
    edit_rate: float | None
    #: Median time between opening a draft and deciding (seconds).
    median_review_seconds: float | None


__all__ = [
    "AdviceResult",
    "AdviceSuggestion",
    "TextAdviceCopy",
    "TextCopy",
    "TextSuggestionOut",
    "text_copy_model",
    "AiPreview",
    "AssistMode",
    "BLOG_FIELD_SPECS",
    "BRAND_FIELD_SPECS",
    "ContentType",
    "ContentTypeField",
    "HIGHLIGHT_FIELD_SPECS",
    "IMAGES_MAX",
    "PRODUCT_FIELD_SPECS",
    "TEXT_MAX",
    "BLOG_BODY_MAX",
    "BLOG_BRIEF_MAX",
    "BlogAssistMode",
    "BlogAssistRequest",
    "BlogAssistResult",
    "BlogAssistTexts",
    "BlogOutlineCopy",
    "BlogProofreadCopy",
    "BlogSuggestion",
    "BlogSuggestionOut",
    "BlogSummaryCopy",
    "BLOG_FIELD_LIMITS",
    "BLOG_PRODUCT_LABEL_MAX",
    "TRANSLATABLE_TYPES",
    "TRANSLATED_FEATURE_MAX_LENGTH",
    "TRANSLATION_LIMITS",
    "TranslatedField",
    "TranslationCopy",
    "TranslationTodo",
    "TranslationTodoPage",
    "AiUsage",
    "BatchCreate",
    "BatchCreated",
    "BatchDetail",
    "BatchEstimate",
    "BatchItem",
    "BatchPage",
    "BatchPublic",
    "BatchSkipped",
    "UsageLine",
    "BRAND_DRAFT_FIELDS",
    "BRAND_FIELD_LIMITS",
    "BRAND_FORCED_FIELDS",
    "DRAFT_FIELDS",
    "FIELD_LIMITS",
    "HIGHLIGHT_DRAFT_FIELDS",
    "HIGHLIGHT_FIELD_LIMITS",
    "BrandCopy",
    "BrandFactsUsed",
    "HighlightCopy",
    "HighlightFactsUsed",
    "FEATURES_MAX",
    "FEATURES_MIN",
    "FEATURE_MAX_LENGTH",
    "FORCED_FIELDS",
    "PRODUCT_DRAFT_FIELDS",
    "PRODUCT_FIELD_LIMITS",
    "DraftAccept",
    "DraftPage",
    "DraftPublic",
    "FactLine",
    "GenerationCreate",
    "GenerationPublic",
    "ProductCopy",
    "ProductFactsUsed",
    "DraftWarning",
]
