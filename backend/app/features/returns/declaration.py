"""The withdrawal declaration, as the customer makes it.

The return form shows :func:`declaration_intro` above a withdrawal; the
request keeps the full text (:func:`declaration_text`: the sentence, the
order, the dates and the units), its version and the moment it was made —
the proof that the right was exercised, kept with the return. Rendered in the
order's language.

The signature line names the customer. When the account is erased,
:func:`redact_signature` replaces that name with a neutral mention and keeps
the rest (sentence, order, dates, units, version, moment): the proof that the
right was exercised stays, the person does not.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from app.core.i18n import format_date, resolve_locale

#: Changes whenever the wording below changes (the request keeps it).
DECLARATION_VERSION = "2026-12"

_TEXTS: dict[str, tuple[str, str]] = {
    "intro": (
        "I hereby give notice that I withdraw from my contract for the sale "
        "of the goods below.",
        "Je vous notifie par la présente ma rétractation du contrat portant "
        "sur la vente des biens ci-dessous.",
    ),
    "order": (
        "Order {order} of {ordered_on}, delivered on {delivered_on}.",
        "Commande {order} du {ordered_on}, livrée le {delivered_on}.",
    ),
    "line": ("- {name} × {quantity}", "- {name} × {quantity}"),
    "signed": ("{name}, on {date}.", "{name}, le {date}."),
    "erased": ("(erased account)", "(compte supprimé)"),
}
#: What follows the name in the signature line, per language.
_SIGNED_SEPARATORS = (", on ", ", le ")


def _text(key: str, lang: str, **values: object) -> str:
    english, french = _TEXTS[key]
    return (french if lang == "fr" else english).format(**values)


def declaration_intro(lang: str | None) -> str:
    return _text("intro", resolve_locale(lang))


def declaration_text(
    *,
    lang: str | None,
    order_ref: str,
    ordered_at: datetime | None,
    delivered_at: datetime | None,
    lines: Sequence[tuple[str, int]],
    customer_name: str,
    declared_at: datetime,
) -> str:
    """The whole declaration: sentence, order and dates, units, signature."""
    locale = resolve_locale(lang)

    def day(value: datetime | None) -> str:
        return format_date(value, locale) if value else "—"

    parts = [
        _text("intro", locale),
        _text(
            "order",
            locale,
            order=order_ref,
            ordered_on=day(ordered_at),
            delivered_on=day(delivered_at),
        ),
        *(_text("line", locale, name=name, quantity=qty) for name, qty in lines),
        _text("signed", locale, name=customer_name, date=day(declared_at)),
    ]
    return "\n".join(parts)


def redact_signature(text: str, lang: str | None) -> str:
    """The declaration with the signer's name (or e-mail) replaced by a
    neutral mention; the date of the signature is kept."""
    locale = resolve_locale(lang)
    lines = text.split("\n")
    last = lines[-1]
    anonymous = _text("erased", locale)
    for separator in _SIGNED_SEPARATORS:
        _, found, date_part = last.rpartition(separator)
        if found:
            lines[-1] = f"{anonymous}{separator}{date_part}"
            break
    else:
        lines[-1] = anonymous
    return "\n".join(lines)


__all__ = [
    "DECLARATION_VERSION",
    "declaration_intro",
    "declaration_text",
    "redact_signature",
]
