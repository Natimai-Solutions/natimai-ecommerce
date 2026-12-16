"""Wording of the wallet and loyalty movements the shop writes itself.

The ``reason`` of a movement is content the customer reads in their account,
like an e-mail: it is worded here, server-side, in the customer's language at
the time of the movement (the order's language, else the language of the
request, else the customer's saved one, else the shop's default). A reason
typed by an administrator stays as typed.
"""

from __future__ import annotations

from typing import Any

from app.core.i18n import resolve_locale

#: key → language → template
REASONS: dict[str, dict[str, str]] = {
    "order": {
        "en": "Order {order}",
        "fr": "Commande {order}",
    },
    "order_refund": {
        "en": "Refund: order {order}",
        "fr": "Remboursement : commande {order}",
    },
    "points_converted": {
        "en": "Conversion of {points} loyalty points",
        "fr": "Conversion de {points} points de fidélité",
    },
    "converted_to_credit": {
        "en": "Store credit of {amount} {currency}",
        "fr": "Avoir de {amount} {currency}",
    },
    "gift_card": {
        "en": "Gift card {code}",
        "fr": "Carte cadeau {code}",
    },
    "voucher": {
        "en": "Voucher {code}",
        "fr": "Bon d'achat {code}",
    },
    "gift_card_refunded": {
        "en": "Gift card {code} refunded",
        "fr": "Carte cadeau {code} remboursée",
    },
}


def ledger_reason(key: str, *locales: object, **values: Any) -> str:
    """The reason ``key`` in the first supported language of ``locales``
    (else the shop's default), filled with ``values``."""
    texts = REASONS[key]
    template = texts.get(resolve_locale(*locales)) or texts["en"]
    return template.format(**values)
