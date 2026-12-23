\set ON_ERROR_STOP on
-- Connect as the actual API reader in a fresh session. Do not issue SET TRANSACTION READ ONLY:
-- the database must independently default the API session to read-only.
DO $guard$
DECLARE
  table_id oid;
BEGIN
  IF current_database() <> 'catalog_smoke' OR current_user <> 'catalog_smoke_reader'
     OR current_setting('transaction_read_only') <> 'on' THEN
    RAISE EXCEPTION 'Expected disposable Catalog reader with effective default read-only mode';
  END IF;
  IF has_database_privilege(current_user, current_database(), 'CREATE,TEMP')
     OR has_schema_privilege(current_user, 'public', 'CREATE')
     OR EXISTS (SELECT FROM pg_roles WHERE rolname = current_user
                AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) THEN
    RAISE EXCEPTION 'Unexpected elevated Catalog reader privileges';
  END IF;
  FOR table_id IN SELECT oid FROM pg_class WHERE relnamespace = 'public'::regnamespace
                    AND relkind IN ('r', 'p', 'v', 'm', 'f')
  LOOP
    IF has_table_privilege(current_user, table_id, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_any_column_privilege(current_user, table_id, 'INSERT,UPDATE,REFERENCES')
       OR pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = table_id), 'MEMBER') THEN
      RAISE EXCEPTION 'Unexpected write access to fixture relations';
    END IF;
  END LOOP;
  IF EXISTS (SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'S'
             AND has_sequence_privilege(current_user, oid, 'USAGE,UPDATE')) THEN
    RAISE EXCEPTION 'Unexpected write access to fixture sequences';
  END IF;
END;
$guard$;
