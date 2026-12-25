import logging

from flask import jsonify
from werkzeug.exceptions import HTTPException

log = logging.getLogger(__name__)


class ApiError(Exception):
    """
    An error whose detail is safe to show the store's staff. Returned as RFC 7807 problem details, with an extension
    member `code` when the app must tell the error apart (DESIGN.md 5.1), and without one otherwise.
    """

    def __init__(self, status: int, title: str, detail: str, code: str | None = None):
        super().__init__(detail)
        self.status = status
        self.title = title
        self.detail = detail
        self.code = code


def problem(status: int, title: str, detail: str, code: str | None = None):
    body = {"type": "about:blank", "title": title, "status": status, "detail": detail}
    if code:
        body["code"] = code
    response = jsonify(body)
    response.status_code = status
    response.mimetype = "application/problem+json"
    return response


def register_error_handlers(app):
    @app.errorhandler(ApiError)
    def _api_error(error: ApiError):
        return problem(error.status, error.title, error.detail, error.code)

    @app.errorhandler(HTTPException)
    def _http_error(error: HTTPException):
        return problem(error.code or 500, error.name, error.description or error.name)

    @app.errorhandler(Exception)
    def _unexpected_error(error: Exception):
        log.exception("Unhandled error")
        return problem(500, "Server error", "Something went wrong on our side. Please try again.")
