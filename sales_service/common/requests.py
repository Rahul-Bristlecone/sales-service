from flask import request

from sales_service.common.errors import ApiError

MAX_PAGE_SIZE = 100
# Far past any list's end, and small enough that its offset is still a number the database takes (page=10**20 would be
# a 500 rather than an empty page).
MAX_PAGE = 1_000_000
_MAX_ID = 2**31 - 1
_TRUE = ("true", "1", "yes")


def json_body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "Invalid request", "The request body is missing.")
    return body


def optional_json_body() -> dict:
    """For routes whose body is optional (new cart, hold, resume): no body counts as an empty one."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def text_field(body: dict, name: str) -> str:
    value = body.get(name)
    return value.strip() if isinstance(value, str) else ""


def int_field(body: dict, name: str):
    value = body.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def bool_field(body: dict, name: str, title: str) -> bool | None:
    """An optional true or false: None when missing or null, a 400 when it is anything else."""
    value = body.get(name)
    if value is not None and not isinstance(value, bool):
        raise ApiError(400, title, f"{name} must be true or false.")
    return value


def parse_choice(value, choices) -> str | None:
    """The one of `choices` the value names, in any case and ignoring spaces around it; None for anything else."""
    text = value.strip().lower() if isinstance(value, str) else None
    return next((choice for choice in choices if choice.lower() == text), None)


def parse_id(value) -> int | None:
    """IDs travel as strings; anything that is not a positive int4 matches nothing."""
    if isinstance(value, bool):
        return None
    text = str(value).strip() if value is not None else ""
    if not (text.isascii() and text.isdigit()):
        return None
    number = int(text)
    return number if 0 < number <= _MAX_ID else None


def bool_arg(name: str) -> bool:
    """Query-string flags: true, 1 or yes (any case) are true; anything else, or nothing, is false."""
    return (request.args.get(name) or "").strip().lower() in _TRUE


def page_args(default_size: int) -> tuple[int, int]:
    page = request.args.get("page", type=int) or 1
    size = request.args.get("pageSize", type=int) or default_size
    return min(max(1, page), MAX_PAGE), min(max(1, size), MAX_PAGE_SIZE)


def paged(items: list, page: int, page_size: int, total: int) -> dict:
    return {"items": items, "page": page, "pageSize": page_size, "totalCount": total}


def contains_pattern(text: str) -> str:
    """ILIKE pattern for a substring search, with the user's % and _ taken literally (escape character \\)."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
