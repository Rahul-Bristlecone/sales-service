"""
Stand-ins for retailer-service's tables that delivery locations read, mirroring the columns of retailer_service's
models (Retailer, RetailerLocation, OrderDelivery), in the retailer schema like the real ones. They have more columns
than sales_service/retailer_tables.py describes, as the real tables do: on PostgreSQL the column grants in
sql/03_retailer_access.sql then prove that the service reads only what it may.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, MetaData, String, Table, delete, insert, update

metadata = MetaData(schema="retailer")


def _audit_columns():
    return [Column("created_at", DateTime(timezone=True), nullable=False), Column("updated_at", DateTime(timezone=True), nullable=False)]


def _address_columns():
    return [
        Column("phone", String(20), nullable=False),
        Column("address", String(500), nullable=False),
        Column("city", String(100), nullable=False),
        Column("state", String(100), nullable=False),
        Column("country", String(100), nullable=False),
        Column("postal_code", String(10), nullable=False),
    ]


retailers = Table(
    "retailers",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("retailer_code", String(16), unique=True),
    Column("business_name", String(120), nullable=False),
    Column("contact_person", String(120), nullable=False),
    Column("email", String(254), nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("gst_number", String(15)),
    *_address_columns(),
    *_audit_columns(),
)

retailer_locations = Table(
    "retailer_locations",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("retailer_id", Integer, ForeignKey("retailer.retailers.id"), nullable=False),
    Column("name", String(120), nullable=False),
    Column("location_type", String(20), nullable=False),
    Column("is_default", Boolean, nullable=False),
    *_address_columns(),
    *_audit_columns(),
)

order_deliveries = Table(
    "order_deliveries",
    metadata,
    Column("order_id", Integer, primary_key=True, autoincrement=False),
    Column("retailer_id", Integer, ForeignKey("retailer.retailers.id"), nullable=False),
    Column("location_id", Integer, ForeignKey("retailer.retailer_locations.id", ondelete="SET NULL")),
    Column("location_type", String(20), nullable=False),
    Column("name", String(120), nullable=False),
    *_address_columns(),
    *_audit_columns(),
)


def _now():
    return datetime.now(UTC)


def _address(city: str, address: str) -> dict:
    return {
        "phone": "+91 20 5555 0199",
        "address": address,
        "city": city,
        "state": "Maharashtra",
        "country": "India",
        "postal_code": "411001",
    }


class RetailerPortal:
    """Does what retailer-service would: keeps a retailer's profile and locations, and records where orders went."""

    def __init__(self, engine):
        self.engine = engine

    def _insert(self, table, **values):
        now = _now()
        with self.engine.begin() as conn:
            result = conn.execute(insert(table).values(created_at=now, updated_at=now, **values))
            return result.inserted_primary_key[0]

    def add_retailer(self, retailer_id: int, business_name: str = "Sharma Kirana Store", address: str = "12 MG Road", city: str = "Pune"):
        self._insert(
            retailers,
            id=retailer_id,
            retailer_code=f"RTL-{retailer_id:06d}",
            business_name=business_name,
            contact_person="Asha Sharma",
            email=f"retailer{retailer_id}@kirana.example",
            password_hash="not-a-real-hash",
            **_address(city, address),
        )

    def add_location(self, retailer_id: int, name: str, location_type: str = "Store", address: str = "5 Station Road", city: str = "Pune") -> int:
        return self._insert(
            retailer_locations, retailer_id=retailer_id, name=name, location_type=location_type, is_default=False, **_address(city, address)
        )

    def deliver(self, order_id: int, retailer_id: int, location_id: int | None = None, location_type: str = "Profile"):
        """Records where an order went, as retailer-service does when the order is placed."""
        self._insert(
            order_deliveries,
            order_id=order_id,
            retailer_id=retailer_id,
            location_id=location_id,
            location_type=location_type,
            name="Delivery",
            **_address("Pune", "1 Delivery Lane"),
        )

    def delete_location(self, location_id: int):
        """As retailer-service does: past deliveries keep their copy but lose the location id (ON DELETE SET NULL)."""
        with self.engine.begin() as conn:
            conn.execute(update(order_deliveries).where(order_deliveries.c.location_id == location_id).values(location_id=None))
            conn.execute(delete(retailer_locations).where(retailer_locations.c.id == location_id))
