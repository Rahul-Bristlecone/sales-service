from flask import Blueprint, request
from flask_jwt_extended import current_user

from sales_service.auth.roles import manager_or_owner, signed_in
from sales_service.common.requests import bool_arg, json_body, page_args
from sales_service.products import service

bp = Blueprint("products", __name__)


@bp.get("/api/products")
@signed_in
def list_products():
    page, page_size = page_args(default_size=20)
    return service.list_products(
        current_user.store_id,
        page,
        page_size,
        search=(request.args.get("search") or "").strip(),
        low_stock=bool_arg("lowStock"),
        include_inactive=bool_arg("includeInactive"),
    )


# Registered before /api/products/<product_id>; Werkzeug prefers the static route anyway.
@bp.get("/api/products/lookup")
@signed_in
def lookup():
    return service.lookup(current_user.store_id, request.args.get("code"))


@bp.get("/api/products/<product_id>")
@signed_in
def get_product(product_id):
    return service.to_product(service.require_product(current_user.store_id, product_id))


@bp.post("/api/products")
@manager_or_owner
def create_product():
    return service.create_product(current_user.store_id, current_user, json_body()), 201


@bp.put("/api/products/<product_id>")
@manager_or_owner
def update_product(product_id):
    return service.update_product(current_user.store_id, product_id, json_body())


@bp.post("/api/products/<product_id>/stock-adjustments")
@manager_or_owner
def adjust_stock(product_id):
    return service.adjust_stock(current_user.store_id, current_user, product_id, json_body())


@bp.get("/api/products/<product_id>/stock-movements")
@signed_in
def list_movements(product_id):
    page, page_size = page_args(default_size=20)
    return service.list_movements(current_user.store_id, product_id, page, page_size)


@bp.post("/api/stock-receipts")
@manager_or_owner
def receive_stock():
    return service.receive_stock(current_user.store_id, current_user, json_body()), 201
