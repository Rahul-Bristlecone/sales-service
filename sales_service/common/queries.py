"""Queries the services share: a store's row by its id, one page of a list, and substring search."""

from sqlalchemy import func, or_, select

from sales_service.common.requests import contains_pattern, paged, parse_id
from sales_service.extensions.database import db


def find_in_store(model, store_id: int, id_text):
    """
    The store's row of `model` with this id, or None: an id that can't be one, or another store's, matches nothing.
    A row this request has already loaded (a product already in the cart, the cart's customer) costs no query.
    """
    row_id = parse_id(id_text)
    if not row_id:
        return None
    row = db.session.get(model, row_id)
    return row if row is not None and row.store_id == store_id else None


def page_rows(query, page: int, page_size: int, *, count_from=None):
    """Read one extra row so a complete page needs no separate count, even when it is exactly full."""
    offset = (page - 1) * page_size
    rows = db.session.execute(query.limit(page_size + 1).offset(offset)).all()
    if len(rows) <= page_size and (rows or offset == 0):
        return rows, offset + len(rows)

    # There are more rows, or the requested page is past the end. Only then is a count necessary.
    base = query.order_by(None) if count_from is None else count_from
    total = db.session.scalar(select(func.count()).select_from(base.subquery()))
    return rows[:page_size], total


def page_of(query, ordering, page: int, page_size: int, to_item) -> dict:
    """One page of ORM entities with the count of all matches."""
    rows, total = page_rows(query.order_by(*ordering), page, page_size)
    return paged([to_item(row[0]) for row in rows], page, page_size, total)


def contains(text: str, *columns):
    """Any of the columns contains the text, in any case. The escape character is contains_pattern's."""
    pattern = contains_pattern(text)
    return or_(*(column.ilike(pattern, escape="\\") for column in columns))
