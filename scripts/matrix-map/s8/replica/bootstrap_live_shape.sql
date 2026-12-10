-- Local, disposable replica of the live matrix_map objects that
-- supabase/migrations/20261208120000_matrix_map_s8_release_control.sql touches.
-- Shapes, privileges, RLS and function bodies transcribed from a read-only live preflight
-- (2026-12-08). Synthetic data only. NEVER run against a hosted database.
-- Differences from live: postgres is SUPERUSER in the local container (live: not superuser,
-- BYPASSRLS, member of matrix_map_owner); auth.uid()/auth.jwt() are emulated from
-- request.jwt.claims exactly as live matrix_map.current_user_id()/jwt_claims() do.

CREATE ROLE anon NOLOGIN;
CREATE ROLE authenticated NOLOGIN;
CREATE ROLE service_role NOLOGIN BYPASSRLS;
CREATE ROLE matrix_map_owner NOLOGIN BYPASSRLS;
GRANT anon, authenticated, service_role, matrix_map_owner TO postgres;

CREATE SCHEMA extensions;
CREATE EXTENSION IF NOT EXISTS postgis;  -- the postgis image preinstalls it in public (live: extensions)
CREATE SCHEMA auth;
CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS
  $$ SELECT (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')::uuid $$;
CREATE FUNCTION auth.jwt() RETURNS jsonb LANGUAGE sql STABLE AS
  $$ SELECT nullif(current_setting('request.jwt.claims', true), '')::jsonb $$;
GRANT USAGE ON SCHEMA auth, extensions TO anon, authenticated, service_role, matrix_map_owner;

CREATE TABLE public.user_roles (
  id bigserial PRIMARY KEY, user_id uuid, role text, created_at timestamptz DEFAULT now());
GRANT SELECT ON public.user_roles TO authenticated, matrix_map_owner;

CREATE SCHEMA matrix_map;
GRANT USAGE ON SCHEMA matrix_map TO anon, authenticated, service_role, matrix_map_owner;

CREATE TABLE matrix_map.dras (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  bnrrm_doc_id integer UNIQUE,
  title text NOT NULL, agency text, year integer, site_id text, citation text NOT NULL,
  document_url text, public boolean NOT NULL DEFAULT false, confidentiality_notes text,
  is_deleted boolean NOT NULL DEFAULT false, deleted_at timestamptz, deleted_by uuid,
  created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE matrix_map.substances (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), key text NOT NULL UNIQUE,
  display_name text NOT NULL, cas_number text, aliases jsonb, contaminant_class text,
  created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE matrix_map.samples (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  bnrrm_station_id integer NOT NULL UNIQUE,
  station_id text NOT NULL, display_name text NOT NULL,
  geometry geography NOT NULL,
  coordinate_quality_tier text NOT NULL CHECK (coordinate_quality_tier IN ('high', 'medium', 'low')),
  coordinate_source text NOT NULL,
  classification text NOT NULL CHECK (classification IN ('reference', 'impacted', 'unknown')),
  classification_source text NOT NULL
    CHECK (classification_source IN ('station_type', 'steward', 'data_unknown', 'bkgd_groundwater')),
  classification_rationale text,
  classification_confidence text CHECK (classification_confidence IN ('high', 'medium', 'low')),
  receptor_metadata jsonb, source_site_id integer, bc_region text, waterbody text, waterbody_type text,
  source_dra_id uuid REFERENCES matrix_map.dras (id),
  public boolean NOT NULL DEFAULT false, notes text,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  longitude double precision, latitude double precision,
  CONSTRAINT samples_lng_lat_geometry_consistency CHECK ((geometry IS NULL) OR ((longitude IS NOT NULL)
    AND (latitude IS NOT NULL) AND longitude BETWEEN -180 AND 180 AND latitude BETWEEN -90 AND 90)));

CREATE TABLE matrix_map.sample_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), bnrrm_event_id integer UNIQUE,
  sample_id uuid NOT NULL REFERENCES matrix_map.samples (id) ON DELETE CASCADE,
  event_date date, pre_remediation boolean, depth_min_m numeric, depth_max_m numeric,
  sampling_method text, notes text, created_at timestamptz NOT NULL DEFAULT now(),
  date_precision text NOT NULL DEFAULT 'exact' CHECK (date_precision IN ('exact', 'undated')),
  CONSTRAINT sample_events_date_precision_matches_date
    CHECK ((event_date IS NULL) = (date_precision = 'undated')));

CREATE TABLE matrix_map.measurements (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), bnrrm_chemistry_id integer UNIQUE,
  sample_event_id uuid NOT NULL REFERENCES matrix_map.sample_events (id) ON DELETE CASCADE,
  substance_id uuid NOT NULL REFERENCES matrix_map.substances (id),
  medium text NOT NULL CHECK (medium IN ('sediment', 'water', 'tissue', 'toxicity', 'community')),
  value numeric NOT NULL, unit text NOT NULL, raw_value numeric, raw_unit text,
  detection_limit numeric, qualifier text, censored boolean NOT NULL DEFAULT false,
  method text, lab text, notes text, created_at timestamptz NOT NULL DEFAULT now(),
  bnrrm_toxicity_id integer, bnrrm_community_id integer);

CREATE TABLE matrix_map.private_data_grants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL, user_email text NOT NULL,
  dra_id uuid NOT NULL REFERENCES matrix_map.dras (id) ON DELETE RESTRICT,
  granted_by uuid NOT NULL, granted_by_email text NOT NULL,
  granted_at timestamptz NOT NULL DEFAULT now(), rationale text NOT NULL,
  expires_at timestamptz, revoked_at timestamptz, revoked_by uuid, revoke_reason text);

CREATE TABLE matrix_map.dra_visibility_audit (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), dra_id uuid NOT NULL, prior_value boolean NOT NULL,
  new_value boolean NOT NULL, changed_at timestamptz NOT NULL DEFAULT now(), changed_by uuid NOT NULL,
  changed_by_email text NOT NULL, reason text NOT NULL);

CREATE TABLE matrix_map.service_role_audit (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), rpc_name text NOT NULL,
  invoked_at timestamptz NOT NULL DEFAULT now(), invoked_by_role text NOT NULL,
  args_summary jsonb, affected_rows integer, client_ip inet, notes text);

-- Minimal Option C table: only the column the new trigger reads, plus an id.
CREATE TABLE matrix_map.site_aggregate_publications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source_dra_id uuid NOT NULL,
  coordinate_cluster_id text, is_published boolean NOT NULL DEFAULT false);

-- Live table privileges (2026-12-08).
GRANT SELECT ON matrix_map.dras, matrix_map.samples, matrix_map.sample_events, matrix_map.measurements,
  matrix_map.substances TO authenticated, matrix_map_owner;
GRANT UPDATE ON matrix_map.dras TO matrix_map_owner;
GRANT SELECT, INSERT ON matrix_map.private_data_grants TO authenticated;
GRANT SELECT ON matrix_map.private_data_grants TO matrix_map_owner;
GRANT INSERT ON matrix_map.dra_visibility_audit TO matrix_map_owner;
GRANT ALL ON ALL TABLES IN SCHEMA matrix_map TO service_role;
GRANT INSERT, SELECT, UPDATE ON matrix_map.site_aggregate_publications TO matrix_map_owner;  -- live 2026-12-08

-- Live RLS (read 2026-12-09 via pg_policy): enabled AND forced on every table below.
ALTER TABLE matrix_map.dras ENABLE ROW LEVEL SECURITY; ALTER TABLE matrix_map.dras FORCE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.samples ENABLE ROW LEVEL SECURITY; ALTER TABLE matrix_map.samples FORCE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.sample_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.sample_events FORCE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.measurements ENABLE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.measurements FORCE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.substances ENABLE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.substances FORCE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.private_data_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE matrix_map.private_data_grants FORCE ROW LEVEL SECURITY;

CREATE FUNCTION matrix_map.current_user_id() RETURNS uuid LANGUAGE sql STABLE
  SET search_path TO 'matrix_map', 'pg_catalog' AS
  $$ SELECT (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')::uuid $$;
CREATE FUNCTION matrix_map.jwt_claims() RETURNS jsonb LANGUAGE sql STABLE
  SET search_path TO 'matrix_map', 'pg_catalog' AS
  $$ SELECT nullif(current_setting('request.jwt.claims', true), '')::jsonb $$;

CREATE FUNCTION matrix_map.is_email_allowlisted(p_email text) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path TO 'matrix_map', 'public', 'pg_temp' AS $$
DECLARE v_uid uuid; v_allowed boolean;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'matrix_map.is_email_allowlisted requires authenticated context' USING ERRCODE = '42501';
  END IF;
  SELECT EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = v_uid) INTO v_allowed;
  RETURN COALESCE(v_allowed, false);
END; $$;

CREATE FUNCTION matrix_map.has_private_grant(p_dra_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO 'matrix_map', 'public', 'pg_temp' AS $$
  SELECT EXISTS (SELECT 1 FROM matrix_map.private_data_grants g
    WHERE g.dra_id = p_dra_id AND g.user_id = matrix_map.current_user_id()
      AND g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at > now()));
$$;

CREATE POLICY dras_admin_all ON matrix_map.dras FOR ALL TO authenticated
  USING (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')))
  WITH CHECK (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')));
CREATE POLICY dras_authenticated_select ON matrix_map.dras FOR SELECT TO authenticated
  USING (matrix_map.is_email_allowlisted((auth.jwt() ->> 'email')) AND is_deleted = false
         AND (public = true OR matrix_map.has_private_grant(id)));
CREATE POLICY samples_admin_all ON matrix_map.samples FOR ALL TO authenticated
  USING (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')));
CREATE POLICY samples_authenticated_select ON matrix_map.samples FOR SELECT TO authenticated
  USING (matrix_map.is_email_allowlisted((auth.jwt() ->> 'email')) AND source_dra_id IS NOT NULL
         AND EXISTS (SELECT 1 FROM matrix_map.dras d WHERE d.id = samples.source_dra_id
                     AND d.is_deleted = false AND (d.public = true OR matrix_map.has_private_grant(d.id))));
CREATE POLICY sample_events_admin_all ON matrix_map.sample_events FOR ALL TO authenticated
  USING (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')));
CREATE POLICY sample_events_authenticated_select ON matrix_map.sample_events FOR SELECT TO authenticated
  USING (matrix_map.is_email_allowlisted((auth.jwt() ->> 'email'))
         AND EXISTS (SELECT 1 FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id
                     WHERE s.id = sample_events.sample_id AND d.is_deleted = false
                       AND (d.public = true OR matrix_map.has_private_grant(d.id))));
CREATE POLICY measurements_admin_all ON matrix_map.measurements FOR ALL TO authenticated
  USING (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')));
CREATE POLICY measurements_authenticated_select ON matrix_map.measurements FOR SELECT TO authenticated
  USING (matrix_map.is_email_allowlisted((auth.jwt() ->> 'email'))
         AND EXISTS (SELECT 1 FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id
                     JOIN matrix_map.dras d ON d.id = s.source_dra_id
                     WHERE e.id = measurements.sample_event_id AND d.is_deleted = false
                       AND (d.public = true OR matrix_map.has_private_grant(d.id))));
CREATE POLICY substances_select_allowlisted ON matrix_map.substances FOR SELECT TO authenticated
  USING (matrix_map.is_email_allowlisted((auth.jwt() ->> 'email')));
CREATE POLICY grants_admin_all ON matrix_map.private_data_grants FOR ALL TO authenticated
  USING (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')))
  WITH CHECK (EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = auth.uid() AND role IN ('admin', 'matrix_admin')));
CREATE POLICY grants_self_select ON matrix_map.private_data_grants FOR SELECT TO authenticated
  USING (user_id = auth.uid());

CREATE FUNCTION matrix_map.populate_sample_lng_lat_from_geometry() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO 'matrix_map', 'public', 'extensions', 'pg_catalog', 'pg_temp' AS $$
BEGIN
  IF NEW.geometry IS NULL THEN NEW.longitude := NULL; NEW.latitude := NULL; RETURN NEW; END IF;
  NEW.longitude := ST_X(NEW.geometry::geometry); NEW.latitude := ST_Y(NEW.geometry::geometry);
  RETURN NEW;
END; $$;
CREATE TRIGGER samples_populate_lng_lat_from_geometry
  BEFORE INSERT OR UPDATE OF geometry, longitude, latitude ON matrix_map.samples
  FOR EACH ROW EXECUTE FUNCTION matrix_map.populate_sample_lng_lat_from_geometry();

CREATE FUNCTION matrix_map.enforce_dras_public_via_flip() RETURNS trigger LANGUAGE plpgsql
SET search_path TO 'matrix_map', 'pg_temp' AS $$
BEGIN
  IF NEW.public IS DISTINCT FROM OLD.public THEN
    IF current_user IS DISTINCT FROM 'matrix_map_owner' THEN
      RAISE EXCEPTION 'matrix_map.dras.public may only be changed via matrix_map.flip_dra_public(...)' USING ERRCODE = '42501';
    END IF;
    IF current_setting('matrix_map.audited_flip', true) IS DISTINCT FROM '1' THEN
      RAISE EXCEPTION 'matrix_map.dras.public UPDATE seen outside flip_dra_public guarded path' USING ERRCODE = '42501';
    END IF;
  END IF;
  RETURN NEW;
END; $$;
CREATE TRIGGER trg_dras_public_flip_only BEFORE UPDATE ON matrix_map.dras
  FOR EACH ROW EXECUTE FUNCTION matrix_map.enforce_dras_public_via_flip();

-- Live flip_dra_public (pre-migration), verbatim logic.
CREATE FUNCTION matrix_map.flip_dra_public(p_dra_id uuid, p_new_value boolean, p_actor_id uuid, p_reason text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'matrix_map', 'public', 'pg_temp' AS $$
DECLARE v_uid uuid; v_claims jsonb; v_prior boolean; v_actor_email text; v_is_authorized boolean;
BEGIN
  v_uid := matrix_map.current_user_id(); v_claims := matrix_map.jwt_claims();
  IF v_uid IS NULL THEN
    RAISE EXCEPTION 'flip_dra_public must be called from an authenticated user context (jwt sub is null); service_role cannot call this RPC' USING ERRCODE = '42501';
  END IF;
  IF v_uid <> p_actor_id THEN
    RAISE EXCEPTION 'flip_dra_public actor_id (%) must match caller jwt sub (%)', p_actor_id, v_uid USING ERRCODE = '42501';
  END IF;
  SELECT EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = v_uid AND role IN ('admin', 'matrix_admin')) INTO v_is_authorized;
  IF NOT v_is_authorized THEN
    RAISE EXCEPTION 'flip_dra_public requires admin or matrix_admin role' USING ERRCODE = '42501';
  END IF;
  IF p_reason IS NULL OR length(trim(p_reason)) = 0 THEN
    RAISE EXCEPTION 'flip_dra_public requires a non-empty reason';
  END IF;
  v_actor_email := (v_claims ->> 'email')::text;
  IF v_actor_email IS NULL OR length(trim(v_actor_email)) = 0 THEN
    RAISE EXCEPTION 'flip_dra_public could not resolve actor email from JWT for sub %', v_uid;
  END IF;
  SELECT public INTO v_prior FROM matrix_map.dras WHERE id = p_dra_id AND is_deleted = false FOR UPDATE;
  IF v_prior IS NULL THEN RAISE EXCEPTION 'dra % not found or is soft-deleted', p_dra_id; END IF;
  IF v_prior IS DISTINCT FROM p_new_value THEN
    PERFORM set_config('matrix_map.audited_flip', '1', true);
    UPDATE matrix_map.dras SET public = p_new_value WHERE id = p_dra_id AND is_deleted = false;
    PERFORM set_config('matrix_map.audited_flip', '0', true);
    INSERT INTO matrix_map.dra_visibility_audit (dra_id, prior_value, new_value, changed_at, changed_by, changed_by_email, reason)
    VALUES (p_dra_id, v_prior, p_new_value, now(), v_uid, v_actor_email, p_reason);
  END IF;
END; $$;

-- Live fetch_measurements_for_samples, verbatim logic.
CREATE FUNCTION matrix_map.fetch_measurements_for_samples(p_sample_ids uuid[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path TO 'matrix_map', 'public', 'extensions', 'pg_temp' AS $$
DECLARE v_uid uuid; v_caller_email text; v_is_admin boolean; v_rows jsonb;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN RAISE EXCEPTION 'fetch_measurements_for_samples requires authenticated context' USING ERRCODE = '42501'; END IF;
  v_caller_email := (matrix_map.jwt_claims() ->> 'email')::text;
  IF NOT matrix_map.is_email_allowlisted(v_caller_email) THEN RAISE EXCEPTION 'caller not on matrix_map allowlist' USING ERRCODE = '42501'; END IF;
  IF p_sample_ids IS NULL OR array_length(p_sample_ids, 1) IS NULL THEN RETURN '[]'::jsonb; END IF;
  SELECT EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = v_uid AND role IN ('admin', 'matrix_admin')) INTO v_is_admin;
  WITH input_sample_ids AS (SELECT DISTINCT unnest(p_sample_ids) AS sample_id),
  measurement_rows AS (
    SELECT s.id AS sample_id, s.display_name AS sample_display_name, s.station_id AS sample_station_id,
      se.id AS sample_event_id, se.event_date, se.date_precision, m.id AS measurement_id, m.medium,
      sub.id AS substance_id, sub.key AS substance_key, sub.display_name AS substance_display_name,
      m.value, m.unit, m.detection_limit, m.qualifier, m.censored, s.coordinate_quality_tier,
      s.classification, s.source_dra_id, d.title AS source_dra_title, d.citation AS source_dra_citation
    FROM input_sample_ids i
    JOIN matrix_map.samples s ON s.id = i.sample_id
    JOIN matrix_map.dras d ON d.id = s.source_dra_id
    JOIN matrix_map.sample_events se ON se.sample_id = s.id
    JOIN matrix_map.measurements m ON m.sample_event_id = se.id
    JOIN matrix_map.substances sub ON sub.id = m.substance_id
    WHERE s.source_dra_id IS NOT NULL AND d.is_deleted = false
      AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
    ORDER BY s.bnrrm_station_id NULLS LAST, s.id, se.event_date NULLS LAST, sub.display_name, m.id)
  SELECT COALESCE(jsonb_agg(to_jsonb(measurement_rows)), '[]'::jsonb) FROM measurement_rows INTO v_rows;
  RETURN v_rows;
END; $$;

-- Live fetch_samples_with_hidden_summary, verbatim logic (bbox path retained), including
-- data_snapshot_version = COALESCE(MAX(samples.updated_at)::text, now()::text) as in
-- 20260711000001 (live pg_get_functiondef confirmed it returns that field, with no '|rc:' marker).
CREATE FUNCTION matrix_map.fetch_samples_with_hidden_summary(p_bbox jsonb DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path TO 'matrix_map', 'public', 'extensions', 'pg_temp' AS $$
DECLARE v_uid uuid; v_caller_email text; v_is_admin boolean; v_visible jsonb; v_hidden_sample_count int;
  v_hidden_dra_ids uuid[]; v_hidden_dra_count int; v_total int; v_cap constant int := 5000; v_snapshot text;
BEGIN
  v_uid := matrix_map.current_user_id();
  IF v_uid IS NULL THEN RAISE EXCEPTION 'fetch_samples_with_hidden_summary requires authenticated context' USING ERRCODE = '42501'; END IF;
  v_caller_email := (matrix_map.jwt_claims() ->> 'email')::text;
  IF NOT matrix_map.is_email_allowlisted(v_caller_email) THEN RAISE EXCEPTION 'caller not on matrix_map allowlist' USING ERRCODE = '42501'; END IF;
  SELECT EXISTS (SELECT 1 FROM public.user_roles WHERE user_id = v_uid AND role IN ('admin', 'matrix_admin')) INTO v_is_admin;
  SELECT count(*) FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id
  WHERE s.longitude IS NOT NULL AND s.latitude IS NOT NULL AND s.source_dra_id IS NOT NULL AND d.is_deleted = false
    AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id)) INTO v_total;
  SELECT COALESCE(jsonb_agg(row_obj), '[]'::jsonb) FROM (
    SELECT s.id, s.bnrrm_station_id, s.station_id, s.display_name,
      jsonb_build_object('type', 'Point', 'coordinates', jsonb_build_array(s.longitude, s.latitude)) AS geometry,
      s.coordinate_quality_tier, s.coordinate_source, s.classification, s.source_dra_id, s.public
    FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE s.longitude IS NOT NULL AND s.latitude IS NOT NULL AND s.source_dra_id IS NOT NULL AND d.is_deleted = false
      AND (v_is_admin OR d.public = true OR matrix_map.has_private_grant(d.id))
    ORDER BY s.bnrrm_station_id NULLS LAST, s.id LIMIT v_cap) row_obj INTO v_visible;
  IF v_is_admin THEN v_hidden_sample_count := 0; v_hidden_dra_ids := ARRAY[]::uuid[];
  ELSE
    SELECT count(*) FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id
    WHERE d.is_deleted = false AND d.public = false AND NOT matrix_map.has_private_grant(d.id) INTO v_hidden_sample_count;
    SELECT COALESCE(array_agg(d_id ORDER BY d_id), ARRAY[]::uuid[]) FROM (
      SELECT DISTINCT s.source_dra_id AS d_id FROM matrix_map.samples s JOIN matrix_map.dras d2 ON d2.id = s.source_dra_id
      WHERE d2.is_deleted = false AND d2.public = false AND NOT matrix_map.has_private_grant(d2.id)) h INTO v_hidden_dra_ids;
  END IF;
  v_hidden_dra_count := coalesce(array_length(v_hidden_dra_ids, 1), 0);
  SELECT COALESCE(MAX(updated_at)::text, now()::text) FROM matrix_map.samples INTO v_snapshot;
  RETURN jsonb_build_object('visible_samples', v_visible, 'hidden_sample_count', v_hidden_sample_count,
    'hidden_dra_count', v_hidden_dra_count, 'hidden_dra_ids', to_jsonb(v_hidden_dra_ids),
    'data_snapshot_version', v_snapshot,
    'total_in_bbox', v_total, 'truncated', v_total > v_cap);
END; $$;

ALTER FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text) OWNER TO matrix_map_owner;
ALTER FUNCTION matrix_map.fetch_measurements_for_samples(uuid[]) OWNER TO matrix_map_owner;
ALTER FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb) OWNER TO matrix_map_owner;
ALTER FUNCTION matrix_map.has_private_grant(uuid) OWNER TO matrix_map_owner;
ALTER FUNCTION matrix_map.is_email_allowlisted(text) OWNER TO matrix_map_owner;
ALTER FUNCTION matrix_map.enforce_dras_public_via_flip() OWNER TO matrix_map_owner;
REVOKE EXECUTE ON FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION matrix_map.flip_dra_public(uuid, boolean, uuid, text),
  matrix_map.fetch_measurements_for_samples(uuid[]), matrix_map.fetch_samples_with_hidden_summary(jsonb)
  TO authenticated;
