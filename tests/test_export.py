"""
Export My Data (DESIGN.md 3.7, 5.3): GET api/auth/me/export gives the store's owner any section of the store's data, as
plain tables the app writes into an Excel workbook, and refuses anyone else (403). The sheets say what the
app's own endpoints say, never another store's data or a secret, and cost the same statements however much there is.
"""

import base64
import re
from datetime import datetime
from itertools import count
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sales_service import retailer_link
from sales_service.auth.models import EmailCode, User
from sales_service.common.clock import as_utc
from sales_service.extensions.database import db
from sales_service.purchases.models import ReceivedPurchaseInvoice
from sales_service.retailer_link import RetailerAccount
from sales_service.stores.models import Store
from sales_service.tills.models import Till
from tests.conftest import (
    PRIVACY_POLICY_VERSION,
    PRODUCT,
    REGISTRATION,
    SESSION_EXPIRED,
    add_customer,
    add_product,
    cart_with,
    problem,
    sell,
    statements,
)

EXPORT = "/api/auth/me/export"
EXPORT_FAILED = "Export failed"
OWNER_ONLY = "Only the owner can export the store's data."
SECTIONS = ["account", "users", "products", "stock", "customers", "sales", "purchases"]
COLUMNS = {
    "Account": ["Field", "Value"],
    "Users": ["Name", "Email", "Role", "Active", "Has a PIN", "Added (UTC)", "Last signed in (UTC)"],
    "Products": [
        "SKU",
        "Barcode",
        "Name",
        "HSN code",
        "GST rate (%)",
        "Selling price (incl. GST)",
        "Cost price",
        "Unit",
        "Stock on hand",
        "Reorder level",
        "Low stock",
        "Active",
        "Added (UTC)",
        "Updated (UTC)",
    ],
    "Stock movements": ["Product", "SKU", "Kind", "Quantity change", "Balance after", "Reference", "Note", "User", "When (UTC)"],
    "Customers": ["Name", "Phone", "Email", "GSTIN", "Address", "Added (UTC)"],
    "Sales": [
        "Invoice number",
        "Date (UTC)",
        "Cashier",
        "Customer",
        "Customer phone",
        "Customer GSTIN",
        "Customer address",
        "Items",
        "Subtotal",
        "Discount",
        "Taxable value",
        "CGST",
        "SGST",
        "Grand total",
        "Paid",
        "Change",
    ],
    "Sale lines": [
        "Invoice number",
        "Product",
        "SKU",
        "HSN code",
        "Unit",
        "Quantity",
        "Unit price",
        "Discount",
        "GST rate (%)",
        "Taxable value",
        "CGST",
        "SGST",
        "Line total",
    ],
    "Payments": ["Invoice number", "Method", "Amount", "Reference"],
    "Purchases": [
        "Invoice number",
        "Supplier",
        "Invoice date (UTC)",
        "Grand total",
        "Status",
        "Receiving started (UTC)",
        "Started by",
        "Receiving finished (UTC)",
    ],
    "Purchase lines": [
        "Invoice number",
        "Product code",
        "Product",
        "Quantity invoiced",
        "Unit price (before tax)",
        "Quantity received",
        "Quantity closed",
        "Left to receive",
        "Close reason",
        "Close note",
        "Closed by",
        "Closed (UTC)",
    ],
}
EVERY_SHEET = list(COLUMNS)
OWNER_FIELDS = [
    "Store code",
    "Store name",
    "Contact person",
    "Email",
    "Phone",
    "Address",
    "City",
    "State",
    "Country",
    "Postal code",
    "GSTIN",
    "Receipt footer",
    "Cashier discount limit (%)",
    "Retailer Portal account",
    "Retailer Portal business name",
    "Retailer Portal linked (UTC)",
    "Delivery location",
    "Logo",
    "Registered (UTC)",
    "Email verified (UTC)",
    "Privacy policy version",
    "Privacy policy accepted (UTC)",
    "Promotional offers",
    "Your name",
    "Your email",
    "Your role",
]
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
LOOKS_LIKE_A_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")
# As the app shows them.
KINDS = {
    "Opening": "Opening stock",
    "Received": "Received",
    "ReceivedFromInvoice": "Received from invoice",
    "Sale": "Sale",
    "Adjustment": "Adjustment",
}
METHODS = {"Cash": "Cash", "Upi": "UPI", "Card": "Card"}
STATUSES = {"PartlyReceived": "Partly received", "Received": "Received"}
CLOSE_REASONS = {"ShortDelivered": "Short delivered", "Damaged": "Damaged", "ReturnedToSupplier": "Returned to supplier", "Other": "Other"}

RETAILER_ID = 42
OTHER_RETAILER_ID = 7
RETAILERS = {RETAILER_ID: "Sharma Kirana Store", OTHER_RETAILER_ID: "Ravi Provisions"}
INVOICE_DATE = datetime(2026, 11, 20, 9, 30)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(range(64))


# Calling the export


def export(user, sections=None):
    return user.get(EXPORT, query_string={} if sections is None else {"sections": sections})


def exported(user, sections=None) -> dict[str, dict]:
    """The sheets by name."""
    response = export(user, sections)
    assert response.status_code == 200, response.json
    return {sheet["name"]: sheet for sheet in response.json["sheets"]}


def names(response) -> list[str]:
    assert response.status_code == 200, response.json
    return [sheet["name"] for sheet in response.json["sheets"]]


def records(sheet: dict) -> list[dict]:
    """The rows as {column: cell}."""
    return [dict(zip(sheet["columns"], row, strict=True)) for row in sheet["rows"]]


def fields(sheet: dict) -> dict:
    """A Field / Value sheet as {field: value}, in order."""
    assert sheet["columns"] == ["Field", "Value"]
    return {field: value for field, value in sheet["rows"]}


def at(iso: str | None) -> str | None:
    """An API time (ISO 8601 UTC) as the sheets write it."""
    return iso[:19].replace("T", " ") if iso else None


def sheet_time(value: datetime | None) -> str | None:
    return as_utc(value).strftime("%Y-%m-%d %H:%M:%S") if value else None


def yes_no(value) -> str:
    return "Yes" if value else "No"


def counted(app, user, sections=None) -> int:
    with statements(app) as seen:
        response = export(user, sections)
    assert response.status_code == 200, response.json
    return len(seen)


# A store with something of everything


def link(owner, retailer, monkeypatch, retailer_id=RETAILER_ID, location_name="MG Road Store") -> int:
    """Links the store to its Retailer Portal account, receiving the deliveries to a store location; its id."""
    monkeypatch.setattr(
        retailer_link,
        "verify_account",
        lambda base_url, email, password, timeout=10: RetailerAccount(int(password), f"RTL-{int(password):06d}", RETAILERS[int(password)]),
    )
    response = owner.post("/api/store/retailer-link", json={"email": "retailer@portal.example", "password": str(retailer_id)})
    assert response.status_code == 200, response.json
    retailer.add_retailer(retailer_id, RETAILERS[retailer_id])
    location = retailer.add_location(retailer_id, location_name)
    response = owner.put("/api/store/retailer-link/delivery-location", json={"type": "Store", "locationId": str(location)})
    assert response.status_code == 200, response.json
    return location


class Purchasing:
    """A supplier whose invoices the store's retailer accepted, each for an order delivered to the store's location."""

    _orders = count(5000)

    def __init__(self, supplier, retailer, retailer_id: int, location: int, name: str):
        self.supplier, self.retailer, self.retailer_id, self.location = supplier, retailer, retailer_id, location
        self.supplier_id = supplier.add_supplier(name)

    def invoice(self, number: str, *lines) -> int:
        """lines: (product code, product name, quantity, unit price)."""
        products = [(self.supplier.add_product(self.supplier_id, code, name), quantity, price) for code, name, quantity, price in lines]
        order_id = next(self._orders)
        self.retailer.deliver(order_id, self.retailer_id, self.location, "Store")
        return self.supplier.add_invoice(
            self.supplier_id, self.retailer_id, products, number=number, invoice_date=INVOICE_DATE, order_id=order_id
        )


def receive(user, invoice_id: int, *lines) -> None:
    """lines: (supplier line id, quantity, store product id)."""
    body = {"lines": [{"lineId": str(line), "quantity": quantity, "productId": product} for line, quantity, product in lines]}
    response = user.post(f"/api/purchase-invoices/{invoice_id}/receive", json=body)
    assert response.status_code == 201, response.json


def close(user, invoice_id: int, line_id: int, reason: str = "Damaged", note: str | None = None) -> None:
    response = user.post(f"/api/purchase-invoices/{invoice_id}/lines/{line_id}/close", json={"reason": reason, "note": note})
    assert response.status_code == 200, response.json


def stock_the_shop(owner, add_staff, supplier, retailer, monkeypatch) -> SimpleNamespace:
    """
    Staff (a cashier with a PIN, a deactivated one), products (one inactive, with no barcode, HSN code or cost),
    every kind of movement, customers, two sales (one to a customer, with a discount, paid by UPI and cash with
    change), and two Retailer invoices: one partly received with a line closed, one received in full.
    """
    manager = add_staff(owner, "Manager", "Priya Patel")
    cashier = add_staff(owner, "Cashier", "Amit Kumar")
    assert owner.put(f"/api/users/{cashier.user['id']}/pin", json={"pin": "2580"}).status_code == 200
    gone = add_staff(owner, "Cashier", "Zara Khan", email="zara@kirana.example")
    assert owner.put(f"/api/users/{gone.user['id']}", json={"displayName": "Zara Khan", "isActive": False}).status_code == 200

    biscuits = add_product(owner)  # Parle-G 100 g, 10.00 at 18%, 50 in stock
    butter = add_product(owner, name="Amul Butter 100 g", sku="BUTTER-100", barcode="8901262150101", gstRate=12, sellingPrice=58, openingStock=5)
    soap = add_product(owner, name="Lifebuoy Soap 100 g", sku="SOAP-100", barcode=None, hsnCode="", costPrice=None, openingStock=0)
    soap_body = {**PRODUCT, "name": soap["name"], "sku": "SOAP-100", "barcode": None, "hsnCode": "", "costPrice": None, "isActive": False}
    assert owner.put(f"/api/products/{soap['id']}", json=soap_body).status_code == 200
    adjustment = {"quantityChange": -2, "reason": "Damaged packets"}
    assert manager.post(f"/api/products/{biscuits['id']}/stock-adjustments", json=adjustment).status_code == 200
    receipt = {"reference": "GRN-7", "note": "Weekly delivery", "lines": [{"productId": butter["id"], "quantity": 3, "unitCost": 45.5}]}
    assert owner.post("/api/stock-receipts", json=receipt).status_code == 201

    sunita = add_customer(cashier, email="sunita@kirana.example", gstNumber="27AAKFS1234L1Z9", address="4 FC Road, Pune")
    add_customer(cashier, name="Meena Joshi", phone=None)

    sell(cashier, (biscuits, 2))
    cart = cart_with(cashier, (biscuits, 1), (butter, 2), customer=sunita)
    cart = cashier.put(f"/api/carts/{cart['id']}/discount", json={"discount": {"type": "Percent", "value": 5}}).json
    total = cart["totals"]["grandTotal"]
    payments = [
        {"method": "Upi", "amount": 100, "reference": "UPI-4471"},
        {"method": "Cash", "amount": round(total - 100 + 20, 2), "reference": None},
    ]
    assert cashier.post(f"/api/carts/{cart['id']}/checkout", json={"payments": payments}).status_code == 201

    location = link(owner, retailer, monkeypatch)
    purchasing = Purchasing(supplier, retailer, RETAILER_ID, location, "ABC Wholesale")
    partly = purchasing.invoice("ABC-INV-0001", ("ABC-PG100", "Parle G Biscuit 100g (carton)", 6, 8), ("ABC-GHEE1L", "Amul Pure Ghee 1L", 2, 520))
    first, second = supplier.line_ids(partly)
    receive(owner, partly, (first, 4, biscuits["id"]))
    close(manager, partly, second, "Damaged", "Jars broken")
    done = purchasing.invoice("ABC-INV-0002", ("ABC-BTR100", "Amul Butter 100g", 3, 50))
    receive(manager, done, (supplier.line_ids(done)[0], 3, butter["id"]))

    return SimpleNamespace(
        owner=owner,
        manager=manager,
        cashier=cashier,
        biscuits=biscuits,
        butter=butter,
        purchasing=purchasing,
        supplier=supplier,
        partly=partly,
        done=done,
    )


def more_of_everything(shop, add_staff) -> None:
    """Several times as much of every kind of row."""
    owner, cashier, supplier = shop.owner, shop.cashier, shop.supplier
    for number in range(3):
        add_staff(owner, "Cashier", f"Extra Cashier {number}", email=f"extra{number}@kirana.example")
    products = [add_product(owner, name=f"Product {number}", sku=f"SKU-{number}", barcode=f"89000000000{number:02d}") for number in range(5)]
    for product in products:
        response = owner.post(f"/api/products/{product['id']}/stock-adjustments", json={"quantityChange": 1, "reason": "Count"})
        assert response.status_code == 200, response.json
    for number in range(5):
        add_customer(owner, name=f"Customer {number}", phone=f"+91 98000 0000{number}")
    for number in range(4):
        sell(cashier, (products[number], 2), (products[number + 1], 1), (shop.biscuits, 1))
    for number in range(2):
        invoice = shop.purchasing.invoice(
            f"ABC-INV-01{number}",
            *[(f"ABC-X{number}{line}", f"Supplier product {number}.{line}", 4, 12) for line in range(3)],
        )
        lines = supplier.line_ids(invoice)
        receive(owner, invoice, *[(line, 2, products[index]["id"]) for index, line in enumerate(lines)])
        close(owner, invoice, lines[0], "ShortDelivered")


@pytest.fixture
def shop(owner, add_staff, supplier, retailer, monkeypatch):
    return stock_the_shop(owner, add_staff, supplier, retailer, monkeypatch)


# Who may export what


def test_signed_out_is_401(client):
    assert problem(client.get(EXPORT)) == (401, None, "Unauthorized", SESSION_EXPIRED)
    assert problem(client.get(EXPORT, headers={"Authorization": "Bearer not-a-token"})) == (401, None, "Unauthorized", SESSION_EXPIRED)


def test_the_owner_gets_every_sheet_in_order_with_its_columns(owner):
    for sections in (None, "", " ", " , "):
        response = export(owner, sections)
        assert names(response) == EVERY_SHEET
        assert {sheet["name"]: sheet["columns"] for sheet in response.json["sheets"]} == COLUMNS


def test_sheet_names_keep_to_excels_rules():
    for name in EVERY_SHEET:
        assert 1 <= len(name) <= 31
        assert not set(name) & set(":\\/?*[]")
    assert len({name.lower() for name in EVERY_SHEET}) == len(EVERY_SHEET)


def test_managers_and_cashiers_may_not_export_anything(manager, cashier):
    # Refused before the sections are read: an unknown one makes no difference.
    asked = [None, "", "account", " account , account ", *SECTIONS[1:], "account,users", "sales, account", "users,nope"]
    for user in (manager, cashier):
        for sections in asked:
            assert problem(export(user, sections)) == (403, None, EXPORT_FAILED, OWNER_ONLY), sections


def test_sections_choose_the_sheets_which_keep_their_order(owner):
    cases = {
        "sales,account": ["Account", "Sales", "Sale lines", "Payments"],
        "purchases,stock,users": ["Users", "Stock movements", "Purchases", "Purchase lines"],
        " products , customers ": ["Products", "Customers"],
        "users,users,users": ["Users"],
        "customers,": ["Customers"],
        ",".join(reversed(SECTIONS)): EVERY_SHEET,
    }
    for sections, expected in cases.items():
        assert names(export(owner, sections)) == expected, sections


def test_an_unknown_section_is_refused(owner):
    cases = [("everything", "everything"), ("account,Users", "Users"), ("users, stocks ", "stocks"), ("users,nope", "nope")]
    for sections, unknown in cases:
        assert problem(export(owner, sections)) == (400, None, EXPORT_FAILED, f"Unknown export section: {unknown}.")


def test_the_export_is_never_cached(owner):
    assert export(owner).headers["Cache-Control"] == "no-store"


# The owner's sheets


def test_a_new_stores_sheets_have_their_columns_and_no_rows(owner):
    sheets = exported(owner)

    assert [record["Name"] for record in records(sheets["Users"])] == [REGISTRATION["contactPerson"]]
    for name in EVERY_SHEET[2:]:
        assert sheets[name]["columns"] == COLUMNS[name]
        assert sheets[name]["rows"] == []


def test_the_owners_account_sheet(app, owner):
    account = fields(exported(owner, "account")["Account"])
    with app.app_context():
        store = db.session.get(Store, int(owner.store["id"]))

    assert list(account) == OWNER_FIELDS
    assert account == {
        "Store code": owner.store["storeCode"],
        "Store name": REGISTRATION["businessName"],
        "Contact person": REGISTRATION["contactPerson"],
        "Email": REGISTRATION["email"],
        "Phone": REGISTRATION["phone"],
        "Address": REGISTRATION["address"],
        "City": REGISTRATION["city"],
        "State": REGISTRATION["state"],
        "Country": REGISTRATION["country"],
        "Postal code": REGISTRATION["postalCode"],
        "GSTIN": REGISTRATION["gstNumber"],
        "Receipt footer": None,
        "Cashier discount limit (%)": 10,
        "Retailer Portal account": None,
        "Retailer Portal business name": None,
        "Retailer Portal linked (UTC)": None,
        "Delivery location": None,
        "Logo": "No",
        "Registered (UTC)": sheet_time(store.created_at),
        "Email verified (UTC)": sheet_time(store.email_verified_at),
        "Privacy policy version": PRIVACY_POLICY_VERSION,
        "Privacy policy accepted (UTC)": sheet_time(store.privacy_policy_accepted_at),
        "Promotional offers": "No",
        "Your name": REGISTRATION["contactPerson"],
        "Your email": REGISTRATION["email"],
        "Your role": "Owner",
    }
    for field in ("Registered (UTC)", "Email verified (UTC)", "Privacy policy accepted (UTC)"):
        assert TIMESTAMP.match(account[field])


def test_the_account_sheet_with_a_link_a_logo_and_promotional_offers(make_store, retailer, monkeypatch):
    owner = make_store(marketingOptIn=True)
    link(owner, retailer, monkeypatch)
    logo = {"contentType": "image/png", "data": base64.b64encode(PNG).decode("ascii")}
    assert owner.put("/api/store/logo", json=logo).status_code == 204
    footer = {**owner.get("/api/store").json, "receiptFooter": "Thank you! Visit again.", "cashierMaxDiscountPercent": 7.5}
    assert owner.put("/api/store", json=footer).status_code == 200
    store = owner.get("/api/store").json

    account = fields(exported(owner, "account")["Account"])

    assert {field: account[field] for field in OWNER_FIELDS[11:18]} == {
        "Receipt footer": "Thank you! Visit again.",
        "Cashier discount limit (%)": 7.5,
        "Retailer Portal account": "RTL-000042",
        "Retailer Portal business name": "Sharma Kirana Store",
        "Retailer Portal linked (UTC)": at(store["retailerLink"]["linkedAtUtc"]),
        "Delivery location": "MG Road Store",
        "Logo": "Yes",
    }
    assert account["Promotional offers"] == "Yes"
    assert TIMESTAMP.match(account["Retailer Portal linked (UTC)"])


def test_the_users_sheet(shop):
    users = shop.owner.get("/api/users").json
    sheet = exported(shop.owner, "users")["Users"]

    assert sheet["rows"] == [
        [
            user["displayName"],
            user["email"],
            user["role"],
            yes_no(user["isActive"]),
            yes_no(user["hasPin"]),
            at(user["createdAtUtc"]),
            at(user["lastSignInAtUtc"]),
        ]
        for user in users
    ]
    assert [row[:5] for row in sheet["rows"]] == [
        ["Asha Sharma", REGISTRATION["email"], "Owner", "Yes", "No"],
        ["Amit Kumar", shop.cashier.user["email"], "Cashier", "Yes", "Yes"],
        ["Priya Patel", shop.manager.user["email"], "Manager", "Yes", "No"],
        ["Zara Khan", "zara@kirana.example", "Cashier", "No", "No"],
    ]


def test_the_products_sheet(shop):
    products = shop.owner.get("/api/products?includeInactive=true&pageSize=100").json["items"]
    sheet = exported(shop.owner, "products")["Products"]
    rows = records(sheet)

    assert [{column: cell for column, cell in row.items() if column != "Added (UTC)"} for row in rows] == [
        {
            "SKU": product["sku"],
            "Barcode": product["barcode"],
            "Name": product["name"],
            "HSN code": product["hsnCode"] or None,
            "GST rate (%)": product["gstRate"],
            "Selling price (incl. GST)": product["sellingPrice"],
            "Cost price": product["costPrice"],
            "Unit": product["unit"],
            "Stock on hand": product["stockOnHand"],
            "Reorder level": product["reorderLevel"],
            "Low stock": yes_no(product["isLowStock"]),
            "Active": yes_no(product["isActive"]),
            "Updated (UTC)": at(product["updatedAtUtc"]),
        }
        for product in products
    ]
    assert all(TIMESTAMP.match(row["Added (UTC)"]) for row in rows)
    assert [row["Name"] for row in rows] == ["Amul Butter 100 g", "Lifebuoy Soap 100 g", "Parle-G 100 g"]
    # Butter: 5 + 3 received by hand + 3 from the invoice - 2 sold; biscuits: 50 - 2 adjusted - 3 sold + 4 received.
    assert sheet["rows"][0][:12] == ["BUTTER-100", "8901262150101", "Amul Butter 100 g", "1905", 12, 58, 50, "pcs", 9, 10, "Yes", "Yes"]
    assert sheet["rows"][1][:12] == ["SOAP-100", None, "Lifebuoy Soap 100 g", None, 18, 10, None, "pcs", 0, 10, "Yes", "No"]
    assert sheet["rows"][2][:12] == ["PARLEG-100", "8901719101038", "Parle-G 100 g", "1905", 18, 10, 8, "pcs", 49, 10, "No", "Yes"]


def test_the_stock_movements_sheet(shop):
    owner = shop.owner
    expected = []
    for product in owner.get("/api/products?includeInactive=true&pageSize=100").json["items"]:
        for movement in owner.get(f"/api/products/{product['id']}/stock-movements?pageSize=100").json["items"]:
            when = datetime.fromisoformat(movement["createdAtUtc"].replace("Z", "+00:00"))
            row = [
                product["name"],
                product["sku"],
                KINDS[movement["kind"]],
                movement["quantityChange"],
                movement["balanceAfter"],
                movement["reference"] or None,
                movement["note"],
                movement["userName"],
                at(movement["createdAtUtc"]),
            ]
            expected.append((when, int(movement["id"]), row))

    sheet = exported(owner, "stock")["Stock movements"]

    # Oldest first, across the products.
    assert sheet["rows"] == [row for _, _, row in sorted(expected, key=lambda entry: entry[:2])]
    assert [row[2:8] for row in sheet["rows"]] == [
        ["Opening stock", 50, 50, "Opening stock", None, "Asha Sharma"],
        ["Opening stock", 5, 5, "Opening stock", None, "Asha Sharma"],
        ["Adjustment", -2, 48, None, "Damaged packets", "Priya Patel"],
        ["Received", 3, 8, "GRN-7", "Weekly delivery", "Asha Sharma"],
        ["Sale", -2, 46, "INV-000001", None, "Amit Kumar"],
        ["Sale", -1, 45, "INV-000002", None, "Amit Kumar"],
        ["Sale", -2, 6, "INV-000002", None, "Amit Kumar"],
        ["Received from invoice", 4, 49, "ABC-INV-0001", "From ABC Wholesale", "Asha Sharma"],
        ["Received from invoice", 3, 9, "ABC-INV-0002", "From ABC Wholesale", "Priya Patel"],
    ]


def test_the_customers_sheet(shop):
    customers = shop.owner.get("/api/customers?pageSize=100").json["items"]
    sheet = exported(shop.owner, "customers")["Customers"]

    assert sheet["rows"] == [
        [customer["name"], customer["phone"], customer["email"], customer["gstNumber"], customer["address"], at(customer["createdAtUtc"])]
        for customer in customers
    ]
    assert [row[:5] for row in sheet["rows"]] == [
        ["Meena Joshi", None, None, None, None],
        ["Sunita Kulkarni", "+91 98220 11223", "sunita@kirana.example", "27AAKFS1234L1Z9", "4 FC Road, Pune"],
    ]


def test_the_sales_sheets(shop):
    owner = shop.owner
    summaries = owner.get("/api/invoices?pageSize=100").json["items"]  # newest first
    invoices = [(summary, owner.get(f"/api/invoices/{summary['id']}").json) for summary in reversed(summaries)]

    sheets = exported(owner, "sales")

    assert list(sheets) == ["Sales", "Sale lines", "Payments"]
    assert sheets["Sales"]["rows"] == [
        [
            invoice["invoiceNumber"],
            at(invoice["createdAtUtc"]),
            invoice["cashierName"],
            *(
                [invoice["customer"][key] for key in ("name", "phone", "gstNumber", "address")]
                if invoice["customer"]
                else [None] * 4
            ),
            summary["itemCount"],
            invoice["subtotal"],
            invoice["discountTotal"],
            invoice["taxableTotal"],
            invoice["cgstTotal"],
            invoice["sgstTotal"],
            invoice["grandTotal"],
            invoice["paidTotal"],
            invoice["changeDue"],
        ]
        for summary, invoice in invoices
    ]
    assert sheets["Sale lines"]["rows"] == [
        [
            invoice["invoiceNumber"],
            line["name"],
            line["sku"],
            line["hsnCode"] or None,
            line["unit"],
            line["quantity"],
            line["unitPrice"],
            line["discountAmount"],
            line["gstRate"],
            line["taxableValue"],
            line["cgst"],
            line["sgst"],
            line["lineTotal"],
        ]
        for _, invoice in invoices
        for line in invoice["lines"]
    ]
    assert sheets["Payments"]["rows"] == [
        [invoice["invoiceNumber"], METHODS[payment["method"]], payment["amount"], payment["reference"]]
        for _, invoice in invoices
        for payment in invoice["payments"]
    ]
    walk_in, sunita = records(sheets["Sales"])
    assert (walk_in["Invoice number"], walk_in["Customer"], walk_in["Items"], walk_in["Grand total"]) == ("INV-000001", None, 2, 20)
    assert (sunita["Customer"], sunita["Items"], sunita["Subtotal"], sunita["Discount"], sunita["Grand total"]) == (
        "Sunita Kulkarni",
        3,
        126,
        6.3,
        119.7,
    )
    assert (sunita["Paid"], sunita["Change"]) == (139.7, 20)
    assert [row[:2] for row in sheets["Sale lines"]["rows"]] == [
        ["INV-000001", "Parle-G 100 g"],
        ["INV-000002", "Parle-G 100 g"],
        ["INV-000002", "Amul Butter 100 g"],
    ]
    assert sheets["Payments"]["rows"] == [
        ["INV-000001", "Cash", 20, None],
        ["INV-000002", "UPI", 100, "UPI-4471"],
        ["INV-000002", "Cash", 39.7, None],
    ]


def test_the_purchases_sheets(shop):
    owner = shop.owner
    summaries = {
        summary["invoiceNumber"]: summary
        for received in ("false", "true")
        for summary in owner.get(f"/api/purchase-invoices?received={received}").json
    }
    details = [owner.get(f"/api/purchase-invoices/{invoice_id}").json for invoice_id in (shop.partly, shop.done)]

    sheets = exported(owner, "purchases")

    assert list(sheets) == ["Purchases", "Purchase lines"]
    purchases = records(sheets["Purchases"])
    assert [{column: cell for column, cell in row.items() if column != "Receiving finished (UTC)"} for row in purchases] == [
        {
            "Invoice number": detail["invoiceNumber"],
            "Supplier": detail["supplierName"],
            "Invoice date (UTC)": at(detail["invoiceDate"]),
            "Grand total": summaries[detail["invoiceNumber"]]["grandTotal"],
            "Status": STATUSES[detail["status"]],
            "Receiving started (UTC)": at(detail["receivedAtUtc"]),
            "Started by": started_by,
        }
        for detail, started_by in zip(details, ("Asha Sharma", "Priya Patel"))
    ]
    assert [row[:5] for row in sheets["Purchases"]["rows"]] == [
        ["ABC-INV-0001", "ABC Wholesale", "2026-11-20 09:30:00", 1283.84, "Partly received"],
        ["ABC-INV-0002", "ABC Wholesale", "2026-11-20 09:30:00", 177, "Received"],
    ]
    assert purchases[0]["Receiving finished (UTC)"] is None
    assert TIMESTAMP.match(purchases[1]["Receiving finished (UTC)"])

    lines = records(sheets["Purchase lines"])
    assert [{column: cell for column, cell in row.items() if column not in ("Closed by", "Closed (UTC)")} for row in lines] == [
        {
            "Invoice number": detail["invoiceNumber"],
            "Product code": line["productCode"],
            "Product": line["productName"],
            "Quantity invoiced": line["quantity"],
            "Unit price (before tax)": line["unitPrice"],
            "Quantity received": line["receivedQuantity"],
            "Quantity closed": line["closedQuantity"],
            "Left to receive": line["quantityToReceive"],
            "Close reason": CLOSE_REASONS.get(line["closeReason"]),
            "Close note": line["closeNote"],
        }
        for detail in details
        for line in detail["lines"]
    ]
    assert [row[1:] for row in sheets["Purchase lines"]["rows"] if row[0] == "ABC-INV-0001"] == [
        ["ABC-PG100", "Parle G Biscuit 100g (carton)", 6, 8, 4, 0, 2, None, None, None, None],
        ["ABC-GHEE1L", "Amul Pure Ghee 1L", 2, 520, 0, 2, 0, "Damaged", "Jars broken", "Priya Patel", lines[1]["Closed (UTC)"]],
    ]
    assert TIMESTAMP.match(lines[1]["Closed (UTC)"])
    assert lines[2]["Left to receive"] == 0 and lines[2]["Quantity received"] == 3


def test_an_invoice_received_before_line_quantities_were_kept(app, owner, supplier, retailer, monkeypatch):
    """Invoices received in one go before migration 0003 have no line quantities: empty cells, and nothing left."""
    location = link(owner, retailer, monkeypatch)
    invoice_id = Purchasing(supplier, retailer, RETAILER_ID, location, "ABC Wholesale").invoice("OLD-1", ("ABC-OLD", "Old stock", 5, 10))
    with app.app_context():
        received_at = datetime(2026, 10, 1, 8, 0, 0)
        db.session.add(
            ReceivedPurchaseInvoice(
                store_id=int(owner.store["id"]),
                supplier_invoice_id=invoice_id,
                invoice_number="OLD-1",
                user_id=int(owner.user["id"]),
                received_at=received_at,
                status="Received",
                completed_at=received_at,
            )
        )
        db.session.commit()

    sheets = exported(owner, "purchases")

    assert sheets["Purchases"]["rows"] == [
        ["OLD-1", "ABC Wholesale", "2026-11-20 09:30:00", 59, "Received", "2026-10-01 08:00:00", "Asha Sharma", "2026-10-01 08:00:00"]
    ]
    assert sheets["Purchase lines"]["rows"] == [["OLD-1", "ABC-OLD", "Old stock", 5, 10, None, None, 0, None, None, None, None]]


# Cells


def test_every_row_has_a_plain_cell_for_each_column(shop):
    sheets = export(shop.owner).json["sheets"]

    assert all(sheet["rows"] for sheet in sheets)
    for sheet in sheets:
        for row in sheet["rows"]:
            assert len(row) == len(sheet["columns"]), sheet["name"]
            for cell in row:
                # Never true or false: yes/no values are the strings Yes and No.
                assert cell is None or type(cell) in (str, int, float), (sheet["name"], cell)


def test_times_are_utc_and_only_where_the_column_says_so(shop):
    seen = 0
    for sheet in exported(shop.owner).values():
        if sheet["columns"] == ["Field", "Value"]:
            cells = [(field, value) for field, value in sheet["rows"]]
        else:
            cells = [(column, cell) for row in sheet["rows"] for column, cell in zip(sheet["columns"], row, strict=True)]
        for name, cell in cells:
            if name.endswith(" (UTC)"):
                assert cell is None or TIMESTAMP.match(cell), (sheet["name"], name, cell)
                seen += cell is not None
            else:
                assert not (isinstance(cell, str) and LOOKS_LIKE_A_TIME.search(cell)), (sheet["name"], name, cell)
    assert seen > 20


def test_no_other_stores_data(shop, make_store, add_staff, supplier, retailer, monkeypatch):
    other = make_store(
        email="ravi@another.example",
        businessName="Ravi Provisions",
        contactPerson="Ravi Rao",
        phone="+91 98111 22334",
        address="9 College Road",
        city="Nashik",
    )
    add_staff(other, "Cashier", "Ravi's Cashier", email="cashier@another.example")
    rice = add_product(other, name="Ravi's Rice", sku="RICE-RAVI", barcode="8902222222222")
    add_customer(other, name="Ravi's Customer", phone="+91 98000 99999")
    sell(other, (rice, 1))
    location = link(other, retailer, monkeypatch, OTHER_RETAILER_ID, "Nashik Store")
    invoice = Purchasing(supplier, retailer, OTHER_RETAILER_ID, location, "XYZ Traders").invoice("XYZ-INV-9", ("XYZ-RICE", "Rice 25 kg", 4, 900))
    receive(other, invoice, (supplier.line_ids(invoice)[0], 4, rice["id"]))

    mine = export(shop.owner).get_data(as_text=True)
    theirs = export(other).get_data(as_text=True)

    for text in ("Ravi", "Nashik", "XYZ", "another.example", "98111", "8902222222222"):
        assert text not in mine
    for text in ("Sharma", "Asha", "Parle", "Amul", "Sunita", "Priya", "Amit", "ABC-", "ABC Wholesale", "kirana.example", "GRN-7", "UPI-4471"):
        assert text not in theirs
    # Each sees exactly its own.
    assert [row[0] for row in exported(other)["Purchases"]["rows"]] == ["XYZ-INV-9"]
    assert [row[0] for row in exported(shop.owner)["Purchases"]["rows"]] == ["ABC-INV-0001", "ABC-INV-0002"]


def test_no_secret_ever_appears(app, client, shop):
    owner, cashier = shop.owner, shop.cashier
    logo = base64.b64encode(PNG).decode("ascii")
    assert owner.put("/api/store/logo", json={"contentType": "image/png", "data": logo}).status_code == 204
    till_key = owner.post("/api/tills", json={"name": "Counter 1"}).json["tillKey"]
    # A live password reset code for the cashier.
    assert client.post("/api/auth/password-reset/request", json={"email": cashier.user["email"]}).status_code == 204
    with app.app_context():
        password_hashes = list(db.session.scalars(select(User.password_hash)))
        pin_hashes = list(db.session.scalars(select(User.pin_hash).where(User.pin_hash.is_not(None))))
        till_hashes = list(db.session.scalars(select(Till.key_hash)))
        code_hashes = list(db.session.scalars(select(EmailCode.code_hash)))
    assert password_hashes and pin_hashes and till_hashes and code_hashes

    response = export(owner)
    text = response.get_data(as_text=True)

    secrets = [*password_hashes, *pin_hashes, *till_hashes, *code_hashes, till_key, owner.token, cashier.token, logo, logo[:12]]
    # The hash itself, without the method and salt in front of it.
    secrets += [value.rsplit("$", 1)[-1] for value in password_hashes + pin_hashes]
    for secret in secrets:
        assert secret not in text
    labels = [column.lower() for sheet in response.json["sheets"] for column in sheet["columns"]]
    labels += [field.lower() for sheet in response.json["sheets"] if sheet["columns"] == ["Field", "Value"] for field, _ in sheet["rows"]]
    for word in ("password", "hash", "token", "key", "pin code"):
        assert not [label for label in labels if word in label]
    assert fields(exported(owner, "account")["Account"])["Logo"] == "Yes"


# Statements


def test_an_export_runs_the_same_statements_whatever_the_store_holds(app, owner, add_staff, supplier, retailer, monkeypatch):
    empty = counted(app, owner)
    shop = stock_the_shop(owner, add_staff, supplier, retailer, monkeypatch)
    some = counted(app, owner)
    rows = {name: len(sheet["rows"]) for name, sheet in exported(owner).items()}
    more_of_everything(shop, add_staff)
    many = counted(app, owner)

    # The signed-in user with the store (the whole Account sheet); one query each for Users, Products, Stock
    # movements and Customers; three for Sales, Sale lines and Payments; two for Purchases and Purchase lines.
    assert empty == some == many == 10
    grown = {name: len(sheet["rows"]) for name, sheet in exported(owner).items()}
    assert all(grown[name] > rows[name] for name in EVERY_SHEET[1:])


def test_a_staff_refusal_reads_only_the_signed_in_user(app, manager, cashier):
    for user, sections in ((manager, None), (cashier, "account"), (cashier, "sales")):
        with statements(app) as seen:
            assert export(user, sections).status_code == 403
        assert len(seen) == 1
