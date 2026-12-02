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
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.features.ai_writing.selection import BatchSelection

#: Column limits of the product fields a draft may propose.
PRODUCT_FIELD_LIMITS: dict[str, int] = {
    "name": 100,
    "description": 500,
    "seo_title": 70,
    "seo_description": 160,
}
#: Highlights (``features``): how many lines and how long each.
FEATURES_MIN, FEATURES_MAX, FEATURE_MAX_LENGTH = 3, 6, 120
#: The fields of a product draft, in display order.
PRODUCT_DRAFT_FIELDS: tuple[str, ...] = (
    "name",
    "description",
    "long_description",
    "features",
    "seo_title",
    "seo_description",
)
#: What a forced call on thin data may propose (title and summary only).
FORCED_FIELDS: tuple[str, ...] = ("name", "description")

#: Column limits of the brand fields (``brands``, lot 2).
BRAND_FIELD_LIMITS: dict[str, int] = {
    "description": 500,
    "long_description": 20000,
    "quote_title": 120,
    "quote_text": 300,
}
#: The fields of a brand draft, in display order.
BRAND_DRAFT_FIELDS: tuple[str, ...] = (
    "description",
    "long_description",
    "quote_title",
    "quote_text",
)
#: What a forced call on a brand without data may propose (summary only).
BRAND_FORCED_FIELDS: tuple[str, ...] = ("description",)
#: Column limits of a « Notre sélection » line (``brand_highlights``).
HIGHLIGHT_FIELD_LIMITS: dict[str, int] = {"label": 60, "pitch": 240}
HIGHLIGHT_DRAFT_FIELDS: tuple[str, ...] = ("label", "pitch")

#: Every length the checker enforces, by field name (a name means the same
#: column limit in every entity: ``description`` is 500 for a product and a
#: brand).
FIELD_LIMITS: dict[str, int] = {
    **PRODUCT_FIELD_LIMITS,
    **BRAND_FIELD_LIMITS,
    **HIGHLIGHT_FIELD_LIMITS,
}
#: The fields a draft may carry, per entity type.
DRAFT_FIELDS: dict[str, tuple[str, ...]] = {
    "product": PRODUCT_DRAFT_FIELDS,
    "brand": BRAND_DRAFT_FIELDS,
    "brand_highlight": HIGHLIGHT_DRAFT_FIELDS,
}

#: Column limits of a blog article's translated texts (lot 4).
BLOG_FIELD_LIMITS: dict[str, int] = {
    "title": 200,
    "excerpt": 300,
    "seo_title": 70,
    "seo_description": 160,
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
    """For each field, the fact ids (``F3``, ``H1``) it relies on."""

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
            "Facts a buyer would need that the sheet lacks (short French "
            "phrases, e.g. « garantie constructeur », « poids »)."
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
    """For each field, the fact ids (``F3``, ``H1``) it relies on."""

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
            "Facts the page would need that the sheet lacks (short French "
            "phrases, e.g. « garantie constructeur », « SAV local »)."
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
        description="Facts the hook would need that the sheet lacks (short French phrases)."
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
# API

EntityType = Literal["product", "brand", "brand_highlight", "blog_post"]
TaskName = Literal[
    "product_sheet", "brand_sheet", "brand_highlight", "translate", "blog_assist"
]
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
#: The entity each task writes for.
TASK_ENTITY: dict[str, str] = {
    "product_sheet": "product",
    "brand_sheet": "brand",
    "brand_highlight": "brand_highlight",
}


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

    task: TaskName = "product_sheet"
    entity_type: EntityType = "product"
    entity_id: uuid.UUID
    lang: str | None = Field(default=None, max_length=8)
    #: Extra instructions for this draft (tone, angle…): data, not orders.
    instructions: str | None = Field(default=None, max_length=1000)
    #: Facts typed by a human (warranty, local after-sales…): ``H`` lines.
    #: For a brand, the only source of a warranty or after-sales claim.
    human_facts: str | None = Field(default=None, max_length=2000)
    #: Call even on thin data (title and summary only).
    force: bool = False
    #: ``task=blog_assist`` only: the mode and the form's texts.
    blog: BlogAssistRequest | None = None


class DraftWarning(BaseModel):
    field: str
    code: str
    blocking: bool
    detail: str | None = None


class FactLine(BaseModel):
    id: str
    label: str
    value: str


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
    #: A blog assist, once finished: its answer for the form.
    assist: BlogAssistResult | None = None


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
    "TASK_ENTITY",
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
