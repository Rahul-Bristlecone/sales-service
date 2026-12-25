from flask import Blueprint
from flask_jwt_extended import current_user

from sales_service.auth.roles import owner_only
from sales_service.common.requests import json_body
from sales_service.users import service

bp = Blueprint("users", __name__)


@bp.get("/api/users")
@owner_only
def list_users():
    return service.list_users(current_user.store_id)


@bp.post("/api/users")
@owner_only
def create_user():
    return service.create_user(current_user.store_id, json_body()), 201


@bp.put("/api/users/<user_id>")
@owner_only
def update_user(user_id):
    return service.update_user(current_user.store_id, user_id, json_body())


@bp.post("/api/users/<user_id>/reset-password")
@owner_only
def reset_password(user_id):
    service.reset_password(current_user.store_id, user_id, json_body())
    return "", 204


@bp.put("/api/users/<user_id>/pin")
@owner_only
def set_pin(user_id):
    return service.set_pin(current_user.store_id, user_id, json_body())


@bp.delete("/api/users/<user_id>/pin")
@owner_only
def remove_pin(user_id):
    return service.remove_pin(current_user.store_id, user_id)
