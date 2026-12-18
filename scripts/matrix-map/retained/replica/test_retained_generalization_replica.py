"""Replica rehearsal of supabase/migrations/20261217120000_matrix_map_retained_cohort_generalization.sql.

Runs ONLY against one disposable local Docker container (postgis/postgis:17-3.5-alpine, PGDATA on tmpfs, named
retained-g1-<uuid8>, removed with `docker rm -f -v`), started through the S8 replica harness with the run-flag patch in
_replica_tmpfs.py. Never connects to a hosted database; DATABASE_URL is never read. Synthetic data only: no held
identifiers, labels, values or hashes.

Shape: live-like applier (postgres NOSUPERUSER BYPASSRLS, member of matrix_map_owner, owner of the schema, tables and
the functions live postgres owns; supabase_admin is the bootstrap superuser), as in the S8 N1 applier suite.

Sequence (setUpModule): bootstrap -> M -> N1 (as the applier) -> synthetic S8-shaped content in two release-controlled
DRAs (one published) -> V1 RPC snapshots -> the new migration refused under a held lock (5 s lock_timeout, nothing
applied) -> the new migration (V1 untouched, V2 added) -> V1 and V2 snapshots, the pinned S8 loader's N1 pin check ->
DOWN SQL (from the migration header; the catalog must equal the pre-migration catalog exactly) -> the new migration
re-applied -> synthetic retained-shaped content in a third release-controlled DRA (new origins,
PRINTED_UNINTERPRETED, row axis) -> the DOWN SQL now refused as a whole.

Optional: RETAINED_LIVE_FINGERPRINTS=<path to a JSON file {"functions": {proname: [md5(prosrc), prosecdef, acl]}}>
compares the replica's post-N1 function bodies with a read-only live capture (repo-vs-live parity). The file is
never committed; without it that one test is skipped.

Usage:  <venv python> -I -B scripts/matrix-map/retained/replica/test_retained_generalization_replica.py
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
import time
import unittest
import uuid

import psycopg2
import psycopg2.errors

HERE = pathlib.Path(__file__).resolve().parent
S8_REPLICA = HERE.parents[1] / "s8" / "replica"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(S8_REPLICA))
sys.path.insert(0, str(S8_REPLICA.parent))

import _replica_tmpfs as tmpfs  # noqa: E402
import test_release_control_replica as rep  # noqa: E402  (read-only reuse of the S8 harness)
import s8_aquatic_load as s8_loader  # noqa: E402  (read-only: its N1 pin check is run against the replica)

tmpfs.install(rep)

ROOT = HERE.parents[3]
M_FILE = rep.MIGRATION
N1_FILE = ROOT / "supabase" / "migrations" / "20261214120000_matrix_map_s8_source_positions.sql"
RET_FILE = tmpfs.RETAINED_MIGRATION
APPLIER, APPLIER_PW = "postgres", "local-replica-only-applier"
ADMIN, MEMBER = rep.ADMIN, rep.MEMBER
REPLICA = rep.Replica(container=f"retained-gen-{uuid.uuid4().hex[:8]}", superuser="supabase_admin")

V1_NAME, V2_NAME = "fetch_coverage_with_release_state", "fetch_coverage_with_release_state_v2"
V1_SIG = f"matrix_map.{V1_NAME}(uuid[], text[], text[], integer, integer)"
V2_SIG = f"matrix_map.{V2_NAME}(uuid[], text[], text[], integer, integer)"
FUNCDEF_MD5_SQL = "SELECT md5(pg_get_functiondef(%s::regprocedure))"
LIVE_FP_ENV = "RETAINED_LIVE_FINGERPRINTS"

# Synthetic identities (no real identifiers).
DOC_A, DOC_B, DOC_R = "1" * 64, "2" * 64, "3" * 64
SUB_A, SUB_B = "00000000-0000-4000-8000-00000000aa01", "00000000-0000-4000-8000-00000000aa02"
DRA_A, DRA_B, DRA_R = ("00000000-0000-4000-8000-0000000d0a01", "00000000-0000-4000-8000-0000000d0b01",
                       "00000000-0000-4000-8000-0000000d0c01")
SMP = {k: f"00000000-0000-4000-8000-0000000{n:05d}" for n, k in enumerate(("A1", "A2", "B1", "R1", "R2"), start=101)}
EVT = {k: f"00000000-0000-4000-8000-0000000{n:05d}" for n, k in enumerate(("A1", "A2", "B1", "R1", "R2"), start=201)}
TABLE_S8, TABLE_R = "Synthetic table", "Synthetic transposed table"

# Every matrix_map function, trigger, relation, constraint and the schema ACL (as the S8 N1 applier suite).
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

FP_SQL = """SELECT p.proname, md5(p.prosrc), p.prosecdef, p.proacl::text FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'matrix_map' AND p.proname = ANY (%s)"""

S: dict = {}


# ------------------------------------------------------------------------------------------------------------
# connections and helpers
# ------------------------------------------------------------------------------------------------------------
def su():
    return REPLICA.connect()


def app():
    return REPLICA.connect(user=APPLIER, password=APPLIER_PW)


def apply_text(text: str) -> None:
    """Runs SQL text as the applier, autocommit (the text owns its transaction)."""
    c = app()
    c.autocommit = True
    try:
        with c.cursor() as cur:
            cur.execute(text)
    finally:
        c.close()


def apply_text_as_superuser(text: str) -> None:
    """Runs SQL text as the bootstrap superuser, autocommit (used only to seed synthetic scale data)."""
    c = su()
    c.autocommit = True
    try:
        with c.cursor() as cur:
            cur.execute(text)
    finally:
        c.close()


def query(sql: str, params=None, factory=su) -> list:
    c = factory()
    try:
        with c.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        c.rollback()
        c.close()


def catalog() -> list[str]:
    return [r[0] for r in query(CATALOG_SQL)]


def catalog_key(line: str) -> str:
    parts = line.split(" ")
    return " ".join(parts[:3]) if parts[0] == "con" else " ".join(parts[:2])


def changed_keys(before: list[str], after: list[str]) -> set[str]:
    b, a = set(before), set(after)
    return {catalog_key(x) for x in (b - a) | (a - b)}


def fingerprints() -> dict:
    live = load_live_fingerprints()
    names = sorted(set(live or {}) | {V1_NAME, V2_NAME})
    return {r[0]: [r[1], r[2], r[3]] for r in query(FP_SQL, (names,))}


def funcdef_md5(sig: str) -> str:
    return query(FUNCDEF_MD5_SQL, (sig,))[0][0]


def s8_pin_check() -> str:
    """Runs the pinned S8 loader's N1 pin check (read-only catalog reads) as the applier; returns its verdict."""
    c = app()
    try:
        with c.cursor() as cur:
            return s8_loader.verify_n1_objects(cur)["n1_pin_check"]
    except s8_loader.PlanError as exc:
        return f"REFUSED: {exc}"
    finally:
        c.rollback()
        c.close()


def load_live_fingerprints() -> dict | None:
    path = os.environ.get(LIVE_FP_ENV)
    if not path:
        return None
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))["functions"]


def content_hash(dra: str) -> str:
    return query("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))[0][0]


def down_sql() -> str:
    lines = [ln[len("-- DOWN: "):] for ln in RET_FILE.read_text(encoding="utf-8").splitlines()
             if ln.startswith("-- DOWN: ")]
    return "\n".join(lines) + "\n"


def as_user(cur, uid: str) -> None:
    cur.execute("SET LOCAL ROLE authenticated")
    cur.execute("SELECT set_config('request.jwt.claims', %s, true)",
                (json.dumps({"sub": uid, "email": "user@example.invalid"}),))


def reset_role(cur) -> None:
    cur.execute("RESET ROLE")
    cur.execute("SELECT set_config('request.jwt.claims', '', true)")


def rpc(uid: str, sample_ids: list[str], kinds=None, columns=None, limit: int = 100, offset: int = 0,
        fn: str = V2_NAME) -> dict:
    assert fn in (V1_NAME, V2_NAME)
    c = su()
    try:
        with c.cursor() as cur:
            as_user(cur, uid)
            cur.execute(f"SELECT matrix_map.{fn}(%s::uuid[], %s::text[], %s::text[], %s, %s)",
                        (sample_ids, kinds, columns, limit, offset))
            return cur.fetchone()[0]
    finally:
        c.rollback()
        c.close()


def add_zero(obj):
    """V1 payload -> the V2 payload it must equal on S8-only data: every count object gains printed_uninterpreted 0."""
    if isinstance(obj, list):
        return [add_zero(x) for x in obj]
    if isinstance(obj, dict):
        out = {k: add_zero(v) for k, v in obj.items()}
        if "printed_less_than" in out and "printed_uninterpreted" not in out:
            out["printed_uninterpreted"] = 0
        return out
    return obj


def table_id(doc: str, page: int, label: str) -> str:
    return f"{doc}:p{page}:t{hashlib.sha256(label.encode('utf-8')).hexdigest()[:16]}"


def col_key(doc: str, page: int, label: str, analyte_id: str) -> str:
    return f"{table_id(doc, page, label)}|{analyte_id}"


def loader(cur) -> None:
    cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")


def create_dra(cur, dra: str, title: str) -> None:
    loader(cur)
    cur.execute("INSERT INTO matrix_map.dras (id, title, citation, site_id, public, release_control_ref,"
                " consumer_hold_ref, statistics_mode, release_caveat) VALUES (%s, %s, 'cite', '7', false,"
                " %s, 'HOLD-SYN', 'S3', 'Synthetic caveat')", (dra, title, f"RC-SYN-{title}"))


def add_sample(cur, dra: str, key: str, event_date: str | None) -> None:
    loader(cur)
    cur.execute("INSERT INTO matrix_map.samples (id, station_id, display_name, coordinate_source, classification,"
                " classification_source, source_dra_id, source_station_key, coordinate_state) VALUES"
                " (%s, %s, %s, 'none', 'unknown', 'data_unknown', %s, %s, 'unlocated')",
                (SMP[key], f"STN-{key}", f"Synthetic {key}", dra, f"syn:{dra}:{key}"))
    cur.execute("INSERT INTO matrix_map.sample_events (id, sample_id, event_date, date_precision, source_event_key)"
                " VALUES (%s, %s, %s, %s, %s)",
                (EVT[key], SMP[key], event_date, "exact" if event_date else "undated", f"syn:evt:{key}"))


def add_measurement(cur, key: str, event: str, substance: str, origin: str, value: float = 0.25) -> str:
    mid = str(uuid.uuid4())
    loader(cur)
    cur.execute("INSERT INTO matrix_map.measurements (id, sample_event_id, substance_id, medium, value, unit,"
                " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref)"
                " VALUES (%s, %s, %s, 'sediment', %s, 'mg/kg', %s, %s, 'ADJ-SYN', 'DISP-SYN')",
                (mid, event, substance, value, key, origin))
    return mid


def pos_row(doc: str, occ: str, event: str, kind: str, *, page: int = 1, label: str = TABLE_S8, row_index: int = 0,
            col=0, axis=None, prow=None, analyte_id: str | None = None, printed_text: str = "NA",
            threshold=None, unit=None, origin: str = "S8_NEW", substance: str | None = None,
            measurement: str | None = None, interp: str | None = None, extra_pos: dict | None = None,
            drop_pos: tuple = ()) -> dict:
    sp = {"page": page, "table": label, "row_index": row_index, "physical_column_index": col}
    if axis is not None:
        sp["analyte_axis"] = axis
    if prow is not None:
        sp["physical_row_index"] = prow
    sp.update(extra_pos or {})
    for k in drop_pos:
        sp.pop(k, None)
    if analyte_id is None:
        analyte_id = f"row:{prow}" if axis == "row" else f"s8:col:{col}"
    return {
        "source_occurrence_id": f"{doc}:{occ}", "sample_event_id": event, "position_kind": kind,
        "measurement_id": measurement, "source_table_id": table_id(doc, page, label), "source_table_label": label,
        "source_analyte_id": analyte_id, "printed_analyte": f"Analyte {occ}", "substance_id": substance,
        "printed_text": printed_text, "printed_threshold": threshold, "printed_unit": unit, "source_origin": origin,
        "source_adjudication_ref": "ADJ-SYN", "release_disposition_ref": "DISP-SYN", "interpretation_ref": interp,
        "source_position": json.dumps(sp), "original_line_sha256": "f" * 64,
    }


def insert_pos(cur, row: dict) -> None:
    loader(cur)
    cols = list(row)
    cur.execute(f"INSERT INTO matrix_map.source_positions ({', '.join(cols)}) VALUES "
                f"({', '.join('%s' for _ in cols)})", [row[c] for c in cols])


def measured(cur, doc: str, occ: str, event: str, substance: str, origin: str, **kw) -> None:
    mid = add_measurement(cur, f"{doc}:{occ}", event, substance, origin)
    insert_pos(cur, pos_row(doc, occ, event, "MEASURED", printed_text="0.25", unit="mg/kg", origin=origin,
                            substance=substance, measurement=mid, **kw))


# ------------------------------------------------------------------------------------------------------------
# module setup: the sequential rehearsal
# ------------------------------------------------------------------------------------------------------------
def setUpModule() -> None:  # noqa: N802
    rep.REPLICA, S["saved_replica"] = REPLICA, rep.REPLICA
    try:
        REPLICA.start()
        _setup()
    except BaseException:
        try:
            REPLICA.stop()
        finally:
            rep.REPLICA = S["saved_replica"]
        raise


def tearDownModule() -> None:  # noqa: N802
    try:
        REPLICA.stop()
    finally:
        rep.REPLICA = S["saved_replica"]
        sys.stderr.write(f"containers started: {', '.join(tmpfs.STARTED)}\n")


def _bootstrap_live_shape() -> None:
    c = su()
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute(f"CREATE ROLE {APPLIER} LOGIN PASSWORD %s NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS",
                    (APPLIER_PW,))
        cur.execute(rep.BOOTSTRAP.read_text(encoding="utf-8"))
        cur.execute("INSERT INTO public.user_roles (user_id, role) VALUES (%s,'admin'),(%s,'member')", (ADMIN, MEMBER))
        cur.execute("INSERT INTO matrix_map.substances (id, key, display_name) VALUES"
                    " (%s, 'synthetic_a', 'Synthetic A'), (%s, 'synthetic_b', 'Synthetic B')", (SUB_A, SUB_B))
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


def _seed_s8() -> None:
    c = app()
    try:
        with c.cursor() as cur:
            create_dra(cur, DRA_A, "S8-shaped held")
            create_dra(cur, DRA_B, "S8-shaped published")
            add_sample(cur, DRA_A, "A1", "2026-01-02")
            add_sample(cur, DRA_A, "A2", None)
            add_sample(cur, DRA_B, "B1", "2026-02-03")
            measured(cur, DOC_A, "A-M1", EVT["A1"], SUB_A, "S8_NEW", col=3)
            insert_pos(cur, pos_row(DOC_A, "A-N1", EVT["A1"], "NOT_ANALYZED", col=4))
            insert_pos(cur, pos_row(DOC_A, "A-L1", EVT["A1"], "PRINTED_LESS_THAN", col=5, printed_text="<0.050",
                                    threshold=0.05, unit="mg/kg", origin="REUSED_S6"))
            measured(cur, DOC_A, "A-M2", EVT["A1"], SUB_B, "REUSED_S7", col=6, interp="INT-SYN")
            insert_pos(cur, pos_row(DOC_A, "A-N2", EVT["A2"], "NOT_ANALYZED", col=4, row_index=1))
            measured(cur, DOC_B, "B-M1", EVT["B1"], SUB_A, "S8_NEW", col=3)
            insert_pos(cur, pos_row(DOC_B, "B-N1", EVT["B1"], "NOT_ANALYZED", col=4))
        c.commit()
    finally:
        c.close()
    # Publish DRA_B through the registered member release (S8 lifecycle), so a member view exists.
    c = su()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (DRA_B,))
            cur.execute("INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref,"
                        " statistics_mode, statistics_authorization_ref, publisher_user_id, content_sha256)"
                        " VALUES (%s, 'members', 'REL-SYN', 'S3', 'STATS-SYN', %s, %s)",
                        (DRA_B, ADMIN, cur.fetchone()[0]))
            as_user(cur, ADMIN)
            cur.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'synthetic publication')", (DRA_B, ADMIN))
            reset_role(cur)
        c.commit()
    finally:
        c.close()


S8_SAMPLES = [SMP["A1"], SMP["A2"], SMP["B1"]]
S8_CALLS = {
    "admin_all": (ADMIN, {}),
    "admin_na": (ADMIN, {"kinds": ["NOT_ANALYZED"]}),
    "admin_measured_plt": (ADMIN, {"kinds": ["MEASURED", "PRINTED_LESS_THAN"]}),
    "admin_column": (ADMIN, {"columns": [col_key(DOC_A, 1, TABLE_S8, "s8:col:3")]}),
    "admin_page": (ADMIN, {"limit": 2, "offset": 1}),
    "member_all": (MEMBER, {}),
}


def s8_snapshot(fn: str) -> dict:
    return {name: rpc(uid, S8_SAMPLES, fn=fn, **kw) for name, (uid, kw) in S8_CALLS.items()}


def _seed_retained() -> None:
    c = app()
    try:
        with c.cursor() as cur:
            create_dra(cur, DRA_R, "Retained-shaped held")
            add_sample(cur, DRA_R, "R1", None)
            add_sample(cur, DRA_R, "R2", "2026-03-04")
            kw = {"page": 2, "label": TABLE_R}
            measured(cur, DOC_R, "R-M1", EVT["R1"], SUB_A, "RETAINED_BATCH_REUSE", axis="row", prow=7, row_index=7,
                     col=2, **kw)
            measured(cur, DOC_R, "R-M2", EVT["R1"], SUB_B, "RETAINED_DIRECT", axis="column", col=5, **kw)
            insert_pos(cur, pos_row(DOC_R, "R-U1", EVT["R1"], "PRINTED_UNINTERPRETED", axis="row", prow=8, row_index=8,
                                    col=2, printed_text="--", origin="RETAINED_BATCH_REUSE", **kw))
            insert_pos(cur, pos_row(DOC_R, "R-U2", EVT["R1"], "PRINTED_UNINTERPRETED", axis="row", prow=9, row_index=9,
                                    col=2, printed_text="<0,50", unit="ug/g", origin="RETAINED_DIRECT", **kw))
            insert_pos(cur, pos_row(DOC_R, "R-N1", EVT["R1"], "NOT_ANALYZED", axis="row", prow=10, row_index=10,
                                    col=2, origin="RETAINED_DIRECT", **kw))
            insert_pos(cur, pos_row(DOC_R, "R-L1", EVT["R1"], "PRINTED_LESS_THAN", axis="row", prow=11, row_index=11,
                                    col=2, printed_text="<0.05", threshold=0.05, unit="mg/kg",
                                    origin="RETAINED_BATCH_REUSE", **kw))
            insert_pos(cur, pos_row(DOC_R, "R-U3", EVT["R2"], "PRINTED_UNINTERPRETED", axis="row", prow=8, row_index=8,
                                    col=3, printed_text="-", origin="RETAINED_BATCH_REUSE", **kw))
        c.commit()
        S["retained_seed"] = "committed"
    finally:
        c.close()


def _setup() -> None:
    _bootstrap_live_shape()
    apply_text(M_FILE.read_text(encoding="utf-8"))
    apply_text(N1_FILE.read_text(encoding="utf-8"))
    S["fp_n1"] = fingerprints()
    _seed_s8()
    S["hash_before"] = {d: content_hash(d) for d in (DRA_A, DRA_B)}
    S["v1"] = s8_snapshot(V1_NAME)
    S["catalog_before"] = catalog()
    S["v1_md5_before"] = funcdef_md5(V1_SIG)
    S["pin_before"] = s8_pin_check()

    # The new migration under a held conflicting lock on either table: refused after lock_timeout, nothing applied.
    S["blocked"] = {}
    for table in ("measurements", "source_positions"):
        blocker = su()
        try:
            with blocker.cursor() as bc:
                bc.execute(f"LOCK TABLE matrix_map.{table} IN ROW EXCLUSIVE MODE")
            t0 = time.monotonic()
            try:
                apply_text(RET_FILE.read_text(encoding="utf-8"))
                S["blocked"][table] = ("applied", time.monotonic() - t0)
            except psycopg2.Error as exc:
                S["blocked"][table] = (exc.pgcode, time.monotonic() - t0)
        finally:
            blocker.rollback()
            blocker.close()
    S["catalog_after_blocked"] = catalog()

    apply_text(RET_FILE.read_text(encoding="utf-8"))
    S["catalog_after"] = catalog()
    S["fp_after"] = fingerprints()
    S["hash_after"] = {d: content_hash(d) for d in (DRA_A, DRA_B)}
    S["v1_after"] = s8_snapshot(V1_NAME)
    S["v2"] = s8_snapshot(V2_NAME)
    S["v1_md5_after"] = funcdef_md5(V1_SIG)
    S["pin_after"] = s8_pin_check()
    S["comment_v1_after"] = query("SELECT obj_description(%s::regprocedure, 'pg_proc')", (V1_SIG,))[0][0]
    S["comment_v2_after"] = query("SELECT obj_description(%s::regprocedure, 'pg_proc')", (V2_SIG,))[0][0]

    # DOWN while no row uses a new value: V2 dropped, constraints restored (V1 was never touched).
    apply_text(down_sql())
    S["catalog_down"] = catalog()
    S["v1_after_down"] = s8_snapshot(V1_NAME)

    # Re-applicable after the down.
    apply_text(RET_FILE.read_text(encoding="utf-8"))
    S["catalog_reapplied"] = catalog()

    _seed_retained()
    S["hash_r"] = content_hash(DRA_R)
    try:
        apply_text(down_sql())
        S["down_after_load"] = "applied"
    except psycopg2.Error as exc:
        S["down_after_load"] = exc.pgcode
    S["catalog_after_failed_down"] = catalog()


# ------------------------------------------------------------------------------------------------------------
# tests
# ------------------------------------------------------------------------------------------------------------
class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = app()
        self.cur = self.conn.cursor()

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn.close()

    def refused(self, row: dict, constraint: str | None, pgcode: str = "23514") -> None:
        """Insert `row` in a savepoint: refused with pgcode (and, if given, naming `constraint`)."""
        self.cur.execute("SAVEPOINT t")
        with self.assertRaises(psycopg2.Error) as ctx:
            insert_pos(self.cur, row)
        self.cur.execute("ROLLBACK TO SAVEPOINT t")
        self.assertEqual(ctx.exception.pgcode, pgcode, str(ctx.exception))
        if constraint is not None:
            self.assertEqual(ctx.exception.diag.constraint_name, constraint, str(ctx.exception))

    def accepted(self, row: dict) -> None:
        self.cur.execute("SAVEPOINT t")
        insert_pos(self.cur, row)
        self.cur.execute("ROLLBACK TO SAVEPOINT t")

    def na(self, occ: str, **kw) -> dict:
        kw.setdefault("origin", "RETAINED_DIRECT")
        return pos_row(DOC_R, occ, EVT["R1"], "NOT_ANALYZED", page=2, label=TABLE_R, **kw)

    def pu(self, occ: str, **kw) -> dict:
        kw.setdefault("origin", "RETAINED_DIRECT")
        kw.setdefault("printed_text", "--")
        return pos_row(DOC_R, occ, EVT["R1"], "PRINTED_UNINTERPRETED", page=2, label=TABLE_R, **kw)


class MigrationApplyTests(unittest.TestCase):
    def test_live_parity_of_post_n1_functions(self):
        live = load_live_fingerprints()
        if live is None:
            self.skipTest(f"{LIVE_FP_ENV} not set (repo-vs-live parity needs a read-only live capture)")
        self.assertEqual(set(S["fp_n1"]), set(live))
        for name, want in sorted(live.items()):
            with self.subTest(fn=name):
                self.assertEqual(S["fp_n1"][name], want)

    def test_no_existing_function_changes_and_v2_is_added(self):
        base = S["fp_n1"]
        self.assertNotIn(V2_NAME, base)
        self.assertEqual({n: S["fp_after"][n] for n in base}, base)   # V1 and every other function byte-identical
        self.assertEqual(set(S["fp_after"]) - set(base), {V2_NAME})
        # V2 copies V1's SECURITY DEFINER flag and ACL; only the body differs.
        self.assertEqual(S["fp_after"][V2_NAME][1:], base[V1_NAME][1:])
        self.assertNotEqual(S["fp_after"][V2_NAME][0], base[V1_NAME][0])

    def test_v1_definition_md5_unchanged(self):
        self.assertRegex(S["v1_md5_before"], r"^[0-9a-f]{32}$")
        self.assertEqual(S["v1_md5_after"], S["v1_md5_before"])
        self.assertEqual(S["v1_md5_after"], s8_loader.N1_FUNCTION_DEF_MD5[s8_loader.COVERAGE_RPC])   # the S8 pin
        self.assertTrue(S["comment_v1_after"].endswith("S8_N1_COVERAGE_RPC_V1"))

    def test_pinned_s8_loader_pin_check_still_matches(self):
        self.assertEqual(S["pin_before"], "MATCH")
        self.assertEqual(S["pin_after"], "MATCH")
        self.assertEqual(s8_pin_check(), "MATCH")   # also with retained content loaded (module state at test time)

    def test_catalog_diff_is_exactly_the_declared_objects(self):
        changed = changed_keys(S["catalog_before"], S["catalog_after"])
        fn = {k for k in changed if k.startswith("fn ")}
        self.assertEqual(len(fn), 1)
        self.assertIn(f"{V2_NAME}(", next(iter(fn)))
        v1_line = [x for x in S["catalog_before"] if f".{V1_NAME}(" in x]
        self.assertEqual(len(v1_line), 1)
        self.assertIn(v1_line[0], S["catalog_after"])   # V1: definition md5, owner, flags, ACL, settings unchanged
        self.assertEqual(changed - fn, {
            "con matrix_map.source_positions source_positions_kind_check",
            "con matrix_map.source_positions source_positions_origin_check",
            "con matrix_map.source_positions source_positions_position_shape_check",
            "con matrix_map.source_positions source_positions_analyte_id_check",
            "con matrix_map.source_positions source_positions_printed_uninterpreted_check",
            "con matrix_map.measurements measurements_source_origin_check",
        })
        added = {catalog_key(x) for x in set(S["catalog_after"]) - set(S["catalog_before"])}
        removed = {catalog_key(x) for x in set(S["catalog_before"]) - set(S["catalog_after"])}
        self.assertEqual(added - removed, {"con matrix_map.source_positions source_positions_printed_uninterpreted_check",
                                           next(iter(fn))})

    def test_v2_owner_flags_acl_settings_equal_v1(self):
        v1 = next(x for x in S["catalog_after"] if f".{V1_NAME}(" in x)
        v2 = next(x for x in S["catalog_after"] if f".{V2_NAME}(" in x)
        # line: 'fn <signature> <md5> <owner> <prosecdef> <acl> <proconfig>'; everything after the md5 is equal
        tail = " matrix_map_owner true {matrix_map_owner=X/matrix_map_owner,authenticated=X/matrix_map_owner} "
        self.assertIn(tail, v1)
        self.assertEqual(v2[v2.index(tail):], v1[v1.index(tail):])
        self.assertTrue(S["comment_v2_after"].endswith("RETAINED_COVERAGE_RPC_V2"))

    def test_refused_as_a_whole_under_a_held_lock(self):
        self.assertEqual(set(S["blocked"]), {"measurements", "source_positions"})
        for table, (code, elapsed) in S["blocked"].items():
            with self.subTest(blocked=table):
                self.assertEqual(code, "55P03")
                self.assertLess(elapsed, 30)
        self.assertEqual(S["catalog_after_blocked"], S["catalog_before"])

    def test_lock_plan_and_timeouts_in_up_and_down(self):
        """Up and down: lock_timeout and statement_timeout first, then ONE LOCK TABLE of both altered tables in the
        S8 loader's relative order (s8_aquatic_load.APPLY_LOCK_TABLES), before any ALTER; the down reloads
        PostgREST. A deadlock between this apply and a concurrent S8 load on these two tables is then impossible."""
        up = RET_FILE.read_text(encoding="utf-8")
        up = up[up.index("\nBEGIN;"):]
        down = down_sql()
        loader_order = [t for t in s8_loader.APPLY_LOCK_TABLES if t in ("measurements", "source_positions")]
        self.assertEqual(loader_order, ["measurements", "source_positions"])
        for name, text in (("up", up), ("down", down)):
            with self.subTest(file=name):
                lock = "LOCK TABLE matrix_map.measurements, matrix_map.source_positions IN ACCESS EXCLUSIVE MODE;"
                self.assertEqual(text.count("LOCK TABLE"), 1)
                self.assertIn(lock, text)
                self.assertLess(text.index("SET LOCAL lock_timeout = '5s';"), text.index(lock))
                self.assertLess(text.index("SET LOCAL statement_timeout = '10s';"), text.index(lock))
                self.assertLess(text.index(lock), text.index("ALTER TABLE"))
                self.assertLess(text.index(lock), text.index("FUNCTION matrix_map.fetch_coverage_with_release_state_v2"))
        self.assertIn("NOTIFY pgrst, 'reload schema';", down)
        self.assertLess(down.index("NOTIFY pgrst"), down.index("COMMIT;"))

    def test_postcondition_block_two_sided(self):
        text = RET_FILE.read_text(encoding="utf-8")
        i = text.index("-- 4b.")
        block = text[text.index("DO $$", i):text.index("$$;", text.index("DO $$", i) + 5) + 3]
        c = su()
        try:
            with c.cursor() as cur:
                cur.execute(block)   # steady state passes
                for grantee in ("service_role", "anon", "PUBLIC"):
                    cur.execute("SAVEPOINT g")
                    cur.execute(f"GRANT EXECUTE ON FUNCTION {V2_SIG} TO {grantee}")
                    with self.subTest(grantee=grantee), \
                            self.assertRaises(psycopg2.errors.InsufficientPrivilege) as ctx:
                        cur.execute(block)
                    self.assertIn("unexpected EXECUTE grantees", str(ctx.exception))
                    cur.execute("ROLLBACK TO SAVEPOINT g")
        finally:
            c.rollback()
            c.close()


class DownTests(unittest.TestCase):
    def test_down_restores_the_catalog_exactly(self):
        self.assertEqual(S["catalog_down"], S["catalog_before"])   # V2 dropped, old CHECKs back, V1 never touched
        self.assertEqual(S["v1_after_down"], S["v1"])

    def test_reapplicable_after_down(self):
        self.assertEqual(S["catalog_reapplied"], S["catalog_after"])

    def test_down_refused_as_a_whole_once_a_new_value_is_stored(self):
        self.assertEqual(S["retained_seed"], "committed")
        self.assertEqual(S["down_after_load"], "23514")
        self.assertEqual(S["catalog_after_failed_down"], S["catalog_after"])


class S8UnchangedTests(Base):
    def test_content_hashes_unchanged(self):
        self.assertEqual(S["hash_after"], S["hash_before"])

    def test_v1_output_unchanged_by_the_migration(self):
        self.assertEqual(S["v1_after"], S["v1"])

    def test_v2_equals_v1_plus_zero_uninterpreted_count(self):
        self.assertEqual(set(S["v2"]), set(S8_CALLS))
        for name in S8_CALLS:
            with self.subTest(call=name):
                self.assertNotEqual(S["v2"][name], S["v1"][name])          # the key really was added
                self.assertEqual(S["v2"][name], add_zero(S["v1"][name]))   # and nothing else differs

    def test_v1_snapshot_is_not_vacuous(self):
        v1 = S["v1"]["admin_all"]
        self.assertEqual(v1["counts_by_kind"]["unfiltered"], {"measured": 3, "not_analyzed": 3, "printed_less_than": 1})
        self.assertEqual(S["v1"]["member_all"]["counts_by_kind"]["unfiltered"],
                         {"measured": 1, "not_analyzed": 1, "printed_less_than": 0})
        self.assertEqual(len(S["v1"]["admin_page"]["positions"]), 2)

    def test_s8_shaped_rows_still_accepted(self):
        self.cur.execute("SAVEPOINT t")
        insert_pos(self.cur, pos_row(DOC_A, "A-N9", EVT["A1"], "NOT_ANALYZED", col=9))
        insert_pos(self.cur, pos_row(DOC_A, "A-L9", EVT["A1"], "PRINTED_LESS_THAN", col=8, printed_text="<1",
                                     threshold=1, unit="mg/kg", origin="REUSED_S6"))
        self.cur.execute("ROLLBACK TO SAVEPOINT t")

    def test_interpretation_ref_still_required_only_for_reused_s7(self):
        self.refused(pos_row(DOC_A, "A-N8", EVT["A1"], "NOT_ANALYZED", col=8, origin="REUSED_S7"),
                     "source_positions_interpretation_check")
        self.accepted(pos_row(DOC_A, "A-N8", EVT["A1"], "NOT_ANALYZED", col=8, origin="REUSED_S7", interp="INT-SYN"))
        for origin in ("RETAINED_BATCH_REUSE", "RETAINED_DIRECT", "S8_NEW"):
            with self.subTest(origin=origin):
                self.accepted(self.na(f"I-{origin}", axis="row", prow=20, origin=origin))


class NewCheckTests(Base):
    # C2 kind ------------------------------------------------------------------------------------------------
    def test_kind_check_two_sided(self):
        self.accepted(self.pu("K1", axis="row", prow=21))
        bad = self.pu("K2", axis="row", prow=21)
        bad["position_kind"] = "PRINTED_UNKNOWN"
        self.refused(bad, "source_positions_kind_check")

    def test_printed_uninterpreted_check_two_sided(self):
        self.accepted(self.pu("U1", axis="row", prow=22, unit=None))
        self.accepted(self.pu("U2", axis="row", prow=22, unit="mg/kg", printed_text="<4*"))
        self.refused(self.pu("U3", axis="row", prow=22, threshold=4), "source_positions_printed_uninterpreted_check")
        self.refused(self.pu("U4", axis="row", prow=22, printed_text="   "), None)   # blank: refused (23514)

    def test_printed_uninterpreted_never_linked_to_a_measurement(self):
        mid = add_measurement(self.cur, f"{DOC_R}:U5M", EVT["R1"], SUB_A, "RETAINED_DIRECT")
        self.refused(self.pu("U5", axis="row", prow=23, measurement=mid), "source_positions_measured_link_check")
        # A PRINTED_UNINTERPRETED position cannot share a measurement key (linkage trigger, unchanged).
        row = self.pu("U5M", axis="row", prow=23)
        self.refused(row, None)

    # C1 origin ----------------------------------------------------------------------------------------------
    def test_position_origin_check_two_sided(self):
        for origin in ("RETAINED_BATCH_REUSE", "RETAINED_DIRECT"):
            with self.subTest(origin=origin):
                self.accepted(self.na(f"O-{origin}", axis="row", prow=24, origin=origin))
        self.refused(self.na("O-BAD", axis="row", prow=24, origin="RETAINED_OTHER"), "source_positions_origin_check")
        self.refused(self.na("O-LOW", axis="row", prow=24, origin="retained_direct"), "source_positions_origin_check")

    def test_measurement_origin_check_two_sided(self):
        for origin in ("RETAINED_BATCH_REUSE", "RETAINED_DIRECT"):
            with self.subTest(origin=origin):
                self.cur.execute("SAVEPOINT t")
                add_measurement(self.cur, f"{DOC_R}:MO-{origin}", EVT["R1"], SUB_A, origin)
                self.cur.execute("ROLLBACK TO SAVEPOINT t")
        self.cur.execute("SAVEPOINT t")
        with self.assertRaises(psycopg2.errors.CheckViolation) as ctx:
            add_measurement(self.cur, f"{DOC_R}:MO-BAD", EVT["R1"], SUB_A, "RETAINED_OTHER")
        self.cur.execute("ROLLBACK TO SAVEPOINT t")
        self.assertEqual(ctx.exception.diag.constraint_name, "measurements_source_origin_check")
        # Rows without a source key keep a NULL origin (the CHECK stays nullable); the content guard needs the loader.
        self.cur.execute("SAVEPOINT t")
        loader(self.cur)
        self.cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit)"
                         " VALUES (%s, %s, 'sediment', 1, 'mg/kg')", (EVT["R1"], SUB_A))
        self.cur.execute("ROLLBACK TO SAVEPOINT t")

    # C3 shape -----------------------------------------------------------------------------------------------
    def test_shape_accepts_both_axes(self):
        self.accepted(self.na("S1", col=7))                                   # S8 shape: no analyte_axis
        self.accepted(self.na("S2", axis="column", col=7))                    # explicit column axis
        self.accepted(self.na("S3", axis="row", prow=0, col=7))               # row axis, row 0
        self.accepted(self.na("S4", axis="row", prow=30, col=7))

    def test_shape_refusals(self):
        shape = "source_positions_position_shape_check"
        cases = {
            "axis upper case": self.na("X1", axis="ROW", col=7),
            "axis json null": self.na("X2", extra_pos={"analyte_axis": None}, col=7),
            "axis number": self.na("X3", extra_pos={"analyte_axis": 1}, col=7),
            "row index on column axis": self.na("X4", axis="column", prow=3, col=7),
            "row index without axis": self.na("X5", prow=3, col=7),
            "row index as string": self.na("X6", axis="row", prow="3", col=7),
            "row index negative": self.na("X7", axis="row", prow=-1, col=7),
            "row index fractional": self.na("X8", axis="row", prow=1.5, col=7),
            "unknown key": self.na("X9", axis="row", prow=3, col=7, extra_pos={"physical_row": 3}),
            "row axis missing row_index": self.na("X10", axis="row", prow=3, col=7, drop_pos=("row_index",)),
        }
        for name, row in cases.items():
            with self.subTest(case=name):
                self.refused(row, shape)

    def test_analyte_id_check_two_sided(self):
        ident = "source_positions_analyte_id_check"
        self.accepted(self.na("A1", axis="row", prow=12, col=7))
        self.refused(self.na("A2", axis="row", prow=12, col=7, analyte_id="s8:col:7"), ident)
        self.refused(self.na("A3", axis="row", prow=12, col=7, analyte_id="row:13"), ident)
        self.refused(self.na("A4", col=7, analyte_id="row:7"), ident)
        self.refused(self.na("A5", axis="column", col=7, analyte_id="row:7"), ident)
        # Row axis without physical_row_index: the analyte identity cannot be derived (NULL never passes).
        self.refused(self.na("A6", axis="row", col=7, analyte_id="row:"), ident)

    # Triggers (unchanged) with the new kind ----------------------------------------------------------------
    def test_kind_transitions_from_printed_uninterpreted_refused(self):
        key = f"{DOC_R}:R-U1"
        for new_kind in ("MEASURED", "NOT_ANALYZED", "PRINTED_LESS_THAN"):
            with self.subTest(kind=new_kind):
                self.cur.execute("SAVEPOINT t")
                loader(self.cur)
                with self.assertRaises(psycopg2.Error) as ctx:
                    self.cur.execute("UPDATE matrix_map.source_positions SET position_kind = %s"
                                     " WHERE source_occurrence_id = %s", (new_kind, key))
                self.cur.execute("ROLLBACK TO SAVEPOINT t")
                self.assertEqual(ctx.exception.pgcode, "42501")
                self.assertIn("PRINTED_LESS_THAN -> MEASURED", str(ctx.exception))

    def test_lineage_immutable_and_no_delete(self):
        key = f"{DOC_R}:R-U1"
        for sql in ("UPDATE matrix_map.source_positions SET printed_text = '-' WHERE source_occurrence_id = %s",
                    "DELETE FROM matrix_map.source_positions WHERE source_occurrence_id = %s"):
            with self.subTest(sql=sql[:30]):
                self.cur.execute("SAVEPOINT t")
                loader(self.cur)
                with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                    self.cur.execute(sql, (key,))
                self.cur.execute("ROLLBACK TO SAVEPOINT t")


class SecondReleaseControlledDraTests(unittest.TestCase):
    """C4: the S8 release machinery applies unchanged to a second (retained-shaped) release-controlled DRA."""

    def test_grant_refused(self):
        c = su()
        try:
            with c.cursor() as cur, self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("INSERT INTO matrix_map.private_data_grants (user_id, user_email, dra_id, granted_by,"
                            " granted_by_email, rationale) VALUES (%s, 'm@example.invalid', %s, %s,"
                            " 'a@example.invalid', 'synthetic')", (MEMBER, DRA_R, ADMIN))
        finally:
            c.rollback()
            c.close()

    def test_member_hidden_summary_suppressed_and_rpc_invisible(self):
        c = su()
        try:
            with c.cursor() as cur:
                as_user(cur, MEMBER)
                cur.execute("SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
                out = cur.fetchone()[0]
        finally:
            c.rollback()
            c.close()
        self.assertNotIn(DRA_R, out["hidden_dra_ids"])
        self.assertNotIn(DRA_A, out["hidden_dra_ids"])
        member = rpc(MEMBER, [SMP["R1"], SMP["R2"]])
        self.assertEqual(member["filtered_total"], 0)
        self.assertEqual(member["positions"], [])
        self.assertEqual(member["counts_by_dra"], [])

    def test_retained_measurement_without_position_refused_at_commit(self):
        c = app()
        try:
            with c.cursor() as cur:
                add_measurement(cur, f"{DOC_R}:ORPHAN", EVT["R1"], SUB_A, "RETAINED_DIRECT")
            with self.assertRaises(psycopg2.errors.CheckViolation) as ctx:
                c.commit()
            self.assertIn("has no MEASURED source position", str(ctx.exception))
        finally:
            c.rollback()
            c.close()

    def test_content_writes_need_the_loader(self):
        c = app()
        try:
            with c.cursor() as cur, self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("UPDATE matrix_map.source_positions SET notes = 'x' WHERE source_occurrence_id = %s",
                            (f"{DOC_R}:R-U1",))
        finally:
            c.rollback()
            c.close()

    def test_publication_only_through_a_registration_and_hash_covers_new_rows(self):
        c = su()
        try:
            with c.cursor() as cur:
                as_user(cur, ADMIN)
                with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'synthetic')", (DRA_R, ADMIN))
        finally:
            c.rollback()
            c.close()
        c = su()
        try:
            with c.cursor() as cur:
                cur.execute("INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref,"
                            " statistics_mode, statistics_authorization_ref, publisher_user_id, content_sha256)"
                            " VALUES (%s, 'members', 'REL-SYN', 'S3', 'STATS-SYN', %s, %s)", (DRA_R, ADMIN, S["hash_r"]))
                as_user(cur, ADMIN)
                cur.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'synthetic')", (DRA_R, ADMIN))
                reset_role(cur)
                cur.execute("SELECT public, consumer_hold_ref FROM matrix_map.dras WHERE id = %s", (DRA_R,))
                self.assertEqual(cur.fetchone(), (True, None))
        finally:
            c.rollback()
            c.close()
        # The content hash includes the new-kind / row-axis positions: it is not the hash of the rows without them.
        self.assertRegex(S["hash_r"], r"^[0-9a-f]{64}$")
        self.assertNotIn(S["hash_r"], S["hash_after"].values())


class CoverageRpcV2Tests(unittest.TestCase):
    R = [SMP["R1"], SMP["R2"]]

    def test_v1_caveat_on_retained_rows(self):
        """Documented in the migration header: V1 lists new-kind rows but its three-key counts omit them, and it
        refuses the new kind and row-axis keys as filters."""
        v1 = rpc(ADMIN, self.R, fn=V1_NAME)
        self.assertEqual(v1["filtered_total"], 7)
        self.assertEqual(sum(p["position_kind"] == "PRINTED_UNINTERPRETED" for p in v1["positions"]), 3)
        self.assertEqual(v1["counts_by_kind"]["unfiltered"], {"measured": 2, "not_analyzed": 1, "printed_less_than": 1})
        with self.assertRaises(psycopg2.errors.InvalidParameterValue):
            rpc(ADMIN, self.R, kinds=["PRINTED_UNINTERPRETED"], fn=V1_NAME)
        with self.assertRaises(psycopg2.errors.InvalidParameterValue):
            rpc(ADMIN, self.R, columns=[col_key(DOC_R, 2, TABLE_R, "row:8")], fn=V1_NAME)

    def test_counts_include_the_new_kind(self):
        out = rpc(ADMIN, self.R)
        want = {"measured": 2, "not_analyzed": 1, "printed_less_than": 1, "printed_uninterpreted": 3}
        self.assertEqual(out["counts_by_kind"]["unfiltered"], want)
        self.assertEqual(out["counts_by_kind"]["filtered"], want)
        self.assertEqual(out["counts_by_dra"], [{"source_dra_id": DRA_R, **want}])
        self.assertEqual(out["filtered_total"], 7)

    def test_row_axis_facets(self):
        out = rpc(ADMIN, self.R)
        facets = {f["source_analyte_id"]: f for f in out["column_facets"]}
        self.assertEqual(set(facets), {"row:7", "row:8", "row:9", "row:10", "row:11", "s8:col:5"})
        self.assertEqual(facets["row:8"]["column_key"], col_key(DOC_R, 2, TABLE_R, "row:8"))
        self.assertEqual(facets["row:8"]["printed_uninterpreted"], 2)
        self.assertEqual(facets["row:8"]["not_analyzed"], 0)
        self.assertEqual(facets["row:7"]["measured"], 1)
        self.assertEqual(facets["row:7"]["bound_catalog_names"], ["Synthetic A"])
        for k in ("measured", "not_analyzed", "printed_less_than", "printed_uninterpreted"):
            self.assertEqual(sum(f[k] for f in out["column_facets"]), out["counts_by_kind"]["unfiltered"][k])

    def test_kind_filter(self):
        out = rpc(ADMIN, self.R, kinds=["PRINTED_UNINTERPRETED"])
        self.assertEqual(out["filtered_total"], 3)
        self.assertEqual({p["position_kind"] for p in out["positions"]}, {"PRINTED_UNINTERPRETED"})
        self.assertEqual(sorted(p["printed_text"] for p in out["positions"]), ["-", "--", "<0,50"])
        for p in out["positions"]:
            self.assertIsNone(p["printed_threshold"])
            self.assertIsNone(p["stored_measurement_value"])
            self.assertIsNone(p["stored_measurement_unit"])
            self.assertIsNone(p["stored_measurement_censored"])
        self.assertEqual(out["counts_by_kind"]["filtered"]["not_analyzed"], 0)   # never counted as not analyzed
        na = rpc(ADMIN, self.R, kinds=["NOT_ANALYZED"])
        self.assertEqual([p["printed_text"] for p in na["positions"]], ["NA"])

    def test_position_row_keys_unchanged(self):
        out = rpc(ADMIN, self.R)
        v1_keys = set(S["v1"]["admin_all"]["positions"][0])
        self.assertEqual(len(v1_keys), 28)
        for p in out["positions"]:
            self.assertEqual(set(p), v1_keys)

    def test_row_column_filter(self):
        key = col_key(DOC_R, 2, TABLE_R, "row:8")
        out = rpc(ADMIN, self.R, columns=[key])
        self.assertEqual(out["filtered_total"], 2)
        self.assertEqual({p["source_analyte_id"] for p in out["positions"]}, {"row:8"})
        # Format-only: a well-formed key for a table that does not exist is accepted and matches nothing.
        none = rpc(ADMIN, self.R, columns=[col_key("9" * 64, 1, "absent", "row:1")])
        self.assertEqual(none["filtered_total"], 0)

    def test_malformed_keys_and_kinds_refused(self):
        tid = table_id(DOC_R, 2, TABLE_R)
        bad_columns = [f"{tid}|row:-1", f"{tid}|row:01", f"{tid}|col:3", f"{tid}|s8:row:3", f"{tid}|ROW:3",
                       f"{tid}|row:", f"{tid}|row:1.5", f"{tid}|s8:col:x"]
        for key in bad_columns:
            with self.subTest(key=key[-12:]), self.assertRaises(psycopg2.errors.InvalidParameterValue):
                rpc(ADMIN, self.R, columns=[key])
        for kinds in (["PRINTED_UNKNOWN"], ["printed_uninterpreted"], []):
            with self.subTest(kinds=kinds), self.assertRaises(psycopg2.errors.InvalidParameterValue):
                rpc(ADMIN, self.R, kinds=kinds)
        self.assertEqual(rpc(ADMIN, self.R, columns=[f"{tid}|s8:col:5"])["filtered_total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
