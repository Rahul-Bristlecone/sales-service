from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from sales_service.auth import email_codes
from sales_service.auth.email_codes import RESET, VERIFY
from sales_service.auth.models import User
from sales_service.auth.roles import Role
from sales_service.auth.tokens import end_sessions, issue_token
from sales_service.auth.validation import (
    check_email,
    check_password,
    read_logo,
    read_privacy_consent,
    read_store_profile,
)
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.common.requests import text_field
from sales_service.extensions.database import commit_and_answer, db
from sales_service.stores.models import Store
from sales_service.stores.service import store_code, to_store_summary

DUPLICATE_EMAIL = "An account with this email address already exists."
DEACTIVATED = "This account has been deactivated. Ask your store's owner."
SIGN_IN_FAILED = "Sign-in failed"

# Email verification and password reset (DESIGN.md 3.7 and 5.1): the app tells these errors apart by their code.
EMAIL_NOT_VERIFIED = "email_not_verified"
INVALID_CODE = "invalid_code"
ALREADY_VERIFIED = "already_verified"
TOO_MANY_REQUESTS = "too_many_requests"
EMAIL_NOT_SENT = "email_not_sent"

NOT_VERIFIED_CODE_SENT = "Verify your email address to finish registering. We've sent a code to {email}."
NOT_VERIFIED_SEND_FAILED = "Verify your email address to finish registering. Use Resend Code to get a code."
NOT_VERIFIED_CODE_ALREADY_SENT = "Verify your email address to finish registering. Enter the code we sent to {email}."
INVALID_CODE_MESSAGE = "The code is wrong or has expired. Check the latest email we sent, or send a new code."
ALREADY_VERIFIED_MESSAGE = "This email address is already verified. Sign in to continue."
TOO_MANY_REQUESTS_MESSAGE = "We sent a code less than a minute ago. Check your email, or try again in a minute."
EMAIL_NOT_SENT_MESSAGE = "We couldn't send the email just now. Please try again in a few minutes."

_VERIFICATION_FAILED = "Verification failed"
_CODE_NOT_SENT = "Code not sent"
_PASSWORD_NOT_RESET = "Password not reset"


def to_user(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "displayName": user.display_name,
        "role": user.role,
        "isActive": user.is_active,
        "createdAtUtc": user.created_at,
        "lastSignInAtUtc": user.last_sign_in_at,
        # Always false for owners and managers: only cashiers sign in with a PIN (DESIGN.md 3.9).
        "hasPin": user.has_pin,
        "pinLocked": user.pin_locked,
    }


def hash_password(password: str) -> str:
    return generate_password_hash(password, method=current_app.config["PASSWORD_HASH_METHOD"])


def find_user_by_email(email: str) -> User | None:
    return db.session.scalars(select(User).where(func.lower(User.email) == email.lower())).first()


def register(body: dict) -> dict:
    """
    Creates a store, with its logo when one is sent, and its Owner, whose display name is the contact person, then
    emails the owner a code to verify the registration (DESIGN.md 3.7): the store is pending until then. The store
    records the privacy policy version accepted, when, and the marketing opt-in. Registering again with a pending
    store's email replaces that registration, consent included, in place. Neither the store's id nor its code is
    returned: verifying returns the code.
    """
    title = "Registration failed"
    email = text_field(body, "email")
    password = body.get("password")
    profile = read_store_profile(body, title)
    check_email(email, title)
    check_password(password, title)
    logo, logo_content_type = read_logo(body, title, current_app.config["LOGO_MAX_BYTES"])
    privacy_policy_version, marketing_opt_in = read_privacy_consent(body, title)
    consent = {
        "privacy_policy_version": privacy_policy_version,
        "privacy_policy_accepted_at": utcnow(),
        "marketing_opt_in": marketing_opt_in,
    }

    owner = find_user_by_email(email)
    if owner is not None:
        if not _is_pending_owner(owner):
            raise ApiError(409, title, DUPLICATE_EMAIL)
        # Mistyped or abandoned: start again. The store keeps its id and code, which were never shown.
        store = owner.store
        for attribute, value in {**profile, **consent}.items():
            setattr(store, attribute, value)
        store.email, store.logo, store.logo_content_type = email, logo, logo_content_type
        owner.email = email
        owner.password_hash = hash_password(password)
        owner.display_name = profile["contact_person"]
        db.session.commit()
    else:
        store = Store(email=email, logo=logo, logo_content_type=logo_content_type, **profile, **consent)
        db.session.add(store)
        try:
            db.session.flush()
            store.store_code = store_code(store.id)
            owner = User(
                store_id=store.id,
                email=email,
                password_hash=hash_password(password),
                display_name=profile["contact_person"],
                role=Role.OWNER,
            )
            db.session.add(owner)
            db.session.commit()
        except IntegrityError:
            # Lost a race with another registration for the same email.
            db.session.rollback()
            raise ApiError(409, title, DUPLICATE_EMAIL)

    # No cooldown here: every registration sends a fresh code.
    sent = email_codes.issue_and_send(owner, VERIFY)
    return {"email": owner.email, "verificationEmailSent": sent}


def _is_pending_owner(user: User) -> bool:
    """The owner of a store whose registration isn't verified yet: the only user who can verify it."""
    return user.role == Role.OWNER and user.store.email_verified_at is None


def login(body: dict) -> dict:
    user = find_user_by_email(text_field(body, "email"))
    password = body.get("password")
    if user is None or not isinstance(password, str) or not check_password_hash(user.password_hash, password):
        raise ApiError(401, SIGN_IN_FAILED, "Invalid email or password.")
    # Only after the password is right, so the message reveals nothing to someone guessing.
    if not user.is_active:
        raise ApiError(403, SIGN_IN_FAILED, DEACTIVATED)
    if user.store.email_verified_at is None:
        raise ApiError(403, SIGN_IN_FAILED, _send_verification_on_sign_in(user), EMAIL_NOT_VERIFIED)

    user.last_sign_in_at = utcnow()
    return commit_and_answer(lambda: signed_in_session(user))


def _send_verification_on_sign_in(user: User) -> str:
    """
    The right password for a pending store: a new code, unless one went out within the cooldown. Returns the message
    that says which. Only the owner can verify the store (and is its only user until then), so nobody else gets one.
    """
    if not _is_pending_owner(user):
        return NOT_VERIFIED_SEND_FAILED
    if email_codes.sent_recently(user, VERIFY):
        return NOT_VERIFIED_CODE_ALREADY_SENT.format(email=user.email)
    if email_codes.issue_and_send(user, VERIFY):
        return NOT_VERIFIED_CODE_SENT.format(email=user.email)
    return NOT_VERIFIED_SEND_FAILED


def verify_email(body: dict) -> dict:
    """The owner's code verifies the store's registration and returns the store's code. It doesn't sign in."""
    user = find_user_by_email(text_field(body, "email"))
    if user is None:
        raise ApiError(400, _VERIFICATION_FAILED, INVALID_CODE_MESSAGE, INVALID_CODE)
    store = user.store
    if store.email_verified_at is not None:
        raise ApiError(409, _VERIFICATION_FAILED, ALREADY_VERIFIED_MESSAGE, ALREADY_VERIFIED)
    if user.role != Role.OWNER or not email_codes.check(user, VERIFY, body.get("code")):
        raise ApiError(400, _VERIFICATION_FAILED, INVALID_CODE_MESSAGE, INVALID_CODE)

    store.email_verified_at = utcnow()
    store.billing_started_at = store.email_verified_at
    db.session.commit()
    return {"email": user.email, "storeCode": store.store_code}


def resend_verification(body: dict) -> None:
    """
    A new verification code for a pending store's owner. Gives nothing away about other emails: an unknown one, a
    verified store's or a staff member's gets the same 204, with nothing sent.
    """
    user = _user_for_code_request(body)
    if user is None or not _is_pending_owner(user):
        return
    _issue_or_refuse(user, VERIFY)


def request_password_reset(body: dict) -> None:
    """A reset code for any active user, owner or staff, verified or not. Unknown or deactivated: 204, nothing sent."""
    user = _user_for_code_request(body)
    if user is None or not user.is_active:
        return
    _issue_or_refuse(user, RESET)


def confirm_password_reset(body: dict) -> None:
    """
    Sets the new password and ends every session the user has. The code proves the mailbox, so for a pending store's
    owner it also verifies the store. It doesn't sign in.
    """
    new = body.get("newPassword")
    check_password(new, _PASSWORD_NOT_RESET)
    user = find_user_by_email(text_field(body, "email"))
    if user is None or not user.is_active or not email_codes.check(user, RESET, body.get("code")):
        raise ApiError(400, _PASSWORD_NOT_RESET, INVALID_CODE_MESSAGE, INVALID_CODE)

    user.password_hash = hash_password(new)
    if _is_pending_owner(user):
        user.store.email_verified_at = utcnow()
        user.store.billing_started_at = user.store.email_verified_at
        email_codes.discard(user, VERIFY)
    end_sessions(user)
    db.session.commit()


def _user_for_code_request(body: dict) -> User | None:
    email = text_field(body, "email")
    check_email(email, _CODE_NOT_SENT)
    return find_user_by_email(email)


def _issue_or_refuse(user: User, purpose: str) -> None:
    if email_codes.sent_recently(user, purpose):
        raise ApiError(429, _CODE_NOT_SENT, TOO_MANY_REQUESTS_MESSAGE, TOO_MANY_REQUESTS)
    if not email_codes.issue_and_send(user, purpose):
        raise ApiError(503, _CODE_NOT_SENT, EMAIL_NOT_SENT_MESSAGE, EMAIL_NOT_SENT)


def current_session(user: User) -> dict:
    return {"user": to_user(user), "store": to_store_summary(user.store)}


def signed_in_session(user: User) -> dict:
    """What signing in answers, with a password or a PIN: a new token, the user and the store."""
    return {**issue_token(user), **current_session(user)}


def change_password(user: User, body: dict) -> None:
    """Ends every session the user has, this one included: the client signs in again with the new password."""
    title = "Password not changed"
    current = body.get("currentPassword")
    new = body.get("newPassword")
    if not isinstance(current, str) or not check_password_hash(user.password_hash, current):
        raise ApiError(400, title, "The current password is incorrect.")
    check_password(new, title)

    user.password_hash = hash_password(new)
    end_sessions(user)
    db.session.commit()
