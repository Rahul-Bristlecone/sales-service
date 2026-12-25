"""Payment and the invoice (DESIGN.md 3.5)."""

import pytest

from tests.conftest import PRODUCT, add_customer, add_product, cart_with, new_cart, pay, sell


@pytest.fixture
def salt(owner):
    return add_product(owner, name="Tata Salt 1 kg", sku="SALT-1KG", barcode=None, hsnCode="2501", gstRate=0, sellingPrice=28, openingStock=20)


def _checkout(user, cart, *payments):
    body = [{"method": method, "amount": amount, "reference": reference} for method, amount, reference in payments]
    return user.post(f"/api/carts/{cart['id']}/checkout", json={"payments": body})


def test_checkout_makes_a_gst_invoice(owner, cashier, biscuits, butter, salt):
    customer = add_customer(cashier, gstNumber="27AAKFS1234L1Z9", address="Plot 7, Market Yard, Pune")
    cart = cart_with(cashier, (biscuits, 4), (butter, 2), (salt, 1))
    cashier.put(f"/api/carts/{cart['id']}/customer", json={"customerId": customer["id"]})
    cashier.put(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}", json={"quantity": 4, "discount": {"type": "Amount", "value": 2}})
    cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 5}})
    totals = cashier.get(f"/api/carts/{cart['id']}").json["totals"]

    response = _checkout(cashier, cart, ("Upi", 100, "UPI-REF-1"), ("Cash", 100, None))

    assert response.status_code == 201
    invoice = response.json
    assert set(invoice) == {
        "id", "invoiceNumber", "createdAtUtc", "cashierName", "store", "customer", "lines", "subtotal", "discountTotal",
        "taxableTotal", "cgstTotal", "sgstTotal", "grandTotal", "taxSummary", "payments", "paidTotal", "changeDue",
    }
    assert (invoice["invoiceNumber"], invoice["cashierName"]) == ("INV-000001", "Amit Kumar")
    assert invoice["store"] == {
        "businessName": "Sharma Kirana Store", "gstNumber": "27ABCDE1234F1Z5", "address": "12 MG Road", "city": "Pune",
        "state": "Maharashtra", "postalCode": "411001", "phone": "+91 98765 43210", "email": "asha@kirana.example", "receiptFooter": "",
    }
    assert invoice["customer"] == {
        "name": "Sunita Kulkarni", "phone": "+91 98220 11223", "gstNumber": "27AAKFS1234L1Z9", "address": "Plot 7, Market Yard, Pune",
    }
    # The cart's totals are the invoice's.
    for key in ("subtotal", "discountTotal", "taxableTotal", "cgstTotal", "sgstTotal", "grandTotal"):
        assert invoice[key] == totals[key]
    # subtotal 40 + 116 + 28 = 184; line discount 2; bill 5% of 182 = 9.10, shared 1.90 / 5.80 / 1.40.
    assert (invoice["subtotal"], invoice["discountTotal"], invoice["grandTotal"]) == (184.0, 11.1, 172.9)
    assert [(l["name"], l["quantity"], l["unitPrice"], l["discountAmount"], l["lineTotal"]) for l in invoice["lines"]] == [
        ("Parle-G 100 g", 4, 10.0, 3.9, 36.1),
        ("Amul Butter 100 g", 2, 58.0, 5.8, 110.2),
        ("Tata Salt 1 kg", 1, 28.0, 1.4, 26.6),
    ]
    assert [(l["hsnCode"], l["sku"], l["unit"], l["gstRate"]) for l in invoice["lines"]] == [
        ("1905", "PARLEG-100", "pcs", 18.0), ("1905", "BUTTER-100", "pcs", 12.0), ("2501", "SALT-1KG", "pcs", 0.0),
    ]
    # 36.10 at 18%: 30.59 + 2.76 + 2.75; 110.20 at 12%: 98.39 + 5.91 + 5.90; 26.60 at 0%.
    assert [(l["taxableValue"], l["cgst"], l["sgst"]) for l in invoice["lines"]] == [(30.59, 2.76, 2.75), (98.39, 5.91, 5.9), (26.6, 0.0, 0.0)]
    assert invoice["taxSummary"] == [
        {"gstRate": 0.0, "taxableValue": 26.6, "cgst": 0.0, "sgst": 0.0},
        {"gstRate": 12.0, "taxableValue": 98.39, "cgst": 5.91, "sgst": 5.9},
        {"gstRate": 18.0, "taxableValue": 30.59, "cgst": 2.76, "sgst": 2.75},
    ]
    assert (invoice["taxableTotal"], invoice["cgstTotal"], invoice["sgstTotal"]) == (155.58, 8.67, 8.65)
    assert invoice["payments"] == [
        {"method": "Upi", "amount": 100.0, "reference": "UPI-REF-1"},
        {"method": "Cash", "amount": 100.0, "reference": None},
    ]
    assert (invoice["paidTotal"], invoice["changeDue"]) == (200.0, 27.1)
    assert cashier.get(f"/api/carts/{cart['id']}").json["status"] == "Completed"
    assert cashier.get(f"/api/invoices/{invoice['id']}").json == invoice


def test_any_gst_rate_on_an_invoice(owner):
    """The rates the client suggests (0, 5, 18, 40) and any other, each a row of the tax summary."""
    cola = add_product(owner, name="Thums Up 750 ml", sku="COLA", barcode=None, hsnCode="2202", gstRate=40, sellingPrice=40, openingStock=10)
    atta = add_product(owner, name="Aashirvaad Atta 5 kg", sku="ATTA", barcode=None, hsnCode="1101", gstRate=5, sellingPrice=285, openingStock=10)
    milk = add_product(owner, name="Amul Taaza 500 ml", sku="MILK", barcode=None, hsnCode="0401", gstRate=0, sellingPrice=28, openingStock=10)
    surf = add_product(owner, name="Surf Excel 1 kg", sku="SURF", barcode=None, hsnCode="3402", gstRate=18, sellingPrice=140, openingStock=10)
    coin = add_product(owner, name="Gold coin 1 g", sku="GOLD", barcode=None, hsnCode="7118", gstRate=3, sellingPrice=1000, openingStock=1)

    invoice = sell(owner, (cola, 2), (atta, 1), (milk, 1), (surf, 1), (coin, 1))

    # 80 at 40%: 57.14 + 11.43 + 11.43; 285 at 5%: 271.43 + 6.79 + 6.78; 140 at 18%: 118.64 + 10.68 + 10.68;
    # 1000 at 3%: 970.87 + 14.57 + 14.56; 28 at 0%.
    assert invoice["taxSummary"] == [
        {"gstRate": 0.0, "taxableValue": 28.0, "cgst": 0.0, "sgst": 0.0},
        {"gstRate": 3.0, "taxableValue": 970.87, "cgst": 14.57, "sgst": 14.56},
        {"gstRate": 5.0, "taxableValue": 271.43, "cgst": 6.79, "sgst": 6.78},
        {"gstRate": 18.0, "taxableValue": 118.64, "cgst": 10.68, "sgst": 10.68},
        {"gstRate": 40.0, "taxableValue": 57.14, "cgst": 11.43, "sgst": 11.43},
    ]
    assert invoice["grandTotal"] == 1533.0
    assert round(invoice["taxableTotal"] + invoice["cgstTotal"] + invoice["sgstTotal"], 2) == invoice["grandTotal"]


def test_a_walk_in_sale_has_no_customer(cashier, biscuits):
    invoice = sell(cashier, (biscuits, 1))

    assert invoice["customer"] is None


def test_exact_card_payment(cashier, biscuits):
    response = _checkout(cashier, cart_with(cashier, (biscuits, 3)), ("card", 30, "Slip 0042"))

    assert response.status_code == 201
    assert (response.json["payments"], response.json["changeDue"]) == ([{"method": "Card", "amount": 30.0, "reference": "Slip 0042"}], 0.0)


def test_mixed_payments_with_cash_change(cashier, biscuits):
    response = _checkout(cashier, cart_with(cashier, (biscuits, 5)), ("Card", 20, None), ("Upi", 10, "ref"), ("Cash", 50, ""))

    assert (response.status_code, response.json["paidTotal"], response.json["changeDue"]) == (201, 80.0, 30.0)
    assert response.json["payments"][2]["reference"] is None


@pytest.mark.parametrize(
    ("payments", "detail"),
    [
        ([], "The payments don't cover the total of ₹1,234.00."),
        ([("Cash", 1000, None)], "The payments don't cover the total of ₹1,234.00."),
        ([("Upi", 1000, None), ("Cash", 234, None)], None),
        ([("Card", 1234.01, None)], "Card and UPI payments can't be more than the amount due."),
        ([("Card", 1000, None), ("Upi", 300, None)], "Card and UPI payments can't be more than the amount due."),
        ([("Cash", 0, None)], "Every payment must be more than ₹0."),
        ([("Cash", -5, None)], "Every payment must be more than ₹0."),
        ([("Cash", "lots", None)], "Every payment must be more than ₹0."),
        # Far past the limit: refused like any amount over it, not a decimal error (500) while rounding it.
        ([("Cash", 1e30, None)], "Every payment must be more than ₹0."),
        ([("Cash", "1e30", None)], "Every payment must be more than ₹0."),
        ([("Cheque", 1234, None)], "Choose Cash, UPI or Card for each payment."),
        ([("Upi", 1234, "x" * 101)], "A payment reference must be 100 characters or fewer."),
    ],
)
def test_payment_rules(owner, payments, detail):
    expensive = add_product(owner, name="Amul Pure Ghee 1 L", sku="GHEE-1L", barcode=None, gstRate=12, sellingPrice=617, openingStock=10)
    cart = cart_with(owner, (expensive, 2))

    response = _checkout(owner, cart, *payments)

    if detail is None:
        assert response.status_code == 201
    else:
        assert (response.status_code, response.json["detail"]) == (400, detail)
        assert owner.get(f"/api/carts/{cart['id']}").json["status"] == "Open"
        assert owner.get(f"/api/products/{expensive['id']}").json["stockOnHand"] == 10


def test_payments_must_be_a_list(cashier, biscuits):
    response = cashier.post(f"/api/carts/{cart_with(cashier, (biscuits, 1))['id']}/checkout", json={"payments": {"method": "Cash"}})

    assert (response.status_code, response.json["detail"]) == (400, "Send the payments as a list.")


def test_a_free_cart_needs_no_payment(owner, biscuits):
    cart = cart_with(owner, (biscuits, 2))
    owner.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 100}})

    response = owner.post(f"/api/carts/{cart['id']}/checkout", json={"payments": []})

    assert response.status_code == 201
    assert (response.json["grandTotal"], response.json["paidTotal"], response.json["changeDue"], response.json["payments"]) == (0.0, 0.0, 0.0, [])


def test_an_empty_cart_cant_be_paid(cashier):
    response = _checkout(cashier, new_cart(cashier), ("Cash", 10, None))

    assert (response.status_code, response.json["detail"]) == (409, "Add an item to the cart before taking payment.")


def test_stock_is_checked_again_at_payment(owner, cashier, butter):
    cart = cart_with(cashier, (butter, 4))
    # Another till sells two meanwhile.
    sell(owner, (butter, 2))

    response = _checkout(cashier, cart, ("Cash", 300, None))

    assert (response.status_code, response.json["detail"]) == (409, "Only 3 pcs of Amul Butter 100 g in stock.")
    assert cashier.get(f"/api/carts/{cart['id']}").json["status"] == "Open"


def test_a_product_taken_off_sale_cant_be_paid_for(owner, cashier, biscuits):
    cart = cart_with(cashier, (biscuits, 1))
    owner.put(f"/api/products/{biscuits['id']}", json={**PRODUCT, "isActive": False})

    response = _checkout(cashier, cart, ("Cash", 10, None))

    assert (response.status_code, response.json["detail"]) == (409, "Parle-G 100 g is no longer on sale. Remove it from the cart.")


def test_payment_reduces_stock_with_sale_movements(cashier, owner, biscuits, butter):
    invoice = sell(cashier, (biscuits, 4), (butter, 5))

    assert owner.get(f"/api/products/{biscuits['id']}").json["stockOnHand"] == 46
    assert owner.get(f"/api/products/{butter['id']}").json["stockOnHand"] == 0
    movement = owner.get(f"/api/products/{butter['id']}/stock-movements").json["items"][0]
    assert (movement["kind"], movement["quantityChange"], movement["balanceAfter"], movement["reference"], movement["userName"]) == (
        "Sale", -5, 0, invoice["invoiceNumber"], "Amit Kumar",
    )


def test_invoice_numbers_are_sequential_per_store(owner, cashier, make_store, biscuits):
    first = sell(cashier, (biscuits, 1))
    second = sell(owner, (biscuits, 1))
    other_owner = make_store(email="ravi@another.example")
    other_product = add_product(other_owner)
    other = sell(other_owner, (other_product, 1))
    third = sell(cashier, (biscuits, 1))

    assert [first["invoiceNumber"], second["invoiceNumber"], third["invoiceNumber"]] == ["INV-000001", "INV-000002", "INV-000003"]
    assert other["invoiceNumber"] == "INV-000001"


def test_refused_payments_dont_use_up_invoice_numbers(cashier, biscuits):
    cart = cart_with(cashier, (biscuits, 1))
    _checkout(cashier, cart, ("Cash", 1, None))

    assert pay(cashier, cart)["invoiceNumber"] == "INV-000001"


def test_the_invoice_keeps_its_copies_when_things_change_later(owner, cashier, biscuits):
    customer = add_customer(cashier, gstNumber="27AAKFS1234L1Z9")
    invoice = sell(cashier, (biscuits, 2), customer=customer)

    store = owner.get("/api/store").json
    owner.put("/api/store", json={**store, "businessName": "Renamed Store", "receiptFooter": "New footer"})
    owner.put(f"/api/products/{biscuits['id']}", json={**PRODUCT, "name": "Renamed Biscuit", "sellingPrice": 99, "gstRate": 5})
    cashier.put(f"/api/customers/{customer['id']}", json={"name": "Renamed Customer", "phone": "+91 90000 00000"})
    owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Renamed Cashier"})

    again = owner.get(f"/api/invoices/{invoice['id']}").json

    assert again == invoice
    assert (again["store"]["businessName"], again["lines"][0]["name"], again["customer"]["name"], again["cashierName"]) == (
        "Sharma Kirana Store", "Parle-G 100 g", "Sunita Kulkarni", "Amit Kumar",
    )


def test_the_receipt_footer_is_copied_onto_the_invoice(owner, biscuits):
    store = owner.get("/api/store").json
    owner.put("/api/store", json={**store, "receiptFooter": "Thank you! Visit again."})

    assert sell(owner, (biscuits, 1))["store"]["receiptFooter"] == "Thank you! Visit again."
