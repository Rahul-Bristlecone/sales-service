from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sales_service import billing


def calculate(start, now, events, owner=True):
    from sqlalchemy import DateTime, Numeric, create_engine, literal, select, union_all

    if not events:
        return billing.calculate(start, now, (), owner)
    source = union_all(*(select(literal(at, DateTime(timezone=True)).label("stamp"),
                                literal(amount, Numeric(12, 2)).label("amount"))
                         for at, amount in events)).subquery()
    current = billing.period((now - start).days)
    query = billing.period_totals(source.c.stamp, source.c.amount, start, now, current, owner)
    with create_engine("sqlite://").connect() as connection:
        rows = connection.execute(query).all()
    assert len(rows) <= current + int(owner)
    return billing.calculate(start, now, rows, owner)


def test_boundaries_zero_periods_and_rounding():
    start = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
    first = start + timedelta(days=60)
    second = first + timedelta(days=30)
    events = [(start - timedelta(seconds=1), Decimal(10000)), (start, Decimal("0.50")),
              (start, Decimal("0.50")), (first, Decimal(10000))]
    day_15 = start + timedelta(days=15)
    assert calculate(start, day_15, events)["daysRemaining"] == 45
    assert calculate(start, day_15, (), owner=False)["daysRemaining"] == 45
    assert not calculate(start, start + timedelta(days=45), events)["restricted"]
    trial = calculate(start, first - timedelta(microseconds=1), events)
    assert (trial["daysRemaining"], trial["estimated"], trial["restricted"]) == (1, Decimal("0.01"), False)
    assert trial["dueAt"] == "2027-03-02T17:30:00+05:30"
    due = calculate(start, first, events)
    assert due["restricted"] and due["amountDue"] == Decimal("0.01")
    assert calculate(start, second, events)["amountDue"] == Decimal("50.01")
    assert not calculate(start, first, events[-1:], owner=False)["restricted"]
    assert calculate(start, second, events[-1:], owner=False)["restricted"]
    assert calculate(start, first, [(first + timedelta(microseconds=1), Decimal(100))])["processed"] == 0
    free = calculate(start, first, events[-1:])
    assert not free["restricted"] and free["daysRemaining"] == 30 and not free["trial"]
    assert calculate(start, second, events[-1:])["amountDue"] == Decimal(50)


def advance(monkeypatch):
    future = datetime.now(timezone.utc) + timedelta(days=61)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return future

    monkeypatch.setattr(billing, "datetime", Clock)


def test_a_sale_is_billed_once_for_the_store(owner, cashier, biscuits, monkeypatch):
    from tests.conftest import sell
    invoice = sell(cashier, (biscuits, 2))
    assert owner.get("/api/billing").json["processed"] == invoice["grandTotal"]
    advance(monkeypatch)
    assert owner.get("/api/billing").json["restricted"]
    assert cashier.get("/api/billing").json == {"owner": False, "restricted": True, "trial": False}
    for user in (owner, cashier):
        assert user.post("/api/carts", json={}).json["code"] == "billing_overdue"
        assert user.get("/api/invoices").status_code == 200
        assert user.get("/api/auth/me").status_code == 200
