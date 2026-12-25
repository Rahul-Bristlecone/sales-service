"""
Receiving stock from invoices accepted in the Retailer Portal (DESIGN.md 3.8), against the stand-in supplier and
retailer tables.
"""

from datetime import UTC, datetime, timedelta
from itertools import count
from types import SimpleNamespace

import pytest

from sales_service import retailer_link
from sales_service.retailer_link import RetailerAccount
from tests.conftest import add_product, selects, statements

RETAILER_ID = 42
OTHER_RETAILER_ID = 7
NOT_LINKED = "Link the store to its Retailer Portal account first."
NO_LOCATION = "Choose the store's Retailer Portal delivery location first."
ALREADY_RECEIVED = "This invoice has already been received."
_order_ids = count(1000)


@pytest.fixture
def link(monkeypatch):
    """Links a store to Retailer Portal account 42 (or another id)."""
    monkeypatch.setattr(
        retailer_link,
        "verify_account",
        lambda base_url, email, password, timeout=10: RetailerAccount(int(password), f"RTL-{int(password):06d}", "Sharma Kirana Store"),
    )

    def _link(owner, retailer_id=RETAILER_ID):
        response = owner.post("/api/store/retailer-link", json={"email": "asha@kirana.example", "password": str(retailer_id)})
        assert response.status_code == 200, response.json

    return _link


def choose_location(owner, location_type, location_id=None):
    response = owner.put(
        "/api/store/retailer-link/delivery-location",
        json={"type": location_type, "locationId": str(location_id) if location_id else None},
    )
    assert response.status_code == 200, response.json
    return response.json


@pytest.fixture
def shop(owner, supplier, retailer, link):
    """
    A store linked to Retailer Portal account 42 and receiving the deliveries to its store location "MG Road Store",
    with two products; and a supplier with four products.
    """
    link(owner)
    retailer.add_retailer(RETAILER_ID)
    retailer.add_retailer(OTHER_RETAILER_ID, "Another Retailer")
    location = retailer.add_location(RETAILER_ID, "MG Road Store")
    choose_location(owner, "Store", location)

    class Shop:
        location_id = location
        portal = retailer
        biscuits = add_product(owner, name="Parle-G 100 g", sku="SNK-PARLEG", barcode="8901719101038", costPrice=8.0, openingStock=10)
        salt = add_product(owner, name="Tata Salt 1 kg", sku="ABC-SALT", barcode=None, gstRate=0, sellingPrice=28, costPrice=None, openingStock=5)
        supplier_id = supplier.add_supplier("ABC Wholesale")
        # Matches the store's biscuits by barcode, its salt by SKU, and nothing at all.
        sup_biscuits = supplier.add_product(supplier_id, "ABC-PG100", "Parle G Biscuit 100g (carton)", barcode="8901719101038")
        sup_salt = supplier.add_product(supplier_id, "abc-salt", "Tata Salt 1kg")
        sup_ghee = supplier.add_product(supplier_id, "ABC-GHEE1L", "Amul Pure Ghee 1L", barcode="8901262010016")
        sup_tea = supplier.add_product(supplier_id, "ABC-TEA500", "Tata Tea Premium 500g")

    return Shop


_TO_THE_SHOP = object()


def _invoice(supplier, shop, *lines, retailer_id=RETAILER_ID, days_ago=0, delivered=_TO_THE_SHOP, **kwargs):
    """
    An invoice for a new order. delivered: (location type, location id) recorded in order_deliveries; by default the
    shop's store location; None records nothing (an order placed before delivery locations existed).
    """
    order_id = next(_order_ids)
    if delivered is _TO_THE_SHOP:
        delivered = ("Store", shop.location_id)
    if delivered is not None:
        location_type, location_id = delivered
        shop.portal.deliver(order_id, retailer_id, location_id, location_type)
    return supplier.add_invoice(
        shop.supplier_id,
        retailer_id,
        list(lines),
        invoice_date=datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days_ago),
        order_id=order_id,
        **kwargs,
    )


def _receive_line(user, invoice_id, line_id, quantity, product_id):
    return user.post(
        f"/api/purchase-invoices/{invoice_id}/receive",
        json={"lines": [{"lineId": str(line_id), "quantity": quantity, "productId": product_id}]},
    )


NEW_GHEE = {
    "name": "Amul Pure Ghee 1 L",
    "sku": "DRY-GHEE-1L",
    "barcode": "8901262010016",
    "hsnCode": "0405",
    "gstRate": 5,
    "sellingPrice": 650,
    "unit": "pcs",
    "reorderLevel": 3,
}


def test_nothing_without_a_link(owner, manager):
    for user in (owner, manager):
        assert user.get("/api/purchase-invoices").json["detail"] == NOT_LINKED
        assert user.get("/api/purchase-invoices/1").status_code == 409
        assert user.post("/api/purchase-invoices/1/receive", json={"lines": []}).status_code == 409


def test_lists_the_linked_retailers_accepted_invoices_newest_first(manager, supplier, shop):
    older = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_salt, 10, "22.00"), days_ago=3, number="ABC-INV-1001")
    newer = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), days_ago=1, number="ABC-INV-1002")
    _invoice(supplier, shop, (shop.sup_tea, 1, "230.00"), status="Invoice Sent")
    _invoice(supplier, shop, (shop.sup_tea, 1, "230.00"), status="Draft")
    _invoice(supplier, shop, (shop.sup_tea, 1, "230.00"), status="Rejected")
    _invoice(supplier, shop, (shop.sup_tea, 1, "230.00"), retailer_id=OTHER_RETAILER_ID)

    response = manager.get("/api/purchase-invoices?received=false")

    assert response.status_code == 200
    assert [i["supplierInvoiceId"] for i in response.json] == [str(newer), str(older)]
    summary = response.json[1]
    assert set(summary) == {
        "supplierInvoiceId", "invoiceNumber", "supplierName", "invoiceDate", "grandTotal", "lineCount", "receivedAtUtc",
        "status", "quantityInvoiced", "quantityToReceive", "canReceiveAll",
    }
    assert (summary["invoiceNumber"], summary["supplierName"], summary["lineCount"], summary["receivedAtUtc"]) == (
        "ABC-INV-1001", "ABC Wholesale", 2, None,
    )
    assert (summary["status"], summary["quantityInvoiced"], summary["quantityToReceive"]) == ("NotReceived", 34, 34)
    # Biscuits match by barcode and salt by SKU, so the older one can be received as it is; tea matches nothing.
    assert [i["canReceiveAll"] for i in response.json] == [False, True]
    # 24 x 8.10 + 10 x 22.00 = 414.40, plus 18% = 488.99
    assert summary["grandTotal"] == 488.99
    assert summary["invoiceDate"].endswith("Z")
    # received=false is the default.
    assert manager.get("/api/purchase-invoices").json == response.json


def test_detail_suggests_products(manager, owner, supplier, shop):
    invoice_id = _invoice(
        supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_salt, 10, "22.00"), (shop.sup_ghee, 2, "560.00"), number="ABC-INV-1001"
    )

    response = manager.get(f"/api/purchase-invoices/{invoice_id}")

    assert response.status_code == 200
    invoice = response.json
    assert set(invoice) == {"supplierInvoiceId", "invoiceNumber", "supplierName", "invoiceDate", "grandTotal", "receivedAtUtc", "status", "lines"}
    assert (invoice["invoiceNumber"], invoice["supplierName"], invoice["receivedAtUtc"], invoice["status"]) == (
        "ABC-INV-1001", "ABC Wholesale", None, "NotReceived",
    )
    line_ids = supplier.line_ids(invoice_id)
    nothing_yet = {"receivedQuantity": 0, "closedQuantity": 0, "closeReason": None, "closeNote": None}
    assert invoice["lines"] == [
        {
            "lineId": str(line_ids[0]), "supplierProductId": str(shop.sup_biscuits), "productCode": "ABC-PG100",
            "productName": "Parle G Biscuit 100g (carton)", "barcode": "8901719101038", "quantity": 24, "unitPrice": 8.1,
            **nothing_yet, "quantityToReceive": 24,
            # By barcode.
            "suggestedProduct": {"id": shop.biscuits["id"], "name": "Parle-G 100 g", "sku": "SNK-PARLEG"},
        },
        {
            "lineId": str(line_ids[1]), "supplierProductId": str(shop.sup_salt), "productCode": "abc-salt",
            "productName": "Tata Salt 1kg", "barcode": None, "quantity": 10, "unitPrice": 22.0,
            **nothing_yet, "quantityToReceive": 10,
            # By SKU = product code, in any case.
            "suggestedProduct": {"id": shop.salt["id"], "name": "Tata Salt 1 kg", "sku": "ABC-SALT"},
        },
        {
            "lineId": str(line_ids[2]), "supplierProductId": str(shop.sup_ghee), "productCode": "ABC-GHEE1L",
            "productName": "Amul Pure Ghee 1L", "barcode": "8901262010016", "quantity": 2, "unitPrice": 560.0,
            **nothing_yet, "quantityToReceive": 2,
            "suggestedProduct": None,
        },
    ]


def test_receiving_an_invoice(manager, owner, supplier, shop):
    invoice_id = _invoice(
        supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_salt, 10, "22.00"), (shop.sup_ghee, 2, "560.00"), (shop.sup_tea, 6, "230.00"),
        number="ABC-INV-1001",
    )
    biscuits_line, salt_line, ghee_line, tea_line = supplier.line_ids(invoice_id)

    response = manager.post(
        f"/api/purchase-invoices/{invoice_id}/receive",
        json={
            "lines": [
                {"lineId": str(biscuits_line), "quantity": 24, "productId": shop.biscuits["id"]},
                # Fewer than invoiced: some arrived damaged.
                {"lineId": str(salt_line), "quantity": 8, "productId": shop.salt["id"]},
                {"lineId": str(ghee_line), "quantity": 2, "newProduct": NEW_GHEE},
                # The tea line is left out: not received.
            ]
        },
    )

    assert response.status_code == 201
    receipt = response.json
    assert receipt["reference"] == "ABC-INV-1001" and receipt["receivedAtUtc"].endswith("Z")
    ghee_id = receipt["lines"][2]["productId"]
    assert receipt["lines"] == [
        {"productId": shop.biscuits["id"], "productName": "Parle-G 100 g", "quantity": 24, "stockOnHand": 34},
        {"productId": shop.salt["id"], "productName": "Tata Salt 1 kg", "quantity": 8, "stockOnHand": 13},
        {"productId": ghee_id, "productName": "Amul Pure Ghee 1 L", "quantity": 2, "stockOnHand": 2},
    ]

    # Cost prices are the invoice's unit prices; the new product is as entered.
    biscuits = owner.get(f"/api/products/{shop.biscuits['id']}").json
    ghee = owner.get(f"/api/products/{ghee_id}").json
    assert (biscuits["costPrice"], owner.get(f"/api/products/{shop.salt['id']}").json["costPrice"]) == (8.1, 22.0)
    assert {key: ghee[key] for key in ("name", "sku", "barcode", "hsnCode", "gstRate", "sellingPrice", "costPrice", "unit", "reorderLevel", "stockOnHand", "isActive")} == {
        "name": "Amul Pure Ghee 1 L", "sku": "DRY-GHEE-1L", "barcode": "8901262010016", "hsnCode": "0405", "gstRate": 5.0,
        "sellingPrice": 650.0, "costPrice": 560.0, "unit": "pcs", "reorderLevel": 3, "stockOnHand": 2, "isActive": True,
    }
    movement = owner.get(f"/api/products/{shop.biscuits['id']}/stock-movements").json["items"][0]
    assert (movement["kind"], movement["quantityChange"], movement["balanceAfter"], movement["reference"], movement["note"], movement["userName"]) == (
        "ReceivedFromInvoice", 24, 34, "ABC-INV-1001", "From ABC Wholesale", "Priya Patel",
    )
    assert [m["kind"] for m in owner.get(f"/api/products/{ghee_id}/stock-movements").json["items"]] == ["ReceivedFromInvoice"]

    # Partly received: 2 salt and the 6 tea are still to receive, so it stays in the list to receive.
    (listed,) = manager.get("/api/purchase-invoices").json
    assert (listed["supplierInvoiceId"], listed["status"], listed["quantityInvoiced"], listed["quantityToReceive"]) == (
        str(invoice_id), "PartlyReceived", 42, 8,
    )
    assert listed["receivedAtUtc"] is not None
    assert manager.get("/api/purchase-invoices?received=true").json == []
    detail = manager.get(f"/api/purchase-invoices/{invoice_id}").json
    assert detail["status"] == "PartlyReceived"
    assert [(l["receivedQuantity"], l["closedQuantity"], l["quantityToReceive"]) for l in detail["lines"]] == [(24, 0, 0), (8, 0, 2), (2, 0, 0), (0, 0, 6)]
    again = manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": [{"lineId": str(biscuits_line), "quantity": 1, "productId": shop.biscuits["id"]}]})
    assert (again.status_code, again.json["detail"]) == (409, "Nothing is left to receive of Parle G Biscuit 100g (carton).")


def test_links_are_remembered_for_the_next_invoice(manager, owner, supplier, shop):
    first = _invoice(supplier, shop, (shop.sup_ghee, 2, "560.00"), (shop.sup_tea, 6, "230.00"))
    ghee_line, tea_line = supplier.line_ids(first)
    receipt = manager.post(
        f"/api/purchase-invoices/{first}/receive",
        json={
            "lines": [
                {"lineId": str(ghee_line), "quantity": 2, "newProduct": NEW_GHEE},
                # Tea goes into the biscuits product (a deliberate odd choice): the link wins over any other match.
                {"lineId": str(tea_line), "quantity": 1, "productId": shop.biscuits["id"]},
            ]
        },
    ).json
    second = _invoice(supplier, shop, (shop.sup_ghee, 1, "565.00"), (shop.sup_tea, 2, "232.00"))

    lines = manager.get(f"/api/purchase-invoices/{second}").json["lines"]

    assert [l["suggestedProduct"]["id"] for l in lines] == [receipt["lines"][0]["productId"], shop.biscuits["id"]]


def test_a_link_beats_a_barcode_match(manager, owner, supplier, shop):
    other = add_product(owner, name="Biscuits (loose)", sku="LOOSE", barcode=None)
    first = _invoice(supplier, shop, (shop.sup_biscuits, 5, "8.10"))
    manager.post(f"/api/purchase-invoices/{first}/receive", json={"lines": [{"lineId": str(supplier.line_ids(first)[0]), "quantity": 5, "productId": other["id"]}]})
    second = _invoice(supplier, shop, (shop.sup_biscuits, 5, "8.10"))

    assert manager.get(f"/api/purchase-invoices/{second}").json["lines"][0]["suggestedProduct"]["id"] == other["id"]


@pytest.mark.parametrize(
    ("entry", "status", "detail"),
    [
        ({"lineId": "LINE", "quantity": 25, "productId": "BISCUITS"}, 400, "Receive between 1 and 24 of Parle G Biscuit 100g (carton)."),
        ({"lineId": "LINE", "quantity": 0, "productId": "BISCUITS"}, 400, "Receive between 1 and 24 of Parle G Biscuit 100g (carton)."),
        ({"lineId": "LINE", "quantity": 1}, 400, "Choose a product for Parle G Biscuit 100g (carton), or create a new one."),
        ({"lineId": "LINE", "quantity": 1, "productId": "BISCUITS", "newProduct": NEW_GHEE}, 400, "Choose a product for Parle G Biscuit 100g (carton), or create a new one."),
        ({"lineId": "999999", "quantity": 1, "productId": "BISCUITS"}, 400, "A line you chose isn't on this invoice."),
        ({"lineId": "LINE", "quantity": 1, "productId": "999"}, 404, "The product could not be found."),
        ({"lineId": "LINE", "quantity": 1, "newProduct": {**NEW_GHEE, "sku": "snk-parleg"}}, 409, "Another product already has the SKU snk-parleg."),
        ({"lineId": "LINE", "quantity": 1, "newProduct": {**NEW_GHEE, "barcode": "8901719101038"}}, 409, "Another product already has the barcode 8901719101038."),
        ({"lineId": "LINE", "quantity": 1, "newProduct": {**NEW_GHEE, "gstRate": 101}}, 400, "Enter a GST rate from 0 to 100%."),
        ({"lineId": "LINE", "quantity": 1, "newProduct": {**NEW_GHEE, "gstRate": 5.125}}, 400, "Enter a GST rate from 0 to 100%."),
    ],
)
def test_receive_refusals_change_nothing(manager, owner, supplier, shop, entry, status, detail):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"))
    (line_id,) = supplier.line_ids(invoice_id)
    entry = {key: str(line_id) if value == "LINE" else shop.biscuits["id"] if value == "BISCUITS" else value for key, value in entry.items()}

    response = manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": [entry]})

    assert (response.status_code, response.json["detail"]) == (status, detail)
    assert owner.get(f"/api/products/{shop.biscuits['id']}").json["stockOnHand"] == 10
    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices").json] == [str(invoice_id)]
    assert owner.get("/api/products?search=Ghee").json["totalCount"] == 0


@pytest.mark.parametrize("rate", [40, 3, 0.25])
def test_a_new_product_can_have_any_gst_rate(manager, owner, supplier, shop, rate):
    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    (line_id,) = supplier.line_ids(invoice_id)

    receipt = manager.post(
        f"/api/purchase-invoices/{invoice_id}/receive",
        json={"lines": [{"lineId": str(line_id), "quantity": 6, "newProduct": {**NEW_GHEE, "gstRate": rate}}]},
    )

    assert receipt.status_code == 201, receipt.json
    assert owner.get(f"/api/products/{receipt.json['lines'][0]['productId']}").json["gstRate"] == rate


def test_receive_needs_lines_and_no_repeats(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"))
    (line_id,) = supplier.line_ids(invoice_id)
    entry = {"lineId": str(line_id), "quantity": 1, "productId": shop.biscuits["id"]}

    empty = manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": []})
    repeated = manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": [entry, entry]})

    assert (empty.status_code, empty.json["detail"]) == (400, "Choose at least one line to receive.")
    assert (repeated.status_code, repeated.json["detail"]) == (400, "Parle G Biscuit 100g (carton) is listed more than once.")


def test_two_new_products_cant_share_a_sku(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_ghee, 2, "560.00"), (shop.sup_tea, 6, "230.00"))
    ghee_line, tea_line = supplier.line_ids(invoice_id)

    response = manager.post(
        f"/api/purchase-invoices/{invoice_id}/receive",
        json={"lines": [
            {"lineId": str(ghee_line), "quantity": 2, "newProduct": NEW_GHEE},
            {"lineId": str(tea_line), "quantity": 6, "newProduct": {**NEW_GHEE, "name": "Tata Tea", "barcode": None}},
        ]},
    )

    assert (response.status_code, response.json["detail"]) == (409, "Another product already has the SKU DRY-GHEE-1L.")


def test_a_sku_the_checks_miss_is_still_a_409_and_receives_nothing(owner, manager, supplier, shop):
    """
    The unique index on the store's SKUs is the last word: when it refuses a new product the checks let through (as
    when another till saves the same SKU a moment after they ran), the answer is the 409 Add Product gives, not a 500,
    and nothing is received. SQLite's lower() folds only A to Z, so a SKU with É gets past the checks here.
    """
    add_product(owner, name="Chocolate Éclair", sku="ÉCLAIR-1", barcode=None, openingStock=0)
    invoice_id = _invoice(supplier, shop, (shop.sup_ghee, 2, "560.00"))
    [line_id] = supplier.line_ids(invoice_id)

    response = manager.post(
        f"/api/purchase-invoices/{invoice_id}/receive",
        json={"lines": [{"lineId": str(line_id), "quantity": 2, "newProduct": {**NEW_GHEE, "sku": "ÉCLAIR-1"}}]},
    )

    assert response.status_code == 409, response.json
    assert response.json["title"] == "Stock not received"
    assert manager.get(f"/api/purchase-invoices/{invoice_id}").json["status"] == "NotReceived"


def test_two_new_products_cant_share_a_barcode_and_the_sku_is_checked_first(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_ghee, 2, "560.00"), (shop.sup_tea, 6, "230.00"))
    ghee_line, tea_line = supplier.line_ids(invoice_id)

    def receive(tea):
        return manager.post(
            f"/api/purchase-invoices/{invoice_id}/receive",
            json={"lines": [
                {"lineId": str(ghee_line), "quantity": 2, "newProduct": NEW_GHEE},
                {"lineId": str(tea_line), "quantity": 6, "newProduct": {**NEW_GHEE, "name": "Tata Tea", **tea}},
            ]},
        )

    # The ghee's barcode.
    same_barcode = receive({"sku": "DRY-TEA-500"})
    # The ghee's SKU, and the barcode of the store's biscuits.
    both = receive({"barcode": "8901719101038"})

    assert (same_barcode.status_code, same_barcode.json["detail"]) == (409, "Another product already has the barcode 8901262010016.")
    assert (both.status_code, both.json["detail"]) == (409, "Another product already has the SKU DRY-GHEE-1L.")


def test_receiving_new_products_reads_the_same_however_many_there_are(app, manager, supplier, shop):
    """Their SKUs and barcodes are checked against the store's products, and their links read, in one go."""
    reads = []
    for products in ([shop.sup_ghee], [shop.sup_tea, shop.sup_biscuits, shop.sup_salt]):
        invoice_id = _invoice(supplier, shop, *[(product, 2, "10.00") for product in products])
        lines = [
            {"lineId": str(line_id), "quantity": 2,
             "newProduct": {**NEW_GHEE, "name": f"New {line_id}", "sku": f"NEW-{line_id}", "barcode": None}}
            for line_id in supplier.line_ids(invoice_id)
        ]
        with statements(app) as seen:
            response = manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": lines})
        assert response.status_code == 201, response.json
        reads.append(len(selects(seen)))

    assert reads[0] == reads[1]


@pytest.mark.parametrize("status", ["Invoice Sent", "Draft", "Rejected"])
def test_only_accepted_invoices_can_be_opened_or_received(manager, supplier, shop, status):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), status=status)

    assert manager.get(f"/api/purchase-invoices/{invoice_id}").status_code == 404
    assert manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": []}).status_code == 404


def test_another_retailers_invoices_are_404(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), retailer_id=OTHER_RETAILER_ID)

    response = manager.get(f"/api/purchase-invoices/{invoice_id}")

    assert (response.status_code, response.json["detail"]) == (404, "The invoice could not be found.")
    assert manager.get("/api/purchase-invoices/abc").status_code == 404


def test_lines_invoiced_at_zero_are_left_out(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_tea, 0, "230.00"))

    assert manager.get("/api/purchase-invoices").json[0]["lineCount"] == 1
    assert [l["productCode"] for l in manager.get(f"/api/purchase-invoices/{invoice_id}").json["lines"]] == ["ABC-PG100"]


def test_another_store_never_sees_this_stores_deliveries(manager, owner, supplier, retailer, shop, make_store, link):
    """A second Sales Hub store on the same Retailer Portal account takes the deliveries to its own location."""
    other_owner = make_store(email="ravi@another.example")
    link(other_owner)
    other_location = retailer.add_location(RETAILER_ID, "Camp Store")
    choose_location(other_owner, "Store", other_location)
    ours = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    theirs = _invoice(supplier, shop, (shop.sup_tea, 2, "230.00"), delivered=("Store", other_location))

    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices").json] == [str(ours)]
    assert [i["supplierInvoiceId"] for i in other_owner.get("/api/purchase-invoices").json] == [str(theirs)]
    assert other_owner.get(f"/api/purchase-invoices/{ours}").status_code == 404
    (line_id,) = supplier.line_ids(ours)
    other_tea = add_product(other_owner, name="Tata Tea", sku="TEA", barcode=None)
    assert _receive_line(other_owner, ours, line_id, 6, other_tea["id"]).status_code == 404


def test_an_invoice_is_received_once_in_total(manager, owner, supplier, shop, make_store, link):
    """After this store receives it, another store taking over the location doesn't get it again."""
    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    (line_id,) = supplier.line_ids(invoice_id)
    assert _receive_line(manager, invoice_id, line_id, 6, shop.biscuits["id"]).status_code == 201
    owner.delete("/api/store/retailer-link")
    other_owner = make_store(email="ravi@another.example")
    link(other_owner)
    choose_location(other_owner, "Store", shop.location_id)
    other_tea = add_product(other_owner, name="Tata Tea", sku="TEA", barcode=None)

    assert other_owner.get("/api/purchase-invoices").json == []
    assert other_owner.get("/api/purchase-invoices?received=true").json == []
    assert other_owner.get("/api/purchase-invoices/waiting-count").json == {"count": 0}
    assert _receive_line(other_owner, invoice_id, line_id, 6, other_tea["id"]).status_code == 404


def test_received_invoices_stay_listed_after_relinking(manager, owner, supplier, shop, link):
    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    (line_id,) = supplier.line_ids(invoice_id)
    manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json={"lines": [{"lineId": str(line_id), "quantity": 6, "productId": shop.biscuits["id"]}]})

    link(owner, retailer_id=OTHER_RETAILER_ID)

    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices?received=true").json] == [str(invoice_id)]
    assert manager.get(f"/api/purchase-invoices/{invoice_id}").status_code == 200
    # Another account's delivery locations: none chosen yet, so nothing is offered.
    assert manager.get("/api/purchase-invoices").json["detail"] == NO_LOCATION


def test_a_lost_race_to_receive_is_409(manager, owner, supplier, shop, monkeypatch):
    """Another till received it after this request checked: the unique constraint decides, and nothing is changed."""
    from sales_service.purchases import service

    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    (line_id,) = supplier.line_ids(invoice_id)
    body = {"lines": [{"lineId": str(line_id), "quantity": 6, "productId": shop.biscuits["id"]}]}
    assert manager.post(f"/api/purchase-invoices/{invoice_id}/receive", json=body).status_code == 201
    original = service._find_invoice
    # What the second till saw before the first committed.
    monkeypatch.setattr(
        service,
        "_find_invoice",
        lambda store, text: SimpleNamespace(**{**original(store, text)._mapping, "received_id": None, "received_at": None, "received_status": None}),
    )
    monkeypatch.setattr(service, "_progress", lambda line_ids: {})

    response = owner.post(f"/api/purchase-invoices/{invoice_id}/receive", json=body)

    assert (response.status_code, response.json["detail"]) == (
        409, "This invoice was just received from another till. Open it again to see what's left to receive.",
    )
    assert owner.get(f"/api/products/{shop.biscuits['id']}").json["stockOnHand"] == 16


def test_a_lost_race_to_receive_the_rest_is_409(manager, owner, supplier, shop, monkeypatch):
    """Two tills receive the rest of a line at once: the second sees, under the invoice's lock, that it's gone."""
    from sales_service.purchases import service

    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    (line_id,) = supplier.line_ids(invoice_id)
    assert _receive_line(manager, invoice_id, line_id, 4, shop.biscuits["id"]).status_code == 201
    assert _receive_line(manager, invoice_id, line_id, 1, shop.biscuits["id"]).status_code == 201
    # The second till read the line before the 1 above was received: 2 left.
    monkeypatch.setattr(service, "_progress", lambda line_ids: {line_id: SimpleNamespace(received_quantity=4, closed_quantity=0)})

    response = _receive_line(owner, invoice_id, line_id, 2, shop.biscuits["id"])

    assert (response.status_code, response.json["detail"]) == (
        409, "Some of Tata Tea Premium 500g was just received from another till. Open the invoice again to see what's left to receive.",
    )
    assert owner.get(f"/api/products/{shop.biscuits['id']}").json["stockOnHand"] == 15


# ---- Delivery locations (DESIGN.md 3.8) ----------------------------------------------------------------------------


def test_nothing_is_offered_until_a_delivery_location_is_chosen(owner, manager, supplier, retailer, link):
    link(owner)

    response = manager.get("/api/purchase-invoices")

    assert (response.status_code, response.json["detail"]) == (409, NO_LOCATION)
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 0}
    # Received invoices still list: there are none.
    assert manager.get("/api/purchase-invoices?received=true").json == []


def test_only_invoices_delivered_to_the_stores_location_are_offered(manager, supplier, retailer, shop):
    warehouse = retailer.add_location(RETAILER_ID, "Bhosari Warehouse", "Warehouse")
    other_store = retailer.add_location(RETAILER_ID, "Camp Store")
    here = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    to_warehouse = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), delivered=("Warehouse", warehouse))
    to_other_store = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), delivered=("Store", other_store))
    to_profile = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), delivered=("Profile", None))
    older_order = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), delivered=None)

    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices").json] == [str(here)]
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 1}
    for invoice_id in (to_warehouse, to_other_store, to_profile, older_order):
        assert manager.get(f"/api/purchase-invoices/{invoice_id}").status_code == 404
        assert manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all").status_code == 404


def test_the_business_address_takes_profile_deliveries_and_older_orders(owner, manager, supplier, retailer, shop):
    """Orders placed before delivery locations existed have no delivery row: they went to the profile address."""
    choose_location(owner, "Profile")
    to_profile = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), days_ago=2, delivered=("Profile", None))
    older_order = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), days_ago=3, delivered=None)
    _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))  # to the store location

    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices").json] == [str(to_profile), str(older_order)]
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 2}


def test_a_deleted_location_is_409_until_another_is_chosen(owner, manager, supplier, retailer, shop):
    _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    retailer.delete_location(shop.location_id)

    response = manager.get("/api/purchase-invoices")

    assert (response.status_code, response.json["detail"]) == (
        409, "MG Road Store is no longer a delivery location in the Retailer Portal. Choose another one in Store › Retailer Portal Link.",
    )
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 0}
    choose_location(owner, "Profile")
    # The deleted location's past orders lost their location, so they aren't offered anywhere.
    assert manager.get("/api/purchase-invoices").json == []


def test_the_waiting_count_follows_receiving(manager, cashier, supplier, shop):
    first = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    _invoice(supplier, shop, (shop.sup_tea, 2, "230.00"))
    _invoice(supplier, shop, (shop.sup_tea, 2, "230.00"), status="Invoice Sent")
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 2}

    (line_id,) = supplier.line_ids(first)
    _receive_line(manager, first, line_id, 6, shop.biscuits["id"])

    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 1}
    assert cashier.get("/api/purchase-invoices/waiting-count").status_code == 403


def test_the_waiting_count_is_zero_without_a_link(owner, manager):
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 0}


# ---- Receive All ---------------------------------------------------------------------------------------------------


def test_can_receive_all_needs_every_line_matched_to_an_active_product(owner, manager, supplier, shop):
    matched = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_salt, 10, "22.00"), days_ago=3)
    unmatched = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_ghee, 2, "560.00"), days_ago=2)
    salt_only = _invoice(supplier, shop, (shop.sup_salt, 4, "22.00"), days_ago=1)
    salt = owner.get(f"/api/products/{shop.salt['id']}").json

    flags = {i["supplierInvoiceId"]: i["canReceiveAll"] for i in manager.get("/api/purchase-invoices").json}
    assert flags == {str(matched): True, str(unmatched): False, str(salt_only): True}

    owner.put(f"/api/products/{salt['id']}", json={**salt, "isActive": False})

    flags = {i["supplierInvoiceId"]: i["canReceiveAll"] for i in manager.get("/api/purchase-invoices").json}
    assert flags == {str(matched): False, str(unmatched): False, str(salt_only): False}


def test_receive_all(manager, owner, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_salt, 10, "22.00"), number="ABC-INV-1001")

    response = manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all")

    assert response.status_code == 201, response.json
    assert response.json["reference"] == "ABC-INV-1001"
    assert response.json["lines"] == [
        {"productId": shop.biscuits["id"], "productName": "Parle-G 100 g", "quantity": 24, "stockOnHand": 34},
        {"productId": shop.salt["id"], "productName": "Tata Salt 1 kg", "quantity": 10, "stockOnHand": 15},
    ]
    assert owner.get(f"/api/products/{shop.salt['id']}").json["costPrice"] == 22.0
    movement = owner.get(f"/api/products/{shop.biscuits['id']}/stock-movements").json["items"][0]
    assert (movement["kind"], movement["reference"], movement["note"]) == ("ReceivedFromInvoice", "ABC-INV-1001", "From ABC Wholesale")
    assert manager.get("/api/purchase-invoices").json == []
    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices?received=true").json] == [str(invoice_id)]
    # The matches are remembered as links, like any receipt.
    second = _invoice(supplier, shop, (shop.sup_salt, 1, "22.00"))
    assert manager.get(f"/api/purchase-invoices/{second}").json["lines"][0]["suggestedProduct"]["id"] == shop.salt["id"]

    again = manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all")
    assert (again.status_code, again.json["detail"]) == (409, ALREADY_RECEIVED)


@pytest.mark.parametrize(
    ("second_line", "deactivate_salt", "detail"),
    [
        ("ghee", False, "Amul Pure Ghee 1L doesn't match a store product yet. Open the invoice to choose one."),
        ("salt", True, "Tata Salt 1 kg is no longer on sale. Open the invoice to choose another product."),
    ],
)
def test_receive_all_refusals_change_nothing(manager, owner, supplier, shop, second_line, deactivate_salt, detail):
    second = shop.sup_ghee if second_line == "ghee" else shop.sup_salt
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (second, 2, "22.00"))
    if deactivate_salt:
        salt = owner.get(f"/api/products/{shop.salt['id']}").json
        owner.put(f"/api/products/{salt['id']}", json={**salt, "isActive": False})

    response = manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all")

    assert (response.status_code, response.json["detail"]) == (409, detail)
    assert owner.get(f"/api/products/{shop.biscuits['id']}").json["stockOnHand"] == 10
    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices").json] == [str(invoice_id)]


def test_receive_all_with_nothing_to_receive(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 0, "230.00"))

    response = manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all")

    assert (response.status_code, response.json["detail"]) == (409, "There's nothing on this invoice to receive.")
    assert manager.get("/api/purchase-invoices").json[0]["canReceiveAll"] is False


def test_the_received_list_counts_each_invoices_lines_and_reads_the_same_however_many(app, manager, supplier, shop):
    """Nothing is left to receive on a finished invoice, so its lines are counted and summed, not read one by one."""
    first = _invoice(
        supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_salt, 10, "22.00"), (shop.sup_tea, 0, "230.00"), days_ago=2
    )
    assert manager.post(f"/api/purchase-invoices/{first}/receive-all").status_code == 201
    with statements(app) as one:
        assert manager.get("/api/purchase-invoices?received=true").status_code == 200

    second = _invoice(supplier, shop, (shop.sup_biscuits, 5, "8.10"), days_ago=1)
    third = _invoice(supplier, shop, (shop.sup_salt, 3, "22.00"), (shop.sup_biscuits, 2, "8.10"))
    for invoice_id in (second, third):
        assert manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all").status_code == 201
    with statements(app) as three:
        response = manager.get("/api/purchase-invoices?received=true")

    # Most recently finished first; the line invoiced at 0 isn't counted.
    assert [
        (i["supplierInvoiceId"], i["status"], i["lineCount"], i["quantityInvoiced"], i["quantityToReceive"], i["canReceiveAll"])
        for i in response.json
    ] == [
        (str(third), "Received", 2, 5, 0, False),
        (str(second), "Received", 1, 5, 0, False),
        (str(first), "Received", 2, 34, 0, False),
    ]
    # The user, the invoices, and their lines counted: no line or receiving progress is read.
    assert len(selects(one)) == len(selects(three)) == 3


def test_the_invoices_to_receive_and_their_badge_read_the_same_however_many(app, owner, manager, supplier, shop):
    """The list (with each line's progress and suggested product) and the waiting count, which the app asks for at most
    once a minute for the menu's badge, run a fixed number of statements: none per invoice, line or product."""

    def costs():
        with statements(app) as listed:
            assert manager.get("/api/purchase-invoices").status_code == 200
        with statements(app) as counted:
            badge = manager.get("/api/purchase-invoices/waiting-count")
        assert badge.status_code == 200
        with statements(app) as locations:
            assert owner.get("/api/store/retailer-link/delivery-locations").status_code == 200
        return len(listed), len(counted), len(locations), badge.json["count"]

    first = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"))
    few = costs()

    _invoice(supplier, shop, (shop.sup_salt, 10, "22.00"), (shop.sup_ghee, 2, "560.00"), (shop.sup_tea, 6, "230.00"))
    _invoice(supplier, shop, (shop.sup_biscuits, 5, "8.10"), (shop.sup_salt, 3, "22.00"), days_ago=1)
    partly = _invoice(supplier, shop, (shop.sup_biscuits, 4, "8.10"), (shop.sup_tea, 2, "230.00"), days_ago=2)
    [biscuit_line, _] = supplier.line_ids(partly)
    receive = {"lines": [{"lineId": str(biscuit_line), "quantity": 2, "productId": shop.biscuits["id"]}]}
    assert manager.post(f"/api/purchase-invoices/{partly}/receive", json=receive).status_code == 201
    assert manager.post(f"/api/purchase-invoices/{first}/receive-all").status_code == 201
    for name in ("Camp Road Store", "Baner Store", "Kothrud Store"):
        shop.portal.add_location(RETAILER_ID, name)
    many = costs()

    # The user; the location check; the invoices; their lines, their progress and the three suggestion reads (links,
    # barcodes, SKUs).
    # The badge: the user, the location check and the count. The owner's delivery locations: the user, the business
    # address and the store locations.
    assert (few[:3], many[:3]) == ((8, 3, 3), (8, 3, 3))
    assert (few[3], many[3]) == (1, 3)


def test_receive_all_takes_what_each_line_has_left(manager, owner, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 24, "8.10"), (shop.sup_ghee, 2, "560.00"))
    biscuits_line, ghee_line = supplier.line_ids(invoice_id)
    # Ghee matches nothing, so Receive All can't take the invoice until the ghee is received as a new product.
    assert manager.get("/api/purchase-invoices").json[0]["canReceiveAll"] is False
    manager.post(
        f"/api/purchase-invoices/{invoice_id}/receive",
        json={"lines": [{"lineId": str(biscuits_line), "quantity": 20, "productId": shop.biscuits["id"]}, {"lineId": str(ghee_line), "quantity": 2, "newProduct": NEW_GHEE}]},
    )
    assert manager.get("/api/purchase-invoices").json[0]["canReceiveAll"] is True

    response = manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all")

    assert response.status_code == 201, response.json
    assert response.json["lines"] == [{"productId": shop.biscuits["id"], "productName": "Parle-G 100 g", "quantity": 4, "stockOnHand": 34}]
    assert manager.get("/api/purchase-invoices").json == []
    assert manager.get(f"/api/purchase-invoices/{invoice_id}").json["status"] == "Received"


# ---- Receiving in parts and closing lines (DESIGN.md 3.8) -----------------------------------------------------------


def test_the_rest_of_a_line_is_received_later_and_never_more_than_invoiced(manager, owner, supplier, shop):
    """Seven bought, five received now: only the other two can be received from the invoice later."""
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 7, "8.10"), number="ABC-INV-7")
    (line_id,) = supplier.line_ids(invoice_id)

    assert _receive_line(manager, invoice_id, line_id, 5, shop.biscuits["id"]).status_code == 201

    (listed,) = manager.get("/api/purchase-invoices").json
    assert (listed["status"], listed["quantityInvoiced"], listed["quantityToReceive"]) == ("PartlyReceived", 7, 2)
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 1}
    too_many = _receive_line(manager, invoice_id, line_id, 3, shop.biscuits["id"])
    assert (too_many.status_code, too_many.json["detail"]) == (400, "Receive between 1 and 2 of Parle G Biscuit 100g (carton).")

    rest = _receive_line(owner, invoice_id, line_id, 2, shop.biscuits["id"])

    assert rest.status_code == 201
    assert rest.json["lines"] == [{"productId": shop.biscuits["id"], "productName": "Parle-G 100 g", "quantity": 2, "stockOnHand": 17}]
    assert manager.get("/api/purchase-invoices").json == []
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 0}
    (received,) = manager.get("/api/purchase-invoices?received=true").json
    assert (received["supplierInvoiceId"], received["status"], received["quantityToReceive"], received["canReceiveAll"]) == (
        str(invoice_id), "Received", 0, False,
    )
    (line,) = manager.get(f"/api/purchase-invoices/{invoice_id}").json["lines"]
    assert (line["receivedQuantity"], line["quantityToReceive"]) == (7, 0)
    # Each part is its own stock movement, with the invoice number.
    movements = owner.get(f"/api/products/{shop.biscuits['id']}/stock-movements").json["items"]
    assert [(m["quantityChange"], m["reference"], m["userName"]) for m in movements[:2]] == [(2, "ABC-INV-7", "Asha Sharma"), (5, "ABC-INV-7", "Priya Patel")]
    again = _receive_line(manager, invoice_id, line_id, 1, shop.biscuits["id"])
    assert (again.status_code, again.json["detail"]) == (409, ALREADY_RECEIVED)
    assert manager.post(f"/api/purchase-invoices/{invoice_id}/receive-all").json["detail"] == ALREADY_RECEIVED


def test_closing_the_rest_of_a_line(manager, owner, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 7, "8.10"), (shop.sup_salt, 10, "22.00"))
    biscuits_line, salt_line = supplier.line_ids(invoice_id)
    _receive_line(manager, invoice_id, biscuits_line, 5, shop.biscuits["id"])

    response = manager.post(
        f"/api/purchase-invoices/{invoice_id}/lines/{biscuits_line}/close", json={"reason": "ShortDelivered", "note": "  Driver had only 5  "}
    )

    assert response.status_code == 200, response.json
    assert response.json["status"] == "PartlyReceived"
    biscuits, salt = response.json["lines"]
    assert (biscuits["receivedQuantity"], biscuits["closedQuantity"], biscuits["quantityToReceive"], biscuits["closeReason"], biscuits["closeNote"]) == (
        5, 2, 0, "ShortDelivered", "Driver had only 5",
    )
    assert (salt["closedQuantity"], salt["quantityToReceive"], salt["closeReason"]) == (0, 10, None)
    # Closing changes no stock.
    assert owner.get(f"/api/products/{shop.biscuits['id']}").json["stockOnHand"] == 15
    assert manager.get("/api/purchase-invoices").json[0]["quantityToReceive"] == 10
    closed_again = manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{biscuits_line}/close", json={"reason": "Damaged"})
    assert (closed_again.status_code, closed_again.json["detail"]) == (409, "Nothing is left to receive of Parle G Biscuit 100g (carton).")
    receive_closed = _receive_line(manager, invoice_id, biscuits_line, 1, shop.biscuits["id"])
    assert (receive_closed.status_code, receive_closed.json["detail"]) == (409, "Nothing is left to receive of Parle G Biscuit 100g (carton).")

    # A line can be closed with nothing received; the last one finishes the invoice.
    last = owner.post(f"/api/purchase-invoices/{invoice_id}/lines/{salt_line}/close", json={"reason": "Damaged"})

    assert (last.json["status"], last.json["lines"][1]["closedQuantity"], last.json["lines"][1]["closeNote"]) == ("Received", 10, None)
    assert owner.get(f"/api/products/{shop.salt['id']}").json["stockOnHand"] == 5
    assert manager.get("/api/purchase-invoices").json == []
    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices?received=true").json] == [str(invoice_id)]
    finished = manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{salt_line}/close", json={"reason": "Damaged"})
    assert (finished.status_code, finished.json["detail"]) == (409, ALREADY_RECEIVED)


def test_closing_a_line_starts_the_invoice_for_this_store(manager, owner, supplier, retailer, shop, make_store, link):
    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), (shop.sup_salt, 4, "22.00"))
    tea_line, _ = supplier.line_ids(invoice_id)

    manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{tea_line}/close", json={"reason": "ReturnedToSupplier"})

    (listed,) = manager.get("/api/purchase-invoices").json
    assert (listed["status"], listed["quantityToReceive"], listed["receivedAtUtc"] is not None) == ("PartlyReceived", 4, True)
    # Another store taking over the location doesn't get it.
    owner.delete("/api/store/retailer-link")
    other_owner = make_store(email="ravi@another.example")
    link(other_owner)
    choose_location(other_owner, "Store", shop.location_id)
    assert other_owner.get("/api/purchase-invoices").json == []


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({}, 400, "Choose why the rest won't be received: short delivered, damaged, returned to the supplier, or other."),
        ({"reason": "Lost"}, 400, "Choose why the rest won't be received: short delivered, damaged, returned to the supplier, or other."),
        ({"reason": "damaged"}, 400, "Choose why the rest won't be received: short delivered, damaged, returned to the supplier, or other."),
        ({"reason": "Other"}, 400, "Say in the note why the rest won't be received."),
        ({"reason": "Other", "note": "   "}, 400, "Say in the note why the rest won't be received."),
        ({"reason": "Damaged", "note": "x" * 201}, 400, "Keep the note to 200 characters or fewer."),
        ({"reason": "Damaged", "note": 5}, 400, "The note must be text."),
    ],
)
def test_close_refusals_change_nothing(manager, supplier, shop, body, status, detail):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 7, "8.10"))
    (line_id,) = supplier.line_ids(invoice_id)

    response = manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{line_id}/close", json=body)

    assert (response.status_code, response.json["detail"]) == (status, detail)
    (listed,) = manager.get("/api/purchase-invoices").json
    assert (listed["status"], listed["quantityToReceive"]) == ("NotReceived", 7)


def test_other_with_a_note_and_a_note_of_200_characters_close(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 7, "8.10"), (shop.sup_salt, 1, "22.00"))
    biscuits_line, salt_line = supplier.line_ids(invoice_id)

    other = manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{biscuits_line}/close", json={"reason": "Other", "note": "Expired on arrival"})
    long_note = manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{salt_line}/close", json={"reason": "Damaged", "note": "x" * 200})

    assert (other.status_code, other.json["lines"][0]["closeReason"], other.json["lines"][0]["closeNote"]) == (200, "Other", "Expired on arrival")
    assert (long_note.status_code, long_note.json["status"]) == (200, "Received")


def test_closing_a_line_not_on_the_invoice_is_404(manager, supplier, shop):
    invoice_id = _invoice(supplier, shop, (shop.sup_biscuits, 7, "8.10"))
    other_invoice = _invoice(supplier, shop, (shop.sup_salt, 1, "22.00"))
    (other_line,) = supplier.line_ids(other_invoice)

    for line in (other_line, "abc", 999999):
        response = manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{line}/close", json={"reason": "Damaged"})
        assert (response.status_code, response.json["detail"]) == (404, "The line could not be found.")
    assert manager.post(f"/api/purchase-invoices/999999/lines/{other_line}/close", json={"reason": "Damaged"}).status_code == 404


def test_a_partly_received_invoice_stays_with_the_store_after_choosing_another_location(owner, manager, supplier, shop):
    started = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"))
    _invoice(supplier, shop, (shop.sup_tea, 2, "230.00"))  # not started: it stays with MG Road Store
    (line_id,) = supplier.line_ids(started)
    _receive_line(manager, started, line_id, 4, shop.biscuits["id"])

    choose_location(owner, "Profile")

    assert [i["supplierInvoiceId"] for i in manager.get("/api/purchase-invoices").json] == [str(started)]
    assert manager.get("/api/purchase-invoices/waiting-count").json == {"count": 1}
    assert _receive_line(manager, started, line_id, 2, shop.biscuits["id"]).status_code == 201


def test_invoices_received_before_part_receiving_count_as_received(app, owner, manager, supplier, shop):
    """Migration 0003 marks them Received; their line quantities weren't recorded."""
    from sales_service.extensions.database import db
    from sales_service.purchases.models import ReceivedPurchaseInvoice

    invoice_id = _invoice(supplier, shop, (shop.sup_tea, 6, "230.00"), number="ABC-INV-OLD")
    (line_id,) = supplier.line_ids(invoice_id)
    me = owner.get("/api/auth/me").json
    with app.app_context():
        moment = datetime.now(UTC)
        db.session.add(
            ReceivedPurchaseInvoice(
                store_id=int(me["store"]["id"]), supplier_invoice_id=invoice_id, invoice_number="ABC-INV-OLD",
                user_id=int(me["user"]["id"]), received_at=moment, status="Received", completed_at=moment,
            )
        )
        db.session.commit()

    assert manager.get("/api/purchase-invoices").json == []
    (received,) = manager.get("/api/purchase-invoices?received=true").json
    assert (received["status"], received["quantityInvoiced"], received["quantityToReceive"]) == ("Received", 6, 0)
    (line,) = manager.get(f"/api/purchase-invoices/{invoice_id}").json["lines"]
    assert (line["receivedQuantity"], line["closedQuantity"], line["quantityToReceive"]) == (0, 0, 0)
    assert _receive_line(manager, invoice_id, line_id, 1, shop.biscuits["id"]).json["detail"] == ALREADY_RECEIVED
    assert manager.post(f"/api/purchase-invoices/{invoice_id}/lines/{line_id}/close", json={"reason": "Damaged"}).json["detail"] == ALREADY_RECEIVED
