from decimal import Decimal

import pytest

from sales_service.common.money import format_number, format_rupees, parse_decimal, to_money


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1.005", "1.01"), ("1.004", "1.00"), ("2.5", "2.50"), (3, "3.00"), ("-1.005", "-1.01"), ("0.125", "0.13")],
)
def test_to_money_rounds_half_up_to_the_paisa(value, expected):
    assert to_money(Decimal(value) if isinstance(value, str) else value) == Decimal(expected)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (10, Decimal(10)),
        (38.5, Decimal("38.5")),
        # Through str(), so the float's binary error doesn't come along.
        (0.1, Decimal("0.1")),
        ("12.50", Decimal("12.50")),
        (" 7 ", Decimal(7)),
        (Decimal("1.25"), Decimal("1.25")),
        (True, None),
        (None, None),
        ("abc", None),
        ("", None),
        ("NaN", None),
        ("Infinity", None),
        (float("inf"), None),
        ([1], None),
        ({"value": 1}, None),
    ],
)
def test_parse_decimal(value, expected):
    assert parse_decimal(value) == expected


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        (Decimal("0"), "0.00"),
        (Decimal("5.5"), "5.50"),
        (Decimal("999"), "999.00"),
        (Decimal("1234.5"), "1,234.50"),
        (Decimal("12345.67"), "12,345.67"),
        (Decimal("123456.78"), "1,23,456.78"),
        (Decimal("1234567"), "12,34,567.00"),
        (Decimal("123456789.01"), "12,34,56,789.01"),
        (Decimal("-1234.5"), "-1,234.50"),
    ],
)
def test_format_rupees_uses_indian_grouping(amount, text):
    assert format_rupees(amount) == text


@pytest.mark.parametrize(
    ("value", "text"), [(Decimal("10.00"), "10"), (Decimal("7.50"), "7.5"), (Decimal("0.00"), "0"), (Decimal("100"), "100")]
)
def test_format_number(value, text):
    assert format_number(value) == text
