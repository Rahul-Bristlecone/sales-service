from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from sales_service.extensions.database import db
from sales_service.invoices.models import Invoice
from tests.conftest import add_customer, sell


def _set_created_at(app, invoice: dict, when: datetime):
    with app.app_context():
        db.session.execute(update(Invoice).where(Invoice.id == int(invoice["id"])).values(created_at=when))
        db.session.commit()


def _numbers(response):
    assert response.status_code == 200, response.json
    return [invoice["invoiceNumber"] for invoice in response.json["items"]]


def test_invoice_list_is_newest_first(owner, cashier, biscuits):
    customer = add_customer(cashier)
    sell(cashier, (biscuits, 1))
    sell(owner, (biscuits, 2), (biscuits, 1), customer=customer)

    response = cashier.get("/api/invoices")

    assert response.json["totalCount"] == 2
    latest, first = response.json["items"]
    assert set(latest) == {"id", "invoiceNumber", "createdAtUtc", "customerName", "itemCount", "grandTotal", "cashierName"}
    assert (latest["invoiceNumber"], latest["customerName"], latest["itemCount"], latest["grandTotal"], latest["cashierName"]) == (
        "INV-000002", "Sunita Kulkarni", 3, 30.0, "Asha Sharma",
    )
    assert (first["invoiceNumber"], first["customerName"], first["itemCount"], first["cashierName"]) == ("INV-000001", None, 1, "Amit Kumar")


def test_search_by_number_or_customer_name_or_phone(cashier, biscuits):
    sunita = add_customer(cashier)
    arjun = add_customer(cashier, name="Arjun Mehta", phone="+91 99700 44556")
    sell(cashier, (biscuits, 1), customer=sunita)  # INV-000001
    sell(cashier, (biscuits, 1), customer=arjun)  # INV-000002
    sell(cashier, (biscuits, 1))  # INV-000003

    assert _numbers(cashier.get("/api/invoices?search=inv-000002")) == ["INV-000002"]
    assert _numbers(cashier.get("/api/invoices?search=000")) == ["INV-000003", "INV-000002", "INV-000001"]
    assert _numbers(cashier.get("/api/invoices?search=sunita")) == ["INV-000001"]
    assert _numbers(cashier.get("/api/invoices?search=99700")) == ["INV-000002"]
    assert _numbers(cashier.get("/api/invoices?search=nobody")) == []


def test_a_customers_history(cashier, biscuits):
    sunita = add_customer(cashier)
    sell(cashier, (biscuits, 1), customer=sunita)
    sell(cashier, (biscuits, 1))
    sell(cashier, (biscuits, 1), customer=sunita)

    assert _numbers(cashier.get(f"/api/invoices?customerId={sunita['id']}")) == ["INV-000003", "INV-000001"]
    assert _numbers(cashier.get("/api/invoices?customerId=999")) == []
    assert _numbers(cashier.get("/api/invoices?customerId=abc")) == []


def test_date_filters_use_the_stores_local_day(app, cashier, biscuits):
    # IST is UTC+05:30: 10 Nov 18:29 UTC is still the 10th in the store; 18:30 UTC is the 11th.
    late_on_the_10th = sell(cashier, (biscuits, 1))
    early_on_the_11th = sell(cashier, (biscuits, 1))
    on_the_12th = sell(cashier, (biscuits, 1))
    _set_created_at(app, late_on_the_10th, datetime(2026, 11, 10, 18, 29, 59, tzinfo=UTC))
    _set_created_at(app, early_on_the_11th, datetime(2026, 11, 10, 18, 30, tzinfo=UTC))
    _set_created_at(app, on_the_12th, datetime(2026, 11, 12, 6, 0, tzinfo=UTC))

    assert _numbers(cashier.get("/api/invoices?from=2026-11-11&to=2026-11-11")) == ["INV-000002"]
    assert _numbers(cashier.get("/api/invoices?from=2026-11-11")) == ["INV-000003", "INV-000002"]
    assert _numbers(cashier.get("/api/invoices?to=2026-11-10")) == ["INV-000001"]
    assert _numbers(cashier.get("/api/invoices?from=2026-11-10&to=2026-11-12")) == ["INV-000003", "INV-000002", "INV-000001"]


@pytest.mark.parametrize("query", ["from=11-11-2026", "to=2026-13-01", "from=yesterday", "to=2026-11-1"])
def test_bad_dates_are_400(cashier, query):
    response = cashier.get(f"/api/invoices?{query}")

    assert response.status_code == 400
    assert response.json["detail"].endswith("date as yyyy-MM-dd.")


@pytest.mark.parametrize("query", ["from=0001-01-01", "to=9999-12-31", "from=0001-01-01&to=9999-12-31"])
def test_the_first_and_last_days_there_are_leave_nothing_out(cashier, biscuits, query):
    """Their ends in UTC are before the first day or after the last that Python has: no bound, rather than a 500."""
    sell(cashier, (biscuits, 1))

    response = cashier.get(f"/api/invoices?{query}")

    assert response.status_code == 200, response.json
    assert response.json["totalCount"] == 1


def test_paging(cashier, biscuits):
    for _ in range(3):
        sell(cashier, (biscuits, 1))

    response = cashier.get("/api/invoices?page=2&pageSize=2")

    assert (response.json["page"], response.json["pageSize"], response.json["totalCount"]) == (2, 2, 3)
    assert _numbers(response) == ["INV-000001"]


@pytest.mark.parametrize("invoice_id", ["999", "abc"])
def test_unknown_invoices_are_404(cashier, invoice_id):
    response = cashier.get(f"/api/invoices/{invoice_id}")

    assert (response.status_code, response.json["detail"]) == (404, "The invoice could not be found.")
