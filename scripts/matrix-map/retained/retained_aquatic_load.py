"""Retained-cohort Aquatic loader for matrix_map (generalized sibling of ../s8/s8_aquatic_load.py; S8 stays unchanged).

Modes
  validate             offline: interchange + manifest (+ overlap list, + location binding) shape and cross checks,
                       kind counts. No database.
  render-snapshot-sql  offline: print SNAPSHOT_SQL with the manifest's parameters as SQL literals, for a read-only
                       run through another read path (e.g. the project-scoped MCP). The same text the loader runs.
  plan-offline         offline: build the plan from a recorded snapshot result (--snapshot-json, the JSON object
                       SNAPSHOT_SQL returns). Prints counts, write-time refusals and the plan SHA256.
  pins                 with a database (LOCAL replica): print the md5 values the preflight pins (read only), so a
                       reviewed migration's definitions can be recorded in RETAINED_FUNCTION_DEF_MD5 /
                       RETAINED_CONSTRAINT_DEF_MD5.
  dry-run              DEFAULT with a database: READ ONLY transaction. Preflight pins, the pinned overlap re-check,
                       snapshot, plan. Pin mismatches, an overlap re-check mismatch, an unpinned loader commit and
                       every planner write-time refusal are REPORTED (never planned around); nothing is written.
  apply                ONLY with --apply --approved-plan-sha256 <sha> --permission <file> --permission-sha256 <sha>
                       --loader-git-sha <commit>: code identity (including the imported ../s8/s8_load_plan.py) is
                       verified BEFORE connecting; the permission file is loaded from the manifest's permission_root
                       (canonical path, no reparse point, <file>.sha256 sidecar, expected sha256); one transaction:
                       pins MATCH (before any lock) -> transaction-scoped TRY-lock on the migration applier's advisory
                       key (refused, nothing written, while a migration apply / rollback holds it) -> release-control
                       advisory lock -> LOCK the six matrix_map tables IN SHARE ROW EXCLUSIVE MODE (S8 order) -> DRA
                       row FOR UPDATE -> pins MATCH (fresh read under the locks) -> overlap re-check MATCH -> snapshot ->
                       plan; refuses unless the plan has NO write-time refusal and its SHA256 equals the approved one;
                       inserts DRA (if new), samples (located per form (a)/(b), or unlocated per (c)), events,
                       measurements, source positions; SET CONSTRAINTS ALL IMMEDIATE; DRA content hash; FINAL pin read
                       + check (after all data DML and the content-hash read; a mismatch rolls back everything); one
                       service_role_audit row (rpc_name 'retained_aquatic_load') whose pin record hashes that final
                       read; COMMIT. Any failure rolls back everything. After COMMIT a read-only replan must replay to
                       zero inserts (else exit 4: STOP and report).

Authority: the frozen candidate carries no approval state. The ONLY authority is the Aquatic permission file
(aquatic-retained-load-permission-v1, PERMISSION_SCHEMA.md); without it a dry run reports PERMISSION_ABSENT and apply
refuses. The rows written are the candidate's restricted to the granted scope, with the permission's refs.

Apply is a Supabase/provider write: it requires the CLAUDE.md rule-2 gate (exact plan bytes + SHA256, /codex-review
GREEN, explicit owner approval of that exact write). Credentials come only from DATABASE_URL (or --dsn for a LOCAL
replica); they are never printed.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import posixpath
import shutil
import stat
import subprocess
import sys
from decimal import Decimal

LOADER_DIR = pathlib.Path(__file__).resolve().parent
_PLANNER_PATH = LOADER_DIR / "retained_load_plan.py"
_PLANNER_MODULE_NAME = "_retained_load_plan"


def _load_planner():
    spec = importlib.util.spec_from_file_location(_PLANNER_MODULE_NAME, _PLANNER_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load planner from {_PLANNER_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_PLANNER_MODULE_NAME] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(_PLANNER_MODULE_NAME, None)
        raise
    return mod


P = _load_planner()
PlanError = P.PlanError

RPC_NAME = "retained_aquatic_load"  # C5 audit identity


class PostCommitReadbackError(RuntimeError):
    """The load COMMITTED but the post-commit readback failed or mismatched: STOP and report."""


# S8 machinery (C4): the reviewed (signature -> md5 of pg_get_functiondef) pairs of
# matrix_map.fetch_samples_with_hidden_summary, identical to s8_aquatic_load.MEMBER_HIDDEN_SUMMARY_ACCEPTED (a unit test
# keeps them equal): (jsonb) = S8 migration SECTION 7, live today; (jsonb, boolean) = group 4a migration
# 20261219120000 (not yet applied). Exactly one overload must exist and be one of these pairs; anything else fails closed.
# Review Leg1a G2 r5 P3-1: the member-hidden suppression function is part of every pin read (before the locks, under
# the locks and the FINAL read before COMMIT), with the same two release-control predicates the snapshot checks.
MEMBER_HIDDEN_SUMMARY_NAME = "matrix_map.fetch_samples_with_hidden_summary"
MEMBER_HIDDEN_SUMMARY_ACCEPTED = {
    "matrix_map.fetch_samples_with_hidden_summary(jsonb)": "809ddce47f5934fefef5b469fea727ac",
    "matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean)": "1265357a7beb9a9f14759eaeeca9a284",
}
MEMBER_HIDDEN_PREDICATES = ("AND d.release_control_ref IS NULL", "AND d2.release_control_ref IS NULL")
# Every overload of the function, as (signature, md5 of the definition, both predicates present).
MEMBER_HIDDEN_SUMMARY_SQL = """SELECT f.sig, md5(f.d), position(%(p1)s IN f.d) > 0 AND position(%(p2)s IN f.d) > 0
  FROM (SELECT n.nspname || '.' || p.proname || '(' || oidvectortypes(p.proargtypes) || ')' AS sig,
               pg_get_functiondef(p.oid) AS d
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'matrix_map' AND p.proname = 'fetch_samples_with_hidden_summary') f
 ORDER BY f.sig"""


def member_hidden_suppressed(rows) -> bool:
    """True only when exactly one overload exists and it is a reviewed (signature, definition md5) pair that carries
    both release-control predicates. Fail closed on everything else."""
    rows = [list(r) for r in (rows or [])]
    if len(rows) != 1 or len(rows[0]) != 3:
        return False
    sig, md5_, predicates = rows[0]
    want = MEMBER_HIDDEN_SUMMARY_ACCEPTED.get(sig)
    return want is not None and md5_ == want and predicates is True


LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s::text, 0))"
# Review G2 r4 P2-3(b): the migration applier (apply_retained_migration.py, APPLY and ROLLBACK modes) holds a SESSION
# advisory lock on this key from connect to close. Apply takes a TRANSACTION-scoped try-lock on the SAME key (session-
# and transaction-level advisory locks on one key conflict), so a load never runs while a migration is being applied or
# rolled back, and a migration apply / rollback started during a load fails its own try-lock. One statement, no fetch:
# the DO block raises SQLSTATE 55P03 (lock_not_available) when the lock is not acquired.
MIGRATION_APPLY_LOCK_KEY = "retained-migration-apply:20261217120000"
MIGRATION_LOCK_SQL = ("DO $retained_lock$ BEGIN IF NOT pg_try_advisory_xact_lock(hashtextextended("
                      f"'{MIGRATION_APPLY_LOCK_KEY}', 0)) THEN RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = "
                      "'the retained migration applier holds its advisory lock (apply or rollback in progress); nothing "
                      "written'; END IF; END $retained_lock$")
APPLY_LOCK_TABLES = ("dras", "samples", "sample_events", "substances", "measurements", "source_positions")
LOCK_REFUSAL_SQLSTATES = {"55P03": "lock not available", "40P01": "deadlock"}

# Preflight pins. Functions the retained-cohort generalization migration does NOT change keep their S8 N1 pins (equal
# to s8_aquatic_load.N1_FUNCTION_DEF_MD5; a unit test keeps them equal), including the V1 coverage RPC. The new V2
# coverage RPC and the five CHECKs that the migration replaces are pinned to values recorded on a disposable replica
# with the repo migrations applied. A None value would report PIN_NOT_RECORDED in a dry run and refuse apply.
RETAINED_FUNCTION_DEF_MD5 = {
    "matrix_map.dra_release_content_sha256(uuid)": "0e33959ff837b80b9ea668991f35b744",
    # V1 stays unchanged (the pinned S8 loader depends on it); the generalization adds V2 for the new kind.
    "matrix_map.fetch_coverage_with_release_state(uuid[],text[],text[],integer,integer)": "45245baf0a68100d91e2b2bf66840e32",
    # V2 from supabase/migrations/20261217120000_matrix_map_retained_cohort_generalization.sql, recorded on a disposable
    # replica (rehearsal/run_retained_rehearsal.py --derive-pins) for migration sha256 5a3945e2... and re-derived,
    # unchanged, for 9bcbf0f9... (the CHECK pins below likewise).
    "matrix_map.fetch_coverage_with_release_state_v2(uuid[],text[],text[],integer,integer)": "393a90a5b6666fcd12b9022645dfbe07",
    "matrix_map.enforce_source_position_linkage()": "7c582bfa3d17d5b9d4d2c3d44470d80c",
    "matrix_map.enforce_measurement_source_position()": "af0b07f9dd17461e6212fde4e1dd7626",
    "matrix_map.refuse_source_position_delete()": "fc30d3c5db4514285bc05946778409b5",
    "matrix_map.refuse_reparent_with_source_positions()": "7ee8624a127f96a72b1fd8bd5e055c0d",
    "matrix_map.enforce_publish_requires_positions()": "a04582f50ecd73cfde0374da8ed33632",
    "matrix_map.serialize_substance_write_with_release()": "5476f33601c114ed27bec233f3015aae",
    "matrix_map.enforce_release_controlled_content_write()": "1eb8c25490f6b553f89e26fc8177ab6f",
}
# md5 of pg_get_constraintdef for the CHECKs the generalization replaces (C1-C3).
RETAINED_CONSTRAINT_DEF_MD5 = {  # recorded with the V2 pin (same replica, same migration bytes)
    ("source_positions", "source_positions_origin_check"): "55aaacf3879a5c16515b3234efea2646",
    ("source_positions", "source_positions_kind_check"): "12657d1c3460c968b1b34ffe81c95773",
    ("source_positions", "source_positions_position_shape_check"): "f958a2f3f388ff0c7a1e59623fdb1963",
    ("source_positions", "source_positions_analyte_id_check"): "4aadec39cae1c7e79fcdb7bf142d0429",
    ("measurements", "measurements_source_origin_check"): "11ad44d3adb655eb3db08a546526a733",
}

# Trigger pins: the generalization migration changes no trigger, so these equal s8_aquatic_load.N1_TRIGGER_DEF_MD5
# (md5 of pg_get_triggerdef; each must also be enabled 'O'). A unit test keeps them equal.
RETAINED_TRIGGER_DEF_MD5 = {
    ("dras", "trg_dras_publish_requires_positions"): "e2fc61411486f920f1f30370fb1b7127",
    ("measurements", "trg_measurements_source_position_insert"): "952416a029cb19e02e89a6abc0584cad",
    ("measurements", "trg_measurements_source_position_update"): "273f92d5ce0fe1bd44b7c611723d3988",
    ("sample_events", "trg_sample_events_reparent_guard"): "5ff0e578565a77b9887464f4985f50c6",
    ("samples", "trg_samples_reparent_guard"): "73782eabfbc0c09ac3ec2bbf2bbd5d33",
    ("source_positions", "trg_source_positions_linkage"): "20440d2c64846761b9dfc1f1823fce24",
    ("source_positions", "trg_source_positions_no_delete"): "a47511f6d9ea204a91e5e3fec46a23fd",
    ("source_positions", "trg_source_positions_no_truncate"): "d6df08ebba67000b2ece83196eba6e95",
    ("source_positions", "trg_source_positions_release_controlled_content"): "3c8c26030afe3077122ce36a0da23387",
    ("substances", "trg_substances_serialize_with_release"): "b009922e4f48ae8d1b62389e5ca24e00",
}
# Coverage RPCs: executable by authenticated only (V1 as S8 pins it; V2 with the same ACL).
COVERAGE_RPCS = ("matrix_map.fetch_coverage_with_release_state(uuid[],text[],text[],integer,integer)",
                 "matrix_map.fetch_coverage_with_release_state_v2(uuid[],text[],text[],integer,integer)")

# One read-only statement; returns one JSON object. Parameters: dra (uuid text), nsc (namespace + ':'),
# site (DRA site id text or NULL), keys (text[] of mapped substance keys). No literal percent sign (psycopg2
# pyformat), so the same text renders to plain SQL for a read-only run through another path.
SNAPSHOT_SQL = """SELECT jsonb_build_object(
  'server_version', current_setting('server_version'),
  'dra', (SELECT to_jsonb(d) FROM (SELECT id::text AS id, title, citation, site_id, bnrrm_doc_id, public, is_deleted,
            release_control_ref, consumer_hold_ref, statistics_mode, release_caveat
          FROM matrix_map.dras WHERE id = %(dra)s::uuid) d),
  'active_grants', (SELECT count(*) FROM matrix_map.private_data_grants WHERE dra_id = %(dra)s::uuid
          AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())),
  'foreign_rows',
      (SELECT count(*) FROM matrix_map.samples s WHERE s.source_dra_id = %(dra)s::uuid
          AND (s.source_station_key IS NULL OR NOT starts_with(s.source_station_key, %(nsc)s)))
    + (SELECT count(*) FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id
          WHERE s.source_dra_id = %(dra)s::uuid
          AND (e.source_event_key IS NULL OR NOT starts_with(e.source_event_key, %(nsc)s)))
    + (SELECT count(*) FROM matrix_map.measurements m JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id WHERE s.source_dra_id = %(dra)s::uuid
          AND (m.source_occurrence_id IS NULL OR NOT starts_with(m.source_occurrence_id, %(nsc)s)))
    + (SELECT count(*) FROM matrix_map.source_positions sp JOIN matrix_map.sample_events e ON e.id = sp.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id WHERE s.source_dra_id = %(dra)s::uuid
          AND NOT starts_with(sp.source_occurrence_id, %(nsc)s))
    + (SELECT count(*) FROM matrix_map.site_aggregate_publications WHERE source_dra_id = %(dra)s::uuid),
  'substances', (SELECT coalesce(jsonb_agg(jsonb_build_object('key', key, 'id', id::text, 'display_name', display_name,
            'cas_number', cas_number, 'aliases', aliases, 'contaminant_class', contaminant_class) ORDER BY key),
            '[]'::jsonb)
          FROM matrix_map.substances WHERE key = ANY(%(keys)s::text[])),
  'stations', (SELECT coalesce(jsonb_agg(jsonb_build_object('key', s.source_station_key,
            'source_dra_id', s.source_dra_id::text, 'station_id', s.station_id, 'display_name', s.display_name,
            'coordinate_state', s.coordinate_state, 'coordinate_source', s.coordinate_source,
            'classification', s.classification, 'classification_source', s.classification_source,
            'classification_rationale', s.classification_rationale,
            'classification_confidence', s.classification_confidence, 'bnrrm_station_id', s.bnrrm_station_id,
            'public', s.public, 'coordinate_quality_tier', s.coordinate_quality_tier, 'source_site_id', s.source_site_id,
            'longitude', s.longitude, 'latitude', s.latitude, 'notes', s.notes) ORDER BY s.source_station_key),
            '[]'::jsonb)
          FROM matrix_map.samples s WHERE starts_with(s.source_station_key, %(nsc)s)),
  'events', (SELECT coalesce(jsonb_agg(jsonb_build_object('key', e.source_event_key, 'event_date', e.event_date::text,
            'depth_min_m', e.depth_min_m::text, 'depth_max_m', e.depth_max_m::text,
            'source_station_key', s.source_station_key, 'source_dra_id', s.source_dra_id::text)
            ORDER BY e.source_event_key), '[]'::jsonb)
          FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id
          WHERE starts_with(e.source_event_key, %(nsc)s)),
  'occurrences', (SELECT coalesce(jsonb_agg(jsonb_build_object('source_occurrence_id', m.source_occurrence_id,
            'source_event_key', e.source_event_key, 'substance_key', sub.key, 'medium', m.medium,
            'value', m.value::text, 'unit', m.unit, 'raw_unit', m.raw_unit, 'raw_value', m.raw_value::text,
            'detection_limit', m.detection_limit::text, 'qualifier', m.qualifier, 'censored', m.censored,
            'notes', m.notes, 'source_origin', m.source_origin, 'source_adjudication_ref', m.source_adjudication_ref,
            'release_disposition_ref', m.release_disposition_ref, 'measurement_id', m.id::text,
            'source_dra_id', s.source_dra_id::text) ORDER BY m.source_occurrence_id), '[]'::jsonb)
          FROM matrix_map.measurements m JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id JOIN matrix_map.substances sub ON sub.id = m.substance_id
          WHERE starts_with(m.source_occurrence_id, %(nsc)s)),
  'positions', (SELECT coalesce(jsonb_agg(jsonb_build_object('source_occurrence_id', p.source_occurrence_id,
            'source_event_key', e.source_event_key, 'position_kind', p.position_kind,
            'source_table_id', p.source_table_id, 'source_table_label', p.source_table_label,
            'source_analyte_id', p.source_analyte_id, 'printed_analyte', p.printed_analyte, 'substance_key', sub.key,
            'printed_text', p.printed_text, 'printed_threshold', p.printed_threshold::text,
            'printed_unit', p.printed_unit, 'source_origin', p.source_origin,
            'source_adjudication_ref', p.source_adjudication_ref, 'release_disposition_ref', p.release_disposition_ref,
            'interpretation_ref', p.interpretation_ref, 'source_position', p.source_position,
            'original_line_sha256', p.original_line_sha256, 'notes', p.notes,
            'measurement_occurrence', m.source_occurrence_id, 'source_dra_id', s.source_dra_id::text)
            ORDER BY p.source_occurrence_id), '[]'::jsonb)
          FROM matrix_map.source_positions p JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id
          LEFT JOIN matrix_map.substances sub ON sub.id = p.substance_id
          LEFT JOIN matrix_map.measurements m ON m.id = p.measurement_id
          WHERE starts_with(p.source_occurrence_id, %(nsc)s)),
  'site_rows', (SELECT coalesce(jsonb_agg(jsonb_build_array(e.event_date::text, sub.key, m.unit, m.value::text,
            m.detection_limit::text, s.station_id, d.id::text, s.display_name)
            ORDER BY s.station_id, e.event_date, sub.key, m.value, m.id), '[]'::jsonb)
          FROM matrix_map.measurements m JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
          JOIN matrix_map.samples s ON s.id = e.sample_id JOIN matrix_map.dras d ON d.id = s.source_dra_id
          JOIN matrix_map.substances sub ON sub.id = m.substance_id
          WHERE d.site_id = %(site)s
            AND (m.source_occurrence_id IS NULL OR NOT starts_with(m.source_occurrence_id, %(nsc)s))),
  'site_samples', (SELECT coalesce(jsonb_agg(jsonb_build_array(q.station_id, q.dates, q.dra_id, q.display_name)
            ORDER BY q.station_id, q.dra_id, q.display_name), '[]'::jsonb)
          FROM (SELECT s.station_id, s.display_name, d.id::text AS dra_id,
                       coalesce(jsonb_agg(DISTINCT e.event_date::text) FILTER (WHERE e.event_date IS NOT NULL),
                                '[]'::jsonb) AS dates
                FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id
                LEFT JOIN matrix_map.sample_events e ON e.sample_id = s.id
                WHERE d.site_id = %(site)s
                  AND (s.source_station_key IS NULL OR NOT starts_with(s.source_station_key, %(nsc)s))
                GROUP BY s.id, s.station_id, s.display_name, d.id) q),
  'located_visible_total', (SELECT count(*) FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id
          WHERE s.longitude IS NOT NULL AND s.latitude IS NOT NULL AND s.source_dra_id IS NOT NULL
            AND d.is_deleted = false
            AND NOT (s.source_dra_id = %(dra)s::uuid AND starts_with(coalesce(s.source_station_key, ''), %(nsc)s))),
  'unlocated_total', (SELECT count(*) FROM matrix_map.samples s WHERE s.coordinate_state = 'unlocated'
            AND NOT (s.source_dra_id IS NOT DISTINCT FROM %(dra)s::uuid
                     AND starts_with(coalesce(s.source_station_key, ''), %(nsc)s))),
  'member_hidden', (SELECT coalesce(jsonb_agg(jsonb_build_array(f.sig, md5(f.d),
            position('AND d.release_control_ref IS NULL' IN f.d) > 0
            AND position('AND d2.release_control_ref IS NULL' IN f.d) > 0) ORDER BY f.sig), '[]'::jsonb)
          FROM (SELECT n.nspname || '.' || p.proname || '(' || oidvectortypes(p.proargtypes) || ')' AS sig,
                       pg_get_functiondef(p.oid) AS d
                  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                 WHERE n.nspname = 'matrix_map' AND p.proname = 'fetch_samples_with_hidden_summary') f),
  'constraints', (SELECT coalesce(jsonb_object_agg(c.relname || '.' || con.conname, pg_get_constraintdef(con.oid)),
            '{}'::jsonb)
          FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE n.nspname = 'matrix_map' AND con.contype = 'c'
            AND c.relname IN ('source_positions', 'measurements')
            AND con.conname IN ('source_positions_origin_check', 'source_positions_kind_check',
                                'source_positions_position_shape_check', 'source_positions_analyte_id_check',
                                'measurements_source_origin_check'))
) AS r"""


def snapshot_params(manifest: dict, ns: str) -> dict:
    site = manifest["dra"]["site_id"]
    keys = sorted({b["key"] for b in manifest["substance_map"].values()})
    return {"dra": manifest["dra"]["id"], "nsc": ns + ":", "site": None if site is None else str(site), "keys": keys}


def _sql_literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, list):
        return "ARRAY[" + ", ".join(_sql_literal(x) for x in v) + "]::text[]" if v else "ARRAY[]::text[]"
    if not isinstance(v, str):
        raise PlanError("only text, text[] and NULL parameters are rendered")
    if "\\" in v or "\x00" in v:
        raise PlanError("refusing to render a parameter with a backslash or NUL")
    return "'" + v.replace("'", "''") + "'"


def render_snapshot_sql(params: dict) -> str:
    out = SNAPSHOT_SQL
    for k, v in params.items():
        out = out.replace(f"%({k})s", _sql_literal(v))
    if "%(" in out:
        raise PlanError("unrendered parameter left in the snapshot SQL")
    return out


def _schema_generalized(constraints: dict) -> bool:
    """Heuristic presence check (the strict check is the constraint pins): the live CHECKs name the retained origins,
    the C2 kind and the row-axis analyte id."""
    o1 = constraints.get("source_positions.source_positions_origin_check", "")
    o2 = constraints.get("measurements.measurements_source_origin_check", "")
    k = constraints.get("source_positions.source_positions_kind_check", "")
    a = constraints.get("source_positions.source_positions_analyte_id_check", "")
    s = constraints.get("source_positions.source_positions_position_shape_check", "")
    return (all(x in o1 and x in o2 for x in P.ORIGINS) and "PRINTED_UNINTERPRETED" in k and "'row:'" in a
            and "physical_row_index" in s)


def snapshot_from_dict(doc: dict, manifest: dict) -> "P.Snapshot":
    """Build the planner snapshot from the JSON object SNAPSHOT_SQL returns (live or recorded)."""
    if not isinstance(doc, dict):
        raise PlanError("snapshot: not a JSON object")
    dra_id = manifest["dra"]["id"]
    mine = lambda x: x.get("source_dra_id") == dra_id  # noqa: E731
    other = set()
    stations, events, occs, positions = {}, {}, {}, {}
    for s in doc["stations"]:
        (stations.__setitem__(s["key"], s) if mine(s) else other.add(s["key"]))
    for e in doc["events"]:
        (events.__setitem__(e["key"], e) if mine(e) else other.add(e["key"]))
    for m in doc["occurrences"]:
        (occs.__setitem__(m["source_occurrence_id"], m) if mine(m) else other.add(m["source_occurrence_id"]))
    for p in doc["positions"]:
        (positions.__setitem__(p["source_occurrence_id"], p) if mine(p) else other.add(p["source_occurrence_id"]))
    subs = {r["key"]: r for r in doc["substances"]}
    site_rows = [{"event_date": r[0], "substance_key": r[1], "unit": r[2], "value": r[3], "detection_limit": r[4],
                  "station_id": r[5], "dra_id": r[6], "display_name": r[7]} for r in doc["site_rows"]]
    site_samples = [{"station_id": r[0], "dates": list(r[1]), "dra_id": r[2], "display_name": r[3]}
                    for r in doc["site_samples"]]
    suppressed = member_hidden_suppressed(doc.get("member_hidden"))
    return P.Snapshot(
        dra=doc["dra"], active_grants_on_dra=int(doc["active_grants"]), dra_foreign_rows=int(doc["foreign_rows"]),
        substances={k: r["id"] for k, r in subs.items()}, substance_rows=subs,
        existing_station_keys=stations, existing_event_keys=events, existing_occurrences=occs,
        existing_positions=positions, other_dra_keys=other, site_rows=site_rows, site_samples=site_samples,
        located_visible_total=int(doc["located_visible_total"]), unlocated_total=int(doc["unlocated_total"]),
        member_hidden_suppressed=suppressed, schema_generalized=_schema_generalized(doc.get("constraints") or {}),
        facts={"server_version": doc.get("server_version"), "member_hidden": doc.get("member_hidden"),
               "constraints": doc.get("constraints")})


def read_snapshot(cur, manifest: dict, ns: str, lock: bool = False) -> "P.Snapshot":
    if lock:  # inside apply: the mapped catalog rows bound into the approved plan cannot change before commit
        keys = sorted({b["key"] for b in manifest["substance_map"].values()})
        cur.execute("SELECT key FROM matrix_map.substances WHERE key = ANY(%s) ORDER BY key FOR SHARE", (keys,))
        cur.fetchall()
    cur.execute(SNAPSHOT_SQL, snapshot_params(manifest, ns))
    return snapshot_from_dict(cur.fetchone()[0], manifest)


def read_pins(cur) -> dict:
    """Current md5 values of every pinned object (read only)."""
    sigs = sorted(RETAINED_FUNCTION_DEF_MD5)
    cur.execute("""SELECT s.sig, CASE WHEN p.oid IS NULL THEN NULL ELSE md5(pg_get_functiondef(p.oid)) END,
                          CASE WHEN p.oid IS NULL THEN NULL ELSE pg_get_userbyid(p.proowner) END
                   FROM unnest(%s::text[]) AS s(sig) LEFT JOIN pg_proc p ON p.oid = to_regprocedure(s.sig)""", (sigs,))
    functions = {sig: {"md5": m, "owner": o} for sig, m, o in cur.fetchall()}
    cur.execute("""SELECT c.relname, con.conname, md5(pg_get_constraintdef(con.oid))
                   FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid
                   JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'matrix_map' AND con.contype = 'c'""")
    cons = {f"{rel}.{name}": md5_ for rel, name, md5_ in cur.fetchall()}
    cur.execute("""SELECT c.relname, t.tgname, md5(pg_get_triggerdef(t.oid)), t.tgenabled::text
                   FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'matrix_map' AND NOT t.tgisinternal""")
    trig = {f"{rel}.{name}": [m, en] for rel, name, m, en in cur.fetchall()}
    cur.execute("""SELECT c.relrowsecurity, c.relforcerowsecurity,
                          (SELECT count(*) FROM pg_policy pol WHERE pol.polrelid = c.oid),
                          (SELECT coalesce(array_agg(coalesce(r.rolname, 'PUBLIC') || ':' || a.privilege_type
                                                     ORDER BY coalesce(r.rolname, 'PUBLIC') || ':' || a.privilege_type),
                                           ARRAY[]::text[])
                           FROM aclexplode(c.relacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
                           WHERE a.grantee <> c.relowner)
                   FROM pg_class c WHERE c.oid = to_regclass('matrix_map.source_positions')""")
    row = cur.fetchone()
    rls = None if row is None else {"rls": row[0], "force": row[1], "policies": row[2], "grants": list(row[3])}
    rpcs = {}
    for sig in COVERAGE_RPCS:
        cur.execute("""SELECT CASE WHEN to_regprocedure(%(f)s) IS NULL THEN NULL ELSE ARRAY[
                          has_function_privilege('authenticated', %(f)s, 'EXECUTE'),
                          has_function_privilege('anon', %(f)s, 'EXECUTE'),
                          has_function_privilege('service_role', %(f)s, 'EXECUTE')] END""", {"f": sig})
        rpcs[sig] = cur.fetchone()[0]
    cur.execute(MEMBER_HIDDEN_SUMMARY_SQL, {"p1": MEMBER_HIDDEN_PREDICATES[0], "p2": MEMBER_HIDDEN_PREDICATES[1]})
    mh = [list(r) for r in cur.fetchall()]
    return {"functions": functions, "member_hidden": mh,
            "constraints": {f"{t}.{n}": cons.get(f"{t}.{n}") for t, n in sorted(RETAINED_CONSTRAINT_DEF_MD5)},
            "triggers": {f"{t}.{n}": trig.get(f"{t}.{n}") for t, n in sorted(RETAINED_TRIGGER_DEF_MD5)},
            "source_positions_security": rls, "coverage_rpc_execute": rpcs}


def check_pins(live: dict) -> list[str]:
    """[] when every pin matches; else the problems (PIN_NOT_RECORDED for a value not yet recorded)."""
    out = []
    for sig, want in sorted(RETAINED_FUNCTION_DEF_MD5.items()):
        got = live["functions"].get(sig) or {}
        if want is None:
            out.append(f"PIN_NOT_RECORDED {sig}")
        elif got.get("md5") != want or got.get("owner") != "matrix_map_owner":
            out.append(f"PIN_MISMATCH {sig}")
    if not member_hidden_suppressed(live.get("member_hidden")):
        out.append(f"PIN_MISMATCH {MEMBER_HIDDEN_SUMMARY_NAME} (member-hidden suppression signature / md5 / predicates)")
    for (t, n), want in sorted(RETAINED_CONSTRAINT_DEF_MD5.items()):
        if want is None:
            out.append(f"PIN_NOT_RECORDED {t}.{n}")
        elif live["constraints"].get(f"{t}.{n}") != want:
            out.append(f"PIN_MISMATCH {t}.{n}")
    for (t, n), want in sorted(RETAINED_TRIGGER_DEF_MD5.items()):
        if (live.get("triggers") or {}).get(f"{t}.{n}") != [want, "O"]:
            out.append(f"PIN_MISMATCH trigger {t}.{n} (missing, disabled or changed)")
    sec = live.get("source_positions_security")
    if sec != {"rls": True, "force": True, "policies": 0, "grants": ["matrix_map_owner:SELECT"]}:
        out.append("PIN_MISMATCH matrix_map.source_positions RLS / grants")
    for sig in COVERAGE_RPCS:
        if (live.get("coverage_rpc_execute") or {}).get(sig) != [True, False, False]:
            out.append(f"PIN_MISMATCH {sig} must be executable by authenticated only")
    return out


def pins_audit_record(live: dict, problems: list) -> dict:
    """What the audit row records about the pins of the FINAL read before COMMIT (review r3 P2-1: derived from the live
    read, never a hard-coded literal; review G2 r4 P2-3(a): the final read, not the one under the locks): the verdict
    computed from check_pins' problems list, that list, and the sha256 of the canonical JSON of every live pinned value,
    so the audit trail shows exactly which definitions were checked."""
    return {"result": "MATCH" if not problems else "MISMATCH", "problems": list(problems),
            "live_pins_sha256": P.sha256_bytes(P.canonical_json(live))}


def final_pins(cur) -> dict:
    """Review G2 r4 P2-3(a): the FINAL pin read + check, inside the apply transaction after all data DML and the DRA
    content-hash read, immediately before the audit row and COMMIT. A mismatch raises (the caller rolls back; nothing is
    committed). Returns the audit pin record of THIS read.

    Residual (P2-3(c)): the table locks and the advisory locks cannot stop a privileged role that runs DDL (e.g. CREATE
    OR REPLACE FUNCTION on a pinned trigger / hash / coverage function) OUTSIDE the release protocol; such a change is
    not locked out, it is DETECTED by this re-read up to the last statement before COMMIT (a change committed after this
    read and before COMMIT is outside what any in-transaction check can see; the post-commit readback and the
    release's own pin checks are the next line). Inside the release protocol the migration applier and this loader are
    serialized by MIGRATION_APPLY_LOCK_KEY."""
    live = read_pins(cur)
    problems = check_pins(live)
    if problems:
        raise PlanError(f"preflight pins at the final check before COMMIT: {problems}")
    return pins_audit_record(live, problems)


OVERLAP_RECHECK_SCHEMA = "retained-overlap-recheck/v1"
OVERLAP_VOLATILE_KEYS = ("observed_at", "pg_snapshot")


def load_overlap_recheck(raw: bytes, manifest: dict) -> dict:
    if P.sha256_bytes(raw) != manifest["overlap_recheck"]["sha256"]:
        raise PlanError("overlap re-check file does not match manifest.overlap_recheck.sha256")
    doc = P.loads_strict(raw)
    if (not isinstance(doc, dict) or set(doc) != {"schema", "query", "params"} or doc["schema"] != OVERLAP_RECHECK_SCHEMA
            or not isinstance(doc["query"], str) or not doc["query"].strip() or not isinstance(doc["params"], dict)):
        raise PlanError(f"overlap re-check file must be {{schema: {OVERLAP_RECHECK_SCHEMA}, query, params}}")
    return doc


def substantive_sha256(result: dict) -> str:
    """Hash of the re-check result without its volatile keys (same rule as S8)."""
    clean = {k: v for k, v in result.items() if k not in OVERLAP_VOLATILE_KEYS}
    return hashlib.sha256(json.dumps(clean, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def overlap_recheck(cur, recheck: dict) -> str:
    """Re-run the pinned overlap query read-only (subquery in a read-only savepoint) and return its substantive hash."""
    cur.execute("SAVEPOINT retained_overlap_recheck")
    try:
        cur.execute("SET LOCAL transaction_read_only = on")
        cur.execute("SELECT q.r FROM (" + recheck["query"] + "\n) AS q(r)", recheck["params"])
        rows = cur.fetchall()
    finally:
        cur.execute("ROLLBACK TO SAVEPOINT retained_overlap_recheck")
        cur.execute("RELEASE SAVEPOINT retained_overlap_recheck")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], dict):
        raise PlanError("overlap re-check query must return exactly one JSON object")
    return substantive_sha256(rows[0][0])


# ------------------------------------------------------------------------------------------
# Replica-only rehearsal mode
# ------------------------------------------------------------------------------------------
# --rehearsal runs the real writer against a DISPOSABLE LOCAL REPLICA with a clearly-marked SYNTHETIC permission file.
# Guards 2 and 3 are each sufficient on their own to refuse production; guard 1 is defense in depth only (a loopback
# tunnel to another server passes it):
#   1. the DSN must be given explicitly (--dsn; DATABASE_URL is never used and an equal DSN is refused), every host and
#      hostaddr must be loopback, no hosted-provider marker may appear in it, and NO libpq PG* environment variable may
#      be set (PGHOSTADDR / PGSERVICE / PGSERVICEFILE / PGPASSFILE could redirect the connection; review r1 P3-1);
#   2. the server must NOT have auth.users (every hosted Supabase project has it; the replica bootstrap does not);
#   3. the server must hold public.retained_rehearsal_marker with the per-run random token from
#      RETAINED_REHEARSAL_TOKEN (created only by the rehearsal harness inside the replica).
# Only in rehearsal may the permission file come from a test-only root (--rehearsal-permission-root) instead of the
# manifest's Aquatic permission_root, and only a permission carrying REHEARSAL_PERMISSION_MARK is accepted there; outside
# rehearsal a permission carrying the mark is refused. Code identity is not verified in rehearsal (stated in the output
# and the audit row).
REHEARSAL_TOKEN_ENV = "RETAINED_REHEARSAL_TOKEN"
REHEARSAL_MARKER = "public.retained_rehearsal_marker"
REHEARSAL_PLACEHOLDER = "REHEARSAL-PLACEHOLDER-REPLICA-ONLY"
REHEARSAL_PERMISSION_MARK = "REHEARSAL-SYNTHETIC-PERMISSION-NOT-ISSUED-BY-AQUATIC"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
_HOSTED_MARKERS = ("supabase", "pooler", "amazonaws", "rds.", "azure", "cloud")


def rehearsal_check_env(environ=None) -> None:
    environ = os.environ if environ is None else environ
    pg = sorted(k for k in environ if k.upper().startswith("PG"))
    if pg:
        raise PlanError(f"rehearsal: libpq environment variables are set ({pg[:8]}); clear every PG* variable")


def rehearsal_check_dsn(dsn: "str | None", environ=None) -> None:
    environ = os.environ if environ is None else environ
    if not dsn or not dsn.strip():
        raise PlanError("rehearsal: an explicit local --dsn is required (DATABASE_URL is never used)")
    if environ.get("DATABASE_URL") and dsn.strip() == environ["DATABASE_URL"].strip():
        raise PlanError("rehearsal: the DSN equals DATABASE_URL; refused")
    low = dsn.lower()
    if any(m in low for m in _HOSTED_MARKERS):
        raise PlanError("rehearsal: the DSN names a hosted provider; refused")
    from psycopg2.extensions import parse_dsn
    try:
        params = parse_dsn(dsn)
    except Exception as exc:  # noqa: BLE001
        raise PlanError("rehearsal: the DSN does not parse") from exc
    hosts = [h.strip() for h in (params.get("host") or "").split(",")]
    if not hosts or any(h not in LOOPBACK_HOSTS for h in hosts):
        raise PlanError("rehearsal: every DSN host must be loopback (127.0.0.1, localhost, ::1)")
    addrs = [a.strip() for a in (params.get("hostaddr") or "").split(",") if a.strip()]
    if any(a not in ("127.0.0.1", "::1") for a in addrs):
        raise PlanError("rehearsal: hostaddr must be loopback")
    if "service" in params:
        raise PlanError("rehearsal: a service file indirection is refused")


def rehearsal_check_server(cur, token: "str | None") -> None:
    if not isinstance(token, str) or not P.HEX64.match(token):
        raise PlanError(f"rehearsal: {REHEARSAL_TOKEN_ENV} must be a 64-hex per-run token")
    cur.execute("SELECT to_regclass('auth.users') IS NOT NULL, to_regclass(%s) IS NOT NULL", (REHEARSAL_MARKER,))
    hosted, marker = cur.fetchone()
    if hosted:
        raise PlanError("rehearsal: the server has auth.users (a hosted Supabase database); refused")
    if not marker:
        raise PlanError(f"rehearsal: {REHEARSAL_MARKER} is absent (not a rehearsal replica); refused")
    cur.execute(f"SELECT count(*) FROM {REHEARSAL_MARKER} WHERE token = %s", (token,))
    if cur.fetchone()[0] != 1:
        raise PlanError("rehearsal: the replica marker does not carry this run's token; refused")


PERMISSION_SIDECAR_SUFFIX = ".sha256"
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_reparse(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _no_reparse_components(path: pathlib.Path) -> None:
    parts = path.parts
    cur = pathlib.Path(parts[0])
    for part in parts[1:]:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError as exc:
            raise PlanError(f"permission path component is not readable: {cur.name}") from exc
        if _is_reparse(st):
            raise PlanError(f"permission path component {cur.name} is a link or reparse point; refused")


def resolve_permission_root(manifest: dict, override: "str | os.PathLike | None", rehearsal: bool) -> pathlib.Path:
    """The folder permission files must sit in: the manifest's Aquatic permission_root, or (rehearsal ONLY) a test
    root. An override outside rehearsal is refused."""
    if override is not None:
        if not rehearsal:
            raise PlanError("a permission root override is accepted only in --rehearsal (replica-only mode)")
        return pathlib.Path(override)
    return pathlib.Path(manifest["permission_root"])


def load_permission_file(path: "str | os.PathLike", expected_sha256: "str | None", root: pathlib.Path) -> bytes:
    """Read the Aquatic permission file once, after checking: absolute canonical path (no '..', no link indirection)
    strictly inside `root`; no component from the drive down is a link or reparse point; a <file>.sha256 sidecar whose
    first token equals the file sha256; and the expected sha256 (from the owner's token) equals it too."""
    if not isinstance(expected_sha256, str) or not P.HEX64.match(expected_sha256):
        raise PlanError("--permission-sha256 must be the 64-hex sha256 named in the owner's token")
    p, r = pathlib.Path(path), pathlib.Path(root)
    if not p.is_absolute() or not r.is_absolute():
        raise PlanError("permission file and permission root must be absolute paths")
    if ".." in p.parts or ".." in r.parts:
        raise PlanError("permission path is not canonical ('..' component); refused")
    # Review r3 P3-4: the component walk runs on the file path AS GIVEN, before realpath, so a junction / symlink in any
    # of its components (including those it shares with the root) is refused here with its own message (reachable and
    # unit-tested). The realpath comparisons below stay as the second line: they also refuse indirections the walk does
    # not see (e.g. an 8.3 short name, or a link in a root the file path does not pass through), and they alone refuse
    # a link if this walk is ever lost (tested too).
    _no_reparse_components(p)
    rp, rr = os.path.realpath(p), os.path.realpath(r)
    if os.path.normcase(rp) != os.path.normcase(os.path.normpath(str(p))):
        raise PlanError("permission path is not canonical (relative parts or link indirection); refused")
    if os.path.normcase(rr) != os.path.normcase(os.path.normpath(str(r))):
        raise PlanError("permission root is not canonical (link indirection); refused")
    if not os.path.normcase(rp).startswith(os.path.normcase(rr).rstrip("\\/") + os.sep):
        raise PlanError("permission file is not inside the Aquatic permission root; refused")
    side = pathlib.Path(rp + PERMISSION_SIDECAR_SUFFIX)
    if not os.path.lexists(side):
        raise PlanError("permission sidecar <file>.sha256 is missing")
    _no_reparse_components(pathlib.Path(rp))
    _no_reparse_components(side)
    data = pathlib.Path(rp).read_bytes()
    sha = P.sha256_bytes(data)
    try:
        token = side.read_text(encoding="ascii").split()[0]
    except (OSError, IndexError, UnicodeDecodeError) as exc:
        raise PlanError("permission sidecar <file>.sha256 is missing or unreadable") from exc
    if token != sha:
        raise PlanError("permission sidecar sha256 does not equal the file")
    if expected_sha256 != sha:
        raise PlanError("permission file sha256 does not equal --permission-sha256 (the owner's token)")
    return data


def apply_plan(cur, plan: "P.Plan", manifest: dict, export_sha256: str, snapshot: "P.Snapshot",
               overlap_substantive: str, preflight: dict, rehearsal: bool = False,
               loader_git_sha: "str | None" = None, final_check=None) -> dict:
    """Executes inside the caller's open transaction. Caller commits only if this returns. `final_check(cur)` (the
    loader passes final_pins) runs after all data DML and the content-hash read and BEFORE the single audit row; its
    record becomes preflight.pins (review G2 r4 P2-3(a))."""
    if plan.write_refusals:
        raise PlanError(f"plan carries write-time refusals {sorted({w['code'] for w in plan.write_refusals})}")
    if plan.permission is None:
        raise PlanError("no permission in the plan; nothing written")
    if final_check is None:
        raise PlanError("apply_plan requires the final pin check before the audit row and COMMIT; nothing written")
    dra = plan.dra  # manifest identity + the permission's release-control refs
    cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
    if plan.create_dra:
        cur.execute("""INSERT INTO matrix_map.dras (id, bnrrm_doc_id, title, citation, site_id, public,
                         release_control_ref, consumer_hold_ref, statistics_mode, release_caveat)
                       VALUES (%s, NULL, %s, %s, %s, false, %s, %s, 'S3', %s) ON CONFLICT (id) DO NOTHING""",
                    (dra["id"], dra["title"], dra["citation"], str(dra["site_id"]),
                     dra["release_control_ref"], dra["consumer_hold_ref"], dra["release_caveat"]))
        if cur.rowcount != 1:
            raise PlanError("DRA insert did not create exactly one row (concurrent creation?)")
    station_ids: dict[str, str] = {}
    for s in plan.samples:
        cols = ("station_id, display_name, coordinate_quality_tier, coordinate_source, coordinate_state, classification, "
                "classification_source, classification_rationale, classification_confidence, source_dra_id, public, "
                "source_station_key, source_site_id, notes")
        vals = (s["station_id"], s["display_name"], s["coordinate_quality_tier"], s["coordinate_source"],
                s["coordinate_state"], s["classification"], s["classification_source"], s["classification_rationale"],
                s["classification_confidence"], s["source_dra_id"], s["source_station_key"], s["source_site_id"],
                s["notes"])
        if s["coordinate_state"] == "located":
            cur.execute(f"""INSERT INTO matrix_map.samples (bnrrm_station_id, geometry, {cols})
                            VALUES (NULL, ST_SetSRID(ST_MakePoint(%s::float8, %s::float8), 4326)::geography,
                                    %s, %s, %s, %s, 'located', %s, %s, %s, %s, %s, false, %s, %s, %s)
                            RETURNING id::text""",
                        (s["longitude"], s["latitude"], *vals[:4], *vals[5:10], *vals[10:]))
        else:
            cur.execute(f"""INSERT INTO matrix_map.samples (bnrrm_station_id, geometry, {cols})
                            VALUES (NULL, NULL, %s, %s, NULL, %s, 'unlocated', %s, %s, %s, %s, %s, false, %s, %s, %s)
                            RETURNING id::text""",
                        (*vals[:2], vals[3], *vals[5:10], *vals[10:]))
        station_ids[s["source_station_key"]] = cur.fetchone()[0]
    needed = {e["source_station_key"] for e in plan.events} - set(station_ids)
    if needed:
        cur.execute("SELECT source_station_key, id::text FROM matrix_map.samples WHERE source_station_key = ANY(%s)",
                    (sorted(needed),))
        station_ids.update(dict(cur.fetchall()))
    event_ids: dict[str, str] = {}
    for e in plan.events:
        cur.execute("""INSERT INTO matrix_map.sample_events (sample_id, event_date, date_precision, depth_min_m,
                         depth_max_m, notes, source_event_key)
                       VALUES (%s, %s, 'exact', %s, %s, %s, %s) RETURNING id::text""",
                    (station_ids[e["source_station_key"]], e["event_date"], e["depth_min_m"], e["depth_max_m"],
                     e["notes"], e["source_event_key"]))
        event_ids[e["source_event_key"]] = cur.fetchone()[0]
    needed = ({m["source_event_key"] for m in plan.measurements} | {p["source_event_key"] for p in plan.positions}
              | {p["source_event_key"] for p in plan.positions_update}) - set(event_ids)
    if needed:
        cur.execute("SELECT source_event_key, id::text FROM matrix_map.sample_events WHERE source_event_key = ANY(%s)",
                    (sorted(needed),))
        event_ids.update(dict(cur.fetchall()))
    measurement_ids: dict[str, str] = {}
    for m in plan.measurements:
        cur.execute("""INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit, raw_value,
                         raw_unit, detection_limit, qualifier, censored, notes, source_occurrence_id, source_origin,
                         source_adjudication_ref, release_disposition_ref)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text""",
                    (event_ids[m["source_event_key"]], snapshot.substances[m["substance_key"]], m["medium"], m["value"],
                     m["unit"], m["raw_value"], m["raw_unit"], m["detection_limit"], m["qualifier"], m["censored"],
                     m["notes"], m["source_occurrence_id"], m["source_origin"], m["source_adjudication_ref"],
                     m["release_disposition_ref"]))
        measurement_ids[m["source_occurrence_id"]] = cur.fetchone()[0]
    for p in plan.positions:
        occ = p["source_occurrence_id"]
        mid = None
        if p["position_kind"] == "MEASURED":
            mid = measurement_ids.get(occ) or snapshot.existing_occurrences[occ]["measurement_id"]
        cur.execute("""INSERT INTO matrix_map.source_positions (source_occurrence_id, sample_event_id, position_kind,
                         measurement_id, source_table_id, source_table_label, source_analyte_id, printed_analyte,
                         substance_id, printed_text, printed_threshold, printed_unit, source_origin,
                         source_adjudication_ref, release_disposition_ref, interpretation_ref, source_position,
                         original_line_sha256, notes)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)""",
                    (occ, event_ids[p["source_event_key"]], p["position_kind"], mid, p["source_table_id"],
                     p["source_table_label"], p["source_analyte_id"], p["printed_analyte"],
                     snapshot.substances[p["substance_key"]] if p["substance_key"] else None, p["printed_text"],
                     p["printed_threshold"], p["printed_unit"], p["source_origin"], p["source_adjudication_ref"],
                     p["release_disposition_ref"], p["interpretation_ref"], json.dumps(p["source_position"]),
                     p["original_line_sha256"], p["notes"]))
    for p in plan.positions_update:
        occ = p["source_occurrence_id"]
        cur.execute("""UPDATE matrix_map.source_positions
                          SET position_kind = 'MEASURED', measurement_id = %s, substance_id = %s, printed_threshold = NULL,
                              source_origin = %s, source_adjudication_ref = %s, release_disposition_ref = %s,
                              interpretation_ref = %s, notes = %s
                        WHERE source_occurrence_id = %s AND position_kind = 'PRINTED_LESS_THAN'""",
                    (measurement_ids[occ], snapshot.substances[p["substance_key"]], p["source_origin"],
                     p["source_adjudication_ref"], p["release_disposition_ref"], p["interpretation_ref"], p["notes"], occ))
        if cur.rowcount != 1:
            raise PlanError(f"lifecycle correction of {occ} did not update exactly one PRINTED_LESS_THAN position")
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra["id"],))
    content = cur.fetchone()[0]
    preflight = {**preflight, "pins": final_check(cur)}  # after every data write and read; before the audit row
    counts = plan.counts()
    affected = (counts["samples_insert"] + counts["events_insert"] + counts["measurements_insert"]
                + counts["positions_insert"] + counts["positions_update"] + int(plan.create_dra))
    summary = {"manifest_sha256": P.manifest_sha256(manifest), "interchange_sha256": export_sha256,
               "aquatic_evidence_sha256": manifest["aquatic_evidence_sha256"],
               "permission": plan.permission, "candidate_plan_sha256": plan.candidate_plan_sha256,
               "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"],
               "overlap_recheck_sha256": manifest["overlap_recheck"]["sha256"],
               "overlap_recheck_substantive_sha256": overlap_substantive,
               "location_binding_proposal_sha256": (manifest.get("location_binding") or {}).get("sha256"),
               "operation_key": plan.operation_key, "plan_sha256": plan.sha256(), "counts": counts,
               "loader_git_sha": loader_git_sha, "catalog_mapping": manifest.get("catalog_mapping"),
               "dra_id": dra["id"], "dra_content_sha256": content, "preflight": preflight}
    note = "retained-cohort admin-only staging load"
    if rehearsal:
        summary["rehearsal"] = REHEARSAL_PLACEHOLDER
        note += f" ({REHEARSAL_PLACEHOLDER}: synthetic permission, code identity not verified)"
    cur.execute("""INSERT INTO matrix_map.service_role_audit (rpc_name, invoked_by_role, args_summary, affected_rows, notes)
                   VALUES (%s, current_user, %s::jsonb, %s, %s)""",
                (RPC_NAME, json.dumps(summary, sort_keys=True), affected, note))
    cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
    return summary


def _plan(export, export_sha, manifest, snap, overlap_raw, binding_raw, permission_raw=None):
    return P.build_plan(export, export_sha, manifest, snap, overlap_raw=overlap_raw, binding_raw=binding_raw,
                        permission_raw=permission_raw)


def _permission_mark_check(permission_raw: "bytes | None", rehearsal: bool) -> None:
    """Rehearsal accepts only a synthetic permission (mark leading the parsed response_id AND issuer); outside rehearsal a
    permission whose parsed response_id or issuer carries the mark (in any JSON spelling), or whose raw bytes carry it,
    is refused (review r2 P3-5: a raw substring test alone misses a JSON-escaped mark)."""
    if permission_raw is None:
        return
    try:
        doc = P.loads_strict(permission_raw)
    except Exception as exc:  # noqa: BLE001
        raise PlanError("permission file is not strict JSON") from exc
    fields = [doc.get(k) if isinstance(doc, dict) else None for k in ("response_id", "issuer")]
    texts = [f for f in fields if isinstance(f, str)]
    if rehearsal:
        if len(texts) != 2 or not all(t.startswith(REHEARSAL_PERMISSION_MARK) for t in texts):
            raise PlanError(f"rehearsal accepts only a synthetic permission whose response_id and issuer start with "
                            f"{REHEARSAL_PERMISSION_MARK}")
        return
    marked = (any(REHEARSAL_PERMISSION_MARK in t for t in texts)
              or REHEARSAL_PERMISSION_MARK.encode("ascii") in permission_raw)
    if marked:
        raise PlanError("a synthetic rehearsal permission is refused outside --rehearsal")


def run(conn, export: dict, export_sha256: str, manifest: dict, *, overlap_raw: bytes, binding_raw: "bytes | None",
        recheck_raw: "bytes | None", permission_path: "str | os.PathLike | None" = None,
        permission_sha256: "str | None" = None, permission_root_override: "str | os.PathLike | None" = None,
        loader_git_sha: "str | None" = None, apply: bool = False, approved_plan_sha256: "str | None" = None,
        rehearsal: bool = False, rehearsal_token: "str | None" = None) -> dict:
    """The library entry point. The permission is taken ONLY as a file path plus its expected sha256 and goes through
    the same custody checks as the CLI (review r2 P3-6): root from the manifest (a test root only in rehearsal),
    canonical path inside it, no reparse point, sidecar, expected sha256."""
    ns = export["source_document"]["sha256"]
    if conn.autocommit:
        raise PlanError("the loader needs a transactional connection (autocommit off); nothing read or written")
    permission_raw = None
    if permission_path is not None:
        root = resolve_permission_root(manifest, permission_root_override, rehearsal)
        permission_raw = load_permission_file(permission_path, permission_sha256, root)
    elif permission_sha256 is not None or permission_root_override is not None:
        raise PlanError("a permission sha256 or root was given without a permission file")
    _permission_mark_check(permission_raw, rehearsal)
    if rehearsal:
        with conn.cursor() as cur:  # guard 2 + 3 before any other read
            rehearsal_check_server(cur, rehearsal_token)
        conn.rollback()
    if not apply:
        extra = []
        if rehearsal:
            pass
        elif loader_git_sha:
            verify_code_identity(loader_git_sha)
        else:
            extra.append({"code": "LOADER_CODE_NOT_PINNED", "detail": "no --loader-git-sha (required for apply)"})
        recheck = load_overlap_recheck(recheck_raw, manifest) if recheck_raw is not None else None
        conn.set_session(readonly=True)
        try:
            with conn.cursor() as cur:
                pins = read_pins(cur)
                problems = check_pins(pins)
                if recheck is None:
                    extra.append({"code": "OVERLAP_RECHECK_NOT_RUN", "detail": "no --overlap-recheck file given"})
                else:
                    got = overlap_recheck(cur, recheck)
                    if got != manifest["overlap_recheck"]["substantive_sha256"]:
                        extra.append({"code": "OVERLAP_RECHECK_MISMATCH",
                                      "detail": f"live {got[:16]} != pinned {manifest['overlap_recheck']['substantive_sha256'][:16]}"})
                snap = read_snapshot(cur, manifest, ns)
                plan = _plan(export, export_sha256, manifest, snap, overlap_raw, binding_raw, permission_raw)
        finally:
            conn.rollback()
            conn.set_session(readonly=False)
        if problems:
            extra.append({"code": "PREFLIGHT_PINS", "detail": problems})
        return {"mode": "dry-run", "rehearsal": rehearsal, "plan_sha256": plan.sha256(),
                "candidate_plan_sha256": plan.candidate_plan_sha256, "permission": plan.permission,
                "counts": plan.counts(), "write_refusals": plan.write_refusals + extra,
                "preflight": {"pins": pins, "problems": problems}, "snapshot_facts": snap.facts, "plan": plan.to_json()}
    if not approved_plan_sha256:
        raise PlanError("--apply requires --approved-plan-sha256")
    if permission_raw is None:
        raise PlanError("apply requires the Aquatic permission file (--permission, --permission-sha256)")
    if not rehearsal:
        if not loader_git_sha:
            raise PlanError("apply requires --loader-git-sha (reviewed code pin)")
        verify_code_identity(loader_git_sha)
    if recheck_raw is None:
        raise PlanError("apply requires the pinned overlap re-check file")
    recheck = load_overlap_recheck(recheck_raw, manifest)
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cur.execute("SET LOCAL lock_timeout = '10s'")
            cur.execute("SET LOCAL statement_timeout = '300s'")
            if rehearsal:
                rehearsal_check_server(cur, rehearsal_token)
            problems = check_pins(read_pins(cur))  # before any lock: a mismatch never blocks other writers
            if problems:
                raise PlanError(f"preflight pins: {problems}")
            cur.execute(MIGRATION_LOCK_SQL)  # review G2 r4 P2-3(b): never concurrent with a migration apply/rollback
            cur.execute(LOCK_SQL, (manifest["dra"]["id"],))
            for table in APPLY_LOCK_TABLES:
                cur.execute(f"LOCK TABLE matrix_map.{table} IN SHARE ROW EXCLUSIVE MODE")
            cur.execute("SELECT 1 FROM matrix_map.dras WHERE id = %s FOR UPDATE", (manifest["dra"]["id"],))
            pins = read_pins(cur)
            problems = check_pins(pins)
            if problems:
                raise PlanError(f"preflight pins under the locks: {problems}")
            pins_under_locks_sha256 = P.sha256_bytes(P.canonical_json(pins))
            ovl = overlap_recheck(cur, recheck)
            if ovl != manifest["overlap_recheck"]["substantive_sha256"]:
                raise PlanError("live overlap result differs from the dispositioned one; nothing written")
            snap = read_snapshot(cur, manifest, ns, lock=True)
            plan = _plan(export, export_sha256, manifest, snap, overlap_raw, binding_raw, permission_raw)
            if plan.write_refusals:
                raise PlanError(f"write-time refusals: {sorted({w['code'] for w in plan.write_refusals})}; nothing written")
            if plan.sha256() != approved_plan_sha256:
                raise PlanError(f"live plan {plan.sha256()} != approved {approved_plan_sha256}; nothing written")
            summary = apply_plan(cur, plan, manifest, export_sha256, snap, ovl,
                                 {"pins_under_locks_sha256": pins_under_locks_sha256,
                                  "server_version": snap.facts.get("server_version"),
                                  "code_identity": "NOT_VERIFIED_REHEARSAL" if rehearsal else "MATCH"},
                                 rehearsal=rehearsal, loader_git_sha=loader_git_sha,
                                 final_check=final_pins)  # review G2 r4 P2-3(a): pins = the FINAL read's record
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            after = _plan(export, export_sha256, manifest, read_snapshot(cur, manifest, ns), overlap_raw, binding_raw,
                          permission_raw)
            cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (manifest["dra"]["id"],))
            content_after = cur.fetchone()[0]
    except Exception as exc:
        raise PostCommitReadbackError(f"data COMMITTED; readback could not complete: {exc}") from exc
    finally:
        conn.rollback()
        conn.set_session(readonly=False)
    c, s = after.counts(), summary["counts"]
    ok = (c["samples_insert"] == 0 and c["events_insert"] == 0 and c["measurements_insert"] == 0 and not c["create_dra"]
          and c["pre_existing_matched"] == s["measurements_insert"] + s["pre_existing_matched"]
          and c["positions_insert"] == 0 and c["positions_update"] == 0
          and c["positions_matched"] == s["positions_insert"] + s["positions_matched"] + s["positions_update"]
          and content_after == summary["dra_content_sha256"]
          and after.write_refusals == [])  # review Leg1a G2 r5 P3-1: a post-commit refusal (e.g. visibility) is a STOP
    if not ok:
        raise PostCommitReadbackError(f"data COMMITTED; readback mismatch: {c}; write_refusals after COMMIT: "
                                      f"{sorted({w['code'] for w in after.write_refusals})}")
    return {"mode": "apply", "rehearsal": rehearsal, **summary, "readback": {"ok": True, "replay_counts": c}}


# Code identity: the two runtime modules here AND the S8 planner they import by path.
RUNTIME_MODULES = ((".", "retained_aquatic_load.py"), (".", "retained_load_plan.py"), ("../s8", "s8_load_plan.py"))


def _git(args: list[str], cwd: pathlib.Path) -> str:
    exe = shutil.which("git")
    if not exe:
        raise PlanError("git not found: loader code identity cannot be verified")
    exe_path = pathlib.Path(exe).resolve()
    if exe_path.parent in (pathlib.Path.cwd().resolve(), LOADER_DIR):
        raise PlanError("refusing a git executable from the working or loader directory")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    r = subprocess.run([str(exe_path), "--no-replace-objects", "-C", str(cwd), *args], capture_output=True, text=True,
                       timeout=60, env=env)
    if r.returncode != 0:
        raise PlanError(f"git {args[0]} failed: loader code identity cannot be verified")
    return r.stdout.strip()


def verify_code_identity(loader_git_sha: str, *, git=_git, loader_dir: pathlib.Path = LOADER_DIR,
                         listdir=os.listdir) -> None:
    """Fail closed unless every runtime module (including the S8 planner imported by path) is byte-identical to the
    pinned commit (blob ids computed in-process from the raw bytes) and the loader directory holds no entry absent
    from that commit (an untracked module could shadow an import)."""
    if git(["rev-parse", "--verify", f"{loader_git_sha}^{{commit}}"], loader_dir) != loader_git_sha:
        raise PlanError("manifest.loader_git_sha does not resolve to that exact commit")
    prefix = git(["rev-parse", "--show-prefix"], loader_dir)
    base = prefix.rstrip("/")
    for rel, mod in RUNTIME_MODULES:
        repo_path = posixpath.normpath(f"{base}/{rel}/{mod}")
        pinned = git(["rev-parse", f"{loader_git_sha}:{repo_path}"], loader_dir)
        data = (loader_dir / rel / mod).resolve().read_bytes()
        live = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        if pinned != live:
            raise PlanError(f"{rel}/{mod} differs from the reviewed commit {loader_git_sha[:12]}: stale loader pin")
    tracked = set(git(["ls-tree", "--full-tree", "--name-only", "-z", f"{loader_git_sha}:{prefix}"],
                      loader_dir).split("\0")) - {""}
    extra = sorted(e for e in listdir(loader_dir) if e != "__pycache__" and e not in tracked)
    if extra:
        raise PlanError(f"loader directory holds entries not in the reviewed commit: {extra[:5]}")


def _jsonable(v):
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, set):
        return sorted(v)
    return v


def _read_inputs(args) -> tuple:
    raw = args.export.read_bytes()
    export = P.loads_strict(raw)
    man_raw = args.manifest.read_bytes()
    manifest = P.loads_strict(man_raw)
    if man_raw != P.canonical_json(manifest) + b"\n":
        raise PlanError("manifest file is not in canonical form (sorted keys, compact, ASCII, one LF): its sha256 must "
                        "be the pin Aquatic names")
    P.validate_manifest(manifest)
    P.validate_export(export)
    P.validate_cross(export, manifest)
    overlap_raw = args.overlap_list.read_bytes()
    binding_raw = args.location_binding.read_bytes() if args.location_binding is not None else None
    overlap = P.validate_overlap_list(export, manifest, overlap_raw)
    binding = P.location_binding_proposal(export, manifest, binding_raw)
    return raw, export, manifest, overlap_raw, binding_raw, overlap, binding


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--export", required=True, type=pathlib.Path)
    ap.add_argument("--manifest", required=True, type=pathlib.Path)
    ap.add_argument("--overlap-list", required=True, type=pathlib.Path, help="the MANDATORY hash-pinned overlap list")
    ap.add_argument("--location-binding", type=pathlib.Path, help="form (b) binding PROPOSAL pinned by the manifest")
    ap.add_argument("--overlap-recheck", type=pathlib.Path, help="overlap re-check query file pinned by the manifest")
    ap.add_argument("--permission", type=pathlib.Path, help="Aquatic permission file (aquatic-retained-load-permission-v1)")
    ap.add_argument("--permission-sha256", help="the permission file sha256 named in the owner's token")
    ap.add_argument("--rehearsal-permission-root", type=pathlib.Path,
                    help="REHEARSAL ONLY: test root for a synthetic permission (refused without --rehearsal)")
    ap.add_argument("--loader-git-sha", help="reviewed commit of this loader (required for apply)")
    ap.add_argument("--mode", choices=["validate", "render-snapshot-sql", "plan-offline", "pins", "dry-run"],
                    default="dry-run")
    ap.add_argument("--snapshot-json", type=pathlib.Path, help="plan-offline: recorded SNAPSHOT_SQL result object")
    ap.add_argument("--apply", action="store_true", help="WRITE. Requires the owner gate and --approved-plan-sha256.")
    ap.add_argument("--approved-plan-sha256")
    ap.add_argument("--dsn", help="LOCAL replica DSN for tests; production uses DATABASE_URL")
    ap.add_argument("--rehearsal", action="store_true",
                    help="REPLICA ONLY: synthetic permission; needs --dsn on loopback, no PG* env, no auth.users and the "
                         "marker token")
    ap.add_argument("--plan-out", type=pathlib.Path)
    args = ap.parse_args(argv)
    if args.apply and args.mode != "dry-run":
        print("--apply cannot be combined with an offline mode", file=sys.stderr)
        return 2
    raw, export, manifest, overlap_raw, binding_raw, overlap, binding = _read_inputs(args)
    export_sha = P.sha256_bytes(raw)
    ns = export["source_document"]["sha256"]
    root = resolve_permission_root(manifest, args.rehearsal_permission_root, args.rehearsal)  # override: rehearsal only
    permission_raw = None
    if args.permission is not None:
        permission_raw = load_permission_file(args.permission, args.permission_sha256, root)
        _permission_mark_check(permission_raw, args.rehearsal)
    elif args.permission_sha256 is not None:
        raise PlanError("--permission-sha256 without --permission")
    if args.mode == "validate":
        deferrals, held = P._event_deferrals(export), P._held_events(export, overlap)
        kinds: dict = {}
        for r in export["records"]:
            k = P.kind_of(r, manifest, deferrals, held)
            name = k[0] if k[2] is None else f"{k[0]}:{k[2]}"
            kinds[name] = kinds.get(name, 0) + 1
        ok = manifest["export_sha256"] == export_sha
        print(json.dumps({"mode": "validate", "export_sha256": export_sha, "export_sha_matches_manifest": ok,
                          "kinds": dict(sorted(kinds.items())), "proposed_holds": len(overlap["proposed_hold"]),
                          "binding_proposal_stations": len(binding["stations"])}))
        return 0 if ok else 2
    if args.mode == "render-snapshot-sql":
        print(render_snapshot_sql(snapshot_params(manifest, ns)))
        return 0
    if args.mode == "plan-offline":
        if args.snapshot_json is None:
            print("--snapshot-json is required for plan-offline", file=sys.stderr)
            return 2
        snap = snapshot_from_dict(P.loads_strict(args.snapshot_json.read_bytes()), manifest)
        plan = _plan(export, export_sha, manifest, snap, overlap_raw, binding_raw, permission_raw)
        if args.plan_out:
            args.plan_out.write_bytes(P.canonical_json(plan.to_json()))
        print(json.dumps({"mode": "plan-offline", "plan_sha256": plan.sha256(),
                          "candidate_plan_sha256": plan.candidate_plan_sha256, "counts": plan.counts(),
                          "write_refusals": plan.write_refusals}, sort_keys=True))
        return 0
    if args.rehearsal:
        if args.mode not in ("dry-run",):
            print("--rehearsal works only with the dry-run mode (and --apply)", file=sys.stderr)
            return 2
        rehearsal_check_env()  # guard 1, before any connection
        rehearsal_check_dsn(args.dsn)
    elif args.apply:
        if not args.loader_git_sha:
            raise PlanError("apply requires --loader-git-sha (reviewed code pin)")
        verify_code_identity(args.loader_git_sha)  # review r1 P3-7: before reading any credential or connecting
    dsn = args.dsn if args.rehearsal else (args.dsn or os.environ.get("DATABASE_URL"))
    if not dsn:
        print("DATABASE_URL is not set (credentials are never read from files by this loader)", file=sys.stderr)
        return 2
    recheck_raw = args.overlap_recheck.read_bytes() if args.overlap_recheck is not None else None
    if recheck_raw is not None:
        load_overlap_recheck(recheck_raw, manifest)  # refuse a wrong file before connecting
    import psycopg2  # local import: offline modes need no driver
    conn = psycopg2.connect(dsn)
    try:
        if args.mode == "pins":
            conn.set_session(readonly=True)
            try:
                with conn.cursor() as cur:
                    out = {"mode": "pins", **read_pins(cur)}
            finally:
                conn.rollback()
        else:
            out = run(conn, export, export_sha, manifest, overlap_raw=overlap_raw, binding_raw=binding_raw,
                      recheck_raw=recheck_raw, permission_path=args.permission,
                      permission_sha256=args.permission_sha256,
                      permission_root_override=args.rehearsal_permission_root, loader_git_sha=args.loader_git_sha,
                      apply=args.apply, approved_plan_sha256=args.approved_plan_sha256, rehearsal=args.rehearsal,
                      rehearsal_token=os.environ.get(REHEARSAL_TOKEN_ENV))
    finally:
        conn.close()
    if args.plan_out and "plan" in out:
        args.plan_out.write_bytes(P.canonical_json(out["plan"]))
    print(json.dumps({k: v for k, v in out.items() if k != "plan"}, sort_keys=True, default=_jsonable))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PostCommitReadbackError as exc:
        print(f"COMMITTED, READBACK FAILED -- STOP and report to the owner: {exc}", file=sys.stderr)
        sys.exit(4)
    except PlanError as exc:
        print(f"REFUSED (nothing written): {exc}", file=sys.stderr)
        sys.exit(3)
    except Exception as exc:  # noqa: BLE001
        if getattr(exc, "pgcode", None) in LOCK_REFUSAL_SQLSTATES:
            first = (str(exc).strip().splitlines() or [""])[0][:200]
            print(f"REFUSED (nothing written; SQLSTATE {exc.pgcode} {LOCK_REFUSAL_SQLSTATES[exc.pgcode]}: {first})",
                  file=sys.stderr)
            sys.exit(3)
        raise
