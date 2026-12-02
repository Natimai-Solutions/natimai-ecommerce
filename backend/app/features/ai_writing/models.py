"""Tables of the AI writing: the cost journal and the drafts.

``ai_generations`` has one row per request to the model (it is the cost
journal: tokens, model actually served, dollars). ``ai_drafts`` holds what
the model proposed for one entity, language and kind; the public columns are
only written when a human accepts a field (:mod:`.apply`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, DateTime, Index, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(UTC)


class AiTask(StrEnum):
    PRODUCT_SHEET = "product_sheet"
    BRAND_SHEET = "brand_sheet"
    BRAND_HIGHLIGHT = "brand_highlight"
    TRANSLATE = "translate"
    BLOG_ASSIST = "blog_assist"


class GenerationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    INSUFFICIENT_DATA = "insufficient_data"
    REFUSED = "refused"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELED = "canceled"


#: A generation still holding its budget reservation.
OPEN_GENERATION_STATUSES: tuple[str, ...] = (
    GenerationStatus.QUEUED.value,
    GenerationStatus.RUNNING.value,
)


class DraftStatus(StrEnum):
    PROPOSED = "proposed"
    PARTIALLY_ACCEPTED = "partially_accepted"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"
    INSUFFICIENT_DATA = "insufficient_data"


class FieldState(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    EDITED = "edited"
    IGNORED = "ignored"


def _tz(nullable: bool = True) -> Any:
    return Column(DateTime(timezone=True), nullable=nullable)


class AiGeneration(SQLModel, table=True):
    """One request to the model (interactive or one item of a batch)."""

    __tablename__ = "ai_generations"
    __table_args__ = (
        Index("ix_ai_generations_entity", "entity_type", "entity_id"),
        Index("ix_ai_generations_created_at", "created_at"),
        Index("ix_ai_generations_status", "status"),
    )

    #: Also the ``custom_id`` of a batch item.
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    task: str = Field(max_length=32)
    entity_type: str = Field(max_length=32)
    entity_id: uuid.UUID
    lang: str = Field(max_length=8)
    #: ``interactive`` or ``batch``.
    mode: str = Field(default="interactive", max_length=16)
    batch_id: uuid.UUID | None = Field(
        default=None, foreign_key="ai_batches.id", ondelete="SET NULL", index=True
    )
    model_requested: str = Field(max_length=64)
    #: Read from the response: a fallback may serve another model.
    model_served: str | None = Field(default=None, max_length=64)
    effort: str | None = Field(default=None, max_length=16)
    prompt_version: str = Field(max_length=32)
    facts_digest: str | None = Field(default=None, max_length=64)
    #: Human instructions and facts typed for this request (kept for audit).
    instructions: str | None = Field(default=None, sa_column=Column(Text))
    human_facts: str | None = Field(default=None, sa_column=Column(Text))
    #: The admin forced a call on thin data (title and summary only).
    forced: bool = Field(default=False)
    #: What a blog assist (lot 5) was asked: mode, brief, audience and the
    #: form's texts at the time (the article may be unsaved). A batch item
    #: of a product sheet: the texts it was sent with (``base_values``).
    options: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    #: The blog assist's answer, handed back to the form (never written to
    #: the article): fields, suggestions, checker warnings.
    result: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    status: str = Field(default=GenerationStatus.QUEUED.value, max_length=24)
    stop_reason: str | None = Field(default=None, max_length=32)
    error_code: str | None = Field(default=None, max_length=64)
    request_id: str | None = Field(default=None, max_length=128)
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    cache_write_tokens: int = Field(default=0)
    cache_read_tokens: int = Field(default=0)
    #: Reserved against the monthly budget while the row is open.
    estimated_usd: Decimal = Field(
        default=Decimal(0), sa_column=Column(Numeric(10, 6), nullable=False)
    )
    #: What the call cost (``None`` until it finished).
    cost_usd: Decimal | None = Field(
        default=None, sa_column=Column(Numeric(10, 6), nullable=True)
    )
    requested_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", ondelete="SET NULL"
    )
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    finished_at: datetime | None = Field(default=None, sa_column=_tz())


class AiDraft(SQLModel, table=True):
    """What the model proposed for one entity, language and kind."""

    __tablename__ = "ai_drafts"
    __table_args__ = (
        Index("ix_ai_drafts_entity", "entity_type", "entity_id"),
        Index("ix_ai_drafts_status", "status"),
        # One active draft per entity, language and kind: a new one
        # supersedes the old one.
        Index(
            "uq_ai_drafts_active",
            "entity_type",
            "entity_id",
            "lang",
            "kind",
            unique=True,
            postgresql_where=text("status = 'proposed'"),
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    generation_id: uuid.UUID | None = Field(
        default=None, foreign_key="ai_generations.id", ondelete="SET NULL"
    )
    entity_type: str = Field(max_length=32)
    entity_id: uuid.UUID
    lang: str = Field(max_length=8)
    #: ``write`` or ``translate``.
    kind: str = Field(default="write", max_length=16)
    #: ``{field: text}`` (a list for ``features``).
    fields: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: ``{field: ["F3", "F12"]}``: the facts each field says it uses.
    facts_used: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: What the model reports as missing to write a better sheet.
    missing_facts: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    #: ``[{field, code, blocking, detail}]`` from the checker (no AI).
    warnings: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    #: Digest of the fact sheet the draft was written from.
    facts_digest: str | None = Field(default=None, max_length=64)
    #: Values of the columns at generation time (conflict detection).
    base_values: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: ``{field: proposed | accepted | edited | ignored}``.
    field_states: dict[str, str] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    status: str = Field(default=DraftStatus.PROPOSED.value, max_length=24)
    opened_at: datetime | None = Field(default=None, sa_column=_tz())
    reviewed_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", ondelete="SET NULL"
    )
    reviewed_at: datetime | None = Field(default=None, sa_column=_tz())
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class BatchStatus(StrEnum):
    BUILDING = "building"
    SUBMITTED = "submitted"
    ENDED = "ended"
    CANCELED = "canceled"
    FAILED = "failed"


#: A batch the poller still follows (or the submit task still builds).
OPEN_BATCH_STATUSES: tuple[str, ...] = (
    BatchStatus.BUILDING.value,
    BatchStatus.SUBMITTED.value,
)


class AiBatch(SQLModel, table=True):
    """One Message Batch of the catalogue (lot 3): launched by hand, built
    and sent by ``ai_batch_submit_task``, collected by ``ai_poll_batches``.

    While ``building``, ``reserved_usd`` is held against the monthly budget;
    once submitted, each item's generation holds its own share
    (``estimated_usd``) and ``reserved_usd`` only records what was reserved.
    """

    __tablename__ = "ai_batches"
    __table_args__ = (
        Index("ix_ai_batches_status", "status"),
        Index("ix_ai_batches_created_at", "created_at"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    #: ``msgbatch_…`` once sent.
    anthropic_batch_id: str | None = Field(default=None, max_length=128)
    task: str = Field(max_length=32)
    #: What the administrator chose (category, brand, products, filters…).
    selection: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    status: str = Field(default=BatchStatus.BUILDING.value, max_length=16)
    model: str = Field(max_length=64)
    effort: str | None = Field(default=None, max_length=16)
    #: Items sent (one generation each).
    items_total: int = Field(default=0)
    succeeded_count: int = Field(default=0)
    #: The model found the facts too thin (no draft to review).
    insufficient_count: int = Field(default=0)
    refused_count: int = Field(default=0)
    failed_count: int = Field(default=0)
    expired_count: int = Field(default=0)
    canceled_count: int = Field(default=0)
    #: ``{reason: n}`` of the products left out when building.
    skipped: dict[str, int] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    reserved_usd: Decimal = Field(
        default=Decimal(0), sa_column=Column(Numeric(10, 6), nullable=False)
    )
    cost_usd: Decimal | None = Field(
        default=None, sa_column=Column(Numeric(10, 6), nullable=True)
    )
    error_code: str | None = Field(default=None, max_length=64)
    requested_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", ondelete="SET NULL"
    )
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    submitted_at: datetime | None = Field(default=None, sa_column=_tz())
    ended_at: datetime | None = Field(default=None, sa_column=_tz())
    #: The administrator asked to cancel (the batch ends as ``canceled``).
    cancel_requested_at: datetime | None = Field(default=None, sa_column=_tz())
    #: The « still running after 26 h » alert went out.
    stuck_alerted_at: datetime | None = Field(default=None, sa_column=_tz())


class AiBudgetAlert(SQLModel, table=True):
    """One budget alert sent (``threshold`` / ``reached``) per month: the
    primary key makes it once and only once, even across processes."""

    __tablename__ = "ai_budget_alerts"

    month: str = Field(primary_key=True, max_length=7)
    kind: str = Field(primary_key=True, max_length=16)
    sent_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


__all__ = [
    "OPEN_BATCH_STATUSES",
    "OPEN_GENERATION_STATUSES",
    "AiBatch",
    "BatchStatus",
    "AiBudgetAlert",
    "AiDraft",
    "AiGeneration",
    "AiTask",
    "DraftStatus",
    "FieldState",
    "GenerationStatus",
]
