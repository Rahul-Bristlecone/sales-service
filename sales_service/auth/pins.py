"""
PIN sign-in on a till, and the PIN rules (DESIGN.md 3.9).

Only cashiers have PINs. The owner sets, replaces and removes them (users/service.py); a cashier changes their own by
typing the current one. A PIN is 4 to 6 digits, not all one digit and not a straight run up or down, and is kept only
as a salted hash made like a password's (PASSWORD_HASH_METHOD).

Every wrong PIN, at sign-in or when changing it, counts, and a right one resets the count. The PIN_MAX_ATTEMPTS-th
wrong PIN in a row locks it until the owner sets a new one; email and password still work. The user's row is locked
while a PIN is checked and the count goes up in SQL, so guesses sent at the same moment are checked one at a time and
all counted.
"""

import re

from flask import current_app
from sqlalchemy import select
from werkzeug.security import check_password_hash

from sales_service.auth.models import User
from sales_service.auth.roles import Role
from sales_service.auth.service import DEACTIVATED, SIGN_IN_FAILED, hash_password, signed_in_session
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.common.requests import parse_id
from sales_service.extensions.database import commit_and_answer, db
from sales_service.tills.models import Till

# The app tells these apart by their code (DESIGN.md 5.1).
PIN_UNAVAILABLE = "pin_unavailable"
WRONG_PIN = "wrong_pin"
PIN_LOCKED = "pin_locked"

PIN_FORMAT_MESSAGE = "A PIN is 4 to 6 digits."
PIN_TOO_SIMPLE_MESSAGE = "Choose a PIN that isn't all one digit or a run like 1234."
ONLY_CASHIERS_MESSAGE = "Only cashiers sign in with a PIN."
NO_PIN_MESSAGE = "You don't have a PIN yet. Ask the store's owner to set one."
PIN_UNAVAILABLE_MESSAGE = "PIN sign-in isn't available for you. Sign in with your email and password."
PIN_LOCKED_MESSAGE = (
    "Your PIN is locked after too many wrong tries. "
    "Sign in with your email and password, and ask the store's owner to set a new PIN."
)

PIN_NOT_CHANGED = "PIN not changed"

_PIN = re.compile(r"[0-9]{4,6}")


def wrong_pin_message(tries_left: int) -> str:
    return f"Wrong PIN. {tries_left} more wrong {'try' if tries_left == 1 else 'tries'} will lock it."


def check_pin_rules(pin, title: str) -> str:
    """The PIN when it follows the rules; otherwise 400."""
    if not isinstance(pin, str) or not _PIN.fullmatch(pin):
        raise ApiError(400, title, PIN_FORMAT_MESSAGE)
    # All one digit: every step 0. A straight run: every step +1 (1234) or every step -1 (987654).
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    if steps in ({0}, {1}, {-1}):
        raise ApiError(400, title, PIN_TOO_SIMPLE_MESSAGE)
    return pin


def set_pin(user: User, pin: str) -> None:
    """A new PIN, already checked against the rules; clears the count and any lock. Sessions go on. The caller commits."""
    user.pin_hash = hash_password(pin)
    user.pin_failed_attempts = 0
    user.pin_locked_at = None


def remove_pin(user: User) -> None:
    """The caller commits."""
    user.pin_hash = None
    user.pin_failed_attempts = 0
    user.pin_locked_at = None


def pin_login(till: Till, body: dict) -> dict:
    """
    POST api/auth/pin-login on a till whose key the route has checked. Then, in order: a cashier of the till's store
    with a PIN, active, not locked, and the right PIN. The answer and the session are a password sign-in's.
    """
    user = _lock_user(parse_id(body.get("userId")))
    if user is None or user.store_id != till.store_id or not user.has_pin:
        raise ApiError(403, SIGN_IN_FAILED, PIN_UNAVAILABLE_MESSAGE, PIN_UNAVAILABLE)
    if not user.is_active:
        raise ApiError(403, SIGN_IN_FAILED, DEACTIVATED)
    _refuse_if_locked(user, SIGN_IN_FAILED)
    _check_pin(user, body.get("pin"), 401, SIGN_IN_FAILED)

    now = utcnow()
    user.last_sign_in_at = now
    till.last_used_at = now
    return commit_and_answer(lambda: signed_in_session(user))


def change_own_pin(user: User, body: dict) -> None:
    """
    PUT api/auth/pin: a cashier changes their own PIN by typing the current one. The new PIN's rules are checked
    first, so a slip in it costs no try. Doesn't end sessions.
    """
    if user.role != Role.CASHIER:
        raise ApiError(400, PIN_NOT_CHANGED, ONLY_CASHIERS_MESSAGE)
    user = _lock_user(user.id)
    if user.pin_hash is None:
        raise ApiError(409, PIN_NOT_CHANGED, NO_PIN_MESSAGE)
    _refuse_if_locked(user, PIN_NOT_CHANGED)
    new_pin = check_pin_rules(body.get("newPin"), PIN_NOT_CHANGED)
    _check_pin(user, body.get("currentPin"), 400, PIN_NOT_CHANGED)

    set_pin(user, new_pin)
    db.session.commit()


def _lock_user(user_id: int | None) -> User | None:
    """The user, re-read and locked until commit, so their PIN guesses are checked one at a time."""
    if user_id is None:
        return None
    return db.session.scalars(
        select(User)
        .where(User.id == user_id)
        # OF users: the store is an eager outer join, which PostgreSQL can't lock.
        .with_for_update(of=User)
        .execution_options(populate_existing=True)
    ).first()


def _refuse_if_locked(user: User, title: str) -> None:
    if user.pin_locked_at is not None:
        raise ApiError(403, title, PIN_LOCKED_MESSAGE, PIN_LOCKED)


def _check_pin(user: User, pin, wrong_status: int, title: str) -> None:
    """
    The right PIN resets the count (the caller commits). A wrong one, including anything that isn't 4 to 6 digits,
    counts, committed at once even though the request then fails: 403 pin_locked on the try that locks it, otherwise
    wrong_pin with the tries left.
    """
    if isinstance(pin, str) and _PIN.fullmatch(pin) and check_password_hash(user.pin_hash, pin):
        user.pin_failed_attempts = 0
        return

    # In SQL, from the row's own value; the flush expires the attribute, so reading it reloads the new count.
    user.pin_failed_attempts = User.pin_failed_attempts + 1
    db.session.flush()
    failed = user.pin_failed_attempts
    max_attempts = current_app.config["PIN_MAX_ATTEMPTS"]
    if failed >= max_attempts:
        user.pin_locked_at = utcnow()
    db.session.commit()
    if failed >= max_attempts:
        raise ApiError(403, title, PIN_LOCKED_MESSAGE, PIN_LOCKED)
    raise ApiError(wrong_status, title, wrong_pin_message(max_attempts - failed), WRONG_PIN)
