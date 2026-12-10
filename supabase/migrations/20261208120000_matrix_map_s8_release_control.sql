-- 20261208120000_matrix_map_s8_release_control.sql
--
-- STATUS: DRAFT. NOT APPLIED. Applying this file is a Supabase write that requires the
-- CLAUDE.md Supabase-protocol rule-2 gate: exact bytes + SHA256, /codex-review GREEN on these
-- exact bytes, and the owner's explicit approval of this exact write. MCP apply_migration is
-- not authorized for it.
--
-- Purpose (plan r29b, owner-approved S8 ADMIN-ONLY STAGING path, 2026-12-08):
--   R2 source identity + provenance columns; A3 "unlocated" samples (no invented pins);
--   permanent release control on dedicated S8 DRAs with a mandatory grant/publication guard;
--   per-DRA statistics mode for the S3 exclusion; three additive read RPCs for the existing
--   Matrix Options Database frontend (fetch_unlocated_samples, fetch_release_controlled_dras,
--   fetch_measurements_with_release_state). fetch_measurements_for_samples is NOT replaced.
--   fetch_samples_with_hidden_summary is replaced (SECTION 7) only to drop release-controlled
--   DRAs from the member hidden summary. flip_dra_public is replaced; its
--   non-release-controlled path is behaviour-identical to the live definition read 2026-12-08.
--
-- Data: this migration inserts, updates and deletes NO rows. It creates no DRA, sets no hold,
-- registers no release and publishes nothing. Existing rows: every new column is NULL, and
-- samples.coordinate_state defaults to 'located' (all existing samples have geometry).
--
-- Live facts this relies on (read-only preflight 2026-12-08):
--   * functions are owned by matrix_map_owner (BYPASSRLS, not superuser); tables by postgres;
--   * authenticated holds SELECT only on dras/samples/sample_events/measurements and
--     SELECT+INSERT on private_data_grants; matrix_map_owner holds SELECT+UPDATE on dras;
--   * reviewed loaders write as role postgres through the session pooler.

BEGIN;

-- ---------------------------------------------------------------------------------------------
-- SECTION 0 -- transient CREATE for the owner-transfer pattern (revoked in SECTION 9).
-- ---------------------------------------------------------------------------------------------
GRANT CREATE ON SCHEMA matrix_map TO matrix_map_owner;

-- ---------------------------------------------------------------------------------------------
-- SECTION 1 -- source identity, provenance and the unlocated coordinate state.
-- ---------------------------------------------------------------------------------------------
ALTER TABLE matrix_map.dras
  ADD COLUMN release_control_ref text,
  ADD COLUMN consumer_hold_ref   text,
  ADD COLUMN statistics_mode     text,
  ADD COLUMN release_caveat      text;

ALTER TABLE matrix_map.dras
  ADD CONSTRAINT dras_statistics_mode_check
    CHECK (statistics_mode IS NULL OR statistics_mode IN ('S1', 'S3')),
  ADD CONSTRAINT dras_release_control_ref_nonblank
    CHECK (release_control_ref IS NULL OR length(btrim(release_control_ref)) > 0),
  -- Control fields exist only on release-controlled DRAs, and every release-controlled DRA
  -- carries an explicit statistics mode.
  ADD CONSTRAINT dras_release_control_fields_check
    CHECK (
      (release_control_ref IS NULL
        AND consumer_hold_ref IS NULL AND statistics_mode IS NULL AND release_caveat IS NULL)
      OR (release_control_ref IS NOT NULL AND statistics_mode IS NOT NULL)
    );

COMMENT ON COLUMN matrix_map.dras.release_control_ref IS
  'Permanent release-control identity (plan r29b 6a.5). Immutable once set. While set: no active '
  'private_data_grants may exist on the DRA, site-aggregate candidates are refused, and every '
  'false->true change of public requires a registered member release (flip_dra_public).';
COMMENT ON COLUMN matrix_map.dras.consumer_hold_ref IS
  'Aquatic consumer-hold reference. Set by the reviewed loader; cleared only inside the guarded '
  'publication transaction of flip_dra_public.';
COMMENT ON COLUMN matrix_map.dras.statistics_mode IS
  'S1 = rows enter Database statistics; S3 = rows are shown but excluded from statistics with '
  'disclosure. Required on every release-controlled DRA.';

ALTER TABLE matrix_map.samples
  ALTER COLUMN geometry DROP NOT NULL,
  ALTER COLUMN bnrrm_station_id DROP NOT NULL,
  ALTER COLUMN coordinate_quality_tier DROP NOT NULL,
  ADD COLUMN source_station_key text,
  ADD COLUMN coordinate_state text NOT NULL DEFAULT 'located';

ALTER TABLE matrix_map.samples
  ADD CONSTRAINT samples_coordinate_state_check
    CHECK (coordinate_state IN ('located', 'unlocated')),
  -- 'unlocated' is an explicit state, never an overloaded tier: no geometry and no tier.
  ADD CONSTRAINT samples_coordinate_state_consistency
    CHECK (
      (coordinate_state = 'located' AND geometry IS NOT NULL AND coordinate_quality_tier IS NOT NULL)
      OR (coordinate_state = 'unlocated' AND geometry IS NULL AND coordinate_quality_tier IS NULL)
    ),
  -- Every sample keeps a durable identity: a BN-RRM station id or a namespaced source key.
  ADD CONSTRAINT samples_station_identity_check
    CHECK (bnrrm_station_id IS NOT NULL OR source_station_key IS NOT NULL),
  ADD CONSTRAINT samples_source_station_key_nonblank
    CHECK (source_station_key IS NULL OR length(btrim(source_station_key)) > 0);

CREATE UNIQUE INDEX samples_source_station_key_uq
  ON matrix_map.samples (source_station_key) WHERE source_station_key IS NOT NULL;

ALTER TABLE matrix_map.sample_events
  ADD COLUMN source_event_key text;

ALTER TABLE matrix_map.sample_events
  ADD CONSTRAINT sample_events_source_event_key_nonblank
    CHECK (source_event_key IS NULL OR length(btrim(source_event_key)) > 0);

CREATE UNIQUE INDEX sample_events_source_event_key_uq
  ON matrix_map.sample_events (source_event_key) WHERE source_event_key IS NOT NULL;

ALTER TABLE matrix_map.measurements
  ADD COLUMN source_occurrence_id    text,
  ADD COLUMN source_origin           text,
  ADD COLUMN source_adjudication_ref text,
  ADD COLUMN release_disposition_ref text;

ALTER TABLE matrix_map.measurements
  ADD CONSTRAINT measurements_source_origin_check
    CHECK (source_origin IS NULL OR source_origin IN ('S8_NEW', 'REUSED_S6', 'REUSED_S7')),
  -- Provenance is mandatory whenever a source occurrence key is present (plan 6a.3).
  ADD CONSTRAINT measurements_source_provenance_check
    CHECK (
      source_occurrence_id IS NULL
      OR (length(btrim(source_occurrence_id)) > 0
          AND source_origin IS NOT NULL
          AND source_adjudication_ref IS NOT NULL AND length(btrim(source_adjudication_ref)) > 0
          AND release_disposition_ref IS NOT NULL AND length(btrim(release_disposition_ref)) > 0)
    );

CREATE UNIQUE INDEX measurements_source_occurrence_id_uq
  ON matrix_map.measurements (source_occurrence_id) WHERE source_occurrence_id IS NOT NULL;

-- ---------------------------------------------------------------------------------------------
-- SECTION 2 -- member-release registrations (single use; written only by a reviewed owner write).
-- ---------------------------------------------------------------------------------------------
CREATE TABLE matrix_map.dra_release_registrations (
  id                            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  dra_id                        uuid NOT NULL REFERENCES matrix_map.dras (id) ON DELETE RESTRICT,
  audience                      text NOT NULL CHECK (audience = 'members'),
  disposition_ref               text NOT NULL CHECK (length(btrim(disposition_ref)) > 0),
  statistics_mode               text NOT NULL CHECK (statistics_mode IN ('S1', 'S3')),
  statistics_authorization_ref  text NOT NULL CHECK (length(btrim(statistics_authorization_ref)) > 0),
  publisher_user_id             uuid NOT NULL,
  content_sha256                text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  registered_at                 timestamptz NOT NULL DEFAULT now(),
  registered_by_role            text NOT NULL DEFAULT current_user,
  consumed_at                   timestamptz,
  consumed_by                   uuid,
  voided_at                     timestamptz,
  voided_by_role                text,
  void_reason                   text,
  CHECK ((consumed_at IS NULL) = (consumed_by IS NULL)),
  CHECK ((voided_at IS NULL) = (voided_by_role IS NULL)),
  CHECK ((voided_at IS NULL) = (void_reason IS NULL)),
  CHECK (void_reason IS NULL OR length(btrim(void_reason)) > 0),
  CHECK (consumed_at IS NULL OR voided_at IS NULL)
);

-- At most one open (neither consumed nor voided) registration per DRA.
CREATE UNIQUE INDEX dra_release_registrations_open_uq
  ON matrix_map.dra_release_registrations (dra_id) WHERE consumed_at IS NULL AND voided_at IS NULL;

ALTER TABLE matrix_map.dra_release_registrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.dra_release_registrations FORCE ROW LEVEL SECURITY;
-- No policies: authenticated/anon have neither privileges nor policies. matrix_map_owner
-- (BYPASSRLS) reads and consumes registrations inside flip_dra_public only.
REVOKE ALL ON matrix_map.dra_release_registrations FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, UPDATE ON matrix_map.dra_release_registrations TO matrix_map_owner;

COMMENT ON TABLE matrix_map.dra_release_registrations IS
  'Registered Aquatic member-release dispositions for release-controlled DRAs (plan r29b 6a.5). '
  'Inserted only by a reviewed, owner-approved write; consumed once by flip_dra_public.';

-- ---------------------------------------------------------------------------------------------
-- SECTION 3 -- canonical content hash of a DRA (publication hash check; plan 6a.5, 6b.1).
-- Covers the DRA row (minus public, hold and statistics_mode, which the guarded publication sets
-- from the registration, and created_at), every
-- sample, event and measurement under it, and every referenced substance row.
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

-- ---------------------------------------------------------------------------------------------
-- SECTION 4 -- guards.
-- ---------------------------------------------------------------------------------------------

-- 4a. No active private grant may exist on a release-controlled DRA (plan D-G, 6a.5). Named-
--     grantee releases are not supported by this guard. Revocations stay possible.
--     SECURITY DEFINER so the DRA lookup is never filtered by the caller's RLS view.
CREATE OR REPLACE FUNCTION matrix_map.enforce_no_grants_on_release_controlled()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_control text;
BEGIN
  IF NEW.revoked_at IS NULL THEN
    -- The per-DRA advisory lock is held by whoever creates a release-controlled DRA (taken in
    -- enforce_dras_release_control) until commit. Waiting on it first means an uncommitted
    -- controlled DRA cannot be granted beside: the read below then sees the committed row.
    PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || NEW.dra_id::text, 0));
    SELECT d.release_control_ref INTO v_control
    FROM matrix_map.dras d WHERE d.id = NEW.dra_id;
  END IF;
  IF NEW.revoked_at IS NULL AND v_control IS NOT NULL THEN
    RAISE EXCEPTION
      'private_data_grants: DRA % is release-controlled; grants are refused (publication only '
      'through a registered member release via flip_dra_public)', NEW.dra_id
      USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.enforce_no_grants_on_release_controlled() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_no_grants_on_release_controlled() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_grants_block_release_controlled
  BEFORE INSERT OR UPDATE ON matrix_map.private_data_grants
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_no_grants_on_release_controlled();

-- 4b. Protected release-control state on dras. INTENTIONALLY SECURITY INVOKER: current_user
--     must be the role that issued the write (same reasoning as enforce_dras_public_via_flip).
--     Writers:
--       * the reviewed loader (current_user = postgres, transaction-local
--         matrix_map.release_control_write = 'loader') may create a controlled DRA and set or
--         change hold/statistics/caveat fields, but never change release_control_ref once set
--         and never publish;
--       * flip_dra_public (current_user = matrix_map_owner, matrix_map.release_publish = '1',
--         set only after the registration, publisher and content-hash checks) may clear the
--         hold, set statistics_mode from the registration and set public = true.
CREATE OR REPLACE FUNCTION matrix_map.enforce_dras_release_control()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  -- coalesce is load-bearing: current_setting(..., true) returns NULL when the setting was never
  -- set in the session, and a NULL here would make every IF below fail OPEN.
  v_loader  boolean := coalesce(current_user = 'postgres'
                       AND current_setting('matrix_map.release_control_write', true) = 'loader', false);
  v_publish boolean := coalesce(current_user = 'matrix_map_owner'
                       AND current_setting('matrix_map.release_publish', true) = '1', false);
BEGIN
  IF TG_OP = 'DELETE' THEN
    -- Release control is permanent: a controlled DRA is never hard-deleted (rollback is the
    -- soft-delete is_deleted = true), so its UUID can never be recreated as an ordinary DRA
    -- outside the guards (luna M4 P2). Ordinary DRAs are unaffected.
    IF OLD.release_control_ref IS NOT NULL THEN
      RAISE EXCEPTION 'dras: release-controlled DRA % cannot be deleted; use is_deleted = true', OLD.id
        USING ERRCODE = '42501';
    END IF;
    RETURN OLD;
  END IF;

  IF TG_OP = 'INSERT' THEN
    IF NEW.release_control_ref IS NOT NULL THEN
      -- Hold the per-DRA advisory lock until commit, so concurrent grants and aggregate rows
      -- serialize behind creation; then refuse if an aggregate row already names this id.
      PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || NEW.id::text, 0));
      IF EXISTS (SELECT 1 FROM matrix_map.site_aggregate_publications p WHERE p.source_dra_id = NEW.id) THEN
        RAISE EXCEPTION 'dras: a site aggregate already references %; a release-controlled DRA may have none', NEW.id
          USING ERRCODE = '42501';
      END IF;
      IF NOT v_loader THEN
        RAISE EXCEPTION 'dras: release-controlled DRAs may only be created by the reviewed loader'
          USING ERRCODE = '42501';
      END IF;
      IF NEW.public THEN
        RAISE EXCEPTION 'dras: a release-controlled DRA must be created with public = false'
          USING ERRCODE = '42501';
      END IF;
    END IF;
    RETURN NEW;
  END IF;

  -- UPDATE
  IF OLD.release_control_ref IS NOT NULL
     AND NEW.release_control_ref IS DISTINCT FROM OLD.release_control_ref THEN
    RAISE EXCEPTION 'dras: release_control_ref is permanent and cannot be changed or cleared'
      USING ERRCODE = '42501';
  END IF;

  -- A release-controlled DRA is immutable as a WHOLE ROW, for every role (service_role, and
  -- matrix_map_owner, the identity of the SECURITY DEFINER admin RPCs; authenticated has no UPDATE
  -- privilege on dras), before and after publication: every column is bound into the publication
  -- hash, so any other change would alter member-visible release content without a new
  -- registration, hash check or visibility audit (luna M15 P2, Leg 1a M22 P2-1). Only the fields
  -- the approved lifecycle must change are excluded, and each keeps its dedicated guard: public
  -- (guarded publication / unpublication), consumer_hold_ref and statistics_mode (hold tightening and
  -- guarded publication, checked below), and is_deleted / deleted_at / deleted_by (the soft-delete
  -- rollback; a later restore or republication still needs the reviewed lifecycle and a
  -- registration matching the resulting content hash). Every other current or future column,
  -- including release_control_ref, release_caveat and created_at, is frozen. The comparison uses the
  -- same jsonb text rendering as dra_release_content_sha256 (so it is null-safe and also catches a
  -- change the hash would see but jsonb equality ignores, e.g. numeric scale; Leg 1a M23 P3-1).
  -- A correction is a separately reviewed operation. Ordinary DRAs are unaffected.
  IF OLD.release_control_ref IS NOT NULL
     AND ((to_jsonb(NEW) - 'public' - 'consumer_hold_ref' - 'statistics_mode'
                         - 'is_deleted' - 'deleted_at' - 'deleted_by')::text
          IS DISTINCT FROM
          (to_jsonb(OLD) - 'public' - 'consumer_hold_ref' - 'statistics_mode'
                         - 'is_deleted' - 'deleted_at' - 'deleted_by')::text) THEN
    RAISE EXCEPTION 'dras: release-controlled DRA % is immutable apart from public, the hold, the statistics mode and the soft-delete fields', OLD.id
      USING ERRCODE = '42501';
  END IF;

  -- The soft-delete fields of a release-controlled DRA may change only while it is NOT public:
  -- a published DRA is unpublished through the guarded flip_dra_public first. Otherwise a soft
  -- delete and restore (or a deleted_at / deleted_by edit) of a published DRA would change
  -- member-visible content without the reviewed lifecycle, a registration or a hash check
  -- (Leg 1a M23 P2-1). A held DRA's soft delete / restore stays allowed; republication after a
  -- restore still needs a fresh registration matching the current content hash.
  IF OLD.release_control_ref IS NOT NULL AND OLD.public
     AND (NEW.is_deleted IS DISTINCT FROM OLD.is_deleted
          OR NEW.deleted_at IS DISTINCT FROM OLD.deleted_at
          OR NEW.deleted_by IS DISTINCT FROM OLD.deleted_by) THEN
    RAISE EXCEPTION 'dras: release-controlled DRA % is public; unpublish it through flip_dra_public before a soft delete or restore', OLD.id
      USING ERRCODE = '42501';
  END IF;

  IF OLD.release_control_ref IS NULL AND NEW.release_control_ref IS NOT NULL THEN
    -- Release control exists only from creation: converting an existing DRA (which may already
    -- carry grants, aggregates or foreign content) is never allowed.
    RAISE EXCEPTION 'dras: release control can only be set when the reviewed loader creates the DRA'
      USING ERRCODE = '42501';
  ELSIF OLD.release_control_ref IS NOT NULL
        AND (NEW.consumer_hold_ref IS DISTINCT FROM OLD.consumer_hold_ref
             OR NEW.statistics_mode IS DISTINCT FROM OLD.statistics_mode
             OR NEW.release_caveat IS DISTINCT FROM OLD.release_caveat) THEN
    -- On an already release-controlled DRA the state may only TIGHTEN outside publication:
    -- the reviewed loader may re-arm a cleared hold (NULL -> value) and nothing else. Clearing
    -- the hold and setting statistics_mode from the registration happen only in the guarded
    -- publication path; the caveat never changes after creation. A hold is never re-armed on a
    -- public DRA: it would mark member-visible rows as held (unpublish first, via flip_dra_public).
    IF v_loader
       AND NOT OLD.public AND NOT NEW.public
       AND OLD.consumer_hold_ref IS NULL AND NEW.consumer_hold_ref IS NOT NULL
       AND NEW.statistics_mode IS NOT DISTINCT FROM OLD.statistics_mode
       AND NEW.release_caveat IS NOT DISTINCT FROM OLD.release_caveat THEN
      NULL;
    ELSIF v_publish
          AND NEW.consumer_hold_ref IS NULL
          AND NEW.release_caveat IS NOT DISTINCT FROM OLD.release_caveat THEN
      NULL;
    ELSE
      RAISE EXCEPTION 'dras: release-control state may only be tightened by the reviewed loader '
        '(re-arm hold) or released by the guarded publication path' USING ERRCODE = '42501';
    END IF;
  END IF;

  IF NEW.release_control_ref IS NOT NULL
     AND NEW.public AND NOT OLD.public
     AND NOT v_publish THEN
    RAISE EXCEPTION 'dras: release-controlled DRA % may only be published through a registered '
      'member release in flip_dra_public', NEW.id USING ERRCODE = '42501';
  END IF;

  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.enforce_dras_release_control() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_dras_release_control() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_dras_release_control
  BEFORE INSERT OR UPDATE OR DELETE ON matrix_map.dras
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_dras_release_control();

-- 4c. Registrations are immutable except single consumption inside the guarded publication.
CREATE OR REPLACE FUNCTION matrix_map.enforce_release_registration_immutable()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'dra_release_registrations rows are append-only' USING ERRCODE = '42501';
  END IF;
  IF OLD.consumed_at IS NOT NULL OR OLD.voided_at IS NOT NULL THEN
    RAISE EXCEPTION 'dra_release_registrations: a consumed or voided registration is final'
      USING ERRCODE = '42501';
  END IF;
  -- (1) single consumption inside flip_dra_public
  IF current_user = 'matrix_map_owner'
     AND current_setting('matrix_map.release_publish', true) IS NOT DISTINCT FROM '1'
     AND NEW.consumed_at IS NOT NULL AND NEW.voided_at IS NULL
     AND (to_jsonb(NEW) - 'consumed_at' - 'consumed_by')
         IS NOT DISTINCT FROM (to_jsonb(OLD) - 'consumed_at' - 'consumed_by') THEN
    RETURN NEW;
  END IF;
  -- (2) audited void of a stale open registration by a reviewed owner write (role postgres), so a
  --     replacement can be registered; nothing else about the row may change.
  IF current_user = 'postgres'
     AND NEW.voided_at IS NOT NULL AND NEW.consumed_at IS NULL
     AND NEW.voided_by_role = 'postgres'
     AND (to_jsonb(NEW) - 'voided_at' - 'voided_by_role' - 'void_reason')
         IS NOT DISTINCT FROM (to_jsonb(OLD) - 'voided_at' - 'voided_by_role' - 'void_reason') THEN
    RETURN NEW;
  END IF;
  -- (3) automatic void when the DRA is soft-deleted (luna M16 P2) or its consumer hold is re-armed
  --     (final sol P1-a): only inside void_registrations_on_soft_delete (matrix_map_owner,
  --     transaction-local marker naming this DRA), with the fixed reason for the transition, and only
  --     while the DRA really is in that state (soft-deleted, or held and not public); nothing else
  --     about the row may change. A restored or re-held DRA therefore always needs a new registration.
  IF current_user = 'matrix_map_owner'
     AND current_setting('matrix_map.release_soft_delete_void', true) IS NOT DISTINCT FROM OLD.dra_id::text
     AND NEW.voided_at IS NOT NULL AND NEW.consumed_at IS NULL
     AND NEW.voided_by_role = 'matrix_map_owner'
     AND ((NEW.void_reason = 'DRA soft-deleted: registration voided'
           AND EXISTS (SELECT 1 FROM matrix_map.dras d WHERE d.id = OLD.dra_id AND d.is_deleted))
          OR (NEW.void_reason = 'DRA hold re-armed: registration voided'
              AND EXISTS (SELECT 1 FROM matrix_map.dras d
                          WHERE d.id = OLD.dra_id AND d.consumer_hold_ref IS NOT NULL AND NOT d.public)))
     AND (to_jsonb(NEW) - 'voided_at' - 'voided_by_role' - 'void_reason')
         IS NOT DISTINCT FROM (to_jsonb(OLD) - 'voided_at' - 'voided_by_role' - 'void_reason') THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'dra_release_registrations: only single consumption inside flip_dra_public or an '
    'audited void by a reviewed owner write is permitted' USING ERRCODE = '42501';
END;
$$;

ALTER FUNCTION matrix_map.enforce_release_registration_immutable() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_release_registration_immutable() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_release_registrations_immutable
  BEFORE UPDATE OR DELETE ON matrix_map.dra_release_registrations
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_release_registration_immutable();

-- 4c-bis. Soft deleting a release-controlled DRA (luna M16 P2), or re-arming its consumer hold
--     NULL -> non-NULL (final sol P1-a; the content hash omits the hold), voids every still-open
--     release registration in the same transaction: afterwards the old registration can never
--     publish, even when the content hash is byte-identical; a new owner-approved registration is
--     needed. The re-arm path takes the per-DRA advisory lock that registration INSERTs also take
--     (trg_release_registrations_serialize), so a concurrent registration either commits first and
--     is voided, or is created after the re-arm (a new approval of the re-held DRA). AFTER UPDATE,
--     so the new state is visible to the guard's state check; SECURITY DEFINER (matrix_map_owner)
--     because only that role may update registrations. If the void fails, the update fails with it.
CREATE OR REPLACE FUNCTION matrix_map.void_registrations_on_soft_delete()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  IF NEW.release_control_ref IS NOT NULL AND OLD.is_deleted = false AND NEW.is_deleted = true THEN
    PERFORM set_config('matrix_map.release_soft_delete_void', NEW.id::text, true);
    UPDATE matrix_map.dra_release_registrations
       SET voided_at = now(),
           voided_by_role = current_user,
           void_reason = 'DRA soft-deleted: registration voided'
     WHERE dra_id = NEW.id
       AND consumed_at IS NULL
       AND voided_at IS NULL;
    PERFORM set_config('matrix_map.release_soft_delete_void', '', true);
  END IF;
  IF NEW.release_control_ref IS NOT NULL
     AND OLD.consumer_hold_ref IS NULL AND NEW.consumer_hold_ref IS NOT NULL THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || NEW.id::text, 0));
    PERFORM set_config('matrix_map.release_soft_delete_void', NEW.id::text, true);
    UPDATE matrix_map.dra_release_registrations
       SET voided_at = now(),
           voided_by_role = current_user,
           void_reason = 'DRA hold re-armed: registration voided'
     WHERE dra_id = NEW.id
       AND consumed_at IS NULL
       AND voided_at IS NULL;
    PERFORM set_config('matrix_map.release_soft_delete_void', '', true);
  END IF;
  RETURN NULL;
END;
$$;

ALTER FUNCTION matrix_map.void_registrations_on_soft_delete() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.void_registrations_on_soft_delete() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_dras_void_registrations_on_soft_delete
  AFTER UPDATE OF is_deleted, consumer_hold_ref ON matrix_map.dras
  FOR EACH ROW EXECUTE FUNCTION matrix_map.void_registrations_on_soft_delete();

-- Registration INSERTs take the same per-DRA advisory lock as the hold re-arm void (above), so a
-- registration racing a re-arm cannot survive it.
CREATE OR REPLACE FUNCTION matrix_map.serialize_release_registration()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || NEW.dra_id::text, 0));
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.serialize_release_registration() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.serialize_release_registration() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_release_registrations_serialize
  BEFORE INSERT ON matrix_map.dra_release_registrations
  FOR EACH ROW EXECUTE FUNCTION matrix_map.serialize_release_registration();

-- 4d. No site-aggregate (Option C) candidate or publication for a release-controlled DRA.
--     Defense in depth: unlocated samples already cannot enter a snapshot.
CREATE OR REPLACE FUNCTION matrix_map.enforce_no_site_aggregate_for_release_controlled()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, pg_temp
AS $$
BEGIN
  -- Same per-DRA advisory lock as controlled-DRA creation (no FK on this table): an aggregate row
  -- racing the creation waits, then sees the committed control state.
  PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || NEW.source_dra_id::text, 0));
  IF EXISTS (SELECT 1 FROM matrix_map.dras d
             WHERE d.id = NEW.source_dra_id AND d.release_control_ref IS NOT NULL) THEN
    RAISE EXCEPTION 'site aggregates are not available for release-controlled DRA %',
      NEW.source_dra_id USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.enforce_no_site_aggregate_for_release_controlled() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_no_site_aggregate_for_release_controlled() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_site_aggregate_block_release_controlled
  BEFORE INSERT OR UPDATE ON matrix_map.site_aggregate_publications
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_no_site_aggregate_for_release_controlled();

-- 4e. Content of a release-controlled DRA (its samples, events and measurements) may only be
--     written by the reviewed loader, only while the DRA is not public, and only under the same
--     per-DRA advisory lock that flip_dra_public holds while it hashes and publishes. Every writer
--     (cooperative or not) therefore serializes with publication: a write that commits first makes
--     the publication hash check fail; a write that waits sees the DRA public and is refused.
--     Rows of DRAs without release control are unaffected (one lookup per written row).
--     INTENTIONALLY SECURITY INVOKER: current_user must be the writing role.
CREATE OR REPLACE FUNCTION matrix_map.enforce_release_controlled_content_write()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = matrix_map, pg_temp
AS $$
DECLARE
  v_loader  boolean := coalesce(current_user = 'postgres'
                       AND current_setting('matrix_map.release_control_write', true) = 'loader', false);
  v_dras    uuid[];
  v_dra     uuid;
  v_public  boolean;
BEGIN
  IF TG_TABLE_NAME = 'samples' THEN
    v_dras := ARRAY[CASE WHEN TG_OP <> 'INSERT' THEN OLD.source_dra_id END,
                    CASE WHEN TG_OP <> 'DELETE' THEN NEW.source_dra_id END];
  ELSIF TG_TABLE_NAME = 'sample_events' THEN
    SELECT array_agg(s.source_dra_id) INTO v_dras
    FROM matrix_map.samples s
    WHERE s.id IN (CASE WHEN TG_OP <> 'INSERT' THEN OLD.sample_id END,
                   CASE WHEN TG_OP <> 'DELETE' THEN NEW.sample_id END);
  ELSE
    SELECT array_agg(s.source_dra_id) INTO v_dras
    FROM matrix_map.sample_events e
    JOIN matrix_map.samples s ON s.id = e.sample_id
    WHERE e.id IN (CASE WHEN TG_OP <> 'INSERT' THEN OLD.sample_event_id END,
                   CASE WHEN TG_OP <> 'DELETE' THEN NEW.sample_event_id END);
  END IF;

  FOR v_dra IN
    SELECT DISTINCT d.id FROM matrix_map.dras d
    WHERE d.id = ANY (v_dras) AND d.release_control_ref IS NOT NULL
    ORDER BY d.id
  LOOP
    PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || v_dra::text, 0));
    -- Re-read under the lock (READ COMMITTED: this statement sees a publication that just committed).
    SELECT d.public INTO v_public FROM matrix_map.dras d WHERE d.id = v_dra;
    IF NOT v_loader THEN
      RAISE EXCEPTION 'content of release-controlled DRA % may only be written by the reviewed loader', v_dra
        USING ERRCODE = '42501';
    END IF;
    IF v_public THEN
      RAISE EXCEPTION 'release-controlled DRA % is public: content writes need a separately reviewed path', v_dra
        USING ERRCODE = '42501';
    END IF;
  END LOOP;

  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END;
$$;

ALTER FUNCTION matrix_map.enforce_release_controlled_content_write() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.enforce_release_controlled_content_write() FROM PUBLIC, anon, authenticated;

CREATE TRIGGER trg_samples_release_controlled_content
  BEFORE INSERT OR UPDATE OR DELETE ON matrix_map.samples
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_release_controlled_content_write();
CREATE TRIGGER trg_sample_events_release_controlled_content
  BEFORE INSERT OR UPDATE OR DELETE ON matrix_map.sample_events
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_release_controlled_content_write();
CREATE TRIGGER trg_measurements_release_controlled_content
  BEFORE INSERT OR UPDATE OR DELETE ON matrix_map.measurements
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_release_controlled_content_write();

-- 4f. Substance rows are global catalog rows and are part of the publication hash. An UPDATE or
--     DELETE of a substance referenced by a NON-PUBLIC release-controlled DRA takes that DRA's
--     advisory lock, so it serializes with flip_dra_public: a catalog write that commits first makes
--     the publication hash check fail; one that waits applies after publication (an ordinary
--     global catalog edit). Catalog writes are not otherwise restricted. (matrix_map_owner holds
--     no UPDATE on substances, so flip_dra_public cannot take FOR SHARE row locks instead.)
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

CREATE TRIGGER trg_substances_serialize_with_release
  BEFORE UPDATE OR DELETE ON matrix_map.substances
  FOR EACH ROW EXECUTE FUNCTION matrix_map.serialize_substance_write_with_release();

-- ---------------------------------------------------------------------------------------------
-- SECTION 5 -- flip_dra_public replacement. Same signature, grants and owner. The
-- non-release-controlled path and every check before it are verbatim from the live definition
-- (read 2026-12-08). New: release-controlled DRAs publish only against a registered member
-- release, by the registered publisher, with an unchanged content hash, under the per-DRA
-- advisory lock that the reviewed loader also takes before writing into a controlled DRA.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION matrix_map.flip_dra_public(p_dra_id uuid, p_new_value boolean, p_actor_id uuid, p_reason text)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = matrix_map, public, pg_temp
AS $$
DECLARE
  v_uid           uuid;
  v_claims        jsonb;
  v_prior         boolean;
  v_actor_email   text;
  v_is_authorized boolean;
  v_control       text;
  v_locked        boolean := false;
  v_reg           matrix_map.dra_release_registrations%ROWTYPE;
  v_hash          text;
BEGIN
  v_uid    := matrix_map.current_user_id();
  v_claims := matrix_map.jwt_claims();

  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'flip_dra_public must be called from an authenticated user context (jwt sub is null); service_role cannot call this RPC'
      USING ERRCODE = '42501';
  END IF;

  IF v_uid <> p_actor_id THEN
    RAISE EXCEPTION 'flip_dra_public actor_id (%) must match caller jwt sub (%)', p_actor_id, v_uid
      USING ERRCODE = '42501';
  END IF;

  SELECT EXISTS (
    SELECT 1 FROM public.user_roles
    WHERE user_id = v_uid
      AND role IN ('admin', 'matrix_admin')
  )
  INTO v_is_authorized;

  IF NOT v_is_authorized THEN
    RAISE EXCEPTION 'flip_dra_public requires admin or matrix_admin role'
      USING ERRCODE = '42501';
  END IF;

  IF p_reason IS NULL OR length(trim(p_reason)) = 0 THEN
    RAISE EXCEPTION 'flip_dra_public requires a non-empty reason';
  END IF;

  v_actor_email := (v_claims ->> 'email')::text;
  IF v_actor_email IS NULL OR length(trim(v_actor_email)) = 0 THEN
    RAISE EXCEPTION 'flip_dra_public could not resolve actor email from JWT for sub %', v_uid;
  END IF;

  -- Lock order (shared with the reviewed loader): per-DRA advisory lock FIRST, then the row lock,
  -- to avoid a lock-order deadlock with a concurrent load. The unlocked pre-read only decides whether
  -- to take the advisory lock; correctness still rests on the row lock and the re-read below.
  SELECT release_control_ref INTO v_control
  FROM matrix_map.dras
  WHERE id = p_dra_id
    AND is_deleted = false;

  IF v_control IS NOT NULL THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || p_dra_id::text, 0));
    v_locked := true;
  END IF;

  SELECT public, release_control_ref INTO v_prior, v_control
  FROM matrix_map.dras
  WHERE id = p_dra_id
    AND is_deleted = false
  FOR UPDATE;

  IF v_prior IS NULL THEN
    RAISE EXCEPTION 'dra % not found or is soft-deleted', p_dra_id;
  END IF;

  -- Release control was added between the unlocked pre-read and the row lock: the advisory lock
  -- that content writers synchronize on is not held, so fail closed instead of publishing.
  IF v_control IS NOT NULL AND NOT v_locked THEN
    RAISE EXCEPTION 'dra % became release-controlled concurrently; retry', p_dra_id
      USING ERRCODE = '40001';
  END IF;

  IF v_prior IS DISTINCT FROM p_new_value THEN
    IF v_control IS NOT NULL AND p_new_value = true THEN
      -- Release-controlled publication (plan 6a.5). The advisory lock is already held.
      SELECT * INTO v_reg
      FROM matrix_map.dra_release_registrations r
      WHERE r.dra_id = p_dra_id AND r.consumed_at IS NULL AND r.voided_at IS NULL
      FOR UPDATE;

      IF NOT FOUND THEN
        RAISE EXCEPTION 'dra % is release-controlled: no registered member release', p_dra_id
          USING ERRCODE = '42501';
      END IF;

      IF v_reg.publisher_user_id IS DISTINCT FROM v_uid THEN
        RAISE EXCEPTION 'dra % is release-controlled: caller is not the registered publisher', p_dra_id
          USING ERRCODE = '42501';
      END IF;

      v_hash := matrix_map.dra_release_content_sha256(p_dra_id);
      IF v_hash IS DISTINCT FROM v_reg.content_sha256 THEN
        RAISE EXCEPTION 'dra % is release-controlled: content changed since the release was registered', p_dra_id
          USING ERRCODE = '42501';
      END IF;

      PERFORM set_config('matrix_map.release_publish', '1', true);
      PERFORM set_config('matrix_map.audited_flip', '1', true);

      UPDATE matrix_map.dras
         SET public = true,
             consumer_hold_ref = NULL,
             statistics_mode = v_reg.statistics_mode
       WHERE id = p_dra_id
         AND is_deleted = false;

      UPDATE matrix_map.dra_release_registrations
         SET consumed_at = now(),
             consumed_by = v_uid
       WHERE id = v_reg.id;

      PERFORM set_config('matrix_map.audited_flip', '0', true);
      PERFORM set_config('matrix_map.release_publish', '0', true);

      INSERT INTO matrix_map.dra_visibility_audit
        (dra_id, prior_value, new_value, changed_at, changed_by, changed_by_email, reason)
      VALUES
        (p_dra_id, v_prior, p_new_value, now(), v_uid, v_actor_email,
         p_reason || ' [release registration ' || v_reg.id::text || '; disposition '
           || v_reg.disposition_ref || '; statistics ' || v_reg.statistics_mode
           || '; content ' || v_hash || ']');
    ELSE
      PERFORM set_config('matrix_map.audited_flip', '1', true);

      UPDATE matrix_map.dras
         SET public = p_new_value
       WHERE id = p_dra_id
         AND is_deleted = false;

      PERFORM set_config('matrix_map.audited_flip', '0', true);

      INSERT INTO matrix_map.dra_visibility_audit
        (dra_id, prior_value, new_value, changed_at, changed_by, changed_by_email, reason)
      VALUES
        (p_dra_id, v_prior, p_new_value, now(), v_uid, v_actor_email, p_reason);
    END IF;
  END IF;
END;
$$;

ALTER FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text) FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text) TO authenticated;

COMMENT ON FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text) IS
  '2026-12-08 S8 release control: release-controlled DRAs (dras.release_control_ref) publish only '
  'against a registered member release, by its registered publisher, with an unchanged content '
  'hash; that transaction clears the hold and consumes the registration. All other behaviour is '
  'unchanged from 20260712164723 (audited_flip marker, JWT actor, admin/matrix_admin, reason).';

-- ---------------------------------------------------------------------------------------------
-- SECTION 6 -- additive read RPCs for the existing Database frontend.
-- Same authentication, allowlist and visibility predicate as the live samples RPC.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION matrix_map.fetch_unlocated_samples()
RETURNS jsonb
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = matrix_map, public, extensions, pg_temp
AS $$
DECLARE
  v_uid          uuid;
  v_caller_email text;
  v_is_admin     boolean;
  v_rows         jsonb;
  v_total        int;
  v_cap          constant int := 5000;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'fetch_unlocated_samples requires authenticated context' USING ERRCODE = '42501';
  END IF;

  v_caller_email := (matrix_map.jwt_claims() ->> 'email')::text;
  IF NOT matrix_map.is_email_allowlisted(v_caller_email) THEN
    RAISE EXCEPTION 'caller not on matrix_map allowlist' USING ERRCODE = '42501';
  END IF;

  SELECT EXISTS (
    SELECT 1 FROM public.user_roles
    WHERE user_id = v_uid AND role IN ('admin', 'matrix_admin')
  ) INTO v_is_admin;

  SELECT count(*)
  FROM matrix_map.samples s
  JOIN matrix_map.dras d ON d.id = s.source_dra_id
  WHERE s.coordinate_state = 'unlocated'
    AND d.is_deleted = false
    AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
  INTO v_total;

  SELECT COALESCE(jsonb_agg(row_obj), '[]'::jsonb)
  FROM (
    SELECT
      s.id,
      s.bnrrm_station_id,
      s.station_id,
      s.display_name,
      NULL::jsonb AS geometry,
      s.coordinate_quality_tier,
      s.coordinate_state,
      s.coordinate_source,
      s.classification,
      s.classification_source,
      s.classification_rationale,
      s.classification_confidence,
      s.source_dra_id,
      s.public,
      s.bc_region,
      s.waterbody,
      s.waterbody_type
    FROM matrix_map.samples s
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE s.coordinate_state = 'unlocated'
      AND d.is_deleted = false
      AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
    ORDER BY s.display_name, s.id
    LIMIT v_cap
  ) row_obj
  INTO v_rows;

  RETURN jsonb_build_object(
    'unlocated_samples', v_rows,
    'total_unlocated',   v_total,
    'returned_count',    LEAST(v_total, v_cap),
    'truncated',         v_total > v_cap
  );
END;
$$;

ALTER FUNCTION matrix_map.fetch_unlocated_samples() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_unlocated_samples() FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_unlocated_samples() TO authenticated;

CREATE OR REPLACE FUNCTION matrix_map.fetch_release_controlled_dras()
RETURNS jsonb
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = matrix_map, public, pg_temp
AS $$
DECLARE
  v_uid          uuid;
  v_caller_email text;
  v_is_admin     boolean;
  v_rows         jsonb;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'fetch_release_controlled_dras requires authenticated context' USING ERRCODE = '42501';
  END IF;

  v_caller_email := (matrix_map.jwt_claims() ->> 'email')::text;
  IF NOT matrix_map.is_email_allowlisted(v_caller_email) THEN
    RAISE EXCEPTION 'caller not on matrix_map allowlist' USING ERRCODE = '42501';
  END IF;

  SELECT EXISTS (
    SELECT 1 FROM public.user_roles
    WHERE user_id = v_uid AND role IN ('admin', 'matrix_admin')
  ) INTO v_is_admin;

  SELECT COALESCE(jsonb_agg(jsonb_build_object(
           'dra_id',          d.id,
           'statistics_mode', d.statistics_mode,
           'release_caveat',  d.release_caveat,
           'on_hold',         d.consumer_hold_ref IS NOT NULL
         ) ORDER BY d.id), '[]'::jsonb)
  FROM matrix_map.dras d
  WHERE d.release_control_ref IS NOT NULL
    AND d.is_deleted = false
    AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
  INTO v_rows;

  RETURN v_rows;
END;
$$;

ALTER FUNCTION matrix_map.fetch_release_controlled_dras() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_release_controlled_dras() FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_release_controlled_dras() TO authenticated;

-- 6c. Measurement rows TOGETHER WITH the caller-visible release-control map, read in ONE snapshot.
--     A single SQL statement calling two STABLE functions: both see the snapshot of this query, so
--     a concurrent publication, unpublication, soft delete or restore can never make the client
--     classify rows with a release map from a different moment. SECURITY INVOKER on purpose: it adds
--     no privilege; each callee performs its own authentication, allowlist and visibility checks
--     (anon has EXECUTE on neither, so it is refused there as well).
CREATE OR REPLACE FUNCTION matrix_map.fetch_measurements_with_release_state(p_sample_ids uuid[])
RETURNS jsonb
LANGUAGE sql
STABLE SECURITY INVOKER
SET search_path = matrix_map, public, pg_temp
AS $$
  SELECT jsonb_build_object(
    'rows',                    matrix_map.fetch_measurements_for_samples(p_sample_ids),
    'release_controlled_dras', matrix_map.fetch_release_controlled_dras()
  );
$$;

ALTER FUNCTION matrix_map.fetch_measurements_with_release_state(uuid[]) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_measurements_with_release_state(uuid[]) FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_measurements_with_release_state(uuid[]) TO authenticated;

-- ---------------------------------------------------------------------------------------------
-- SECTION 7 -- suppress held S8 cohorts from the member hidden summary (Aquatic response
-- AQ-S8-ADMIN-STAGING-EVIDENCE-20261208, SHA256 d20d9ef6...: "Members must not see hidden S8
-- sample/DRA counts or hidden DRA UUID; suppress before any load").
-- fetch_samples_with_hidden_summary is replaced with the live definition read 2026-12-08 VERBATIM,
-- except that the two member-only hidden queries also require d.release_control_ref IS NULL, the
-- member data_snapshot_version ignores samples of held (release-controlled, unpublished) DRAs, and
-- data_snapshot_version carries a '|rc:<md5>' digest of the caller-visible release-control state.
-- Visible rows, bbox, cap, ordering and the payload keys are unchanged; admin/matrix_admin results
-- differ only by the '|rc:' digest suffix on data_snapshot_version; ordinary private DRAs are still
-- counted for members exactly as before.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION matrix_map.fetch_samples_with_hidden_summary(p_bbox jsonb DEFAULT NULL::jsonb)
RETURNS jsonb
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path TO 'matrix_map', 'public', 'extensions', 'pg_temp'
AS $function$
DECLARE
  v_uid                 uuid;
  v_caller_email        text;
  v_is_admin            boolean;
  v_visible             jsonb;
  v_hidden_sample_count int;
  v_hidden_dra_ids      uuid[];
  v_hidden_dra_count    int;
  v_snapshot            text;
  v_release_state       jsonb;
  v_has_bbox            boolean := false;
  v_min_lng             double precision;
  v_min_lat             double precision;
  v_max_lng             double precision;
  v_max_lat             double precision;
  v_total_in_bbox       int;
  v_cap                 constant int := 5000;  -- raised from 2500 (covers 4486 + headroom)
  v_truncated           boolean := false;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'fetch_samples_with_hidden_summary requires authenticated context'
      USING ERRCODE = '42501';
  END IF;

  v_caller_email := (matrix_map.jwt_claims() ->> 'email')::text;
  IF NOT matrix_map.is_email_allowlisted(v_caller_email) THEN
    RAISE EXCEPTION 'caller not on matrix_map allowlist'
      USING ERRCODE = '42501';
  END IF;

  SELECT EXISTS (
    SELECT 1
    FROM public.user_roles
    WHERE user_id = v_uid
      AND role IN ('admin', 'matrix_admin')
  )
  INTO v_is_admin;

  BEGIN
    IF p_bbox IS NOT NULL
       AND jsonb_typeof(p_bbox -> 'min_lng') = 'number'
       AND jsonb_typeof(p_bbox -> 'min_lat') = 'number'
       AND jsonb_typeof(p_bbox -> 'max_lng') = 'number'
       AND jsonb_typeof(p_bbox -> 'max_lat') = 'number' THEN
      v_min_lng := (p_bbox ->> 'min_lng')::double precision;
      v_min_lat := (p_bbox ->> 'min_lat')::double precision;
      v_max_lng := (p_bbox ->> 'max_lng')::double precision;
      v_max_lat := (p_bbox ->> 'max_lat')::double precision;
      IF v_min_lng <= v_max_lng AND v_min_lat <= v_max_lat
         AND v_min_lng >= -180 AND v_max_lng <= 180
         AND v_min_lat >= -90  AND v_max_lat <= 90 THEN
        v_has_bbox := true;
      END IF;
    END IF;
  EXCEPTION WHEN others THEN
    v_has_bbox := false;
  END;

  SELECT COUNT(*)
  FROM matrix_map.samples s
  JOIN matrix_map.dras d ON d.id = s.source_dra_id
  WHERE s.longitude IS NOT NULL
    AND s.latitude IS NOT NULL
    AND s.source_dra_id IS NOT NULL
    AND d.is_deleted = false
    AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
    AND (NOT v_has_bbox
         OR (s.longitude BETWEEN v_min_lng AND v_max_lng
             AND s.latitude BETWEEN v_min_lat AND v_max_lat))
  INTO v_total_in_bbox;

  v_truncated := v_total_in_bbox > v_cap;

  SELECT COALESCE(jsonb_agg(row_obj), '[]'::jsonb)
  FROM (
    SELECT
      s.id,
      s.bnrrm_station_id,
      s.station_id,
      s.display_name,
      jsonb_build_object(
        'type', 'Point',
        'coordinates', jsonb_build_array(s.longitude, s.latitude)
      ) AS geometry,
      s.coordinate_quality_tier,
      s.coordinate_source,
      s.classification,
      s.classification_source,
      s.classification_rationale,
      s.classification_confidence,
      s.source_dra_id,
      s.public,
      s.bc_region,
      s.waterbody,
      s.waterbody_type
    FROM matrix_map.samples s
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE s.longitude IS NOT NULL
      AND s.latitude IS NOT NULL
      AND s.source_dra_id IS NOT NULL
      AND d.is_deleted = false
      AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
      AND (NOT v_has_bbox
           OR (s.longitude BETWEEN v_min_lng AND v_max_lng
               AND s.latitude BETWEEN v_min_lat AND v_max_lat))
    ORDER BY s.bnrrm_station_id NULLS LAST, s.id
    LIMIT v_cap
  ) row_obj
  INTO v_visible;

  IF v_is_admin THEN
    v_hidden_sample_count := 0;
    v_hidden_dra_ids      := ARRAY[]::uuid[];
  ELSE
    -- S8: release-controlled (held) DRAs are never disclosed to members, not even as a count or id.
    SELECT COUNT(*)
    FROM matrix_map.samples s
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE d.is_deleted = false
      AND d.public = false
      AND d.release_control_ref IS NULL
      AND NOT matrix_map.has_private_grant(d.id)
    INTO v_hidden_sample_count;

    SELECT COALESCE(array_agg(d_id ORDER BY d_id), ARRAY[]::uuid[])
    FROM (
      SELECT DISTINCT s.source_dra_id AS d_id
      FROM matrix_map.samples s
      JOIN matrix_map.dras d2 ON d2.id = s.source_dra_id
      WHERE d2.is_deleted = false
        AND d2.public = false
        AND d2.release_control_ref IS NULL
        AND NOT matrix_map.has_private_grant(d2.id)
    ) hidden_dras
    INTO v_hidden_dra_ids;
  END IF;

  v_hidden_dra_count := array_length(v_hidden_dra_ids, 1);
  IF v_hidden_dra_count IS NULL THEN
    v_hidden_dra_count := 0;
  END IF;

  IF v_is_admin THEN
    SELECT COALESCE(MAX(updated_at)::text, now()::text)
    FROM matrix_map.samples
    INTO v_snapshot;
  ELSE
    -- S8: a held (release-controlled, unpublished) cohort's load/update time is not disclosed to
    -- members through the snapshot version either.
    SELECT COALESCE(MAX(s.updated_at)::text, now()::text)
    FROM matrix_map.samples s
    LEFT JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE d.id IS NULL OR d.release_control_ref IS NULL OR d.public = true
    INTO v_snapshot;
  END IF;

  -- S8: the snapshot also carries a digest of exactly what fetch_release_controlled_dras returns
  -- to this caller (same projection, same visibility predicate). Clients reload release-control
  -- state whenever it changes (new cohort, publication, unpublication, soft delete/restore,
  -- statistics mode, hold), not only when samples.updated_at moves (Leg 1a M4 P2-1).
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
           'dra_id',          d.id,
           'statistics_mode', d.statistics_mode,
           'release_caveat',  d.release_caveat,
           'on_hold',         d.consumer_hold_ref IS NOT NULL
         ) ORDER BY d.id), '[]'::jsonb)
  FROM matrix_map.dras d
  WHERE d.release_control_ref IS NOT NULL
    AND d.is_deleted = false
    AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
  INTO v_release_state;
  v_snapshot := v_snapshot || '|rc:' || md5(v_release_state::text);

  RETURN jsonb_build_object(
    'visible_samples',       v_visible,
    'hidden_sample_count',   v_hidden_sample_count,
    'hidden_dra_count',      v_hidden_dra_count,
    'hidden_dra_ids',        to_jsonb(v_hidden_dra_ids),
    'data_snapshot_version', v_snapshot,
    'total_in_bbox',         v_total_in_bbox,
    'returned_sample_count', LEAST(v_total_in_bbox, v_cap),
    'truncated',             v_truncated,
    'bbox_applied',          v_has_bbox
  );
END;
$function$;

ALTER FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb) FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb) TO authenticated;

COMMENT ON FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb) IS
  '2026-12-08 S8: member hidden_sample_count / hidden_dra_count / hidden_dra_ids exclude '
  'release-controlled DRAs (release_control_ref IS NULL predicate), and the member '
  'data_snapshot_version ignores samples of held (release-controlled, unpublished) DRAs, and '
  'data_snapshot_version ends with a digest of the caller-visible release-control state. Otherwise '
  'verbatim to the live definition read 2026-12-08. S8_MEMBER_HIDDEN_SUMMARY_SUPPRESSION_V3';

-- ---------------------------------------------------------------------------------------------
-- SECTION 9 -- revoke the transient CREATE grant (steady-state posture).
-- ---------------------------------------------------------------------------------------------
REVOKE CREATE ON SCHEMA matrix_map FROM matrix_map_owner;

-- Ask PostgREST to reload its schema cache when this transaction commits, so the new RPCs are exposed
-- immediately (the frontend treats a half-exposed pair of RPCs as an error, never as "not applied").
NOTIFY pgrst, 'reload schema';

COMMIT;
