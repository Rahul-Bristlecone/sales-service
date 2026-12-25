"""common/mail.py: the memory, log and SMTP backends, with smtplib replaced so nothing leaves the machine."""

import logging
import smtplib
from pathlib import Path

import pytest
from flask import Flask

from sales_service.common import mail
from sales_service.common.mail import LOGO, check_mail_settings, outbox, send_email

SMTP_SETTINGS = {
    "MAIL_BACKEND": "smtp",
    "MAIL_SMTP_HOST": "smtp.example.test",
    "MAIL_SMTP_PORT": 587,
    "MAIL_SMTP_USERNAME": "mailer",
    "MAIL_SMTP_PASSWORD": "mail-secret",
    "MAIL_SMTP_SECURITY": "starttls",
    "MAIL_FROM": "GodaamPe <no-reply@godaampe.test>",
    "MAIL_TIMEOUT_SECONDS": 7.0,
}
BODY = "Hello Asha,\n\nYour Sales Hub verification code is 042137.\n\nGodaamPe\n"
HTML = ["Hello Asha,", "Your Sales Hub verification code is <strong>042137</strong>.", "GodaamPe"]


def _app(**settings) -> Flask:
    app = Flask(__name__)
    app.config.update(settings)
    return app


class FakeSMTP:
    """Stands in for smtplib.SMTP and SMTP_SSL, and records what was done with it."""

    instances = []
    fail_on = None

    def __init__(self, host, port, timeout=None, context=None):
        self.calls = [("connect", type(self).__name__, host, port, timeout, context is not None)]
        self.messages = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append(("quit",))

    def _maybe_fail(self, step):
        if FakeSMTP.fail_on == step:
            raise smtplib.SMTPAuthenticationError(535, b"Authentication failed") if step == "login" else smtplib.SMTPServerDisconnected(step)

    def starttls(self, context=None):
        self.calls.append(("starttls", context is not None))

    def login(self, username, password):
        self._maybe_fail("login")
        self.calls.append(("login", username, password))

    def send_message(self, message):
        self._maybe_fail("send")
        self.calls.append(("send",))
        self.messages.append(message)


class FakeSMTP_SSL(FakeSMTP):
    pass


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_on = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP_SSL)
    return FakeSMTP


def test_the_memory_backend_keeps_the_email_for_tests():
    app = _app(MAIL_BACKEND="memory")
    with app.app_context():
        assert send_email("asha@kirana.example", "Subject", BODY) is True
        assert send_email("asha@kirana.example", "Subject", BODY, tuple(HTML)) is True

    assert outbox(app) == [
        {"to": "asha@kirana.example", "subject": "Subject", "body": BODY, "html_paragraphs": None},
        {"to": "asha@kirana.example", "subject": "Subject", "body": BODY, "html_paragraphs": HTML},
    ]


def test_the_log_backend_writes_the_plain_text_email_to_the_log(caplog):
    app = _app(MAIL_BACKEND="log")
    with app.app_context(), caplog.at_level(logging.WARNING, logger="sales_service.common.mail"):
        assert send_email("asha@kirana.example", "Your Sales Hub verification code", BODY, HTML) is True

    assert caplog.records[-1].levelno == logging.WARNING
    assert caplog.records[-1].getMessage() == (
        "Email not sent: MAIL_SMTP_HOST is not set. To: asha@kirana.example\nSubject: Your Sales Hub verification code\n\n" + BODY
    )


def test_starttls_with_a_login(smtp):
    app = _app(**SMTP_SETTINGS)
    with app.app_context():
        assert send_email("asha@kirana.example", "Your Sales Hub verification code", BODY) is True

    [connection] = smtp.instances
    assert connection.calls == [
        ("connect", "FakeSMTP", "smtp.example.test", 587, 7.0, False),
        ("starttls", True),
        ("login", "mailer", "mail-secret"),
        ("send",),
        ("quit",),
    ]
    [message] = connection.messages
    assert (message["From"], message["To"], message["Subject"]) == (
        "GodaamPe <no-reply@godaampe.test>",
        "asha@kirana.example",
        "Your Sales Hub verification code",
    )
    assert message.get_content_type() == "text/plain"
    assert message.get_content_charset() == "utf-8"
    assert message.get_content() == BODY


def test_html_paragraphs_add_an_html_alternative_under_the_embedded_logo(smtp):
    app = _app(**SMTP_SETTINGS)
    with app.app_context():
        assert send_email("asha@kirana.example", "Your Sales Hub verification code", BODY, HTML) is True

    [message] = smtp.instances[0].messages
    assert message.get_content_type() == "multipart/alternative"
    plain, related = message.get_payload()
    assert (plain.get_content_type(), plain.get_content()) == ("text/plain", BODY)
    assert related.get_content_type() == "multipart/related"
    page, logo = related.get_payload()
    assert (page.get_content_type(), page.get_content_charset()) == ("text/html", "utf-8")
    document = page.get_content()
    assert "<title>Your Sales Hub verification code</title>" in document
    assert (
        '<p style="margin:0 0 16px 0;">Hello Asha,</p>\n'
        '<p style="margin:0 0 16px 0;">Your Sales Hub verification code is <strong>042137</strong>.</p>\n'
        '<p style="margin:0 0 16px 0;">GodaamPe</p>'
    ) in document
    # The picture the page shows is the logo carried in the email itself, not one fetched from the web.
    assert (logo.get_content_type(), logo.get_content_disposition()) == ("image/png", "inline")
    assert logo["Content-ID"].startswith("<") and logo["Content-ID"].endswith("@godaampe.test>")
    assert f'<img src="cid:{logo["Content-ID"][1:-1]}" width="180" height="60" alt="GodaamPe"' in document
    assert logo.get_content() == LOGO == Path(mail.__file__).with_name("godaampe-logo.png").read_bytes()
    assert LOGO.startswith(b"\x89PNG\r\n\x1a\n")


def test_the_html_escapes_the_subject_in_its_title(smtp):
    app = _app(**SMTP_SETTINGS)
    with app.app_context():
        send_email("asha@kirana.example", "Codes & <things>", BODY, HTML)

    page = smtp.instances[0].messages[0].get_payload()[1].get_payload()[0]
    assert "<title>Codes &amp; &lt;things&gt;</title>" in page.get_content()


def test_implicit_tls_uses_smtp_ssl(smtp):
    app = _app(**{**SMTP_SETTINGS, "MAIL_SMTP_SECURITY": "ssl", "MAIL_SMTP_PORT": 465})
    with app.app_context():
        assert send_email("asha@kirana.example", "S", BODY) is True

    [connection] = smtp.instances
    # SMTP_SSL with a certificate-checking context, and no STARTTLS on top.
    assert connection.calls[0] == ("connect", "FakeSMTP_SSL", "smtp.example.test", 465, 7.0, True)
    assert [call[0] for call in connection.calls] == ["connect", "login", "send", "quit"]


def test_no_security_and_no_login(smtp):
    app = _app(**{**SMTP_SETTINGS, "MAIL_SMTP_SECURITY": "none", "MAIL_SMTP_USERNAME": None, "MAIL_SMTP_PASSWORD": None})
    with app.app_context():
        assert send_email("asha@kirana.example", "S", BODY) is True

    [connection] = smtp.instances
    assert [call[0] for call in connection.calls] == ["connect", "send", "quit"]


@pytest.mark.parametrize("step", ["login", "send"])
def test_an_smtp_failure_is_logged_without_the_body(smtp, caplog, step):
    smtp.fail_on = step
    app = _app(**SMTP_SETTINGS)
    with app.app_context(), caplog.at_level(logging.ERROR, logger="sales_service.common.mail"):
        assert send_email("asha@kirana.example", "S", BODY) is False

    assert "asha@kirana.example" in caplog.text and "smtp.example.test" in caplog.text
    assert "042137" not in caplog.text


def test_an_unreachable_smtp_server_is_a_failed_send(monkeypatch):
    def refuse(*args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(smtplib, "SMTP", refuse)
    app = _app(**SMTP_SETTINGS)
    with app.app_context():
        assert send_email("asha@kirana.example", "S", BODY) is False


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"MAIL_BACKEND": "carrier-pigeon"}, "MAIL_BACKEND must be one of smtp, log, memory"),
        ({"MAIL_BACKEND": "smtp", "MAIL_SMTP_HOST": None}, "MAIL_SMTP_HOST is not set"),
        ({"MAIL_BACKEND": "smtp", "MAIL_SMTP_HOST": "smtp.test", "MAIL_SMTP_SECURITY": "tls"}, "MAIL_SMTP_SECURITY must be one of"),
    ],
)
def test_bad_mail_settings_stop_the_service_starting(settings, message):
    with pytest.raises(RuntimeError, match=message):
        check_mail_settings(settings)


@pytest.mark.parametrize(
    "settings",
    [
        {"MAIL_BACKEND": "log"},
        {"MAIL_BACKEND": "memory"},
        {"MAIL_BACKEND": "smtp", "MAIL_SMTP_HOST": "smtp.test", "MAIL_SMTP_SECURITY": "ssl"},
    ],
)
def test_good_mail_settings(settings):
    check_mail_settings(settings)
