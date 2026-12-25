"""Linking the store to its Retailer Portal account (DESIGN.md 3.8), with retailer_link replaced or faked."""

import pytest

from sales_service import retailer_link
from sales_service.retailer_link import RetailerAccount
from tests.unit.test_retailer_link import FakeRetailerService

LINK = {"email": "asha@kirana.example", "password": "RetailerPass1"}


@pytest.fixture
def retailer_service(monkeypatch):
    """Replaces the call to retailer-service and records what it was asked."""
    calls = []
    outcome = {"result": RetailerAccount(42, "RTL-000042", "Sharma Kirana Store")}

    def fake(base_url, email, password, timeout=10):
        calls.append((base_url, email, password))
        if isinstance(outcome["result"], Exception):
            raise outcome["result"]
        return outcome["result"]

    monkeypatch.setattr(retailer_link, "verify_account", fake)
    return calls, outcome


def test_the_owner_links_the_store(owner, cashier, retailer_service):
    calls, _ = retailer_service

    response = owner.post("/api/store/retailer-link", json=LINK)

    assert response.status_code == 200
    link = response.json["retailerLink"]
    assert (link["retailerId"], link["retailerCode"], link["businessName"]) == ("42", "RTL-000042", "Sharma Kirana Store")
    assert link["linkedAtUtc"].endswith("Z")
    assert calls == [("http://retailer-service.test/", "asha@kirana.example", "RetailerPass1")]
    # Everyone sees it.
    assert cashier.get("/api/store").json["retailerLink"] == link


def test_the_password_is_never_stored(app, owner, retailer_service):
    from sqlalchemy import text

    from sales_service.extensions.database import db

    owner.post("/api/store/retailer-link", json=LINK)

    with app.app_context():
        row = db.session.execute(text("SELECT * FROM stores")).mappings().one()
    assert "RetailerPass1" not in " ".join(str(value) for value in row.values())


def test_wrong_details_are_400(owner, retailer_service):
    _, outcome = retailer_service
    outcome["result"] = retailer_link.WrongCredentials()

    response = owner.post("/api/store/retailer-link", json=LINK)

    assert (response.status_code, response.json["detail"]) == (400, "The Retailer Portal didn't accept that email and password.")
    assert owner.get("/api/store").json["retailerLink"] is None


RETAILER_NOT_VERIFIED = (
    "That Retailer Portal account hasn't verified its email address yet. "
    "Sign in to the Retailer Portal once to verify it, then link again."
)


def test_an_account_that_hasnt_verified_its_email_is_400(owner, retailer_service):
    _, outcome = retailer_service
    outcome["result"] = retailer_link.EmailNotVerified()

    response = owner.post("/api/store/retailer-link", json=LINK)

    assert (response.status_code, response.json["title"], response.json["detail"]) == (400, "Retailer Portal not linked", RETAILER_NOT_VERIFIED)
    assert owner.get("/api/store").json["retailerLink"] is None


def test_an_unverified_account_at_a_fake_retailer_service(app, owner):
    body = {"type": "about:blank", "title": "Sign-in failed", "status": 403, "detail": "Verify your email address to finish registering.", "code": "email_not_verified"}
    with FakeRetailerService(login_status=403, login_body=body) as fake:
        app.config["RETAILER_SERVICE_URL"] = fake.url
        response = owner.post("/api/store/retailer-link", json=LINK)

    assert (response.status_code, response.json["detail"]) == (400, RETAILER_NOT_VERIFIED)


def test_retailer_service_unreachable_is_502(owner, retailer_service):
    _, outcome = retailer_service
    outcome["result"] = retailer_link.RetailerServiceUnavailable("connection refused")

    response = owner.post("/api/store/retailer-link", json=LINK)

    assert (response.status_code, response.json["detail"]) == (502, "The Retailer Portal can't be reached right now. Please try again later.")


def test_linking_without_a_retailer_service_url_is_503(app, owner, retailer_service):
    calls, _ = retailer_service
    app.config["RETAILER_SERVICE_URL"] = None

    response = owner.post("/api/store/retailer-link", json=LINK)

    assert (response.status_code, response.json["detail"]) == (503, "Linking to the Retailer Portal isn't set up on this server.")
    assert calls == []


@pytest.mark.parametrize("body", [{"email": "asha@kirana.example"}, {"password": "x"}, {"email": " ", "password": "x"}])
def test_email_and_password_are_required(owner, retailer_service, body):
    response = owner.post("/api/store/retailer-link", json=body)

    assert (response.status_code, response.json["detail"]) == (400, "Enter the Retailer Portal account's email and password.")


def test_unlink(owner, retailer_service):
    owner.post("/api/store/retailer-link", json=LINK)

    response = owner.delete("/api/store/retailer-link")

    assert (response.status_code, response.json["retailerLink"]) == (200, None)
    assert owner.get("/api/purchase-invoices").status_code == 409


def test_linking_again_replaces_the_link(owner, retailer_service):
    _, outcome = retailer_service
    owner.post("/api/store/retailer-link", json=LINK)
    outcome["result"] = RetailerAccount(7, "RTL-000007", "Another Account")

    response = owner.post("/api/store/retailer-link", json=LINK)

    assert response.json["retailerLink"]["retailerCode"] == "RTL-000007"


def test_linking_through_a_fake_retailer_service(app, owner):
    """The real HTTP call, against a stand-in retailer-service listening on 127.0.0.1."""
    with FakeRetailerService() as fake:
        app.config["RETAILER_SERVICE_URL"] = fake.url
        response = owner.post("/api/store/retailer-link", json=LINK)

    assert response.status_code == 200
    assert response.json["retailerLink"]["retailerId"] == "42"
    assert [path for path, _, _ in fake.requests] == ["/api/auth/login", "/api/auth/logout"]


def test_a_refusing_fake_retailer_service(app, owner):
    with FakeRetailerService(login_status=401, login_body={"detail": "Invalid email or password."}) as fake:
        app.config["RETAILER_SERVICE_URL"] = fake.url
        response = owner.post("/api/store/retailer-link", json=LINK)

    assert response.status_code == 400


# ---- Delivery location (DESIGN.md 3.8) -----------------------------------------------------------------------------

LOCATION_PATH = "/api/store/retailer-link/delivery-location"
NOT_A_WAREHOUSE = "Stock delivered to a warehouse can't be sold at the counter. Choose the business address or a store location."
CHOOSE = "Choose the business address or one of the Retailer Portal's store locations."


@pytest.fixture
def locations(retailer):
    """Retailer Portal account 42's profile and locations, and another account's store."""
    retailer.add_retailer(42, address="12 MG Road", city="Pune")
    retailer.add_retailer(7, "Another Retailer")

    class Locations:
        camp = retailer.add_location(42, "Camp Store", address="3 East Street")
        warehouse = retailer.add_location(42, "Bhosari Warehouse", "Warehouse")
        aundh = retailer.add_location(42, "aundh store", address="9 ITI Road")
        elsewhere = retailer.add_location(7, "Another Retailer's Store")

    return Locations


def _choose(owner, location_type, location_id=None):
    return owner.put(LOCATION_PATH, json={"type": location_type, "locationId": str(location_id) if location_id else None})


def test_linking_leaves_the_delivery_location_to_choose(owner, retailer_service):
    response = owner.post("/api/store/retailer-link", json=LINK)

    assert response.json["retailerLink"]["deliveryLocation"] is None


def test_the_choices_are_the_business_address_then_store_locations(owner, retailer_service, locations):
    owner.post("/api/store/retailer-link", json=LINK)

    response = owner.get("/api/store/retailer-link/delivery-locations")

    assert response.status_code == 200
    # Warehouses and other accounts' locations aren't offered; stores sort by name, ignoring case.
    assert response.json == [
        {"type": "Profile", "locationId": None, "name": "Sharma Kirana Store", "address": "12 MG Road", "city": "Pune"},
        {"type": "Store", "locationId": str(locations.aundh), "name": "aundh store", "address": "9 ITI Road", "city": "Pune"},
        {"type": "Store", "locationId": str(locations.camp), "name": "Camp Store", "address": "3 East Street", "city": "Pune"},
    ]


def test_the_owner_chooses_a_store_location_or_the_business_address(owner, cashier, retailer_service, locations):
    owner.post("/api/store/retailer-link", json=LINK)

    store = _choose(owner, "Store", locations.camp)

    assert store.status_code == 200
    expected = {"type": "Store", "locationId": str(locations.camp), "name": "Camp Store"}
    assert store.json["retailerLink"]["deliveryLocation"] == expected
    assert cashier.get("/api/store").json["retailerLink"]["deliveryLocation"] == expected

    profile = _choose(owner, "Profile")

    assert profile.json["retailerLink"]["deliveryLocation"] == {"type": "Profile", "locationId": None, "name": "Sharma Kirana Store"}


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"type": "Store", "locationId": "WAREHOUSE"}, 400, NOT_A_WAREHOUSE),
        ({"type": "Warehouse", "locationId": "WAREHOUSE"}, 400, NOT_A_WAREHOUSE),
        ({"type": "Store"}, 400, CHOOSE),
        ({"type": "Store", "locationId": "abc"}, 400, CHOOSE),
        ({"type": "Elsewhere"}, 400, CHOOSE),
        ({}, 400, CHOOSE),
        ({"type": "Store", "locationId": "ELSEWHERE"}, 404, "The delivery location could not be found."),
        ({"type": "Store", "locationId": "99999"}, 404, "The delivery location could not be found."),
    ],
)
def test_choosing_refusals_change_nothing(owner, retailer_service, locations, body, status, detail):
    owner.post("/api/store/retailer-link", json=LINK)
    _choose(owner, "Store", locations.camp)
    ids = {"WAREHOUSE": str(locations.warehouse), "ELSEWHERE": str(locations.elsewhere)}
    body = {key: ids.get(value, value) for key, value in body.items()}

    response = owner.put(LOCATION_PATH, json=body)

    assert (response.status_code, response.json["detail"]) == (status, detail)
    assert owner.get("/api/store").json["retailerLink"]["deliveryLocation"]["name"] == "Camp Store"


def test_a_delivery_location_belongs_to_one_store(owner, make_store, retailer_service, locations):
    owner.post("/api/store/retailer-link", json=LINK)
    _choose(owner, "Store", locations.camp)
    _choose(owner, "Profile")
    other = make_store(email="ravi@another.example")
    other.post("/api/store/retailer-link", json=LINK)

    taken = _choose(other, "Profile")
    free = _choose(other, "Store", locations.camp)

    assert (taken.status_code, taken.json["detail"]) == (409, "Another Sales Hub store already receives the deliveries to Sharma Kirana Store.")
    assert free.status_code == 200
    assert _choose(other, "Store", locations.camp).status_code == 200  # choosing its own again is fine
    assert _choose(owner, "Store", locations.camp).json["detail"] == "Another Sales Hub store already receives the deliveries to Camp Store."


def test_choosing_needs_a_link(owner, retailer_service, locations):
    for response in (owner.get("/api/store/retailer-link/delivery-locations"), _choose(owner, "Profile")):
        assert (response.status_code, response.json["detail"]) == (409, "Link the store to its Retailer Portal account first.")


def test_relinking_the_same_account_keeps_the_location_and_another_clears_it(owner, retailer_service, locations):
    _, outcome = retailer_service
    owner.post("/api/store/retailer-link", json=LINK)
    _choose(owner, "Store", locations.camp)

    same = owner.post("/api/store/retailer-link", json=LINK)
    outcome["result"] = RetailerAccount(7, "RTL-000007", "Another Retailer")
    other = owner.post("/api/store/retailer-link", json=LINK)

    assert same.json["retailerLink"]["deliveryLocation"]["name"] == "Camp Store"
    assert other.json["retailerLink"]["deliveryLocation"] is None


def test_unlinking_clears_the_location_and_frees_it(owner, make_store, retailer_service, locations):
    owner.post("/api/store/retailer-link", json=LINK)
    _choose(owner, "Store", locations.camp)

    owner.delete("/api/store/retailer-link")
    owner.post("/api/store/retailer-link", json=LINK)

    assert owner.get("/api/store").json["retailerLink"]["deliveryLocation"] is None
    other = make_store(email="ravi@another.example")
    other.post("/api/store/retailer-link", json=LINK)
    assert _choose(other, "Store", locations.camp).status_code == 200
