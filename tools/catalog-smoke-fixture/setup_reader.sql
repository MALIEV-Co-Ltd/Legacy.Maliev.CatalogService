\set ON_ERROR_STOP on
\getenv smoke_reader_password CATALOG_SMOKE_READER_PASSWORD
BEGIN;
DO $guard$
BEGIN
  IF current_database() <> 'catalog_smoke' OR current_user <> 'catalog_smoke_admin' THEN
    RAISE EXCEPTION 'Expected disposable Catalog fixture admin';
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'catalog_smoke_reader') THEN
    RAISE EXCEPTION 'Expected fresh disposable reader role';
  END IF;
END;
$guard$;
-- Supply a newly generated disposable credential through the environment. Never persist it.
SELECT format('CREATE ROLE catalog_smoke_reader LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', :'smoke_reader_password')
WHERE length(:'smoke_reader_password') >= 24
\gexec
REVOKE ALL ON DATABASE catalog_smoke FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE catalog_smoke TO catalog_smoke_reader;
GRANT USAGE ON SCHEMA public TO catalog_smoke_reader;
GRANT SELECT ON TABLE public."Material", public."MaterialGroup", public."Color",
  public."SurfaceFinish", public."MaterialHasColor", public."MaterialHasSurfaceFinish",
  public."MaterialHasSupplier" TO catalog_smoke_reader;
ALTER ROLE catalog_smoke_reader IN DATABASE catalog_smoke SET default_transaction_read_only = on;
COMMIT;
