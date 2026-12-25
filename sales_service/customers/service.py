"""Customers (DESIGN.md 3.6). A customer's history is their invoices: GET api/invoices?customerId=."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from sales_service.auth.validation import check_email, check_gst_number, check_phone, read_text_fields
from sales_service.common.errors import ApiError
from sales_service.common.queries import contains, find_in_store, page_of
from sales_service.customers.models import Customer
from sales_service.extensions.database import commit_and_answer, db

_SAVE_FAILED = "Customer not saved"
_FIELDS = (
    ("name", "name", "Name", 120),
    ("phone", "phone", "Phone number", 20),
    ("email", "email", "Email", 254),
    ("gstNumber", "gst_number", "GST number", 15),
    ("address", "address", "Address", 500),
)


def to_customer(customer: Customer) -> dict:
    return {
        "id": str(customer.id),
        "name": customer.name,
        "phone": customer.phone,
        "email": customer.email,
        "gstNumber": customer.gst_number,
        "address": customer.address,
        "createdAtUtc": customer.created_at,
    }


def list_customers(store_id: int, page: int, page_size: int, search: str) -> dict:
    """By name. search matches name, phone or email, anywhere in them, in any case."""
    query = select(Customer).where(Customer.store_id == store_id)
    if search:
        query = query.where(contains(search, Customer.name, Customer.phone, Customer.email))
    return page_of(query, (func.lower(Customer.name), Customer.id), page, page_size, to_customer)


def require_customer(store_id: int, customer_id_text) -> Customer:
    customer = find_in_store(Customer, store_id, customer_id_text)
    if customer is None:
        raise ApiError(404, "Customer not found", "The customer could not be found.")
    return customer


def create_customer(store_id: int, body: dict) -> dict:
    values = _read(body)
    _check_phone_is_free(store_id, values["phone"])
    customer = Customer(store_id=store_id, **values)
    db.session.add(customer)
    return _save(customer, values["phone"])


def update_customer(store_id: int, customer_id_text, body: dict) -> dict:
    customer = require_customer(store_id, customer_id_text)
    values = _read(body)
    _check_phone_is_free(store_id, values["phone"], except_id=customer.id)
    for attribute, value in values.items():
        setattr(customer, attribute, value)
    return _save(customer, values["phone"])


def _read(body: dict) -> dict:
    """Name is required; the rest are optional and stored as NULL when empty."""
    values = read_text_fields(body, _FIELDS, _SAVE_FAILED, optional=("phone", "email", "gstNumber", "address"))
    if values["phone"]:
        check_phone(values["phone"], _SAVE_FAILED)
    if values["email"]:
        check_email(values["email"], _SAVE_FAILED)
    if values["gst_number"]:
        values["gst_number"] = check_gst_number(values["gst_number"], _SAVE_FAILED)
    return {attribute: value or None for attribute, value in values.items()}


def _duplicate_phone(phone: str) -> ApiError:
    return ApiError(409, _SAVE_FAILED, f"Another customer already has the phone number {phone}.")


def _check_phone_is_free(store_id: int, phone: str | None, except_id: int | None = None) -> None:
    if not phone:
        return
    query = select(Customer.id).where(Customer.store_id == store_id, Customer.phone == phone)
    if except_id is not None:
        query = query.where(Customer.id != except_id)
    if db.session.scalar(query.limit(1)) is not None:
        raise _duplicate_phone(phone)


def _save(customer: Customer, phone: str | None) -> dict:
    """
    Saves the customer and answers with it, built before the commit, which would otherwise make it be read back. A
    phone number another save took at the same moment is a 409, as when it was already taken.
    """
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise _duplicate_phone(phone or "")
    return commit_and_answer(lambda: to_customer(customer))
