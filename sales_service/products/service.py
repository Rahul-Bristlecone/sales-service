"""Products, search and stock (DESIGN.md 3.4). Every stock change goes through apply_movement."""

import re
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, lazyload

from sales_service.auth.models import User
from sales_service.auth.validation import read_text_fields
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.common.money import CENT, MAX_AMOUNT, parse_decimal, to_money
from sales_service.common.queries import contains, find_in_store, page_of
from sales_service.common.requests import bool_field, int_field, parse_id, text_field
from sales_service.extensions.database import commit_and_answer, db
from sales_service.products.models import MovementKind, Product, StockMovement

SAVE_FAILED = "Product not saved"
MAX_QUANTITY = 1_000_000
HSN_CODE = re.compile(r"^[0-9]{4,8}$")
BARCODE = re.compile(r"^\S+$")
# Any GST rate from 0 to 100% with up to 2 decimals (gst_rate is NUMERIC(5, 2)). There is no fixed list: slabs change
# (September 2025 removed 12% and 28% for most goods and added 40%); the client suggests 0, 5, 18 and 40.
MAX_GST_RATE = Decimal(100)
GST_RATE_MESSAGE = "Enter a GST rate from 0 to 100%."

_TEXT_FIELDS = (
    ("name", "name", "Product name", 200),
    ("sku", "sku", "SKU", 64),
    ("barcode", "barcode", "Barcode", 64),
    ("hsnCode", "hsn_code", "HSN code", 8),
    ("unit", "unit", "Unit", 16),
)


def to_product(product: Product) -> dict:
    return {
        "id": str(product.id),
        "name": product.name,
        "sku": product.sku,
        "barcode": product.barcode,
        "hsnCode": product.hsn_code or "",
        "gstRate": product.gst_rate,
        "sellingPrice": product.selling_price,
        "costPrice": product.cost_price,
        "unit": product.unit,
        "reorderLevel": product.reorder_level,
        "stockOnHand": product.stock_on_hand,
        "isLowStock": product.is_low_stock,
        "isActive": product.is_active,
        "updatedAtUtc": product.updated_at,
    }


def to_movement(movement: StockMovement) -> dict:
    return {
        "id": str(movement.id),
        "kind": movement.kind,
        "quantityChange": movement.quantity_change,
        "balanceAfter": movement.balance_after,
        "reference": movement.reference or "",
        "note": movement.note,
        "userName": movement.user.display_name if movement.user else None,
        "createdAtUtc": movement.created_at,
    }


def stock_message(product: Product) -> str:
    """The refusal when a sale wants more than is in stock (DESIGN.md 3.4)."""
    return f"Only {product.stock_on_hand} {product.unit} of {product.name} in stock."


def product_not_found() -> ApiError:
    return ApiError(404, "Product not found", "The product could not be found.")


def already_taken(title: str, field: str, value: str) -> ApiError:
    """409 for a SKU or barcode another product of the store has."""
    return ApiError(409, title, f"Another product already has the {field} {value}.")


# Reading and checking a product


def read_product(body: dict, title: str, *, with_cost: bool = True) -> dict:
    """Validated product fields as model attributes (the create and edit forms, and newProduct when receiving)."""
    values = read_text_fields(body, _TEXT_FIELDS, title, optional=("barcode", "hsnCode", "unit"))
    if values["barcode"] and not BARCODE.match(values["barcode"]):
        raise ApiError(400, title, "A barcode can't contain spaces.")
    values["barcode"] = values["barcode"] or None
    if values["hsn_code"] and not HSN_CODE.match(values["hsn_code"]):
        raise ApiError(400, title, "Enter an HSN code of 4 to 8 digits.")
    values["unit"] = values["unit"] or "pcs"

    values["gst_rate"] = read_gst_rate(body.get("gstRate"), title)

    selling_price = parse_decimal(body.get("sellingPrice"))
    # The upper limit first: rounding a price far beyond it (1e30) is a decimal error, not a number.
    if selling_price is None or selling_price > MAX_AMOUNT or to_money(selling_price) <= 0:
        raise ApiError(400, title, "Enter a selling price more than ₹0.")
    values["selling_price"] = to_money(selling_price)

    if with_cost:
        cost_price = body.get("costPrice")
        values["cost_price"] = None if cost_price is None else read_amount(cost_price, title, "The cost price")
    values["reorder_level"] = whole_number(body, "reorderLevel", "The reorder level", title)
    return values


def read_gst_rate(value, title: str) -> Decimal:
    """A GST rate from 0 to 100 with at most 2 decimals: 18, 0.25 and 12.5 are fine, 5.125 and 101 are not."""
    rate = parse_decimal(value)
    if rate is None or not 0 <= rate <= MAX_GST_RATE or rate != rate.quantize(CENT):
        raise ApiError(400, title, GST_RATE_MESSAGE)
    return rate.quantize(CENT)


def read_amount(value, title: str, label: str):
    amount = parse_decimal(value)
    if amount is None or amount < 0 or amount > MAX_AMOUNT:
        raise ApiError(400, title, f"{label} must be ₹0 or more.")
    return to_money(amount)


def whole_number(body: dict, name: str, label: str, title: str, default: int = 0) -> int:
    if body.get(name) is None:
        return default
    value = int_field(body, name)
    if value is None or not 0 <= value <= MAX_QUANTITY:
        raise ApiError(400, title, f"{label} must be a whole number, 0 or more.")
    return value


def read_quantity(value, title: str, detail: str = "Enter a quantity of 1 or more.", maximum: int = MAX_QUANTITY) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise ApiError(400, title, detail)
    return value


def check_unique(store_id: int, sku: str, barcode: str | None, title: str, except_id: int | None = None) -> None:
    """SKUs are unique per store in any case, barcodes exactly. Inactive products count."""
    others = select(Product.id).where(Product.store_id == store_id)
    if except_id is not None:
        others = others.where(Product.id != except_id)
    if db.session.scalar(others.where(func.lower(Product.sku) == sku.lower()).limit(1)) is not None:
        raise already_taken(title, "SKU", sku)
    if barcode and db.session.scalar(others.where(Product.barcode == barcode).limit(1)) is not None:
        raise already_taken(title, "barcode", barcode)


def commit_product_changes(title: str, flush_only: bool = False) -> None:
    """Commits (or only flushes); a clash on a unique SKU or barcode is a 409. Answers are built after a flush_only."""
    try:
        db.session.flush() if flush_only else db.session.commit()
    except IntegrityError:
        # Lost a race with another save of the same SKU or barcode.
        db.session.rollback()
        raise ApiError(409, title, "Another product already has that SKU or barcode.")


# Finding products


def require_product(store_id: int, product_id_text) -> Product:
    product = find_in_store(Product, store_id, product_id_text)
    if product is None:
        raise product_not_found()
    return product


def lock_products(store_id: int, product_ids) -> dict[int, Product]:
    """The store's products with these ids, locked until commit, in id order so two tills never deadlock."""
    ids = sorted(set(product_ids))
    if not ids:
        return {}
    products = db.session.scalars(
        select(Product)
        .where(Product.store_id == store_id, Product.id.in_(ids))
        .order_by(Product.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    return {product.id: product for product in products}


def list_products(store_id: int, page: int, page_size: int, search: str, low_stock: bool, include_inactive: bool) -> dict:
    """search: an exact barcode or SKU first, then names and SKUs containing it (any case); then by name."""
    query = select(Product).where(Product.store_id == store_id)
    if not include_inactive:
        query = query.where(Product.is_active.is_(True))
    if low_stock:
        query = query.where(Product.stock_on_hand <= Product.reorder_level)

    ordering = [func.lower(Product.name), Product.id]
    if search:
        exact = or_(Product.barcode == search, func.lower(Product.sku) == search.lower())
        query = query.where(or_(exact, contains(search, Product.name, Product.sku)))
        ordering.insert(0, case((exact, 0), else_=1))
    return page_of(query, ordering, page, page_size, to_product)


def lookup(store_id: int, code: str) -> dict:
    """The active product whose barcode, or else SKU (any case), is exactly the code: what a scanner types."""
    code = (code or "").strip()
    if not code:
        raise ApiError(400, "Product not found", "Enter a barcode or SKU.")
    by_barcode = Product.barcode == code
    product = db.session.scalars(
        select(Product)
        .where(
            Product.store_id == store_id,
            Product.is_active.is_(True),
            or_(by_barcode, func.lower(Product.sku) == code.lower()),
        )
        .order_by(case((by_barcode, 0), else_=1), Product.id)
        .limit(1)
    ).first()
    if product is None:
        raise ApiError(404, "Product not found", f"No product has the barcode or SKU {code}.")
    return to_product(product)


# Changing products and stock


def create_product(store_id: int, user: User, body: dict) -> dict:
    values = read_product(body, SAVE_FAILED)
    opening_stock = whole_number(body, "openingStock", "Opening stock", SAVE_FAILED)
    check_unique(store_id, values["sku"], values["barcode"], SAVE_FAILED)

    product = Product(store_id=store_id, stock_on_hand=0, is_active=True, **values)
    db.session.add(product)
    if opening_stock:
        commit_product_changes(SAVE_FAILED, flush_only=True)
        apply_movement(product, MovementKind.OPENING, opening_stock, user, reference="Opening stock")
    return _saved(product, SAVE_FAILED)


def update_product(store_id: int, product_id_text, body: dict) -> dict:
    """The same fields as create without openingStock (stock changes only by movements), plus isActive."""
    product = require_product(store_id, product_id_text)
    values = read_product(body, SAVE_FAILED)
    is_active = bool_field(body, "isActive", SAVE_FAILED)
    if is_active is not None:
        values["is_active"] = is_active
    check_unique(store_id, values["sku"], values["barcode"], SAVE_FAILED, except_id=product.id)

    for attribute, value in values.items():
        setattr(product, attribute, value)
    return _saved(product, SAVE_FAILED)


def _saved(product: Product, title: str) -> dict:
    """The product as saved, built before the commit, which would otherwise make it be read back."""
    commit_product_changes(title, flush_only=True)
    return commit_and_answer(lambda: to_product(product))


def apply_movement(product: Product, kind: str, change: int, user: User, reference: str = "", note: str | None = None):
    """Changes the product's stock and records the movement. The caller holds the product's row lock and commits."""
    product.stock_on_hand += change
    movement = StockMovement(
        store_id=product.store_id,
        product_id=product.id,
        kind=kind,
        quantity_change=change,
        balance_after=product.stock_on_hand,
        reference=reference or "",
        note=note or None,
        user_id=user.id,
    )
    db.session.add(movement)
    return movement


def adjust_stock(store_id: int, user: User, product_id_text, body: dict) -> dict:
    title = "Stock not adjusted"
    change = int_field(body, "quantityChange")
    if change is None or change == 0 or abs(change) > MAX_QUANTITY:
        raise ApiError(400, title, "Enter a quantity change other than 0.")
    reason = text_field(body, "reason")
    if not reason:
        raise ApiError(400, title, "Give a reason for the adjustment.")
    if len(reason) > 200:
        raise ApiError(400, title, "The reason must be 200 characters or fewer.")

    product_id = parse_id(product_id_text)
    product = lock_products(store_id, [product_id]).get(product_id) if product_id else None
    if product is None:
        raise product_not_found()
    if product.stock_on_hand + change < 0:
        raise ApiError(
            409,
            title,
            f"Stock can't go below zero: there are only {product.stock_on_hand} {product.unit} of {product.name} in stock.",
        )

    apply_movement(product, MovementKind.ADJUSTMENT, change, user, note=reason)
    return commit_and_answer(lambda: to_product(product))


def list_movements(store_id: int, product_id_text, page: int, page_size: int) -> dict:
    """Newest first."""
    product = require_product(store_id, product_id_text)
    query = (
        select(StockMovement)
        .where(StockMovement.product_id == product.id, StockMovement.store_id == store_id)
        # Each movement's user, for userName, without the user's store.
        .options(joinedload(StockMovement.user).options(lazyload(User.store)))
    )
    return page_of(query, (StockMovement.created_at.desc(), StockMovement.id.desc()), page, page_size, to_movement)


def receive_stock(store_id: int, user: User, body: dict) -> dict:
    """
    Stock received by hand: {reference, note, lines: [{productId, quantity, unitCost}]}. Each line adds a Received
    movement; a unitCost sets the product's cost price.
    """
    title = "Stock not received"
    reference = text_field(body, "reference")
    note = text_field(body, "note")
    if len(reference) > 64:
        raise ApiError(400, title, "The reference must be 64 characters or fewer.")
    if len(note) > 200:
        raise ApiError(400, title, "The note must be 200 characters or fewer.")
    entries = body.get("lines")
    if not isinstance(entries, list) or not entries:
        raise ApiError(400, title, "Add at least one product to receive.")

    lines = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ApiError(400, title, "Each line needs a product and a quantity.")
        quantity = read_quantity(entry.get("quantity"), title, "Enter a quantity of 1 or more for each product.")
        unit_cost = entry.get("unitCost")
        lines.append((parse_id(entry.get("productId")), quantity, None if unit_cost is None else read_amount(unit_cost, title, "The unit cost")))

    products = lock_products(store_id, [product_id for product_id, _, _ in lines if product_id])
    if any(product_id not in products for product_id, _, _ in lines):
        raise product_not_found()

    received = []
    for product_id, quantity, unit_cost in lines:
        product = products[product_id]
        apply_movement(product, MovementKind.RECEIVED, quantity, user, reference=reference, note=note)
        if unit_cost is not None:
            product.cost_price = unit_cost
        received.append((product, quantity))
    # Built before the commit, which would otherwise make every product be read back, one query each.
    return commit_and_answer(lambda: to_stock_receipt(reference, utcnow(), received))


def to_stock_receipt(reference: str, received_at, received) -> dict:
    """received: (product, quantity) pairs, in the order they were received."""
    return {
        "reference": reference,
        "receivedAtUtc": received_at,
        "lines": [
            {"productId": str(product.id), "productName": product.name, "quantity": quantity, "stockOnHand": product.stock_on_hand}
            for product, quantity in received
        ],
    }

