from flask import Blueprint
from flask_jwt_extended import current_user

from sales_service.auth.roles import manager_or_owner
from sales_service.common.requests import bool_arg, json_body
from sales_service.purchases import service

bp = Blueprint("purchases", __name__)


@bp.get("/api/purchase-invoices")
@manager_or_owner
def list_purchase_invoices():
    return service.list_purchase_invoices(current_user.store, received=bool_arg("received"))


@bp.get("/api/purchase-invoices/waiting-count")
@manager_or_owner
def waiting_count():
    return service.waiting_count(current_user.store)


@bp.get("/api/purchase-invoices/<supplier_invoice_id>")
@manager_or_owner
def get_purchase_invoice(supplier_invoice_id):
    return service.get_purchase_invoice(current_user.store, supplier_invoice_id)


@bp.post("/api/purchase-invoices/<supplier_invoice_id>/receive")
@manager_or_owner
def receive(supplier_invoice_id):
    return service.receive(current_user.store, current_user, supplier_invoice_id, json_body()), 201


@bp.post("/api/purchase-invoices/<supplier_invoice_id>/receive-all")
@manager_or_owner
def receive_all(supplier_invoice_id):
    return service.receive_all(current_user.store, current_user, supplier_invoice_id), 201


@bp.post("/api/purchase-invoices/<supplier_invoice_id>/lines/<line_id>/close")
@manager_or_owner
def close_line(supplier_invoice_id, line_id):
    return service.close_line(current_user.store, current_user, supplier_invoice_id, line_id, json_body())
