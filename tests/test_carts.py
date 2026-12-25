"""Carts: lines, discounts and the cashier limit, hold/resume/cancel (DESIGN.md 3.2, 3.3)."""

import pytest

from tests.conftest import PRODUCT, add_customer, add_line, new_cart, pay


def _line(user, cart, index=0):
    return user.get(f"/api/carts/{cart['id']}").json["lines"][index]


def test_a_new_cart_is_open_and_empty(cashier):
    response = cashier.post("/api/carts")

    assert response.status_code == 201
    cart = response.json
    assert set(cart) == {
        "id", "status", "label", "customer", "lines", "billDiscount", "totals",
        "createdBy", "updatedBy", "heldAtUtc", "createdAtUtc", "updatedAtUtc",
    }
    assert (cart["status"], cart["label"], cart["customer"], cart["lines"], cart["billDiscount"], cart["heldAtUtc"]) == (
        "Open", None, None, [], None, None,
    )
    assert cart["totals"] == {
        "itemCount": 0, "subtotal": 0.0, "lineDiscountTotal": 0.0, "billDiscountAmount": 0.0, "discountTotal": 0.0,
        "taxableTotal": 0.0, "cgstTotal": 0.0, "sgstTotal": 0.0, "grandTotal": 0.0,
    }
    assert (cart["createdBy"], cart["updatedBy"]) == ("Amit Kumar", "Amit Kumar")


def test_a_cart_can_start_with_a_customer(cashier):
    customer = add_customer(cashier)

    cart = new_cart(cashier, customerId=customer["id"])

    assert cart["customer"] == customer


def test_a_cart_for_an_unknown_customer_is_404(cashier):
    assert cashier.post("/api/carts", json={"customerId": "999"}).status_code == 404


def test_adding_lines(cashier, biscuits, butter):
    cart = new_cart(cashier)

    cart = add_line(cashier, cart, biscuits, 3)
    cart = add_line(cashier, cart, butter)

    assert [(l["name"], l["quantity"], l["unitPrice"], l["lineTotal"]) for l in cart["lines"]] == [
        ("Parle-G 100 g", 3, 10.0, 30.0),
        ("Amul Butter 100 g", 1, 58.0, 58.0),
    ]
    first = cart["lines"][0]
    assert {key: first[key] for key in ("productId", "sku", "barcode", "unit", "gstRate", "discount", "discountAmount", "stockOnHand")} == {
        "productId": biscuits["id"], "sku": "PARLEG-100", "barcode": "8901719101038", "unit": "pcs", "gstRate": 18.0,
        "discount": None, "discountAmount": 0.0, "stockOnHand": 50,
    }
    assert cart["totals"]["itemCount"] == 4
    assert (cart["totals"]["subtotal"], cart["totals"]["grandTotal"]) == (88.0, 88.0)
    # 30 at 18%: 25.42 + 2.29 + 2.29; 58 at 12%: 51.79 + 3.11 + 3.10.
    assert (cart["totals"]["taxableTotal"], cart["totals"]["cgstTotal"], cart["totals"]["sgstTotal"]) == (77.21, 5.40, 5.39)


def test_adding_a_product_already_in_the_cart_adds_to_its_line(cashier, biscuits):
    cart = new_cart(cashier)
    add_line(cashier, cart, biscuits, 2)

    cart = add_line(cashier, cart, biscuits, 3)

    assert [(l["name"], l["quantity"]) for l in cart["lines"]] == [("Parle-G 100 g", 5)]


def test_quantity_defaults_to_one(cashier, biscuits):
    cart = new_cart(cashier)

    response = cashier.post(f"/api/carts/{cart['id']}/lines", json={"productId": biscuits["id"]})

    assert response.json["lines"][0]["quantity"] == 1


def test_a_line_keeps_the_price_it_was_added_at(owner, cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits, 2)
    body = {**PRODUCT, "sellingPrice": 12}
    del body["openingStock"]
    owner.put(f"/api/products/{biscuits['id']}", json=body)

    cart = add_line(cashier, cart, biscuits, 1)

    assert (cart["lines"][0]["unitPrice"], cart["lines"][0]["quantity"], cart["totals"]["grandTotal"]) == (10.0, 3, 30.0)


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"productId": "999", "quantity": 1}, 404, "The product could not be found."),
        ({"quantity": 1}, 404, "The product could not be found."),
        ({"productId": "1", "quantity": 0}, 400, "Enter a quantity of 1 or more."),
        ({"productId": "1", "quantity": 1.5}, 400, "Enter a quantity of 1 or more."),
        ({"productId": "1", "quantity": 51}, 409, "Only 50 pcs of Parle-G 100 g in stock."),
    ],
)
def test_add_line_refusals(cashier, biscuits, body, status, detail):
    cart = new_cart(cashier)

    response = cashier.post(f"/api/carts/{cart['id']}/lines", json=body)

    assert (response.status_code, response.json["detail"]) == (status, detail)


def test_adding_more_than_is_in_stock_counts_what_is_already_in_the_cart(cashier, butter):
    cart = add_line(cashier, new_cart(cashier), butter, 3)

    response = cashier.post(f"/api/carts/{cart['id']}/lines", json={"productId": butter["id"], "quantity": 3})

    assert (response.status_code, response.json["detail"]) == (409, "Only 5 pcs of Amul Butter 100 g in stock.")


def test_an_inactive_product_cant_be_added(owner, cashier, biscuits):
    body = {**PRODUCT, "isActive": False}
    owner.put(f"/api/products/{biscuits['id']}", json=body)

    response = cashier.post(f"/api/carts/{new_cart(cashier)['id']}/lines", json={"productId": biscuits["id"], "quantity": 1})

    assert (response.status_code, response.json["detail"]) == (409, "Parle-G 100 g is no longer on sale.")


def test_change_a_lines_quantity(cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits, 2)
    line = cart["lines"][0]

    response = cashier.put(f"/api/carts/{cart['id']}/lines/{line['id']}", json={"quantity": 7, "discount": None})

    assert (response.status_code, response.json["lines"][0]["quantity"], response.json["totals"]["grandTotal"]) == (200, 7, 70.0)


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"quantity": 0}, 400, "Enter a quantity of 1 or more."),
        ({"quantity": 51}, 409, "Only 50 pcs of Parle-G 100 g in stock."),
        ({"quantity": 2, "discount": {"type": "Percent", "value": 101}}, 400, "A percentage discount must be between 0 and 100."),
        ({"quantity": 2, "discount": {"type": "Amount", "value": -1}}, 400, "A discount amount can't be negative."),
        ({"quantity": 2, "discount": {"type": "Bogus", "value": 1}}, 400, "A discount needs a type, Percent or Amount, and a value."),
        ({"quantity": 2, "discount": {"type": "Amount"}}, 400, "A discount needs a type, Percent or Amount, and a value."),
        ({"quantity": 2, "discount": "10%"}, 400, "A discount needs a type, Percent or Amount, and a value."),
    ],
)
def test_update_line_refusals(cashier, biscuits, body, status, detail):
    cart = add_line(cashier, new_cart(cashier), biscuits, 2)

    response = cashier.put(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}", json=body)

    assert (response.status_code, response.json["detail"]) == (status, detail)
    assert _line(cashier, cart)["quantity"] == 2


def test_lowering_a_quantity_is_allowed_even_when_stock_fell(owner, cashier, butter):
    cart = add_line(cashier, new_cart(cashier), butter, 4)
    owner.post(f"/api/products/{butter['id']}/stock-adjustments", json={"quantityChange": -3, "reason": "Expired"})

    response = cashier.put(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}", json={"quantity": 3})

    assert (response.status_code, response.json["lines"][0]["quantity"], response.json["lines"][0]["stockOnHand"]) == (200, 3, 2)


def test_remove_a_line(cashier, biscuits, butter):
    cart = add_line(cashier, add_line(cashier, new_cart(cashier), biscuits, 2), butter)

    response = cashier.delete(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}")

    assert response.status_code == 200
    assert [l["name"] for l in response.json["lines"]] == ["Amul Butter 100 g"]
    again = cashier.delete(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}")
    assert (again.status_code, again.json["detail"]) == (404, "That item is no longer in the cart.")


def test_a_line_from_another_cart_is_404(cashier, biscuits):
    first = add_line(cashier, new_cart(cashier), biscuits)
    second = new_cart(cashier)

    assert cashier.put(f"/api/carts/{second['id']}/lines/{first['lines'][0]['id']}", json={"quantity": 2}).status_code == 404


# Discounts


def test_line_and_bill_discounts(owner, biscuits, butter):
    cart = add_line(owner, add_line(owner, new_cart(owner), biscuits, 4), butter, 2)

    cart = owner.put(
        f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}", json={"quantity": 4, "discount": {"type": "Amount", "value": 2}}
    ).json
    cart = owner.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "percent", "value": 10}}).json

    assert cart["lines"][0]["discount"] == {"type": "Amount", "value": 2.0}
    assert (cart["lines"][0]["discountAmount"], cart["lines"][0]["lineTotal"]) == (2.0, 38.0)
    assert cart["billDiscount"] == {"type": "Percent", "value": 10.0}
    assert cart["totals"] == {
        "itemCount": 6,
        "subtotal": 156.0,
        "lineDiscountTotal": 2.0,
        "billDiscountAmount": 15.4,
        "discountTotal": 17.4,
        "taxableTotal": 122.19,
        "cgstTotal": 8.21,
        "sgstTotal": 8.2,
        "grandTotal": 138.6,
    }


def test_removing_discounts(owner, biscuits):
    cart = add_line(owner, new_cart(owner), biscuits, 4)
    line_path = f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}"
    owner.put(line_path, json={"quantity": 4, "discount": {"type": "Percent", "value": 50}})
    owner.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Amount", "value": 5}})

    owner.put(line_path, json={"quantity": 4, "discount": None})
    cart = owner.put(f"/api/carts/{cart['id']}/discount", json={"discount": None}).json

    assert (cart["lines"][0]["discount"], cart["billDiscount"], cart["totals"]["discountTotal"], cart["totals"]["grandTotal"]) == (
        None, None, 0.0, 40.0,
    )


def test_leaving_out_the_discount_keeps_it(owner, biscuits):
    cart = add_line(owner, new_cart(owner), biscuits, 4)
    line_path = f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}"
    owner.put(line_path, json={"quantity": 4, "discount": {"type": "Percent", "value": 50}})

    cart = owner.put(line_path, json={"quantity": 2}).json

    assert (cart["lines"][0]["discount"], cart["totals"]["grandTotal"]) == ({"type": "Percent", "value": 50.0}, 10.0)


@pytest.mark.parametrize(
    ("target", "discount"),
    [("bill", {"type": "Percent", "value": 10}), ("bill", {"type": "Amount", "value": 10}), ("line", {"type": "Percent", "value": 10})],
)
def test_a_cashier_may_discount_up_to_the_limit(cashier, biscuits, target, discount):
    cart = add_line(cashier, new_cart(cashier), biscuits, 10)  # subtotal 100

    path = f"/api/carts/{cart['id']}/discount" if target == "bill" else f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}"
    response = cashier.put(path, json={"quantity": 10, "discount": discount})

    assert (response.status_code, response.json["totals"]["discountTotal"]) == (200, 10.0)


@pytest.mark.parametrize(
    ("target", "discount"),
    [("bill", {"type": "Percent", "value": 10.01}), ("bill", {"type": "Amount", "value": 10.01}), ("line", {"type": "Percent", "value": 11})],
)
def test_a_cashier_cant_discount_over_the_limit(cashier, biscuits, target, discount):
    cart = add_line(cashier, new_cart(cashier), biscuits, 10)

    path = f"/api/carts/{cart['id']}/discount" if target == "bill" else f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}"
    response = cashier.put(path, json={"quantity": 10, "discount": discount})

    assert (response.status_code, response.json["detail"]) == (403, "Discounts over 10% need a manager or the owner.")
    # Nothing changed.
    after = cashier.get(f"/api/carts/{cart['id']}").json
    assert (after["billDiscount"], after["lines"][0]["discount"], after["totals"]["discountTotal"]) == (None, None, 0.0)


def test_the_limit_counts_line_and_bill_discounts_together(cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits, 10)
    cashier.put(f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}", json={"quantity": 10, "discount": {"type": "Amount", "value": 6}})

    response = cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Amount", "value": 5}})

    assert response.status_code == 403


def test_the_store_sets_the_limit(owner, cashier, biscuits):
    store = owner.get("/api/store").json
    owner.put("/api/store", json={**store, "cashierMaxDiscountPercent": 7.5})
    cart = add_line(cashier, new_cart(cashier), biscuits, 10)

    refused = cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 8}})
    allowed = cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 7.5}})

    assert (refused.status_code, refused.json["detail"]) == (403, "Discounts over 7.5% need a manager or the owner.")
    assert allowed.status_code == 200


@pytest.mark.parametrize("role", ["owner", "manager"])
def test_managers_and_the_owner_have_no_limit(request, biscuits, role):
    user = request.getfixturevalue(role)
    cart = add_line(user, new_cart(user), biscuits, 10)

    response = user.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 60}})

    assert (response.status_code, response.json["totals"]["grandTotal"]) == (200, 40.0)


def test_a_cashier_can_change_quantity_or_remove_a_discount_a_manager_gave(manager, cashier, biscuits):
    cart = add_line(manager, new_cart(manager), biscuits, 10)
    line_path = f"/api/carts/{cart['id']}/lines/{cart['lines'][0]['id']}"
    manager.put(line_path, json={"quantity": 10, "discount": {"type": "Percent", "value": 30}})
    manager.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 20}})

    # The same line discount sent back with a new quantity is not a new discount.
    assert cashier.put(line_path, json={"quantity": 8, "discount": {"type": "Percent", "value": 30}}).status_code == 200
    assert cashier.put(line_path, json={"quantity": 8, "discount": None}).status_code == 200
    assert cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": None}).status_code == 200
    # But a cashier can't set a new one over the limit.
    assert cashier.put(line_path, json={"quantity": 8, "discount": {"type": "Percent", "value": 25}}).status_code == 403


# Customer on the sale


def test_set_and_clear_the_customer(cashier):
    customer = add_customer(cashier)
    cart = new_cart(cashier)

    with_customer = cashier.put(f"/api/carts/{cart['id']}/customer", json={"customerId": customer["id"]})
    walk_in = cashier.put(f"/api/carts/{cart['id']}/customer", json={"customerId": None})

    assert (with_customer.status_code, with_customer.json["customer"]["name"]) == (200, "Sunita Kulkarni")
    assert (walk_in.status_code, walk_in.json["customer"]) == (200, None)
    assert cashier.put(f"/api/carts/{cart['id']}/customer", json={"customerId": "999"}).status_code == 404


# Hold, resume, cancel


def test_hold_and_resume(owner, cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits, 2)

    held = cashier.post(f"/api/carts/{cart['id']}/hold", json={"label": "  Table 4  "})

    assert held.status_code == 200
    assert (held.json["status"], held.json["label"]) == ("Held", "Table 4")
    assert held.json["heldAtUtc"].endswith("Z")

    # Any user in the store can resume it.
    resumed = owner.post(f"/api/carts/{cart['id']}/resume")

    assert resumed.status_code == 200
    assert (resumed.json["status"], resumed.json["heldAtUtc"], resumed.json["updatedBy"], resumed.json["createdBy"]) == (
        "Open", None, "Asha Sharma", "Amit Kumar",
    )


def test_hold_without_a_label(cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits)

    response = cashier.post(f"/api/carts/{cart['id']}/hold")

    assert (response.status_code, response.json["label"]) == (200, None)


def test_an_empty_cart_cant_be_held(cashier):
    response = cashier.post(f"/api/carts/{new_cart(cashier)['id']}/hold", json={})

    assert (response.status_code, response.json["detail"]) == (409, "Add an item to the cart before holding it.")


def test_a_held_cart_cant_change_until_resumed(cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits, 2)
    line_id = cart["lines"][0]["id"]
    cashier.post(f"/api/carts/{cart['id']}/hold", json={"label": "Back soon"})

    attempts = [
        cashier.post(f"/api/carts/{cart['id']}/lines", json={"productId": biscuits["id"], "quantity": 1}),
        cashier.put(f"/api/carts/{cart['id']}/lines/{line_id}", json={"quantity": 3}),
        cashier.delete(f"/api/carts/{cart['id']}/lines/{line_id}"),
        cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": None}),
        cashier.put(f"/api/carts/{cart['id']}/customer", json={"customerId": None}),
        cashier.post(f"/api/carts/{cart['id']}/checkout", json={"payments": [{"method": "Cash", "amount": 20}]}),
    ]

    assert [(r.status_code, r.json["detail"]) for r in attempts] == [(409, "This cart is held. Resume it to change it.")] * 6
    again = cashier.post(f"/api/carts/{cart['id']}/hold", json={})
    assert (again.status_code, again.json["detail"]) == (409, "This cart is already held.")


def test_resuming_an_open_cart_is_refused(cashier):
    response = cashier.post(f"/api/carts/{new_cart(cashier)['id']}/resume")

    assert (response.status_code, response.json["detail"]) == (409, "This cart is already open.")


def test_cancel_an_open_or_held_cart(cashier, biscuits):
    open_cart = new_cart(cashier)
    held_cart = add_line(cashier, new_cart(cashier), biscuits)
    cashier.post(f"/api/carts/{held_cart['id']}/hold", json={})

    assert cashier.delete(f"/api/carts/{open_cart['id']}").status_code == 204
    assert cashier.delete(f"/api/carts/{held_cart['id']}").status_code == 204
    assert cashier.get(f"/api/carts/{held_cart['id']}").json["status"] == "Cancelled"


def test_a_cancelled_cart_cant_change(cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits)
    cashier.delete(f"/api/carts/{cart['id']}")

    attempts = [
        cashier.post(f"/api/carts/{cart['id']}/lines", json={"productId": biscuits["id"], "quantity": 1}),
        cashier.post(f"/api/carts/{cart['id']}/hold", json={}),
        cashier.post(f"/api/carts/{cart['id']}/resume"),
        cashier.delete(f"/api/carts/{cart['id']}"),
        cashier.post(f"/api/carts/{cart['id']}/checkout", json={"payments": []}),
    ]

    assert [(r.status_code, r.json["detail"]) for r in attempts] == [(409, "This cart was cancelled.")] * 5


def test_a_completed_cart_cant_change(cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits)
    pay(cashier, cart)

    attempts = [
        cashier.post(f"/api/carts/{cart['id']}/lines", json={"productId": biscuits["id"], "quantity": 1}),
        cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": None}),
        cashier.post(f"/api/carts/{cart['id']}/hold", json={}),
        cashier.post(f"/api/carts/{cart['id']}/resume"),
        cashier.delete(f"/api/carts/{cart['id']}"),
        cashier.post(f"/api/carts/{cart['id']}/checkout", json={"payments": [{"method": "Cash", "amount": 10}]}),
    ]

    assert [(r.status_code, r.json["detail"]) for r in attempts] == [(409, "This sale is already complete.")] * 6
    assert cashier.get(f"/api/carts/{cart['id']}").json["status"] == "Completed"


# Listing


def test_held_carts_for_the_store_newest_first(owner, cashier, manager, biscuits, butter):
    customer = add_customer(cashier)
    first = add_line(cashier, new_cart(cashier, customerId=customer["id"]), biscuits, 2)
    second = add_line(manager, new_cart(manager), butter, 1)
    open_cart = add_line(cashier, new_cart(cashier), biscuits)
    cashier.post(f"/api/carts/{first['id']}/hold", json={})
    manager.post(f"/api/carts/{second['id']}/hold", json={"label": "Mr. Rao"})

    response = owner.get("/api/carts?status=Held")

    assert response.status_code == 200
    assert [(c["id"], c["label"], c["customerName"], c["itemCount"], c["grandTotal"], c["createdBy"]) for c in response.json] == [
        (second["id"], "Mr. Rao", None, 1, 58.0, "Priya Patel"),
        (first["id"], None, "Sunita Kulkarni", 2, 20.0, "Amit Kumar"),
    ]
    assert set(response.json[0]) == {"id", "status", "label", "customerName", "itemCount", "grandTotal", "createdBy", "heldAtUtc", "updatedAtUtc"}
    assert all(c["status"] == "Held" and c["heldAtUtc"] for c in response.json)
    assert open_cart["id"] not in [c["id"] for c in response.json]


def test_my_open_carts(owner, cashier, manager, biscuits):
    mine_old = new_cart(cashier)
    theirs = new_cart(manager)
    mine_new = add_line(cashier, new_cart(cashier), biscuits)
    held = add_line(cashier, new_cart(cashier), biscuits)
    cashier.post(f"/api/carts/{held['id']}/hold", json={})

    response = cashier.get("/api/carts?status=Open&mine=true")

    assert [c["id"] for c in response.json] == [mine_new["id"], mine_old["id"]]
    assert theirs["id"] in [c["id"] for c in manager.get("/api/carts?status=open&mine=true").json]


def test_a_resumed_cart_is_the_resumers(owner, cashier, biscuits):
    cart = add_line(cashier, new_cart(cashier), biscuits)
    cashier.post(f"/api/carts/{cart['id']}/hold", json={})

    owner.post(f"/api/carts/{cart['id']}/resume")

    assert [c["id"] for c in owner.get("/api/carts?status=Open&mine=true").json] == [cart["id"]]
    assert cashier.get("/api/carts?status=Open&mine=true").json == []


def test_without_a_status_the_list_has_open_and_held_carts(cashier, biscuits):
    open_cart = new_cart(cashier)
    held = add_line(cashier, new_cart(cashier), biscuits)
    cashier.post(f"/api/carts/{held['id']}/hold", json={})
    cancelled = new_cart(cashier)
    cashier.delete(f"/api/carts/{cancelled['id']}")

    assert sorted(c["id"] for c in cashier.get("/api/carts").json) == sorted([open_cart["id"], held["id"]])
    assert [c["id"] for c in cashier.get("/api/carts?status=Cancelled").json] == [cancelled["id"]]


@pytest.mark.parametrize("cart_id", ["999", "abc"])
def test_unknown_carts_are_404(cashier, cart_id):
    assert cashier.get(f"/api/carts/{cart_id}").status_code == 404
    assert cashier.delete(f"/api/carts/{cart_id}").status_code == 404
    assert cashier.post(f"/api/carts/{cart_id}/resume").status_code == 404
