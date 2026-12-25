"""flask init-dev-db and flask seed-demo (DESIGN.md 7)."""

from sales_service import create_app
from sales_service.extensions.database import db
from tests.conftest import APP_CONFIG, REGISTRATION, sign_in

DEMO_PASSWORD = "Demo@123"


def test_seed_demo_loads_the_demo_store(app, client):
    result = app.test_cli_runner().invoke(args=["seed-demo"])

    assert result.exit_code == 0, result.output
    assert "Added: Store Sharma General Store (STR-000001)" in result.output
    owner = sign_in(client, "owner@saleshub.demo", DEMO_PASSWORD)
    assert owner.store == {"id": "1", "storeCode": "STR-000001", "businessName": "Sharma General Store"}
    store = owner.get("/api/store").json
    assert (store["gstNumber"], store["city"], store["cashierMaxDiscountPercent"], store["retailerLink"]) == ("27ABCDE1234F1Z5", "Pune", 10.0, None)
    assert [(u["email"], u["displayName"], u["role"]) for u in owner.get("/api/users").json] == [
        ("owner@saleshub.demo", "Rahul Sharma", "Owner"),
        ("cashier@saleshub.demo", "Amit Kumar", "Cashier"),
        ("manager@saleshub.demo", "Priya Patel", "Manager"),
    ]

    products = owner.get("/api/products?pageSize=100").json
    assert 28 <= products["totalCount"] <= 35
    assert {p["gstRate"] for p in products["items"]} == {0.0, 5.0, 18.0, 40.0}
    assert all(len(p["barcode"]) == 13 and p["hsnCode"] for p in products["items"])
    low = owner.get("/api/products?lowStock=true").json["items"]
    assert 2 <= len(low) <= 6
    first = products["items"][0]
    assert [(m["kind"], m["quantityChange"]) for m in owner.get(f"/api/products/{first['id']}/stock-movements").json["items"]] == [
        ("Opening", first["stockOnHand"])
    ]

    customers = owner.get("/api/customers").json["items"]
    assert len(customers) == 5
    assert len([c for c in customers if c["gstNumber"]]) == 1

    held = owner.get("/api/carts?status=Held").json
    assert [(c["label"], c["customerName"], c["createdBy"]) for c in held] == [("Back in 10 minutes", "Sunita Kulkarni", "Amit Kumar")]
    assert held[0]["grandTotal"] > 0


def test_seed_demo_is_idempotent(app, client):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed-demo"])

    again = runner.invoke(args=["seed-demo"])

    assert again.exit_code == 0
    assert "The demo data is already there." in again.output
    owner = sign_in(client, "owner@saleshub.demo", DEMO_PASSWORD)
    assert len(owner.get("/api/users").json) == 3
    assert owner.get("/api/customers").json["totalCount"] == 5
    assert len(owner.get("/api/carts?status=Held").json) == 1


def test_the_demo_staff_can_sell(app, client):
    app.test_cli_runner().invoke(args=["seed-demo"])
    cashier = sign_in(client, "cashier@saleshub.demo", DEMO_PASSWORD)
    held = cashier.get("/api/carts?status=Held").json[0]

    resumed = cashier.post(f"/api/carts/{held['id']}/resume").json
    invoice = cashier.post(f"/api/carts/{held['id']}/checkout", json={"payments": [{"method": "Cash", "amount": 1000}]})

    assert resumed["status"] == "Open"
    assert invoice.status_code == 201, invoice.json
    assert (invoice.json["invoiceNumber"], invoice.json["customer"]["name"]) == ("INV-000001", "Sunita Kulkarni")
    # The demo bill's tax summary has several rates.
    assert [row["gstRate"] for row in invoice.json["taxSummary"]] == [0.0, 5.0, 40.0]
    assert sign_in(client, "manager@saleshub.demo", DEMO_PASSWORD).user["role"] == "Manager"


def test_init_dev_db_then_seed_on_a_sqlite_file(tmp_path):
    """The local demo in the README: a fresh SQLite file, its tables, the demo data, and the owner signing in."""
    database = tmp_path / "sales-dev.db"
    app = create_app({**APP_CONFIG, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database.as_posix()}"})
    runner = app.test_cli_runner()
    try:
        created = runner.invoke(args=["init-dev-db"])
        seeded = runner.invoke(args=["seed-demo"])

        assert created.exit_code == 0, created.output
        assert seeded.exit_code == 0, seeded.output
        assert database.exists() and (tmp_path / "sales-dev.supplier.db").exists() and (tmp_path / "sales-dev.retailer.db").exists()
        owner = sign_in(app.test_client(), "owner@saleshub.demo", DEMO_PASSWORD)
        assert owner.get("/api/auth/me").json["store"]["storeCode"] == "STR-000001"
        # The supplier stand-ins exist (empty), so the import screens answer rather than fail.
        assert owner.get("/api/purchase-invoices").json["detail"] == "Link the store to its Retailer Portal account first."
    finally:
        with app.app_context():
            db.engine.dispose()


def test_the_demo_cashier_signs_in_on_a_till_with_pin_2580(app, client):
    result = app.test_cli_runner().invoke(args=["seed-demo"])
    assert "the cashier's PIN is 2580" in result.output
    owner = sign_in(client, "owner@saleshub.demo", DEMO_PASSWORD)
    # No till is seeded: the owner or manager sets one up.
    assert owner.get("/api/tills").json == []
    key = owner.post("/api/tills", json={"name": "Counter 1"}).json["tillKey"]

    cashiers = client.get("/api/tills/current", headers={"X-Till-Key": key}).json["cashiers"]
    response = client.post("/api/auth/pin-login", headers={"X-Till-Key": key}, json={"userId": cashiers[0]["id"], "pin": "2580"})

    assert [(c["displayName"], c["pinLocked"]) for c in cashiers] == [("Amit Kumar", False)]
    assert response.status_code == 200, response.json
    assert (response.json["user"]["email"], response.json["user"]["hasPin"]) == ("cashier@saleshub.demo", True)
    assert {u["email"]: u["hasPin"] for u in owner.get("/api/users").json} == {
        "owner@saleshub.demo": False,
        "manager@saleshub.demo": False,
        "cashier@saleshub.demo": True,
    }


def test_seeding_gives_a_demo_cashier_without_a_pin_one_and_keeps_a_changed_one(app, client):
    runner = app.test_cli_runner()
    runner.invoke(args=["seed-demo"])
    owner = sign_in(client, "owner@saleshub.demo", DEMO_PASSWORD)
    cashier_id = next(u["id"] for u in owner.get("/api/users").json if u["role"] == "Cashier")
    key = owner.post("/api/tills", json={"name": "Counter 1"}).json["tillKey"]

    # Seeded before PINs existed: no PIN. Seeding again sets it.
    owner.delete(f"/api/users/{cashier_id}/pin")
    again = runner.invoke(args=["seed-demo"])
    assert "Added: PIN 2580 for cashier@saleshub.demo." in again.output
    # A PIN changed since is kept.
    owner.put(f"/api/users/{cashier_id}/pin", json={"pin": "4826"})
    assert "The demo data is already there." in runner.invoke(args=["seed-demo"]).output

    login = client.post("/api/auth/pin-login", headers={"X-Till-Key": key}, json={"userId": cashier_id, "pin": "4826"})
    assert login.status_code == 200


def test_the_demo_store_is_verified(app):
    app.test_cli_runner().invoke(args=["seed-demo"])

    from sales_service.stores.models import Store

    with app.app_context():
        assert db.session.get(Store, 1).email_verified_at is not None


def test_the_demo_store_records_no_privacy_consent(app):
    """Nobody accepted the privacy policy for the demo store: it was seeded, not registered (DESIGN.md 3.7)."""
    app.test_cli_runner().invoke(args=["seed-demo"])

    from sales_service.stores.models import Store

    with app.app_context():
        store = db.session.get(Store, 1)
        assert (store.privacy_policy_version, store.privacy_policy_accepted_at, store.marketing_opt_in) == (None, None, False)


def test_seeding_verifies_a_pending_demo_store(app, client):
    """Someone registered the demo owner's email in the app and never verified it: the demo data still signs in."""
    response = client.post("/api/auth/register", json={**REGISTRATION, "email": "owner@saleshub.demo", "password": DEMO_PASSWORD})
    assert response.status_code == 201

    result = app.test_cli_runner().invoke(args=["seed-demo"])

    assert result.exit_code == 0, result.output
    assert "Sharma Kirana Store's email verified" in result.output
    assert sign_in(client, "owner@saleshub.demo", DEMO_PASSWORD).store["storeCode"] == "STR-000001"
    assert sign_in(client, "cashier@saleshub.demo", DEMO_PASSWORD).user["role"] == "Cashier"
