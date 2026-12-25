"""
Delete My Data (DESIGN.md 3.7, 5.3): the store's owner deletes the store's account and data in the app, confirmed with
their own password. It happens at once, in one transaction, and can't be undone. Only the owner: a manager or cashier
is refused (403) before their password is looked at, and nothing changes.

The owner's deletion closes the store for good (stores.deleted_at). Every user of the store becomes a former user, so
nobody signs in to it again: each user's row stays, because the store's bills, stock movements, carts, tills and
purchases point at it, but nothing on it says who they were, nobody can sign in with it, and every session ends. The store's personal data, and the business data nobody else needs and no law requires,
are erased. What India's GST law requires to be kept (tax invoices and stock records, for several years) stays, with
the store's identity as the seller on it (code, business name, GSTIN, business address) and nothing else personal; no
one can read it through the API any more. The supplier's and the Retailer Portal's tables are only ever read.

Every change is a bulk UPDATE or DELETE ... WHERE, so a deletion runs the same statements however much the store holds:
nothing is read, changed or deleted row by row.
"""

from sqlalchemy import cast, delete, exists, literal, select, update
from werkzeug.security import check_password_hash

from sales_service.auth.models import FORMER_USER_NAME, FORMER_USER_PASSWORD_HASH, EmailCode, User
from sales_service.auth.roles import Role
from sales_service.carts.models import Cart, CartLine, CartStatus
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.customers.models import Customer
from sales_service.extensions.database import db
from sales_service.invoices.models import Invoice, InvoiceLine
from sales_service.products.models import Product, StockMovement
from sales_service.purchases.models import SupplierProductLink
from sales_service.stores.models import Store
from sales_service.tills.models import Till

TITLE = "Data not deleted"
OWNER_ONLY = "Only the owner can delete the store's data."
PASSWORD_REQUIRED = "Enter your password to delete your data."
WRONG_PASSWORD = "The password is incorrect."

# A customer a kept bill names keeps a row, so the bill's link to it holds, with nothing else on it.
FORMER_CUSTOMER_NAME = "Former customer"

# Emails no one can have (.invalid is reserved, RFC 2606), unique by id: the real ones are free to be used again.
_PLACEHOLDER_DOMAIN = "@deleted.invalid"


def require_owner(user: User) -> None:
    """403 for a manager or cashier: the route asks before reading the body."""
    if user.role != Role.OWNER:
        raise ApiError(403, TITLE, OWNER_ONLY)


def delete_my_data(user: User, body: dict) -> None:
    """
    POST api/auth/me/delete with { password }: the owner's own password; it closes the store. 403 for anyone else, 400
    when the password is missing, blank or not text, or wrong; either way nothing changes.
    """
    require_owner(user)
    password = body.get("password")
    if not isinstance(password, str) or not password.strip():
        raise ApiError(400, TITLE, PASSWORD_REQUIRED)
    if not check_password_hash(user.password_hash, password):
        raise ApiError(400, TITLE, WRONG_PASSWORD)

    _close_store(user.store_id)
    db.session.commit()


def store_placeholder_email(store_id: int) -> str:
    return f"deleted-{store_id}{_PLACEHOLDER_DOMAIN}"


def _run(statement) -> None:
    """A bulk statement. The session's objects aren't updated: the commit that follows expires them all anyway."""
    db.session.execute(statement, execution_options={"synchronize_session": False})


def _forget_users(*where) -> None:
    """
    The users become former users: "Former user", a placeholder email, a password and PIN nothing matches, no PIN
    lock or count, no last sign-in, deactivated, and every token they have refused from their next request on
    (token_version). Their emailed codes are deleted.
    """
    _run(
        update(User)
        .where(*where)
        .values(
            display_name=FORMER_USER_NAME,
            # deleted-user-{id}@deleted.invalid, from each row's own id.
            email=literal("deleted-user-") + cast(User.id, db.String) + literal(_PLACEHOLDER_DOMAIN),
            password_hash=FORMER_USER_PASSWORD_HASH,
            pin_hash=None,
            pin_failed_attempts=0,
            pin_locked_at=None,
            last_sign_in_at=None,
            is_active=False,
            token_version=User.token_version + 1,
        )
    )
    _run(delete(EmailCode).where(EmailCode.user_id.in_(select(User.id).where(*where))))


def _close_store(store_id: int) -> None:
    """
    The owner's deletion. In this order, so nothing a statement deletes is still pointed at: users and their codes,
    tills, carts, bills, customers, products, then the store row itself.
    """
    # Nobody signs in again: every user, owner included, becomes a former user.
    _forget_users(User.store_id == store_id)
    # Tills, and with them their keys: PIN sign-in ends on every PC.
    _run(delete(Till).where(Till.store_id == store_id))

    # Carts: those that didn't become a bill (Open, Held, Cancelled) go, with every cart's lines (a bill keeps its own
    # copy of its lines). A paid cart stays, because its bill points at it, without its label or customer. Checkout
    # completes the cart and writes its bill together, and a cart a till is paying for at this moment is locked: on
    # PostgreSQL this waits for it and then checks its status as committed, so a cart just paid for is kept, and the
    # statements below, each reading afresh, treat its bill like the others.
    store_carts = select(Cart.id).where(Cart.store_id == store_id)
    _run(delete(CartLine).where(CartLine.cart_id.in_(store_carts)))
    _run(delete(Cart).where(Cart.store_id == store_id, Cart.status != CartStatus.COMPLETED))
    _run(update(Cart).where(Cart.store_id == store_id).values(label=None, customer_id=None))

    # Bills are kept, as tax invoices. On them the store stays the seller by its business name, GSTIN and business
    # address; its phone, email and receipt footer go, and the cashier is a former user like everyone else.
    _run(
        update(Invoice)
        .where(Invoice.store_id == store_id)
        .values(cashier_name=FORMER_USER_NAME, store_phone="", store_email="", store_receipt_footer="")
    )

    # Customers: those no bill names go. Those a bill names keep a row, so the bill's link holds, with nothing on it:
    # the bill keeps its own copy of the name, phone, GSTIN and address it was issued with.
    _run(delete(Customer).where(Customer.store_id == store_id, ~exists().where(Invoice.customer_id == Customer.id)))
    _run(
        update(Customer)
        .where(Customer.store_id == store_id)
        .values(name=FORMER_CUSTOMER_NAME, phone=None, email=None, gst_number=None, address=None)
    )

    # Products: the suggestions for receiving go; products no stock movement or bill line refers to go; the rest stay,
    # deactivated, for the records that name them.
    _run(delete(SupplierProductLink).where(SupplierProductLink.store_id == store_id))
    _run(
        delete(Product).where(
            Product.store_id == store_id,
            ~exists().where(StockMovement.product_id == Product.id),
            ~exists().where(InvoiceLine.product_id == Product.id),
        )
    )
    _run(update(Product).where(Product.store_id == store_id).values(is_active=False))

    # The store: closed, its code, business name, GSTIN and business address kept as the seller on its records, the
    # rest erased. Its email is replaced, so it can register again. Unlinking frees its Retailer Portal delivery
    # location for another store; nothing is written to the Retailer Portal's tables.
    _run(
        update(Store)
        .where(Store.id == store_id)
        .values(
            deleted_at=utcnow(),
            contact_person="",
            phone="",
            email=store_placeholder_email(store_id),
            receipt_footer="",
            logo=None,
            logo_content_type=None,
            privacy_policy_version=None,
            privacy_policy_accepted_at=None,
            marketing_opt_in=False,
            retailer_id=None,
            retailer_code=None,
            retailer_business_name=None,
            retailer_linked_at=None,
            retailer_location_type=None,
            retailer_location_id=None,
            retailer_location_name=None,
        )
    )
