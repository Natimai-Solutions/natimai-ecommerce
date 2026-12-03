import ipaddress
import re
import secrets
import warnings
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    AnyUrl,
    BeforeValidator,
    HttpUrl,
    PostgresDsn,
    computed_field,
    model_validator,
)
from pydantic_core import MultiHostUrl
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.territory import get_profile
from app.features.integrations.services.supplier_data_normalization import (
    ProductFilterRule,
)


def parse_cors(v: Any) -> list[str] | str:
    """Parse cors."""
    if isinstance(v, str) and not v.startswith("["):
        return [i.strip() for i in v.split(",")]
    elif isinstance(v, list | str):
        return v
    raise ValueError(v)


def reference_currency() -> str:
    """Default currency of amounts: the deployment's reference currency
    (``default_factory`` of the models, so a FR shop does not default to XPF)."""
    return settings.REFERENCE_CURRENCY


def secret_is_set(value: str | None) -> bool:
    """Whether an integration secret holds a real value.

    Empty, or still the ``changeme-…`` / ``changethis`` placeholder of
    ``.env.example``: not set. Without this, a copied example file made
    Ingram and Icecat look configured and the crons called them with fake
    credentials.
    """
    text = (value or "").strip().lower()
    return bool(text) and not text.startswith(("changeme", "changethis"))


#: Shortest SECRET_KEY accepted outside local (what `openssl rand -hex 32` gives).
MIN_SECRET_KEY_LENGTH = 32


def parse_admin_networks(
    raw: str | None,
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """``ADMIN_ALLOWED_IPS`` as networks; spaces or commas separate them."""
    return [
        ipaddress.ip_network(cidr, strict=False)
        for cidr in re.split(r"[\s,]+", (raw or "").strip())
        if cidr
    ]


class Settings(BaseSettings):
    """Represents settings."""

    model_config = SettingsConfigDict(
        # Use top level .env file (one level above ./backend/)
        env_file="../.env",
        env_ignore_empty=True,
        extra="ignore",
    )
    API_V1_STR: str = "/api/v1"
    FILES_FOLDER: str = "/files"
    SECRET_KEY: str = ""
    # 60 minutes * 24 hours * 8 days = 8 days
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    # Public URL of the storefront: every link the API builds towards it
    # (e-mails, payment returns, admin previews) and a CORS origin. The
    # default is the compose storefront (port 3000); the Quasar dev server is
    # on 9000 (docker-compose.frontend-dev.yml sets it). Outside local a
    # local address is warned about: the e-mail links would be dead.
    FRONTEND_HOST: str = "http://localhost:3000"
    # Public URL of the back-office (https://admin.<DOMAIN>). A superuser's
    # refresh token is only exchanged from this origin: an XSS on the
    # storefront (same API, same cookie, CORS allowed) could otherwise mint
    # an admin access token (audit 2026-11, S2). Empty = no check (warned
    # outside local).
    ADMIN_FRONTEND_HOST: str | None = None
    # The deployment's domain (root .env, read by Caddy too): outside local,
    # an empty ADMIN_FRONTEND_HOST defaults to https://admin.<DOMAIN>, the
    # route Caddy serves the back office on.
    DOMAIN: str = ""
    ENVIRONMENT: Literal["local", "staging", "production"] = "local"

    # Refresh-token cookie. The access token lives only in the SPA memory; the
    # refresh token is delivered as an HttpOnly cookie so JS (and thus XSS) can
    # never read it. Path is scoped to the login routes (see auth_cookies.py).
    REFRESH_COOKIE_NAME: str = "refresh_token"
    REFRESH_COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    REFRESH_COOKIE_DOMAIN: str | None = None
    # None → derive from ENVIRONMENT (Secure disabled only for local http dev).
    REFRESH_COOKIE_SECURE: bool | None = None

    @property
    def refresh_cookie_secure(self) -> bool:
        """Whether the refresh cookie carries the Secure attribute."""
        if self.REFRESH_COOKIE_SECURE is not None:
            return self.REFRESH_COOKIE_SECURE
        return self.ENVIRONMENT != "local"

    def _check_secret_key(self) -> None:
        """Empty SECRET_KEY: generated (with a warning) in local, fatal elsewhere.

        A random per-process key outside local would silently invalidate every
        JWT at each restart — and across replicas — while masking the missing
        configuration. Called from ``_enforce_non_default_secrets``.
        """
        if not self.SECRET_KEY:
            if self.ENVIRONMENT != "local":
                raise ValueError(
                    "SECRET_KEY is not set. Generate one (`openssl rand -base64 32`) "
                    "and set it in the environment — required for any non-local "
                    "deployment."
                )
            # Generate a random key only if not provided (local development)
            self.SECRET_KEY = secrets.token_urlsafe(32)
            warnings.warn(
                "SECRET_KEY not set in environment. Using a random key. "
                "This will invalidate tokens on restart!",
                stacklevel=1,
            )
            return
        # A short key signs JWTs that are cheap to brute-force (R8 / confort):
        # 32 characters is what `openssl rand -base64 32` / `-hex 32` give.
        if len(self.SECRET_KEY) < MIN_SECRET_KEY_LENGTH:
            message = (
                f"SECRET_KEY is only {len(self.SECRET_KEY)} characters long: use at "
                f"least {MIN_SECRET_KEY_LENGTH} (`openssl rand -hex 32`)."
            )
            if self.ENVIRONMENT != "local":
                raise ValueError(message)
            warnings.warn(message, stacklevel=1)

    BACKEND_CORS_ORIGINS: Annotated[
        list[AnyUrl] | str, BeforeValidator(parse_cors)
    ] = []

    # Hosts the outbound webhook (departure reminders: Make, Zapier, Slack…)
    # may reach, exact names, comma-separated. Anything else is refused
    # before any request, on top of the public-address check of
    # app/core/ssrf.py (audit 2026-11 / CodeQL). Extend it for another
    # automation service.
    OUTBOUND_WEBHOOK_ALLOWED_HOSTS: Annotated[
        list[str] | str, BeforeValidator(parse_cors)
    ] = [
        "hook.eu1.make.com",
        "hook.eu2.make.com",
        "hook.us1.make.com",
        "hook.us2.make.com",
        "hooks.zapier.com",
        "hooks.slack.com",
        "maker.ifttt.com",
        "discord.com",
    ]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def all_cors_origins(self) -> list[str]:
        """Execute all cors origins."""
        return [str(origin).rstrip("/") for origin in self.BACKEND_CORS_ORIGINS] + [
            self.FRONTEND_HOST
        ]

    PROJECT_NAME: str = "FastAPI Ecommerce"
    SENTRY_DSN: HttpUrl | None = None
    # Proportion de transactions tracées : 10 % par défaut (R8 / U3) — assez
    # pour voir les lenteurs, sans envoyer chaque requête (quota).
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1
    # Version déployée, étiquetée sur les événements Sentry (ex. le sha du
    # commit, posé par l'image). Vide = non renseignée.
    APP_RELEASE: str = ""
    # Journaux : « json » (une ligne JSON par entrée, pour Docker et une
    # plateforme de logs) ou « text ». None → json hors local, text en local.
    LOG_FORMAT: Literal["json", "text"] | None = None
    LOG_LEVEL: str = "INFO"
    # Jeton (bearer) exigé par GET /metrics hors local ; vide = route absente
    # hors local.
    METRICS_TOKEN: str = ""
    # Webhook d'alerte opérationnelle (format Slack `{"text": …}`) — utilisé par
    # le health-checker outbox et par l'abandon définitif d'un job ARQ.
    # Vide = pas d'alerte (log uniquement).
    ALERT_WEBHOOK_URL: str | None = None
    POSTGRES_SERVER: str = "db"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DB: str = ""
    POSTGRES_SSL_MODE: str = "allow"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def SQLALCHEMY_DATABASE_URI(self) -> PostgresDsn:
        """Execute SQLALCHEMY DATABASE URI."""
        return MultiHostUrl.build(  # type: ignore[return-value]
            scheme="postgresql+psycopg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_SERVER,
            port=self.POSTGRES_PORT,
            path=self.POSTGRES_DB,
        )

    REDIS_SERVER: str = "redis"
    REDIS_PORT: int = 6379
    REDIS_CELERY_DB_INDEX: int = 1
    REDIS_USER: str = ""
    REDIS_PASSWORD: str = ""
    REDIS_CELERY_USER: str = ""
    REDIS_CELERY_PASSWORD: str = ""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def REDIS_URL(self) -> str:
        """Redis DSN; with ``REDIS_PASSWORD`` (``requirepass``, audit 2026-11)
        the password alone suffices — it used to be ignored without a user."""
        if self.REDIS_PASSWORD:
            from urllib.parse import quote

            user = quote(self.REDIS_USER, safe="")
            password = quote(self.REDIS_PASSWORD, safe="")
            return f"redis://{user}:{password}@{self.REDIS_SERVER}:{self.REDIS_PORT}"
        return f"redis://{self.REDIS_SERVER}:{self.REDIS_PORT}"

    EMAILS_FROM_EMAIL: str | None = None
    EMAILS_FROM_NAME: str | None = None
    EMAILS_API_URL: HttpUrl | None = None
    EMAILS_API_KEY: str | None = None

    @model_validator(mode="after")
    def _set_default_emails_from(self) -> Self:
        """Set default emails from."""
        if not self.EMAILS_FROM_NAME:
            self.EMAILS_FROM_NAME = self.PROJECT_NAME
        return self

    EMAIL_RESET_TOKEN_EXPIRE_HOURS: int = 48

    @computed_field  # type: ignore[prop-decorator]
    @property
    def emails_enabled(self) -> bool:
        """Execute emails enabled."""
        return bool(self.EMAILS_API_URL and self.EMAILS_API_KEY)

    # TODO: update type to EmailStr when sqlmodel supports it
    EMAIL_TEST_USER: str = "test@example.com"
    # TODO: update type to EmailStr when sqlmodel supports it
    # Override in .env — these are placeholder defaults only.
    FIRST_SUPERUSER: str = "admin@example.com"
    FIRST_SUPERUSER_PASSWORD: str = "changethis"
    EMAIL_SUPPORT: str | None = None
    EMAIL_CONTACT: str | None = "contact@natimai.solutions"

    # AI writing (module « ai_writing »). The key lives in the server's
    # environment only: never in the base, never in a displayed setting,
    # never in the logs. Unset: the module stays off, nothing calls Claude.
    ANTHROPIC_API_KEY: str | None = None

    # Supplier sync eligibility thresholds — products below either threshold
    # are created/updated with is_active=False and hidden from the storefront.
    # Set to 0 to disable filtering (default: show everything).
    SUPPLIER_SYNC_MIN_QUANTITY: Decimal = Decimal("0")
    SUPPLIER_SYNC_MIN_PRICE: Decimal = Decimal("0")

    # Product category filter rules.
    # Level 1 (import): supplier_subcategory / supplier_category / name_keyword
    # Level 2 (post-enrichment): unspsc_code
    # action: "deactivate" (keep in DB, is_active=False) or "skip" (don't import at all)
    # Override via env var as JSON: SUPPLIER_PRODUCT_FILTER_RULES='[{"field":"supplier_subcategory","values":["Garantie Ordinateur"]}]'
    SUPPLIER_PRODUCT_FILTER_RULES: list[ProductFilterRule] = [
        ProductFilterRule(field="supplier_subcategory", values=["Garantie Ordinateur"]),
        ProductFilterRule(field="unspsc_code", values=["81111812"]),
    ]

    # Subcategory allowlist (curation). When non-empty, ONLY products whose
    # supplier_subcategory matches (case-insensitive) are kept active; everything
    # else is deactivated on the next sync (hidden from the storefront, kept in
    # DB). Empty = no allowlist filtering (keep everything). Tune via env var:
    # SUPPLIER_SYNC_SUBCATEGORY_ALLOWLIST='["Ordinateur de Bureau/Tour","Ordinateur Portable"]'
    SUPPLIER_SYNC_SUBCATEGORY_ALLOWLIST: list[str] = [
        "Ordinateur de Bureau/Tour",
        "Ordinateur Portable",
    ]

    # Ingram Micro API Configuration
    INGRAM_CLIENT_ID: str | None = None
    INGRAM_CLIENT_SECRET: str | None = None
    INGRAM_CUSTOMER_NUMBER: str | None = None
    INGRAM_COUNTRY_CODE: str = "FR"  # Default to FR, can be changed via env var
    # Place.code identifying where Ingram products ship from (drives the first
    # logistics leg). Seeded by initial_data as "FR_SUPPLIERS".
    INGRAM_ORIGIN_PLACE_CODE: str = "FR_SUPPLIERS"
    INGRAM_ENVIRONMENT: Literal["sandbox", "production"] = "sandbox"
    INGRAM_SYNC_ENABLED: bool = True
    INGRAM_SYNC_CATEGORIES: list[str] = [
        "Ordinateur/Serveur",
    ]
    INGRAM_SYNC_INTERVAL_HOURS: int = 6  # Synchronisation toutes les 6 heures

    # Ingram Micro — automatic purchase order creation on payment.captured
    # Enable only after INGRAM_SHIP_TO_* fields are configured.
    INGRAM_ORDER_CREATION_ENABLED: bool = False
    INGRAM_SHIP_TO_CONTACT: str | None = None
    INGRAM_SHIP_TO_COMPANY_NAME: str | None = None
    INGRAM_SHIP_TO_ADDRESS_LINE1: str | None = None
    INGRAM_SHIP_TO_CITY: str | None = None
    INGRAM_SHIP_TO_POSTAL_CODE: str | None = None
    INGRAM_SHIP_TO_COUNTRY_CODE: str = "PF"
    INGRAM_SHIP_TO_PHONE: str | None = None
    # Shared secret used to authenticate inbound Ingram webhook calls.
    # Ingram sends this token in the Authorization: Bearer <token> header.
    INGRAM_WEBHOOK_SECRET: str | None = None

    # Icecat API Configuration
    # Stock reservations are taken at order-draft time and were only ever
    # compensated by payment.rejected: a checkout abandoned on the payment page
    # held its stock forever. The sweep releases orders still in "Pending"
    # after this many hours. 0 disables it.
    STOCK_RESERVATION_TTL_HOURS: int = 48

    # A SKU the supplier stops returning used to stay active forever with its
    # last known price and stock. The first absence is recorded, and the
    # product deactivated only once the gap exceeds this many hours — a
    # transient supplier fault must not delist the catalog. 0 disables
    # delisting (the absence is still recorded).
    SUPPLIER_DELISTING_GRACE_HOURS: int = 72

    # product.supplier_quantity is a two-hour-old snapshot; the checkout used
    # to reserve against it alone, which on drop-shipped stock is a structural
    # oversell risk. One price & availability call per order closes that
    # window. A supplier outage never blocks the sale — the snapshot stands.
    CHECKOUT_SUPPLIER_AVAILABILITY_CHECK: bool = True
    # Short on purpose: this runs on the checkout critical path, unlike the
    # 60 s the background sync can afford.
    CHECKOUT_SUPPLIER_CHECK_TIMEOUT_SECONDS: float = 8.0

    ICECAT_USERNAME: str | None = None
    ICECAT_API_KEY: str | None = None
    ICECAT_LANGUAGE: str = "fr"  # Default language
    # Fernet key(s) encrypting secrets stored in the database: file-feed
    # supplier logins, administrators' two-factor secrets (comma-separated for
    # a rotation, the first one encrypts).
    SECRETS_ENCRYPTION_KEY: str | None = None
    # Catalogue files downloaded from a supplier URL: size cap and timeout.
    SUPPLIER_FEED_MAX_BYTES: int = 25 * 1024 * 1024
    SUPPLIER_FEED_TIMEOUT_SECONDS: int = 60
    ICECAT_ENABLED: bool = True  # Enable/disable Icecat enrichment
    ICECAT_USE_OPEN: bool = True  # Use Open Icecat (free) instead of Full Icecat (paid)
    # Recurring batch enrichment: drains the backlog of un-enriched products so
    # the storefront (which only shows is_enriched=True) fills up over time,
    # independently of whether a product sync created new products.
    # Interval in hours (0 = disable the cron). Each run processes up to
    # ICECAT_BATCH_ENRICH_LIMIT products and re-enqueues itself while a full
    # batch is found, so the backlog drains within minutes rather than per-tick.
    ICECAT_ENRICHMENT_CRON_INTERVAL_HOURS: int = 1
    ICECAT_BATCH_ENRICH_LIMIT: int = 50
    # Products that returned no Icecat match (or errored) are stamped and not
    # retried until this cooldown elapses — avoids hammering Icecat every run
    # with the same un-matchable SKUs and guarantees the batch loop terminates.
    ICECAT_ENRICHMENT_RETRY_COOLDOWN_DAYS: int = 7

    # S3
    S3_ENDPOINT_URL: str | None = None
    S3_ACCESS_KEY_ID: str | None = None
    S3_SECRET_KEY_ID: str | None = None
    S3_BUCKET_NAME: str | None = None
    S3_REGION: str = "us-east-1"

    # Abandoned carts (Z3): a cart untouched for this long, never checked out,
    # gets one reminder e-mail (marketing opt-out honoured). 0 disables the
    # hourly sweep. Carts older than the max age are left alone: a reminder
    # for a basket from last month is noise, not a sale.
    CART_ABANDONMENT_REMINDER_DELAY_HOURS: int = 24
    CART_ABANDONMENT_MAX_AGE_DAYS: int = 14

    # Supplier catalog file import (CSV / Excel). Up to the inline limit the
    # import runs inside the request; above it the file is stored
    # (FILE_STORAGE_BACKEND) and an ARQ job imports it, the admin polls the
    # sync log. The hard cap bounds memory in the worker.
    SUPPLIER_FILE_IMPORT_INLINE_MAX_ROWS: int = 2000
    SUPPLIER_FILE_IMPORT_MAX_ROWS: int = 250_000

    # File storage backend selection for payment attachments
    # Two-factor authentication of the administrators: None = required in
    # production, optional elsewhere. Required, a superuser without it only
    # reaches the enrolment endpoints.
    ADMIN_2FA_REQUIRED: bool | None = None
    # Days the administrators' audit trail is kept (0 = forever).
    AUDIT_LOG_RETENTION_DAYS: int = 400
    FILE_STORAGE_BACKEND: Literal["s3", "local"] = "local"
    # Escape hatch: a single-host production keeping its uploads on a local,
    # backed-up volume. Without it, production refuses to start on "local".
    FILE_STORAGE_ALLOW_LOCAL: bool = False
    FILE_STORAGE_LOCAL_ROOT: str = "/tmp/fastapi_ecommerce_storage"
    FILE_STORAGE_PRESIGNED_TTL_SECONDS: int = 300
    # Images publiques (accueil, produits, catégories) téléversées depuis
    # l'admin : ré-encodées en WebP et servies par GET /api/v1/media/…
    # MEDIA_PUBLIC_BASE_URL = origine publique de l'API derrière le proxy
    # (https://api.exemple.pf) ; vide, l'origine de la requête d'envoi sert,
    # ce qui convient en développement.
    MEDIA_PUBLIC_BASE_URL: str | None = None
    MEDIA_MAX_UPLOAD_BYTES: int = 8 * 1024 * 1024

    # Payment attachment validation
    PAYMENT_ATTACHMENT_MAX_BYTES: int = 10 * 1024 * 1024  # 10 MB
    PAYMENT_ATTACHMENT_ALLOWED_MIME: list[str] = [
        "application/pdf",
        "image/jpeg",
        "image/png",
    ]

    # Payment event notifications
    PAYMENT_NOTIFICATIONS_EMAIL_ENABLED: bool = True
    # Typed rather than a free string: a misspelt provider used to fall back
    # to "noop" at the first send, so every transactional e-mail was silently
    # discarded until somebody noticed customers were not receiving anything.
    # Pydantic now rejects the value at startup, in every environment.
    # Kept in sync with SUPPORTED_NOTIFICATION_PROVIDERS (a literal here rather
    # than an import: the providers package reads these settings).
    PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER: Literal[
        "noop", "mailgun", "slack_webhook"
    ] = "noop"
    PAYMENT_NOTIFICATIONS_SLACK_ENABLED: bool = False
    PAYMENT_NOTIFICATIONS_SLACK_PROVIDER: str = "slack_webhook"
    PAYMENT_NOTIFICATIONS_SLACK_WEBHOOK_URL: HttpUrl | None = None

    # Mailgun notification provider
    MAILGUN_API_BASE_URL: str = "https://api.mailgun.net/v3"
    MAILGUN_DOMAIN: str | None = None
    MAILGUN_API_KEY: str | None = None
    MAILGUN_FROM_EMAIL: str | None = None
    MAILGUN_FROM_NAME: str | None = None
    MAILGUN_TIMEOUT_SECONDS: int = 10

    # Group-based permissions (RBAC)
    # Set to True in Phase 2 after security groups are seeded and assigned.
    # When False, all authenticated users pass permission checks (current behavior).
    ENABLE_GROUP_PERMISSIONS: bool = False

    # --- Login hardening -------------------------------------------------
    # Per-IP throttle on POST /login/access-token (Redis-backed, fail-open).
    LOGIN_RATE_LIMIT_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    # Lockout per (account, client IP): after N wrong passwords from one
    # address that address is locked out of the account for
    # LOGIN_LOCKOUT_MINUTES — the owner, elsewhere, still signs in (an
    # attacker could otherwise lock any account, admin included, at will:
    # audit 2026-11, S11). Redis-backed, reset by a successful sign-in.
    LOGIN_LOCKOUT_MAX_FAILURES: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15
    # Account-wide guard against a distributed brute force: this many
    # consecutive failures, whatever the address, lock the account itself
    # for LOGIN_LOCKOUT_MINUTES. A password reset lifts it.
    LOGIN_ACCOUNT_LOCKOUT_MAX_FAILURES: int = 50
    # Throttle sur la demande de réinitialisation. Il protège autant la boîte
    # du client (harcèlement par renvois) que le quota du fournisseur d'emails.
    # Fenêtre plus large que le login : une demande légitime est rare.
    PASSWORD_RESET_RATE_LIMIT_ATTEMPTS: int = 5
    PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS: int = 900
    # Behind Cloudflare / a reverse proxy the socket IP is the proxy's, not the
    # client's: name the trusted header carrying the real client IP —
    # "CF-Connecting-IP" (Cloudflare) or "X-Forwarded-For" (nginx/traefik with
    # a sanitized XFF). Leave None when the app is directly exposed, otherwise
    # the header could be spoofed to bypass the per-IP throttle.
    CLIENT_IP_HEADER: str | None = None
    # Networks a superuser may act from (space-separated CIDRs, as for
    # Caddy). Caddy filters admin.<DOMAIN> and /api/v1/admin/*; the API
    # applies the same list to every request of a superuser, whatever the
    # route (audit 2026-11: ~30 admin routes live outside /admin).
    # Empty = everywhere.
    ADMIN_ALLOWED_IPS: str | None = None

    # Shop branding
    SHOP_NAME: str = "Natimai"

    # Version des CGV figée sur chaque commande au checkout (preuve opposable).
    # À incrémenter à CHAQUE révision du contenu de /cgv, sinon on ne peut plus
    # savoir quel texte le client a accepté.
    CGV_VERSION: str = "2026-08"

    # OAuth 2.0 — Google
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    # OAuth 2.0 — Microsoft
    MICROSOFT_CLIENT_ID: str = ""
    MICROSOFT_CLIENT_SECRET: str = ""
    MICROSOFT_TENANT_ID: str = "common"

    # OAuth callback base: public backend URL used to build the redirect_uri sent to providers.
    # Example: https://api.example.com
    OAUTH_REDIRECT_BASE_URL: str = ""

    # Frontend URL where the user is redirected after a successful/failed OAuth
    # login. No token travels in the URL: the refresh token is set as an
    # HttpOnly cookie during the redirect and the page exchanges it for an
    # in-memory access token (``/login/refresh-token``); a failure is reported
    # as ``?error=<code>``.
    FRONTEND_OAUTH_REDIRECT_URL: str = ""

    # ClamAV antivirus. When disabled the NoOpScanner marks every uploaded
    # document as clean — acceptable for local development only: the backend
    # refuses to start with CLAMAV_ENABLED=False outside ENVIRONMENT=local
    # (the compose and k8s manifests both set it to true).
    CLAMAV_ENABLED: bool = False
    CLAMAV_HOST: str = "clamav"
    CLAMAV_PORT: int = 3310
    CLAMAV_TIMEOUT_SECONDS: int = 30

    # PayZen Configuration
    PAYZEN_SITE_ID: str | None = None
    PAYZEN_API_PASSWORD_TEST: str | None = None
    PAYZEN_API_PASSWORD_PROD: str | None = None
    PAYZEN_PUBLIC_KEY_TEST: str | None = None
    PAYZEN_PUBLIC_KEY_PROD: str | None = None
    PAYZEN_MODE: Literal["TEST", "PRODUCTION"] = "TEST"
    PAYZEN_API_ENDPOINT: str = "https://api.osb.pf"
    # Deferred CB capture: when True, PayZen card payments are only AUTHORISED at
    # checkout (funds reserved, not debited) and CAPTURED later — typically at
    # shipment — via POST /admin/payments/{id}/capture or the ship action.
    # PayZen authorisations expire (~7 days): capture before then or re-authorise.
    PAYZEN_MANUAL_VALIDATION: bool = False
    # PayZen « CancelOrRefund » API for in-app card refunds. Off by default: a
    # refund is then recorded as pending, to finalise in the PayZen back office
    # (the historical behaviour). Turn on once validated in the sandbox.
    PAYZEN_API_REFUND_ENABLED: bool = False

    # PayPal (Orders API v2) — R3-P7. Credentials stay in the environment; the
    # provider is switched on from the admin (payment_provider_paypal_enabled).
    PAYPAL_CLIENT_ID: str | None = None
    PAYPAL_CLIENT_SECRET: str | None = None
    PAYPAL_MODE: Literal["sandbox", "live"] = "sandbox"
    # Id of the webhook declared in the PayPal dashboard (signature check).
    PAYPAL_WEBHOOK_ID: str | None = None
    # PayPal does not handle XPF: an XPF order is charged in this currency,
    # converted at the fixed parity (1 000 XPF = 8,38 EUR) or the active rate.
    PAYPAL_CURRENCY: str = "EUR"
    # CAPTURE debits at approval; AUTHORIZE reserves (deferred capture, 3 days
    # honoured, 29 days valid) and the admin captures later.
    PAYPAL_INTENT: Literal["CAPTURE", "AUTHORIZE"] = "CAPTURE"
    # --- Territoire et mode de la boutique --------------------------------
    # TERRITORY_PROFILE picks the currency, the tax territory and its seeded
    # rates, the country and the starter data (see app/core/territory.py):
    # "PF" (Polynésie française, XPF, TVA — the historical default) or "FR"
    # (France métropolitaine, EUR, TVA). Every value below can still be set
    # on its own; the profile only fills what the environment leaves unset.
    TERRITORY_PROFILE: Literal["PF", "FR"] = "PF"
    # SHOP_MODE=simple: a one-warehouse shop selling its own stock, shipped
    # directly to the customer. The admin hides suppliers, customs, exchange
    # rates and multi-leg logistics; the supplier sync and Icecat crons are
    # not scheduled. Nothing is removed: switching back to "full" shows it all.
    SHOP_MODE: Literal["full", "simple"] = "full"
    # Reference (pivot) currency: the currency in which costs are normalized,
    # prices are computed and orders are billed. One per deployment.
    REFERENCE_CURRENCY: str = "XPF"
    # ISO country of the shop: address fallback and root of the place tree.
    SHOP_COUNTRY_CODE: str = "PF"
    # Tax territory of the shop's own rates, and the rate applied when neither
    # the product nor its category says otherwise.
    TAX_TERRITORY_CODE: str = "PF"
    DEFAULT_TAX_CODE: str = "TVA_NORMALE"
    # Insurance rate applied on (cost + variable import freight) before customs
    # — the CAF/CIF basis, which is what an ad valorem policy actually covers.
    # Expressed as a percentage (e.g. 1.0 = 1 %). Default 0 = no insurance in
    # the price: set the rate actually paid to the insurer, otherwise the
    # premium is paid but never recovered (audit item F4).
    INSURANCE_RATE_PCT: float = 0.0
    # Seed the French Polynesia logistics starter set (France → Papeete import
    # corridor, PF zone tree + postal codes). True keeps the historical
    # behaviour of existing deployments. Set false for a classic one-warehouse
    # shop: it then starts with carriers and statuses only, and the admin
    # creates its warehouse and its warehouse → customer routes.
    SEED_FRENCH_POLYNESIA_LOGISTICS: bool = True
    # Languages and time zone of the shop (R7 / L5). Filled by the territory
    # profile; each can be set on its own (a PF shop in English, a FR shop
    # adding Spanish…) without touching the code. SHOP_LOCALES lists the
    # languages offered to the visitor; the interface ships fr and en.
    SHOP_DEFAULT_LOCALE: str = "fr"
    # Language of the alerts and staff notifications (operator_locale); empty:
    # the shop's default language.
    OPERATOR_LOCALE: str = ""
    SHOP_LOCALES: Annotated[list[str] | str, BeforeValidator(parse_cors)] = [
        "fr",
        "en",
    ]
    SHOP_TIMEZONE: str = "Pacific/Tahiti"

    # --- Facturation (M3) : identité du vendeur imprimée sur les factures ---
    # OBLIGATOIRE légalement avant d'émettre une facture réelle : une facture
    # sans identification complète du vendeur n'est pas conforme. L'émission
    # loggue un warning tant que ces champs sont vides (elle n'échoue pas, pour
    # ne pas bloquer un environnement de test).
    INVOICE_SELLER_NAME: str = "Natimai Solutions"
    INVOICE_SELLER_ADDRESS: str = ""
    INVOICE_SELLER_REGISTRATION: str = ""  # RC Papeete / n° TAHITI
    INVOICE_SELLER_EMAIL: str = ""
    INVOICE_SELLER_PHONE: str = ""
    INVOICE_LEGAL_FOOTER: str = ""  # mentions de pied de facture
    # Taux appliqué aux frais (livraison, paiement) pour la ventilation de
    # taxe. Code de TaxRate résolu sur le territoire de référence.
    # ⚠️ À faire confirmer par le comptable (docs/internal/ecommerce/PLAN_DE_TRAVAIL.md,
    # § 1, « Juridique et comptable »).
    INVOICE_FEES_TAX_CODE: str = "TVA_NORMALE"
    PAYZEN_CURRENCY: str = "XPF"  # Default currency for French Polynesia
    PAYZEN_IPN_URL: str | None = None  # Will be computed based on backend URL
    PAYZEN_RETURN_URL: str | None = None  # Frontend URL to return after payment
    # Base URL for Payzen static assets (JS/CSS SmartForm SDK).
    PAYZEN_STATIC_URL: str = "https://static.osb.pf"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def payzen_ipn_url_computed(self) -> str:
        """Compute the PayZen IPN URL based on backend configuration."""
        if self.PAYZEN_IPN_URL:
            return self.PAYZEN_IPN_URL
        # Default to API endpoint + generic payments webhook
        backend_url = (
            str(self.BACKEND_CORS_ORIGINS[0])
            if self.BACKEND_CORS_ORIGINS
            else "http://localhost:8000"
        )
        return f"{backend_url}{self.API_V1_STR}/payments/webhooks/payzen"

    @model_validator(mode="after")
    def _apply_territory_profile(self) -> Self:
        """Fill the territory-dependent settings the environment left unset."""
        profile = get_profile(self.TERRITORY_PROFILE)
        defaults = {
            "REFERENCE_CURRENCY": profile.currency,
            "SHOP_COUNTRY_CODE": profile.country_code,
            "TAX_TERRITORY_CODE": profile.tax_territory_code,
            "DEFAULT_TAX_CODE": profile.default_tax_code,
            "INVOICE_FEES_TAX_CODE": profile.default_tax_code,
            "PAYZEN_CURRENCY": profile.currency,
            "SEED_FRENCH_POLYNESIA_LOGISTICS": profile.seed_french_polynesia_logistics,
            "SHOP_DEFAULT_LOCALE": profile.default_locale,
            "SHOP_LOCALES": list(profile.available_locales),
            "SHOP_TIMEZONE": profile.timezone,
        }
        for name, value in defaults.items():
            if name not in self.model_fields_set:
                object.__setattr__(self, name, value)
        return self

    @property
    def shop_locales(self) -> list[str]:
        """Offered languages, normalized (lower-case, default first, unique)."""
        default = self.SHOP_DEFAULT_LOCALE.strip().lower() or "fr"
        seen = [default]
        codes = (
            self.SHOP_LOCALES.split(",")
            if isinstance(self.SHOP_LOCALES, str)
            else self.SHOP_LOCALES
        )
        for code in codes:
            value = str(code).strip().lower()
            if value and value not in seen:
                seen.append(value)
        return seen

    @property
    def territory_profile(self) -> Any:
        """The active :class:`~app.core.territory.TerritoryProfile`."""
        return get_profile(self.TERRITORY_PROFILE)

    @property
    def admin_2fa_required(self) -> bool:
        """Superusers must use two-factor authentication (default: production)."""
        if self.ADMIN_2FA_REQUIRED is not None:
            return bool(self.ADMIN_2FA_REQUIRED)
        return self.ENVIRONMENT == "production"

    @property
    def is_simple_shop(self) -> bool:
        """``SHOP_MODE=simple``: own stock, direct shipping, no supplier machinery."""
        return self.SHOP_MODE == "simple"

    def _check_default_secret(self, var_name: str, value: str | None) -> None:
        """Refuse a placeholder secret (``changethis`` or any ``changeme-…``
        value of ``.env.example``) outside local.

        Only ``changethis`` used to be rejected: a copied ``.env.example``
        then started in production with a public ``SECRET_KEY`` (anyone could
        sign an admin JWT) and a public admin password. An empty value is not
        a placeholder; other guards decide whether it is acceptable.
        """
        if not (value or "").strip() or secret_is_set(value):
            return
        message = (
            f"The value of {var_name} is still a placeholder of .env.example "
            '("changethis" / "changeme-…"): for security, set a real value, '
            "at least for deployments."
        )
        if self.ENVIRONMENT == "local":
            warnings.warn(message, stacklevel=1)
        else:
            raise ValueError(message)

    def _check_required_override(
        self, var_name: str, value: str, placeholder: str
    ) -> None:
        """Reject a still-placeholder value: warn in local, fail elsewhere.

        Makes the variable effectively mandatory in any non-local deployment.
        """
        if value.strip().lower() == placeholder.lower():
            message = (
                f"{var_name} is still the shipped placeholder '{placeholder}'. "
                f"Set a real value in your .env (required for any non-local deployment)."
            )
            if self.ENVIRONMENT == "local":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    def _check_weak_database_password(self) -> None:
        """Refuse the well-known development database passwords outside local.

        ``docker-compose.yml`` ships ``postgres`` as the default so a bare
        ``docker compose up`` works with no ``.env``. That default used to be
        hardcoded in every service, which meant a production stack silently ran
        on it while ``_check_default_secret`` — which only knows about
        ``changethis`` — stayed quiet.
        """
        weak = {"postgres", "password", "postgres_password"}
        if self.POSTGRES_PASSWORD.strip().lower() in weak:
            message = (
                f"POSTGRES_PASSWORD is a well-known development default "
                f"('{self.POSTGRES_PASSWORD}'). Set a real password in your "
                ".env: it is read by the database, the API, the worker, the "
                "poller and the outbox health checker alike."
            )
            if self.ENVIRONMENT == "local":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    def _check_clamav_enabled(self) -> None:
        """Antivirus scanning of uploads is mandatory outside local.

        With CLAMAV_ENABLED=False the NoOpScanner declares every uploaded
        document clean, so payment documents would never be scanned.
        Warn in local development, refuse to start elsewhere.
        """
        if not self.CLAMAV_ENABLED:
            message = (
                "CLAMAV_ENABLED is False: uploaded documents are NOT scanned "
                "(the NoOpScanner marks everything clean). This is only "
                "acceptable in local development — set CLAMAV_ENABLED=true "
                "for any staging/production deployment."
            )
            if self.ENVIRONMENT == "local":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    def _check_file_storage(self) -> None:
        """Uploaded documents live in S3 in production (R6).

        The local backend writes into the container's filesystem: payment
        documents, catalogue files and media are lost with a volume, absent
        from the database backups and invisible to a second host. Production
        refuses to start on it unless ``FILE_STORAGE_ALLOW_LOCAL`` says the
        volume is deliberate (and backed up); staging only warns. With "s3",
        the bucket and the credentials must be set.
        """
        if self.FILE_STORAGE_BACKEND == "s3":
            missing = [
                name
                for name in ("S3_BUCKET_NAME", "S3_ACCESS_KEY_ID", "S3_SECRET_KEY_ID")
                if not (getattr(self, name) or "").strip()
            ]
            if missing:
                message = (
                    "FILE_STORAGE_BACKEND=s3 needs "
                    + ", ".join(missing)
                    + ": uploads would fail at the first document."
                )
                if self.ENVIRONMENT == "local":
                    warnings.warn(message, stacklevel=1)
                else:
                    raise ValueError(message)
            return
        if self.ENVIRONMENT == "local" or self.FILE_STORAGE_ALLOW_LOCAL:
            return
        message = (
            "FILE_STORAGE_BACKEND is 'local' outside local development: "
            "uploaded documents stay on the container's disk (lost with the "
            "volume, absent from database backups). Set FILE_STORAGE_BACKEND=s3 "
            "with its S3_* settings, or FILE_STORAGE_ALLOW_LOCAL=true for a "
            "deliberate, backed-up local volume."
        )
        if self.ENVIRONMENT == "production":
            raise ValueError(message)
        warnings.warn(message, stacklevel=1)

    def _check_secrets_key_for_2fa(self) -> None:
        """Required 2FA needs the key that encrypts its secrets (R6).

        Without SECRETS_ENCRYPTION_KEY no administrator could enrol, and
        with 2FA required none could then reach the back-office.
        """
        if not self.admin_2fa_required:
            return
        if (self.SECRETS_ENCRYPTION_KEY or "").strip():
            return
        message = (
            "Administrators' two-factor authentication is required "
            "(ADMIN_2FA_REQUIRED, on by default in production) but "
            "SECRETS_ENCRYPTION_KEY is empty: no administrator could enrol. "
            'Generate one: python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"'
        )
        if self.ENVIRONMENT == "local":
            warnings.warn(message, stacklevel=1)
        else:
            raise ValueError(message)

    def _check_redis_password(self) -> None:
        """Redis without a password outside local: only the internal network
        protects it (audit 2026-11) — warned, not refused."""
        if self.ENVIRONMENT != "local" and not self.REDIS_PASSWORD:
            warnings.warn(
                "REDIS_PASSWORD is not set: Redis accepts any client of the "
                "internal network. Set it in .env (the compose then enables "
                "requirepass).",
                stacklevel=1,
            )

    def _check_admin_frontend_host(self) -> None:
        """Without ``ADMIN_FRONTEND_HOST`` an admin session is reachable from
        the storefront's origin: warn outside local."""
        if self.ENVIRONMENT == "local" or (self.ADMIN_FRONTEND_HOST or "").strip():
            return
        domain = (self.DOMAIN or "").strip().lower()
        if domain and domain != "localhost":
            # The protection was off until someone set the variable: an
            # upgraded deployment stayed exposed to the audited scenario.
            self.ADMIN_FRONTEND_HOST = f"https://admin.{domain}"
            return
        warnings.warn(
            "ADMIN_FRONTEND_HOST is not set (and no DOMAIN to derive it from): "
            "an administrator's session can be opened and refreshed from the "
            "storefront's origin (an XSS there would reach the back office). "
            "Set it to the admin URL.",
            stacklevel=1,
        )

    def _check_frontend_host(self) -> None:
        """A local storefront address outside local: every e-mail link and
        admin preview points to a machine the reader cannot reach."""
        if self.ENVIRONMENT == "local":
            return
        host = (urlsplit(self.FRONTEND_HOST.strip()).hostname or "").lower()
        if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith(
            ".localhost"
        ):
            warnings.warn(
                f"FRONTEND_HOST is a local address ({self.FRONTEND_HOST}): the "
                "links of the e-mails and the admin previews will not open. "
                "Set it to the public storefront URL.",
                stacklevel=1,
            )

    @model_validator(mode="after")
    def _enforce_non_default_secrets(self) -> Self:
        """Execute enforce non default secrets."""
        # A typo must stop the start, not answer 500 to every admin request.
        parse_admin_networks(self.ADMIN_ALLOWED_IPS)
        self._check_admin_frontend_host()
        self._check_frontend_host()
        self._check_redis_password()
        self._check_secret_key()
        self._check_default_secret("SECRET_KEY", self.SECRET_KEY)
        self._check_default_secret("POSTGRES_PASSWORD", self.POSTGRES_PASSWORD)
        self._check_weak_database_password()
        self._check_default_secret(
            "FIRST_SUPERUSER_PASSWORD", self.FIRST_SUPERUSER_PASSWORD
        )
        # The bootstrap admin account must be configured explicitly.
        self._check_required_override(
            "FIRST_SUPERUSER", self.FIRST_SUPERUSER, "admin@example.com"
        )
        self._check_clamav_enabled()
        self._check_file_storage()
        self._check_secrets_key_for_2fa()

        return self


settings = Settings()
