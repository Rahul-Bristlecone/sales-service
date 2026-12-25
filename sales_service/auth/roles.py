"""Roles and the decorators that enforce DESIGN.md section 2. The role is the database's, read on every request."""

from functools import wraps

from flask_jwt_extended import current_user, jwt_required

from sales_service.common.errors import ApiError
from sales_service.common.requests import parse_choice


class Role:
    OWNER = "Owner"
    MANAGER = "Manager"
    CASHIER = "Cashier"

    ALL = (OWNER, MANAGER, CASHIER)
    # What the owner can give the users it adds. A store has exactly one owner: the person who registered it.
    STAFF = (MANAGER, CASHIER)


ONLY_MANAGER = "Only a manager or the owner can do that."
ONLY_OWNER = "Only the store's owner can do that."


def parse_role(value, allowed=Role.ALL) -> str | None:
    """Case-insensitive; None when the value isn't one of `allowed`."""
    return parse_choice(value, allowed)


def signed_in(view):
    """Any signed-in user of the store (A in DESIGN.md 5.3)."""
    return jwt_required()(view)


def _requires(roles: tuple[str, ...], detail: str):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if current_user.role not in roles:
                raise ApiError(403, "Not allowed", detail)
            return view(*args, **kwargs)

        return jwt_required()(wrapper)

    return decorator


manager_or_owner = _requires((Role.OWNER, Role.MANAGER), ONLY_MANAGER)  # M
owner_only = _requires((Role.OWNER,), ONLY_OWNER)  # O
