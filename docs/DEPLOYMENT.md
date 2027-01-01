# Deployment guide

Environment variables and first‑deployment steps for the e‑commerce stack
(FastAPI backend, Quasar storefront, Quasar admin, PostgreSQL, Redis, ARQ worker,
outbox poller, ClamAV).

> This is the canonical reference for **which variables to set**, plus the first
> deploy steps (§8), post‑deployment checks (§10) and the operations runbook (§11).

---

## 1. Where variables live

- **Backend** reads a single `.env` file at the repository root (the backend's
  pydantic settings use `env_file="../.env"`). Unknown keys are ignored.
- **docker-compose** injects a few values directly into the `api`, `arq-worker`
  and `outbox-poller` services. Notably it sets **`POSTGRES_SERVER=postgres`**
  (the DB service name), overriding the code default of `db`.
- **Frontends** (storefront, admin) are built with Vite: only variables prefixed
  with `VITE_` are exposed to the browser, and they are baked in **at build
  time** — changing them requires rebuilding the frontend image.

Create the root `.env` from the template in section 6 before the first start.

---

## 2. Backend — required (deployment fails or is insecure without these)

| Variable | Description | Example |
|----------|-------------|---------|
| `SECRET_KEY` | JWT signing key — random and unique, **32 characters at least** (the app refuses a shorter one outside `local`) | `openssl rand -hex 32` |
| `POSTGRES_SERVER` | PostgreSQL host (compose sets `postgres`) | `postgres` |
| `POSTGRES_USER` | PostgreSQL user | `postgres` |
| `POSTGRES_PASSWORD` | PostgreSQL password (≥ 16 chars, not `changethis`) | — |
| `POSTGRES_DB` | Database name | `fastapi_ecommerce` |
| `POSTGRES_PORT` | PostgreSQL port | `5432` |
| `REDIS_SERVER` | Redis host | `redis` |
| `FIRST_SUPERUSER` | Bootstrap admin email | `admin@example.com` |
| `FIRST_SUPERUSER_PASSWORD` | Bootstrap admin password (≥ 12 chars, not `changethisA1`) | — |
| `ENVIRONMENT` | `local` / `staging` / `production` — enables the non‑default‑secret guards | `production` |

`POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` are read both by the
`postgres` container (which creates the role and the database) and by the API,
the worker, the poller and the outbox health checker. They used to be hardcoded
to `postgres` in `docker-compose.yml` and not overridden by the production
file, so a deployed stack ran on that password while ignoring the `.env`
entirely. Compose now interpolates them everywhere, with the old values as
defaults so a bare `docker compose up` still works with no `.env`.

When `ENVIRONMENT != local`, the app refuses to start if `SECRET_KEY`,
`POSTGRES_PASSWORD` or `FIRST_SUPERUSER_PASSWORD` are left at `changethis` —
or, for `SECRET_KEY`, left **empty**. `POSTGRES_PASSWORD` is additionally
rejected when it is a well-known development default (`postgres`, `password`):
the `changethis` check alone never saw the compose value. An empty key used to be silently replaced
by a random one: every token then died on restart and each replica signed with
a different key, so no session survived a rolling update. In `local` only, that
random fallback still applies, with a warning.

### PostgreSQL JIT is off for the application

Every connection the backend opens (API, ARQ worker, outbox poller and health
checker, all through `app/core/db.py`) sets `jit=off`
(`options=-c jit=off`). PostgreSQL's JIT compiles a statement whose
*estimated* cost passes `jit_above_cost`, and does it again on every
execution: the storefront search (count, page, facets) and the brand page's
product count are estimated far above it on a catalogue of a few thousand
products, so each visit paid seconds of compilation for queries that run in
milliseconds (5.5 s against 26 ms for the count of a 10,000-product brand).
These short queries never gain from JIT. Alembic migrations keep the
server's default (they run DDL and one-off data changes, never these
queries).

Sessions opened by hand (`psql`, a reporting tool, a one-off script) do not go
through the application and keep the server default. To have them run the
storefront's statements as the shop does, set it on the database once:

```sql
ALTER DATABASE fastapi_ecommerce SET jit = off;  -- new sessions only
```

`SHOW jit;` in a session tells which applies.

---

## 3. Backend — by domain

### 3.1 App / CORS

| Variable | Default | Description |
|----------|---------|-------------|
| `PROJECT_NAME` | `FastAPI Ecommerce` | API title (OpenAPI) and PayPal brand name; last fallback for the e-mail sender name |
| `SHOP_NAME` | `Natimai` | Storefront brand name |
| `FRONTEND_HOST` | `http://localhost:3000` | Public storefront URL, no trailing slash: a CORS origin and the base of every link the API builds towards the storefront (e-mails, payment returns, quote links, the homepage and article previews opened from the back office). The default is the compose storefront; the Quasar dev server is on `http://localhost:9000` (`docker-compose.frontend-dev.yml` sets it). In production: `https://<DOMAIN>`. A local address outside `local` is warned at start; the back office shows the address in its homepage preview dialog and warns when it cannot be right from where the back office runs (a local address, the back office itself, another domain than `admin.<domain>`'s). |
| `OUTBOUND_WEBHOOK_ALLOWED_HOSTS` | Make, Zapier, Slack, IFTTT, Discord | Hosts the outbound webhook of the departure reminders may reach (exact names, comma-separated); any other is refused, on top of the public-address check. |
| `ADMIN_FRONTEND_HOST` | — | Public back-office URL (`https://admin.<DOMAIN>`). An administrator signs in, and their session is refreshed, from this origin only, so a script injected in the storefront cannot obtain it. Empty = `https://admin.<DOMAIN>` outside `local` (no check in `local`, or without `DOMAIN`: warned). Set it when the back office is served elsewhere. |
| `BACKEND_CORS_ORIGINS` | `[]` | Extra CORS origins (comma list or JSON array) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | Access token TTL — do **not** increase |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `30` | Refresh token TTL |
| `SENTRY_DSN` | — | Error monitoring DSN. Ignored when `ENVIRONMENT=local`. The Sentry `environment` tag is set from `ENVIRONMENT`, so staging and production stay separable in the same project. |
| `SENTRY_TRACES_SAMPLE_RATE` | `0.1` | Share of transactions traced (10 %). The API, the ARQ worker, the outbox poller and the health checker all report to Sentry (tag `component`). |
| `APP_RELEASE` | — | Version label on Sentry events (the deploy sets the commit sha). |
| `LOG_FORMAT` | `json` outside `local`, `text` in `local` | One JSON object per log line (`time`, `level`, `logger`, `message`, `service`, extras) for every process, or readable text. |
| `LOG_LEVEL` | `INFO` | Root log level of every process. |
| `METRICS_TOKEN` | — | Bearer token required by `GET /metrics` (Prometheus format: request counts and latency by route, ARQ queue depth, outbox age and counts). Empty outside `local` = the route does not exist. |
| `ALERT_WEBHOOK_URL` | — | Ops alert webhook (Slack-style `{"text": …}`; Mattermost-compatible, Discord via `/slack` suffix). Fired on outbox degraded/recovered state changes and when an ARQ outbox job is abandoned after 8 tries (~15 min of backoff). Empty = log only. **Recommended in production** |

> **Authentication model (cookie).** The **refresh token** is delivered as an
> **HttpOnly, Secure, SameSite=Lax** cookie (unreadable by JS → XSS-resistant);
> the **access token** (15 min) lives only in the SPA's **memory** and is restored
> on startup via `/login/refresh-token`. Deployment implications:
> `BACKEND_CORS_ORIGINS` must list the **exact origins** of the frontends (never
> `*`), because requests are *credentialed* (CORS `allow_credentials` is on); in
> production everything must be **HTTPS** (the cookie is `Secure`). The subdomain
> scheme (`shop.`/`admin.` → `api.`) is *same-site*, so `SameSite=Lax` still sends
> the cookie. Optional tuning: `REFRESH_COOKIE_SAMESITE`, `REFRESH_COOKIE_DOMAIN`,
> `REFRESH_COOKIE_SECURE` (see `.env.example`).

### 3.2 Redis

| Variable | Default | Description |
|----------|---------|-------------|
| `REDIS_SERVER` | `redis` | Redis host |
| `REDIS_PORT` | `6379` | Redis port |
| `REDIS_USER` / `REDIS_PASSWORD` | — | `REDIS_PASSWORD` set: the compose starts Redis with `requirepass` and every process sends it (user optional). Empty = no password, internal network only (warned outside `local`). **Recommended in production.** |

### 3.3 Email (transactional)

| Variable | Description |
|----------|-------------|
| `EMAILS_FROM_EMAIL` | Sender address |
| `EMAILS_FROM_NAME` | Sender display name. Empty: the shop name (back-office, Réglages → Boutique). `MAILGUN_FROM_NAME`, or a name in `MAILGUN_FROM_EMAIL` (`Natimai <noreply@…>`), takes precedence |
| `EMAILS_API_URL` | Email API URL (e.g. Mailgun) |
| `EMAILS_API_KEY` | Email API key |
| `EMAIL_SUPPORT` | Recipient for quote requests and admin alerts |
| `EMAIL_CONTACT` | Address shown on the contact page; receives the sales channel's messaging alerts (default `contact@natimai.solutions`) |

Without `EMAILS_API_URL` + `EMAILS_API_KEY`, emails are silently disabled
(`emails_enabled = False`). Mailgun provider variables (`MAILGUN_DOMAIN`,
`MAILGUN_API_KEY`, `MAILGUN_FROM_EMAIL`, `MAILGUN_FROM_NAME`) are used when a
notification provider is set to `mailgun`.

`PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER` accepts `noop`, `mailgun` or
`slack_webhook` and is **validated at startup**: an unknown value now stops
the app instead of falling back to `noop`, which reports success and throws
the message away. A single typo in the `.env` used to discard every order
confirmation, payment receipt and invoice, leaving only a warning in the logs.

### 3.4 Authentication — social login (OAuth 2.0) · Phase 2

Optional. Required only to enable "Continue with Google / Microsoft".

| Variable | Default | Description |
|----------|---------|-------------|
| `GOOGLE_CLIENT_ID` | — | Google OAuth client id |
| `GOOGLE_CLIENT_SECRET` | — | Google OAuth client secret |
| `MICROSOFT_CLIENT_ID` | — | Microsoft (Entra) app id |
| `MICROSOFT_CLIENT_SECRET` | — | Microsoft app secret |
| `MICROSOFT_TENANT_ID` | `common` | Microsoft tenant. `common`: personal accounts only (see the linking rules below); the shop's tenant id or domain to also accept its own work accounts |
| `OAUTH_REDIRECT_BASE_URL` | — | Public **backend** URL used to build the provider `redirect_uri`, e.g. `https://api.example.com` |
| `FRONTEND_OAUTH_REDIRECT_URL` | — | **Storefront** URL the backend redirects to after login. Must point at the callback route: `https://shop.example.com/oauth/callback` |

If a provider's id/secret are missing, its `/auth/{provider}/login` endpoint
returns `503 oauth.provider.not_configured`. See section 7 to enable end‑to‑end.

**Account linking rules** (fix of 30/09/2026 against account takeover, « nOAuth »):

- An e-mail is used — to create an account or to link an existing one — only
  when the provider vouches for it: Google's `email_verified`; for Microsoft, a
  personal account (outlook.com, hotmail…), the shop's own tenant when
  `MICROSOFT_TENANT_ID` is a tenant id or domain, or the optional `xms_edov`
  claim. Otherwise the sign-in is refused (`oauth_error=email_not_verified`).
- With `MICROSOFT_TENANT_ID=common` (or `organizations`), a work account from
  **another** organisation cannot sign in: its directory can put any address in
  `mail`. Set the shop's tenant id to accept your own staff's work accounts, or
  add the `xms_edov` optional claim to the app registration.
- Administrator accounts (`is_superuser`) never sign in through OAuth, even with
  a link created earlier: they use their password (`superuser_oauth_disabled`,
  `account_exists`).

### 3.5 Payment — PayZen / Lyra · Phase 2

| Variable | Default | Description |
|----------|---------|-------------|
| `PAYZEN_SITE_ID` | — | PayZen site id |
| `PAYZEN_API_PASSWORD_TEST` | — | REST API password (TEST mode) |
| `PAYZEN_API_PASSWORD_PROD` | — | REST API password (PRODUCTION mode) |
| `PAYZEN_PUBLIC_KEY_TEST` | — | Public key for the SmartForm JS (TEST) |
| `PAYZEN_PUBLIC_KEY_PROD` | — | Public key for the SmartForm JS (PRODUCTION) |
| `PAYZEN_MODE` | `TEST` | Set `PRODUCTION` in prod |
| `PAYZEN_MANUAL_VALIDATION` | `false` | `true` → authorise the card at checkout (status `Authorized`) and capture later (deferred debit), e.g. at shipment via `POST /admin/payments/{id}/capture`. ⚠️ authorisations expire (~7 days). |
| `PAYZEN_API_ENDPOINT` | `https://api.osb.pf` | REST API base URL |
| `PAYZEN_STATIC_URL` | `https://static.osb.pf` | Base URL of the SmartForm JS/CSS SDK (Krypton client) |
| `PAYZEN_IPN_URL` | — | Server‑to‑server webhook URL (auto‑computed if empty) |
| `PAYZEN_RETURN_URL` | — | Default browser return URL after payment |
| `PAYZEN_CURRENCY` | `XPF` | Billing currency |
| `REFERENCE_CURRENCY` | `XPF` | Pivot currency for cost/price normalisation |
| `INSURANCE_RATE_PCT` | `0.0` | Insurance %, applied on **cost + variable import freight** (CAF/CIF basis) before customs. `0` = no insurance in the price: set the rate actually billed by the insurer, otherwise the premium is paid and never recovered. |

The `api_password` and `public_key` actually used follow `PAYZEN_MODE`
(`*_TEST` vs `*_PROD`).

| Variable | Default | Description |
|----------|---------|-------------|
| `PAYZEN_API_REFUND_ENABLED` | `false` | `true` → a card refund from the admin goes through PayZen's `Transaction/CancelOrRefund` API. `false` → the refund is recorded as *pending*, to finalise in the PayZen back office. Validate in the sandbox first. |

#### Switching providers on and off (R3-P5)

Card / wallet providers (PayZen, PayPal, later Stripe) have an on/off switch in
the admin (**Paiements → Règles de paiement → Prestataires de paiement**),
stored in `system_settings` (`payment_provider_<code>_enabled`). A provider is
offered at checkout only when it is **switched on and its credentials are
present** in the environment; PayZen is on by default, PayPal and Stripe off.
Switching a provider off hides its payment methods and refuses new payments;
the notifications of payments it already started are still processed.

### 3.5bis Payment — PayPal (R3-P7)

| Variable | Default | Description |
|----------|---------|-------------|
| `PAYPAL_MODE` | `sandbox` | `live` in production |
| `PAYPAL_CLIENT_ID` / `PAYPAL_CLIENT_SECRET` | — | REST app credentials (developer.paypal.com → Apps & Credentials) |
| `PAYPAL_WEBHOOK_ID` | — | Id of the webhook declared on the app; **required**, notifications are verified with PayPal's `verify-webhook-signature` API and refused without it |
| `PAYPAL_CURRENCY` | `EUR` | Currency charged. XPF orders are converted at the fixed parity **1 000 XPF = 8,38 EUR**; the charged amount is stored on the payment and every notification is checked against it |
| `PAYPAL_INTENT` | `CAPTURE` | `AUTHORIZE` → the payment is only authorised (status `Authorized`) and captured from the admin, like `PAYZEN_MANUAL_VALIDATION` (PayPal authorisations last 29 days, honoured 3) |

Flow: the checkout redirects the customer to PayPal; PayPal sends them back to
`/paiement/retour?payment=<id>&provider=paypal`, where the storefront calls
`POST /api/v1/payments/me/{id}/confirm` and the shop captures the order
server-side. Declare the webhook
`https://<api-domain>/api/v1/payments/webhooks/paypal` with the events
`PAYMENT.CAPTURE.COMPLETED`, `PAYMENT.CAPTURE.DENIED`,
`PAYMENT.CAPTURE.REFUNDED`, `PAYMENT.CAPTURE.REVERSED`,
`PAYMENT.AUTHORIZATION.CREATED` and `PAYMENT.AUTHORIZATION.VOIDED`: it
completes the payment when the customer never comes back to the shop.
Notifications are applied once (`payment_webhook_events`), a decided payment
never flips to another outcome, and a wrong amount leaves the payment for
manual review. Refunds from the admin go through PayPal's API, in euros.

### 3.6 Supplier orders — Ingram Micro · Phase 2 (item 8)

Catalog sync:

| Variable | Default | Description |
|----------|---------|-------------|
| `INGRAM_CLIENT_ID` | — | OAuth client id (required for sync) |
| `INGRAM_CLIENT_SECRET` | — | OAuth client secret |
| `INGRAM_CUSTOMER_NUMBER` | — | Ingram customer number |
| `INGRAM_COUNTRY_CODE` | `FR` | API country code |
| `INGRAM_ENVIRONMENT` | `sandbox` | Set `production` in prod |
| `INGRAM_SYNC_ENABLED` | `true` | Toggle the catalog cron |
| `INGRAM_SYNC_INTERVAL_HOURS` | `6` | Catalog sync frequency |
| `SUPPLIER_SYNC_MIN_PRICE` | `0` | Minimum price **in XPF** (0 = off) |
| `SUPPLIER_SYNC_MIN_QUANTITY` | `0` | Minimum quantity (0 = off) |

Catalogue files downloaded from a supplier link (Foxway, Picata…): declare
the supplier with *Intégration* = « Fichier en ligne (lien) » (`kind=api`,
`adapter_key=file_feed`), its URL and login mode, then its portal login
(stored encrypted) and its column mapping (Importer → « Lire le flux »).

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRETS_ENCRYPTION_KEY` | — | Fernet key encrypting the portal logins (comma-separated keys for a rotation, the first encrypts). **Required** to store a login |
| `SUPPLIER_FEED_MAX_BYTES` | `26214400` | Size cap of a downloaded file |
| `SUPPLIER_FEED_TIMEOUT_SECONDS` | `60` | Download timeout |

Only `https://` towards public addresses is fetched (redirects re-checked);
portals that need JavaScript or a captcha, and `.xls` files, are out of
scope. A failing download fails the sync and posts to `ALERT_WEBHOOK_URL`.

Automatic purchase‑order creation on `payment.captured` (any supplier whose
integration can order — Ingram today):

* per supplier, **Admin → Fournisseurs → Modifier → « Commande fournisseur
  automatique à l'encaissement »** (`suppliers.auto_purchase_order`);
* delivered to the **main warehouse** (Trajets et lieux → « entrepôt
  principal »): its address line, city, postal code and country are the
  ship‑to. The variables below only complete it (contact, phone, company) or
  replace it when the main warehouse has no address.

| Variable | Default | Description |
|----------|---------|-------------|
| `INGRAM_ORDER_CREATION_ENABLED` | `false` | Historical switch: also turns Ingram's automatic orders on |
| `INGRAM_SHIP_TO_ADDRESS_LINE1` | — | Fallback ship‑to when the main warehouse has no address |
| `INGRAM_SHIP_TO_CITY` | — | Fallback ship‑to city |
| `INGRAM_SHIP_TO_COUNTRY_CODE` | `PF` | Ship‑to country when the warehouse has none |
| `INGRAM_SHIP_TO_CONTACT` | — | Contact name (sent to every supplier) |
| `INGRAM_SHIP_TO_COMPANY_NAME` | `SHOP_NAME` | Company name |
| `INGRAM_SHIP_TO_POSTAL_CODE` | — | Fallback postal code |
| `INGRAM_SHIP_TO_PHONE` | — | Phone (sent to every supplier) |

> Fill in the main warehouse's address **before** switching automatic orders
> on, otherwise every generated PO is persisted as `ERROR` (no delivery
> address) — retry them from Admin → Commandes fournisseurs once it is set.

Inbound order‑status webhook (Phase 3):

| Variable | Default | Description |
|----------|---------|-------------|
| `INGRAM_WEBHOOK_SECRET` | — | Bearer token Ingram sends in `Authorization` header on `POST /webhooks/ingram/order-status`. If not set, the endpoint returns `503`. |

> Generate with `openssl rand -hex 32` and register the value in the Ingram portal
> as the webhook secret for the order‑status callback URL
> `https://api.example.com/api/v1/webhooks/ingram/order-status`.

### 3.7 Runtime settings — configuration in the database (R5)

Business settings live in the `system_settings` table and are edited from
**Admin → Paramètres** (typed form, grouped by category), without a
redeployment. Each one is declared once in
`backend/app/features/system/settings_catalog.py` (type, bounds, category,
help text, public or not, secret or not, hooks); the API refuses any other
key (`404 system_setting.unknown_key`) and any value outside the declaration
(`400 system_setting.invalid_value`).

**Resolution order: database → environment → default.** A value typed in the
admin wins; a blank value (or « Valeur par défaut ») falls back to the
environment variable named in the screen, then to the code default. The
screen shows where each value comes from (badge *Saisi ici* / *Environnement*
/ *Défaut*). So the environment variables below are now **starting points**:
they keep working as long as nobody types a value in the admin, which then
takes precedence silently — check the badge before editing a `.env`.

| Category | Settings (key → environment fallback) |
|---|---|
| Boutique | `shop_name` ← `SHOP_NAME`, `email_support` ← `EMAIL_SUPPORT`, `email_contact` ← `EMAIL_CONTACT`, `cgv_version` ← `CGV_VERSION` |
| Identité légale | `legal_*` (23 keys, public) — seeded once from `INVOICE_SELLER_*` |
| Prix | `pricing_payment_commission_pct`, `pricing_fx_safety_margin_pct`, `insurance_rate_pct` ← `INSURANCE_RATE_PCT`, `pricing_rounding_step` (rounding of computed prices to a multiple of 0/10/50/100/500/1000 reference-currency units, default 100, 0 = off; fixed prices are never rounded; the step used is capped at 1 % of the price), `pricing_rounding_mode` (`up` default, never below the computed price, or `nearest`) (each change re-prices the catalogue) |
| Boutique physique et référencement local | `shop_store_type` (`Store`, `ComputerStore`, `ElectronicsStore`), `shop_street_address`, `shop_postal_code`, `shop_locality`, `shop_region`, `shop_latitude`, `shop_longitude`, `shop_opening_hours`, `shop_areas_served`, `shop_in_store_pickup`, `shop_google_business_url` (all public, empty by default — see « Local search » below) |
| Taxes | `tax_default_code` ← `DEFAULT_TAX_CODE`, `tax_fees_code` ← `INVOICE_FEES_TAX_CODE` |
| Factures | `invoice_legal_footer` ← `INVOICE_LEGAL_FOOTER` |
| Boutique | `shop_name`, `shop_logo_media_id`, `shop_icon_media_id` (R9 / T9 — logo and site icon chosen in Système → Identité visuelle; the API derives `/branding/{id}/icon-{16,32,180,192,512}.png`, `site.webmanifest` and `logo.webp`), contact e-mails, CGV version |
| Paiement | `payment_provider_{payzen,paypal,stripe}_enabled`, `payment_instructions_manual_{cash,check,transfer}`, `payment_auto_capture_status` (fulfilment step that captures the authorised card payments, or the first later one the order reaches, default `InTransit`, empty = manual), `payment_void_on_cancel` (release the authorisation when the order is cancelled), `payment_authorization_validity_days` (ops alert the day before an authorisation expires unused, default 7) |
| Cartes cadeaux et fidélité | `gift_card_validity_months` (validity of a gift card bought in the shop or issued without a date from Catalogue → Cartes cadeaux, default 12, 0 = never expires); `loyalty_enabled` (off by default), `loyalty_amount_per_point` (goods amount worth 1 point, default 100), `loyalty_point_value` (store credit per point, default 1), `loyalty_min_points_to_convert` (default 100) |
| Notifications | `notifications_email_enabled` ← `PAYMENT_NOTIFICATIONS_EMAIL_ENABLED`, `notifications_slack_enabled` ← `PAYMENT_NOTIFICATIONS_SLACK_ENABLED`, `notifications_slack_webhook_url` ← `PAYMENT_NOTIFICATIONS_SLACK_WEBHOOK_URL` (secret) |
| Commandes et stock | `stock_reservation_ttl_hours`, `dashboard_low_stock_threshold` (R8 / U7, dashboard « Stocks bas »), `cart_abandonment_reminder_delay_hours`, `cart_abandonment_max_age_days`, `checkout_supplier_availability_check`, `checkout_supplier_check_timeout_seconds` (same names in upper case) |
| Fournisseurs | `supplier_delisting_grace_hours`, `supplier_file_import_inline_max_rows`, `supplier_file_import_max_rows` |
| Icecat | `icecat_use_open`, `icecat_language`, `icecat_enrichment_interval_hours` ← `ICECAT_ENRICHMENT_CRON_INTERVAL_HOURS`, `icecat_batch_enrich_limit`, `icecat_enrichment_retry_cooldown_days` |
| Logistique | `customs_free_countries`, `social_webhook_url` (secret) |
| Affichage | `default_display_currency` (public) |
| Sécurité | `enable_group_permissions` ← `ENABLE_GROUP_PERMISSIONS`, `audit_log_retention_days` ← `AUDIT_LOG_RETENTION_DAYS` |

The module switches (`module.*`) have their own screen (Admin → Modules).

**Local search (shop identity).** The category « Boutique physique et
référencement local » describes the shop as a place: street, postal code,
town, island or region, coordinates, opening hours, areas served, in-store
pickup and the Google Business Profile URL. The phone is the legal identity's
`legal_contact_phone` and the social pages stay in `shop_social_links`: they
are not typed twice. `GET /system/config` exposes them as `shop_identity`;
the storefront uses them for the homepage's JSON-LD (a `Store` with
`address`, `geo`, `openingHoursSpecification`, `areaServed`, `sameAs` —
an `Organization` while no street or town is set), the seller of every
product offer, the footer's local line (address, « Livraison : … »,
« Retrait en boutique : … », phone) and the place named in the fallback titles and
descriptions (the island or region, else the shop's country: since
`SHOP_COUNTRY_CODE` is always set, the country's name appears in those
fallbacks even before any of these settings is filled). Every empty setting
is simply left out. When filling them:

- Type the **name, address and phone exactly as on the Google Business
  Profile** (same spelling, same abbreviations, same number format): search
  engines compare them, and differences weaken the link between the site and
  the profile. Change both together.
- Phone (`legal_contact_phone`): in international format, the country code
  first (`+<code> …`), so the structured data and the footer's `tel:` link
  work from abroad.
- Opening hours: one line per group of days, then one or more ranges, e.g.
  `lun-ven 07:30-11:30 13:00-17:00` and `sam 08:00-12:00` (days in French or
  English; a day not listed is closed). `Lundi au vendredi : 8h - 17h` is
  read too; an unreadable line is refused. A closing time of `24:00` is
  published as `23:59` (Google's form for "open until midnight").
- Coordinates in decimal degrees, read from the profile's map; both or none.
- Areas served: only the places actually delivered to, one per line.

**Per-supplier settings** (Admin → Fournisseurs → the supplier's form) are
typed by the integration itself (`settings_schema`): subcategory allowlist
and filter rules (instead of `SUPPLIER_SYNC_SUBCATEGORY_ALLOWLIST` /
`SUPPLIER_PRODUCT_FILTER_RULES`), stock-sync thresholds (instead of
`SUPPLIER_SYNC_MIN_*`), Ingram environment / country / ship-to contact,
file-feed URL and login mode. Empty fields keep the environment's value.

**Stays in the environment**: infrastructure and secrets, integration
credentials (Ingram, Icecat, PayZen, PayPal), the structural choices of the
deployment (`TERRITORY_PROFILE`, `SHOP_MODE`, `REFERENCE_CURRENCY`,
`SHOP_COUNTRY_CODE`, `TAX_TERRITORY_CODE`, `SEED_FRENCH_POLYNESIA_LOGISTICS`,
`PAYZEN_CURRENCY`), the e-mail provider (`PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER`)
and the kill switches `ICECAT_ENABLED` / `INGRAM_SYNC_ENABLED`.
`INVOICE_SELLER_*`, `INGRAM_SYNC_INTERVAL_HOURS` / `INGRAM_SYNC_CATEGORIES`
and `INGRAM_ORDER_CREATION_ENABLED` only seed the database at the first start
(the supplier row then owns its cadence, categories and « commande
automatique »).

**Propagation.** Every process keeps a snapshot of the table for 30 s at
most; a change is seen at once by the process that wrote it and, through the
Redis counter `settings:version`, within ~3 s by the other API replicas and
the worker (TTL only if Redis is down). The CGV version stamped on an order
is read without cache. The worker's crons (Icecat enrichment, stock
reservations, abandoned carts) are always scheduled and re-read their setting
at each tick: changing an interval or switching one off needs **no restart**.

Every change is journaled (`setting.changed` in Admin → Journal d'audit, with
old and new values, secrets masked) and the row records who made it.

```http
PUT /api/v1/admin/system-settings/default_display_currency
Authorization: Bearer <superuser-token>
{"value": "EUR"}

DELETE /api/v1/admin/system-settings/default_display_currency   # back to the fallback
```

### 3.9 Product enrichment — Icecat

| Variable | Default | Description |
|----------|---------|-------------|
| `ICECAT_USERNAME` | — | Icecat login (Open Icecat: email) |
| `ICECAT_API_KEY` | — | Icecat API key |
| `ICECAT_ENABLED` | `true` | Toggle enrichment |
| `ICECAT_USE_OPEN` | `true` | `false` = Full Icecat (paid) |
| `ICECAT_LANGUAGE` | `fr` | Product sheet language |

### 3.9 bis AI writing — Claude

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | — | Key of a dedicated Anthropic workspace. Unset: the « AI writing » module cannot be switched on and nothing calls the API. Environment only — never in the base, the admin or the logs. Model, effort, monthly budget: Admin → Settings → AI. |

### 3.8 Catalogue freshness, stock reservations and checkout checks

Three background/edge behaviours that decide whether the catalogue tells the
truth. All three are safe to leave at their defaults.

| Variable | Default | Description |
|----------|---------|-------------|
| `STOCK_RESERVATION_TTL_HOURS` | `48` | Stock is decremented when the order is drafted. A checkout abandoned on the payment page used to hold it forever — only `payment.rejected` ever gave it back. An hourly sweep releases orders still in `Pending` past this age. Orders in `AwaitingPayment` (bank transfer under validation) or `PaymentReview` are never touched: a human or an event still owns them. `0` disables the sweep. |
| `SUPPLIER_DELISTING_GRACE_HOURS` | `72` | A SKU the supplier stops returning stays sellable with its last known price and stock. The first absence is only recorded (`products.supplier_missing_since`); the product is deactivated once the gap outlives this delay, so a transient supplier fault cannot empty the catalogue. `0` records the absence but never deactivates. |
| `CHECKOUT_SUPPLIER_AVAILABILITY_CHECK` | `true` | Re-ask the supplier what it actually has before reserving, instead of trusting a snapshot up to two hours old. One request per order, on supplier-managed lines only. A supplier that answers "out of stock" refuses the order; a supplier that cannot be reached never blocks a sale — the snapshot stands. |
| `CHECKOUT_SUPPLIER_CHECK_TIMEOUT_SECONDS` | `8` | Deliberately short: this runs on the checkout critical path, unlike the 60 s the background sync can afford. |
| `TERRITORY_PROFILE` | `PF` | Where the shop sells: `PF` (Polynésie française: XPF, TVA 16 / 13 / 5 / 0 %, Papeete customs corridor and island tree) or `FR` (France métropolitaine: EUR, TVA, no Polynesian starter data). Fills `REFERENCE_CURRENCY`, `SHOP_COUNTRY_CODE`, `TAX_TERRITORY_CODE`, `DEFAULT_TAX_CODE`, `INVOICE_FEES_TAX_CODE`, `PAYZEN_CURRENCY` and `SEED_FRENCH_POLYNESIA_LOGISTICS` unless each is set explicitly. The seed creates the profile's tax rates and starter FX rates. |
| `SHOP_DEFAULT_LOCALE` / `SHOP_LOCALES` / `SHOP_TIMEZONE` | from profile (`fr` / `fr,en` / `Pacific/Tahiti` for PF, `Europe/Paris` for FR) | Language used when nothing else decides, languages offered to visitors (comma list; the interface ships `fr` and `en`), and the time zone of displayed dates. See §3.11. |
| `SHOP_MODE` | `full` | `simple` for a one-warehouse shop selling its own stock, shipped directly to the customer: the admin hides suppliers, customs, exchange rates, spec catalog and multi-leg logistics, the product form defaults to a fixed price, and the supplier sync / Icecat crons are not scheduled. Nothing is deleted: switching back to `full` shows everything again. |
| `SHOP_COUNTRY_CODE` | from profile | ISO country of the shop (address fallback, root of the place tree). |
| `TAX_TERRITORY_CODE` / `DEFAULT_TAX_CODE` | from profile | Territory of the shop's own tax rates and the starting point of the rate applied when neither the product nor its category says otherwise. The rates themselves (code, label, percentage, validity) are created freely in the admin (**Taux de TVA**), and the default rate is chosen there too — a shop outside Polynesia and France defines its own set without redeploying. |

**Confidentiality.** Purchase cost, supplier price, margin and customs rates of
products (and the cost snapshots of order lines) are only serialized for a
superuser's request; the public storefront API never returns them.
| `CART_ABANDONMENT_REMINDER_DELAY_HOURS` | `24` | A cart untouched for this long, never ordered, gets one reminder e-mail (hourly sweep, `cart.abandoned` outbox event): a customer's, or a visitor's server cart once they typed an e-mail in a form (stock alert, quote — R8 / U9; the storefront keeps the visitor's cart on the server under a random `X-Cart-Token` and merges it into the account at sign-in, the larger quantity winning per product). Customers can opt out of commercial e-mails in their preferences. `0` disables the sweep. |
| `CART_ABANDONMENT_MAX_AGE_DAYS` | `14` | Carts older than this are never reminded. |
| `SUPPLIER_FILE_IMPORT_INLINE_MAX_ROWS` | `2000` | A CSV / Excel catalog up to this many rows is imported inside the request. A larger file is stored (`FILE_STORAGE_BACKEND`), a sync log is opened and an ARQ job imports it; the admin screen polls the log. Simulations of a large file resolve only this many rows. |
| `SUPPLIER_FILE_IMPORT_MAX_ROWS` | `250000` | Hard cap on a catalog file (worker memory). The upload itself is capped at 20 MB. |

### 3.9 File storage (payment attachments, queued catalog imports, public media)

| Variable | Default | Description |
|----------|---------|-------------|
| `FILE_STORAGE_BACKEND` | `local` | `s3` in production. **With `ENVIRONMENT=production` the backend refuses to start on `local`** (warning in staging) unless `FILE_STORAGE_ALLOW_LOCAL=true`; with `s3`, `S3_BUCKET_NAME`, `S3_ACCESS_KEY_ID` and `S3_SECRET_KEY_ID` are required |
| `FILE_STORAGE_ALLOW_LOCAL` | `false` | Deliberate single‑host production on a local volume (`storage_data`): set it **and** back that volume up with the database |
| `FILE_STORAGE_LOCAL_ROOT` | `/tmp/fastapi_ecommerce_storage` | Dev only (the image hands this directory to its unprivileged user at start) |
| `MEDIA_PUBLIC_BASE_URL` | — | Public origin of the API (`https://api.example.pf`). Images uploaded from the admin (homepage, products, categories, pages) are re-encoded to WebP, stored under `media/…` in the same storage, and served by `GET /api/v1/media/{id}/{width}.webp` with a one-year immutable cache. Their absolute URLs are built from this origin; empty, the origin of the upload request is used (fine in development, wrong behind a proxy). |
| `MEDIA_MAX_UPLOAD_BYTES` | `8388608` | Largest image accepted by `POST /admin/media` (8 MB). Keep it under Caddy's `request_body` limit (16 MB). |
| `S3_ENDPOINT_URL` | — | S3 endpoint (when backend=s3); empty for AWS. Cloudflare R2: `https://<account_id>.r2.cloudflarestorage.com` |
| `S3_ACCESS_KEY_ID` | — | S3 access key |
| `S3_SECRET_KEY_ID` | — | S3 secret key |
| `S3_BUCKET_NAME` | — | S3 bucket |
| `S3_REGION` | `us-east-1` | S3 region; `auto` for Cloudflare R2 |

The client signs with SigV4 and uses path-style URLs
(`<endpoint>/<bucket>/<key>`). It sends checksums only when an operation
requires them. Any S3-compatible store works: AWS, Cloudflare R2, MinIO,
Scaleway…

**Who reaches the bucket.** The API and the worker read and write it. Public
images are still served by the API (`/api/v1/media/…`), so the bucket stays
**private**: no public access, no custom domain. Only one call goes from a
browser straight to the bucket: the customer's purchase-order upload, a
presigned `PUT` from the storefront. That call needs a CORS rule on the bucket
and the endpoint origin in `CSP_EXTRA_SOURCES` (see below). The admin opens
payment documents through a presigned link in a new tab; that needs neither.

#### Moving the files to Cloudflare R2

R2 does not bill egress. At the time of writing, the first 10 GB-month of
storage, 1 million writes and 10 million reads per month are free. The
account needs a payment method on file. Check the current prices on
Cloudflare's R2 pricing page.

1. **Bucket.** In the Cloudflare dashboard, go to R2 → *Create bucket* and set:
   - name: e.g. `natimai-ecommerce` (the examples below use it);
   - location: *Automatic*, with the hint *Oceania* (or the region closest to
     the server);
   - storage class: *Standard*.

   Leave public access off.
2. **API token.** Go to R2 → *Manage API tokens* → *Create API token*. Give it
   the *Object Read & Write* permission, restricted to this bucket. Note
   three values:
   - the *Access Key ID*;
   - the *Secret Access Key* (shown only once);
   - the S3 endpoint `https://<account_id>.r2.cloudflarestorage.com`
     (`https://<account_id>.eu.r2.cloudflarestorage.com` for a bucket in
     the EU jurisdiction: copy it as the dashboard shows it).
3. **CORS.** In the bucket, open *Settings* → *CORS policy* and allow the
   storefront origin:

   ```json
   [
     {
       "AllowedOrigins": ["https://example.pf", "https://www.example.pf"],
       "AllowedMethods": ["PUT"],
       "AllowedHeaders": ["Content-Type"],
       "MaxAgeSeconds": 3600
     }
   ]
   ```

4. **CSP.** In the root `.env`, add the endpoint to `CSP_EXTRA_SOURCES`
   (separate it from other origins with a space). Then restart Caddy:

   ```
   CSP_EXTRA_SOURCES=https://<account_id>.r2.cloudflarestorage.com
   ```

5. **Settings.** Keep `FILE_STORAGE_BACKEND=local` for now and add to the
   root `.env`:

   ```
   S3_ENDPOINT_URL=https://<account_id>.r2.cloudflarestorage.com
   S3_ACCESS_KEY_ID=…
   S3_SECRET_KEY_ID=…
   S3_BUCKET_NAME=natimai-ecommerce
   S3_REGION=auto
   ```

   Then run `docker compose up -d api worker`.
6. **Dry run.** It lists what would be copied and every file the database
   points at that is missing. It writes nothing:

   ```bash
   docker compose exec -T api python -m app.scripts.migrate_storage_to_s3
   ```

7. **Copy.** Do this during a quiet hour:

   ```bash
   docker compose exec -T api python -m app.scripts.migrate_storage_to_s3 --apply
   ```

   The copy:
   - keeps every storage key;
   - records each file's content type;
   - checks the size of each copy;
   - skips files already in the bucket, so it can be run again;
   - deletes nothing.

   A non-zero exit means a copy failed or a referenced file is missing. Read
   the list before going on.

   A document uploaded between this copy and the switch stays on the volume.
   The second copy in step 8 catches it.
8. **Switch.** Set `FILE_STORAGE_BACKEND=s3` in the root `.env` and remove
   `FILE_STORAGE_ALLOW_LOCAL`. Run `docker compose up -d api worker`, then run
   the copy once more with `--apply`. It should copy nothing, or only the few
   files uploaded in the meantime.
9. **Check** three things:
   - a product image shows on the storefront;
   - a payment document opens from the admin (*Payments to validate*);
   - a purchase-order upload works, on staging or with a test order.

   The browser console shows any CORS or CSP refusal.
10. **Backups.** Set `STORAGE_RCLONE_SOURCE` (see
    [Backups](#12-backups--restore)). From now on the backup copies the
    bucket and no longer archives the volume.
11. **Keep the `storage_data` volume** for a few weeks: it is the way back.
    To roll back:
    1. Set `FILE_STORAGE_BACKEND=local` and `FILE_STORAGE_ALLOW_LOCAL=true`,
       then restart.
    2. Copy back the files uploaded to R2 since the switch:
       `rclone copy r2:natimai-ecommerce <volume path>`.
12. **Retire the volume.** Once you no longer want the way back:
    1. Run the dry run of step 6 again: nothing to copy, nothing missing.
    2. Keep a last archive of the volume off the server:

       ```bash
       docker compose exec --index 1 -T api tar czf - -C /tmp fastapi_ecommerce_storage > backups/volume-final.tar.gz
       ```

       ```bash
       rclone copy backups/volume-final.tar.gz r2:natimai-ecommerce-backup/volume-final
       ```

    3. Empty it:

       ```bash
       docker compose exec --index 1 -T api find /tmp/fastapi_ecommerce_storage -mindepth 1 -delete
       ```

    The volume stays declared in `docker-compose.yml` (development and
    single-host installs use it), empty and unused: with
    `FILE_STORAGE_BACKEND=s3` the application never reads or writes it.

### 3.9bis Invoicing (M3)

| Variable | Default | Description |
|----------|---------|-------------|
| `INVOICE_SELLER_NAME` | `Natimai Solutions` | Seller name printed on invoices |
| `INVOICE_SELLER_ADDRESS` | *(empty)* | **Required** — outside `ENVIRONMENT=local`, issuance is now **refused** (and an operational alert raised) while the trading name, the address or the registration number is missing. Not issuing is reversible: the order stays invoiceable once the identity is filled. Issuing a non-compliant document is not — the number is already burned in a gap-free sequence, and the invoice is immutable |
| `INVOICE_SELLER_REGISTRATION` | *(empty)* | **Required** — RC Papeete number + n° TAHITI |
| `INVOICE_SELLER_EMAIL` / `INVOICE_SELLER_PHONE` | *(empty)* | Contact details on the document |
| `INVOICE_LEGAL_FOOTER` | *(empty)* | Legal mentions printed at the bottom of the invoice |
| `INVOICE_FEES_TAX_CODE` | `TVA_NORMALE` | Starting point of the `TaxRate.code` used to ventilate shipping/payment fees in the tax breakdown. The admin changes it (and the default rate, `DEFAULT_TAX_CODE`) under **Taux de TVA → Taux appliqués**; its choice, stored in `system_settings`, wins. Former `TGC_*` codes are still understood. ⚠️ Confirm with your accountant |

> **PDF rendering** relies on WeasyPrint and its system libraries (pango,
> cairo, gdk-pixbuf) — present in the backend image. The import is lazy: on a
> host without them, invoices are still **issued and stored** (the snapshot is
> the source of truth) and only the PDF endpoints answer `503`
> (`invoice.pdf.unavailable`).

> **Delivery.** Issuing is not delivering: the invoice is e-mailed to the
> customer on `invoice.issued`, carrying the amounts and a link to the account
> page rather than the PDF (a missing font must not cost the customer the
> notice that they have been invoiced). `invoices.emailed_at` makes it
> idempotent — the outbox delivers at least once. This needs
> `PAYMENT_NOTIFICATIONS_EMAIL_PROVIDER` set to a real provider; the value is
> validated at startup, an unknown one no longer falls back to `noop`.

> **Credit notes (Z2).** A refund issues a credit note (`AV-AAAA-NNNNN`) on its
> own gap-free counter, keyed on the refund id so a replayed event cannot burn
> a second number. The tax split comes from the original invoice, never
> recomputed, and is prorated on a partial refund. Endpoints: customer
> `GET /invoices/me/credit-notes[…]`, admin `GET /admin/credit-notes[…]`
> including `export.csv`.

### 3.10 Antivirus & security

| Variable | Default | Description |
|----------|---------|-------------|
| `CLAMAV_ENABLED` | `false` | Scan uploaded attachments. **Mandatory outside `ENVIRONMENT=local`**: with `false` the NoOp scanner marks every file clean, so the backend refuses to start (warning only in local). The compose files and k8s manifests already set it to `true` |
| `CLAMAV_HOST` | `clamav` | ClamAV daemon host |
| `CLAMAV_PORT` | `3310` | ClamAV daemon port |
| `ENABLE_GROUP_PERMISSIONS` | `false` | Enable RBAC group checks (turn on after security groups are seeded and verified) |
| `SEED_FRENCH_POLYNESIA_LOGISTICS` | `true` | Seed the French Polynesia starter logistics (France → Papeete import corridor, PF zone tree + postal codes) on `initial_data`. Set `false` for a classic one-warehouse shop: only carriers and shipping statuses are seeded; create your warehouse and warehouse → customer routes (grid by weight band, franco) in *Trajets & Lieux* and your carriers in *Transporteurs* |
| `CLIENT_IP_HEADER` | *(empty)* | **Set automatically to `X-Forwarded-For` by `docker-compose.proxy.yml`** (Caddy in front; for Cloudflare see `CADDY_TRUSTED_PROXIES`, §9). Set it yourself only for another proxy setup. Name of the trusted header carrying the real client IP: `CF-Connecting-IP` (Cloudflare) or `X-Forwarded-For` (Caddy/nginx/traefik — the **last**, proxy-appended entry of the chain is used; earlier entries are client-forgeable). Used by the login rate limiter — left empty, all requests share the proxy's IP and the per-IP throttle (10 login attempts/min) becomes a **global** throttle for every customer. Leave empty **only** when the API is directly exposed (a forged header would otherwise bypass the throttle). |
| `LOGIN_RATE_LIMIT_ATTEMPTS` | `10` | Login attempts per IP per window (Redis-backed, fail-open) |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `60` | Throttle window |

**Other per-IP limits (R8 / U5)** — fixed in code, same Redis fixed window
(fail-open): sign-up code `POST /signup/send-otp` 5 / 10 min, stock alert
`POST /stock-alerts` 10 / min, quote request `POST /cart/quote-request`
10 / 10 min, guest quote `POST /cart/guest-quote-request` 5 / 10 min,
`POST /cart/checkout` 10 / min. Over the limit the API answers `429` with
`<scope>.rate_limited`. They rely on `CLIENT_IP_HEADER` as the login limiter
does.

**Captcha (Cloudflare Turnstile, R8 / U5)** — optional, configured in the
back-office (*Paramètres → Sécurité*): `captcha_turnstile_site_key` (public,
sent to the storefront by `GET /system/config`) and `captcha_turnstile_secret`.
With both set, the sign-up code request, a visitor's stock alert and the guest
quote must carry a Turnstile token (`X-Captcha-Token` header; the storefront
widget adds it); the API verifies it at
`https://challenges.cloudflare.com/turnstile/v0/siteverify` (`captcha.required`
/ `captcha.failed`, 400) and fails open if Cloudflare does not answer. Create
the widget at <https://dash.cloudflare.com/?to=/:account/turnstile> with the
shop's bare domain; the storefront CSP already allows
`challenges.cloudflare.com`. Leave both keys empty for no captcha.
| `LOGIN_LOCKOUT_MAX_FAILURES` | `5` | Wrong passwords from one address before that address is locked out of the account (the owner, elsewhere, still signs in) |
| `LOGIN_LOCKOUT_MINUTES` | `15` | Lock duration (per address, and account-wide) |
| `LOGIN_ACCOUNT_LOCKOUT_MAX_FAILURES` | `50` | Consecutive failures from any addresses before the account itself locks (distributed brute force); a password reset lifts it |

---

### 3.10bis Administration: two-factor authentication, audit trail, network (R6)

| Variable | Default | Description |
|----------|---------|-------------|
| `ADMIN_2FA_REQUIRED` | *(auto)* | Empty = **required in production**, optional elsewhere. Required, an administrator without two-factor authentication signs in but only reaches **Sécurité du compte** (QR code to scan, recovery codes shown once) until it is set up |
| `SECRETS_ENCRYPTION_KEY` | — | Fernet key encrypting the 2FA secrets (and file-feed supplier logins). **The backend refuses to start in production without it** (2FA required, nobody could enrol) |
| `AUDIT_LOG_RETENTION_DAYS` | `400` | Days the audit trail is kept (0 = forever), purged daily at 04:10 |
| `ADMIN_ALLOWED_IPS` | *(everyone)* | Caddy (`docker-compose.proxy.yml`): space-separated ranges allowed on `admin.{DOMAIN}` and `/api/v1/admin/*`. Behind Cloudflare, declare its ranges as `trusted_proxies` first |

* Sign-in of an administrator with 2FA: password, then the 6-digit code of
  the app (or a recovery code, consumed). A wrong code counts towards the
  account lockout like a wrong password; a code is accepted once.
* Lost phone and no recovery code: another administrator resets it
  (Utilisateurs → icône bouclier) — the person enrols again at the next
  sign-in. Nobody resets their own: that is « Désactiver » in *Sécurité du
  compte*, which asks for the password and a code.
* **Journal d'audit** (Site et système): every POST / PUT / PATCH / DELETE of
  an administrator (route, path parameters, query string with secrets masked,
  status, IP — never the request body) and every administrator sign-in,
  failed password, failed code and 2FA change.

### 3.11 Languages and currencies (R7)

The storefront and the admin speak **French and English**. Nothing to deploy
beyond the three variables above; what decides the language:

- **Storefront**: the visitor's choice (language switch in the header or the
  account preferences, saved in the `locale` cookie and, once signed in, in the
  customer's preferences), else the browser's
  `Accept-Language`, else `SHOP_DEFAULT_LOCALE`. Rendered server-side in that
  language (`<html lang>`, Quasar strings, dates and amounts).
- **Admin**: the toggle in the account menu (kept in the browser), else the
  browser language, else French.
- **API**: every call carries `Accept-Language`; error messages (`message`
  field) come back in that language, the `code` never changes.
- **Orders**: the language is frozen on the order at checkout
  (`orders.locale`). Every e-mail about the order — confirmation, payment,
  status changes, balance request, quote — uses it, even when the worker sends
  it days later. E-mails not tied to an order use the customer's saved
  preference. Templates live in `backend/app/templates/email/<lang>/`; a
  missing English template falls back to French.

**Stays in French on purpose**: invoices and credit notes (French legal
documents — the quote PDF follows the customer's language), the internal
e-mails to the shop (payment events, quote requests), the labels of the
runtime settings and of the backend catalogue. **Shop content** (products,
categories, site pages, home page blocks, characteristic labels) is translated
from the back-office: every form has language tabs (the default language
first, then the languages the shop offers — Paramètres → Affichage); the
storefront serves a visitor the translation when there is one, else the
default-language text (a content page then says so). A translation whose
source text changed since is flagged « à relire » until someone reviews it.

**Currencies**: amounts are displayed with the decimals of their currency
(`/currency/display-rates` returns them; XPF has none, EUR has two), in the
currency the order was placed in for everything that is binding (orders,
invoices, payments), and converted to the visitor's display currency
(`default_display_currency` in `/system/config`, then the visitor's choice)
for catalogue prices only. The display currencies offered are the active
exchange rates (**Taux de change**). PayZen's payment page follows the order
language.


### 3.12 Customer data rights in self-service (R8 / U8)

No configuration. From « Mon compte → Profil et sécurité » a customer can:

- **download their data** — `GET /users/me/export` returns a JSON file
  (profile, preferences, addresses, orders and lines, payments, quote
  requests, stock alerts, favourites, reviews, group requests, notifications,
  sign-in providers; never credentials or secrets), 5 exports an hour per
  account;
- **delete their account** — `POST /users/me/delete` with the e-mail typed
  back and the password (not required for an account that only signs in with
  Google / Microsoft). Addresses, favourites, preferences, notifications,
  open carts, sign-in links and reviews are deleted; quote requests and stock
  alerts are scrubbed; the user row becomes an anonymous, disabled shell
  (`deleted-<id>@anonymised.invalid`) so that orders, invoices and payments
  keep their reference for the legal retention period. Every session is
  closed and an `account.deleted` entry is written to the audit log. An
  order still in progress (neither delivered, cancelled nor refunded) blocks
  the deletion (`409 account.delete.open_orders`); an administrator account
  is removed from the back-office instead.

The privacy page (`/confidentialite`) points to these two actions.

## 4. Frontend (Vite, build‑time)

> **Docker build**: both frontend images accept a `VITE_API_URL` build arg
> (wired by `docker-compose.yml` from the root `.env`). Set
> `VITE_API_URL=https://api.<DOMAIN>` in the root `.env` before
> `docker compose build` — without it the images embed `localhost:8000`.
> The per-app `.env` files below apply to non‑Docker (dev) builds.

### Storefront (`frontend/`)

| Variable | Required | Description |
|----------|----------|-------------|
| `VITE_API_URL` | yes | Backend base URL **without** `/api/v1` (the client appends it), e.g. `https://api.example.com` |
| `VITE_PUBLIC_SITE_URL` | recommended | Public storefront origin (`https://example.com`): canonical links, Open Graph URLs, JSON-LD and the `sitemap.xml` URLs (R8 / U6). Set the GitHub environment variable of the same name for `deploy.yml`. Without it the SSR server derives the sitemap origin from the request host, and pages carry no canonical link. |
| `VITE_OAUTH_ENABLED` | no | `true` shows the Google/Microsoft buttons on the login page. Leave unset/`false` until backend OAuth is configured (section 7) |

Both fronts also take, at build time, `VITE_SENTRY_DSN` (browser-side Sentry, empty = off), `VITE_SENTRY_ENVIRONMENT` and `VITE_APP_RELEASE` (set by `deploy.yml` from the GitHub environment variable `VITE_SENTRY_DSN`, the target environment and the commit). 10 % of page loads are traced.

### Admin (`admin-frontend/`)

| Variable | Required | Description |
|----------|----------|-------------|
| `VITE_API_URL` | yes | Backend base URL without `/api/v1` |

---

## 5. Phase 2 — card payment requires a logged‑in customer

`POST /payments/initiate` is tied to a user account (`Payment.user_id` is
non‑nullable). The storefront therefore requires the customer to log in before
paying by card:

- Cart → **"Payer par carte bancaire"** → `/checkout`.
- If not authenticated, `/checkout` shows a **"Se connecter"** button →
  `/connexion?redirect=/checkout`.
- Login uses `POST /login/access-token` (email/password). Tokens are stored under
  the `frontend.*` localStorage keys.

No extra variable is needed for email/password login — only `VITE_API_URL`.

---

## 6. Minimal `.env` template (repository root)

```dotenv
# --- Core (required) ---
ENVIRONMENT=production
SECRET_KEY=replace-with-openssl-rand-hex-32
POSTGRES_SERVER=postgres
POSTGRES_PORT=5432
POSTGRES_USER=postgres
POSTGRES_PASSWORD=replace-with-strong-password
POSTGRES_DB=fastapi_ecommerce
REDIS_SERVER=redis
REDIS_PASSWORD=replace-with-strong-password
FIRST_SUPERUSER=admin@example.com
FIRST_SUPERUSER_PASSWORD=replace-with-strong-password

# --- URLs / CORS ---
FRONTEND_HOST=https://shop.example.com
ADMIN_FRONTEND_HOST=https://admin.example.com
BACKEND_CORS_ORIGINS=https://shop.example.com,https://admin.example.com
# Public API origin baked into the frontends at `docker compose build`
VITE_API_URL=https://api.example.com

# --- Email (Mailgun example) ---
EMAILS_FROM_EMAIL=no-reply@example.com
EMAILS_API_URL=https://api.mailgun.net/v3/example.com/messages
EMAILS_API_KEY=
EMAIL_SUPPORT=support@example.com
EMAIL_CONTACT=contact@example.com

# --- Payment (PayZen) ---
PAYZEN_MODE=PRODUCTION
PAYZEN_SITE_ID=
PAYZEN_API_PASSWORD_PROD=
PAYZEN_PUBLIC_KEY_PROD=
PAYZEN_API_ENDPOINT=https://api.osb.pf
PAYZEN_STATIC_URL=https://static.osb.pf
# PayPal (optional — switched on from the admin once filled)
PAYPAL_MODE=live
PAYPAL_CLIENT_ID=
PAYPAL_CLIENT_SECRET=
PAYPAL_WEBHOOK_ID=

# --- Ingram Micro (catalog + auto PO) ---
INGRAM_ENVIRONMENT=production
INGRAM_CLIENT_ID=
INGRAM_CLIENT_SECRET=
INGRAM_CUSTOMER_NUMBER=
INGRAM_ORDER_CREATION_ENABLED=false
INGRAM_SHIP_TO_ADDRESS_LINE1=
INGRAM_SHIP_TO_CITY=
INGRAM_WEBHOOK_SECRET=  # generate: openssl rand -hex 32

# --- Icecat ---
ICECAT_USERNAME=
ICECAT_API_KEY=

# --- Storage ---
FILE_STORAGE_BACKEND=s3
MEDIA_PUBLIC_BASE_URL=https://api.example.pf
S3_ENDPOINT_URL=          # Cloudflare R2: https://<account_id>.r2.cloudflarestorage.com
S3_ACCESS_KEY_ID=
S3_SECRET_KEY_ID=
S3_BUCKET_NAME=
S3_REGION=auto            # R2; the AWS region otherwise

# --- OAuth social login (optional — see section 7) ---
# GOOGLE_CLIENT_ID=
# GOOGLE_CLIENT_SECRET=
# MICROSOFT_CLIENT_ID=
# MICROSOFT_CLIENT_SECRET=
# OAUTH_REDIRECT_BASE_URL=https://api.example.com
# FRONTEND_OAUTH_REDIRECT_URL=https://shop.example.com/oauth/callback
```

Frontend build env (set per frontend image, not in the root `.env`):

```dotenv
# frontend/.env
VITE_API_URL=https://api.example.com
VITE_PUBLIC_SITE_URL=https://example.com
# VITE_OAUTH_ENABLED=true   # only once backend OAuth is configured

# admin-frontend/.env
VITE_API_URL=https://api.example.com
```

---

## 7. Enabling social login (Google / Microsoft)

1. Create OAuth apps and set redirect URIs to
   `${OAUTH_REDIRECT_BASE_URL}/api/v1/auth/{google|microsoft}/callback`.
2. Backend `.env`: set the provider id/secret, `OAUTH_REDIRECT_BASE_URL`
   (public backend URL) and `FRONTEND_OAUTH_REDIRECT_URL`
   (`https://shop.example.com/oauth/callback`).
3. Storefront build: set `VITE_OAUTH_ENABLED=true` and rebuild.

Flow: storefront → `GET /api/v1/auth/{provider}/login` → provider →
`GET /api/v1/auth/{provider}/callback` → the backend sets the **HttpOnly refresh
cookie** and redirects to `FRONTEND_OAUTH_REDIRECT_URL` (no token in the URL).
The `/oauth/callback` page then calls `/login/refresh-token` to obtain its
in-memory access token. Inactive users are rejected with `?oauth_error=user_inactive`.

---

## 8. Deployment chain — docker compose on the server

The stack runs on the server with docker compose. Three ways to get the images
there; all run the same migrations and the same compose files.

### 8.1 Release by tag, deploy on the server (recommended)

A release is three clicks on GitHub and one command on the server; nothing
has to run on a workstation.

**1. Prepare.** *Actions → « Préparer une version » → Run workflow*, on
`main` ([`.github/workflows/prepare-release.yml`](../.github/workflows/prepare-release.yml)).
The *Version* field takes `X.Y.Z`, or `patch` / `minor` / `major`; left empty
it is the patch after the latest `## [X.Y.Z]` section of `CHANGELOG.md`. The
workflow refuses a version that is malformed, not above the latest released
one, already tagged, or whose branch `release/vX.Y.Z` already exists, and
refuses to run when there is nothing to release (no fragment, nothing under
« [Unreleased] »). Otherwise it runs
`python3 scripts/release/changelog.py release X.Y.Z --date <today, UTC>`
(below), commits « Version X.Y.Z » on a branch `release/vX.Y.Z`, starts the
CI on it and opens the pull request « Version X.Y.Z », whose description holds
the version's notes. The run's summary links to it.

A pull request opened by a workflow gets no `pull_request` CI run (GitHub
does not start workflows from the `GITHUB_TOKEN`'s events): the CI is started
on the branch by `workflow_dispatch`, and its « CI verte » status lands on the
same commit. If the branch has to be brought up to date with `main`
(*Update branch*), that push starts the usual CI. When that update brings in
pull requests merged in the meantime, it also brings their `changelog.d/`
fragments, which nothing would fold into this version: the CI then fails
(« Aucun fragment restant sur une branche de version »). Close the pull
request, delete the branch `release/vX.Y.Z` and run « Préparer une version »
again.

Opening the pull request needs *Settings → Actions → General → Workflow
permissions → Allow GitHub Actions to create and approve pull requests*. When
it is off, the branch is pushed and the CI started all the same, and the run
fails with the link to open the pull request by hand (*Compare & pull
request*, title « Version X.Y.Z »).

**2. Merge** the pull request once the CI is green. If GitHub asks for an
approval first (the `main` ruleset may require one for a pull request whose
only commit was pushed by a workflow), approve it: *Files changed → Review
changes → Approve*; the owner may, since the author is `github-actions[bot]`.
[`.github/workflows/tag-release.yml`](../.github/workflows/tag-release.yml)
runs on every change of `CHANGELOG.md` on `main`: when the latest released
version has no tag yet, it creates `vX.Y.Z` on the commit that introduced its
section (the merge) and starts `release.yml` on that tag. A tag that exists
already (created by hand, or by a release drafted on GitHub) is left alone,
and `release.yml` is only started for it if it never ran. If the run was cut
between the tag and the release, run *Actions → « Tag de version » → Run
workflow* on `main` again.

**3. Publish.** [`.github/workflows/release.yml`](../.github/workflows/release.yml)
runs (*Actions → Release*) on the tag, whether pushed or started by step 2
(*Run workflow* with the tag as the reference also works; a branch is
refused). It then:

1. refuses a tag that is not exactly `vX.Y.Z`, or a commit without a green CI
   (same rule as §8.2);
2. checks the URLs the frontends will bake in
   ([`scripts/release/check-vite-urls.py`](../scripts/release/check-vite-urls.py)):
   `VITE_API_URL` must be exactly `https://api.<domain>` (no path, port or
   trailing `/`), because Caddy serves the API only there (§9: storefront on
   `<domain>`, admin on `admin.<domain>`). When `VITE_PUBLIC_SITE_URL` is set
   it must be `https://<domain>`, the bare domain (`www.<domain>` is refused:
   Caddy redirects it), and `VITE_API_URL` must be `https://api.` + that same
   host. When it is unset the build goes on with a warning: pages
   carry no canonical link and the sitemap takes the request's host — set it;
3. builds `api`, `frontend` and `admin` with the variables of the `production`
   GitHub environment (`VITE_API_URL`, `VITE_PUBLIC_SITE_URL`,
   `VITE_SENTRY_DSN`, see §8.2), pushes them to
   `ghcr.io/<owner>/<repo>/<image>:X.Y.Z`, and signs each pushed digest with
   cosign, keyless (the signature names this workflow, the tag and the commit);
4. creates the GitHub release, unless it already exists, with the version's
   section of `CHANGELOG.md` as its notes
   (`python3 scripts/release/changelog.py notes X.Y.Z`; generated notes when
   the tag has no such section).

The frontend images carry the origins they were built with as labels (set by
their Dockerfiles, so also on images built by `deploy.yml` or on the server):
`solutions.natimai.vite-api-url` on both, `solutions.natimai.vite-public-site-url`
on the storefront. The labels are part of the image configuration, hence of
the signed digest. To read them:

```bash
docker image inspect --format '{{index .Config.Labels "solutions.natimai.vite-api-url"}}' \
  ghcr.io/<owner>/<repo>/frontend:X.Y.Z
```

Images of v1.0.1 and earlier have no such label.

If the `production` environment has *Required reviewers*, the build waits for
an approval. Nothing is deployed by this workflow.

**By hand (fallback).** If « Préparer une version » cannot push, fold the
changelog from a checkout and open the pull request « Version X.Y.Z » yourself:

```bash
python3 scripts/release/changelog.py release X.Y.Z   # --date YYYY-MM-DD if not today
# … branch release/vX.Y.Z, pull request « Version X.Y.Z », merged …
```

Once it is merged, `tag-release.yml` tags the merge and starts `release.yml`
as in step 2: the tag cannot be put on another commit. Push the tag by hand
only when `tag-release.yml` failed to create it (e.g. tags protected against
the `GITHUB_TOKEN`; its error names the commit), or create the release on
GitHub with that tag and target, which creates the tag:

```bash
git tag vX.Y.Z <merge commit> && git push origin vX.Y.Z
```

`release` moves the « [Unreleased] » entries and the `changelog.d/` fragments
under `## [X.Y.Z] - <date>`, points the `[Unreleased]` compare link at
`vX.Y.Z` (adding the `[X.Y.Z]` link) and deletes the fragments
(`changelog.d/README.md`). `latest` prints the latest released version,
`next [patch|minor|major|X.Y.Z]` the version to release (validated), `notes
X.Y.Z` a released version's notes. A tag pushed by hand starts `release.yml`
by itself.

**4. Deploy.** On the server, as the `deploy` user, once `release.yml` is done:

```bash
cd /home/deploy/natimai-ecommerce && ./scripts/deploy/deploy.sh v1.4.0
```

[`scripts/deploy/deploy.sh`](../scripts/deploy/deploy.sh) (POSIX sh, runs
under BusyBox `ash`):

1. fetches the tags and shows the commits, the new migrations and a warning
   when `.env.example`, compose files or the Caddyfile changed, then asks for
   confirmation (`-y` skips it);
2. checks the repository out at the tag (detached HEAD), pulls every image of
   the stack and verifies, with `cosign verify`, that each of the three
   application images, by the digest just pulled, was signed by `release.yml`
   for this tag and this commit. A missing or wrong signature stops here: the
   repository goes back to where it was and nothing in service changes. Then
   it compares the `solutions.natimai.vite-api-url` label of the `frontend`
   and `admin` images with `VITE_API_URL` in the server's `.env`: when they
   differ it stops the same way, before the dump, the migrations and the
   switch, and prints both values (fix the GitHub variable and publish a new
   tag, or fix the `.env` if it is the one that is wrong). An image without
   the label (older releases) only gets a warning; the storefront check of
   step 4 covers it;
3. dumps the database (`backups/pre_deploy_<version>_<stamp>.dump`, the 5
   latest are kept), runs `migrate`, then `up -d --no-build` with
   `docker-compose.images.yml`. Going back to an older tag skips `migrate`:
   the database keeps the newer schema, which the older code ignores
   (migrations are additive);
4. waits for `/api/v1/healthz/ready` (on `API_URL`, else `VITE_API_URL` from
   `.env`, else from inside the `api` container), then for the storefront
   `https://<DOMAIN>/` and the admin `https://admin.<DOMAIN>/` (`DOMAIN` from
   `.env`) to answer through Caddy: 2xx or 3xx, the storefront after
   redirects (a server-render error is a 500); for the admin a 403 also
   passes when `ADMIN_ALLOWED_IPS` is set, since the server itself need not
   be in that list. Last, one of the scripts the storefront home page loads
   must contain `VITE_API_URL` from `.env`, trailing `/` aside (the API
   client is loaded at start-up): this catches a storefront built for another API origin even
   without the label. After 5 minutes without the API, 2 minutes without the
   storefront or the admin, or at once when the storefront's scripts call
   another API origin, the previous version goes back in service: the version the `api`
   container was running when the script started (a GHCR tag, or the images
   built on the server by `update.sh`, §8.3). `AUTO_ROLLBACK=false` keeps the
   new one. The schema stays migrated: restore the dump if it must go back
   (`./scripts/backup/restore.sh --production <dump>`). Ctrl-C or a dropped
   SSH session is handled the same way: before the switch the repository goes
   back to where it was, after it the previous version is restored;
5. records the version in `.deployed_tag` and prints the previous version
   (`v1.3.0`, or « même version, redéployée » when the same tag was deployed
   again).

The repository stays on the tag. To go back to `update.sh`, run
`git checkout main` first. To roll back by hand, deploy the previous tag
(`./scripts/deploy/deploy.sh v1.3.0`): its images are still on GHCR, and its
migrations are skipped (step 3). If its code cannot run on the newer schema,
restore the pre-deploy dump of the version you are leaving.

**A bad release reached production** (the shop is down although `deploy.sh`
succeeded, e.g. images built with a wrong `VITE_API_URL` by a version that
predates these checks):

1. deploy the previous good tag: `./scripts/deploy/deploy.sh v1.3.0` (its
   images are on GHCR, its migrations are skipped);
2. or, if no good tag exists, rebuild the images on the server from `.env`:
   `docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.proxy.yml up -d --build`
   (without `docker-compose.images.yml`; §8.3). The next `deploy.sh` sees
   images built on the server in service and rolls back to them on failure;
3. then fix the variable of the `production` GitHub environment
   (`VITE_API_URL=https://api.<domain>`, and `VITE_PUBLIC_SITE_URL=https://<domain>`)
   and publish a new tag: a published tag's images never change.

**Server setup (once)**, in addition to §8.2's:

```bash
# cosign 3 or later (release.yml signs in cosign 3's bundle format, which
# cosign 2 does not find). Check what the distribution ships:
apk add cosign && cosign version
# If it says v2.x, install the release binary instead (as root, pick the
# latest v3 on github.com/sigstore/cosign/releases and check its checksum):
#   wget -O /usr/local/bin/cosign \
#     https://github.com/sigstore/cosign/releases/download/v3.X.Y/cosign-linux-amd64
#   chmod +x /usr/local/bin/cosign
# Read access to the packages: a GitHub token (classic) with only
# read:packages, from an account that can read the repository.
docker login ghcr.io -u <github-user>
```

`docker login` stores the token in `~/.docker/config.json` of the `deploy`
user; cosign reads it there too. The repository must have `origin` on GitHub
(`git remote -v`); otherwise pass `REPO=<owner>/<repo>`.

### 8.2 GitHub Actions — manual deploy from GHCR images

`.github/workflows/deploy.yml` is triggered **by hand** (Actions → *Deploy* →
*Run workflow*: a branch, tag or sha, and `staging` or `production`). It:

1. resolves the commit and refuses it unless the *CI* workflow is green on it
   (`skip_ci_check` overrides);
2. builds `api`, `frontend` and `admin` and pushes them to
   `ghcr.io/<owner>/<repo>/<image>:<environment>-<sha>`. The frontends are
   built with the environment's `VITE_API_URL`, hence the environment in the
   tag: a staging image never lands in production. The same URL check as
   §8.1 runs first (`VITE_API_URL` = `https://api.<domain>`, consistent with
   `VITE_PUBLIC_SITE_URL`), with the script of the workflow's own commit;
3. connects over SSH, checks the repository out at that commit and runs
   [`scripts/release/deploy.sh`](../scripts/release/deploy.sh): `pull` →
   database dump (`backups/pre_deploy_<sha>_<stamp>.dump`, the 5 latest are
   kept) → `run --rm migrate` → `up -d --no-build` with
   [`docker-compose.images.yml`](../docker-compose.images.yml) on top of the
   production files, then waits for `/api/v1/healthz/ready`. After 5 minutes
   without it the script prints the API logs, **puts the previous version
   back in service** (`.deployed_tag`; `AUTO_ROLLBACK=false` to keep the new
   one) and fails. The migrations are additive, so the previous code runs on
   the migrated schema; if it must go back too, restore the pre-deploy dump
   (`./scripts/backup/restore.sh --production <dump>`).

One deployment at a time per environment. After a successful run the workflow
tags the commit `deployed-<environment>-<UTC stamp>` and moves the floating
tag `deployed-<environment>` onto it (R8 / U11): `git tag -l 'deployed-production-*'`
is the deployment history. **Rollback**: run the workflow again with the
previous stamped tag as *ref* (its images are still on GHCR, rebuilt from
cache otherwise). Migrations do not go down by themselves — see below.

**GitHub setup** — Settings → Environments → `staging` / `production`
(add *Required reviewers* on `production` to approve each run):

| Kind | Name | Value |
|---|---|---|
| variable | `VITE_API_URL` | `https://api.<domain>` (also used for the health check) |
| variable | `VITE_PUBLIC_SITE_URL` | `https://<domain>` (recommended: canonical links, sitemap; §4) |
| variable | `APP_DIR` | repository path on the server (default `/home/deploy/natimai-ecommerce`) |
| variable | `SSH_PORT` | default `22` |
| secret | `SSH_HOST`, `SSH_USER` | server address, deploy user |
| secret | `SSH_PRIVATE_KEY` | private key whose public half is in the deploy user's `authorized_keys` |
| secret | `SSH_KNOWN_HOSTS` | output of `ssh-keyscan -p <port> <host>` (host key pinned, no trust on first use) |

The application `.env` never goes through GitHub: it stays in `APP_DIR` on the
server. The GHCR token of the run is sent to the server on stdin, used for
`docker login` and logged out at the end.

**Server setup (once)**: Docker with the compose plugin ≥ 2.24, a `deploy`
user in the `docker` group, the repository cloned in `APP_DIR` (deploy key
with read access for a private repository), the root `.env` filled in
(§2, §3, §9 prerequisites), DNS and ports 80/443 (§9), backups (§12).

### 8.3 By hand — build on the server

Without GitHub Actions (or to debug a deploy), build on the server.
[`scripts/release/update.sh`](../scripts/release/update.sh) runs the steps
below in one command, with a database dump first and the health check last
(`-y` skips the confirmation, `--no-pull` deploys the commit already checked out):

```bash
# 0. Prerequisites: root .env complete — including VITE_API_URL=https://api.<DOMAIN>
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.proxy.yml"

# 1. Get the code and build the images on the server.
#    --pull is not optional: base images are floating tags (node:26-alpine,
#    python:3.14-slim), and without it Docker keeps reusing whatever it pulled
#    months ago — which is how a "floating" tag ends up carrying known CVEs.
git pull
$COMPOSE build --pull

# 2. Migrations + seed via the one-shot migrate service
#    (runs `alembic upgrade head` then `app/initial_data.py` — idempotent).
#    Always BEFORE rolling out the new code.
$COMPOSE run --rm migrate

# 3. Roll out
$COMPOSE up -d

# 4. Post-deployment checks (section 10)
```

**Rollback:** `git checkout <previous-tag-or-sha>` then repeat build → up. A
migration rollback (`docker compose run --rm --entrypoint "" migrate uv run
alembic downgrade -1`) is only safe for reversible migrations — prefer
roll‑forward fixes, and restore from backup (section 12) as the last resort.

Then run the [post‑deployment checks](#10-postdeployment-checks).

### Production overrides checklist

| Variable | Dev default | Production |
|----------|-------------|------------|
| `ENVIRONMENT` | `local` | `production` |
| `INGRAM_ENVIRONMENT` | `sandbox` | `production` |
| `FILE_STORAGE_BACKEND` | `local` | `s3` |
| `PAYZEN_MODE` | `TEST` | `PRODUCTION` |
| `CLAMAV_ENABLED` | `false` | `true` (**required** — startup fails otherwise) |
| `INGRAM_ORDER_CREATION_ENABLED` | `false` | `true` (after ship‑to set) |
```

---

## 9. Reverse proxy (Caddy) — docker‑compose deployment

By default the docker‑compose deployment only exposes "raw" ports
(`8000`, `3000`, `3001`) without TLS. For production, a **Caddy** reverse proxy
([`infra/caddy/Caddyfile`](../infra/caddy/Caddyfile) +
[`docker-compose.proxy.yml`](../docker-compose.proxy.yml)) provides a single entry
point on `80`/`443`, **automatic Let's Encrypt TLS termination** and per‑subdomain
routing.

> The former Kubernetes manifests (`infra/k8s/`) were removed on 03/10/2026:
> docker‑compose (section 8) is the only deployment path. `infra/` now holds
> the Caddy configuration alone.

### Routing

| Host | Service | Internal port |
|------|---------|---------------|
| `${DOMAIN}` (bare domain) | `frontend` storefront (SSR) | 3000 |
| `www.${DOMAIN}` | 301 redirect → bare domain | — |
| `api.${DOMAIN}` | `api` (FastAPI) | 8000 |
| `admin.${DOMAIN}` | `admin-frontend` (nginx) | 80 |

> **Real client IP behind the proxy** — the API only sees Caddy's Docker
> address (e.g. `172.18.0.10`) unless told where the real one is. With the
> `proxy` overlay this is automatic: Caddy rewrites `X-Forwarded-For` with
> the visitor's address (`header_up X-Forwarded-For {client_ip}`, replacing
> any chain the client sent), and `docker-compose.proxy.yml` sets
> `CLIENT_IP_HEADER=X-Forwarded-For` on the API. The login throttle and the
> audit log then record the visitor.
>
> **Behind Cloudflare** (proxied, orange cloud), Caddy's peer is a Cloudflare
> server, so list Cloudflare's ranges in the root `.env` — Caddy then reads
> `CF-Connecting-IP`, **only** on connections coming from those ranges (a
> request sent straight to the server cannot forge its address):
>
> ```bash
> # https://www.cloudflare.com/ips/ — check the list is current
> CADDY_TRUSTED_PROXIES="173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32"
> ```
>
> Then `docker compose … up -d caddy` (Caddy reads it at start). The same
> setting makes `ADMIN_ALLOWED_IPS` match the visitor rather than Cloudflare.
> Entries recorded before the fix keep the proxy address.

### Cloudflare: direct access and tunnel

Behind Cloudflare, traffic can come in by two paths kept ready at the same
time: **direct access** (Cloudflare → ports 80/443, above) and a **Cloudflare
tunnel** (`cloudflared` → Caddy on `:8080`, a port never published, through
the Docker network `tunnel`). Every site in the Caddyfile has both addresses
(`api.{$DOMAIN}, http://api.{$DOMAIN}:8080`); on `:8080` Caddy believes
`CF-Connecting-IP` from the `tunnel` subnet only, so the API gets the
visitor's address on both paths. [`scripts/deploy/edge.sh`](../scripts/deploy/edge.sh)
`status | tunnel | direct` switches the proxied DNS records of the four names
in one Cloudflare API transaction. Setup, switching and troubleshooting:
**[CLOUDFLARE_TUNNEL.md](CLOUDFLARE_TUNNEL.md)**.

| Variable (root `.env`) | Default | Role |
|----------|---------|------|
| `COMPOSE_PROFILES` | — | `tunnel` starts the `cloudflared` container with the stack (token in `secrets/cloudflared-token`); leave empty when a host `cloudflared` service carries the tunnel, or without a tunnel. |
| `TUNNEL_SUBNET` | `172.31.254.0/29` | Subnet of the `tunnel` network (Caddy, `cloudflared`, the host through the gateway): the only source believed on `CF-Connecting-IP` on the tunnel path. Change it, with `TUNNEL_CADDY_IP`, if it overlaps an existing network. |
| `TUNNEL_CADDY_IP` | `172.31.254.3` | Caddy's fixed address in that subnet: the tunnel's target, `http://<address>:8080`. |
| `CLOUDFLARED_VERSION` | `2026.11.2` | Tag of the `cloudflare/cloudflared` image (container connector). |

Adding the `tunnel` network touches production even without a tunnel: Caddy
is recreated (a few seconds) by the first deploy that carries it — check
first that the subnet is free (CLOUDFLARE_TUNNEL.md §3.1).

**Rolling back or deploying a release older than the tunnel** (§8.1, a tag
without `scripts/deploy/edge.sh`) while the DNS is on the tunnel: run
`scripts/deploy/edge.sh direct` **first**. That release's Compose files and
Caddyfile have no `tunnel` network, no `:8080` listener and no `cloudflared`
service (`--remove-orphans` removes it): every name would answer Cloudflare
1033/502, and the old checkout has no `edge.sh` to switch back.

### Content-Security-Policy (R8 / U4)

Caddy sets a CSP on the storefront and on the admin (the API sets its own,
`default-src 'none'`). Four optional variables in the root `.env`:

| Variable | Default | Role |
|----------|---------|------|
| `CSP_HEADER` | `Content-Security-Policy` | Set to `Content-Security-Policy-Report-Only` to observe violations in the browser console (and in `CSP_REPORT`) without blocking anything — do this on staging for a full card payment before enforcing. |
| `CSP_PAYMENT_SOURCES` | PayZen / Lyra (OSB) origins | Origins of the payment scripts, frames and calls loaded **in** the page (the PayZen SmartForm). PayPal redirects away: nothing to allow. Set it to your PSP's hosts if they differ (`PAYZEN_STATIC_URL`, the secure host of the form). |
| `CSP_EXTRA_SOURCES` | — | Extra `connect-src` / `img-src` origins: the Sentry ingest host (`https://o123.ingest.sentry.io`), the S3 / R2 endpoint the storefront uploads purchase orders to (`https://<account_id>.r2.cloudflarestorage.com`)… |
| `CSP_REPORT` | — | A whole report directive, e.g. `report-uri https://o123.ingest.sentry.io/api/…/security/?sentry_key=…`. |

The storefront's `manifest-src` allows the API origin: the web app manifest
of the site icon chosen in the back-office (`/branding/{id}/site.webmanifest`)
is served by the API, not by the storefront.

The storefront policy keeps `'unsafe-inline'` on scripts and styles: Quasar's
server rendering inlines the Pinia state in a `<script>` and Vue sets inline
styles; a nonce cannot be injected from the proxy. The admin (a plain SPA with
no third-party script) runs with `script-src 'self'`. Images may come from any
`https:` origin (supplier catalogues).

### Prerequisites

1. **DNS** — A/AAAA records for the bare domain, `www`, `api` and `admin` pointing
   to the server's public IP. Ports `80` and `443` open (HTTP‑01 challenge).
2. **Root `.env`** — `DOMAIN=example.com` and `ACME_EMAIL=<contact>`.
3. **Consistent public URLs** (see §3.1, §3.4, §4):
   - `FRONTEND_HOST=https://example.com`
   - `ADMIN_FRONTEND_HOST=https://admin.example.com`
   - `BACKEND_CORS_ORIGINS=https://example.com,https://admin.example.com`
   - `OAUTH_REDIRECT_BASE_URL=https://api.example.com` (if OAuth is enabled)
   - `FRONTEND_OAUTH_REDIRECT_URL=https://example.com/oauth/callback`
4. **Frontends rebuilt** with the public API URL (baked at build time):
   `frontend/.env` and `admin-frontend/.env` → `VITE_API_URL=https://api.example.com`
   (the client appends `/api/v1`). Without this, the browser would call `localhost:8000`.

### Start

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.proxy.yml up -d --build --pull always
```

- Caddy obtains and renews certificates automatically (Let's Encrypt).
- The `!reset` tag removes the direct port exposure of the app services (Caddy
  becomes the only ingress) → **Docker Compose ≥ 2.24** required.
- The `caddy_data` volume **must be persisted** (it holds the certificates) to avoid
  hitting the ACME rate limit on redeploys.

### Network isolation & port exposure

The `prod` + `proxy` overlay hardens exposure at two levels:

- **No host port published except `80`/`443`** (Caddy). The app ports
  (`8000`, `3000`, `3001`) and data ports (`5432`, `6379`, `3310`, `8080`) are
  removed via the `!reset` tag — reachable only on the internal Docker networks.
  Caddy's own `:8080` (the Cloudflare tunnel's listener) is never published
  either. It is reachable from every Docker network Caddy is on (`default`
  included), but `CF-Connecting-IP` is believed only from the `tunnel`
  subnet (`trusted_proxies` limited to `TUNNEL_SUBNET`): that restriction,
  not who can reach the port, is what protects the visitor's address. Never
  widen it (e.g. to `private_ranges`, which covers `default`).
- **Network partitioning** (defined in `docker-compose.prod.yml`):

  | Network | `internal` | Services | Role |
  |---------|-----------|----------|------|
  | `default` | no (gateway) | caddy, frontend, admin-frontend, clamav, + compute | HTTP routing + Internet egress |
  | `dbnet` | **yes** | postgres, redis (+ api, workers, migrate, health-checker, adminer bridged) | data tier, **no Internet access** |
  | `tunnel` | no (gateway) | caddy (fixed address `TUNNEL_CADDY_IP`), cloudflared (profile `tunnel`) — nothing else | Cloudflare tunnel path to Caddy `:8080` ([CLOUDFLARE_TUNNEL.md](CLOUDFLARE_TUNNEL.md)); defined in `docker-compose.proxy.yml` |

  Consequences: `postgres`/`redis` are on `dbnet` **only** → neither Caddy nor the
  frontends can reach them, and they have **no egress** (`internal` network). The
  `api` and workers are on both networks (egress via `default`, DB via `dbnet`).
  ClamAV stays on `default` because `freshclam` downloads its signatures from the
  Internet. Adminer is no longer exposed (`:8080` removed) — reach it via an SSH
  tunnel or `docker compose exec`.

### Verification

```bash
docker compose logs -f caddy           # certificate acquisition
curl -I https://api.example.com/api/v1/healthz/liveness
curl -I https://example.com            # storefront
curl -I https://admin.example.com
```

> Tune without exposing production: first test with the Let's Encrypt **staging**
> environment (untrusted certs but no rate limit) by adding
> `acme_ca https://acme-staging-v02.api.letsencrypt.org/directory` to the Caddyfile
> global block, then switch back to production once routing is validated.

---

## 10. Post‑deployment checks

After the first deploy (migrations + `initial_data` + workers up), verify:

**Demo catalogue (optional)** — a staging or demo environment can be filled
on purpose with `backend/app/demo/catalogue_demo.json` (4 categories,
15 products including a refurbished one, an on-demand one and a parent with two
variants, a hero, two banners, the « Comment ça marche ? » page):
```bash
docker compose exec -T api python -m app.scripts.seed_demo          # load / update
docker compose exec -T api python -m app.scripts.seed_demo --purge  # remove it all
```
Never automatic: nothing loads it at start-up, and it is refused in
`ENVIRONMENT=production` unless `--allow-production` is passed. Every demo row
carries the `DEMO-` marker, so the purge touches nothing else.

**SEO (R8 / U6)** — served by the storefront's SSR server:
```bash
curl -s https://example.com/robots.txt      # Disallow on private paths + Sitemap line
curl -s https://example.com/sitemap.xml | head   # static pages, categories, products…
```

- **`sitemap.xml`** (rebuilt at most once an hour; every 5 minutes while the
  API fails to give the products, the categories or the shop's languages, and
  then in the default language only) lists the static pages, the
  category pages (`/catalogue?cat=<id>`: the categories the storefront offers
  that hold at least one product on sale, themselves or below them —
  `GET /api/v1/category/sitemap`), the products (`GET /api/v1/product/sitemap`),
  the brand pages, the configurations and the blog articles.
- **Languages.** A page has one address per language: the plain address is
  French (the default, also `x-default`), `?lang=en` gives the English page
  (`/catalogue?cat=<id>&lang=en`, `/produit/<id>/<slug>?lang=en`). The
  parameter wins over the visitor's cookie and `Accept-Language` for that
  page only; it is not saved (the language switcher saves a choice, and drops
  the parameter from the address). Links followed from a `?lang=en` page keep
  `?lang=en` in the address while English is shown. A product keeps the slug
  of its French name in every language. Each indexable page carries
  `<link rel="canonical">` and `<link rel="alternate" hreflang="fr|en|x-default">`;
  the canonical, `og:url` and JSON-LD addresses follow the language the
  **address** names, not the one shown: `?lang=en` → the `?lang=en` address,
  a plain address → the plain address even when a cookie or
  `Accept-Language` shows it in English (so the address marked
  `hreflang="fr"` never names the English one as canonical). A `?lang=` for a
  language the shop does not offer (`available_locales`) still renders it for
  the visitor but takes the plain address as canonical and is never listed.
  The sitemap lists every address in each language the shop offers, each with
  the same `xhtml:link` alternates. A shop offering one language gets neither.
  Crawlers find the English addresses through `hreflang` and the sitemap: the
  links in the HTML are the plain ones.
- **Size.** A sitemap file holds at most 50 000 addresses: with two languages,
  that is about 25 000 pages. Beyond it the products changed least recently
  are left out (the other pages always stay); a sitemap index would be the
  next step if the catalogue ever gets there.
- **Caches.** Rendered pages answer `Vary: Accept-Language, Cookie` (a page
  without `?lang=` follows them); there is no render cache, and `?lang=` is
  part of the address, so no cache can serve one language for the other.

```bash
curl -s https://example.com/sitemap.xml | grep -c '<url>'          # addresses listed
curl -s https://example.com/sitemap.xml | grep -m3 'catalogue?cat='  # category pages + alternates
curl -s 'https://example.com/catalogue?lang=en' | grep -o '<html[^>]*>'     # lang="en-GB" (Quasar's English pack)
curl -s 'https://example.com/catalogue?lang=en' | grep -oE '<link (rel="(canonical|alternate)")[^>]*>'
curl -sI https://example.com/ | grep -i '^vary'                     # Accept-Language, Cookie
```

**Health**
```bash
curl -s $API/api/v1/healthz/liveness   # {"status":"alive","timestamp":...}
# 200 + {"status":"ready","database":true,"redis":true} si tout répond,
# 503 + {"status":"degraded",...} sinon (d'où le -f ci-dessous qui échoue).
curl -fsS $API/api/v1/healthz/ready
```

**Database** — migrations applied and the full‑text search extension present:
```bash
docker compose exec api alembic current     # should be at head
# (exec runs as root by default; prefix `--user app` for anything that writes
#  into the storage volume)
docker compose exec postgres psql -U postgres -d fastapi_ecommerce \
  -c "SELECT extname FROM pg_extension WHERE extname='pg_trgm';"   # 1 row
```

**FX rates seeded** — `GET /api/v1/admin/currency-rates` should return active EUR/USD.

**Async health** — the observability dashboard (`GET /api/v1/utils/observability/dashboard`, superuser) surfaces ARQ + outbox state. Watch for:
- `arq_jobs.queued` high / `arq_jobs.failed > 0` → worker behind or failing (`docker compose logs arq-worker`).
- `outbox_jobs.stale_pending > 0` (events stuck > 15 min) or `outbox_jobs.failed > 0` → see the runbook below.
- no `*_product_sync` job in the last ~7 h → the supplier cron did not fire.

**Supplier sync** — trigger one catalogue sync and confirm products are created (`is_supplier_managed=true`), an enrichment job is queued, enriched products flip to `is_enriched=true` and appear on the public `GET /api/v1/products`.

**FX staleness** — there is no automatic FX cron yet; check that no active rate's `valid_from` is older than ~30 days, and refresh via `PUT /api/v1/admin/currency-rates/{code}` if needed.

## 10bis. External supervision (R8 / U3)

The stack reports on itself (Sentry, `/metrics`, the outbox health checker's
webhook), which says nothing when the whole server is down. Point an external
monitor (Uptime Kuma self-hosted, Better Stack, UptimeRobot…) at:

| Probe | URL | Expect |
|-------|-----|--------|
| API readiness | `https://api.<domain>/api/v1/healthz/ready` | `200` with `"status": "ready"` (`503` when the database or Redis is down) |
| Storefront (SSR) | `https://<domain>/` | `200`, body contains the shop name |
| Admin | `https://admin.<domain>/` | `200` |
| Metrics (optional) | `https://api.<domain>/metrics` with `Authorization: Bearer <METRICS_TOKEN>` | `200`; alert when `outbox_oldest_pending_seconds` grows past a few minutes or `arq_queue_depth` keeps climbing |

Check every minute from two regions, alert after two consecutive failures, and
send the alert to the same channel as `ALERT_WEBHOOK_URL`. The TLS certificate
expiry is worth a probe too (Caddy renews it; the probe tells you if it stopped).

## 11. Operations runbook

Operational actions, aligned with the app's real entry points. Examples assume a
superuser bearer token (`$AUTH = "Authorization: Bearer <token>"` from
`POST /api/v1/login/access-token`).

**Restart supplier sync (Ingram / Icecat)**
```bash
curl -s $API/api/v1/suppliers/ingram_micro/health -H "$AUTH"
curl -s -X POST $API/api/v1/suppliers/ingram_micro/sync/products \
  -H "$AUTH" -H "Content-Type: application/json" -d '{"categories":["Ordinateur/Serveur"]}'
curl -s -X POST $API/api/v1/icecat/enrich/batch \
  -H "$AUTH" -H "Content-Type: application/json" -d '{"limit":50}'
```

**Restart ARQ / outbox jobs**
```bash
docker compose restart arq-worker outbox-poller
# retry failed outbox events, then force one drain pass
docker compose exec api python app/scripts/outbox_poller.py --mode retry --max-attempts 5
docker compose exec api python app/scripts/outbox_poller.py --mode once --max-events 200
# outbox health check / recover missing jobs
docker compose exec api python -m app.outbox.health
```

**Replay a failed PayZen IPN** — diagnose, then replay with a valid signature:
```bash
docker compose exec postgres psql -U postgres -d fastapi_ecommerce -c \
  "SELECT id, provider_reference, provider_data->>'trans_status' AS status, updated_at \
   FROM payments ORDER BY updated_at DESC LIMIT 30;"
python app/scripts/replay_payzen_ipn.py --base-url $API \
  --order-id <ORDER_ID> --trans-status PAID --trans-uuid <TRANS_UUID> \
  --amount 1500 --currency 953 --card-brand VISA
# or from a captured kr-answer payload: --kr-answer-file ./tmp/kr-answer.json
# useful flags: --dry-run, --mode TEST|PRODUCTION, --hmac-key <key>
```

**Escalate** if, after a restart, an IPN signature keeps failing with correct keys,
the outbox stays degraded after `app.outbox.health`, or supplier jobs keep erroring.
Provide: ARQ `job_id`s, the `payment_id`/`provider_reference`, and `api` /
`arq-worker` / `outbox-poller` log excerpts + the observability dashboard output.

---

## 12. Backups & restore

**Nothing is backed up automatically until you wire this up.** Before accepting
the first real order: schedule the backup script, configure the offsite copy,
and **run the restore procedure once for real** — an untested backup is not a
backup.

### What is backed up

| Data | How |
|------|-----|
| PostgreSQL (orders, payments, catalogue) | `pg_dump -Fc`, every night |
| Uploaded files | a copy of the bucket (`FILE_STORAGE_BACKEND=s3`), or an archive of the `storage_data` volume (local storage) |
| Root `.env` | by hand: keep it in your password manager. Without it nothing restarts |

[`scripts/backup/backup.sh`](../scripts/backup/backup.sh) does the nightly
part. It checks each file before keeping it (a truncated dump never carries a
valid name), copies everything off the server, then deletes what is too old.
It asks the `api` container where the files are, so the same script serves a
bucket and a local volume.

Off the server, one folder per day:

```
natimai-ecommerce-backup/
├── 2026-12-03/db_20261203_020000.dump
├── 2026-12-04/db_20261204_020000.dump
├── files/…                     the files bucket, as it is now
└── files-removed/2026-12-04/…  files deleted or replaced in the bucket that day
```

With local storage, each day folder also holds `storage_<stamp>.tar.gz`.
Day folders older than 90 days are deleted (`OFFSITE_RETENTION_DAYS`, `0`
keeps everything); the server keeps 14 days in `backups/`
(`RETENTION_DAYS`).

### Setting it up

The examples use Cloudflare R2: the files bucket `natimai-ecommerce`, a
second bucket `natimai-ecommerce-backup` for the backups. Any rclone
destination works; another provider protects you from losing the Cloudflare
account too.

1. **Bucket and token.** In R2, create the bucket `natimai-ecommerce-backup`.
   Under *Manage API tokens*, create a token with *Object Read & Write*,
   restricted to the two buckets. Note its *Access Key ID* and
   *Secret Access Key*.
2. **rclone.** Install it on the server, then, **as the user who owns the
   project directory** (the one that will run the backup), create
   `~/.config/rclone/rclone.conf`:

   ```
   [r2]
   type = s3
   provider = Cloudflare
   access_key_id = …
   secret_access_key = …
   endpoint = <S3_ENDPOINT_URL from the root .env>
   region = auto
   no_check_bucket = true
   ```

   `no_check_bucket` stops rclone from trying to create a bucket it cannot
   find: a wrong name then fails instead of copying nothing. Check the
   access (a token restricted to some buckets cannot list the account, so
   `rclone lsd r2:` shows nothing; name the bucket):

   ```bash
   rclone ls r2:natimai-ecommerce --max-depth 1
   ```

3. **First run, by hand**, as that same user, never with `sudo`
   (`backups/` would become root's):

   ```bash
   OFFSITE_RCLONE_REMOTE=r2:natimai-ecommerce-backup STORAGE_RCLONE_SOURCE=r2:natimai-ecommerce ./scripts/backup/backup.sh
   ```

   It ends with « Sauvegarde terminée. ». Check what arrived:

   ```bash
   rclone ls r2:natimai-ecommerce-backup --max-depth 2
   ```

4. **Every night.** Still as that user, `crontab -e`, one line (here 02:00
   in the server's time zone, see `date`):

   ```
   0 2 * * * cd /path/to/natimai-ecommerce && OFFSITE_RCLONE_REMOTE=r2:natimai-ecommerce-backup STORAGE_RCLONE_SOURCE=r2:natimai-ecommerce ./scripts/backup/backup.sh >> backups/backup.log 2>&1
   ```

   `ALERT_WEBHOOK_URL` is read from the root `.env`, the application's
   (only that key is read, the file is never executed); set it on the line
   only to post somewhere else. Make sure the cron service runs and starts
   with the server.

**When it fails**, the script exits non-zero and posts to `ALERT_WEBHOOK_URL`.
That includes files in a bucket with no `STORAGE_RCLONE_SOURCE`: the
database is still saved and copied, the run is still a failure. Without
`OFFSITE_RCLONE_REMOTE` nothing leaves the server, so nothing is deleted
either (`RETENTION_LOCAL_ONLY=true` forces the local rotation).

**Sign of life.** A successful run writes `backups/last_success` and calls
`BACKUP_HEARTBEAT_URL` when set: a healthchecks-style monitor then notices
when the cron stops running, which the failure webhook cannot.

### Restoring — rehearse it before the first order

**1. Get the dump.** The last 14 days are in `backups/`; older ones, or all
of them if the server is gone, are off the server:

```bash
rclone copy r2:natimai-ecommerce-backup/2026-12-03 backups/
```

**2. Rehearse** (safe, the default of
[`scripts/backup/restore.sh`](../scripts/backup/restore.sh)): it restores the
dump into a throwaway PostgreSQL container, prints the row counts of
`orders`, `order_lines`, `payments`, `invoices`, `products` and `users`, and
removes the container. Compare the counts with production. It refuses a file
that is not a custom-format dump before doing anything.

```bash
./scripts/backup/restore.sh backups/db_20261203_020000.dump
```

**3. Restore for real** (destructive: asks for confirmation, stops the
services that write to the database, restores, restarts):

```bash
./scripts/backup/restore.sh --production backups/db_20261203_020000.dump
```

**4. Files**, if they were lost too.
- In a bucket: copy the backup back. A file deleted or replaced by mistake is
  in `files-removed/<day>/`, under the same path.

  ```bash
  rclone copy r2:natimai-ecommerce-backup/files r2:natimai-ecommerce
  ```

- On the local volume (`--index 1`: `api` runs two replicas; `--user app`:
  files restored as root could not be replaced by the application):

  ```bash
  docker compose exec --index 1 -T --user app api tar xzf - -C /tmp < backups/storage_20261203_020000.tar.gz
  ```

---

### 12.1 Unhealthy containers are restarted

Docker restarts a container whose process exits (`restart: unless-stopped`),
not one that is only « unhealthy ». Two layers close that gap:

- **The worker ends itself when stuck** (`app/core/worker_watchdog.py`): its
  event loop blocked for 5 minutes, or Redis unreachable for 3, and the
  process exits; Docker starts a fresh one and arq retries the interrupted
  jobs. `WORKER_WATCHDOG=0` switches it off (debugging only).
  The outbox health checker starts through the image entrypoint's `run`
  (`command: ["run", "python", "-m", "app.outbox.health_scheduler"]`): a
  command the entrypoint does not know makes it exit at once, and the
  container, crash-looping, is reported unhealthy and restarted by the cron
  below. It is reported unhealthy only when its scheduler
  loop stops turning (a heartbeat file under `/tmp` older than
  `HEALTH_CHECK_INTERVAL` + 5 minutes, `app/outbox/heartbeat.py`), never
  because the outbox itself is unwell: a restart would not fix Redis or the
  database, and those go to `ALERT_WEBHOOK_URL` on every status change.
- **A cron on the server** restarts any container of the project Docker
  reports unhealthy, every 5 minutes, and posts each restart to
  `ALERT_WEBHOOK_URL`. Past 3 restarts of the same container in an hour
  (`MAX_RESTARTS_PER_HOUR`) it stops restarting it and alerts « intervention
  nécessaire » — once per container and hour, not at every run (a post the
  webhook refuses is tried again at the next run): a restart loop would hide
  the failure.

It is installed like the nightly backup (§12, *Every night*): as the user who
owns the repository — the one in the `docker` group that runs the backup,
never root.

**Upgrading from the former install** (a file `/etc/cron.d/ecommerce-autoheal`):
remove it before adding the crontab line below, otherwise two autoheals run
with separate counts — up to twice `MAX_RESTARTS_PER_HOUR` restarts an hour
and repeated alerts:

```bash
sudo rm -f /etc/cron.d/ecommerce-autoheal /var/log/ecommerce-autoheal.log /var/tmp/ecommerce-autoheal-*.log
```

1. **Try it**, from the repository directory. Nothing is restarted or posted:

   ```bash
   DRY_RUN=true ./scripts/ops/restart-unhealthy.sh   # silent when all is healthy
   ```

2. **Every 5 minutes.** `crontab -e`, one line
   ([`scripts/ops/ecommerce-autoheal.cron`](../scripts/ops/ecommerce-autoheal.cron)):

   ```
   */5 * * * * cd /path/to/natimai-ecommerce && mkdir -p logs && ./scripts/ops/restart-unhealthy.sh >> logs/autoheal.log 2>&1
   ```

   The log stays in the repository (`logs/`, ignored by git), writable by
   that user: a redirection to a file cron cannot create fails before the
   script runs, without any alert.

Nothing to copy: `ALERT_WEBHOOK_URL` and `COMPOSE_PROJECT_NAME` are read
from the root `.env` (only those keys; the file is never executed), a value
set in the environment wins. Without `COMPOSE_PROJECT_NAME` the project is
the directory's name, as docker compose derives it. Restarts and alerts of
the last hour are counted in `logs/autoheal-restarts` and
`logs/autoheal-alerts` (`STATE_DIR` to put them elsewhere). No Docker socket
is given to any container.

The alert texts are in French whatever `operator_locale` says: the script
runs outside the application and cannot read that setting.

## 13. Legal identity — fill before opening (L1)

The company's identity is a **launch blocker**: incomplete legal notices expose
the publisher, and an invoice without a company name and registration number is
not a valid accounting document.

It is **not stored in the repository** — this codebase is a template, and a
company's details are deployment data. The values live in the `system_settings`
table under `legal_*` keys, editable from the back-office (**Réglages système**)
without a redeploy. Both surfaces read the same rows:

- the storefront legal pages (CGV, mentions légales, confidentialité), served
  publicly via `GET /system/settings` — publishing this information is a legal
  obligation, so no authentication is required;
- the invoice header, which freezes a copy at issuance. Editing a value later
  never rewrites an invoice already issued.

One source at runtime, so an invoice and the legal notices cannot quote
different addresses.

### Filling them in

The keys are created empty by `app.initial_data` (run by the `migrate`
service), so they appear in the back-office ready to fill. Either:

- **Back-office** → Réglages système → edit each `legal_*` row (its description
  says what belongs in it); or
- `PUT /api/v1/admin/system-settings/{key}` with `{"value": "…"}`.

`INVOICE_ISSUER_*` in the root `.env` are now only **bootstrap** values: when a
key is created for the first time and the matching variable is set, it becomes
the initial value. They never overwrite anything already saved — the seed runs
on every deploy, and clobbering the owner's text with a forgotten environment
variable is exactly the silent regression to avoid.

| Key | What it is | Bootstrapped from |
|-----|-----------|-------------------|
| `legal_trading_name` | Trading name | `INVOICE_ISSUER_NAME` |
| `legal_form` | Legal form (SARL, SAS…) | `INVOICE_ISSUER_LEGAL_FORM` |
| `legal_share_capital` | Share capital, XPF (amount only) | — |
| `legal_head_office_address` | Head-office address | `INVOICE_ISSUER_ADDRESS` |
| `legal_rc_number` | Papeete Registre du commerce number | — |
| `legal_tahiti_number` | TAHITI number (local SIRET equivalent) | `INVOICE_ISSUER_REGISTRATION_NUMBER` |
| `legal_tax_id` | Tax identifier | `INVOICE_ISSUER_TAX_ID` |
| `legal_contact_email` / `legal_contact_phone` | General contact | `INVOICE_ISSUER_EMAIL` / `_PHONE` |
| `legal_publication_director` | Publication director | — |
| `legal_host_name` / `_address` / `_contact` | Site host | — |
| `legal_support_email` | After-sales contact | — |
| `legal_cgv_version_date` | CGV effective date | — |
| `legal_privacy_updated_date` | Privacy policy update date | — |
| `legal_delivery_reservation_delay` | Window to raise a delivery reservation | — |
| `legal_invoice_retention` / `legal_technical_log_retention` | Retention periods | — |
| `legal_payment_terms` / `legal_late_penalty_terms` | Invoice footer | `INVOICE_PAYMENT_TERMS` / `_LATE_PENALTY_TERMS` |
| `legal_withdrawal_regime` | Withdrawal regime | — |
| `legal_mediation_scheme` | Consumer mediation scheme | — |

Three of these are **legal questions, not data entry** — they need counsel:

- `legal_withdrawal_regime` — the withdrawal regime applicable to distance
  selling in French Polynesia (the French Code de la consommation does not
  apply directly there): period, how it is exercised, exclusions, return
  shipping costs. If no mandatory regime applies, state the seller's commercial
  return policy instead.
- `legal_mediation_scheme` — the consumer mediation scheme applicable locally,
  if any.
- `legal_invoice_retention` / `legal_technical_log_retention` — retention
  periods to agree with the accountant.

### Check it

```bash
./scripts/release/check-legal-placeholders.sh                       # localhost
API_URL=https://api.example.pf ./scripts/release/check-legal-placeholders.sh
```

It queries the API, so it checks the **environment you point it at**, not what
is written in the repository. It separates the keys that block invoicing from
those that only affect the legal pages. Exit codes: `0` complete, `1`
incomplete, `2` API unreachable or keys never seeded.

Unfilled values render **in red, underlined** on the public pages, and the
invoice PDF shows an `[À COMPLÉTER]` marker — a gap is visible, not silent.

> The script only checks that the fields are **filled**. It says nothing about
> whether the wording is legally sound — the three documents still have to be
> reviewed by a lawyer before opening (L1 in the work plan).

---

## 14. Opening readiness report (PP-F)

The checks the work plan requires to be **done and recorded** before opening.
A reminder nobody knows today's value of is not a check, so they are measured:

```bash
docker compose exec -T api python -m app.scripts.release_readiness
```

Read-only, exits non‑zero when a threshold is crossed.

| Check | Threshold | Why it matters |
|-------|-----------|----------------|
| Icecat enrichment rate | ≥ 80 % of active products | The public search filters on `is_enriched`: an unenriched product is invisible whatever its stock. Below the threshold the storefront is nearly empty — widen Icecat (Full) or plan a specs‑less display. |
| Products without `category_id` | 0 | No category means no filters, no default tax rate — and, since the customs rate is inherited from the category, no resolvable customs rate either. |
| Enriched products hidden by the publication guard | 0 | A product whose customs rate resolves nowhere, or that has no weight, would sell below cost, so the storefront hides it instead of showing a wrong price. Fix by entering the per-category customs rate (**§15** — how to establish it) and filling the missing weights; `GET /admin/catalog/publication-report` breaks the backlog down by category. **Expect this to fail on a freshly synced catalogue** — the supplier feed never carries a customs rate. |
| Manual FX rate age | ≤ 30 days | Supplier costs are converted with these rates; one frozen for months skews every displayed price. |
| Import cost parameters (declaration fee, insurance) | informational | Both are paid whether or not they are billed: at zero they come straight out of the margin, silently. Zero is a legitimate choice (fees bundled by the forwarder, no policy taken) — but a deliberate one, set in **§16**. |
| Attachment storage volume | informational | Compare against the storage volume's capacity. |

Run it again after the first supplier sync, and whenever the catalogue is
reloaded.

---

## 15. Establishing the per‑category customs rates

Section 14 refuses to go green until every enriched product resolves a customs
rate, and the supplier feed never carries one. This section is the procedure to
produce those numbers. It is data entry, not code — but it is the entry that
decides whether every price on the storefront is right.

### What the number has to be

`Category.default_customs_rate_pct` is a **single effective ad‑valorem rate**
applied to the CAF value (cost + freight + insurance) in
`calculate_sale_price`. Real Polynesian import taxation is not a single rate: it
stacks customs duty, the local development tax (TDL) — whose base is **CAF plus
the duty**, so it cascades — and, depending on the tariff position, further
levies (PID, TS, TEAP, PEAGE, SETIL, CPS…). The rate you enter must be the
**aggregate of all of them expressed as one percentage of CAF**.

Do not try to reconstruct that stack by hand. The CCISM, which trains customs
declarants for a living, describes the number of taxes and their interaction as
complex enough to warrant a course. Derive the rate from the official simulator
instead, which applies the real cascade for you.

### Procedure, per category

1. **Find the tariff position.** Open the
   [simulateur de taxation](https://simulateur-douane-polynesie.com/) (Direction
   régionale des douanes de Polynésie française). You can either enter a customs
   code directly or pick from its 97 product chapters. Work from a real,
   representative product of the category — a specific laptop, not "laptops in
   general".
2. **Simulate a round CAF value.** Enter a value in XPF that is representative of
   what you actually import in that category (say 200 000 XPF for a laptop, not
   1 000). Set **origin** to match your corridor — the France → Papeete corridor
   is EU origin, and origin changes the rate — and set the **transport mode** to
   the one most of that category travels by.
3. **Read the total, then take out the VAT.** ⚠️ **This is the step that goes
   wrong.** The simulator returns *droits et taxes* — duties **and** taxes — and
   import VAT (16 % normal rate) is levied on imports, so expect it in there.
   The application already applies the consumption tax separately, from
   `TaxRate` resolved product → category → territory. Fold the simulator's VAT
   into `customs_rate_pct` and **every price carries VAT twice**. So: find the
   VAT line in the simulated breakdown and exclude it. If the output gives only
   a lump sum with no breakdown, do not guess — ask the douanes or a broker for
   the detail before entering anything.
4. **Derive the percentage.** `taux_eff = (duties excluding VAT ÷ simulated CAF)
   × 100`. Enter it in the admin, **Douane par catégorie**.
5. **Check it is genuinely ad valorem.** Re‑run the same simulation at a very
   different value (say ×5). If the ratio moves, the position carries a
   *specific* levy (per unit or per kilo) that a percentage cannot represent
   exactly. Derive the rate at the value closest to your real basket and write
   down that the category is approximate — and re‑derive it if your price points
   shift.

### Worked example — and why step 3 matters this much

The price is built as two **separate** multipliers:

```
price = CAF × (1 + customs) × (1 + margin) × (1 + tax)
                   ↑                              ↑
        "Douane par catégorie"          TaxRate (TVA 16 %)
```

The tax is already applied at the end. The customs field is not meant to carry it.

Take a CAF of 100 000 XPF on a position bearing 5 % of duties, sold to a price
group carrying a 30 % margin. The simulator reports what you actually pay at the
border:

| Line | Amount |
|------|--------|
| Duties (customs + TDL + other levies) | 5 000 |
| Import VAT, 16 % on 105 000 | 16 800 |
| **Simulator total** | **21 800** — i.e. 21.8 % of CAF |

Enter **21.8** and the application computes
`100 000 × 1.218 × 1.30 × 1.16 = 183 674`.
Enter **5** and it computes
`100 000 × 1.05 × 1.30 × 1.16 = 158 340`.

The gap is not an approximation, it is exactly ×1.16. The simulator total equals
`(1 + duties) × (1 + VAT)` by construction, so folding it into the customs field
applies VAT there **and** again at the end: `(1 + duties) × (1 + VAT)²`. Every
price in the catalogue would be 16 % too expensive. Hence: take the total, drop
the VAT line, enter `5`.

### When a category spans several tariff positions

Categories here come from supplier subcategories ("Ordinateur Portable"), which
are coarser than tariff positions — so one category can legitimately cover
several rates. **Simulate the two or three positions the category realistically
covers**, then:

- **Spread ≤ 2 points** → enter the **highest** of them.
- **Spread > 2 points** → **split the category** rather than average it. The
  supplier subcategory allowlist (`SUPPLIER_SYNC_SUBCATEGORY_ALLOWLIST`) and the
  per‑product override (`PUT /admin/products/{id}/customs-rate`, which wins over
  the category) are both available for that.

Take the highest rather than the average, because the two errors are not
symmetric: under‑pricing is invisible and costs margin on every unit sold, while
over‑pricing is visible and costs at most a sale you can still win back. This is
the same reasoning that makes an unresolved rate hide a product instead of
defaulting to zero.

> **Open question, to settle with the accountant before entering anything:**
> whether import VAT is genuinely recoverable for the company (F7 in the work
> plan).
>
> Step 3 assumes it is: you pay VAT at the border, reclaim it as a registered
> business, then charge VAT to the customer and remit it. On that reading import
> VAT is a **cash‑flow item, not a cost**, and has no business being in the cost
> base — which is exactly why it gets dropped from the simulator total.
>
> If the answer is the opposite, import VAT becomes a real cost that has to be
> carried *inside* the effective rate, and step 3 changes. **The number you type
> differs either way** — so get the answer before deriving forty categories at
> the simulator, not after.

### Record what you did

The rate alone is unauditable: six months on, nobody can tell which position it
came from or whether it still holds. Keep this table filled as you go, and
re‑check it at least once a year and whenever the tariff is revised.

| Category | Tariff position used | Origin | Effective rate | Derived on | Notes |
|----------|---------------------|--------|----------------|-----------|-------|
| _e.g. Ordinateur Portable_ | _8471.30_ | _UE_ | _x.xx %_ | _YYYY‑MM‑DD_ | _specific levy? split?_ |

If this table outgrows the document, the natural next step is a
`Category.customs_tariff_position` column so the justification lives next to the
rate instead of in a file beside it.

> The simulator's own output is explicitly **indicative and non‑contractual**.
> For the positions carrying most of your volume, have the numbers confirmed by
> a customs broker or by the douanes directly before opening — the whole
> catalogue's pricing rests on them.

### Sources

Checked on 2026‑08‑29 — verify before relying on them, tariffs get revised.

- [Simulateur de taxation — douanes de Polynésie française](https://simulateur-douane-polynesie.com/)
  (tariff code or 97 chapters, value in XPF, origin, transport mode; output explicitly indicative)
- [Le calcul des droits de douanes — CCISM](https://www.ccism.pf/la-ccism/exporter/effectuer-ses-formalites-l-import/le-calcul-des-droits-de-douanes)
  (customs value = commercial price + transport + insurance; the four inputs; complexity warning)
- [Tarif des douanes de Polynésie française](https://www.polynesie-francaise.pref.gouv.fr/contenu/telechargement/50120/319486/file/Annexe.pdf)
  (full tariff, common rate DC and reduced rate TR for EU origin)
- [La TVA — DICP Polynésie française](https://www.service-public.pf/dicp/professionnels/vos-impots/taxe-sur-la-valeur-ajoutee/)
  (16 % normal rate, applies to imports)

Two points that shaped the procedure above and are worth re‑checking directly:
the **TDL base is the CAF value plus the customs duty** (hence the cascade), and
the TDL is a **protective tax targeting a list of tariff positions** competing
with local production — so it may simply not apply to IT equipment. Confirm per
position rather than assuming either way.

---

## 16. Per‑declaration customs charges and freight insurance

Two costs of importing that the ad‑valorem rate of §15 does **not** cover. Both
are paid whether or not they are billed: left at zero they come out of the
margin without raising anything. Neither is code — they are numbers to obtain
and enter, and the mechanism that receives them exists.

### 16.1 Charges owed per declaration (F3)

Customs redevances, participations and the forwarder's file fee are owed **per
declaration**, not per article. Spreading them over the lines would make the
unit price wrong in both directions depending on cart size — small carts
over‑charged, large ones under‑charged — so they are billed once per shipment,
like a leg's fixed forfait.

They are carried by the **customs place**, not by the route:

```bash
# Find the customs place: the one this corridor's import leg lands on,
# flagged customs_clearance = true (Papeete, on the seeded corridor)
curl -H "Authorization: Bearer $ADMIN_TOKEN" "$API/place/?limit=200" \
  | jq '.data[] | select(.customs_clearance) | {id, name}'

# Set the aggregate per-declaration amount (reference currency, XPF)
curl -X PUT -H "Authorization: Bearer $ADMIN_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"customs_declaration_fee": "3500.00"}' \
     "$API/place/{place_id}"
```

Consequences of that placement, all deliberate:

- Several corridors (France, US, Asia) clearing at the same border are **one**
  declaration, because the fee is deduplicated by place. Two distinct customs
  places mean two territories, hence genuinely two declarations.
- The amount is billed even when no leg is charged to the customer — the import
  leg's freight is already inside the unit price (F6), the declaration is not.
- `NULL` or `0` bills nothing, and that is the shipped default: nothing changes
  until you enter a number.

**Where to find the numbers**: the forwarder's fee schedule (file fee, customs
brokerage) and the customs charges listed on a real declaration. Take them from
an actual invoice rather than from the simulator — the simulator prices the
goods, not the paperwork.

> **Do not fold these into the §15 category rate.** That rate is ad valorem: a
> fixed charge encoded as a percentage over‑bills a large shipment and
> under‑bills a small one, which is exactly the defect this separation removes.

**Known limitations**, both erring on the over‑charging side — visible and
refundable, unlike under‑charging:

- An order served entirely from **local stock** clears no customs yet pays the
  fee: which lines come from the supplier is only decided later, inside the
  checkout transaction, after the total is frozen.
- When several orders are **consolidated** into one declaration, each carries
  the whole fee.

Until the logistics phase makes the billing consolidation‑aware, set the amount
to the expected **per‑order share**, not the full declaration cost.

### 16.2 Freight insurance (F4)

`INSURANCE_RATE_PCT` is applied to **cost + variable import freight** — the CAF
basis an ad valorem policy actually covers — before customs duty. The default
`0.0` means no insurance in the price.

1. **Take out a real ad valorem policy.** Carrier and forwarder liability caps
   are per kilo and indemnify almost nothing on dense, expensive goods — a
   stolen GPU is the textbook case.
2. **Enter the rate the insurer bills**, in the API's `.env`
   (`INSURANCE_RATE_PCT=0.35` for 0.35 %), then restart the API. A policy paid
   for but not entered here is a premium that never comes back through sales.
3. Check it landed: the readiness report (§14) prints the current rate.

Storefront prices are recomputed from the CAF formula, so a rate change takes
effect on the next price computation — verify a product's price moved as
expected before considering the change applied.

### 16.3 Where the goods come from: main warehouse, customs regime, dropshipping

Three facts live on places (*Trajets & Lieux*), not in code:

1. **Main warehouse** — flag exactly one warehouse with the star action
   (« Définir comme entrepôt principal »). Supplier goods converge there and
   the last leg to the customer starts there. The French Polynesia seed flags
   the Papeete warehouse when none is set; a classic shop flags its own.
2. **Customs regime of a supplier place** — *Automatique* compares the
   supplier's country with the main warehouse's: same country = local (no
   customs, no import freight, no insurance in the price; no customs rate
   needed to publish; no per-declaration fee), other country = import (§15,
   §16.1, §16.2 apply). Two ways to bend the rule:
   - the `customs_free_countries` system setting (*Paramètres*): ISO codes,
     comma-separated, whose suppliers count as local (customs union, same
     customs territory) — e.g. `FR,DE` for a shop inside the EU;
   - *Local* / *Import* forced on one place, whatever its country.
   A supplier place **without a country** keeps the historical behaviour
   (customs applied): set the country, it drives the price.
3. **Dropshipping** — a supplier place flagged « livre directement le client »
   ships straight to the customer: the order gets a supplier → customer leg
   (the supplier's own customer route if you created one, else the delivery
   mode the customer chose) instead of supplier → main warehouse → customer.
   The customer currently pays the chosen delivery mode once per order, not
   once per parcel — see the work plan before enabling it on several
   suppliers.
