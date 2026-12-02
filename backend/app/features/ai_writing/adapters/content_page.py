"""Editable pages (« Qui sommes-nous », « Livraison »…): the title and the
body (lot 6, step 2), and advice (proofreading, missing information).

**Legal pages** (``LEGAL_TEMPLATE_SLUGS``: CGV, legal notice, privacy) are
advice only: a fill is refused (422 ``ai.legal_fill_refused``), at request
and at accept; any suggestion that removes or changes a « [À COMPLÉTER : …] »
marker is flagged as blocking. The AI never rewrites a legal text.

The facts are the page's address, the shop's identity (name, trading name,
legal form: no address, no number, no contact), its delivery modes and its
payment methods (names only, never an amount); the owner's notes come as
``H`` lines. Saved through ``page_update`` (the admin's own ``PUT`` path).
"""

from __future__ import annotations

from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.content_i18n import CONTENT_PAGE_FIELDS
from app.core.errors import AppError
from app.features.ai_writing.adapters._text import SheetBuilder, TextAdapter
from app.features.ai_writing.facts import FactSheet
from app.features.ai_writing.images import EntityImage, html_images
from app.features.ai_writing.registry import FieldSpec
from app.features.ai_writing.validate import Issue, markers_kept
from app.features.content.legal_templates import LEGAL_TEMPLATE_SLUGS
from app.features.content.models import ContentPage
from app.features.content.page_update import update_page_texts
from app.features.user.models.user import User

#: Delivery modes and payment methods listed, at most.
MODES_MAX = 12

CONTENT_PAGE_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("title", 200, single_line=True),
    FieldSpec("body_html", html=True),
)
#: How a delivery route's mode reads.
DELIVERY_MODES: dict[str, str] = {
    "air": "avion",
    "sea": "bateau",
    "road": "route",
    "pickup": "retrait",
}


def is_legal(page: Any) -> bool:
    return str(getattr(page, "slug", "") or "") in LEGAL_TEMPLATE_SLUGS


def legal_fill_refused(slug: str) -> AppError:
    return AppError(
        code="ai.legal_fill_refused",
        status_code=422,
        message="A legal page is never written by the AI: ask for advice instead.",
        details={"slug": slug[:120]},
    )


async def _names(session: AsyncSession, model: Any, *where: Any) -> list[Any]:
    return list((await session.exec(select(model).where(*where))).all())


async def page_sheet(
    session: AsyncSession,
    page: ContentPage,
    current: dict[str, Any],
    *,
    human_facts: str | None = None,
) -> FactSheet:
    from app.features.payment.models.payment_method import PaymentMethod
    from app.features.shipping.models.route import ShippingRoute
    from app.features.system.legal_identity import load_legal_identity

    sheet = SheetBuilder("content_page")
    sheet.add("Lien de la page", f"/pages/{page.slug}", identity=True)
    if is_legal(page):
        sheet.add("Page légale", "oui (textes juridiques)", identity=True)
    shop = await runtime_settings.get("shop_name", session)
    sheet.add("Nom de la boutique", shop, identity=True)
    identity = await load_legal_identity(session)
    sheet.add("Raison sociale", identity.get("legal_trading_name"), identity=True)
    sheet.add("Forme juridique", identity.get("legal_form"), identity=True)
    routes = await _names(
        session,
        ShippingRoute,
        col(ShippingRoute.is_to_customer).is_(True),
        col(ShippingRoute.is_active).is_(True),
    )
    for route in sorted(routes, key=lambda r: r.name)[:MODES_MAX]:
        mode = DELIVERY_MODES.get(str(route.mode or ""), str(route.mode or ""))
        sheet.add("Mode de livraison", f"{route.name} ({mode})" if mode else route.name)
    methods = await _names(
        session, PaymentMethod, col(PaymentMethod.is_active).is_(True)
    )
    for method in sorted(methods, key=lambda m: (m.sort_order, m.name))[:MODES_MAX]:
        sheet.add("Moyen de paiement", method.name)
    return sheet.build(current, human_facts=human_facts)


class ContentPageAdapter(TextAdapter):
    entity_type = "content_page"
    task = "page_copy"
    advise_task = "page_advice"
    modes = ("fill", "advise")
    advice_kinds = ("proofread", "missing_info", "image_plan", "image_check")
    # Lot 6, step 3: a placement plan and the check before publishing.
    image_kinds = ("image_plan", "image_check")
    pickable_media_kinds = ("page",)
    fields = CONTENT_PAGE_FIELD_SPECS
    translation_fields = CONTENT_PAGE_FIELDS
    translation_html = ("body_html",)
    not_found_code = "content_page.not_found"
    not_found_message = "Page not found."
    model = ContentPage
    subject = "an editable page of the shop"
    thin_code = "no_text"
    hints = {
        "title": "The page's title.",
        "body_html": "The page's text, organised with h2 parts.",
    }

    async def load(self, session: AsyncSession, entity_id: Any) -> Any | None:
        page = await session.get(ContentPage, entity_id)
        return page if page is not None and page.is_active else None

    def images(self, entity: Any) -> list[EntityImage]:
        """The images of the page's text."""
        return html_images(entity.body_html)

    def check_fill(self, entity: Any) -> None:
        if is_legal(entity):
            raise legal_fill_refused(entity.slug)

    def check_translate(self, entity: Any) -> None:
        """A legal text is never rewritten by the AI, in any language: its
        « [À COMPLÉTER : …] » markers would not survive a translation."""
        self.check_fill(entity)

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await page_sheet(
            session, entity, self.current_texts(entity), human_facts=human_facts
        )

    def thin_data(self, sheet: FactSheet, min_facts: int) -> bool:
        """No text yet and no note from the owner: the model would only have
        the shop's name and modes to write a whole page from."""
        del min_facts
        return not str(sheet.current.get("body_html") or "").strip() and not sheet.human

    def extra_checks(self, fields: dict[str, Any], sheet: FactSheet) -> list[Issue]:
        """A « [À COMPLÉTER : …] » marker of the current text is kept as is."""
        body = fields.get("body_html")
        if body is not None and not markers_kept(sheet.current.get("body_html"), body):
            return [Issue("body_html", "legal_marker_changed", True)]
        return []

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await update_page_texts(session, entity, actor, kept)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await update_page_texts(session, entity, actor, translations=translations)


__all__ = [
    "CONTENT_PAGE_FIELD_SPECS",
    "ContentPageAdapter",
    "is_legal",
    "legal_fill_refused",
    "page_sheet",
]
