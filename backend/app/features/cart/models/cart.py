# mypy: disable-error-code="assignment,misc,override"

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlmodel import Field, SQLModel, UniqueConstraint

from app.core.config import reference_currency
from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate


class CartBase(Base):
    """Represents cart base.

    A cart belongs to an account (``user_id``) or, since R8 / U9, to a visitor
    identified by the random ``guest_token`` the browser keeps; a guest cart
    is merged into the account's at sign-in. ``guest_email`` is the address a
    visitor typed in a form (stock alert, quote): it makes the abandoned-cart
    reminder possible for them too.
    """

    user_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="users.id",
        index=True,
        description="ID of the user owning the cart; None for a visitor's cart",
    )
    guest_token: str | None = Field(
        default=None,
        max_length=128,
        unique=True,
        index=True,
        description="Random token of a visitor's cart (R8 / U9); None for an account",
    )
    guest_email: str | None = Field(
        default=None,
        max_length=255,
        description="E-mail a visitor typed in a form, for the reminder (R8 / U9)",
    )
    currency: str = Field(
        default_factory=reference_currency,
        max_length=3,
        description="Currency used for cart amounts",
    )
    total_amount: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Current cart total",
    )
    is_checked_out: bool = Field(
        default=False,
        description="Whether the cart has already been converted to an order",
    )
    last_activity_at: datetime | None = Field(
        default=None,
        index=True,
        description="Last time a line was added, changed or removed",
    )
    abandonment_reminded_at: datetime | None = Field(
        default=None,
        description="When the « panier oublié » reminder was sent (once per cart)",
    )


class CartCreate(CartBase, BaseCreate):
    """Represents cart create."""

    pass


class CartUpdate(BaseUpdate):
    """Represents cart update."""

    user_id: uuid.UUID | None = None
    currency: str | None = None
    total_amount: Decimal | None = None
    is_checked_out: bool | None = None
    last_activity_at: datetime | None = None
    abandonment_reminded_at: datetime | None = None


class Cart(CartBase, table=True):
    """Represents cart."""

    __tablename__ = "carts"
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the cart",
    )


class CartPublic(CartBase, BasePublic):
    """Represents cart public."""

    id: uuid.UUID


class CartsPublic(SQLModel):
    """Represents carts public."""

    data: list[CartPublic] = Field(
        default_factory=list,
        description="List of carts",
    )
    count: int = Field(default=0, description="Total number of carts")


class CartItemBase(Base):
    """Represents cart item base."""

    cart_id: uuid.UUID = Field(
        foreign_key="carts.id",
        index=True,
        description="ID of the cart",
    )
    product_id: uuid.UUID = Field(
        foreign_key="products.id",
        index=True,
        description="ID of the product",
    )
    quantity: int = Field(
        ge=1,
        description="Quantity of this product in the cart",
    )
    unit_price: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        max_digits=12,
        decimal_places=2,
        description="Unit price snapshot in cart currency",
    )
    import_service_level: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Service level of the import route the unit price is computed on "
            "(rapide / economique…). Null = the default import route."
        ),
    )
    fx_source_currency: str | None = Field(
        default=None,
        max_length=8,
        description="Original supplier cost currency before XPF conversion",
    )
    fx_rate_used: Decimal | None = Field(
        default=None,
        decimal_places=6,
        max_digits=16,
        description="FX rate applied (1 fx_source_currency = fx_rate_used XPF). Null when cost was already in XPF.",
    )


class CartItemCreate(CartItemBase, BaseCreate):
    """Represents cart item create."""

    pass


class CartItemUpdate(BaseUpdate):
    """Represents cart item update."""

    cart_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    quantity: int | None = None
    unit_price: Decimal | None = None


class CartItem(CartItemBase, table=True):
    """Represents cart item."""

    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("cart_id", "product_id"),)
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier of the cart item",
    )


class CartItemPublic(CartItemBase, BasePublic):
    """Represents cart item public."""

    id: uuid.UUID


class CartItemsPublic(SQLModel):
    """Represents cart items public."""

    data: list[CartItemPublic] = Field(
        default_factory=list,
        description="List of cart items",
    )
    count: int = Field(default=0, description="Total number of cart items")


#: Units of one product per cart line (audit 2026-11): an unbounded quantity
#: overflowed the integer column and the price arithmetic (500).
MAX_LINE_QUANTITY = 999


class CartItemAddRequest(SQLModel):
    """Represents cart item add request."""

    product_id: uuid.UUID = Field(description="ID of the product to add")
    quantity: int = Field(
        default=1, ge=1, le=MAX_LINE_QUANTITY, description="Quantity to add"
    )
    import_service_level: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Import mode chosen on the product page (rapide / economique…): "
            "the line is priced on that route. Omitted = the default route."
        ),
    )


class CartReplaceRequest(SQLModel):
    """Full replacement of the cart content, applied atomically."""

    items: list[CartItemAddRequest] = Field(
        default_factory=list,
        max_length=200,
        description=(
            "The cart content to install. Every product is resolved and "
            "validated before anything is written, so the call either applies "
            "in full or changes nothing. Repeated product ids are merged by "
            "summing their quantities."
        ),
    )


class CartItemQuantityUpdateRequest(SQLModel):
    """Represents cart item quantity update request."""

    quantity: int = Field(ge=1, le=MAX_LINE_QUANTITY, description="New quantity")


class CartItemDetail(SQLModel):
    """Represents cart item detail."""

    id: uuid.UUID
    product_id: uuid.UUID
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    #: Import mode the unit price is computed on (None: not an import).
    import_service_level: str | None = None
    #: The unit price depends on the import mode (an imported article). False
    #: for an article of the shop's warehouse or of a domestic supplier, a
    #: fixed price or a service: the storefront offers no mode for it.
    import_priced: bool = True
    #: Why the line cannot be ordered as it stands (an error code of the
    #: shared catalogue, e.g. ``cart.item.quote_only``: the article went on
    #: quote after it was added — kept at no price, for a quote request).
    #: None when it can.
    unavailable_code: str | None = None


class CartPriceChange(SQLModel):
    """A cart line whose unit price moved since it was put in the cart.

    The cart re-prices its lines when it is read (the same rule as adding to
    the cart and as the checkout); a line that drifted is updated and listed
    here, once — in the response that made the update. The storefront builds
    its notice from these figures (amounts in the cart currency).
    """

    product_id: uuid.UUID
    product_name: str
    previous_unit_price: Decimal
    current_unit_price: Decimal


class CartDetailPublic(SQLModel):
    """Represents cart detail public."""

    id: uuid.UUID
    user_id: uuid.UUID | None = None
    currency: str
    total_amount: Decimal
    is_checked_out: bool
    items: list[CartItemDetail] = Field(default_factory=list)
    #: The lines this response re-priced (see ``CartPriceChange``); empty
    #: when no price moved, and on any later read of the same cart.
    price_changes: list[CartPriceChange] = Field(default_factory=list)


class CheckoutShippingPreference(StrEnum):
    """Represents checkout shipping preference."""

    FASTEST = "fastest"
    ECO_FRIENDLY = "eco_friendly"
    CHEAPEST = "cheapest"


class CheckoutRequest(SQLModel):
    """Represents checkout request."""

    shipping_address: str | None = Field(
        default=None,
        max_length=500,
        description="Shipping address snapshot for order creation",
    )
    shipping_address_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Id of the customer's saved shipping address. When provided, the "
            "tracking is linked to this exact address (no text rematching, no "
            "duplicate creation). `shipping_address` stays as the order snapshot."
        ),
    )
    notes: str | None = Field(
        default=None,
        max_length=1000,
        description="Optional checkout notes",
    )
    shipping_fee_amount: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description=(
            "Ignored. The shipping fee is priced server-side from the routes "
            "serving the address: a caller does not get to set it. Kept "
            "optional so existing clients that still send it are not rejected."
        ),
    )
    payment_fee_amount: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
        description=(
            "Ignored. The fee is read server-side from the selected "
            "PaymentMethod: it is a property of the method, not something the "
            "caller gets to decide. Kept optional so existing clients that "
            "still send it are not rejected."
        ),
    )
    billing_address_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "One of the customer's saved addresses to bill instead of the "
            "shipping one (company, tax id). Omitted: billed at the shipping "
            "address."
        ),
    )
    idempotency_key: str | None = Field(
        default=None,
        min_length=8,
        max_length=64,
        schema_extra={"pattern": r"^[A-Za-z0-9_-]+$"},
        description=(
            "Chosen by the client once per order submission and sent again "
            "on every retry of it: a checkout whose order already exists "
            "(the first attempt went through but its response was lost) "
            "returns that order instead of creating a second one."
        ),
    )
    cgv_accepted: bool = Field(
        default=False,
        description=(
            "Explicit acceptance of the terms of sale. Required: the checkbox "
            "in the SPA is not proof — the acceptance is recorded on the order "
            "(cgv_accepted_at / cgv_version) so it is opposable, and an API "
            "call that bypasses the UI is refused."
        ),
    )
    shipping_route_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description=("Ordered list of selected shipping routes for this checkout path"),
    )
    shipping_preference: CheckoutShippingPreference | None = Field(
        default=None,
        description=("Automatic selection preference when shipping_route_ids is empty"),
    )
    delivery_type: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Last-leg delivery mode tagged on a route by the admin (free-form, "
            "e.g. home_delivery / air_freight / sea_freight)"
        ),
    )
    pickup_place_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Pickup point chosen for a pickup delivery_type offering several "
            "(``pickup_place.place_id`` of the last-leg option). Omitted: the "
            "mode's first pickup point."
        ),
    )
    payment_method_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Payment method to initiate in the same transaction (single-payment "
            "flow). When omitted, a pending placeholder payment is created instead."
        ),
    )
    return_url: str | None = Field(
        default=None,
        description="Return URL for provider redirect/SmartForm (CB).",
    )
    discount_code: str | None = Field(
        default=None,
        max_length=50,
        description="Promo code to apply (validated and priced server-side)",
    )
    payment_plan: str | None = Field(
        default=None,
        max_length=20,
        description=(
            "« deposit » to pay a deposit now and the balance at reception, "
            "« full » (default) to pay everything now. Subject to the deposit "
            "policy of the customer's price group."
        ),
    )
    quote_request_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Order an issued quote: the cart is rebuilt from its lines at the "
            "quoted prices and delivery fee, whatever the catalogue says now."
        ),
    )
    use_store_credit: bool = Field(
        default=False,
        description="Spend the customer's store credit on the amount due now",
    )


class DepositTerms(SQLModel):
    """Deposit part of a quote / order (all zero on a full-payment order)."""

    payment_plan: str = Field(default="full", description="full | deposit")
    deposit_available: bool = Field(
        default=False, description="The customer's group offers a deposit"
    )
    deposit_required: bool = Field(
        default=False, description="The deposit is imposed by the group"
    )
    deposit_pct: Decimal | None = Field(default=None, description="Share paid now (%)")
    deposit_fee_amount: Decimal = Field(
        default=Decimal("0.00"), description="Fee of the deposit option (in total)"
    )
    deposit_amount: Decimal = Field(
        default=Decimal("0.00"), description="Charged now on a deposit order"
    )
    balance_amount: Decimal = Field(
        default=Decimal("0.00"), description="Asked for at reception"
    )
    # Store credit (« avoir ») : what the customer has, what this checkout
    # spends on the amount due now, and what is left to pay by card / transfer.
    store_credit_available: Decimal = Field(default=Decimal("0.00"))
    store_credit_applied: Decimal = Field(default=Decimal("0.00"))
    amount_due_now: Decimal = Field(
        default=Decimal("0.00"),
        description="Charged by the payment method now (0 = settled by credit)",
    )


class CheckoutResponse(DepositTerms):
    """Represents checkout response."""

    order_id: uuid.UUID
    # Référence lisible affichée sur l'écran de confirmation. Elle est déjà
    # allouée au checkout (allocate_order_number) ; ne pas la renvoyer obligeait
    # le front à refaire un appel pour afficher le numéro de la commande.
    order_number: str | None = None
    # Départ groupé de rattachement (None hors départ) : la confirmation
    # affiche la date de clôture / livraison estimée sans second appel.
    grouped_departure_id: uuid.UUID | None = None
    payment_id: uuid.UUID
    #: Reads the payment's status from the return page without a session
    #: (3-D Secure finished in another browser): ``GET /payments/status/{id}``.
    payment_status_token: str | None = None
    cart_id: uuid.UUID
    subtotal_amount: Decimal
    discount_code: str | None = None
    discount_amount: Decimal = Decimal("0.00")
    shipping_fee_amount: Decimal
    payment_fee_amount: Decimal
    total_fees_amount: Decimal
    total_amount: Decimal
    currency: str
    item_count: int
    applied_shipping_route_ids: list[uuid.UUID] = Field(default_factory=list)
    shipping_eta_days: int | None = None
    shipping_carbon_footprint_kg_co2e: float | None = None
    shipping_cost_breakdown: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Snapshot detaille des couts de livraison par troncon "
            "(meme contenu que sur la commande)"
        ),
    )
    # Provider initiation result (single-payment flow). Populated when
    # payment_method_id is supplied: CB → form_token/server_url/public_key;
    # manual/document → instructions.
    provider_code: str | None = None
    provider_reference: str | None = None
    form_token: str | None = None
    #: The order is placed but the card / PayPal form could not be opened:
    #: the customer pays it from the order page (« Payer »).
    payment_start_failed: bool = False
    #: The order already existed for this ``idempotency_key``: no new order,
    #: no payment form — the customer continues from the order page.
    replayed: bool = False
    server_url: str | None = None
    public_key: str | None = None
    redirect_url: str | None = None
    instructions: str | None = None
    message: str = Field(default="Checkout completed")


class PickupPlaceInfo(SQLModel):
    """Where the customer collects the parcel for a pickup delivery option.

    The last-leg route's destination place, with its postal address as the
    admin typed it in Logistics → Places (lines left empty are ``None``).
    """

    place_id: uuid.UUID
    name: str
    address_line1: str | None = None
    address_line2: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str | None = None


class LastLegOption(SQLModel):
    """Priced last-leg (zone C) delivery option for the current cart."""

    delivery_type: str
    label: str | None = None
    amount: Decimal
    currency: str
    eta_days: int | None = None
    order_eta_days: int | None = Field(
        default=None,
        description=(
            "Estimated days for the whole order with this delivery mode: the "
            "slowest line, where a line local stock covers takes this mode's "
            "delay only and a line ordered from the supplier (wholly or in "
            "part) adds the supplier's lead time and its import mode's "
            "transit. Null when nothing ships or a delay is unknown."
        ),
    )
    route_name: str | None = None
    pickup_place: PickupPlaceInfo | None = Field(
        default=None,
        description=(
            "For pickup modes (route mode 'pickup' ending at a shop, warehouse "
            "or address): the place and address shown to the customer at "
            "checkout. A pickup mode with several points yields one option per "
            "point; send its place_id as pickup_place_id. Null for home "
            "deliveries."
        ),
    )


class CheckoutPackDiscount(SQLModel):
    """A configuration the cart holds whole (lot D2), and what it takes off.

    ``name`` is in the request's language. At checkout, ``amount`` leaves out
    the lines a promo code wins; on the cart page (no code) it is the whole
    configuration discount."""

    pack_id: uuid.UUID
    name: str
    slug: str
    times: int
    discount_pct: Decimal
    amount: Decimal


class CheckoutQuoteResponse(DepositTerms):
    """What ``POST /cart/checkout`` will bill for the current cart and choices.

    Served by ``GET /cart/me/checkout-quote`` from the very same computation
    as the checkout, so the recap the customer reads is the amount debited.
    """

    currency: str
    subtotal_amount: Decimal = Field(description="Articles, taxes incluses")
    shipping_fee_amount: Decimal = Field(
        description="Livraison (tronçon choisi) + frais de dédouanement"
    )
    customs_declaration_fee: Decimal = Field(
        default=Decimal("0.00"),
        description="Part de shipping_fee_amount due au dédouanement (0 = aucun)",
    )
    payment_fee_amount: Decimal = Field(description="Frais du moyen de paiement")
    total_fees_amount: Decimal
    discount_code: str | None = Field(
        default=None, description="Code promo appliqué (normalisé)"
    )
    discount_amount: Decimal = Field(
        default=Decimal("0.00"), description="Remise déduite des articles"
    )
    discount_label: str | None = Field(
        default=None, description="Nom de la remise, pour le récapitulatif"
    )
    discount_error: str | None = Field(
        default=None,
        description="Why the code was not applied: English fallback text",
    )
    #: Configurations held whole: their discount is part of discount_amount,
    #: each with what it really takes off (lines a promo code wins excluded).
    packs: list[CheckoutPackDiscount] = Field(default_factory=list)
    pack_discount_amount: Decimal = Field(
        default=Decimal("0.00"),
        description=(
            "The configurations' part of discount_amount; the rest is the promo code's"
        ),
    )
    discount_notice_code: str | None = Field(
        default=None,
        description=(
            "Why a valid promo code is not used, as a reason code the "
            "interfaces translate (« overridden_by_configuration »: the "
            "configuration discount is at least as large on every line)"
        ),
    )
    discount_error_code: str | None = Field(
        default=None,
        description=(
            "Why the code was not applied, as a reason code the interfaces "
            "translate (checkout.discount.refused.<reason>; « throttled »)"
        ),
    )
    discount_error_details: dict[str, str] | None = Field(
        default=None, description="Values of the reason's text (min_amount…)"
    )
    total_amount: Decimal = Field(description="Montant qui sera débité")
    delivery_type: str | None = None
    shipping_eta_days: int | None = None
    free_shipping_applied: bool = Field(
        default=False, description="Le franco a mis la livraison à 0"
    )
    shipping_cost_breakdown: dict[str, Any] | None = None


class LastLegOptionsResponse(SQLModel):
    """Last-leg delivery options with their price, for the checkout selector."""

    currency: str
    options: list[LastLegOption] = Field(default_factory=list)
    customs_declaration_fee: Decimal = Field(
        default=Decimal("0.00"),
        description=(
            "Frais de dédouanement facturés une fois par expédition, quel que "
            "soit le nombre d'articles (0 = aucun frais paramétré). Ils "
            "s'ajoutent au total au checkout, en plus du mode de livraison."
        ),
    )
