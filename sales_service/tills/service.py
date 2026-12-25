"""
Tills set up for PIN sign-in (DESIGN.md 3.9): set up, list, remove, and the till key.

An owner or manager sets a PC up as a till once and gets its till key, 32 random bytes in URL-safe base64, which is
never sent again. The service keeps only the key's SHA-256. The PC sends the key in the X-Till-Key header to the till
routes (GET and DELETE api/tills/current, POST api/auth/pin-login), which take it instead of a bearer token. A missing,
unknown or removed key is 401 till_not_recognised, and the app forgets the key.
"""

import hashlib
import hmac
import secrets

from flask import request
from sqlalchemy import case, func, select

from sales_service.auth.models import User
from sales_service.auth.roles import Role
from sales_service.common.errors import ApiError
from sales_service.common.queries import find_in_store
from sales_service.common.requests import text_field
from sales_service.extensions.database import db
from sales_service.stores.models import Store
from sales_service.stores.service import to_store_summary
from sales_service.tills.models import Till

TILL_KEY_HEADER = "X-Till-Key"
TILL_NOT_RECOGNISED = "till_not_recognised"
TILL_NOT_RECOGNISED_MESSAGE = "This PC isn't set up for PIN sign-in any more. Sign in with your email and password."
NAME_MESSAGE = "Give the till a name of up to 60 characters."
NOT_FOUND_MESSAGE = "The till could not be found."
NAME_MAX_LENGTH = 60

_KEY_BYTES = 32
# A key is 43 characters. Anything far longer isn't one, and isn't worth hashing.
_KEY_MAX_LENGTH = 128


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def set_up(user: User, body: dict) -> dict:
    """A new till for the user's store. The answer carries the till key: the only time it is sent."""
    name = text_field(body, "name")
    if not name or len(name) > NAME_MAX_LENGTH:
        raise ApiError(400, "Till not set up", NAME_MESSAGE)
    key = secrets.token_urlsafe(_KEY_BYTES)
    till = Till(store_id=user.store_id, name=name, key_hash=hash_key(key), created_by_id=user.id)
    db.session.add(till)
    db.session.commit()
    return {"id": str(till.id), "name": till.name, "tillKey": key}


def list_tills(store_id: int) -> list[dict]:
    """The store's tills, most recently used first; those never used last, newest first."""
    rows = db.session.execute(
        select(Till, User.display_name)
        .join(User, User.id == Till.created_by_id)
        .where(Till.store_id == store_id)
        .order_by(
            case((Till.last_used_at.is_(None), 1), else_=0),
            Till.last_used_at.desc(),
            Till.created_at.desc(),
            Till.id.desc(),
        )
    ).all()
    return [
        {
            "id": str(till.id),
            "name": till.name,
            "createdBy": created_by,
            "createdAtUtc": till.created_at,
            "lastUsedAtUtc": till.last_used_at,
        }
        for till, created_by in rows
    ]


def remove(store_id: int, till_id_text) -> None:
    """The owner removes one of the store's tills, for example a lost PC. Its key stops working at once."""
    till = find_in_store(Till, store_id, till_id_text)
    if till is None:
        raise ApiError(404, "Till not found", NOT_FOUND_MESSAGE)
    db.session.delete(till)
    db.session.commit()


def require_till() -> Till:
    """The till whose key the request carries in X-Till-Key, or 401 till_not_recognised."""
    key = request.headers.get(TILL_KEY_HEADER) or ""
    till = None
    if key and len(key) <= _KEY_MAX_LENGTH:
        key_hash = hash_key(key)
        # Found by its hash, which nobody can steer, so the lookup's timing tells nothing about a key. The last
        # comparison is constant-time all the same.
        till = db.session.scalars(select(Till).where(Till.key_hash == key_hash)).first()
        if till is not None and not hmac.compare_digest(till.key_hash, key_hash):
            till = None
    if till is None:
        raise ApiError(401, "PIN sign-in unavailable", TILL_NOT_RECOGNISED_MESSAGE, TILL_NOT_RECOGNISED)
    return till


def current(till: Till) -> dict:
    """
    What the sign-in page shows on the till: its name, the store, and the store's active cashiers who have a PIN, by
    name, each saying whether the PIN is locked. Nothing else about them.
    """
    cashiers = db.session.scalars(
        select(User)
        .where(
            User.store_id == till.store_id,
            User.role == Role.CASHIER,
            User.is_active.is_(True),
            User.pin_hash.is_not(None),
        )
        .order_by(func.lower(User.display_name), User.id)
    ).all()
    return {
        "tillId": str(till.id),
        "tillName": till.name,
        "store": to_store_summary(db.session.get(Store, till.store_id)),
        "cashiers": [
            {"id": str(cashier.id), "displayName": cashier.display_name, "pinLocked": cashier.pin_locked}
            for cashier in cashiers
        ],
    }


def remove_current(till: Till) -> None:
    """PIN sign-in turned off on the PC itself."""
    db.session.delete(till)
    db.session.commit()
