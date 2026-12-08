"""The shop's public identity for local search (settings category ``local``)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import pytest

from app.core import runtime_settings as rs
from app.features.system.shop_identity import (
    build_shop_identity,
    parse_opening_hours,
)


def test_opening_hours_accept_french_and_english_days() -> None:
    hours = parse_opening_hours(
        "lun-ven 07:30-11:30 13:00-17:00\nSat 8h-12h\n\nMon,We 18-20"
    )
    assert [(h.days, h.opens, h.closes) for h in hours] == [
        (["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "07:30", "11:30"),
        (["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "13:00", "17:00"),
        (["Saturday"], "08:00", "12:00"),
        (["Monday", "Wednesday"], "18:00", "20:00"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Lundi - Vendredi : 8h-17h",
        "lun-ven 08:00 - 17:00",
        "lun au ven 8h-17h",
        "Lundi au vendredi : 8h à 17h",
        "Mon to Fri 8:00-17:00",
    ],
)
def test_common_ways_of_typing_hours_are_read(text: str) -> None:
    (hours,) = parse_opening_hours(text)
    assert (hours.days[0], hours.days[-1], hours.opens, hours.closes) == (
        "Monday",
        "Friday",
        "08:00",
        "17:00",
    )


def test_ranges_may_be_separated_by_a_slash() -> None:
    hours = parse_opening_hours("sam 8h30-12h / 13h-16h")
    assert [(h.opens, h.closes) for h in hours] == [
        ("08:30", "12:00"),
        ("13:00", "16:00"),
    ]


def test_midnight_closing_is_published_as_23_59() -> None:
    (hours,) = parse_opening_hours("ven 18:00-24:00")
    assert hours.closes == "23:59"


def test_a_day_range_may_wrap_around_the_week() -> None:
    (hours,) = parse_opening_hours("sam-lun 09:00-12:00")
    assert hours.days == ["Monday", "Saturday", "Sunday"]


@pytest.mark.parametrize(
    "text",
    [
        "lundi",  # no time
        "funday 08:00-12:00",
        "lun 12:00-08:00",  # closes before it opens
        "lun 25:00-26:00",
        "lun 08:00",
    ],
)
def test_unreadable_hours_are_refused_by_the_setting(text: str) -> None:
    with pytest.raises(ValueError):
        rs.parse(rs.require_spec("shop_opening_hours"), text)


def test_local_settings_are_public_and_empty_by_default() -> None:
    for key in (
        "shop_street_address",
        "shop_postal_code",
        "shop_locality",
        "shop_region",
        "shop_latitude",
        "shop_longitude",
        "shop_opening_hours",
        "shop_areas_served",
        "shop_google_business_url",
    ):
        spec = rs.require_spec(key)
        assert spec.public and spec.category == "local", key
        value, _ = rs.fallback(spec)
        assert not rs.serialize(spec, value), key


def test_empty_settings_give_an_empty_identity() -> None:
    identity = build_shop_identity({})
    assert identity.model_dump() == {
        "store_type": "Store",
        "street_address": None,
        "postal_code": None,
        "locality": None,
        "region": None,
        "latitude": None,
        "longitude": None,
        "telephone": None,
        "opening_hours": [],
        "areas_served": [],
        "in_store_pickup": False,
        "google_business_url": None,
    }


def test_coordinates_are_published_in_pairs_only() -> None:
    assert build_shop_identity({"shop_latitude": Decimal("12.5")}).latitude is None
    both = build_shop_identity(
        {"shop_latitude": Decimal("12.5"), "shop_longitude": Decimal("-45.25")}
    )
    assert (both.latitude, both.longitude) == (12.5, -45.25)


def test_hand_edited_hours_that_no_longer_parse_give_no_hours() -> None:
    assert (
        build_shop_identity({"shop_opening_hours": "n'importe quoi"}).opening_hours
        == []
    )


@pytest.fixture
def stored_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    table: dict[str, str] = {}

    async def _load(_session: object) -> dict[str, str]:
        return dict(table)

    async def _version() -> None:
        return None

    monkeypatch.setattr(rs, "_load_rows", _load)
    monkeypatch.setattr(rs, "_remote_version", _version)
    rs.invalidate_cache()
    yield table
    rs.invalidate_cache()


def _config() -> dict[str, object]:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        response = client.get("/api/v1/system/config")
    assert response.status_code == 200
    identity = response.json()["shop_identity"]
    assert isinstance(identity, dict)
    return identity


@pytest.mark.usefixtures("stored_settings")
def test_public_config_omits_what_is_not_set() -> None:
    identity = _config()
    assert identity["opening_hours"] == [] and identity["areas_served"] == []
    assert all(
        identity[key] is None
        for key in (
            "street_address",
            "locality",
            "region",
            "latitude",
            "telephone",
            "google_business_url",
        )
    )


def test_public_config_exposes_the_shop_identity(
    stored_settings: dict[str, str],
) -> None:
    stored_settings.update(
        {
            "shop_store_type": "ComputerStore",
            "shop_street_address": "12 rue des Lilas",
            "shop_postal_code": "98714",
            "shop_locality": "Ville-Exemple",
            "shop_region": "Île-Exemple",
            "shop_latitude": "12.34",
            "shop_longitude": "-45.67",
            "shop_opening_hours": "lun-ven 08:00-17:00",
            "shop_areas_served": "Île-Exemple\nÎle-Voisine",
            "shop_in_store_pickup": "true",
            "shop_google_business_url": "https://maps.example.com/shop",
            "legal_contact_phone": "+000 40 00 00 00",
        }
    )
    identity = _config()
    assert identity == {
        "store_type": "ComputerStore",
        "street_address": "12 rue des Lilas",
        "postal_code": "98714",
        "locality": "Ville-Exemple",
        "region": "Île-Exemple",
        "latitude": 12.34,
        "longitude": -45.67,
        "telephone": "+000 40 00 00 00",
        "opening_hours": [
            {
                "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
                "opens": "08:00",
                "closes": "17:00",
            }
        ],
        "areas_served": ["Île-Exemple", "Île-Voisine"],
        "in_store_pickup": True,
        "google_business_url": "https://maps.example.com/shop",
    }
