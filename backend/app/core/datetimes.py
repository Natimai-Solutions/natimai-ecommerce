"""Time convention of the backend: timezone-aware UTC, everywhere.

Since sqlmodel 0.0.45, the `datetime` columns are `timestamptz`: a written
value must carry a timezone, a read value comes back as aware UTC.
The naive datetimes that still come in (query parameters, JSON payloads
without a timezone, data older than the migration) are wall-clock UTC:
they are declared as such rather than rejected.
"""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """Now, in timezone-aware UTC."""
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """Brings `value` back to aware UTC; a naive value is read as UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
