#!/usr/bin/env python3
"""Checks the public URLs baked into the frontend images before they are built.

The frontends embed ``VITE_API_URL`` (and the storefront ``VITE_PUBLIC_SITE_URL``)
at build time. Caddy (infra/caddy/Caddyfile) serves the storefront on
``{$DOMAIN}``, the API on ``api.{$DOMAIN}`` and the admin on ``admin.{$DOMAIN}``:
an image built with any other API origin calls a host that has no API, and the
shop is down once it is deployed (v1.0.1, December 2026: the storefront origin
was given as the API's). release.yml and deploy.yml run this before building.

    VITE_API_URL=https://api.example.pf VITE_PUBLIC_SITE_URL=https://example.pf \\
      python3 scripts/release/check-vite-urls.py

Reads both variables from the environment; prints GitHub Actions annotations
(``::error::``, ``::warning::``, in French like the rest of the workflows) and
exits 1 on an error. Standard library only.
"""

from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit

EXAMPLE = "ex. VITE_API_URL=https://api.exemple.pf et VITE_PUBLIC_SITE_URL=https://exemple.pf"


def _origin_host(url: str) -> str | None:
    """The host of ``https://<host>`` (an optional trailing ``/`` allowed), else None.

    No port, user, path, query or fragment: the value is an origin, the
    clients append ``/api/v1`` themselves.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or not host
        or port is not None
        or "@" in parts.netloc
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or url != url.strip()
    ):
        return None
    # The value is compared as written: the host must be lower case already.
    if parts.netloc != host:
        return None
    return host


def check(api_url: str, site_url: str) -> tuple[list[str], list[str]]:
    """``(errors, warnings)`` for these two values."""
    errors: list[str] = []
    warnings: list[str] = []

    api_host = _origin_host(api_url)
    if not api_url:
        errors.append(f"Variable VITE_API_URL de l'environnement GitHub absente ({EXAMPLE}).")
    elif api_host is None or api_url.endswith("/"):
        errors.append(
            f"VITE_API_URL « {api_url} » : origine https attendue, sans chemin, port "
            f"ni « / » final ({EXAMPLE})."
        )
    elif (
        not api_host.startswith("api.")
        or "." not in api_host[len("api.") :]
        or api_host.startswith("api.www.")
    ):
        errors.append(
            f"VITE_API_URL « {api_url} » : Caddy ne sert l'API que sur https://api.<domaine> "
            f"(la vitrine est sur https://<domaine>, l'admin sur https://admin.<domaine> ; {EXAMPLE})."
        )

    if not site_url:
        warnings.append(
            "Variable VITE_PUBLIC_SITE_URL absente : la vitrine n'aura pas de lien canonique et "
            "le sitemap prendra l'hôte de la requête. La renseigner (ex. https://exemple.pf)."
        )
        return errors, warnings

    site_host = _origin_host(site_url)
    if site_host is None:
        errors.append(
            f"VITE_PUBLIC_SITE_URL « {site_url} » : origine https attendue, sans chemin ni port "
            f"({EXAMPLE})."
        )
    elif site_host.startswith("www."):
        # Caddy redirects www.{$DOMAIN} to the bare domain and serves the API
        # on api.{$DOMAIN} only: api.www.<domain> does not exist, and canonical
        # links or a sitemap on www would point at a redirect.
        errors.append(
            f"VITE_PUBLIC_SITE_URL « {site_url} » doit être le domaine nu (Caddy redirige "
            f"www.<domaine> vers <domaine>), ex. https://{site_host[len('www.'):]}."
        )
    elif not errors and api_host != f"api.{site_host}":
        errors.append(
            f"VITE_API_URL « {api_url} » ne correspond pas à VITE_PUBLIC_SITE_URL « {site_url} » : "
            f"attendu https://api.{site_host} (Caddy sert l'API sur api.<domaine de la vitrine>)."
        )
    return errors, warnings


def main() -> int:
    errors, warnings = check(
        os.environ.get("VITE_API_URL", ""), os.environ.get("VITE_PUBLIC_SITE_URL", "")
    )
    for message in warnings:
        print(f"::warning::{message}")
    for message in errors:
        print(f"::error::{message}")
    if not errors:
        print("VITE_API_URL et VITE_PUBLIC_SITE_URL cohérentes avec le routage de Caddy.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
