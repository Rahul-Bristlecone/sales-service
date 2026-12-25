import re
from datetime import date, timedelta

from sqlalchemy import false, func, select

from sales_service.common.clock import store_day_start
from sales_service.common.errors import ApiError
from sales_service.common.queries import contains, find_in_store, page_rows
from sales_service.common.requests import paged, parse_id
from sales_service.extensions.database import db
from sales_service.invoices.models import Invoice, InvoiceLine
from sales_service.pricing import tax_summary

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def to_invoice(invoice: Invoice) -> dict:
    return {
        "id": str(invoice.id),
        "invoiceNumber": invoice.invoice_number,
        "createdAtUtc": invoice.created_at,
        "cashierName": invoice.cashier_name,
        "store": {
            "businessName": invoice.store_business_name,
            "gstNumber": invoice.store_gst_number or "",
            "address": invoice.store_address,
            "city": invoice.store_city,
            "state": invoice.store_state,
            "postalCode": invoice.store_postal_code,
            "phone": invoice.store_phone,
            "email": invoice.store_email,
            "receiptFooter": invoice.store_receipt_footer or "",
        },
        "customer": (
            {
                "name": invoice.customer_name,
                "phone": invoice.customer_phone,
                "gstNumber": invoice.customer_gst_number,
                "address": invoice.customer_address,
            }
            if invoice.customer_name is not None
            else None
        ),
        "lines": [
            {
                "name": line.name,
                "sku": line.sku,
                "hsnCode": line.hsn_code,
                "unit": line.unit,
                "quantity": line.quantity,
                "unitPrice": line.unit_price,
                "discountAmount": line.discount_amount,
                "gstRate": line.gst_rate,
                "taxableValue": line.taxable_value,
                "cgst": line.cgst,
                "sgst": line.sgst,
                "lineTotal": line.line_total,
            }
            for line in invoice.lines
        ],
        "subtotal": invoice.subtotal,
        "discountTotal": invoice.discount_total,
        "taxableTotal": invoice.taxable_total,
        "cgstTotal": invoice.cgst_total,
        "sgstTotal": invoice.sgst_total,
        "grandTotal": invoice.grand_total,
        "taxSummary": [
            {"gstRate": row.gst_rate, "taxableValue": row.taxable_value, "cgst": row.cgst, "sgst": row.sgst}
            for row in tax_summary(invoice.lines)
        ],
        "payments": [
            {"method": payment.method, "amount": payment.amount, "reference": payment.reference}
            for payment in invoice.payments
        ],
        "paidTotal": invoice.paid_total,
        "changeDue": invoice.change_due,
    }


def parse_day(value: str | None, name: str) -> date | None:
    """yyyy-MM-dd, or None when not given."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        if not _DATE.match(text):
            raise ValueError(text)
        return date.fromisoformat(text)
    except ValueError:
        raise ApiError(400, "Invalid filter", f"Enter the {name} date as yyyy-MM-dd.")


def list_invoices(
    store_id: int,
    page: int,
    page_size: int,
    search: str = "",
    from_day: date | None = None,
    to_day: date | None = None,
    customer_id_text: str | None = None,
) -> dict:
    """
    Newest first. search matches the invoice number or the customer's name or phone (as on the invoice); from and to
    are the store's local days (UTC+05:30), both included; customerId gives one customer's history.
    """
    item_count = (
        select(func.coalesce(func.sum(InvoiceLine.quantity), 0))
        .where(InvoiceLine.invoice_id == Invoice.id)
        .scalar_subquery()
    )
    # Only the columns InvoiceSummary shows: whole invoices would bring every copied store and customer detail
    # along, and their lines and payments in two more queries (the relationships load eagerly).
    query = select(
        Invoice.id,
        Invoice.invoice_number,
        Invoice.created_at,
        Invoice.customer_name,
        Invoice.grand_total,
        Invoice.cashier_name,
        item_count.label("item_count"),
    ).where(Invoice.store_id == store_id)
    if search:
        query = query.where(contains(search, Invoice.invoice_number, Invoice.customer_name, Invoice.customer_phone))
    # From 0001-01-01 or to 9999-12-31 leaves nothing out, and that end of the day range isn't an instant Python can
    # hold in UTC (an OverflowError, a 500): no bound then.
    if from_day is not None and from_day > date.min:
        query = query.where(Invoice.created_at >= store_day_start(from_day))
    if to_day is not None and to_day < date.max:
        query = query.where(Invoice.created_at < store_day_start(to_day + timedelta(days=1)))
    if customer_id_text is not None and customer_id_text.strip():
        # An ID that can't be one matches no invoices.
        customer_id = parse_id(customer_id_text)
        query = query.where(Invoice.customer_id == customer_id if customer_id else false())

    rows, total = page_rows(
        query.order_by(Invoice.created_at.desc(), Invoice.id.desc()),
        page, page_size, count_from=query.with_only_columns(Invoice.id),
    )
    items = [
        {
            "id": str(row.id),
            "invoiceNumber": row.invoice_number,
            "createdAtUtc": row.created_at,
            "customerName": row.customer_name,
            "itemCount": int(row.item_count or 0),
            "grandTotal": row.grand_total,
            "cashierName": row.cashier_name,
        }
        for row in rows
    ]
    return paged(items, page, page_size, total)


def get_invoice(store_id: int, invoice_id_text) -> dict:
    invoice = find_in_store(Invoice, store_id, invoice_id_text)
    if invoice is None:
        raise ApiError(404, "Invoice not found", "The invoice could not be found.")
    return to_invoice(invoice)
