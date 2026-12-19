"""Replica test: both loaders' member-hidden suppression check before AND after the group 4a migration.

Runs ONLY against one disposable local Docker container started through the S8 replica harness with the tmpfs run-flag
patch (_replica_tmpfs.py): bootstrap -> M -> N1 -> retained generalization, i.e. the current repository state, whose
fetch_samples_with_hidden_summary(jsonb) is the definition live today. The tests then apply the EXACT group 4a
migration bytes (fixture copy of supabase/migrations/20261219120000_matrix_map_hide_empty_samples.sql) and check the
new (jsonb, boolean) definition. Synthetic data only; DATABASE_URL is never read.

Proves, for s8_aquatic_load and retained_aquatic_load alike:
  before: exactly one overload, (jsonb), whose md5 equals the reviewed pin -> suppression accepted;
  after:  exactly one overload, (jsonb, boolean), whose md5 equals the reviewed pin -> suppression accepted
          (this is the replica measurement behind the new pin);
  refused (fail closed): a weakened new definition (predicate only in a comment); an extra unknown overload; the old
          and new overloads present together; the old signature carrying the new body's md5 cannot occur, and the
          pairing is unit-tested in test_retained_load_plan.py.

Usage:  <venv python> -I -B scripts/matrix-map/retained/replica/test_member_hidden_compat_replica.py
"""
from __future__ import annotations

import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
S8_REPLICA = HERE.parents[1] / "s8" / "replica"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(S8_REPLICA))
sys.path.insert(0, str(S8_REPLICA.parent))

import _replica_tmpfs as tmpfs  # noqa: E402
import test_release_control_replica as rep  # noqa: E402  (read-only reuse of the S8 harness)
import s8_aquatic_load as s8w  # noqa: E402
import retained_aquatic_load as rw  # noqa: E402

tmpfs.install(rep)
tmpfs.install_retained_after_n1(rep)

OLD_SIG = "matrix_map.fetch_samples_with_hidden_summary(jsonb)"
NEW_SIG = "matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean)"
MH_LABEL = f"PIN_MISMATCH {rw.MEMBER_HIDDEN_SUMMARY_NAME} (member-hidden"
PARAMS = {"p1": s8w.MEMBER_HIDDEN_PREDICATES[0], "p2": s8w.MEMBER_HIDDEN_PREDICATES[1]}

setUpModule = rep.setUpModule  # noqa: N816
tearDownModule = rep.tearDownModule  # noqa: N816


def _conn():
    conn = rep.REPLICA.connect()
    conn.autocommit = True
    return conn


def _state(cur) -> dict:
    """What each loader concludes from the live catalog: the overload rows, the S8 verdict, the retained verdict."""
    cur.execute(s8w.MEMBER_HIDDEN_SUMMARY_SQL, PARAMS)
    s8_rows = [list(r) for r in cur.fetchall()]
    cur.execute(rw.MEMBER_HIDDEN_SUMMARY_SQL, PARAMS)
    rw_rows = [list(r) for r in cur.fetchall()]
    live = rw.read_pins(cur)
    return {"rows": s8_rows, "rw_rows": rw_rows, "s8_ok": s8w.member_hidden_suppressed(s8_rows),
            "rw_ok": rw.member_hidden_suppressed(rw_rows),
            "rw_pin_problem": any(p.startswith(MH_LABEL) for p in rw.check_pins(live)),
            "rw_live": live["member_hidden"]}


class MemberHiddenCompat(unittest.TestCase):
    """Ordered (unittest sorts by name): 1 before, 2 apply + after, 3-5 fail-closed cases in the after state."""

    def assert_accepted(self, st: dict, sig: str) -> None:
        self.assertEqual([r[0] for r in st["rows"]], [sig])
        self.assertEqual(st["rows"][0][1], s8w.MEMBER_HIDDEN_SUMMARY_ACCEPTED[sig])
        self.assertIs(st["rows"][0][2], True)
        self.assertEqual(st["rw_rows"], st["rows"])
        self.assertEqual(st["rw_live"], st["rows"])
        self.assertTrue(st["s8_ok"])
        self.assertTrue(st["rw_ok"])
        self.assertFalse(st["rw_pin_problem"])

    def assert_refused(self, st: dict) -> None:
        self.assertFalse(st["s8_ok"])
        self.assertFalse(st["rw_ok"])
        self.assertTrue(st["rw_pin_problem"])

    def test_1_before_group4a_current_definition_accepted(self):
        conn = _conn()
        try:
            with conn.cursor() as cur:
                self.assert_accepted(_state(cur), OLD_SIG)
        finally:
            conn.close()

    def test_2_after_group4a_exact_new_definition_accepted(self):
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute(tmpfs.GROUP4A_MIGRATION.read_text(encoding="utf-8"))
                st = _state(cur)
                self.assert_accepted(st, NEW_SIG)
                # the RPC still answers both argument forms the app and the harnesses use
                for sql in ("SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)",
                            "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL, true)"):
                    cur.execute("BEGIN")
                    cur.execute("SET LOCAL ROLE authenticated")
                    cur.execute("SELECT set_config('request.jwt.claims', %s, true)",
                                ('{"sub": "%s", "email": "user@example.invalid"}' % rep.ADMIN,))
                    cur.execute(sql)
                    self.assertIn("empty_samples_included", cur.fetchone()[0])
                    cur.execute("ROLLBACK")
        finally:
            conn.close()

    def _with_new_def(self, mutate) -> dict:
        """Run mutate(cur, original_def) in the after state, read both loaders' verdicts, then restore exactly."""
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT pg_get_functiondef('{NEW_SIG}'::regprocedure)")
                original = cur.fetchone()[0]
                cur.execute("BEGIN")
                try:
                    mutate(cur, original)
                    return _state(cur)
                finally:
                    cur.execute("ROLLBACK")
                    self.assert_accepted(_state(cur), NEW_SIG)
        finally:
            conn.close()

    def test_3_after_group4a_weakened_definition_refused(self):
        def weaken(cur, original):
            weakened = original.replace("AND d.release_control_ref IS NULL",
                                        "/* AND d.release_control_ref IS NULL */", 1)
            self.assertNotEqual(weakened, original)
            cur.execute(weakened)
        self.assert_refused(self._with_new_def(weaken))

    def test_4_after_group4a_extra_unknown_overload_refused(self):
        def extra(cur, _original):
            cur.execute("CREATE FUNCTION matrix_map.fetch_samples_with_hidden_summary(p text) RETURNS jsonb"
                        " LANGUAGE sql AS $$ SELECT '{}'::jsonb $$")
        st = self._with_new_def(extra)
        self.assertEqual(len(st["rows"]), 2)
        self.assert_refused(st)

    def test_5_after_group4a_old_and_new_overloads_together_refused(self):
        def both(cur, original):
            # the old signature with the new body: two reviewed-looking overloads must still fail closed
            cur.execute(original.replace("p_include_empty boolean DEFAULT false", "", 1)
                        .replace("p_bbox jsonb DEFAULT NULL::jsonb, ", "p_bbox jsonb", 1)
                        .replace("CREATE OR REPLACE FUNCTION", "CREATE FUNCTION", 1))
        st = self._with_new_def(both)
        self.assertEqual([r[0] for r in st["rows"]], [OLD_SIG, NEW_SIG])
        self.assert_refused(st)


if __name__ == "__main__":
    unittest.main(verbosity=2)
