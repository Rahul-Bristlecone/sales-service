import pytest

from sales_service.auth.roles import Role, parse_role
from sales_service.auth.validation import (
    GST_NUMBER,
    PASSWORD,
    PHONE,
    check_gst_number,
    check_password,
    read_privacy_consent,
    read_store_profile,
)
from sales_service.common.errors import ApiError

PROFILE = {
    "businessName": "Sharma Kirana Store",
    "contactPerson": "Asha Sharma",
    "phone": "+91 98765 43210",
    "address": "12 MG Road",
    "city": "Pune",
    "state": "Maharashtra",
    "country": "India",
    "postalCode": "411001",
    "gstNumber": "27abcde1234f1z5",
}


@pytest.mark.parametrize(
    ("password", "valid"),
    [("Secret123", True), ("Demo@123", True), ("secret123", False), ("SECRET123", False), ("Secretabc", False), ("Sec123", False)],
)
def test_password_rule(password, valid):
    assert bool(PASSWORD.match(password)) is valid


@pytest.mark.parametrize(
    ("phone", "valid"),
    [("+91 98765 43210", True), ("020-2445-1188", True), ("9876543210", True), ("12345", False), ("+91 (98765)", False)],
)
def test_phone_rule(phone, valid):
    assert bool(PHONE.match(phone)) is valid


@pytest.mark.parametrize(
    ("gstin", "valid"), [("27ABCDE1234F1Z5", True), ("27AAKFS1234L1Z9", True), ("27ABCDE1234F1Z", False), ("27ABCDE1234F0Z5", False)]
)
def test_gstin_rule(gstin, valid):
    assert bool(GST_NUMBER.match(gstin)) is valid


def test_gst_numbers_are_upper_cased():
    assert check_gst_number("27abcde1234f1z5", "t") == "27ABCDE1234F1Z5"


def test_store_profile_is_read_and_normalised():
    values = read_store_profile(PROFILE, "t")

    assert values["gst_number"] == "27ABCDE1234F1Z5"
    assert values["business_name"] == "Sharma Kirana Store"


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("city", " ", "City is required."),
        ("postalCode", "4!", "Enter a valid postal code."),
        ("phone", "12", "Enter a valid phone number."),
        ("gstNumber", "NOTAGSTIN", "The GST number is not a valid GSTIN."),
        ("businessName", "x" * 121, "Business name must be 120 characters or fewer."),
    ],
)
def test_store_profile_errors(field, value, detail):
    with pytest.raises(ApiError) as error:
        read_store_profile({**PROFILE, field: value}, "t")

    assert (error.value.status, error.value.detail) == (400, detail)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_the_store_gstin_is_optional_and_blank_is_none(value):
    assert read_store_profile({**PROFILE, "gstNumber": value}, "t")["gst_number"] is None
    assert read_store_profile({k: v for k, v in PROFILE.items() if k != "gstNumber"}, "t")["gst_number"] is None


def test_check_password_refuses_non_strings():
    with pytest.raises(ApiError):
        check_password(12345678, "t")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"privacyPolicyVersion": "2026-11-23"}, ("2026-11-23", False)),
        ({"privacyPolicyVersion": " 2026-11-23 ", "marketingOptIn": True}, ("2026-11-23", True)),
        ({"privacyPolicyVersion": "2026-11-23", "marketingOptIn": False}, ("2026-11-23", False)),
        ({"privacyPolicyVersion": "x" * 32}, ("x" * 32, False)),
    ],
)
def test_privacy_consent_is_read(body, expected):
    assert read_privacy_consent(body, "t") == expected


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({}, "Accept the privacy policy to register."),
        ({"privacyPolicyVersion": None}, "Accept the privacy policy to register."),
        ({"privacyPolicyVersion": " "}, "Accept the privacy policy to register."),
        ({"privacyPolicyVersion": 20261123}, "Accept the privacy policy to register."),
        ({"privacyPolicyVersion": "x" * 33}, "Accept the privacy policy to register."),
        ({"privacyPolicyVersion": "2026-11-23", "marketingOptIn": None}, "marketingOptIn must be true or false."),
        ({"privacyPolicyVersion": "2026-11-23", "marketingOptIn": "true"}, "marketingOptIn must be true or false."),
        ({"privacyPolicyVersion": "2026-11-23", "marketingOptIn": 1}, "marketingOptIn must be true or false."),
        ({"privacyPolicyVersion": "2026-11-23", "marketingOptIn": 0}, "marketingOptIn must be true or false."),
    ],
)
def test_privacy_consent_errors(body, detail):
    with pytest.raises(ApiError) as error:
        read_privacy_consent(body, "t")

    assert (error.value.status, error.value.title, error.value.detail) == (400, "t", detail)


@pytest.mark.parametrize(
    ("value", "allowed", "expected"),
    [("cashier", Role.ALL, "Cashier"), (" MANAGER ", Role.ALL, "Manager"), ("Owner", Role.STAFF, None), ("Boss", Role.ALL, None), (None, Role.ALL, None)],
)
def test_parse_role(value, allowed, expected):
    assert parse_role(value, allowed) == expected
