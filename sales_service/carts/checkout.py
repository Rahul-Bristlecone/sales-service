"""
Payment: a cart becomes an invoice (DESIGN.md 3.5). Everything here happens in one transaction, under row locks on the
cart, its products and the store, so two tills can't sell the same stock or take the same invoice number.
"""

from sales_service.auth.models import User
from sales_service.carts.models import CartStatus
from sales_service.carts.service import find_cart, price, require_open
from sales_service.common.errors import ApiError
from sales_service.common.money import MAX_AMOUNT, ZERO, format_rupees, parse_decimal, to_money
from sales_service.common.requests import parse_choice
from sales_service.extensions.database import commit_and_answer, db
from sales_service.invoices.models import Invoice, InvoiceLine, Payment, PaymentMethod
from sales_service.invoices.service import to_invoice
from sales_service.products.models import MovementKind
from sales_service.products.service import apply_movement, lock_products, stock_message
from sales_service.stores.service import lock_store

_TITLE = "Payment not taken"


def _read_payments(value) -> list[tuple[str, object, str | None]]:
    """[(method, amount, reference)]. Every amount is more than 0; method is Cash, Upi or Card in any case."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ApiError(400, _TITLE, "Send the payments as a list.")
    payments = []
    for entry in value:
        if not isinstance(entry, dict):
            raise ApiError(400, _TITLE, "Each payment needs a method and an amount.")
        method = parse_choice(entry.get("method"), PaymentMethod.ALL)
        if method is None:
            raise ApiError(400, _TITLE, "Choose Cash, UPI or Card for each payment.")
        amount = parse_decimal(entry.get("amount"))
        # The upper limit first: rounding an amount far beyond it (1e30) is a decimal error, not a number.
        if amount is None or amount > MAX_AMOUNT or to_money(amount) <= 0:
            raise ApiError(400, _TITLE, "Every payment must be more than ₹0.")
        reference = entry.get("reference")
        reference = reference.strip() if isinstance(reference, str) else ""
        if len(reference) > 100:
            raise ApiError(400, _TITLE, "A payment reference must be 100 characters or fewer.")
        payments.append((method, to_money(amount), reference or None))
    return payments


def checkout(store_id: int, user: User, cart_id_text, body: dict) -> dict:
    cart = find_cart(store_id, cart_id_text, for_update=True)
    require_open(cart, _TITLE)
    if not cart.lines:
        raise ApiError(409, _TITLE, "Add an item to the cart before taking payment.")
    payments = _read_payments(body.get("payments"))

    # Again under the row locks: another till may have sold the stock since the lines were added.
    products = lock_products(store_id, [line.product_id for line in cart.lines])
    for line in cart.lines:
        product = products[line.product_id]
        if not product.is_active:
            raise ApiError(409, _TITLE, f"{product.name} is no longer on sale. Remove it from the cart.")
        if line.quantity > product.stock_on_hand:
            raise ApiError(409, _TITLE, stock_message(product))

    priced = price(cart)
    grand_total = priced.grand_total
    card_and_upi = sum((amount for method, amount, _ in payments if method != PaymentMethod.CASH), ZERO)
    if card_and_upi > grand_total:
        raise ApiError(400, _TITLE, "Card and UPI payments can't be more than the amount due.")
    paid_total = sum((amount for _, amount, _ in payments), ZERO)
    if paid_total < grand_total:
        raise ApiError(400, _TITLE, f"The payments don't cover the total of ₹{format_rupees(grand_total)}.")

    store = lock_store(store_id)
    store.last_invoice_number += 1
    customer = cart.customer
    invoice = Invoice(
        store_id=store_id,
        invoice_number=f"INV-{store.last_invoice_number:06d}",
        cart_id=cart.id,
        customer_id=customer.id if customer else None,
        customer_name=customer.name if customer else None,
        customer_phone=customer.phone if customer else None,
        customer_gst_number=customer.gst_number if customer else None,
        customer_address=customer.address if customer else None,
        store_business_name=store.business_name,
        store_gst_number=store.gst_number,
        store_address=store.address,
        store_city=store.city,
        store_state=store.state,
        store_postal_code=store.postal_code,
        store_phone=store.phone,
        store_email=store.email,
        store_receipt_footer=store.receipt_footer or "",
        cashier_id=user.id,
        cashier_name=user.display_name,
        subtotal=priced.subtotal,
        discount_total=priced.discount_total,
        taxable_total=priced.taxable_total,
        cgst_total=priced.cgst_total,
        sgst_total=priced.sgst_total,
        grand_total=grand_total,
        paid_total=paid_total,
        # Only cash can exceed what is due (card and UPI can't), so the excess is cash to hand back.
        change_due=paid_total - grand_total,
    )
    for line, priced_line in zip(cart.lines, priced.lines):
        product = products[line.product_id]
        invoice.lines.append(
            InvoiceLine(
                product_id=product.id,
                name=product.name,
                sku=product.sku,
                hsn_code=product.hsn_code or "",
                unit=product.unit,
                quantity=line.quantity,
                unit_price=line.unit_price,
                discount_amount=priced_line.discount,
                gst_rate=priced_line.gst_rate,
                taxable_value=priced_line.taxable,
                cgst=priced_line.cgst,
                sgst=priced_line.sgst,
                line_total=priced_line.final,
            )
        )
    for method, amount, reference in payments:
        invoice.payments.append(Payment(method=method, amount=amount, reference=reference))
    db.session.add(invoice)

    for line in cart.lines:
        apply_movement(products[line.product_id], MovementKind.SALE, -line.quantity, user, reference=invoice.invoice_number)

    cart.status = CartStatus.COMPLETED
    cart.updated_by_id = user.id
    # The invoice as written, built before the commit: afterwards it, its lines and its payments would be read back.
    return commit_and_answer(lambda: to_invoice(invoice))
