"""
Delete My Data (DESIGN.md 3.7, 5.3): POST api/auth/me/delete with the owner's own password closes the store for good; a
manager or cashier is refused (403) whatever they send. What the law needs kept stays, with the
store's identity as the seller and nothing else personal, and nobody reads it through the API again. A refusal
changes nothing, and a deletion runs the same statements however much the store holds.
"""

import base64

import pytest
from sqlalchemy import select
from sqlalchemy.orm import undefer

from sales_service.auth.models import EmailCode, User
from sales_service.carts.models import Cart, CartLine
from sales_service.customers.models import Customer
from sales_service.extensions.database import db
from sales_service.invoices.models import Invoice
from sales_service.products.models import Product
from sales_service.purchases.models import SupplierProductLink
from sales_service.stores.models import Store
from sales_service.tills.models import Till
from tests import retailer_standin, supplier_standin
from tests.conftest import (
    PASSWORD,
    REGISTRATION,
    SESSION_EXPIRED,
    TEST_DATABASE_URL,
    StoreClient,
    add_customer,
    add_product,
    cart_with,
    emails_to,
    problem,
    selects,
    sell,
    statements,
)
from tests.test_export import PNG, RETAILER_ID, more_of_everything, stock_the_shop

DELETE = "/api/auth/me/delete"
NOT_DELETED = "Data not deleted"
OWNER_ONLY = (403, None, NOT_DELETED, "Only the owner can delete the store's data.")
PASSWORD_REQUIRED = (400, None, NOT_DELETED, "Enter your password to delete your data.")
WRONG_PASSWORD = (400, None, NOT_DELETED, "The password is incorrect.")
SIGNED_OUT = (401, None, "Unauthorized", SESSION_EXPIRED)
UNKNOWN_EMAIL = "nobody@kirana.example"
FORMER_USER = "Former user"
FOOTER = "Thank you for shopping with Asha Sharma"
TILL_NOT_RECOGNISED = (
    401,
    "till_not_recognised",
    "PIN sign-in unavailable",
    "This PC isn't set up for PIN sign-in any more. Sign in with your email and password.",
)
PIN = "2580"

# What the store's bills, stock records and purchases keep (tax and accounting records), and what every kept bill row
# still says about the store as the seller.
KEPT_TABLES = ("invoice_lines", "payments", "stock_movements", "received_purchase_invoices", "received_purchase_lines")
SELLER = ("store_business_name", "store_gst_number", "store_address", "store_city", "store_state", "store_postal_code")


# Calling it


def delete_my_data(user: StoreClient, password=PASSWORD):
    return user.post(DELETE, json={"password": password})


def login(client, email: str, password: str = PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def refused_like_an_unknown_email(client, email: str, password: str = PASSWORD) -> bool:
    """Signing in with the email answers exactly what an email nobody has gets."""
    answer, unknown = login(client, email, password), login(client, UNKNOWN_EMAIL, password)
    return (answer.status_code, answer.json) == (unknown.status_code, unknown.json) == (
        401,
        {"type": "about:blank", "title": "Sign-in failed", "status": 401, "detail": "Invalid email or password."},
    )


def pin_login(client, till_key: str, user_id: str, pin: str = PIN):
    return client.post("/api/auth/pin-login", headers={"X-Till-Key": till_key}, json={"userId": user_id, "pin": pin})


# Reading the database


def every_row(app) -> dict[str, list[tuple]]:
    """Every row of every table this service owns, by table, in id order."""
    with app.app_context():
        return {
            table.name: [tuple(row) for row in db.session.execute(select(table).order_by(*table.primary_key.columns))]
            for table in db.metadata.sorted_tables
        }


def supplier_and_retailer_rows(database) -> dict[str, list[tuple]]:
    """Every row of the supplier's and the Retailer Portal's tables, which the service may only read."""
    engine = database[1]
    tables = [*supplier_standin.metadata.sorted_tables, *retailer_standin.metadata.sorted_tables]
    with engine.connect() as connection:
        return {
            table.fullname: [tuple(row) for row in connection.execute(select(table).order_by(*table.primary_key.columns))]
            for table in tables
        }


def where_found(app, *values: str) -> set[tuple[str, str, str]]:
    """(table, column, value) for each value that appears, in any case, in a text column of any of the service's tables."""
    found = set()
    with app.app_context():
        for table in db.metadata.sorted_tables:
            columns = [column for column in table.columns if isinstance(column.type, db.String)]
            for row in db.session.execute(select(*columns)) if columns else ():
                for column, cell in zip(columns, row):
                    found.update((table.name, column.name, value) for value in values if cell and value.lower() in cell.lower())
    return found


def rows_of(app, model, *where) -> list:
    with app.app_context():
        rows = db.session.scalars(select(model).where(*where).order_by(model.id).options(undefer("*"))).all()
        db.session.expunge_all()
        return rows


def column_names(table: str) -> list[str]:
    return [column.name for column in db.metadata.tables[f"sales.{table}"].columns]


def column_values(rows: list[tuple], table: str, *names: str) -> list[tuple]:
    """The named columns of a table's rows from every_row()."""
    indexes = [column_names(table).index(name) for name in names]
    return [tuple(row[index] for index in indexes) for row in rows]


def of_store(rows: dict[str, list[tuple]], store_id: int) -> dict[str, list[tuple]]:
    """The store's rows of every_row(), in the tables that say which store a row is."""
    mine = {}
    for table, table_rows in rows.items():
        column = "id" if table == "stores" else "store_id"
        if column in column_names(table):
            index = column_names(table).index(column)
            mine[table] = [row for row in table_rows if row[index] == store_id]
    return mine


@pytest.fixture
def foreign_keys_checked(app):
    """
    PostgreSQL always checks foreign keys; SQLite only when asked. Asked, it fails a deletion that removes a row
    something still points at, as PostgreSQL would. The tests share one connection, so the setting lasts.
    """
    if not TEST_DATABASE_URL:
        with app.app_context(), db.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")


# A store with something of everything


def set_receipt_footer(owner: StoreClient, footer: str) -> None:
    store = owner.get("/api/store").json
    response = owner.put("/api/store", json={**store, "receiptFooter": footer})
    assert response.status_code == 200, response.json


def set_up_till(user: StoreClient) -> str:
    response = user.post("/api/tills", json={"name": "Counter 1"})
    assert response.status_code == 201, response.json
    return response.json["tillKey"]


@pytest.fixture
def shop(app, client, owner, add_staff, supplier, retailer, monkeypatch):
    """
    test_export's store (staff with a PIN and a deactivated one, products, every kind of movement, customers, bills,
    a Retailer Portal link and received purchases), and what only the store needs: a logo, a receipt footer on a bill,
    a till, a held cart, an open cart, a cancelled one, and a live emailed code.
    """
    shop = stock_the_shop(owner, add_staff, supplier, retailer, monkeypatch)
    logo = base64.b64encode(PNG).decode("ascii")
    assert owner.put("/api/store/logo", json={"contentType": "image/png", "data": logo}).status_code == 204
    set_receipt_footer(owner, FOOTER)
    shop.footer_bill = sell(shop.cashier, (shop.biscuits, 1))
    shop.till_key = set_up_till(shop.manager)

    meena = next(customer for customer in owner.get("/api/customers").json["items"] if customer["name"] == "Meena Joshi")
    held = cart_with(shop.cashier, (shop.butter, 1), customer=meena)
    assert shop.cashier.post(f"/api/carts/{held['id']}/hold", json={"label": "Meena Joshi's order"}).status_code == 200
    cart_with(shop.manager, (shop.biscuits, 2))
    cancelled = cart_with(shop.cashier, (shop.biscuits, 1), customer=meena)
    assert shop.cashier.delete(f"/api/carts/{cancelled['id']}").status_code == 204
    assert client.post("/api/auth/password-reset/request", json={"email": shop.cashier.user["email"]}).status_code == 204

    shop.store_id = int(owner.store["id"])
    shop.location = shop.purchasing.location
    return shop


# Refusals


BAD_BODIES = [None, {}, {"password": None}, {"password": ""}, {"password": "   "}, {"password": 12345678}, {"password": [PASSWORD]}, [PASSWORD]]


@pytest.mark.parametrize("body", BAD_BODIES)
def test_a_missing_or_blank_password_is_refused_and_nothing_changes(app, owner, biscuits, body):
    sell(owner, (biscuits, 1))
    before = every_row(app)

    response = owner.post(DELETE, **({} if body is None else {"json": body}))

    assert problem(response) == PASSWORD_REQUIRED
    assert every_row(app) == before
    assert owner.get("/api/auth/me").status_code == 200


def test_a_wrong_password_is_refused_and_nothing_changes(app, client, owner, biscuits):
    sell(owner, (biscuits, 1))
    before = every_row(app)

    for wrong in ("Wrong123", PASSWORD.lower(), f" {PASSWORD}", "!deleted"):
        assert problem(delete_my_data(owner, wrong)) == WRONG_PASSWORD

    assert every_row(app) == before
    assert owner.get("/api/auth/me").status_code == 200
    assert login(client, owner.user["email"]).status_code == 200


@pytest.mark.parametrize("body", [{"password": PASSWORD}, *BAD_BODIES, {"password": "Wrong123"}])
@pytest.mark.parametrize("role", ["Manager", "Cashier"])
def test_managers_and_cashiers_are_refused_and_nothing_changes(app, client, owner, add_staff, biscuits, role, body):
    staff = add_staff(owner, role)
    sell(staff, (biscuits, 1))
    before = every_row(app)

    response = staff.post(DELETE, **({} if body is None else {"json": body}))

    assert problem(response) == OWNER_ONLY
    assert every_row(app) == before
    assert staff.get("/api/auth/me").status_code == 200
    assert login(client, staff.user["email"]).status_code == 200
    assert owner.get("/api/auth/me").status_code == 200


def test_signed_out_is_401(client):
    assert problem(client.post(DELETE, json={"password": PASSWORD})) == SIGNED_OUT


# The owner closes the store


def test_the_owner_closes_the_store_for_good(app, client, database, shop, make_store, add_staff, foreign_keys_checked):
    owner, manager, cashier = shop.owner, shop.manager, shop.cashier
    other = make_store(email="ravi@another.example", businessName="Ravi Provisions", contactPerson="Ravi Rao", phone="+91 98111 22334")
    others_cashier = add_staff(other, "Cashier", "Ravi's Cashier", email="cashier@another.example")
    sell(other, (add_product(other, name="Ravi's Rice", sku="RICE-RAVI", barcode="8902222222222"), 1))
    # The store's Retailer Portal delivery location is its own while it is linked.
    assert other.post("/api/store/retailer-link", json={"email": "retailer@portal.example", "password": str(RETAILER_ID)}).status_code == 200
    location = {"type": "Store", "locationId": str(shop.location)}
    assert other.put("/api/store/retailer-link/delivery-location", json=location).status_code == 409

    store_id = shop.store_id
    users = {user.id: user for user in rows_of(app, User, User.store_id == store_id)}
    assert len(users) == 4 and rows_of(app, EmailCode, EmailCode.user_id.in_(users))
    before = every_row(app)
    upstream = supplier_and_retailer_rows(database)

    response = delete_my_data(owner)

    assert response.status_code == 204 and response.get_data() == b""
    # Nothing of the store is served to anyone again: every session ends, this one included.
    for user in (owner, manager, cashier):
        assert problem(user.get("/api/auth/me")) == SIGNED_OUT
        assert problem(user.get("/api/auth/me/export")) == SIGNED_OUT
        assert problem(user.get("/api/invoices")) == SIGNED_OUT
    # Nobody signs in, with a password or a PIN: signing in answers as for an email nobody has.
    for email in (REGISTRATION["email"], manager.user["email"], cashier.user["email"], "zara@kirana.example"):
        assert refused_like_an_unknown_email(client, email)
    for user_id in users:
        assert refused_like_an_unknown_email(client, f"deleted-user-{user_id}@deleted.invalid", "!deleted")
    assert problem(pin_login(client, shop.till_key, cashier.user["id"])) == TILL_NOT_RECOGNISED
    assert problem(client.get("/api/tills/current", headers={"X-Till-Key": shop.till_key})) == TILL_NOT_RECOGNISED
    sent = len(emails_to(app, REGISTRATION["email"]))
    assert client.post("/api/auth/password-reset/request", json={"email": REGISTRATION["email"]}).status_code == 204
    assert len(emails_to(app, REGISTRATION["email"])) == sent

    after = every_row(app)

    # The store: closed, kept as the seller on its records by its code, business name, GSTIN and business address.
    [store] = rows_of(app, Store, Store.id == store_id)
    assert store.deleted_at is not None
    assert (store.store_code, store.business_name, store.gst_number, store.address, store.city, store.state, store.country, store.postal_code) == (
        owner.store["storeCode"],
        REGISTRATION["businessName"],
        REGISTRATION["gstNumber"],
        REGISTRATION["address"],
        REGISTRATION["city"],
        REGISTRATION["state"],
        REGISTRATION["country"],
        REGISTRATION["postalCode"],
    )
    assert (store.contact_person, store.phone, store.email, store.receipt_footer) == ("", "", f"deleted-{store_id}@deleted.invalid", "")
    assert (store.logo, store.logo_content_type) == (None, None)
    assert (store.privacy_policy_version, store.privacy_policy_accepted_at, store.marketing_opt_in) == (None, None, False)
    link = (store.retailer_id, store.retailer_code, store.retailer_business_name, store.retailer_linked_at)
    location_columns = (store.retailer_location_type, store.retailer_location_id, store.retailer_location_name)
    assert link + location_columns == (None,) * 7

    # Every user, owner included, is a former user; their codes are gone.
    for user in rows_of(app, User, User.store_id == store_id):
        placeholder = f"deleted-user-{user.id}@deleted.invalid"
        assert (user.display_name, user.email, user.password_hash, user.is_active) == (FORMER_USER, placeholder, "!deleted", False)
        assert (user.pin_hash, user.pin_failed_attempts, user.pin_locked_at, user.last_sign_in_at) == (None, 0, None, None)
        assert user.token_version == users[user.id].token_version + 1
    assert rows_of(app, EmailCode, EmailCode.user_id.in_(users)) == []

    # Erased: tills, carts that didn't become bills and every cart's lines, customers no bill names, products nothing
    # refers to, and the receiving suggestions.
    assert rows_of(app, Till, Till.store_id == store_id) == []
    carts = rows_of(app, Cart, Cart.store_id == store_id)
    bills = rows_of(app, Invoice, Invoice.store_id == store_id)
    assert sorted(cart.id for cart in carts) == sorted(bill.cart_id for bill in bills)
    assert {(cart.status, cart.label, cart.customer_id) for cart in carts} == {("Completed", None, None)}
    assert rows_of(app, CartLine, CartLine.cart_id.in_([cart.id for cart in carts])) == []
    assert rows_of(app, SupplierProductLink, SupplierProductLink.store_id == store_id) == []
    customers = rows_of(app, Customer, Customer.store_id == store_id)
    assert [(c.name, c.phone, c.email, c.gst_number, c.address) for c in customers] == [("Former customer", None, None, None, None)]
    assert {bill.customer_id for bill in bills} == {None, customers[0].id}
    products = rows_of(app, Product, Product.store_id == store_id)
    assert sorted(product.name for product in products) == ["Amul Butter 100 g", "Parle-G 100 g"]  # not the soap, never stocked
    assert {product.is_active for product in products} == {False}

    # Kept as they were: bill lines, payments, stock movements and received purchases with their lines.
    for table in KEPT_TABLES:
        assert after[table] == before[table], table
    # The bills too, but for the seller's phone, email and receipt footer, and the cashier.
    erased = ("cashier_name", "store_phone", "store_email", "store_receipt_footer")
    unchanged = [name for name in column_names("invoices") if name not in erased]
    assert column_values(after["invoices"], "invoices", *unchanged) == column_values(before["invoices"], "invoices", *unchanged)
    seller = tuple(REGISTRATION[field] for field in ("businessName", "gstNumber", "address", "city", "state", "postalCode"))
    for bill in bills:
        assert tuple(getattr(bill, column) for column in erased) == (FORMER_USER, "", "", "")
        assert tuple(getattr(bill, column) for column in SELLER) == seller

    # No personal value is left anywhere, but for the customer's copy each bill keeps as it was issued. (The other
    # store is linked to the same Retailer Portal account now, so its code is on that store's row; the closed store's
    # link is checked above.)
    personal = (
        "Asha Sharma", REGISTRATION["email"], REGISTRATION["phone"], "98765 43210",
        "Priya Patel", manager.user["email"], "Amit Kumar", cashier.user["email"], "Zara Khan", "zara@kirana.example",
        FOOTER, "MG Road Store", "Meena Joshi", "sunita@kirana.example",
    )
    assert where_found(app, *personal) == set()
    on_bills = ("Sunita Kulkarni", "+91 98220 11223", "27AAKFS1234L1Z9", "4 FC Road, Pune")
    assert where_found(app, *on_bills) == {
        ("invoices", "customer_name", "Sunita Kulkarni"),
        ("invoices", "customer_phone", "+91 98220 11223"),
        ("invoices", "customer_gst_number", "27AAKFS1234L1Z9"),
        ("invoices", "customer_address", "4 FC Road, Pune"),
    }

    # The supplier's and the Retailer Portal's tables are only read.
    assert supplier_and_retailer_rows(database) == upstream

    # Another store goes on, and the closed store's delivery location is free for it.
    assert other.get("/api/auth/me").status_code == 200 and others_cashier.get("/api/auth/me").status_code == 200
    assert other.get("/api/store").json["contactPerson"] == "Ravi Rao"
    assert other.get("/api/invoices").json["totalCount"] == 1
    assert other.put("/api/store/retailer-link/delivery-location", json=location).status_code == 200

    # The email registers a new store.
    again = make_store(email=REGISTRATION["email"])
    assert again.store["storeCode"] != owner.store["storeCode"]
    assert again.get("/api/auth/me").json["user"]["displayName"] == "Asha Sharma"
    assert again.get("/api/invoices").json["totalCount"] == 0


def test_another_stores_rows_dont_change(app, make_store, add_staff, owner, biscuits):
    other = make_store(email="ravi@another.example", businessName="Ravi Provisions", contactPerson="Ravi Rao")
    add_staff(other, "Manager", "Ravi's Manager", email="manager@another.example")
    set_up_till(other)
    rice = add_product(other, name="Ravi's Rice", sku="RICE-RAVI", barcode="8902222222222")
    add_customer(other, name="Ravi's Customer", phone="+91 98000 99999")
    cart_with(other, (rice, 1))
    sell(other, (rice, 1), customer=add_customer(other, name="Ravi's Regular", phone="+91 98000 88888"))
    sell(owner, (biscuits, 1))
    other_id = int(other.store["id"])
    before = every_row(app)

    assert delete_my_data(owner).status_code == 204

    theirs = of_store(before, other_id)
    assert of_store(every_row(app), other_id) == theirs
    assert all(theirs[table] for table in ("stores", "users", "tills", "products", "stock_movements", "customers", "carts", "invoices"))
    assert where_found(app, "Ravi Rao", "ravi@another.example", "manager@another.example", "+91 98000 99999")


# Statements


def test_a_deletion_runs_the_same_statements_however_much_the_store_holds(app, make_store, add_staff, supplier, retailer, monkeypatch):
    empty = make_store(email="empty@kirana.example")
    with statements(app) as seen_empty:
        assert delete_my_data(empty).status_code == 204

    owner = make_store()
    shop = stock_the_shop(owner, add_staff, supplier, retailer, monkeypatch)
    more_of_everything(shop, add_staff)
    with statements(app) as seen_full:
        assert delete_my_data(owner).status_code == 204

    # The signed-in user (with the store); then only bulk statements: the users and their codes, tills, cart lines,
    # carts (delete, then update), bills, customers (delete, then update), receiving suggestions, products (delete,
    # then update) and the store.
    assert len(seen_empty) == len(seen_full) == 14
    assert len(selects(seen_full)) == 1
    assert all(statement.lstrip().upper().startswith(("UPDATE", "DELETE")) for statement in seen_full[1:])


def test_a_staff_refusal_reads_only_the_signed_in_user(app, manager, cashier):
    for staff in (manager, cashier):
        with statements(app) as seen:
            assert delete_my_data(staff).status_code == 403
        assert len(seen) == len(selects(seen)) == 1
