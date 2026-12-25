from flask import Blueprint, request
from flask_jwt_extended import current_user

from sales_service.auth.roles import signed_in
from sales_service.carts import checkout as checkout_service
from sales_service.carts import service
from sales_service.common.requests import bool_arg, json_body, optional_json_body

bp = Blueprint("carts", __name__)


@bp.get("/api/carts")
@signed_in
def list_carts():
    return service.list_carts(current_user.store_id, current_user, request.args.get("status"), bool_arg("mine"))


@bp.post("/api/carts")
@signed_in
def create_cart():
    return service.create_cart(current_user.store_id, current_user, optional_json_body()), 201


@bp.get("/api/carts/<cart_id>")
@signed_in
def get_cart(cart_id):
    return service.to_cart(service.find_cart(current_user.store_id, cart_id))


@bp.delete("/api/carts/<cart_id>")
@signed_in
def cancel_cart(cart_id):
    service.cancel(current_user.store_id, current_user, cart_id)
    return "", 204


@bp.post("/api/carts/<cart_id>/lines")
@signed_in
def add_line(cart_id):
    return service.add_line(current_user.store_id, current_user, cart_id, json_body())


@bp.put("/api/carts/<cart_id>/lines/<line_id>")
@signed_in
def update_line(cart_id, line_id):
    return service.update_line(current_user.store_id, current_user, cart_id, line_id, json_body())


@bp.delete("/api/carts/<cart_id>/lines/<line_id>")
@signed_in
def remove_line(cart_id, line_id):
    return service.remove_line(current_user.store_id, current_user, cart_id, line_id)


@bp.put("/api/carts/<cart_id>/discount")
@signed_in
def set_bill_discount(cart_id):
    return service.set_bill_discount(current_user.store_id, current_user, cart_id, json_body())


@bp.put("/api/carts/<cart_id>/customer")
@signed_in
def set_customer(cart_id):
    return service.set_customer(current_user.store_id, current_user, cart_id, json_body())


@bp.post("/api/carts/<cart_id>/hold")
@signed_in
def hold(cart_id):
    return service.hold(current_user.store_id, current_user, cart_id, optional_json_body())


@bp.post("/api/carts/<cart_id>/resume")
@signed_in
def resume(cart_id):
    return service.resume(current_user.store_id, current_user, cart_id)


@bp.post("/api/carts/<cart_id>/checkout")
@signed_in
def checkout(cart_id):
    return checkout_service.checkout(current_user.store_id, current_user, cart_id, optional_json_body()), 201
