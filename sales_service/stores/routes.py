from flask import Blueprint
from flask_jwt_extended import current_user

from sales_service.auth.roles import owner_only, signed_in
from sales_service.common.requests import json_body
from sales_service.stores import service

bp = Blueprint("stores", __name__)


@bp.get("/api/store")
@signed_in
def get_store():
    return service.to_store(current_user.store)


@bp.get("/api/store/logo")
@signed_in
def get_store_logo():
    """Any of the store's users: the app refreshes its copy of the logo after every sign-in."""
    return service.store_logo(current_user.store)


@bp.put("/api/store/logo")
@owner_only
def set_store_logo():
    """The owner replaces the logo on the Store page: the same rules as at registration."""
    service.set_store_logo(current_user.store, json_body())
    return "", 204


@bp.delete("/api/store/logo")
@owner_only
def remove_store_logo():
    service.remove_store_logo(current_user.store)
    return "", 204


@bp.put("/api/store")
@owner_only
def update_store():
    return service.update_store(current_user.store, json_body())


@bp.post("/api/store/retailer-link")
@owner_only
def link_retailer():
    return service.link_retailer(current_user.store, json_body())


@bp.delete("/api/store/retailer-link")
@owner_only
def unlink_retailer():
    return service.unlink_retailer(current_user.store)


@bp.get("/api/store/retailer-link/delivery-locations")
@owner_only
def list_delivery_locations():
    return service.list_delivery_locations(current_user.store)


@bp.put("/api/store/retailer-link/delivery-location")
@owner_only
def set_delivery_location():
    return service.set_delivery_location(current_user.store, json_body())
