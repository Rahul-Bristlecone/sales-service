"""Email verification of a store's registration and password reset by emailed code (DESIGN.md 3.7, 5.1 and 5.3)."""

import smtplib
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from sales_service.auth.models import EmailCode
from sales_service.common.clock import as_utc, utcnow
from sales_service.extensions.database import db
from sales_service.stores.models import Store
from tests.conftest import (
    PASSWORD,
    REGISTRATION,
    SESSION_EXPIRED,
    WEAK_PASSWORD,
    emails_to,
    last_code,
    problem,
    sign_in,
    verify_email,
)

EMAIL = REGISTRATION["email"]
NEW_PASSWORD = "NewSecret456"

CODE_SENT = f"Verify your email address to finish registering. We've sent a code to {EMAIL}."
CODE_ALREADY_SENT = f"Verify your email address to finish registering. Enter the code we sent to {EMAIL}."
SEND_FAILED = "Verify your email address to finish registering. Use Resend Code to get a code."
INVALID_CODE = "The code is wrong or has expired. Check the latest email we sent, or send a new code."
ALREADY_VERIFIED = "This email address is already verified. Sign in to continue."
TOO_MANY = "We sent a code less than a minute ago. Check your email, or try again in a minute."
NOT_SENT = "We couldn't send the email just now. Please try again in a few minutes."


def _register(client, **fields):
    response = client.post("/api/auth/register", json={**REGISTRATION, **fields})
    assert response.status_code == 201, response.json
    return response


def _login(client, email=EMAIL, password=PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def _verify(client, code, email=EMAIL):
    return client.post("/api/auth/verify-email", json={"email": email, "code": code})


def _codes(app, purpose=None) -> list[EmailCode]:
    with app.app_context():
        query = select(EmailCode)
        if purpose:
            query = query.where(EmailCode.purpose == purpose)
        codes = db.session.scalars(query).all()
        db.session.expunge_all()
        return codes


def _age_codes(app, **delta) -> None:
    """Moves every code's sending time back, as if it went out that long ago."""
    with app.app_context():
        db.session.execute(update(EmailCode).values(created_at=utcnow() - timedelta(**delta)))
        db.session.commit()


def _store_verified_at(app, store_id: int = 1):
    with app.app_context():
        return db.session.get(Store, store_id).email_verified_at


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


@pytest.fixture
def smtp_failure(app, monkeypatch):
    """SMTP is configured, and the server can't be reached."""

    def refuse(*args, **kwargs):
        raise ConnectionRefusedError("connection refused")

    monkeypatch.setattr(smtplib, "SMTP", refuse)
    app.config.update(MAIL_BACKEND="smtp", MAIL_SMTP_HOST="smtp.test", MAIL_SMTP_SECURITY="starttls")


# ---- Registering ---------------------------------------------------------------------------------------------------


def test_registering_leaves_the_store_pending_and_emails_a_code(app, client):
    response = _register(client)

    assert response.json == {"email": EMAIL, "verificationEmailSent": True}
    [message] = emails_to(app, EMAIL)
    code = last_code(app, EMAIL)
    assert message["subject"] == "Your Sales Hub verification code"
    assert message["body"] == (
        "Hello Asha Sharma,\n\n"
        f"Your Sales Hub verification code is {code}.\n\n"
        "Enter it in GodaamPe to finish registering. It expires in 15 minutes.\n\n"
        "If you didn't register, you can ignore this email.\n\n"
        "GodaamPe\n"
    )
    # The same words in the HTML, under the GodaamPe logo (common/mail.py), with the code in bold.
    assert message["html_paragraphs"] == [
        "Hello Asha Sharma,",
        f"Your Sales Hub verification code is <strong>{code}</strong>.",
        "Enter it in GodaamPe to finish registering. It expires in 15 minutes.",
        "If you didn't register, you can ignore this email.",
        "GodaamPe",
    ]
    assert _store_verified_at(app) is None


def test_the_code_is_kept_only_as_a_hash(app, client):
    _register(client)
    code = last_code(app, EMAIL)

    [row] = _codes(app)

    assert (row.purpose, row.attempts, len(row.code_hash)) == ("verify", 0, 64)
    assert code not in row.code_hash


def test_registering_sends_a_fresh_code_each_time(app, client):
    _register(client)
    first = last_code(app, EMAIL)

    _register(client)

    # No cooldown on registering; the new code replaces the first.
    assert len(emails_to(app, EMAIL)) == 2
    assert len(_codes(app)) == 1
    second = last_code(app, EMAIL)
    if first != second:
        assert problem(_verify(client, first))[:2] == (400, "invalid_code")
    assert _verify(client, second).status_code == 200


def test_registering_again_replaces_a_pending_registration(app, client):
    png = {"contentType": "image/png", "data": "iVBORw0KGgoAAAAN"}
    _register(client, logo=png)

    response = _register(
        client, email="ASHA@kirana.example", businessName="Asha Stores", contactPerson="Asha S.", password=NEW_PASSWORD, logo=None
    )

    assert response.json == {"email": "ASHA@kirana.example", "verificationEmailSent": True}
    # The same store, so the same code.
    assert verify_email(client, "ASHA@kirana.example") == {"email": "ASHA@kirana.example", "storeCode": "STR-000001"}
    assert _login(client).status_code == 401
    owner = sign_in(client, EMAIL, NEW_PASSWORD)
    assert owner.store == {"id": "1", "storeCode": "STR-000001", "businessName": "Asha Stores"}
    assert owner.user["displayName"] == "Asha S."
    assert owner.get("/api/store").json["email"] == "ASHA@kirana.example"
    # The logo was cleared, as sent.
    assert owner.get("/api/store/logo").status_code == 404
    with app.app_context():
        assert db.session.scalar(select(func.count()).select_from(Store)) == 1


def test_registering_with_a_verified_stores_email_is_409(client, make_store):
    make_store()

    response = client.post("/api/auth/register", json=REGISTRATION)

    assert (response.status_code, response.json["detail"]) == (409, "An account with this email address already exists.")
    assert "code" not in response.json


def test_registering_when_the_email_cant_be_sent(app, client, smtp_failure):
    response = _register(client)

    assert response.json == {"email": EMAIL, "verificationEmailSent": False}
    # A failed send leaves no code behind.
    assert _codes(app) == []
    assert _store_verified_at(app) is None


# ---- Signing in to a pending store ---------------------------------------------------------------------------------


def test_signing_in_to_a_pending_store_is_refused_and_sends_a_code(app, client):
    _register(client)
    _age_codes(app, minutes=2)

    response = _login(client)

    assert problem(response) == (403, "email_not_verified", "Sign-in failed", CODE_SENT)
    assert "token" not in response.json
    assert len(emails_to(app, EMAIL)) == 2
    assert _verify(client, last_code(app, EMAIL)).status_code == 200


def test_signing_in_within_the_cooldown_sends_nothing_new(app, client):
    _register(client)

    response = _login(client)

    assert problem(response) == (403, "email_not_verified", "Sign-in failed", CODE_ALREADY_SENT)
    assert len(emails_to(app, EMAIL)) == 1


def test_signing_in_to_a_pending_store_when_the_email_cant_be_sent(app, client, smtp_failure):
    _register(client)

    response = _login(client)

    assert problem(response) == (403, "email_not_verified", "Sign-in failed", SEND_FAILED)
    assert _codes(app) == []


def test_a_wrong_password_for_a_pending_store_is_still_401(app, client):
    _register(client)
    _age_codes(app, minutes=2)

    response = _login(client, password="Wrong1234")

    assert (response.status_code, response.json["detail"]) == (401, "Invalid email or password.")
    # Nothing is sent to someone who doesn't know the password.
    assert len(emails_to(app, EMAIL)) == 1


def test_staff_of_a_verified_store_sign_in_without_verifying(app, client, owner):
    response = owner.post(
        "/api/users", json={"displayName": "Amit Kumar", "email": "amit@kirana.example", "role": "Cashier", "password": PASSWORD}
    )
    assert response.status_code == 201

    cashier = sign_in(client, "amit@kirana.example")

    assert cashier.get("/api/auth/me").status_code == 200
    assert emails_to(app, "amit@kirana.example") == []


# ---- Verifying -----------------------------------------------------------------------------------------------------


def test_the_right_code_verifies_the_store_and_returns_its_code(app, client):
    _register(client)

    response = _verify(client, last_code(app, EMAIL))

    assert (response.status_code, response.json) == (200, {"email": EMAIL, "storeCode": "STR-000001"})
    # No sign-in.
    assert "token" not in response.json
    assert _store_verified_at(app) is not None
    assert _codes(app) == []
    assert sign_in(client, EMAIL).user["role"] == "Owner"


def test_the_code_may_have_spaces(app, client):
    _register(client)
    code = last_code(app, EMAIL)

    assert _verify(client, f" {code[:3]} {code[3:]} ").status_code == 200


def test_a_wrong_code_counts_an_attempt(app, client):
    _register(client)
    code = last_code(app, EMAIL)

    response = _verify(client, _wrong(code))

    assert problem(response) == (400, "invalid_code", "Verification failed", INVALID_CODE)
    assert [row.attempts for row in _codes(app)] == [1]
    # The right one still works.
    assert _verify(client, code).status_code == 200


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 34 5", None, 123456])
def test_a_code_that_isnt_six_digits_is_wrong_without_counting(app, client, code):
    _register(client)

    response = _verify(client, code)

    assert problem(response)[:2] == (400, "invalid_code")
    assert [row.attempts for row in _codes(app)] == [0]


def test_the_code_dies_after_five_wrong_tries(app, client):
    _register(client)
    code = last_code(app, EMAIL)
    for _ in range(5):
        assert _verify(client, _wrong(code)).status_code == 400

    response = _verify(client, code)

    assert problem(response) == (400, "invalid_code", "Verification failed", INVALID_CODE)
    assert _store_verified_at(app) is None


def test_an_expired_code_is_wrong(app, client):
    _register(client)
    code = last_code(app, EMAIL)
    with app.app_context():
        db.session.execute(update(EmailCode).values(expires_at=utcnow() - timedelta(seconds=1)))
        db.session.commit()

    assert problem(_verify(client, code))[:2] == (400, "invalid_code")


def test_a_code_expires_after_the_configured_minutes(app, client):
    _register(client)

    [row] = _codes(app)

    lifetime = as_utc(row.expires_at) - as_utc(row.created_at)
    assert lifetime == timedelta(minutes=15)


def test_an_unknown_email_is_the_same_wrong_code(app, client):
    _register(client)

    response = _verify(client, last_code(app, EMAIL), email="nobody@kirana.example")

    assert problem(response) == (400, "invalid_code", "Verification failed", INVALID_CODE)


def test_verifying_again_is_409(app, client):
    _register(client)
    code = last_code(app, EMAIL)
    _verify(client, code)

    response = _verify(client, code)

    assert problem(response) == (409, "already_verified", "Verification failed", ALREADY_VERIFIED)


def test_a_staff_member_of_a_verified_store_is_already_verified(client, owner, add_staff):
    add_staff(owner, "Cashier", email="amit@kirana.example")

    assert problem(_verify(client, "123456", email="amit@kirana.example"))[:2] == (409, "already_verified")


def test_a_reset_code_doesnt_verify(app, client):
    _register(client)
    _age_codes(app, minutes=2)
    client.post("/api/auth/password-reset/request", json={"email": EMAIL})

    assert problem(_verify(client, last_code(app, EMAIL)))[:2] == (400, "invalid_code")


# ---- Resending the verification code -------------------------------------------------------------------------------


def test_resend_sends_a_new_code_that_replaces_the_old(app, client):
    _register(client)
    first = last_code(app, EMAIL)
    _age_codes(app, minutes=2)

    response = client.post("/api/auth/verify-email/resend", json={"email": EMAIL})

    assert response.status_code == 204
    assert len(emails_to(app, EMAIL)) == 2
    second = last_code(app, EMAIL)
    if first != second:
        assert _verify(client, first).status_code == 400
    assert _verify(client, second).status_code == 200


def test_resend_within_the_cooldown_is_429(app, client):
    _register(client)

    response = client.post("/api/auth/verify-email/resend", json={"email": EMAIL})

    assert problem(response) == (429, "too_many_requests", "Code not sent", TOO_MANY)
    assert len(emails_to(app, EMAIL)) == 1


@pytest.mark.parametrize("email", ["nobody@kirana.example", "amit@kirana.example", EMAIL])
def test_resend_sends_nothing_for_an_unknown_email_staff_or_a_verified_store(app, client, owner, add_staff, email):
    add_staff(owner, "Cashier", email="amit@kirana.example")
    sent = len(app.extensions["mail_outbox"])

    response = client.post("/api/auth/verify-email/resend", json={"email": email})

    assert response.status_code == 204
    assert len(app.extensions["mail_outbox"]) == sent


def test_resend_when_the_email_cant_be_sent_is_503_and_leaves_no_code(app, client, smtp_failure):
    app.config["MAIL_BACKEND"] = "memory"
    _register(client)
    _age_codes(app, minutes=2)
    app.config["MAIL_BACKEND"] = "smtp"

    response = client.post("/api/auth/verify-email/resend", json={"email": EMAIL})

    assert problem(response) == (503, "email_not_sent", "Code not sent", NOT_SENT)
    assert _codes(app) == []
    # No cooldown started: the next try sends at once.
    app.config["MAIL_BACKEND"] = "memory"
    assert client.post("/api/auth/verify-email/resend", json={"email": EMAIL}).status_code == 204


@pytest.mark.parametrize("path", ["/api/auth/verify-email/resend", "/api/auth/password-reset/request"])
@pytest.mark.parametrize(("email", "detail"), [("", "Email is required."), ("  ", "Email is required."), ("not-an-email", "Enter a valid email address.")])
def test_asking_for_a_code_needs_a_valid_email(client, path, email, detail):
    response = client.post(path, json={"email": email})

    assert (response.status_code, response.json["title"], response.json["detail"]) == (400, "Code not sent", detail)
    assert "code" not in response.json


# ---- Password reset ------------------------------------------------------------------------------------------------


def _request_reset(client, email=EMAIL):
    return client.post("/api/auth/password-reset/request", json={"email": email})


def _confirm_reset(client, code, email=EMAIL, password=NEW_PASSWORD):
    return client.post("/api/auth/password-reset/confirm", json={"email": email, "code": code, "newPassword": password})


def test_the_owner_resets_a_forgotten_password(app, client, owner):
    other_till = sign_in(client, EMAIL)

    assert _request_reset(client).status_code == 204
    message = emails_to(app, EMAIL)[-1]
    code = last_code(app, EMAIL)
    assert message["subject"] == "Your Sales Hub password reset code"
    assert message["body"] == (
        "Hello Asha Sharma,\n\n"
        f"Your Sales Hub password reset code is {code}.\n\n"
        "Enter it in GodaamPe to choose a new password. It expires in 15 minutes.\n\n"
        "If you didn't ask to reset your password, you can ignore this email. Your password has not changed.\n\n"
        "GodaamPe\n"
    )
    assert message["html_paragraphs"] == [
        "Hello Asha Sharma,",
        f"Your Sales Hub password reset code is <strong>{code}</strong>.",
        "Enter it in GodaamPe to choose a new password. It expires in 15 minutes.",
        "If you didn't ask to reset your password, you can ignore this email. Your password has not changed.",
        "GodaamPe",
    ]

    response = _confirm_reset(client, code)

    assert response.status_code == 204
    # Every session ended; the old password no longer works; the new one does.
    for session in (owner, other_till):
        me = session.get("/api/auth/me")
        assert (me.status_code, me.json["detail"]) == (401, SESSION_EXPIRED)
    assert _login(client).status_code == 401
    assert sign_in(client, EMAIL, NEW_PASSWORD).user["role"] == "Owner"
    assert _codes(app) == []


def test_a_staff_member_resets_a_forgotten_password(app, client, owner, add_staff):
    cashier = add_staff(owner, "Cashier", "Amit Kumar", email="amit@kirana.example")

    assert _request_reset(client, "AMIT@kirana.example").status_code == 204
    assert emails_to(app, "amit@kirana.example")[-1]["body"].startswith("Hello Amit Kumar,\n")
    response = _confirm_reset(client, last_code(app, "amit@kirana.example"), email="amit@kirana.example")

    assert response.status_code == 204
    assert cashier.get("/api/auth/me").status_code == 401
    assert sign_in(client, "amit@kirana.example", NEW_PASSWORD).user["role"] == "Cashier"
    # The owner's session is untouched.
    assert owner.get("/api/auth/me").status_code == 200


def test_resetting_verifies_a_pending_store(app, client):
    _register(client)
    _age_codes(app, minutes=2)
    _request_reset(client)

    response = _confirm_reset(client, last_code(app, EMAIL))

    assert response.status_code == 204
    assert _store_verified_at(app) is not None
    # The verification code went with it.
    assert _codes(app) == []
    assert sign_in(client, EMAIL, NEW_PASSWORD).store["storeCode"] == "STR-000001"


def test_a_reset_request_for_an_unknown_email_sends_nothing(app, client, owner):
    sent = len(app.extensions["mail_outbox"])

    response = _request_reset(client, "nobody@kirana.example")

    assert response.status_code == 204
    assert len(app.extensions["mail_outbox"]) == sent


def test_a_deactivated_user_gets_no_reset_code(app, client, owner, add_staff):
    cashier = add_staff(owner, "Cashier", email="amit@kirana.example")
    owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": False})

    response = _request_reset(client, "amit@kirana.example")

    assert response.status_code == 204
    assert emails_to(app, "amit@kirana.example") == []


def test_a_reset_code_from_before_deactivation_doesnt_work(app, client, owner, add_staff):
    cashier = add_staff(owner, "Cashier", email="amit@kirana.example")
    _request_reset(client, "amit@kirana.example")
    owner.put(f"/api/users/{cashier.user['id']}", json={"displayName": "Amit Kumar", "role": "Cashier", "isActive": False})

    response = _confirm_reset(client, last_code(app, "amit@kirana.example"), email="amit@kirana.example")

    assert problem(response) == (400, "invalid_code", "Password not reset", INVALID_CODE)


def test_a_reset_request_within_the_cooldown_is_429(app, client, owner):
    _request_reset(client)

    response = _request_reset(client)

    assert problem(response) == (429, "too_many_requests", "Code not sent", TOO_MANY)
    assert len(emails_to(app, EMAIL)) == 2  # the verification code, then one reset code


def test_a_reset_request_when_the_email_cant_be_sent_is_503(app, client, owner, smtp_failure):
    response = _request_reset(client)

    assert problem(response) == (503, "email_not_sent", "Code not sent", NOT_SENT)
    assert _codes(app, "reset") == []


def test_a_reset_with_a_weak_password_is_refused_first(app, client, owner):
    _request_reset(client)

    response = _confirm_reset(client, "000000", password="weak")

    assert (response.status_code, response.json["title"], response.json["detail"]) == (400, "Password not reset", WEAK_PASSWORD)
    assert "code" not in response.json
    # The code wasn't checked, so no attempt was counted.
    assert [row.attempts for row in _codes(app, "reset")] == [0]


def test_a_reset_with_a_wrong_code_is_refused(app, client, owner):
    _request_reset(client)
    code = last_code(app, EMAIL)

    response = _confirm_reset(client, _wrong(code))

    assert problem(response) == (400, "invalid_code", "Password not reset", INVALID_CODE)
    assert [row.attempts for row in _codes(app, "reset")] == [1]
    assert owner.get("/api/auth/me").status_code == 200
    assert _login(client).status_code == 200


def test_a_reset_for_an_unknown_email_is_the_same_wrong_code(client):
    response = _confirm_reset(client, "123456", email="nobody@kirana.example")

    assert problem(response) == (400, "invalid_code", "Password not reset", INVALID_CODE)


def test_a_verification_code_doesnt_reset_the_password(app, client):
    _register(client)

    response = _confirm_reset(client, last_code(app, EMAIL))

    assert problem(response)[:2] == (400, "invalid_code")
    assert _store_verified_at(app) is None


def test_a_reset_code_works_once(app, client, owner):
    _request_reset(client)
    code = last_code(app, EMAIL)
    _confirm_reset(client, code)

    assert problem(_confirm_reset(client, code, password="Another789"))[:2] == (400, "invalid_code")


def test_the_html_escapes_the_users_name():
    from sales_service.auth.email_codes import VERIFY, _bodies

    text, html_paragraphs = _bodies(VERIFY, "Asha <b>Sharma</b> & Co", "042137", 15)

    assert text.startswith("Hello Asha <b>Sharma</b> & Co,\n")  # plain text: as typed
    assert html_paragraphs[:2] == [
        "Hello Asha &lt;b&gt;Sharma&lt;/b&gt; &amp; Co,",
        "Your Sales Hub verification code is <strong>042137</strong>.",
    ]
