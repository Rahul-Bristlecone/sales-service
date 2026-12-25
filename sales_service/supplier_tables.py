"""
The supplier service's tables read when a store imports invoices it accepted in the Retailer Portal (DESIGN.md 3.8, 4.5).

They are created and migrated by the supplier service, so these definitions describe only the columns read here and
are never passed to Alembic. sales_svc can read exactly these columns and no others (column-level grants in
sql/02_purchase_access.sql): never select a whole row. Columns as in retailer-service's supplier_tables.py; the
supplier's name comes from suppliers.company_name, the column behind retailer-service's supplier directory view.

On SQLite (local demos and tests) they live in a database attached as "supplier" (extensions/database.py), and
init-dev-db creates them there, empty.
"""

from sqlalchemy import Column, DateTime, Integer, MetaData, Numeric, String, Table

# The name used in these definitions; renamed at runtime through schema_translate_map when the
# SUPPLIER_SCHEMA setting differs.
SUPPLIER_SCHEMA = "supplier"

metadata = MetaData(schema=SUPPLIER_SCHEMA)

# What the supplier service writes in invoices.status once the retailer has accepted the invoice.
ACCEPTED = "Accepted"

suppliers = Table(
    "suppliers",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("company_name", String(255), nullable=False),
)

products = Table(
    "products",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("barcode", String(128)),
)

# Timestamps are `timestamp without time zone` holding UTC.
invoices = Table(
    "invoices",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("supplier_id", Integer, nullable=False),
    # retailer-service's retailers.id: stores.retailer_id once the store is linked.
    Column("retailer_id", Integer, nullable=False),
    # The supplier's orders.id: where the order was delivered is retailer-service's order_deliveries row for it.
    Column("order_id", Integer, nullable=False),
    Column("invoice_number", String(64), nullable=False),
    Column("invoice_date", DateTime, nullable=False),
    Column("status", String(30), nullable=False),
    Column("grand_total", Numeric(12, 2), nullable=False),
)

invoice_lines = Table(
    "invoice_lines",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("invoice_id", Integer, nullable=False),
    # The supplier's products.id.
    Column("product_id", Integer, nullable=False),
    Column("product_code", String(64), nullable=False),
    Column("product_name", String(255), nullable=False),
    Column("invoiced_quantity", Integer, nullable=False),
    # Before tax, as the supplier invoiced it.
    Column("unit_price", Numeric(12, 2), nullable=False),
)
