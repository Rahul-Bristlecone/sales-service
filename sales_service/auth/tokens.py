"""
Access tokens. There are no refresh tokens: a token lasts JWT_EXPIRES_HOURS (a shift), then staff sign in again.

Each token carries the user's token_version. extensions/jwt.py rejects a token whose version is behind the user's, so
moving the version on (end_sessions) ends every session the user has at once, on their next request.
"""

from datetime import UTC, datetime

from flask_jwt_extended import create_access_token, decode_token

from sales_service.auth.models import User

SESSION_EXPIRED = "Your session has expired. Please sign in again."
TOKEN_VERSION_CLAIM = "token_version"


def issue_token(user: User) -> dict:
    token = create_access_token(
        identity=str(user.id),
        additional_claims={"store_id": user.store_id, TOKEN_VERSION_CLAIM: user.token_version},
    )
    return {"token": token, "expiresAtUtc": datetime.fromtimestamp(decode_token(token)["exp"], UTC)}


def end_sessions(user: User) -> None:
    """Every token issued to the user so far stops working. The caller commits."""
    user.token_version = (user.token_version or 0) + 1
