"""Payment instructions shown and e-mailed to the customer, editable in base.

Each offline method (cash, cheque, transfer, purchase order) comes with a
default text, in each language of the shop (:data:`DEFAULT_INSTRUCTIONS`):
like the e-mails, it is content the server renders in the customer's
language. The shop replaces it from the back-office (Paramètres) with its
own: office address and opening hours for cash, payee name and postal address
for cheques, IBAN / BIC / account holder for transfers. An empty setting keeps
the default text.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.i18n import default_locale, request_locale

#: The default instructions of each offline payment type, per language.
DEFAULT_INSTRUCTIONS: dict[str, dict[str, str]] = {
    "manual_check": {
        "fr": (
            "Veuillez libeller votre chèque à l'ordre du marchand et l'envoyer "
            "à l'adresse postale indiquée. Votre commande sera validée à "
            "réception et après encaissement du chèque."
        ),
        "en": (
            "Please make your cheque payable to the merchant and send it to "
            "the postal address given. Your order will be validated once the "
            "cheque has been received and cashed."
        ),
    },
    "manual_transfer": {
        "fr": (
            "Veuillez effectuer un virement bancaire vers le compte indiqué en "
            "mentionnant la référence de paiement. Votre commande sera validée "
            "dès réception du virement."
        ),
        "en": (
            "Please make a bank transfer to the account given, quoting the "
            "payment reference. Your order will be validated as soon as the "
            "transfer is received."
        ),
    },
    "manual_cash": {
        "fr": (
            "Réglez votre commande en espèces à notre bureau, en une ou "
            "plusieurs fois. Chaque versement vous est confirmé par e-mail ; "
            "la commande est validée dès que le montant dû est atteint."
        ),
        "en": (
            "Pay for your order in cash at our office, in one or several "
            "instalments. Each payment is confirmed to you by e-mail; the "
            "order is validated as soon as the amount due is reached."
        ),
    },
    "po_public": {
        "fr": (
            "Veuillez téléverser votre bon de commande signé (PDF, JPG ou PNG) "
            "afin que notre équipe puisse valider votre demande. "
            "Votre commande sera confirmée après vérification du document."
        ),
        "en": (
            "Please upload your signed purchase order (PDF, JPG or PNG) so "
            "that our team can validate your request. Your order will be "
            "confirmed once the document has been checked."
        ),
    },
}


def default_instructions(provider_code: str, lang: str | None = None) -> str:
    """The default instructions of ``provider_code`` in ``lang`` (the
    request's language when not given), else in the shop's default language;
    empty for a type that has none."""
    texts = DEFAULT_INSTRUCTIONS.get(provider_code)
    if not texts:
        return ""
    return (
        texts.get(lang or request_locale())
        or texts.get(default_locale())
        or next(iter(texts.values()))
    )


@dataclass(frozen=True)
class PaymentInstructionSpec:
    provider_code: str
    description: str

    @property
    def key(self) -> str:
        return f"payment_instructions_{self.provider_code}"


PAYMENT_INSTRUCTION_SETTINGS: tuple[PaymentInstructionSpec, ...] = (
    PaymentInstructionSpec(
        "manual_cash",
        "Instructions of the cash payment (address of the office, opening "
        "hours). Empty = default text",
    ),
    PaymentInstructionSpec(
        "manual_check",
        "Instructions of the payment by cheque (payee, postal address). Empty = "
        "default text",
    ),
    PaymentInstructionSpec(
        "manual_transfer",
        "Instructions of the bank transfer (account holder, IBAN, BIC, reference "
        "to state). Empty = default text",
    ),
)


def instruction_key(provider_code: str) -> str:
    return f"payment_instructions_{provider_code}"


async def load_payment_instructions(
    session: AsyncSession, provider_code: str
) -> str | None:
    """The shop's own instructions for ``provider_code``, or None (default)."""
    from app.core import runtime_settings

    key = instruction_key(provider_code)
    if runtime_settings.spec_for(key) is None:
        return None
    value = str(await runtime_settings.get(key, session) or "").strip()
    return value or None
