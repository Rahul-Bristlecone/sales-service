from sales_service.common.base_model import CreatedOnlyModel
from sales_service.extensions.database import db


class Till(CreatedOnlyModel):
    """
    A PC an owner or manager set up for PIN sign-in (DESIGN.md 3.9). The PC keeps the till key; the service keeps only
    its SHA-256. Removing a till deletes its row, so its key stops working at once.
    """

    __tablename__ = "tills"
    __table_args__ = (db.UniqueConstraint("key_hash", name="uq_tills_key_hash"),)

    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("sales.stores.id"), nullable=False, index=True)
    # The PC's name by default; 1 to 60 characters.
    name = db.Column(db.String(60), nullable=False)
    # SHA-256 (hex) of the till key. The key itself is sent once, when the till is set up, and never kept.
    key_hash = db.Column(db.String(64), nullable=False)
    # The owner or manager who set it up.
    created_by_id = db.Column(db.Integer, db.ForeignKey("sales.users.id"), nullable=False)
    # The last PIN sign-in here; NULL until the first.
    last_used_at = db.Column(db.DateTime(timezone=True), nullable=True)
