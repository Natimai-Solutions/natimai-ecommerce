#!/usr/bin/env python3
"""Tests of scripts/release/check-vite-urls.py (run by CI's « scripts » job).

    python3 scripts/tests/test_check_vite_urls.py
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "release" / "check-vite-urls.py"
_spec = importlib.util.spec_from_file_location("check_vite_urls", _SCRIPT)
assert _spec and _spec.loader
check_vite_urls = importlib.util.module_from_spec(_spec)
sys.modules["check_vite_urls"] = check_vite_urls
_spec.loader.exec_module(check_vite_urls)
check = check_vite_urls.check


class CheckTest(unittest.TestCase):
    def test_api_subdomain_of_the_site_is_accepted(self) -> None:
        self.assertEqual(check("https://api.shop.example.pf", "https://shop.example.pf"), ([], []))
        self.assertEqual(check("https://api.example.pf", "https://example.pf/"), ([], []))

    def test_the_v1_0_1_incident_is_refused(self) -> None:
        # The storefront origin given as the API's.
        errors, _ = check("https://shop.natimai.solutions", "")
        self.assertEqual(len(errors), 1)
        self.assertIn("api.<domaine>", errors[0])
        errors, _ = check("https://shop.natimai.solutions", "https://shop.natimai.solutions")
        self.assertEqual(len(errors), 1)

    def test_api_of_another_domain_than_the_site_is_refused(self) -> None:
        errors, _ = check("https://api.example.pf", "https://shop.example.pf")
        self.assertEqual(len(errors), 1)
        self.assertIn("https://api.shop.example.pf", errors[0])

    def test_a_www_site_is_refused_with_the_bare_domain(self) -> None:
        # Caddy redirects www to the bare domain: api.www.* does not exist, and
        # the error must not suggest it.
        for api in ("https://api.example.pf", "https://api.www.example.pf"):
            with self.subTest(api=api):
                errors, _ = check(api, "https://www.example.pf")
                site_errors = [e for e in errors if "VITE_PUBLIC_SITE_URL « https://www" in e]
                self.assertEqual(len(site_errors), 1, errors)
                self.assertIn("domaine nu", site_errors[0])
                self.assertIn("ex. https://example.pf", site_errors[0])
                self.assertFalse(any("attendu https://api.www." in e for e in errors), errors)
        errors, _ = check("https://api.www.example.pf", "")
        self.assertEqual(len(errors), 1, errors)

    def test_malformed_api_urls_are_refused(self) -> None:
        for url in (
            "",
            "http://api.example.pf",
            "https://api.example.pf/",
            "https://api.example.pf/api/v1",
            "https://api.example.pf:8443",
            "https://user@api.example.pf",
            "https://api.example.pf?x=1",
            "https://API.example.pf",
            " https://api.example.pf",
            "https://admin.example.pf",
            "https://example.pf",
            "https://api.",
            "https://api.localhost",
            "api.example.pf",
        ):
            with self.subTest(url=url):
                errors, _ = check(url, "")
                self.assertEqual(len(errors), 1, errors)

    def test_malformed_site_urls_are_refused(self) -> None:
        for url in ("http://example.pf", "https://example.pf/shop", "https://example.pf:444"):
            with self.subTest(url=url):
                errors, _ = check("https://api.example.pf", url)
                self.assertEqual(len(errors), 1, errors)

    def test_missing_site_url_is_a_warning_only(self) -> None:
        errors, warnings = check("https://api.example.pf", "")
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("canonique", warnings[0])

    def test_command_prints_annotations_and_exit_code(self) -> None:
        def run(api: str, site: str | None) -> subprocess.CompletedProcess[str]:
            env = {k: v for k, v in os.environ.items() if not k.startswith("VITE_")}
            env["VITE_API_URL"] = api
            if site is not None:
                env["VITE_PUBLIC_SITE_URL"] = site
            return subprocess.run(
                [sys.executable, str(_SCRIPT)], env=env, capture_output=True, text=True, check=False
            )

        ok = run("https://api.example.pf", "https://example.pf")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertNotIn("::", ok.stdout)
        warned = run("https://api.example.pf", None)
        self.assertEqual(warned.returncode, 0)
        self.assertIn("::warning::", warned.stdout)
        refused = run("https://shop.example.pf", None)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("::error::", refused.stdout)


if __name__ == "__main__":
    unittest.main()
