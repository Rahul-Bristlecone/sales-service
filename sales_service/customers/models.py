from sales_service.common.base_model import BaseModel
from sales_service.extensions.database import db


class Customer(BaseModel):
    __tablename__ = "customers"

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    # Optional fields are NULL when not given, so customers without a phone never collide.
    phone = db.Column(db.String(20), nullable=True)
    email = db.Column(db.String(254), nullable=True)
    gst_number = db.Column(db.String(15), nullable=True)
    address = db.Column(db.String(500), nullable=True)

    __table_args__ = (db.UniqueConstraint("store_id", "phone", name="uq_customers_store_phone"),)
