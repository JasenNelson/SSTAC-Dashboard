"""Loader integration tests against a disposable LOCAL Docker replica (never a hosted database).
Synthetic data only. Exercises dry-run (read-only), apply, replay-adds-0, the guard interplay and
admin/member visibility through the existing and new RPCs.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import test_release_control_replica as rep  # noqa: E402
import s8_aquatic_load  # noqa: E402
from s8_aquatic_load import run as _run  # noqa: E402
from s8_load_plan import PlanError  # noqa: E402
from test_s8_load_plan import (BASIS_NOTE, DRA_ID, EXPORT_SHA, T3_DISP, T3_NOTE, T5_DISP, T5_NOTE,  # noqa: E402
                               export, manifest, mixed, scopes)


# Synthetic overlap re-check (sol R4 P2): non-S8 measurements of synthetic_a. The live result is pinned once in
# setUpClass, so a later committed overlapping row must make dry-run and apply refuse.
RECHECK_RAW = json.dumps({"schema": "s8-overlap-recheck/v1", "params": {"k": "synthetic_a"}, "query":
                          "SELECT jsonb_build_object('non_s8_synthetic_a', (SELECT count(*) FROM matrix_map.measurements m"
                          " JOIN matrix_map.substances s ON s.id = m.substance_id WHERE s.key = %(k)s"
                          " AND m.source_occurrence_id IS NULL), 'observed_at', now()::text,"
                          " 'pg_snapshot', pg_current_snapshot()::text)"}).encode("utf-8")
PINNED_SUBSTANTIVE: dict = {}


def run(conn, export_, export_sha, manifest_, **kwargs):
    # Synthetic manifests pin no real commit; the code-identity pin is unit-tested in test_s8_load_plan.py
    # (including against a real git repository). Stubbed here only, for the duration of one call.
    manifest_ = dict(manifest_, overlap_recheck_sha256=hashlib.sha256(RECHECK_RAW).hexdigest(),
                     overlap_substantive_sha256=PINNED_SUBSTANTIVE["sha"])
    kwargs.setdefault("overlap_recheck_raw", RECHECK_RAW)
    kwargs = rep.with_expected_start(manifest_, kwargs)
    saved = s8_aquatic_load.verify_code_identity
    s8_aquatic_load.verify_code_identity = lambda _sha: None
    try:
        return _run(conn, export_, export_sha, manifest_, **kwargs)
    finally:
        s8_aquatic_load.verify_code_identity = saved

setUpModule = rep.setUpModule  # noqa: N816
tearDownModule = rep.tearDownModule  # noqa: N816


class LoaderReplicaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = rep.REPLICA.connect()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES"
                        " ('synthetic_a','Synthetic A ref') ON CONFLICT (key) DO NOTHING")
            cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES ('synthetic_b','Synthetic B')")
            q = json.loads(RECHECK_RAW)
            cur.execute(q["query"], q["params"])
            live = {k: v for k, v in cur.fetchone()[0].items() if k not in ("observed_at", "pg_snapshot")}
        conn.close()
        PINNED_SUBSTANTIVE["sha"] = hashlib.sha256(
            json.dumps(live, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def connect(self):
        return rep.REPLICA.connect()

    def counts(self) -> tuple:
        c = self.connect()
        with c.cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM matrix_map.dras), (SELECT count(*) FROM matrix_map.samples),"
                        " (SELECT count(*) FROM matrix_map.sample_events), (SELECT count(*) FROM matrix_map.measurements),"
                        " (SELECT count(*) FROM matrix_map.service_role_audit)")
            out = cur.fetchone()
        c.close()
        return out

    def test_1_dry_run_is_read_only(self):
        before = self.counts()
        conn = self.connect()
        out = run(conn, export(), EXPORT_SHA, manifest())
        conn.close()
        self.assertEqual(out["mode"], "dry-run")
        self.assertEqual(out["counts"]["measurements_insert"], 2)
        self.assertEqual(self.counts(), before)

    def test_2_apply_requires_matching_approved_plan(self):
        conn = self.connect()
        with self.assertRaises(PlanError):
            run(conn, export(), EXPORT_SHA, manifest(), apply=True, approved_plan_sha256="0" * 64)
        conn.close()
        self.assertEqual(self.counts()[0], 1)  # only the bootstrap DRA

    def test_3_apply_then_replay_adds_zero(self):
        conn = self.connect()
        plan_sha = run(conn, export(), EXPORT_SHA, manifest())["plan_sha256"]
        out = run(conn, export(), EXPORT_SHA, manifest(), apply=True, approved_plan_sha256=plan_sha)
        self.assertEqual(out["counts"]["measurements_insert"], 2)
        self.assertTrue(out["readback"]["ok"])
        after_apply = self.counts()
        replay = run(conn, export(), EXPORT_SHA, manifest())
        conn.close()
        c = replay["counts"]
        self.assertEqual((c["samples_insert"], c["events_insert"], c["measurements_insert"], c["create_dra"]),
                         (0, 0, 0, False))
        self.assertEqual(c["pre_existing_matched"], 2)
        self.assertEqual(self.counts(), after_apply)

        c2 = self.connect()
        with c2.cursor() as cur:
            cur.execute("SELECT public, release_control_ref, consumer_hold_ref, statistics_mode"
                        " FROM matrix_map.dras WHERE id = %s", (DRA_ID,))
            self.assertEqual(cur.fetchone(), (False, "RC-1", "HOLD-1", "S3"))
            cur.execute("SELECT rpc_name, args_summary FROM matrix_map.service_role_audit")
            name, summary = cur.fetchone()
            self.assertEqual(name, "s8_aquatic_load")
            self.assertEqual(summary["counts"]["measurements_insert"], 2)
            self.assertRegex(summary["dra_content_sha256"], r"^[0-9a-f]{64}$")
            # visibility: admin sees the unlocated sample and its measurements; member sees neither
            cur.execute("SET ROLE authenticated")
            cur.execute("SELECT set_config('request.jwt.claims', %s, false)",
                        (json.dumps({"sub": rep.ADMIN, "email": "a@example.invalid"}),))
            cur.execute("SELECT matrix_map.fetch_unlocated_samples()")
            admin_rows = cur.fetchone()[0]["unlocated_samples"]
            self.assertEqual(len(admin_rows), 1)
            cur.execute("SELECT matrix_map.fetch_measurements_for_samples(%s::uuid[])", ([admin_rows[0]["id"]],))
            self.assertEqual(len(cur.fetchone()[0]), 2)
            cur.execute("SELECT set_config('request.jwt.claims', %s, false)",
                        (json.dumps({"sub": rep.MEMBER, "email": "m@example.invalid"}),))
            cur.execute("SELECT matrix_map.fetch_unlocated_samples()")
            self.assertEqual(cur.fetchone()[0]["total_unlocated"], 0)
            cur.execute("SELECT matrix_map.fetch_measurements_for_samples(%s::uuid[])", ([admin_rows[0]["id"]],))
            self.assertEqual(cur.fetchone()[0], [])
            cur.execute("RESET ROLE")
        c2.rollback()
        c2.close()

    def test_4_foreign_row_in_dra_blocks_next_load(self):
        w = self.connect()
        w.autocommit = True
        with w.cursor() as cur:
            cur.execute("SELECT 1 FROM matrix_map.dras WHERE id = %s", (DRA_ID,))
            if cur.fetchone() is None:
                self.skipTest("requires test_3 to have created the DRA")
            cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', false)")
            cur.execute("INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, coordinate_source,"
                        " coordinate_state, classification, classification_source, source_dra_id, source_station_key)"
                        " VALUES (NULL,'x','x','not_located','unlocated','unknown','data_unknown',%s,'other:ns:1')",
                        (DRA_ID,))
        try:
            conn = self.connect()
            with self.assertRaises(PlanError):
                run(conn, export(), EXPORT_SHA, manifest())
            conn.close()
        finally:
            with w.cursor() as cur:
                cur.execute("DELETE FROM matrix_map.samples WHERE source_station_key = 'other:ns:1'")
            w.close()
    def test_0_keyed_rows_of_another_source_are_screened(self):
        """6a.4(b): rows keyed by ANOTHER source namespace count as non-S8 for duplicate screening."""
        w = self.connect()
        w.autocommit = True
        with w.cursor() as cur:
            cur.execute("INSERT INTO matrix_map.dras (id, title, citation, site_id) VALUES"
                        " ('00000000-0000-4000-8000-0000000000e5','Other source','c','5')")
            cur.execute("INSERT INTO matrix_map.samples (id, bnrrm_station_id, station_id, display_name, geometry,"
                        " coordinate_quality_tier, coordinate_source, classification, classification_source, source_dra_id)"
                        " VALUES ('00000000-0000-4000-8000-0000000000e6', 990001, 'O1', 'O1',"
                        " ST_SetSRID(ST_MakePoint(-123.1, 49.1), 4326)::geography, 'high', 'surveyed', 'unknown',"
                        " 'data_unknown', '00000000-0000-4000-8000-0000000000e5')")
            cur.execute("INSERT INTO matrix_map.sample_events (id, sample_id, event_date) VALUES"
                        " ('00000000-0000-4000-8000-0000000000e7','00000000-0000-4000-8000-0000000000e6','2009-02-16')")
            cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
                        " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref)"
                        " SELECT '00000000-0000-4000-8000-0000000000e7', id, 'sediment', 0.31, 'mg/kg',"
                        " 'othersource:OCC-9', 'REUSED_S7', 'adj', 'rel' FROM matrix_map.substances WHERE key = 'synthetic_b'")
        try:
            conn = self.connect()
            plan = run(conn, export(), EXPORT_SHA, manifest())["plan"]
            conn.close()
            self.assertIn("NON_S8_SITE_MATCH_REVIEW", [r["reason"] for r in plan["review_candidates"]])
        finally:
            with w.cursor() as cur:
                cur.execute("DELETE FROM matrix_map.samples WHERE id = '00000000-0000-4000-8000-0000000000e6'")
                # test-only cleanup of committed rows: bypass the no-hard-delete guard (replica superuser)
                cur.execute("SET session_replication_role = replica")
                cur.execute("DELETE FROM matrix_map.dras WHERE id = '00000000-0000-4000-8000-0000000000e5'")
                cur.execute("RESET session_replication_role")
            w.close()

    def test_7_suppression_pinned_to_exact_definition(self):
        # luna M2 P2: predicate text kept only in a comment must not satisfy the preflight.
        # Group 4a: the suite runs before (jsonb) and, with run_s8_replica_suite --after-group4a, after
        # (jsonb, boolean) the hide-empty-samples migration; the live overload must be that state's reviewed pair.
        from s8_aquatic_load import MEMBER_HIDDEN_SUMMARY_ACCEPTED as accepted
        expected_sig = ("matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean)"
                        if getattr(rep, "_group4a_installed", False)
                        else "matrix_map.fetch_samples_with_hidden_summary(jsonb)")
        conn = self.connect()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT p.oid::regprocedure::text, pg_get_functiondef(p.oid) FROM pg_proc p"
                        " JOIN pg_namespace n ON n.oid = p.pronamespace"
                        " WHERE n.nspname = 'matrix_map' AND p.proname = 'fetch_samples_with_hidden_summary'")
            rows = cur.fetchall()
            self.assertEqual(len(rows), 1, "exactly one overload")
            original = rows[0][1]
            cur.execute("SELECT md5(%s)", (original,))
            self.assertEqual(cur.fetchone()[0], accepted[expected_sig],
                             "loader pin must equal the reviewed definition for this state")
            weakened = original.replace("AND d.release_control_ref IS NULL",
                                        "/* AND d.release_control_ref IS NULL */", 1)
            self.assertNotEqual(weakened, original)
            cur.execute(weakened)
        conn.autocommit = False  # the loader refuses autocommit connections
        try:
            with self.assertRaisesRegex(PlanError, "does not suppress release-controlled DRAs"):
                run(conn, export(), EXPORT_SHA, manifest())
        finally:
            conn.rollback()
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(original)
            conn.close()

    def test_6_apply_serializes_with_a_concurrent_measurement_writer(self):
        """sol R2 P2: apply takes SHARE ROW EXCLUSIVE on measurements, so an uncommitted writer elsewhere
        (e.g. the BN-RRM ETL) blocks the load instead of slipping past the duplicate screen."""
        import psycopg2.errors
        holder = self.connect()
        try:
            with holder.cursor() as h:
                h.execute("INSERT INTO matrix_map.sample_events (id, sample_id, event_date) VALUES"
                          " ('00000000-0000-4000-8000-0000000000f6','00000000-0000-0000-0000-00000000a001','2009-02-16')")
                h.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit)"
                          " SELECT '00000000-0000-4000-8000-0000000000f6', id, 'sediment', 0.05, 'mg/kg'"
                          " FROM matrix_map.substances WHERE key = 'synthetic_a'")   # uncommitted
            conn = self.connect()
            plan_sha = run(conn, export(), EXPORT_SHA, manifest())["plan_sha256"]
            with self.assertRaises(psycopg2.errors.LockNotAvailable):
                run(conn, export(), EXPORT_SHA, manifest(), apply=True, approved_plan_sha256=plan_sha)
            conn.close()
        finally:
            holder.rollback()
            holder.close()

    def test_8_overlap_committed_after_dry_run_refuses_apply(self):
        """sol R4 P2: an overlapping non-S8 row committed between the dry-run and the apply is caught by the
        pinned re-check inside the apply transaction; nothing is written."""
        conn = self.connect()
        plan_sha = run(conn, export(), EXPORT_SHA, manifest())["plan_sha256"]
        w = self.connect()
        w.autocommit = True
        with w.cursor() as cur:
            cur.execute("INSERT INTO matrix_map.sample_events (id, sample_id, event_date) VALUES"
                        " ('00000000-0000-4000-8000-0000000000f8','00000000-0000-0000-0000-00000000a001','2009-02-16')")
            cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit)"
                        " SELECT '00000000-0000-4000-8000-0000000000f8', id, 'sediment', 0.05, 'mg/kg'"
                        " FROM matrix_map.substances WHERE key = 'synthetic_a'")   # committed
        try:
            before = self.counts()
            for kw in ({"apply": True, "approved_plan_sha256": plan_sha}, {}):
                with self.subTest(kw=kw), self.assertRaisesRegex(PlanError, "differs from the dispositioned"):
                    run(conn, export(), EXPORT_SHA, manifest(), **kw)
            self.assertEqual(self.counts(), before)
            # the re-check cannot write: a data-modifying CTE (refused as a subquery, and read-only) or a trailing
            # statement (a syntax error inside the subquery wrapper) in a pinned file fails, nothing changes
            evils = [json.dumps({"schema": "s8-overlap-recheck/v1", "params": {}, "query":
                               "WITH x AS (DELETE FROM matrix_map.measurements WHERE sample_event_id ="
                               " '00000000-0000-4000-8000-0000000000f8' RETURNING 1)"
                               " SELECT jsonb_build_object('n', (SELECT count(*) FROM x))"}).encode("utf-8"),
                     json.dumps({"schema": "s8-overlap-recheck/v1", "params": {}, "query":
                                 "SELECT jsonb_build_object('n', 1); DELETE FROM matrix_map.measurements WHERE"
                                 " sample_event_id = '00000000-0000-4000-8000-0000000000f8'; SELECT"
                                 " jsonb_build_object('n', 1)"}).encode("utf-8")]
            import psycopg2
            s8_aquatic_load.verify_code_identity, saved = (lambda _sha: None), s8_aquatic_load.verify_code_identity
            try:
                for evil in evils:
                    m = dict(manifest(), overlap_recheck_sha256=hashlib.sha256(evil).hexdigest(),
                             overlap_substantive_sha256=PINNED_SUBSTANTIVE["sha"])
                    with self.subTest(evil=evil[:60]), self.assertRaises(psycopg2.Error):
                        _run(conn, export(), EXPORT_SHA, m, apply=True, approved_plan_sha256=plan_sha,
                             overlap_recheck_raw=evil, **rep.expected_start(m["dra"]["id"]))
            finally:
                s8_aquatic_load.verify_code_identity = saved
            self.assertEqual(self.counts(), before)
        finally:
            conn.close()
            with w.cursor() as cur:
                cur.execute("DELETE FROM matrix_map.measurements WHERE sample_event_id = '00000000-0000-4000-8000-0000000000f8'")
                cur.execute("DELETE FROM matrix_map.sample_events WHERE id = '00000000-0000-4000-8000-0000000000f8'")
            w.close()

    def test_9_mixed_scope_interchange_replays_s8_and_adds_retained_rows(self):
        """D1 (route S): after the S8 load (test_3, or loaded here when absent), one cumulative interchange with
        disposition scopes replays every loaded S8 row unchanged (0 S8 writes) and inserts only the retained-scope rows,
        under RETAINED_* origins and their own scope refs; the audit row names the scopes. Needs the source_origin
        CHECKs of migration 20261217120000 (skipped only on the --baseline schema, which lacks them)."""
        w = self.connect()
        w.autocommit = True
        with w.cursor() as cur:
            cur.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                        " WHERE conname = 'measurements_source_origin_check'")
            if "RETAINED_BATCH_REUSE" not in (cur.fetchone() or [""])[0]:
                w.close()
                self.skipTest("requires the retained generalization migration (RETAINED_* source origins)")
            cur.execute("SELECT 1 FROM matrix_map.dras WHERE id = %s", (DRA_ID,))
            loaded = cur.fetchone() is not None
        if not loaded:  # self-sufficient: load the plain S8 interchange first (what test_3 does)
            conn = self.connect()
            out = run(conn, export(), EXPORT_SHA, manifest(), apply=True,
                      approved_plan_sha256=run(conn, export(), EXPORT_SHA, manifest())["plan_sha256"])
            conn.close()
            self.assertTrue(out["readback"]["ok"])
        s8_rows_sql = ("SELECT m.source_occurrence_id, m.value, m.unit, m.notes, m.source_origin,"
                       " m.source_adjudication_ref, m.release_disposition_ref, p.position_kind, p.source_origin,"
                       " p.release_disposition_ref, p.notes FROM matrix_map.measurements m"
                       " JOIN matrix_map.source_positions p ON p.measurement_id = m.id"
                       " WHERE m.source_occurrence_id LIKE %s ORDER BY 1")
        with w.cursor() as cur:
            cur.execute(s8_rows_sql, ("%:R%",))
            s8_before = cur.fetchall()
        self.assertEqual(len(s8_before), 2)
        e, m = mixed()
        conn = self.connect()
        dry = run(conn, e, EXPORT_SHA, m)
        c = dry["counts"]
        self.assertEqual((c["samples_insert"], c["events_insert"], c["measurements_insert"], c["positions_insert"],
                          c["pre_existing_matched"], c["positions_matched"], c["create_dra"]), (0, 0, 1, 3, 2, 2, False))
        before = self.counts()
        out = run(conn, e, EXPORT_SHA, m, apply=True, approved_plan_sha256=dry["plan_sha256"])
        self.assertTrue(out["readback"]["ok"])
        after = self.counts()
        self.assertEqual((after[0] - before[0], after[1] - before[1], after[2] - before[2], after[3] - before[3]),
                         (0, 0, 0, 1))
        replay = run(conn, e, EXPORT_SHA, m)["counts"]
        conn.close()
        self.assertEqual((replay["measurements_insert"], replay["positions_insert"], replay["pre_existing_matched"],
                          replay["positions_matched"]), (0, 0, 3, 5))
        with w.cursor() as cur:
            cur.execute(s8_rows_sql, ("%:R%",))
            self.assertEqual(cur.fetchall(), s8_before)  # loaded S8 rows byte-identical
            self.assertEqual({r[4] for r in s8_before} | {r[8] for r in s8_before}, {"S8_NEW", "REUSED_S7"})
            self.assertEqual({r[6] for r in s8_before} | {r[9] for r in s8_before}, {"AQ-STAGE-1"})
            cur.execute("SELECT split_part(source_occurrence_id, ':', 2), position_kind, source_origin,"
                        " release_disposition_ref FROM matrix_map.source_positions"
                        " WHERE source_occurrence_id LIKE %s ORDER BY 1", ("%:X%",))
            self.assertEqual(cur.fetchall(), [("X1", "MEASURED", "RETAINED_BATCH_REUSE", T3_DISP),
                                              ("X2", "PRINTED_LESS_THAN", "RETAINED_DIRECT", T3_DISP),
                                              ("X3", "NOT_ANALYZED", "RETAINED_BATCH_REUSE", T5_DISP)])
            cur.execute("SELECT source_origin, release_disposition_ref FROM matrix_map.measurements"
                        " WHERE source_occurrence_id LIKE %s", ("%:X1",))
            self.assertEqual(cur.fetchall(), [("RETAINED_BATCH_REUSE", T3_DISP)])
            # Q7 round: stored retained notes carry the scope row note, table, raw unit and raw basis, never BASIS_NOTE;
            # the S8 rows (compared byte-for-byte above) keep BASIS_NOTE.
            cur.execute("SELECT split_part(source_occurrence_id, ':', 2), notes FROM matrix_map.source_positions"
                        " WHERE source_occurrence_id LIKE %s UNION ALL SELECT 'M' || split_part(source_occurrence_id,"
                        " ':', 2), notes FROM matrix_map.measurements WHERE source_occurrence_id LIKE %s ORDER BY 1",
                        ("%:X%", "%:X%"))
            notes = dict(cur.fetchall())
            self.assertEqual(sorted(notes), ["MX1", "X1", "X2", "X3"])
            for k, (note, table) in {"X1": (T3_NOTE, "Syn T3"), "MX1": (T3_NOTE, "Syn T3"),
                                     "X2": (T3_NOTE, "Syn T3"), "X3": (T5_NOTE, "Syn T5")}.items():
                occ = k.lstrip("M")
                self.assertIn(f"{note}; table as printed: {table}; raw unit as printed: mg/kg; raw basis as printed: "
                              f"synthetic raw basis {occ}", notes[k])
                self.assertNotIn(BASIS_NOTE, notes[k])
            self.assertTrue(all(BASIS_NOTE in r[3] and BASIS_NOTE in r[10] for r in s8_before))
            # Audit: only the mixed load's row names the scopes; every earlier S8 row keeps the scope-less shape.
            cur.execute("SELECT args_summary FROM matrix_map.service_role_audit WHERE rpc_name = 's8_aquatic_load'"
                        " AND args_summary ->> 'dra_id' = %s", (DRA_ID,))
            rows = [r[0] for r in cur.fetchall()]
            scoped = [r for r in rows if "disposition_scopes" in r]
            self.assertEqual(len(scoped), 1)
            self.assertGreaterEqual(len(rows), 2)
            self.assertTrue(all("positions_written_by_scope" not in r for r in rows if r not in scoped))
            self.assertEqual(scoped[0]["disposition_scopes"], scopes())
            self.assertEqual(scoped[0]["positions_written_by_scope"],
                             {"S8": {"MEASURED": 0, "NOT_ANALYZED": 0, "PRINTED_LESS_THAN": 0},
                              "T3": {"MEASURED": 1, "NOT_ANALYZED": 0, "PRINTED_LESS_THAN": 1},
                              "T5": {"MEASURED": 0, "NOT_ANALYZED": 1, "PRINTED_LESS_THAN": 0}})
        w.close()
        # Fail closed afterwards: the plain S8 interchange no longer re-authorizes the retained rows.
        conn = self.connect()
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            run(conn, export(), EXPORT_SHA, manifest())
        conn.close()


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if result.wasSuccessful() else 1)
