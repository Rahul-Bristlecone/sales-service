from datetime import UTC, date, datetime, time, timedelta, timezone

# The store's local time, for the invoice list's date filter. Stores are in India: UTC+05:30, no daylight saving.
STORE_TIMEZONE = timezone(timedelta(hours=5, minutes=30))


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """Aware UTC. Naive values are already UTC: supplier tables hold them, and SQLite returns every timestamp that way."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def to_utc_iso(value: datetime) -> str:
    """ISO 8601 in UTC with a Z suffix."""
    return as_utc(value).isoformat().replace("+00:00", "Z")


def store_day_start(day: date) -> datetime:
    """The UTC instant the store's local day begins: 00:00 IST is 18:30 UTC the day before."""
    return datetime.combine(day, time.min, tzinfo=STORE_TIMEZONE).astimezone(UTC)
