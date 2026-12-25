import pytest

from tests.conftest import PASSWORD, WEAK_PASSWORD, sign_in

NEW_USER = {"displayName": "Priya Patel", "email": "priya@kirana.example", "role": "Manager", "password": PASSWORD}


def test_the_owner_adds_a_user(client, owner):
    response = owner.post("/api/users", json=NEW_USER)

    assert response.status_code == 201
    user = response.json
    assert {key: user[key] for key in ("email", "displayName", "role", "isActive", "lastSignInAtUtc", "hasPin", "pinLocked")} == {
        "email": "priya@kirana.example",
        "displayName": "Priya Patel",
        "role": "Manager",
        "isActive": True,
        "lastSignInAtUtc": None,
        "hasPin": False,
        "pinLocked": False,
    }
    assert user["createdAtUtc"].endswith("Z")
    manager = sign_in(client, "priya@kirana.example")
    assert manager.store == owner.store


def test_roles_are_read_in_any_case(owner):
    assert owner.post("/api/users", json={**NEW_USER, "role": "cashier"}).json["role"] == "Cashier"


def test_a_new_cashier_has_no_pin_until_the_owner_sets_one(owner):
    user = owner.post("/api/users", json={**NEW_USER, "role": "Cashier"}).json

    assert (user["hasPin"], user["pinLocked"]) == (False, False)


@pytest.mark.parametrize(
    ("field", "value", "status", "detail"),
    [
        ("role", "Owner", 400, "A new user can be a Manager or a Cashier."),
        ("role", "Boss", 400, "A new user can be a Manager or a Cashier."),
        ("role", None, 400, "A new user can be a Manager or a Cashier."),
        ("email", "asha@KIRANA.example", 409, "An account with this email address already exists."),
        ("email", "bad", 400, "Enter a valid email address."),
        ("displayName", " ", 400, "Name is required."),
        ("password", "weak", 400, WEAK_PASSWORD),
    ],
)
def test_adding_a_user_is_validated(owner, field, value, status, detail):
    response = owner.post("/api/users", json={**NEW_USER, field: value})

    assert (response.status_code, response.json["detail"]) == (status, detail)


def test_emails_are_unique_across_stores(owner, make_store):
    other_owner = make_store(email="ravi@another.example")

    response = other_owner.post("/api/users", json={**NEW_USER, "email": "asha@kirana.example"})

    assert response.status_code == 409


def test_users_list_owner_first_then_by_name(owner, add_staff):
    add_staff(owner, "Cashier", "zara Khan", email="zara@kirana.example")
    add_staff(owner, "Manager", "Amit Kumar", email="amit@kirana.example")
    add_staff(owner, "Cashier", "Bina Rao", email="bina@kirana.example")

    response = owner.get("/api/users")

    assert response.status_code == 200
    assert [(u["displayName"], u["role"]) for u in response.json] == [
        ("Asha Sharma", "Owner"),
        ("Amit Kumar", "Manager"),
        ("Bina Rao", "Cashier"),
        ("zara Khan", "Cashier"),
    ]


def test_signing_in_records_the_time(owner, cashier):
    users = {u["displayName"]: u for u in owner.get("/api/users").json}

    assert users["Amit Kumar"]["lastSignInAtUtc"].endswith("Z")


def test_the_owner_edits_a_user(owner, cashier):
    response = owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit K.", "role": "Manager", "isActive": True})

    assert response.status_code == 200
    assert (response.json["displayName"], response.json["role"], response.json["isActive"]) == ("Amit K.", "Manager", True)


def test_leaving_out_role_and_active_keeps_them(owner, cashier):
    response = owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit K."})

    assert (response.json["role"], response.json["isActive"]) == ("Cashier", True)


@pytest.mark.parametrize(
    "body",
    [
        {"displayName": "Asha Sharma", "role": "Manager", "isActive": True},
        {"displayName": "Asha Sharma", "role": "Owner", "isActive": False},
    ],
)
def test_the_owner_cant_be_demoted_or_deactivated(owner, body):
    response = owner.put(f"/api/users/{owner.user['id']}", json=body)

    assert (response.status_code, response.json["detail"]) == (400, "The store's owner can't be given another role or deactivated.")


def test_the_owner_can_rename_themselves(owner):
    response = owner.put(f"/api/users/{owner.user['id']}", json={"displayName": "Asha S.", "role": "Owner", "isActive": True})

    assert (response.status_code, response.json["displayName"]) == (200, "Asha S.")


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"displayName": "Amit", "role": "Owner"}, "A store has one owner. Choose Manager or Cashier."),
        ({"displayName": "Amit", "role": "Boss"}, "Choose Manager or Cashier."),
        ({"displayName": "Amit", "isActive": "no"}, "isActive must be true or false."),
        ({"displayName": ""}, "Name is required."),
    ],
)
def test_editing_a_user_is_validated(owner, cashier, body, detail):
    response = owner.put(f"/api/users/{cashier.user['id']}", json=body)

    assert (response.status_code, response.json["detail"]) == (400, detail)


def test_reset_password_validates_the_password(owner, cashier):
    response = owner.post(f"/api/users/{cashier.user['id']}/reset-password", json={"newPassword": "short"})

    assert response.status_code == 400
    assert cashier.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("user_id", ["999", "abc", "0"])
def test_unknown_users_are_404(owner, user_id):
    assert owner.put(f"/api/users/{user_id}", json={"displayName": "X"}).status_code == 404
    assert owner.post(f"/api/users/{user_id}/reset-password", json={"newPassword": "NewSecret456"}).status_code == 404
