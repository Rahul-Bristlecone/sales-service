from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import MetaData, event

SALES_SCHEMA = "sales"

# Every model in this service lives in the sales schema.
db = SQLAlchemy(metadata=MetaData(schema=SALES_SCHEMA))


def _include_name(name, type_, parent_names):
    # Autogenerate compares only this service's schema; supplier tables are migrated by the supplier service.
    if type_ == "schema":
        return name == SALES_SCHEMA
    return True


# Keeps alembic_version in the sales schema so it never collides with the other services' migrations.
migrate = Migrate(
    render_as_batch=False,
    include_schemas=True,
    include_name=_include_name,
    version_table_schema=SALES_SCHEMA,
)


def commit_and_answer(build):
    """
    Flushes, builds the answer from the objects as just written (build()), then commits and returns it. Committing
    expires every object the session holds, so building the answer afterwards would read each of them back, one
    SELECT per object or collection, only to get the values already in hand. The flush fills in what the insert or
    update sets: ids, created_at, updated_at.
    """
    db.session.flush()
    answer = build()
    db.session.commit()
    return answer


def attach_sqlite_database(engine, schema: str, path: str) -> None:
    """
    SQLite (local demos and tests) has no schemas. The sales tables go in the main database, and the supplier and
    retailer tables each in a database attached on every new connection under the schema's name, because the
    services have tables with the same names (products, invoices, invoice_lines).
    """
    if not schema.isidentifier():
        raise RuntimeError(f"The schema {schema!r} can't name an SQLite database.")

    @event.listens_for(engine, "connect")
    def _attach(dbapi_connection, _record):
        dbapi_connection.execute(f'ATTACH DATABASE ? AS "{schema}"', (path,))
