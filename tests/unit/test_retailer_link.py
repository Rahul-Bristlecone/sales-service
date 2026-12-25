"""retailer_link.verify_account against a fake retailer-service on 127.0.0.1, so the real urllib code runs."""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sales_service.retailer_link import (
    EmailNotVerified,
    RetailerAccount,
    RetailerServiceUnavailable,
    WrongCredentials,
    verify_account,
)

LOGIN_RESPONSE = {
    "token": "access",
    "expiresAtUtc": "2026-11-11T18:00:00Z",
    "refreshToken": "refresh-123",
    "refreshExpiresAtUtc": "2026-12-11T10:00:00Z",
    "retailer": {"id": "42", "retailerCode": "RTL-000042", "businessName": "Sharma Kirana Store", "email": "asha@kirana.example"},
}


class FakeRetailerService:
    """Answers POST api/auth/login and api/auth/logout, and records what it was sent."""

    def __init__(self, login_status=200, login_body=LOGIN_RESPONSE, logout_status=204):
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                fake.requests.append((self.path, self.headers.get("Content-Type"), json.loads(self.rfile.read(length) or b"null")))
                if self.path.endswith("/api/auth/login"):
                    status, body = login_status, login_body
                elif self.path.endswith("/api/auth/logout"):
                    status, body = logout_status, None
                else:
                    status, body = 404, {"detail": "Not Found"}
                payload = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def test_signs_in_reads_the_retailer_and_signs_out_again():
    with FakeRetailerService() as fake:
        account = verify_account(fake.url, "asha@kirana.example", "Secret123", timeout=5)

    assert account == RetailerAccount(42, "RTL-000042", "Sharma Kirana Store")
    assert fake.requests == [
        ("/api/auth/login", "application/json", {"email": "asha@kirana.example", "password": "Secret123"}),
        ("/api/auth/logout", "application/json", {"refreshToken": "refresh-123"}),
    ]


def test_a_base_url_without_a_trailing_slash_works():
    with FakeRetailerService() as fake:
        assert verify_account(fake.url.rstrip("/"), "a@b.example", "x", timeout=5).retailer_id == 42


def test_a_base_url_with_a_path_keeps_it():
    with FakeRetailerService() as fake:
        verify_account(fake.url + "retailer/", "a@b.example", "x", timeout=5)

    assert [path for path, _, _ in fake.requests] == ["/retailer/api/auth/login", "/retailer/api/auth/logout"]


@pytest.mark.parametrize("status", [400, 401, 403])
def test_refused_sign_in_is_wrong_credentials(status):
    with FakeRetailerService(login_status=status, login_body={"detail": "Invalid email or password."}) as fake:
        with pytest.raises(WrongCredentials):
            verify_account(fake.url, "asha@kirana.example", "wrong", timeout=5)

    # Nothing to sign out of.
    assert [path for path, _, _ in fake.requests] == ["/api/auth/login"]


# What retailer-service answers the right password of an account that hasn't verified its email.
NOT_VERIFIED = {
    "type": "about:blank",
    "title": "Sign-in failed",
    "status": 403,
    "detail": "Verify your email address to finish registering. We've sent a code to asha@kirana.example.",
    "code": "email_not_verified",
}


def test_an_account_that_hasnt_verified_its_email_is_told_apart():
    with FakeRetailerService(login_status=403, login_body=NOT_VERIFIED) as fake:
        with pytest.raises(EmailNotVerified):
            verify_account(fake.url, "asha@kirana.example", "Secret123", timeout=5)

    assert [path for path, _, _ in fake.requests] == ["/api/auth/login"]


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (403, {**NOT_VERIFIED, "code": "something_else"}),
        (403, {"detail": "This account has been deactivated."}),
        (403, b"Forbidden"),
        (403, None),
        # Only a 403 means "not verified".
        (401, NOT_VERIFIED),
        (400, NOT_VERIFIED),
    ],
)
def test_other_refusals_stay_wrong_credentials(status, body):
    with FakeRetailerService(login_status=status, login_body=body) as fake:
        with pytest.raises(WrongCredentials):
            verify_account(fake.url, "asha@kirana.example", "Secret123", timeout=5)


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, {"detail": "Something went wrong"}),
        (404, {"detail": "Not Found"}),
        (200, b"<html>not json</html>"),
        (200, {"token": "x"}),  # no retailer
        (200, {"retailer": {"id": "not-a-number", "retailerCode": "R", "businessName": "B"}}),
    ],
)
def test_failures_and_odd_answers_are_unavailable(status, body):
    with FakeRetailerService(login_status=status, login_body=body) as fake:
        with pytest.raises(RetailerServiceUnavailable):
            verify_account(fake.url, "asha@kirana.example", "Secret123", timeout=5)


def test_a_failed_sign_out_still_links():
    with FakeRetailerService(logout_status=500) as fake:
        assert verify_account(fake.url, "asha@kirana.example", "Secret123", timeout=5).retailer_code == "RTL-000042"


def test_no_service_listening_is_unavailable():
    # A port that was free a moment ago: nothing answers there.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    with pytest.raises(RetailerServiceUnavailable):
        verify_account(f"http://127.0.0.1:{port}/", "asha@kirana.example", "Secret123", timeout=2)


def test_a_malformed_url_is_unavailable():
    with pytest.raises(RetailerServiceUnavailable):
        verify_account("not a url", "asha@kirana.example", "Secret123", timeout=2)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(b"SSH-2.0-OpenSSH_9.6\r\n", id="not HTTP"),
        pytest.param(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{\"retailer\":", id="cut off"),
    ],
)
def test_an_answer_that_isnt_http_or_is_cut_off_is_unavailable(answer):
    """http.client raises its own exceptions for these (BadStatusLine, IncompleteRead), which aren't OSErrors: they
    must still be "can't be reached" (502), not a 500."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        def answer_once():
            connection, _ = listener.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(answer)

        thread = threading.Thread(target=answer_once, daemon=True)
        thread.start()
        with pytest.raises(RetailerServiceUnavailable):
            verify_account(f"http://127.0.0.1:{port}/", "asha@kirana.example", "Secret123", timeout=5)
        thread.join(timeout=5)
