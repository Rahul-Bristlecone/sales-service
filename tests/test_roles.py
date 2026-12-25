"""DESIGN.md section 2: what each role may do, enforced by the service; and how staff sessions end."""

import pytest

from tests.conftest import (
    DEACTIVATED,
    ONLY_MANAGER,
    ONLY_OWNER,
    PASSWORD,
    SESSION_EXPIRED,
    add_product,
    new_cart,
    sign_in,
)

# Manager or owner (M)
MANAGER_ACTIONS = [
    ("post", "/api/products", {"name": "X", "sku": "X", "gstRate": 5, "sellingPrice": 1}),
    ("put", "/api/products/1", {"name": "X", "sku": "X", "gstRate": 5, "sellingPrice": 1}),
    ("post", "/api/products/1/stock-adjustments", {"quantityChange": 1, "reason": "Found"}),
    ("post", "/api/stock-receipts", {"lines": [{"productId": "1", "quantity": 1}]}),
    ("get", "/api/purchase-invoices", None),
    ("get", "/api/purchase-invoices/waiting-count", None),
    ("get", "/api/purchase-invoices/1", None),
    ("post", "/api/purchase-invoices/1/receive", {"lines": []}),
    ("post", "/api/purchase-invoices/1/receive-all", None),
    ("post", "/api/purchase-invoices/1/lines/1/close", {"reason": "Damaged"}),
    ("post", "/api/tills", {"name": "Counter 1"}),
]

# Owner only (O)
OWNER_ACTIONS = [
    ("put", "/api/store", {}),
    ("put", "/api/store/logo", {"contentType": "image/png", "data": "iVBORw0KGgo="}),
    ("delete", "/api/store/logo", None),
    ("post", "/api/store/retailer-link", {"email": "a@b.example", "password": "x"}),
    ("delete", "/api/store/retailer-link", None),
    ("get", "/api/store/retailer-link/delivery-locations", None),
    ("put", "/api/store/retailer-link/delivery-location", {"type": "Profile"}),
    ("get", "/api/users", None),
    ("post", "/api/users", {"displayName": "X", "email": "x@kirana.example", "role": "Cashier", "password": PASSWORD}),
    ("put", "/api/users/1", {"displayName": "X"}),
    ("post", "/api/users/1/reset-password", {"newPassword": "NewSecret456"}),
    ("put", "/api/users/1/pin", {"pin": "2580"}),
    ("delete", "/api/users/1/pin", None),
    ("get", "/api/tills", None),
    ("delete", "/api/tills/1", None),
]


def _call(user, method, path, body):
    return getattr(user, method)(path, **({"json": body} if body is not None else {}))


@pytest.mark.parametrize(("method", "path", "body"), MANAGER_ACTIONS + OWNER_ACTIONS)
def test_a_cashier_is_refused_manager_and_owner_actions(owner, cashier, method, path, body):
    add_product(owner)

    response = _call(cashier, method, path, body)

    assert response.status_code == 403
    assert response.json["detail"] == (ONLY_OWNER if (method, path, body) in OWNER_ACTIONS else ONLY_MANAGER)


@pytest.mark.parametrize(("method", "path", "body"), OWNER_ACTIONS)
def test_a_manager_is_refused_owner_actions(manager, method, path, body):
    response = _call(manager, method, path, body)

    assert (response.status_code, response.json["detail"]) == (403, ONLY_OWNER)


def test_a_manager_can_manage_products(manager):
    product = add_product(manager)

    assert manager.post(f"/api/products/{product['id']}/stock-adjustments", json={"quantityChange": -1, "reason": "Damaged"}).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/api/products"), ("get", "/api/customers"), ("get", "/api/invoices"), ("get", "/api/carts"), ("get", "/api/store"), ("get", "/api/auth/me")],
)
def test_everyone_can_sell_and_look_things_up(cashier, method, path):
    assert getattr(cashier, method)(path).status_code == 200


def test_a_cashier_can_sell(owner, cashier):
    product = add_product(owner)
    cart = new_cart(cashier)

    assert cashier.post(f"/api/carts/{cart['id']}/lines", json={"productId": product["id"], "quantity": 2}).status_code == 200
    assert cashier.post(f"/api/carts/{cart['id']}/checkout", json={"payments": [{"method": "Cash", "amount": 20}]}).status_code == 201


def test_a_deactivated_users_token_stops_working(client, owner, cashier):
    assert cashier.get("/api/auth/me").status_code == 200

    response = owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": False})

    assert response.status_code == 200
    me = cashier.get("/api/auth/me")
    assert (me.status_code, me.json["detail"]) == (401, SESSION_EXPIRED)
    login = client.post("/api/auth/login", json={"email": cashier.user["email"], "password": PASSWORD})
    assert (login.status_code, login.json["detail"]) == (403, DEACTIVATED)


def test_a_reactivated_user_signs_in_again_but_old_tokens_stay_dead(client, owner, cashier):
    path = f"/api/users/{cashier.user['id']}"
    owner.put(path, json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": False})
    owner.put(path, json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": True})

    assert cashier.get("/api/auth/me").status_code == 401
    assert sign_in(client, cashier.user["email"]).get("/api/auth/me").status_code == 200


def test_a_role_change_takes_effect_on_the_next_request(owner, cashier):
    assert cashier.get("/api/users").status_code == 403

    owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit Kumar", "role": "Manager", "isActive": True})

    # The same token: the role is read from the database on every request.
    assert cashier.post("/api/products", json={"name": "Salt", "sku": "SALT", "gstRate": 0, "sellingPrice": 28}).status_code == 201
    assert cashier.get("/api/auth/me").json["user"]["role"] == "Manager"

    owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": True})
    assert cashier.post("/api/products", json={"name": "Sugar", "sku": "SUGAR", "gstRate": 5, "sellingPrice": 55}).status_code == 403


def test_a_password_reset_ends_the_users_sessions(client, owner, cashier):
    response = owner.post(f"/api/users/{cashier.user['id']}/reset-password", json={"newPassword": "Reset4567"})

    assert response.status_code == 204
    assert cashier.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json={"email": cashier.user["email"], "password": PASSWORD}).status_code == 401
    assert sign_in(client, cashier.user["email"], "Reset4567").get("/api/auth/me").status_code == 200


def test_other_users_keep_their_sessions(owner, manager, cashier):
    owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": False})

    assert manager.get("/api/auth/me").status_code == 200
    assert owner.get("/api/auth/me").status_code == 200
