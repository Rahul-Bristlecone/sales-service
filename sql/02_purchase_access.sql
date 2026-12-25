-- What the sales service may read in the supplier service's tables: exactly the columns a store needs to receive
-- stock from the invoices it accepted in the Retailer Portal (sales_service/supplier_tables.py). Nothing else, and
-- nothing it can change.
--
-- Run as the owner of the supplier tables (the supplier service's database user), after 01_sales_schema.sql:
--   psql "$SUPPLIER_DATABASE_URL" -f sql/02_purchase_access.sql
-- Safe to re-run. Re-run it when supplier_tables.py starts reading another column: a query that names a column
-- without a grant fails with "permission denied", so the service never selects whole rows.
--
-- The supplier service keeps its tables in the supplier schema. If SUPPLIER_SCHEMA names another one, change the
-- supplier. prefixes below to match.

GRANT USAGE ON SCHEMA supplier TO sales_svc;

-- The supplier's name, for the invoice list. (The same column retailer-service reads through the
-- public.retailer_supplier_directory view; reading it directly needs no view.)
GRANT SELECT (id, company_name) ON supplier.suppliers TO sales_svc;

-- The supplier product's barcode, to suggest the store product a line goes into.
GRANT SELECT (id, barcode) ON supplier.products TO sales_svc;

-- Invoices: the store's own (retailer_id is the linked Retailer Portal account), with status Accepted. order_id finds
-- where the order was delivered (retailer.order_deliveries, sql/03_retailer_access.sql).
GRANT SELECT (id, supplier_id, retailer_id, order_id, invoice_number, invoice_date, status, grand_total)
    ON supplier.invoices TO sales_svc;

GRANT SELECT (id, invoice_id, product_id, product_code, product_name, invoiced_quantity, unit_price)
    ON supplier.invoice_lines TO sales_svc;
