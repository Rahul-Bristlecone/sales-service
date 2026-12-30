from sqlalchemy.orm import deferred

from sales_service.common.base_model import BaseModel
from sales_service.extensions.database import db

DEFAULT_CASHIER_MAX_DISCOUNT_PERCENT = 10


class Store(BaseModel):
    """A shop using Sales Hub. Everything else in the schema belongs to one store."""

    __tablename__ = "stores"

    id = db.Column(db.Integer, primary_key=True)
    # STR-000001, assigned from the id in the same transaction as the insert.
    store_code = db.Column(db.String(16), nullable=True, unique=True)
    business_name = db.Column(db.String(120), nullable=False)
    contact_person = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    address = db.Column(db.String(500), nullable=False)
    city = db.Column(db.String(100), nullable=False)
    state = db.Column(db.String(100), nullable=False)
    country = db.Column(db.String(100), nullable=False)
    postal_code = db.Column(db.String(10), nullable=False)
    gst_number = db.Column(db.String(15), nullable=True)
    # Printed at the bottom of every bill.
    receipt_footer = db.Column(db.String(500), nullable=False, default="", server_default="")
    # The most a cashier's discounts may take off a cart, as a percentage of its subtotal (DESIGN.md 3.2).
    cashier_max_discount_percent = db.Column(
        db.Numeric(5, 2),
        nullable=False,
        default=DEFAULT_CASHIER_MAX_DISCOUNT_PERCENT,
        server_default=str(DEFAULT_CASHIER_MAX_DISCOUNT_PERCENT),
    )
    # The store's own Retailer Portal account (retailer-service's retailers.id), when linked. The password is never kept.
    retailer_id = db.Column(db.Integer, nullable=True)
    retailer_code = db.Column(db.String(16), nullable=True)
    retailer_business_name = db.Column(db.String(120), nullable=True)
    retailer_linked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    # Which of the linked retailer's delivery locations this store is (DESIGN.md 3.8): Profile (the business address)
    # or Store; NULL until the owner chooses. The id is retailer-service's retailer_locations.id (NULL for Profile),
    # and the name a copy for showing, kept when the location is renamed or deleted there.
    retailer_location_type = db.Column(db.String(20), nullable=True)
    retailer_location_id = db.Column(db.Integer, nullable=True)
    retailer_location_name = db.Column(db.String(120), nullable=True)
    # The last invoice number used: INV-000001 is 1. Taken under a row lock at checkout.
    last_invoice_number = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    # The logo uploaded at registration (image/png or image/jpeg, at most LOGO_MAX_BYTES), shown on the app's sign-in
    # page. Deferred: the store is loaded with the user on every request, and only GET api/store/logo needs the bytes.
    logo = deferred(db.Column(db.LargeBinary, nullable=True))
    logo_content_type = db.Column(db.String(20), nullable=True)
    # When the owner verified the email the store was registered with; NULL while the registration is pending. Nobody
    # signs in to a pending store (DESIGN.md 3.7). Staff, created by the owner of a verified store, never verify.
    billing_started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    email_verified_at = db.Column(db.DateTime(timezone=True), nullable=True)
    # The privacy consent given at registration (DESIGN.md 3.7): the version of the privacy policy accepted, when, and
    # whether the owner agreed to promotional offers and new product launches. NULL and false for stores registered
    # before it was asked for, and the demo store. Never in the store's JSON.
    privacy_policy_version = db.Column(db.String(32), nullable=True)
    privacy_policy_accepted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    marketing_opt_in = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # When the owner closed the store for good with Delete My Data (DESIGN.md 3.7); NULL while it is open. Nobody signs
    # in to a closed store again, and only what the law needs kept is left of it (deletion/service.py).
    deleted_at = db.Column(db.DateTime(timezone=True), nullable=True)


# A delivery location belongs to one Sales Hub store at most, so no two stores receive the same deliveries. Profile has
# no location id: coalesce makes it 0, which no location has.
db.Index(
    "ux_stores_retailer_location",
    Store.retailer_id,
    db.func.coalesce(Store.retailer_location_id, 0),
    unique=True,
    postgresql_where=Store.retailer_location_type.is_not(None),
    sqlite_where=Store.retailer_location_type.is_not(None),
)
