import gzip

import pytest

from tests.conftest import PRODUCT, add_product


def test_products_compresses_only_large_pages_for_clients_accepting_gzip(owner):
    for n in range(10):
        add_product(owner, name=f"Product {n}", sku=f"SKU-{n}", barcode=f"89000000000{n:02d}")
    url = "/api/products"
    plain = owner.get(url)
    assert plain.status_code == 200 and "Content-Encoding" not in plain.headers
    assert "Accept-Encoding" in plain.vary
    headers = owner.headers
    compressed = owner.client.get(url, headers={**headers, "Accept-Encoding": "br, gzip"})
    assert compressed.headers["Content-Encoding"] == "gzip"
    assert len(compressed.data) < len(plain.data)
    assert gzip.decompress(compressed.data) == plain.data

    refused = owner.client.get(url, headers={**headers, "Accept-Encoding": "gzip;q=0"})
    assert refused.data == plain.data
    empty = owner.client.get(url + "?search=absent", headers={**headers, "Accept-Encoding": "gzip"})
    assert empty.json["items"] == [] and "Content-Encoding" not in empty.headers


def test_create_a_product_with_opening_stock(owner):
    response = owner.post("/api/products", json=PRODUCT)

    assert response.status_code == 201
    product = response.json
    assert {key: value for key, value in product.items() if key not in ("id", "updatedAtUtc")} == {
        "name": "Parle-G 100 g",
        "sku": "PARLEG-100",
        "barcode": "8901719101038",
        "hsnCode": "1905",
        "gstRate": 18.0,
        "sellingPrice": 10.0,
        "costPrice": 8.4,
        "unit": "pcs",
        "reorderLevel": 10,
        "stockOnHand": 50,
        "isLowStock": False,
        "isActive": True,
    }
    movements = owner.get(f"/api/products/{product['id']}/stock-movements").json
    assert [(m["kind"], m["quantityChange"], m["balanceAfter"], m["reference"], m["userName"]) for m in movements["items"]] == [
        ("Opening", 50, 50, "Opening stock", "Asha Sharma")
    ]


def test_optional_fields_and_defaults(owner):
    product = add_product(owner, barcode=None, hsnCode="", costPrice=None, unit="", reorderLevel=None, openingStock=None)

    assert (product["barcode"], product["hsnCode"], product["costPrice"], product["unit"]) == (None, "", None, "pcs")
    assert (product["reorderLevel"], product["stockOnHand"], product["isLowStock"]) == (0, 0, True)
    # No opening stock, no movement.
    assert owner.get(f"/api/products/{product['id']}/stock-movements").json["totalCount"] == 0


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("name", "", "Product name is required."),
        ("sku", " ", "SKU is required."),
        ("gstRate", 100.01, "Enter a GST rate from 0 to 100%."),
        ("gstRate", 101, "Enter a GST rate from 0 to 100%."),
        ("gstRate", -5, "Enter a GST rate from 0 to 100%."),
        ("gstRate", 5.125, "Enter a GST rate from 0 to 100%."),
        ("gstRate", None, "Enter a GST rate from 0 to 100%."),
        ("gstRate", "eighteen", "Enter a GST rate from 0 to 100%."),
        ("gstRate", True, "Enter a GST rate from 0 to 100%."),
        ("sellingPrice", 0, "Enter a selling price more than ₹0."),
        ("sellingPrice", -5, "Enter a selling price more than ₹0."),
        ("sellingPrice", "free", "Enter a selling price more than ₹0."),
        # Far past the limit: refused like any price over it, not a decimal error (500) while rounding it.
        ("sellingPrice", 1e30, "Enter a selling price more than ₹0."),
        ("costPrice", -1, "The cost price must be ₹0 or more."),
        ("hsnCode", "19A5", "Enter an HSN code of 4 to 8 digits."),
        ("barcode", "890 123", "A barcode can't contain spaces."),
        ("reorderLevel", -1, "The reorder level must be a whole number, 0 or more."),
        ("openingStock", 2.5, "Opening stock must be a whole number, 0 or more."),
        ("unit", "x" * 17, "Unit must be 16 characters or fewer."),
    ],
)
def test_product_validation(owner, field, value, detail):
    response = owner.post("/api/products", json={**PRODUCT, field: value})

    assert (response.status_code, response.json["detail"]) == (400, detail)


# No fixed list of slabs: the client suggests 0, 5, 18 and 40, and any rate up to 100% with 2 decimals is accepted.
@pytest.mark.parametrize("rate", [0, 5, 18, 40, 12, 28, 3, 0.25, 12.5, 100, "18", 18.0])
def test_any_gst_rate_from_0_to_100_is_accepted(owner, rate):
    assert add_product(owner, gstRate=rate)["gstRate"] == float(rate)


def test_editing_a_product_checks_its_gst_rate_too(owner):
    product = add_product(owner)
    body = {key: value for key, value in PRODUCT.items() if key != "openingStock"}

    changed = owner.put(f"/api/products/{product['id']}", json={**body, "gstRate": 40})
    refused = owner.put(f"/api/products/{product['id']}", json={**body, "gstRate": 150})

    assert (changed.status_code, changed.json["gstRate"]) == (200, 40.0)
    assert (refused.status_code, refused.json["detail"]) == (400, "Enter a GST rate from 0 to 100%.")
    assert owner.get(f"/api/products/{product['id']}").json["gstRate"] == 40.0


def test_prices_are_rounded_to_the_paisa(owner):
    assert add_product(owner, sellingPrice=10.005, costPrice=8.333)["sellingPrice"] == 10.01


def test_sku_and_barcode_are_unique_in_the_store(owner):
    add_product(owner)

    same_sku = owner.post("/api/products", json={**PRODUCT, "sku": "parleg-100", "barcode": "8900000000017"})
    same_barcode = owner.post("/api/products", json={**PRODUCT, "sku": "OTHER"})

    assert (same_sku.status_code, same_sku.json["detail"]) == (409, "Another product already has the SKU parleg-100.")
    assert (same_barcode.status_code, same_barcode.json["detail"]) == (409, "Another product already has the barcode 8901719101038.")


def test_products_without_a_barcode_dont_collide(owner):
    add_product(owner, sku="A", barcode=None)

    assert owner.post("/api/products", json={**PRODUCT, "sku": "B", "barcode": None}).status_code == 201


def test_another_store_can_use_the_same_sku_and_barcode(owner, make_store):
    add_product(owner)
    other = make_store(email="ravi@another.example")

    assert other.post("/api/products", json=PRODUCT).status_code == 201


def test_a_lost_race_for_the_same_sku_is_409(owner, monkeypatch):
    add_product(owner)
    monkeypatch.setattr("sales_service.products.service.check_unique", lambda *args, **kwargs: None)

    response = owner.post("/api/products", json={**PRODUCT, "barcode": "8900000000017"})

    assert (response.status_code, response.json["detail"]) == (409, "Another product already has that SKU or barcode.")


def test_update_a_product(owner):
    product = add_product(owner)
    body = {**PRODUCT, "name": "Parle-G Gold 100 g", "sellingPrice": 12, "isActive": False}
    del body["openingStock"]

    response = owner.put(f"/api/products/{product['id']}", json=body)

    assert response.status_code == 200
    assert (response.json["name"], response.json["sellingPrice"], response.json["isActive"]) == ("Parle-G Gold 100 g", 12.0, False)
    # Stock changes only through movements.
    assert response.json["stockOnHand"] == 50


def test_update_ignores_opening_stock_and_keeps_its_own_sku(owner):
    product = add_product(owner)

    response = owner.put(f"/api/products/{product['id']}", json={**PRODUCT, "openingStock": 999})

    assert (response.status_code, response.json["stockOnHand"], response.json["isActive"]) == (200, 50, True)


def test_update_refuses_another_products_sku(owner):
    add_product(owner)
    other = add_product(owner, sku="OTHER", barcode="8900000000017")

    response = owner.put(f"/api/products/{other['id']}", json={**PRODUCT, "barcode": "8900000000017"})

    assert response.status_code == 409


def test_get_a_product(cashier, owner):
    product = add_product(owner)

    assert cashier.get(f"/api/products/{product['id']}").json == product


@pytest.mark.parametrize("product_id", ["999", "x", "-1"])
def test_unknown_products_are_404(owner, product_id):
    response = owner.get(f"/api/products/{product_id}")

    assert (response.status_code, response.json["detail"]) == (404, "The product could not be found.")


# Search and lookup


@pytest.fixture
def catalogue(owner):
    return {
        "parle": add_product(owner, name="Parle-G 100 g", sku="SNK-PARLEG", barcode="8901000000011"),
        "monaco": add_product(owner, name="Parle Monaco 75 g", sku="SNK-MONACO", barcode="8901000000028"),
        "salt": add_product(owner, name="Tata Salt 1 kg", sku="PARLE", barcode="8901000000035", gstRate=0, reorderLevel=5, openingStock=3),
        "old": add_product(owner, name="Parle Old Pack", sku="SNK-OLD", barcode="8901000000042"),
    }


def _names(response):
    return [product["name"] for product in response.json["items"]]


def test_list_by_name_hiding_inactive(owner, catalogue):
    owner.put(f"/api/products/{catalogue['old']['id']}", json={**PRODUCT, "name": "Parle Old Pack", "sku": "SNK-OLD", "barcode": "8901000000042", "isActive": False})

    assert _names(owner.get("/api/products")) == ["Parle Monaco 75 g", "Parle-G 100 g", "Tata Salt 1 kg"]
    assert _names(owner.get("/api/products?includeInactive=true")) == ["Parle Monaco 75 g", "Parle Old Pack", "Parle-G 100 g", "Tata Salt 1 kg"]


def test_search_puts_an_exact_sku_or_barcode_first(owner, catalogue):
    # "parle" is the salt's SKU exactly (any case), and in three names.
    assert _names(owner.get("/api/products?search=parle")) == ["Tata Salt 1 kg", "Parle Monaco 75 g", "Parle Old Pack", "Parle-G 100 g"]
    assert _names(owner.get("/api/products?search=8901000000028")) == ["Parle Monaco 75 g"]
    assert _names(owner.get("/api/products?search=monaco")) == ["Parle Monaco 75 g"]
    assert _names(owner.get("/api/products?search=snk-")) == ["Parle Monaco 75 g", "Parle Old Pack", "Parle-G 100 g"]
    # A partial barcode is not a match.
    assert _names(owner.get("/api/products?search=89010000")) == []


def test_search_takes_wildcards_literally(owner, catalogue):
    assert _names(owner.get("/api/products?search=%25")) == []
    assert _names(owner.get("/api/products?search=_")) == []


def test_low_stock_filter(owner, catalogue):
    response = owner.get("/api/products?lowStock=true")

    assert _names(response) == ["Tata Salt 1 kg"]
    assert response.json["items"][0]["isLowStock"] is True


def test_paging(owner, catalogue):
    response = owner.get("/api/products?page=2&pageSize=3")

    assert (response.json["page"], response.json["pageSize"], response.json["totalCount"]) == (2, 3, 4)
    assert _names(response) == ["Tata Salt 1 kg"]


@pytest.mark.parametrize("path", ["/api/products", "/api/customers", "/api/invoices", "stock-movements"])
def test_a_page_far_past_the_end_is_empty_not_an_error(owner, catalogue, path):
    """page is taken as at most 1,000,000: page=10**20 would be an offset the database can't take (a 500)."""
    if path == "stock-movements":
        product_id = owner.get("/api/products").json["items"][0]["id"]
        path = f"/api/products/{product_id}/stock-movements"

    response = owner.get(f"{path}?page={10**20}&pageSize=100")

    assert response.status_code == 200, response.json
    assert (response.json["items"], response.json["page"]) == ([], 1_000_000)


def test_lookup_by_barcode_or_sku(cashier, catalogue):
    assert cashier.get("/api/products/lookup?code=8901000000011").json["name"] == "Parle-G 100 g"
    assert cashier.get("/api/products/lookup?code=snk-monaco").json["name"] == "Parle Monaco 75 g"
    assert cashier.get("/api/products/lookup?code=%208901000000035%20").json["name"] == "Tata Salt 1 kg"


def test_lookup_prefers_a_barcode_over_a_sku(owner):
    add_product(owner, name="By SKU", sku="8901000000011", barcode=None)
    add_product(owner, name="By barcode", sku="REAL", barcode="8901000000011")

    assert owner.get("/api/products/lookup?code=8901000000011").json["name"] == "By barcode"


def test_lookup_misses(owner, catalogue):
    owner.put(f"/api/products/{catalogue['old']['id']}", json={**PRODUCT, "name": "Parle Old Pack", "sku": "SNK-OLD", "barcode": "8901000000042", "isActive": False})

    missing = owner.get("/api/products/lookup?code=8909999999999")
    inactive = owner.get("/api/products/lookup?code=8901000000042")
    partial = owner.get("/api/products/lookup?code=SNK")
    empty = owner.get("/api/products/lookup?code=")

    assert (missing.status_code, missing.json["detail"]) == (404, "No product has the barcode or SKU 8909999999999.")
    assert inactive.status_code == 404
    assert partial.status_code == 404
    assert (empty.status_code, empty.json["detail"]) == (400, "Enter a barcode or SKU.")


# Stock


def test_adjust_stock(owner):
    product = add_product(owner)

    response = owner.post(f"/api/products/{product['id']}/stock-adjustments", json={"quantityChange": -5, "reason": "Damaged in storage"})

    assert (response.status_code, response.json["stockOnHand"]) == (200, 45)
    latest = owner.get(f"/api/products/{product['id']}/stock-movements").json["items"][0]
    assert (latest["kind"], latest["quantityChange"], latest["balanceAfter"], latest["note"]) == ("Adjustment", -5, 45, "Damaged in storage")


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"quantityChange": 0, "reason": "x"}, 400, "Enter a quantity change other than 0."),
        ({"quantityChange": "3", "reason": "x"}, 400, "Enter a quantity change other than 0."),
        ({"quantityChange": 3, "reason": " "}, 400, "Give a reason for the adjustment."),
        ({"quantityChange": 3, "reason": "x" * 201}, 400, "The reason must be 200 characters or fewer."),
        ({"quantityChange": -51, "reason": "Count"}, 409, "Stock can't go below zero: there are only 50 pcs of Parle-G 100 g in stock."),
    ],
)
def test_adjustment_refusals(owner, body, status, detail):
    product = add_product(owner)

    response = owner.post(f"/api/products/{product['id']}/stock-adjustments", json=body)

    assert (response.status_code, response.json["detail"]) == (status, detail)
    assert owner.get(f"/api/products/{product['id']}").json["stockOnHand"] == 50


def test_an_adjustment_can_take_stock_to_exactly_zero(owner):
    product = add_product(owner)

    assert owner.post(f"/api/products/{product['id']}/stock-adjustments", json={"quantityChange": -50, "reason": "Expired"}).json["stockOnHand"] == 0


def test_movements_are_newest_first_and_paged(owner):
    product = add_product(owner)
    for change in (1, 2, 3):
        owner.post(f"/api/products/{product['id']}/stock-adjustments", json={"quantityChange": change, "reason": f"Recount {change}"})

    first = owner.get(f"/api/products/{product['id']}/stock-movements?pageSize=2").json
    second = owner.get(f"/api/products/{product['id']}/stock-movements?pageSize=2&page=2").json

    assert first["totalCount"] == 4
    assert [m["quantityChange"] for m in first["items"] + second["items"]] == [3, 2, 1, 50]
    assert [m["balanceAfter"] for m in first["items"] + second["items"]] == [56, 53, 51, 50]


def test_receive_stock_by_hand(owner):
    biscuits = add_product(owner)
    salt = add_product(owner, name="Tata Salt 1 kg", sku="SALT", barcode=None, costPrice=None, openingStock=0)

    response = owner.post(
        "/api/stock-receipts",
        json={
            "reference": "Bill 7781",
            "note": "Wholesale market",
            "lines": [{"productId": biscuits["id"], "quantity": 24}, {"productId": salt["id"], "quantity": 10, "unitCost": 22.5}],
        },
    )

    assert response.status_code == 201
    receipt = response.json
    assert receipt["reference"] == "Bill 7781" and receipt["receivedAtUtc"].endswith("Z")
    assert receipt["lines"] == [
        {"productId": biscuits["id"], "productName": "Parle-G 100 g", "quantity": 24, "stockOnHand": 74},
        {"productId": salt["id"], "productName": "Tata Salt 1 kg", "quantity": 10, "stockOnHand": 10},
    ]
    # unitCost sets the cost price; without it the cost price stays.
    assert owner.get(f"/api/products/{salt['id']}").json["costPrice"] == 22.5
    assert owner.get(f"/api/products/{biscuits['id']}").json["costPrice"] == 8.4
    movement = owner.get(f"/api/products/{salt['id']}/stock-movements").json["items"][0]
    assert (movement["kind"], movement["quantityChange"], movement["reference"], movement["note"]) == ("Received", 10, "Bill 7781", "Wholesale market")


@pytest.mark.parametrize(
    ("lines", "status", "detail"),
    [
        ([], 400, "Add at least one product to receive."),
        ([{"productId": "1", "quantity": 0}], 400, "Enter a quantity of 1 or more for each product."),
        ([{"productId": "1", "quantity": 2, "unitCost": -1}], 400, "The unit cost must be ₹0 or more."),
        ([{"productId": "999", "quantity": 2}], 404, "The product could not be found."),
        ([{"productId": "1", "quantity": 2}, {"productId": "nope", "quantity": 1}], 404, "The product could not be found."),
    ],
)
def test_receipt_refusals_change_nothing(owner, lines, status, detail):
    product = add_product(owner)

    response = owner.post("/api/stock-receipts", json={"reference": "R1", "lines": lines})

    assert (response.status_code, response.json["detail"]) == (status, detail)
    assert owner.get(f"/api/products/{product['id']}").json["stockOnHand"] == 50
