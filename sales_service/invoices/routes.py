from flask import Blueprint, request
from flask_jwt_extended import current_user

from sales_service.auth.roles import signed_in
from sales_service.common.requests import page_args
from sales_service.invoices import service

bp = Blueprint("invoices", __name__)


@bp.get("/api/invoices")
@signed_in
def list_invoices():
    page, page_size = page_args(default_size=20)
    return service.list_invoices(
        current_user.store_id,
        page,
        page_size,
        search=(request.args.get("search") or "").strip(),
        from_day=service.parse_day(request.args.get("from"), "from"),
        to_day=service.parse_day(request.args.get("to"), "to"),
        customer_id_text=request.args.get("customerId"),
    )


@bp.get("/api/invoices/<invoice_id>")
@signed_in
def get_invoice(invoice_id):
    return service.get_invoice(current_user.store_id, invoice_id)
