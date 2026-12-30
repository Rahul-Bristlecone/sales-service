"""
The Alembic migration creates exactly what the models describe. On SQLite, a database attached as "sales" stands in
for the schema; the PostgreSQL run (TEST_DATABASE_URL) migrates for every test anyway.
"""

import pathlib

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import downgrade, upgrade
from sqlalchemy import event, inspect, text
from sqlalchemy.pool import StaticPool

from sales_service import create_app
from sales_service.extensions.database import db
from tests.conftest import APP_CONFIG, TEST_DATABASE_URL

MIGRATIONS = str(pathlib.Path(__file__).resolve().parent.parent / "migrations")

pytestmark = [
    pytest.mark.skipif(bool(TEST_DATABASE_URL), reason="the PostgreSQL run migrates for every test"),
    # SQLite can't reflect expression indexes; test_the_expression_indexes_exist checks them instead.
    pytest.mark.filterwarnings("ignore:Skipped unsupported reflection of expression-based index"),
    pytest.mark.filterwarnings("ignore:autogenerate skipping metadata-specified expression-based index"),
]


@pytest.fixture
def migrated_app(empty_app):
    upgrade(directory=MIGRATIONS)
    return empty_app


@pytest.fixture
def empty_app():
    app = create_app(
        {
            **APP_CONFIG,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SQLALCHEMY_ENGINE_OPTIONS": {
                "poolclass": StaticPool,
                "connect_args": {"check_same_thread": False},
                # Keep the sales schema: here it is an attached database.
                "execution_options": {"schema_translate_map": {"sales": "sales"}},
            },
        }
    )
    with app.app_context():
        event.listen(db.engine, "connect", lambda connection, _: connection.execute("ATTACH DATABASE ':memory:' AS sales"))
        yield app
        db.engine.dispose()


def test_the_migration_matches_the_models(migrated_app):
    include_name = migrated_app.extensions["migrate"].configure_args["include_name"]
    with db.engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"include_schemas": True, "include_name": include_name, "compare_type": True}
        )
        differences = compare_metadata(context, db.metadata)

    # Alembic's own table is the only one the models don't describe. (SQLite can't reflect the two expression
    # indexes, so Alembic skips them here; the next test checks them.)
    assert [d for d in differences if not (d[0] == "remove_table" and d[1].name == "alembic_version")] == []


def test_the_expression_indexes_exist(migrated_app):
    with db.engine.connect() as connection:
        indexes = dict(connection.execute(text("SELECT name, sql FROM sales.sqlite_master WHERE type = 'index'")).all())

    assert "UNIQUE INDEX" in indexes["ux_users_email_lower"] and "lower(email)" in indexes["ux_users_email_lower"]
    assert "UNIQUE INDEX" in indexes["ux_products_store_sku_lower"] and "store_id, lower(sku)" in indexes["ux_products_store_sku_lower"]
    location = indexes["ux_stores_retailer_location"]
    assert "UNIQUE INDEX" in location and "retailer_id, coalesce(retailer_location_id, 0)" in location
    assert "WHERE retailer_location_type IS NOT NULL" in location


def test_alembic_records_its_version_in_the_sales_schema(migrated_app):
    assert "alembic_version" in inspect(db.engine).get_table_names(schema="sales")


def test_the_migration_downgrades_cleanly(migrated_app):
    downgrade(directory=MIGRATIONS, revision="base")

    assert inspect(db.engine).get_table_names(schema="sales") == ["alembic_version"]


def test_invoices_received_before_0003_become_received(empty_app):
    """Before 0003 an invoice was received in one go: the upgrade marks it Received, finished when it was received."""
    upgrade(directory=MIGRATIONS, revision="0002")
    moment = "2026-11-11 10:00:00.000000"
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sales.received_purchase_invoices "
                "(store_id, supplier_invoice_id, invoice_number, user_id, received_at, created_at, updated_at) "
                "VALUES (1, 41, 'SUP-INV-41', 1, :moment, :moment, :moment)"
            ),
            {"moment": moment},
        )

    upgrade(directory=MIGRATIONS)

    with db.engine.connect() as connection:
        row = connection.execute(text("SELECT status, completed_at, received_at FROM sales.received_purchase_invoices")).one()
        lines = connection.execute(text("SELECT count(*) FROM sales.received_purchase_lines")).scalar()
    assert (row.status, row.completed_at) == ("Received", row.received_at)
    assert lines == 0


def test_stores_registered_before_0005_count_as_verified(empty_app):
    """Before 0005 there was no verification: the upgrade marks every store verified when it was created."""
    upgrade(directory=MIGRATIONS, revision="0004")
    created = "2026-11-12 09:30:00.000000"
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sales.stores "
                "(store_code, business_name, contact_person, email, phone, address, city, state, country, postal_code, created_at, updated_at) "
                "VALUES ('STR-000001', 'Sharma Kirana Store', 'Asha Sharma', 'asha@kirana.example', '+91 98765 43210', "
                "'12 MG Road', 'Pune', 'Maharashtra', 'India', '411001', :created, :created)"
            ),
            {"created": created},
        )

    upgrade(directory=MIGRATIONS)

    with db.engine.connect() as connection:
        row = connection.execute(text("SELECT email_verified_at, created_at FROM sales.stores")).one()
        codes = connection.execute(text("SELECT count(*) FROM sales.email_codes")).scalar()
    assert row.email_verified_at == row.created_at == created
    assert codes == 0


def test_users_from_before_0006_have_no_pin_and_there_are_no_tills(empty_app):
    """0006 adds PIN sign-in: existing users get no PIN and a clean count; nobody signs in with a PIN yet."""
    upgrade(directory=MIGRATIONS, revision="0005")
    moment = "2026-11-13 09:30:00.000000"
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sales.stores "
                "(store_code, business_name, contact_person, email, phone, address, city, state, country, postal_code, "
                "email_verified_at, created_at, updated_at) "
                "VALUES ('STR-000001', 'Sharma Kirana Store', 'Asha Sharma', 'asha@kirana.example', '+91 98765 43210', "
                "'12 MG Road', 'Pune', 'Maharashtra', 'India', '411001', :moment, :moment, :moment)"
            ),
            {"moment": moment},
        )
        connection.execute(
            text(
                "INSERT INTO sales.users (store_id, email, password_hash, display_name, role, created_at, updated_at) "
                "VALUES (1, 'amit@kirana.example', 'x', 'Amit Kumar', 'Cashier', :moment, :moment)"
            ),
            {"moment": moment},
        )

    upgrade(directory=MIGRATIONS)

    with db.engine.connect() as connection:
        user = connection.execute(text("SELECT pin_hash, pin_failed_attempts, pin_locked_at FROM sales.users")).one()
        tills = connection.execute(text("SELECT count(*) FROM sales.tills")).scalar()
        indexes = dict(connection.execute(text("SELECT name, sql FROM sales.sqlite_master WHERE type = 'index'")).all())
    assert tuple(user) == (None, 0, None)
    assert tills == 0
    assert "ix_sales_tills_store_id" in indexes

    downgrade(directory=MIGRATIONS, revision="0005")

    assert "tills" not in inspect(db.engine).get_table_names(schema="sales")
    assert not {"pin_hash", "pin_failed_attempts", "pin_locked_at"} & {c["name"] for c in inspect(db.engine).get_columns("users", schema="sales")}


def test_stores_from_before_0008_have_no_privacy_consent(empty_app):
    """0008 records the privacy consent given at registration: existing stores accepted no version and aren't opted in."""
    upgrade(directory=MIGRATIONS, revision="0007")
    moment = "2026-11-20 09:30:00.000000"
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sales.stores "
                "(store_code, business_name, contact_person, email, phone, address, city, state, country, postal_code, "
                "email_verified_at, created_at, updated_at) "
                "VALUES ('STR-000001', 'Sharma Kirana Store', 'Asha Sharma', 'asha@kirana.example', '+91 98765 43210', "
                "'12 MG Road', 'Pune', 'Maharashtra', 'India', '411001', :moment, :moment, :moment)"
            ),
            {"moment": moment},
        )

    upgrade(directory=MIGRATIONS)

    with db.engine.connect() as connection:
        store = connection.execute(
            text("SELECT privacy_policy_version, privacy_policy_accepted_at, marketing_opt_in, email_verified_at FROM sales.stores")
        ).one()
    assert tuple(store) == (None, None, False, moment)

    downgrade(directory=MIGRATIONS, revision="0007")

    columns = {c["name"] for c in inspect(db.engine).get_columns("stores", schema="sales")}
    assert not {"privacy_policy_version", "privacy_policy_accepted_at", "marketing_opt_in"} & columns
    assert "email_verified_at" in columns


@pytest.fixture
def file_app(tmp_path):
    """Like empty_app, but the database and the sales schema attached to it are throwaway files, as on a server."""
    sales = (tmp_path / "sales.db").as_posix()
    app = create_app(
        {
            **APP_CONFIG,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'main.db').as_posix()}",
            "SQLALCHEMY_ENGINE_OPTIONS": {"execution_options": {"schema_translate_map": {"sales": "sales"}}},
        }
    )
    with app.app_context():
        event.listen(db.engine, "connect", lambda connection, _: connection.execute("ATTACH DATABASE ? AS sales", (sales,)))
        yield app
        db.engine.dispose()


def _store_columns() -> set[str]:
    return {c["name"] for c in inspect(db.engine).get_columns("stores", schema="sales")}


def test_0009_adds_stores_deleted_at_and_downgrades_and_upgrades_again(file_app):
    """0009 (Delete My Data) adds stores.deleted_at: every existing store is open. It downgrades and upgrades cleanly."""
    upgrade(directory=MIGRATIONS, revision="0008")
    moment = "2026-11-23 09:30:00.000000"
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sales.stores "
                "(store_code, business_name, contact_person, email, phone, address, city, state, country, postal_code, "
                "email_verified_at, created_at, updated_at) "
                "VALUES ('STR-000001', 'Sharma Kirana Store', 'Asha Sharma', 'asha@kirana.example', '+91 98765 43210', "
                "'12 MG Road', 'Pune', 'Maharashtra', 'India', '411001', :moment, :moment, :moment)"
            ),
            {"moment": moment},
        )
    assert "deleted_at" not in _store_columns()

    upgrade(directory=MIGRATIONS, revision="0009")

    with db.engine.connect() as connection:
        store = connection.execute(text("SELECT deleted_at, store_code, marketing_opt_in FROM sales.stores")).one()
    assert tuple(store) == (None, "STR-000001", False)

    downgrade(directory=MIGRATIONS, revision="0008")

    assert "deleted_at" not in _store_columns()
    with db.engine.connect() as connection:
        assert connection.execute(text("SELECT store_code, email FROM sales.stores")).one() == ("STR-000001", "asha@kirana.example")

    upgrade(directory=MIGRATIONS)

    assert "deleted_at" in _store_columns()
    with db.engine.connect() as connection:
        assert connection.execute(text("SELECT deleted_at FROM sales.stores")).scalar_one() is None
        assert connection.execute(text("SELECT version_num FROM sales.alembic_version")).scalar_one() == "0010"
        assert connection.execute(text("SELECT billing_started_at FROM sales.stores")).scalar_one() is not None

    downgrade(directory=MIGRATIONS, revision="0009")
    assert "billing_started_at" not in _store_columns()


def test_0009_as_offline_sql_for_postgresql(capsys):
    """flask db upgrade --sql, as reviewed before a deploy: the SQL is printed and no database is reached."""
    app = create_app({**APP_CONFIG, "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg2://sales_svc@db.invalid/sales"})
    with app.app_context():
        capsys.readouterr()
        upgrade(directory=MIGRATIONS, revision="0008:0009", sql=True)
        upgrade_sql = capsys.readouterr().out
        downgrade(directory=MIGRATIONS, revision="0009:0008", sql=True)
        downgrade_sql = capsys.readouterr().out

    assert "ALTER TABLE sales.stores ADD COLUMN deleted_at TIMESTAMP WITH TIME ZONE;" in upgrade_sql
    assert "UPDATE sales.alembic_version SET version_num='0009' WHERE sales.alembic_version.version_num = '0008';" in upgrade_sql
    assert "ALTER TABLE sales.stores DROP COLUMN deleted_at;" in downgrade_sql
    assert "UPDATE sales.alembic_version SET version_num='0008' WHERE sales.alembic_version.version_num = '0009';" in downgrade_sql
    # Additive: nothing else is created, changed or dropped.
    changes = ("ALTER", "CREATE", "DROP", "UPDATE", "INSERT", "DELETE")
    statements = [line for line in (upgrade_sql + downgrade_sql).splitlines() if line.startswith(changes)]
    assert len(statements) == 4
