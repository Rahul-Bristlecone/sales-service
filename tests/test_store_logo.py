"""The store's logo: uploaded with the registration, served to any of the store's users, changed or removed by the owner (DESIGN.md 3.7)."""

import base64

import pytest

from tests.conftest import ONLY_OWNER, REGISTRATION, SESSION_EXPIRED, sign_in, verify_email

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(range(64))
JPEG = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00" + bytes(range(64))
MAX_BYTES = 512 * 1024
NOT_AN_IMAGE = "The logo must be a PNG or JPEG image."
NOT_BASE64 = "The logo isn't valid base64."
TOO_LARGE = "The logo must be 512 KB or smaller."
NO_LOGO = "The store has no logo."


def _logo(content_type: str, data: bytes) -> dict:
    return {"contentType": content_type, "data": base64.b64encode(data).decode("ascii")}


def _register(client, logo) -> object:
    return client.post("/api/auth/register", json={**REGISTRATION, "logo": logo})


def _sign_in_owner(client):
    """Verifies the registration with the emailed code, then signs the owner in."""
    verify_email(client, REGISTRATION["email"])
    return sign_in(client, REGISTRATION["email"])


@pytest.mark.parametrize(("content_type", "data"), [("image/png", PNG), ("image/jpeg", JPEG)])
def test_register_keeps_the_logo(client, content_type, data):
    response = _register(client, _logo(content_type, data))

    assert response.status_code == 201
    # The registration's answer and the store's details never carry the bytes.
    assert set(response.json) == {"email", "verificationEmailSent"}
    owner = _sign_in_owner(client)
    assert "logo" not in owner.get("/api/store").json
    logo = owner.get("/api/store/logo")
    assert (logo.status_code, logo.mimetype, logo.data) == (200, content_type, data)
    assert logo.headers["Cache-Control"] == "no-store"


def test_a_logo_of_exactly_the_limit_is_kept(client):
    data = PNG + bytes(MAX_BYTES - len(PNG))

    response = _register(client, _logo("image/png", data))

    assert response.status_code == 201
    assert _sign_in_owner(client).get("/api/store/logo").data == data


@pytest.mark.parametrize("body", [REGISTRATION, {**REGISTRATION, "logo": None}])
def test_register_without_a_logo(client, body):
    response = client.post("/api/auth/register", json=body)

    assert response.status_code == 201
    logo = _sign_in_owner(client).get("/api/store/logo")
    assert (logo.status_code, logo.mimetype, logo.json["detail"]) == (404, "application/problem+json", NO_LOGO)


@pytest.mark.parametrize(
    ("logo", "detail"),
    [
        ("not an object", NOT_AN_IMAGE),
        ([PNG.hex()], NOT_AN_IMAGE),
        ({"data": base64.b64encode(PNG).decode()}, NOT_AN_IMAGE),
        (_logo("image/gif", b"GIF89a" + bytes(16)), NOT_AN_IMAGE),
        (_logo("image/svg+xml", b"<svg/>"), NOT_AN_IMAGE),
        # The bytes must be the type given: a JPEG sent as a PNG, a PNG as a JPEG, text as either.
        (_logo("image/png", JPEG), NOT_AN_IMAGE),
        (_logo("image/jpeg", PNG), NOT_AN_IMAGE),
        (_logo("image/png", b"just some text"), NOT_AN_IMAGE),
        ({"contentType": "image/png"}, NOT_BASE64),
        ({"contentType": "image/png", "data": 12345}, NOT_BASE64),
        ({"contentType": "image/png", "data": "not base64!"}, NOT_BASE64),
        ({"contentType": "image/png", "data": "iVBORw0KGgo"}, NOT_BASE64),
        ({"contentType": "image/png", "data": ""}, "The logo is empty."),
        (_logo("image/png", PNG + bytes(MAX_BYTES - len(PNG) + 1)), TOO_LARGE),
        ({"contentType": "image/png", "data": "A" * (MAX_BYTES * 2)}, TOO_LARGE),
    ],
)
def test_register_refuses_a_bad_logo(client, logo, detail):
    response = _register(client, logo)

    assert response.status_code == 400
    assert response.mimetype == "application/problem+json"
    assert (response.json["title"], response.json["detail"]) == ("Registration failed", detail)
    # Nothing was created: the same email can register once the logo is fixed.
    assert client.post("/api/auth/register", json=REGISTRATION).status_code == 201


@pytest.mark.parametrize("role", ["owner", "manager", "cashier"])
def test_every_role_gets_the_logo(client, add_staff, role):
    assert _register(client, _logo("image/jpeg", JPEG)).status_code == 201
    owner = _sign_in_owner(client)
    user = owner if role == "owner" else add_staff(owner, role.capitalize())

    response = user.get("/api/store/logo")

    assert (response.status_code, response.mimetype, response.data) == (200, "image/jpeg", JPEG)


def test_each_store_gets_its_own_logo(client, make_store):
    assert _register(client, _logo("image/png", PNG)).status_code == 201
    other = make_store(email="ravi@another.example")

    assert other.get("/api/store/logo").status_code == 404


def test_the_logo_needs_a_signed_in_user(client):
    assert _register(client, _logo("image/png", PNG)).status_code == 201

    response = client.get("/api/store/logo")

    assert (response.status_code, response.json["detail"]) == (401, SESSION_EXPIRED)


# Changing and removing the logo on the Store page (owner only; DESIGN.md 3.7, 5.3).

LOGO_NOT_SAVED = "Logo not saved"


@pytest.mark.parametrize(("content_type", "data"), [("image/png", PNG), ("image/jpeg", JPEG)])
def test_the_owner_changes_the_logo(owner, content_type, data):
    response = owner.put("/api/store/logo", json=_logo(content_type, data))

    assert (response.status_code, response.data) == (204, b"")
    logo = owner.get("/api/store/logo")
    assert (logo.status_code, logo.mimetype, logo.data) == (200, content_type, data)


def test_a_new_logo_replaces_the_one_from_registration(client):
    assert _register(client, _logo("image/png", PNG)).status_code == 201
    owner = _sign_in_owner(client)

    assert owner.put("/api/store/logo", json=_logo("image/jpeg", JPEG)).status_code == 204

    logo = owner.get("/api/store/logo")
    assert (logo.mimetype, logo.data) == ("image/jpeg", JPEG)


def test_staff_see_the_new_logo(owner, cashier):
    owner.put("/api/store/logo", json=_logo("image/png", PNG))

    assert cashier.get("/api/store/logo").data == PNG


def test_a_logo_of_exactly_the_limit_can_be_set(owner):
    data = PNG + bytes(MAX_BYTES - len(PNG))

    assert owner.put("/api/store/logo", json=_logo("image/png", data)).status_code == 204
    assert owner.get("/api/store/logo").data == data


@pytest.mark.parametrize(
    ("logo", "detail"),
    [
        ({}, NOT_AN_IMAGE),
        ({"data": base64.b64encode(PNG).decode()}, NOT_AN_IMAGE),
        (_logo("image/gif", b"GIF89a" + bytes(16)), NOT_AN_IMAGE),
        (_logo("image/png", JPEG), NOT_AN_IMAGE),
        (_logo("image/png", b"just some text"), NOT_AN_IMAGE),
        ({"contentType": "image/png"}, NOT_BASE64),
        ({"contentType": "image/png", "data": "not base64!"}, NOT_BASE64),
        ({"contentType": "image/png", "data": ""}, "The logo is empty."),
        (_logo("image/png", PNG + bytes(MAX_BYTES - len(PNG) + 1)), TOO_LARGE),
        ({"contentType": "image/png", "data": "A" * (MAX_BYTES * 2)}, TOO_LARGE),
    ],
)
def test_a_bad_logo_is_refused_and_the_old_one_kept(owner, logo, detail):
    owner.put("/api/store/logo", json=_logo("image/png", PNG))

    response = owner.put("/api/store/logo", json=logo)

    assert response.status_code == 400
    assert response.mimetype == "application/problem+json"
    assert (response.json["title"], response.json["detail"]) == (LOGO_NOT_SAVED, detail)
    assert owner.get("/api/store/logo").data == PNG


def test_a_logo_needs_a_body(owner):
    response = owner.put("/api/store/logo")

    assert (response.status_code, response.json["detail"]) == (400, "The request body is missing.")


def test_the_owner_removes_the_logo(client):
    assert _register(client, _logo("image/png", PNG)).status_code == 201
    owner = _sign_in_owner(client)

    response = owner.delete("/api/store/logo")

    assert (response.status_code, response.data) == (204, b"")
    logo = owner.get("/api/store/logo")
    assert (logo.status_code, logo.json["detail"]) == (404, NO_LOGO)


def test_removing_a_logo_the_store_doesnt_have_is_fine(owner):
    assert owner.delete("/api/store/logo").status_code == 204
    assert owner.get("/api/store/logo").status_code == 404


def test_changing_one_stores_logo_leaves_anothers_alone(owner, make_store):
    other = make_store(email="ravi@another.example")
    other.put("/api/store/logo", json=_logo("image/jpeg", JPEG))

    owner.put("/api/store/logo", json=_logo("image/png", PNG))
    other.delete("/api/store/logo")

    assert owner.get("/api/store/logo").data == PNG


@pytest.mark.parametrize("role", ["Manager", "Cashier"])
@pytest.mark.parametrize("method", ["put", "delete"])
def test_only_the_owner_changes_the_logo(owner, add_staff, role, method):
    owner.put("/api/store/logo", json=_logo("image/png", PNG))
    staff = add_staff(owner, role)

    response = getattr(staff, method)("/api/store/logo", **({"json": _logo("image/jpeg", JPEG)} if method == "put" else {}))

    assert (response.status_code, response.json["detail"]) == (403, ONLY_OWNER)
    assert owner.get("/api/store/logo").data == PNG


@pytest.mark.parametrize("method", ["put", "delete"])
def test_changing_the_logo_needs_a_signed_in_user(client, method):
    response = getattr(client, method)("/api/store/logo", **({"json": _logo("image/png", PNG)} if method == "put" else {}))

    assert response.status_code == 401
