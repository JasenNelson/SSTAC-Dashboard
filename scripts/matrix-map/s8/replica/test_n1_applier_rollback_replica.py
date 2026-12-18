"""N1 replica tests as a LIVE-SHAPED, NON-SUPERUSER applier, plus the N1 rollback draft (N1 review P3-6, P3-9).

Runs ONLY against a disposable local Docker container started by test_release_control_replica's harness. Never
connects to a hosted database; DATABASE_URL is never read. Synthetic data only.

The default replica's postgres is SUPERUSER, which bypasses ownership, EXECUTE and RLS checks. This module starts
its own container whose bootstrap superuser is supabase_admin (as on Supabase) and creates `postgres` shaped like
live postgres (LOGIN, NOSUPERUSER, BYPASSRLS, member of matrix_map_owner, owner of the matrix_map schema and tables;
M's guards identify the reviewed loader as current_user = 'postgres', so the role name matters). As that postgres
it applies M, then N1 (each file as-is, autocommit: the file owns its transaction), runs the pre-N1 and the N1
loaders and the rollback. The scenario is ordered (test_1 .. test_5):
  1. the applier is live-shaped and N1 applied as it (owners, SECURITY DEFINER/INVOKER, FORCE RLS read);
  2. N1 keeps every hash and the replaced functions' grants; an unbackfilled canary cannot be published;
  3. the rollback draft (scripts/matrix-map/s8/n1_rollback_draft.sql, or S8_N1_ROLLBACK_PATH) restores M exactly: the
     matrix_map catalog equals the pre-N1 catalog, the canary's audited hash is back, the unbackfilled canary
     publishes again and the pre-N1 loader loads again (M behaviour);
  4. N1 re-applies after the rollback and the N1 loader applies a cohort as the non-superuser applier;
  5. with positions present the rollback refuses and changes nothing.
The rollback file is required: if it is missing the module FAILS. S8_N1_ROLLBACK_PATH=none skips the rollback
steps explicitly (reported as skipped with the reason), never silently.

Usage:  <venv python> -m unittest scripts/matrix-map/s8/replica/test_n1_applier_rollback_replica.py
"""
from __future__ import annotations

import os
import pathlib
import sys
import time
import unittest
import uuid

import psycopg2

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import test_release_control_replica as rep  # noqa: E402

# This module's own container: supabase_admin is the bootstrap superuser, postgres is created non-superuser. The
# shared helpers (test_source_positions_replica) read rep.REPLICA at call time, so they use this container.
# Swapped into rep.REPLICA only between setUpModule and tearDownModule (review P3-A), so importing this module next to
# another replica module in one process does not replace that module's container.
_N1_REPLICA = rep.Replica(container=f"s8-n1-applier-replica-{uuid.uuid4().hex[:8]}", superuser="supabase_admin")
_SAVED_REPLICA = rep.REPLICA
import test_source_positions_replica as sp  # noqa: E402  (helpers only; its tests are not collected here)
import s8_aquatic_load as lo  # noqa: E402

ROOT = HERE.parents[3]
M_FILE = rep.MIGRATION
N1_FILE = ROOT / "supabase" / "migrations" / "20261214120000_matrix_map_s8_source_positions.sql"
_RB_ENV = (os.environ.get("S8_N1_ROLLBACK_PATH") or "").strip()
ROLLBACK_FILE = None if _RB_ENV.lower() == "none" else pathlib.Path(
    _RB_ENV or ROOT / "scripts" / "matrix-map" / "s8" / "n1_rollback_draft.sql")
APPLIER, APPLIER_PW = "postgres", "local-replica-only-applier"

DRA_CANARY, DRA_OLD_AFTER_RB, DRA_N1 = sp._dra(51), sp._dra(52), sp._dra(53)
S: dict = {}
_SAVED_IDENTITY = lo.verify_code_identity

# Every matrix_map function (definition md5, owner, SECURITY DEFINER, ACL, settings), trigger (definition md5,
# enabled), relation (kind, owner, ACL), constraint and the schema ACL: the restored state must equal M's.
CATALOG_SQL = """
SELECT 'fn ' || p.oid::regprocedure::text || ' ' || md5(pg_get_functiondef(p.oid)) || ' '
       || pg_get_userbyid(p.proowner) || ' ' || p.prosecdef || ' ' || coalesce(p.proacl::text, '-') || ' '
       || coalesce(p.proconfig::text, '-')
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'matrix_map' AND p.prokind = 'f'
UNION ALL
SELECT 'tg ' || c.relname || '.' || t.tgname || ' ' || md5(pg_get_triggerdef(t.oid)) || ' ' || t.tgenabled::text
FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'matrix_map' AND NOT t.tgisinternal
UNION ALL
SELECT 'rel ' || c.relname || ' ' || c.relkind::text || ' ' || pg_get_userbyid(c.relowner) || ' '
       || coalesce(c.relacl::text, '-') || ' ' || c.relrowsecurity || ' ' || c.relforcerowsecurity
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'matrix_map'
UNION ALL
SELECT 'con ' || conrelid::regclass::text || ' ' || conname || ' ' || md5(pg_get_constraintdef(oid))
FROM pg_constraint WHERE connamespace = 'matrix_map'::regnamespace
UNION ALL
SELECT 'nsp ' || coalesce(nspacl::text, '-') || ' ' || pg_get_userbyid(nspowner) FROM pg_namespace
WHERE nspname = 'matrix_map'
ORDER BY 1"""


def su():
    return rep.REPLICA.connect()


def app(**kw):
    return rep.REPLICA.connect(user=APPLIER, password=APPLIER_PW, **kw)


def apply_file(path: pathlib.Path) -> None:
    """Runs a migration/rollback file as-is as the applier, autocommit (the file owns its transaction)."""
    c = app()
    c.autocommit = True
    try:
        with c.cursor() as cur:
            cur.execute(path.read_text(encoding="utf-8"))
    finally:
        c.close()


def query(sql: str, params=None, conn_factory=su) -> list:
    c = conn_factory()
    try:
        with c.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        c.rollback()
        c.close()


def catalog() -> list[str]:
    return [r[0] for r in query(CATALOG_SQL)]


def content_hash(dra: str) -> str:
    return query("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,), app)[0][0]


def flip_canary_refusal(dra: str) -> str | None:
    """Registers the current content and tries the guarded publication; always rolled back. Returns the error
    text, or None when publication succeeds."""
    c = su()
    try:
        with c.cursor() as cur:
            sp.register(cur, dra)
            try:
                sp.flip(cur, dra)
                cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (dra,))
                return None if cur.fetchone()[0] is True else "not public"
            except psycopg2.Error as exc:
                return str(exc)
    finally:
        c.rollback()
        c.close()


def setUpModule() -> None:  # noqa: N802
    if ROLLBACK_FILE is not None and not ROLLBACK_FILE.is_file():
        raise FileNotFoundError(f"N1 rollback draft not found: {ROLLBACK_FILE} (set S8_N1_ROLLBACK_PATH to its "
                                "path, or S8_N1_ROLLBACK_PATH=none to skip the rollback steps explicitly)")
    lo.verify_code_identity = lambda _sha: None  # synthetic manifests pin no commit; unit-tested elsewhere
    rep.REPLICA = _N1_REPLICA
    try:
        rep.REPLICA.start()
        _setup()
    except BaseException:
        try:
            rep.REPLICA.stop()
        finally:
            rep.REPLICA = _SAVED_REPLICA
            lo.verify_code_identity = _SAVED_IDENTITY
        raise


def tearDownModule() -> None:  # noqa: N802
    lo.verify_code_identity = _SAVED_IDENTITY
    try:
        rep.REPLICA.stop()
    finally:
        rep.REPLICA = _SAVED_REPLICA


def _setup() -> None:
    c = su()
    c.autocommit = True
    with c.cursor() as cur:
        # The applier, shaped like live postgres: not superuser, BYPASSRLS, member of matrix_map_owner (granted by the
        # bootstrap), owner of the matrix_map schema, its tables and the functions live postgres owns.
        cur.execute(f"CREATE ROLE {APPLIER} LOGIN PASSWORD %s NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS",
                    (APPLIER_PW,))
        # Superuser (supabase_admin) part: the live-shape bootstrap (roles, extensions, pre-M objects), synthetic rows.
        cur.execute(rep.BOOTSTRAP.read_text(encoding="utf-8"))
        cur.execute("INSERT INTO public.user_roles (user_id, role) VALUES (%s,'admin'),(%s,'matrix_admin'),(%s,'member')",
                    (rep.ADMIN, rep.ADMIN2, rep.MEMBER))
        cur.execute("INSERT INTO matrix_map.substances (key, display_name, contaminant_class) VALUES"
                    " ('synthetic_a', 'Synthetic A', 'class_a'), ('synthetic_b', 'Synthetic B', 'class_b')")
        cur.execute(f"GRANT matrix_map_owner, anon, authenticated, service_role TO {APPLIER}")
        cur.execute(f"ALTER SCHEMA matrix_map OWNER TO {APPLIER}")
        cur.execute(f"SELECT format('ALTER TABLE %I.%I OWNER TO {APPLIER}', schemaname, tablename) FROM pg_tables"
                    " WHERE schemaname = 'matrix_map'")
        for (stmt,) in cur.fetchall():
            cur.execute(stmt)
        cur.execute(f"SELECT format('ALTER FUNCTION %s OWNER TO {APPLIER}', p.oid::regprocedure) FROM pg_proc p"
                    " JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " WHERE n.nspname = 'matrix_map' AND pg_get_userbyid(p.proowner) = current_user")
        for (stmt,) in cur.fetchall():
            cur.execute(stmt)
    c.close()
    apply_file(M_FILE)                       # M as the non-superuser applier
    e, sha, m = sp.cohort("1", DRA_CANARY)
    S["canary"] = sp.run_old_loader(e, m, user=APPLIER, password=APPLIER_PW)   # pre-N1 loader, as the applier
    S["canary_hash_m"] = content_hash(DRA_CANARY)
    S["catalog_m"] = catalog()
    # P3-1: while a writer holds ROW EXCLUSIVE on measurements, N1 aborts after its 5 s lock_timeout (55P03) as a
    # whole: nothing applied, and later writers are not queued indefinitely behind it.
    blocker = su()
    try:
        with blocker.cursor() as bc:
            bc.execute("LOCK TABLE matrix_map.measurements IN ROW EXCLUSIVE MODE")
        t0 = time.monotonic()
        try:
            apply_file(N1_FILE)
            S["n1_blocked"] = ("applied", time.monotonic() - t0)
        except psycopg2.Error as exc:
            S["n1_blocked"] = (exc.pgcode, time.monotonic() - t0)
    finally:
        blocker.rollback()
        blocker.close()
    S["catalog_after_blocked"] = catalog()
    apply_file(N1_FILE)                      # N1 as the non-superuser applier
    S["canary_hash_n1"] = content_hash(DRA_CANARY)
    S["catalog_n1"] = catalog()


class AppliedAsNonSuperuserThenRolledBack(unittest.TestCase):
    def test_1_applier_is_live_shaped_and_n1_applied_as_it(self):
        self.assertTrue(S["canary"]["ok"], S["canary"])
        self.assertEqual(query("SELECT rolsuper, rolbypassrls, pg_has_role(%s, 'matrix_map_owner', 'MEMBER')"
                               " FROM pg_roles WHERE rolname = %s", (APPLIER, APPLIER)), [(False, True, True)])
        rows = dict((r[0], r[1:]) for r in query(
            "SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef FROM pg_proc p"
            " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'matrix_map' AND p.proname IN"
            " ('dra_release_content_sha256', 'serialize_substance_write_with_release',"
            "  'fetch_coverage_with_release_state', 'enforce_measurement_source_position',"
            "  'enforce_source_position_linkage', 'enforce_publish_requires_positions')"))
        self.assertEqual(rows, {"dra_release_content_sha256": ("matrix_map_owner", False),
                                "serialize_substance_write_with_release": ("matrix_map_owner", True),
                                "fetch_coverage_with_release_state": ("matrix_map_owner", True),
                                "enforce_measurement_source_position": ("matrix_map_owner", True),
                                "enforce_source_position_linkage": ("matrix_map_owner", True),
                                "enforce_publish_requires_positions": ("matrix_map_owner", True)})
        self.assertEqual(query("SELECT pg_get_userbyid(relowner), relforcerowsecurity FROM pg_class"
                               " WHERE oid = 'matrix_map.source_positions'::regclass"), [(APPLIER, True)])
        # The applier (owner under FORCE RLS, BYPASSRLS) reads the table; the pins match on this live-shaped apply.
        self.assertEqual(query("SELECT count(*) FROM matrix_map.source_positions", conn_factory=app), [(0,)])
        c = app()
        try:
            with c.cursor() as cur:
                self.assertEqual(lo.verify_n1_objects(cur)["n1_pin_check"], "MATCH")
        finally:
            c.rollback()
            c.close()

    def test_1b_n1_aborts_whole_on_a_lock_conflict(self):
        code, elapsed = S["n1_blocked"]
        self.assertEqual(code, "55P03")
        self.assertTrue(4.0 <= elapsed < 30.0, elapsed)
        self.assertEqual(S["catalog_after_blocked"], S["catalog_m"])   # nothing of N1 applied

    def test_2_n1_keeps_hashes_and_grants_and_guards_the_unbackfilled_canary(self):
        self.assertEqual(S["canary_hash_n1"], S["canary_hash_m"])
        self.assertEqual(S["canary_hash_n1"], S["canary"]["dra_content_sha256"])   # the audited hash
        for fn in lo.N1_REPLACED_FUNCTIONS:   # P3-2: EXECUTE only for the owner (replica: no postgres grantee)
            with self.subTest(fn=fn):
                self.assertEqual(query("SELECT proacl::text FROM pg_proc WHERE oid = %s::regprocedure", (fn,)),
                                 [("{matrix_map_owner=X/matrix_map_owner}",)])
        refusal = flip_canary_refusal(DRA_CANARY)
        self.assertIsNotNone(refusal)
        self.assertIn("without their MEASURED source position", refusal)

    def test_3_rollback_restores_m_exactly(self):
        if ROLLBACK_FILE is None:
            self.skipTest("S8_N1_ROLLBACK_PATH=none: rollback steps skipped explicitly")
        text = ROLLBACK_FILE.read_text(encoding="utf-8")
        m_text = M_FILE.read_text(encoding="utf-8")
        for start, end in (("CREATE OR REPLACE FUNCTION matrix_map.dra_release_content_sha256(p_dra_id uuid)",
                            "FROM PUBLIC, anon, authenticated;"),
                           ("CREATE OR REPLACE FUNCTION matrix_map.serialize_substance_write_with_release()",
                            "FROM PUBLIC, anon, authenticated;")):
            i = m_text.index(start)
            m_block = m_text[i:m_text.index(end, i) + len(end)]
            self.assertIn(m_block, text)   # byte-for-byte copy of M's definition, owner and REVOKE
        self.assertNotEqual(S["catalog_n1"], S["catalog_m"])
        apply_file(ROLLBACK_FILE)          # as the non-superuser applier
        S["rolled_back"] = True
        self.assertEqual(catalog(), S["catalog_m"])   # every matrix_map object equals the pre-N1 (M) state
        self.assertEqual(content_hash(DRA_CANARY), S["canary_hash_m"])
        self.assertEqual(content_hash(DRA_CANARY), S["canary"]["dra_content_sha256"])
        # M behaviour: the unbackfilled canary publishes again, and the pre-N1 loader loads S8 measurements again.
        self.assertIsNone(flip_canary_refusal(DRA_CANARY))
        e, _sha, m = sp.cohort("2", DRA_OLD_AFTER_RB)
        out = sp.run_old_loader(e, m, user=APPLIER, password=APPLIER_PW)
        self.assertTrue(out["ok"], out)

    def test_4_n1_reapplies_and_the_n1_loader_applies_as_the_non_superuser(self):
        if S.get("rolled_back"):
            apply_file(N1_FILE)            # re-applicable after the rollback
            self.assertEqual(content_hash(DRA_CANARY), S["canary_hash_m"])
        extra = [sp.T._rec("N1", "EV-1", "AN-B", "NOT_ANALYZED", None, line=11)]
        e, sha, m = sp.cohort("3", DRA_N1, na=True, pt=True, bounds=False, extra_records=extra)
        c = app()
        try:
            dry = sp.run(c, e, sha, m)
            out = sp.run(c, e, sha, m, apply=True, approved_plan_sha256=dry["plan_sha256"])
        finally:
            c.close()
        self.assertTrue(out["readback"]["ok"])
        self.assertEqual(out["preflight"]["n1_pin_check"], "MATCH")
        self.assertEqual(out["positions_by_kind"]["inserted"], {"MEASURED": 1, "NOT_ANALYZED": 2,
                                                               "PRINTED_LESS_THAN": 1})
        self.assertEqual(query("SELECT invoked_by_role FROM matrix_map.service_role_audit"
                               " WHERE args_summary ->> 'dra_id' = %s", (DRA_N1,)), [(APPLIER,)])
        self.assertEqual(query("SELECT count(*) FROM matrix_map.source_positions"), [(4,)])

    def test_5_rollback_refuses_once_positions_exist(self):
        if ROLLBACK_FILE is None:
            self.skipTest("S8_N1_ROLLBACK_PATH=none: rollback steps skipped explicitly")
        before = catalog()
        hash_before = content_hash(DRA_N1)
        with self.assertRaises(psycopg2.Error) as ctx:
            apply_file(ROLLBACK_FILE)
        self.assertIn("holds rows", str(ctx.exception))
        self.assertEqual(catalog(), before)          # nothing changed (one transaction)
        self.assertEqual(content_hash(DRA_N1), hash_before)
        self.assertEqual(query("SELECT count(*) FROM matrix_map.source_positions"), [(4,)])


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if result.wasSuccessful() else 1)
