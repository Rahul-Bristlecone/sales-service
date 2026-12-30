from flask import Blueprint, jsonify, request
from flask_jwt_extended import current_user

from sales_service.auth import pins, service
from sales_service.auth.roles import signed_in
from sales_service.common.requests import json_body, optional_json_body
from sales_service.deletion import service as deletion
from sales_service.exports import service as exports
from sales_service.tills.service import require_till

bp = Blueprint("auth", __name__)


@bp.get("/api/billing")
@signed_in
def billing_status():
    from sales_service.billing import status

    return status(current_user.store, current_user.role == "Owner"), 200, {"Cache-Control": "no-store"}


@bp.post("/api/auth/register")
def register():
    return service.register(json_body()), 201


@bp.post("/api/auth/login")
def login():
    return service.login(json_body())


@bp.post("/api/auth/verify-email")
def verify_email():
    return service.verify_email(json_body())


@bp.post("/api/auth/verify-email/resend")
def resend_verification():
    service.resend_verification(json_body())
    return "", 204


@bp.post("/api/auth/password-reset/request")
def request_password_reset():
    service.request_password_reset(json_body())
    return "", 204


@bp.post("/api/auth/password-reset/confirm")
def confirm_password_reset():
    service.confirm_password_reset(json_body())
    return "", 204


@bp.post("/api/auth/pin-login")
def pin_login():
    """On a till: the till key in X-Till-Key instead of a bearer token, checked before anything else (DESIGN.md 3.9)."""
    till = require_till()
    return pins.pin_login(till, json_body())


@bp.get("/api/auth/me")
@signed_in
def me():
    return service.current_session(current_user)


@bp.get("/api/auth/me/export")
@signed_in
def export_my_data():
    """Export My Data (DESIGN.md 3.7): the owner only, any section; anyone else 403. Never cached."""
    response = jsonify(exports.export(current_user, request.args.get("sections")))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/api/auth/me/delete")
@signed_in
def delete_my_data():
    """
    Delete My Data (DESIGN.md 3.7): the owner closes the store, with their own password. Anyone else is refused (403)
    before the body is read. A missing body is a missing password, refused like any other.
    """
    deletion.require_owner(current_user)
    deletion.delete_my_data(current_user, optional_json_body())
    return "", 204


@bp.post("/api/auth/change-password")
@signed_in
def change_password():
    service.change_password(current_user, json_body())
    return "", 204


@bp.put("/api/auth/pin")
@signed_in
def change_pin():
    pins.change_own_pin(current_user, json_body())
    return "", 204
