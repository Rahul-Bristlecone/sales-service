"""The demo data itself (DESIGN.md 7). tests/test_seed.py loads it into a database."""

from decimal import Decimal

import pytest

from sales_service.auth.validation import GST_NUMBER, PASSWORD, PHONE
from sales_service.products.service import HSN_CODE
from sales_service.seed import CUSTOMERS, DEMO_PASSWORD, HELD_CART, PRODUCTS, STORE, ean13


def _is_valid_ean13(code: str) -> bool:
    digits = [int(c) for c in code]
    return len(digits) == 13 and sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits)) % 10 == 0


@pytest.mark.parametrize(("first_twelve", "check"), [("890100100101", None), ("400638133393", "1"), ("890123456789", None)])
def test_ean13_appends_the_check_digit(first_twelve, check):
    code = ean13(first_twelve)

    assert code.startswith(first_twelve) and _is_valid_ean13(code)
    if check:
        assert code[-1] == check


@pytest.mark.parametrize("bad", ["89010010010", "8901001001011", "89010010010X"])
def test_ean13_needs_twelve_digits(bad):
    with pytest.raises(ValueError):
        ean13(bad)


def test_about_thirty_products_with_valid_barcodes_hsn_codes_and_rates():
    assert 28 <= len(PRODUCTS) <= 35
    names, skus, barcodes = set(), set(), set()
    for name, sku, digits, hsn, gst, price, cost, unit, reorder, stock in PRODUCTS:
        barcode = ean13(digits)
        assert _is_valid_ean13(barcode) and barcode.startswith("890")
        assert HSN_CODE.match(hsn)
        assert 0 <= Decimal(gst) <= 100 and Decimal(gst) == Decimal(gst).quantize(Decimal("0.01"))
        assert Decimal(price) > Decimal(cost) > 0
        names.add(name), skus.add(sku.lower()), barcodes.add(barcode)
    assert len(names) == len(skus) == len(barcodes) == len(PRODUCTS)
    # Several rates, as after September 2025, so a demo bill's tax summary has more than one row.
    assert {product[4] for product in PRODUCTS} == {0, 5, 18, 40}


def test_a_few_products_are_low_on_stock():
    low = [name for name, *_, reorder, stock in PRODUCTS if stock <= reorder]

    assert 2 <= len(low) <= 6


def test_the_store_customers_and_password_are_valid():
    assert STORE["gst_number"] == "27ABCDE1234F1Z5" and STORE["city"] == "Pune"
    assert STORE["cashier_max_discount_percent"] == 10
    assert PASSWORD.match(DEMO_PASSWORD)
    assert all(PHONE.match(phone) for _, phone, _, _, _ in CUSTOMERS)
    with_gstin = [gstin for *_, gstin, _ in CUSTOMERS if gstin]
    assert len(with_gstin) == 1 and GST_NUMBER.match(with_gstin[0])


def test_the_held_cart_has_several_gst_rates():
    rates = {sku: gst for _, sku, _, _, gst, *_ in PRODUCTS}

    assert {rates[sku] for sku, _ in HELD_CART} == {0, 5, 40}


def test_the_held_cart_fits_in_stock():
    stock = {sku: stock for _, sku, *_, stock in PRODUCTS}

    assert all(quantity <= stock[sku] for sku, quantity in HELD_CART)
