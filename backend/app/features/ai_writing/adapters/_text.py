"""What the content types of lot 6, step 2 share: configurations, their
components, categories, pages, homepage sections and SEO, characteristic
labels.

:class:`TextAdapter` gives each of them, from a few class attributes:

- a fill: the output model built from the field specs
  (:func:`~app.features.ai_writing.schemas.text_copy_model`), the user turn
  of :mod:`.prompts_texts` (the whitelisted facts, the stored texts as « the
  text to improve », the person's facts and wishes, the fields wanted), the
  « too little to write from » rule, the estimate;
- an advice (``advise_task`` set): proofreading or missing information on
  the texts the form holds, answered as an ``AdviceResult`` kept on the
  generation only (the form's texts are replaced by their digest once the
  call is done: the journal never keeps them in clear);
- a translation: the French texts of ``translation_fields``, written back
  through the type's own save service (:meth:`save_translations`).

The fact sheets are built with :class:`SheetBuilder`: a fact is a label and
a value read from a whitelisted column, never a price, a cost, a stock, a
supplier reference or a contact.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.content_i18n import translated_values
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.features.ai_writing import client, costs, prompts, prompts_texts
from app.features.ai_writing.facts import (
    Fact,
    FactSheet,
    human_fact_lines,
    looks_like_instructions,
    neutralise,
)
from app.features.ai_writing.models import AiGeneration, GenerationStatus
from app.features.ai_writing.registry import BaseAdapter, FieldSpec
from app.features.ai_writing.schemas import (
    BLOG_BODY_MAX,
    AdviceResult,
    AdviceSuggestion,
    DraftWarning,
    TextAdviceCopy,
    TextCopy,
    text_copy_model,
)
from app.features.ai_writing.translate import (
    TranslationSource,
    _glossary,
    _merged_entry,
    _texts_of,
    own_texts,
)
from app.features.ai_writing.validate import (
    Issue,
    check_field,
    legal_markers,
    markers_kept,
)
from app.features.user.models.user import User

#: Suggestions of an advice kept, at most.
SUGGESTIONS_MAX = 40
#: Characters of a stored text shown to the model as « the text to improve ».
CURRENT_TEXT_MAX = 20_000
#: Words of a fact label that must never name a fact (the contract test
#: checks every adapter's sheet against them).
FORBIDDEN_FACT_WORDS: tuple[str, ...] = (
    "prix",
    "price",
    "coût",
    "cost",
    "stock",
    "fournisseur",
    "supplier",
    "téléphone",
    "phone",
    "e-mail",
    "email",
    "adresse",
    "marge",
)


class SheetBuilder:
    """Collects the facts of a sheet (``F1``, ``F2``…): neutralised values,
    the empty ones dropped."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.facts: list[Fact] = []
        self.linked: list[str] = []
        self.suspicious = False

    def add(
        self,
        label: str,
        value: Any,
        *,
        source: str = "catalogue",
        identity: bool = False,
        limit: int | None = 400,
    ) -> None:
        if value is None or value == "":
            return
        raw = str(value)
        if source in {"admin", "supplier"} and looks_like_instructions(raw):
            self.suspicious = True
        text = neutralise(raw, limit=limit)
        if text:
            self.facts.append(
                Fact(
                    id=f"F{len(self.facts) + 1}",
                    label=label,
                    value=text,
                    source=source,
                    identity=identity,
                )
            )

    def extend(self, facts: Iterable[Fact], *, skip: set[str] | None = None) -> None:
        """Copy the facts of another sheet (a product's), renumbered."""
        for fact in facts:
            if skip and fact.label in skip:
                continue
            self.facts.append(
                Fact(
                    id=f"F{len(self.facts) + 1}",
                    label=fact.label,
                    value=fact.value,
                    source=fact.source,
                    lang=fact.lang,
                    variant=fact.variant,
                    identity=fact.identity,
                )
            )

    def build(
        self,
        current: dict[str, Any],
        *,
        human_facts: str | None = None,
        extra: Iterable[str] = (),
    ) -> FactSheet:
        """The sheet; ``current`` (the stored texts, the text to improve)
        and ``extra`` join the checker's index only: a number the shop
        already wrote is not « absent from the facts »."""
        sheet = FactSheet(
            facts=list(self.facts),
            human=human_fact_lines(human_facts),
            has_icecat=False,
            linked=list(self.linked),
            suspicious=self.suspicious
            or any(looks_like_instructions(str(v)) for v in current.values() if v),
            source_texts=[],
            variant_values=[],
            current=dict(current),
            kind=self.kind,
        )
        for fact in (*sheet.facts, *sheet.human):
            sheet.index.add(f"{fact.label} {fact.value}")
        for text in (*[str(v) for v in current.values() if v], *extra):
            if text:
                sheet.index.add(neutralise(text))
        return sheet


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def advice_empty(entity_type: str) -> AppError:
    return AppError(
        code="ai.advice.empty",
        status_code=400,
        message="Nothing to work from: write the text first.",
        details={"entity_type": entity_type},
    )


class TextAdapter(BaseAdapter):
    """A lot 6 content type: superusers only (the base's roles)."""

    #: How the user turn names the entity (« the configuration »).
    subject: str = "the text"
    #: Per field, what the model should write (its description).
    hints: dict[str, str] = {}
    #: The code of « too little to write from » (``ai.missing.<code>``).
    thin_code: str = "few_facts"
    #: An advice's journal task needs its prompt (``prompts_texts``).
    advise_effort: str | None = None

    _copy_model: type[TextCopy] | None = None

    # -- fill ---------------------------------------------------------------

    @property
    def output_schema(self) -> type[BaseModel]:
        cls = type(self)
        if cls._copy_model is None:
            name = "".join(p.title() for p in self.entity_type.split("_")) + "Copy"
            cls._copy_model = text_copy_model(name, self.fields, self.hints)
        return cls._copy_model

    def current_texts(self, entity: Any) -> dict[str, Any]:
        """The stored texts of the draft fields (conflict detection)."""
        return {f.name: getattr(entity, f.name, None) for f in self.fields}

    def thin_data(self, sheet: FactSheet, min_facts: int) -> bool:
        """Nothing beyond the bare identity and no fact typed by a person."""
        del min_facts
        return sheet.content_count == 0 and not sheet.human

    def missing(self, sheet: FactSheet, min_facts: int) -> list[str]:
        return [self.thin_code] if self.thin_data(sheet, min_facts) else []

    def user_turn(
        self,
        sheet: FactSheet,
        *,
        instructions: str | None = None,
        forced: bool = False,
        fields: Sequence[str] | None = None,
    ) -> str:
        del forced
        wanted = list(fields or self.field_names)
        current = {
            name: str(value)[:CURRENT_TEXT_MAX]
            for name, value in sheet.current.items()
            if name in wanted and value
        }
        return prompts_texts.text_user_turn(
            self.subject,
            sheet.render(),
            human_facts=sheet.render_human(),
            current=current,
            limits={f.name: f.limit for f in self.fields},
            instructions=instructions,
            fields=wanted,
        )

    def estimate_input(self, sheet: FactSheet | None = None) -> tuple[int, int]:
        """The fixed estimate, more for long texts (three characters a
        token: an HTML field is read and written)."""
        size = 0
        if sheet is not None:
            size = sum(len(str(v or "")) for v in sheet.current.values())
            size += len(sheet.render()) + len(sheet.render_human())
        read = costs.ESTIMATE_INPUT_TOKENS + size // 3
        written = costs.ESTIMATE_OUTPUT_TOKENS + size // 3
        return read, written

    # -- translation --------------------------------------------------------

    async def glossary_terms(
        self, session: AsyncSession, entity: Any
    ) -> list[str | None]:
        """Names never translated (brands, models)."""
        del session, entity
        return []

    async def labels(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        if self.model is None or not ids:
            return {}
        rows = (
            await session.exec(select(self.model).where(col(self.model.id).in_(ids)))
        ).all()
        return {row.id: await self.source_label(session, row) for row in rows}

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        """The entity's name in the review queue and the « Traductions » tab."""
        del session
        return str(getattr(entity, "name", "") or getattr(entity, "title", "") or "")

    async def load_source(
        self, session: AsyncSession, entity: Any, lang: str
    ) -> TranslationSource:
        texts = _texts_of(entity, self.translation_fields)
        return TranslationSource(
            entity_type=self.entity_type,
            entity=entity,
            lang=lang,
            texts=texts,
            glossary=_glossary(
                *(await self.glossary_terms(session, entity)), texts=texts
            ),
            current=translated_values(
                getattr(entity, "translations", None), self.translation_fields, lang
            ),
            label=await self.source_label(session, entity),
        )

    async def write_translation(
        self,
        session: AsyncSession,
        source: TranslationSource,
        kept: dict[str, Any],
        actor: User,
    ) -> None:
        entity = source.entity
        own, complete = own_texts(source, kept)
        merged = _merged_entry(entity.translations, source.lang, own, complete=complete)
        await self.save_translations(session, entity, merged, actor)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        """Write the whole ``translations`` mapping through the type's own
        save service (cleaned and stamped there). Commits."""
        raise NotImplementedError(self.entity_type)

    # -- advise -------------------------------------------------------------

    def advice_texts(self, sent: dict[str, str], entity: Any) -> dict[str, str]:
        """The texts an advice reads: the form's (saved or not), the stored
        ones when the form sent none; the type's fields only, capped."""
        names = self.field_names
        texts = {
            k: str(v).strip()[:BLOG_BODY_MAX]
            for k, v in sent.items()
            if k in names and str(v or "").strip()
        }
        if not texts:
            texts = {
                k: str(v).strip()[:BLOG_BODY_MAX]
                for k, v in self.current_texts(entity).items()
                if str(v or "").strip()
            }
        return {k: texts[k] for k in names if k in texts}

    def _advice_tokens(self, kind: str, texts: dict[str, str]) -> tuple[int, int]:
        size = sum(len(v) for v in texts.values())
        read = 5_000 + size // 3
        written = 3_000 + (size // 3 if kind == "proofread" else 0)
        return read, written

    def _advice_estimate(
        self, model: str, kind: str, texts: dict[str, str]
    ) -> tuple[Decimal, tuple[int, int]]:
        read, written = self._advice_tokens(kind, texts)
        estimated = max(
            costs.estimate(model),
            costs.estimate(model, input_tokens=read, output_tokens=written),
        )
        return estimated, (read, written)

    async def _advice_inputs(
        self, session: AsyncSession, ask: Any, actor: User
    ) -> tuple[Any, dict[str, str], FactSheet]:
        entity = await self.load(session, ask.entity_id)
        if entity is None:
            raise self.not_found(ask.entity_id)
        self.check_entity_access(actor, entity)
        texts = self.advice_texts(ask.texts, entity)
        if not texts:
            raise advice_empty(self.entity_type)
        sheet = await self.sheet(session, entity)
        return entity, texts, sheet

    async def request_advice(
        self, session: AsyncSession, ask: Any, actor: User
    ) -> AiGeneration:
        """Check, reserve the budget, record the generation (with the
        form's texts until it runs) and queue it."""
        from app.features.ai_writing.run import interactive_model, reserve_and_enqueue

        _entity, texts, sheet = await self._advice_inputs(session, ask, actor)
        kind = str(ask.advice_kind or "")
        model, effort = await interactive_model(session)
        estimated, _tokens = self._advice_estimate(model, kind, texts)
        task = self.task_for("advise")
        generation = AiGeneration(
            task=task,
            entity_type=self.entity_type,
            entity_id=ask.entity_id,
            lang=default_locale(),
            mode="interactive",
            model_requested=model,
            effort=self.advise_effort or effort,
            prompt_version=prompts.VERSION_BY_TASK[task],
            facts_digest=sheet.digest,
            instructions=(ask.instructions or "").strip()[:1000] or None,
            # The form's texts until it runs, then their digest only
            # (``drop_form_texts``, whatever the outcome).
            options={"kind": kind, "texts": texts, "texts_private": True},
            requested_by_id=actor.id,
            estimated_usd=estimated,
        )
        return await reserve_and_enqueue(session, generation)

    async def preview_advice(
        self, session: AsyncSession, ask: Any, actor: User, model: str
    ) -> tuple[FactSheet, Decimal, tuple[int, int]]:
        _entity, texts, sheet = await self._advice_inputs(session, ask, actor)
        estimated, tokens = self._advice_estimate(model, str(ask.advice_kind), texts)
        return sheet, estimated, tokens

    def advice_outcome(
        self, kind: str, output: TextAdviceCopy, texts: dict[str, str], sheet: FactSheet
    ) -> dict[str, Any]:
        """The answer kept on the generation (an ``AdviceResult``): each
        suggestion checked (a price, a contact, a fact absent from the data;
        a « [À COMPLÉTER » marker removed or changed blocks)."""
        suggestions: list[AdviceSuggestion] = []
        issues: list[Issue] = []
        for item in output.suggestions:
            if len(suggestions) >= SUGGESTIONS_MAX:
                break
            field = item.field.strip()
            original, replacement = item.original, item.replacement
            if kind == "proofread":
                if (
                    field not in texts
                    or not original.strip()
                    or original == replacement
                ):
                    continue
            elif not (replacement.strip() or original.strip()):
                continue
            index = len(suggestions)
            found = original in texts.get(field, "") if kind == "proofread" else True
            own: list[Issue] = []
            if kind == "proofread" and not markers_kept(original, replacement):
                own.append(Issue(f"suggestion:{index}", "legal_marker_changed", True))
            if kind != "proofread" and legal_markers(replacement):
                own.append(Issue(f"suggestion:{index}", "legal_marker_changed", True))
            text = replacement.strip() or original.strip()
            for issue in check_field(
                field or "text", text, sheet, spec=FieldSpec("text")
            ):
                if issue.code in {"too_long", "language", "html_removed"}:
                    continue
                if issue.code == "placeholder" and legal_markers(original):
                    continue  # the marker the passage already had
                if kind != "proofread" and issue.code not in {"price", "contact"}:
                    continue  # « what is missing » names facts not given yet
                own.append(
                    Issue(
                        f"suggestion:{index}", issue.code, issue.blocking, issue.detail
                    )
                )
            issues.extend(own)
            suggestions.append(
                AdviceSuggestion(
                    text=text,
                    reason=item.reason.strip()[:200],
                    field=field if field in texts else None,
                    original=original if kind == "proofread" else None,
                    found=found,
                    severity="warning" if any(i.blocking for i in own) else "info",
                )
            )
        if sheet.suspicious:
            issues.append(Issue("_sheet", "source_suspicious", False, None))
        result = AdviceResult(
            mode="advise",
            kind=kind,
            lang=default_locale(),
            fields={},
            suggestions=suggestions,
            warnings=[DraftWarning.model_validate(i.as_dict()) for i in issues],
            missing_facts=[],
            notes=[n.strip()[:300] for n in output.notes if n and n.strip()][:20],
        )
        return result.model_dump(mode="json")

    async def run_advice(
        self, session: AsyncSession, generation: AiGeneration
    ) -> AiGeneration:
        """The ARQ side of an advice. Commits; never writes the entity."""
        from app.features.ai_writing.run import close, finish_generation, finish_run

        options = dict(generation.options or {})
        kind = str(options.get("kind") or "")
        texts = {k: str(v) for k, v in dict(options.get("texts") or {}).items()}
        entity = await self.load(session, generation.entity_id)
        if entity is None or kind not in self.advice_kinds or not texts:
            finish_generation(
                generation,
                GenerationStatus.FAILED,
                error_code=self.not_found_code
                if entity is None
                else "ai.task.unsupported",
            )
            return await close(session, generation)
        generation.status = GenerationStatus.RUNNING.value
        generation = await close(session, generation)
        entity = await self.load(session, generation.entity_id)
        assert entity is not None
        sheet = await self.sheet(session, entity)
        for text in texts.values():
            sheet.index.add(neutralise(text))
        style = str(await runtime_settings.get("ai_style_notes", session) or "")
        result = await client.call_structured(
            system=prompts.system_blocks(style, task=generation.task),
            user=prompts_texts.advice_user_turn(
                kind,
                facts=sheet.render(),
                texts=texts,
                instructions=generation.instructions,
            ),
            schema=TextAdviceCopy,
            model=generation.model_requested,
            effort=generation.effort or "medium",
        )
        generation.facts_digest = sheet.digest
        if result.status == "refused":
            finish_generation(generation, GenerationStatus.REFUSED, result=result)
        elif result.status != "succeeded" or not isinstance(
            result.output, TextAdviceCopy
        ):
            finish_generation(generation, GenerationStatus.FAILED, result=result)
        else:
            generation.result = self.advice_outcome(kind, result.output, texts, sheet)
            finish_generation(generation, GenerationStatus.SUCCEEDED, result=result)
        # The journal keeps the form's texts as a digest and a length only.
        generation.options = {
            **options,
            "texts": {
                k: {"sha256": _digest(v), "length": len(v)} for k, v in texts.items()
            },
            "texts_dropped_at": datetime.now(UTC).isoformat(),
        }
        generation = await close(session, generation)
        return await finish_run(
            session,
            generation,
            result,
            extra={"task": generation.task, "mode": kind, "lang": generation.lang},
        )


__all__ = [
    "CURRENT_TEXT_MAX",
    "FORBIDDEN_FACT_WORDS",
    "SUGGESTIONS_MAX",
    "SheetBuilder",
    "TextAdapter",
    "advice_empty",
]
