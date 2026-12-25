from sales_service.auth.roles import Role
from sales_service.common.base_model import BaseModel
from sales_service.common.clock import utcnow
from sales_service.extensions.database import db

# Delete My Data (DESIGN.md 3.7, deletion/service.py): a user who deleted their data keeps their row, which the store's
# bills and stock movements point at, as a former user: this name, and this password hash, which no password matches
# (a real hash is "method$salt$hash") and which tells a former user from a deactivated one.
FORMER_USER_NAME = "Former user"
FORMER_USER_PASSWORD_HASH = "!deleted"


class User(BaseModel):
    """A member of a store's staff. The owner registered the store; the owner adds everyone else."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False, index=True)
    email = db.Column(db.String(254), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    display_name = db.Column(db.String(120), nullable=False)
    # Owner, Manager or Cashier (auth/roles.py). Read from here on every request, never from the token.
    role = db.Column(db.String(16), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # Copied into each token. Moving it on ends every session the user has (extensions/jwt.py).
    token_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    last_sign_in_at = db.Column(db.DateTime(timezone=True), nullable=True)
    # PIN sign-in on a till (DESIGN.md 3.9, auth/pins.py): a salted hash made like a password's. NULL: no PIN. Only
    # cashiers have one; making a cashier a Manager removes it.
    pin_hash = db.Column(db.String(255), nullable=True)
    # Wrong PINs in a row, at sign-in or when changing it; a right one resets it.
    pin_failed_attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    # When the PIN_MAX_ATTEMPTS-th wrong PIN in a row locked it; NULL unless locked. The owner setting a PIN unlocks it.
    pin_locked_at = db.Column(db.DateTime(timezone=True), nullable=True)

    store = db.relationship("Store", lazy="joined")

    @property
    def has_pin(self) -> bool:
        return self.role == Role.CASHIER and self.pin_hash is not None

    @property
    def pin_locked(self) -> bool:
        return self.has_pin and self.pin_locked_at is not None


# Emails are compared case-insensitively, so uniqueness is too. Unique across all stores: an email signs in to one store.
db.Index("ux_users_email_lower", db.func.lower(User.email), unique=True)


class EmailCode(db.Model):
    """
    The live code emailed to a user, one per purpose (auth/email_codes.py): the owner's code to verify the store's
    registration, or any user's code to reset their password. Kept only as an HMAC, never in clear.
    """

    __tablename__ = "email_codes"
    __table_args__ = (db.UniqueConstraint("user_id", "purpose", name="uq_email_codes_user_purpose"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("sales.users.id", ondelete="CASCADE"), nullable=False)
    # verify or reset
    purpose = db.Column(db.String(16), nullable=False)
    # HMAC-SHA256 (hex) of "{purpose}:{user_id}:{code}", keyed with JWT_SECRET_KEY.
    code_hash = db.Column(db.String(64), nullable=False)
    # Wrong guesses so far; at EMAIL_CODE_MAX_ATTEMPTS the code is dead even if right.
    attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    # When the code was sent: the resend cooldown runs from it. A new code for the same purpose replaces the row.
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
