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
            advisory lock, locks measurements, re-runs the pinned overlap query, re-reads the snapshot,
            rebuilds the plan and refuses unless its SHA256 equals the approved one, then inserts DRA (if new), samples, events, measurements and one
            service_role_audit row (rpc_name 's8_aquatic_load'); any failure rolls back everything.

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
import shutil
import subprocess
import sys
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from s8_load_plan import (  # noqa: E402
    Plan, PlanError, Snapshot, build_plan, canonical_json, loads_strict, sha256_bytes, unbound_mapped_occurrences,
    validate_bindings, validate_export, validate_manifest)

RPC_NAME = "s8_aquatic_load"


class PostCommitReadbackError(RuntimeError):
    """The load COMMITTED but the post-commit readback failed or mismatched: STOP and report."""


# md5 of pg_get_functiondef(matrix_map.fetch_samples_with_hidden_summary(jsonb)) exactly as the reviewed
# migration SECTION 7 (S8_MEMBER_HIDDEN_SUMMARY_SUPPRESSION_V3) defines it. Pinning the whole definition,
# not substrings, means a later edit that keeps the predicate text only in a comment or another branch
# fails closed (luna M2 P2). Any reviewed change to SECTION 7 must update this pin and its replica test.
MEMBER_HIDDEN_SUMMARY_DEF_MD5 = "809ddce47f5934fefef5b469fea727ac"

LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s::text, 0))"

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
    # Aquatic response: members must not see held S8 counts/ids. The live samples RPC must carry the
    # reviewed suppression (both member-only hidden queries exclude release-controlled DRAs).
    cur.execute("""SELECT d, md5(d) FROM (SELECT pg_get_functiondef(
                     'matrix_map.fetch_samples_with_hidden_summary(jsonb)'::regprocedure) AS d) f""")
    fdef, fmd5 = cur.fetchone()
    suppressed = (fmd5 == MEMBER_HIDDEN_SUMMARY_DEF_MD5
                  and "AND d.release_control_ref IS NULL" in (fdef or "")
                  and "AND d2.release_control_ref IS NULL" in (fdef or ""))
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
                          AND (m.source_occurrence_id IS NULL OR m.source_occurrence_id NOT LIKE %(p)s))""",
                {"d": dra_id, "p": prefix})
    foreign = cur.fetchone()[0]
    # Plan 6a.5: a dedicated DRA carries no site aggregates (none may ever reference it).
    cur.execute("SELECT count(*) FROM matrix_map.site_aggregate_publications WHERE source_dra_id = %s", (dra_id,))
    foreign += cur.fetchone()[0]
    keys = sorted(set(manifest["substance_map"].values()))
    cur.execute("SELECT key, id::text, display_name, cas_number, aliases, contaminant_class"
                " FROM matrix_map.substances WHERE key = ANY(%s) ORDER BY key" + (" FOR SHARE" if lock else ""),
                (keys,))
    substance_rows = {}
    substances = {}
    for key, sid, name, cas, aliases, cls in cur.fetchall():
        substances[key] = sid
        substance_rows[key] = {"id": sid, "key": key, "display_name": name, "cas_number": cas,
                               "aliases": aliases, "contaminant_class": cls}
    cur.execute("""SELECT source_station_key, station_id, display_name, source_dra_id::text, coordinate_state,
                          coordinate_source, classification, classification_source, classification_rationale,
                          classification_confidence, bnrrm_station_id, public
                   FROM matrix_map.samples WHERE source_station_key LIKE %s""", (prefix,))
    scols = ["station_id", "display_name", "source_dra_id", "coordinate_state", "coordinate_source", "classification",
             "classification_source", "classification_rationale", "classification_confidence", "bnrrm_station_id",
             "public"]
    stations = {row[0]: dict(zip(scols, row[1:])) for row in cur.fetchall()}
    cur.execute("""SELECT e.source_event_key, e.event_date::text, e.depth_min_m, e.depth_max_m, s.source_station_key
                   FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id
                   WHERE e.source_event_key LIKE %s""", (prefix,))
    evs = {k: {"event_date": d, "depth_min_m": a, "depth_max_m": b, "source_station_key": sk}
           for k, d, a, b, sk in cur.fetchall()}
    cur.execute("""SELECT m.source_occurrence_id, e.source_event_key, sub.key, m.medium, m.value, m.unit,
                          m.raw_unit, m.raw_value, m.detection_limit, m.qualifier, m.censored, m.notes,
                          m.source_origin, m.source_adjudication_ref, m.release_disposition_ref
                   FROM matrix_map.measurements m
                   JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
                   JOIN matrix_map.substances sub ON sub.id = m.substance_id
                   WHERE m.source_occurrence_id LIKE %s""", (prefix,))
    ocols = ["source_occurrence_id", "source_event_key", "substance_key", "medium", "value", "unit", "raw_unit",
             "raw_value", "detection_limit", "qualifier", "censored", "notes", "source_origin",
             "source_adjudication_ref", "release_disposition_ref"]
    occ = {}
    for row in cur.fetchall():
        d = dict(zip(ocols, row))
        occ[d["source_occurrence_id"]] = d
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
                    substance_rows=substance_rows, member_hidden_suppressed=suppressed)


def apply_plan(cur, plan: Plan, manifest: dict, export_sha256: str, snapshot: Snapshot,
               overlap_substantive_sha256: str | None = None) -> dict:
    """Executes inside the caller's open transaction. Caller commits only if this returns."""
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
    needed = {m["source_event_key"] for m in plan.measurements} - set(event_ids)
    if needed:
        cur.execute("SELECT source_event_key, id::text FROM matrix_map.sample_events WHERE source_event_key = ANY(%s)",
                    (sorted(needed),))
        event_ids.update(dict(cur.fetchall()))
    for m in plan.measurements:
        cur.execute("""INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,
                         raw_value, raw_unit, detection_limit, qualifier, censored, notes, source_occurrence_id,
                         source_origin, source_adjudication_ref, release_disposition_ref)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (event_ids[m["source_event_key"]], snapshot.substances[m["substance_key"]], m["medium"],
                     m["value"], m["unit"], m["raw_value"], m["raw_unit"], m["detection_limit"], m["qualifier"],
                     m["censored"], m["notes"], m["source_occurrence_id"], m["source_origin"],
                     m["source_adjudication_ref"], m["release_disposition_ref"]))
    cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra["id"],))
    content = cur.fetchone()[0]
    counts = plan.counts()
    affected = counts["samples_insert"] + counts["events_insert"] + counts["measurements_insert"] + int(plan.create_dra)
    summary = {"manifest_sha256": sha256_bytes(canonical_json(manifest)), "interchange_sha256": export_sha256,
               "aquatic_response_sha256": manifest["aquatic_response_sha256"],
               "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"],
               "overlap_recheck_sha256": manifest["overlap_recheck_sha256"],
               "overlap_recheck_substantive_sha256": overlap_substantive_sha256,
               "operation_key": plan.operation_key, "plan_sha256": plan.sha256(), "counts": counts,
               "na_coverage_count": len(plan.na_coverage), "loader_git_sha": manifest["loader_git_sha"],
               "catalog_mapping_ref": manifest["catalog_mapping_ref"],
               "dra_id": dra["id"], "dra_content_sha256": content}
    cur.execute("""INSERT INTO matrix_map.service_role_audit (rpc_name, invoked_by_role, args_summary, affected_rows, notes)
                   VALUES (%s, current_user, %s::jsonb, %s, 'S8 admin-only staging load (R2)')""",
                (RPC_NAME, json.dumps(summary, sort_keys=True), affected))
    cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
    return summary


def run(conn, export: dict, export_sha256: str, manifest: dict, *, apply: bool = False,
        approved_plan_sha256: str | None = None, overlap_recheck_raw: bytes | None = None) -> dict:
    verify_code_identity(manifest["loader_git_sha"])  # reviewed-code pin, before any database read
    if overlap_recheck_raw is None:
        raise PlanError("the pinned overlap re-check file is required for dry-run and apply")
    recheck = load_overlap_recheck(overlap_recheck_raw, manifest)  # before any database read
    if conn.autocommit:  # one transaction per operation, and the re-check savepoint needs a transaction block
        raise PlanError("the loader needs a transactional connection (autocommit off); nothing read or written")
    ns = export["source_document"]["sha256"]
    if not apply:
        conn.set_session(readonly=True)
        try:
            with conn.cursor() as cur:
                overlap_recheck(cur, recheck, manifest)
                snap = read_snapshot(cur, manifest, ns)
                plan = build_plan(export, export_sha256, manifest, snap)
        finally:
            conn.rollback()
            conn.set_session(readonly=False)
        return {"mode": "dry-run", "plan_sha256": plan.sha256(), "counts": plan.counts(), "plan": plan.to_json()}
    if not approved_plan_sha256:
        raise PlanError("--apply requires --approved-plan-sha256")
    try:
        with conn.cursor() as cur:
            # READ COMMITTED: statements after the lock waits (overlap re-check, snapshot) see rows committed
            # while this transaction waited, whatever the server default isolation is.
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cur.execute("SET LOCAL lock_timeout = '10s'")
            cur.execute("SET LOCAL statement_timeout = '120s'")
            cur.execute(LOCK_SQL, (manifest["dra"]["id"],))  # lock order: advisory lock, then DRA row
            cur.execute("SELECT 1 FROM matrix_map.dras WHERE id = %s FOR UPDATE", (manifest["dra"]["id"],))
            # Serialize the duplicate screen with every other measurement writer (BN-RRM ETL included):
            # SHARE ROW EXCLUSIVE blocks concurrent INSERT/UPDATE/DELETE on measurements until commit and is
            # self-exclusive; readers are unaffected (sol R2 P2).
            cur.execute("LOCK TABLE matrix_map.measurements IN SHARE ROW EXCLUSIVE MODE")
            ovl = overlap_recheck(cur, recheck, manifest)  # under the lock, before any insert
            snap = read_snapshot(cur, manifest, ns, lock=True)
            plan = build_plan(export, export_sha256, manifest, snap)
            if plan.sha256() != approved_plan_sha256:
                raise PlanError(f"live plan {plan.sha256()} != approved {approved_plan_sha256}; nothing written")
            summary = apply_plan(cur, plan, manifest, export_sha256, snap, overlap_substantive_sha256=ovl)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    # Readback after commit (plan 6a.9): a fresh read-only replan must find everything already
    # present (replay adds 0) and the DRA content hash must equal the audited one.
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            after = build_plan(export, export_sha256, manifest, read_snapshot(cur, manifest, ns))
            cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (manifest["dra"]["id"],))
            content_after = cur.fetchone()[0]
    except Exception as exc:
        raise PostCommitReadbackError(f"data COMMITTED; readback could not complete: {exc}") from exc
    finally:
        conn.rollback()
        conn.set_session(readonly=False)
    c = after.counts()
    readback_ok = (c["samples_insert"] == 0 and c["events_insert"] == 0 and c["measurements_insert"] == 0
                   and not c["create_dra"] and c["pre_existing_matched"] == summary["counts"]["measurements_insert"]
                   + summary["counts"]["pre_existing_matched"] and content_after == summary["dra_content_sha256"])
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
    args = ap.parse_args(argv)

    raw = args.export.read_bytes()
    export_sha = sha256_bytes(raw)
    export = loads_strict(raw)
    manifest = loads_strict(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(manifest)
    validate_export(export)
    validate_bindings(export, manifest)
    if args.apply and args.mode == "validate":
        print("--apply cannot be combined with --mode validate", file=sys.stderr)
        return 2
    if args.mode == "validate":
        ok = manifest["export_sha256"] == export_sha
        unbound = unbound_mapped_occurrences(export, manifest)
        print(json.dumps({"mode": "validate", "export_sha256": export_sha, "export_sha_matches_manifest": ok,
                          "unbound_mapped_occurrences": len(unbound)}))
        return 0 if ok and not unbound else 2
    verify_code_identity(manifest["loader_git_sha"])  # before reading any credential or database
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
                  overlap_recheck_raw=recheck_raw)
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
