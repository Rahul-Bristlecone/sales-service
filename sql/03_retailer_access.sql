-- What the sales service may read in retailer-service's tables: exactly the columns a store needs to choose which of
-- its Retailer Portal account's delivery locations it is, and to tell which accepted invoices were delivered there
-- (sales_service/retailer_tables.py). Nothing else, and nothing it can change.
--
-- Run as the owner of the retailer tables (retailer-service's database user), after 01_sales_schema.sql and after
-- retailer-service's migrations:
--   psql "$RETAILER_DATABASE_URL" -f sql/03_retailer_access.sql
-- Safe to re-run. Re-run it when retailer_tables.py starts reading another column: a query that names a column
-- without a grant fails with "permission denied", so the service never selects whole rows.

GRANT USAGE ON SCHEMA retailer TO sales_svc;

-- The business address on the retailer's profile, offered as a delivery location.
GRANT SELECT (id, address, city) ON retailer.retailers TO sales_svc;

-- The retailer's warehouses and stores (only stores can be chosen).
GRANT SELECT (id, retailer_id, name, location_type, address, city) ON retailer.retailer_locations TO sales_svc;

-- Where each order went: an invoice is offered to the store its order was delivered to.
GRANT SELECT (order_id, location_id, location_type) ON retailer.order_deliveries TO sales_svc;
