"""The shop's public identity for local search (address, hours, area served).

What a search engine needs to tie the storefront to a place: the shop's
address and coordinates, its opening hours, the areas it delivers to and its
Google Business Profile. Everything is typed in the back-office (category
``local`` of the settings catalogue) and nothing is assumed: an empty setting
leaves the matching output out (no placeholder in the structured data, the
footer or the page titles).

The phone number is not duplicated: it is the legal identity's
``legal_contact_phone``, the one already printed on the invoices and the
legal notice. The social links stay in ``shop_social_links``.

Opening hours are typed one line per group of days, e.g.::

    Mon-Fri 07:30-11:30 13:00-17:00
    Sat 08:00-12:00

Days in English or French (``Mo``/``Mon``/``Monday``, ``lun``/``lundi``…),
a range with ``-``, ``au``, ``à`` or ``to`` (``Mon-Fri``, ``lun au ven``) or
a list with ``,`` (``Mon,Wed``), optionally followed by ``:``; times as
``08:00``, ``8:00``, ``8h`` or ``8h30``, spaces around the dash allowed
(``Lundi - Vendredi : 8h - 17h``). A closing time of ``24:00`` is published
as ``23:59``, the form Google documents for "open until midnight".
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

#: schema.org day names, Monday first.
DAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

_DAY_ALIASES: dict[str, int] = {}
for _index, _names in enumerate(
    (
        ("mo", "mon", "monday", "lu", "lun", "lundi"),
        ("tu", "tue", "tues", "tuesday", "mar", "mardi"),
        ("we", "wed", "wednesday", "me", "mer", "mercredi"),
        ("th", "thu", "thur", "thurs", "thursday", "je", "jeu", "jeudi"),
        ("fr", "fri", "friday", "ve", "ven", "vendredi"),
        ("sa", "sat", "saturday", "sam", "samedi"),
        ("su", "sun", "sunday", "di", "dim", "dimanche"),
    )
):
    for _name in _names:
        _DAY_ALIASES[_name] = _index

_TIME = re.compile(r"^(\d{1,2})(?:[:h](\d{2})?)?$")
_RANGE_DASHES = re.compile(r"\s*[-–—]\s*")
#: Words of a range of days or hours (« lun au ven », "Mon to Fri").
_RANGE_WORDS = re.compile(r"\s+(?:au|à|a|to|till|until)\s+", re.IGNORECASE)

#: Values of ``shop_store_type`` (schema.org ``LocalBusiness`` subtypes).
STORE_TYPES: tuple[str, ...] = ("Store", "ComputerStore", "ElectronicsStore")

#: Settings of the ``local`` category, read together.
LOCAL_SETTING_KEYS: tuple[str, ...] = (
    "shop_store_type",
    "shop_street_address",
    "shop_postal_code",
    "shop_locality",
    "shop_region",
    "shop_latitude",
    "shop_longitude",
    "shop_opening_hours",
    "shop_areas_served",
    "shop_in_store_pickup",
    "shop_google_business_url",
)


class OpeningHoursPublic(BaseModel):
    """One ``OpeningHoursSpecification``: days sharing one time range."""

    #: schema.org day names (``Monday``…).
    days: list[str]
    #: ``HH:MM``, in the shop's time zone.
    opens: str
    closes: str


class ShopIdentityPublic(BaseModel):
    """The shop as a place (``GET /system/config``). Unset parts are null or
    empty: the storefront leaves them out."""

    #: schema.org type of the homepage's JSON-LD when an address is known.
    store_type: str = "Store"
    street_address: str | None = None
    postal_code: str | None = None
    #: City or town (``addressLocality``).
    locality: str | None = None
    #: Island or region (``addressRegion``); also the place named in the
    #: storefront's local wording.
    region: str | None = None
    #: Both or neither.
    latitude: float | None = None
    longitude: float | None = None
    #: The legal identity's contact phone.
    telephone: str | None = None
    opening_hours: list[OpeningHoursPublic] = []
    #: Islands, towns or regions delivered to.
    areas_served: list[str] = []
    #: Customers may collect their order at the shop.
    in_store_pickup: bool = False
    google_business_url: str | None = None


def _day(token: str) -> int:
    index = _DAY_ALIASES.get(token.strip().strip(".").lower())
    if index is None:
        raise ValueError(f"jour inconnu : « {token.strip()} »")
    return index


def _days(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        if not part.strip():
            continue
        bounds = _RANGE_DASHES.split(part.strip())
        if len(bounds) == 1:
            days = [_day(bounds[0])]
        elif len(bounds) == 2:
            start, end = _day(bounds[0]), _day(bounds[1])
            # A range may wrap around the week (Sat-Mon).
            days = [(start + i) % 7 for i in range((end - start) % 7 + 1)]
        else:
            raise ValueError(f"plage de jours illisible : « {part.strip()} »")
        out.extend(day for day in days if day not in out)
    if not out:
        raise ValueError("aucun jour indiqué")
    return sorted(out)


def _time(token: str) -> str:
    match = _TIME.match(token.strip().lower())
    if not match:
        raise ValueError(f"heure illisible : « {token.strip()} »")
    hours, minutes = int(match.group(1)), int(match.group(2) or 0)
    if hours > 24 or minutes > 59 or (hours == 24 and minutes):
        raise ValueError(f"heure invalide : « {token.strip()} »")
    return f"{hours:02d}:{minutes:02d}"


def parse_opening_hours(text: str) -> list[OpeningHoursPublic]:
    """The hours typed in the back-office, one specification per time range.

    Raises ``ValueError`` (French message, for the log) on a line it cannot
    read.
    """
    out: list[OpeningHoursPublic] = []
    for raw_line in str(text or "").splitlines():
        line = _RANGE_WORDS.sub("-", raw_line.strip())
        if not line:
            continue
        # Days first, then the time ranges: split at the first digit.
        first_digit = re.search(r"\d", line)
        if first_digit is None:
            raise ValueError(f"horaires absents : « {line} »")
        days_text = line[: first_digit.start()].strip().rstrip(":").strip()
        days = [DAYS[i] for i in _days(days_text)]
        ranges = (
            line[first_digit.start() :]
            .replace(";", " ")
            .replace(",", " ")
            .replace("/", " ")
        )
        # « 8h - 12h »: one token per range.
        ranges = _RANGE_DASHES.sub("-", ranges)
        for chunk in ranges.split():
            bounds = _RANGE_DASHES.split(chunk)
            if len(bounds) != 2:
                raise ValueError(f"plage horaire illisible : « {chunk} »")
            opens, closes = _time(bounds[0]), _time(bounds[1])
            if closes <= opens:
                raise ValueError(f"fermeture avant ouverture : « {chunk} »")
            if closes == "24:00":
                closes = "23:59"
            out.append(OpeningHoursPublic(days=days, opens=opens, closes=closes))
    return out


def check_opening_hours(value: Any) -> None:
    """Validator of ``shop_opening_hours`` (refuses an unreadable line)."""
    parse_opening_hours(str(value or ""))


def _text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _coordinate(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    return float(value)


def build_shop_identity(values: dict[str, Any]) -> ShopIdentityPublic:
    """The public identity from the settings' values (``LOCAL_SETTING_KEYS``
    plus ``legal_contact_phone``). An hours text that no longer parses (hand
    edit) gives no hours rather than an error."""
    latitude = _coordinate(values.get("shop_latitude"))
    longitude = _coordinate(values.get("shop_longitude"))
    both = latitude is not None and longitude is not None
    try:
        hours = parse_opening_hours(str(values.get("shop_opening_hours") or ""))
    except ValueError:
        hours = []
    store_type = str(values.get("shop_store_type") or "Store")
    gbp = _text(values.get("shop_google_business_url"))
    return ShopIdentityPublic(
        store_type=store_type if store_type in STORE_TYPES else "Store",
        street_address=_text(values.get("shop_street_address")),
        postal_code=_text(values.get("shop_postal_code")),
        locality=_text(values.get("shop_locality")),
        region=_text(values.get("shop_region")),
        latitude=latitude if both else None,
        longitude=longitude if both else None,
        telephone=_text(values.get("legal_contact_phone")),
        opening_hours=hours,
        areas_served=[
            str(area).strip()
            for area in (values.get("shop_areas_served") or [])
            if str(area).strip()
        ],
        in_store_pickup=bool(values.get("shop_in_store_pickup")),
        google_business_url=gbp if gbp and gbp.startswith("https://") else None,
    )


async def load_shop_identity(session: AsyncSession) -> ShopIdentityPublic:
    from app.core import runtime_settings

    values = await runtime_settings.get_many(
        [*LOCAL_SETTING_KEYS, "legal_contact_phone"], session
    )
    return build_shop_identity(values)
