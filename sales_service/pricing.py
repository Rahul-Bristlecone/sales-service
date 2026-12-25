"""
The money rules in DESIGN.md 3.1, as pure functions. Carts and invoices both price through price_cart, so the total
the cashier sees is the total the invoice prints.

Selling prices include GST, at whatever rate the product has (any rate from 0 to 100%). Every step is a Decimal
rounded half-up to the paisa:

    gross      = unit price x quantity
    line disc. = gross x value / 100 (Percent) or value (Amount), at most gross
    net        = gross - line discount
    bill disc. = sum(net) x value / 100 (Percent) or value (Amount), at most sum(net),
                 shared across the lines in proportion to their net; the last line with a net takes the remainder
    final      = net - its share of the bill discount                  (what the customer pays, GST included)
    taxable    = final / (1 + rate / 100);  tax = final - taxable;  cgst = tax / 2;  sgst = tax - cgst
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from sales_service.common.money import HUNDRED, ZERO, to_money

PERCENT = "Percent"
AMOUNT = "Amount"
DISCOUNT_TYPES = (PERCENT, AMOUNT)


@dataclass(frozen=True)
class Discount:
    type: str  # PERCENT or AMOUNT
    value: Decimal


@dataclass(frozen=True)
class LineInput:
    unit_price: Decimal
    quantity: int
    gst_rate: Decimal
    discount: Discount | None = None


@dataclass(frozen=True)
class PricedLine:
    quantity: int
    gst_rate: Decimal
    gross: Decimal
    line_discount: Decimal
    net: Decimal
    bill_discount: Decimal
    final: Decimal
    taxable: Decimal
    tax: Decimal
    cgst: Decimal
    sgst: Decimal

    @property
    def discount(self) -> Decimal:
        """Everything taken off the line: its own discount and its share of the bill discount."""
        return self.line_discount + self.bill_discount


@dataclass(frozen=True)
class PricedCart:
    lines: tuple[PricedLine, ...]
    item_count: int
    subtotal: Decimal
    line_discount_total: Decimal
    bill_discount_amount: Decimal
    discount_total: Decimal
    taxable_total: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    grand_total: Decimal


@dataclass(frozen=True)
class TaxRow:
    gst_rate: Decimal
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal


def discount_amount(base: Decimal, discount: Discount | None) -> Decimal:
    """What a discount takes off `base`: rounded, never negative, never more than `base`."""
    if discount is None or base <= 0:
        return ZERO
    if discount.type == PERCENT:
        amount = to_money(base * discount.value / HUNDRED)
    elif discount.type == AMOUNT:
        amount = to_money(discount.value)
    else:
        raise ValueError(f"Unknown discount type {discount.type!r}")
    return min(max(amount, ZERO), base)


def allocate(amount: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """
    Shares `amount` across lines in proportion to `weights` (their nets), each share rounded; the last line with a
    non-zero weight takes the remainder, so the shares add up to `amount` exactly. `amount` must not exceed the sum
    of the weights. No share is negative or larger than its own weight: in the rare case where rounding the other
    shares would push the remainder outside that, the difference is settled on the lines before it, latest first.
    """
    shares = [ZERO] * len(weights)
    base = sum(weights, ZERO)
    nonzero = [index for index, weight in enumerate(weights) if weight > 0]
    if amount <= 0 or base <= 0:
        return shares
    if amount > base:
        raise ValueError("Cannot allocate more than the lines add up to")

    *others, last = nonzero
    for index in others:
        shares[index] = min(to_money(amount * weights[index] / base), weights[index])
    shares[last] = amount - sum(shares, ZERO)

    if shares[last] > weights[last]:
        excess, shares[last] = shares[last] - weights[last], weights[last]
        for index in reversed(others):
            moved = min(weights[index] - shares[index], excess)
            shares[index] += moved
            excess -= moved
    elif shares[last] < 0:
        shortfall, shares[last] = -shares[last], ZERO
        for index in reversed(others):
            moved = min(shares[index], shortfall)
            shares[index] -= moved
            shortfall -= moved
    return shares


def split_tax(final: Decimal, gst_rate: Decimal) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """(taxable, tax, cgst, sgst) inside a GST-inclusive amount. cgst + sgst == tax and taxable + tax == final, exactly."""
    taxable = to_money(final * HUNDRED / (HUNDRED + gst_rate))
    tax = final - taxable
    cgst = to_money(tax / 2)
    return taxable, tax, cgst, tax - cgst


def price_cart(lines: Sequence[LineInput], bill_discount: Discount | None = None) -> PricedCart:
    grosses = [to_money(line.unit_price * line.quantity) for line in lines]
    line_discounts = [discount_amount(gross, line.discount) for gross, line in zip(grosses, lines)]
    nets = [gross - discount for gross, discount in zip(grosses, line_discounts)]

    bill_amount = discount_amount(sum(nets, ZERO), bill_discount)
    shares = allocate(bill_amount, nets)

    priced = []
    for line, gross, line_discount, net, share in zip(lines, grosses, line_discounts, nets, shares):
        final = net - share
        taxable, tax, cgst, sgst = split_tax(final, line.gst_rate)
        priced.append(
            PricedLine(
                quantity=line.quantity,
                gst_rate=line.gst_rate,
                gross=gross,
                line_discount=line_discount,
                net=net,
                bill_discount=share,
                final=final,
                taxable=taxable,
                tax=tax,
                cgst=cgst,
                sgst=sgst,
            )
        )

    line_discount_total = sum(line_discounts, ZERO)
    return PricedCart(
        lines=tuple(priced),
        item_count=sum(line.quantity for line in lines),
        subtotal=sum(grosses, ZERO),
        line_discount_total=line_discount_total,
        bill_discount_amount=bill_amount,
        discount_total=line_discount_total + bill_amount,
        taxable_total=sum((line.taxable for line in priced), ZERO),
        cgst_total=sum((line.cgst for line in priced), ZERO),
        sgst_total=sum((line.sgst for line in priced), ZERO),
        grand_total=sum((line.final for line in priced), ZERO),
    )


def tax_summary(lines: Iterable) -> list[TaxRow]:
    """The invoice's tax table: lines (anything with gst_rate, taxable_value, cgst, sgst) grouped by GST rate, lowest first."""
    rows: dict[Decimal, list[Decimal]] = {}
    for line in lines:
        rate = Decimal(line.gst_rate)
        totals = rows.setdefault(rate, [ZERO, ZERO, ZERO])
        totals[0] += line.taxable_value
        totals[1] += line.cgst
        totals[2] += line.sgst
    return [TaxRow(rate, *totals) for rate, totals in sorted(rows.items())]


def within_discount_limit(subtotal: Decimal, discount_total: Decimal, limit_percent: Decimal) -> bool:
    """
    The cashier rule in 3.2: discountTotal / subtotal x 100 must not exceed the limit. The allowance is rounded like
    any discount, so a 10% discount on a few paise is not refused for its own rounding.
    """
    return discount_total <= to_money(subtotal * limit_percent / HUNDRED)
