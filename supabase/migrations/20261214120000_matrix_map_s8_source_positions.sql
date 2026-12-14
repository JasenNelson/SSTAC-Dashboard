-- 20261214120000_matrix_map_s8_source_positions.sql
--
-- STATUS: DRAFT. NOT APPLIED. Applying this file is a Supabase write that requires the
-- CLAUDE.md Supabase-protocol rule-2 gate: exact bytes + SHA256, /codex-review GREEN on these
-- exact bytes, and the owner's explicit approval of this exact write. MCP apply_migration is
-- not authorized for it.
--
-- Purpose (N1 coverage contract r14 + section 15, 2026-12-13; .tmp/s8-n1/N1_COVERAGE_CONTRACT_20261213.md):
--   one registry of every loaded S8 source position (MEASURED, NOT_ANALYZED, PRINTED_LESS_THAN):
--   matrix_map.source_positions, its guards, the guards it needs on existing tables, the extended
--   publication content hash, and one combined coverage read RPC for the existing Matrix Options
--   Database frontend. Append-only: 20261208120000_matrix_map_s8_release_control.sql ("M", APPLIED)
--   is not edited; this file replaces two of its functions (dra_release_content_sha256 and
--   serialize_substance_write_with_release) and adds everything else.
--
-- Data: this migration inserts, updates and deletes NO rows. Every existing DRA content hash is
-- byte-identical afterwards (the positions segment is NULL for a DRA without positions and concat_ws
-- drops it; the substance set only grows by position-referenced substances).
--
-- Consequence from the moment this commits (disclosed in the migration packet): an S8 measurement
-- (key ~ '^[0-9a-f]{64}:') inserted into, or moved within, a release-controlled DRA must have its
-- MEASURED source position by COMMIT. The previous loader (20b5e7bd) can no longer commit S8
-- measurements into a release-controlled DRA; the N1 loader writes the positions itself. A
-- release-controlled DRA holding S8 measurements without positions (an unbackfilled canary) cannot
-- be published until it is backfilled.
--
-- Live facts this relies on (same as M): functions owned by matrix_map_owner (BYPASSRLS, not
-- superuser); tables owned by postgres; reviewed loaders write as role postgres.
--
-- Precondition for the two REPLACED functions (read-only live preflight 2026-12-13, server_version
-- 17.4): EXECUTE on matrix_map.dra_release_content_sha256(uuid) and on
-- matrix_map.serialize_substance_write_with_release() is held ONLY by matrix_map_owner, postgres and
-- supabase_admin (not by service_role, authenticated, anon or PUBLIC). CREATE OR REPLACE keeps the
-- ACL; this file re-revokes EXECUTE from PUBLIC, anon, authenticated and service_role (as M revoked
-- it from PUBLIC, anon, authenticated) and SECTION 3f refuses (aborts the whole file) if any other
-- grantee holds it afterwards. dra_release_content_sha256 stays SECURITY INVOKER and now reads
-- source_positions, so a caller outside those roles would fail with 42501 even for a DRA without
-- positions; none exists under the precondition.
--
-- Locks: CREATE TABLE ... REFERENCES and CREATE [CONSTRAINT] TRIGGER take SHARE ROW EXCLUSIVE on
-- dras, samples, sample_events, measurements and substances until COMMIT. lock_timeout 5s: if any
-- matrix_map writer holds a conflicting lock the file aborts as a whole (nothing applied) instead
-- of queueing every later writer behind it. Apply when no matrix_map writer is running.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ---------------------------------------------------------------------------------------------
-- SECTION 0 -- transient CREATE for the owner-transfer pattern (revoked in SECTION 9).
-- ---------------------------------------------------------------------------------------------
GRANT CREATE ON SCHEMA matrix_map TO matrix_map_owner;

-- ---------------------------------------------------------------------------------------------
-- SECTION 1 -- matrix_map.source_positions (contract sections 2, 9.4, 9.7, 12.1).
-- source_occurrence_id = '<source-document-sha256>:<occurrence_id>' (the measurements key).
-- source_table_id      = '<source-document-sha256>:p<page>:t<first 16 hex of sha256(utf-8 label)>'.
-- source_analyte_id    = 's8:col:<physical_column_index>'.
-- No value, detection_limit, qualifier or censored column exists: a PRINTED_LESS_THAN threshold is
-- the number printed after '<'; its detection-limit meaning is NOT established.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE matrix_map.source_positions (
  source_occurrence_id     text PRIMARY KEY,
  sample_event_id          uuid NOT NULL REFERENCES matrix_map.sample_events (id) ON DELETE RESTRICT,
  position_kind            text NOT NULL,
  measurement_id           uuid UNIQUE REFERENCES matrix_map.measurements (id) ON DELETE RESTRICT,
  source_table_id          text NOT NULL,
  source_table_label       text NOT NULL,
  source_analyte_id        text NOT NULL,
  printed_analyte          text NOT NULL,
  substance_id             uuid REFERENCES matrix_map.substances (id) ON DELETE RESTRICT,
  printed_text             text NOT NULL,
  printed_threshold        numeric,
  printed_unit             text,
  source_origin            text NOT NULL,
  source_adjudication_ref  text NOT NULL,
  release_disposition_ref  text NOT NULL,
  interpretation_ref       text,
  source_position          jsonb NOT NULL,
  original_line_sha256     text NOT NULL,
  notes                    text,
  created_at               timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT source_positions_occurrence_key_check
    CHECK (source_occurrence_id ~ '^[0-9a-f]{64}:' AND length(source_occurrence_id) > 65),
  CONSTRAINT source_positions_kind_check
    CHECK (position_kind IN ('MEASURED', 'NOT_ANALYZED', 'PRINTED_LESS_THAN')),
  -- A position is linked to a measurement exactly when it is MEASURED (both directions).
  CONSTRAINT source_positions_measured_link_check
    CHECK ((position_kind = 'MEASURED') = (measurement_id IS NOT NULL)),
  CONSTRAINT source_positions_not_analyzed_check
    CHECK (position_kind <> 'NOT_ANALYZED' OR (printed_threshold IS NULL AND printed_unit IS NULL)),
  CONSTRAINT source_positions_printed_less_than_check
    CHECK (position_kind <> 'PRINTED_LESS_THAN'
           OR (printed_text LIKE '<%' AND printed_threshold IS NOT NULL AND printed_threshold >= 0
               AND printed_unit IS NOT NULL)),  -- IS NOT NULL: a NULL threshold would make '>= 0' UNKNOWN, which a CHECK passes
  CONSTRAINT source_positions_measured_threshold_check
    CHECK (position_kind <> 'MEASURED' OR printed_threshold IS NULL),
  CONSTRAINT source_positions_printed_text_nonblank
    CHECK (btrim(printed_text) <> ''),
  CONSTRAINT source_positions_printed_analyte_nonblank
    CHECK (btrim(printed_analyte) <> ''),
  CONSTRAINT source_positions_table_label_nonblank
    CHECK (btrim(source_table_label) <> ''),
  CONSTRAINT source_positions_origin_check
    CHECK (source_origin IN ('S8_NEW', 'REUSED_S6', 'REUSED_S7')),
  CONSTRAINT source_positions_provenance_nonblank
    CHECK (btrim(source_adjudication_ref) <> '' AND btrim(release_disposition_ref) <> ''),
  CONSTRAINT source_positions_interpretation_check
    CHECK (source_origin <> 'REUSED_S7' OR (interpretation_ref IS NOT NULL AND btrim(interpretation_ref) <> '')),
  CONSTRAINT source_positions_line_sha256_check
    CHECK (original_line_sha256 ~ '^[0-9a-f]{64}$'),
  -- source_position is exactly {page, table, row_index, physical_column_index}.
  CONSTRAINT source_positions_position_shape_check
    CHECK (jsonb_typeof(source_position) = 'object'
           AND source_position ?& ARRAY['page', 'table', 'row_index', 'physical_column_index']
           AND (source_position - ARRAY['page', 'table', 'row_index', 'physical_column_index']) = '{}'::jsonb
           AND jsonb_typeof(source_position -> 'table') = 'string'
           AND jsonb_typeof(source_position -> 'page') = 'number'
           AND jsonb_typeof(source_position -> 'row_index') = 'number'
           AND jsonb_typeof(source_position -> 'physical_column_index') = 'number'
           AND (source_position ->> 'page') ~ '^[1-9][0-9]*$'
           AND (source_position ->> 'row_index') ~ '^(0|[1-9][0-9]*)$'
           AND (source_position ->> 'physical_column_index') ~ '^(0|[1-9][0-9]*)$'),
  -- Planner-derived identities are re-derived here from the stored lineage (contract 12.1).
  CONSTRAINT source_positions_table_id_check
    CHECK (source_table_label = (source_position ->> 'table')
           AND source_table_id = split_part(source_occurrence_id, ':', 1)
                                 || ':p' || (source_position ->> 'page')
                                 || ':t' || left(encode(sha256(convert_to(source_table_label, 'UTF8')), 'hex'), 16)),
  CONSTRAINT source_positions_analyte_id_check
    CHECK (source_analyte_id = 's8:col:' || (source_position ->> 'physical_column_index'))
);

CREATE INDEX source_positions_sample_event_idx ON matrix_map.source_positions (sample_event_id);
CREATE INDEX source_positions_substance_idx ON matrix_map.source_positions (substance_id);
CREATE INDEX source_positions_column_idx ON matrix_map.source_positions (source_table_id, source_analyte_id);

-- Security (M:156-161 pattern): no policies; only matrix_map_owner (BYPASSRLS, the identity of the
-- SECURITY DEFINER guards and the read RPC) may SELECT. The reviewed loader writes as postgres.
ALTER TABLE matrix_map.source_positions ENABLE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.source_positions FORCE ROW LEVEL SECURITY;
REVOKE ALL ON matrix_map.source_positions FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON matrix_map.source_positions TO matrix_map_owner;

COMMENT ON TABLE matrix_map.source_positions IS
  'N1: one row per loaded S8 source position (MEASURED, NOT_ANALYZED as printed in the source, '
  'PRINTED_LESS_THAN with a printed threshold whose detection-limit meaning is not established). '
  'Written only by the reviewed loader into release-controlled DRAs; never deleted (rollback is the '
  'DRA soft delete). Read through matrix_map.fetch_coverage_with_release_state only.';
COMMENT ON COLUMN matrix_map.source_positions.printed_threshold IS
  'PRINTED_LESS_THAN only: the number printed after ''<''. Detection-limit meaning NOT established; '
  'never stored or labelled as a detection limit.';

-- ---------------------------------------------------------------------------------------------
-- SECTION 2 -- guards on source_positions (contract 2 (a)-(c)).
-- ---------------------------------------------------------------------------------------------

-- 2a. Linkage (BEFORE INSERT OR UPDATE). SECURITY DEFINER: reads measurements/events/samples/dras
--     independent of the caller's RLS view. A MEASURED row's measurement carries the same key, event,
--     substance and provenance triple; a non-MEASURED key does not exist in measurements; the event's
--     sample belongs to a release-controlled DRA. On UPDATE the lineage is frozen and the only kind
--     change is the reviewed lifecycle correction PRINTED_LESS_THAN -> MEASURED (contract 6).
CREATE OR REPLACE FUNCTION matrix_map.enforce_source_position_linkage()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_control text;
  v_m       matrix_map.measurements%ROWTYPE;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF NEW.source_occurrence_id IS DISTINCT FROM OLD.source_occurrence_id
       OR NEW.sample_event_id IS DISTINCT FROM OLD.sample_event_id
       OR NEW.source_table_id IS DISTINCT FROM OLD.source_table_id
       OR NEW.source_table_label IS DISTINCT FROM OLD.source_table_label
       OR NEW.source_analyte_id IS DISTINCT FROM OLD.source_analyte_id
       OR NEW.printed_analyte IS DISTINCT FROM OLD.printed_analyte
       OR NEW.printed_text IS DISTINCT FROM OLD.printed_text
       OR NEW.printed_unit IS DISTINCT FROM OLD.printed_unit
       OR NEW.source_position IS DISTINCT FROM OLD.source_position
       OR NEW.original_line_sha256 IS DISTINCT FROM OLD.original_line_sha256
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
      RAISE EXCEPTION 'source_positions: the source lineage of % is immutable', OLD.source_occurrence_id
        USING ERRCODE = '42501';
    END IF;
    IF NEW.position_kind IS DISTINCT FROM OLD.position_kind
       AND NOT (OLD.position_kind = 'PRINTED_LESS_THAN' AND NEW.position_kind = 'MEASURED') THEN
      RAISE EXCEPTION 'source_positions: % may only change kind PRINTED_LESS_THAN -> MEASURED',
        OLD.source_occurrence_id USING ERRCODE = '42501';
    END IF;
  END IF;

  SELECT d.release_control_ref INTO v_control
  FROM matrix_map.sample_events e
  JOIN matrix_map.samples s ON s.id = e.sample_id
  JOIN matrix_map.dras d ON d.id = s.source_dra_id
  WHERE e.id = NEW.sample_event_id;
  IF v_control IS NULL THEN
    RAISE EXCEPTION 'source_positions: event % does not belong to a release-controlled DRA', NEW.sample_event_id
      USING ERRCODE = '42501';
  END IF;

  IF NEW.position_kind = 'MEASURED' THEN
    SELECT * INTO v_m FROM matrix_map.measurements m WHERE m.id = NEW.measurement_id;
    IF NOT FOUND
       OR v_m.source_occurrence_id IS DISTINCT FROM NEW.source_occurrence_id
       OR v_m.sample_event_id IS DISTINCT FROM NEW.sample_event_id
       OR v_m.substance_id IS DISTINCT FROM NEW.substance_id
       OR v_m.source_origin IS DISTINCT FROM NEW.source_origin
       OR v_m.source_adjudication_ref IS DISTINCT FROM NEW.source_adjudication_ref
       OR v_m.release_disposition_ref IS DISTINCT FROM NEW.release_disposition_ref THEN
      RAISE EXCEPTION 'source_positions: MEASURED position % does not match its measurement (key, event, substance, provenance)',
        NEW.source_occurrence_id USING ERRCODE = '23514';
    END IF;
  ELSIF EXISTS (SELECT 1 FROM matrix_map.measurements m WHERE m.source_occurrence_id = NEW.source_occurrence_id) THEN
    RAISE EXCEPTION 'source_positions: % is a measurement key; a % position cannot share it',
      NEW.source_occurrence_id, NEW.position_kind USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.enforce_source_position_linkage() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_source_position_linkage() FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER trg_source_positions_linkage
  BEFORE INSERT OR UPDATE ON matrix_map.source_positions
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_source_position_linkage();

-- 2b. The existing release-controlled content guard (M section 4e; unchanged): loader only, never
--     while the DRA is public, under the per-DRA advisory lock flip_dra_public holds.
CREATE TRIGGER trg_source_positions_release_controlled_content
  BEFORE INSERT OR UPDATE OR DELETE ON matrix_map.source_positions
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_release_controlled_content_write();

-- 2c. DELETE (and TRUNCATE) refused in every state, for every role. Rollback is the DRA soft delete.
CREATE OR REPLACE FUNCTION matrix_map.refuse_source_position_delete()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  RAISE EXCEPTION 'source_positions rows are never deleted (rollback is the DRA soft delete)'
    USING ERRCODE = '42501';
END;
$$;

ALTER FUNCTION matrix_map.refuse_source_position_delete() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.refuse_source_position_delete() FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER trg_source_positions_no_delete
  BEFORE DELETE ON matrix_map.source_positions
  FOR EACH ROW EXECUTE FUNCTION matrix_map.refuse_source_position_delete();
CREATE TRIGGER trg_source_positions_no_truncate
  BEFORE TRUNCATE ON matrix_map.source_positions
  FOR EACH STATEMENT EXECUTE FUNCTION matrix_map.refuse_source_position_delete();

-- ---------------------------------------------------------------------------------------------
-- SECTION 3 -- guards on existing tables (contract 3).
-- ---------------------------------------------------------------------------------------------

-- 3a. measurements: two DEFERRABLE INITIALLY DEFERRED constraint triggers, one function. The
--     function re-reads the current row by id at check time (independent of the loader marker).
--     Scope: key ~ '^[0-9a-f]{64}:' AND the measurement's DRA is release-controlled -> a MEASURED
--     position with the same key, event and measurement_id must exist. Regardless of scope, every
--     position linked to this measurement_id must match the current row (a linked key cannot be
--     changed or set to NULL). Non-S8 keys and keys on ordinary DRAs are unaffected.
CREATE OR REPLACE FUNCTION matrix_map.enforce_measurement_source_position()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_id      uuid;
  v_m       matrix_map.measurements%ROWTYPE;
  v_control text;
BEGIN
  -- id is not in the UPDATE OF column list, and the foreign key (ON DELETE RESTRICT, NO ACTION on
  -- update) already refuses re-keying a linked row, so the current id is the only one to check.
  IF TG_OP IN ('INSERT', 'UPDATE') THEN
    v_id := NEW.id;
  ELSE
    RETURN NULL;
  END IF;

  SELECT * INTO v_m FROM matrix_map.measurements m WHERE m.id = v_id;
  IF NOT FOUND THEN
    RETURN NULL;  -- deleted later in the same transaction (a linked row cannot be: ON DELETE RESTRICT)
  END IF;

  IF EXISTS (SELECT 1 FROM matrix_map.source_positions p
             WHERE p.measurement_id = v_m.id
               AND (p.source_occurrence_id IS DISTINCT FROM v_m.source_occurrence_id
                    OR p.sample_event_id IS DISTINCT FROM v_m.sample_event_id
                    OR p.substance_id IS DISTINCT FROM v_m.substance_id
                    OR p.source_origin IS DISTINCT FROM v_m.source_origin
                    OR p.source_adjudication_ref IS DISTINCT FROM v_m.source_adjudication_ref
                    OR p.release_disposition_ref IS DISTINCT FROM v_m.release_disposition_ref)) THEN
    RAISE EXCEPTION 'measurements: % no longer matches its linked source position (key, event, substance, provenance)',
      v_m.id USING ERRCODE = '23514';
  END IF;

  IF v_m.source_occurrence_id ~ '^[0-9a-f]{64}:' THEN
    SELECT d.release_control_ref INTO v_control
    FROM matrix_map.sample_events e
    JOIN matrix_map.samples s ON s.id = e.sample_id
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE e.id = v_m.sample_event_id;
    IF v_control IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM matrix_map.source_positions p
                       WHERE p.source_occurrence_id = v_m.source_occurrence_id
                         AND p.sample_event_id = v_m.sample_event_id
                         AND p.measurement_id = v_m.id
                         AND p.position_kind = 'MEASURED') THEN
      RAISE EXCEPTION 'measurements: S8 measurement % in a release-controlled DRA has no MEASURED source position',
        v_m.source_occurrence_id USING ERRCODE = '23514';
    END IF;
  END IF;
  RETURN NULL;
END;
$$;

ALTER FUNCTION matrix_map.enforce_measurement_source_position() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_measurement_source_position() FROM PUBLIC, anon, authenticated, service_role;

CREATE CONSTRAINT TRIGGER trg_measurements_source_position_insert
  AFTER INSERT ON matrix_map.measurements
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW
  WHEN (NEW.source_occurrence_id IS NOT NULL)
  EXECUTE FUNCTION matrix_map.enforce_measurement_source_position();

CREATE CONSTRAINT TRIGGER trg_measurements_source_position_update
  AFTER UPDATE OF source_occurrence_id, sample_event_id, substance_id, source_origin,
                  source_adjudication_ref, release_disposition_ref ON matrix_map.measurements
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW
  WHEN (NEW.source_occurrence_id IS NOT NULL OR OLD.source_occurrence_id IS NOT NULL)
  EXECUTE FUNCTION matrix_map.enforce_measurement_source_position();

-- 3b. Reparent guards: an event or sample referenced (directly or through its events) by a source
--     position never moves to another sample / DRA.
CREATE OR REPLACE FUNCTION matrix_map.refuse_reparent_with_source_positions()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  IF TG_TABLE_NAME = 'sample_events' THEN
    IF EXISTS (SELECT 1 FROM matrix_map.source_positions p WHERE p.sample_event_id = OLD.id) THEN
      RAISE EXCEPTION 'sample_events: event % carries source positions and cannot move to another sample', OLD.id
        USING ERRCODE = '42501';
    END IF;
  ELSIF TG_TABLE_NAME = 'samples' THEN
    IF EXISTS (SELECT 1 FROM matrix_map.source_positions p
               JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
               WHERE e.sample_id = OLD.id) THEN
      RAISE EXCEPTION 'samples: sample % carries source positions and cannot move to another DRA', OLD.id
        USING ERRCODE = '42501';
    END IF;
  ELSE
    RAISE EXCEPTION 'refuse_reparent_with_source_positions attached to unexpected table %', TG_TABLE_NAME
      USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.refuse_reparent_with_source_positions() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.refuse_reparent_with_source_positions() FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER trg_sample_events_reparent_guard
  BEFORE UPDATE OF sample_id ON matrix_map.sample_events
  FOR EACH ROW
  WHEN (NEW.sample_id IS DISTINCT FROM OLD.sample_id)
  EXECUTE FUNCTION matrix_map.refuse_reparent_with_source_positions();

CREATE TRIGGER trg_samples_reparent_guard
  BEFORE UPDATE OF source_dra_id ON matrix_map.samples
  FOR EACH ROW
  WHEN (NEW.source_dra_id IS DISTINCT FROM OLD.source_dra_id)
  EXECUTE FUNCTION matrix_map.refuse_reparent_with_source_positions();

-- 3c. Publish completeness: a release-controlled DRA holding an in-scope S8 measurement without its
--     MEASURED position (an unbackfilled canary) cannot go public. Alongside trg_dras_public_flip_only
--     and trg_dras_release_control; fires inside flip_dra_public's guarded UPDATE.
CREATE OR REPLACE FUNCTION matrix_map.enforce_publish_requires_positions()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM matrix_map.measurements m
    JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
    JOIN matrix_map.samples s ON s.id = e.sample_id
    WHERE s.source_dra_id = NEW.id
      AND m.source_occurrence_id ~ '^[0-9a-f]{64}:'
      AND NOT EXISTS (SELECT 1 FROM matrix_map.source_positions p
                      WHERE p.measurement_id = m.id
                        AND p.position_kind = 'MEASURED'
                        AND p.source_occurrence_id = m.source_occurrence_id
                        AND p.sample_event_id = m.sample_event_id)) THEN
    RAISE EXCEPTION 'dras: release-controlled DRA % holds S8 measurements without their MEASURED source position; backfill before publication',
      NEW.id USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.enforce_publish_requires_positions() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_publish_requires_positions() FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER trg_dras_publish_requires_positions
  BEFORE UPDATE OF public ON matrix_map.dras
  FOR EACH ROW
  WHEN (OLD.public = false AND NEW.public = true AND NEW.release_control_ref IS NOT NULL)
  EXECUTE FUNCTION matrix_map.enforce_publish_requires_positions();

-- 3d. serialize_substance_write_with_release (M:645-678) REPLACED: now SECURITY DEFINER (source_positions
--     is revoked and FORCE RLS, so an invoker function would fail for non-owner writers such as
--     service_role) and extended to substances referenced by source positions. The trigger
--     trg_substances_serialize_with_release is unchanged.
CREATE OR REPLACE FUNCTION matrix_map.serialize_substance_write_with_release()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_dra uuid;
BEGIN
  FOR v_dra IN
    SELECT DISTINCT q.dra_id FROM (
      SELECT d.id AS dra_id
      FROM matrix_map.measurements m
      JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
      JOIN matrix_map.samples s ON s.id = e.sample_id
      JOIN matrix_map.dras d ON d.id = s.source_dra_id
      WHERE m.substance_id = OLD.id
        AND d.release_control_ref IS NOT NULL
        AND d.public = false
      UNION
      SELECT d.id AS dra_id
      FROM matrix_map.source_positions p
      JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
      JOIN matrix_map.samples s ON s.id = e.sample_id
      JOIN matrix_map.dras d ON d.id = s.source_dra_id
      WHERE p.substance_id = OLD.id
        AND d.release_control_ref IS NOT NULL
        AND d.public = false
    ) q
    ORDER BY q.dra_id
  LOOP
    PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || v_dra::text, 0));
  END LOOP;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.serialize_substance_write_with_release() OWNER TO matrix_map_owner;
REVOKE ALL ON FUNCTION matrix_map.serialize_substance_write_with_release() FROM PUBLIC, anon, authenticated, service_role;

-- 3e. dra_release_content_sha256 (M:173-215) REPLACED. Identical segments and order; the substance
--     set is the union of measurement- and position-referenced substances (identical when a DRA has
--     no positions); ONLY WHEN the DRA has source positions, a 'positions:' segment is appended
--     (rows ordered by source_occurrence_id COLLATE "C"; created_at excluded). Otherwise the segment
--     is NULL and concat_ws drops it, so every hash of a DRA without positions is byte-identical.
CREATE OR REPLACE FUNCTION matrix_map.dra_release_content_sha256(p_dra_id uuid)
RETURNS text
LANGUAGE sql
STABLE
SET search_path = matrix_map, pg_temp
SET TimeZone = 'UTC'
AS $$
  -- Pinned: TimeZone (timestamptz text rendering) and COLLATE "C" ordering, so the hash does not
  -- depend on the session that computes it (registration vs publication).
  SELECT encode(sha256(convert_to(concat_ws(E'\n',
    'dra:' || coalesce((
      SELECT (to_jsonb(d) - 'public' - 'consumer_hold_ref' - 'statistics_mode' - 'created_at')::text
      FROM matrix_map.dras d WHERE d.id = p_dra_id), ''),
    'samples:' || coalesce((
      SELECT string_agg(x, E'\n' ORDER BY x COLLATE "C") FROM (
        SELECT (to_jsonb(s) - 'geometry' - 'created_at' - 'updated_at')::text AS x
        FROM matrix_map.samples s WHERE s.source_dra_id = p_dra_id) q), ''),
    'events:' || coalesce((
      SELECT string_agg(x, E'\n' ORDER BY x COLLATE "C") FROM (
        SELECT (to_jsonb(e) - 'created_at')::text AS x
        FROM matrix_map.sample_events e
        JOIN matrix_map.samples s ON s.id = e.sample_id
        WHERE s.source_dra_id = p_dra_id) q), ''),
    'measurements:' || coalesce((
      SELECT string_agg(x, E'\n' ORDER BY x COLLATE "C") FROM (
        SELECT (to_jsonb(m) - 'created_at')::text AS x
        FROM matrix_map.measurements m
        JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
        JOIN matrix_map.samples s ON s.id = e.sample_id
        WHERE s.source_dra_id = p_dra_id) q), ''),
    'substances:' || coalesce((
      SELECT string_agg(x, E'\n' ORDER BY x COLLATE "C") FROM (
        SELECT DISTINCT (to_jsonb(sub) - 'created_at')::text AS x
        FROM matrix_map.substances sub
        WHERE sub.id IN (
          SELECT m.substance_id
          FROM matrix_map.measurements m
          JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id
          WHERE s.source_dra_id = p_dra_id
          UNION
          SELECT p.substance_id
          FROM matrix_map.source_positions p
          JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id
          WHERE s.source_dra_id = p_dra_id AND p.substance_id IS NOT NULL)) q), ''),
    (SELECT 'positions:' || string_agg(x, E'\n' ORDER BY k COLLATE "C") FROM (
       SELECT p.source_occurrence_id AS k, (to_jsonb(p) - 'created_at')::text AS x
       FROM matrix_map.source_positions p
       JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
       JOIN matrix_map.samples s ON s.id = e.sample_id
       WHERE s.source_dra_id = p_dra_id) q)
  ), 'UTF8')), 'hex');
$$;

ALTER FUNCTION matrix_map.dra_release_content_sha256(uuid) OWNER TO matrix_map_owner;
REVOKE ALL ON FUNCTION matrix_map.dra_release_content_sha256(uuid) FROM PUBLIC, anon, authenticated, service_role;

-- 3f. Grant postcondition of the two replaced functions (see the header precondition): EXECUTE is
--     held by no role other than the owner, postgres and supabase_admin. Otherwise the whole file
--     aborts and nothing is applied.
DO $$
DECLARE
  v_bad text;
BEGIN
  SELECT string_agg(DISTINCT p.proname || ':' || coalesce(r.rolname, 'PUBLIC'), ', ') INTO v_bad
  FROM pg_proc p
  CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
  LEFT JOIN pg_roles r ON r.oid = a.grantee
  WHERE p.oid IN ('matrix_map.dra_release_content_sha256(uuid)'::regprocedure,
                  'matrix_map.serialize_substance_write_with_release()'::regprocedure)
    AND a.privilege_type = 'EXECUTE'
    AND a.grantee <> p.proowner
    AND coalesce(r.rolname, 'PUBLIC') NOT IN ('postgres', 'supabase_admin');
  IF v_bad IS NOT NULL THEN
    RAISE EXCEPTION 'N1 precondition: unexpected EXECUTE grantees on the replaced functions: %', v_bad
      USING ERRCODE = '42501';
  END IF;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- SECTION 4 -- read RPC (contract 4 as amended by 9.3, 9.4, 10.1, 12.2-12.4, 13.4).
-- ---------------------------------------------------------------------------------------------
-- matrix_map.fetch_coverage_with_release_state(p_sample_ids uuid[], p_kinds text[] DEFAULT NULL,
--   p_columns text[] DEFAULT NULL, p_limit int DEFAULT 100, p_offset int DEFAULT 0) RETURNS jsonb
--
-- Authentication, allowlist and visibility exactly as fetch_unlocated_samples (admin/matrix_admin
-- OR public OR private grant; DRA not deleted). Invisible ids are dropped silently, BEFORE any
-- aggregate. SQLSTATE 22023 on: NULL/empty/multi-dimensional p_sample_ids or one with a NULL element,
-- more than 5000 ids, an empty p_kinds or p_columns (use NULL for "all"), an unknown kind, a malformed
-- column key (format only, never existence), p_limit outside 1..1000, p_offset NULL or < 0.
--
-- Returned object keys (exactly):
--   positions                the filtered page (p_limit/p_offset), ordered by sample_id, event_date
--                            NULLS LAST, sample_event_id, source_table_id, source_analyte_id,
--                            source_occurrence_id (text keys COLLATE "C")
--   filtered_total           int: visible positions after p_kinds/p_columns
--   counts_by_kind           {filtered: {measured, not_analyzed, printed_less_than},
--                             unfiltered: {measured, not_analyzed, printed_less_than}}
--   counts_by_dra            unfiltered: [{source_dra_id, measured, not_analyzed, printed_less_than}]
--                            ordered by source_dra_id
--   column_facets            unfiltered: [{column_key ('<source_table_id>|<source_analyte_id>'),
--                            source_table_id, source_analyte_id, printed_label, source_table_label,
--                            bound_catalog_names (text[]), measured, not_analyzed, printed_less_than}]
--                            ordered by column_key COLLATE "C"
--   samples_with_positions   unfiltered: uuid[] (sorted)
--   release_controlled_dras  same value as fetch_release_controlled_dras() in the same snapshot
--
-- Position row keys (exactly; frontend mapping check list):
--   sample_id                      uuid
--   sample_display_name            text
--   sample_station_id              text
--   sample_event_id                uuid
--   event_date                     date (ISO text in JSON) or null
--   date_precision                 text
--   position_kind                  'MEASURED' | 'NOT_ANALYZED' | 'PRINTED_LESS_THAN'
--   source_occurrence_id           text
--   source_table_id                text
--   source_table_label             text
--   source_analyte_id              text
--   printed_analyte                text
--   substance_key                  text or null (catalog substance bound to THIS record)
--   substance_display_name         text or null
--   printed_text                   text (verbatim)
--   printed_threshold              text or null (PRINTED_LESS_THAN only; detection-limit meaning not established)
--   printed_unit                   text or null
--   stored_measurement_value       text, null unless MEASURED
--   stored_measurement_unit        text, null unless MEASURED
--   stored_measurement_qualifier   text, null unless MEASURED (or no qualifier)
--   stored_measurement_censored    text ('true'/'false'), null unless MEASURED
--   source_page                    int
--   source_row_index               int
--   source_physical_column_index   int
--   original_line_sha256           text
--   coordinate_state               'located' | 'unlocated'
--   source_dra_id                  uuid
--   source_dra_title               text
CREATE OR REPLACE FUNCTION matrix_map.fetch_coverage_with_release_state(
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
    RAISE EXCEPTION 'fetch_coverage_with_release_state requires authenticated context' USING ERRCODE = '42501';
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
                     WHERE v IS NULL OR v NOT IN ('MEASURED', 'NOT_ANALYZED', 'PRINTED_LESS_THAN'))) THEN
    RAISE EXCEPTION 'p_kinds must be NULL or a non-empty array of MEASURED, NOT_ANALYZED, PRINTED_LESS_THAN'
      USING ERRCODE = '22023';
  END IF;
  IF p_columns IS NOT NULL
     AND (cardinality(p_columns) = 0 OR array_ndims(p_columns) <> 1
          OR EXISTS (SELECT 1 FROM unnest(p_columns) c(v)
                     WHERE v IS NULL
                        OR v !~ '^[0-9a-f]{64}:p[1-9][0-9]*:t[0-9a-f]{16}[|]s8:col:(0|[1-9][0-9]*)$')) THEN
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
                 'measured',          count(*) FILTER (WHERE position_kind = 'MEASURED'),
                 'not_analyzed',      count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED'),
                 'printed_less_than', count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN'))
        FROM filt),
      'unfiltered', (
        SELECT jsonb_build_object(
                 'measured',          count(*) FILTER (WHERE position_kind = 'MEASURED'),
                 'not_analyzed',      count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED'),
                 'printed_less_than', count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN'))
        FROM vis)),
    'counts_by_dra', (
      SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'source_dra_id',     c.source_dra_id,
               'measured',          c.measured,
               'not_analyzed',      c.not_analyzed,
               'printed_less_than', c.printed_less_than) ORDER BY c.source_dra_id), '[]'::jsonb)
      FROM (
        SELECT source_dra_id,
               count(*) FILTER (WHERE position_kind = 'MEASURED')          AS measured,
               count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED')      AS not_analyzed,
               count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN') AS printed_less_than
        FROM vis GROUP BY source_dra_id) c),
    'column_facets', (
      SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'column_key',          f.column_key,
               'source_table_id',     f.source_table_id,
               'source_analyte_id',   f.source_analyte_id,
               'printed_label',       f.printed_label,
               'source_table_label',  f.source_table_label,
               'bound_catalog_names', to_jsonb(f.bound_catalog_names),
               'measured',            f.measured,
               'not_analyzed',        f.not_analyzed,
               'printed_less_than',   f.printed_less_than) ORDER BY f.column_key COLLATE "C"), '[]'::jsonb)
      FROM (
        SELECT column_key, source_table_id, source_analyte_id,
               min(printed_analyte COLLATE "C")    AS printed_label,
               min(source_table_label COLLATE "C") AS source_table_label,
               COALESCE(array_agg(DISTINCT substance_display_name ORDER BY substance_display_name)
                          FILTER (WHERE substance_display_name IS NOT NULL), ARRAY[]::text[]) AS bound_catalog_names,
               count(*) FILTER (WHERE position_kind = 'MEASURED')          AS measured,
               count(*) FILTER (WHERE position_kind = 'NOT_ANALYZED')      AS not_analyzed,
               count(*) FILTER (WHERE position_kind = 'PRINTED_LESS_THAN') AS printed_less_than
        FROM vis GROUP BY column_key, source_table_id, source_analyte_id) f),
    'samples_with_positions', (
      SELECT COALESCE(jsonb_agg(x.sample_id ORDER BY x.sample_id), '[]'::jsonb)
      FROM (SELECT DISTINCT sample_id FROM vis) x),
    'release_controlled_dras', matrix_map.fetch_release_controlled_dras()
  ) INTO v_out;

  RETURN v_out;
END;
$$;

ALTER FUNCTION matrix_map.fetch_coverage_with_release_state(uuid[], text[], text[], integer, integer) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_coverage_with_release_state(uuid[], text[], text[], integer, integer)
  FROM PUBLIC, anon, service_role;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_coverage_with_release_state(uuid[], text[], text[], integer, integer)
  TO authenticated;

COMMENT ON FUNCTION matrix_map.fetch_coverage_with_release_state(uuid[], text[], text[], integer, integer) IS
  '2026-12-14 N1: recorded S8 source positions for the selected samples (visible only), filtered page, '
  'server-side counts and facets, and the caller-visible release-control map, in one snapshot. '
  'S8_N1_COVERAGE_RPC_V1';

-- ---------------------------------------------------------------------------------------------
-- SECTION 9 -- revoke the transient CREATE grant (steady-state posture).
-- ---------------------------------------------------------------------------------------------
REVOKE CREATE ON SCHEMA matrix_map FROM matrix_map_owner;

-- Ask PostgREST to reload its schema cache when this transaction commits.
NOTIFY pgrst, 'reload schema';

COMMIT;
