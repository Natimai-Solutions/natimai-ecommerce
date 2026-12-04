"""The registry of the content types the AI writing knows (lot 6).

One adapter per type of entity (``adapters/*.py``) says everything that
differs from one type to the next: the fields a draft may carry and their
limits, the frozen system prompt and its version, the output schema, how the
entity is loaded, its **whitelisted** fact sheet, the « too little to write
from » rule, the user turn, how an accepted draft is saved (the same service
as a manual edit), how its translation is read and written, the labels of
the review queue, the roles. :mod:`.run`, :mod:`.apply`, :mod:`.translate`
and the routes dispatch through :data:`REGISTRY` instead of one ``if`` per
entity.

This module is a leaf: it imports nothing of the AI writing at load time
(:mod:`.schemas` and :mod:`.validate` use :class:`FieldSpec`), and the
adapters are registered on first use (:func:`get_adapter`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.core.errors import AppError

if TYPE_CHECKING:
    from pydantic import BaseModel
    from sqlmodel.ext.asyncio.session import AsyncSession

    from app.features.ai_writing.facts import FactSheet
    from app.features.ai_writing.models import AiGeneration
    from app.features.ai_writing.translate import TranslationSource
    from app.features.ai_writing.validate import Issue
    from app.features.user.models.user import User

#: What a person may ask of a type: write its fields (a draft reviewed
#: field by field) or advise (suggestions the human copies, nothing saved).
MODES: tuple[str, ...] = ("fill", "advise")
#: The journal's tasks of the image help (lot 6, step 3): an alternative
#: text written from the image (a draft), an advice on images.
IMAGE_ALT_TASK = "image_alt"
IMAGE_ADVICE_TASK = "image_advice"
IMAGE_TASKS: tuple[str, ...] = (IMAGE_ALT_TASK, IMAGE_ADVICE_TASK)
#: The advice kinds on images (``alt``: the alternative text as an advice
#: to copy, for a role that cannot accept a draft).
IMAGE_KINDS: tuple[str, ...] = ("alt", "sheet_images", "image_plan", "image_check")


@dataclass(frozen=True)
class FieldSpec:
    """One field a draft (or an advice) may carry."""

    name: str
    #: Column limit in characters (``None``: no limit checked).
    limit: int | None = None
    #: HTML checked against the allow-list (cleaned on save).
    html: bool = False
    #: A list of lines (``features``): ``limit`` is then per item.
    list_: bool = False
    #: Plain text on one line (a title, a label).
    single_line: bool = False
    #: May be proposed by a call forced on thin data.
    forced: bool = False
    #: Has a translation in ``translations`` (``core/content_i18n``).
    translatable: bool = True
    #: A list field: how many items, at least and at most.
    min_items: int | None = None
    max_items: int | None = None

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "limit": self.limit,
            "html": self.html,
            "list": self.list_,
            "single_line": self.single_line,
            "forced": self.forced,
            "translatable": self.translatable,
            "min_items": self.min_items,
            "max_items": self.max_items,
        }


def superuser(user: Any) -> bool:
    return bool(getattr(user, "is_superuser", False))


class BaseAdapter:
    """What every content type shares; an adapter overrides what differs.

    The defaults: superusers only, no advice, no image, no translation, never
    « too little to write from ».
    """

    #: ``ai_drafts.entity_type`` / ``ai_generations.entity_type``.
    entity_type: str = ""
    #: The journal's task name of a fill (kept from lots 1-5).
    task: str = ""
    #: The journal's task name of an advice (``None``: no advice).
    advise_task: str | None = None
    modes: tuple[str, ...] = ("fill",)
    advice_kinds: tuple[str, ...] = ()
    #: The fields of a draft, in display order.
    fields: tuple[FieldSpec, ...] = ()
    #: The translated fields (a ``*_FIELDS`` tuple of ``core/content_i18n``).
    translation_fields: tuple[str, ...] = ()
    #: The HTML fields of a translation (cleaned on accept).
    translation_html: tuple[str, ...] = ()
    #: Warranty / after-sales claims need a fact typed by a person.
    service_claims: bool = False
    #: ``(code, message)`` of a 404 on this type.
    not_found_code: str = "ai.task.unsupported"
    not_found_message: str = "Not found."
    #: The SQLModel class of the entity.
    model: Any = None
    #: Lot 6, step 3: the advice kinds that look at images (part of
    #: ``advice_kinds``).
    image_kinds: tuple[str, ...] = ()
    #: The field an alternative text written from the image fills.
    alt_field: str | None = None
    #: A fill of this type is always written from its image (a media).
    fill_from_image: bool = False
    #: The library kinds whose images a placement plan may also look at.
    pickable_media_kinds: tuple[str, ...] = ()

    # -- description --------------------------------------------------------

    def field(self, name: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.name == name), None)

    @property
    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)

    @property
    def forced_fields(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.forced)

    @property
    def translatable(self) -> bool:
        return bool(self.translation_fields)

    def task_for(self, mode: str) -> str:
        return (self.advise_task or self.task) if mode == "advise" else self.task

    def mode_of(self, task: str) -> str:
        """The mode of a generation of this type, from its task."""
        if task == "translate":
            return "translate"
        if task == IMAGE_ADVICE_TASK:
            return "advise"
        if task == IMAGE_ALT_TASK:
            return "fill"
        return "advise" if self.advise_task and task == self.advise_task else "fill"

    @property
    def text_advice_kinds(self) -> tuple[str, ...]:
        """The advice kinds on the texts (the « Conseiller » tab)."""
        return tuple(k for k in self.advice_kinds if k not in self.image_kinds)

    def image_kinds_for(self, user: Any) -> list[str]:
        """The advice kinds on images ``user`` may ask for (``alt`` only for
        a role that cannot accept the draft of an alternative text)."""
        if not self.image_kinds or not self.can_request(user, "advise"):
            return []
        alt_draft = self.image_alt_for(user)
        return [k for k in self.image_kinds if not (k == "alt" and alt_draft)]

    def image_alt_for(self, user: Any) -> bool:
        """Whether ``user`` may ask for an alternative text as a draft."""
        return bool(self.alt_field) and self.can_request(user, "fill")

    # -- roles --------------------------------------------------------------

    def can_request(self, user: Any, mode: str = "fill") -> bool:
        """May ``user`` ask for ``mode`` on this type (the entity itself is
        checked by :meth:`check_entity_access`)."""
        return superuser(user)

    def can_accept(self, user: Any) -> bool:
        return superuser(user)

    def check_entity_access(self, user: Any, entity: Any) -> None:
        """Raise when ``user`` may not ask about this very entity."""
        del user, entity

    def describe(self, user: Any) -> dict[str, Any]:
        """The descriptor the admin reads (``GET /admin/ai/content-types``)."""
        texts = self.text_advice_kinds
        modes = [
            m
            for m in self.modes
            if self.can_request(user, m)
            and (m != "advise" or texts)
            and (m != "fill" or not self.fill_from_image)
        ]
        image_kinds = self.image_kinds_for(user)
        image_alt = self.image_alt_for(user)
        return {
            "entity_type": self.entity_type,
            "task": self.task or None,
            "advise_task": self.advise_task,
            "modes": modes,
            "advice_kinds": list(texts) if "advise" in modes else [],
            "fields": [f.describe() for f in self.fields],
            "translatable": self.translatable and self.can_request(user, "translate"),
            "images": bool(image_kinds or image_alt),
            "image_kinds": image_kinds,
            "image_alt": image_alt,
            "can_request": bool(modes or image_kinds or image_alt),
            "can_accept": self.can_accept(user),
        }

    # -- loading ------------------------------------------------------------

    def not_found(self, entity_id: uuid.UUID) -> AppError:
        return AppError(
            code=self.not_found_code,
            status_code=404,
            message=self.not_found_message,
            details={"entity_id": str(entity_id)},
        )

    async def load(self, session: AsyncSession, entity_id: uuid.UUID) -> Any | None:
        if self.model is None:
            return None
        return await session.get(self.model, entity_id)

    async def load_for_save(self, session: AsyncSession, entity_id: uuid.UUID) -> Any:
        """The entity an accepted draft is written to (404 when gone)."""
        entity = await self.load(session, entity_id)
        if entity is None:
            raise self.not_found(entity_id)
        return entity

    async def labels(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        """The names of the review queue and a batch's items."""
        del session, ids
        return {}

    def images(self, entity: Any) -> list[Any]:
        """The images of the entity the model may see (lot 6, step 3): a
        list of :class:`~app.features.ai_writing.images.EntityImage`, the
        main one first."""
        del entity
        return []

    # -- fill ---------------------------------------------------------------

    #: The frozen system prompt of a fill (a key of ``prompts.SYSTEM_BY_TASK``).
    @property
    def system_task(self) -> str:
        return self.task

    @property
    def prompt_version(self) -> str:
        from app.features.ai_writing import prompts

        return prompts.VERSION_BY_TASK[self.task]

    @property
    def output_schema(self) -> type[BaseModel]:
        raise NotImplementedError(self.entity_type)

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        """The whitelisted fact sheet (``LookupError`` when a linked row
        went)."""
        raise NotImplementedError(self.entity_type)

    def thin_data(self, sheet: FactSheet, min_facts: int) -> bool:
        del sheet, min_facts
        return False

    def entity_fields(self, entity: Any) -> tuple[str, ...]:
        """The fields this very entity has (a homepage section of one kind
        has no button, no free text…): all of the type's by default."""
        del entity
        return self.field_names

    def check_fill(self, entity: Any) -> None:
        """Raise when this very entity may not be filled (a legal page)."""
        del entity

    def check_translate(self, entity: Any) -> None:
        """Raise when this very entity may not be translated by the AI (a
        legal page): checked at request, preview, batch and accept."""
        del entity

    def missing(self, sheet: FactSheet, min_facts: int) -> list[str]:
        """Why the data is thin (codes the admin translates)."""
        return ["thin_data"] if self.thin_data(sheet, min_facts) else []

    def user_turn(
        self,
        sheet: FactSheet,
        *,
        instructions: str | None = None,
        forced: bool = False,
        fields: Sequence[str] | None = None,
    ) -> str | list[dict[str, Any]]:
        """The user turn of a fill (``fields``: the fields wanted, all of
        the entity's when ``None``)."""
        raise NotImplementedError(self.entity_type)

    def web_url(self, entity: Any) -> str | None:
        """The official website a fill may read first (web_research.py):
        none but a brand's."""
        del entity
        return None

    def estimate_input(self, sheet: FactSheet | None = None) -> tuple[int, int]:
        """``(input, output)`` tokens reserved for one fill."""
        from app.features.ai_writing import costs

        del sheet
        return costs.ESTIMATE_INPUT_TOKENS, costs.ESTIMATE_OUTPUT_TOKENS

    def extra_checks(self, fields: dict[str, Any], sheet: FactSheet) -> list[Issue]:
        """Checks of this type beyond the shared checker."""
        del fields, sheet
        return []

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        """Write the accepted fields through the entity's own save path."""
        raise NotImplementedError(self.entity_type)

    # -- advise -------------------------------------------------------------

    async def request_advice(
        self, session: AsyncSession, ask: Any, actor: User
    ) -> AiGeneration:
        raise NotImplementedError(self.entity_type)

    async def run_advice(
        self, session: AsyncSession, generation: AiGeneration
    ) -> AiGeneration:
        raise NotImplementedError(self.entity_type)

    def advice_result(self, result: dict[str, Any]) -> Any:
        """The journaled answer of an advice as the API shows it
        (``AdviceResult``)."""
        from app.features.ai_writing.schemas import AdviceResult

        return AdviceResult.model_validate(result)

    async def preview_advice(
        self, session: AsyncSession, ask: Any, actor: User, model: str
    ) -> tuple[FactSheet, Decimal, tuple[int, int]]:
        raise NotImplementedError(self.entity_type)

    # -- translation --------------------------------------------------------

    async def load_source(
        self, session: AsyncSession, entity: Any, lang: str
    ) -> TranslationSource:
        raise ValueError(f"not translatable: {self.entity_type}")

    async def write_translation(
        self,
        session: AsyncSession,
        source: TranslationSource,
        kept: dict[str, Any],
        actor: User,
    ) -> None:
        raise ValueError(f"not translatable: {self.entity_type}")


#: Every content type, by ``entity_type`` (filled by :mod:`.adapters`).
REGISTRY: dict[str, BaseAdapter] = {}


def register(adapter: BaseAdapter) -> BaseAdapter:
    REGISTRY[adapter.entity_type] = adapter
    return adapter


def _load() -> None:
    if not REGISTRY:
        import app.features.ai_writing.adapters  # noqa: F401


def adapters() -> list[BaseAdapter]:
    """Every adapter, in registration order (products first)."""
    _load()
    return list(REGISTRY.values())


def find_adapter(entity_type: str | None) -> BaseAdapter | None:
    _load()
    return REGISTRY.get(entity_type or "")


def unknown_content_type(entity_type: str | None) -> AppError:
    return AppError(
        code="ai.unknown_content_type",
        status_code=422,
        message="This kind of content has no AI help.",
        details={"entity_type": str(entity_type or "")[:64]},
    )


def get_adapter(entity_type: str | None) -> BaseAdapter:
    """The adapter of ``entity_type`` (422 ``ai.unknown_content_type``)."""
    adapter = find_adapter(entity_type)
    if adapter is None:
        raise unknown_content_type(entity_type)
    return adapter


def translatable_types() -> tuple[str, ...]:
    return tuple(a.entity_type for a in adapters() if a.translatable)


def field_limits() -> dict[str, int]:
    """Every column limit by field name (the lots 1-5 view; a name meant
    the same limit in every entity of those lots)."""
    out: dict[str, int] = {}
    for adapter in adapters():
        for spec in adapter.fields:
            if spec.limit is not None and not spec.list_:
                out.setdefault(spec.name, spec.limit)
    return out


__all__ = [
    "IMAGE_ADVICE_TASK",
    "IMAGE_ALT_TASK",
    "IMAGE_KINDS",
    "IMAGE_TASKS",
    "MODES",
    "REGISTRY",
    "BaseAdapter",
    "FieldSpec",
    "adapters",
    "field_limits",
    "find_adapter",
    "get_adapter",
    "register",
    "superuser",
    "translatable_types",
    "unknown_content_type",
]
