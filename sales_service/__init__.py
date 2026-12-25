from pathlib import Path

from flask import Flask
from sqlalchemy import make_url

from sales_service.config import Config
from sales_service.common.errors import register_error_handlers
from sales_service.common.json import ApiJSONProvider
from sales_service.common.mail import check_mail_settings
from sales_service.extensions.database import SALES_SCHEMA, attach_sqlite_database, db, migrate
from sales_service.extensions.jwt import jwt
from sales_service.retailer_tables import RETAILER_SCHEMA
from sales_service.supplier_tables import SUPPLIER_SCHEMA


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    for key in ("SQLALCHEMY_DATABASE_URI", "JWT_SECRET_KEY"):
        if not app.config.get(key):
            raise RuntimeError(f"{key} is not set. See .env.example.")
    check_mail_settings(app.config)

    sqlite = is_sqlite(app)
    _configure_schemas(app, sqlite)
    app.json = ApiJSONProvider(app)
    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    register_error_handlers(app)
    if sqlite:
        with app.app_context():
            attach_sqlite_database(db.engine, app.config["SUPPLIER_SCHEMA"], _sqlite_attached_path(db.engine.url, "supplier"))
            attach_sqlite_database(db.engine, RETAILER_SCHEMA, _sqlite_attached_path(db.engine.url, "retailer"))

    from sales_service.auth.routes import bp as auth_bp
    from sales_service.carts.routes import bp as carts_bp
    from sales_service.customers.routes import bp as customers_bp
    from sales_service.invoices.routes import bp as invoices_bp
    from sales_service.products.routes import bp as products_bp
    from sales_service.purchases.routes import bp as purchases_bp
    from sales_service.stores.routes import bp as stores_bp
    from sales_service.tills.routes import bp as tills_bp
    from sales_service.users.routes import bp as users_bp
    from sales_service.seed import register_commands

    blueprints = (auth_bp, tills_bp, stores_bp, users_bp, products_bp, customers_bp, carts_bp, invoices_bp, purchases_bp)
    for blueprint in blueprints:
        app.register_blueprint(blueprint)
    register_commands(app)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


def is_sqlite(app: Flask) -> bool:
    return make_url(app.config["SQLALCHEMY_DATABASE_URI"]).get_backend_name() == "sqlite"


def _configure_schemas(app: Flask, sqlite: bool) -> None:
    """
    PostgreSQL: the supplier tables follow SUPPLIER_SCHEMA when it isn't the default. SQLite has no schemas: the sales
    tables go in the main database, and the supplier and retailer tables in attached ones (extensions/database.py). A
    schema_translate_map passed in the settings wins over these.
    """
    translate = {}
    if app.config["SUPPLIER_SCHEMA"] != SUPPLIER_SCHEMA:
        translate[SUPPLIER_SCHEMA] = app.config["SUPPLIER_SCHEMA"]
    if sqlite:
        translate[SALES_SCHEMA] = None
    if not translate:
        return
    engine_options = dict(app.config["SQLALCHEMY_ENGINE_OPTIONS"])
    execution_options = dict(engine_options.get("execution_options", {}))
    execution_options["schema_translate_map"] = {**translate, **execution_options.get("schema_translate_map", {})}
    engine_options["execution_options"] = execution_options
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_options


def _sqlite_attached_path(url, name: str) -> str:
    """
    sales-dev.db keeps the supplier tables in sales-dev.supplier.db beside it and the retailer tables in
    sales-dev.retailer.db; an in-memory database keeps them in memory.
    """
    database = url.database
    if not database or database == ":memory:" or database.startswith("file:"):
        return ":memory:"
    return str(Path(database).with_suffix(f".{name}.db"))
