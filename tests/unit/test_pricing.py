"""The money rules in DESIGN.md 3.1."""

import random
from decimal import Decimal as D

import pytest

from sales_service.pricing import (
    AMOUNT,
    PERCENT,
    Discount,
    LineInput,
    allocate,
    discount_amount,
    price_cart,
    split_tax,
    tax_summary,
    within_discount_limit,
)


def line(price, quantity=1, rate=18, discount=None):
    return LineInput(D(str(price)), quantity, D(rate), discount)


def percent(value):
    return Discount(PERCENT, D(str(value)))


def amount(value):
    return Discount(AMOUNT, D(str(value)))


# Discounts


@pytest.mark.parametrize(
    ("base", "discount", "expected"),
    [
        ("299.97", percent(10), "30.00"),  # 29.997 rounds up
        ("0.25", percent(10), "0.03"),  # 0.025: half-up, not half-even (0.02)
        ("0.15", percent(10), "0.02"),  # 0.015
        ("100.00", percent("12.5"), "12.50"),
        ("100.00", percent(100), "100.00"),
        ("100.00", percent(0), "0.00"),
        ("100.00", amount(15), "15.00"),
        ("100.00", amount("15.555"), "15.56"),
        ("50.00", amount(80), "50.00"),  # never more than the base
        ("50.00", percent(150), "50.00"),
        ("50.00", None, "0.00"),
        ("0.00", amount(10), "0.00"),
    ],
)
def test_discount_amount(base, discount, expected):
    assert discount_amount(D(base), discount) == D(expected)


def test_discount_amount_rejects_unknown_types():
    with pytest.raises(ValueError):
        discount_amount(D(10), Discount("Bogus", D(1)))


def test_line_discount_percent():
    cart = price_cart([line("99.99", 3, discount=percent(10))])

    (priced,) = cart.lines
    assert (priced.gross, priced.line_discount, priced.net) == (D("299.97"), D("30.00"), D("269.97"))
    assert (cart.subtotal, cart.line_discount_total, cart.discount_total, cart.grand_total) == (
        D("299.97"),
        D("30.00"),
        D("30.00"),
        D("269.97"),
    )


def test_line_discount_amount_is_capped_at_the_gross():
    cart = price_cart([line(25, 2, discount=amount(80)), line(10)])

    assert [(l.gross, l.line_discount, l.net) for l in cart.lines] == [(D(50), D(50), D(0)), (D(10), D(0), D(10))]
    assert (cart.subtotal, cart.discount_total, cart.grand_total) == (D(60), D(50), D(10))


def test_bill_discount_percent_is_shared_in_proportion_to_net():
    cart = price_cart([line(100, rate=18), line(50, rate=5)], percent(10))

    assert cart.bill_discount_amount == D("15.00")
    assert [(l.bill_discount, l.final) for l in cart.lines] == [(D("10.00"), D("90.00")), (D("5.00"), D("45.00"))]
    assert cart.grand_total == D("135.00")


def test_bill_discount_amount_is_capped_at_the_bill():
    cart = price_cart([line(100), line(50, rate=5)], amount(1000))

    assert cart.bill_discount_amount == D("150.00")
    assert [l.final for l in cart.lines] == [D(0), D(0)]
    assert (cart.grand_total, cart.taxable_total, cart.cgst_total, cart.sgst_total) == (D(0), D(0), D(0), D(0))


def test_the_last_line_takes_the_rounding_remainder():
    cart = price_cart([line(10), line(10), line(10)], amount(10))

    assert [l.bill_discount for l in cart.lines] == [D("3.33"), D("3.33"), D("3.34")]
    assert sum(l.bill_discount for l in cart.lines) == D(10)


def test_the_bill_discount_comes_after_line_discounts():
    # net: 38 and 116; bill base 154; 10% is 15.40, shared 3.80 / 11.60.
    cart = price_cart([line(10, 4, rate=18, discount=amount(2)), line(58, 2, rate=12)], percent(10))

    assert [(l.net, l.bill_discount, l.final) for l in cart.lines] == [
        (D("38.00"), D("3.80"), D("34.20")),
        (D("116.00"), D("11.60"), D("104.40")),
    ]
    assert (cart.line_discount_total, cart.bill_discount_amount, cart.discount_total) == (D(2), D("15.40"), D("17.40"))
    assert cart.grand_total == cart.subtotal - cart.discount_total == D("138.60")
    # Everything taken off a line: its own discount and its share (the invoice's discountAmount).
    assert [l.discount for l in cart.lines] == [D("5.80"), D("11.60")]


def test_a_line_with_no_net_gets_no_share_and_the_last_line_with_one_takes_the_remainder():
    cart = price_cart([line(10), line(20), line(5, discount=percent(100))], amount(10))

    assert [l.bill_discount for l in cart.lines] == [D("3.33"), D("6.67"), D(0)]


# Allocation


def test_allocate_with_nothing_to_share():
    assert allocate(D(0), [D(10), D(20)]) == [D(0), D(0)]
    assert allocate(D(5), [D(0), D(0)]) == [D(0), D(0)]
    assert allocate(D(5), []) == []


def test_allocate_refuses_more_than_the_lines_add_up_to():
    with pytest.raises(ValueError):
        allocate(D(31), [D(10), D(20)])


def test_allocate_keeps_the_remainder_from_going_negative():
    # Each of the first three rounds 0.00625 up to 0.01, which is more than the 0.02 to share.
    shares = allocate(D("0.02"), [D("0.05"), D("0.05"), D("0.05"), D("0.01")])

    assert shares == [D("0.01"), D("0.01"), D(0), D(0)]


def test_allocate_keeps_the_remainder_within_the_last_line():
    # Each of the first three rounds 0.0143 down to 0.01, leaving 0.02 for a last line of 0.01.
    weights = [D("0.02"), D("0.02"), D("0.02"), D("0.01")]
    shares = allocate(D("0.05"), weights)

    assert shares == [D("0.01"), D("0.01"), D("0.02"), D("0.01")]


def test_allocation_invariants_on_random_carts():
    generator = random.Random(20261111)
    rates = [0, 5, 18, 40, 12, 28, 3, "0.25", "12.5"]
    for _ in range(500):
        lines = []
        for _ in range(generator.randint(1, 6)):
            discount = generator.choice(
                [None, percent(generator.randint(0, 100)), amount(f"{generator.randint(0, 5000) / 100:.2f}")]
            )
            lines.append(line(f"{generator.randint(1, 50000) / 100:.2f}", generator.randint(1, 12), generator.choice(rates), discount))
        bill = generator.choice([None, percent(f"{generator.randint(0, 10000) / 100:.2f}"), amount(f"{generator.randint(0, 20000) / 100:.2f}")])

        cart = price_cart(lines, bill)

        assert sum(l.bill_discount for l in cart.lines) == cart.bill_discount_amount
        assert cart.grand_total == cart.subtotal - cart.discount_total
        assert cart.grand_total == cart.taxable_total + cart.cgst_total + cart.sgst_total
        assert cart.item_count == sum(l.quantity for l in lines)
        for priced in cart.lines:
            assert D(0) <= priced.bill_discount <= priced.net
            assert D(0) <= priced.final <= priced.net <= priced.gross
            assert priced.taxable + priced.tax == priced.final
            assert priced.cgst + priced.sgst == priced.tax
            assert abs(priced.cgst - priced.sgst) <= D("0.01")
            for value in (priced.gross, priced.final, priced.taxable, priced.cgst, priced.sgst):
                assert value == value.quantize(D("0.01"))


# GST inside the price


@pytest.mark.parametrize(
    ("rate", "taxable", "tax", "cgst", "sgst"),
    [
        (0, "100.00", "0.00", "0.00", "0.00"),
        (5, "95.24", "4.76", "2.38", "2.38"),
        (12, "89.29", "10.71", "5.36", "5.35"),  # 5.355: CGST rounds up, SGST takes the rest
        (18, "84.75", "15.25", "7.63", "7.62"),
        (28, "78.13", "21.87", "10.94", "10.93"),  # 78.125 rounds half-up
        (40, "71.43", "28.57", "14.29", "14.28"),  # aerated drinks since September 2025
        (3, "97.09", "2.91", "1.46", "1.45"),
        ("0.25", "99.75", "0.25", "0.13", "0.12"),
    ],
)
def test_split_tax_for_each_gst_rate(rate, taxable, tax, cgst, sgst):
    assert split_tax(D("100.00"), D(rate)) == (D(taxable), D(tax), D(cgst), D(sgst))


@pytest.mark.parametrize("rate", [0, "0.25", 3, 5, 12, 18, 28, 40, "99.99", 100])
@pytest.mark.parametrize("final", ["0.01", "0.05", "1.00", "9.99", "10.00", "28.00", "137.45", "999999.99"])
def test_cgst_and_sgst_always_add_up_to_the_tax(rate, final):
    taxable, tax, cgst, sgst = split_tax(D(final), D(rate))

    assert taxable + tax == D(final)
    assert cgst + sgst == tax
    assert cgst - sgst in (D(0), D("0.01"))


def test_line_tax_from_a_cart():
    cart = price_cart([line(10, rate=18)])

    (priced,) = cart.lines
    # 10 / 1.18 = 8.4746 -> 8.47; tax 1.53 = 0.77 + 0.76.
    assert (priced.taxable, priced.tax, priced.cgst, priced.sgst) == (D("8.47"), D("1.53"), D("0.77"), D("0.76"))
    assert (cart.taxable_total, cart.cgst_total, cart.sgst_total) == (D("8.47"), D("0.77"), D("0.76"))


def test_an_empty_cart_costs_nothing():
    cart = price_cart([], percent(10))

    assert (cart.item_count, cart.subtotal, cart.discount_total, cart.grand_total) == (0, D(0), D(0), D(0))


# Tax summary and the cashier limit


def test_tax_summary_groups_lines_by_rate_lowest_first():
    class Row:
        def __init__(self, rate, taxable, cgst, sgst):
            self.gst_rate, self.taxable_value, self.cgst, self.sgst = D(rate), D(taxable), D(cgst), D(sgst)

    rows = tax_summary([Row(18, "84.75", "7.63", "7.62"), Row(5, "95.24", "2.38", "2.38"), Row("18.00", "8.47", "0.77", "0.76")])

    assert [(r.gst_rate, r.taxable_value, r.cgst, r.sgst) for r in rows] == [
        (D(5), D("95.24"), D("2.38"), D("2.38")),
        (D(18), D("93.22"), D("8.40"), D("8.38")),
    ]


@pytest.mark.parametrize(
    ("subtotal", "discount", "limit", "allowed"),
    [
        ("100.00", "10.00", 10, True),
        ("100.00", "10.01", 10, False),
        ("100.00", "0.00", 0, True),
        ("100.00", "0.01", 0, False),
        ("33.33", "3.33", 10, True),
        ("33.35", "3.34", 10, True),  # 3.335 rounds to 3.34
        # 10% of 5 paise is half a paisa, which a 10% discount rounds up to 1 paisa: not refused for that.
        ("0.05", "0.01", 10, True),
        ("0.00", "0.00", 10, True),
    ],
)
def test_within_discount_limit(subtotal, discount, limit, allowed):
    assert within_discount_limit(D(subtotal), D(discount), D(limit)) is allowed
