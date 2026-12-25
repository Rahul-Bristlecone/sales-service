"""The owner manages the store's staff (DESIGN.md 2 and 3.7)."""

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError

from sales_service.auth import pins
from sales_service.auth.models import FORMER_USER_PASSWORD_HASH, User
from sales_service.auth.roles import Role, parse_role
from sales_service.auth.service import DUPLICATE_EMAIL, find_user_by_email, hash_password, to_user
from sales_service.auth.tokens import end_sessions
from sales_service.auth.validation import check_email, check_password, read_text_fields
from sales_service.common.errors import ApiError
from sales_service.common.queries import find_in_store
from sales_service.common.requests import bool_field, text_field
from sales_service.extensions.database import db

_SAVE_FAILED = "User not saved"
_PIN_NOT_SAVED = "PIN not saved"
_NAME_FIELD = (("displayName", "display_name", "Name", 120),)


def list_users(store_id: int) -> list[dict]:
    """The owner first, then by name. Former users (Delete My Data) aren't the store's users any more."""
    users = db.session.scalars(
        select(User)
        .where(User.store_id == store_id, User.password_hash != FORMER_USER_PASSWORD_HASH)
        .order_by(case((User.role == Role.OWNER, 0), else_=1), func.lower(User.display_name), User.id)
    ).all()
    return [to_user(user) for user in users]


def create_user(store_id: int, body: dict) -> dict:
    values = read_text_fields(body, _NAME_FIELD, _SAVE_FAILED)
    email = text_field(body, "email")
    check_email(email, _SAVE_FAILED)
    role = parse_role(body.get("role"), Role.STAFF)
    if role is None:
        raise ApiError(400, _SAVE_FAILED, "A new user can be a Manager or a Cashier.")
    password = body.get("password")
    check_password(password, _SAVE_FAILED)
    if find_user_by_email(email) is not None:
        raise ApiError(409, _SAVE_FAILED, DUPLICATE_EMAIL)

    user = User(store_id=store_id, email=email, password_hash=hash_password(password), role=role, **values)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError(409, _SAVE_FAILED, DUPLICATE_EMAIL)
    return to_user(user)


def update_user(store_id: int, user_id_text, body: dict) -> dict:
    """
    {displayName, role, isActive}; a missing role or isActive keeps the current one. The owner's role and active flag
    can't change. Deactivating ends the user's sessions; a role change takes effect on their next request. Only
    cashiers have PINs, so a cashier made a Manager loses theirs. Deactivating keeps the PIN.
    """
    user = _require_user(store_id, user_id_text)
    values = read_text_fields(body, _NAME_FIELD, _SAVE_FAILED)

    role = user.role
    if body.get("role") is not None:
        role = parse_role(body.get("role"))
        if role is None:
            raise ApiError(400, _SAVE_FAILED, "Choose Manager or Cashier.")
    is_active = bool_field(body, "isActive", _SAVE_FAILED)
    if is_active is None:
        is_active = user.is_active

    if user.role == Role.OWNER:
        if role != Role.OWNER or not is_active:
            raise ApiError(400, _SAVE_FAILED, "The store's owner can't be given another role or deactivated.")
    elif role == Role.OWNER:
        raise ApiError(400, _SAVE_FAILED, "A store has one owner. Choose Manager or Cashier.")

    user.display_name = values["display_name"]
    user.role = role
    if role != Role.CASHIER:
        pins.remove_pin(user)
    if user.is_active and not is_active:
        end_sessions(user)
    user.is_active = is_active
    db.session.commit()
    return to_user(user)


def reset_password(store_id: int, user_id_text, body: dict) -> None:
    """Sets a new password and ends the user's sessions: they sign in again with it."""
    user = _require_user(store_id, user_id_text)
    password = body.get("newPassword")
    check_password(password, "Password not reset")
    user.password_hash = hash_password(password)
    end_sessions(user)
    db.session.commit()


def set_pin(store_id: int, user_id_text, body: dict) -> dict:
    """
    Sets or replaces a cashier's PIN and clears a lock (DESIGN.md 3.9). Only cashiers sign in with a PIN. Sessions go
    on: the PIN works only on a till.
    """
    user = _require_user(store_id, user_id_text)
    if user.role != Role.CASHIER:
        raise ApiError(400, _PIN_NOT_SAVED, pins.ONLY_CASHIERS_MESSAGE)
    pins.set_pin(user, pins.check_pin_rules(body.get("pin"), _PIN_NOT_SAVED))
    db.session.commit()
    return to_user(user)


def remove_pin(store_id: int, user_id_text) -> dict:
    """The user can no longer sign in with a PIN. Nothing to do for a user without one."""
    user = _require_user(store_id, user_id_text)
    pins.remove_pin(user)
    db.session.commit()
    return to_user(user)


def _require_user(store_id: int, user_id_text) -> User:
    """
    The store's user, or 404. A former user (Delete My Data) is not found: their deletion can't be undone, so nobody
    renames, reactivates or gives them a password or PIN again.
    """
    user = find_in_store(User, store_id, user_id_text)
    if user is None or user.password_hash == FORMER_USER_PASSWORD_HASH:
        raise ApiError(404, "User not found", "The user could not be found.")
    return user
