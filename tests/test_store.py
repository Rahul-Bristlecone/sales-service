import pytest

STORE_BODY = {
    "contactPerson": "Asha Sharma",
    "email": "counter@kirana.example",
    "phone": "+91 20 2445 1188",
    "address": "14 MG Road",
    "city": "Pune",
    "state": "Maharashtra",
    "country": "India",
    "postalCode": "411001",
    "gstNumber": "27abcde1234f1z5",
    "receiptFooter": "Thank you! Visit again.",
    "cashierMaxDiscountPercent": 7.5,
}


def test_everyone_sees_the_store(cashier):
    response = cashier.get("/api/store")

    assert response.status_code == 200
    assert response.json == {
        "id": "1",
        "storeCode": "STR-000001",
        "businessName": "Sharma Kirana Store",
        "contactPerson": "Asha Sharma",
        "email": "asha@kirana.example",
        "phone": "+91 98765 43210",
        "address": "12 MG Road",
        "city": "Pune",
        "state": "Maharashtra",
        "country": "India",
        "postalCode": "411001",
        "gstNumber": "27ABCDE1234F1Z5",
        "receiptFooter": "",
        "cashierMaxDiscountPercent": 10.0,
        "retailerLink": None,
    }


def test_the_owner_edits_details_footer_and_discount_limit(owner):
    response = owner.put("/api/store", json=STORE_BODY)

    assert response.status_code == 200
    store = response.json
    assert (store["businessName"], store["email"], store["address"], store["gstNumber"]) == (
        "Sharma Kirana Store",
        "counter@kirana.example",
        "14 MG Road",
        "27ABCDE1234F1Z5",
    )
    assert (store["receiptFooter"], store["cashierMaxDiscountPercent"]) == ("Thank you! Visit again.", 7.5)
    assert store["storeCode"] == "STR-000001"
    assert owner.get("/api/store").json == store


@pytest.mark.parametrize("name", [None, "", "  ", "Sharma Kirana Store", " Sharma Kirana Store "])
def test_the_business_name_may_be_sent_unchanged_or_left_out(owner, name):
    # DESIGN.md 3.7: the registered name stays; older clients that send it unchanged still save.
    response = owner.put("/api/store", json={**STORE_BODY, "businessName": name})

    assert (response.status_code, response.json["businessName"]) == (200, "Sharma Kirana Store")


def test_the_business_name_cant_be_changed_after_registering(owner):
    response = owner.put("/api/store", json={**STORE_BODY, "businessName": "Sharma Kirana & Sons", "receiptFooter": "New"})

    assert (response.status_code, response.json["title"], response.json["detail"]) == (
        400, "Store not saved", "The business name can't be changed after registering.",
    )
    store = owner.get("/api/store").json
    assert (store["businessName"], store["receiptFooter"]) == ("Sharma Kirana Store", "")
    assert owner.get("/api/auth/me").json["store"]["businessName"] == "Sharma Kirana Store"


def test_leaving_out_the_discount_limit_keeps_it(owner):
    body = {key: value for key, value in STORE_BODY.items() if key != "cashierMaxDiscountPercent"}

    assert owner.put("/api/store", json=body).json["cashierMaxDiscountPercent"] == 10.0


def test_an_empty_footer_is_allowed(owner):
    assert owner.put("/api/store", json={**STORE_BODY, "receiptFooter": ""}).json["receiptFooter"] == ""


def test_the_gstin_can_be_cleared(owner):
    # A store below the GST threshold has none (DESIGN.md 3.7); its bills then print no GSTIN line.
    assert owner.put("/api/store", json={**STORE_BODY, "gstNumber": " "}).json["gstNumber"] == ""


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("cashierMaxDiscountPercent", 101, "The cashier discount limit must be between 0 and 100%."),
        ("cashierMaxDiscountPercent", -1, "The cashier discount limit must be between 0 and 100%."),
        ("cashierMaxDiscountPercent", "ten", "The cashier discount limit must be between 0 and 100%."),
        ("cashierMaxDiscountPercent", None, "The cashier discount limit must be between 0 and 100%."),
        ("email", "nope", "Enter a valid email address."),
        ("gstNumber", "27ABCDE", "The GST number is not a valid GSTIN."),
        ("receiptFooter", "x" * 501, "Receipt footer must be 500 characters or fewer."),
        # Every detail but the GSTIN is required, as at registration; the Store page checks the same (DESIGN.md 3.7).
        ("contactPerson", " ", "Contact person is required."),
        ("email", None, "Email is required."),
        ("phone", "", "Phone number is required."),
        ("address", None, "Address is required."),
        ("city", " ", "City is required."),
        ("state", "", "State is required."),
        ("country", None, "Country is required."),
        ("postalCode", "", "Postal code is required."),
        ("phone", "12345678", "Enter a valid phone number."),
        ("postalCode", "41", "Enter a valid postal code."),
    ],
)
def test_store_validation(owner, field, value, detail):
    response = owner.put("/api/store", json={**STORE_BODY, field: value})

    assert (response.status_code, response.json["detail"]) == (400, detail)


@pytest.mark.parametrize("limit", [0, 100])
def test_the_limit_can_be_0_or_100(owner, limit):
    assert owner.put("/api/store", json={**STORE_BODY, "cashierMaxDiscountPercent": limit}).json["cashierMaxDiscountPercent"] == limit
