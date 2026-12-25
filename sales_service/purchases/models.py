from sales_service.common.base_model import BaseModel
from sales_service.common.clock import utcnow
from sales_service.extensions.database import db


class PurchaseInvoiceStatus:
    """Where receiving a supplier invoice stands (DESIGN.md 3.8). NotReceived has no row: nothing is received yet."""

    NOT_RECEIVED = "NotReceived"
    PARTLY_RECEIVED = "PartlyReceived"  # some line still has something to receive
    RECEIVED = "Received"  # nothing left to receive: every unit received or closed


class CloseReason:
    """Why the rest of an invoice line will never be received."""

    SHORT_DELIVERED = "ShortDelivered"
    DAMAGED = "Damaged"
    RETURNED_TO_SUPPLIER = "ReturnedToSupplier"
    OTHER = "Other"  # needs a note

    ALL = (SHORT_DELIVERED, DAMAGED, RETURNED_TO_SUPPLIER, OTHER)


class SupplierProductLink(BaseModel):
    """The store product a supplier's product was received into, suggested first next time (DESIGN.md 3.8)."""

    __tablename__ = "supplier_product_links"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    # The supplier service's products.id.
    supplier_product_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("sales.products.id"), nullable=False, index=True)

    __table_args__ = (db.UniqueConstraint("store_id", "supplier_product_id", name="uq_supplier_product_links_store_product"),)


class ReceivedPurchaseInvoice(BaseModel):
    """
    A supplier invoice a store has started receiving as stock, in one go or in parts. It belongs to the store that
    first received from it or closed a line of it (the unique constraint), so relinking to another delivery location
    can't receive it twice.
    """

    __tablename__ = "received_purchase_invoices"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    # The supplier service's invoices.id, and its number as it was when first received.
    supplier_invoice_id = db.Column(db.Integer, nullable=False)
    invoice_number = db.Column(db.String(64), nullable=False)
    # Who started receiving it, and when.
    user_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"), nullable=False)
    received_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    # PartlyReceived or Received (PurchaseInvoiceStatus); completed_at once Received.
    status = db.Column(db.String(20), nullable=False, default=PurchaseInvoiceStatus.PARTLY_RECEIVED)
    completed_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        db.UniqueConstraint("supplier_invoice_id", name="uq_received_purchase_invoices_invoice"),
        db.Index("ix_received_purchase_invoices_store_id", "store_id"),
    )


class ReceivedPurchaseLine(BaseModel):
    """
    How much of one supplier invoice line has been received, and what was closed as never to arrive. Every line of an
    invoice gets one when the store first receives from the invoice or closes a line of it.
    """

    __tablename__ = "received_purchase_lines"

    id = db.Column(db.Integer, primary_key=True)
    received_invoice_id = db.Column(db.Integer, db.ForeignKey("sales.received_purchase_invoices.id"), nullable=False, index=True)
    # The supplier service's invoice_lines.id.
    supplier_line_id = db.Column(db.Integer, nullable=False)
    received_quantity = db.Column(db.Integer, nullable=False, default=0)
    # What the line had left to receive when it was closed, why (CloseReason), and by whom.
    closed_quantity = db.Column(db.Integer, nullable=False, default=0)
    close_reason = db.Column(db.String(30))
    close_note = db.Column(db.String(200))
    closed_by_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"))
    closed_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (db.UniqueConstraint("supplier_line_id", name="uq_received_purchase_lines_line"),)
