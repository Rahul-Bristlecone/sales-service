import os
from datetime import timedelta


class Config:
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # Schema that holds the supplier service's tables, read when importing invoices accepted in the Retailer Portal.
    SUPPLIER_SCHEMA = os.environ.get("SUPPLIER_SCHEMA") or "supplier"

    # retailer-service's base URL, for linking a store to its Retailer Portal account (POST <url>api/auth/login).
    # Unset, linking returns 503.
    RETAILER_SERVICE_URL = os.environ.get("RETAILER_SERVICE_URL") or None
    RETAILER_SERVICE_TIMEOUT_SECONDS = 10

    # The largest store logo registration accepts. The app checks the same limit (BusinessLogo.MaxBytes).
    LOGO_MAX_BYTES = 512 * 1024

    # Verification and password reset emails (DESIGN.md 3.7). Without MAIL_SMTP_HOST they are written to the log
    # instead, code included, so local development needs no mail server. MAIL_BACKEND may force "smtp" or "log";
    # tests use "memory" (common/mail.py).
    MAIL_SMTP_HOST = os.environ.get("MAIL_SMTP_HOST") or None
    MAIL_SMTP_PORT = int(os.environ.get("MAIL_SMTP_PORT") or "587")
    MAIL_SMTP_USERNAME = os.environ.get("MAIL_SMTP_USERNAME") or None
    MAIL_SMTP_PASSWORD = os.environ.get("MAIL_SMTP_PASSWORD") or None
    # starttls, ssl (implicit TLS, e.g. port 465) or none.
    MAIL_SMTP_SECURITY = (os.environ.get("MAIL_SMTP_SECURITY") or "starttls").strip().lower()
    MAIL_FROM = os.environ.get("MAIL_FROM") or "GodaamPe <no-reply@localhost>"
    MAIL_TIMEOUT_SECONDS = float(os.environ.get("MAIL_TIMEOUT_SECONDS") or "10")
    MAIL_BACKEND = (os.environ.get("MAIL_BACKEND") or ("smtp" if MAIL_SMTP_HOST else "log")).strip().lower()

    # The 6-digit codes emailed to verify a registration or reset a password (auth/email_codes.py).
    EMAIL_CODE_TTL_MINUTES = int(os.environ.get("EMAIL_CODE_TTL_MINUTES") or "15")
    EMAIL_CODE_RESEND_SECONDS = int(os.environ.get("EMAIL_CODE_RESEND_SECONDS") or "60")
    EMAIL_CODE_MAX_ATTEMPTS = int(os.environ.get("EMAIL_CODE_MAX_ATTEMPTS") or "5")

    # Wrong PINs in a row that lock a cashier's PIN until the owner sets a new one (DESIGN.md 3.9, auth/pins.py).
    PIN_MAX_ATTEMPTS = int(os.environ.get("PIN_MAX_ATTEMPTS") or "5")

    # Werkzeug hash method for new passwords. Tests use a cheap one; check_password_hash reads it from each hash.
    PASSWORD_HASH_METHOD = "scrypt"

    JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY")
    # One shift. There are no refresh tokens: staff sign in again when it runs out.
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=int(os.environ.get("JWT_EXPIRES_HOURS") or "12"))
    JWT_TOKEN_LOCATION = ["headers"]
    # Audience and issuer stop a Retailer or Supplier portal token from being accepted here, even if a key leaks.
    JWT_ENCODE_AUDIENCE = JWT_DECODE_AUDIENCE = "sales-hub"
    JWT_ENCODE_ISSUER = JWT_DECODE_ISSUER = "sales-service"
