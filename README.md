# Sales Service

_Last updated: 25 December 2026._

Backend for **Sales Hub**, the point-of-sale portal of the GodaamPe app (`src/Portals/SalesHub`). It handles store registration (verified by a code emailed to the owner), staff sign-in (email and password, or for cashiers a PIN on a PC set up as a till), password reset by emailed code, users and roles, products and stock, customers, server-side carts with discounts, payment and GST invoices, receiving stock from invoices the store accepted in the Retailer Portal, Export My Data and Delete My Data. It implements sections 2–5 and 7 of [docs/sales-hub/DESIGN.md](../docs/sales-hub/DESIGN.md), which is the contract with the client: change that document first when the API changes.

**Stack:** Python 3.12+, Flask 3, Flask-SQLAlchemy, Flask-Migrate (Alembic), Flask-JWT-Extended, PostgreSQL (psycopg2), the same as [retailer-service](../retailer-service/README.md). The one outgoing call (to retailer-service, when linking) and sending email (SMTP) use the standard library.

## What it owns and what it reads

The service shares the PostgreSQL database with the Retailer and Supplier services. It has its own schema, `sales`, and its own login, `sales_svc`.

| Data | Schema | This service can |
|---|---|---|
| stores, users, email_codes, tills, products, stock_movements, customers, carts, cart_lines, invoices, invoice_lines, payments, supplier_product_links, received_purchase_invoices, received_purchase_lines | `sales` | Everything (it owns them and runs their migrations) |
| suppliers (`id`, `company_name`), products (`id`, `barcode`), invoices, invoice_lines (the columns in `supplier_tables.py`) | `supplier` | Read those columns only, for importing invoices |
| retailers (`id`, `address`, `city`), retailer_locations, order_deliveries (the columns in `retailer_tables.py`) | `retailer` | Read those columns only, to choose the store's delivery location and offer only the invoices delivered there |

Every query is scoped to the signed-in user's store, taken from the user row, never from the request (on the till routes, the store of the till whose key was sent). Another store's ids are "not found" (404).

## Roles

Every user belongs to one store and has one role. The role is read from the database on every request, so a change applies to the user's next request.

| Action | Owner | Manager | Cashier |
|---|---|---|---|
| Sell: search, scan, carts (new, hold, resume, cancel), customer on the sale, payment | ✓ | ✓ | ✓ |
| Discounts | Any | Any | Up to the store's `cashierMaxDiscountPercent` (default 10%) |
| Customers; invoices; products and stock (view) | ✓ | ✓ | ✓ |
| Products: add, edit, deactivate; adjust stock; receive stock (by hand or from Retailer invoices) | ✓ | ✓ | 403 "Only a manager or the owner can do that." |
| Users (including setting or removing a cashier's PIN); store details and settings; Retailer Portal link and delivery location; listing and removing tills | ✓ | 403 "Only the store's owner can do that." | 403 |
| Set up a PC as a till for PIN sign-in, or turn it off there | ✓ | ✓ | 403 "Only a manager or the owner can do that." (turning it off needs only the till key) |
| Change own password | ✓ | ✓ | ✓ |
| Export My Data (any section) | ✓ | 403 "Only the owner can export the store's data." | 403 |
| Delete My Data, with their own password | ✓ (closes the store for good) | 403 "Only the owner can delete the store's data." | 403 |
| Sign in with a PIN on a till; change own PIN | 403 `pin_unavailable` / 400 "Only cashiers sign in with a PIN." | the same | ✓ |
| Reset a forgotten password with an emailed code (signed out) | ✓ | ✓ | ✓ |

The owner is the person who registered the store. The owner can't be demoted or deactivated; new users are Managers or Cashiers. Emails are unique across all Sales Hub users.

## Business rules in short

- **Money:** `Decimal`, 2 places, rounded half-up at every step. Selling prices include GST at the product's rate: any rate from 0 to 100% with up to 2 decimals, with no fixed list of slabs (they change: September 2025 removed 12% and 28% for most goods and added 40%). The client suggests 0, 5, 18 and 40; a rate below 0, above 100 or with more than 2 decimals gets 400 "Enter a GST rate from 0 to 100%.". `pricing.py` holds the whole calculation as pure functions, used for both cart totals and invoices:
  - line: `gross = price × qty`; line discount (Percent of gross, or Amount), capped at gross; `net = gross − discount`;
  - bill discount on `Σ net`, capped at it, shared across lines in proportion to their net, the last line with a net taking the rounding remainder;
  - `final = net − share`; `taxable = final / (1 + rate/100)`; `tax = final − taxable`; `cgst = tax / 2` rounded; `sgst = tax − cgst`.
- **Cashier discount limit:** after a cashier sets or changes a discount, the cart's `discountTotal / subtotal` must not exceed the store's limit: 403 "Discounts over 10% need a manager or the owner.". Removing a discount, or sending an unchanged one with a new quantity, isn't checked. Managers and the owner have no limit.
- **Carts:** `Open` → `Held` (needs a line; optional label) → `Open` again (resume, from any till); `Open`/`Held` → `Cancelled`; `Open` → `Completed` by checkout. Only Open carts change. A line keeps the selling price from when it was added. "Mine" (`GET api/carts?status=Open&mine=true`) means the carts the user changed last, so a resumed cart belongs to whoever resumed it.
- **Stock:** every change is a movement (`Opening`, `Received`, `ReceivedFromInvoice`, `Sale`, `Adjustment`) with the balance after it. Adding to a cart beyond stock is refused (409 "Only 3 pcs of Parle-G 100 g in stock."), and checked again at payment under row locks. An adjustment can't go below zero.
- **Checkout** (one transaction, with the cart, its products and the store row locked): every payment > 0; card + UPI ≤ the grand total; all payments ≥ the grand total (cash over it is the change); a 0 total needs none. Then the next invoice number (`INV-000001`, per store), an invoice with copies of the store, customer, cashier and lines, the payments, `Sale` movements, and the cart Completed.
- **Business name:** set when registering and never changed: `PUT api/store` doesn't need `businessName` (left out, null, blank or the same name keeps it) and refuses any other with 400 "The business name can't be changed after registering." (`check_business_name_kept` in `auth/validation.py`).
- **Store GSTIN:** optional at registration and on the Store page (a store below the GST threshold has none); blank is kept as NULL and sent as `""`, anything else must be a GSTIN (DESIGN.md 3.7).
- **Customers:** name required; phone unique in the store when given; GSTIN checked like registration.
- **Store logo:** registration takes an optional `logo: { contentType, data }`: `image/png` or `image/jpeg`, the file in base64, 1 byte to 512 KB (`LOGO_MAX_BYTES` in `config.py`), starting with the bytes of the type given (PNG `89 50 4E 47 0D 0A 1A 0A`, JPEG `FF D8 FF`). Anything else is 400 "Registration failed" with "The logo must be a PNG or JPEG image.", "The logo isn't valid base64.", "The logo is empty." or "The logo must be 512 KB or smaller.". It is kept on the store row (`logo`, `logo_content_type`; never in the store's JSON) and served to any of the store's users by `GET api/store/logo` (the bytes, their `Content-Type`, `Cache-Control: no-store`; 404 "The store has no logo."), which the app calls after every sign-in for its sign-in page. The owner uploads one later (a store that skipped it at registration), replaces it or removes it from the Store page: `PUT api/store/logo` with a `{ contentType, data }` body (the same checks and messages, title "Logo not saved"; 204) and `DELETE api/store/logo` (204, also when there was none).

## Registration, email verification and password reset

DESIGN.md 3.7 has the rules; in short:

- **Registering** (`POST api/auth/register`) creates the store and its Owner, **pending**: `stores.email_verified_at` is NULL. It emails the owner a 6-digit code and answers 201 `{ email, verificationEmailSent }` (false when the email couldn't be sent), with no store id or code.
- **Privacy consent:** the app sends a registration only once the person has accepted the GodaamPe Privacy Policy, with `privacyPolicyVersion` (the version accepted, e.g. `2026-12-07`) and `marketingOptIn` (promotional offers and new product launches; optional, default false). `privacyPolicyVersion` missing, null, not a string, blank, or over 32 characters after trimming is 400 "Registration failed" with "Accept the privacy policy to register."; a `marketingOptIn` that isn't `true` or `false` (null, `0`, `1` and `"true"` aren't; only a missing one counts as false) is 400 "marketingOptIn must be true or false.", the same as retailer-service and supplier-service. Both are checked with the other fields (`auth/validation.py` `read_privacy_consent`), before anything is saved or emailed. The store row keeps the trimmed version, the time it was accepted (`utcnow()`) and the opt-in (`privacy_policy_version`, `privacy_policy_accepted_at`, `marketing_opt_in`); no response includes them. Stores from before migration `0008` and the demo store have NULL, NULL and false.
- **Verifying** (`POST api/auth/verify-email` with `{ email, code }`) sets `email_verified_at` and answers `{ email, storeCode }`. It doesn't sign in. In Sales Hub the store's registration is what gets verified: staff, created by the owner of a verified store, never verify.
- **Signing in to a pending store** is refused after the password and deactivated checks: 403 with `code` `email_not_verified`. A new code goes out unless one went out within the cooldown; the message says which.
- **Registering again with a pending store's email** replaces that registration in place (details, owner's name and password, logo and privacy consent as sent; same id and code). A verified store's email (owner or staff) is still 409.
- **Resend** (`POST api/auth/verify-email/resend`) and **reset request** (`POST api/auth/password-reset/request`) answer 204 whether or not the email is known, so they reveal nothing. A reset code goes to any active user, owner or staff. **Reset confirm** (`POST api/auth/password-reset/confirm` with `{ email, code, newPassword }`) sets the password, ends every session the user has (`token_version`), and verifies a pending store's owner. It doesn't sign in.
- **Codes** (`auth/email_codes.py`, table `email_codes`): `secrets.randbelow`, 6 digits, one row per user and purpose (`verify`, `reset`), a new code replacing the old. Stored only as `HMAC-SHA256(JWT_SECRET_KEY, "{purpose}:{user_id}:{code}")`, compared in constant time. They last `EMAIL_CODE_TTL_MINUTES` (15) and die after `EMAIL_CODE_MAX_ATTEMPTS` (5) wrong tries, each try committed even though the request fails. Another can be asked for after `EMAIL_CODE_RESEND_SECONDS` (60), otherwise 429 (registering has no cooldown). When the email can't be sent, the code is deleted again (503 on resend and reset request; `verificationEmailSent: false` on registering).
- **Errors the app tells apart** carry an extension member `code` in the problem details: `email_not_verified` (403), `invalid_code` (400; also an unknown email), `already_verified` (409), `too_many_requests` (429), `email_not_sent` (503). Wording in DESIGN.md 5.1.
- **Email** (`common/mail.py`): over SMTP (`MAIL_SMTP_SECURITY` `starttls`, `ssl` or `none`; a login when `MAIL_SMTP_USERNAME` is set; certificates checked). Each email is plain text with an HTML version: the GodaamPe logo with its tagline above the same words, the code in bold. The logo is `common/godaampe-logo.png`, embedded in the email (email clients don't show SVG); `pwsh eng\Generate-EmailLogo.ps1` makes it from the app's `GodaamPeLogo.svg`. Without `MAIL_SMTP_HOST` the whole plain-text email, code included, is logged as a warning ("Email not sent: MAIL_SMTP_HOST is not set. ...") so local development needs no mail server. An SMTP failure is logged without the body.

## PIN sign-in on a till

DESIGN.md 3.9 has the rules; in short:

- **Tills** (`tills/`, table `tills`): an owner or manager, signed in on the PC, sets it up with `POST api/tills` `{ name }` (1 to 60 characters after trimming, else 400 "Give the till a name of up to 60 characters.") and gets 201 `{ id, name, tillKey }`. The key is `secrets.token_urlsafe(32)` (32 random bytes, URL-safe base64, 43 characters) and is sent this once: the service keeps only its SHA-256 (hex, `tills.key_hash`, unique). The owner lists the store's tills (`GET api/tills`: name, who set it up, when, the last PIN sign-in there; most recently used first, never used last, newest first) and removes any of them (`DELETE api/tills/{id}`, for example a lost PC; 404 "The till could not be found."). The PC turns PIN sign-in off with `DELETE api/tills/current`. A removed till's row is deleted, so its key stops working at once.
- **The till key** goes in the `X-Till-Key` header and works only on `GET` and `DELETE api/tills/current` and `POST api/auth/pin-login`, which take it instead of a bearer token. Missing, unknown or removed: 401 `till_not_recognised` ("This PC isn't set up for PIN sign-in any more. Sign in with your email and password."), and the app forgets the key. `GET api/tills/current` answers `{ tillId, tillName, store, cashiers: [{ id, displayName, pinLocked }] }`: the store's active cashiers who have a PIN, by name, and nothing else about them.
- **PINs** (`auth/pins.py`; `users.pin_hash`, `pin_failed_attempts`, `pin_locked_at`): cashiers only. 4 to 6 digits (400 "A PIN is 4 to 6 digits."), not all one digit and not a straight run up or down such as `1234` or `987654` (400 "Choose a PIN that isn't all one digit or a run like 1234."; runs don't wrap past 9, so `7890` is allowed). Hashed like passwords (`PASSWORD_HASH_METHOD`). The owner sets or replaces a cashier's PIN with `PUT api/users/{id}/pin` `{ pin }`, which also clears a lock, and removes it with `DELETE api/users/{id}/pin`; both answer the `User`. For an owner or manager: 400 "Only cashiers sign in with a PIN.". Making a cashier a Manager removes their PIN. A cashier changes their own with `PUT api/auth/pin` `{ currentPin, newPin }` (204; the new PIN's rules are checked first, so a slip in it costs no try; 409 "You don't have a PIN yet. Ask the store's owner to set one."; 400 "Only cashiers sign in with a PIN." for anyone else). Setting or changing a PIN ends no session, password changes and resets don't touch it, and deactivating a cashier keeps it but takes them off every till's list. `User` carries `hasPin` and `pinLocked`, always false for owners and managers.
- **Signing in** (`POST api/auth/pin-login` `{ userId, pin }`) is checked in this order: the till key (401 `till_not_recognised`); a cashier of the till's store with a PIN (403 `pin_unavailable`, also for another store's ids); active (403 "This account has been deactivated. Ask your store's owner."); not locked (403 `pin_locked`); the PIN. It answers exactly like `POST api/auth/login`, with the same kind of token and session, and sets `users.last_sign_in_at` and `tills.last_used_at`.
- **Wrong PINs:** every wrong PIN counts, at sign-in or when changing it, and so does anything that isn't 4 to 6 digits; a right one resets the count. The user's row is locked (`SELECT … FOR UPDATE`) while a PIN is checked and the count goes up in SQL, so guesses sent at the same moment are checked one at a time and all counted, each committed even though its request fails. Until the lock: 401 `wrong_pin` at sign-in or 400 `wrong_pin` when changing it, "Wrong PIN. {n} more wrong tries will lock it." ("1 more wrong try" when one is left). The `PIN_MAX_ATTEMPTS`th (5) wrong PIN in a row sets `pin_locked_at`: PIN sign-in and changing the PIN get 403 `pin_locked` until the owner sets a new PIN. Email and password still work.

## Sessions

Signing in, with a password or with a PIN on a till, returns one access token (a JWT, `JWT_EXPIRES_HOURS`, default 12: a shift). There are no refresh tokens: staff sign in again after it expires.

- Tokens carry `aud=sales-hub` and `iss=sales-service`, so a Retailer or Supplier token is never accepted.
- Each token carries the user's `token_version`, checked against `users.token_version` on every request. Deactivating a user, an owner's password reset, a password change, a forgotten-password reset and Delete My Data each move it on, so every session the user has ends on its next request (401 "Your session has expired. Please sign in again."). A token of a closed store's user (Delete My Data by the owner) is refused too.
- **A password change ends the session that made it too** (the response is 204, with no new token): the client signs in again with the new password.
- A deactivated user's sign-in gets 403 "This account has been deactivated. Ask your store's owner."

## Receiving stock from Retailer invoices

The store can be linked to its own Retailer Portal account and then receive the invoices it accepted from its suppliers as stock. Goods bought through the Retailer Portal can be sold only once they are received here (DESIGN.md 3.8).

- **Linking (owner):** `POST api/store/retailer-link` with the Retailer Portal email and password. `retailer_link.py` calls `POST {RETAILER_SERVICE_URL}api/auth/login`, keeps the retailer's id, code and business name, and signs straight out (`POST api/auth/logout` with the refresh token). The password is never stored. Wrong details: 400; an account that hasn't verified its email yet (retailer-service answers 403 with `code` `email_not_verified`, read from the error body): 400 "That Retailer Portal account hasn't verified its email address yet. Sign in to the Retailer Portal once to verify it, then link again."; retailer-service unreachable, failing, or answering something that isn't HTTP or is cut off: 502; `RETAILER_SERVICE_URL` unset: 503. Linking another account clears the delivery location.
- **Delivery location (owner):** `GET api/store/retailer-link/delivery-locations` lists the retailer's business address and its Store locations; `PUT api/store/retailer-link/delivery-location` with `{ type: "Profile" }` or `{ type: "Store", locationId }` saves which one this store is. Warehouses are refused (400). A location belongs to one Sales Hub store at most (409; a partial unique index on `stores` backs it).
- **Which invoices:** rows of the supplier service's `invoices` for that retailer with status `Accepted` whose order (`invoices.order_id`) has its `retailer.order_deliveries` row at the store's location. For the business address that includes orders with no delivery row (placed before delivery locations existed). An invoice belongs to the store that first receives from it or closes a line of it (`received_purchase_invoices`, unique on the supplier invoice), and each unit is received once in total. A partly received invoice stays offered to that store whatever delivery location it chooses later. No location chosen: 409; the chosen location deleted in the Retailer Portal: 409.
- **In parts:** each line's quantity still to receive is invoiced − received − closed (`received_purchase_lines`, one row per supplier invoice line). An invoice is `NotReceived` (no row), `PartlyReceived`, or `Received` once nothing is left; `received=false` lists the first two, `received=true` the store's Received ones.
- **Waiting count:** `GET api/purchase-invoices/waiting-count` → `{ count }`, 0 when nothing can be offered; the client's menu badge.
- **Suggestions,** in order: the product that supplier product went into last time (`supplier_product_links`); a product with the supplier product's barcode; a product whose SKU is the supplier's product code (any case). The list's `canReceiveAll` is true when every line with something left has an active suggestion.
- **Receiving (manager or owner),** in one transaction: any new products, `ReceivedFromInvoice` movements (reference: the supplier's invoice number), each product's cost price set to the line's unit price, the links remembered, the quantities added to the lines, and the invoice marked Received when nothing is left. A line takes 1 up to what it has left (400 above that; 409 when nothing is left). A new product's SKU or barcode that another product has is a 409, as in Add Product, including one another save takes while this one runs (the flush is caught, `commit_product_changes`); nothing is received. **Receive All** (`POST …/receive-all`) does the same with what every line has left, into its suggestion, and is refused (409) if one of those lines has none or its product is inactive.
- **Closing a line (manager or owner):** `POST …/lines/{lineId}/close` with `{ reason, note }` (`ShortDelivered`, `Damaged`, `ReturnedToSupplier`, or `Other` with a note; notes up to 200 characters). It closes all the line has left, changes no stock, records who and when, and returns the invoice.
- **Two tills at once:** the first receive or close of an invoice inserts its `received_purchase_invoices` row, and a second one waits on the unique index and gets 409. Later ones lock that row (`SELECT … FOR UPDATE`) and check the quantities again under the lock, so two tills can't receive the same units.

The service reads the supplier and retailer tables directly, but only the columns `sql/02_purchase_access.sql` and `sql/03_retailer_access.sql` grant (`supplier_tables.py` and `retailer_tables.py` list them; nothing selects whole rows). The supplier's name comes from `supplier.suppliers.company_name`, the column behind retailer-service's supplier directory view; reading it with a column grant avoids depending on that view. If the supplier service or retailer-service changes these columns, update the tables module, its stand-in in `tests/` and the script, and re-run it.

## Export My Data

`GET api/auth/me/export?sections=` (`exports/service.py`; DESIGN.md 3.7 and 5.3) answers the store's data, for its owner, as plain tables, `{ sheets: [{ name, columns, rows }] }`; the app writes them into an Excel workbook. The retailer and supplier services answer the same shape.

- **Who:** the owner only, any section. A manager or cashier gets 403 "Only the owner can export the store's data.", whatever they ask for: the role is checked before `sections` is read.
- **`sections`:** comma-separated ids, spaces around them ignored, repeats allowed; omitted or empty, every section. Any other id (ids are lower case) is 400 "Unknown export section: {id}.". Both refusals are titled "Export failed" and have no `code`.
- **Sheets** come in the order below, whatever order the sections are asked in. A section with no data still has its sheets, with columns and no rows.
- **Cells:** a string, a number or null (empty). Money, rates and quantities are numbers; yes/no values are `"Yes"` / `"No"`; times are `"YYYY-MM-DD HH:MM:SS"` in UTC, in columns (and Account fields) whose name ends ` (UTC)`; empty text is null; enums are written as the app shows them (`Opening stock`, `Received from invoice`, `UPI`, `Partly received`, `Short delivered`…).
- **Never in an export:** password or PIN hashes (whether a cashier has a PIN is worked out in SQL), token versions, till keys, email codes, the logo's bytes (only whether there is one) or another store's rows. Every query names its columns and is scoped to the user's store.
- **Statements:** one per sheet, the Account sheet none (the user and the store come with every request), never one per row: 10 for an owner's full export, however much the store holds, and 1 (the signed-in user) for a manager's or cashier's refusal (`tests/test_export.py`). The response carries `Cache-Control: no-store`.

| Section | Sheet | Columns (rows in this order) |
|---|---|---|
| `account` | Account | `Field`, `Value`. The owner: Store code, Store name, Contact person, Email, Phone, Address, City, State, Country, Postal code, GSTIN, Receipt footer, Cashier discount limit (%), Retailer Portal account, Retailer Portal business name, Retailer Portal linked (UTC), Delivery location (the four empty while not linked), Logo, Registered (UTC), Email verified (UTC), Privacy policy version, Privacy policy accepted (UTC), Promotional offers, Your name, Your email, Your role |
| `users` | Users | Name, Email, Role, Active, Has a PIN, Added (UTC), Last signed in (UTC). The owner first, then by name, as `GET api/users` |
| `products` | Products | SKU, Barcode, Name, HSN code, GST rate (%), Selling price (incl. GST), Cost price, Unit, Stock on hand, Reorder level, Low stock, Active, Added (UTC), Updated (UTC). Inactive ones too; by name |
| `stock` | Stock movements | Product, SKU, Kind, Quantity change, Balance after, Reference, Note, User, When (UTC). Every product's, oldest first |
| `customers` | Customers | Name, Phone, Email, GSTIN, Address, Added (UTC). By name |
| `sales` | Sales | Invoice number, Date (UTC), Cashier, Customer, Customer phone, Customer GSTIN, Customer address, Items, Subtotal, Discount, Taxable value, CGST, SGST, Grand total, Paid, Change. One row per invoice, oldest first, as issued (the invoice's own copies of the customer and cashier) |
| | Sale lines | Invoice number, Product, SKU, HSN code, Unit, Quantity, Unit price, Discount, GST rate (%), Taxable value, CGST, SGST, Line total. In invoice order |
| | Payments | Invoice number, Method, Amount, Reference. In invoice order |
| `purchases` | Purchases | Invoice number, Supplier, Invoice date (UTC), Grand total, Status, Receiving started (UTC), Started by, Receiving finished (UTC). The Retailer invoices this store has received from, in part or in full, in the order it started them |
| | Purchase lines | Invoice number, Product code, Product, Quantity invoiced, Unit price (before tax), Quantity received, Quantity closed, Left to receive, Close reason, Close note, Closed by, Closed (UTC). Every line of those invoices invoiced at more than 0, as the app lists them; Quantity received and closed are empty for invoices received before migration `0003`, which kept no line quantities |

Former users (Delete My Data) aren't on the Users sheet, as they aren't in `GET api/users`.

## Delete My Data

`POST api/auth/me/delete` with `{ "password": "..." }` (`deletion/service.py`; DESIGN.md 3.7 and 5.3) lets the store's owner delete the store's account and data in the app (the privacy policy's 6.2).

- **Who:** the **owner** only, with their own password; it closes the store for good (`stores.deleted_at`). A **manager or cashier** gets 403 "Only the owner can delete the store's data." whatever they send, before the body or password is looked at, and nothing changes: they ask the owner.
- **Refusals** (title "Data not deleted", no `code`; nothing changes): 403 for a manager or cashier (above); 400 for no body, or a password that is missing, blank or not text: "Enter your password to delete your data."; 400 for the wrong password: "The password is incorrect.".
- **At once, permanent, in one transaction:** 204, and every session of the store's users ends then, the request's own included. It can't be undone.
- **Bulk statements only:** `UPDATE`/`DELETE … WHERE`, never a query or ORM delete per row: 14 (the signed-in user's `SELECT` included), whatever the store holds; a manager's or cashier's refusal reads only the signed-in user (`tests/test_delete_my_data.py`).
- **A former user** (every user of a closed store; or a manager or cashier who deleted their own user before Delete My Data became the owner's alone) keeps their row, because the store's bills, stock movements, carts, tills and purchases point at it, with nothing on it that says who they were: display name "Former user", email `deleted-user-{id}@deleted.invalid` (the `.invalid` domain is reserved, so no one can have it), `password_hash` `!deleted` (no password matches it: a real hash is `method$salt$hash`), no PIN, PIN lock or wrong-PIN count, no last sign-in, deactivated, `token_version` moved on, and their emailed codes deleted. Their bills show "Former user" as the cashier (`invoices.cashier_name`), and their movements, carts and tills show it through the row. Signing in with their old email answers exactly as for an unknown email (401 "Invalid email or password."), PIN sign-in is 403 `pin_unavailable`, and a reset code is never sent. The owner's Users list and the export's Users sheet leave former users out, and `PUT api/users/{id}`, `…/reset-password` and `…/pin` answer 404 for them, so the deletion can't be undone. Their email is free again.
- **A closed store:** every user of it, owner included, becomes a former user, so nobody signs in with a password or a PIN, and the service refuses any token of its users (401) even if one were still current. The email registers a new store.

What the owner's deletion does with each of the store's tables:

| Data | What happens | Why |
|---|---|---|
| `stores`: contact person, phone, email, receipt footer, logo, privacy consent, Retailer Portal link and delivery location | Erased: contact person and phone empty, email `deleted-{id}@deleted.invalid` (unique, so the real one can register again), footer empty, logo NULL, consent NULL and promotional offers off, link and location NULL (the location is free for another store) | Personal data, or business data nobody else needs |
| `stores`: code, business name, GSTIN, address, city, state, country, postal code | Kept, with `deleted_at` set (and the settings and invoice counter, which say nothing about anyone) | The store's identity as the seller on the bills, stock records and purchases kept below |
| `users` | Kept, each as a former user (above) | Bills, movements, carts, tills and purchases point at them |
| `email_codes` | Deleted | Personal, needed by no one |
| `tills` | Deleted, and their keys with them | PIN sign-in ends on every PC |
| `carts` not paid (Open, Held, Cancelled), and every cart's `cart_lines` | Deleted | Business data nobody needs: a bill keeps its own copy of its lines |
| `carts` paid (Completed) | Kept, without label or customer | Their bill points at them (`invoices.cart_id`) |
| `invoices` (bills), `invoice_lines`, `payments` | Kept as issued, but the seller's phone, email and receipt footer are emptied and the cashier is "Former user" | Tax invoices: India's GST law requires them kept for several years. The seller stays identified by business name, GSTIN and address; the customer's name, phone, GSTIN and address stay as the bill copied them when it was paid |
| `customers` no bill names | Deleted | Business data nobody needs |
| `customers` a bill names | Kept as "Former customer", with no phone, email, GSTIN or address | The bill's link holds (`invoices.customer_id`); the bill has its own copy of what it needs |
| `stock_movements` | Kept as they are | Stock records the GST law requires |
| `products` a stock movement or bill line refers to | Kept, deactivated | Named by the records kept |
| `products` nothing refers to | Deleted | Business data nobody needs |
| `supplier_product_links` | Deleted | Suggestions for receiving, needed by no one |
| `received_purchase_invoices`, `received_purchase_lines` | Kept as they are | Purchase records; the supplier's invoice stays received once in total |
| The supplier's and the Retailer Portal's tables | Not touched | The service only reads them |

From then on nobody reads what was kept through the API: no user of the closed store can sign in.

## Set up a database (Docker Postgres or RDS)

1. **As the database admin** (`postgres` in Docker, the master user on RDS), create the login and schema, once per environment:
   ```sh
   psql "$ADMIN_DATABASE_URL" -f sql/01_sales_schema.sql
   psql "$ADMIN_DATABASE_URL" -c "ALTER ROLE sales_svc PASSWORD '...'"
   ```
2. **As the owner of the supplier tables** (the supplier service's database user), grant the columns imports read. Safe to re-run; re-run it when `supplier_tables.py` reads another column:
   ```sh
   psql "$SUPPLIER_DATABASE_URL" -f sql/02_purchase_access.sql
   ```
   **As the owner of the retailer tables** (retailer-service's database user, after its migrations), grant the columns delivery locations read. Safe to re-run; re-run it when `retailer_tables.py` reads another column:
   ```sh
   psql "$RETAILER_DATABASE_URL" -f sql/03_retailer_access.sql
   ```
   Where every service connects as `postgres` (a local Docker setup), steps 1 and 2 still need running: the migration needs the `sales` schema, and the grants cost nothing.
3. **Configure:** copy `.env.example` to `.env`, then set `DATABASE_URL` (as `sales_svc`), a new `JWT_SECRET_KEY`, `RETAILER_SERVICE_URL` (retailer-service's base URL, for linking), and the `MAIL_*` settings of the SMTP server that sends the verification and reset codes (without `MAIL_SMTP_HOST` they go to the log).
4. **Migrate**, on every deploy:
   ```sh
   python -m venv .venv
   .venv\Scripts\activate          # Windows; on Linux/macOS: source .venv/bin/activate
   pip install -r requirements-dev.txt
   flask --app wsgi db upgrade
   ```
   Alembic keeps its version table in `sales.alembic_version`, so it never collides with the other services' migrations. A database without the `sales` schema fails here with `schema "sales" does not exist`: run step 1 first.

   Migration `0002` makes an invoice receivable once in total instead of once per store. It fails if two stores have already received the same invoice: decide which receipt stands, and remove the other's `received_purchase_invoices` row, before upgrading.

   Migration `0003` lets invoices be received in parts. Invoices received before it were received in one go: it marks them `Received`, finished when they were received. Their line quantities weren't recorded, so their lines show nothing received and nothing left. Downgrading drops the part-receiving records.

   Migration `0004` adds the store logo (`stores.logo`, `stores.logo_content_type`, both nullable). Stores registered before it have no logo; downgrading drops the logos.

   Migration `0005` adds email verification and password reset: `stores.email_verified_at` (nullable; every existing store is marked verified from its `created_at`, so nobody is locked out) and the `email_codes` table. It lives in the `sales` schema, which `sales_svc` owns, so it needs no grant. Downgrading drops the table and the column: pending registrations then become ordinary stores, and codes already sent stop working.

   Migration `0006` adds PIN sign-in on a till: `users.pin_hash` (nullable), `users.pin_failed_attempts` (default 0) and `users.pin_locked_at` (nullable), and the `tills` table. Existing users have no PIN until the owner sets one. It too lives in the `sales` schema and needs no grant. Downgrading drops the table and the columns: every till stops working and every PIN is forgotten.

   Migration `0007` adds one index, `ix_stock_movements_product_created_at` on `stock_movements (product_id, created_at, id)`, so a product's stock history is paged newest first in index order instead of sorting all of it. It changes no data; building it locks writes to `stock_movements` (sales) for as long as the build takes, which is short for a store's history. Downgrading drops it.

   Migration `0008` records the privacy consent given at registration: `stores.privacy_policy_version` (VARCHAR(32), nullable), `stores.privacy_policy_accepted_at` (nullable) and `stores.marketing_opt_in` (NOT NULL, server default false). Existing stores get NULL, NULL and false: they accepted no version and aren't opted in. It only adds columns (on PostgreSQL 11 and later the default doesn't rewrite the table) and needs no grant. Downgrading drops the three columns, and with them the consent recorded.

   Migration `0009` adds `stores.deleted_at` (nullable), set when the owner closes the store with Delete My Data. Every existing store gets NULL: open. It only adds a nullable column (no table rewrite, no lock beyond a moment's) and needs no grant. Downgrading drops it: a closed store then looks open again, but stays closed in effect, because its users are former users nobody can sign in as, and its erased data stays erased.

| Variable | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | PostgreSQL URL as `sales_svc`; `sqlite:///…` for local demos | required |
| `JWT_SECRET_KEY` | Signs access tokens; this service's own | required |
| `JWT_EXPIRES_HOURS` | Access-token lifetime | `12` |
| `SUPPLIER_SCHEMA` | Schema of the supplier service's tables | `supplier` |
| `RETAILER_SERVICE_URL` | retailer-service base URL, for linking | unset: linking returns 503 |
| `MAIL_SMTP_HOST` | SMTP server for the verification and reset codes | unset: emails go to the log |
| `MAIL_SMTP_PORT` | SMTP port | `587` |
| `MAIL_SMTP_USERNAME` / `MAIL_SMTP_PASSWORD` | SMTP login, when the server needs one | unset: no login |
| `MAIL_SMTP_SECURITY` | `starttls`, `ssl` (implicit TLS, e.g. port 465) or `none` | `starttls` |
| `MAIL_FROM` | From header; set it whenever SMTP is used | `GodaamPe <no-reply@localhost>` |
| `MAIL_TIMEOUT_SECONDS` | SMTP connect and send timeout | `10` |
| `MAIL_BACKEND` | Forces `smtp` or `log` (tests use `memory`); anything else stops the service starting | `smtp` with `MAIL_SMTP_HOST`, else `log` |
| `EMAIL_CODE_TTL_MINUTES` | How long a code works | `15` |
| `EMAIL_CODE_RESEND_SECONDS` | How soon another code can be asked for | `60` |
| `EMAIL_CODE_MAX_ATTEMPTS` | Wrong tries before a code dies | `5` |
| `PIN_MAX_ATTEMPTS` | Wrong PINs in a row that lock a cashier's PIN until the owner sets a new one | `5` |

## Run it

```sh
python run.py                                                # development, http://127.0.0.1:7201
docker build -t sales-service:local .
docker run --rm --env-file .env sales-service:local flask --app wsgi db upgrade
docker run --rm --env-file .env -p 7201:8000 sales-service:local
```

The multi-stage image contains only runtime dependencies and application code, runs as UID 10001, and checks `/health`. Run migrations as a one-off release step before starting the new image; the server does not migrate on startup. Ensure `DATABASE_URL` names a database reachable from inside the container (`localhost` means the container itself). Supply production secrets at runtime, never in the image.

Gunicorn runs with 3 processes of 4 threads each (`--worker-class gthread --threads 4`): a request waiting on the mail server or on retailer-service (`POST api/store/retailer-link`; up to 10 s each) holds one thread, not a whole process. The service keeps no state of its own between requests (token versions, carts, emailed codes and wrong-PIN counts are in the database), and each process's database pool (SQLAlchemy's default 5, plus up to 10 overflow) covers its 4 threads. Count 3 × 15 connections per pod at most when sizing PostgreSQL's `max_connections`.

`GET /health` returns `{"status": "ok"}`. The app's `SalesHub:Api:BaseUrl` defaults to `http://127.0.0.1:7201/`.

## GitHub Actions deployment

`.github/workflows/ci-cd.yml` runs the full test suite and builds, health-checks and scans the Docker image on pushes and
pull requests. A push to the repository's default branch publishes
`<DOCKER_USERNAME>/<DOCKER_REPOSITORY>:sales-service-<commit-sha>` to Docker Hub. GitOps manifest updates are
disabled, so the workflow does not deploy the image to the infrastructure repository.

Configure repository secrets `DOCKER_USERNAME` and `DOCKERHUB_TOKEN`, plus the repository variable `DOCKER_REPOSITORY`
(the Docker Hub repository name without the username). `DOCKERHUB_TOKEN` must be a Docker Hub access token with
permission to push images. The disabled GitOps steps do not require `DEPLOY_TOKEN`.

## Local demo on SQLite

No PostgreSQL needed. In `.env` (or the environment), with an absolute path:

```sh
DATABASE_URL=sqlite:///C:/Dev/sales-dev.db
JWT_SECRET_KEY=<any long random string>
```

```sh
flask --app wsgi init-dev-db    # development only: creates the tables directly, no migrations
flask --app wsgi seed-demo      # the demo store; safe to re-run
python run.py
```

Then sign in to Sales Hub as `owner@saleshub.demo`, `manager@saleshub.demo` or `cashier@saleshub.demo`, password `Demo@123`. The demo store is already verified. The cashier's PIN is `2580`: no till is seeded, so sign in as the owner or manager and turn PIN sign-in on in Settings › This till, and the sign-in page then offers PIN sign-in on that PC.

- Without `MAIL_SMTP_HOST`, a store registered in the app gets its verification code in the console where `python run.py` runs (a warning starting "Email not sent: MAIL_SMTP_HOST is not set."), and so do password reset codes.
- `init-dev-db` creates missing tables but doesn't change existing ones: a `sales-dev.db` made before migration `0008` lacks the stores' privacy consent columns (one made before `0006` also lacks the users' PIN columns, and one made before `0005` `stores.email_verified_at`). Delete it and run `init-dev-db` and `seed-demo` again.

- `seed-demo` loads **Sharma General Store** (`STR-000001`, GSTIN 27ABCDE1234F1Z5, Pune, cashier limit 10%), the three users (Rahul Sharma, Priya Patel, and Amit Kumar with PIN `2580`), 34 grocery and household products with EAN-13 barcodes (made up, `890` prefix), HSN codes and GST rates as after September 2025 (salt, fresh milk, paneer, eggs and bread 0%; most groceries, snacks and personal care 5%; cleaning products 18%; aerated drinks 40%), four of them low on stock, all with `Opening` movements; five customers (one with a GSTIN); and one held cart whose bill has GST at 0, 5 and 40%. It adds only what is missing.
- SQLite has no schemas: the sales tables go in the database file, the supplier tables in `sales-dev.supplier.db` beside it, attached on every connection as `supplier`, and the retailer tables in `sales-dev.retailer.db`, attached as `retailer` (`init-dev-db` creates both empty). So the Receive Stock screens work, with nothing to import. Linking needs a running retailer-service and `RETAILER_SERVICE_URL`.
- A relative path such as `sqlite:///sales-dev.db` lands in `instance/` (Flask-SQLAlchemy's rule).
- Don't use `init-dev-db` on PostgreSQL: it creates tables without Alembic's version table, and `db upgrade` then fails.

## Endpoints

Roles: **A** any signed-in user, **M** manager or owner, **O** owner. Everything except the six `api/auth` routes marked none needs `Authorization: Bearer <token>`, except the three marked till key, which need `X-Till-Key: <till key>` instead. Shapes, enums and wording are in DESIGN.md 5.

| Method | Route | Role |
|---|---|---|
| POST | `api/auth/register` (201), `api/auth/login` | none |
| POST | `api/auth/verify-email`, `api/auth/verify-email/resend` (204), `api/auth/password-reset/request` (204), `api/auth/password-reset/confirm` (204) | none |
| POST | `api/auth/pin-login` | till key |
| GET | `api/auth/me` | A |
| GET | `api/auth/me/export?sections=` (Export My Data) | O |
| POST | `api/auth/me/delete` (204, Delete My Data: closes the store) | O |
| POST | `api/auth/change-password` (204) | A |
| PUT | `api/auth/pin` (204) | A (cashiers with a PIN) |
| POST | `api/tills` (201) | M |
| GET | `api/tills` | O |
| DELETE | `api/tills/{id}` (204) | O |
| GET / DELETE | `api/tills/current` (DELETE 204) | till key |
| GET / PUT | `api/store` | A / O |
| GET | `api/store/logo` (the image; 404 without one) | A |
| PUT / DELETE | `api/store/logo` (`{ contentType, data }`; both 204) | O |
| POST / DELETE | `api/store/retailer-link` | O |
| GET | `api/store/retailer-link/delivery-locations` | O |
| PUT | `api/store/retailer-link/delivery-location` | O |
| GET, POST (201) | `api/users` | O |
| PUT | `api/users/{id}` | O |
| POST | `api/users/{id}/reset-password` (204) | O |
| PUT / DELETE | `api/users/{id}/pin` | O |
| GET | `api/products?search=&lowStock=&includeInactive=&page=&pageSize=`, `api/products/lookup?code=`, `api/products/{id}`, `api/products/{id}/stock-movements` | A |
| POST (201) / PUT | `api/products`, `api/products/{id}` | M |
| POST | `api/products/{id}/stock-adjustments`, `api/stock-receipts` (201) | M |
| GET, POST (201) | `api/customers?search=&page=&pageSize=` | A |
| GET / PUT | `api/customers/{id}` | A |
| GET | `api/carts?status=&mine=` (Open and Held without a status; at most 100, most recently changed first) | A |
| POST | `api/carts` (201) | A |
| GET / DELETE | `api/carts/{id}` (DELETE cancels, 204) | A |
| POST | `api/carts/{id}/lines` | A |
| PUT / DELETE | `api/carts/{id}/lines/{lineId}` | A |
| PUT | `api/carts/{id}/discount`, `api/carts/{id}/customer` | A |
| POST | `api/carts/{id}/hold`, `api/carts/{id}/resume`, `api/carts/{id}/checkout` (201) | A |
| GET | `api/invoices?search=&from=&to=&customerId=&page=&pageSize=`, `api/invoices/{id}` | A |
| GET | `api/purchase-invoices?received=`, `api/purchase-invoices/waiting-count`, `api/purchase-invoices/{supplierInvoiceId}` | M |
| POST | `api/purchase-invoices/{supplierInvoiceId}/receive` (201), `api/purchase-invoices/{supplierInvoiceId}/receive-all` (201), `api/purchase-invoices/{supplierInvoiceId}/lines/{lineId}/close` | M |

Errors are RFC 7807 problem details (`application/problem+json`) whose `detail` the client shows as it is. Those the app must tell apart (email verification and reset, PIN sign-in) also carry `code`.

## Tests

```sh
pytest                                                                             # SQLite, no setup
pytest tests/unit                                                                  # unit tests only, a few seconds
TEST_DATABASE_URL=postgresql+psycopg2://postgres:<password>@localhost:5432/postgres pytest   # PostgreSQL
```

- **Unit tests** (`tests/unit/`): the pricing rules (discounts, caps, allocation and its remainder, the GST split at every rate, random carts checked against the invariants), money formatting, request parsing, errors (and their `code`), validation, the PIN rules and the wrong-PIN wording, the app factory and its mail settings, the demo data, sending email (the memory and log backends, and SMTP with `smtplib` replaced: STARTTLS, implicit TLS, none, the login, failures logged without the body), and `retailer_link.py` against a fake retailer-service on 127.0.0.1 (including an unverified Retailer Portal account).
- **API tests** (`tests/test_*.py`) call the routes through Flask's test client: auth and sessions, email verification and password reset (codes read from the memory outbox: pending registrations, sign-in refused and codes resent, wrong, expired and used-up codes, cooldowns, failed sends, replacing a pending registration, owner and staff resets), the privacy consent at registration (the trimmed version, its time and the opt-in stored; every refusal saving and sending nothing; registering again replacing it; in no response), the store logo (registering with and without one, every refusal, fetching it as each role), PIN sign-in (setting up, listing and removing tills, the till key and its hash, the till's cashier list, the PIN rules, the owner setting, replacing and removing PINs, a role change removing one, cashiers changing their own, the wrong-PIN countdown and locking at sign-in and when changing, deactivated cashiers, sign-in recording the till's use and issuing a normal session), roles, store isolation, store settings, users, products and stock, customers, carts and every state change, the discount limit, checkout, invoices and their filters, the Retailer Portal link and delivery location, the import end to end (which invoices each delivery location gets, the waiting count, receiving in parts, closing lines, Receive All, two tills at once) against stand-in supplier and retailer tables (`tests/supplier_standin.py`, `tests/retailer_standin.py`), Export My Data (`tests/test_export.py`: every sheet compared with what the app's own endpoints answer, managers and cashiers refused whatever they ask for, the `sections` rules and refusals, no other store's rows and no secret anywhere in the answer, the cell and time formats, and the same statements for an empty store, a stocked one and one with several times as much), Delete My Data (`tests/test_delete_my_data.py`: every refusal changing no row: the owner's missing, blank or wrong password, and a manager or cashier refused whatever they send, still signed in; the owner closing a stocked store: every session ended, nobody signing in, the store row keeping only the seller's identity, every user a former user, tills, carts, codes, links, unused products and unnamed customers gone, bills, lines, payments, movements and purchases kept with only the expected columns changed, no personal value left in any text column but the customer copied onto each bill, the supplier and retailer tables untouched, another store's rows unchanged and the delivery location free for it, the email registering again; SQLite's foreign-key checks on, so the statements' order is checked as on PostgreSQL; and the same statements for an empty store as for a full one), the demo commands, how many SQL statements the busiest requests run (`tests/test_query_counts.py`: a scan, adding to a cart, checkout and a stock receipt read nothing back after saving and read the same however many lines they have, and the product, customer, invoice, held cart and stock history lists, users, tills and a till's cashier list run the same statements for 2 rows as for many; `tests/test_purchases.py` checks the same of the invoices to receive, their waiting count and the delivery locations), and the migrations against the models (an invoice received before `0003` upgrading to Received, stores from before `0005` upgrading to verified, users from before `0006` having no PIN, and stores from before `0008` having no privacy consent; `0009` upgraded, downgraded and upgraded again on throwaway SQLite files, and its PostgreSQL SQL as `--sql` prints it, offline). Fixtures that register a store verify it with the emailed code before signing in.
- **Without `TEST_DATABASE_URL`** they run on in-memory SQLite, with the supplier and retailer stand-ins in attached databases. This checks behaviour, not grants or locking.
- **With `TEST_DATABASE_URL`** (an admin URL for any database on the server) the tests leave that database alone and use their own, `sales_service_test`, where each test recreates the `sales`, `supplier` and `retailer` schemas, runs `01`, creates the stand-in supplier and retailer tables, runs `02`, `03` and the Alembic migrations, and calls the API as a `sales_svc_test` login with only the scripted grants. This is the run that proves the column grants are enough.

## Deploying on AWS

- **Where it runs:** like retailer-service, on EKS, with PostgreSQL on RDS in private subnets; the app reaches it through an HTTPS load balancer.
- **Secrets:** `DATABASE_URL`, `JWT_SECRET_KEY` and `MAIL_SMTP_PASSWORD` from Secrets Manager, never in the image. RDS for PostgreSQL 15+ requires TLS: add `?sslmode=verify-full&sslrootcert=/path/to/global-bundle.pem` to `DATABASE_URL`.
- **Migrations:** `flask --app wsgi db upgrade` as a Kubernetes Job before each rollout; `--sql` prints the SQL for review.
- **retailer-service:** `RETAILER_SERVICE_URL` must reach it from the cluster (an internal service URL is enough; it is called only when an owner links the store).
- **Email:** any SMTP server the cluster can reach, for example Amazon SES's SMTP endpoint (`MAIL_SMTP_HOST=email-smtp.<region>.amazonaws.com`, port 587, `starttls`, its SMTP credentials) with `MAIL_FROM` on a verified domain.
- **Tokens:** give this service its own `JWT_SECRET_KEY`. Changing it signs everyone out and also invalidates every code already emailed (they are keyed with it). To sign one user out everywhere, deactivate them or reset their password.
