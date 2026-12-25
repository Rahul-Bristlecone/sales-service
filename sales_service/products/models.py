from sales_service.common.base_model import BaseModel, CreatedOnlyModel
from sales_service.extensions.database import db


class MovementKind:
    OPENING = "Opening"  # stock a product was created with
    RECEIVED = "Received"  # received by hand (POST api/stock-receipts)
    RECEIVED_FROM_INVOICE = "ReceivedFromInvoice"  # imported from a Retailer Portal invoice
    SALE = "Sale"  # an invoice
    ADJUSTMENT = "Adjustment"  # a correction, with a reason


class Product(BaseModel):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    sku = db.Column(db.String(64), nullable=False)
    barcode = db.Column(db.String(64), nullable=True)
    # Empty when the store hasn't given one.
    hsn_code = db.Column(db.String(8), nullable=False, default="", server_default="")
    gst_rate = db.Column(db.Numeric(5, 2), nullable=False)
    # Includes GST.
    selling_price = db.Column(db.Numeric(12, 2), nullable=False)
    cost_price = db.Column(db.Numeric(12, 2), nullable=True)
    unit = db.Column(db.String(16), nullable=False, default="pcs", server_default="pcs")
    reorder_level = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    # Changed only together with a StockMovement, under a row lock.
    stock_on_hand = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    __table_args__ = (
        # Several products may have no barcode: NULLs never collide in a unique constraint.
        db.UniqueConstraint("store_id", "barcode", name="uq_products_store_barcode"),
    )

    @property
    def is_low_stock(self) -> bool:
        return self.stock_on_hand <= self.reorder_level


# SKUs are compared case-insensitively, so uniqueness is too.
db.Index("ux_products_store_sku_lower", Product.store_id, db.func.lower(Product.sku), unique=True)


class StockMovement(CreatedOnlyModel):
    """One change to a product's stock. The history is never edited."""

    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("sales.products.id"), nullable=False, index=True)
    kind = db.Column(db.String(24), nullable=False)
    quantity_change = db.Column(db.Integer, nullable=False)
    balance_after = db.Column(db.Integer, nullable=False)
    # The invoice number, the supplier's invoice number, the receipt's reference; empty when there is none.
    reference = db.Column(db.String(64), nullable=False, default="", server_default="")
    # The adjustment's reason, a receipt's note.
    note = db.Column(db.String(200), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"), nullable=False)

    user = db.relationship("User", lazy="joined")

    # A product's history, newest first (GET api/products/{id}/stock-movements), read in index order.
    __table_args__ = (db.Index("ix_stock_movements_product_created_at", "product_id", "created_at", "id"),)
