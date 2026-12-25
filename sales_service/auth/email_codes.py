"""
The 6-digit codes emailed to verify a store's registration or reset a password (DESIGN.md 3.7).

One live code per user and purpose; issuing another replaces it. A code is kept only as an HMAC keyed with
JWT_SECRET_KEY, works for EMAIL_CODE_TTL_MINUTES, and dies after EMAIL_CODE_MAX_ATTEMPTS wrong guesses. Another can
be sent EMAIL_CODE_RESEND_SECONDS after the last.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta
from html import escape

from flask import current_app
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from sales_service.auth.models import EmailCode, User
from sales_service.common.clock import as_utc, utcnow
from sales_service.common.mail import send_email
from sales_service.extensions.database import db

VERIFY = "verify"
RESET = "reset"

PRODUCT = "Sales Hub"

_SUBJECTS = {
    VERIFY: f"Your {PRODUCT} verification code",
    RESET: f"Your {PRODUCT} password reset code",
}

# The emails' paragraphs, for the plain text and the HTML alike; the HTML shows {code} in bold.
_PARAGRAPHS = {
    VERIFY: (
        "Hello {name},",
        "Your {product} verification code is {code}.",
        "Enter it in GodaamPe to finish registering. It expires in {minutes} minutes.",
        "If you didn't register, you can ignore this email.",
        "GodaamPe",
    ),
    RESET: (
        "Hello {name},",
        "Your {product} password reset code is {code}.",
        "Enter it in GodaamPe to choose a new password. It expires in {minutes} minutes.",
        "If you didn't ask to reset your password, you can ignore this email. Your password has not changed.",
        "GodaamPe",
    ),
}


def _bodies(purpose: str, name: str, code: str, minutes: int) -> tuple[str, list[str]]:
    """(plain text, HTML paragraphs) of the email carrying the code: the same words, with the code in bold and the
    name escaped in the HTML."""
    values = {"name": name, "product": PRODUCT, "code": code, "minutes": minutes}
    paragraphs = _PARAGRAPHS[purpose]
    text = "\n\n".join(paragraph.format(**values) for paragraph in paragraphs) + "\n"
    html_values = {key: escape(str(value)) for key, value in values.items()} | {"code": f"<strong>{code}</strong>"}
    return text, [escape(paragraph, quote=False).format(**html_values) for paragraph in paragraphs]


def _hash(purpose: str, user_id: int, code: str) -> str:
    key = current_app.config["JWT_SECRET_KEY"].encode("utf-8")
    return hmac.new(key, f"{purpose}:{user_id}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def _find(user: User, purpose: str) -> EmailCode | None:
    return db.session.scalars(select(EmailCode).where(EmailCode.user_id == user.id, EmailCode.purpose == purpose)).first()


def sent_recently(user: User, purpose: str) -> bool:
    """A code for this purpose went out within the resend cooldown."""
    row = _find(user, purpose)
    if row is None:
        return False
    cooldown = timedelta(seconds=current_app.config["EMAIL_CODE_RESEND_SECONDS"])
    return as_utc(row.created_at) + cooldown > utcnow()


def issue_and_send(user: User, purpose: str) -> bool:
    """
    A new code for the purpose, replacing any earlier one, emailed to the user. Commits. When the email can't be
    sent, the code is deleted again: a failed send leaves no code and starts no cooldown. False then.
    """
    code = f"{secrets.randbelow(1_000_000):06d}"
    _save(user, purpose, code)
    minutes = current_app.config["EMAIL_CODE_TTL_MINUTES"]
    body, html_paragraphs = _bodies(purpose, user.display_name, code, minutes)
    if send_email(user.email, _SUBJECTS[purpose], body, html_paragraphs):
        return True
    discard(user, purpose)
    db.session.commit()
    return False


def _save(user: User, purpose: str, code: str) -> None:
    now = utcnow()
    expires_at = now + timedelta(minutes=current_app.config["EMAIL_CODE_TTL_MINUTES"])
    code_hash = _hash(purpose, user.id, code)

    def write(row: EmailCode | None) -> None:
        if row is None:
            row = EmailCode(user_id=user.id, purpose=purpose)
            db.session.add(row)
        row.code_hash, row.attempts, row.created_at, row.expires_at = code_hash, 0, now, expires_at
        db.session.commit()

    try:
        write(_find(user, purpose))
    except IntegrityError:
        # Another request added the row a moment ago: this code replaces that one.
        db.session.rollback()
        write(_find(user, purpose))


def check(user: User | None, purpose: str, value) -> bool:
    """
    Whether value is the user's live code for the purpose. Spaces are ignored; anything but 6 digits is wrong without
    counting an attempt. A wrong guess counts one, committed at once even though the request then fails. The right
    code is deleted, and the caller commits that with the rest of what it does.
    """
    code = "".join(value.split()) if isinstance(value, str) else ""
    if user is None or len(code) != 6 or not (code.isascii() and code.isdigit()):
        return False
    row = _find(user, purpose)
    if row is None or as_utc(row.expires_at) <= utcnow() or row.attempts >= current_app.config["EMAIL_CODE_MAX_ATTEMPTS"]:
        return False
    if not hmac.compare_digest(row.code_hash, _hash(purpose, user.id, code)):
        # In SQL, so wrong guesses sent at the same moment all count.
        db.session.execute(update(EmailCode).where(EmailCode.id == row.id).values(attempts=EmailCode.attempts + 1))
        db.session.commit()
        return False
    db.session.delete(row)
    return True


def discard(user: User, purpose: str) -> None:
    """Deletes the user's code for the purpose, if any. The caller commits."""
    db.session.execute(delete(EmailCode).where(EmailCode.user_id == user.id, EmailCode.purpose == purpose))
