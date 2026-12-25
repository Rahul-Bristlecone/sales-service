from sales_service.common.base_model import BaseModel, CreatedOnlyModel
from sales_service.extensions.database import db


class PaymentMethod:
    CASH = "Cash"
    UPI = "Upi"
    CARD = "Card"

    ALL = (CASH, UPI, CARD)


class Invoice(CreatedOnlyModel):
    """
    A GST tax invoice: a paid cart. It keeps its own copy of the store, customer, cashier and line details, so later
    edits to any of them don't change it. Invoices are never changed or voided.
    """

    __tablename__ = "invoices"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    # INV-000001, sequential per store (stores.last_invoice_number).
    invoice_number = db.Column(db.String(16), nullable=False)
    cart_id = db.Column(db.Integer, db.ForeignKey("sales.carts.id"), nullable=False, unique=True)
    # NULL for a walk-in customer; the copy below is then NULL too.
    customer_id = db.Column(db.Integer, db.ForeignKey("sales.customers.id"), nullable=True, index=True)
    customer_name = db.Column(db.String(120), nullable=True)
    customer_phone = db.Column(db.String(20), nullable=True)
    customer_gst_number = db.Column(db.String(15), nullable=True)
    customer_address = db.Column(db.String(500), nullable=True)
    store_business_name = db.Column(db.String(120), nullable=False)
    store_gst_number = db.Column(db.String(15), nullable=True)
    store_address = db.Column(db.String(500), nullable=False)
    store_city = db.Column(db.String(100), nullable=False)
    store_state = db.Column(db.String(100), nullable=False)
    store_postal_code = db.Column(db.String(10), nullable=False)
    store_phone = db.Column(db.String(20), nullable=False)
    store_email = db.Column(db.String(254), nullable=False)
    store_receipt_footer = db.Column(db.String(500), nullable=False)
    cashier_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"), nullable=False)
    cashier_name = db.Column(db.String(120), nullable=False)
    subtotal = db.Column(db.Numeric(12, 2), nullable=False)
    discount_total = db.Column(db.Numeric(12, 2), nullable=False)
    taxable_total = db.Column(db.Numeric(12, 2), nullable=False)
    cgst_total = db.Column(db.Numeric(12, 2), nullable=False)
    sgst_total = db.Column(db.Numeric(12, 2), nullable=False)
    grand_total = db.Column(db.Numeric(12, 2), nullable=False)
    paid_total = db.Column(db.Numeric(12, 2), nullable=False)
    change_due = db.Column(db.Numeric(12, 2), nullable=False)

    lines = db.relationship("InvoiceLine", order_by="InvoiceLine.id", cascade="all, delete-orphan", lazy="selectin")
    payments = db.relationship("Payment", order_by="Payment.id", cascade="all, delete-orphan", lazy="selectin")

    __table_args__ = (
        db.UniqueConstraint("store_id", "invoice_number", name="uq_invoices_store_number"),
        db.Index("ix_invoices_store_created_at", "store_id", "created_at"),
    )


class InvoiceLine(BaseModel):
    __tablename__ = "invoice_lines"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("sales.invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("sales.products.id"), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    sku = db.Column(db.String(64), nullable=False)
    hsn_code = db.Column(db.String(8), nullable=False)
    unit = db.Column(db.String(16), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)
    # The line's own discount plus its share of the bill discount.
    discount_amount = db.Column(db.Numeric(12, 2), nullable=False)
    gst_rate = db.Column(db.Numeric(5, 2), nullable=False)
    taxable_value = db.Column(db.Numeric(12, 2), nullable=False)
    cgst = db.Column(db.Numeric(12, 2), nullable=False)
    sgst = db.Column(db.Numeric(12, 2), nullable=False)
    # What the customer paid for the line, GST included.
    line_total = db.Column(db.Numeric(12, 2), nullable=False)


class Payment(CreatedOnlyModel):
    """Recorded, not processed: there is no payment gateway or card terminal."""

    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("sales.invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    method = db.Column(db.String(8), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    # A UPI transaction id or card slip number.
    reference = db.Column(db.String(100), nullable=True)
