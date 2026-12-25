from sales_service.common.base_model import BaseModel
from sales_service.extensions.database import db


class CartStatus:
    OPEN = "Open"  # being worked on
    HELD = "Held"  # parked; any till in the store can resume it
    COMPLETED = "Completed"  # paid: it became an invoice
    CANCELLED = "Cancelled"

    ALL = (OPEN, HELD, COMPLETED, CANCELLED)


class Cart(BaseModel):
    """A sale in progress at a till. Carts belong to the store, not to the user who started them."""

    __tablename__ = "carts"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    status = db.Column(db.String(16), nullable=False, default=CartStatus.OPEN)
    # NULL for a walk-in customer.
    customer_id = db.Column(db.Integer, db.ForeignKey("sales.customers.id"), nullable=True)
    # Shown in the held list.
    label = db.Column(db.String(100), nullable=True)
    bill_discount_type = db.Column(db.String(16), nullable=True)
    bill_discount_value = db.Column(db.Numeric(12, 2), nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"), nullable=False)
    # Whoever changed it last. An open cart is "mine" for the user who last worked on it (GET api/carts?mine=true).
    updated_by_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"), nullable=False)
    held_at = db.Column(db.DateTime(timezone=True), nullable=True)

    lines = db.relationship(
        "CartLine", order_by="CartLine.position", cascade="all, delete-orphan", lazy="selectin", back_populates="cart"
    )
    customer = db.relationship("Customer", lazy="joined")
    created_by = db.relationship("User", foreign_keys=[created_by_id], lazy="joined")
    updated_by = db.relationship("User", foreign_keys=[updated_by_id], lazy="joined")

    __table_args__ = (db.Index("ix_carts_store_status", "store_id", "status"),)


class CartLine(BaseModel):
    __tablename__ = "cart_lines"

    id = db.Column(db.Integer, primary_key=True)
    cart_id = db.Column(db.Integer, db.ForeignKey("sales.carts.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("sales.products.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    # The product's selling price when it was first added; later price changes don't reach a cart.
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)
    discount_type = db.Column(db.String(16), nullable=True)
    discount_value = db.Column(db.Numeric(12, 2), nullable=True)
    position = db.Column(db.Integer, nullable=False)

    cart = db.relationship("Cart", back_populates="lines")
    product = db.relationship("Product", lazy="joined")

    # Adding a product that is already in the cart adds to its line.
    __table_args__ = (db.UniqueConstraint("cart_id", "product_id", name="uq_cart_lines_cart_product"),)
