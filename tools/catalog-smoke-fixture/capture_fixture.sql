-- Catalog disposable smoke database only. Run psql -XqAt -v ON_ERROR_STOP=1 with the smoke reader role.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
DO $guard$
BEGIN
  IF current_database() <> 'catalog_smoke' OR current_user <> 'catalog_smoke_reader'
     OR current_setting('transaction_read_only') <> 'on' THEN
    RAISE EXCEPTION 'Expected disposable read-only Catalog smoke run';
  END IF;
END;
$guard$;
SELECT jsonb_build_object(
  'Materials', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID') || jsonb_build_object('Id', t."ID") ORDER BY t."ID"), '[]'::jsonb) FROM public."Material" AS t),
  'Groups', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID') || jsonb_build_object('Id', t."ID") ORDER BY t."ID"), '[]'::jsonb) FROM public."MaterialGroup" AS t),
  'Colors', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID') || jsonb_build_object('Id', t."ID") ORDER BY t."ID"), '[]'::jsonb) FROM public."Color" AS t),
  'Finishes', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID') || jsonb_build_object('Id', t."ID") ORDER BY t."ID"), '[]'::jsonb) FROM public."SurfaceFinish" AS t),
  'ColorLinks', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID' - 'MaterialID' - 'ColorID') || jsonb_build_object('Id', t."ID", 'MaterialId', t."MaterialID", 'ColorId', t."ColorID") ORDER BY t."ID"), '[]'::jsonb) FROM public."MaterialHasColor" AS t),
  'FinishLinks', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID') || jsonb_build_object('Id', t."ID") ORDER BY t."ID"), '[]'::jsonb) FROM public."MaterialHasSurfaceFinish" AS t),
  'SupplierLinks', (SELECT COALESCE(jsonb_agg((to_jsonb(t) - 'ID') || jsonb_build_object('Id', t."ID") ORDER BY t."ID"), '[]'::jsonb) FROM public."MaterialHasSupplier" AS t)
);
COMMIT;
