-- 20261217120000_matrix_map_retained_cohort_generalization.sql
--
-- STATUS: DRAFT. NOT APPLIED. Applying this file is a Supabase write that requires the
-- CLAUDE.md Supabase-protocol rule-2 gate: exact bytes + SHA256, /codex-review GREEN on these
-- exact bytes, and the owner's explicit approval of this exact write. MCP apply_migration is
-- not authorized for it.
--
-- Purpose (retained-cohort generalization, shared contract C1-C3, 2026-12-17): let a SECOND
-- release-controlled DRA, loaded from a retained extraction batch, use the S8 source-position
-- machinery unchanged. Three vocabulary/shape generalizations and the matching coverage read RPC:
--   C1 source_origin gains RETAINED_BATCH_REUSE and RETAINED_DIRECT (source_positions AND
--      measurements). interpretation_ref stays required only for REUSED_S7.
--   C2 position_kind gains PRINTED_UNINTERPRETED: a printed token whose meaning is not
--      established (printed_text verbatim and non-blank, printed_threshold NULL, measurement_id
--      NULL, printed_unit nullable). It is never NOT_ANALYZED and never a less-than. The linkage
--      trigger is unchanged: the only kind transition stays PRINTED_LESS_THAN -> MEASURED.
--   C3 source_position gains the optional key analyte_axis ('column' when absent | 'row').
--      Column axis (every existing row): source_analyte_id = 's8:col:' || physical_column_index,
--      exactly as before. Row axis (transposed tables: analytes are rows, samples are columns):
--      source_position must carry physical_row_index (a JSON number, non-negative integer) and
--      source_analyte_id = 'row:' || physical_row_index. physical_row_index is forbidden on the
--      column axis. The four existing keys (page, table, row_index, physical_column_index) stay
--      required on both axes with unchanged types.
--
-- Exact objects changed:
--   matrix_map.source_positions   CHECK source_positions_kind_check            (dropped, re-added)
--                                 CHECK source_positions_origin_check          (dropped, re-added)
--                                 CHECK source_positions_position_shape_check  (dropped, re-added)
--                                 CHECK source_positions_analyte_id_check      (dropped, re-added)
--                                 CHECK source_positions_printed_uninterpreted_check (new)
--   matrix_map.measurements       CHECK measurements_source_origin_check       (dropped, re-added)
--   matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer)
--                                 NEW function (V2). Same arguments, authentication, allowlist,
--                                 visibility predicate, validation, ordering, paging, position row keys,
--                                 owner (matrix_map_owner), SECURITY DEFINER, search_path and ACL
--                                 (EXECUTE: owner + authenticated only) as V1. Differences from V1:
--                                 p_kinds also accepts PRINTED_UNINTERPRETED; p_columns keys accept
--                                 '<table id>|row:<n>' as well as '<table id>|s8:col:<n>'; every count
--                                 object (counts_by_kind filtered/unfiltered, counts_by_dra,
--                                 column_facets) carries printed_uninterpreted.
--
-- V1 caveat: matrix_map.fetch_coverage_with_release_state (V1, 20261214120000) is NOT modified (no
-- CREATE OR REPLACE, no ACL change): the reviewed S8 loader pins its exact definition and ACL and
-- refuses to run if either changes. Once a retained cohort is loaded, V1 LISTS PRINTED_UNINTERPRETED
-- and row-axis positions in its positions page but its counts (three keys) OMIT the new kind, it
-- cannot filter by the new kind (22023) and it refuses row-axis p_columns keys (22023). The frontend
-- calls V2 only; V1 remains for the pinned S8 loader and for clients deployed before this change.
--
-- What this migration does NOT do:
--   * does not modify, replace, re-grant or revoke matrix_map.fetch_coverage_with_release_state (V1).
--   * inserts, updates or deletes NO rows; creates no DRA, sets no hold, registers no release and
--     publishes nothing. Every existing row that satisfies an old CHECK also satisfies its
--     replacement (the replacements only add values and keys); ADD CONSTRAINT re-validates every
--     row, so a violation aborts the whole file.
--   * changes no trigger, no existing function, no grant on any table, no RLS policy, no index.
--     Release control, consumer hold, S3 statistics mode, grant refusal, the publication guard and
--     content hash, member-hidden suppression, linkage / delete / reparent / measurement-position
--     triggers are all reused byte-identical.
--   * does not touch service_role_audit (the new writer's rpc_name 'retained_aquatic_load' needs no
--     schema change: rpc_name carries no CHECK).
--   * does not edit 20261208120000 or 20261214120000 (both APPLIED live, read-only check 2026-12-17).
--
-- Deployment order: REQUIRED -- apply this migration to production FIRST, then deploy the V2
-- frontend. Migration first is a no-op for the deployed client (V1 is unchanged). The reverse order
-- is NOT safe for availability: a frontend that calls V2 while V2 is absent gets PostgREST PGRST202,
-- the coverage store latches availability 'absent', the Coverage switch is NOT RENDERED (the S8
-- Coverage view disappears for admins; tabs opened in that window keep it hidden until reload) and
-- the coverage CSV export returns 404 coverage_not_available. It fails closed (no data exposed and no
-- fallback to V1), but S8 coverage review is unavailable until this file is applied. Also: no
-- retained cohort may be loaded before the V2 frontend is live (V1's counts omit the new kind).
-- PR-TEXT: Deploy order: apply migration 20261217120000 to production BEFORE merging/deploying this frontend; a frontend that calls the V2 coverage RPC while it is absent hides the S8 Coverage switch (fails closed, no data exposed).
--
-- Locks and timeouts: the file first takes LOCK TABLE matrix_map.measurements,
-- matrix_map.source_positions IN ACCESS EXCLUSIVE MODE, in the same relative order as the S8 loader
-- (scripts/matrix-map/s8/s8_aquatic_load.py:86 APPLY_LOCK_TABLES, locked at :536-537 in SHARE ROW
-- EXCLUSIVE mode), so a concurrent load and this apply cannot deadlock on these two tables; both
-- locks are held until COMMIT. lock_timeout 5s: if any writer or reader holds a conflicting lock the
-- file aborts as a whole (nothing applied). statement_timeout 10s: every statement is bounded; a
-- statement that runs longer aborts the whole file (nothing applied). It is deliberately longer
-- than lock_timeout, so lock contention is reported as 55P03 (lock timeout), not 57014.
-- Measured 2026-12-17 (scripts/matrix-map/retained/replica/measure_migration_lock_window.py; local
-- PostgreSQL 17.10 replica, PGDATA on tmpfs, synthetic data at about 10x the post-load production
-- size: 200,000 measurements and 120,000 source positions): whole file 0.25-0.28 s (3 runs), whole
-- down 0.22 s (2 runs); each ADD CONSTRAINT validation (max of 3 runs): position_shape 0.20 s,
-- analyte_id 0.035 s, origin 0.025 s, printed_uninterpreted 0.024 s, kind 0.018 s, measurements
-- origin 0.013 s. Live on 2026-12-17 was about 1/10 of that (19,390 measurements, 374 positions).
-- tmpfs removes disk I/O, so live may be slower per row; the 10 s statement_timeout is about 50x the
-- slowest statement measured at 10x scale.
-- Why not NOT VALID + VALIDATE CONSTRAINT: inside this single transaction the ACCESS EXCLUSIVE locks
-- taken by ALTER TABLE are held to COMMIT anyway, so splitting validation would not shorten the
-- window. The multi-transaction variant (temporary NOT VALID replacements, a separate VALIDATE, then
-- a short swap transaction) adds intermediate catalog states and steps to shorten a window that is
-- measured above at well under one second even at 10x scale, so the single transaction is kept.
--
-- Rollback (down). Possible ONLY while no row uses a new value (source_positions rows are never
-- deleted, so after a retained load the rollback is the DRA soft delete, not this schema down; the
-- re-added old CHECKs then fail validation and the down aborts as a whole, V2 included, which is
-- the safe outcome). It drops V2 and restores the old CHECKs; V1 needs no restore (never touched).
-- Same lock order and timeouts as the up. Deploy order for a rollback: roll the frontend back to the
-- V1 client FIRST, then run the down (a V2 frontend without V2 hides the Coverage switch).
-- Run as one transaction; the lines are prefixed '-- DOWN: ' (strip the prefix):
-- DOWN: BEGIN;
-- DOWN: SET LOCAL lock_timeout = '5s';
-- DOWN: SET LOCAL statement_timeout = '10s';
-- DOWN: LOCK TABLE matrix_map.measurements, matrix_map.source_positions IN ACCESS EXCLUSIVE MODE;
-- DOWN: DROP FUNCTION matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer);
-- DOWN: ALTER TABLE matrix_map.source_positions
-- DOWN:   DROP CONSTRAINT source_positions_printed_uninterpreted_check,
-- DOWN:   DROP CONSTRAINT source_positions_kind_check,
-- DOWN:   ADD CONSTRAINT source_positions_kind_check
-- DOWN:     CHECK (position_kind IN ('MEASURED', 'NOT_ANALYZED', 'PRINTED_LESS_THAN')),
-- DOWN:   DROP CONSTRAINT source_positions_origin_check,
-- DOWN:   ADD CONSTRAINT source_positions_origin_check
-- DOWN:     CHECK (source_origin IN ('S8_NEW', 'REUSED_S6', 'REUSED_S7')),
-- DOWN:   DROP CONSTRAINT source_positions_position_shape_check,
-- DOWN:   ADD CONSTRAINT source_positions_position_shape_check
-- DOWN:     CHECK (jsonb_typeof(source_position) = 'object'
-- DOWN:            AND source_position ?& ARRAY['page', 'table', 'row_index', 'physical_column_index']
-- DOWN:            AND (source_position - ARRAY['page', 'table', 'row_index', 'physical_column_index']) = '{}'::jsonb
-- DOWN:            AND jsonb_typeof(source_position -> 'table') = 'string'
-- DOWN:            AND jsonb_typeof(source_position -> 'page') = 'number'
-- DOWN:            AND jsonb_typeof(source_position -> 'row_index') = 'number'
-- DOWN:            AND jsonb_typeof(source_position -> 'physical_column_index') = 'number'
-- DOWN:            AND (source_position ->> 'page') ~ '^[1-9][0-9]*$'
-- DOWN:            AND (source_position ->> 'row_index') ~ '^(0|[1-9][0-9]*)$'
-- DOWN:            AND (source_position ->> 'physical_column_index') ~ '^(0|[1-9][0-9]*)$'),
-- DOWN:   DROP CONSTRAINT source_positions_analyte_id_check,
-- DOWN:   ADD CONSTRAINT source_positions_analyte_id_check
-- DOWN:     CHECK (source_analyte_id = 's8:col:' || (source_position ->> 'physical_column_index'));
-- DOWN: ALTER TABLE matrix_map.measurements
-- DOWN:   DROP CONSTRAINT measurements_source_origin_check,
-- DOWN:   ADD CONSTRAINT measurements_source_origin_check
-- DOWN:     CHECK (source_origin IS NULL OR source_origin IN ('S8_NEW', 'REUSED_S6', 'REUSED_S7'));
-- DOWN: NOTIFY pgrst, 'reload schema';
-- DOWN: COMMIT;

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '10s';

-- Both tables this file alters, in the S8 loader's relative lock order (see the header), before any
-- other statement; held until COMMIT.
LOCK TABLE matrix_map.measurements, matrix_map.source_positions IN ACCESS EXCLUSIVE MODE;

-- ---------------------------------------------------------------------------------------------
-- SECTION 0 -- transient CREATE for the owner-transfer pattern (revoked in SECTION 9).
-- ---------------------------------------------------------------------------------------------
GRANT CREATE ON SCHEMA matrix_map TO matrix_map_owner;

-- ---------------------------------------------------------------------------------------------
-- SECTION 1 -- source_positions CHECKs (C1, C2, C3). One ALTER TABLE: one scan, one lock.
-- ---------------------------------------------------------------------------------------------
ALTER TABLE matrix_map.source_positions
  DROP CONSTRAINT source_positions_kind_check,
  ADD CONSTRAINT source_positions_kind_check
    CHECK (position_kind IN ('MEASURED', 'NOT_ANALYZED', 'PRINTED_LESS_THAN', 'PRINTED_UNINTERPRETED')),
  -- C2: a printed token whose meaning is not established. Never linked to a measurement, never a
  -- threshold; the verbatim printed text is required and non-blank; printed_unit may be NULL.
  ADD CONSTRAINT source_positions_printed_uninterpreted_check
    CHECK (position_kind <> 'PRINTED_UNINTERPRETED'
           OR (printed_threshold IS NULL AND measurement_id IS NULL AND btrim(printed_text) <> '')),
  DROP CONSTRAINT source_positions_origin_check,
  ADD CONSTRAINT source_positions_origin_check
    CHECK (source_origin IN ('S8_NEW', 'REUSED_S6', 'REUSED_S7', 'RETAINED_BATCH_REUSE', 'RETAINED_DIRECT')),
  -- C3: the four existing keys stay required with unchanged types; analyte_axis is optional and,
  -- when present, a JSON string 'column' or 'row'; physical_row_index is required (a JSON number,
  -- non-negative integer) exactly on the row axis and forbidden otherwise; no other key.
  -- NULL safety: an absent analyte_axis makes (->> 'analyte_axis') NULL, so the CASE takes the
  -- ELSE (column) branch, and every branch below is a plain boolean (never UNKNOWN).
  DROP CONSTRAINT source_positions_position_shape_check,
  ADD CONSTRAINT source_positions_position_shape_check
    CHECK (jsonb_typeof(source_position) = 'object'
           AND source_position ?& ARRAY['page', 'table', 'row_index', 'physical_column_index']
           AND (source_position - ARRAY['page', 'table', 'row_index', 'physical_column_index',
                                        'analyte_axis', 'physical_row_index']) = '{}'::jsonb
           AND jsonb_typeof(source_position -> 'table') = 'string'
           AND jsonb_typeof(source_position -> 'page') = 'number'
           AND jsonb_typeof(source_position -> 'row_index') = 'number'
           AND jsonb_typeof(source_position -> 'physical_column_index') = 'number'
           AND (source_position ->> 'page') ~ '^[1-9][0-9]*$'
           AND (source_position ->> 'row_index') ~ '^(0|[1-9][0-9]*)$'
           AND (source_position ->> 'physical_column_index') ~ '^(0|[1-9][0-9]*)$'
           AND (NOT (source_position ? 'analyte_axis')
                OR (jsonb_typeof(source_position -> 'analyte_axis') = 'string'
                    AND (source_position ->> 'analyte_axis') IN ('column', 'row')))
           AND CASE WHEN (source_position ->> 'analyte_axis') = 'row'
                    THEN (source_position ? 'physical_row_index'
                          AND jsonb_typeof(source_position -> 'physical_row_index') = 'number'
                          AND (source_position ->> 'physical_row_index') ~ '^(0|[1-9][0-9]*)$')
                    ELSE NOT (source_position ? 'physical_row_index')
               END),
  -- C3: column axis keeps the S8 identity exactly; row axis is 'row:<physical_row_index>'.
  -- IS NOT DISTINCT FROM: a missing physical_row_index makes the right side NULL, which must fail
  -- (a plain '=' would yield UNKNOWN, which a CHECK passes).
  DROP CONSTRAINT source_positions_analyte_id_check,
  ADD CONSTRAINT source_positions_analyte_id_check
    CHECK (CASE WHEN (source_position ->> 'analyte_axis') = 'row'
                THEN source_analyte_id IS NOT DISTINCT FROM ('row:' || (source_position ->> 'physical_row_index'))
                ELSE source_analyte_id IS NOT DISTINCT FROM ('s8:col:' || (source_position ->> 'physical_column_index'))
           END);

-- ---------------------------------------------------------------------------------------------
-- SECTION 2 -- measurements origin CHECK (C1). Nullable as before (non-source rows carry NULL).
-- ---------------------------------------------------------------------------------------------
ALTER TABLE matrix_map.measurements
  DROP CONSTRAINT measurements_source_origin_check,
  ADD CONSTRAINT measurements_source_origin_check
    CHECK (source_origin IS NULL
           OR source_origin IN ('S8_NEW', 'REUSED_S6', 'REUSED_S7', 'RETAINED_BATCH_REUSE', 'RETAINED_DIRECT'));

-- ---------------------------------------------------------------------------------------------
-- SECTION 4 -- NEW read RPC V2 beside the unchanged V1 (20261214120000 SECTION 4 body with the
-- C2/C3 changes listed in the header). Plain CREATE FUNCTION: aborts the file if the name exists.
-- ---------------------------------------------------------------------------------------------
-- matrix_map.fetch_coverage_with_release_state_v2(p_sample_ids uuid[], p_kinds text[] DEFAULT NULL,
--   p_columns text[] DEFAULT NULL, p_limit int DEFAULT 100, p_offset int DEFAULT 0) RETURNS jsonb
--
-- Authentication, allowlist, visibility, validation (SQLSTATE 22023), paging and ordering exactly
-- as V1. Changes: p_kinds also accepts PRINTED_UNINTERPRETED; a p_columns key is
-- '<source_table_id>|s8:col:<n>' or '<source_table_id>|row:<n>' (format only, never existence);
-- every count object carries {measured, not_analyzed, printed_less_than, printed_uninterpreted}.
-- Position row keys are exactly the V1 keys; position_kind may also be 'PRINTED_UNINTERPRETED'
-- (printed_threshold null; stored_measurement_* null). The analyte axis of a position is its
-- source_analyte_id prefix ('s8:col:' column axis, 'row:' row axis).
CREATE FUNCTION matrix_map.fetch_coverage_with_release_state_v2(
  p_sample_ids uuid[],
  p_kinds      text[]  DEFAULT NULL,
  p_columns    text[]  DEFAULT NULL,
  p_limit      integer DEFAULT 100,
  p_offset     integer DEFAULT 0)
RETURNS jsonb
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_uid          uuid;
  v_caller_email text;
  v_is_admin     boolean;
  v_out          jsonb;
  v_id_cap       constant int := 5000;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'fetch_coverage_with_release_state_v2 requires authenticated context' USING ERRCODE = '42501';
  END IF;

  v_caller_email := (matrix_map.jwt_claims() ->> 'email')::text;
  IF NOT matrix_map.is_email_allowlisted(v_caller_email) THEN
    RAISE EXCEPTION 'caller not on matrix_map allowlist' USING ERRCODE = '42501';
  END IF;

  IF p_sample_ids IS NULL OR cardinality(p_sample_ids) = 0 OR array_ndims(p_sample_ids) <> 1
     OR array_position(p_sample_ids, NULL) IS NOT NULL THEN
    RAISE EXCEPTION 'p_sample_ids must be a non-empty one-dimensional array without NULL elements'
      USING ERRCODE = '22023';
  END IF;
  IF cardinality(p_sample_ids) > v_id_cap THEN
    RAISE EXCEPTION 'p_sample_ids exceeds % ids', v_id_cap USING ERRCODE = '22023';
  END IF;
  IF p_kinds IS NOT NULL
     AND (cardinality(p_kinds) = 0 OR array_ndims(p_kinds) <> 1
          OR EXISTS (SELECT 1 FROM unnest(p_kinds) k(v)
                     WHERE v IS NULL
                        OR v NOT IN ('MEASURED', 'NOT_ANALYZED', 'PRINTED_LESS_THAN', 'PRINTED_UNINTERPRETED'))) THEN
    RAISE EXCEPTION 'p_kinds must be NULL or a non-empty array of MEASURED, NOT_ANALYZED, PRINTED_LESS_THAN, PRINTED_UNINTERPRETED'
      USING ERRCODE = '22023';
  END IF;
  IF p_columns IS NOT NULL
     AND (cardinality(p_columns) = 0 OR array_ndims(p_columns) <> 1
          OR EXISTS (SELECT 1 FROM unnest(p_columns) c(v)
                     WHERE v IS NULL
                        OR v !~ '^[0-9a-f]{64}:p[1-9][0-9]*:t[0-9a-f]{16}[|](s8:col|row):(0|[1-9][0-9]*)$')) THEN
    RAISE EXCEPTION 'p_columns must be NULL or a non-empty array of ''<source_table_id>|<source_analyte_id>'' keys'
      USING ERRCODE = '22023';
  END IF;
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 1000 THEN
    RAISE EXCEPTION 'p_limit must be between 1 and 1000' USING ERRCODE = '22023';
  END IF;
  IF p_offset IS NULL OR p_offset < 0 THEN
    RAISE EXCEPTION 'p_offset must be >= 0' USING ERRCODE = '22023';
  END IF;

  SELECT EXISTS (
    SELECT 1 FROM public.user_roles
    WHERE user_id = v_uid AND role IN ('admin', 'matrix_admin')
  ) INTO v_is_admin;

  -- One statement, one snapshot: visible positions first, every aggregate over them only.
  WITH input_sample_ids AS (
    SELECT DISTINCT unnest(p_sample_ids) AS sample_id
  ),
  vis AS (
    SELECT
      s.id                     AS sample_id,
      s.display_name           AS sample_display_name,
      s.station_id             AS sample_station_id,
      e.id                     AS sample_event_id,
      e.event_date,
      e.date_precision,
      p.position_kind,
      p.source_occurrence_id,
      p.source_table_id,
      p.source_table_label,
      p.source_analyte_id,
      p.printed_analyte,
      sub.key                  AS substance_key,
      sub.display_name         AS substance_display_name,
      p.printed_text,
      p.printed_threshold::text AS printed_threshold,
      p.printed_unit,
      CASE WHEN p.position_kind = 'MEASURED' THEN m.value::text END     AS stored_measurement_value,
      CASE WHEN p.position_kind = 'MEASURED' THEN m.unit END            AS stored_measurement_unit,
      CASE WHEN p.position_kind = 'MEASURED' THEN m.qualifier END       AS stored_measurement_qualifier,
      CASE WHEN p.position_kind = 'MEASURED' THEN m.censored::text END  AS stored_measurement_censored,
      (p.source_position ->> 'page')::int                  AS source_page,
      (p.source_position ->> 'row_index')::int             AS source_row_index,
      (p.source_position ->> 'physical_column_index')::int AS source_physical_column_index,
      p.original_line_sha256,
      s.coordinate_state,
      s.source_dra_id,
      d.title                  AS source_dra_title,
      p.source_table_id || '|' || p.source_analyte_id AS column_key
    FROM input_sample_ids i
    JOIN matrix_map.samples s ON s.id = i.sample_id
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    JOIN matrix_map.sample_events e ON e.sample_id = s.id
    JOIN matrix_map.source_positions p ON p.sample_event_id = e.id
    LEFT JOIN matrix_map.substances sub ON sub.id = p.substance_id
    LEFT JOIN matrix_map.measurements m ON m.id = p.measurement_id
    WHERE d.is_deleted = false
      AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
  ),
  filt AS (
    SELECT * FROM vis
    WHERE (p_kinds IS NULL OR position_kind = ANY (p_kinds))
      AND (p_columns IS NULL OR column_key = ANY (p_columns))
  ),
  page AS (
    SELECT * FROM filt
    ORDER BY sample_id, event_date NULLS LAST, sample_event_id,
             source_table_id COLLATE "C", source_analyte_id COLLATE "C", source_occurrence_id COLLATE "C"
    LIMIT p_limit OFFSET p_offset
  )
  SELECT jsonb_build_object(
    'positions', (
      SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'sample_id',                    pg.sample_id,
               'sample_display_name',          pg.sample_display_name,
               'sample_station_id',            pg.sample_station_id,
               'sample_event_id',              pg.sample_event_id,
               'event_date',                   pg.event_date,
               'date_precision',               pg.date_precision,
               'position_kind',                pg.position_kind,
               'source_occurrence_id',         pg.source_occurrence_id,
               'source_table_id',              pg.source_table_id,
               'source_table_label',           pg.source_table_label,
               'source_analyte_id',            pg.source_analyte_id,
               'printed_analyte',              pg.printed_analyte,
               'substance_key',                pg.substance_key,
               'substance_display_name',       pg.substance_display_name,
               'printed_text',                 pg.printed_text,
               'printed_threshold',            pg.printed_threshold,
               'printed_unit',                 pg.printed_unit,
               'stored_measurement_value',     pg.stored_measurement_value,
               'stored_measurement_unit',      pg.stored_measurement_unit,
               'stored_measurement_qualifier', pg.stored_measurement_qualifier,
               'stored_measurement_censored',  pg.stored_measurement_censored,
               'source_page',                  pg.source_page,
               'source_row_index',             pg.source_row_index,
               'source_physical_column_index', pg.source_physical_column_index,
               'original_line_sha256',         pg.original_line_sha256,
               'coordinate_state',             pg.coordinate_state,
               'source_dra_id',                pg.source_dra_id,
               'source_dra_title',             pg.source_dra_title
             ) ORDER BY pg.sample_id, pg.event_date NULLS LAST, pg.sample_event_id,
                        pg.source_table_id COLLATE "C", pg.source_analyte_id COLLATE "C",
                        pg.source_occurrence_id COLLATE "C"), '[]'::jsonb)
      FROM page pg),
    'filtered_total', (SELECT count(*) FROM filt),
    'counts_by_kind', jsonb_build_object(
      'filtered', (
        SELECT jsonb_build_object(
                 'measured',              count(*) FILTER (WHERE position_kind = 'MEASURED'),
                 'not_analyzed',          count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED'),
                 'printed_less_than',     count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN'),
                 'printed_uninterpreted', count(*) FILTER (WHERE position_kind = 'PRINTED_UNINTERPRETED'))
        FROM filt),
      'unfiltered', (
        SELECT jsonb_build_object(
                 'measured',              count(*) FILTER (WHERE position_kind = 'MEASURED'),
                 'not_analyzed',          count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED'),
                 'printed_less_than',     count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN'),
                 'printed_uninterpreted', count(*) FILTER (WHERE position_kind = 'PRINTED_UNINTERPRETED'))
        FROM vis)),
    'counts_by_dra', (
      SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'source_dra_id',         c.source_dra_id,
               'measured',              c.measured,
               'not_analyzed',          c.not_analyzed,
               'printed_less_than',     c.printed_less_than,
               'printed_uninterpreted', c.printed_uninterpreted) ORDER BY c.source_dra_id), '[]'::jsonb)
      FROM (
        SELECT source_dra_id,
               count(*) FILTER (WHERE position_kind = 'MEASURED')              AS measured,
               count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED')          AS not_analyzed,
               count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN')     AS printed_less_than,
               count(*) FILTER (WHERE position_kind = 'PRINTED_UNINTERPRETED') AS printed_uninterpreted
        FROM vis GROUP BY source_dra_id) c),
    'column_facets', (
      SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'column_key',            f.column_key,
               'source_table_id',       f.source_table_id,
               'source_analyte_id',     f.source_analyte_id,
               'printed_label',         f.printed_label,
               'source_table_label',    f.source_table_label,
               'bound_catalog_names',   to_jsonb(f.bound_catalog_names),
               'measured',              f.measured,
               'not_analyzed',          f.not_analyzed,
               'printed_less_than',     f.printed_less_than,
               'printed_uninterpreted', f.printed_uninterpreted) ORDER BY f.column_key COLLATE "C"), '[]'::jsonb)
      FROM (
        SELECT column_key, source_table_id, source_analyte_id,
               min(printed_analyte COLLATE "C")    AS printed_label,
               min(source_table_label COLLATE "C") AS source_table_label,
               COALESCE(array_agg(DISTINCT substance_display_name ORDER BY substance_display_name)
                          FILTER (WHERE substance_display_name IS NOT NULL), ARRAY[]::text[]) AS bound_catalog_names,
               count(*) FILTER (WHERE position_kind = 'MEASURED')              AS measured,
               count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED')          AS not_analyzed,
               count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN')     AS printed_less_than,
               count(*) FILTER (WHERE position_kind = 'PRINTED_UNINTERPRETED') AS printed_uninterpreted
        FROM vis GROUP BY column_key, source_table_id, source_analyte_id) f),
    'samples_with_positions', (
      SELECT COALESCE(jsonb_agg(x.sample_id ORDER BY x.sample_id), '[]'::jsonb)
      FROM (SELECT DISTINCT sample_id FROM vis) x),
    'release_controlled_dras', matrix_map.fetch_release_controlled_dras()
  ) INTO v_out;

  RETURN v_out;
END;
$$;

-- Same owner and ACL pattern as V1. A new function starts with EXECUTE for PUBLIC (live has no
-- default privileges for functions in matrix_map, read-only check 2026-12-17); revoked here.
ALTER FUNCTION matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer)
  FROM PUBLIC, anon, service_role;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer)
  TO authenticated;

COMMENT ON FUNCTION matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer) IS
  '2026-12-17 retained-cohort generalization: recorded source positions (S8 and retained cohorts) for the '
  'selected samples (visible only), filtered page, server-side counts and facets (including '
  'PRINTED_UNINTERPRETED and row-axis analyte keys), and the caller-visible release-control map, in one '
  'snapshot. V1 (fetch_coverage_with_release_state) is unchanged. RETAINED_COVERAGE_RPC_V2';

-- 4b. Grant postcondition: EXECUTE on V2 is held only by its owner, authenticated, postgres and
--     supabase_admin (the V1 posture). Otherwise the whole file aborts.
DO $$
DECLARE
  v_bad text;
BEGIN
  SELECT string_agg(DISTINCT coalesce(r.rolname, 'PUBLIC'), ', ') INTO v_bad
  FROM pg_proc p
  CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
  LEFT JOIN pg_roles r ON r.oid = a.grantee
  WHERE p.oid = 'matrix_map.fetch_coverage_with_release_state_v2(uuid[], text[], text[], integer, integer)'::regprocedure
    AND a.privilege_type = 'EXECUTE'
    AND a.grantee <> p.proowner
    AND coalesce(r.rolname, 'PUBLIC') NOT IN ('authenticated', 'postgres', 'supabase_admin');
  IF v_bad IS NOT NULL THEN
    RAISE EXCEPTION 'retained generalization postcondition: unexpected EXECUTE grantees on the coverage RPC V2: %', v_bad
      USING ERRCODE = '42501';
  END IF;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- SECTION 9 -- revoke the transient CREATE grant (steady-state posture).
-- ---------------------------------------------------------------------------------------------
REVOKE CREATE ON SCHEMA matrix_map FROM matrix_map_owner;

-- Ask PostgREST to reload its schema cache when this transaction commits.
NOTIFY pgrst, 'reload schema';

COMMIT;
