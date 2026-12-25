"""
Command-line tools (DESIGN.md 7):

    flask --app wsgi init-dev-db   development only: creates the tables directly, without migrations (e.g. on SQLite)
    flask --app wsgi seed-demo     the demo store, its staff, products, customers and a held cart; safe to re-run
"""

from decimal import Decimal

import click
from flask import current_app
from sqlalchemy import func, select

from sales_service import is_sqlite, retailer_tables, supplier_tables
from sales_service.auth import pins
from sales_service.auth.models import User
from sales_service.auth.roles import Role
from sales_service.auth.service import find_user_by_email, hash_password
from sales_service.carts.models import Cart, CartLine, CartStatus
from sales_service.common.clock import utcnow
from sales_service.customers.models import Customer
from sales_service.extensions.database import db
from sales_service.products.models import MovementKind, Product
from sales_service.products.service import apply_movement
from sales_service.stores.models import Store
from sales_service.stores.service import store_code

DEMO_PASSWORD = "Demo@123"
OWNER_EMAIL = "owner@saleshub.demo"
MANAGER_EMAIL = "manager@saleshub.demo"
CASHIER_EMAIL = "cashier@saleshub.demo"
# The cashier's PIN for PIN sign-in on a till (DESIGN.md 3.9). No till is seeded: the owner or manager sets one up.
DEMO_PIN = "2580"

STORE = {
    "business_name": "Sharma General Store",
    "contact_person": "Rahul Sharma",
    "email": OWNER_EMAIL,
    "phone": "+91 20 2445 1188",
    "address": "Shop 4, Laxmi Road, Sadashiv Peth",
    "city": "Pune",
    "state": "Maharashtra",
    "country": "India",
    "postal_code": "411030",
    "gst_number": "27ABCDE1234F1Z5",
    "receipt_footer": "Thank you for shopping with us! Packed goods can be exchanged within 7 days with this bill.",
    "cashier_max_discount_percent": Decimal(10),
}

USERS = (
    (OWNER_EMAIL, "Rahul Sharma", Role.OWNER),
    (MANAGER_EMAIL, "Priya Patel", Role.MANAGER),
    (CASHIER_EMAIL, "Amit Kumar", Role.CASHIER),
)

# (name, sku, first 12 digits of the EAN-13 barcode, HSN, GST %, selling price incl. GST, cost price, unit,
#  reorder level, stock). The barcodes are made up (890 is India's GS1 prefix); the check digit is computed.
# GST rates as after the September 2025 changes: staples such as salt, fresh milk, paneer, eggs and bread 0%; most
# groceries, snacks and personal care 5%; cleaning products 18%; aerated drinks 40%.
PRODUCTS = (
    ("Tata Salt 1 kg", "GRC-SALT-1KG", "890100100101", "2501", 0, "28.00", "24.50", "pcs", 20, 120),
    ("Aashirvaad Shudh Chakki Atta 5 kg", "GRC-ATTA-5KG", "890100100202", "1101", 5, "285.00", "255.00", "pcs", 10, 40),
    ("India Gate Basmati Rice Classic 1 kg", "GRC-RICE-1KG", "890100100303", "1006", 5, "199.00", "172.00", "pcs", 10, 35),
    ("Tata Sampann Toor Dal 1 kg", "GRC-TOOR-1KG", "890100100404", "0713", 5, "189.00", "165.00", "pcs", 10, 30),
    ("Tata Sampann Moong Dal 500 g", "GRC-MOONG-500G", "890100100505", "0713", 5, "98.00", "84.00", "pcs", 8, 25),
    ("Madhur Pure Sugar 1 kg", "GRC-SUGAR-1KG", "890100100606", "1701", 5, "55.00", "48.00", "pcs", 20, 60),
    ("Fortune Besan 500 g", "GRC-BESAN-500G", "890100100707", "1106", 5, "70.00", "60.00", "pcs", 8, 20),
    ("Fortune Sunlite Sunflower Oil 1 L", "GRC-SUNOIL-1L", "890100100808", "1512", 5, "165.00", "148.00", "pcs", 10, 45),
    ("Patanjali Kachi Ghani Mustard Oil 1 L", "GRC-MUSTOIL-1L", "890100100909", "1514", 5, "175.00", "156.00", "pcs", 8, 4),
    ("Amul Taaza Toned Milk 500 ml", "DRY-MILK-500ML", "890100201005", "0401", 0, "28.00", "26.00", "pcs", 20, 48),
    ("Amul Butter 100 g", "DRY-BUTTER-100G", "890100201106", "0405", 5, "58.00", "52.00", "pcs", 10, 30),
    ("Amul Pure Ghee 1 L", "DRY-GHEE-1L", "890100201207", "0405", 5, "650.00", "590.00", "pcs", 5, 12),
    ("Amul Cheese Slices 200 g", "DRY-CHEESE-200G", "890100201308", "0406", 5, "145.00", "128.00", "pcs", 6, 3),
    ("Mother Dairy Paneer 200 g", "DRY-PANEER-200G", "890100201409", "0406", 0, "95.00", "84.00", "pcs", 5, 15),
    ("Farm Fresh Eggs (6 pcs)", "DRY-EGGS-6", "890100201500", "0407", 0, "48.00", "40.00", "pack", 6, 24),
    ("Britannia Milk Bread 400 g", "BKY-BREAD-400G", "890100301601", "1905", 0, "45.00", "39.00", "pcs", 8, 10),
    ("Tata Tea Premium 500 g", "BEV-TEA-500G", "890100401702", "0902", 5, "285.00", "250.00", "pcs", 8, 20),
    ("Nescafe Classic Coffee 50 g", "BEV-COFFEE-50G", "890100401803", "2101", 5, "185.00", "162.00", "pcs", 6, 18),
    ("Thums Up 750 ml", "BEV-THUMSUP-750ML", "890100402010", "2202", 40, "40.00", "33.00", "pcs", 12, 48),
    ("Sprite 750 ml", "BEV-SPRITE-750ML", "890100402111", "2202", 40, "40.00", "33.00", "pcs", 12, 36),
    ("Parle-G 100 g", "SNK-PARLEG-100G", "890100501904", "1905", 5, "10.00", "8.40", "pcs", 50, 200),
    ("Britannia Good Day Cashew 200 g", "SNK-GOODDAY-200G", "890100502005", "1905", 5, "40.00", "34.00", "pcs", 15, 50),
    ("Maggi 2-Minute Masala Noodles 280 g", "SNK-MAGGI-280G", "890100502106", "1902", 5, "56.00", "49.00", "pcs", 20, 70),
    ("Haldiram's Aloo Bhujia 200 g", "SNK-BHUJIA-200G", "890100502207", "2106", 5, "55.00", "47.00", "pcs", 12, 40),
    ("Cadbury Dairy Milk 50 g", "SNK-DAIRYMILK-50G", "890100502308", "1806", 5, "50.00", "43.00", "pcs", 20, 60),
    ("Kissan Mixed Fruit Jam 500 g", "SNK-JAM-500G", "890100502409", "2007", 5, "165.00", "145.00", "pcs", 6, 14),
    ("Everest Turmeric Powder 100 g", "SPC-HALDI-100G", "890100602500", "0910", 5, "38.00", "32.00", "pcs", 10, 30),
    ("MDH Deggi Mirch 100 g", "SPC-MIRCH-100G", "890100602601", "0904", 5, "82.00", "71.00", "pcs", 5, 2),
    ("Everest Garam Masala 100 g", "SPC-GARAM-100G", "890100602702", "0910", 5, "88.00", "76.00", "pcs", 6, 22),
    ("Lifebuoy Total 10 Soap 125 g", "HHC-SOAP-125G", "890100702803", "3401", 5, "38.00", "32.00", "pcs", 12, 48),
    ("Colgate Strong Teeth 200 g", "HHC-COLGATE-200G", "890100703106", "3306", 5, "110.00", "95.00", "pcs", 8, 30),
    ("Surf Excel Easy Wash 1 kg", "HHC-SURF-1KG", "890100702904", "3402", 18, "140.00", "122.00", "pcs", 8, 25),
    ("Vim Dishwash Bar 300 g", "HHC-VIM-300G", "890100703005", "3402", 18, "30.00", "25.00", "pcs", 10, 5),
    ("Harpic Power Plus 500 ml", "HHC-HARPIC-500ML", "890100703207", "3402", 18, "99.00", "84.00", "pcs", 6, 18),
)

# (name, phone, email, GSTIN, address)
CUSTOMERS = (
    ("Sunita Kulkarni", "+91 98220 11223", "sunita.kulkarni@example.com", None, "Flat 12, Shivaji Nagar, Pune 411005"),
    ("Arjun Mehta", "+91 99700 44556", None, None, None),
    ("Shree Ganesh Caterers", "+91 20 2445 6789", "accounts@shreeganesh.example", "27AAKFS1234L1Z9", "Plot 7, Market Yard, Pune 411037"),
    ("Fatima Shaikh", "+91 98903 77889", None, None, "Kondhwa, Pune 411048"),
    ("Vikram Joshi", "+91 97654 32109", "vikram.joshi@example.com", None, None),
)

# The held cart: (sku, quantity), for the first customer, parked by the cashier. Its bill has GST at 0, 5 and 40%.
HELD_CART = (("GRC-ATTA-5KG", 1), ("GRC-SALT-1KG", 2), ("SNK-PARLEG-100G", 6), ("DRY-BUTTER-100G", 1), ("BEV-THUMSUP-750ML", 1))
HELD_LABEL = "Back in 10 minutes"


def ean13(first_twelve: str) -> str:
    """The 13-digit EAN: the 12 digits and their check digit (weights 1 and 3 from the left)."""
    if len(first_twelve) != 12 or not first_twelve.isdigit():
        raise ValueError(f"Not 12 digits: {first_twelve!r}")
    total = sum(int(digit) * (3 if index % 2 else 1) for index, digit in enumerate(first_twelve))
    return first_twelve + str((10 - total % 10) % 10)


def seed_demo() -> list[str]:
    """Adds whatever of the demo data is missing, so it is safe to re-run. Returns what it did."""
    done = []
    owner = find_user_by_email(OWNER_EMAIL)
    if owner is None:
        # Verified, so the demo users sign in straight away (DESIGN.md 3.7).
        store = Store(**STORE, email_verified_at=utcnow())
        db.session.add(store)
        db.session.flush()
        store.store_code = store_code(store.id)
        done.append(f"Store {store.business_name} ({store.store_code})")
    else:
        store = owner.store
        if store.email_verified_at is None:
            store.email_verified_at = utcnow()
            done.append(f"{store.business_name}'s email verified")

    users = {}
    for email, name, role in USERS:
        user = find_user_by_email(email)
        if user is None:
            user = User(store_id=store.id, email=email, password_hash=hash_password(DEMO_PASSWORD), display_name=name, role=role)
            db.session.add(user)
            db.session.flush()
            done.append(f"{role} {email}")
        users[role] = user

    # Also for a demo cashier seeded before PINs existed. A PIN changed since is kept.
    cashier = users[Role.CASHIER]
    if cashier.role == Role.CASHIER and cashier.pin_hash is None:
        pins.set_pin(cashier, DEMO_PIN)
        done.append(f"PIN {DEMO_PIN} for {cashier.email}")

    products = {}
    added = 0
    for name, sku, digits, hsn, gst, price, cost, unit, reorder, stock in PRODUCTS:
        product = db.session.scalars(
            select(Product).where(Product.store_id == store.id, func.lower(Product.sku) == sku.lower())
        ).first()
        if product is None:
            product = Product(
                store_id=store.id,
                name=name,
                sku=sku,
                barcode=ean13(digits),
                hsn_code=hsn,
                gst_rate=Decimal(gst),
                selling_price=Decimal(price),
                cost_price=Decimal(cost),
                unit=unit,
                reorder_level=reorder,
                stock_on_hand=0,
                is_active=True,
            )
            db.session.add(product)
            db.session.flush()
            apply_movement(product, MovementKind.OPENING, stock, users[Role.OWNER], reference="Opening stock")
            added += 1
        products[sku] = product
    if added:
        done.append(f"{added} products")

    customers = []
    added = 0
    for name, phone, email, gst_number, address in CUSTOMERS:
        customer = db.session.scalars(select(Customer).where(Customer.store_id == store.id, Customer.phone == phone)).first()
        if customer is None:
            customer = Customer(store_id=store.id, name=name, phone=phone, email=email, gst_number=gst_number, address=address)
            db.session.add(customer)
            added += 1
        customers.append(customer)
    if added:
        done.append(f"{added} customers")

    has_held_cart = db.session.scalar(
        select(Cart.id).where(Cart.store_id == store.id, Cart.status == CartStatus.HELD).limit(1)
    )
    if has_held_cart is None:
        cart = Cart(
            store_id=store.id,
            status=CartStatus.HELD,
            customer=customers[0],
            label=HELD_LABEL,
            created_by_id=cashier.id,
            updated_by_id=cashier.id,
            held_at=utcnow(),
        )
        for position, (sku, quantity) in enumerate(HELD_CART, start=1):
            product = products[sku]
            cart.lines.append(CartLine(product=product, quantity=quantity, unit_price=product.selling_price, position=position))
        db.session.add(cart)
        done.append("a held cart")

    db.session.commit()
    return done


def register_commands(app) -> None:
    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Loads the demo store, staff (password Demo@123), products, customers and a held cart. Safe to re-run."""
        done = seed_demo()
        click.echo(("Added: " + ", ".join(done) + ".") if done else "The demo data is already there.")
        click.echo(f"Sign in as {OWNER_EMAIL}, {MANAGER_EMAIL} or {CASHIER_EMAIL} with {DEMO_PASSWORD}.")
        click.echo(
            f"On a PC set up as a till (Settings > This till, as the owner or manager), the cashier's PIN is {DEMO_PIN}."
        )

    @app.cli.command("init-dev-db")
    def init_dev_db_command():
        """Development only: creates the tables directly, without migrations (for SQLite). Use `db upgrade` otherwise."""
        db.create_all()
        where = db.engine.url.render_as_string(hide_password=True)
        if is_sqlite(current_app):
            # Empty stand-ins in the attached supplier and retailer databases, so the Receive Stock screens and the
            # delivery location list work (with nothing to import).
            supplier_tables.metadata.create_all(db.engine)
            retailer_tables.metadata.create_all(db.engine)
            where = db.engine.url.database
        click.echo(f"Created the tables in {where}.")
