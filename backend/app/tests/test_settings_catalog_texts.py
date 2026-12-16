"""The settings, their categories and the modules are named in English by the
API; the back office translates them from its own catalogue
``admin-frontend/src/i18n/settingsCatalog/{en,fr}.json``, by key.

This test keeps both sides together: every declared setting, category and
module has its entry in both languages, the English entry is the backend's
text word for word, and the catalogue holds nothing the backend no longer
declares.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.core import runtime_settings
from app.core.territory import TERRITORY_PROFILES
from app.features.system.modules import MODULES
from app.features.system.settings_catalog import CATEGORIES

BACKEND = Path(__file__).resolve().parents[2]
CATALOGUE = BACKEND.parent / "admin-frontend" / "src" / "i18n" / "settingsCatalog"
#: Units that read the same in every language; the others are catalogue codes.
NEUTRAL_UNITS = {"%", "USD", "h", "s"}
#: Settings whose wording depends on the territory: one entry per profile.
TERRITORY_WORDINGS = {
    "legal_rc_number": "registry_label",
    "legal_tahiti_number": "registration_label",
}


def _catalogue(lang: str) -> dict[str, Any]:
    path = CATALOGUE / f"{lang}.json"
    if not path.exists():  # pragma: no cover - run outside the monorepo
        pytest.skip("the back office's settings catalogue is not available here")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _leaves(node: Any, prefix: str = "") -> set[str]:
    if isinstance(node, dict):
        return {
            leaf
            for key, value in node.items()
            for leaf in _leaves(value, f"{prefix}/{key}")
        }
    return {prefix}


def test_both_languages_hold_the_same_entries() -> None:
    assert _leaves(_catalogue("en")) == _leaves(_catalogue("fr"))


def _texts(node: Any, path: str = "") -> list[tuple[str, Any]]:
    if isinstance(node, dict):
        return [
            item
            for key, value in node.items()
            for item in _texts(value, f"{path}/{key}")
        ]
    return [(path, node)]


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_no_entry_is_empty(lang: str) -> None:
    for path, text in _texts(_catalogue(lang)):
        assert isinstance(text, str) and text.strip(), f"{lang}{path}"


def test_every_setting_is_in_the_catalogue_word_for_word() -> None:
    entries = _catalogue("en")["settings"]
    for spec in runtime_settings.specs():
        entry = entries.get(spec.text_key or spec.key)
        assert entry is not None, f"{spec.key}: no catalogue entry"
        assert entry["label"] == spec.label, spec.key
        assert entry.get("description", "") == spec.description, spec.key


def test_every_category_is_in_the_catalogue_word_for_word() -> None:
    entries = _catalogue("en")["categories"]
    assert set(entries) == set(CATEGORIES)
    for key, (label, hint) in CATEGORIES.items():
        assert entries[key] == {"label": label, "hint": hint}, key
    used = {spec.category for spec in runtime_settings.specs()}
    assert used <= set(CATEGORIES)


def test_every_module_is_in_the_catalogue_word_for_word() -> None:
    catalogue = _catalogue("en")
    assert set(catalogue["modules"]) == {spec.key for spec in MODULES}
    for spec in MODULES:
        assert catalogue["modules"][spec.key] == {
            "label": spec.label,
            "description": spec.description,
        }, spec.key
    assert {spec.group for spec in MODULES} == set(catalogue["module_groups"])


def test_every_unit_is_neutral_or_in_the_catalogue() -> None:
    units = {
        spec.extra["unit"] for spec in runtime_settings.specs() if "unit" in spec.extra
    }
    assert units - NEUTRAL_UNITS == set(_catalogue("en")["units"])


def test_territory_wordings_exist_for_every_profile() -> None:
    entries = _catalogue("en")["settings"]
    for key, attribute in TERRITORY_WORDINGS.items():
        for code, profile in TERRITORY_PROFILES.items():
            entry = entries.get(f"{key}.{code}")
            assert entry is not None, f"{key}.{code}"
            assert entry["label"] == getattr(profile, attribute)


def test_the_catalogue_holds_nothing_the_backend_no_longer_declares() -> None:
    declared = {spec.text_key or spec.key for spec in runtime_settings.specs()}
    declared |= {
        f"{key}.{code}" for key in TERRITORY_WORDINGS for code in TERRITORY_PROFILES
    }
    assert set(_catalogue("en")["settings"]) == declared
