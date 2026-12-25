import logging

import pytest
from flask import Flask

from sales_service.common.errors import ApiError, register_error_handlers


@pytest.fixture
def client():
    app = Flask(__name__)
    register_error_handlers(app)

    @app.get("/conflict")
    def conflict():
        raise ApiError(409, "Cart not changed", "This cart is held. Resume it to change it.")

    @app.get("/crash")
    def crash():
        raise RuntimeError("connection to db-user:hunter2@10.0.0.5 failed")

    return app.test_client()


def test_api_errors_become_problem_details(client):
    response = client.get("/conflict")

    assert response.status_code == 409
    assert response.mimetype == "application/problem+json"
    assert response.json == {
        "type": "about:blank",
        "title": "Cart not changed",
        "status": 409,
        "detail": "This cart is held. Resume it to change it.",
    }


@pytest.mark.parametrize(
    ("method", "path", "status", "title"),
    [("get", "/nowhere", 404, "Not Found"), ("post", "/conflict", 405, "Method Not Allowed")],
)
def test_http_errors_become_problem_details(client, method, path, status, title):
    response = getattr(client, method)(path)

    assert response.status_code == status
    assert response.mimetype == "application/problem+json"
    assert (response.json["status"], response.json["title"]) == (status, title)


def test_unexpected_errors_hide_their_details_but_are_logged(client, caplog):
    with caplog.at_level(logging.ERROR):
        response = client.get("/crash")

    assert response.status_code == 500
    assert response.json["detail"] == "Something went wrong on our side. Please try again."
    assert "hunter2" not in response.get_data(as_text=True)
    assert "Unhandled error" in caplog.text


def test_an_error_the_app_must_tell_apart_carries_its_code():
    app = Flask(__name__)
    register_error_handlers(app)

    @app.get("/unverified")
    def unverified():
        raise ApiError(403, "Sign-in failed", "Verify your email address to finish registering.", code="email_not_verified")

    response = app.test_client().get("/unverified")

    assert response.status_code == 403
    assert response.mimetype == "application/problem+json"
    assert response.json == {
        "type": "about:blank",
        "title": "Sign-in failed",
        "status": 403,
        "detail": "Verify your email address to finish registering.",
        "code": "email_not_verified",
    }
