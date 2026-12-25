import importlib
from datetime import timedelta

import pytest

from sales_service import create_app
from sales_service.config import Config

SETTINGS = {
    # Never connected to: nothing in these tests reaches the database.
    "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg2://nobody@127.0.0.1:1/unused",
    "JWT_SECRET_KEY": "unit-test-secret-key-that-is-long-enough-for-hs256",
    # Fixed here, so a SUPPLIER_SCHEMA in the environment can't change the outcome.
    "SUPPLIER_SCHEMA": "supplier",
}


@pytest.mark.parametrize("missing", ["SQLALCHEMY_DATABASE_URI", "JWT_SECRET_KEY"])
def test_refuses_to_start_without_required_settings(missing):
    with pytest.raises(RuntimeError, match=f"^{missing} is not set"):
        create_app({**SETTINGS, missing: ""})


def test_health_needs_no_database_or_token():
    response = create_app(SETTINGS).test_client().get("/health")

    assert (response.status_code, response.json) == (200, {"status": "ok"})


def test_supplier_tables_follow_a_renamed_supplier_schema():
    app = create_app({**SETTINGS, "SUPPLIER_SCHEMA": "supplier_v2"})

    options = app.config["SQLALCHEMY_ENGINE_OPTIONS"]
    assert options["execution_options"] == {"schema_translate_map": {"supplier": "supplier_v2"}}
    assert options["pool_pre_ping"] is True


def test_the_default_supplier_schema_needs_no_translation():
    app = create_app({**SETTINGS, "SUPPLIER_SCHEMA": "supplier_v2"})
    default = create_app(SETTINGS)

    assert "execution_options" not in default.config["SQLALCHEMY_ENGINE_OPTIONS"]
    # The renamed app copied the shared defaults rather than changing them.
    assert "execution_options" not in Config.SQLALCHEMY_ENGINE_OPTIONS
    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"] is not Config.SQLALCHEMY_ENGINE_OPTIONS


def test_sqlite_keeps_the_sales_tables_in_the_main_database(tmp_path):
    app = create_app({**SETTINGS, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'sales-dev.db'}"})

    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"]["execution_options"] == {"schema_translate_map": {"sales": None}}


def test_sqlite_settings_can_override_the_schema_map():
    app = create_app(
        {
            **SETTINGS,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SQLALCHEMY_ENGINE_OPTIONS": {"execution_options": {"schema_translate_map": {"sales": "sales"}}},
        }
    )

    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"]["execution_options"] == {"schema_translate_map": {"sales": "sales"}}


def test_sqlite_attaches_the_supplier_and_retailer_tables_beside_the_database(tmp_path):
    from sqlalchemy import text

    from sales_service.extensions.database import db

    app = create_app({**SETTINGS, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'sales-dev.db'}"})
    with app.app_context():
        with db.engine.connect() as conn:
            databases = {row[1]: row[2] for row in conn.execute(text("PRAGMA database_list"))}
        db.engine.dispose()

    assert databases["supplier"].endswith("sales-dev.supplier.db")
    assert databases["retailer"].endswith("sales-dev.retailer.db")


def test_tokens_are_bound_to_this_service():
    config = create_app(SETTINGS).config

    assert (config["JWT_ENCODE_AUDIENCE"], config["JWT_DECODE_AUDIENCE"]) == ("sales-hub", "sales-hub")
    assert (config["JWT_ENCODE_ISSUER"], config["JWT_DECODE_ISSUER"]) == ("sales-service", "sales-service")
    assert config["JWT_TOKEN_LOCATION"] == ["headers"]


@pytest.mark.parametrize(("setting", "hours"), [(None, 12), ("", 12), ("8", 8)])
def test_tokens_last_a_shift_unless_configured(monkeypatch, setting, hours):
    from sales_service import config

    if setting is None:
        monkeypatch.delenv("JWT_EXPIRES_HOURS", raising=False)
    else:
        monkeypatch.setenv("JWT_EXPIRES_HOURS", setting)
    try:
        assert importlib.reload(config).Config.JWT_ACCESS_TOKEN_EXPIRES == timedelta(hours=hours)
    finally:
        monkeypatch.undo()
        importlib.reload(config)


@pytest.mark.parametrize(
    ("name", "type_", "compared"),
    [
        ("sales", "schema", True),
        # The supplier service migrates its own tables.
        ("supplier", "schema", False),
        ("retailer", "schema", False),
        ("public", "schema", False),
        ("carts", "table", True),
    ],
)
def test_migrations_compare_only_the_sales_schema(name, type_, compared):
    # What migrations/env.py hands Alembic.
    include_name = create_app(SETTINGS).extensions["migrate"].configure_args["include_name"]

    assert include_name(name, type_, {}) is compared


def test_alembic_keeps_its_version_table_in_the_sales_schema():
    assert create_app(SETTINGS).extensions["migrate"].configure_args["version_table_schema"] == "sales"


def test_the_cli_has_the_demo_commands():
    commands = create_app(SETTINGS).cli.list_commands(None)

    assert {"init-dev-db", "seed-demo"} <= set(commands)


@pytest.mark.parametrize(
    ("environment", "backend"),
    [
        ({}, "log"),
        ({"MAIL_SMTP_HOST": "smtp.example.test"}, "smtp"),
        ({"MAIL_SMTP_HOST": "smtp.example.test", "MAIL_BACKEND": "log"}, "log"),
        ({"MAIL_BACKEND": " SMTP ", "MAIL_SMTP_HOST": "smtp.example.test"}, "smtp"),
    ],
)
def test_emails_go_to_smtp_only_when_a_host_is_set(monkeypatch, environment, backend):
    from sales_service import config

    for name in ("MAIL_SMTP_HOST", "MAIL_BACKEND"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    try:
        assert importlib.reload(config).Config.MAIL_BACKEND == backend
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_the_mail_and_code_defaults(monkeypatch):
    from sales_service import config

    for name in (
        "MAIL_SMTP_PORT", "MAIL_SMTP_SECURITY", "MAIL_FROM", "MAIL_TIMEOUT_SECONDS",
        "EMAIL_CODE_TTL_MINUTES", "EMAIL_CODE_RESEND_SECONDS", "EMAIL_CODE_MAX_ATTEMPTS",
    ):
        monkeypatch.delenv(name, raising=False)
    try:
        defaults = importlib.reload(config).Config
        assert (defaults.MAIL_SMTP_PORT, defaults.MAIL_SMTP_SECURITY, defaults.MAIL_FROM, defaults.MAIL_TIMEOUT_SECONDS) == (
            587, "starttls", "GodaamPe <no-reply@localhost>", 10.0
        )
        assert (defaults.EMAIL_CODE_TTL_MINUTES, defaults.EMAIL_CODE_RESEND_SECONDS, defaults.EMAIL_CODE_MAX_ATTEMPTS) == (15, 60, 5)
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_refuses_to_start_with_smtp_and_no_host():
    with pytest.raises(RuntimeError, match="MAIL_SMTP_HOST is not set"):
        create_app({**SETTINGS, "MAIL_BACKEND": "smtp", "MAIL_SMTP_HOST": None})
