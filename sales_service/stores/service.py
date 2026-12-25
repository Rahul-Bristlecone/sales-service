from decimal import Decimal

from flask import Response, current_app
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from sales_service import retailer_link
from sales_service.auth.validation import check_business_name_kept, check_email, read_logo, read_store_profile, read_text_fields
from sales_service.common.clock import utcnow
from sales_service.common.errors import ApiError
from sales_service.common.money import CENT, parse_decimal
from sales_service.common.requests import parse_id, text_field
from sales_service.extensions.database import db
from sales_service.retailer_tables import PROFILE, STORE, WAREHOUSE, retailer_locations, retailers
from sales_service.stores.models import Store

NOT_LINKED = "Link the store to its Retailer Portal account first."
NO_LOGO = "The store has no logo."
RETAILER_NOT_VERIFIED = (
    "That Retailer Portal account hasn't verified its email address yet. "
    "Sign in to the Retailer Portal once to verify it, then link again."
)
_SAVE_FAILED = "Store not saved"
_LOGO_FAILED = "Logo not saved"
_LINK_FAILED = "Retailer Portal not linked"
_LOCATION_FAILED = "Delivery location not saved"
_NOT_A_WAREHOUSE = "Stock delivered to a warehouse can't be sold at the counter. Choose the business address or a store location."
_CHOOSE_LOCATION = "Choose the business address or one of the Retailer Portal's store locations."


def store_code(store_id: int) -> str:
    """STR-000001: the store's code, from its id."""
    return f"STR-{store_id:06d}"


def to_store_summary(store: Store) -> dict:
    return {"id": str(store.id), "storeCode": store.store_code, "businessName": store.business_name}


def to_store(store: Store) -> dict:
    return {
        **to_store_summary(store),
        "contactPerson": store.contact_person,
        "email": store.email,
        "phone": store.phone,
        "address": store.address,
        "city": store.city,
        "state": store.state,
        "country": store.country,
        "postalCode": store.postal_code,
        "gstNumber": store.gst_number or "",
        "receiptFooter": store.receipt_footer or "",
        "cashierMaxDiscountPercent": store.cashier_max_discount_percent,
        "retailerLink": _retailer_link(store),
    }


def store_logo(store: Store) -> Response:
    """The logo's bytes as uploaded, never cached: a new owner registering on the same till must not see the old one."""
    if store.logo_content_type is None or not store.logo:
        raise ApiError(404, "Logo not found", NO_LOGO)
    response = Response(store.logo, mimetype=store.logo_content_type)
    response.headers["Cache-Control"] = "no-store"
    return response


def set_store_logo(store: Store, body: dict) -> None:
    """
    The body is a Logo { contentType, data }, checked as at registration (DESIGN.md 3.7); an empty one is refused
    like any other non-image (removing the logo is DELETE).
    """
    logo, content_type = read_logo({"logo": body}, _LOGO_FAILED, current_app.config["LOGO_MAX_BYTES"])
    store.logo, store.logo_content_type = logo, content_type
    db.session.commit()


def remove_store_logo(store: Store) -> None:
    """No logo afterwards, whether or not there was one."""
    store.logo = store.logo_content_type = None
    db.session.commit()


def _retailer_link(store: Store) -> dict | None:
    if store.retailer_id is None:
        return None
    return {
        "retailerId": str(store.retailer_id),
        "retailerCode": store.retailer_code,
        "businessName": store.retailer_business_name,
        "linkedAtUtc": store.retailer_linked_at,
        "deliveryLocation": (
            _location(store.retailer_location_type, store.retailer_location_id, store.retailer_location_name)
            if store.retailer_location_type
            else None
        ),
    }


def _location(location_type: str, location_id: int | None, name: str) -> dict:
    return {"type": location_type, "locationId": str(location_id) if location_id is not None else None, "name": name}


def lock_store(store_id: int) -> Store:
    """The store row, locked until commit: invoice numbers are taken under it."""
    return db.session.scalars(
        select(Store).where(Store.id == store_id).with_for_update().execution_options(populate_existing=True)
    ).one()


def update_store(store: Store, body: dict) -> dict:
    check_business_name_kept(body, store.business_name, _SAVE_FAILED)
    values = read_store_profile(body, _SAVE_FAILED, with_business_name=False)
    email = text_field(body, "email")
    check_email(email, _SAVE_FAILED)
    values["email"] = email
    values.update(read_text_fields(body, (("receiptFooter", "receipt_footer", "Receipt footer", 500),), _SAVE_FAILED, optional=("receiptFooter",)))

    if "cashierMaxDiscountPercent" in body:
        limit = parse_decimal(body.get("cashierMaxDiscountPercent"))
        if limit is None or not Decimal(0) <= limit <= Decimal(100):
            raise ApiError(400, _SAVE_FAILED, "The cashier discount limit must be between 0 and 100%.")
        values["cashier_max_discount_percent"] = limit.quantize(CENT)

    for attribute, value in values.items():
        setattr(store, attribute, value)
    db.session.commit()
    return to_store(store)


def link_retailer(store: Store, body: dict) -> dict:
    """Checks the account with retailer-service and keeps its id, code and business name (DESIGN.md 3.8)."""
    email = text_field(body, "email")
    password = body.get("password")
    if not email or not isinstance(password, str) or not password:
        raise ApiError(400, _LINK_FAILED, "Enter the Retailer Portal account's email and password.")

    base_url = current_app.config.get("RETAILER_SERVICE_URL")
    if not base_url:
        raise ApiError(503, _LINK_FAILED, "Linking to the Retailer Portal isn't set up on this server.")

    try:
        account = retailer_link.verify_account(
            base_url, email, password, timeout=current_app.config["RETAILER_SERVICE_TIMEOUT_SECONDS"]
        )
    except retailer_link.WrongCredentials:
        raise ApiError(400, _LINK_FAILED, "The Retailer Portal didn't accept that email and password.")
    except retailer_link.EmailNotVerified:
        raise ApiError(400, _LINK_FAILED, RETAILER_NOT_VERIFIED)
    except retailer_link.RetailerServiceUnavailable:
        current_app.logger.warning("Retailer Portal link failed", exc_info=True)
        raise ApiError(502, _LINK_FAILED, "The Retailer Portal can't be reached right now. Please try again later.")

    if store.retailer_id != account.retailer_id:
        # Another account's locations: the owner chooses again.
        _clear_delivery_location(store)
    store.retailer_id = account.retailer_id
    store.retailer_code = account.retailer_code[:16]
    store.retailer_business_name = account.business_name[:120]
    store.retailer_linked_at = utcnow()
    db.session.commit()
    return to_store(store)


def unlink_retailer(store: Store) -> dict:
    """Invoices already received stay received, and the products they created stay."""
    store.retailer_id = store.retailer_code = store.retailer_business_name = store.retailer_linked_at = None
    _clear_delivery_location(store)
    db.session.commit()
    return to_store(store)


def _clear_delivery_location(store: Store) -> None:
    store.retailer_location_type = store.retailer_location_id = store.retailer_location_name = None


def require_link(store: Store) -> int:
    """The linked retailer's id, or 409 until the owner links the store to its Retailer Portal account."""
    if store.retailer_id is None:
        raise ApiError(409, _LINK_FAILED, NOT_LINKED)
    return store.retailer_id


def list_delivery_locations(store: Store) -> list[dict]:
    """The business address first, then the retailer's Store locations by name. Warehouses aren't offered (3.8)."""
    retailer_id = require_link(store)
    profile = db.session.execute(
        select(retailers.c.address, retailers.c.city).where(retailers.c.id == retailer_id)
    ).first()
    choices = []
    if profile is not None:
        choices.append(_choice(PROFILE, None, store.retailer_business_name or "", profile.address, profile.city))
    for location in db.session.execute(
        select(
            retailer_locations.c.id,
            retailer_locations.c.name,
            retailer_locations.c.address,
            retailer_locations.c.city,
        )
        .where(retailer_locations.c.retailer_id == retailer_id, retailer_locations.c.location_type == STORE)
        .order_by(func.lower(retailer_locations.c.name), retailer_locations.c.id)
    ):
        choices.append(_choice(STORE, location.id, location.name, location.address, location.city))
    return choices


def _choice(location_type: str, location_id: int | None, name: str, address: str, city: str) -> dict:
    return {**_location(location_type, location_id, name), "address": address, "city": city}


def set_delivery_location(store: Store, body: dict) -> dict:
    """Which of the linked retailer's delivery locations this store is: the business address or a Store location."""
    retailer_id = require_link(store)
    requested = body.get("type")
    if requested == WAREHOUSE:
        raise ApiError(400, _LOCATION_FAILED, _NOT_A_WAREHOUSE)
    if requested == PROFILE:
        location_id, name = None, store.retailer_business_name or ""
    elif requested == STORE:
        location_id = parse_id(body.get("locationId"))
        if location_id is None:
            raise ApiError(400, _LOCATION_FAILED, _CHOOSE_LOCATION)
        location = db.session.execute(
            select(retailer_locations.c.name, retailer_locations.c.location_type).where(
                retailer_locations.c.id == location_id, retailer_locations.c.retailer_id == retailer_id
            )
        ).first()
        if location is None:
            raise ApiError(404, _LOCATION_FAILED, "The delivery location could not be found.")
        if location.location_type == WAREHOUSE:
            raise ApiError(400, _LOCATION_FAILED, _NOT_A_WAREHOUSE)
        if location.location_type != STORE:
            raise ApiError(400, _LOCATION_FAILED, _CHOOSE_LOCATION)
        name = location.name
    else:
        raise ApiError(400, _LOCATION_FAILED, _CHOOSE_LOCATION)

    taken = _taken_message(name)
    if _taken_by_another_store(store, retailer_id, location_id):
        raise ApiError(409, _LOCATION_FAILED, taken)
    store.retailer_location_type = requested
    store.retailer_location_id = location_id
    store.retailer_location_name = name[:120]
    try:
        db.session.commit()
    except IntegrityError:
        # Another store chose it at the same moment: the unique index decides.
        db.session.rollback()
        raise ApiError(409, _LOCATION_FAILED, taken)
    return to_store(store)


def _taken_message(name: str) -> str:
    return f"Another Sales Hub store already receives the deliveries to {name}." if name else "Another Sales Hub store already receives these deliveries."


def _taken_by_another_store(store: Store, retailer_id: int, location_id: int | None) -> bool:
    return (
        db.session.scalar(
            select(Store.id).where(
                Store.id != store.id,
                Store.retailer_id == retailer_id,
                Store.retailer_location_type.is_not(None),
                func.coalesce(Store.retailer_location_id, 0) == (location_id or 0),
            )
        )
        is not None
    )
