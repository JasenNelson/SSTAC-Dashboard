"""S8 Aquatic R2 loader for matrix_map (plan r29b, owner-approved S8 ADMIN-ONLY STAGING path).

Modes
  validate  offline: schema/invariants of export + manifest only (no database).
  dry-run   DEFAULT with a database: READ ONLY transaction; prints the plan, its SHA256 and counts.
            Refuses when the interchange does not grant load permission (never planned around).
  dry-run and apply first verify manifest.loader_git_sha (code identity) before any database read.
  dry-run and apply require --overlap-recheck: the query file pinned by
            manifest.overlap_recheck_sha256. It is re-run (read-only savepoint) and its result must
            hash to manifest.overlap_substantive_sha256.
  apply     ONLY with --apply --approved-plan-sha256 <sha>: one transaction that takes the per-DRA
            advisory lock, then (N1 10.4) LOCKs dras, samples, sample_events, substances, measurements and
            source_positions IN SHARE ROW EXCLUSIVE MODE (this order), then the DRA row FOR UPDATE, re-runs
            the pinned overlap query, re-reads the snapshot, rebuilds the plan and refuses unless its SHA256
            equals the approved one, then inserts DRA (if new), samples, events, measurements, source
            positions (and the PRINTED_LESS_THAN -> MEASURED corrections), runs SET CONSTRAINTS ALL IMMEDIATE,
            hashes the DRA content and writes one service_role_audit row (rpc_name 's8_aquatic_load'); any
            failure rolls back everything. Lock timeout (55P03) and deadlock (40P01) are refusals.
            While the load runs, other matrix_map writers (flip_dra_public on any DRA, catalog writes, the
            BN-RRM ETL) wait until it commits or refuses. Deadlocks: a writer that takes the same tables in
            another order inside one transaction (e.g. FK order, substances before dras) can form a cycle with
            the loader; PostgreSQL then aborts ONE side with 40P01. If the loader is the victim it refuses and
            writes nothing (retry later); if the other writer is the victim it is rolled back and must retry.
            Usually the other writers simply wait; a 40P01 abort is rare. The contract 10.4 order is kept.

N1 (coverage contract r14): the loader requires matrix_map.source_positions (migration 20261214120000).
If the table is absent it REFUSES (fail closed) instead of planning without positions: after that
migration every S8 measurement in a release-controlled DRA needs its MEASURED position at commit, and a
pre-migration load without positions would only create backfill work. FIRST (before the advisory lock,
the table locks and the overlap re-check, in dry-run and apply) it verifies the md5 pins of the N1
functions, the N1 triggers, FORCE RLS and the grants of source_positions and of the coverage RPC and the
two replaced functions; a mismatch refuses without taking any lock. The pins are verified again inside
the snapshot read (under the locks in apply). Dry-run and apply output a "preflight" object (server_version,
server_version_num, n1_pin_check MATCH and the pinned object counts): the first dry-run after the migration
is the recorded, read-only live pin verification.

Release gate (dry-run and apply): every database run states exactly one expected starting state of the target DRA,
--expected-dra-content-sha256 <hex> (an existing DRA whose dra_release_content_sha256 must equal it: extension) or
--expected-dra-absent (no DRA row: initial creation); omission, both, a malformed hash or disagreement with the live
state or with the plan's create_dra refuses. One read-only statement, after the N1 pins in dry-run and, in apply,
after the advisory lock, the six table locks and the DRA row lock (so after every lock wait, before any insert, held
to COMMIT), proves that the running role reads the gate's relations unfiltered (SELECT privilege, row security not
active), pins the registration serializer (function and its enabled BEFORE INSERT trigger on
dra_release_registrations, session_replication_role = origin), requires zero open release registrations for the DRA
and compares the DRA's existence and content with the expectation. Registration INSERTs take the same per-DRA
advisory lock (and, for an existing DRA, their foreign-key check also waits on the loader's DRA row lock), so one
committed before the load is seen here and one started during it waits for COMMIT. Apply also runs the gate once
before the advisory, table and row locks (it takes only the ACCESS SHARE locks of its reads), so a drift refuses
without blocking other writers. Dry-run reports the same checks without
lock protection; apply records them in the audit row. The post-commit readback checks the new state (the audited
content), never the old expected hash. Boundary (disclosed): the gate does not lock dra_release_registrations,
private_data_grants or service_role_audit against DDL; a privileged administrator who disables the serializer or
changes privileges / row security while a load is in flight is outside this control (as for the N1 pins).

Location correction: a manifest may pin an Aquatic location-evidence
correction (manifest.location_correction {sha256, ref}); then --location-correction <file> is required, is hash-bound
and validated offline before any database read, and the stations it binds are expected in the corrected (located,
approximate site-centroid) state. The loader never writes that state: it inserts stations 'unlocated' only and refuses
a bound station that is absent. Without the pin a correction file is refused.

Apply is a Supabase/provider write: it requires the CLAUDE.md rule-2 gate (exact plan bytes +
SHA256, /codex-review GREEN, explicit owner approval of that exact write). Credentials come only
from the DATABASE_URL environment variable (or --dsn for a LOCAL replica); they are never printed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from s8_load_plan import (  # noqa: E402
    COVERAGE_REFS, KINDS, Plan, PlanError, Snapshot, build_plan, canonical_json, kind_of, location_expectations,
    loads_strict, sha256_bytes, unbound_mapped_occurrences, unused_bindings, validate_bindings, validate_export,
    validate_manifest)

RPC_NAME = "s8_aquatic_load"


class PostCommitReadbackError(RuntimeError):
    """The load COMMITTED but the post-commit readback failed or mismatched: STOP and report."""


# md5 of pg_get_functiondef for each REVIEWED definition of matrix_map.fetch_samples_with_hidden_summary, keyed by its
# exact signature. Pinning the whole definition, not substrings, means a later edit that keeps the predicate text only
# in a comment or another branch fails closed (luna M2 P2). Exactly one overload must exist and it must be one of these
# pairs; anything else (an unknown signature or definition, both overloads at once, none) fails closed.
#   (jsonb)          = migration 20261208120000 SECTION 7 (S8_MEMBER_HIDDEN_SUMMARY_SUPPRESSION_V3), live today.
#   (jsonb, boolean) = migration 20261219120000_matrix_map_hide_empty_samples.sql (group 4a, not yet applied), which
#                      keeps both release-control predicates verbatim; measured on the local replica (fixture copy).
# Any further reviewed change to this function must add its pair here and in the retained loader (a unit test keeps
# the two equal) together with a replica test.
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

# N1 10.4: after the advisory lock and before the DRA row lock, in THIS order. Every table the overlap re-check
# and the snapshot read is serialized until COMMIT; SHARE ROW EXCLUSIVE is self-exclusive and blocks concurrent
# INSERT/UPDATE/DELETE, while plain reads continue. Deadlock behaviour (kept order, disclosed): other writers
# normally wait; one that locks these tables in another order in one transaction can, rarely, deadlock with the
# loader and PostgreSQL aborts one side with 40P01 -- the other writer then rolls back and must retry, or the
# loader refuses (rolled back, nothing written).
APPLY_LOCK_TABLES = ("dras", "samples", "sample_events", "substances", "measurements", "source_positions")

N1_TABLE_ABSENT = ("matrix_map.source_positions does not exist: the N1 migration 20261214120000 is not applied. "
                   "This loader writes a MEASURED source position for every S8 measurement and refuses to run "
                   "without the table (fail closed); nothing was read or written")

# N1 pins (read-only, before planning; refuse on mismatch). md5 of pg_get_functiondef for every function the
# N1 contract relies on, exactly as supabase/migrations/20261214120000_matrix_map_s8_source_positions.sql
# defines it (enforce_release_controlled_content_write as M defines it), computed on the local replica.
# Any reviewed change to those definitions must update these pins and the replica pin test.
N1_FUNCTION_DEF_MD5 = {
    "matrix_map.dra_release_content_sha256(uuid)": "0e33959ff837b80b9ea668991f35b744",
    "matrix_map.fetch_coverage_with_release_state(uuid[],text[],text[],integer,integer)": "45245baf0a68100d91e2b2bf66840e32",
    "matrix_map.enforce_source_position_linkage()": "7c582bfa3d17d5b9d4d2c3d44470d80c",
    "matrix_map.enforce_measurement_source_position()": "af0b07f9dd17461e6212fde4e1dd7626",
    "matrix_map.refuse_source_position_delete()": "fc30d3c5db4514285bc05946778409b5",
    "matrix_map.refuse_reparent_with_source_positions()": "7ee8624a127f96a72b1fd8bd5e055c0d",
    "matrix_map.enforce_publish_requires_positions()": "a04582f50ecd73cfde0374da8ed33632",
    "matrix_map.serialize_substance_write_with_release()": "5476f33601c114ed27bec233f3015aae",
    "matrix_map.enforce_release_controlled_content_write()": "1eb8c25490f6b553f89e26fc8177ab6f",
}
# md5 of pg_get_triggerdef (covers timing, events, column list, WHEN, DEFERRABLE INITIALLY DEFERRED and the
# function); each trigger must also be enabled (tgenabled = 'O').
N1_TRIGGER_DEF_MD5 = {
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
COVERAGE_RPC = "matrix_map.fetch_coverage_with_release_state(uuid[],text[],text[],integer,integer)"
N1_REPLACED_FUNCTIONS = ("matrix_map.dra_release_content_sha256(uuid)",
                         "matrix_map.serialize_substance_write_with_release()")
LOCK_REFUSAL_SQLSTATES = {"55P03": "lock timeout", "40P01": "deadlock"}


def require_source_positions(cur) -> None:
    cur.execute("SELECT to_regclass('matrix_map.source_positions') IS NOT NULL")
    row = cur.fetchone()
    if not row or row[0] is not True:
        raise PlanError(N1_TABLE_ABSENT)


def verify_n1_objects(cur) -> dict:
    """Fail closed unless the live N1 objects are exactly the reviewed ones (contract 6 pins). Read-only (catalog
    reads only, no table lock). Returns the preflight record (server version and the pin result) that dry-run and
    apply print, so the post-migration live pin verification is an explicit, recorded step."""
    require_source_positions(cur)
    cur.execute("SELECT current_setting('server_version'), current_setting('server_version_num')::int")
    server_version, server_version_num = cur.fetchone()
    where = f" (server_version {server_version})"
    sigs = sorted(N1_FUNCTION_DEF_MD5)
    cur.execute("""SELECT s.sig, CASE WHEN p.oid IS NULL THEN NULL ELSE md5(pg_get_functiondef(p.oid)) END,
                          CASE WHEN p.oid IS NULL THEN NULL ELSE pg_get_userbyid(p.proowner) END
                   FROM unnest(%s::text[]) AS s(sig)
                   LEFT JOIN pg_proc p ON p.oid = to_regprocedure(s.sig)""", (sigs,))
    for sig, md5_, owner in cur.fetchall():
        if md5_ != N1_FUNCTION_DEF_MD5[sig]:
            raise PlanError(f"N1 pin mismatch: {sig} is missing or differs from the reviewed definition{where}")
        if owner != "matrix_map_owner":
            raise PlanError(f"N1 pin mismatch: {sig} must be owned by matrix_map_owner{where}")
    cur.execute("""SELECT c.relname, t.tgname, md5(pg_get_triggerdef(t.oid)), t.tgenabled::text
                   FROM pg_trigger t
                   JOIN pg_class c ON c.oid = t.tgrelid
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'matrix_map' AND NOT t.tgisinternal""")
    live = {(rel, name): (md5_, enabled) for rel, name, md5_, enabled in cur.fetchall()}
    for key, want in sorted(N1_TRIGGER_DEF_MD5.items()):
        got = live.get(key)
        if got is None or got[0] != want or got[1] != "O":
            raise PlanError(f"N1 pin mismatch: trigger {key[1]} on matrix_map.{key[0]} is missing, disabled or "
                            f"differs from the reviewed definition{where}")
    cur.execute("""SELECT c.relrowsecurity, c.relforcerowsecurity,
                          (SELECT count(*) FROM pg_policy pol WHERE pol.polrelid = c.oid),
                          (SELECT coalesce(array_agg(coalesce(r.rolname, 'PUBLIC') || ':' || a.privilege_type
                                                     ORDER BY coalesce(r.rolname, 'PUBLIC') || ':' || a.privilege_type),
                                           ARRAY[]::text[])
                           FROM aclexplode(c.relacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
                           WHERE a.grantee <> c.relowner)
                   FROM pg_class c WHERE c.oid = 'matrix_map.source_positions'::regclass""")
    rls, force, policies, grants = cur.fetchone()
    if not (rls is True and force is True and policies == 0 and list(grants) == ["matrix_map_owner:SELECT"]):
        raise PlanError("N1 pin mismatch: matrix_map.source_positions must have ENABLE + FORCE RLS, no policies and "
                        f"only SELECT granted to matrix_map_owner{where}")
    cur.execute("""SELECT has_function_privilege('authenticated', %(f)s, 'EXECUTE'),
                          has_function_privilege('anon', %(f)s, 'EXECUTE'),
                          has_function_privilege('service_role', %(f)s, 'EXECUTE')""", {"f": COVERAGE_RPC})
    if tuple(cur.fetchone()) != (True, False, False):
        raise PlanError(f"N1 pin mismatch: fetch_coverage_with_release_state must be executable by authenticated only"
                        f"{where}")
    # P3-2: the two replaced functions are executable by no API role (migration header precondition + SECTION 3f).
    for sig in N1_REPLACED_FUNCTIONS:
        cur.execute("""SELECT has_function_privilege('authenticated', %(f)s, 'EXECUTE'),
                              has_function_privilege('anon', %(f)s, 'EXECUTE'),
                              has_function_privilege('service_role', %(f)s, 'EXECUTE')""", {"f": sig})
        if tuple(cur.fetchone()) != (False, False, False):
            raise PlanError(f"N1 pin mismatch: {sig} must not be executable by authenticated, anon or service_role"
                            f"{where}")
    return {"server_version": server_version, "server_version_num": server_version_num, "n1_pin_check": "MATCH",
            "n1_functions_pinned": len(N1_FUNCTION_DEF_MD5), "n1_triggers_pinned": len(N1_TRIGGER_DEF_MD5)}


# Release gate. The relations the gate and the locked snapshot rely on for presence or ABSENCE: the DRA row and its
# content hash (dra_release_content_sha256 is SECURITY INVOKER and reads samples, sample_events, substances,
# measurements and source_positions), open registrations, active grants, foreign rows (samples directly; measurements
# and positions through sample_events / samples joins) and site-aggregate rows; plus the audit relation the operation
# writes and the owner reads back. Each must be readable by the running role and unfiltered by row security, proven in
# the same statement as the gate's reads. No role change or bypass is attempted.
RELEASE_GATE_RELATIONS = ("matrix_map.dra_release_registrations", "matrix_map.dras", "matrix_map.measurements",
                          "matrix_map.private_data_grants", "matrix_map.sample_events", "matrix_map.samples",
                          "matrix_map.service_role_audit", "matrix_map.site_aggregate_publications",
                          "matrix_map.source_positions", "matrix_map.substances")
# The registration serializer of migration 20261208120000 (section 4c-ter): md5 of pg_get_functiondef and of
# pg_get_triggerdef, measured on the local replica from the migration bytes. Deliberately not in the N1 pin tables'
# literal shapes (the retained loader mirrors those tables exactly).
RELEASE_SERIALIZER = {"function": "matrix_map.serialize_release_registration()",
                      "function_def_md5": "e1f924a221911124b5564d666ff658c7",
                      "relation": "matrix_map.dra_release_registrations",
                      "trigger": "trg_release_registrations_serialize",
                      "trigger_def_md5": "b6832d0bb6a603df4a8ff91185a2b31e"}
RELEASE_GATE_SQL = """SELECT jsonb_build_object(
  'role', current_user,
  'session_replication_role', current_setting('session_replication_role'),
  'visibility', (SELECT coalesce(jsonb_agg(jsonb_build_array(x.rel,
                                   has_table_privilege(current_user, x.rel::regclass, 'SELECT'),
                                   row_security_active(x.rel::regclass)) ORDER BY x.rel), '[]'::jsonb)
                   FROM unnest(%(rels)s::text[]) AS x(rel)),
  'serializer_function_md5', (SELECT md5(pg_get_functiondef(p.oid)) FROM pg_proc p
                                WHERE p.oid = to_regprocedure(%(fn)s)),
  'serializer_triggers', (SELECT coalesce(jsonb_agg(jsonb_build_array(t.tgname, md5(pg_get_triggerdef(t.oid)),
                                   t.tgenabled::text, t.tgfoid = to_regprocedure(%(fn)s)) ORDER BY t.tgname),
                                   '[]'::jsonb)
                            FROM pg_trigger t
                           WHERE t.tgrelid = to_regclass(%(trel)s) AND t.tgname = %(tname)s AND NOT t.tgisinternal),
  'dra_rows', (SELECT count(*) FROM matrix_map.dras d WHERE d.id = %(dra)s::uuid),
  'open_registrations', (SELECT count(*) FROM matrix_map.dra_release_registrations r
                          WHERE r.dra_id = %(dra)s::uuid AND r.consumed_at IS NULL AND r.voided_at IS NULL),
  'content_sha256', (SELECT matrix_map.dra_release_content_sha256(d.id) FROM matrix_map.dras d
                      WHERE d.id = %(dra)s::uuid))"""
RELEASE_GATE_KEYS = {"role", "session_replication_role", "visibility", "serializer_function_md5",
                     "serializer_triggers", "dra_rows", "open_registrations", "content_sha256"}
_HEX64 = re.compile(r"^[0-9a-f]{64}\Z")


def parse_expected_start(content_sha256=None, absent=None) -> dict:
    """Exactly one explicit starting-state expectation for the target DRA; never inferred from a missing argument."""
    if absent is not None and not isinstance(absent, bool):
        raise PlanError("expected DRA start: expected-absent must be true or false")
    if absent is True:
        if content_sha256 is not None:
            raise PlanError("expected DRA start: give either an expected content hash or expected-absent, not both")
        return {"dra_state": "absent"}
    if content_sha256 is None:
        raise PlanError("expected DRA start is required: --expected-dra-content-sha256 <hex> for an existing DRA or "
                        "--expected-dra-absent for initial creation")
    if not isinstance(content_sha256, str) or not _HEX64.match(content_sha256):
        raise PlanError("expected DRA start: the content hash must be 64 lowercase hex")
    return {"dra_state": "present", "content_sha256": content_sha256}


def evaluate_release_gate(row, expected: dict, dra_id: str, *, locked: bool) -> dict:
    """Pure check of the RELEASE_GATE_SQL result; fail closed on any missing, duplicated, unexpected or NULL value."""
    if not isinstance(row, dict) or set(row) != RELEASE_GATE_KEYS:
        raise PlanError("release gate: unexpected result shape; refused")
    if row["session_replication_role"] != "origin":
        raise PlanError("release gate: this session's session_replication_role is not 'origin' (the N1 guards on the "
                        "loader's own writes would not fire); refused")
    vis = row["visibility"]
    names = [v[0] if isinstance(v, list) and len(v) == 3 else None for v in (vis if isinstance(vis, list) else [None])]
    if sorted(names, key=str) != sorted(RELEASE_GATE_RELATIONS) or len(set(names)) != len(names):
        raise PlanError("release gate: the visibility check did not return exactly the gate relations; refused")
    for rel, can_select, rls_active in vis:
        if can_select is not True or rls_active is not False:
            raise PlanError(f"release gate: {rel} is not readable unfiltered by the running role (SELECT privilege "
                            "and row security not active are required); absence cannot be proven; refused")
    want = RELEASE_SERIALIZER
    if (row["serializer_function_md5"] != want["function_def_md5"]
            or row["serializer_triggers"] != [[want["trigger"], want["trigger_def_md5"], "O", True]]):
        raise PlanError("release gate: the registration serializer (function or its enabled trigger on "
                        "dra_release_registrations) is missing, disabled or differs from the reviewed definition; refused")
    n, opened, content = row["dra_rows"], row["open_registrations"], row["content_sha256"]
    if type(n) is not int or type(opened) is not int:
        raise PlanError("release gate: unexpected count result; refused")
    if opened != 0:
        raise PlanError(f"release gate: the DRA has {opened} open release registration(s); refused")
    if expected["dra_state"] == "present":
        if n != 1 or content != expected["content_sha256"]:
            raise PlanError("release gate: the DRA is absent or its content differs from the expected starting "
                            "content; refused")
    elif n != 0 or content is not None:
        raise PlanError("release gate: expected an absent DRA but the DRA exists; refused")
    return {"expected": dict(expected), "dra_id": dra_id, "role": row["role"], "lock_protected": locked,
            "relations_readable_unfiltered": sorted(names), "serializer_pin": "MATCH",
            "session_replication_role": "origin", "open_registrations": 0,
            "observed_content_sha256": content}


def release_gate(cur, manifest: dict, expected: dict, *, locked: bool) -> dict:
    """Runs RELEASE_GATE_SQL once in the caller's transaction (in apply: after every lock is held) and evaluates it.
    A failed read (privilege, missing relation or function) refuses; nothing is skipped."""
    dra_id = manifest["dra"]["id"]
    s = RELEASE_SERIALIZER
    try:
        cur.execute(RELEASE_GATE_SQL, {"rels": list(RELEASE_GATE_RELATIONS), "fn": s["function"],
                                       "trel": s["relation"], "tname": s["trigger"], "dra": dra_id})
        rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001 - any failed gate read is a refusal (the caller rolls back)
        raise PlanError(f"release gate: the gate read failed ({type(exc).__name__}, SQLSTATE "
                        f"{getattr(exc, 'pgcode', None)}); refused") from exc
    if len(rows) != 1 or len(rows[0]) != 1:
        raise PlanError("release gate: unexpected result shape; refused")
    return evaluate_release_gate(rows[0][0], expected, dra_id, locked=locked)


def check_plan_start(plan, expected: dict) -> None:
    if bool(plan.create_dra) != (expected["dra_state"] == "absent"):
        raise PlanError("release gate: the plan's create_dra disagrees with the expected DRA start; refused")


# Keys of the overlap query result that change on every run; everything else is substantive.
OVERLAP_VOLATILE_KEYS = ("observed_at", "pg_snapshot")


def load_overlap_recheck(raw: bytes, manifest: dict) -> dict:
    """Parse the overlap re-check file and bind it to the manifest pin; no database access."""
    if sha256_bytes(raw) != manifest["overlap_recheck_sha256"]:
        raise PlanError("overlap re-check file does not match manifest.overlap_recheck_sha256")
    doc = loads_strict(raw)
    if (not isinstance(doc, dict) or set(doc) != {"schema", "query", "params"}
            or doc["schema"] != "s8-overlap-recheck/v1" or not isinstance(doc["query"], str)
            or not doc["query"].strip() or not isinstance(doc["params"], dict)):
        raise PlanError("overlap re-check file must be {schema: s8-overlap-recheck/v1, query: text, params: object}")
    return doc


def overlap_recheck(cur, recheck: dict, manifest: dict) -> str:
    """Re-run the pinned overlap query in the caller's transaction and fail closed unless its substantive
    result hash equals manifest.overlap_substantive_sha256 (the result Aquatic dispositioned). Inside apply this
    runs after the measurements lock, so no overlapping row can commit between this check and the insert
    (sol R4 P2). The query runs as a subquery (one statement: no trailing statements, no top-level data-modifying
    CTE) in a read-only savepoint, so it cannot write even though the session can. The hash pin plus review
    remain the primary control over which query runs."""
    cur.execute("SAVEPOINT s8_overlap_recheck")
    try:
        cur.execute("SET LOCAL transaction_read_only = on")
        cur.execute("SELECT q.r FROM (" + recheck["query"] + "\n) AS q(r)", recheck["params"])
        rows = cur.fetchall()
    finally:
        cur.execute("ROLLBACK TO SAVEPOINT s8_overlap_recheck")
        cur.execute("RELEASE SAVEPOINT s8_overlap_recheck")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], dict):
        raise PlanError("overlap re-check query must return exactly one JSON object")
    result = {k: v for k, v in rows[0][0].items() if k not in OVERLAP_VOLATILE_KEYS}
    got = hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if got != manifest["overlap_substantive_sha256"]:
        raise PlanError(f"live overlap result {got[:16]} differs from the dispositioned "
                        f"{manifest['overlap_substantive_sha256'][:16]}; nothing written")
    return got


def _jsonable(v):
    if isinstance(v, Decimal):
        return format(v, "f")
    return v


def read_snapshot(cur, manifest: dict, ns: str, lock: bool = False) -> Snapshot:
    """lock=True only inside the apply transaction: mapped substance rows are locked FOR SHARE so the
    catalog content bound into the approved plan cannot change before commit (sol R2 P2)."""
    dra_id = manifest["dra"]["id"]
    verify_n1_objects(cur)  # N1: table present and every reviewed object pinned, before any planning read
    # Aquatic response: members must not see held S8 counts/ids. The live samples RPC must carry the
    # reviewed suppression (both member-only hidden queries exclude release-controlled DRAs).
    cur.execute(MEMBER_HIDDEN_SUMMARY_SQL, {"p1": MEMBER_HIDDEN_PREDICATES[0], "p2": MEMBER_HIDDEN_PREDICATES[1]})
    suppressed = member_hidden_suppressed(cur.fetchall())
    cur.execute("""SELECT id::text, title, citation, site_id, bnrrm_doc_id, public, is_deleted,
                          release_control_ref, consumer_hold_ref, statistics_mode, release_caveat
                   FROM matrix_map.dras WHERE id = %s""", (dra_id,))
    r = cur.fetchone()
    cols = ["id", "title", "citation", "site_id", "bnrrm_doc_id", "public", "is_deleted",
            "release_control_ref", "consumer_hold_ref", "statistics_mode", "release_caveat"]
    dra = dict(zip(cols, r)) if r else None
    cur.execute("""SELECT count(*) FROM matrix_map.private_data_grants
                   WHERE dra_id = %s AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())""",
                (dra_id,))
    grants = cur.fetchone()[0]
    prefix = ns + ":%"
    cur.execute("""SELECT
                     (SELECT count(*) FROM matrix_map.samples s WHERE s.source_dra_id = %(d)s
                        AND (s.source_station_key IS NULL OR s.source_station_key NOT LIKE %(p)s))
                   + (SELECT count(*) FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id
                        WHERE s.source_dra_id = %(d)s AND (e.source_event_key IS NULL OR e.source_event_key NOT LIKE %(p)s))
                   + (SELECT count(*) FROM matrix_map.measurements m
                        JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
                        JOIN matrix_map.samples s ON s.id = e.sample_id
                        WHERE s.source_dra_id = %(d)s
                          AND (m.source_occurrence_id IS NULL OR m.source_occurrence_id NOT LIKE %(p)s))
                   + (SELECT count(*) FROM matrix_map.source_positions sp
                        JOIN matrix_map.sample_events e ON e.id = sp.sample_event_id
                        JOIN matrix_map.samples s ON s.id = e.sample_id
                        WHERE s.source_dra_id = %(d)s AND sp.source_occurrence_id NOT LIKE %(p)s)""",
                {"d": dra_id, "p": prefix})
    foreign = cur.fetchone()[0]
    # Plan 6a.5: a dedicated DRA carries no site aggregates (none may ever reference it).
    cur.execute("SELECT count(*) FROM matrix_map.site_aggregate_publications WHERE source_dra_id = %s", (dra_id,))
    foreign += cur.fetchone()[0]
    # Mapped keys plus the keys of display_only bindings (N1: catalog labels of coverage records).
    # Fetch (and lock) every catalog row any display_only binding names; the planner uses only the non-DEFERRED ones.
    all_display = {b["route_to_key"] for b in manifest["occurrence_bindings"].values() if b.get("display_only") is True}
    keys = sorted(set(manifest["substance_map"].values()) | all_display)
    cur.execute("SELECT key, id::text, display_name, cas_number, aliases, contaminant_class"
                " FROM matrix_map.substances WHERE key = ANY(%s) ORDER BY key" + (" FOR SHARE" if lock else ""),
                (keys,))
    substance_rows = {}
    substances = {}
    for key, sid, name, cas, aliases, cls in cur.fetchall():
        substances[key] = sid
        substance_rows[key] = {"id": sid, "key": key, "display_name": name, "cas_number": cas,
                               "aliases": aliases, "contaminant_class": cls}
    # Location columns too: an unlocated station must have them NULL, a station bound by a pinned location correction
    # must carry exactly the corrected values (s8_load_plan.location_expectations).
    cur.execute("""SELECT source_station_key, station_id, display_name, source_dra_id::text, coordinate_state,
                          coordinate_source, classification, classification_source, classification_rationale,
                          classification_confidence, bnrrm_station_id, public, coordinate_quality_tier,
                          source_site_id, longitude, latitude, notes
                   FROM matrix_map.samples WHERE source_station_key LIKE %s""", (prefix,))
    scols = ["station_id", "display_name", "source_dra_id", "coordinate_state", "coordinate_source", "classification",
             "classification_source", "classification_rationale", "classification_confidence", "bnrrm_station_id",
             "public", "coordinate_quality_tier", "source_site_id", "longitude", "latitude", "notes"]
    stations = {row[0]: dict(zip(scols, row[1:])) for row in cur.fetchall()}
    cur.execute("""SELECT e.source_event_key, e.event_date::text, e.depth_min_m, e.depth_max_m, s.source_station_key
                   FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id
                   WHERE e.source_event_key LIKE %s""", (prefix,))
    evs = {k: {"event_date": d, "depth_min_m": a, "depth_max_m": b, "source_station_key": sk}
           for k, d, a, b, sk in cur.fetchall()}
    cur.execute("""SELECT m.source_occurrence_id, e.source_event_key, sub.key, m.medium, m.value, m.unit,
                          m.raw_unit, m.raw_value, m.detection_limit, m.qualifier, m.censored, m.notes,
                          m.source_origin, m.source_adjudication_ref, m.release_disposition_ref, m.id::text
                   FROM matrix_map.measurements m
                   JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
                   JOIN matrix_map.substances sub ON sub.id = m.substance_id
                   WHERE m.source_occurrence_id LIKE %s""", (prefix,))
    # measurement_id is not compared by the planner (it iterates planned fields only); apply uses it to backfill
    # a MEASURED position for a loaded measurement from this locked snapshot.
    ocols = ["source_occurrence_id", "source_event_key", "substance_key", "medium", "value", "unit", "raw_unit",
             "raw_value", "detection_limit", "qualifier", "censored", "notes", "source_origin",
             "source_adjudication_ref", "release_disposition_ref", "measurement_id"]
    occ = {}
    for row in cur.fetchall():
        d = dict(zip(ocols, row))
        occ[d["source_occurrence_id"]] = d
    cur.execute("""SELECT p.source_occurrence_id, e.source_event_key, p.position_kind, p.source_table_id,
                          p.source_table_label, p.source_analyte_id, p.printed_analyte, sub.key, p.printed_text,
                          p.printed_threshold, p.printed_unit, p.source_origin, p.source_adjudication_ref,
                          p.release_disposition_ref, p.interpretation_ref, p.source_position, p.original_line_sha256,
                          p.notes, m.source_occurrence_id
                   FROM matrix_map.source_positions p
                   JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
                   LEFT JOIN matrix_map.substances sub ON sub.id = p.substance_id
                   LEFT JOIN matrix_map.measurements m ON m.id = p.measurement_id
                   WHERE p.source_occurrence_id LIKE %s""", (prefix,))
    pcols = ["source_occurrence_id", "source_event_key", "position_kind", "source_table_id", "source_table_label",
             "source_analyte_id", "printed_analyte", "substance_key", "printed_text", "printed_threshold",
             "printed_unit", "source_origin", "source_adjudication_ref", "release_disposition_ref",
             "interpretation_ref", "source_position", "original_line_sha256", "notes", "measurement_occurrence"]
    positions = {}
    for row in cur.fetchall():
        d = dict(zip(pcols, row))
        positions[d["source_occurrence_id"]] = d
    site_rows = []
    # The same-site screen is an additional check only; clearance comes from the hash-pinned
    # overlap adjudication the planner requires for every load (Aquatic Q7).
    if manifest["dra"]["site_id"] is not None:
        cur.execute("""SELECT e.event_date::text, sub.key, m.unit, m.value, m.detection_limit
                       FROM matrix_map.measurements m
                       JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
                       JOIN matrix_map.samples s ON s.id = e.sample_id
                       JOIN matrix_map.dras d ON d.id = s.source_dra_id
                       JOIN matrix_map.substances sub ON sub.id = m.substance_id
                       WHERE d.site_id = %s
                         AND (m.source_occurrence_id IS NULL OR m.source_occurrence_id NOT LIKE %s)""",
                    (str(manifest["dra"]["site_id"]), prefix))
        site_rows = [{"event_date": a, "substance_key": b, "unit": c, "value": v, "detection_limit": dl}
                     for a, b, c, v, dl in cur.fetchall()]
    cur.execute("SELECT count(*) FROM matrix_map.samples WHERE coordinate_state = 'unlocated'")
    unlocated = cur.fetchone()[0]
    return Snapshot(dra=dra, active_grants_on_dra=grants, dra_foreign_rows=foreign, substances=substances,
                    existing_station_keys=stations, existing_event_keys=evs, existing_occurrences=occ,
                    site_non_s8_rows=site_rows, unlocated_total=unlocated,
                    substance_rows=substance_rows, member_hidden_suppressed=suppressed,
                    existing_positions=positions)


def apply_plan(cur, plan: Plan, manifest: dict, export_sha256: str, snapshot: Snapshot,
               overlap_substantive_sha256: str | None = None, preflight: dict | None = None,
               release_gate_record: dict | None = None) -> dict:
    """Executes inside the caller's open transaction. Caller commits only if this returns. `preflight` (server
    version + pin result from verify_n1_objects) and the release gate result are recorded in the audit row."""
    dra = manifest["dra"]
    cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
    if plan.create_dra:
        cur.execute("""INSERT INTO matrix_map.dras (id, bnrrm_doc_id, title, citation, site_id, public,
                         release_control_ref, consumer_hold_ref, statistics_mode, release_caveat)
                       VALUES (%s, NULL, %s, %s, %s, false, %s, %s, 'S3', %s)
                       ON CONFLICT (id) DO NOTHING""",
                    (dra["id"], dra["title"], dra["citation"],
                     None if dra["site_id"] is None else str(dra["site_id"]), dra["release_control_ref"],
                     dra["consumer_hold_ref"], dra["release_caveat"]))
        if cur.rowcount != 1:
            raise PlanError("DRA insert did not create exactly one row (concurrent creation?)")
    station_ids: dict[str, str] = {}
    for s in plan.samples:
        cur.execute("""INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, geometry,
                         coordinate_quality_tier, coordinate_source, coordinate_state, classification,
                         classification_source, classification_rationale, classification_confidence,
                         source_dra_id, public, source_station_key)
                       VALUES (NULL, %s, %s, NULL, NULL, %s, 'unlocated', %s, %s, %s, %s, %s, false, %s)
                       RETURNING id::text""",
                    (s["station_id"], s["display_name"], s["coordinate_source"], s["classification"],
                     s["classification_source"], s["classification_rationale"], s["classification_confidence"],
                     s["source_dra_id"], s["source_station_key"]))
        station_ids[s["source_station_key"]] = cur.fetchone()[0]
    needed = {e["source_station_key"] for e in plan.events} - set(station_ids)
    if needed:
        cur.execute("SELECT source_station_key, id::text FROM matrix_map.samples WHERE source_station_key = ANY(%s)",
                    (sorted(needed),))
        station_ids.update(dict(cur.fetchall()))
    event_ids: dict[str, str] = {}
    for e in plan.events:
        cur.execute("""INSERT INTO matrix_map.sample_events (sample_id, event_date, date_precision,
                         depth_min_m, depth_max_m, notes, source_event_key)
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
        cur.execute("""INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,
                         raw_value, raw_unit, detection_limit, qualifier, censored, notes, source_occurrence_id,
                         source_origin, source_adjudication_ref, release_disposition_ref)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text""",
                    (event_ids[m["source_event_key"]], snapshot.substances[m["substance_key"]], m["medium"],
                     m["value"], m["unit"], m["raw_value"], m["raw_unit"], m["detection_limit"], m["qualifier"],
                     m["censored"], m["notes"], m["source_occurrence_id"], m["source_origin"],
                     m["source_adjudication_ref"], m["release_disposition_ref"]))
        measurement_ids[m["source_occurrence_id"]] = cur.fetchone()[0]
    # N1 source positions. A MEASURED position links the measurement just inserted, or (backfill) the loaded
    # measurement's id from the locked snapshot.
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
    # Reviewed lifecycle correction PRINTED_LESS_THAN -> MEASURED (after B4): printed_text and printed_unit kept.
    for p in plan.positions_update:
        occ = p["source_occurrence_id"]
        cur.execute("""UPDATE matrix_map.source_positions
                          SET position_kind = 'MEASURED', measurement_id = %s, substance_id = %s,
                              printed_threshold = NULL, source_origin = %s, source_adjudication_ref = %s,
                              release_disposition_ref = %s, interpretation_ref = %s, notes = %s
                        WHERE source_occurrence_id = %s AND position_kind = 'PRINTED_LESS_THAN'""",
                    (measurement_ids[occ], snapshot.substances[p["substance_key"]], p["source_origin"],
                     p["source_adjudication_ref"], p["release_disposition_ref"], p["interpretation_ref"],
                     p["notes"], occ))
        if cur.rowcount != 1:
            raise PlanError(f"lifecycle correction of {occ} did not update exactly one PRINTED_LESS_THAN position")
    # The deferred measurement/position constraint triggers fire NOW, inside the operation, before the hash.
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra["id"],))
    content = cur.fetchone()[0]
    counts = plan.counts()
    affected = (counts["samples_insert"] + counts["events_insert"] + counts["measurements_insert"]
                + counts["positions_insert"] + counts["positions_update"] + int(plan.create_dra))
    summary = {"manifest_sha256": sha256_bytes(canonical_json(manifest)), "interchange_sha256": export_sha256,
               "aquatic_response_sha256": manifest["aquatic_response_sha256"],
               "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"],
               "overlap_recheck_sha256": manifest["overlap_recheck_sha256"],
               "overlap_recheck_substantive_sha256": overlap_substantive_sha256,
               "operation_key": plan.operation_key, "plan_sha256": plan.sha256(), "counts": counts,
               "na_coverage_count": len(plan.na_coverage), "loader_git_sha": manifest["loader_git_sha"],
               "catalog_mapping_ref": manifest["catalog_mapping_ref"],
               "coverage_refs": {k: manifest.get(k) for k in COVERAGE_REFS},
               "positions_by_kind": {"inserted": {k: counts["positions_insert_" + k.lower()] for k in KINDS},
                                     "updated_to_measured": counts["positions_update"],
                                     "matched": counts["positions_matched"]},
               "dra_id": dra["id"], "dra_content_sha256": content, "preflight": preflight}
    if release_gate_record is not None:  # the expected start and the locked gate result of this operation
        summary["release_gate"] = release_gate_record
    if "location_correction" in manifest:  # only when pinned: the audit shape of other loads is unchanged
        summary["location_correction_sha256"] = manifest["location_correction"]["sha256"]
    if "disposition_scopes" in manifest:  # D1, only when declared: the audit shape of scope-less loads is unchanged
        # coverage_refs above are the S8 scope's; each retained scope's partition, release / NA / threshold / d1 refs
        # and its inserted positions by kind are recorded here, so the row names every ref that authorized a write.
        scopes = manifest["disposition_scopes"]
        table = {(t["page"], t["table"]): sid for sid, s in scopes.items() for t in s["source_tables"]}
        by_scope = {sid: {k: 0 for k in KINDS} for sid in scopes}
        for p in plan.positions + plan.positions_update:
            by_scope[table[(p["source_position"]["page"], p["source_position"]["table"])]][p["position_kind"]] += 1
        summary["disposition_scopes"] = scopes
        summary["positions_written_by_scope"] = by_scope
        # Q7 round: the sha256 of each retained scope's approved row note (the text that replaces BASIS_NOTE there).
        summary["row_note_sha256"] = {sid: sha256_bytes(s["row_note"].encode("utf-8"))
                                      for sid, s in sorted(scopes.items()) if "row_note" in s}
    cur.execute("""INSERT INTO matrix_map.service_role_audit (rpc_name, invoked_by_role, args_summary, affected_rows, notes)
                   VALUES (%s, current_user, %s::jsonb, %s, 'S8 admin-only staging load (R2)')""",
                (RPC_NAME, json.dumps(summary, sort_keys=True), affected))
    cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
    return summary


def run(conn, export: dict, export_sha256: str, manifest: dict, *, apply: bool = False,
        approved_plan_sha256: str | None = None, overlap_recheck_raw: bytes | None = None,
        location_correction_raw: bytes | None = None, expected_dra_content_sha256: str | None = None,
        expected_dra_absent: bool | None = None) -> dict:
    verify_code_identity(manifest["loader_git_sha"])  # reviewed-code pin, before any database read
    expected = parse_expected_start(expected_dra_content_sha256, expected_dra_absent)  # before any database read
    if overlap_recheck_raw is None:
        raise PlanError("the pinned overlap re-check file is required for dry-run and apply")
    recheck = load_overlap_recheck(overlap_recheck_raw, manifest)  # before any database read
    location_expectations(export, manifest, location_correction_raw)  # the pinned correction file, before any read
    lc = location_correction_raw
    if conn.autocommit:  # one transaction per operation, and the re-check savepoint needs a transaction block
        raise PlanError("the loader needs a transactional connection (autocommit off); nothing read or written")
    ns = export["source_document"]["sha256"]
    if not apply:
        conn.set_session(readonly=True)
        try:
            with conn.cursor() as cur:
                require_source_positions(cur)  # N1: fail closed before anything else is read
                preflight = verify_n1_objects(cur)  # P3-3: pins before the overlap re-check and any planning read
                gate = release_gate(cur, manifest, expected, locked=False)  # visible state; no lock protection
                overlap_recheck(cur, recheck, manifest)
                snap = read_snapshot(cur, manifest, ns)
                plan = build_plan(export, export_sha256, manifest, snap, location_correction_raw=lc)
                check_plan_start(plan, expected)
        finally:
            conn.rollback()
            conn.set_session(readonly=False)
        return {"mode": "dry-run", "preflight": preflight, "release_gate": gate, "plan_sha256": plan.sha256(),
                "counts": plan.counts(), "plan": plan.to_json()}
    if not approved_plan_sha256:
        raise PlanError("--apply requires --approved-plan-sha256")
    try:
        with conn.cursor() as cur:
            # READ COMMITTED: statements after the lock waits (overlap re-check, snapshot) see rows committed
            # while this transaction waited, whatever the server default isolation is.
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cur.execute("SET LOCAL lock_timeout = '10s'")
            cur.execute("SET LOCAL statement_timeout = '120s'")
            require_source_positions(cur)  # N1: fail closed (clear message) before any lock
            # P3-3: the pins are verified BEFORE any lock, so a mismatch never blocks other matrix_map writers.
            # read_snapshot verifies them again under the locks.
            preflight = verify_n1_objects(cur)
            # Early, unlocked pass of the same gate (like the N1 pins): a drifted serializer, unproven visibility or a
            # wrong expectation refuses before the advisory, table and row locks (only the ACCESS SHARE locks of its
            # reads, which conflict only with ACCESS EXCLUSIVE locks), so it never blocks another matrix_map writer. Not
            # relied on:
            # the gate is repeated under the locks below.
            release_gate(cur, manifest, expected, locked=False)
            # Lock order (N1 10.4): advisory lock -> the six tables -> DRA row. Serializes the duplicate screen
            # and the snapshot with every other matrix_map writer (BN-RRM ETL, catalog writes, flip_dra_public):
            # SHARE ROW EXCLUSIVE blocks concurrent INSERT/UPDATE/DELETE until commit and is self-exclusive;
            # readers are unaffected (sol R2 P2, sol PCB4 P2). Other writers wait; a writer taking these tables
            # in another order inside one transaction can rarely deadlock with this one, and PostgreSQL aborts
            # one side with 40P01 (that writer retries, or this load refuses and writes nothing).
            cur.execute(LOCK_SQL, (manifest["dra"]["id"],))
            for table in APPLY_LOCK_TABLES:
                cur.execute(f"LOCK TABLE matrix_map.{table} IN SHARE ROW EXCLUSIVE MODE")
            cur.execute("SELECT 1 FROM matrix_map.dras WHERE id = %s FOR UPDATE", (manifest["dra"]["id"],))
            # Release gate: a fresh READ COMMITTED statement after every lock wait and before any insert; the
            # advisory key (also taken by registration INSERTs), the table locks and the row lock hold to COMMIT.
            gate = release_gate(cur, manifest, expected, locked=True)
            ovl = overlap_recheck(cur, recheck, manifest)  # under the locks, before any insert
            snap = read_snapshot(cur, manifest, ns, lock=True)
            plan = build_plan(export, export_sha256, manifest, snap, location_correction_raw=lc)
            check_plan_start(plan, expected)
            if plan.sha256() != approved_plan_sha256:
                raise PlanError(f"live plan {plan.sha256()} != approved {approved_plan_sha256}; nothing written")
            summary = apply_plan(cur, plan, manifest, export_sha256, snap, overlap_substantive_sha256=ovl,
                                 preflight=preflight, release_gate_record=gate)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    # Readback after commit (plan 6a.9): a fresh read-only replan must find everything already
    # present (replay adds 0) and the DRA content hash must equal the audited one.
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            after = build_plan(export, export_sha256, manifest, read_snapshot(cur, manifest, ns),
                               location_correction_raw=lc)
            cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (manifest["dra"]["id"],))
            content_after = cur.fetchone()[0]
    except Exception as exc:
        raise PostCommitReadbackError(f"data COMMITTED; readback could not complete: {exc}") from exc
    finally:
        conn.rollback()
        conn.set_session(readonly=False)
    c = after.counts()
    s = summary["counts"]
    readback_ok = (c["samples_insert"] == 0 and c["events_insert"] == 0 and c["measurements_insert"] == 0
                   and not c["create_dra"] and c["pre_existing_matched"] == s["measurements_insert"]
                   + s["pre_existing_matched"] and content_after == summary["dra_content_sha256"]
                   # N1: every written position replays exactly; nothing left to insert or correct.
                   and c["positions_insert"] == 0 and c["positions_update"] == 0
                   and c["positions_matched"] == s["positions_insert"] + s["positions_matched"] + s["positions_update"])
    if not readback_ok:
        raise PostCommitReadbackError(f"data COMMITTED; readback mismatch: {c}")
    return {"mode": "apply", **summary, "readback": {"ok": True, "replay_counts": c}}


LOADER_DIR = pathlib.Path(__file__).resolve().parent
RUNTIME_MODULES = ("s8_aquatic_load.py", "s8_load_plan.py")


def _git(args: list[str], cwd: pathlib.Path) -> str:
    exe = shutil.which("git")
    if not exe:
        raise PlanError("git not found: loader code identity cannot be verified")
    exe_path = pathlib.Path(exe).resolve()
    if exe_path.parent in (pathlib.Path.cwd().resolve(), LOADER_DIR):
        raise PlanError("refusing a git executable from the working or loader directory")
    # GIT_DIR / GIT_WORK_TREE / GIT_OBJECT_DIRECTORY etc. could redirect git despite -C: drop every GIT_* var.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    # --no-replace-objects: a local refs/replace/<sha> must never substitute other objects for the pinned commit.
    r = subprocess.run([str(exe_path), "--no-replace-objects", "-C", str(cwd), *args], capture_output=True, text=True,
                       timeout=60, env=env)
    if r.returncode != 0:
        raise PlanError(f"git {args[0]} failed: loader code identity cannot be verified")
    return r.stdout.strip()


def verify_code_identity(loader_git_sha: str, *, git=_git, loader_dir: pathlib.Path = LOADER_DIR,
                         listdir=os.listdir) -> None:
    """Fail closed unless the running loader is the reviewed code pinned by manifest.loader_git_sha: the
    runtime modules must be byte-identical to that commit (blob ids computed in-process from the raw bytes,
    so no git filter or attribute can map edited bytes onto the pinned blob), and the loader directory may hold
    no entry absent from that commit (an untracked or ignored module on sys.path[0] would shadow imports).
    Blob-level, so a later merge commit or an unrelated test/replica edit does not invalidate the pin."""
    if git(["rev-parse", "--verify", f"{loader_git_sha}^{{commit}}"], loader_dir) != loader_git_sha:
        raise PlanError("manifest.loader_git_sha does not resolve to that exact commit")
    prefix = git(["rev-parse", "--show-prefix"], loader_dir)
    for mod in RUNTIME_MODULES:
        pinned = git(["rev-parse", f"{loader_git_sha}:{prefix}{mod}"], loader_dir)
        data = (loader_dir / mod).read_bytes()
        live = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        if pinned != live:
            raise PlanError(f"{mod} differs from the reviewed commit {loader_git_sha[:12]}: stale loader pin")
    # --full-tree: from a subdirectory, ls-tree would otherwise also filter by the cwd prefix and list nothing.
    tracked = set(git(["ls-tree", "--full-tree", "--name-only", "-z", f"{loader_git_sha}:{prefix}"],
                      loader_dir).split("\0")) - {""}
    extra = sorted(e for e in listdir(loader_dir) if e != "__pycache__" and e not in tracked)
    if extra:
        raise PlanError(f"loader directory holds entries not in the reviewed commit: {extra[:5]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--export", required=True, type=pathlib.Path)
    ap.add_argument("--manifest", required=True, type=pathlib.Path)
    ap.add_argument("--mode", choices=["validate", "dry-run"], default="dry-run")
    ap.add_argument("--apply", action="store_true", help="WRITE. Requires the owner gate and --approved-plan-sha256.")
    ap.add_argument("--approved-plan-sha256")
    ap.add_argument("--dsn", help="LOCAL replica DSN for tests; production uses DATABASE_URL")
    ap.add_argument("--plan-out", type=pathlib.Path)
    ap.add_argument("--overlap-recheck", type=pathlib.Path,
                    help="overlap re-check query file pinned by manifest.overlap_recheck_sha256 (dry-run/apply)")
    ap.add_argument("--location-correction", type=pathlib.Path,
                    help="Aquatic location-correction file pinned by manifest.location_correction.sha256 (required "
                         "when the manifest pins one; refused otherwise)")
    ap.add_argument("--expected-dra-content-sha256",
                    help="dry-run/apply: the existing target DRA's expected starting dra_release_content_sha256")
    ap.add_argument("--expected-dra-absent", action="store_true",
                    help="dry-run/apply: the target DRA is expected NOT to exist yet (initial creation)")
    args = ap.parse_args(argv)
    expected_absent = True if args.expected_dra_absent else None

    raw = args.export.read_bytes()
    export_sha = sha256_bytes(raw)
    export = loads_strict(raw)
    manifest = loads_strict(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(manifest)
    validate_export(export)
    validate_bindings(export, manifest)
    lc_raw = args.location_correction.read_bytes() if args.location_correction is not None else None
    located = location_expectations(export, manifest, lc_raw)  # offline: pin, file, interchange, manifest
    if args.apply and args.mode == "validate":
        print("--apply cannot be combined with --mode validate", file=sys.stderr)
        return 2
    if args.mode == "validate" and (args.expected_dra_content_sha256 is not None or expected_absent):
        print("--expected-dra-* apply only to dry-run and apply (validate reads no database)", file=sys.stderr)
        return 2
    if args.mode == "validate":
        ok = manifest["export_sha256"] == export_sha
        unbound = unbound_mapped_occurrences(export, manifest)
        kinds: dict[str, int] = {}
        for r in export["records"]:
            k = kind_of(r, export, manifest)[0]
            kinds[k] = kinds.get(k, 0) + 1
        print(json.dumps({"mode": "validate", "export_sha256": export_sha, "export_sha_matches_manifest": ok,
                          "unbound_mapped_occurrences": len(unbound), "kinds": dict(sorted(kinds.items())),
                          "unused_bindings": len(unused_bindings(export, manifest)),
                          "location_correction_bound_stations": len(located)}))
        return 0 if ok and not unbound else 2
    verify_code_identity(manifest["loader_git_sha"])  # before reading any credential or database
    parse_expected_start(args.expected_dra_content_sha256, expected_absent)  # refused before any credential
    if args.overlap_recheck is None:
        print("--overlap-recheck is required for dry-run and apply", file=sys.stderr)
        return 2
    recheck_raw = args.overlap_recheck.read_bytes()
    load_overlap_recheck(recheck_raw, manifest)  # refuse a wrong file before reading any credential
    dsn = args.dsn or os.environ.get("DATABASE_URL")
    if not dsn:
        print("DATABASE_URL is not set (credentials are never read from files by this loader)", file=sys.stderr)
        return 2
    import psycopg2  # local import: validate mode needs no driver
    conn = psycopg2.connect(dsn)
    try:
        out = run(conn, export, export_sha, manifest, apply=args.apply, approved_plan_sha256=args.approved_plan_sha256,
                  overlap_recheck_raw=recheck_raw, location_correction_raw=lc_raw,
                  expected_dra_content_sha256=args.expected_dra_content_sha256, expected_dra_absent=expected_absent)
    finally:
        conn.close()
    if args.plan_out and "plan" in out:
        args.plan_out.write_bytes(canonical_json(out["plan"]))
    printable = {k: v for k, v in out.items() if k != "plan"}
    print(json.dumps(printable, sort_keys=True, default=_jsonable))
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
        # N1 10.4: a lock timeout (55P03) or a deadlock (40P01) inside apply rolled the transaction back.
        if getattr(exc, "pgcode", None) in LOCK_REFUSAL_SQLSTATES:
            print(f"REFUSED (nothing written; SQLSTATE {exc.pgcode} {LOCK_REFUSAL_SQLSTATES[exc.pgcode]}): "
                  "retry when the concurrent matrix_map writer has finished", file=sys.stderr)
            sys.exit(3)
        raise
