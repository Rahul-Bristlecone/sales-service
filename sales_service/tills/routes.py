from flask import Blueprint
from flask_jwt_extended import current_user

from sales_service.auth.roles import manager_or_owner, owner_only
from sales_service.common.requests import json_body
from sales_service.tills import service

bp = Blueprint("tills", __name__)


@bp.post("/api/tills")
@manager_or_owner
def set_up():
    return service.set_up(current_user, json_body()), 201


@bp.get("/api/tills")
@owner_only
def list_tills():
    return service.list_tills(current_user.store_id)


# The till routes: the till key in X-Till-Key, no bearer token.


@bp.get("/api/tills/current")
def current():
    return service.current(service.require_till())


@bp.delete("/api/tills/current")
def remove_current():
    service.remove_current(service.require_till())
    return "", 204


@bp.delete("/api/tills/<till_id>")
@owner_only
def remove(till_id):
    service.remove(current_user.store_id, till_id)
    return "", 204
