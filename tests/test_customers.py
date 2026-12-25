import pytest

from tests.conftest import add_customer

CUSTOMER = {
    "name": "Shree Ganesh Caterers",
    "phone": "+91 20 2445 6789",
    "email": "accounts@shreeganesh.example",
    "gstNumber": "27aakfs1234l1z9",
    "address": "Plot 7, Market Yard, Pune",
}


def test_anyone_adds_a_customer(cashier):
    response = cashier.post("/api/customers", json=CUSTOMER)

    assert response.status_code == 201
    customer = response.json
    assert {key: value for key, value in customer.items() if key not in ("id", "createdAtUtc")} == {
        **CUSTOMER,
        "gstNumber": "27AAKFS1234L1Z9",
    }
    assert customer["createdAtUtc"].endswith("Z")
    assert cashier.get(f"/api/customers/{customer['id']}").json == customer


def test_only_the_name_is_required(cashier):
    customer = add_customer(cashier, name="Walk-in Regular", phone="", email=None)

    assert (customer["phone"], customer["email"], customer["gstNumber"], customer["address"]) == (None, None, None, None)


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("name", " ", "Name is required."),
        ("phone", "12", "Enter a valid phone number."),
        ("email", "nope", "Enter a valid email address."),
        ("gstNumber", "27AAKFS", "The GST number is not a valid GSTIN."),
        ("address", "x" * 501, "Address must be 500 characters or fewer."),
    ],
)
def test_customer_validation(cashier, field, value, detail):
    response = cashier.post("/api/customers", json={**CUSTOMER, field: value})

    assert (response.status_code, response.json["detail"]) == (400, detail)


def test_phone_numbers_are_unique_in_the_store(cashier, owner, make_store):
    add_customer(cashier)

    duplicate = cashier.post("/api/customers", json={"name": "Someone Else", "phone": "+91 98220 11223"})
    without_phone = [cashier.post("/api/customers", json={"name": f"No phone {n}"}).status_code for n in range(2)]
    other_store = make_store(email="ravi@another.example").post("/api/customers", json={"name": "Sunita", "phone": "+91 98220 11223"})

    assert (duplicate.status_code, duplicate.json["detail"]) == (409, "Another customer already has the phone number +91 98220 11223.")
    assert without_phone == [201, 201]
    assert other_store.status_code == 201


def test_update_a_customer(cashier):
    customer = add_customer(cashier)

    response = cashier.put(f"/api/customers/{customer['id']}", json={**CUSTOMER, "name": "Sunita K."})

    assert response.status_code == 200
    assert (response.json["name"], response.json["phone"], response.json["createdAtUtc"]) == ("Sunita K.", CUSTOMER["phone"], customer["createdAtUtc"])


def test_update_keeps_its_own_phone_but_not_anothers(cashier):
    first = add_customer(cashier)
    second = add_customer(cashier, name="Arjun Mehta", phone="+91 99700 44556")

    assert cashier.put(f"/api/customers/{first['id']}", json={"name": "Sunita", "phone": first["phone"]}).status_code == 200
    assert cashier.put(f"/api/customers/{second['id']}", json={"name": "Arjun", "phone": first["phone"]}).status_code == 409


def test_list_by_name_with_search(cashier):
    add_customer(cashier, name="sunita Kulkarni", phone="+91 98220 11223", email="sunita@example.com")
    add_customer(cashier, name="Arjun Mehta", phone="+91 99700 44556")
    add_customer(cashier, name="Vikram Joshi", phone="+91 97654 32109", email="vikram.joshi@example.com")

    def names(query=""):
        return [c["name"] for c in cashier.get(f"/api/customers{query}").json["items"]]

    assert names() == ["Arjun Mehta", "sunita Kulkarni", "Vikram Joshi"]
    assert names("?search=SUNITA") == ["sunita Kulkarni"]
    assert names("?search=99700") == ["Arjun Mehta"]
    assert names("?search=joshi@") == ["Vikram Joshi"]
    assert names("?search=example.com") == ["sunita Kulkarni", "Vikram Joshi"]
    paged = cashier.get("/api/customers?pageSize=2&page=2").json
    assert (paged["totalCount"], [c["name"] for c in paged["items"]]) == (3, ["Vikram Joshi"])


@pytest.mark.parametrize("customer_id", ["999", "abc"])
def test_unknown_customers_are_404(cashier, customer_id):
    assert cashier.get(f"/api/customers/{customer_id}").status_code == 404
    assert cashier.put(f"/api/customers/{customer_id}", json=CUSTOMER).status_code == 404
