"""
Receiving stock from invoices the store accepted from its suppliers in the Retailer Portal (DESIGN.md 3.8).

The invoices are the supplier service's, read straight from its tables (supplier_tables.py) for the retailer the
store is linked to, and only those whose order was delivered to the store's delivery location (retailer-service's
order_deliveries, retailer_tables.py). Only what this service writes is in the sales schema: which store is receiving
each invoice and how far it has got (received_purchase_invoices), how much of each line was received or closed
(received_purchase_lines), and which store product each supplier product went into.

An invoice can be received in parts. Each line has a quantity still to receive: invoiced, less what was received,
less what was closed as never to arrive. The invoice is Received once no line has anything left.
"""

from sqlalchemy import and_, exists, func, not_, or_, select
from sqlalchemy.exc import IntegrityError

from sales_service.auth.models import User
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.common.requests import parse_id
from sales_service.extensions.database import commit_and_answer, db
from sales_service.products.models import MovementKind, Product
from sales_service.products.service import (
    already_taken,
    apply_movement,
    commit_product_changes,
    lock_products,
    product_not_found,
    read_product,
    read_quantity,
    to_stock_receipt,
)
from sales_service.purchases.models import (
    CloseReason,
    PurchaseInvoiceStatus,
    ReceivedPurchaseInvoice,
    ReceivedPurchaseLine,
    SupplierProductLink,
)
from sales_service.retailer_tables import PROFILE, STORE, order_deliveries, retailer_locations
from sales_service.stores.models import Store
from sales_service.stores.service import require_link
from sales_service.supplier_tables import ACCEPTED, invoice_lines, invoices, products, suppliers

NO_LOCATION = "Choose the store's Retailer Portal delivery location first."
ALREADY_RECEIVED = "This invoice has already been received."
NOTE_LENGTH = 200
_TITLE = "Stock not received"
_CLOSE_TITLE = "Line not closed"
_TAKEN_ELSEWHERE = "This invoice was just received from another till. Open it again to see what's left to receive."

NOT_RECEIVED = PurchaseInvoiceStatus.NOT_RECEIVED
PARTLY_RECEIVED = PurchaseInvoiceStatus.PARTLY_RECEIVED
RECEIVED = PurchaseInvoiceStatus.RECEIVED


def _location_is_gone(store: Store) -> bool:
    """The chosen Store location was deleted in the Retailer Portal (or is no longer a store)."""
    if store.retailer_location_type != STORE:
        return False
    return (
        db.session.scalar(
            select(retailer_locations.c.id).where(
                retailer_locations.c.id == store.retailer_location_id,
                retailer_locations.c.retailer_id == store.retailer_id,
                retailer_locations.c.location_type == STORE,
            )
        )
        is None
    )


def _delivered_here(store: Store):
    """The invoice's order went to the store's delivery location. Orders with no delivery row went to the profile address."""
    delivery = order_deliveries.c
    if store.retailer_location_type == PROFILE:
        return or_(
            not_(exists().where(delivery.order_id == invoices.c.order_id)),
            exists().where(delivery.order_id == invoices.c.order_id, delivery.location_type == PROFILE),
        )
    return exists().where(
        delivery.order_id == invoices.c.order_id,
        delivery.location_type == STORE,
        delivery.location_id == store.retailer_location_id,
    )


def _waiting(store: Store):
    """
    The conditions for an invoice this store can receive from: not started by any store and delivered to its
    delivery location, or partly received by this store (wherever it was delivered). None until a delivery location
    is chosen.
    """
    if store.retailer_id is None or not store.retailer_location_type:
        return None
    return and_(
        invoices.c.retailer_id == store.retailer_id,
        invoices.c.status == ACCEPTED,
        or_(
            and_(ReceivedPurchaseInvoice.id.is_(None), _delivered_here(store)),
            and_(ReceivedPurchaseInvoice.store_id == store.id, ReceivedPurchaseInvoice.status == PARTLY_RECEIVED),
        ),
    )


def _invoice_query():
    """Supplier invoices with their supplier's name and, once a store has started receiving one, which, when and how far."""
    return select(
        invoices.c.id,
        invoices.c.invoice_number,
        invoices.c.invoice_date,
        invoices.c.grand_total,
        suppliers.c.company_name.label("supplier_name"),
        ReceivedPurchaseInvoice.id.label("received_id"),
        ReceivedPurchaseInvoice.store_id.label("received_store_id"),
        ReceivedPurchaseInvoice.received_at,
        ReceivedPurchaseInvoice.status.label("received_status"),
    ).select_from(
        invoices.outerjoin(suppliers, suppliers.c.id == invoices.c.supplier_id).outerjoin(
            ReceivedPurchaseInvoice, ReceivedPurchaseInvoice.supplier_invoice_id == invoices.c.id
        )
    )


def _status(row) -> str:
    return row.received_status or NOT_RECEIVED


def _invoice_fields(row, status: str) -> dict:
    """What PurchaseInvoiceSummary and PurchaseInvoice both say about the invoice."""
    return {
        "supplierInvoiceId": str(row.id),
        "invoiceNumber": row.invoice_number,
        "supplierName": row.supplier_name or "",
        "invoiceDate": row.invoice_date,
        "grandTotal": row.grand_total,
        "receivedAtUtc": row.received_at,
        "status": status,
    }


def _progress(line_ids) -> dict[int, ReceivedPurchaseLine]:
    """What was received and closed of each line so far, by supplier line id; lines not started have none."""
    line_ids = list(line_ids)
    if not line_ids:
        return {}
    rows = db.session.scalars(select(ReceivedPurchaseLine).where(ReceivedPurchaseLine.supplier_line_id.in_(line_ids)))
    return {row.supplier_line_id: row for row in rows}


def _left(line, progress: ReceivedPurchaseLine | None) -> int:
    """The line's quantity still to receive: invoiced, less what was received and what was closed."""
    if progress is None:
        return line.invoiced_quantity
    return max(0, line.invoiced_quantity - progress.received_quantity - progress.closed_quantity)


def _to_receive(line, progress: ReceivedPurchaseLine | None, status: str) -> int:
    # Invoices received before part receiving have no line progress, and nothing left either.
    return 0 if status == RECEIVED else _left(line, progress)


def _summaries(store_id: int, rows) -> list[dict]:
    """The rows as PurchaseInvoiceSummary: units invoiced and still to receive, and whether Receive All can take it."""
    lines = _lines(*[row.id for row in rows]) if rows else []
    progress = _progress(line.id for line in lines)
    status = {row.id: _status(row) for row in rows}
    left = {line.id: _to_receive(line, progress.get(line.id), status[line.invoice_id]) for line in lines}
    open_lines = [line for line in lines if left[line.id] > 0]
    suggested = suggestions(store_id, open_lines) if open_lines else {}
    by_invoice: dict[int, list] = {}
    for line in lines:
        by_invoice.setdefault(line.invoice_id, []).append(line)

    result = []
    for row in rows:
        of_invoice = by_invoice.get(row.id, [])
        open_of_invoice = [line for line in of_invoice if left[line.id] > 0]
        result.append(
            {
                **_invoice_fields(row, status[row.id]),
                "lineCount": len(of_invoice),
                "quantityInvoiced": sum(line.invoiced_quantity for line in of_invoice),
                "quantityToReceive": sum(left[line.id] for line in of_invoice),
                "canReceiveAll": bool(open_of_invoice)
                and all((product := suggested[line.id]) is not None and product.is_active for line in open_of_invoice),
            }
        )
    return result


def _received_summaries(rows) -> list[dict]:
    """
    Finished invoices as PurchaseInvoiceSummary. Nothing is left to receive on them (see _to_receive) and Receive All
    can't take them, so all that's needed of their lines is how many there are and the units invoiced: the database
    counts and sums those, instead of every line of every invoice the store ever received being read with its progress.
    It counts the lines _lines would read: those invoiced at more than 0.
    """
    totals = {}
    if rows:
        totals = {
            row.invoice_id: (row.line_count, row.quantity)
            for row in db.session.execute(
                select(
                    invoice_lines.c.invoice_id,
                    func.count().label("line_count"),
                    func.sum(invoice_lines.c.invoiced_quantity).label("quantity"),
                )
                .where(invoice_lines.c.invoice_id.in_([row.id for row in rows]), invoice_lines.c.invoiced_quantity > 0)
                .group_by(invoice_lines.c.invoice_id)
            )
        }

    result = []
    for row in rows:
        line_count, quantity = totals.get(row.id, (0, 0))
        result.append(
            {
                **_invoice_fields(row, _status(row)),
                "lineCount": line_count,
                "quantityInvoiced": int(quantity),
                "quantityToReceive": 0,
                "canReceiveAll": False,
            }
        )
    return result


def list_purchase_invoices(store: Store, received: bool) -> list[dict]:
    """
    received=false: the invoices to receive (see _waiting), newest invoice first. received=true: the invoices this
    store has finished receiving, most recently finished first.
    """
    require_link(store)
    if received:
        query = _invoice_query().where(ReceivedPurchaseInvoice.store_id == store.id, ReceivedPurchaseInvoice.status == RECEIVED)
        rows = db.session.execute(query.order_by(ReceivedPurchaseInvoice.completed_at.desc(), invoices.c.id.desc())).all()
        return _received_summaries(rows)

    waiting = _waiting(store)
    if waiting is None:
        raise ApiError(409, "Delivery location not chosen", NO_LOCATION)
    if _location_is_gone(store):
        raise ApiError(
            409,
            "Delivery location not found",
            f"{store.retailer_location_name or 'The chosen location'} is no longer a delivery location in the Retailer Portal. "
            "Choose another one in Store › Retailer Portal Link.",
        )
    rows = db.session.execute(_invoice_query().where(waiting).order_by(invoices.c.invoice_date.desc(), invoices.c.id.desc())).all()
    return _summaries(store.id, rows)


def waiting_count(store: Store) -> dict:
    """How many invoices list_purchase_invoices(received=False) holds; 0 when it would refuse (not linked, no location)."""
    waiting = _waiting(store)
    if waiting is None or _location_is_gone(store):
        return {"count": 0}
    count = db.session.scalar(
        select(func.count(invoices.c.id))
        .select_from(invoices.outerjoin(ReceivedPurchaseInvoice, ReceivedPurchaseInvoice.supplier_invoice_id == invoices.c.id))
        .where(waiting)
    )
    return {"count": count or 0}


def _find_invoice(store: Store, supplier_invoice_id_text):
    """An invoice this store has received from (in part or in full), or one it can receive; else 404."""
    require_link(store)
    invoice_id = parse_id(supplier_invoice_id_text)
    received_here = ReceivedPurchaseInvoice.store_id == store.id
    waiting = _waiting(store)
    row = (
        db.session.execute(
            _invoice_query().where(invoices.c.id == invoice_id, received_here if waiting is None else or_(received_here, waiting))
        ).first()
        if invoice_id
        else None
    )
    if row is None:
        raise ApiError(404, "Invoice not found", "The invoice could not be found.")
    return row


def _require_open(row, title: str = _TITLE) -> None:
    if _status(row) == RECEIVED:
        raise ApiError(409, title, ALREADY_RECEIVED)


def _lines(*supplier_invoice_ids: int) -> list:
    """The invoices' lines with the supplier product's barcode. A line invoiced at 0 has nothing to receive."""
    return db.session.execute(
        select(
            invoice_lines.c.id,
            invoice_lines.c.invoice_id,
            invoice_lines.c.product_id,
            invoice_lines.c.product_code,
            invoice_lines.c.product_name,
            invoice_lines.c.invoiced_quantity,
            invoice_lines.c.unit_price,
            products.c.barcode,
        )
        .select_from(invoice_lines.outerjoin(products, products.c.id == invoice_lines.c.product_id))
        .where(invoice_lines.c.invoice_id.in_(supplier_invoice_ids), invoice_lines.c.invoiced_quantity > 0)
        .order_by(invoice_lines.c.invoice_id, invoice_lines.c.id)
    ).all()


def _barcode(line) -> str | None:
    return (line.barcode or "").strip() or None


def _code(line) -> str:
    """The supplier's product code as a SKU is compared: trimmed, in lower case."""
    return (line.product_code or "").strip().lower()


def suggestions(store_id: int, lines) -> dict[int, Product]:
    """
    The store product each line would go into, by line id, in order: the product that supplier product was received
    into before; a product with the same barcode; a product whose SKU is the supplier's product code (any case).
    """
    supplier_product_ids = {line.product_id for line in lines}
    linked = dict(
        db.session.execute(
            select(SupplierProductLink.supplier_product_id, Product)
            .join(Product, Product.id == SupplierProductLink.product_id)
            .where(
                SupplierProductLink.store_id == store_id,
                Product.store_id == store_id,
                SupplierProductLink.supplier_product_id.in_(supplier_product_ids),
            )
        ).all()
    )
    barcodes = {_barcode(line) for line in lines} - {None}
    by_barcode = {
        product.barcode: product
        for product in db.session.scalars(select(Product).where(Product.store_id == store_id, Product.barcode.in_(barcodes)))
    }
    codes = {_code(line) for line in lines} - {""}
    by_sku = {
        product.sku.lower(): product
        for product in db.session.scalars(
            select(Product).where(Product.store_id == store_id, func.lower(Product.sku).in_(codes)).order_by(Product.id)
        )
    }
    return {
        line.id: linked.get(line.product_id)
        or by_barcode.get(_barcode(line))
        or by_sku.get(_code(line))
        for line in lines
    }


def get_purchase_invoice(store: Store, supplier_invoice_id_text) -> dict:
    return _detail(store, _find_invoice(store, supplier_invoice_id_text))


def _detail(store: Store, row, lines=None, progress: dict[int, ReceivedPurchaseLine] | None = None) -> dict:
    """
    The invoice as PurchaseInvoice: each line with what was received and closed, what's left, and a suggested product.
    lines and progress, when the caller has them already, save reading them again.
    """
    if lines is None:
        lines = _lines(row.id)
    if progress is None:
        progress = _progress(line.id for line in lines)
    status = _status(row)
    suggested = suggestions(store.id, lines)
    return {
        **_invoice_fields(row, status),
        "lines": [
            {
                "lineId": str(line.id),
                "supplierProductId": str(line.product_id),
                "productCode": line.product_code,
                "productName": line.product_name,
                "barcode": _barcode(line),
                "quantity": line.invoiced_quantity,
                "unitPrice": line.unit_price,
                "receivedQuantity": done.received_quantity if (done := progress.get(line.id)) else 0,
                "closedQuantity": done.closed_quantity if done else 0,
                "quantityToReceive": _to_receive(line, done, status),
                "closeReason": done.close_reason if done else None,
                "closeNote": done.close_note if done else None,
                "suggestedProduct": (
                    {"id": str(product.id), "name": product.name, "sku": product.sku}
                    if (product := suggested[line.id]) is not None
                    else None
                ),
            }
            for line in lines
        ],
    }


def _read_plan(body: dict, lines_by_id: dict, left: dict[int, int]) -> list[tuple]:
    """[(line, quantity, product id or None, new product values or None)], validated against what each line has left."""
    entries = body.get("lines")
    if not isinstance(entries, list) or not entries:
        raise ApiError(400, _TITLE, "Choose at least one line to receive.")
    plan, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ApiError(400, _TITLE, "Each line needs a lineId and a quantity.")
        line_id = parse_id(entry.get("lineId"))
        line = lines_by_id.get(line_id) if line_id else None
        if line is None:
            raise ApiError(400, _TITLE, "A line you chose isn't on this invoice.")
        if line.id in seen:
            raise ApiError(400, _TITLE, f"{line.product_name} is listed more than once.")
        seen.add(line.id)
        if left[line.id] == 0:
            raise ApiError(409, _TITLE, f"Nothing is left to receive of {line.product_name}.")
        quantity = read_quantity(
            entry.get("quantity"),
            _TITLE,
            f"Receive between 1 and {left[line.id]} of {line.product_name}.",
            maximum=left[line.id],
        )
        product_id, new_product = entry.get("productId"), entry.get("newProduct")
        if (product_id is None) == (new_product is None) or (new_product is not None and not isinstance(new_product, dict)):
            raise ApiError(400, _TITLE, f"Choose a product for {line.product_name}, or create a new one.")
        if new_product is not None:
            plan.append((line, quantity, None, read_product(new_product, _TITLE, with_cost=False)))
        else:
            plan.append((line, quantity, parse_id(product_id) or 0, None))
    return plan


def _open_invoice(store: Store, supplier_invoice_id_text) -> tuple:
    """(row, lines, progress) of an invoice the store can still receive from: 409 once it is Received."""
    row = _find_invoice(store, supplier_invoice_id_text)
    _require_open(row)
    lines = _lines(row.id)
    return row, lines, _progress(line.id for line in lines)


def receive(store: Store, user: User, supplier_invoice_id_text, body: dict) -> dict:
    """Receives the chosen lines, each into an existing product or a new one (3.8 Receiving)."""
    row, lines, progress = _open_invoice(store, supplier_invoice_id_text)
    left = {line.id: _left(line, progress.get(line.id)) for line in lines}
    return _receive(store, user, row, lines, _read_plan(body, {line.id: line for line in lines}, left))


def receive_all(store: Store, user: User, supplier_invoice_id_text) -> dict:
    """
    What each line still has to receive, into its suggested product (3.8 Receive All); refused if any of those lines
    has none, or an inactive one.
    """
    row, lines, progress = _open_invoice(store, supplier_invoice_id_text)
    open_lines = [(line, left) for line in lines if (left := _left(line, progress.get(line.id))) > 0]
    if not open_lines:
        raise ApiError(409, _TITLE, "There's nothing on this invoice to receive.")
    suggested = suggestions(store.id, [line for line, _ in open_lines])
    for line, _ in open_lines:
        product = suggested[line.id]
        if product is None:
            raise ApiError(409, _TITLE, f"{line.product_name} doesn't match a store product yet. Open the invoice to choose one.")
        if not product.is_active:
            raise ApiError(409, _TITLE, f"{product.name} is no longer on sale. Open the invoice to choose another product.")
    return _receive(store, user, row, lines, [(line, left, suggested[line.id].id, None) for line, left in open_lines])


def _claim(store: Store, user: User, row, title: str) -> ReceivedPurchaseInvoice:
    """
    The store's receiving of the invoice, locked until the transaction ends: started now if no store has started it.
    Two tills starting the same invoice at once: the second waits on the unique index, then fails. Two tills
    continuing it: the second waits on the row lock, then sees what the first did.
    """
    if row.received_id is None:
        claim = ReceivedPurchaseInvoice(
            store_id=store.id,
            supplier_invoice_id=row.id,
            invoice_number=row.invoice_number[:64],
            user_id=user.id,
            received_at=utcnow(),
            status=PARTLY_RECEIVED,
        )
        db.session.add(claim)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            raise ApiError(409, title, _TAKEN_ELSEWHERE)
        return claim

    claim = db.session.scalars(
        select(ReceivedPurchaseInvoice)
        .where(ReceivedPurchaseInvoice.id == row.received_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if claim.store_id != store.id or claim.status == RECEIVED:
        raise ApiError(409, title, ALREADY_RECEIVED)
    return claim


def _locked_progress(claim: ReceivedPurchaseInvoice, lines) -> dict[int, ReceivedPurchaseLine]:
    """Every line's progress, read again now that the claim is locked; lines not started yet get theirs."""
    progress = {
        row.supplier_line_id: row
        for row in db.session.scalars(
            select(ReceivedPurchaseLine)
            .where(ReceivedPurchaseLine.received_invoice_id == claim.id)
            .execution_options(populate_existing=True)
        )
    }
    for line in lines:
        if line.id not in progress:
            progress[line.id] = ReceivedPurchaseLine(
                received_invoice_id=claim.id, supplier_line_id=line.id, received_quantity=0, closed_quantity=0
            )
            db.session.add(progress[line.id])
    return progress


def _finish_if_done(claim: ReceivedPurchaseInvoice, lines, progress: dict[int, ReceivedPurchaseLine]) -> None:
    if all(_left(line, progress[line.id]) == 0 for line in lines):
        claim.status = RECEIVED
        claim.completed_at = utcnow()


def _receive(store: Store, user: User, row, lines, plan: list[tuple]) -> dict:
    """
    In one transaction: creates any new products, adds ReceivedFromInvoice movements (reference: the supplier's
    invoice number), sets each product's cost price to the line's unit price, remembers each supplier product ->
    store product link, adds the quantities to the lines, and marks the invoice Received when nothing is left.
    """
    # Claim the invoice first, then check the quantities again under its lock: another till may have received some.
    claim = _claim(store, user, row, _TITLE)
    progress = _locked_progress(claim, lines)
    for line, quantity, _, _ in plan:
        if quantity > _left(line, progress[line.id]):
            db.session.rollback()
            raise ApiError(
                409, _TITLE, f"Some of {line.product_name} was just received from another till. Open the invoice again to see what's left to receive."
            )

    existing = lock_products(store.id, [product_id for _, _, product_id, _ in plan if product_id])
    taken_skus, taken_barcodes = _taken_codes(store.id, [values for _, _, _, values in plan if values is not None])
    new_skus, new_barcodes = set(), set()
    targets = []
    for line, quantity, product_id, values in plan:
        if values is None:
            if product_id not in existing:
                raise product_not_found()
            targets.append((line, quantity, existing[product_id]))
            continue
        # Taken by one of the store's products or by a new product on an earlier line: the same refusal either way,
        # the SKU checked before the barcode (as check_unique does, line by line).
        sku, barcode = values["sku"].lower(), values["barcode"]
        if sku in taken_skus or sku in new_skus:
            raise already_taken(_TITLE, "SKU", values["sku"])
        if barcode and (barcode in taken_barcodes or barcode in new_barcodes):
            raise already_taken(_TITLE, "barcode", barcode)
        new_skus.add(sku)
        if barcode:
            new_barcodes.add(barcode)
        product = Product(store_id=store.id, stock_on_hand=0, is_active=True, cost_price=line.unit_price, **values)
        db.session.add(product)
        targets.append((line, quantity, product))
    # A new product's SKU or barcode that another save took a moment ago (the checks above saw it free) is a 409, as
    # in Add Product, not a 500.
    commit_product_changes(_TITLE, flush_only=True)

    received_at = utcnow()
    note = f"From {row.supplier_name}" if row.supplier_name else None
    links = _links(store.id, {line.product_id for line, _, _ in targets})
    for line, quantity, product in targets:
        apply_movement(product, MovementKind.RECEIVED_FROM_INVOICE, quantity, user, reference=row.invoice_number[:64], note=note)
        product.cost_price = line.unit_price
        _remember_link(links, store.id, line.product_id, product.id)
        progress[line.id].received_quantity += quantity
    _finish_if_done(claim, lines, progress)
    commit_product_changes(_TITLE, flush_only=True)
    # Built before the commit, which would otherwise make every product be read back, one query each.
    return commit_and_answer(
        lambda: to_stock_receipt(row.invoice_number, received_at, [(product, quantity) for _, quantity, product in targets])
    )


def _taken_codes(store_id: int, new_products: list[dict]) -> tuple[set[str], set[str]]:
    """
    Which of the new products' SKUs (in lower case, compared in any case) and barcodes the store's products already
    have, inactive ones included: two queries for all of them, rather than two per new product.
    """
    skus = {values["sku"].lower() for values in new_products}
    barcodes = {values["barcode"] for values in new_products if values["barcode"]}
    taken_skus = (
        set(db.session.scalars(select(func.lower(Product.sku)).where(Product.store_id == store_id, func.lower(Product.sku).in_(skus))))
        if skus
        else set()
    )
    taken_barcodes = (
        set(db.session.scalars(select(Product.barcode).where(Product.store_id == store_id, Product.barcode.in_(barcodes))))
        if barcodes
        else set()
    )
    return taken_skus, taken_barcodes


def _read_close(body: dict) -> tuple[str, str | None]:
    reason = body.get("reason")
    if reason not in CloseReason.ALL:
        raise ApiError(400, _CLOSE_TITLE, "Choose why the rest won't be received: short delivered, damaged, returned to the supplier, or other.")
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        raise ApiError(400, _CLOSE_TITLE, "The note must be text.")
    note = (note or "").strip() or None
    if note is not None and len(note) > NOTE_LENGTH:
        raise ApiError(400, _CLOSE_TITLE, f"Keep the note to {NOTE_LENGTH} characters or fewer.")
    if reason == CloseReason.OTHER and note is None:
        raise ApiError(400, _CLOSE_TITLE, "Say in the note why the rest won't be received.")
    return reason, note


def close_line(store: Store, user: User, supplier_invoice_id_text, line_id_text, body: dict) -> dict:
    """
    Closes what a line still has to receive, with a reason (3.8 Closing a line). Stock doesn't change. Returns the
    invoice as it now is.
    """
    row = _find_invoice(store, supplier_invoice_id_text)
    lines = _lines(row.id)
    line_id = parse_id(line_id_text)
    line = next((candidate for candidate in lines if candidate.id == line_id), None) if line_id else None
    if line is None:
        raise ApiError(404, "Line not found", "The line could not be found.")
    _require_open(row, _CLOSE_TITLE)
    reason, note = _read_close(body)

    claim = _claim(store, user, row, _CLOSE_TITLE)
    progress = _locked_progress(claim, lines)
    left = _left(line, progress[line.id])
    if left == 0:
        db.session.rollback()
        raise ApiError(409, _CLOSE_TITLE, f"Nothing is left to receive of {line.product_name}.")
    closed = progress[line.id]
    closed.closed_quantity += left
    closed.close_reason = reason
    closed.close_note = note
    closed.closed_by_id = user.id
    closed.closed_at = utcnow()
    _finish_if_done(claim, lines, progress)
    # Read inside the transaction, before the commit: the invoice row then shows the close, and the store, the lines
    # and their progress are still in hand rather than expired by the commit.
    return commit_and_answer(lambda: _detail(store, _find_invoice(store, str(row.id)), lines, progress))


def _links(store_id: int, supplier_product_ids) -> dict[int, SupplierProductLink]:
    """The store's links for these supplier products, by supplier product id: one query for all of them."""
    return {
        link.supplier_product_id: link
        for link in db.session.scalars(
            select(SupplierProductLink).where(
                SupplierProductLink.store_id == store_id, SupplierProductLink.supplier_product_id.in_(supplier_product_ids)
            )
        )
    }


def _remember_link(links: dict[int, SupplierProductLink], store_id: int, supplier_product_id: int, product_id: int) -> None:
    """The supplier product now goes into product_id. links (from _links) gains any link made here."""
    link = links.get(supplier_product_id)
    if link is None:
        links[supplier_product_id] = SupplierProductLink(store_id=store_id, supplier_product_id=supplier_product_id, product_id=product_id)
        db.session.add(links[supplier_product_id])
    else:
        link.product_id = product_id
