"""
Tests run against PostgreSQL when TEST_DATABASE_URL is set, otherwise against SQLite.

PostgreSQL (the real check): TEST_DATABASE_URL is an admin URL for any database on the server.
Tests never touch that database: they create and use their own, sales_service_test. Each test
recreates the sales, supplier and retailer schemas there, runs sql/01_sales_schema.sql, the
supplier and retailer stand-in tables, sql/02_purchase_access.sql, sql/03_retailer_access.sql and
the Alembic migrations, then calls the API as a login that has only the grants from those scripts.

SQLite (no setup): the sales tables are in one in-memory database, the supplier stand-ins in
another, attached as "supplier", and the retailer stand-ins in a third, attached as "retailer"
(the app does that for every SQLite URL). It checks behaviour, not grants or locking.
"""

import functools
import os
import pathlib
import re
from contextlib import contextmanager

import jwt as pyjwt
import pytest
from flask_migrate import upgrade
from sqlalchemy import create_engine, event, make_url, text
from sqlalchemy.pool import StaticPool

from sales_service import create_app
from sales_service.common.mail import outbox
from sales_service.extensions.database import db
from tests import retailer_standin, supplier_standin
from tests.retailer_standin import RetailerPortal
from tests.supplier_standin import SupplierPortal

ROOT = pathlib.Path(__file__).resolve().parent.parent
SQL = ROOT / "sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_DATABASE = "sales_service_test"
TEST_ROLE = "sales_svc_test"
TEST_ROLE_PASSWORD = "sales-test"
JWT_SECRET = "test-only-secret-key-that-is-long-enough-for-hs256"
# scrypt costs about half a second per hash; tests do not need that protection.
APP_CONFIG = {
    "JWT_SECRET_KEY": JWT_SECRET,
    "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000",
    "RETAILER_SERVICE_URL": "http://retailer-service.test/",
    # Emails go to app.extensions["mail_outbox"] (common/mail.py), where tests read the codes.
    "MAIL_BACKEND": "memory",
    "TESTING": True,
}

PASSWORD = "Secret123"
# The version of the privacy policy the app sends once it is accepted (DESIGN.md 3.7).
PRIVACY_POLICY_VERSION = "2026-11-23"
REGISTRATION = {
    "businessName": "Sharma Kirana Store",
    "contactPerson": "Asha Sharma",
    "email": "asha@kirana.example",
    "password": PASSWORD,
    "phone": "+91 98765 43210",
    "address": "12 MG Road",
    "city": "Pune",
    "state": "Maharashtra",
    "country": "India",
    "postalCode": "411001",
    "gstNumber": "27ABCDE1234F1Z5",
    "privacyPolicyVersion": PRIVACY_POLICY_VERSION,
}

# The wording of refusals several test modules check.
SESSION_EXPIRED = "Your session has expired. Please sign in again."
DEACTIVATED = "This account has been deactivated. Ask your store's owner."
ONLY_MANAGER = "Only a manager or the owner can do that."
ONLY_OWNER = "Only the store's owner can do that."
WEAK_PASSWORD = "Password must be at least 8 characters and include upper-case, lower-case and a number."

PRODUCT = {
    "name": "Parle-G 100 g",
    "sku": "PARLEG-100",
    "barcode": "8901719101038",
    "hsnCode": "1905",
    "gstRate": 18,
    "sellingPrice": 10,
    "costPrice": 8.4,
    "unit": "pcs",
    "reorderLevel": 10,
    "openingStock": 50,
}


def _script(name: str) -> str:
    # A test-only role, so tests never touch a real sales_svc login in the same cluster.
    return (SQL / name).read_text().replace("sales_svc", TEST_ROLE)


@functools.cache
def _test_database_url():
    """Tests drop schemas, so they work in a database of their own, created on first use."""
    server = create_engine(make_url(TEST_DATABASE_URL), isolation_level="AUTOCOMMIT")
    with server.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": TEST_DATABASE}):
            conn.exec_driver_sql(f"CREATE DATABASE {TEST_DATABASE}")
    server.dispose()
    return make_url(TEST_DATABASE_URL).set(database=TEST_DATABASE)


def _postgres_app():
    admin_url = _test_database_url()
    admin = create_engine(admin_url)
    with admin.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA IF EXISTS sales CASCADE")
        conn.exec_driver_sql("DROP SCHEMA IF EXISTS supplier CASCADE")
        conn.exec_driver_sql("DROP SCHEMA IF EXISTS retailer CASCADE")
        conn.exec_driver_sql("CREATE SCHEMA supplier")
        conn.exec_driver_sql("CREATE SCHEMA retailer")
        conn.exec_driver_sql(_script("01_sales_schema.sql"))
        conn.exec_driver_sql(f"ALTER ROLE {TEST_ROLE} PASSWORD '{TEST_ROLE_PASSWORD}'")
    supplier_standin.metadata.create_all(admin)
    retailer_standin.metadata.create_all(admin)
    # As the owner of the supplier and retailer tables, like the real scripts.
    with admin.begin() as conn:
        conn.exec_driver_sql(_script("02_purchase_access.sql"))
        conn.exec_driver_sql(_script("03_retailer_access.sql"))

    service_url = admin_url.set(username=TEST_ROLE, password=TEST_ROLE_PASSWORD)
    app = create_app({**APP_CONFIG, "SQLALCHEMY_DATABASE_URI": service_url.render_as_string(hide_password=False)})
    with app.app_context():
        upgrade(directory=str(ROOT / "migrations"))
    return app, admin


def _sqlite_app():
    app = create_app(
        {
            **APP_CONFIG,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SQLALCHEMY_ENGINE_OPTIONS": {
                # One shared connection, so the in-memory databases live for the whole test.
                "poolclass": StaticPool,
                "connect_args": {"check_same_thread": False},
            },
        }
    )
    with app.app_context():
        engine = db.engine
        supplier_standin.metadata.create_all(engine)
        retailer_standin.metadata.create_all(engine)
        db.create_all()
    return app, engine


@pytest.fixture
def database():
    app, supplier_engine = _postgres_app() if TEST_DATABASE_URL else _sqlite_app()
    yield app, supplier_engine
    with app.app_context():
        db.engine.dispose()
    supplier_engine.dispose()


@pytest.fixture
def app(database):
    return database[0]


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def supplier(database):
    return SupplierPortal(database[1])


@pytest.fixture
def retailer(database):
    return RetailerPortal(database[1])


class StoreClient:
    """The test client, signed in as one user of one store."""

    def __init__(self, client, token: str, user: dict, store: dict):
        self.client = client
        self.token = token
        self.user = user
        self.store = store

    @classmethod
    def signed_in(cls, client, session: dict) -> "StoreClient":
        """From what signing in answered, with a password or a PIN: { token, expiresAtUtc, user, store }."""
        return cls(client, session["token"], session["user"], session["store"])

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path, **kwargs):
        return self.client.get(path, headers=self.headers, **kwargs)

    def post(self, path, **kwargs):
        return self.client.post(path, headers=self.headers, **kwargs)

    def put(self, path, **kwargs):
        return self.client.put(path, headers=self.headers, **kwargs)

    def delete(self, path, **kwargs):
        return self.client.delete(path, headers=self.headers, **kwargs)


def problem(response) -> tuple:
    """(status, code, title, detail) of a problem details answer; code is None when it has none."""
    return response.status_code, response.json.get("code"), response.json["title"], response.json["detail"]


def token_claims(token: str) -> dict:
    return pyjwt.decode(token, JWT_SECRET, algorithms=["HS256"], audience="sales-hub", issuer="sales-service")


EMAILED_CODE = re.compile(r"code is (\d{6})\.")


def emails_to(app, email: str) -> list[dict]:
    """The emails sent to the address so far (any case), oldest first."""
    return [message for message in outbox(app) if message["to"].lower() == email.lower()]


def last_code(app, email: str) -> str:
    """The code in the latest email to the address."""
    messages = emails_to(app, email)
    assert messages, f"No email was sent to {email}."
    return EMAILED_CODE.search(messages[-1]["body"]).group(1)


def verify_email(client, email: str) -> dict:
    """Verifies the store's registration with the code last emailed to its owner."""
    response = client.post("/api/auth/verify-email", json={"email": email, "code": last_code(client.application, email)})
    assert response.status_code == 200, response.json
    return response.json


def sign_in(client, email: str, password: str = PASSWORD) -> StoreClient:
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.json
    return StoreClient.signed_in(client, login.json)


@pytest.fixture
def make_store(client):
    """Registers a store, verifies it with the emailed code, and signs its owner in."""

    def _make(email="asha@kirana.example", password=PASSWORD, **fields) -> StoreClient:
        response = client.post("/api/auth/register", json={**REGISTRATION, **fields, "email": email, "password": password})
        assert response.status_code == 201, response.json
        verify_email(client, email)
        return sign_in(client, email, password)

    return _make


@pytest.fixture
def owner(make_store):
    return make_store()


@pytest.fixture
def add_staff(client):
    """The owner adds a user, who then signs in."""

    def _add(owner: StoreClient, role: str, name: str | None = None, email: str | None = None) -> StoreClient:
        email = email or f"{role.lower()}{owner.store['id']}@kirana.example"
        response = owner.post(
            "/api/users", json={"displayName": name or f"{role} User", "email": email, "role": role, "password": PASSWORD}
        )
        assert response.status_code == 201, response.json
        return sign_in(client, email)

    return _add


@pytest.fixture
def manager(owner, add_staff):
    return add_staff(owner, "Manager", "Priya Patel")


@pytest.fixture
def cashier(owner, add_staff):
    return add_staff(owner, "Cashier", "Amit Kumar")


def add_product(user: StoreClient, **fields) -> dict:
    response = user.post("/api/products", json={**PRODUCT, **fields})
    assert response.status_code == 201, response.json
    return response.json


@pytest.fixture
def biscuits(owner):
    return add_product(owner)  # Parle-G 100 g, 10.00 at 18%, 50 in stock


@pytest.fixture
def butter(owner):
    return add_product(owner, name="Amul Butter 100 g", sku="BUTTER-100", barcode="8901262150101", gstRate=12, sellingPrice=58, openingStock=5)


def add_customer(user: StoreClient, **fields) -> dict:
    response = user.post("/api/customers", json={"name": "Sunita Kulkarni", "phone": "+91 98220 11223", **fields})
    assert response.status_code == 201, response.json
    return response.json


def new_cart(user: StoreClient, **body) -> dict:
    response = user.post("/api/carts", json=body)
    assert response.status_code == 201, response.json
    return response.json


def add_line(user: StoreClient, cart: dict, product: dict, quantity: int = 1) -> dict:
    response = user.post(f"/api/carts/{cart['id']}/lines", json={"productId": product["id"], "quantity": quantity})
    assert response.status_code == 200, response.json
    return response.json


def pay(user: StoreClient, cart: dict, *payments) -> dict:
    """payments: (method, amount) pairs; none pays the grand total in cash."""
    total = user.get(f"/api/carts/{cart['id']}").json["totals"]["grandTotal"]
    body = [{"method": method, "amount": amount, "reference": None} for method, amount in payments] or [
        {"method": "Cash", "amount": total}
    ]
    response = user.post(f"/api/carts/{cart['id']}/checkout", json={"payments": body})
    assert response.status_code == 201, response.json
    return response.json


def cart_with(user: StoreClient, *items, customer: dict | None = None) -> dict:
    """A new cart with (product, quantity) pairs, for the customer when given; returns the cart."""
    cart = new_cart(user, **({"customerId": customer["id"]} if customer else {}))
    for product, quantity in items:
        cart = add_line(user, cart, product, quantity)
    return cart


def sell(user: StoreClient, *items, customer: dict | None = None) -> dict:
    """A paid sale of (product, quantity) pairs, in cash; returns the invoice."""
    return pay(user, cart_with(user, *items, customer=customer))


@contextmanager
def statements(app):
    """The SQL statements the app runs inside the block, in order (tests/test_query_counts.py)."""
    seen = []

    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        seen.append(statement)

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def selects(seen) -> list[str]:
    """The reads among statements()."""
    return [statement for statement in seen if statement.lstrip().upper().startswith("SELECT")]
