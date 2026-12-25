"""Point-of-sale carts: lines, discounts, hold/resume/cancel (DESIGN.md 3.2 and 3.3). Checkout is in checkout.py."""

from decimal import ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import joinedload, lazyload

from sales_service.auth.models import User
from sales_service.auth.roles import Role
from sales_service.carts.models import Cart, CartLine, CartStatus
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.common.money import CENT, MAX_AMOUNT, format_number, parse_decimal
from sales_service.common.requests import parse_choice, parse_id, text_field
from sales_service.customers.service import require_customer, to_customer
from sales_service.extensions.database import commit_and_answer, db
from sales_service.pricing import AMOUNT, DISCOUNT_TYPES, PERCENT, Discount, LineInput, PricedCart, price_cart, within_discount_limit
from sales_service.products.service import read_quantity, require_product, stock_message

# Why a cart that isn't Open can't change (DESIGN.md 5.3, wording of common refusals).
NOT_OPEN = {
    CartStatus.HELD: "This cart is held. Resume it to change it.",
    CartStatus.COMPLETED: "This sale is already complete.",
    CartStatus.CANCELLED: "This cart was cancelled.",
}
_CHANGE_FAILED = "Cart not changed"
_DISCOUNT_SHAPE = "A discount needs a type, Percent or Amount, and a value."
# GET api/carts lists at most this many carts, newest first.
LIST_LIMIT = 100
# Reading carts: their users come for their display names, without the store each user otherwise brings along (the
# store's own, already loaded with the signed-in user). The list shows only who started each cart.
_USERS_WITHOUT_STORES = (
    joinedload(Cart.created_by).options(lazyload(User.store)),
    joinedload(Cart.updated_by).options(lazyload(User.store)),
)
_LIST_USERS = (joinedload(Cart.created_by).options(lazyload(User.store)), lazyload(Cart.updated_by))


# Pricing and JSON


def _discount(discount_type, value) -> Discount | None:
    return Discount(discount_type, value) if discount_type and value is not None else None


def line_discount(line: CartLine) -> Discount | None:
    return _discount(line.discount_type, line.discount_value)


def bill_discount(cart: Cart) -> Discount | None:
    return _discount(cart.bill_discount_type, cart.bill_discount_value)


def price(cart: Cart) -> PricedCart:
    """The cart priced by the rules in 3.1, at each line's unit price and its product's current GST rate."""
    lines = [LineInput(line.unit_price, line.quantity, line.product.gst_rate, line_discount(line)) for line in cart.lines]
    return price_cart(lines, bill_discount(cart))


def to_discount(discount: Discount | None) -> dict | None:
    return {"type": discount.type, "value": discount.value} if discount else None


def to_cart(cart: Cart) -> dict:
    priced = price(cart)
    return {
        "id": str(cart.id),
        "status": cart.status,
        "label": cart.label,
        "customer": to_customer(cart.customer) if cart.customer else None,
        "lines": [
            {
                "id": str(line.id),
                "productId": str(line.product_id),
                "name": line.product.name,
                "sku": line.product.sku,
                "barcode": line.product.barcode,
                "unit": line.product.unit,
                "unitPrice": line.unit_price,
                "quantity": line.quantity,
                "gstRate": line.product.gst_rate,
                "discount": to_discount(line_discount(line)),
                # The line's own discount; its share of the bill discount is only on the invoice.
                "discountAmount": priced_line.line_discount,
                # Net: after the line discount, before the bill discount.
                "lineTotal": priced_line.net,
                "stockOnHand": line.product.stock_on_hand,
            }
            for line, priced_line in zip(cart.lines, priced.lines)
        ],
        "billDiscount": to_discount(bill_discount(cart)),
        "totals": {
            "itemCount": priced.item_count,
            "subtotal": priced.subtotal,
            "lineDiscountTotal": priced.line_discount_total,
            "billDiscountAmount": priced.bill_discount_amount,
            "discountTotal": priced.discount_total,
            "taxableTotal": priced.taxable_total,
            "cgstTotal": priced.cgst_total,
            "sgstTotal": priced.sgst_total,
            "grandTotal": priced.grand_total,
        },
        "createdBy": cart.created_by.display_name,
        "updatedBy": cart.updated_by.display_name,
        "heldAtUtc": cart.held_at,
        "createdAtUtc": cart.created_at,
        "updatedAtUtc": cart.updated_at,
    }


def to_cart_summary(cart: Cart) -> dict:
    priced = price(cart)
    return {
        "id": str(cart.id),
        "status": cart.status,
        "label": cart.label,
        "customerName": cart.customer.name if cart.customer else None,
        "itemCount": priced.item_count,
        "grandTotal": priced.grand_total,
        "createdBy": cart.created_by.display_name,
        "heldAtUtc": cart.held_at,
        "updatedAtUtc": cart.updated_at,
    }


# Finding carts


def list_carts(store_id: int, user: User, status_text: str | None, mine: bool) -> list[dict]:
    """
    The store's carts, most recently changed first. status filters (Open, Held, Completed, Cancelled; without it,
    Open and Held). mine=true keeps the carts the caller worked on last: the Sell page resumes the latest of those.
    """
    status = parse_choice(status_text, CartStatus.ALL)
    statuses = (status,) if status else (CartStatus.OPEN, CartStatus.HELD)
    query = select(Cart).where(Cart.store_id == store_id, Cart.status.in_(statuses)).options(*_LIST_USERS)
    if mine:
        query = query.where(Cart.updated_by_id == user.id)
    carts = db.session.scalars(query.order_by(Cart.updated_at.desc(), Cart.id.desc()).limit(LIST_LIMIT)).unique().all()
    return [to_cart_summary(cart) for cart in carts]


def find_cart(store_id: int, cart_id_text, for_update: bool = False) -> Cart:
    """The store's cart, or 404. for_update locks it until commit, so two tills can't change it at once."""
    cart_id = parse_id(cart_id_text)
    query = (
        select(Cart)
        .where(Cart.id == cart_id, Cart.store_id == store_id)
        # The lines and their products in the same query, in position order, rather than in a second one: every
        # request about a cart needs them.
        .options(joinedload(Cart.lines).joinedload(CartLine.product))
    )
    if for_update:
        # OF carts: the eager joins (customer, lines, users) are outer joins, which PostgreSQL can't lock. Here the
        # users keep their store join: populate_existing reloads every joined row, the signed-in user's too, and would
        # otherwise leave that user's store unloaded, costing a query when the cashier discount check reads it.
        query = query.with_for_update(of=Cart).execution_options(populate_existing=True)
    else:
        query = query.options(*_USERS_WITHOUT_STORES)
    cart = db.session.scalars(query).unique().first() if cart_id else None
    if cart is None:
        raise ApiError(404, "Cart not found", "The cart could not be found.")
    return cart


def require_open(cart: Cart, title: str = _CHANGE_FAILED) -> None:
    if cart.status != CartStatus.OPEN:
        raise ApiError(409, title, NOT_OPEN[cart.status])


def _require_line(cart: Cart, line_id_text) -> CartLine:
    line_id = parse_id(line_id_text)
    line = next((line for line in cart.lines if line.id == line_id), None) if line_id else None
    if line is None:
        raise ApiError(404, "Line not found", "That item is no longer in the cart.")
    return line


def _touch(cart: Cart, user: User) -> None:
    # The relationship, not just the id, so the answer built before the commit names this user.
    cart.updated_by = user
    cart.updated_at = utcnow()


def _commit_and_return(cart: Cart) -> dict:
    """The cart as saved, built before the commit: afterwards it and its lines would be read back again."""
    return commit_and_answer(lambda: to_cart(cart))


# Discounts


def read_discount(value, title: str = _CHANGE_FAILED) -> Discount | None:
    """{type: Percent | Amount, value} or null. Percent is 0-100; Amount is 0 or more."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ApiError(400, title, _DISCOUNT_SHAPE)
    discount_type = parse_choice(value.get("type"), DISCOUNT_TYPES)
    amount = parse_decimal(value.get("value"))
    if discount_type is None or amount is None:
        raise ApiError(400, title, _DISCOUNT_SHAPE)
    if discount_type == PERCENT and not 0 <= amount <= 100:
        raise ApiError(400, title, "A percentage discount must be between 0 and 100.")
    if discount_type == AMOUNT and amount < 0:
        raise ApiError(400, title, "A discount amount can't be negative.")
    if discount_type == AMOUNT and amount > MAX_AMOUNT:
        raise ApiError(400, title, "The discount amount is too large.")
    return Discount(discount_type, amount.quantize(CENT, rounding=ROUND_HALF_UP))


def _check_cashier_limit(user: User, cart: Cart) -> None:
    """After a cashier sets or changes a discount, the cart's discounts must stay within the store's limit (3.2)."""
    if user.role != Role.CASHIER:
        return
    limit = user.store.cashier_max_discount_percent
    priced = price(cart)
    if not within_discount_limit(priced.subtotal, priced.discount_total, limit):
        raise ApiError(403, "Discount not allowed", f"Discounts over {format_number(limit)}% need a manager or the owner.")


# Changing a cart


def create_cart(store_id: int, user: User, body: dict) -> dict:
    customer_id = body.get("customerId")
    customer = require_customer(store_id, customer_id) if customer_id is not None else None
    # Relationships rather than ids, and no lines yet, so the answer needs nothing read back.
    cart = Cart(store_id=store_id, status=CartStatus.OPEN, customer=customer, created_by=user, updated_by=user, lines=[])
    db.session.add(cart)
    return _commit_and_return(cart)


def add_line(store_id: int, user: User, cart_id_text, body: dict) -> dict:
    """Adds the product, or adds to its line if it's already in the cart. The line keeps today's selling price."""
    title = "Item not added"
    cart = find_cart(store_id, cart_id_text, for_update=True)
    require_open(cart, title)
    quantity = 1 if body.get("quantity") is None else read_quantity(body.get("quantity"), title)
    product = require_product(store_id, body.get("productId"))
    if not product.is_active:
        raise ApiError(409, title, f"{product.name} is no longer on sale.")

    line = next((line for line in cart.lines if line.product_id == product.id), None)
    new_quantity = (line.quantity if line else 0) + quantity
    if new_quantity > product.stock_on_hand:
        raise ApiError(409, title, stock_message(product))
    if line is None:
        position = max((line.position for line in cart.lines), default=0) + 1
        cart.lines.append(CartLine(product=product, quantity=new_quantity, unit_price=product.selling_price, position=position))
    else:
        line.quantity = new_quantity
    _touch(cart, user)
    return _commit_and_return(cart)


def update_line(store_id: int, user: User, cart_id_text, line_id_text, body: dict) -> dict:
    """{quantity, discount}. A field left out keeps its value; discount null removes the line's discount."""
    cart = find_cart(store_id, cart_id_text, for_update=True)
    require_open(cart)
    line = _require_line(cart, line_id_text)

    if "quantity" in body:
        quantity = read_quantity(body.get("quantity"), _CHANGE_FAILED)
        # Taking items off is always allowed; adding more needs the product on sale and in stock.
        if quantity > line.quantity:
            if not line.product.is_active:
                raise ApiError(409, _CHANGE_FAILED, f"{line.product.name} is no longer on sale.")
            if quantity > line.product.stock_on_hand:
                raise ApiError(409, _CHANGE_FAILED, stock_message(line.product))
        line.quantity = quantity

    discount_changed = False
    if "discount" in body:
        discount = read_discount(body.get("discount"))
        discount_changed = discount is not None and discount != line_discount(line)
        line.discount_type = discount.type if discount else None
        line.discount_value = discount.value if discount else None

    _touch(cart, user)
    if discount_changed:
        _check_cashier_limit(user, cart)
    return _commit_and_return(cart)


def remove_line(store_id: int, user: User, cart_id_text, line_id_text) -> dict:
    cart = find_cart(store_id, cart_id_text, for_update=True)
    require_open(cart)
    cart.lines.remove(_require_line(cart, line_id_text))
    _touch(cart, user)
    return _commit_and_return(cart)


def set_bill_discount(store_id: int, user: User, cart_id_text, body: dict) -> dict:
    """{discount: Discount | null}: the discount on the whole bill."""
    cart = find_cart(store_id, cart_id_text, for_update=True)
    require_open(cart)
    discount = read_discount(body.get("discount"))
    changed = discount is not None and discount != bill_discount(cart)
    cart.bill_discount_type = discount.type if discount else None
    cart.bill_discount_value = discount.value if discount else None
    _touch(cart, user)
    if changed:
        _check_cashier_limit(user, cart)
    return _commit_and_return(cart)


def set_customer(store_id: int, user: User, cart_id_text, body: dict) -> dict:
    """{customerId}; null makes the sale a walk-in."""
    cart = find_cart(store_id, cart_id_text, for_update=True)
    require_open(cart)
    customer_id = body.get("customerId")
    cart.customer = require_customer(store_id, customer_id) if customer_id is not None else None
    _touch(cart, user)
    return _commit_and_return(cart)


def hold(store_id: int, user: User, cart_id_text, body: dict) -> dict:
    """Parks an Open cart with at least one line, with an optional label for the held list."""
    title = "Cart not held"
    cart = find_cart(store_id, cart_id_text, for_update=True)
    if cart.status == CartStatus.HELD:
        raise ApiError(409, title, "This cart is already held.")
    require_open(cart, title)
    if not cart.lines:
        raise ApiError(409, title, "Add an item to the cart before holding it.")
    if "label" in body:
        label = text_field(body, "label")
        if len(label) > 100:
            raise ApiError(400, title, "The label must be 100 characters or fewer.")
        cart.label = label or None

    cart.status = CartStatus.HELD
    cart.held_at = utcnow()
    _touch(cart, user)
    return _commit_and_return(cart)


def resume(store_id: int, user: User, cart_id_text) -> dict:
    """A held cart becomes Open again, at this user's till. Two tills resuming it at once: the second gets a 409."""
    title = "Cart not resumed"
    cart = find_cart(store_id, cart_id_text, for_update=True)
    if cart.status == CartStatus.OPEN:
        raise ApiError(409, title, "This cart is already open.")
    if cart.status != CartStatus.HELD:
        raise ApiError(409, title, NOT_OPEN[cart.status])

    cart.status = CartStatus.OPEN
    cart.held_at = None
    _touch(cart, user)
    return _commit_and_return(cart)


def cancel(store_id: int, user: User, cart_id_text) -> None:
    """An Open or Held cart becomes Cancelled. Completed and Cancelled carts can't change."""
    title = "Cart not cancelled"
    cart = find_cart(store_id, cart_id_text, for_update=True)
    if cart.status not in (CartStatus.OPEN, CartStatus.HELD):
        raise ApiError(409, title, NOT_OPEN[cart.status])
    cart.status = CartStatus.CANCELLED
    _touch(cart, user)
    db.session.commit()
