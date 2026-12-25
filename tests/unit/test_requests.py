import pytest
from flask.json.provider import DefaultJSONProvider
from sqlalchemy import create_engine, literal, select

from sales_service.common.errors import ApiError
from sales_service.common.requests import (
    MAX_PAGE_SIZE,
    bool_arg,
    contains_pattern,
    int_field,
    json_body,
    optional_json_body,
    page_args,
    paged,
    parse_id,
    text_field,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", 1),
        (" 42 ", 42),
        (7, 7),
        ("2147483647", 2147483647),
        ("0", None),
        ("-1", None),
        ("+1", None),
        # One past the largest int4: PostgreSQL would reject it rather than find nothing.
        ("2147483648", None),
        ("1.5", None),
        ("abc", None),
        ("", None),
        (None, None),
        # Arabic-Indic digits pass str.isdigit() but are not an id.
        ("١٢", None),
        (True, None),
    ],
)
def test_parse_id(value, expected):
    assert parse_id(value) == expected


def test_text_field_trims_strings_and_ignores_other_types():
    body = {"name": "  Asha  ", "count": 3, "nothing": None}

    assert (text_field(body, "name"), text_field(body, "count"), text_field(body, "nothing"), text_field(body, "x")) == (
        "Asha",
        "",
        "",
        "",
    )


def test_int_field_accepts_only_integers():
    body = {"a": 3, "b": True, "c": 3.0, "d": "3"}

    assert [int_field(body, name) for name in "abcde"] == [3, None, None, None, None]


def test_json_body_needs_an_object(bare_app):
    with bare_app.test_request_context(json=[1, 2]):
        with pytest.raises(ApiError) as error:
            json_body()
    assert (error.value.status, error.value.detail) == (400, "The request body is missing.")


def test_json_parser_recursion_error_is_no_body(bare_app, monkeypatch):
    """A parser RecursionError is treated as an unreadable body, independent of Python's nesting limit."""

    def raise_recursion_error(self, data, **kwargs):
        raise RecursionError

    with monkeypatch.context() as patch:
        patch.setattr(DefaultJSONProvider, "loads", raise_recursion_error)
        with bare_app.test_request_context(data="{}", content_type="application/json"):
            with pytest.raises(ApiError) as error:
                json_body()
        assert (error.value.status, error.value.detail) == (400, "The request body is missing.")
        with bare_app.test_request_context(data="{}", content_type="application/json"):
            assert optional_json_body() == {}


def test_optional_json_body_treats_nothing_as_empty(bare_app):
    with bare_app.test_request_context():
        assert optional_json_body() == {}
    with bare_app.test_request_context(json={"label": "Table 4"}):
        assert optional_json_body() == {"label": "Table 4"}


@pytest.mark.parametrize(
    ("query", "expected"),
    [("", False), ("?flag=true", True), ("?flag=TRUE", True), ("?flag=1", True), ("?flag=yes", True), ("?flag=false", False), ("?flag=0", False)],
)
def test_bool_arg(bare_app, query, expected):
    with bare_app.test_request_context(f"/x{query}"):
        assert bool_arg("flag") is expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [("", (1, 20)), ("?page=3&pageSize=5", (3, 5)), ("?page=0&pageSize=0", (1, 20)), ("?page=-2&pageSize=1000", (1, MAX_PAGE_SIZE)), ("?page=x", (1, 20))],
)
def test_page_args(bare_app, query, expected):
    with bare_app.test_request_context(f"/x{query}"):
        assert page_args(default_size=20) == expected


def test_paged_shape():
    assert paged(["a"], 2, 10, 11) == {"items": ["a"], "page": 2, "pageSize": 10, "totalCount": 11}


@pytest.mark.parametrize(
    ("text", "value", "matches"),
    [("50%", "Offer 50% off", True), ("50%", "Offer 500 off", False), ("a_b", "xa_by", True), ("a_b", "axby", False), ("\\", "a\\b", True)],
)
def test_contains_pattern_takes_wildcards_literally(text, value, matches):
    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        assert conn.scalar(select(literal(value).ilike(contains_pattern(text), escape="\\"))) == matches
