"""
Stand-ins for the supplier service's tables that imports read, mirroring the columns of supplier_service's models
(Supplier, Product, Invoice, InvoiceLine), in the supplier schema like the real ones. They have more columns than
sales_service/supplier_tables.py describes, as the real tables do: on PostgreSQL the column grants in
sql/02_purchase_access.sql then prove that the service reads only what it may.
"""

from datetime import UTC, datetime
from decimal import Decimal
from itertools import count

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, MetaData, Numeric, String, Table, Text, insert, select

metadata = MetaData(schema="supplier")


def _audit_columns():
    return [Column("created_at", DateTime, nullable=False), Column("updated_at", DateTime, nullable=False)]


suppliers = Table(
    "suppliers",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("supplier_code", String(32), nullable=False, unique=True),
    Column("company_name", String(255), nullable=False),
    Column("contact_person", String(255), nullable=False),
    Column("email", String(255), nullable=False),
    Column("phone", String(50), nullable=False),
    Column("address", Text, nullable=False),
    Column("city", String(120), nullable=False),
    Column("gst_number", String(50)),
    Column("is_active", Boolean, nullable=False),
    *_audit_columns(),
)

products = Table(
    "products",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("supplier_id", Integer, ForeignKey("supplier.suppliers.id"), nullable=False),
    Column("product_code", String(64), nullable=False),
    Column("product_name", String(255), nullable=False),
    Column("description", Text),
    Column("unit_of_measure", String(64), nullable=False),
    Column("barcode", String(128), unique=True),
    Column("is_active", Boolean, nullable=False),
    *_audit_columns(),
)

invoices = Table(
    "invoices",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("supplier_id", Integer, ForeignKey("supplier.suppliers.id"), nullable=False),
    Column("retailer_id", Integer, nullable=False),
    # The supplier's orders.id; the stand-in has no orders table.
    Column("order_id", Integer, nullable=False, unique=True),
    Column("invoice_number", String(64), nullable=False, unique=True),
    Column("invoice_date", DateTime, nullable=False),
    Column("status", String(30), nullable=False),
    Column("subtotal", Numeric(12, 2), nullable=False),
    Column("tax_amount", Numeric(12, 2), nullable=False),
    Column("grand_total", Numeric(12, 2), nullable=False),
    Column("notes", Text),
    *_audit_columns(),
)

invoice_lines = Table(
    "invoice_lines",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("invoice_id", Integer, ForeignKey("supplier.invoices.id"), nullable=False),
    Column("product_id", Integer, ForeignKey("supplier.products.id"), nullable=False),
    Column("product_code", String(64), nullable=False),
    Column("product_name", String(255), nullable=False),
    Column("ordered_quantity", Integer, nullable=False),
    Column("invoiced_quantity", Integer, nullable=False),
    Column("unit_price", Numeric(12, 2), nullable=False),
    Column("line_total", Numeric(12, 2), nullable=False),
    *_audit_columns(),
)


def _now():
    return datetime.now(UTC).replace(tzinfo=None)


class SupplierPortal:
    """Does what the supplier service would: adds suppliers and products, and issues invoices a retailer accepts."""

    def __init__(self, engine):
        self.engine = engine
        self._numbers = count(1)

    def _insert(self, table, **values) -> int:
        now = _now()
        with self.engine.begin() as conn:
            return conn.execute(
                insert(table).values(created_at=now, updated_at=now, **values).returning(table.c.id)
            ).scalar_one()

    def add_supplier(self, name: str, code: str | None = None) -> int:
        code = code or f"SUP{next(self._numbers):04d}"
        return self._insert(
            suppliers,
            supplier_code=code,
            company_name=name,
            contact_person="Sales Desk",
            email=f"sales@{code.lower()}.example",
            phone="+91 20 5555 0100",
            address="1 Market Road",
            city="Pune",
            gst_number="27AABCA1234B1Z2",
            is_active=True,
        )

    def add_product(self, supplier_id: int, code: str, name: str, barcode: str | None = None) -> int:
        return self._insert(
            products,
            supplier_id=supplier_id,
            product_code=code,
            product_name=name,
            description="",
            unit_of_measure="pcs",
            barcode=barcode,
            is_active=True,
        )

    def add_invoice(
        self, supplier_id: int, retailer_id: int, lines, *, status="Accepted", number=None, invoice_date=None, order_id=None
    ) -> int:
        """
        lines: [(supplier product id, invoiced quantity, unit price)]. Tax at 18% on top, as the supplier bills it.
        order_id: the order it invoices (where it was delivered is retailer-service's); a new number when not given.
        """
        with self.engine.connect() as conn:
            catalogue = {
                row.id: row
                for row in conn.execute(
                    select(products.c.id, products.c.product_code, products.c.product_name).where(
                        products.c.id.in_([product_id for product_id, _, _ in lines])
                    )
                )
            }
        priced = [(product_id, quantity, Decimal(str(price))) for product_id, quantity, price in lines]
        subtotal = sum((price * quantity for _, quantity, price in priced), Decimal(0))
        tax = (subtotal * Decimal("0.18")).quantize(Decimal("0.01"))
        sequence = next(self._numbers)
        invoice_id = self._insert(
            invoices,
            supplier_id=supplier_id,
            retailer_id=retailer_id,
            order_id=order_id if order_id is not None else sequence,
            invoice_number=number or f"SUP-INV-{sequence:04d}",
            invoice_date=invoice_date or _now(),
            status=status,
            subtotal=subtotal,
            tax_amount=tax,
            grand_total=subtotal + tax,
        )
        for product_id, quantity, price in priced:
            self._insert(
                invoice_lines,
                invoice_id=invoice_id,
                product_id=product_id,
                product_code=catalogue[product_id].product_code,
                product_name=catalogue[product_id].product_name,
                ordered_quantity=quantity,
                invoiced_quantity=quantity,
                unit_price=price,
                line_total=price * quantity,
            )
        return invoice_id

    def line_ids(self, invoice_id: int) -> list[int]:
        with self.engine.connect() as conn:
            return list(
                conn.scalars(select(invoice_lines.c.id).where(invoice_lines.c.invoice_id == invoice_id).order_by(invoice_lines.c.id))
            )
