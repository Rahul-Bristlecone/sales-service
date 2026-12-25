"""Same rules as the app's ValidationPatterns and RegisterViewModel, enforced again here."""

import base64
import binascii
import re

from sales_service.common.errors import ApiError
from sales_service.common.requests import text_field

GST_NUMBER = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PHONE = re.compile(r"^\+?[0-9][0-9 \-]{8,15}$")
POSTAL_CODE = re.compile(r"^[A-Za-z0-9 \-]{3,10}$")
PASSWORD = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{8,}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

PASSWORD_MESSAGE = "Password must be at least 8 characters and include upper-case, lower-case and a number."
GST_MESSAGE = "The GST number is not a valid GSTIN."

# A store's logo: the content type it is sent with, and how such a file starts.
LOGO_SIGNATURES = {
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
}
LOGO_NOT_AN_IMAGE = "The logo must be a PNG or JPEG image."
LOGO_NOT_BASE64 = "The logo isn't valid base64."
LOGO_EMPTY = "The logo is empty."

# The privacy policy version the person accepted in the app before registering (DESIGN.md 3.7), as stored.
PRIVACY_POLICY_VERSION_MAX_LENGTH = 32
PRIVACY_POLICY_NOT_ACCEPTED = "Accept the privacy policy to register."
MARKETING_OPT_IN_NOT_A_BOOLEAN = "marketingOptIn must be true or false."

# Set when registering and never changed afterwards (DESIGN.md 3.7).
BUSINESS_NAME_LOCKED = "The business name can't be changed after registering."

# (JSON field, model attribute, label, max length)
BUSINESS_NAME_FIELD = ("businessName", "business_name", "Business name", 120)
STORE_PROFILE_FIELDS = (
    BUSINESS_NAME_FIELD,
    ("contactPerson", "contact_person", "Contact person", 120),
    ("phone", "phone", "Phone number", 20),
    ("address", "address", "Address", 500),
    ("city", "city", "City", 100),
    ("state", "state", "State", 100),
    ("country", "country", "Country", 100),
    ("postalCode", "postal_code", "Postal code", 10),
    ("gstNumber", "gst_number", "GST number", 15),
)


def read_text_fields(body: dict, fields, title: str, optional: tuple = ()) -> dict:
    """Trimmed text fields as model attributes. Every field is required unless its JSON name is in optional."""
    values = {}
    for field, attribute, label, max_length in fields:
        value = text_field(body, field)
        if not value and field not in optional:
            raise ApiError(400, title, f"{label} is required.")
        if len(value) > max_length:
            raise ApiError(400, title, f"{label} must be {max_length} characters or fewer.")
        values[attribute] = value
    return values


def read_store_profile(body: dict, title: str, *, with_business_name: bool = True) -> dict:
    """
    The store's details as registration and the Store page send them, validated, as model attributes. The GSTIN is
    optional (a store below the GST threshold has none): blank is stored as None, and anything else must be a GSTIN.
    Only registration sets the business name; the Store page reads the others (with_business_name=False).
    """
    fields = STORE_PROFILE_FIELDS if with_business_name else tuple(f for f in STORE_PROFILE_FIELDS if f != BUSINESS_NAME_FIELD)
    values = read_text_fields(body, fields, title, optional=("gstNumber",))
    values["gst_number"] = check_gst_number(values["gst_number"], title) if values["gst_number"] else None
    check_phone(values["phone"], title)
    if not POSTAL_CODE.match(values["postal_code"]):
        raise ApiError(400, title, "Enter a valid postal code.")
    return values


def check_business_name_kept(body: dict, current: str, title: str) -> None:
    """
    A business name sent with a later update must be the registered one: left out, null or blank keeps it, the same
    name (trimmed) is accepted, and any other is a 400.
    """
    name = text_field(body, "businessName")
    if name and name != current:
        raise ApiError(400, title, BUSINESS_NAME_LOCKED)


def read_privacy_consent(body: dict, title: str) -> tuple[str, bool]:
    """
    The privacy policy version accepted (trimmed; required, at most 32 characters) and whether the person agreed to
    promotional offers (optional: false when the key is missing; null or anything but true or false is refused, as in
    retailer-service and supplier-service), or a 400. Registration sends them once the policy is accepted in the app.
    """
    version = text_field(body, "privacyPolicyVersion")
    if not version or len(version) > PRIVACY_POLICY_VERSION_MAX_LENGTH:
        raise ApiError(400, title, PRIVACY_POLICY_NOT_ACCEPTED)
    opt_in = body.get("marketingOptIn", False)
    if not isinstance(opt_in, bool):
        raise ApiError(400, title, MARKETING_OPT_IN_NOT_A_BOOLEAN)
    return version, opt_in


def check_gst_number(value: str, title: str) -> str:
    """The GSTIN upper-cased, or a 400."""
    value = value.upper()
    if not GST_NUMBER.match(value):
        raise ApiError(400, title, GST_MESSAGE)
    return value


def check_phone(phone: str, title: str) -> None:
    if not PHONE.match(phone):
        raise ApiError(400, title, "Enter a valid phone number.")


def check_email(email: str, title: str) -> None:
    if not email:
        raise ApiError(400, title, "Email is required.")
    if len(email) > 254 or not EMAIL.match(email):
        raise ApiError(400, title, "Enter a valid email address.")


def check_password(password, title: str) -> None:
    if not isinstance(password, str) or not PASSWORD.match(password):
        raise ApiError(400, title, PASSWORD_MESSAGE)


def read_logo(body: dict, title: str, max_bytes: int) -> tuple[bytes, str] | tuple[None, None]:
    """
    The optional { contentType, data } logo as (bytes, content type); (None, None) when absent or null. The bytes
    must start the way the content type says: a renamed file is refused like any other non-image.
    """
    logo = body.get("logo")
    if logo is None:
        return None, None
    content_type = logo.get("contentType") if isinstance(logo, dict) else None
    if content_type not in LOGO_SIGNATURES:
        raise ApiError(400, title, LOGO_NOT_AN_IMAGE)
    data = logo.get("data")
    if not isinstance(data, str):
        raise ApiError(400, title, LOGO_NOT_BASE64)
    # Refuse an oversized upload before decoding it: base64 is 4 characters for every 3 bytes.
    if len(data) > (max_bytes + 2) // 3 * 4:
        raise ApiError(400, title, logo_too_large(max_bytes))
    try:
        image = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, title, LOGO_NOT_BASE64)
    if not image:
        raise ApiError(400, title, LOGO_EMPTY)
    if len(image) > max_bytes:
        raise ApiError(400, title, logo_too_large(max_bytes))
    if not image.startswith(LOGO_SIGNATURES[content_type]):
        raise ApiError(400, title, LOGO_NOT_AN_IMAGE)
    return image, content_type


def logo_too_large(max_bytes: int) -> str:
    return f"The logo must be {max_bytes // 1024} KB or smaller."
