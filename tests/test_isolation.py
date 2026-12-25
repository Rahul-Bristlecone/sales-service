"""Every query is scoped to the caller's store: another store's ids are 404 and its rows never appear (DESIGN.md 4.3)."""

import pytest

from tests.conftest import add_customer, add_line, add_product, new_cart, sell


@pytest.fixture
def other_store(make_store, add_staff):
    """A second store with a product, customer, open cart, invoice, cashier (with a PIN) and till of its own."""
    owner = make_store(email="ravi@another.example", businessName="Ravi Provisions")
    product = add_product(owner, name="Ravi's Rice", sku="RICE", barcode="8902222222222")
    customer = add_customer(owner, name="Ravi's Customer")
    cart = add_line(owner, new_cart(owner), product)
    invoice = sell(owner, (product, 1))
    cashier = add_staff(owner, "Cashier", "Ravi's Cashier")
    assert owner.put(f"/api/users/{cashier.user['id']}/pin", json={"pin": "2580"}).status_code == 200
    till = owner.post("/api/tills", json={"name": "Ravi's counter"}).json
    return {
        "owner": owner,
        "product": product,
        "customer": customer,
        "cart": cart,
        "invoice": invoice,
        "cashier": cashier,
        "till": till,
    }


def test_another_stores_ids_are_404(owner, other_store):
    product, customer, cart = other_store["product"], other_store["customer"], other_store["cart"]
    attempts = [
        owner.get(f"/api/products/{product['id']}"),
        owner.put(f"/api/products/{product['id']}", json={"name": "Mine", "sku": "MINE", "gstRate": 5, "sellingPrice": 1}),
        owner.post(f"/api/products/{product['id']}/stock-adjustments", json={"quantityChange": 1, "reason": "x"}),
        owner.get(f"/api/products/{product['id']}/stock-movements"),
        owner.post("/api/stock-receipts", json={"lines": [{"productId": product["id"], "quantity": 1}]}),
        owner.get(f"/api/customers/{customer['id']}"),
        owner.put(f"/api/customers/{customer['id']}", json={"name": "Mine"}),
        owner.get(f"/api/carts/{cart['id']}"),
        owner.post(f"/api/carts/{cart['id']}/lines", json={"productId": product["id"], "quantity": 1}),
        owner.put(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}", json={"quantity": 2}),
        owner.delete(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}"),
        owner.put(f"/api/carts/{cart['id']}/discount", json={"discount": None}),
        owner.put(f"/api/carts/{cart['id']}/customer", json={"customerId": None}),
        owner.post(f"/api/carts/{cart['id']}/hold", json={}),
        owner.post(f"/api/carts/{cart['id']}/resume"),
        owner.post(f"/api/carts/{cart['id']}/checkout", json={"payments": []}),
        owner.delete(f"/api/carts/{cart['id']}"),
        owner.get(f"/api/invoices/{other_store['invoice']['id']}"),
        owner.put(f"/api/users/{other_store['cashier'].user['id']}", json={"displayName": "Mine"}),
        owner.post(f"/api/users/{other_store['cashier'].user['id']}/reset-password", json={"newPassword": "Hijack123"}),
        owner.put(f"/api/users/{other_store['cashier'].user['id']}/pin", json={"pin": "1357"}),
        owner.delete(f"/api/users/{other_store['cashier'].user['id']}/pin"),
        owner.delete(f"/api/tills/{other_store['till']['id']}"),
    ]

    assert [response.status_code for response in attempts] == [404] * len(attempts)
    assert owner.get("/api/tills").json == []
    # Nothing of theirs changed.
    theirs = other_store["owner"]
    assert theirs.get(f"/api/products/{product['id']}").json["stockOnHand"] == 49
    assert theirs.get(f"/api/carts/{cart['id']}").json["status"] == "Open"
    assert other_store["cashier"].get("/api/auth/me").status_code == 200
    assert [t["name"] for t in theirs.get("/api/tills").json] == ["Ravi's counter"]
    pin_login = owner.client.post(
        "/api/auth/pin-login",
        headers={"X-Till-Key": other_store["till"]["tillKey"]},
        json={"userId": other_store["cashier"].user["id"], "pin": "2580"},
    )
    assert pin_login.status_code == 200


def test_own_products_and_customers_cant_go_into_another_stores_cart(owner, other_store):
    mine = add_product(owner)
    my_customer = add_customer(owner)
    their_cart = other_store["cart"]
    theirs = other_store["owner"]

    assert theirs.post(f"/api/carts/{their_cart['id']}/lines", json={"productId": mine["id"], "quantity": 1}).status_code == 404
    assert theirs.put(f"/api/carts/{their_cart['id']}/customer", json={"customerId": my_customer["id"]}).status_code == 404
    assert theirs.post("/api/carts", json={"customerId": my_customer["id"]}).status_code == 404


def test_lists_show_only_the_callers_store(owner, other_store):
    product = add_product(owner)
    add_customer(owner)
    cart = add_line(owner, new_cart(owner), product)
    owner.post(f"/api/carts/{cart['id']}/hold", json={})
    sell(owner, (product, 1))

    assert [p["name"] for p in owner.get("/api/products?includeInactive=true").json["items"]] == ["Parle-G 100 g"]
    assert owner.get("/api/products/lookup?code=8902222222222").status_code == 404
    assert [c["name"] for c in owner.get("/api/customers").json["items"]] == ["Sunita Kulkarni"]
    assert [c["id"] for c in owner.get("/api/carts?status=Held").json] == [cart["id"]]
    assert [i["invoiceNumber"] for i in owner.get("/api/invoices").json["items"]] == ["INV-000001"]
    assert owner.get(f"/api/invoices?customerId={other_store['customer']['id']}").json["items"] == []
    assert [u["email"] for u in owner.get("/api/users").json] == ["asha@kirana.example"]
    assert owner.get("/api/store").json["businessName"] == "Sharma Kirana Store"
