"""N1 replica tests: supabase/migrations/20261214120000_matrix_map_s8_source_positions.sql + the N1 loader.

Runs ONLY against a disposable local Docker container started by test_release_control_replica's harness. Never
connects to a hosted database; DATABASE_URL is never read. Synthetic data only (no held identifiers, values, labels
or hashes). The module bootstraps M alone first, records pre-N1 facts (the N1 loader refuses without the table; the
pre-N1 loader 20b5e7bd loads a synthetic canary; ordinary content hashes), then applies the N1 migration.

Usage:  <venv python> scripts/matrix-map/s8/replica/test_source_positions_replica.py
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

import psycopg2
import psycopg2.errors

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import test_release_control_replica as rep  # noqa: E402
import s8_aquatic_load as lo  # noqa: E402
from s8_load_plan import PlanError, source_table_id  # noqa: E402
import test_s8_load_plan as T  # noqa: E402

OLD_LOADER_COMMIT = "20b5e7bd"  # the pre-N1 loader (contract 3: refused at commit after the migration)
RECHECK_RAW = json.dumps({"schema": "s8-overlap-recheck/v1", "params": {},
                          "query": "SELECT jsonb_build_object('n', 1)"}).encode("utf-8")
RECHECK_SHA = hashlib.sha256(RECHECK_RAW).hexdigest()
RECHECK_SUBSTANTIVE = hashlib.sha256(json.dumps({"n": 1}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

ADMIN, MEMBER = rep.ADMIN, rep.MEMBER
ORD_DRA = rep.ORD_DRA
ORD_DRA2 = "00000000-0000-0000-0000-00000000d002"
ORD_SAMPLE = "00000000-0000-0000-0000-00000000a001"
ORD_SAMPLE2 = "00000000-0000-0000-0000-00000000a002"
ORD_EVENT = "00000000-0000-0000-0000-00000000e001"


def _dra(n: int) -> str:
    return f"00000000-0000-4000-8000-0000000{n:05d}"


DRA_CANARY, DRA_OLDPOST, DRA_A, DRA_B, DRA_P = _dra(1), _dra(2), _dra(3), _dra(4), _dra(5)
DRA_RACE1, DRA_RACE2, DRA_LOCK, DRA_DEAD, DRA_DISP = _dra(6), _dra(16), _dra(7), _dra(8), _dra(9)

PRE: dict = {}
_SAVED_IDENTITY = lo.verify_code_identity


JOIN_TIMEOUT = 90   # P3-8: a hung worker thread fails the test instead of hanging the suite


def connect():
    return rep.REPLICA.connect()


def start_thread(target, *args) -> threading.Thread:
    t = threading.Thread(target=target, args=args, daemon=True)   # daemon: never keeps the process alive
    t.start()
    return t


def join_or_fail(tc: unittest.TestCase, *threads: threading.Thread) -> None:
    for t in threads:
        t.join(JOIN_TIMEOUT)
        tc.assertFalse(t.is_alive(), f"worker thread still running after {JOIN_TIMEOUT}s (hang)")


class SqlLog(psycopg2.extensions.cursor):
    """Cursor that records every statement text (to prove which statements a refused run executed)."""
    log: list = []

    def execute(self, sql, params=None):
        SqlLog.log.append(sql if isinstance(sql, str) else sql.decode())
        return super().execute(sql, params)


def cohort(ns_char: str, dra_id: str, *, na: bool = False, pt: bool = False, bounds: bool = True,
           extra_records: list | None = None, edit=None) -> tuple[dict, str, dict]:
    """A synthetic interchange + manifest under its own namespace and DRA (site join not established, so cohorts
    never screen each other). Returns (export, export_sha256, manifest) with the replica overlap pins."""
    e = T.export()
    e["source_document"]["sha256"] = ns_char * 64
    if extra_records:
        e["records"] += extra_records
    m = T.manifest(bounds=bounds)
    m["dra"]["id"] = dra_id
    m["dra"]["site_id"] = None
    m["operation_key"] = f"OP-{ns_char}"
    T.with_refs(e, m, na=na, pt=pt)
    if edit:
        edit(e, m)
    raw = json.dumps(e).encode("utf-8")
    m.update(export_sha256=hashlib.sha256(raw).hexdigest(), overlap_recheck_sha256=RECHECK_SHA,
             overlap_substantive_sha256=RECHECK_SUBSTANTIVE)
    return e, m["export_sha256"], m


def run(conn, e, sha, m, **kw):
    kw.setdefault("overlap_recheck_raw", RECHECK_RAW)
    return lo.run(conn, e, sha, m, **rep.with_expected_start(m, kw))


def dry(e, sha, m) -> dict:
    c = connect()
    try:
        return run(c, e, sha, m)
    finally:
        c.close()


def load(e, sha, m) -> dict:
    c = connect()
    try:
        plan_sha = run(c, e, sha, m)["plan_sha256"]
        return run(c, e, sha, m, apply=True, approved_plan_sha256=plan_sha)
    finally:
        c.close()


def scalar(sql: str, params=None):
    c = connect()
    try:
        with c.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()[0]
    finally:
        c.rollback()
        c.close()


def content_hash(dra: str) -> str:
    return scalar("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))


def samples_of(dra: str) -> list[str]:
    c = connect()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT id::text FROM matrix_map.samples WHERE source_dra_id = %s ORDER BY id", (dra,))
            return [r[0] for r in cur.fetchall()]
    finally:
        c.close()


def as_user(cur, uid: str, email: str = "user@example.invalid") -> None:
    cur.execute("SET LOCAL ROLE authenticated")
    cur.execute("SELECT set_config('request.jwt.claims', %s, true)", (json.dumps({"sub": uid, "email": email}),))


def reset_role(cur) -> None:
    cur.execute("RESET ROLE")
    cur.execute("SELECT set_config('request.jwt.claims', '', true)")


def register(cur, dra: str, content: str | None = None) -> None:
    if content is None:
        cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))
        content = cur.fetchone()[0]
    cur.execute("INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref, statistics_mode,"
                " statistics_authorization_ref, publisher_user_id, content_sha256)"
                " VALUES (%s,'members','AQ-REL-SYN','S3','AQ-STATS-SYN',%s,%s)", (dra, ADMIN, content))


def flip(cur, dra: str, value: bool = True) -> None:
    as_user(cur, ADMIN, "admin@example.invalid")
    cur.execute("SELECT matrix_map.flip_dra_public(%s, %s, %s, 'synthetic reason')", (dra, value, ADMIN))
    reset_role(cur)


def run_old_loader(e: dict, m: dict, user: str = "postgres", password: str = rep.PASSWORD) -> dict:
    """Runs the reviewed pre-N1 loader (git 20b5e7bd, extracted read-only into a temp dir) in a subprocess against
    the local replica. Only its code-identity pin is stubbed (synthetic manifests pin no real commit)."""
    root = HERE.parents[3]
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        for name in ("s8_aquatic_load.py", "s8_load_plan.py"):
            blob = subprocess.run(["git", "-C", str(root), "show", f"{OLD_LOADER_COMMIT}:scripts/matrix-map/s8/{name}"],
                                  capture_output=True, check=True).stdout
            (tdp / name).write_bytes(blob)
        raw = json.dumps(e).encode("utf-8")
        (tdp / "export.json").write_bytes(raw)
        (tdp / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        (tdp / "recheck.json").write_bytes(RECHECK_RAW)
        (tdp / "driver.py").write_text(
            "import hashlib, json, sys\n"
            "sys.path.insert(0, '.')\n"
            "import psycopg2\n"
            "import s8_aquatic_load as lo\n"
            "lo.verify_code_identity = lambda _sha: None\n"
            "raw = open('export.json', 'rb').read()\n"
            "e, m = json.loads(raw), json.loads(open('manifest.json').read())\n"
            "sha, rc = hashlib.sha256(raw).hexdigest(), open('recheck.json', 'rb').read()\n"
            "conn = psycopg2.connect(**json.loads(sys.argv[1]))\n"
            "try:\n"
            "    d = lo.run(conn, e, sha, m, overlap_recheck_raw=rc)\n"
            "    out = lo.run(conn, e, sha, m, apply=True, approved_plan_sha256=d['plan_sha256'], overlap_recheck_raw=rc)\n"
            "    print(json.dumps({'ok': True, 'dra_content_sha256': out['dra_content_sha256']}))\n"
            "except Exception as exc:\n"
            "    print(json.dumps({'ok': False, 'pgcode': getattr(exc, 'pgcode', None), 'error': str(exc)[:400]}))\n"
            "finally:\n"
            "    conn.close()\n", encoding="utf-8")
        dsn = json.dumps({"host": "127.0.0.1", "port": rep.REPLICA.port, "user": user,
                          "password": password, "dbname": "postgres", "options": rep.SESSION_OPTIONS})
        r = subprocess.run([sys.executable, "driver.py", dsn], cwd=td, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"old loader driver failed: {r.stderr[-800:]}")
        return json.loads(r.stdout.strip().splitlines()[-1])


def setUpModule() -> None:  # noqa: N802
    lo.verify_code_identity = lambda _sha: None  # synthetic manifests pin no commit; unit-tested elsewhere
    try:
        rep.REPLICA.start()
        _setup()
    except BaseException:
        try:
            rep.REPLICA.stop()
        finally:
            lo.verify_code_identity = _SAVED_IDENTITY
        raise


def tearDownModule() -> None:  # noqa: N802
    lo.verify_code_identity = _SAVED_IDENTITY
    rep.REPLICA.stop()


def _setup() -> None:
    rep._bootstrap(apply_n1=False)  # M only
    c = connect()
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute("INSERT INTO matrix_map.substances (key, display_name, contaminant_class) VALUES"
                    " ('synthetic_b', 'Synthetic B', 'class_b'), ('synthetic_c', 'Synthetic C', 'class_c')")
        cur.execute("INSERT INTO matrix_map.dras (id, title, citation, site_id, public) VALUES"
                    " (%s, 'Ordinary DRA 2', 'cite', '98', false)", (ORD_DRA2,))
        cur.execute("INSERT INTO matrix_map.samples (id, bnrrm_station_id, station_id, display_name, geometry,"
                    " coordinate_quality_tier, coordinate_source, classification, classification_source, source_dra_id)"
                    " VALUES (%s, 900002, 'X2', 'Located Two', ST_SetSRID(ST_MakePoint(-123.1, 49.1), 4326)::geography,"
                    " 'high', 'surveyed', 'unknown', 'data_unknown', %s)", (ORD_SAMPLE2, ORD_DRA))
        cur.execute("INSERT INTO matrix_map.sample_events (id, sample_id, event_date) VALUES (%s, %s, '2009-02-16')",
                    (ORD_EVENT, ORD_SAMPLE))
        cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit)"
                    " SELECT %s, id, 'sediment', 0.2, 'mg/kg' FROM matrix_map.substances WHERE key = 'synthetic_a'",
                    (ORD_EVENT,))
        cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (ORD_DRA,))
        PRE["ord_hash"] = cur.fetchone()[0]
    c.close()
    # Pre-N1: the N1 loader refuses without the table (fail closed), and writes nothing.
    e, sha, m = cohort("1", DRA_CANARY)
    conn = connect()
    try:
        run(conn, e, sha, m)
    except PlanError as exc:
        PRE["absent_refusal"] = str(exc)
    finally:
        conn.close()
    # Pre-N1: the pre-N1 loader loads a synthetic canary (two S8 measurements, no positions).
    PRE["canary"] = run_old_loader(e, m)
    PRE["canary_inputs"] = (e, sha, m)
    PRE["canary_hash_pre"] = content_hash(DRA_CANARY)
    c = connect()
    c.autocommit = True
    with c.cursor() as cur:
        rep.apply_n1_migration(cur)
    c.close()
    # Post-migration hashes, captured before any test runs (tests later backfill the canary).
    PRE["ord_hash_post"] = content_hash(ORD_DRA)
    PRE["canary_hash_post"] = content_hash(DRA_CANARY)


# ------------------------------------------------------------------------------------------------------------
class MigrationTests(unittest.TestCase):
    def test_pre_migration_loader_refuses_without_table(self):
        self.assertIn("source_positions does not exist", PRE.get("absent_refusal", ""))
        self.assertTrue(PRE["canary"]["ok"], PRE["canary"])

    def test_existing_hashes_unchanged_by_migration(self):
        # Contract 3: no positions -> segment NULL -> byte-identical hash (the canary's AUDITED hash included).
        self.assertEqual(PRE["ord_hash_post"], PRE["ord_hash"])
        self.assertEqual(PRE["canary_hash_post"], PRE["canary_hash_pre"])
        self.assertEqual(PRE["canary_hash_post"], PRE["canary"]["dra_content_sha256"])   # the audited hash

    def test_grants_and_force_rls(self):
        c = connect()
        try:
            with c.cursor() as cur:
                cur.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
                            " WHERE oid = 'matrix_map.source_positions'::regclass")
                self.assertEqual(cur.fetchone(), (True, True))
                for role, sql in (("authenticated", "SELECT count(*) FROM matrix_map.source_positions"),
                                  ("anon", "SELECT count(*) FROM matrix_map.source_positions"),
                                  ("service_role", "SELECT count(*) FROM matrix_map.source_positions"),
                                  ("matrix_map_owner", "INSERT INTO matrix_map.source_positions (source_occurrence_id)"
                                                       " VALUES ('x')"),
                                  ("matrix_map_owner", "UPDATE matrix_map.source_positions SET notes = 'x'"),
                                  ("service_role", "DELETE FROM matrix_map.source_positions")):
                    cur.execute("SAVEPOINT sp")
                    if role == "authenticated":
                        as_user(cur, ADMIN)   # even an admin: no privilege on the table
                    else:
                        cur.execute(f"SET LOCAL ROLE {role}")
                    with self.subTest(role=role, sql=sql[:30]), \
                            self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                        cur.execute(sql)
                    cur.execute("ROLLBACK TO SAVEPOINT sp")
                    reset_role(cur)
                cur.execute("SET LOCAL ROLE matrix_map_owner")
                cur.execute("SELECT count(*) FROM matrix_map.source_positions")  # SELECT is granted (BYPASSRLS)
                reset_role(cur)
        finally:
            c.rollback()
            c.close()

    def test_replaced_function_grant_postcondition(self):
        """P3-2: the migration's SECTION 3f refuses (42501, whole file aborts) if any role other than the owner,
        postgres and supabase_admin holds EXECUTE on the two replaced functions. Two-sided on the live ACL."""
        text = rep.N1_MIGRATION.read_text(encoding="utf-8")
        i = text.index("-- 3f.")
        block = text[text.index("DO $$", i):text.index("$$;", text.index("DO $$", i) + 5) + 3]
        self.assertIn("N1 precondition: unexpected EXECUTE grantees", block)
        c = connect()
        try:
            with c.cursor() as cur:
                for fn in lo.N1_REPLACED_FUNCTIONS:
                    cur.execute("SELECT proacl::text FROM pg_proc WHERE oid = %s::regprocedure", (fn,))
                    self.assertEqual(cur.fetchone()[0], "{matrix_map_owner=X/matrix_map_owner}")
                cur.execute(block)   # the steady state passes
                for grantee in ("service_role", "authenticated", "PUBLIC"):
                    cur.execute("SAVEPOINT g")
                    cur.execute(f"GRANT EXECUTE ON FUNCTION matrix_map.serialize_substance_write_with_release() TO {grantee}")
                    with self.subTest(grantee=grantee), self.assertRaises(psycopg2.errors.InsufficientPrivilege) as ctx:
                        cur.execute(block)
                    self.assertIn("unexpected EXECUTE grantees", str(ctx.exception))
                    cur.execute("ROLLBACK TO SAVEPOINT g")
                cur.execute("SAVEPOINT g")   # postgres (live applier) and supabase_admin are allowed
                cur.execute("DO $x$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supabase_admin') THEN"
                            " CREATE ROLE supabase_admin NOLOGIN; END IF; END $x$")
                cur.execute("GRANT EXECUTE ON FUNCTION matrix_map.dra_release_content_sha256(uuid) TO postgres,"
                            " supabase_admin")
                cur.execute(block)
                cur.execute("ROLLBACK TO SAVEPOINT g")
        finally:
            c.rollback()
            c.close()

    def test_constraint_triggers_exist_deferred(self):
        c = connect()
        with c.cursor() as cur:
            cur.execute("SELECT t.tgname, t.tgdeferrable, t.tginitdeferred, t.tgconstraint <> 0 FROM pg_trigger t"
                        " WHERE t.tgrelid = 'matrix_map.measurements'::regclass"
                        " AND t.tgname LIKE 'trg_measurements_source_position_%' ORDER BY 1")
            self.assertEqual(cur.fetchall(), [("trg_measurements_source_position_insert", True, True, True),
                                              ("trg_measurements_source_position_update", True, True, True)])
        c.close()

    def test_check_constraints_both_directions(self):
        """CHECKs proven with triggers bypassed (replica role, superuser-only; constraints still apply)."""
        ns = "f" * 64
        e, sha, m = cohort("a", _dra(31), na=True)
        load(e, sha, m)
        ev = scalar("SELECT e.id::text FROM matrix_map.sample_events e JOIN matrix_map.samples s ON s.id = e.sample_id"
                    " WHERE s.source_dra_id = %s", (_dra(31),))
        mid = scalar("SELECT m.id::text FROM matrix_map.measurements m WHERE m.sample_event_id = %s LIMIT 1", (ev,))
        good = {"source_occurrence_id": f"{ns}:X1", "sample_event_id": ev, "position_kind": "NOT_ANALYZED",
                "measurement_id": None, "source_table_id": source_table_id(ns, 1, "T1"), "source_table_label": "T1",
                "source_analyte_id": "s8:col:1", "printed_analyte": "Analyte", "printed_text": "NA",
                "printed_threshold": None, "printed_unit": None, "source_origin": "S8_NEW",
                "source_adjudication_ref": "ADJ", "release_disposition_ref": "REL",
                "source_position": json.dumps({"page": 1, "table": "T1", "row_index": 0, "physical_column_index": 1}),
                "original_line_sha256": "d" * 64}
        cases = (
            ("source_positions_measured_link_check", {"position_kind": "MEASURED"}),          # MEASURED, no link
            ("source_positions_measured_link_check", {"measurement_id": mid}),                # NA with a link
            ("source_positions_printed_less_than_check", {"position_kind": "PRINTED_LESS_THAN", "printed_text": "0.1",
                                                          "printed_threshold": "0.1", "printed_unit": "mg/kg"}),
            # codex sol P2: a NULL threshold must not pass the CHECK ('>= 0' on NULL is UNKNOWN, which a CHECK passes).
            ("source_positions_printed_less_than_check", {"position_kind": "PRINTED_LESS_THAN", "printed_text": "<0.1",
                                                          "printed_threshold": None, "printed_unit": "mg/kg"}),
            ("source_positions_not_analyzed_check", {"printed_unit": "mg/kg"}),
            ("source_positions_table_id_check", {"source_table_id": source_table_id(ns, 1, "T2")}),
            ("source_positions_table_id_check", {"source_table_id": source_table_id("e" * 64, 1, "T1")}),
            ("source_positions_analyte_id_check", {"source_analyte_id": "s8:col:2"}),
            ("source_positions_occurrence_key_check", {"source_occurrence_id": "src:X1"}),
            ("source_positions_printed_text_nonblank", {"printed_text": "  "}),
            ("source_positions_interpretation_check", {"source_origin": "REUSED_S7"}),
            ("source_positions_position_shape_check", {"source_position": json.dumps(
                {"page": "1", "table": "T1", "row_index": 0, "physical_column_index": 1})}),
        )
        c = connect()
        try:
            with c.cursor() as cur:
                cur.execute("SET session_replication_role = replica")
                cols = list(good)
                sql = (f"INSERT INTO matrix_map.source_positions ({', '.join(cols)}) VALUES "
                       f"({', '.join('%s::jsonb' if k == 'source_position' else '%s' for k in cols)})")
                cur.execute("SAVEPOINT sp")
                cur.execute(sql, [good[k] for k in cols])   # the base row satisfies every CHECK
                cur.execute("ROLLBACK TO SAVEPOINT sp")
                for name, change in cases:
                    row = dict(good, **change)
                    cur.execute("SAVEPOINT sp")
                    with self.subTest(check=name, change=change), \
                            self.assertRaises(psycopg2.errors.CheckViolation) as ctx:
                        cur.execute(sql, [row[k] for k in cols])
                    self.assertEqual(ctx.exception.diag.constraint_name, name)
                    cur.execute("ROLLBACK TO SAVEPOINT sp")
        finally:
            c.rollback()
            c.close()


# ------------------------------------------------------------------------------------------------------------
class LoaderTests(unittest.TestCase):
    def test_old_loader_refused_at_commit_after_migration(self):
        e, sha, m = cohort("2", DRA_OLDPOST)
        before = scalar("SELECT count(*) FROM matrix_map.measurements")
        out = run_old_loader(e, m)
        self.assertFalse(out["ok"], out)
        if getattr(rep, "_group4a_installed", False):
            # run_s8_replica_suite --after-group4a: the pre-N1 loader resolves the dropped
            # fetch_samples_with_hidden_summary(jsonb) and is refused earlier, before any write.
            self.assertEqual(out["pgcode"], "42883")
            self.assertIn("fetch_samples_with_hidden_summary(jsonb)", out["error"])
        else:
            self.assertEqual(out["pgcode"], "23514")
            self.assertIn("no MEASURED source position", out["error"])
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.dras WHERE id = %s", (DRA_OLDPOST,)), 0)
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.measurements"), before)

    def test_load_writes_positions_by_kind_and_replays(self):
        extra = [T._rec("N1", "EV-1", "AN-B", "NOT_ANALYZED", None, line=11)]
        e, sha, m = cohort("3", DRA_A, na=True, pt=True, bounds=False, extra_records=extra)
        out = load(e, sha, m)
        self.assertTrue(out["readback"]["ok"])
        # P3-5: the apply output (and the audit row) record the server version and the pin result.
        self.assertEqual(out["preflight"]["n1_pin_check"], "MATCH")
        self.assertEqual((out["preflight"]["n1_functions_pinned"], out["preflight"]["n1_triggers_pinned"]), (9, 10))
        self.assertEqual(out["preflight"]["server_version_num"] // 10000, 17)
        self.assertEqual(scalar("SELECT args_summary -> 'preflight' ->> 'server_version' FROM matrix_map.service_role_audit"
                                " WHERE args_summary ->> 'dra_id' = %s", (DRA_A,)), out["preflight"]["server_version"])
        self.assertEqual(out["positions_by_kind"], {"inserted": {"MEASURED": 1, "NOT_ANALYZED": 2,
                                                                 "PRINTED_LESS_THAN": 1},
                                                    "updated_to_measured": 0, "matched": 0})
        self.assertEqual(out["coverage_refs"], {"d1_destination_ref": T.D1_REF, "na_record_permission_ref": T.NA_REF,
                                                "printed_threshold_representation_ref": T.PT_REF})
        ns = "3" * 64
        c = connect()
        with c.cursor() as cur:
            cur.execute("SELECT split_part(p.source_occurrence_id, ':', 2), p.position_kind, p.printed_text,"
                        " p.printed_threshold::text, p.printed_unit, p.substance_id IS NULL, p.measurement_id IS NULL,"
                        " p.source_table_id, p.source_analyte_id FROM matrix_map.source_positions p"
                        " WHERE p.source_occurrence_id LIKE %s ORDER BY 1", (ns + ":%",))
            rows = cur.fetchall()
            cur.execute("SELECT affected_rows FROM matrix_map.service_role_audit WHERE args_summary ->> 'dra_id' = %s",
                        (DRA_A,))
            self.assertEqual(cur.fetchone()[0], 1 + 1 + 1 + 1 + 4)   # dra, sample, event, measurement, 4 positions
        c.close()
        tid = source_table_id(ns, 1, "T1")
        self.assertEqual(rows, [
            ("N1", "NOT_ANALYZED", "NA", None, None, True, True, tid, "s8:col:2"),
            ("R1", "PRINTED_LESS_THAN", "<0.050", "0.050", "mg/kg", True, True, tid, "s8:col:1"),
            ("R2", "MEASURED", "0.31", None, "mg/kg", False, False, tid, "s8:col:2"),
            ("R3", "NOT_ANALYZED", "NA", None, None, True, True, tid, "s8:col:1")])
        # No numeric NA anywhere: the NA and printed-less-than keys never became measurements.
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.measurements WHERE source_occurrence_id LIKE %s",
                                (ns + ":%",)), 1)
        replay = dry(e, sha, m)["counts"]
        self.assertEqual((replay["positions_insert"], replay["positions_matched"], replay["measurements_insert"]),
                         (0, 4, 0))

    def test_canary_backfill_publication_guard_and_hash(self):
        e, sha, m = PRE["canary_inputs"]
        h_old = content_hash(DRA_CANARY)
        c = connect()
        try:
            with c.cursor() as cur:   # unbackfilled canary: publication refused even with a matching registration
                register(cur, DRA_CANARY, h_old)
                with self.assertRaises(psycopg2.Error) as ctx:
                    flip(cur, DRA_CANARY)
                self.assertIn("without their MEASURED source position", str(ctx.exception))
        finally:
            c.rollback()
            c.close()
        out = load(e, sha, m)   # the N1 loader backfills (measurements replay-matched)
        self.assertEqual((out["counts"]["measurements_insert"], out["counts"]["pre_existing_matched"],
                          out["counts"]["positions_insert_measured"]), (0, 2, 2))
        self.assertTrue(out["readback"]["ok"])
        h_new = content_hash(DRA_CANARY)
        self.assertNotEqual(h_new, h_old)   # disclosed: backfill changes the canary hash
        self.assertEqual(out["dra_content_sha256"], h_new)
        c = connect()
        try:
            with c.cursor() as cur:
                cur.execute("SAVEPOINT a")
                register(cur, DRA_CANARY, h_old)   # an old (pre-backfill) registration fails the hash check
                with self.assertRaises(psycopg2.Error) as ctx:
                    flip(cur, DRA_CANARY)
                self.assertIn("content changed", str(ctx.exception))
                cur.execute("ROLLBACK TO SAVEPOINT a")
                register(cur, DRA_CANARY, h_new)   # re-registration against the backfilled content publishes
                flip(cur, DRA_CANARY)
                cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (DRA_CANARY,))
                self.assertTrue(cur.fetchone()[0])
        finally:
            c.rollback()
            c.close()

    def test_coverage_edit_changes_hash_and_refuses_flip(self):
        e, sha, m = cohort("b", _dra(32), na=True)
        load(e, sha, m)
        c = connect()
        try:
            with c.cursor() as cur:
                register(cur, _dra(32))
                cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                cur.execute("UPDATE matrix_map.source_positions SET notes = 'edited' WHERE source_occurrence_id = %s",
                            ("b" * 64 + ":R3",))
                cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
                with self.assertRaises(psycopg2.Error) as ctx:
                    flip(cur, _dra(32))
                self.assertIn("content changed", str(ctx.exception))
        finally:
            c.rollback()
            c.close()

    def test_printed_less_than_to_measured_lifecycle(self):
        e, sha, m = cohort("4", DRA_B, pt=True, bounds=False)
        first = load(e, sha, m)
        self.assertEqual(first["positions_by_kind"]["inserted"]["PRINTED_LESS_THAN"], 1)
        e2, sha2, m2 = cohort("4", DRA_B, pt=True, bounds=True)   # after B4: the bound becomes a measurement
        out = load(e2, sha2, m2)
        self.assertEqual((out["counts"]["measurements_insert"], out["counts"]["positions_update"],
                          out["counts"]["positions_insert"]), (1, 1, 0))
        self.assertTrue(out["readback"]["ok"])
        c = connect()
        with c.cursor() as cur:
            cur.execute("SELECT p.position_kind, p.printed_threshold, p.printed_text, p.printed_unit,"
                        " m.source_occurrence_id = p.source_occurrence_id, m.censored, p.substance_id = m.substance_id"
                        " FROM matrix_map.source_positions p JOIN matrix_map.measurements m ON m.id = p.measurement_id"
                        " WHERE p.source_occurrence_id = %s", ("4" * 64 + ":R1",))
            self.assertEqual(cur.fetchone(), ("MEASURED", None, "<0.050", "mg/kg", True, True, True))
        c.close()

    def test_two_transactions_one_key_one_fails(self):
        """PK race at the database: two transactions insert one key; the second fails (23505)."""
        e, sha, m = cohort("c", _dra(33), na=True)
        load(e, sha, m)
        e2, sha2, m2 = cohort("d", _dra(34), na=True)
        load(e2, sha2, m2)
        ns = "9" * 64
        key = f"{ns}:RACE"
        events = {}
        for d in (_dra(33), _dra(34)):
            events[d] = scalar("SELECT e.id::text FROM matrix_map.sample_events e JOIN matrix_map.samples s"
                               " ON s.id = e.sample_id WHERE s.source_dra_id = %s", (d,))
        sql = ("INSERT INTO matrix_map.source_positions (source_occurrence_id, sample_event_id, position_kind,"
               " source_table_id, source_table_label, source_analyte_id, printed_analyte, printed_text, source_origin,"
               " source_adjudication_ref, release_disposition_ref, source_position, original_line_sha256)"
               " VALUES (%s,%s,'NOT_ANALYZED',%s,'T1','s8:col:5','Analyte race','NA','S8_NEW','ADJ','REL',"
               " '{\"page\":1,\"table\":\"T1\",\"row_index\":99,\"physical_column_index\":5}'::jsonb, %s)")
        a, b = connect(), connect()
        outcome = {}
        try:
            with a.cursor() as ac:
                ac.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                ac.execute(sql, (key, events[_dra(33)], source_table_id(ns, 1, "T1"), "d" * 64))

                def second():
                    try:
                        with b.cursor() as bc:
                            bc.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                            bc.execute(sql, (key, events[_dra(34)], source_table_id(ns, 1, "T1"), "d" * 64))
                        b.commit()
                        outcome["ok"] = True
                    except psycopg2.Error as exc:
                        b.rollback()
                        outcome["err"] = exc.pgcode
                t = start_thread(second)
                time.sleep(1.0)
                self.assertEqual(outcome, {})   # the second insert waits on the first's key
                a.commit()
                join_or_fail(self, t)
            self.assertEqual(outcome, {"err": "23505"})
        finally:
            a.close()
            b.close()
            w = connect()
            w.autocommit = True
            with w.cursor() as cur:   # test-only cleanup of the committed race row (replica superuser)
                cur.execute("SET session_replication_role = replica")
                cur.execute("DELETE FROM matrix_map.source_positions WHERE source_occurrence_id = %s", (key,))
                cur.execute("RESET session_replication_role")
            w.close()

    def test_two_loaders_same_keys_second_refused(self):
        """Two loads of one namespace into two DRAs: the second waits on the table locks, then refuses."""
        e1, sha1, m1 = cohort("6", DRA_RACE1, na=True)
        e2, sha2, m2 = cohort("6", DRA_RACE2, na=True)
        p1, p2 = dry(e1, sha1, m1)["plan_sha256"], dry(e2, sha2, m2)["plan_sha256"]
        started, release = threading.Event(), threading.Event()
        orig = lo.apply_plan
        state = {"paused": False}

        def paused_apply(*a, **k):
            out = orig(*a, **k)
            if not state["paused"]:
                state["paused"] = True
                started.set()
                release.wait(60)
            return out
        outcome = {}

        def loader(tag, e, sha, m, ps):
            c = connect()
            try:
                run(c, e, sha, m, apply=True, approved_plan_sha256=ps)
                outcome[tag] = "ok"
            except Exception as exc:  # noqa: BLE001
                outcome[tag] = exc
            finally:
                c.close()
        lo.apply_plan = paused_apply
        try:
            t1 = start_thread(loader, "first", e1, sha1, m1, p1)
            self.assertTrue(started.wait(30))
            t2 = start_thread(loader, "second", e2, sha2, m2, p2)
            time.sleep(1.0)
            self.assertNotIn("second", outcome)   # blocked on the first load's locks
            release.set()
            join_or_fail(self, t1, t2)
        finally:
            release.set()
            lo.apply_plan = orig
        self.assertEqual(outcome["first"], "ok")
        self.assertIsInstance(outcome["second"], PlanError)
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.dras WHERE id = %s", (DRA_RACE2,)), 0)
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.source_positions WHERE source_occurrence_id LIKE %s",
                                ("6" * 64 + ":%",)), 3)

    def test_concurrent_writers_on_an_ordinary_dra_block_until_the_load_commits(self):
        e, sha, m = cohort("7", DRA_LOCK, na=True)
        plan_sha = dry(e, sha, m)["plan_sha256"]
        started, release = threading.Event(), threading.Event()
        orig = lo.apply_plan

        def paused_apply(*a, **k):
            out = orig(*a, **k)
            started.set()
            release.wait(60)
            return out
        outcome = {}

        def loader():
            c = connect()
            try:
                outcome["out"] = run(c, e, sha, m, apply=True, approved_plan_sha256=plan_sha)
            except Exception as exc:  # noqa: BLE001
                outcome["exc"] = exc
            finally:
                c.close()
        writes = (("UPDATE matrix_map.sample_events SET event_date = event_date WHERE id = %s", (ORD_EVENT,)),
                  ("UPDATE matrix_map.samples SET station_id = station_id WHERE id = %s", (ORD_SAMPLE,)),
                  ("UPDATE matrix_map.dras SET title = title WHERE id = %s", (ORD_DRA,)),
                  ("UPDATE matrix_map.substances SET contaminant_class = contaminant_class WHERE key = 'synthetic_a'",
                   None),
                  ("UPDATE matrix_map.measurements SET value = value WHERE sample_event_id = %s", (ORD_EVENT,)))
        lo.apply_plan = paused_apply
        try:
            t = start_thread(loader)
            self.assertTrue(started.wait(30))
            w = connect()
            try:
                with w.cursor() as cur:
                    cur.execute("SET lock_timeout = '1s'")
                    for sql, params in writes:
                        cur.execute("SAVEPOINT sp")
                        with self.subTest(sql=sql[:40]), self.assertRaises(psycopg2.errors.LockNotAvailable):
                            cur.execute(sql, params)
                        cur.execute("ROLLBACK TO SAVEPOINT sp")
                    cur.execute("SELECT count(*) FROM matrix_map.samples")   # readers are not blocked
            finally:
                w.rollback()
                w.close()
        finally:
            release.set()
            lo.apply_plan = orig
        join_or_fail(self, t)
        self.assertTrue(outcome["out"]["readback"]["ok"], outcome)
        w = connect()   # after the commit the same writes go through
        try:
            with w.cursor() as cur:
                cur.execute("SET lock_timeout = '1s'")
                for sql, params in writes:
                    cur.execute(sql, params)
        finally:
            w.rollback()
            w.close()

    def test_deadlock_victim_is_a_refusal_with_nothing_written(self):
        e, sha, m = cohort("8", DRA_DEAD, na=True)
        plan_sha = dry(e, sha, m)["plan_sha256"]
        before = scalar("SELECT count(*) FROM matrix_map.source_positions")
        other = connect()
        outcome = {}

        def loader():
            c = connect()
            try:
                run(c, e, sha, m, apply=True, approved_plan_sha256=plan_sha)
                outcome["ok"] = True
            except Exception as exc:  # noqa: BLE001
                outcome["exc"] = exc
            finally:
                c.close()
        try:
            with other.cursor() as oc:
                oc.execute("SET deadlock_timeout = '30s'")   # the loader detects the cycle first and is the victim
                oc.execute("SET statement_timeout = '60s'")
                oc.execute("UPDATE matrix_map.samples SET station_id = station_id WHERE id = %s", (ORD_SAMPLE,))
                t = start_thread(loader)
                time.sleep(0.6)   # the loader holds dras and waits for samples
                oc.execute("UPDATE matrix_map.dras SET title = title WHERE id = %s", (ORD_DRA,))  # waits: a cycle
                join_or_fail(self, t)
        finally:
            other.rollback()
            other.close()
        self.assertNotIn("ok", outcome)
        self.assertEqual(getattr(outcome["exc"], "pgcode", None), "40P01")
        self.assertIn("40P01", lo.LOCK_REFUSAL_SQLSTATES)
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.dras WHERE id = %s", (DRA_DEAD,)), 0)
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.source_positions"), before)

    def test_pins_refuse_on_mismatch(self):
        e, sha, m = cohort("5", _dra(35), na=True)
        self.assertEqual(dry(e, sha, m)["counts"]["positions_insert"], 3)
        fn = "matrix_map.enforce_source_position_linkage()"
        original = scalar("SELECT pg_get_functiondef(%s::regprocedure)", (fn,))
        tampers = (
            ("function body", original.replace("RETURN NEW;\nEND;", "RETURN NEW; -- tampered\nEND;", 1), original),
            ("trigger disabled", "ALTER TABLE matrix_map.source_positions DISABLE TRIGGER trg_source_positions_no_delete",
             "ALTER TABLE matrix_map.source_positions ENABLE TRIGGER trg_source_positions_no_delete"),
            ("grant widened", "GRANT SELECT ON matrix_map.source_positions TO authenticated",
             "REVOKE SELECT ON matrix_map.source_positions FROM authenticated"),
            ("force rls off", "ALTER TABLE matrix_map.source_positions NO FORCE ROW LEVEL SECURITY",
             "ALTER TABLE matrix_map.source_positions FORCE ROW LEVEL SECURITY"),
            ("rpc to anon", "GRANT EXECUTE ON FUNCTION matrix_map.fetch_coverage_with_release_state(uuid[], text[],"
             " text[], integer, integer) TO anon", "REVOKE EXECUTE ON FUNCTION"
             " matrix_map.fetch_coverage_with_release_state(uuid[], text[], text[], integer, integer) FROM anon"),
            ("hash function to service_role", "GRANT EXECUTE ON FUNCTION matrix_map.dra_release_content_sha256(uuid)"
             " TO service_role", "REVOKE EXECUTE ON FUNCTION matrix_map.dra_release_content_sha256(uuid) FROM service_role"),
            ("trigger dropped", "DROP TRIGGER trg_samples_reparent_guard ON matrix_map.samples",
             "CREATE TRIGGER trg_samples_reparent_guard BEFORE UPDATE OF source_dra_id ON matrix_map.samples"
             " FOR EACH ROW WHEN (NEW.source_dra_id IS DISTINCT FROM OLD.source_dra_id)"
             " EXECUTE FUNCTION matrix_map.refuse_reparent_with_source_positions()"),
        )
        w = connect()
        w.autocommit = True
        try:
            for name, tamper, restore in tampers:
                self.assertNotEqual(tamper, restore)
                with w.cursor() as cur:
                    cur.execute(tamper)
                try:
                    with self.subTest(tamper=name), self.assertRaisesRegex(PlanError, "N1 pin mismatch"):
                        dry(e, sha, m)
                finally:
                    with w.cursor() as cur:
                        cur.execute(restore)
            self.assertEqual(dry(e, sha, m)["counts"]["positions_insert"], 3)   # restored: accepted again
        finally:
            w.close()

    def test_pin_mismatch_refuses_before_any_lock_or_overlap_recheck(self):
        """P3-3: with a tampered pin, dry-run and apply refuse BEFORE the advisory lock, the six table locks, the DRA
        row lock and the overlap re-check: under a blocker holding the DRA advisory lock and ROW EXCLUSIVE on dras
        the refusal is immediate (no 10 s lock wait, no 55P03) and no lock/re-check statement was executed.
        Two-sided: with the pin restored the same apply waits on the blocker and refuses with 55P03."""
        dra = _dra(35)
        e, sha, m = cohort("5", dra, na=True)
        fn = "matrix_map.enforce_source_position_linkage()"
        original = scalar("SELECT pg_get_functiondef(%s::regprocedure)", (fn,))
        lock_markers = ("pg_advisory_xact_lock", "LOCK TABLE", "FOR UPDATE", "jsonb_build_object('n', 1)")

        def logged_run(apply: bool):
            SqlLog.log = []
            c = rep.REPLICA.connect(cursor_factory=SqlLog)
            t0 = time.monotonic()
            try:
                run(c, e, sha, m, apply=apply, approved_plan_sha256="0" * 64)
                return None, time.monotonic() - t0, list(SqlLog.log)
            except Exception as exc:  # noqa: BLE001 - the test inspects the refusal
                return exc, time.monotonic() - t0, list(SqlLog.log)
            finally:
                c.close()
        w, blocker = connect(), connect()
        w.autocommit = True
        try:
            with w.cursor() as cur:
                cur.execute(original.replace("RETURN NEW;\nEND;", "RETURN NEW; -- tampered\nEND;", 1))
            with blocker.cursor() as bc:
                bc.execute("SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s, 0))",
                           (dra,))
                bc.execute("LOCK TABLE matrix_map.dras IN ROW EXCLUSIVE MODE")
            for apply in (False, True):
                exc, elapsed, log = logged_run(apply)
                with self.subTest(apply=apply):
                    self.assertIsInstance(exc, PlanError)
                    self.assertIn("N1 pin mismatch", str(exc))
                    self.assertIn("(server_version ", str(exc))
                    self.assertLess(elapsed, 5.0)
                    self.assertTrue(any("pg_get_functiondef" in q for q in log))   # the pins were read
                    self.assertFalse([q for q in log if any(k in q for k in lock_markers)], log)
            with w.cursor() as cur:
                cur.execute(original)
            exc, elapsed, log = logged_run(True)   # restored pins: now the apply reaches the locks and waits
            self.assertEqual(getattr(exc, "pgcode", None), "55P03", exc)
            self.assertGreaterEqual(elapsed, 9.0)
            self.assertTrue(any("pg_advisory_xact_lock" in q for q in log))
        finally:
            blocker.rollback()
            blocker.close()
            with w.cursor() as cur:
                cur.execute(original)
            w.close()
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.dras WHERE id = %s", (dra,)), 0)


# ------------------------------------------------------------------------------------------------------------
class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = "e" * 64
        e, sha, m = cohort("e", _dra(36), na=True)
        load(e, sha, m)
        cls.dra = _dra(36)
        cls.sample = samples_of(cls.dra)[0]
        cls.event = scalar("SELECT id::text FROM matrix_map.sample_events WHERE sample_id = %s", (cls.sample,))
        cls.r2_measurement = scalar("SELECT id::text FROM matrix_map.measurements WHERE source_occurrence_id = %s",
                                    (cls.ns + ":R2",))

    def setUp(self):
        self.conn = connect()
        self.cur = self.conn.cursor()

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def loader(self, on: bool = True):
        self.cur.execute("SELECT set_config('matrix_map.release_control_write', %s, true)", ("loader" if on else "",))

    def refused(self, sql, params=None, *, pgcode=None, text=None):
        self.cur.execute("SAVEPOINT sp")
        with self.assertRaises(psycopg2.Error) as ctx:
            self.cur.execute(sql, params)
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
        if pgcode:
            self.assertEqual(ctx.exception.pgcode, pgcode, str(ctx.exception))
        if text:
            self.assertIn(text, str(ctx.exception))

    def immediate_ok(self, sql, params=None):
        self.cur.execute(sql, params)
        self.cur.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_content_trigger_refuses_writes_outside_the_loader(self):
        key = self.ns + ":R3"
        self.refused("UPDATE matrix_map.source_positions SET notes = 'x' WHERE source_occurrence_id = %s", (key,),
                     pgcode="42501", text="reviewed loader")
        self.loader()
        self.cur.execute("UPDATE matrix_map.source_positions SET notes = 'x' WHERE source_occurrence_id = %s", (key,))
        self.assertEqual(self.cur.rowcount, 1)   # the loader may (inside its operation)

    def test_delete_and_truncate_refused_in_every_state(self):
        self.loader()
        self.refused("DELETE FROM matrix_map.source_positions WHERE source_occurrence_id = %s", (self.ns + ":R3",),
                     pgcode="42501", text="never deleted")
        self.refused("TRUNCATE matrix_map.source_positions", pgcode="42501", text="never deleted")
        self.refused("DELETE FROM matrix_map.measurements WHERE id = %s", (self.r2_measurement,))  # FK RESTRICT

    def test_linkage_trigger(self):
        self.loader()
        tid = source_table_id(self.ns, 1, "T1")
        base = ("INSERT INTO matrix_map.source_positions (source_occurrence_id, sample_event_id, position_kind,"
                " measurement_id, source_table_id, source_table_label, source_analyte_id, printed_analyte, substance_id,"
                " printed_text, source_origin, source_adjudication_ref, release_disposition_ref, source_position,"
                " original_line_sha256) VALUES (%s,%s,%s,%s,%s,'T1','s8:col:7','Analyte Q',%s,'NA','S8_NEW','ADJ',"
                " 'REL', %s::jsonb, %s)")
        pos = json.dumps({"page": 1, "table": "T1", "row_index": 70, "physical_column_index": 7})
        # A non-MEASURED position may not reuse a measurement key.
        self.refused(base, (self.ns + ":R2", self.event, "NOT_ANALYZED", None, tid, None, pos, "d" * 64),
                     text="is a measurement key")
        # A position outside a release-controlled DRA is refused.
        self.refused(base, (self.ns + ":Q1", ORD_EVENT, "NOT_ANALYZED", None, tid, None, pos, "d" * 64),
                     text="release-controlled DRA")
        # Two-sided: a fresh NA key in the controlled DRA is accepted.
        self.cur.execute("SAVEPOINT ok")
        self.cur.execute(base, (self.ns + ":Q2", self.event, "NOT_ANALYZED", None, tid, None, pos, "d" * 64))
        self.cur.execute("ROLLBACK TO SAVEPOINT ok")
        # Lineage is frozen; NOT_ANALYZED never becomes MEASURED.
        key = self.ns + ":R3"
        self.refused("UPDATE matrix_map.source_positions SET printed_text = 'n/a' WHERE source_occurrence_id = %s",
                     (key,), text="immutable")
        self.refused("UPDATE matrix_map.source_positions SET position_kind = 'MEASURED', measurement_id = %s"
                     " WHERE source_occurrence_id = %s", (self.r2_measurement, key),
                     text="PRINTED_LESS_THAN -> MEASURED")
        # A MEASURED position must match its measurement (substance / provenance).
        self.refused("UPDATE matrix_map.source_positions SET substance_id = NULL WHERE source_occurrence_id = %s",
                     (self.ns + ":R2",), text="does not match its measurement")

    def test_both_constraint_triggers_fire(self):
        sub_b = scalar("SELECT id::text FROM matrix_map.substances WHERE key = 'synthetic_b'")
        sub_a = scalar("SELECT id::text FROM matrix_map.substances WHERE key = 'synthetic_a'")
        ins = ("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
               " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref)"
               " VALUES (%s, %s, 'sediment', 1, 'mg/kg', %s, 'S8_NEW', 'ADJ', 'REL')")
        cases = (
            ("insert without position", ins, (self.event, sub_b, self.ns + ":NEW1"), "no MEASURED source position"),
            ("update substance", "UPDATE matrix_map.measurements SET substance_id = %s WHERE id = %s",
             (sub_a, self.r2_measurement), "no longer matches its linked source position"),
            ("key to NULL", "UPDATE matrix_map.measurements SET source_occurrence_id = NULL, source_origin = NULL"
             " WHERE id = %s", (self.r2_measurement,), "no longer matches its linked source position"),
            ("key change", "UPDATE matrix_map.measurements SET source_occurrence_id = %s WHERE id = %s",
             (self.ns + ":R2b", self.r2_measurement), "no longer matches its linked source position"),
            ("provenance change", "UPDATE matrix_map.measurements SET source_adjudication_ref = 'OTHER' WHERE id = %s",
             (self.r2_measurement,), "no longer matches its linked source position"),
        )
        for name, sql, params, text in cases:
            with self.subTest(case=name):
                self.conn.rollback()
                self.loader()
                with self.assertRaises(psycopg2.Error) as ctx:
                    self.cur.execute(sql, params)
                    self.cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                self.assertEqual(ctx.exception.pgcode, "23514", str(ctx.exception))
                self.assertIn(text, str(ctx.exception))
        # Also at COMMIT (deferred): an S8 measurement without its position never commits.
        c = connect()
        try:
            with c.cursor() as cur:
                cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                cur.execute(ins, (self.event, sub_b, self.ns + ":NEW2"))
            with self.assertRaises(psycopg2.errors.CheckViolation):
                c.commit()
        finally:
            c.rollback()
            c.close()
        # Unaffected: a non-S8 key in the controlled DRA, and an S8-shaped key on an ordinary DRA.
        self.conn.rollback()
        self.loader()
        self.immediate_ok(ins, (self.event, sub_b, "othersource:OCC-9"))
        self.immediate_ok(ins, (ORD_EVENT, sub_b, "e" * 64 + ":ORDINARY"))
        self.immediate_ok("UPDATE matrix_map.measurements SET value = 2 WHERE id = %s", (self.r2_measurement,))

    def test_reparent_guards(self):
        self.loader()
        self.refused("UPDATE matrix_map.sample_events SET sample_id = %s WHERE id = %s", (ORD_SAMPLE2, self.event),
                     pgcode="42501", text="cannot move to another sample")
        self.refused("UPDATE matrix_map.samples SET source_dra_id = %s WHERE id = %s", (ORD_DRA, self.sample),
                     pgcode="42501", text="cannot move to another DRA")
        # Two-sided: rows without positions still move (ordinary DRA), and no-op updates pass.
        self.cur.execute("UPDATE matrix_map.sample_events SET sample_id = %s WHERE id = %s", (ORD_SAMPLE2, ORD_EVENT))
        self.cur.execute("UPDATE matrix_map.samples SET source_dra_id = %s WHERE id = %s", (ORD_DRA2, ORD_SAMPLE2))
        self.cur.execute("UPDATE matrix_map.samples SET source_dra_id = source_dra_id WHERE id = %s", (self.sample,))

    def test_guard_functions_work_for_a_non_owner_privileged_role(self):
        self.cur.execute("SET LOCAL ROLE service_role")
        self.cur.execute("UPDATE matrix_map.samples SET source_dra_id = %s WHERE id = %s", (ORD_DRA2, ORD_SAMPLE2))
        self.cur.execute("UPDATE matrix_map.sample_events SET sample_id = %s WHERE id = %s", (ORD_SAMPLE2, ORD_EVENT))
        self.immediate_ok("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
                          " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref)"
                          " SELECT %s, id, 'sediment', 1, 'mg/kg', %s, 'S8_NEW', 'ADJ', 'REL'"
                          " FROM matrix_map.substances WHERE key = 'synthetic_b'", (ORD_EVENT, "e" * 64 + ":SR"))
        self.cur.execute("UPDATE matrix_map.substances SET display_name = display_name WHERE key = 'synthetic_a'")
        self.cur.execute("UPDATE matrix_map.substances SET contaminant_class = 'x' WHERE key = 'synthetic_c'")
        # The publish guard does not touch ordinary DRAs (flip as matrix_map_owner through the audited path).
        self.cur.execute("RESET ROLE")
        flip(self.cur, ORD_DRA2)

    def test_substance_write_serializes_with_a_position_only_reference(self):
        """serialize_substance_write_with_release covers substances referenced ONLY by source positions."""
        def edit(e, m):
            # R3 (NA) is source-local (its analyte id is not in substance_map) and display-bound to synthetic_c.
            next(r for r in e["records"] if r["occurrence_id"] == "R3")["analyte_id"] = "AN-LOCAL"
            m["occurrence_bindings"]["R3"] = dict(T._bind("R3", "synthetic_c"), display_only=True)
        e, sha, m = cohort("9", DRA_DISP, na=True, edit=edit)
        load(e, sha, m)
        self.assertEqual(scalar("SELECT count(*) FROM matrix_map.measurements m JOIN matrix_map.substances s"
                                " ON s.id = m.substance_id WHERE s.key = 'synthetic_c'"), 0)
        self.assertEqual(scalar("SELECT s.key FROM matrix_map.source_positions p JOIN matrix_map.substances s"
                                " ON s.id = p.substance_id WHERE p.source_occurrence_id = %s", ("9" * 64 + ":R3",)),
                         "synthetic_c")
        holder = connect()
        try:
            with holder.cursor() as h:
                h.execute("SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s, 0))",
                          (DRA_DISP,))
                self.cur.execute("SET LOCAL lock_timeout = '1s'")
                self.cur.execute("SET LOCAL ROLE service_role")
                self.refused("UPDATE matrix_map.substances SET display_name = 'C changed' WHERE key = 'synthetic_c'",
                             pgcode="55P03")
                self.cur.execute("RESET ROLE")
                self.cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES ('synthetic_z', 'Z')")
                self.cur.execute("SET LOCAL ROLE service_role")
                # Two-sided: a substance no held DRA references is written without waiting.
                self.cur.execute("UPDATE matrix_map.substances SET display_name = 'Z2' WHERE key = 'synthetic_z'")
        finally:
            holder.rollback()
            holder.close()


# ------------------------------------------------------------------------------------------------------------
class CoverageRpcTests(unittest.TestCase):
    POSITION_KEYS = {
        "sample_id", "sample_display_name", "sample_station_id", "sample_event_id", "event_date", "date_precision",
        "position_kind", "source_occurrence_id", "source_table_id", "source_table_label", "source_analyte_id",
        "printed_analyte", "substance_key", "substance_display_name", "printed_text", "printed_threshold",
        "printed_unit", "stored_measurement_value", "stored_measurement_unit", "stored_measurement_qualifier",
        "stored_measurement_censored", "source_page", "source_row_index", "source_physical_column_index",
        "original_line_sha256", "coordinate_state", "source_dra_id", "source_dra_title"}

    @classmethod
    def setUpClass(cls):
        # Held cohort H (admin only): many positions across two columns, all three kinds.
        extra = [T._rec(f"H{i}", "EV-1", "AN-A" if i % 2 else "AN-B", "NOT_ANALYZED", None, line=100 + i)
                 for i in range(6)]
        e, sha, m = cohort("0", _dra(40), na=True, pt=True, bounds=False, extra_records=extra)
        load(e, sha, m)
        cls.held = samples_of(_dra(40))
        # Published cohort P: loaded, registered, published (members see it).
        e, sha, m = cohort("f", DRA_P, na=True)
        load(e, sha, m)
        cls.pub = samples_of(DRA_P)
        c = connect()
        with c.cursor() as cur:
            register(cur, DRA_P)
            flip(cur, DRA_P)
        c.commit()
        c.close()
        cls.held_table = source_table_id("0" * 64, 1, "T1")

    def call(self, uid, ids, kinds=None, cols=None, limit=100, offset=0):
        c = connect()
        try:
            with c.cursor() as cur:
                as_user(cur, uid)
                cur.execute("SELECT matrix_map.fetch_coverage_with_release_state(%s::uuid[], %s::text[], %s::text[],"
                            " %s, %s)", (ids, kinds, cols, limit, offset))
                return cur.fetchone()[0]
        finally:
            c.rollback()
            c.close()

    def other(self, uid, sql, params=()):
        c = connect()
        try:
            with c.cursor() as cur:
                as_user(cur, uid)
                cur.execute(sql, params)
                return cur.fetchone()[0]
        finally:
            c.rollback()
            c.close()

    def test_admin_payload_keys_counts_and_facets(self):
        out = self.call(ADMIN, self.held)
        self.assertEqual(set(out), {"positions", "filtered_total", "counts_by_kind", "counts_by_dra", "column_facets",
                                    "samples_with_positions", "release_controlled_dras"})
        self.assertEqual(out["counts_by_kind"]["unfiltered"], {"measured": 1, "not_analyzed": 7, "printed_less_than": 1})
        self.assertEqual(out["counts_by_kind"]["filtered"], out["counts_by_kind"]["unfiltered"])
        self.assertEqual(out["filtered_total"], 9)
        for row in out["positions"]:
            self.assertEqual(set(row), self.POSITION_KEYS)
        by_occ = {r["source_occurrence_id"].split(":")[1]: r for r in out["positions"]}
        r1, r2, r3 = by_occ["R1"], by_occ["R2"], by_occ["R3"]
        self.assertEqual((r1["position_kind"], r1["printed_text"], r1["printed_threshold"], r1["printed_unit"],
                          r1["stored_measurement_value"], r1["substance_key"]),
                         ("PRINTED_LESS_THAN", "<0.050", "0.050", "mg/kg", None, None))
        self.assertEqual((r2["position_kind"], r2["stored_measurement_value"], r2["stored_measurement_unit"],
                          r2["stored_measurement_censored"], r2["substance_key"], r2["printed_text"]),
                         ("MEASURED", "0.31", "mg/kg", "false", "synthetic_b", "0.31"))
        self.assertEqual((r3["position_kind"], r3["printed_text"], r3["stored_measurement_censored"],
                          r3["source_page"], r3["source_row_index"], r3["source_physical_column_index"],
                          r3["coordinate_state"], r3["source_table_label"], r3["source_dra_id"]),
                         ("NOT_ANALYZED", "NA", None, 1, 3, 1, "unlocated", "T1", _dra(40)))
        self.assertEqual(out["counts_by_dra"], [{"source_dra_id": _dra(40), "measured": 1, "not_analyzed": 7,
                                                 "printed_less_than": 1}])
        facets = {f["source_analyte_id"]: f for f in out["column_facets"]}
        self.assertEqual(set(facets), {"s8:col:1", "s8:col:2"})
        self.assertEqual(facets["s8:col:2"]["bound_catalog_names"], ["Synthetic B"])
        self.assertEqual(facets["s8:col:1"]["bound_catalog_names"], [])
        self.assertEqual(facets["s8:col:1"]["column_key"], f"{self.held_table}|s8:col:1")
        self.assertEqual((facets["s8:col:1"]["printed_label"], facets["s8:col:1"]["source_table_label"]),
                         ("Analyte AN-A", "T1"))
        for k in ("measured", "not_analyzed", "printed_less_than"):   # facet completeness
            self.assertEqual(sum(f[k] for f in out["column_facets"]), out["counts_by_kind"]["unfiltered"][k])
        self.assertEqual(out["samples_with_positions"], self.held)
        self.assertEqual(out["release_controlled_dras"],
                         self.other(ADMIN, "SELECT matrix_map.fetch_release_controlled_dras()"))

    def test_filters_and_paging(self):
        full = self.call(ADMIN, self.held)["positions"]
        paged = []
        for off in range(0, 12, 2):
            page = self.call(ADMIN, self.held, limit=2, offset=off)
            self.assertEqual(page["filtered_total"], 9)
            paged += page["positions"]
        self.assertEqual(paged, full)   # a stable order across pages
        na = self.call(ADMIN, self.held, kinds=["NOT_ANALYZED"], limit=3, offset=3)
        self.assertEqual(na["filtered_total"], 7)
        self.assertEqual(na["counts_by_kind"]["filtered"], {"measured": 0, "not_analyzed": 7, "printed_less_than": 0})
        self.assertEqual(na["counts_by_kind"]["unfiltered"]["measured"], 1)   # unfiltered stays the selection
        self.assertTrue(all(r["position_kind"] == "NOT_ANALYZED" for r in na["positions"]))
        self.assertEqual(len(na["positions"]), 3)
        self.assertEqual(len(na["column_facets"]), 2)   # facets describe the unfiltered selection
        col1 = f"{self.held_table}|s8:col:1"
        c1 = self.call(ADMIN, self.held, cols=[col1])
        self.assertEqual(c1["filtered_total"], 5)       # R1, R3 and H1/H3/H5: one column's records filter together
        self.assertEqual({r["source_analyte_id"] for r in c1["positions"]}, {"s8:col:1"})
        both = self.call(ADMIN, self.held, kinds=["MEASURED", "PRINTED_LESS_THAN"], cols=[col1])
        self.assertEqual([r["position_kind"] for r in both["positions"]], ["PRINTED_LESS_THAN"])

    def test_member_sees_only_visible_and_identical_payload(self):
        pub_only = self.call(MEMBER, self.pub)
        self.assertEqual(pub_only["counts_by_kind"]["unfiltered"], {"measured": 2, "not_analyzed": 1,
                                                                    "printed_less_than": 0})
        with_held = self.call(MEMBER, self.pub + self.held)
        self.assertEqual(with_held, pub_only)   # held ids dropped BEFORE every aggregate
        self.assertEqual(self.call(MEMBER, self.held)["filtered_total"], 0)
        held_col = [f"{self.held_table}|s8:col:1"]
        unknown_col = [f"{source_table_id('a' * 64, 1, 'T9')}|s8:col:1"]
        self.assertEqual(self.call(MEMBER, self.pub + self.held, cols=held_col),
                         self.call(MEMBER, self.pub + self.held, cols=unknown_col))   # 13.4
        self.assertEqual([d["dra_id"] for d in pub_only["release_controlled_dras"]], [DRA_P])
        # Member hidden counts never include held S8 cohorts (unchanged by positions).
        hidden = self.other(MEMBER, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
        self.assertNotIn(_dra(40), hidden["hidden_dra_ids"])
        self.assertEqual(hidden["hidden_dra_ids"], [ORD_DRA])   # ordinary private DRAs with samples, as before
        # The admin sees both cohorts.
        admin = self.call(ADMIN, self.pub + self.held)
        self.assertEqual(sorted(d["source_dra_id"] for d in admin["counts_by_dra"]), sorted([DRA_P, _dra(40)]))

    def test_invalid_parameters_raise_22023(self):
        too_many = [str(uuid.uuid4()) for _ in range(5001)]
        cases = (([], None, None, 100, 0), (None, None, None, 100, 0), (self.held, [], None, 100, 0),
                 (self.held, ["UNKNOWN"], None, 100, 0), (self.held, None, [], 100, 0),
                 (self.held, None, ["not-a-column"], 100, 0), (self.held, None, [self.held_table], 100, 0),
                 (self.held, None, None, 0, 0), (self.held, None, None, 1001, 0), (self.held, None, None, None, 0),
                 (self.held, None, None, 100, -1), (self.held, None, None, 100, None), (too_many, None, None, 100, 0),
                 (self.held + [None], None, None, 100, 0), (self.held, ["MEASURED", None], None, 100, 0))
        for ids, kinds, cols, limit, offset in cases:
            with self.subTest(ids=None if ids is None else len(ids), kinds=kinds, cols=cols, limit=limit,
                              offset=offset), self.assertRaises(psycopg2.Error) as ctx:
                self.call(ADMIN, ids, kinds, cols, limit, offset)
            self.assertEqual(ctx.exception.pgcode, "22023", str(ctx.exception))
        # Bounds that are valid: exactly 5000 ids, limit 1 and 1000, one call.
        ok = self.call(ADMIN, self.held + [str(uuid.uuid4()) for _ in range(5000 - len(self.held))], limit=1000)
        self.assertEqual(ok["filtered_total"], 9)
        self.assertEqual(len(self.call(ADMIN, self.held, limit=1)["positions"]), 1)

    def test_anon_service_role_and_unallowlisted_refused(self):
        c = connect()
        try:
            with c.cursor() as cur:
                cur.execute("SAVEPOINT sp")
                cur.execute("SET LOCAL ROLE anon")
                with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute("SELECT matrix_map.fetch_coverage_with_release_state(%s::uuid[])", (self.held,))
                cur.execute("ROLLBACK TO SAVEPOINT sp")
                cur.execute("SAVEPOINT sp2")
                cur.execute("SET LOCAL ROLE service_role")
                with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute("SELECT matrix_map.fetch_coverage_with_release_state(%s::uuid[])", (self.held,))
                cur.execute("ROLLBACK TO SAVEPOINT sp2")
                cur.execute("SAVEPOINT sp3")
                as_user(cur, str(uuid.UUID(int=99)))
                with self.assertRaises(psycopg2.Error) as ctx:
                    cur.execute("SELECT matrix_map.fetch_coverage_with_release_state(%s::uuid[])", (self.held,))
                self.assertEqual(ctx.exception.pgcode, "42501")
                cur.execute("ROLLBACK TO SAVEPOINT sp3")
                cur.execute("SELECT provolatile, prosecdef, pg_get_userbyid(proowner) FROM pg_proc WHERE oid ="
                            " 'matrix_map.fetch_coverage_with_release_state(uuid[],text[],text[],integer,integer)'"
                            "::regprocedure")
                self.assertEqual(cur.fetchone(), ("s", True, "matrix_map_owner"))
        finally:
            c.rollback()
            c.close()


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if result.wasSuccessful() else 1)
