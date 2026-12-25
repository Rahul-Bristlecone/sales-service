"""
The one call this service makes to retailer-service: checking a Retailer Portal email and password when the owner
links the store (DESIGN.md 3.8). It signs in, reads the retailer's id, code and business name, and signs straight
out again, so no Retailer Portal session is left open. The password is never stored. retailer-service refuses to sign
in an account that hasn't verified its email yet (403 with code email_not_verified): that is EmailNotVerified, not
WrongCredentials, so the owner is told what to do.

Standard library only (urllib). Tests replace verify_account, or point it at a fake retailer-service.
"""

import http.client
import json
import logging
import urllib.error
import urllib.request
from typing import NamedTuple

log = logging.getLogger(__name__)


class RetailerAccount(NamedTuple):
    retailer_id: int
    retailer_code: str
    business_name: str


class WrongCredentials(Exception):
    """retailer-service didn't accept the email and password."""


class EmailNotVerified(Exception):
    """The email and password are right, but the Retailer Portal account hasn't verified its email address yet."""


# What retailer-service's sign-in answers (403, as the problem's code) for an account that hasn't verified its email.
EMAIL_NOT_VERIFIED_CODE = "email_not_verified"


class RetailerServiceUnavailable(Exception):
    """retailer-service couldn't be reached, failed, or answered with something unexpected."""


def verify_account(base_url: str, email: str, password: str, timeout: float = 10) -> RetailerAccount:
    base = base_url.rstrip("/") + "/"
    status, body = _post_json(base + "api/auth/login", {"email": email, "password": password}, timeout)
    if status == 403 and isinstance(body, dict) and body.get("code") == EMAIL_NOT_VERIFIED_CODE:
        raise EmailNotVerified()
    if status in (400, 401, 403):
        raise WrongCredentials()
    if status != 200 or not isinstance(body, dict):
        raise RetailerServiceUnavailable(f"Sign-in returned HTTP {status}")

    try:
        retailer = body["retailer"]
        account = RetailerAccount(
            retailer_id=int(retailer["id"]),
            retailer_code=str(retailer["retailerCode"]),
            business_name=str(retailer["businessName"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RetailerServiceUnavailable("Sign-in response had no retailer") from error

    refresh_token = body.get("refreshToken")
    if isinstance(refresh_token, str) and refresh_token:
        _sign_out(base, refresh_token, timeout)
    return account


def _sign_out(base: str, refresh_token: str, timeout: float) -> None:
    # The account is already checked; a failed sign-out only leaves a session that expires on its own.
    try:
        status, _ = _post_json(base + "api/auth/logout", {"refreshToken": refresh_token}, timeout)
        if status >= 400:
            log.warning("retailer-service sign-out returned HTTP %s", status)
    except RetailerServiceUnavailable:
        log.warning("retailer-service sign-out failed", exc_info=True)


def _post_json(url: str, payload: dict, timeout: float) -> tuple[int, object]:
    """(status, parsed JSON body or None). Raises RetailerServiceUnavailable when there is no HTTP answer."""
    try:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, _read_json(response.read())
    except urllib.error.HTTPError as error:
        # An answer all the same: its body says why (a problem's code).
        with error:
            return error.code, _read_error_body(error)
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as error:
        # URLError: refused, DNS; OSError: timeouts and resets; ValueError: a malformed URL; HTTPException: an answer
        # that isn't HTTP (a bad status line) or one cut off before its body ended.
        raise RetailerServiceUnavailable(str(error)) from error


def _read_error_body(error: urllib.error.HTTPError):
    """The error answer's JSON, or None when there is none or it can't be read: the status still decides."""
    try:
        return _read_json(error.read())
    except (OSError, http.client.HTTPException):
        return None


def _read_json(raw: bytes):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None
