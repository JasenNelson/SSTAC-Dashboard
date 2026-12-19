-- 20261219120000_matrix_map_hide_empty_samples.sql
--
-- STATUS: DRAFT. NOT APPLIED. Applying this file is a Supabase write that requires the
-- CLAUDE.md Supabase-protocol rule-2 gate: exact bytes + SHA256, /codex-review GREEN on these
-- exact bytes, and the owner's explicit approval of this exact write. MCP apply_migration is
-- not authorized for it.
--
-- Purpose (existing-data audit group 4a, owner approval "GROUP-4A H3 PREPARATION", 2026-12-19):
--   A station is "empty" when none of its events has a measurement or a source position.
--   * Default (every role): fetch_samples_with_hidden_summary omits empty stations from
--     visible_samples, total_in_bbox and returned_sample_count.
--   * Admin/matrix_admin toggle: p_include_empty = true restores them (ignored for members).
--   * Members: hidden_sample_count and hidden_dra_ids/hidden_dra_count count only non-empty
--     stations (a DRA whose hidden stations are all empty is no longer listed).
--   * New payload key empty_samples_included = whether empty stations were included.
-- Live verification (read-only, 2026-12-19): exactly 1,973 stations are empty; none is public,
-- held or release-controlled; member hidden_sample_count 4,446 -> 2,473; hidden DRAs 118 -> 51.
--
-- Base: the function body is the live definition (md5 of prosrc 8514757126921a19e9039cf317c9c18f,
-- = SECTION 7 of 20261208120000_matrix_map_s8_release_control.sql) VERBATIM except: the new
-- parameter, v_include_empty and its assignment, the empty-station predicate on the two visible
-- queries and the two member hidden queries, and the empty_samples_included payload key. Bbox,
-- cap, ordering, the release-control digest, snapshot version and allowlist checks are unchanged.
--
-- Signature: p_bbox stays first with its default, so existing callers ({p_bbox}) keep working; the
-- old one-argument overload is dropped in the same transaction so PostgREST never sees two.
-- Data: no rows are inserted, updated or deleted.
--
-- BLOCKED FROM PRODUCTION APPLICATION (owner, "APPROVE H3 SEQUENCING OPTION 1", 2026-12-19).
-- scripts/matrix-map/s8/s8_aquatic_load.py and scripts/matrix-map/retained/retained_aquatic_load.py
-- verify the S8 member suppression by resolving fetch_samples_with_hidden_summary(jsonb) and pinning
-- md5(pg_get_functiondef) = 809ddce4... . This migration removes that signature, so until those
-- loaders accept the exact new definition they would stop (fail closed) at preflight. Required order:
--   1. the separate loader-compatibility PR (both exact definitions accepted, anything else refused)
--      is merged and verified against the current live RPC;
--   2. the owner then approves applying THIS exact file under the rule-2 gate;
--   3. after apply, the loaders' preflight is re-verified against the new live RPC.
-- Merging this file into the repository does not apply it; nothing in CI applies migrations.

BEGIN;

GRANT CREATE ON SCHEMA matrix_map TO matrix_map_owner;

DROP FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb);

CREATE FUNCTION matrix_map.fetch_samples_with_hidden_summary(
  p_bbox          jsonb   DEFAULT NULL::jsonb,
  p_include_empty boolean DEFAULT false
)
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
  v_include_empty       boolean := false;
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

  -- Group 4a: stations with neither a measurement nor a source position are omitted unless an
  -- admin/matrix_admin explicitly asks for them. Members can never include them.
  v_include_empty := v_is_admin AND COALESCE(p_include_empty, false);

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
    AND (v_include_empty
         OR (EXISTS (SELECT 1 FROM matrix_map.sample_events he
                      JOIN matrix_map.measurements hm ON hm.sample_event_id = he.id
                     WHERE he.sample_id = s.id)
             OR EXISTS (SELECT 1 FROM matrix_map.sample_events he
                      JOIN matrix_map.source_positions hp ON hp.sample_event_id = he.id
                     WHERE he.sample_id = s.id)))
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
      AND (v_include_empty
           OR (EXISTS (SELECT 1 FROM matrix_map.sample_events he
                        JOIN matrix_map.measurements hm ON hm.sample_event_id = he.id
                       WHERE he.sample_id = s.id)
               OR EXISTS (SELECT 1 FROM matrix_map.sample_events he
                        JOIN matrix_map.source_positions hp ON hp.sample_event_id = he.id
                       WHERE he.sample_id = s.id)))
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
      AND (EXISTS (SELECT 1 FROM matrix_map.sample_events he
                       JOIN matrix_map.measurements hm ON hm.sample_event_id = he.id
                      WHERE he.sample_id = s.id)
              OR EXISTS (SELECT 1 FROM matrix_map.sample_events he
                       JOIN matrix_map.source_positions hp ON hp.sample_event_id = he.id
                      WHERE he.sample_id = s.id))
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
        AND (EXISTS (SELECT 1 FROM matrix_map.sample_events he
                         JOIN matrix_map.measurements hm ON hm.sample_event_id = he.id
                        WHERE he.sample_id = s.id)
                OR EXISTS (SELECT 1 FROM matrix_map.sample_events he
                         JOIN matrix_map.source_positions hp ON hp.sample_event_id = he.id
                        WHERE he.sample_id = s.id))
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
    'bbox_applied',          v_has_bbox,
    'empty_samples_included', v_include_empty
  );
END;
$function$;

ALTER FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean) OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean) FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean) TO authenticated;

COMMENT ON FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean) IS
  'Visible matrix_map samples for the caller plus the member hidden summary. Stations with no '
  'measurement and no source position are omitted unless an admin/matrix_admin passes '
  'p_include_empty = true; member hidden counts never include them (group 4a, 2026-12-19).';

REVOKE CREATE ON SCHEMA matrix_map FROM matrix_map_owner;

NOTIFY pgrst, 'reload schema';

COMMIT;
