-- N1 ROLLBACK DRAFT. NEVER APPLY without its own reviewed owner-approved Supabase write gate. Not a migration (kept out of
-- supabase/migrations on purpose). Valid only while matrix_map.source_positions is empty. A rollback packet must also
-- (a) disable/revert the Coverage frontend first (dropping the RPC puts the Coverage view in its error state) and
-- (b) handle the migration-history row 20261214120000 in a separately approved step.
-- ROLLBACK_N1_DRAFT.sql -- revert of supabase/migrations/20261214120000_matrix_map_s8_source_positions.sql (N1)
--
-- STATUS: DRAFT. NOT APPLIED. NOT A MIGRATION (lives in the ignored .tmp/ folder; never place it in
-- supabase/migrations/). Applying it is a Supabase write that requires the CLAUDE.md Supabase-protocol
-- rule-2 gate: exact bytes + SHA256, /codex-review GREEN on these exact bytes, and the owner's explicit
-- approval of this exact write. MCP apply_migration is not authorized for it.
--
-- When: only if the live N1 apply has an unforeseen effect on an existing writer, and ONLY WHILE
-- matrix_map.source_positions IS EMPTY (before the first N1 load or canary backfill). With rows present it
-- refuses (aborts as a whole, nothing changed): dropping loaded positions is a data decision for the owner,
-- not a rollback.
--
-- What it does, in ONE transaction (lock_timeout 5s; on a lock conflict the whole file aborts):
--   * refuses unless the applier bypasses RLS (source_positions is FORCE RLS without policies, so an
--     emptiness check by a non-BYPASSRLS owner would see no rows) and the table is empty, under an
--     ACCESS EXCLUSIVE lock so no row can be inserted between the check and the drop;
--   * drops the coverage read RPC fetch_coverage_with_release_state;
--   * drops the five triggers N1 added to existing tables (dras publish guard, the two measurements
--     constraint triggers, the sample_events and samples reparent guards);
--   * restores M's dra_release_content_sha256 and serialize_substance_write_with_release BYTE-FOR-BYTE from
--     20261208120000_matrix_map_s8_release_control.sql (body, LANGUAGE, STABLE, SECURITY INVOKER (the M
--     default; CREATE OR REPLACE resets the N1 SECURITY DEFINER of the serialize function), search_path,
--     TimeZone, owner matrix_map_owner, M's REVOKE). CREATE OR REPLACE keeps the ACL, which N1 left at the
--     live precondition (EXECUTE only matrix_map_owner, postgres, supabase_admin), so the grants equal M's;
--     every DRA content hash is then computed by M's exact body again (the canary's audited hash included);
--   * drops matrix_map.source_positions (with its four triggers, three indexes, CHECKs and foreign keys)
--     and the five N1 guard functions; no CASCADE anywhere (an unexpected dependency aborts the file);
--   * asserts the post-state and revokes the transient CREATE grant (M's steady-state posture).
-- It inserts, updates and deletes no row of any other table.
--
-- Locks (held until COMMIT, the transaction is short): ACCESS EXCLUSIVE on source_positions, and
-- DROP TRIGGER / the foreign-key drops take ACCESS EXCLUSIVE on dras, samples, sample_events, measurements
-- and substances, so readers of those tables wait for the few statements below. Apply when no matrix_map
-- writer or long reader is running.
--
-- Applier: postgres on live (BYPASSRLS, member of matrix_map_owner), exactly as for N1.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ---------------------------------------------------------------------------------------------
-- SECTION 0 -- preconditions (refuse, nothing changed).
-- ---------------------------------------------------------------------------------------------
LOCK TABLE matrix_map.source_positions IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND (rolsuper OR rolbypassrls)) THEN
    RAISE EXCEPTION 'N1 rollback refused: the applier must bypass RLS (source_positions is FORCE RLS)'
      USING ERRCODE = '42501';
  END IF;
  IF EXISTS (SELECT 1 FROM matrix_map.source_positions) THEN
    RAISE EXCEPTION 'N1 rollback refused: matrix_map.source_positions holds rows; this rollback is valid only while it is empty'
      USING ERRCODE = '55000';
  END IF;
END;
$$;

GRANT CREATE ON SCHEMA matrix_map TO matrix_map_owner;

-- ---------------------------------------------------------------------------------------------
-- SECTION 1 -- the read RPC and the triggers N1 added to existing tables.
-- ---------------------------------------------------------------------------------------------
DROP FUNCTION matrix_map.fetch_coverage_with_release_state(uuid[], text[], text[], integer, integer);

DROP TRIGGER trg_dras_publish_requires_positions ON matrix_map.dras;
DROP TRIGGER trg_measurements_source_position_insert ON matrix_map.measurements;
DROP TRIGGER trg_measurements_source_position_update ON matrix_map.measurements;
DROP TRIGGER trg_sample_events_reparent_guard ON matrix_map.sample_events;
DROP TRIGGER trg_samples_reparent_guard ON matrix_map.samples;

-- ---------------------------------------------------------------------------------------------
-- SECTION 2 -- M's two functions, byte-for-byte from 20261208120000_matrix_map_s8_release_control.sql
-- (SECTION 3 and SECTION 4f of M, definition + ALTER OWNER + REVOKE).
-- ---------------------------------------------------------------------------------------------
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
        JOIN matrix_map.measurements m ON m.substance_id = sub.id
        JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
        JOIN matrix_map.samples s ON s.id = e.sample_id
        WHERE s.source_dra_id = p_dra_id) q), '')
  ), 'UTF8')), 'hex');
$$;

ALTER FUNCTION matrix_map.dra_release_content_sha256(uuid) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.dra_release_content_sha256(uuid) FROM PUBLIC, anon, authenticated;

CREATE OR REPLACE FUNCTION matrix_map.serialize_substance_write_with_release()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_dra uuid;
BEGIN
  FOR v_dra IN
    SELECT DISTINCT d.id
    FROM matrix_map.measurements m
    JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
    JOIN matrix_map.samples s ON s.id = e.sample_id
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE m.substance_id = OLD.id
      AND d.release_control_ref IS NOT NULL
      AND d.public = false
    ORDER BY d.id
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
REVOKE EXECUTE ON FUNCTION matrix_map.serialize_substance_write_with_release() FROM PUBLIC, anon, authenticated;

-- ---------------------------------------------------------------------------------------------
-- SECTION 3 -- the N1 table and guard functions.
-- ---------------------------------------------------------------------------------------------
DROP TABLE matrix_map.source_positions;

DROP FUNCTION matrix_map.enforce_source_position_linkage();
DROP FUNCTION matrix_map.refuse_source_position_delete();
DROP FUNCTION matrix_map.enforce_measurement_source_position();
DROP FUNCTION matrix_map.refuse_reparent_with_source_positions();
DROP FUNCTION matrix_map.enforce_publish_requires_positions();

-- ---------------------------------------------------------------------------------------------
-- SECTION 4 -- post-state assertions (abort the whole file on any surprise).
-- ---------------------------------------------------------------------------------------------
DO $$
BEGIN
  IF to_regclass('matrix_map.source_positions') IS NOT NULL
     OR to_regprocedure('matrix_map.fetch_coverage_with_release_state(uuid[],text[],text[],integer,integer)') IS NOT NULL
     OR to_regprocedure('matrix_map.enforce_source_position_linkage()') IS NOT NULL
     OR to_regprocedure('matrix_map.refuse_source_position_delete()') IS NOT NULL
     OR to_regprocedure('matrix_map.enforce_measurement_source_position()') IS NOT NULL
     OR to_regprocedure('matrix_map.refuse_reparent_with_source_positions()') IS NOT NULL
     OR to_regprocedure('matrix_map.enforce_publish_requires_positions()') IS NOT NULL THEN
    RAISE EXCEPTION 'N1 rollback: an N1 object is still present';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_trigger t
             JOIN pg_class c ON c.oid = t.tgrelid
             JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'matrix_map'
               AND t.tgname IN ('trg_dras_publish_requires_positions', 'trg_measurements_source_position_insert',
                                'trg_measurements_source_position_update', 'trg_sample_events_reparent_guard',
                                'trg_samples_reparent_guard')) THEN
    RAISE EXCEPTION 'N1 rollback: an N1 trigger is still present';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_proc
             WHERE oid IN ('matrix_map.dra_release_content_sha256(uuid)'::regprocedure,
                           'matrix_map.serialize_substance_write_with_release()'::regprocedure)
               AND (prosecdef OR pg_get_userbyid(proowner) <> 'matrix_map_owner')) THEN
    RAISE EXCEPTION 'N1 rollback: the restored M functions must be SECURITY INVOKER and owned by matrix_map_owner';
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
