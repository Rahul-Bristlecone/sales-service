from flask_jwt_extended import JWTManager

from sales_service.auth.models import User
from sales_service.auth.tokens import SESSION_EXPIRED, TOKEN_VERSION_CLAIM
from sales_service.common.errors import problem
from sales_service.common.requests import parse_id
from sales_service.extensions.database import db

jwt = JWTManager()


@jwt.user_lookup_loader
def _load_user(_header, payload):
    """
    The user is read on every request, so the role in force is the database's. A token stops working when its
    token_version is behind the user's: deactivating the user, an owner's password reset, a password change and
    Delete My Data each move it on. Nothing of a closed store (Delete My Data by its owner) is served to anyone; its
    store comes with the user, so checking costs no query.
    """
    user_id = parse_id(payload.get("sub"))
    user = db.session.get(User, user_id) if user_id else None
    if user is None or not user.is_active or payload.get(TOKEN_VERSION_CLAIM) != user.token_version:
        return None
    if user.store.deleted_at is not None:
        return None
    from sales_service.billing import enforce
    enforce(user.store)
    return user


# Every token problem is a 401 (flask-jwt-extended defaults some to 422), so the client returns to sign-in: a session
# that ended, a missing token, an invalid one and an expired one alike.
@jwt.user_lookup_error_loader
@jwt.unauthorized_loader
@jwt.invalid_token_loader
@jwt.expired_token_loader
def _session_expired(*_args):
    return problem(401, "Unauthorized", SESSION_EXPIRED)
