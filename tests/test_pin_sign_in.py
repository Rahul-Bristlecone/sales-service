"""PIN sign-in on a till (DESIGN.md 3.9, 5.1 and 5.3): tills and their keys, PINs set by the owner, PINs changed by
the cashier, wrong PINs and locking, and signing in with a PIN."""

import hashlib
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from werkzeug.security import check_password_hash

from sales_service.auth.models import User
from sales_service.extensions.database import db
from sales_service.tills.models import Till
from tests.conftest import (
    DEACTIVATED,
    ONLY_MANAGER,
    ONLY_OWNER,
    PASSWORD,
    SESSION_EXPIRED,
    StoreClient,
    problem,
    sign_in,
    token_claims,
)

PIN = "2580"
WRONG = "1357"
NEW_PIN = "4826"

TILL_NOT_RECOGNISED = "This PC isn't set up for PIN sign-in any more. Sign in with your email and password."
PIN_UNAVAILABLE = "PIN sign-in isn't available for you. Sign in with your email and password."
PIN_LOCKED = (
    "Your PIN is locked after too many wrong tries. "
    "Sign in with your email and password, and ask the store's owner to set a new PIN."
)
PIN_FORMAT = "A PIN is 4 to 6 digits."
PIN_TOO_SIMPLE = "Choose a PIN that isn't all one digit or a run like 1234."
ONLY_CASHIERS = "Only cashiers sign in with a PIN."
NO_PIN = "You don't have a PIN yet. Ask the store's owner to set one."
NAME_RULE = "Give the till a name of up to 60 characters."

NOT_RECOGNISED = (401, "till_not_recognised", "PIN sign-in unavailable", TILL_NOT_RECOGNISED)
UNAVAILABLE = (403, "pin_unavailable", "Sign-in failed", PIN_UNAVAILABLE)
LOCKED_AT_SIGN_IN = (403, "pin_locked", "Sign-in failed", PIN_LOCKED)
LOCKED_AT_CHANGE = (403, "pin_locked", "PIN not changed", PIN_LOCKED)


def _wrong_at_sign_in(left: int) -> tuple:
    return 401, "wrong_pin", "Sign-in failed", f"Wrong PIN. {left} more wrong {'try' if left == 1 else 'tries'} will lock it."


def _wrong_at_change(left: int) -> tuple:
    return 400, "wrong_pin", "PIN not changed", _wrong_at_sign_in(left)[3]


def _set_up_till(user: StoreClient, name: str = "Counter 1") -> dict:
    response = user.post("/api/tills", json={"name": name})
    assert response.status_code == 201, response.json
    return response.json


def _till(key: str) -> dict:
    return {"X-Till-Key": key}


def _current(client, key: str):
    return client.get("/api/tills/current", headers=_till(key))


def _pin_login(client, key: str, user: StoreClient | str, pin=PIN):
    user_id = user if isinstance(user, str) else user.user["id"]
    return client.post("/api/auth/pin-login", headers=_till(key), json={"userId": user_id, "pin": pin})


def _pin_session(client, key: str, user: StoreClient, pin=PIN) -> StoreClient:
    response = _pin_login(client, key, user, pin)
    assert response.status_code == 200, response.json
    return StoreClient.signed_in(client, response.json)


def _set_pin(owner: StoreClient, user: StoreClient, pin=PIN) -> dict:
    response = owner.put(f"/api/users/{user.user['id']}/pin", json={"pin": pin})
    assert response.status_code == 200, response.json
    return response.json


def _change_pin(user: StoreClient, current, new):
    return user.put("/api/auth/pin", json={"currentPin": current, "newPin": new})


def _lock(client, key: str, user: StoreClient) -> None:
    for _ in range(5):
        response = _pin_login(client, key, user, WRONG)
    assert problem(response) == LOCKED_AT_SIGN_IN


def _listed(owner: StoreClient, user: StoreClient) -> dict:
    return next(u for u in owner.get("/api/users").json if u["id"] == user.user["id"])


def _edit(owner: StoreClient, user: StoreClient, **fields):
    response = owner.put(f"/api/users/{user.user['id']}", json={"displayName": user.user["displayName"], **fields})
    assert response.status_code == 200, response.json
    return response.json


@pytest.fixture
def till(owner):
    return _set_up_till(owner)


@pytest.fixture
def key(till):
    return till["tillKey"]


@pytest.fixture
def amit(owner, cashier):
    """The cashier, with PIN 2580."""
    _set_pin(owner, cashier)
    return cashier


# Setting up a till


@pytest.mark.parametrize("role", ["Owner", "Manager"])
def test_an_owner_or_manager_sets_up_a_till(app, owner, add_staff, role):
    user = owner if role == "Owner" else add_staff(owner, "Manager", "Priya Patel")

    response = user.post("/api/tills", json={"name": "  Counter 1  "})

    assert response.status_code == 201
    body = response.json
    assert set(body) == {"id", "name", "tillKey"}
    assert body["name"] == "Counter 1"
    # 32 random bytes in URL-safe base64, without padding.
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", body["tillKey"])
    with app.app_context():
        row = db.session.get(Till, int(body["id"]))
        # Only the key's SHA-256 is kept.
        assert row.key_hash == hashlib.sha256(body["tillKey"].encode("ascii")).hexdigest()
        assert (row.store_id, row.created_by_id, row.name, row.last_used_at) == (
            int(user.store["id"]),
            int(user.user["id"]),
            "Counter 1",
            None,
        )


def test_every_till_gets_its_own_key(owner):
    keys = {_set_up_till(owner, f"Counter {n}")["tillKey"] for n in range(5)}

    assert len(keys) == 5


def test_a_cashier_cant_set_up_a_till(owner, cashier):
    response = cashier.post("/api/tills", json={"name": "Counter 1"})

    assert (response.status_code, response.json["detail"]) == (403, ONLY_MANAGER)
    assert owner.get("/api/tills").json == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 61, None, 7])
def test_a_till_needs_a_name_of_up_to_60_characters(owner, name):
    response = owner.post("/api/tills", json={"name": name})

    assert problem(response) == (400, None, "Till not set up", NAME_RULE)
    assert owner.get("/api/tills").json == []


def test_a_till_name_of_60_characters_after_trimming_is_fine(owner):
    assert _set_up_till(owner, "  " + "x" * 60 + "  ")["name"] == "x" * 60


def test_the_key_is_sent_only_when_the_till_is_set_up(client, owner, amit, till, key):
    for response in (owner.get("/api/tills"), _current(client, key), _pin_login(client, key, amit)):
        assert response.status_code == 200
        assert key not in response.get_data(as_text=True)


# Listing and removing tills


def test_the_owner_lists_the_stores_tills_most_recently_used_first(app, owner, manager):
    first = _set_up_till(owner, "Counter 1")
    second = _set_up_till(manager, "Counter 2")
    third = _set_up_till(owner, "Back office")
    fourth = _set_up_till(manager, "Counter 3")
    with app.app_context():
        for till, hour in ((second, 9), (first, 10)):
            used = datetime(2026, 11, 13, hour, tzinfo=UTC)
            db.session.execute(update(Till).where(Till.id == int(till["id"])).values(last_used_at=used))
        db.session.commit()

    response = owner.get("/api/tills")

    assert response.status_code == 200
    # Used ones by when they were last used; never used ones last, newest first.
    assert [(t["id"], t["name"], t["createdBy"], t["lastUsedAtUtc"]) for t in response.json] == [
        (first["id"], "Counter 1", "Asha Sharma", "2026-11-13T10:00:00Z"),
        (second["id"], "Counter 2", "Priya Patel", "2026-11-13T09:00:00Z"),
        (fourth["id"], "Counter 3", "Priya Patel", None),
        (third["id"], "Back office", "Asha Sharma", None),
    ]
    assert set(response.json[0]) == {"id", "name", "createdBy", "createdAtUtc", "lastUsedAtUtc"}
    assert all(t["createdAtUtc"].endswith("Z") for t in response.json)


def test_the_owner_removes_a_till_and_its_key_stops_working_at_once(client, owner, amit, till, key):
    other = _set_up_till(owner, "Counter 2")

    response = owner.delete(f"/api/tills/{till['id']}")

    assert response.status_code == 204
    assert [t["name"] for t in owner.get("/api/tills").json] == ["Counter 2"]
    assert problem(_current(client, key)) == NOT_RECOGNISED
    assert problem(_pin_login(client, key, amit)) == NOT_RECOGNISED
    # The other till goes on working.
    assert _pin_login(client, other["tillKey"], amit).status_code == 200


@pytest.mark.parametrize("till_id", ["999", "abc", "0"])
def test_removing_an_unknown_till_is_404(owner, till, till_id):
    response = owner.delete(f"/api/tills/{till_id}")

    assert problem(response) == (404, None, "Till not found", "The till could not be found.")
    assert len(owner.get("/api/tills").json) == 1


def test_another_stores_tills_are_out_of_reach(client, owner, make_store, amit, till, key):
    other_owner = make_store(email="ravi@another.example", businessName="Ravi Provisions")
    theirs = _set_up_till(other_owner, "Ravi's counter")

    assert [t["name"] for t in other_owner.get("/api/tills").json] == ["Ravi's counter"]
    assert other_owner.delete(f"/api/tills/{till['id']}").status_code == 404
    assert owner.delete(f"/api/tills/{theirs['id']}").status_code == 404
    # Neither till sees the other store's cashiers.
    assert _current(client, theirs["tillKey"]).json["cashiers"] == []
    assert problem(_pin_login(client, theirs["tillKey"], amit)) == UNAVAILABLE
    assert _pin_login(client, key, amit).status_code == 200


# The till key


@pytest.mark.parametrize("headers", [{}, _till(""), _till("not-a-till-key"), _till("x" * 500)])
def test_the_till_routes_need_a_known_till_key(client, owner, amit, till, headers):
    responses = [
        client.get("/api/tills/current", headers=headers),
        client.delete("/api/tills/current", headers=headers),
        client.post("/api/auth/pin-login", headers=headers, json={"userId": amit.user["id"], "pin": PIN}),
    ]

    assert [problem(response) for response in responses] == [NOT_RECOGNISED] * 3
    assert len(owner.get("/api/tills").json) == 1


def test_a_bearer_token_doesnt_stand_in_for_the_till_key(owner, till):
    assert problem(owner.get("/api/tills/current")) == NOT_RECOGNISED
    # Not DELETE api/tills/{id} with the id "current".
    assert problem(owner.delete("/api/tills/current")) == NOT_RECOGNISED
    assert len(owner.get("/api/tills").json) == 1


def test_the_stored_hash_isnt_a_key(app, client, till):
    with app.app_context():
        key_hash = db.session.get(Till, int(till["id"])).key_hash

    assert problem(_current(client, key_hash)) == NOT_RECOGNISED


def test_the_till_key_works_only_on_the_till_routes(client, key):
    response = client.get("/api/auth/me", headers=_till(key))

    assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


# The till's sign-in list


def test_the_till_lists_the_stores_active_cashiers_with_a_pin_by_name(client, owner, add_staff, make_store, till, key):
    zara = add_staff(owner, "Cashier", "zara Khan", email="zara@kirana.example")
    bina = add_staff(owner, "Cashier", "Bina Rao", email="bina@kirana.example")
    amit = add_staff(owner, "Cashier", "Amit Kumar", email="amit@kirana.example")
    add_staff(owner, "Cashier", "Chetan Das", email="chetan@kirana.example")  # no PIN
    gone = add_staff(owner, "Cashier", "Deepa Iyer", email="deepa@kirana.example")
    add_staff(owner, "Manager", "Priya Patel", email="priya@kirana.example")
    for user in (zara, bina, amit, gone):
        _set_pin(owner, user)
    _edit(owner, gone, isActive=False)
    _lock(client, key, bina)
    other_owner = make_store(email="ravi@another.example", businessName="Ravi Provisions")
    _set_pin(other_owner, add_staff(other_owner, "Cashier", "Aarti Shah", email="aarti@another.example"))

    response = _current(client, key)

    assert response.status_code == 200
    assert response.json == {
        "tillId": till["id"],
        "tillName": "Counter 1",
        "store": owner.store,
        "cashiers": [
            {"id": amit.user["id"], "displayName": "Amit Kumar", "pinLocked": False},
            {"id": bina.user["id"], "displayName": "Bina Rao", "pinLocked": True},
            {"id": zara.user["id"], "displayName": "zara Khan", "pinLocked": False},
        ],
    }


def test_turning_pin_sign_in_off_on_the_pc_removes_its_till(client, owner, amit, key):
    other = _set_up_till(owner, "Counter 2")

    response = client.delete("/api/tills/current", headers=_till(key))

    assert response.status_code == 204
    assert [t["name"] for t in owner.get("/api/tills").json] == ["Counter 2"]
    assert problem(_current(client, key)) == NOT_RECOGNISED
    assert problem(_pin_login(client, key, amit)) == NOT_RECOGNISED
    assert _current(client, other["tillKey"]).status_code == 200


# PIN rules


@pytest.mark.parametrize(
    ("pin", "detail"),
    [
        ("123", PIN_FORMAT),
        ("1234567", PIN_FORMAT),
        ("12a4", PIN_FORMAT),
        ("", PIN_FORMAT),
        (" 2580", PIN_FORMAT),
        ("25 80", PIN_FORMAT),
        ("２５８０", PIN_FORMAT),  # full-width digits
        (2580, PIN_FORMAT),
        (None, PIN_FORMAT),
        ("1111", PIN_TOO_SIMPLE),
        ("000000", PIN_TOO_SIMPLE),
        ("1234", PIN_TOO_SIMPLE),
        ("0123", PIN_TOO_SIMPLE),
        ("23456", PIN_TOO_SIMPLE),
        ("456789", PIN_TOO_SIMPLE),
        ("4321", PIN_TOO_SIMPLE),
        ("3210", PIN_TOO_SIMPLE),
        ("987654", PIN_TOO_SIMPLE),
    ],
)
def test_the_owner_is_held_to_the_pin_rules(owner, cashier, pin, detail):
    response = owner.put(f"/api/users/{cashier.user['id']}/pin", json={"pin": pin})

    assert problem(response) == (400, None, "PIN not saved", detail)
    assert _listed(owner, cashier)["hasPin"] is False


@pytest.mark.parametrize("pin", ["2580", "1235", "7890", "9012", "1122", "135790", "000001", "4320"])
def test_pins_that_follow_the_rules(owner, cashier, pin):
    assert _set_pin(owner, cashier, pin)["hasPin"] is True


def test_pins_neednt_be_unique(client, owner, add_staff, key):
    first = add_staff(owner, "Cashier", "Amit Kumar", email="amit@kirana.example")
    second = add_staff(owner, "Cashier", "Bina Rao", email="bina@kirana.example")
    _set_pin(owner, first)
    _set_pin(owner, second)

    assert _pin_session(client, key, first).user["id"] == first.user["id"]
    assert _pin_session(client, key, second).user["id"] == second.user["id"]


# The owner sets, replaces and removes PINs


def test_the_owner_sets_a_cashiers_pin(app, client, owner, cashier, key):
    response = owner.put(f"/api/users/{cashier.user['id']}/pin", json={"pin": PIN})

    assert response.status_code == 200
    assert (response.json["id"], response.json["role"], response.json["hasPin"], response.json["pinLocked"]) == (
        cashier.user["id"],
        "Cashier",
        True,
        False,
    )
    with app.app_context():
        pin_hash = db.session.get(User, int(cashier.user["id"])).pin_hash
    # A salted hash, made like a password's: never the PIN itself.
    # A random salt or digest may coincidentally contain the four PIN digits.
    assert pin_hash.startswith("pbkdf2:sha256:1000$")
    assert check_password_hash(pin_hash, PIN)
    # Setting a PIN doesn't end sessions.
    assert cashier.get("/api/auth/me").status_code == 200
    assert _pin_login(client, key, cashier).status_code == 200


def test_the_owner_replaces_a_pin(client, owner, amit, key):
    _set_pin(owner, amit, NEW_PIN)

    assert problem(_pin_login(client, key, amit, PIN)) == _wrong_at_sign_in(4)
    assert _pin_login(client, key, amit, NEW_PIN).status_code == 200


def test_setting_a_pin_clears_the_lock_and_the_count(client, owner, amit, key):
    _lock(client, key, amit)
    assert _listed(owner, amit)["pinLocked"] is True

    user = _set_pin(owner, amit, NEW_PIN)

    assert (user["hasPin"], user["pinLocked"]) == (True, False)
    assert _current(client, key).json["cashiers"][0]["pinLocked"] is False
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(4)
    assert _pin_login(client, key, amit, NEW_PIN).status_code == 200


def test_the_owner_removes_a_pin(client, owner, amit, key):
    _pin_login(client, key, amit, WRONG)

    response = owner.delete(f"/api/users/{amit.user['id']}/pin")

    assert response.status_code == 200
    assert (response.json["id"], response.json["hasPin"], response.json["pinLocked"]) == (amit.user["id"], False, False)
    assert _current(client, key).json["cashiers"] == []
    assert problem(_pin_login(client, key, amit)) == UNAVAILABLE
    # Removing it again changes nothing; a new PIN starts with a clean count.
    assert owner.delete(f"/api/users/{amit.user['id']}/pin").json["hasPin"] is False
    _set_pin(owner, amit)
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(4)


def test_removing_a_locked_pin_clears_the_lock(client, owner, amit, key):
    _lock(client, key, amit)

    assert owner.delete(f"/api/users/{amit.user['id']}/pin").json["pinLocked"] is False
    assert _set_pin(owner, amit)["pinLocked"] is False
    assert _pin_login(client, key, amit).status_code == 200


@pytest.mark.parametrize("role", ["Owner", "Manager"])
def test_only_cashiers_get_a_pin(owner, manager, role):
    user = owner if role == "Owner" else manager

    response = owner.put(f"/api/users/{user.user['id']}/pin", json={"pin": PIN})

    assert problem(response) == (400, None, "PIN not saved", ONLY_CASHIERS)
    assert (_listed(owner, user)["hasPin"], _listed(owner, user)["pinLocked"]) == (False, False)
    # Removing a PIN nobody has is harmless.
    assert owner.delete(f"/api/users/{user.user['id']}/pin").json["hasPin"] is False


@pytest.mark.parametrize("user_id", ["999", "abc", "0"])
def test_pins_of_unknown_users_are_404(owner, user_id):
    assert owner.put(f"/api/users/{user_id}/pin", json={"pin": PIN}).status_code == 404
    assert owner.delete(f"/api/users/{user_id}/pin").status_code == 404


def test_making_a_cashier_a_manager_removes_their_pin(app, client, owner, amit, key):
    user = _edit(owner, amit, role="Manager")

    assert (user["role"], user["hasPin"], user["pinLocked"]) == ("Manager", False, False)
    with app.app_context():
        assert db.session.get(User, int(amit.user["id"])).pin_hash is None
    # Made a cashier again, they have no PIN until the owner sets one.
    assert _edit(owner, amit, role="Cashier")["hasPin"] is False
    assert problem(_pin_login(client, key, amit)) == UNAVAILABLE


def test_editing_a_cashier_otherwise_keeps_their_pin(owner, amit):
    user = _edit(owner, amit, displayName="Amit K.", role="Cashier", isActive=True)

    assert (user["displayName"], user["hasPin"]) == ("Amit K.", True)


def test_a_deactivated_cashier_keeps_their_pin_but_leaves_the_till(client, owner, amit, key):
    user = _edit(owner, amit, isActive=False)

    assert (user["isActive"], user["hasPin"]) == (False, True)
    assert _current(client, key).json["cashiers"] == []
    assert problem(_pin_login(client, key, amit)) == (403, None, "Sign-in failed", DEACTIVATED)

    _edit(owner, amit, isActive=True)

    assert [c["id"] for c in _current(client, key).json["cashiers"]] == [amit.user["id"]]
    assert _pin_login(client, key, amit).status_code == 200


def test_password_changes_dont_touch_the_pin(client, owner, amit, key):
    assert owner.post(f"/api/users/{amit.user['id']}/reset-password", json={"newPassword": "Reset4567"}).status_code == 204
    session = _pin_session(client, key, amit)

    assert session.post("/api/auth/change-password", json={"currentPassword": "Reset4567", "newPassword": "Again4567"}).status_code == 204
    assert _pin_login(client, key, amit).status_code == 200


# Signing in with a PIN


def test_a_cashier_signs_in_with_a_pin(client, owner, amit, till, key):
    response = _pin_login(client, key, amit)

    assert response.status_code == 200
    body = response.json
    # Exactly a password sign-in's answer.
    assert set(body) == {"token", "expiresAtUtc", "user", "store"}
    assert body["store"] == owner.store
    assert body["user"] == _listed(owner, amit)
    assert (body["user"]["id"], body["user"]["role"], body["user"]["hasPin"], body["user"]["pinLocked"]) == (
        amit.user["id"],
        "Cashier",
        True,
        False,
    )
    lifetime = datetime.fromisoformat(body["expiresAtUtc"]) - datetime.now(UTC)
    assert timedelta(hours=11, minutes=59) < lifetime <= timedelta(hours=12)
    claims = token_claims(body["token"])
    assert (claims["sub"], claims["store_id"], claims["token_version"]) == (amit.user["id"], int(owner.store["id"]), 1)
    # The sign-in and the till's use are recorded, at the same moment.
    signed_in_at = body["user"]["lastSignInAtUtc"]
    assert datetime.fromisoformat(signed_in_at) >= datetime.fromisoformat(amit.user["lastSignInAtUtc"])
    assert owner.get("/api/tills").json[0]["lastUsedAtUtc"] == signed_in_at


def test_only_a_pin_sign_in_counts_as_using_the_till(client, owner, amit, key):
    _current(client, key)
    _pin_login(client, key, amit, WRONG)
    assert owner.get("/api/tills").json[0]["lastUsedAtUtc"] is None

    _pin_login(client, key, amit)

    assert owner.get("/api/tills").json[0]["lastUsedAtUtc"] is not None


def test_a_pin_session_works_like_any_other(client, owner, amit, key):
    session = _pin_session(client, key, amit)

    assert session.get("/api/auth/me").json["user"]["id"] == amit.user["id"]
    assert session.get("/api/products").status_code == 200
    refused = session.get("/api/users")
    assert (refused.status_code, refused.json["detail"]) == (403, ONLY_OWNER)


@pytest.mark.parametrize(
    "end",
    [
        lambda owner, amit: _edit(owner, amit, isActive=False),
        lambda owner, amit: owner.post(f"/api/users/{amit.user['id']}/reset-password", json={"newPassword": "Reset4567"}),
    ],
    ids=["deactivated", "password reset"],
)
def test_a_pin_session_ends_the_same_ways(client, owner, amit, key, end):
    session = _pin_session(client, key, amit)

    end(owner, amit)

    response = session.get("/api/auth/me")
    assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


def test_wrong_pins_count_down_and_the_fifth_locks_the_pin(client, owner, amit, key):
    countdown = [problem(_pin_login(client, key, amit, WRONG)) for _ in range(4)]

    assert countdown == [_wrong_at_sign_in(4), _wrong_at_sign_in(3), _wrong_at_sign_in(2), _wrong_at_sign_in(1)]
    assert countdown[3][3] == "Wrong PIN. 1 more wrong try will lock it."
    assert problem(_pin_login(client, key, amit, WRONG)) == LOCKED_AT_SIGN_IN
    # Locked: even the right PIN is refused, until the owner sets a new one.
    assert problem(_pin_login(client, key, amit, PIN)) == LOCKED_AT_SIGN_IN
    assert _current(client, key).json["cashiers"] == [{"id": amit.user["id"], "displayName": "Amit Kumar", "pinLocked": True}]
    assert (_listed(owner, amit)["hasPin"], _listed(owner, amit)["pinLocked"]) == (True, True)
    # Email and password still work.
    assert sign_in(client, amit.user["email"]).user["pinLocked"] is True


@pytest.mark.parametrize("pin", ["12", "1234567", "abcd", "", None, 2580])
def test_anything_but_the_right_pin_is_a_wrong_try(client, amit, key, pin):
    assert problem(_pin_login(client, key, amit, pin)) == _wrong_at_sign_in(4)
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(3)


def test_a_right_pin_resets_the_count(client, amit, key):
    for _ in range(4):
        _pin_login(client, key, amit, WRONG)

    assert _pin_login(client, key, amit, PIN).status_code == 200
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(4)


def test_wrong_pins_are_counted_from_the_database(app, client, amit, key):
    """The count goes up from the row's own value, so guesses from other tills at the same moment all count."""
    with app.app_context():
        db.session.execute(update(User).where(User.id == int(amit.user["id"])).values(pin_failed_attempts=3))
        db.session.commit()

    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(1)
    assert problem(_pin_login(client, key, amit, WRONG)) == LOCKED_AT_SIGN_IN


def test_the_number_of_wrong_pins_allowed_is_a_setting(app, client, amit, key):
    app.config["PIN_MAX_ATTEMPTS"] = 2

    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(1)
    assert problem(_pin_login(client, key, amit, WRONG)) == LOCKED_AT_SIGN_IN


@pytest.mark.parametrize("user_id", ["999", "abc", "0", "", None, 7])
def test_pin_sign_in_is_unavailable_to_an_unknown_user(client, amit, key, user_id):
    response = client.post("/api/auth/pin-login", headers=_till(key), json={"userId": user_id, "pin": PIN})

    assert problem(response) == UNAVAILABLE


@pytest.mark.parametrize("role", ["Owner", "Manager"])
def test_pin_sign_in_is_unavailable_to_owners_and_managers(app, client, owner, manager, key, role):
    user = owner if role == "Owner" else manager
    # Not possible through the API: even with a PIN hash on their row, the role decides.
    with app.app_context():
        db.session.get(User, int(user.user["id"])).pin_hash = "pbkdf2:sha256:1000$salt$hash"
        db.session.commit()

    assert problem(_pin_login(client, key, user)) == UNAVAILABLE


def test_pin_sign_in_is_unavailable_to_a_cashier_without_a_pin(client, cashier, key):
    assert problem(_pin_login(client, key, cashier)) == UNAVAILABLE


def test_pin_sign_in_is_unavailable_to_another_stores_cashier(client, make_store, add_staff, key):
    other_owner = make_store(email="ravi@another.example", businessName="Ravi Provisions")
    theirs = add_staff(other_owner, "Cashier", "Aarti Shah", email="aarti@another.example")
    _set_pin(other_owner, theirs)

    assert problem(_pin_login(client, key, theirs)) == UNAVAILABLE
    # Not counted against them either.
    assert problem(_pin_login(client, _set_up_till(other_owner)["tillKey"], theirs, WRONG)) == _wrong_at_sign_in(4)


def test_a_deactivated_cashier_is_refused_before_their_pin_is_checked(client, owner, amit, key):
    _pin_login(client, key, amit, WRONG)
    _edit(owner, amit, isActive=False)

    for pin in (WRONG, PIN):
        assert problem(_pin_login(client, key, amit, pin)) == (403, None, "Sign-in failed", DEACTIVATED)
    _edit(owner, amit, isActive=True)
    # Those tries weren't counted.
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(3)


def test_pin_sign_in_needs_a_body(client, amit, key):
    response = client.post("/api/auth/pin-login", headers=_till(key), data="nope")

    assert (response.status_code, response.json["detail"]) == (400, "The request body is missing.")


# A cashier changes their own PIN


def test_a_cashier_changes_their_own_pin(client, amit, key):
    response = _change_pin(amit, PIN, NEW_PIN)

    assert response.status_code == 204
    # The session goes on.
    assert amit.get("/api/auth/me").status_code == 200
    assert problem(_pin_login(client, key, amit, PIN)) == _wrong_at_sign_in(4)
    assert _pin_login(client, key, amit, NEW_PIN).status_code == 200


def test_a_cashier_signed_in_with_a_pin_changes_it(client, amit, key):
    session = _pin_session(client, key, amit)

    assert _change_pin(session, PIN, NEW_PIN).status_code == 204
    assert _pin_login(client, key, amit, NEW_PIN).status_code == 200


def test_a_wrong_current_pin_counts_like_a_wrong_pin_at_sign_in(client, amit, key):
    assert problem(_change_pin(amit, WRONG, NEW_PIN)) == _wrong_at_change(4)
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(3)
    assert problem(_change_pin(amit, WRONG, NEW_PIN)) == _wrong_at_change(2)
    assert problem(_change_pin(amit, "", NEW_PIN)) == _wrong_at_change(1)

    # The fifth locks it, here too.
    assert problem(_change_pin(amit, WRONG, NEW_PIN)) == LOCKED_AT_CHANGE
    assert problem(_change_pin(amit, PIN, NEW_PIN)) == LOCKED_AT_CHANGE
    assert problem(_pin_login(client, key, amit, PIN)) == LOCKED_AT_SIGN_IN


def test_a_locked_pin_cant_be_changed_by_the_cashier(client, owner, amit, key):
    _lock(client, key, amit)

    assert problem(_change_pin(amit, PIN, NEW_PIN)) == LOCKED_AT_CHANGE
    # The owner's new PIN unlocks it.
    _set_pin(owner, amit, NEW_PIN)
    assert _change_pin(amit, NEW_PIN, PIN).status_code == 204


def test_a_right_current_pin_resets_the_count(client, amit, key):
    for _ in range(3):
        _pin_login(client, key, amit, WRONG)

    assert _change_pin(amit, PIN, NEW_PIN).status_code == 204
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(4)


@pytest.mark.parametrize(("new", "detail"), [("1111", PIN_TOO_SIMPLE), ("6789", PIN_TOO_SIMPLE), ("12", PIN_FORMAT), (None, PIN_FORMAT)])
def test_the_new_pin_follows_the_rules_and_a_slip_costs_no_try(client, amit, key, new, detail):
    assert problem(_change_pin(amit, WRONG, new)) == (400, None, "PIN not changed", detail)
    assert problem(_pin_login(client, key, amit, WRONG)) == _wrong_at_sign_in(4)
    assert _pin_login(client, key, amit, PIN).status_code == 200


def test_a_cashier_without_a_pin_cant_set_one(cashier):
    assert problem(_change_pin(cashier, PIN, NEW_PIN)) == (409, None, "PIN not changed", NO_PIN)


@pytest.mark.parametrize("role", ["Owner", "Manager"])
def test_only_cashiers_change_a_pin(owner, manager, role):
    user = owner if role == "Owner" else manager

    assert problem(_change_pin(user, PIN, NEW_PIN)) == (400, None, "PIN not changed", ONLY_CASHIERS)


def test_changing_a_pin_needs_a_session(client, key):
    response = client.put("/api/auth/pin", headers=_till(key), json={"currentPin": PIN, "newPin": NEW_PIN})

    assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


# The User shape


def test_users_say_whether_they_have_a_pin_and_whether_it_is_locked(client, owner, manager, amit, add_staff, key):
    no_pin = add_staff(owner, "Cashier", "Bina Rao", email="bina@kirana.example")

    listed = {u["displayName"]: (u["hasPin"], u["pinLocked"]) for u in owner.get("/api/users").json}

    assert listed == {
        "Asha Sharma": (False, False),
        "Priya Patel": (False, False),
        "Amit Kumar": (True, False),
        "Bina Rao": (False, False),
    }
    assert amit.get("/api/auth/me").json["user"]["hasPin"] is True
    assert no_pin.get("/api/auth/me").json["user"]["hasPin"] is False
    assert sign_in(client, amit.user["email"], PASSWORD).user["hasPin"] is True
