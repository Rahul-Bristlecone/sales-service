import json
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from sales_service.common.clock import as_utc, store_day_start, to_utc_iso, utcnow

IST = timezone(timedelta(hours=5, minutes=30))


def test_utcnow_is_aware_utc():
    assert utcnow().utcoffset() == timedelta(0)


def test_as_utc_reads_naive_values_as_utc():
    result = as_utc(datetime(2026, 11, 5, 10, 0))

    assert result == datetime(2026, 11, 5, 10, 0, tzinfo=UTC)
    assert result.tzinfo is UTC


def test_as_utc_converts_other_offsets():
    result = as_utc(datetime(2026, 11, 5, 3, 0, tzinfo=IST))

    assert (result.tzinfo, result.replace(tzinfo=None)) == (UTC, datetime(2026, 11, 4, 21, 30))


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (datetime(2026, 11, 5, 10, 0, tzinfo=UTC), "2026-11-05T10:00:00Z"),
        (datetime(2026, 11, 5, 15, 30, tzinfo=IST), "2026-11-05T10:00:00Z"),
        (datetime(2026, 11, 5, 10, 0, 0, 250000), "2026-11-05T10:00:00.250000Z"),
    ],
)
def test_to_utc_iso(value, text):
    assert to_utc_iso(value) == text


def test_a_store_day_starts_at_midnight_in_india():
    # 00:00 IST on 11 November is 18:30 UTC on the 10th.
    assert store_day_start(date(2026, 11, 11)) == datetime(2026, 11, 10, 18, 30, tzinfo=UTC)


def test_json_writes_datetimes_as_iso_8601_utc(bare_app):
    payload = bare_app.json.dumps({"createdAtUtc": datetime(2026, 11, 5, 15, 30, tzinfo=IST)})

    assert json.loads(payload) == {"createdAtUtc": "2026-11-05T10:00:00Z"}


def test_json_writes_decimals_as_exact_numbers(bare_app):
    # NUMERIC(12, 2) holds at most 12 significant digits, which a float writes back exactly.
    payload = bare_app.json.dumps({"price": Decimal("38.50"), "largest": Decimal("9999999999.99")})

    assert json.loads(payload, parse_float=Decimal) == {"price": Decimal("38.5"), "largest": Decimal("9999999999.99")}


def test_json_still_refuses_unknown_types(bare_app):
    with pytest.raises(TypeError):
        bare_app.json.dumps({"value": object()})
