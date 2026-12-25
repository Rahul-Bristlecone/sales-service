"""
retailer-service's tables read to choose a store's delivery location and to tell which invoices were delivered to the
store (DESIGN.md 3.8, 4.6).

They are created and migrated by retailer-service, so these definitions describe only the columns read here and are
never passed to Alembic. sales_svc can read exactly these columns and no others (column-level grants in
sql/03_retailer_access.sql): never select a whole row. Columns as in retailer-service's retailers, locations and
orders models.

On SQLite (local demos and tests) they live in a database attached as "retailer" (extensions/database.py), and
init-dev-db creates them there, empty.
"""

from sqlalchemy import Column, Integer, MetaData, String, Table

# retailer-service keeps its tables in this schema (its RETAILER_SCHEMA); it isn't configurable there either.
RETAILER_SCHEMA = "retailer"

metadata = MetaData(schema=RETAILER_SCHEMA)

# retailer-service's LocationType values.
PROFILE = "Profile"
WAREHOUSE = "Warehouse"
STORE = "Store"

# The profile's business address: offered as a delivery location (order_deliveries type Profile).
retailers = Table(
    "retailers",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("address", String(500), nullable=False),
    Column("city", String(100), nullable=False),
)

# The retailer's warehouses and stores.
retailer_locations = Table(
    "retailer_locations",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("retailer_id", Integer, nullable=False),
    Column("name", String(120), nullable=False),
    Column("location_type", String(20), nullable=False),
    Column("address", String(500), nullable=False),
    Column("city", String(100), nullable=False),
)

# Where each order went, copied when it was placed. Orders placed before delivery locations existed have no row:
# they went to the profile address.
order_deliveries = Table(
    "order_deliveries",
    metadata,
    # The supplier's orders.id, as in supplier invoices.order_id.
    Column("order_id", Integer, primary_key=True, autoincrement=False),
    # NULL for the profile address, and once the location is deleted.
    Column("location_id", Integer),
    Column("location_type", String(20), nullable=False),
)
