"""Rupee amounts: Decimal, two places, rounded half-up (DESIGN.md 3.1)."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
HUNDRED = Decimal(100)
# NUMERIC(12, 2) holds up to 9,999,999,999.99. Inputs stop well below that, so totals of them still fit.
MAX_AMOUNT = Decimal("99999999.99")


def to_money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def parse_decimal(value) -> Decimal | None:
    """A JSON number (or numeric string) as a Decimal; None for anything else, including true/false, NaN and infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        # Through str(): Decimal(0.1) would keep the float's binary error, Decimal("0.1") doesn't.
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def format_rupees(amount) -> str:
    """Two places with Indian digit grouping: 1234567.5 -> "12,34,567.50"."""
    text = f"{to_money(amount):.2f}"
    sign = "-" if text.startswith("-") else ""
    whole, fraction = text.lstrip("-").split(".")
    if len(whole) > 3:
        head, groups = whole[:-3], [whole[-3:]]
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups)
    return f"{sign}{whole}.{fraction}"


def format_number(value) -> str:
    """A percentage as people write it: 10.00 -> "10", 7.50 -> "7.5"."""
    return format(Decimal(value).normalize(), "f")
