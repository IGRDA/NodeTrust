-- Show the same evidenced candidate names before and after confirmation.
DO $migration$
DECLARE
    definition text := pg_get_functiondef('public.knowledge_change_result(uuid)'::regprocedure);
    marker text := 'batch -> ''fact_projections'', ''decisions''';
BEGIN
    IF position(marker IN definition) = 0 THEN RAISE EXCEPTION 'knowledge preview marker missing'; END IF;
    definition := replace(definition, marker, $replacement$
      (SELECT COALESCE(jsonb_agg(f || jsonb_strip_nulls(jsonb_build_object(
        'subject_label', (SELECT m ->> 'name' FROM jsonb_array_elements(COALESCE(batch -> 'entity_projections', '[]'::jsonb)) m WHERE m ->> 'entity_id' = f ->> 'subject_id' LIMIT 1),
        'object_label', (SELECT m ->> 'name' FROM jsonb_array_elements(COALESCE(batch -> 'entity_projections', '[]'::jsonb)) m WHERE m ->> 'entity_id' = f ->> 'object_id' LIMIT 1),
        'identity_state', CASE WHEN jsonb_array_length(COALESCE(batch -> 'entity_projections', '[]'::jsonb)) > 0 THEN 'candidate' END
      ))), '[]'::jsonb) FROM jsonb_array_elements(batch -> 'fact_projections') f), 'decisions'$replacement$);
    EXECUTE definition;
END
$migration$;
