"""Legal identity of the publisher, stored in the database (L1).

This information (company name, registration, host, dates) is **deployment
data**, not code: this repository is a template, and writing it in the sources
would make every installation edit them.

It lives in ``system_settings``, editable from the back office without a
redeployment. Two surfaces read it:

* the storefront (terms of sale, legal notice, privacy) through the public
  endpoint ``GET /system/settings``: this information is public by nature,
  publishing it is even a legal obligation;
* invoices, which freeze a copy when they are issued.

One source at run time, then: an invoice and a legal notice can no longer
state different addresses.

The ``INVOICE_SELLER_*`` variables only **seed** the database at the first
start, so that an existing deployment does not start from nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings


@dataclass(frozen=True)
class LegalSettingSpec:
    """One piece of identity: its wording in the back office and its seed.

    ``description`` is the English wording; the back office translates it
    from its settings catalogue, entry ``text_key`` or else ``key``.
    """

    key: str
    description: str
    #: Name of the environment setting used as the first value, if any.
    seed_from_setting: str | None = None
    #: Catalogue entry of the wording, when it depends on the territory.
    text_key: str | None = None


#: Display order in the back office: identity, then contact, then content.
LEGAL_SETTINGS: tuple[LegalSettingSpec, ...] = (
    LegalSettingSpec(
        "legal_trading_name",
        "Trading name shown on the site and on invoices",
        "INVOICE_SELLER_NAME",
    ),
    LegalSettingSpec("legal_form", "Legal form (SARL, SAS…)"),
    LegalSettingSpec(
        "legal_share_capital",
        "Share capital (amount only, in the reference currency)",
    ),
    LegalSettingSpec(
        "legal_head_office_address",
        "Full address of the registered office",
        "INVOICE_SELLER_ADDRESS",
    ),
    LegalSettingSpec(
        "legal_rc_number",
        settings.territory_profile.registry_label,
        text_key=f"legal_rc_number.{settings.territory_profile.code}",
    ),
    LegalSettingSpec(
        "legal_tahiti_number",
        settings.territory_profile.registration_label,
        "INVOICE_SELLER_REGISTRATION",
        text_key=f"legal_tahiti_number.{settings.territory_profile.code}",
    ),
    LegalSettingSpec("legal_tax_id", "Tax identifier"),
    LegalSettingSpec(
        "legal_contact_email", "General contact e-mail", "INVOICE_SELLER_EMAIL"
    ),
    LegalSettingSpec(
        "legal_contact_phone",
        "Contact telephone shown on the site and on invoices, in international "
        "format (+country code, then the number)",
        "INVOICE_SELLER_PHONE",
    ),
    LegalSettingSpec(
        "legal_publication_director",
        "Publication director (natural person responsible for the content)",
    ),
    LegalSettingSpec("legal_host_name", "Company name of the site's host"),
    LegalSettingSpec("legal_host_address", "Address of the host"),
    LegalSettingSpec("legal_host_contact", "Website or telephone of the host"),
    LegalSettingSpec("legal_support_email", "After-sales service e-mail"),
    LegalSettingSpec(
        "legal_cgv_version_date", "Effective date of the version of the terms of sale"
    ),
    LegalSettingSpec(
        "legal_privacy_updated_date",
        "Date of the last update of the privacy policy",
    ),
    LegalSettingSpec(
        "legal_delivery_reservation_delay",
        "Time allowed to state a reservation at delivery (e.g. 3 working days)",
    ),
    LegalSettingSpec(
        "legal_withdrawal_regime",
        "Withdrawal regime applicable to distance selling in French Polynesia — "
        "TO BE VALIDATED BY A LEGAL ADVISER",
    ),
    LegalSettingSpec(
        "legal_mediation_scheme",
        "Applicable consumer mediation scheme — TO BE VALIDATED",
    ),
    LegalSettingSpec(
        "legal_invoice_retention",
        "Retention period of invoicing data (e.g. 10 years)",
    ),
    LegalSettingSpec(
        "legal_technical_log_retention",
        "Retention period of technical logs (e.g. 12 months)",
    ),
    LegalSettingSpec(
        "legal_payment_terms",
        "Payment terms shown at the bottom of invoices",
    ),
    LegalSettingSpec(
        "legal_late_penalty_terms",
        "Late payment penalties shown at the bottom of invoices",
    ),
)

LEGAL_SETTING_KEYS: frozenset[str] = frozenset(spec.key for spec in LEGAL_SETTINGS)

#: Subset without which an invoice is not a valid accounting document: who
#: sells, where, and under which number.
REQUIRED_FOR_INVOICING: tuple[str, ...] = (
    "legal_trading_name",
    "legal_head_office_address",
    "legal_tahiti_number",
)


def seed_value_for(spec: LegalSettingSpec) -> str:
    """First value of a key, taken from the environment when it has one."""
    if spec.seed_from_setting is None:
        return ""
    return str(getattr(settings, spec.seed_from_setting, "") or "").strip()


async def load_legal_identity(session: AsyncSession) -> dict[str, str]:
    """Every known identity value, by key.

    Missing or empty keys are not returned: the caller decides how to show a
    gap (red placeholder on the storefront, marker on the PDF), which is
    better than a silent empty string.
    """
    from app.core import runtime_settings

    values = await runtime_settings.get_many(sorted(LEGAL_SETTING_KEYS), session)
    return {
        key: str(value) for key, value in values.items() if str(value or "").strip()
    }


def missing_for_invoicing(identity: dict[str, str]) -> list[str]:
    """Keys required for invoicing that are still empty."""
    return [key for key in REQUIRED_FOR_INVOICING if not identity.get(key, "").strip()]
