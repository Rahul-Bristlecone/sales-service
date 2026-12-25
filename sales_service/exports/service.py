"""
Export My Data (DESIGN.md 3.7, 5.3): the store's data as plain tables, one per sheet, which the app writes into an
Excel workbook. Only the store's owner exports, any section; a manager or cashier is refused (403) whatever they ask
for, before the sections are read.

Each sheet is one query, and the Account sheet none (the user and the store are loaded with every request), so an
export runs the same statements however much the store holds. Every query names its columns and is scoped to the
user's store: no password or PIN hash, token version, till key, email code or logo bytes is ever read, let alone sent.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import aliased

from sales_service.auth.models import FORMER_USER_PASSWORD_HASH, User
from sales_service.auth.roles import Role
from sales_service.common.clock import as_utc
from sales_service.common.errors import ApiError
from sales_service.customers.models import Customer
from sales_service.extensions.database import db
from sales_service.invoices.models import Invoice, InvoiceLine, Payment, PaymentMethod
from sales_service.products.models import MovementKind, Product, StockMovement
from sales_service.purchases.models import CloseReason, PurchaseInvoiceStatus, ReceivedPurchaseInvoice, ReceivedPurchaseLine
from sales_service.supplier_tables import invoice_lines, invoices, suppliers

TITLE = "Export failed"
OWNER_ONLY = "Only the owner can export the store's data."

ACCOUNT = "account"
USERS = "users"
PRODUCTS = "products"
STOCK = "stock"
CUSTOMERS = "customers"
SALES = "sales"
PURCHASES = "purchases"
# Their sheets come in this order, whatever order they are asked for in.
SECTIONS = (ACCOUNT, USERS, PRODUCTS, STOCK, CUSTOMERS, SALES, PURCHASES)

# Enums as the app shows them.
_KINDS = {
    MovementKind.OPENING: "Opening stock",
    MovementKind.RECEIVED: "Received",
    MovementKind.RECEIVED_FROM_INVOICE: "Received from invoice",
    MovementKind.SALE: "Sale",
    MovementKind.ADJUSTMENT: "Adjustment",
}
_METHODS = {PaymentMethod.CASH: "Cash", PaymentMethod.UPI: "UPI", PaymentMethod.CARD: "Card"}
_STATUSES = {PurchaseInvoiceStatus.PARTLY_RECEIVED: "Partly received", PurchaseInvoiceStatus.RECEIVED: "Received"}
_CLOSE_REASONS = {
    CloseReason.SHORT_DELIVERED: "Short delivered",
    CloseReason.DAMAGED: "Damaged",
    CloseReason.RETURNED_TO_SUPPLIER: "Returned to supplier",
    CloseReason.OTHER: "Other",
}


def export(user: User, sections_text: str | None) -> dict:
    """
    GET api/auth/me/export?sections=: { sheets: [{ name, columns, rows }] } for the sections asked for, or for every
    section when none are. The owner only: anyone else is refused (403) before the sections are read; then unknown ids
    are refused (400).
    """
    if user.role != Role.OWNER:
        raise ApiError(403, TITLE, OWNER_ONLY)
    asked = parse_sections(sections_text) or set(SECTIONS)
    sheets = []
    for section in SECTIONS:
        if section in asked:
            sheets.extend(_BUILDERS[section](user))
    return {"sheets": sheets}


def parse_sections(text: str | None) -> set[str] | None:
    """The ids in a comma-separated list, spaces around them ignored, repeats allowed; None when it names none."""
    ids = [part.strip() for part in (text or "").split(",")]
    ids = [section for section in ids if section]
    for section in ids:
        if section not in SECTIONS:
            raise ApiError(400, TITLE, f"Unknown export section: {section}.")
    return set(ids) or None


# Cells: a string, a number or None (an empty cell)


def _sheet(name: str, columns: tuple[str, ...], rows) -> dict:
    return {"name": name, "columns": list(columns), "rows": [list(row) for row in rows]}


def _when(value: datetime | None) -> str | None:
    """YYYY-MM-DD HH:MM:SS in UTC; the column's name ends with (UTC)."""
    return as_utc(value).strftime("%Y-%m-%d %H:%M:%S") if value is not None else None


def _number(value):
    """Money, rates and quantities as JSON numbers: NUMERIC(12, 2) prints back exactly from a float."""
    return float(value) if isinstance(value, Decimal) else value


def _yes_no(value) -> str:
    return "Yes" if value else "No"


def _text(value: str | None) -> str | None:
    """Optional text: empty is no value, an empty cell."""
    return value or None


# The sheets of each section


def _account(user: User) -> list[dict]:
    """Field and value: the store, then the owner. No query of its own."""
    store = user.store
    rows = [
        ("Store code", store.store_code),
        ("Store name", store.business_name),
        ("Contact person", store.contact_person),
        ("Email", store.email),
        ("Phone", store.phone),
        ("Address", store.address),
        ("City", store.city),
        ("State", store.state),
        ("Country", store.country),
        ("Postal code", store.postal_code),
        ("GSTIN", _text(store.gst_number)),
        ("Receipt footer", _text(store.receipt_footer)),
        ("Cashier discount limit (%)", _number(store.cashier_max_discount_percent)),
        # Empty while the store isn't linked to its Retailer Portal account.
        ("Retailer Portal account", store.retailer_code),
        ("Retailer Portal business name", store.retailer_business_name),
        ("Retailer Portal linked (UTC)", _when(store.retailer_linked_at)),
        ("Delivery location", store.retailer_location_name),
        # From the content type: the logo's bytes are deferred and stay unread.
        ("Logo", _yes_no(store.logo_content_type is not None)),
        ("Registered (UTC)", _when(store.created_at)),
        ("Email verified (UTC)", _when(store.email_verified_at)),
        ("Privacy policy version", store.privacy_policy_version),
        ("Privacy policy accepted (UTC)", _when(store.privacy_policy_accepted_at)),
        ("Promotional offers", _yes_no(store.marketing_opt_in)),
        ("Your name", user.display_name),
        ("Your email", user.email),
        ("Your role", user.role),
    ]
    return [_sheet("Account", ("Field", "Value"), rows)]


def _users(user: User) -> list[dict]:
    """The owner first, then by name, as GET api/users lists them: without former users (Delete My Data)."""
    rows = db.session.execute(
        select(
            User.display_name,
            User.email,
            User.role,
            User.is_active,
            # Whether there is a PIN, worked out by the database: the hash is never read.
            and_(User.role == Role.CASHIER, User.pin_hash.is_not(None)).label("has_pin"),
            User.created_at,
            User.last_sign_in_at,
        )
        .where(User.store_id == user.store_id, User.password_hash != FORMER_USER_PASSWORD_HASH)
        .order_by(case((User.role == Role.OWNER, 0), else_=1), func.lower(User.display_name), User.id)
    )
    columns = ("Name", "Email", "Role", "Active", "Has a PIN", "Added (UTC)", "Last signed in (UTC)")
    return [
        _sheet(
            "Users",
            columns,
            (
                (
                    row.display_name,
                    row.email,
                    row.role,
                    _yes_no(row.is_active),
                    _yes_no(row.has_pin),
                    _when(row.created_at),
                    _when(row.last_sign_in_at),
                )
                for row in rows
            ),
        )
    ]


def _products(user: User) -> list[dict]:
    """Inactive ones too; by name, as the product list shows them."""
    rows = db.session.execute(
        select(
            Product.sku,
            Product.barcode,
            Product.name,
            Product.hsn_code,
            Product.gst_rate,
            Product.selling_price,
            Product.cost_price,
            Product.unit,
            Product.stock_on_hand,
            Product.reorder_level,
            Product.is_active,
            Product.created_at,
            Product.updated_at,
        )
        .where(Product.store_id == user.store_id)
        .order_by(func.lower(Product.name), Product.id)
    )
    columns = (
        "SKU",
        "Barcode",
        "Name",
        "HSN code",
        "GST rate (%)",
        "Selling price (incl. GST)",
        "Cost price",
        "Unit",
        "Stock on hand",
        "Reorder level",
        "Low stock",
        "Active",
        "Added (UTC)",
        "Updated (UTC)",
    )
    return [
        _sheet(
            "Products",
            columns,
            (
                (
                    row.sku,
                    _text(row.barcode),
                    row.name,
                    _text(row.hsn_code),
                    _number(row.gst_rate),
                    _number(row.selling_price),
                    _number(row.cost_price),
                    row.unit,
                    row.stock_on_hand,
                    row.reorder_level,
                    _yes_no(row.stock_on_hand <= row.reorder_level),
                    _yes_no(row.is_active),
                    _when(row.created_at),
                    _when(row.updated_at),
                )
                for row in rows
            ),
        )
    ]


def _stock(user: User) -> list[dict]:
    """Every product's movements together, oldest first, each with its product and who made it."""
    rows = db.session.execute(
        select(
            Product.name,
            Product.sku,
            StockMovement.kind,
            StockMovement.quantity_change,
            StockMovement.balance_after,
            StockMovement.reference,
            StockMovement.note,
            User.display_name,
            StockMovement.created_at,
        )
        .select_from(StockMovement)
        .join(Product, Product.id == StockMovement.product_id)
        .join(User, User.id == StockMovement.user_id)
        .where(StockMovement.store_id == user.store_id)
        .order_by(StockMovement.created_at, StockMovement.id)
    )
    columns = ("Product", "SKU", "Kind", "Quantity change", "Balance after", "Reference", "Note", "User", "When (UTC)")
    return [
        _sheet(
            "Stock movements",
            columns,
            (
                (
                    row.name,
                    row.sku,
                    _KINDS.get(row.kind, row.kind),
                    row.quantity_change,
                    row.balance_after,
                    _text(row.reference),
                    _text(row.note),
                    row.display_name,
                    _when(row.created_at),
                )
                for row in rows
            ),
        )
    ]


def _customers(user: User) -> list[dict]:
    """By name, as the customer list shows them."""
    rows = db.session.execute(
        select(Customer.name, Customer.phone, Customer.email, Customer.gst_number, Customer.address, Customer.created_at)
        .where(Customer.store_id == user.store_id)
        .order_by(func.lower(Customer.name), Customer.id)
    )
    columns = ("Name", "Phone", "Email", "GSTIN", "Address", "Added (UTC)")
    return [
        _sheet(
            "Customers",
            columns,
            ((row.name, row.phone, row.email, row.gst_number, row.address, _when(row.created_at)) for row in rows),
        )
    ]


def _sales(user: User) -> list[dict]:
    """
    Sales: one row per invoice, oldest first, as it was issued (the invoice's own copies of the customer and
    cashier). Sale lines and Payments: theirs, in the same order, each with its invoice number.
    """
    store_id = user.store_id
    item_count = (
        select(func.coalesce(func.sum(InvoiceLine.quantity), 0)).where(InvoiceLine.invoice_id == Invoice.id).scalar_subquery()
    )
    invoice_rows = db.session.execute(
        select(
            Invoice.invoice_number,
            Invoice.created_at,
            Invoice.cashier_name,
            Invoice.customer_name,
            Invoice.customer_phone,
            Invoice.customer_gst_number,
            Invoice.customer_address,
            item_count.label("item_count"),
            Invoice.subtotal,
            Invoice.discount_total,
            Invoice.taxable_total,
            Invoice.cgst_total,
            Invoice.sgst_total,
            Invoice.grand_total,
            Invoice.paid_total,
            Invoice.change_due,
        )
        .where(Invoice.store_id == store_id)
        .order_by(Invoice.created_at, Invoice.id)
    )
    sales = _sheet(
        "Sales",
        (
            "Invoice number",
            "Date (UTC)",
            "Cashier",
            "Customer",
            "Customer phone",
            "Customer GSTIN",
            "Customer address",
            "Items",
            "Subtotal",
            "Discount",
            "Taxable value",
            "CGST",
            "SGST",
            "Grand total",
            "Paid",
            "Change",
        ),
        (
            (
                row.invoice_number,
                _when(row.created_at),
                row.cashier_name,
                row.customer_name,
                row.customer_phone,
                row.customer_gst_number,
                row.customer_address,
                int(row.item_count or 0),
                _number(row.subtotal),
                _number(row.discount_total),
                _number(row.taxable_total),
                _number(row.cgst_total),
                _number(row.sgst_total),
                _number(row.grand_total),
                _number(row.paid_total),
                _number(row.change_due),
            )
            for row in invoice_rows
        ),
    )

    line_rows = db.session.execute(
        select(
            Invoice.invoice_number,
            InvoiceLine.name,
            InvoiceLine.sku,
            InvoiceLine.hsn_code,
            InvoiceLine.unit,
            InvoiceLine.quantity,
            InvoiceLine.unit_price,
            InvoiceLine.discount_amount,
            InvoiceLine.gst_rate,
            InvoiceLine.taxable_value,
            InvoiceLine.cgst,
            InvoiceLine.sgst,
            InvoiceLine.line_total,
        )
        .select_from(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .where(Invoice.store_id == store_id)
        .order_by(Invoice.created_at, Invoice.id, InvoiceLine.id)
    )
    lines = _sheet(
        "Sale lines",
        (
            "Invoice number",
            "Product",
            "SKU",
            "HSN code",
            "Unit",
            "Quantity",
            "Unit price",
            "Discount",
            "GST rate (%)",
            "Taxable value",
            "CGST",
            "SGST",
            "Line total",
        ),
        (
            (
                row.invoice_number,
                row.name,
                row.sku,
                _text(row.hsn_code),
                row.unit,
                row.quantity,
                _number(row.unit_price),
                _number(row.discount_amount),
                _number(row.gst_rate),
                _number(row.taxable_value),
                _number(row.cgst),
                _number(row.sgst),
                _number(row.line_total),
            )
            for row in line_rows
        ),
    )

    payment_rows = db.session.execute(
        select(Invoice.invoice_number, Payment.method, Payment.amount, Payment.reference)
        .select_from(Payment)
        .join(Invoice, Invoice.id == Payment.invoice_id)
        .where(Invoice.store_id == store_id)
        .order_by(Invoice.created_at, Invoice.id, Payment.id)
    )
    payments = _sheet(
        "Payments",
        ("Invoice number", "Method", "Amount", "Reference"),
        (
            (row.invoice_number, _METHODS.get(row.method, row.method), _number(row.amount), _text(row.reference))
            for row in payment_rows
        ),
    )
    return [sales, lines, payments]


def _purchases(user: User) -> list[dict]:
    """
    Purchases: the supplier invoices this store has received from, in part or in full, oldest first, with what the
    supplier's tables say about them (only the granted columns: supplier_tables.py). Purchase lines: every line of
    those invoices that was invoiced at more than 0, as the app lists them, with what was received and closed.
    """
    store_id = user.store_id
    claim = ReceivedPurchaseInvoice
    invoice_rows = db.session.execute(
        select(
            claim.invoice_number,
            suppliers.c.company_name,
            invoices.c.invoice_date,
            invoices.c.grand_total,
            claim.status,
            claim.received_at,
            User.display_name,
            claim.completed_at,
        )
        .select_from(claim)
        .outerjoin(invoices, invoices.c.id == claim.supplier_invoice_id)
        .outerjoin(suppliers, suppliers.c.id == invoices.c.supplier_id)
        .join(User, User.id == claim.user_id)
        .where(claim.store_id == store_id)
        .order_by(claim.received_at, claim.id)
    )
    purchases = _sheet(
        "Purchases",
        (
            "Invoice number",
            "Supplier",
            "Invoice date (UTC)",
            "Grand total",
            "Status",
            "Receiving started (UTC)",
            "Started by",
            "Receiving finished (UTC)",
        ),
        (
            (
                row.invoice_number,
                row.company_name,
                _when(row.invoice_date),
                _number(row.grand_total),
                _STATUSES.get(row.status, row.status),
                _when(row.received_at),
                row.display_name,
                _when(row.completed_at),
            )
            for row in invoice_rows
        ),
    )

    progress = ReceivedPurchaseLine
    closed_by = aliased(User)
    line_rows = db.session.execute(
        select(
            claim.invoice_number,
            claim.status,
            invoice_lines.c.product_code,
            invoice_lines.c.product_name,
            invoice_lines.c.invoiced_quantity,
            invoice_lines.c.unit_price,
            progress.received_quantity,
            progress.closed_quantity,
            progress.close_reason,
            progress.close_note,
            closed_by.display_name.label("closed_by"),
            progress.closed_at,
        )
        .select_from(claim)
        .join(invoice_lines, and_(invoice_lines.c.invoice_id == claim.supplier_invoice_id, invoice_lines.c.invoiced_quantity > 0))
        .outerjoin(progress, and_(progress.received_invoice_id == claim.id, progress.supplier_line_id == invoice_lines.c.id))
        .outerjoin(closed_by, closed_by.id == progress.closed_by_id)
        .where(claim.store_id == store_id)
        .order_by(claim.received_at, claim.id, invoice_lines.c.id)
    )
    lines = _sheet(
        "Purchase lines",
        (
            "Invoice number",
            "Product code",
            "Product",
            "Quantity invoiced",
            "Unit price (before tax)",
            "Quantity received",
            "Quantity closed",
            "Left to receive",
            "Close reason",
            "Close note",
            "Closed by",
            "Closed (UTC)",
        ),
        (
            (
                row.invoice_number,
                row.product_code,
                row.product_name,
                row.invoiced_quantity,
                _number(row.unit_price),
                # Empty for invoices received in one go before migration 0003, which recorded no line quantities.
                row.received_quantity,
                row.closed_quantity,
                _left_to_receive(row),
                _CLOSE_REASONS.get(row.close_reason, row.close_reason),
                row.close_note,
                row.closed_by,
                _when(row.closed_at),
            )
            for row in line_rows
        ),
    )
    return [purchases, lines]


def _left_to_receive(row) -> int:
    """As the app shows it (purchases/service.py _to_receive): nothing once the invoice is Received."""
    if row.status == PurchaseInvoiceStatus.RECEIVED:
        return 0
    return max(0, row.invoiced_quantity - (row.received_quantity or 0) - (row.closed_quantity or 0))


_BUILDERS = {
    ACCOUNT: _account,
    USERS: _users,
    PRODUCTS: _products,
    STOCK: _stock,
    CUSTOMERS: _customers,
    SALES: _sales,
    PURCHASES: _purchases,
}
