"""Release-gate replica tests for the S8 loader (A1 visibility + A2 locked registration / starting-state gate).

Runs ONLY against a disposable local Docker container started by test_release_control_replica's harness (its fixed
lifecycle: one labelled container + one named volume, watchdog, residue check). Never connects to a hosted database;
DATABASE_URL is never read. Synthetic data only. The ordered scenario covers: initial creation (expected-absent),
extension (expected existing hash) with unchanged history, audit record and replay on the NEW state; refusals before
any insert on a wrong expectation, an open registration, serializer drift, replica-mode triggers and unproven
visibility; and both concurrency orders (a registration committed first is seen under the locks; one started during
the load waits for COMMIT). A replica run never proves production role visibility.

Usage:  <venv python> -m unittest scripts/matrix-map/s8/replica/test_s8_release_gate_replica.py
"""
from __future__ import annotations

import pathlib
import sys
import threading
import time
import unittest

import psycopg2

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import test_release_control_replica as rep  # noqa: E402
import s8_aquatic_load as lo  # noqa: E402
from s8_load_plan import PlanError  # noqa: E402
import test_source_positions_replica as sp  # noqa: E402  (helpers only; its tests are not collected here)
import test_s8_load_plan as T  # noqa: E402

DRA_X, DRA_Y = sp._dra(41), sp._dra(42)          # synthetic DRA ids for this suite only
PROBE = "s8_gate_probe"                           # synthetic NOLOGIN role (no BYPASSRLS) for the A1 negatives
EXTRA = [T._rec("GX", "EV-1", "AN-B", "NOT_ANALYZED", None, line=11)]
S: dict = {}
_SAVED_IDENTITY = lo.verify_code_identity


def setUpModule() -> None:  # noqa: N802
    lo.verify_code_identity = lambda _sha: None   # synthetic manifests pin no commit (unit-tested elsewhere)
    try:
        rep.setUpModule()
    except BaseException:
        lo.verify_code_identity = _SAVED_IDENTITY
        raise


def tearDownModule() -> None:  # noqa: N802
    lo.verify_code_identity = _SAVED_IDENTITY
    rep.tearDownModule()


def base():
    return sp.cohort("a", DRA_X, na=True)


def extended():
    return sp.cohort("a", DRA_X, na=True, extra_records=[dict(r) for r in EXTRA])


def call(e, sha, m, *, apply=False, plan=None, **start):
    c = sp.connect()
    try:
        if apply:
            return lo.run(c, e, sha, m, apply=True, approved_plan_sha256=plan, overlap_recheck_raw=sp.RECHECK_RAW,
                          **start)
        return lo.run(c, e, sha, m, overlap_recheck_raw=sp.RECHECK_RAW, **start)
    finally:
        c.close()


def q(sql: str, params=None) -> list:
    c = sp.connect()
    c.autocommit = True
    try:
        with c.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []
    finally:
        c.close()


def state(dra: str) -> dict:
    (m, p, a), = q("SELECT (SELECT count(*) FROM matrix_map.measurements x JOIN matrix_map.sample_events e"
                   " ON e.id = x.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id"
                   " WHERE s.source_dra_id = %(d)s),"
                   " (SELECT count(*) FROM matrix_map.source_positions x JOIN matrix_map.sample_events e"
                   " ON e.id = x.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id"
                   " WHERE s.source_dra_id = %(d)s),"
                   " (SELECT count(*) FROM matrix_map.service_role_audit WHERE args_summary ->> 'dra_id' = %(d)s)",
                   {"d": dra})
    rows = q("SELECT matrix_map.dra_release_content_sha256(id) FROM matrix_map.dras WHERE id = %s", (dra,))
    return {"measurements": m, "positions": p, "audit": a, "content": rows[0][0] if rows else None,
            "dra": len(rows)}


def history_md5(dra: str, exclude: str = "") -> str:
    return q("SELECT md5(coalesce(string_agg(t, '|' ORDER BY t), ''))"
             " FROM (SELECT to_jsonb(x)::text AS t FROM matrix_map.source_positions x JOIN matrix_map.sample_events e"
             "       ON e.id = x.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id"
             "       WHERE s.source_dra_id = %(d)s AND x.source_occurrence_id <> %(x)s"
             "       UNION ALL"
             "       SELECT to_jsonb(x)::text FROM matrix_map.measurements x JOIN matrix_map.sample_events e"
             "       ON e.id = x.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id"
             "       WHERE s.source_dra_id = %(d)s AND coalesce(x.source_occurrence_id, '') <> %(x)s) z",
             {"d": dra, "x": exclude})[0][0]


def wait_for_advisory_waiter(tc: unittest.TestCase, timeout: float = 30.0) -> None:
    """Deterministic barrier (sol R1 P2): block until PostgreSQL shows a backend WAITING on an advisory lock (a
    non-granted advisory entry in pg_locks), i.e. the contender really reached the per-DRA key; fail otherwise."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if q("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")[0][0] >= 1:
            return
        time.sleep(0.05)
    tc.fail(f"no backend observed waiting on an advisory lock within {timeout}s")


def register(dra: str, content: str) -> None:
    q("INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref, statistics_mode,"
      " statistics_authorization_ref, publisher_user_id, content_sha256)"
      " VALUES (%s,'members','AQ-REL-G','S3','AQ-STATS-G',%s,%s)", (dra, rep.ADMIN, content))


def void_open(dra: str) -> None:
    # The audited void path of the immutability trigger (current_user postgres), so later steps see 0 open rows.
    q("UPDATE matrix_map.dra_release_registrations SET voided_at = now(), voided_by_role = 'postgres',"
      " void_reason = 'synthetic gate test' WHERE dra_id = %s AND consumed_at IS NULL AND voided_at IS NULL", (dra,))


class ReleaseGateReplicaTests(unittest.TestCase):
    def assert_refused(self, fn, pattern="release gate"):
        with self.assertRaisesRegex(PlanError, pattern):
            fn()

    def test_1_initial_creation_requires_expected_absent(self):
        e, sha, m = base()
        before = state(DRA_X)
        self.assertEqual(before["dra"], 0)
        # a hash for an absent DRA, or no expectation at all, is refused before anything is written
        self.assert_refused(lambda: call(e, sha, m, expected_dra_content_sha256="0" * 64), "absent or its content")
        self.assert_refused(lambda: call(e, sha, m), "expected DRA start is required")
        dry = call(e, sha, m, expected_dra_absent=True)            # dry-run: read-only, no lock protection
        self.assertEqual(dry["release_gate"]["expected"], {"dra_state": "absent"})
        self.assertFalse(dry["release_gate"]["lock_protected"])
        self.assertTrue(dry["counts"]["create_dra"])
        self.assertEqual(state(DRA_X), before)
        out = call(e, sha, m, apply=True, plan=dry["plan_sha256"], expected_dra_absent=True)
        self.assertTrue(out["readback"]["ok"])
        self.assertEqual(out["release_gate"]["expected"], {"dra_state": "absent"})
        self.assertTrue(out["release_gate"]["lock_protected"])
        after = state(DRA_X)
        self.assertEqual((after["dra"], after["audit"]), (1, 1))
        self.assertEqual(after["content"], out["dra_content_sha256"])   # audited NEW state
        (gate,), = q("SELECT args_summary -> 'release_gate' FROM matrix_map.service_role_audit"
                     " WHERE args_summary ->> 'dra_id' = %s", (DRA_X,))
        self.assertEqual(gate["expected"], {"dra_state": "absent"})
        self.assertEqual((gate["open_registrations"], gate["serializer_pin"]), (0, "MATCH"))
        self.assertEqual(gate["relations_readable_unfiltered"], sorted(lo.RELEASE_GATE_RELATIONS))
        S["h1"] = after["content"]
        S["rejected"] = out["counts"]["rejected"]   # synthetic fixture rows the planner rejects by design

    def test_2_wrong_expectations_refuse_before_any_insert(self):
        e, sha, m = extended()
        before = state(DRA_X)
        for start, pattern in (({"expected_dra_absent": True}, "expected an absent DRA but the DRA exists"),
                               ({"expected_dra_content_sha256": "0" * 64}, "content differs"),
                               ({"expected_dra_content_sha256": S["h1"], "expected_dra_absent": True}, "not both"),
                               ({"expected_dra_content_sha256": S["h1"].upper()}, "64 lowercase hex")):
            for apply in (False, True):
                with self.subTest(start=list(start), apply=apply):
                    self.assert_refused(lambda: call(e, sha, m, apply=apply, plan="0" * 64, **start), pattern)
        self.assertEqual(state(DRA_X), before)

    def test_3_open_registration_committed_first_refuses_dry_run_and_apply(self):
        e, sha, m = extended()
        dry = call(e, sha, m, expected_dra_content_sha256=S["h1"])
        S["plan_ext"] = dry["plan_sha256"]
        register(DRA_X, S["h1"])
        before = state(DRA_X)
        try:
            for apply in (False, True):
                with self.subTest(apply=apply):
                    self.assert_refused(lambda: call(e, sha, m, apply=apply, plan=S["plan_ext"],
                                                     expected_dra_content_sha256=S["h1"]), "open release registration")
            self.assertEqual(state(DRA_X), before)
        finally:
            void_open(DRA_X)

    def test_4_registration_inserted_first_is_seen_after_the_lock_wait(self):
        """Registration-first: the uncommitted registration INSERT holds the per-DRA advisory key (its serializer
        trigger) until COMMIT; the apply waits at its first lock and then the fresh gate statement sees the committed
        open registration: refused, nothing written. (End-to-end property; the gate's own check is what refuses.)"""
        e, sha, m = extended()
        before = state(DRA_X)
        r = sp.connect()
        out: dict = {}
        try:
            with r.cursor() as cur:
                cur.execute("INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref,"
                            " statistics_mode, statistics_authorization_ref, publisher_user_id, content_sha256)"
                            " VALUES (%s,'members','AQ-REL-W','S3','AQ-STATS-W',%s,%s)", (DRA_X, rep.ADMIN, S["h1"]))

            def load():
                try:
                    out["ok"] = call(e, sha, m, apply=True, plan=S["plan_ext"], expected_dra_content_sha256=S["h1"])
                except Exception as exc:  # noqa: BLE001 - inspected below
                    out["err"] = exc
            t = sp.start_thread(load)
            # the apply passed its early (unlocked) gate - the registration is not committed yet - and is now WAITING
            # on the per-DRA advisory key: only the locked pass can see the registration once it commits
            wait_for_advisory_waiter(self)
            self.assertTrue(t.is_alive())
            r.commit()
            sp.join_or_fail(self, t)
        finally:
            r.close()
        try:
            self.assertIsInstance(out.get("err"), PlanError, out)
            self.assertIn("open release registration", str(out["err"]))
            self.assertEqual(state(DRA_X), before)
        finally:
            void_open(DRA_X)

    def test_5_serializer_drift_and_replica_mode_refuse(self):
        e, sha, m = extended()
        start = {"expected_dra_content_sha256": S["h1"]}
        (fn_def,), = q("SELECT pg_get_functiondef(to_regprocedure('matrix_map.serialize_release_registration()'))")
        try:
            q("ALTER TABLE matrix_map.dra_release_registrations DISABLE TRIGGER trg_release_registrations_serialize")
            self.assert_refused(lambda: call(e, sha, m, **start), "registration serializer")
        finally:
            q("ALTER TABLE matrix_map.dra_release_registrations ENABLE TRIGGER trg_release_registrations_serialize")
        try:
            q(fn_def.replace("RETURN NEW;", "RETURN NEW; -- drift", 1))
            self.assert_refused(lambda: call(e, sha, m, **start), "registration serializer")
        finally:
            q(fn_def)
        self.assertEqual(q("SELECT md5(pg_get_functiondef(to_regprocedure("
                           "'matrix_map.serialize_release_registration()')))")[0][0],
                         lo.RELEASE_SERIALIZER["function_def_md5"])
        c = sp.connect()
        try:
            with c.cursor() as cur:
                cur.execute("SET session_replication_role = replica")
            c.commit()
            with self.assertRaisesRegex(PlanError, "session_replication_role"):
                lo.run(c, e, sha, m, overlap_recheck_raw=sp.RECHECK_RAW, **start)
        finally:
            c.close()
        self.assertEqual(call(e, sha, m, **start)["plan_sha256"], S["plan_ext"])   # two-sided: restored = passes

    def test_6_unproven_visibility_refuses(self):
        """Effective role, same statement as the reads. PROBE holds every privilege the gate needs (SELECT on the gate
        relations; source_positions SELECT and the content function's EXECUTE through matrix_map_owner membership, so
        no N1-pinned ACL changes) but NOT the BYPASSRLS attribute (membership never confers it): the FORCE-RLS tables
        read filtered, so their zeros prove nothing and the gate refuses as 'not readable unfiltered'. Positive control:
        the same role with BYPASSRLS passes the same gate. PROBE2 without SELECT: the gate read fails, refused. A
        replica never proves live visibility; the live-shaped BYPASSRLS applier passes in the N1 applier suite."""
        e, sha, m = extended()
        start = {"expected_dra_content_sha256": S["h1"]}
        exp = lo.parse_expected_start(S["h1"], None)
        direct = ", ".join(r for r in lo.RELEASE_GATE_RELATIONS if r != "matrix_map.source_positions")
        before = state(DRA_X)
        q(f"CREATE ROLE {PROBE} NOLOGIN NOBYPASSRLS")
        q(f"CREATE ROLE {PROBE}2 NOLOGIN NOBYPASSRLS")
        q(f"GRANT USAGE ON SCHEMA matrix_map TO {PROBE}, {PROBE}2")
        q(f"GRANT SELECT ON {direct} TO {PROBE}")
        q(f"GRANT matrix_map_owner TO {PROBE}")

        def as_role(role):
            c = sp.connect()
            with c.cursor() as cur:
                cur.execute(f"SET ROLE {role}")
            c.commit()
            return c
        try:
            c = as_role(PROBE)
            try:
                with c.cursor() as cur:
                    cur.execute("SELECT bool_and(has_table_privilege(r::regclass, 'SELECT')),"
                                " bool_or(row_security_active(r::regclass)) FROM unnest(%s::text[]) r",
                                (list(lo.RELEASE_GATE_RELATIONS),))
                    self.assertEqual(cur.fetchone(), (True, True))   # every privilege, but filtered
                c.rollback()
                with self.assertRaisesRegex(PlanError, "dra_release_registrations is not readable unfiltered"):
                    lo.run(c, e, sha, m, overlap_recheck_raw=sp.RECHECK_RAW, **start)
            finally:
                c.close()
            q(f"ALTER ROLE {PROBE} BYPASSRLS")   # positive control: same privileges, now unfiltered
            c = as_role(PROBE)
            try:
                with c.cursor() as cur:
                    rec = lo.release_gate(cur, m, exp, locked=False)
                self.assertEqual(rec["relations_readable_unfiltered"], sorted(lo.RELEASE_GATE_RELATIONS))
                self.assertEqual(rec["role"], PROBE)
            finally:
                c.rollback()
                c.close()
            c = as_role(f"{PROBE}2")
            try:
                with self.assertRaisesRegex(PlanError, r"gate read failed \(.*SQLSTATE 42501\)"):
                    lo.run(c, e, sha, m, overlap_recheck_raw=sp.RECHECK_RAW, **start)
            finally:
                c.close()
            self.assertEqual(state(DRA_X), before)
        finally:
            q(f"REVOKE matrix_map_owner FROM {PROBE}")
            q(f"REVOKE ALL ON {direct} FROM {PROBE}")
            q(f"REVOKE USAGE ON SCHEMA matrix_map FROM {PROBE}, {PROBE}2")
            q(f"DROP ROLE {PROBE}")
            q(f"DROP ROLE {PROBE}2")

    def test_7_extension_registration_started_during_load_waits_and_history_unchanged(self):
        """Load-first order: the apply holds the advisory key (and, for this existing DRA, the DRA row lock that the
        registration's foreign-key check also waits on: a second serializer, so the pinned trigger is defence in
        depth here) from before the gate to COMMIT; a registration INSERT started meanwhile waits and completes only
        after the load. History is unchanged; the audit records the
        expected existing hash; the readback and a later dry-run check the NEW state."""
        e, sha, m = extended()
        hist = history_md5(DRA_X)
        paused, go, out, reg = threading.Event(), threading.Event(), {}, {}
        orig = lo.overlap_recheck

        def held(cur, recheck, manifest):   # test-only pause AFTER the gate, inside the locked transaction
            paused.set()
            go.wait(30)
            return orig(cur, recheck, manifest)

        def load():
            try:
                out["ok"] = call(e, sha, m, apply=True, plan=S["plan_ext"], expected_dra_content_sha256=S["h1"])
            except Exception as exc:  # noqa: BLE001
                out["err"] = exc
            out["t"] = time.monotonic()

        def registration():
            c = sp.connect()
            try:
                with c.cursor() as cur:
                    cur.execute("INSERT INTO matrix_map.dra_release_registrations (dra_id, audience,"
                                " disposition_ref, statistics_mode, statistics_authorization_ref, publisher_user_id,"
                                " content_sha256) VALUES (%s,'members','AQ-REL-L','S3','AQ-STATS-L',%s,%s)",
                                (DRA_X, rep.ADMIN, "0" * 64))
                c.commit()
                reg["t"] = time.monotonic()
            except Exception as exc:  # noqa: BLE001
                reg["err"] = exc
            finally:
                c.close()
        lo.overlap_recheck = held
        try:
            t = sp.start_thread(load)
            self.assertTrue(paused.wait(30))
            r = sp.start_thread(registration)
            wait_for_advisory_waiter(self)       # the registration INSERT's serializer is WAITING on the load's key
            self.assertNotIn("t", reg)
            go.set()
            sp.join_or_fail(self, t, r)
        finally:
            go.set()
            lo.overlap_recheck = orig
        try:
            self.assertIn("ok", out, out)
            self.assertNotIn("err", reg, reg)
            self.assertIn("t", reg)                   # it completed once the load had committed
            res = out["ok"]
            self.assertTrue(res["readback"]["ok"])
            self.assertEqual(res["counts"]["positions_insert"], 1)
            self.assertEqual((res["counts"]["samples_insert"], res["counts"]["events_insert"],
                              res["counts"]["measurements_insert"], res["counts"]["positions_update"],
                              res["counts"]["create_dra"]), (0, 0, 0, 0, False))
            self.assertEqual(res["counts"]["rejected"], S["rejected"])   # the fixture's inherent rejections only
            self.assertEqual(res["release_gate"]["expected"], {"dra_state": "present", "content_sha256": S["h1"]})
            new = res["dra_content_sha256"]
            self.assertNotEqual(new, S["h1"])
            self.assertEqual(history_md5(DRA_X, exclude=f"{'a' * 64}:GX"), hist)   # prior rows unchanged
            gates = {g["expected"]["dra_state"]: g for (g,) in q(
                "SELECT args_summary -> 'release_gate' FROM matrix_map.service_role_audit"
                " WHERE args_summary ->> 'dra_id' = %s", (DRA_X,))}
            self.assertEqual(sorted(gates), ["absent", "present"])   # one audit row per committed operation
            self.assertEqual(gates["present"]["observed_content_sha256"], S["h1"])
            self.assertTrue(gates["present"]["lock_protected"])
        finally:
            void_open(DRA_X)
        # replay on the NEW state: the old expected hash is refused, the audited new hash plans nothing to write
        self.assert_refused(lambda: call(e, sha, m, expected_dra_content_sha256=S["h1"]), "content differs")
        replay = call(e, sha, m, expected_dra_content_sha256=new)
        self.assertEqual((replay["counts"]["positions_insert"], replay["counts"]["measurements_insert"],
                          replay["counts"]["create_dra"]), (0, 0, False))

    def test_8_independent_dra_unaffected(self):
        e, sha, m = sp.cohort("c", DRA_Y)
        dry = call(e, sha, m, expected_dra_absent=True)
        out = call(e, sha, m, apply=True, plan=dry["plan_sha256"], expected_dra_absent=True)
        self.assertTrue(out["readback"]["ok"])
        self.assertEqual(out["release_gate"]["expected"], {"dra_state": "absent"})
        self.assertEqual(state(DRA_X)["audit"], 2)   # the other DRA's audit rows are untouched


if __name__ == "__main__":
    unittest.main(verbosity=2)
