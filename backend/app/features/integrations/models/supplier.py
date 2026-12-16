"""Fournisseurs déclarés en base (table ``suppliers``).

Un fournisseur n'est plus une classe Python câblée dans le code plus un jeu de
variables ``.env`` : c'est une ligne que l'admin crée, avec son entrepôt
d'origine (un ``Place``, utilisé pour le premier tronçon logistique et le
suivi), son régime douanier et sa **méthode d'approvisionnement** :

* ``manual`` — fournisseur générique : les articles sont créés à la main
  (ou importés une fois), rien n'est synchronisé ;
* ``file`` — le fournisseur envoie un CSV / Excel : l'admin le téléverse, un
  mapping de colonnes le traduit vers nos champs, l'orchestrateur fait le
  reste comme pour une API ;
* ``api`` — une intégration existe dans le code
  (:mod:`app.features.integrations.suppliers`, clé ``adapter_key``) ; la
  ligne porte la configuration non secrète (catégories, cadence,
  environnement), les identifiants restent dans l'environnement.

``code`` est la clé de rapprochement : c'est la valeur portée par
``Product.supplier_name``, ``SupplierProductMapping.supplier_name``,
``SupplierSyncLog.supplier_name`` et ``SupplierOrder.supplier_name``. Il est
immuable après création (pas dans le schéma de mise à jour).
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, field_validator
from pydantic import Field as PydanticField
from sqlalchemy import JSON, Column, Text
from sqlalchemy import Enum as SAEnum
from sqlmodel import Field, SQLModel

from app.features.base.page import Page
from app.features.integrations.models.supplier_category_mapping import (
    UnmappedCategoryAction,
)

_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_]{1,49}$")


class SupplierKind(StrEnum):
    """Méthode d'approvisionnement d'un fournisseur."""

    MANUAL = "manual"
    FILE = "file"
    API = "api"


#: Champs de ``NormalizedProductData`` qu'un mapping de colonnes peut viser.
#: ``supplier_sku`` et ``name`` sont obligatoires ; le reste est optionnel.
FILE_MAPPING_TARGETS: tuple[str, ...] = (
    "supplier_sku",
    "name",
    "description",
    "manufacturer",
    "vendor_part_number",
    "category",
    "subcategory",
    "price",
    "currency",
    "quantity",
    "weight",
    "image_url",
    "spec_url",
    "upc",
    "ean",
    # Refurbished lots
    "condition",
    "condition_grade",
    "battery_health_pct",
    "os_licence",
    "warranty_months",
    "availability_mode",
)
FILE_MAPPING_REQUIRED: tuple[str, ...] = ("supplier_sku", "name")


def validate_supplier_code(value: str) -> str:
    """Normaliser et valider un code fournisseur (minuscules, ``[a-z0-9_]``)."""
    code = value.strip().lower()
    if not _CODE_RE.fullmatch(code):
        raise ValueError(
            "The code is 2 to 50 characters: lowercase letters, digits and "
            "“_”, starting with a letter or a digit"
        )
    return code


class SupplierBase(SQLModel):
    """Champs communs des schémas fournisseur."""

    name: str = Field(max_length=150, description="Displayed name of the supplier")
    kind: SupplierKind = Field(
        default=SupplierKind.MANUAL,
        # Stored as its value ('api'), not its name, in a VARCHAR.
        sa_column=Column(
            SAEnum(
                SupplierKind,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=20,
            ),
            nullable=False,
            server_default=SupplierKind.MANUAL.value,
        ),
        description="Sourcing method: manual | file | api",
    )
    adapter_key: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "For kind=api: key of the integration registered in the code "
            "(e.g. 'ingram_micro'). Ignored for the other methods."
        ),
    )
    origin_place_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="places.id",
        index=True,
        description=(
            "Warehouse the supplier ships from (Place). Copied to "
            "Product.supplier_place_id when products are created: it drives "
            "the first logistics leg and the tracking."
        ),
    )
    is_domestic: bool = Field(
        default=False,
        description=(
            "Supplier of the same customs territory as our warehouse: no "
            "customs duties and no import freight in the price. Products "
            "created from this supplier take the 'domestic' pricing mode."
        ),
    )
    sync_enabled: bool = Field(
        default=True,
        description="Allows synchronisations (scheduled and manual)",
    )
    lead_time_days: int | None = Field(
        default=None,
        ge=0,
        le=365,
        description=(
            "Sourcing lead time (days) before departure, added to the delay "
            "shown for a product that is not in local stock"
        ),
    )
    sync_interval_hours: int = Field(
        default=0,
        ge=0,
        description=(
            "Interval of the scheduled catalogue synchronisation, in hours "
            "(kind=api only; 0 = never scheduled, manual only)"
        ),
    )
    default_categories: list[str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description="Supplier categories synchronised by default (kind=api)",
    )
    price_currency: str | None = Field(
        default=None,
        max_length=3,
        description=(
            "Currency of the supplier's prices when the source does not say "
            "(file without a currency column, prices typed by hand)"
        ),
    )
    column_mapping: dict[str, str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description=(
            "kind=file: mapping {internal field: column header of the "
            "file}. Possible internal fields: FILE_MAPPING_TARGETS."
        ),
    )
    auto_purchase_order: bool = Field(
        default=False,
        description=(
            "kind=api, integration able to order: the purchase order is "
            "placed automatically when a customer order is paid (grouped "
            "departures excepted), delivered to the main warehouse."
        ),
    )
    import_as_draft: bool = Field(
        default=False,
        description=(
            "Products created by a synchronisation or an import of this "
            "supplier arrive as drafts (Product.is_draft): enriched and "
            "refreshed, but hidden from the storefront until the admin "
            "publishes them. Existing products are not concerned."
        ),
    )
    unmapped_category_action: UnmappedCategoryAction = Field(
        default=UnmappedCategoryAction.AUTO,
        sa_column=Column(
            SAEnum(
                UnmappedCategoryAction,
                values_callable=lambda enum: [m.value for m in enum],
                native_enum=False,
                length=20,
            ),
            nullable=False,
            server_default=UnmappedCategoryAction.AUTO.value,
        ),
        description=(
            "What happens to a product whose supplier category has no mapping: "
            "auto (a category named after the subcategory, the historical "
            "behaviour) | draft | deactivate | skip"
        ),
    )
    min_quantity: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description=(
            "File import: minimum quantity of a row. Below it, a new "
            "reference is not created and an existing product is updated, "
            "then taken off the storefront (is_active=False). A row without "
            "a quantity is not judged. Empty = no threshold."
        ),
    )
    min_price: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=14,
        decimal_places=2,
        description=(
            "File import: minimum purchase price of a row, in the file's "
            "currency (same rule as the minimum quantity). Empty = no threshold."
        ),
    )
    sku_allowlist: list[str] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description=(
            "Allowlist of supplier references (SKU). Empty or absent: the "
            "whole synchronised catalogue is followed. Filled in: only these "
            "references are created and refreshed (price / stock); the "
            "products this supplier manages outside the list are taken off "
            "the storefront. Changed by PUT /admin/suppliers/{code}/sku-allowlist."
        ),
    )
    settings: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON),
        description=(
            "Non-secret configuration of the integration (e.g. "
            "environment, country_code for Ingram). Never credentials."
        ),
    )
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=50)
    notes: str | None = Field(default=None, max_length=2000)
    is_active: bool = Field(default=True)


class Supplier(SupplierBase, table=True):
    """Ligne de la table ``suppliers``."""

    __tablename__ = "suppliers"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    code: str = Field(
        max_length=50,
        unique=True,
        description="Matching key (Product.supplier_name), immutable",
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    credentials_encrypted: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
        description=(
            "Credentials of the supplier (file feed), encrypted with "
            "SECRETS_ENCRYPTION_KEY. Never returned by the API."
        ),
    )


class SupplierCreate(SupplierBase):
    """Création d'un fournisseur (le code est choisi une fois pour toutes)."""

    code: str = Field(max_length=50)

    @field_validator("code")
    @classmethod
    def _validate_code(cls, value: str) -> str:
        return validate_supplier_code(value)

    @field_validator("price_currency")
    @classmethod
    def _upper_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value else None


class SupplierUpdate(SQLModel):
    """Mise à jour partielle (tout est optionnel, ``code`` n'y est pas)."""

    name: str | None = None
    kind: SupplierKind | None = None
    adapter_key: str | None = None
    origin_place_id: uuid.UUID | None = None
    is_domestic: bool | None = None
    sync_enabled: bool | None = None
    sync_interval_hours: int | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=0, le=365)
    default_categories: list[str] | None = None
    price_currency: str | None = None
    column_mapping: dict[str, str] | None = None
    import_as_draft: bool | None = None
    auto_purchase_order: bool | None = None
    unmapped_category_action: UnmappedCategoryAction | None = None
    min_quantity: Decimal | None = Field(default=None, ge=0)
    min_price: Decimal | None = Field(default=None, ge=0)
    settings: dict[str, Any] | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    notes: str | None = None
    is_active: bool | None = None

    @field_validator("price_currency")
    @classmethod
    def _upper_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value else None


class SupplierPublic(SupplierBase):
    """Représentation renvoyée par l'API admin."""

    id: uuid.UUID
    code: str
    created_at: datetime
    updated_at: datetime
    #: Renseigné par la route : l'intégration ``adapter_key`` existe-t-elle et
    #: a-t-elle ses identifiants (kind=api) ? Toujours True sinon.
    configured: bool = True
    #: Des identifiants chiffrés sont enregistrés (jamais leur valeur).
    has_credentials: bool = False
    #: Renseigné par la désactivation seulement : articles du fournisseur dont
    #: le stock fournisseur a été remis à zéro (et masqués, selon le choix).
    products_withdrawn: int | None = None


class SuppliersPublic(Page[SupplierPublic]):
    """Liste paginée."""


class AdapterDescriptor(BaseModel):
    """Une intégration disponible dans le code, pour le menu déroulant admin."""

    key: str
    display_name: str
    configured: bool = PydanticField(
        description="The required credentials are present in the environment"
    )
    settings_keys: list[str] = PydanticField(
        default_factory=list,
        description="Keys accepted in Supplier.settings for this integration",
    )
    supports_purchase_orders: bool = PydanticField(
        default=False,
        description="The integration can place a purchase order",
    )
    settings_schema: dict[str, Any] = PydanticField(
        default_factory=dict,
        description="JSON schema of Supplier.settings (admin form)",
    )
