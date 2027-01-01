"""The catalogue of runtime settings (R5): what the owner edits in base.

Each entry is a :class:`~app.core.runtime_settings.SettingSpec`. Keys already
stored by earlier versions keep their name (``pricing_*``, ``legal_*``,
``tax_*``, ``payment_*``, ``customs_free_countries``, ``social_webhook_url``,
``default_display_currency``) so no data moves.

What stays in the environment: infrastructure, secrets and integration
credentials, the structural choices of the deployment (territory profile,
``SHOP_MODE``, reference currency…) and the e-mail provider (a strict
``Literal``, N13). The module switches (``module.*``) have their own registry
and screen (``modules.py``).

Imported lazily by ``app.core.runtime_settings`` on first use.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.config import settings
from app.core.i18n import SUPPORTED_LOCALES
from app.core.runtime_settings import SettingSpec, register, register_hook
from app.features.ai_writing.costs import MODEL_CHOICES
from app.features.payment.services.provider_settings import (
    PSP_DEFAULTS,
    PSP_LABELS,
)
from app.features.payment.services.provider_settings import (
    setting_key as psp_setting_key,
)
from app.features.product.services.pricing_parameters import (
    PRICING_SETTINGS,
    ROUNDING_MODE_CHOICES,
    ROUNDING_MODE_KEY,
    ROUNDING_STEP_CHOICES,
    ROUNDING_STEP_KEY,
)
from app.features.system.legal_identity import LEGAL_SETTINGS
from app.features.system.payment_instructions import PAYMENT_INSTRUCTION_SETTINGS
from app.features.system.shop_identity import STORE_TYPES, check_opening_hours

#: Categories, in display order: ``key → (label, help)``.
CATEGORIES: dict[str, tuple[str, str]] = {
    "shop": ("Shop", "Name, contact addresses, version of the terms of sale."),
    "legal": (
        "Legal identity",
        "Published on the storefront (legal notice, terms of sale) and frozen on "
        "every invoice.",
    ),
    "local": (
        "Physical shop and local search",
        "Address, opening hours and area served by the shop: structured data of "
        "the storefront (search engines), footer and mention of the place in "
        "titles. Keep them identical, word for word, to the Google Business "
        "Profile listing. An empty field is not shown.",
    ),
    "pricing": (
        "Prices",
        "Parameters of the price formula: a change reprices the catalogue.",
    ),
    "tax": ("Taxes", "Rates applied by default (codes of the VAT rates)."),
    "invoice": ("Invoices", "Mentions printed on invoices."),
    "payment": (
        "Payment",
        "Enabled providers and instructions of manual payments.",
    ),
    "notifications": ("Notifications", "E-mails and alerts sent by the shop."),
    "messaging": (
        "Messaging",
        "Hours, displayed response time and retention of conversations.",
    ),
    "orders": (
        "Orders and stock",
        "Reservations, abandoned carts, checks.",
    ),
    "suppliers": ("Suppliers", "Synchronisation and import of catalogues."),
    "icecat": ("Icecat", "Enrichment of product sheets."),
    "ai": (
        "AI",
        "AI writing (module “AI writing”): model, effort, monthly cap. The API "
        "key stays in the server's environment.",
    ),
    "logistics": ("Logistics", "Customs and grouped departures."),
    "display": (
        "Display",
        "Languages and currencies offered to the visitor of the storefront.",
    ),
    "security": ("Security", "Permissions and retention of the audit log."),
    "loyalty": (
        "Gift cards and loyalty",
        "Validity of gift cards and vouchers, loyalty points.",
    ),
}

ZERO = Decimal("0")


def _d(value: str | int) -> Decimal:
    return Decimal(str(value))


async def _reprice(_session: Any, spec: SettingSpec, _resolved: Any) -> None:
    from app.tasks.pricing_tasks import schedule_price_refresh

    await schedule_price_refresh(reason=f"system_setting:{spec.key}")


register_hook("reprice", _reprice)


# --------------------------------------------------------------------------
# Boutique

register(
    SettingSpec(
        "shop_name",
        "str",
        "shop",
        "Shop name",
        "Shown in e-mails, in the header of the storefront and in the "
        "administrators' authentication app.",
        env="SHOP_NAME",
        public=True,
        max_length=100,
        order=10,
    ),
    SettingSpec(
        "shop_social_links",
        "list",
        "shop",
        "Social networks",
        "https addresses of the shop's pages (Facebook, Instagram…), one per "
        "line: search engines link them to the shop (structured data of the home "
        "page).",
        default=[],
        public=True,
        max_length=2000,
        order=15,
    ),
    SettingSpec(
        "shop_logo_media_id",
        "str",
        "shop",
        "Logo",
        "Image of the media library (use “Branding”) shown in the header of the "
        "storefront, in e-mails and in PDFs. Empty = the shop name as text. Set "
        "from System → Branding.",
        default="",
        public=True,
        max_length=36,
        order=12,
    ),
    SettingSpec(
        "shop_icon_media_id",
        "str",
        "shop",
        "Site icon",
        "Square image of the media library: favicon and home-screen icon of the "
        "storefront (sizes derived automatically). Empty = default icon. Set "
        "from System → Branding.",
        default="",
        public=True,
        max_length=36,
        order=13,
    ),
    SettingSpec(
        "email_support",
        "str",
        "shop",
        "Customer service e-mail",
        "Address given to customers in e-mails (quotes, payment). Empty = no "
        "address shown.",
        env="EMAIL_SUPPORT",
        format="email",
        max_length=255,
        order=20,
    ),
    SettingSpec(
        "email_contact",
        "str",
        "shop",
        "Contact e-mail",
        "Address shown on the contact page; receives the alerts of the sales "
        "channel of the messaging.",
        env="EMAIL_CONTACT",
        format="email",
        max_length=255,
        order=30,
    ),
    SettingSpec(
        "cgv_version",
        "str",
        "shop",
        "Version of the terms of sale",
        "Version accepted by the customer and recorded on every order. To change "
        "with every new version of the terms of sale.",
        env="CGV_VERSION",
        public=True,
        max_length=40,
        order=40,
    ),
)

# --------------------------------------------------------------------------
# Identité légale (public by nature, seeded once from INVOICE_SELLER_*)

register(
    *(
        SettingSpec(
            spec.key,
            "text"
            if spec.key.endswith(("address", "terms", "regime", "scheme"))
            else "str",
            "legal",
            spec.description,
            "",
            default="",
            public=True,
            seed_env=spec.seed_from_setting,
            max_length=2000,
            order=index,
            text_key=spec.text_key,
        )
        for index, spec in enumerate(LEGAL_SETTINGS)
    )
)

# --------------------------------------------------------------------------
# Boutique physique et référencement local (the phone is the legal identity's
# ``legal_contact_phone``, the social links ``shop_social_links``)

register(
    SettingSpec(
        "shop_store_type",
        "str",
        "local",
        "Type of shop",
        "schema.org type announced to search engines when an address is filled "
        "in: Store (shop), ComputerStore (computers), ElectronicsStore "
        "(electronics).",
        default="Store",
        public=True,
        choices=STORE_TYPES,
        order=10,
    ),
    SettingSpec(
        "shop_street_address",
        "str",
        "local",
        "Address (street)",
        "Number, street, building of the shop or of the pickup point, as written "
        "on the Google Business Profile listing. Empty = no address published "
        "(online shop only).",
        default="",
        public=True,
        max_length=200,
        order=20,
    ),
    SettingSpec(
        "shop_postal_code",
        "str",
        "local",
        "Postcode",
        "Postcode of the shop.",
        default="",
        public=True,
        max_length=20,
        order=30,
    ),
    SettingSpec(
        "shop_locality",
        "str",
        "local",
        "Town",
        "Town of the shop: published address and “In-store pickup: …” of the footer.",
        default="",
        public=True,
        max_length=100,
        order=40,
    ),
    SettingSpec(
        "shop_region",
        "str",
        "local",
        "Island or region",
        "Island or region of the shop. It is also the place named in the titles "
        "and descriptions of the storefront (home page, categories, brands); "
        "empty = the name of the shop's country.",
        default="",
        public=True,
        max_length=100,
        order=50,
    ),
    SettingSpec(
        "shop_latitude",
        "decimal",
        "local",
        "Latitude",
        "Position of the shop in decimal degrees (e.g. 48.8566), read on the map "
        "of the Google listing. Published only with the longitude.",
        public=True,
        minimum=_d(-90),
        maximum=_d(90),
        order=60,
    ),
    SettingSpec(
        "shop_longitude",
        "decimal",
        "local",
        "Longitude",
        "Position of the shop in decimal degrees (e.g. 2.3522). Published only "
        "with the latitude.",
        public=True,
        minimum=_d(-180),
        maximum=_d(180),
        order=70,
    ),
    SettingSpec(
        "shop_opening_hours",
        "text",
        "local",
        "Opening hours",
        "One line per group of days: the days then one or more time ranges, e.g. "
        "“Mon-Fri 07:30-11:30 13:00-17:00” and “Sat 08:00-12:00” (or “Monday to "
        "Friday: 8h - 17h”). Days in French or in English (lun, mar… or Mon, "
        "Tue…), “-”, “au” or “to” for a run of days, “,” for a list. A day left "
        "out is closed. The same as on the Google listing.",
        default="",
        public=True,
        max_length=1000,
        check=check_opening_hours,
        order=80,
    ),
    SettingSpec(
        "shop_areas_served",
        "list",
        "local",
        "Areas served",
        "Islands, towns or regions delivered, one per line: footer and "
        "structured data (areaServed).",
        default=[],
        public=True,
        max_length=1000,
        order=90,
    ),
    SettingSpec(
        "shop_in_store_pickup",
        "bool",
        "local",
        "In-store pickup",
        "Customers can collect their order at the shop: the footer shows "
        "“In-store pickup:” followed by the town.",
        default=False,
        public=True,
        order=100,
    ),
    SettingSpec(
        "shop_google_business_url",
        "str",
        "local",
        "Google Business Profile listing",
        "https address of the shop's Google listing: linked to the shop in the "
        "structured data (sameAs), like the social networks.",
        default="",
        public=True,
        format="url",
        max_length=500,
        order=110,
    ),
)

# --------------------------------------------------------------------------
# Prix

register(
    *(
        SettingSpec(
            spec.key,
            "decimal",
            "pricing",
            (
                "Payment commission (%)"
                if "commission" in spec.key
                else "Exchange-rate safety margin (%)"
            ),
            spec.description,
            default=spec.default,
            minimum=spec.minimum,
            below=spec.below,
            on_change=("reprice",),
            order=index * 10,
            extra={"unit": "%"},
        )
        for index, spec in enumerate(PRICING_SETTINGS)
    ),
    SettingSpec(
        "insurance_rate_pct",
        "decimal",
        "pricing",
        "Transport insurance (%)",
        "Insurance rate of import freight, in % of the value of the goods (part "
        "of the CIF base of customs). 0 = not charged. Changing this value "
        "recalculates every price.",
        env="INSURANCE_RATE_PCT",
        minimum=ZERO,
        below=_d(100),
        on_change=("reprice",),
        order=30,
        extra={"unit": "%"},
    ),
    SettingSpec(
        ROUNDING_STEP_KEY,
        "str",
        "pricing",
        "Rounding of calculated prices (step)",
        "Rounds the price including tax of products with a calculated price "
        "(import, local) to a multiple of this step, in units of the reference "
        "currency (e.g. step 100: 163 754 → 163 800). 0 = no rounding. Fixed "
        "prices typed by hand are never rounded; group discounts and promotions "
        "then apply to the rounded price. Safeguard: the step used never exceeds "
        "1 % of the price (an item at 4 990 is rounded to 10, an item at 150 is "
        "not). A step applies from 100 times its value: 10 from 1 000, 50 from 5 "
        "000, 100 from 10 000, 500 from 50 000, 1000 from 100 000; below, the "
        "largest step allowed is used. Changing this value recalculates every "
        "price.",
        default="100",
        choices=ROUNDING_STEP_CHOICES,
        on_change=("reprice",),
        order=40,
    ),
    SettingSpec(
        ROUNDING_MODE_KEY,
        "str",
        "pricing",
        "Rounding direction",
        "up = upwards (the price is never below the calculated price: the margin "
        "is kept, recommended); nearest = to the nearest (can lower the price by "
        "half a step at most). No effect when the step is 0. Changing this value "
        "recalculates every price.",
        default="up",
        choices=ROUNDING_MODE_CHOICES,
        on_change=("reprice",),
        order=50,
    ),
)

# --------------------------------------------------------------------------
# Taxes

register(
    SettingSpec(
        "tax_default_code",
        "str",
        "tax",
        "Default rate of items",
        "Code of the VAT rate applied when neither the item nor its category "
        "states one. Changing this value recalculates every price.",
        env="DEFAULT_TAX_CODE",
        upper=True,
        max_length=50,
        on_change=("reprice",),
        order=10,
    ),
    SettingSpec(
        "tax_fees_code",
        "str",
        "tax",
        "Rate of fees",
        "Code of the VAT rate of fees (delivery, payment, deposit) on invoices.",
        env="INVOICE_FEES_TAX_CODE",
        upper=True,
        max_length=50,
        order=20,
    ),
)

# --------------------------------------------------------------------------
# Factures

register(
    SettingSpec(
        "invoice_legal_footer",
        "text",
        "invoice",
        "Invoice footer",
        "Free mentions added at the bottom of every invoice.",
        env="INVOICE_LEGAL_FOOTER",
        max_length=2000,
        order=10,
    ),
)

# --------------------------------------------------------------------------
# Paiement

register(
    *(
        SettingSpec(
            psp_setting_key(code),
            "bool",
            "payment",
            f"{PSP_LABELS[code]} enabled",
            "Credentials stay in the environment: a provider enabled without "
            "credentials remains unavailable.",
            default=default,
            order=index,
        )
        for index, (code, default) in enumerate(PSP_DEFAULTS.items())
    ),
    *(
        SettingSpec(
            spec.key,
            "text",
            "payment",
            {
                "manual_cash": "Instructions — cash",
                "manual_check": "Instructions — cheque",
                "manual_transfer": "Instructions — bank transfer",
            }.get(spec.provider_code, spec.provider_code),
            spec.description,
            default="",
            max_length=2000,
            order=10 + index,
        )
        for index, spec in enumerate(PAYMENT_INSTRUCTION_SETTINGS)
    ),
)

register(
    SettingSpec(
        "payment_auto_capture_status",
        "str",
        "payment",
        "Automatic capture of card authorisations",
        "With PayZen's manual validation, the card is only authorised at "
        "checkout: the debit (capture) leaves by itself when the order reaches "
        "this step or a later one. Empty = capture by hand from Payments.",
        default="InTransit",
        choices=(
            "",
            "OrderedFromSupplier",
            "InTransit",
            "AtCustoms",
            "Received",
            "ReadyForPickup",
            "Delivered",
        ),
        order=20,
    ),
    SettingSpec(
        "payment_void_on_cancel",
        "bool",
        "payment",
        "Release the card authorisation on cancellation",
        "An order cancelled before capture releases the hold on the customer's "
        "card (the authorisation is voided at the provider).",
        default=True,
        order=21,
    ),
    SettingSpec(
        "payment_authorization_validity_days",
        "int",
        "payment",
        "Validity of a card authorisation (days)",
        "Beyond it, the customer's bank releases the hold and the capture fails. "
        "The day before, an alert goes to the operations webhook for every "
        "authorisation not captured. 0 = no alert.",
        default=7,
        minimum=ZERO,
        maximum=_d(30),
        order=22,
        extra={"unit": "days"},
    ),
)

# --------------------------------------------------------------------------
# Cartes cadeaux et fidélité (R8 / confort — commerce)

register(
    SettingSpec(
        "gift_card_validity_months",
        "int",
        "loyalty",
        "Validity of a gift card (months)",
        "Period during which a code bought in the shop or issued without a date "
        "from the admin can be credited to an account. 0 = no limit.",
        default=12,
        minimum=ZERO,
        maximum=_d(120),
        order=1,
        extra={"unit": "months"},
    ),
    SettingSpec(
        "loyalty_enabled",
        "bool",
        "loyalty",
        "Loyalty programme",
        "Every paid order earns points (gift cards and fees excluded), taken "
        "back in proportion to a refund; the customer converts them into store "
        "credit from their account. Disabled: nothing is earned, existing "
        "balances stay convertible later.",
        default=False,
        public=True,
        order=2,
    ),
    SettingSpec(
        "loyalty_amount_per_point",
        "decimal",
        "loyalty",
        "Purchase amount for 1 point",
        "1 point per slice of this amount (goods including tax, discounts deducted).",
        default=_d(100),
        minimum=Decimal("0.01"),
        public=True,
        order=3,
    ),
    SettingSpec(
        "loyalty_point_value",
        "decimal",
        "loyalty",
        "Value of a point in store credit",
        "What a point is worth once converted into store credit.",
        default=_d(1),
        minimum=Decimal("0.01"),
        public=True,
        order=4,
    ),
    SettingSpec(
        "loyalty_min_points_to_convert",
        "int",
        "loyalty",
        "Minimum points to convert",
        default=100,
        minimum=Decimal(1),
        public=True,
        order=5,
    ),
)

# --------------------------------------------------------------------------
# Notifications

register(
    SettingSpec(
        "notifications_email_enabled",
        "bool",
        "notifications",
        "E-mails to customers",
        "Order, payment and shipping confirmations, quotes, stock alerts. "
        "Disabled: no customer e-mail is sent.",
        env="PAYMENT_NOTIFICATIONS_EMAIL_ENABLED",
        order=10,
    ),
    SettingSpec(
        "notifications_slack_enabled",
        "bool",
        "notifications",
        "Slack alerts",
        "Slack message on every payment (address of the webhook below).",
        env="PAYMENT_NOTIFICATIONS_SLACK_ENABLED",
        order=20,
    ),
    SettingSpec(
        "notifications_slack_webhook_url",
        "str",
        "notifications",
        "Slack webhook",
        "https address of the Slack incoming webhook.",
        env="PAYMENT_NOTIFICATIONS_SLACK_WEBHOOK_URL",
        format="url",
        secret=True,
        max_length=500,
        order=30,
    ),
)

# --------------------------------------------------------------------------
# Messagerie (chantier accueil et messagerie, lot MSG1)

register(
    SettingSpec(
        "messaging_hours_start",
        "str",
        "messaging",
        "Start of hours",
        "Time at which the team starts answering (HH:MM, shop time). Shown on "
        "the contact page and in the messaging.",
        default="08:00",
        public=True,
        max_length=5,
        order=10,
    ),
    SettingSpec(
        "messaging_hours_end",
        "str",
        "messaging",
        "End of hours",
        "Time at which the team stops (HH:MM, shop time), after the start: "
        "otherwise the hours 08:00–17:00 apply.",
        default="17:00",
        public=True,
        max_length=5,
        order=20,
    ),
    SettingSpec(
        "messaging_days",
        "list",
        "messaging",
        "Working days",
        "Days on which the team answers (1 = Monday … 7 = Sunday).",
        default=["1", "2", "3", "4", "5"],
        public=True,
        choices=("1", "2", "3", "4", "5", "6", "7"),
        order=30,
    ),
    SettingSpec(
        "messaging_response_time_mode",
        "str",
        "messaging",
        "Displayed response time",
        "“fixed”: the time set below. “measured”: the time kept in 80 % of cases "
        "over 90 days, in working hours, from 20 conversations — never better "
        "than the time set.",
        default="fixed",
        choices=("fixed", "measured"),
        order=40,
    ),
    SettingSpec(
        "messaging_response_time_hours",
        "int",
        "messaging",
        "Response time (hours)",
        "Time announced to the customer, and cap of the measured time.",
        default=24,
        minimum=Decimal("1"),
        maximum=Decimal("720"),
        order=50,
    ),
    SettingSpec(
        "messaging_release_after_days",
        "int",
        "messaging",
        "Automatic release (days)",
        "A conversation taken in charge and left unanswered for this number of "
        "days goes back to “To do”.",
        default=3,
        minimum=Decimal("1"),
        maximum=Decimal("60"),
        order=60,
    ),
    SettingSpec(
        "messaging_retention_customer_days",
        "int",
        "messaging",
        "Retention — customers (days)",
        "Retention period of a customer's settled conversation, after its last "
        "message (5 years by default: ordinary limitation period, to be "
        "confirmed by the legal review).",
        default=1826,
        minimum=Decimal("30"),
        maximum=Decimal("3653"),
        order=70,
    ),
    SettingSpec(
        "messaging_retention_guest_days",
        "int",
        "messaging",
        "Retention — visitors (days)",
        "Retention period of the conversation of a visitor without an account, "
        "after its last message.",
        default=183,
        minimum=Decimal("7"),
        maximum=Decimal("3653"),
        order=80,
    ),
)

# --------------------------------------------------------------------------
# Commandes et stock

register(
    SettingSpec(
        "stock_reservation_ttl_hours",
        "int",
        "orders",
        "Stock reservation time (hours)",
        "Stock reserved by an order whose payment has no outcome is released "
        "after this time. 0 = never.",
        env="STOCK_RESERVATION_TTL_HOURS",
        minimum=ZERO,
        maximum=_d(24 * 60),
        order=10,
        extra={"unit": "h"},
    ),
    SettingSpec(
        "dashboard_low_stock_threshold",
        "int",
        "orders",
        "Low stock threshold (dashboard)",
        "A product sold from stock with at most this number of sellable units "
        "left counts in “Low stock” on the dashboard.",
        default=2,
        minimum=ZERO,
        maximum=_d(10_000),
        order=15,
        extra={"unit": "units"},
    ),
    SettingSpec(
        "restock_default_threshold",
        "int",
        "orders",
        "Default restock threshold (local stock)",
        "An item kept in stock at the warehouse is to be restocked when its "
        "local stock falls to this number of units or below (list “To restock” "
        "of the inventory, daily e-mail to the preparers). The threshold typed "
        "on an item wins. 0 = no default rule.",
        default=0,
        minimum=ZERO,
        maximum=_d(1_000_000),
        order=16,
        extra={"unit": "units"},
    ),
    SettingSpec(
        "cart_abandonment_reminder_delay_hours",
        "int",
        "orders",
        "Abandoned cart reminder (hours)",
        "Idle time before the reminder e-mail. 0 = no reminder.",
        env="CART_ABANDONMENT_REMINDER_DELAY_HOURS",
        minimum=ZERO,
        maximum=_d(24 * 30),
        order=20,
        extra={"unit": "h"},
    ),
    SettingSpec(
        "cart_abandonment_max_age_days",
        "int",
        "orders",
        "Maximum age of a reminded cart (days)",
        "An older cart is no longer reminded.",
        env="CART_ABANDONMENT_MAX_AGE_DAYS",
        minimum=_d(1),
        maximum=_d(365),
        order=30,
        extra={"unit": "days"},
    ),
    SettingSpec(
        "return_withdrawal_days",
        "int",
        "orders",
        "Withdrawal period (days)",
        "A private customer can withdraw during this number of days after "
        "delivery (the order moving to “Delivered”). Regime to be validated by "
        "the legal adviser. 0 = no withdrawal (only returns for a defect or a "
        "delivery error stay open).",
        default=14,
        public=True,
        minimum=ZERO,
        maximum=_d(365),
        order=70,
        extra={"unit": "days"},
    ),
    SettingSpec(
        "return_address",
        "text",
        "orders",
        "Return address",
        "Where the customer sends back or drops the parcel; given in the e-mail "
        "accepting the return.",
        default="",
        max_length=1000,
        order=71,
    ),
    SettingSpec(
        "return_instructions",
        "text",
        "orders",
        "Return instructions",
        "Packaging, accessories, return number to write on the parcel… Given in "
        "the e-mail accepting the return.",
        default="",
        max_length=2000,
        order=72,
    ),
    SettingSpec(
        "checkout_supplier_availability_check",
        "bool",
        "orders",
        "Check supplier availability at payment",
        "Asks the supplier before the payment of items without own stock.",
        env="CHECKOUT_SUPPLIER_AVAILABILITY_CHECK",
        order=40,
    ),
    SettingSpec(
        "checkout_supplier_check_timeout_seconds",
        "float",
        "orders",
        "Maximum time of this check (seconds)",
        "Beyond it, the order goes on without the supplier's answer.",
        env="CHECKOUT_SUPPLIER_CHECK_TIMEOUT_SECONDS",
        minimum=_d(1),
        maximum=_d(60),
        order=50,
        extra={"unit": "s"},
    ),
    SettingSpec(
        "quote_validity_days",
        "int",
        "orders",
        "Validity of a quote (days)",
        "Period proposed when a quote is issued (editable quote by quote). "
        "Supplier prices and exchange rates move: 15 days by default.",
        default=15,
        minimum=_d(1),
        maximum=_d(365),
        order=60,
        extra={"unit": "days"},
    ),
)

# --------------------------------------------------------------------------
# Fournisseurs

register(
    SettingSpec(
        "supplier_delisting_grace_hours",
        "int",
        "suppliers",
        "Time before an item that disappeared is withdrawn (hours)",
        "An item absent from the supplier's catalogue for this time is deactivated.",
        env="SUPPLIER_DELISTING_GRACE_HOURS",
        minimum=ZERO,
        maximum=_d(24 * 90),
        order=10,
        extra={"unit": "h"},
    ),
    SettingSpec(
        "supplier_file_import_inline_max_rows",
        "int",
        "suppliers",
        "Immediate import up to (rows)",
        "Beyond it, the file import runs as a background task.",
        env="SUPPLIER_FILE_IMPORT_INLINE_MAX_ROWS",
        minimum=_d(1),
        maximum=_d(100_000),
        order=20,
    ),
    SettingSpec(
        "supplier_file_import_max_rows",
        "int",
        "suppliers",
        "Maximum size of an imported file (rows)",
        "A longer file is refused.",
        env="SUPPLIER_FILE_IMPORT_MAX_ROWS",
        minimum=_d(1),
        maximum=_d(5_000_000),
        order=30,
    ),
)

# --------------------------------------------------------------------------
# Icecat

register(
    SettingSpec(
        "icecat_use_open",
        "bool",
        "icecat",
        "Open Icecat (free)",
        "Disabled: Full Icecat (subscription, credentials required).",
        env="ICECAT_USE_OPEN",
        order=10,
    ),
    SettingSpec(
        "icecat_language",
        "str",
        "icecat",
        "Language of product sheets",
        "Icecat language code of the imported descriptions.",
        env="ICECAT_LANGUAGE",
        choices=("fr", "en", "de", "es", "it", "nl", "pt"),
        order=20,
    ),
    SettingSpec(
        "icecat_enrichment_interval_hours",
        "int",
        "icecat",
        "Automatic enrichment every (hours)",
        "Frequency of the processing of items not yet enriched. 0 = never.",
        env="ICECAT_ENRICHMENT_CRON_INTERVAL_HOURS",
        minimum=ZERO,
        maximum=_d(24 * 7),
        order=30,
        extra={"unit": "h"},
    ),
    SettingSpec(
        "icecat_batch_enrich_limit",
        "int",
        "icecat",
        "Items per batch",
        "Number of items enriched per run.",
        env="ICECAT_BATCH_ENRICH_LIMIT",
        minimum=_d(1),
        maximum=_d(1000),
        order=40,
    ),
    SettingSpec(
        "icecat_enrichment_retry_cooldown_days",
        "int",
        "icecat",
        "New attempt after (days)",
        "An item without an Icecat match is retried only after this time.",
        env="ICECAT_ENRICHMENT_RETRY_COOLDOWN_DAYS",
        minimum=ZERO,
        maximum=_d(365),
        order=50,
        extra={"unit": "days"},
    ),
)

# --------------------------------------------------------------------------
# IA (rédaction) — no secret here: ANTHROPIC_API_KEY stays in the environment.

_AI_EFFORTS = ("low", "medium", "high")

register(
    SettingSpec(
        "ai_model",
        "str",
        "ai",
        "Model, sheet by sheet",
        "claude-opus-5-5: best French; claude-sonnet-5-5: half the price; "
        "claude-haiku-5-5: very cheap, French to be checked.",
        default="claude-opus-5-5",
        choices=MODEL_CHOICES,
        order=10,
    ),
    SettingSpec(
        "ai_effort",
        "str",
        "ai",
        "Effort, sheet by sheet",
        "Depth of thinking: low, medium or high (more expensive).",
        default="medium",
        choices=_AI_EFFORTS,
        order=20,
    ),
    SettingSpec(
        "ai_batch_model",
        "str",
        "ai",
        "Model of batches",
        "Model of batch processing (half price).",
        default="claude-opus-5-5",
        choices=MODEL_CHOICES,
        order=30,
    ),
    SettingSpec(
        "ai_batch_effort",
        "str",
        "ai",
        "Effort of batches",
        "Depth of thinking of batch processing.",
        default="low",
        choices=_AI_EFFORTS,
        order=40,
    ),
    SettingSpec(
        "ai_monthly_budget_usd",
        "decimal",
        "ai",
        "Monthly cap (USD)",
        "Maximum spend per calendar month, sheet by sheet and batches included: "
        "beyond it, requests are refused. The journal is in dollars, like the "
        "Anthropic invoice.",
        default=Decimal("50"),
        minimum=ZERO,
        maximum=_d(10_000),
        order=50,
        extra={"unit": "USD"},
    ),
    SettingSpec(
        "ai_budget_alert_pct",
        "int",
        "ai",
        "Alert at (% of the cap)",
        "An alert is sent once a month when the spend reaches this percentage of "
        "the cap.",
        default=80,
        minimum=_d(1),
        maximum=_d(100),
        order=60,
        extra={"unit": "%"},
    ),
    SettingSpec(
        "ai_batch_max_items",
        "int",
        "ai",
        "Maximum size of a batch",
        "Maximum number of sheets proposed in a single batch.",
        default=300,
        minimum=_d(1),
        maximum=_d(5000),
        order=70,
    ),
    SettingSpec(
        "ai_min_facts",
        "int",
        "ai",
        "Minimum facts without Icecat",
        "Below this number of facts, a product without an Icecat sheet is not "
        "sent (“insufficient data”); the admin can force a title and a summary.",
        default=5,
        minimum=ZERO,
        maximum=_d(100),
        order=80,
    ),
    SettingSpec(
        "ai_web_research",
        "bool",
        "ai",
        "Read the official site of brands",
        "Before writing the page of a brand whose official site is filled in, "
        "Claude reads this site and only it; every fact kept is cited with its "
        "page. About 0.05 to 0.30 USD more per page.",
        default=True,
        order=85,
    ),
    SettingSpec(
        "ai_web_model",
        "str",
        "ai",
        "Model reading the site",
        "Model that reads the brand's official site before writing "
        "(claude-sonnet-5-5: good compromise).",
        default="claude-sonnet-5-5",
        choices=MODEL_CHOICES,
        order=86,
    ),
    SettingSpec(
        "ai_style_notes",
        "text",
        "ai",
        "House tone",
        "Style instructions added to the prompt (formal address, mentions "
        "specific to Polynesia, expressions to avoid…). Neither prices nor "
        "contact details.",
        default="",
        max_length=2000,
        order=90,
    ),
)

# --------------------------------------------------------------------------
# Logistique

register(
    SettingSpec(
        "customs_free_countries",
        "list",
        "logistics",
        "Countries without customs",
        "ISO country codes (comma-separated) whose suppliers are treated as "
        "local: neither customs nor import freight in the price, even when they "
        "are not in the country of the main warehouse (e.g. customs union). "
        "Empty = only the country of the main warehouse is local. Changing this "
        "value recalculates every price.",
        default=[],
        upper=True,
        on_change=("reprice",),
        order=10,
    ),
    SettingSpec(
        "social_webhook_url",
        "str",
        "logistics",
        "Webhook of departure reminders",
        "https URL of a webhook (Make, Zapier, Slack, IFTTT…) receiving the "
        "reminders of grouped departures: {text, link, image_url, departure}. "
        "Only the hosts of OUTBOUND_WEBHOOK_ALLOWED_HOSTS are accepted.",
        default="",
        format="url",
        secret=True,
        max_length=500,
        order=20,
    ),
)

# --------------------------------------------------------------------------
# Affichage

register(
    SettingSpec(
        "shop_default_locale",
        "str",
        "display",
        "Default language",
        "Language of the storefront, of e-mails and of documents when the "
        "visitor has chosen none (neither a saved preference nor a browser "
        "language that is offered).",
        env="SHOP_DEFAULT_LOCALE",
        public=True,
        choices=SUPPORTED_LOCALES,
        order=1,
    ),
    SettingSpec(
        "shop_locales",
        "list",
        "display",
        "Languages offered",
        "Languages offered to the visitor in the selector of the storefront, "
        "among those shipped with the interface (fr, en). The default language "
        "is always offered. Adding a new language remains a translation job of "
        "the interface (i18n files, e-mail templates).",
        env="SHOP_LOCALES",
        public=True,
        choices=SUPPORTED_LOCALES,
        order=2,
    ),
    SettingSpec(
        "operator_locale",
        "str",
        "display",
        "Operator's language",
        "Language of the alerts (webhook) and of the notifications sent to the "
        "shop's team. Empty: the shop's default language.",
        env="OPERATOR_LOCALE",
        choices=SUPPORTED_LOCALES,
        order=3,
    ),
    SettingSpec(
        "default_display_currency",
        "str",
        "display",
        "Default display currency",
        "Currency offered to the visitor who has chosen none (ISO code, e.g. "
        "XPF, EUR): the reference currency or a currency offered to the visitor "
        "(screen Exchange rates).",
        default=settings.REFERENCE_CURRENCY,
        public=True,
        upper=True,
        max_length=3,
        order=10,
    ),
    SettingSpec(
        "hidden_display_currencies",
        "list",
        "display",
        "Currencies not offered to the visitor",
        "ISO codes of the currencies that have an exchange rate (useful to "
        "calculate supplier prices) but that the storefront does not offer as a "
        "display currency. Managed from the screen Exchange rates (“Disable”).",
        default=[],
        upper=True,
        order=20,
    ),
)

# --------------------------------------------------------------------------
# Sécurité

register(
    SettingSpec(
        "captcha_turnstile_site_key",
        "str",
        "security",
        "Turnstile — site key",
        "Public key of the Cloudflare Turnstile widget shown on the public forms "
        "of the storefront (sign-up, stock alert of a visitor, quote without an "
        "account). Empty = no captcha.",
        default="",
        public=True,
        max_length=100,
        order=1,
    ),
    SettingSpec(
        "captcha_turnstile_secret",
        "str",
        "security",
        "Turnstile — secret key",
        "Secret key checked with Cloudflare on every submission of a public "
        "form. Empty = no check (rate limits remain).",
        default="",
        secret=True,
        max_length=100,
        order=2,
    ),
    SettingSpec(
        "enable_group_permissions",
        "bool",
        "security",
        "Permissions by group",
        "Applies the rights of user groups to the generic CRUD screens "
        "(otherwise: administrator only).",
        env="ENABLE_GROUP_PERMISSIONS",
        order=10,
    ),
    SettingSpec(
        "audit_log_retention_days",
        "int",
        "security",
        "Retention of the audit log (days)",
        "Older entries are deleted every night. 0 = keep everything.",
        env="AUDIT_LOG_RETENTION_DAYS",
        minimum=ZERO,
        maximum=_d(3650),
        order=20,
        extra={"unit": "days"},
    ),
)


__all__ = ["CATEGORIES"]
