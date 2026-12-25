-- Sales service: database login and schema.
--
-- Run once per environment as the database admin (postgres in Docker, the master user on RDS):
--   psql "$ADMIN_DATABASE_URL" -f sql/01_sales_schema.sql
-- Then set the password outside version control, and store it in .env / AWS Secrets Manager:
--   ALTER ROLE sales_svc PASSWORD '...';
--
-- The service runs its own migrations (flask db upgrade) as sales_svc, so it owns the schema.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sales_svc') THEN
        CREATE ROLE sales_svc LOGIN;
    END IF;
END
$$;

-- The RDS master user is not a superuser: it must be a member of a role to create a schema owned by it.
GRANT sales_svc TO CURRENT_USER;

CREATE SCHEMA IF NOT EXISTS sales AUTHORIZATION sales_svc;

ALTER ROLE sales_svc SET search_path = sales;
