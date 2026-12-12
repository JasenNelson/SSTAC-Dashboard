"""Loader integration tests against a disposable LOCAL Docker replica (never a hosted database).
Synthetic data only. Exercises dry-run (read-only), apply, replay-adds-0, the guard interplay and
admin/member visibility through the existing and new RPCs.
"""
from __future__ import annotations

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
from test_s8_load_plan import DRA_ID, EXPORT_SHA, export, manifest  # noqa: E402


def run(*args, **kwargs):
    # Synthetic manifests pin no real commit; the code-identity pin is unit-tested in test_s8_load_plan.py
    # (including against a real git repository). Stubbed here only, for the duration of one call.
    saved = s8_aquatic_load.verify_code_identity
    s8_aquatic_load.verify_code_identity = lambda _sha: None
    try:
        return _run(*args, **kwargs)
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
        conn.close()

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
        from s8_aquatic_load import MEMBER_HIDDEN_SUMMARY_DEF_MD5
        conn = self.connect()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_get_functiondef('matrix_map.fetch_samples_with_hidden_summary(jsonb)'::regprocedure)")
            original = cur.fetchone()[0]
            cur.execute("SELECT md5(%s)", (original,))
            self.assertEqual(cur.fetchone()[0], MEMBER_HIDDEN_SUMMARY_DEF_MD5,
                             "loader pin must equal the reviewed SECTION 7 definition")
            weakened = original.replace("AND d.release_control_ref IS NULL",
                                        "/* AND d.release_control_ref IS NULL */", 1)
            self.assertNotEqual(weakened, original)
            cur.execute(weakened)
        try:
            with self.assertRaises(PlanError):
                run(conn, export(), EXPORT_SHA, manifest())
        finally:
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


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if result.wasSuccessful() else 1)
