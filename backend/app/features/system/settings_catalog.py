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
    "shop": ("Boutique", "Nom, adresses de contact, version des CGV."),
    "legal": (
        "Identité légale",
        "Publiée sur la vitrine (mentions légales, CGV) et figée sur chaque facture.",
    ),
    "local": (
        "Boutique physique et référencement local",
        "Adresse, horaires et zone desservie de la boutique : données "
        "structurées de la vitrine (moteurs de recherche), pied de page et "
        "mention du lieu dans les titres. À garder identiques, mot pour mot, "
        "à la fiche Google Business Profile. Un champ vide n'est pas affiché.",
    ),
    "pricing": (
        "Prix",
        "Paramètres de la formule de prix : une modification recalcule le catalogue.",
    ),
    "tax": ("Taxes", "Taux appliqués par défaut (codes des taux de TVA)."),
    "invoice": ("Factures", "Mentions imprimées sur les factures."),
    "payment": (
        "Paiement",
        "Prestataires activés et instructions des paiements manuels.",
    ),
    "notifications": ("Notifications", "E-mails et alertes envoyés par la boutique."),
    "messaging": (
        "Messagerie",
        "Horaires, délai de réponse affiché et conservation des conversations.",
    ),
    "orders": (
        "Commandes et stock",
        "Réservations, paniers abandonnés, vérifications.",
    ),
    "suppliers": ("Fournisseurs", "Synchronisation et import des catalogues."),
    "icecat": ("Icecat", "Enrichissement des fiches produit."),
    "ai": (
        "IA",
        "Rédaction IA (module « Rédaction IA ») : modèle, effort, plafond "
        "mensuel. La clé d'API reste dans l'environnement du serveur.",
    ),
    "logistics": ("Logistique", "Douane et départs groupés."),
    "display": (
        "Affichage",
        "Langues et devises proposées au visiteur de la vitrine.",
    ),
    "security": ("Sécurité", "Permissions et conservation du journal d'audit."),
    "loyalty": (
        "Cartes cadeaux et fidélité",
        "Validité des cartes cadeaux et bons d'achat, points de fidélité.",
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
        "Nom de la boutique",
        "Affiché dans les e-mails, l'en-tête de la vitrine et l'application "
        "d'authentification des administrateurs.",
        env="SHOP_NAME",
        public=True,
        max_length=100,
        order=10,
    ),
    SettingSpec(
        "shop_social_links",
        "list",
        "shop",
        "Réseaux sociaux",
        "Adresses https des pages de la boutique (Facebook, Instagram…), une "
        "par ligne : les moteurs de recherche les relient à la boutique "
        "(données structurées de l'accueil).",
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
        "Image de la médiathèque (usage « Identité visuelle ») affichée dans "
        "l'en-tête de la vitrine, les e-mails et les PDF. Vide = le nom de la "
        "boutique en texte. Se règle depuis Système → Identité visuelle.",
        default="",
        public=True,
        max_length=36,
        order=12,
    ),
    SettingSpec(
        "shop_icon_media_id",
        "str",
        "shop",
        "Icône du site",
        "Image carrée de la médiathèque : favicon et icône d'écran d'accueil de la "
        "vitrine (tailles dérivées automatiquement). Vide = icône par défaut. Se "
        "règle depuis Système → Identité visuelle.",
        default="",
        public=True,
        max_length=36,
        order=13,
    ),
    SettingSpec(
        "email_support",
        "str",
        "shop",
        "E-mail du service client",
        "Adresse indiquée aux clients dans les e-mails (devis, paiement). "
        "Vide = aucune adresse affichée.",
        env="EMAIL_SUPPORT",
        format="email",
        max_length=255,
        order=20,
    ),
    SettingSpec(
        "email_contact",
        "str",
        "shop",
        "E-mail de contact",
        "Adresse affichée sur la page de contact ; reçoit les alertes du canal "
        "commercial de la messagerie.",
        env="EMAIL_CONTACT",
        format="email",
        max_length=255,
        order=30,
    ),
    SettingSpec(
        "cgv_version",
        "str",
        "shop",
        "Version des CGV",
        "Version acceptée par le client et enregistrée sur chaque commande. "
        "À changer à chaque nouvelle version des conditions générales.",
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
        "Type de commerce",
        "Type schema.org annoncé aux moteurs de recherche quand une adresse est "
        "renseignée : Store (commerce), ComputerStore (informatique), "
        "ElectronicsStore (électronique).",
        default="Store",
        public=True,
        choices=STORE_TYPES,
        order=10,
    ),
    SettingSpec(
        "shop_street_address",
        "str",
        "local",
        "Adresse (rue)",
        "Numéro, rue, bâtiment de la boutique ou du point de retrait, tel "
        "qu'écrit sur la fiche Google Business Profile. Vide = aucune adresse "
        "publiée (boutique en ligne seulement).",
        default="",
        public=True,
        max_length=200,
        order=20,
    ),
    SettingSpec(
        "shop_postal_code",
        "str",
        "local",
        "Code postal",
        "Code postal de la boutique.",
        default="",
        public=True,
        max_length=20,
        order=30,
    ),
    SettingSpec(
        "shop_locality",
        "str",
        "local",
        "Ville",
        "Commune de la boutique : adresse publiée et « Retrait en boutique : … » du "
        "pied de page.",
        default="",
        public=True,
        max_length=100,
        order=40,
    ),
    SettingSpec(
        "shop_region",
        "str",
        "local",
        "Île ou région",
        "Île ou région de la boutique. C'est aussi le lieu cité dans les "
        "titres et descriptions de la vitrine (accueil, catégories, marques) ; "
        "vide = le nom du pays de la boutique.",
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
        "Position de la boutique en degrés décimaux (ex. 48.8566), relevée sur "
        "la carte de la fiche Google. Publiée seulement avec la longitude.",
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
        "Position de la boutique en degrés décimaux (ex. 2.3522). Publiée "
        "seulement avec la latitude.",
        public=True,
        minimum=_d(-180),
        maximum=_d(180),
        order=70,
    ),
    SettingSpec(
        "shop_opening_hours",
        "text",
        "local",
        "Horaires d'ouverture",
        "Une ligne par groupe de jours : les jours puis une ou plusieurs plages, "
        "ex. « lun-ven 07:30-11:30 13:00-17:00 » et « sam 08:00-12:00 » (ou "
        "« Lundi au vendredi : 8h - 17h »). Jours en français ou en anglais "
        "(lun, mar… ou Mon, Tue…), « - » ou « au » pour une suite de jours, "
        "« , » pour une liste. Un jour absent est fermé. Les mêmes que sur la "
        "fiche Google.",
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
        "Zones desservies",
        "Îles, communes ou régions livrées, une par ligne : pied de page et "
        "données structurées (areaServed).",
        default=[],
        public=True,
        max_length=1000,
        order=90,
    ),
    SettingSpec(
        "shop_in_store_pickup",
        "bool",
        "local",
        "Retrait en boutique",
        "Les clients peuvent retirer leur commande à la boutique : le pied de "
        "page affiche « Retrait en boutique : » suivi de la ville.",
        default=False,
        public=True,
        order=100,
    ),
    SettingSpec(
        "shop_google_business_url",
        "str",
        "local",
        "Fiche Google Business Profile",
        "Adresse https de la fiche Google de la boutique : reliée à la boutique "
        "dans les données structurées (sameAs), comme les réseaux sociaux.",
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
                "Commission de paiement (%)"
                if "commission" in spec.key
                else "Marge de sécurité sur le change (%)"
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
        "Assurance transport (%)",
        "Taux d'assurance du fret import, en % de la valeur des marchandises "
        "(entre dans l'assiette CAF de la douane). 0 = non facturée. Modifier "
        "cette valeur recalcule tous les prix.",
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
        "Arrondi des prix calculés (pas)",
        "Arrondit le prix TTC des produits au prix calculé (import, local) à un "
        "multiple de ce pas, en unités de la devise de référence (ex. pas 100 : "
        "163 754 → 163 800). 0 = pas d'arrondi. Les prix fixes saisis à la main "
        "ne sont jamais arrondis ; les remises de groupe et promotions "
        "s'appliquent ensuite au prix arrondi. Garde-fou : le pas utilisé ne "
        "dépasse pas 1 % du prix (un article à 4 990 est arrondi à 10, un "
        "article à 150 ne l'est pas). Un pas s'applique à partir de 100 fois "
        "sa valeur : 10 dès 1 000, 50 dès 5 000, 100 dès 10 000, 500 dès "
        "50 000, 1000 dès 100 000 ; en dessous, le plus grand pas permis est "
        "utilisé. Modifier cette valeur recalcule tous les prix.",
        default="100",
        choices=ROUNDING_STEP_CHOICES,
        on_change=("reprice",),
        order=40,
    ),
    SettingSpec(
        ROUNDING_MODE_KEY,
        "str",
        "pricing",
        "Sens de l'arrondi",
        "up = au-dessus (le prix n'est jamais inférieur au prix calculé : la "
        "marge est préservée, recommandé) ; nearest = au plus proche (peut "
        "baisser le prix d'un demi-pas au plus). Sans effet si le pas est 0. "
        "Modifier cette valeur recalcule tous les prix.",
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
        "Taux par défaut des articles",
        "Code du taux de TVA appliqué quand ni l'article ni sa catégorie n'en "
        "précisent. Modifier cette valeur recalcule tous les prix.",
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
        "Taux des frais",
        "Code du taux de TVA des frais (livraison, paiement, acompte) sur les "
        "factures.",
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
        "Pied de facture",
        "Mentions libres ajoutées en bas de chaque facture.",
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
            f"{PSP_LABELS[code]} activé",
            "Les identifiants restent dans l'environnement : un prestataire "
            "activé sans identifiants reste indisponible.",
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
                "manual_cash": "Instructions — espèces",
                "manual_check": "Instructions — chèque",
                "manual_transfer": "Instructions — virement",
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
        "Capture automatique des autorisations carte",
        "Avec la validation manuelle PayZen, la carte est seulement autorisée au "
        "checkout : le débit (capture) part de lui-même quand la commande atteint "
        "cette étape. Vide = capture à la main depuis Paiements.",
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
        "Libérer l'autorisation carte à l'annulation",
        "Une commande annulée avant capture libère la réservation sur la carte "
        "du client (annulation de l'autorisation chez le prestataire).",
        default=True,
        order=21,
    ),
    SettingSpec(
        "payment_authorization_validity_days",
        "int",
        "payment",
        "Durée de validité d'une autorisation carte (jours)",
        "Au-delà, la banque du client libère la réservation et la capture "
        "échoue. La veille, une alerte part vers le webhook d'exploitation pour "
        "chaque autorisation non capturée. 0 = pas d'alerte.",
        default=7,
        minimum=ZERO,
        maximum=_d(30),
        order=22,
        extra={"unit": "j"},
    ),
)

# --------------------------------------------------------------------------
# Cartes cadeaux et fidélité (R8 / confort — commerce)

register(
    SettingSpec(
        "gift_card_validity_months",
        "int",
        "loyalty",
        "Validité d'une carte cadeau (mois)",
        "Durée pendant laquelle un code acheté en boutique ou émis sans date "
        "depuis l'admin peut être crédité sur un compte. 0 = sans limite.",
        default=12,
        minimum=ZERO,
        maximum=_d(120),
        order=1,
        extra={"unit": "mois"},
    ),
    SettingSpec(
        "loyalty_enabled",
        "bool",
        "loyalty",
        "Programme de fidélité",
        "Chaque commande encaissée rapporte des points (cartes cadeaux et frais "
        "exclus), repris au prorata d'un remboursement ; le client les convertit "
        "en avoir depuis son compte. Désactivé : rien n'est gagné, les soldes "
        "existants restent convertibles plus tard.",
        default=False,
        public=True,
        order=2,
    ),
    SettingSpec(
        "loyalty_amount_per_point",
        "decimal",
        "loyalty",
        "Montant d'achat pour 1 point",
        "1 point par tranche de ce montant (marchandises TTC, remises déduites).",
        default=_d(100),
        minimum=Decimal("0.01"),
        public=True,
        order=3,
    ),
    SettingSpec(
        "loyalty_point_value",
        "decimal",
        "loyalty",
        "Valeur d'un point en avoir",
        "Ce que vaut un point une fois converti en avoir.",
        default=_d(1),
        minimum=Decimal("0.01"),
        public=True,
        order=4,
    ),
    SettingSpec(
        "loyalty_min_points_to_convert",
        "int",
        "loyalty",
        "Minimum de points pour convertir",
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
        "E-mails aux clients",
        "Confirmations de commande, de paiement, d'expédition, devis, alertes "
        "de stock. Désactivé : aucun e-mail client n'est envoyé.",
        env="PAYMENT_NOTIFICATIONS_EMAIL_ENABLED",
        order=10,
    ),
    SettingSpec(
        "notifications_slack_enabled",
        "bool",
        "notifications",
        "Alertes Slack",
        "Message Slack à chaque paiement (adresse du webhook ci-dessous).",
        env="PAYMENT_NOTIFICATIONS_SLACK_ENABLED",
        order=20,
    ),
    SettingSpec(
        "notifications_slack_webhook_url",
        "str",
        "notifications",
        "Webhook Slack",
        "Adresse https du webhook entrant Slack.",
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
        "Début des horaires",
        "Heure à laquelle l'équipe commence à répondre (HH:MM, heure de la "
        "boutique). Affichée sur la page de contact et dans la messagerie.",
        default="08:00",
        public=True,
        max_length=5,
        order=10,
    ),
    SettingSpec(
        "messaging_hours_end",
        "str",
        "messaging",
        "Fin des horaires",
        "Heure à laquelle l'équipe s'arrête (HH:MM, heure de la boutique), "
        "après le début : sinon les horaires 08:00–17:00 s'appliquent.",
        default="17:00",
        public=True,
        max_length=5,
        order=20,
    ),
    SettingSpec(
        "messaging_days",
        "list",
        "messaging",
        "Jours ouvrés",
        "Jours où l'équipe répond (1 = lundi … 7 = dimanche).",
        default=["1", "2", "3", "4", "5"],
        public=True,
        choices=("1", "2", "3", "4", "5", "6", "7"),
        order=30,
    ),
    SettingSpec(
        "messaging_response_time_mode",
        "str",
        "messaging",
        "Délai de réponse affiché",
        "« fixed » : le délai réglé ci-dessous. « measured » : le délai tenu "
        "dans 80 % des cas sur 90 jours, en heures ouvrées, dès 20 "
        "conversations — jamais mieux que le délai réglé.",
        default="fixed",
        choices=("fixed", "measured"),
        order=40,
    ),
    SettingSpec(
        "messaging_response_time_hours",
        "int",
        "messaging",
        "Délai de réponse (heures)",
        "Délai annoncé au client, et plafond du délai mesuré.",
        default=24,
        minimum=Decimal("1"),
        maximum=Decimal("720"),
        order=50,
    ),
    SettingSpec(
        "messaging_release_after_days",
        "int",
        "messaging",
        "Libération automatique (jours)",
        "Une conversation prise en charge sans réponse depuis ce nombre de jours "
        "retourne dans « À traiter ».",
        default=3,
        minimum=Decimal("1"),
        maximum=Decimal("60"),
        order=60,
    ),
    SettingSpec(
        "messaging_retention_customer_days",
        "int",
        "messaging",
        "Conservation — clients (jours)",
        "Durée de conservation d'une conversation réglée d'un client, après son "
        "dernier message (5 ans par défaut : prescription de droit commun, à "
        "confirmer par la relecture juridique).",
        default=1826,
        minimum=Decimal("30"),
        maximum=Decimal("3653"),
        order=70,
    ),
    SettingSpec(
        "messaging_retention_guest_days",
        "int",
        "messaging",
        "Conservation — visiteurs (jours)",
        "Durée de conservation d'une conversation d'un visiteur sans compte, "
        "après son dernier message.",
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
        "Durée de réservation du stock (heures)",
        "Le stock réservé par une commande sans issue de paiement est libéré "
        "après ce délai. 0 = jamais.",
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
        "Seuil de stock bas (tableau de bord)",
        "Un produit vendu sur stock dont il reste au plus ce nombre d'unités "
        "vendables compte dans « Stocks bas » sur le tableau de bord.",
        default=2,
        minimum=ZERO,
        maximum=_d(10_000),
        order=15,
        extra={"unit": "unités"},
    ),
    SettingSpec(
        "restock_default_threshold",
        "int",
        "orders",
        "Seuil de réassort par défaut (stock local)",
        "Un article tenu en stock à l'entrepôt est à réapprovisionner quand "
        "son stock local descend à ce nombre d'unités ou moins (liste "
        "« À réapprovisionner » de l'inventaire, e-mail quotidien aux "
        "préparateurs). Le seuil saisi sur un article l'emporte. 0 = aucune "
        "règle par défaut.",
        default=0,
        minimum=ZERO,
        maximum=_d(1_000_000),
        order=16,
        extra={"unit": "unités"},
    ),
    SettingSpec(
        "cart_abandonment_reminder_delay_hours",
        "int",
        "orders",
        "Relance des paniers abandonnés (heures)",
        "Délai d'inactivité avant l'e-mail de relance. 0 = pas de relance.",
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
        "Âge maximal d'un panier relancé (jours)",
        "Un panier plus ancien n'est plus relancé.",
        env="CART_ABANDONMENT_MAX_AGE_DAYS",
        minimum=_d(1),
        maximum=_d(365),
        order=30,
        extra={"unit": "j"},
    ),
    SettingSpec(
        "return_withdrawal_days",
        "int",
        "orders",
        "Délai de rétractation (jours)",
        "Un particulier peut se rétracter pendant ce nombre de jours après la "
        "livraison (passage de la commande à « Livrée »). Régime à faire "
        "valider par le conseil juridique. 0 = pas de rétractation (seuls les "
        "retours pour défaut ou erreur de livraison restent ouverts).",
        default=14,
        public=True,
        minimum=ZERO,
        maximum=_d(365),
        order=70,
        extra={"unit": "j"},
    ),
    SettingSpec(
        "return_address",
        "text",
        "orders",
        "Adresse de retour",
        "Où le client renvoie ou dépose le colis ; donnée dans l'e-mail "
        "d'acceptation du retour.",
        default="",
        max_length=1000,
        order=71,
    ),
    SettingSpec(
        "return_instructions",
        "text",
        "orders",
        "Consignes de retour",
        "Emballage, accessoires, numéro de retour à écrire sur le colis… "
        "Données dans l'e-mail d'acceptation du retour.",
        default="",
        max_length=2000,
        order=72,
    ),
    SettingSpec(
        "checkout_supplier_availability_check",
        "bool",
        "orders",
        "Vérifier la disponibilité fournisseur au paiement",
        "Interroge le fournisseur avant le paiement des articles sans stock propre.",
        env="CHECKOUT_SUPPLIER_AVAILABILITY_CHECK",
        order=40,
    ),
    SettingSpec(
        "checkout_supplier_check_timeout_seconds",
        "float",
        "orders",
        "Délai maximal de cette vérification (secondes)",
        "Au-delà, la commande continue sans réponse du fournisseur.",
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
        "Validité d'un devis (jours)",
        "Durée proposée à l'émission d'un devis (modifiable devis par devis). "
        "Les prix fournisseur et le change bougent : 15 jours par défaut.",
        default=15,
        minimum=_d(1),
        maximum=_d(365),
        order=60,
        extra={"unit": "j"},
    ),
)

# --------------------------------------------------------------------------
# Fournisseurs

register(
    SettingSpec(
        "supplier_delisting_grace_hours",
        "int",
        "suppliers",
        "Délai avant retrait d'un article disparu (heures)",
        "Un article absent du catalogue fournisseur depuis ce délai est désactivé.",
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
        "Import immédiat jusqu'à (lignes)",
        "Au-delà, l'import de fichier passe en tâche de fond.",
        env="SUPPLIER_FILE_IMPORT_INLINE_MAX_ROWS",
        minimum=_d(1),
        maximum=_d(100_000),
        order=20,
    ),
    SettingSpec(
        "supplier_file_import_max_rows",
        "int",
        "suppliers",
        "Taille maximale d'un fichier importé (lignes)",
        "Un fichier plus long est refusé.",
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
        "Open Icecat (gratuit)",
        "Désactivé : Full Icecat (abonnement, identifiants requis).",
        env="ICECAT_USE_OPEN",
        order=10,
    ),
    SettingSpec(
        "icecat_language",
        "str",
        "icecat",
        "Langue des fiches",
        "Code de langue Icecat des descriptions importées.",
        env="ICECAT_LANGUAGE",
        choices=("fr", "en", "de", "es", "it", "nl", "pt"),
        order=20,
    ),
    SettingSpec(
        "icecat_enrichment_interval_hours",
        "int",
        "icecat",
        "Enrichissement automatique toutes les (heures)",
        "Fréquence du traitement des articles non enrichis. 0 = jamais.",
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
        "Articles par lot",
        "Nombre d'articles enrichis par passage.",
        env="ICECAT_BATCH_ENRICH_LIMIT",
        minimum=_d(1),
        maximum=_d(1000),
        order=40,
    ),
    SettingSpec(
        "icecat_enrichment_retry_cooldown_days",
        "int",
        "icecat",
        "Nouvel essai après (jours)",
        "Un article sans correspondance Icecat n'est réessayé qu'après ce délai.",
        env="ICECAT_ENRICHMENT_RETRY_COOLDOWN_DAYS",
        minimum=ZERO,
        maximum=_d(365),
        order=50,
        extra={"unit": "j"},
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
        "Modèle, fiche par fiche",
        "claude-opus-5-5 : meilleur français ; claude-sonnet-5-5 : moitié "
        "prix ; claude-haiku-5-5 : très bon marché, français à vérifier.",
        default="claude-opus-5-5",
        choices=MODEL_CHOICES,
        order=10,
    ),
    SettingSpec(
        "ai_effort",
        "str",
        "ai",
        "Effort, fiche par fiche",
        "Profondeur de réflexion : low, medium ou high (plus cher).",
        default="medium",
        choices=_AI_EFFORTS,
        order=20,
    ),
    SettingSpec(
        "ai_batch_model",
        "str",
        "ai",
        "Modèle des lots",
        "Modèle des traitements par lot (moitié prix).",
        default="claude-opus-5-5",
        choices=MODEL_CHOICES,
        order=30,
    ),
    SettingSpec(
        "ai_batch_effort",
        "str",
        "ai",
        "Effort des lots",
        "Profondeur de réflexion des traitements par lot.",
        default="low",
        choices=_AI_EFFORTS,
        order=40,
    ),
    SettingSpec(
        "ai_monthly_budget_usd",
        "decimal",
        "ai",
        "Plafond mensuel (USD)",
        "Dépense maximale par mois civil, fiche par fiche et lots compris : "
        "au-delà, les demandes sont refusées. Le journal est en dollars, "
        "comme la facture Anthropic.",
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
        "Alerte à (% du plafond)",
        "Une alerte est envoyée une fois par mois quand la dépense atteint "
        "ce pourcentage du plafond.",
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
        "Taille maximale d'un lot",
        "Nombre maximal de fiches proposées en un seul lot.",
        default=300,
        minimum=_d(1),
        maximum=_d(5000),
        order=70,
    ),
    SettingSpec(
        "ai_min_facts",
        "int",
        "ai",
        "Faits minimum sans Icecat",
        "Sous ce nombre de faits, un produit sans fiche Icecat n'est pas "
        "envoyé (« données insuffisantes ») ; l'admin peut forcer un titre "
        "et un résumé.",
        default=5,
        minimum=ZERO,
        maximum=_d(100),
        order=80,
    ),
    SettingSpec(
        "ai_web_research",
        "bool",
        "ai",
        "Lire le site officiel des marques",
        "Avant de rédiger la page d'une marque dont le site officiel est "
        "renseigné, Claude lit ce site et seulement lui ; chaque fait retenu "
        "est cité avec sa page. Environ 0,05 à 0,30 USD de plus par page.",
        default=True,
        order=85,
    ),
    SettingSpec(
        "ai_web_model",
        "str",
        "ai",
        "Modèle de la lecture du site",
        "Modèle qui lit le site officiel de la marque avant la rédaction "
        "(claude-sonnet-5-5 : bon compromis).",
        default="claude-sonnet-5-5",
        choices=MODEL_CHOICES,
        order=86,
    ),
    SettingSpec(
        "ai_style_notes",
        "text",
        "ai",
        "Ton de la maison",
        "Consignes de style ajoutées au prompt (vouvoiement, mentions "
        "propres à la Polynésie, expressions à éviter…). Ni prix ni "
        "coordonnées.",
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
        "Pays sans douane",
        "Codes pays ISO (séparés par des virgules) dont les fournisseurs sont "
        "traités comme locaux : ni douane ni fret d'import dans le prix, même "
        "s'ils ne sont pas dans le pays de l'entrepôt principal (ex. union "
        "douanière). Vide = seul le pays de l'entrepôt principal est local. "
        "Modifier cette valeur recalcule tous les prix.",
        default=[],
        upper=True,
        on_change=("reprice",),
        order=10,
    ),
    SettingSpec(
        "social_webhook_url",
        "str",
        "logistics",
        "Webhook des rappels de départs",
        "URL https d'un webhook (Make, Zapier, Slack, IFTTT…) recevant les "
        "rappels des départs groupés : {text, link, image_url, departure}. "
        "Seuls les hôtes de OUTBOUND_WEBHOOK_ALLOWED_HOSTS sont acceptés.",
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
        "Langue par défaut",
        "Langue de la vitrine, des e-mails et des documents quand le visiteur "
        "n'en a pas choisi (ni préférence enregistrée, ni langue du navigateur "
        "proposée).",
        env="SHOP_DEFAULT_LOCALE",
        public=True,
        choices=SUPPORTED_LOCALES,
        order=1,
    ),
    SettingSpec(
        "shop_locales",
        "list",
        "display",
        "Langues proposées",
        "Langues offertes au visiteur dans le sélecteur de la vitrine, parmi "
        "celles livrées avec l'interface (fr, en). La langue par défaut est "
        "toujours proposée. Ajouter une nouvelle langue reste un travail de "
        "traduction de l'interface (fichiers i18n, modèles d'e-mails).",
        env="SHOP_LOCALES",
        public=True,
        choices=SUPPORTED_LOCALES,
        order=2,
    ),
    SettingSpec(
        "operator_locale",
        "str",
        "display",
        "Langue de l'exploitant",
        "Langue des alertes (webhook) et des notifications envoyées à l'équipe "
        "de la boutique. Vide : la langue par défaut de la boutique.",
        env="OPERATOR_LOCALE",
        choices=SUPPORTED_LOCALES,
        order=3,
    ),
    SettingSpec(
        "default_display_currency",
        "str",
        "display",
        "Devise d'affichage par défaut",
        "Devise proposée au visiteur qui n'en a pas choisi (code ISO, ex. XPF, "
        "EUR) : la devise de référence ou une devise proposée au visiteur "
        "(écran Taux de change).",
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
        "Devises non proposées au visiteur",
        "Codes ISO des devises qui ont un taux de change (utile au calcul des "
        "prix fournisseurs) mais que la vitrine ne propose pas comme devise "
        "d'affichage. Géré depuis l'écran Taux de change (« Désactiver »).",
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
        "Turnstile — clé de site",
        "Clé publique du widget Cloudflare Turnstile affiché sur les formulaires "
        "publics de la vitrine (inscription, alerte de stock d'un visiteur, "
        "devis sans compte). Vide = pas de captcha.",
        default="",
        public=True,
        max_length=100,
        order=1,
    ),
    SettingSpec(
        "captcha_turnstile_secret",
        "str",
        "security",
        "Turnstile — clé secrète",
        "Clé secrète vérifiée auprès de Cloudflare à chaque envoi d'un formulaire "
        "public. Vide = aucune vérification (les limites de fréquence restent).",
        default="",
        secret=True,
        max_length=100,
        order=2,
    ),
    SettingSpec(
        "enable_group_permissions",
        "bool",
        "security",
        "Permissions par groupe",
        "Applique les droits des groupes d'utilisateurs aux écrans CRUD "
        "génériques (sinon : administrateur seulement).",
        env="ENABLE_GROUP_PERMISSIONS",
        order=10,
    ),
    SettingSpec(
        "audit_log_retention_days",
        "int",
        "security",
        "Conservation du journal d'audit (jours)",
        "Les entrées plus anciennes sont supprimées chaque nuit. 0 = conserver tout.",
        env="AUDIT_LOG_RETENTION_DAYS",
        minimum=ZERO,
        maximum=_d(3650),
        order=20,
        extra={"unit": "j"},
    ),
)


__all__ = ["CATEGORIES"]
