from flask import Blueprint, request
from flask_jwt_extended import current_user

from sales_service.auth.roles import signed_in
from sales_service.common.requests import json_body, page_args
from sales_service.customers import service

bp = Blueprint("customers", __name__)


@bp.get("/api/customers")
@signed_in
def list_customers():
    page, page_size = page_args(default_size=20)
    return service.list_customers(current_user.store_id, page, page_size, (request.args.get("search") or "").strip())


@bp.post("/api/customers")
@signed_in
def create_customer():
    return service.create_customer(current_user.store_id, json_body()), 201


@bp.get("/api/customers/<customer_id>")
@signed_in
def get_customer(customer_id):
    return service.to_customer(service.require_customer(current_user.store_id, customer_id))


@bp.put("/api/customers/<customer_id>")
@signed_in
def update_customer(customer_id):
    return service.update_customer(current_user.store_id, customer_id, json_body())
