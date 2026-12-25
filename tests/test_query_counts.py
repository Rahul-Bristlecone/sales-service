"""
How much database work the busiest requests do, in SQL statements, so a change that brings back a query per row, a
read-back after saving or an eager load a request doesn't use shows up here. Every count includes the lookup of the
signed-in user that each request makes. Receiving many new products from a Retailer invoice, the invoices to receive
with their badge, and the delivery locations are checked in test_purchases.py, and Export My Data in test_export.py,
beside their fixtures.
"""

from tests.conftest import add_customer, add_line, add_product, cart_with, selects, sell, statements


def counted(app, call) -> int:
    with statements(app) as seen:
        response = call()
    assert response.status_code == 200, response.json
    return len(seen)


# The till


def test_a_scan_is_one_query(app, cashier, biscuits):
    with statements(app) as seen:
        response = cashier.get(f"/api/products/lookup?code={biscuits['barcode']}")

    assert response.status_code == 200
    assert len(seen) == 2  # the user, the product


def test_scanning_into_a_cart_reads_the_cart_once_and_nothing_back(app, cashier, biscuits, butter):
    cart = cart_with(cashier, (biscuits, 1))

    with statements(app) as again:
        add_line(cashier, cart, biscuits)
    with statements(app) as new:
        add_line(cashier, cart, butter)

    # The user; the cart with its lines and their products; the cart's updated_at; the line. A product already in the
    # cart needs no query of its own, and the answer is built from what was saved.
    assert len(again) == 4
    # A product not in the cart yet: also the product, and the line is inserted.
    assert len(new) == 5


def test_checkout_reads_the_same_whatever_the_number_of_lines(app, cashier, biscuits, butter):
    reads = []
    for items in ([(biscuits, 1)], [(biscuits, 2), (butter, 1)]):
        cart = cart_with(cashier, *items)
        payment = {"payments": [{"method": "Cash", "amount": cart["totals"]["grandTotal"]}]}
        with statements(app) as seen:
            response = cashier.post(f"/api/carts/{cart['id']}/checkout", json=payment)
        assert response.status_code == 201, response.json
        reads.append(len(selects(seen)))

    # The user, the cart with its lines, the products locked, the store locked; the invoice isn't read back.
    assert reads == [4, 4]


def test_a_stock_receipt_reads_the_same_whatever_the_number_of_lines(app, owner, biscuits, butter):
    salt = add_product(owner, name="Tata Salt 1 kg", sku="SALT-1KG", barcode="8904043901015", gstRate=0, sellingPrice=28)
    reads = []
    for products in ([biscuits], [biscuits, butter, salt]):
        body = {"reference": "GRN-1", "lines": [{"productId": product["id"], "quantity": 2} for product in products]}
        with statements(app) as seen:
            response = owner.post("/api/stock-receipts", json=body)
        assert response.status_code == 201, response.json
        reads.append(len(selects(seen)))

    # The user and the products locked; no product is read back for the answer.
    assert reads == [2, 2]


# Lists: the same statements for 2 rows as for many


def test_the_product_list_does_not_grow_with_the_products(app, owner, biscuits, butter):
    few = counted(app, lambda: owner.get("/api/products"))
    for number in range(10):
        add_product(owner, name=f"Product {number}", sku=f"SKU-{number}", barcode=f"89000000000{number:02d}")
    many = counted(app, lambda: owner.get("/api/products"))

    assert few == many == 2  # the user and the page


def test_product_pages_avoid_unnecessary_counts_but_keep_exact_totals(app, owner, biscuits, butter):
    for page, size, items, queries in [(1, 2, 2, 2), (1, 1, 1, 3), (2, 1, 1, 2), (3, 1, 0, 3)]:
        with statements(app) as seen:
            result = owner.get(f"/api/products?page={page}&pageSize={size}").json
        assert (result["totalCount"], len(result["items"]), len(seen)) == (2, items, queries)


def test_the_customer_list_does_not_grow_with_the_customers(app, cashier):
    for number in range(2):
        add_customer(cashier, name=f"Customer {number}", phone=f"+91 98000 0000{number}")
    few = counted(app, lambda: cashier.get("/api/customers"))
    for number in range(2, 12):
        add_customer(cashier, name=f"Customer {number}", phone=f"+91 98000 000{number:02d}")
    many = counted(app, lambda: cashier.get("/api/customers"))

    assert few == many == 2


def test_the_invoice_list_does_not_grow_with_the_invoices_or_their_lines(app, cashier, biscuits, butter):
    for _ in range(2):
        sell(cashier, (biscuits, 1))
    few = counted(app, lambda: cashier.get("/api/invoices"))
    for _ in range(4):  # butter: 5 in stock
        sell(cashier, (biscuits, 2), (butter, 1))
    many = counted(app, lambda: cashier.get("/api/invoices"))

    # The user and the page with each invoice's item count, without loading lines or payments.
    assert few == many == 2


def test_the_held_cart_list_does_not_grow_with_the_carts(app, cashier, biscuits, butter):
    def hold(*items):
        cart = cart_with(cashier, *items)
        assert cashier.post(f"/api/carts/{cart['id']}/hold", json={}).status_code == 200

    for _ in range(2):
        hold((biscuits, 1))
    few = counted(app, lambda: cashier.get("/api/carts?status=Held"))
    for _ in range(6):
        hold((biscuits, 1), (butter, 1))
    many = counted(app, lambda: cashier.get("/api/carts?status=Held"))

    # The user, the carts with who started them, all their lines with their products.
    assert few == many == 3


def test_the_stock_history_does_not_grow_with_the_movements(app, owner, biscuits):
    def adjust():
        response = owner.post(f"/api/products/{biscuits['id']}/stock-adjustments", json={"quantityChange": 1, "reason": "Count"})
        assert response.status_code == 200, response.json

    adjust()
    few = counted(app, lambda: owner.get(f"/api/products/{biscuits['id']}/stock-movements"))
    for _ in range(10):
        adjust()
    many = counted(app, lambda: owner.get(f"/api/products/{biscuits['id']}/stock-movements"))

    assert few == many == 3  # the user, the product and the page with each movement's user


# The owner's lists of users and tills, and the till's sign-in page


def test_the_users_tills_and_till_sign_in_lists_do_not_grow(app, client, owner, add_staff):
    def costs():
        key = {"X-Till-Key": till_key}
        with statements(app) as on_the_till:
            assert client.get("/api/tills/current", headers=key).status_code == 200
        return counted(app, lambda: owner.get("/api/users")), counted(app, lambda: owner.get("/api/tills")), len(on_the_till)

    def cashier_with_pin(name):
        cashier = add_staff(owner, "Cashier", name, f"{name.lower()}@kirana.example")
        assert owner.put(f"/api/users/{cashier.user['id']}/pin", json={"pin": "2580"}).status_code == 200

    def set_up_till(name):
        response = owner.post("/api/tills", json={"name": name})
        assert response.status_code == 201, response.json
        return response.json["tillKey"]

    till_key = set_up_till("Counter 1")
    cashier_with_pin("Amit")
    few = costs()

    for name in ("Ravi", "Sunita", "Kiran"):
        cashier_with_pin(name)
    add_staff(owner, "Manager", "Priya", "priya@kirana.example")
    for n in range(2, 5):
        set_up_till(f"Counter {n}")
    many = costs()

    assert len(owner.get("/api/users").json) == 6
    # Users: the owner, then the store's users. Tills: the owner, then the tills with who set each up. On the till: the
    # till, then its store's cashiers with a PIN, who bring the store along.
    assert few == many == (2, 2, 2)
