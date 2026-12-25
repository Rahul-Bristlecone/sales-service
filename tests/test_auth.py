import json
from datetime import UTC, datetime, timedelta

import jwt as pyjwt
import pytest
from flask.json.provider import DefaultJSONProvider
from sqlalchemy import func, select

from sales_service.auth.models import EmailCode, User
from sales_service.common.clock import as_utc, utcnow
from sales_service.common.mail import outbox
from sales_service.extensions.database import db
from sales_service.stores.models import Store
from tests.conftest import (
    JWT_SECRET,
    PASSWORD,
    PRIVACY_POLICY_VERSION,
    REGISTRATION,
    SESSION_EXPIRED,
    WEAK_PASSWORD,
    emails_to,
    problem,
    sign_in,
    token_claims,
    verify_email,
)

PRIVACY_POLICY_NOT_ACCEPTED = "Accept the privacy policy to register."
OPT_IN_NOT_A_BOOLEAN = "marketingOptIn must be true or false."
_MISSING = object()


def test_register_creates_the_store_and_its_owner(client):
    response = client.post("/api/auth/register", json=REGISTRATION)

    assert response.status_code == 201
    # No store id or code until the email is verified (DESIGN.md 3.7).
    assert response.json == {"email": "asha@kirana.example", "verificationEmailSent": True}
    assert verify_email(client, "asha@kirana.example") == {"email": "asha@kirana.example", "storeCode": "STR-000001"}
    owner = sign_in(client, "asha@kirana.example")
    # The owner's display name is the contact person.
    assert (owner.user["role"], owner.user["displayName"], owner.user["isActive"]) == ("Owner", "Asha Sharma", True)


def test_register_without_a_gstin_stores_none(app, client):
    response = client.post("/api/auth/register", json={**REGISTRATION, "gstNumber": ""})
    verify_email(client, "asha@kirana.example")

    assert response.status_code == 201
    assert sign_in(client, "asha@kirana.example").get("/api/store").json["gstNumber"] == ""
    with app.app_context():
        assert db.session.scalars(select(Store.gst_number)).one() is None


def test_store_codes_follow_the_store_id(client, make_store):
    make_store()

    client.post("/api/auth/register", json={**REGISTRATION, "email": "ravi@another.example"})

    assert verify_email(client, "ravi@another.example")["storeCode"] == "STR-000002"
    assert sign_in(client, "ravi@another.example").store["id"] == "2"


def test_register_rejects_an_email_already_used_in_any_case(client, make_store):
    make_store()

    response = client.post("/api/auth/register", json={**REGISTRATION, "email": "ASHA@Kirana.example"})

    assert response.status_code == 409
    assert response.json["detail"] == "An account with this email address already exists."


def test_register_rejects_an_email_a_staff_member_uses(client, owner, add_staff):
    add_staff(owner, "Cashier", email="amit@kirana.example")

    response = client.post("/api/auth/register", json={**REGISTRATION, "email": "amit@kirana.example"})

    assert response.status_code == 409


def test_register_reports_a_lost_race_for_the_same_email(client, make_store, monkeypatch):
    make_store()
    # Both requests passed the duplicate check before either was saved; the unique index decides.
    monkeypatch.setattr("sales_service.auth.service.find_user_by_email", lambda email: None)

    response = client.post("/api/auth/register", json={**REGISTRATION, "email": "ASHA@kirana.example"})

    assert (response.status_code, response.json["detail"]) == (409, "An account with this email address already exists.")


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("gstNumber", "27ABCDE1234F1Z", "The GST number is not a valid GSTIN."),
        ("password", "secret123", WEAK_PASSWORD),
        ("email", "not-an-email", "Enter a valid email address."),
        ("city", "  ", "City is required."),
        ("phone", "12", "Enter a valid phone number."),
        ("postalCode", "4!", "Enter a valid postal code."),
    ],
)
def test_register_validates_fields(client, field, value, detail):
    response = client.post("/api/auth/register", json={**REGISTRATION, field: value})

    assert response.status_code == 400
    assert response.mimetype == "application/problem+json"
    assert response.json["detail"] == detail


def test_register_needs_a_body(client):
    response = client.post("/api/auth/register", data="nope")

    assert (response.status_code, response.json["detail"]) == (400, "The request body is missing.")


def test_json_parser_recursion_error_is_a_400_not_a_500(client, monkeypatch):
    """A parser RecursionError is treated as an unreadable body, independent of Python's nesting limit."""

    def raise_recursion_error(self, data, **kwargs):
        raise RecursionError

    with monkeypatch.context() as patch:
        patch.setattr(DefaultJSONProvider, "loads", raise_recursion_error)
        response = client.post("/api/auth/login", data="{}", content_type="application/json")

    assert (response.status_code, response.json["detail"]) == (400, "The request body is missing.")


# ---- Privacy consent at registration (DESIGN.md 3.7) ---------------------------------------------------------------


def _consent(app, store_id: int = 1) -> tuple:
    """(privacy_policy_version, privacy_policy_accepted_at as aware UTC, marketing_opt_in) of the store."""
    with app.app_context():
        store = db.session.get(Store, store_id)
        accepted_at = store.privacy_policy_accepted_at
        return store.privacy_policy_version, accepted_at and as_utc(accepted_at), store.marketing_opt_in


def _counts(app) -> tuple:
    """How many stores, users and email codes there are."""
    with app.app_context():
        return tuple(db.session.scalar(select(func.count()).select_from(model)) for model in (Store, User, EmailCode))


def _without_version(**fields) -> dict:
    return {**{k: v for k, v in REGISTRATION.items() if k != "privacyPolicyVersion"}, **fields}


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        (PRIVACY_POLICY_VERSION, PRIVACY_POLICY_VERSION),
        (f"  {PRIVACY_POLICY_VERSION}\t", PRIVACY_POLICY_VERSION),
        (" " + "v" * 32 + " ", "v" * 32),
    ],
)
def test_registering_records_the_privacy_policy_version_its_time_and_the_opt_in(app, client, sent, stored):
    before = utcnow()
    response = client.post("/api/auth/register", json={**REGISTRATION, "privacyPolicyVersion": sent, "marketingOptIn": True})
    after = utcnow()

    assert response.status_code == 201, response.json
    # The response is unchanged.
    assert response.json == {"email": "asha@kirana.example", "verificationEmailSent": True}
    version, accepted_at, opted_in = _consent(app)
    assert (version, opted_in) == (stored, True)
    assert before <= accepted_at <= after


@pytest.mark.parametrize("opt_in", [_MISSING, False])
def test_registering_without_opting_in_records_false(app, client, opt_in):
    body = dict(REGISTRATION) if opt_in is _MISSING else {**REGISTRATION, "marketingOptIn": opt_in}

    response = client.post("/api/auth/register", json=body)

    assert response.status_code == 201, response.json
    version, accepted_at, opted_in = _consent(app)
    assert (version, opted_in) == (PRIVACY_POLICY_VERSION, False)
    assert accepted_at is not None


@pytest.mark.parametrize("version", [_MISSING, None, "", "   ", 20261123, True, ["2026-11-23"], {"version": "2026-11-23"}, "v" * 33])
def test_registering_without_accepting_the_privacy_policy_is_refused(app, client, version):
    body = _without_version() if version is _MISSING else _without_version(privacyPolicyVersion=version)

    response = client.post("/api/auth/register", json={**body, "marketingOptIn": True})

    assert problem(response) == (400, None, "Registration failed", PRIVACY_POLICY_NOT_ACCEPTED)
    assert response.mimetype == "application/problem+json"
    # Refused before anything was saved or sent.
    assert _counts(app) == (0, 0, 0)
    assert outbox(app) == []


# Only a missing key means false: null is refused like any other value that isn't true or false.
@pytest.mark.parametrize("opt_in", [None, "yes", "true", "false", 1, 0, [], {}])
def test_a_marketing_opt_in_that_isnt_a_boolean_is_refused(app, client, opt_in):
    response = client.post("/api/auth/register", json={**REGISTRATION, "marketingOptIn": opt_in})

    assert problem(response) == (400, None, "Registration failed", OPT_IN_NOT_A_BOOLEAN)
    assert _counts(app) == (0, 0, 0)
    assert outbox(app) == []


def test_registering_again_replaces_the_privacy_consent(app, client):
    client.post("/api/auth/register", json={**REGISTRATION, "marketingOptIn": True})
    _, first_accepted_at, _ = _consent(app)

    before = utcnow()
    response = client.post("/api/auth/register", json={**REGISTRATION, "privacyPolicyVersion": "2027-01-15", "marketingOptIn": False})

    assert response.status_code == 201, response.json
    version, accepted_at, opted_in = _consent(app)
    assert (version, opted_in) == ("2027-01-15", False)
    assert first_accepted_at <= before <= accepted_at
    assert _counts(app)[0] == 1


def test_a_refused_registration_leaves_a_pending_one_as_it_was(app, client):
    client.post("/api/auth/register", json={**REGISTRATION, "marketingOptIn": True})
    pending = _consent(app)

    refused = [
        client.post("/api/auth/register", json=_without_version(businessName="Asha Stores")),
        client.post("/api/auth/register", json={**REGISTRATION, "businessName": "Asha Stores", "marketingOptIn": "no"}),
    ]

    assert [problem(response)[3] for response in refused] == [PRIVACY_POLICY_NOT_ACCEPTED, OPT_IN_NOT_A_BOOLEAN]
    assert _consent(app) == pending
    assert len(emails_to(app, "asha@kirana.example")) == 1
    verify_email(client, "asha@kirana.example")
    assert sign_in(client, "asha@kirana.example").store["businessName"] == "Sharma Kirana Store"


def test_the_privacy_consent_is_in_no_response(client):
    registered = client.post("/api/auth/register", json={**REGISTRATION, "privacyPolicyVersion": "pp-test-7", "marketingOptIn": True})
    verified = verify_email(client, "asha@kirana.example")
    login = client.post("/api/auth/login", json={"email": "asha@kirana.example", "password": PASSWORD})
    owner = sign_in(client, "asha@kirana.example")
    me = owner.get("/api/auth/me")
    store = owner.get("/api/store")
    saved = owner.put("/api/store", json=store.json)

    assert [r.status_code for r in (registered, login, me, store, saved)] == [201, 200, 200, 200, 200]
    answers = json.dumps([registered.json, verified, login.json, me.json, store.json, saved.json])
    for word in ("privacy", "marketing", "optin", "pp-test-7"):
        assert word not in answers.lower()


def test_login_returns_the_token_user_and_store(client, make_store):
    make_store()

    response = client.post("/api/auth/login", json={"email": "Asha@Kirana.example", "password": PASSWORD})

    assert response.status_code == 200
    body = response.json
    assert set(body) == {"token", "expiresAtUtc", "user", "store"}
    assert set(body["user"]) == {
        "id",
        "email",
        "displayName",
        "role",
        "isActive",
        "createdAtUtc",
        "lastSignInAtUtc",
        "hasPin",
        "pinLocked",
    }
    assert (body["user"]["hasPin"], body["user"]["pinLocked"]) == (False, False)
    assert body["store"] == {"id": "1", "storeCode": "STR-000001", "businessName": "Sharma Kirana Store"}
    assert body["user"]["lastSignInAtUtc"].endswith("Z")
    lifetime = datetime.fromisoformat(body["expiresAtUtc"]) - datetime.now(UTC)
    assert timedelta(hours=11, minutes=59) < lifetime <= timedelta(hours=12)
    claims = token_claims(body["token"])
    assert (claims["sub"], claims["store_id"], claims["token_version"]) == ("1", 1, 1)


@pytest.mark.parametrize(
    "body",
    [
        {"email": "asha@kirana.example", "password": "Wrong123"},
        {"email": "nobody@kirana.example", "password": PASSWORD},
        {"email": "asha@kirana.example"},
        {"email": "asha@kirana.example", "password": 12345678},
    ],
)
def test_login_refuses_wrong_details(client, make_store, body):
    make_store()

    response = client.post("/api/auth/login", json=body)

    assert (response.status_code, response.json["detail"]) == (401, "Invalid email or password.")


def test_me_returns_the_user_and_store(owner):
    response = owner.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json["user"]["email"] == "asha@kirana.example"
    assert response.json["store"] == owner.store


@pytest.mark.parametrize("header", [None, "Bearer", "Bearer not-a-token", "Basic abc"])
def test_requests_without_a_valid_token_are_401(client, header):
    response = client.get("/api/auth/me", headers={"Authorization": header} if header else {})

    assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "retailer-portal", "iss": "sales-service"},
        {"aud": "sales-hub", "iss": "retailer-service"},
    ],
)
def test_tokens_for_other_portals_are_refused(client, owner, claims):
    # Signed with the right key, but meant for another service.
    now = datetime.now(UTC)
    token = pyjwt.encode(
        {"sub": "1", "token_version": 1, "type": "access", "fresh": False, "jti": "x", "iat": now, "nbf": now, "exp": now + timedelta(hours=1), **claims},
        JWT_SECRET,
        algorithm="HS256",
    )

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_an_expired_token_is_401(app, client, owner):
    from flask_jwt_extended import create_access_token

    with app.app_context():
        token = create_access_token("1", additional_claims={"token_version": 1}, expires_delta=timedelta(seconds=-1))

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


def test_a_token_without_a_token_version_is_refused(app, client, owner):
    from flask_jwt_extended import create_access_token

    with app.app_context():
        token = create_access_token("1")

    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_change_password(client, owner):
    response = owner.post("/api/auth/change-password", json={"currentPassword": PASSWORD, "newPassword": "NewSecret456"})

    assert response.status_code == 204
    assert client.post("/api/auth/login", json={"email": "asha@kirana.example", "password": PASSWORD}).status_code == 401
    assert sign_in(client, "asha@kirana.example", "NewSecret456").user["role"] == "Owner"


def test_changing_the_password_ends_every_session(client, owner):
    other_till = sign_in(client, "asha@kirana.example")

    owner.post("/api/auth/change-password", json={"currentPassword": PASSWORD, "newPassword": "NewSecret456"})

    for session in (owner, other_till):
        response = session.get("/api/auth/me")
        assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"currentPassword": "Wrong123", "newPassword": "NewSecret456"}, "The current password is incorrect."),
        ({"newPassword": "NewSecret456"}, "The current password is incorrect."),
        ({"currentPassword": PASSWORD, "newPassword": "short"}, WEAK_PASSWORD),
    ],
)
def test_change_password_refusals(owner, body, detail):
    response = owner.post("/api/auth/change-password", json=body)

    assert (response.status_code, response.json["detail"]) == (400, detail)
    # Nothing changed: the session still works.
    assert owner.get("/api/auth/me").status_code == 200
