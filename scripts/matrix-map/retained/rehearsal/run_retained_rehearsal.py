"""Replica-only rehearsal of the retained-cohort WRITER (retained_aquatic_load.py --rehearsal) on ONE disposable local
Docker container. Never a hosted database: the writer's own guards (loopback DSN, no PG* environment, no auth.users,
per-run marker token) are exercised here too. This file holds no held identifiers or values: the frozen candidate is
read from --candidate-dir and the recorded read-only live snapshot / overlap re-check result from --live-dir (untracked
folders). The permission used is SYNTHETIC: written by this harness into a temporary folder that mimics the Aquatic
outputs folder, carrying the writer's REHEARSAL_PERMISSION_MARK, and accepted only through --rehearsal-permission-root,
which the writer refuses outside --rehearsal (proved below).

Container: postgis/postgis:17-3.5-alpine, name retained-g2-<uuid8>, PGDATA on tmpfs (--tmpfs
/var/lib/postgresql/data:rw, so no anonymous volume; asserted after start), published on 127.0.0.1 only, stopped with
`docker stop` (--rm removes it). `docker volume ls -q` is recorded before and after; any new volume fails the run.

Replica shape (as the S8 N1 applier suite and the generalization replica suite): bootstrap superuser supabase_admin;
`postgres` NOSUPERUSER BYPASSRLS, member of matrix_map_owner, owner of the matrix_map schema, tables and functions;
the repository migrations applied in order as postgres: S8 release control (M), S8 source positions (N1), the
retained-cohort generalization.

Modes:
  --derive-pins   build the replica, print the md5 values the writer's preflight pins (read_pins), stop.
  (default)       build, seed only what the plan needs (catalog rows, the live same-site DRA/samples/events/
                  measurements, the label-coincidence samples the overlap re-check sees, filler located samples
                  so the located-visible count equals the recorded live count, one synthetic S8-shaped DRA, an admin
                  and a member), then prove: guards refuse; forced failures leave nothing (incl. the audit row);
                  apply post-counts == plan; replay adds 0; V2 coverage counts == scope; member sees nothing of the
                  new DRA; grant insert refused; publication refused without registration; S8 rows untouched;
                  (review G2 r4 P2-3) apply refuses while another session holds the migration applier's advisory
                  key; while a load holds it the applier's own try-lock fails; a pinned-function change committed
                  after the data writes is caught by the FINAL pin read (rollback, nothing written); the audit row's
                  pin record equals the writer's (final read).
  Every mode records, at start, the sha256 of the writer, the planner, the S8 planner it imports, this harness and
  the unit-test file (Leg1a G2 r4 P3-4: the evidence binds the code bytes it ran).
  --forms-ac      (review r1-r3 P3-8 / P3-6) build, then rehearse the form (a) LOCATED and form (c) UNLOCATED sample
                  INSERT paths with the SYNTHETIC unit-test fixture (test_retained_load_plan.Fx; no held value, no
                  candidate folder): station 1 form (a) authenticated coordinates, stations 2-3 form (c) unlocated
                  disposition, no binding. Proves: dry run without permission reports PERMISSION_ABSENT; dry run with
                  the synthetic permission has no refusal; apply + readback ok; post counts == plan; the stored samples
                  equal the form (a) / (c) expectations; replay adds zero; V2 admin counts == plan; member sees nothing.

Usage: <venv python> -I -B -X pycache_prefix=<empty dir> run_retained_rehearsal.py --candidate-dir DIR
       --evidence FILE [--derive-pins]
       <venv python> -I -B -X pycache_prefix=<empty dir> run_retained_rehearsal.py --forms-ac --evidence FILE
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import importlib.util
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import tempfile
import sys
import threading
import time
import uuid

import psycopg2
import psycopg2.extensions

HERE = pathlib.Path(__file__).resolve().parent
RET = HERE.parent
ROOT = HERE.parents[3]
S8_DIR = RET.parent / "s8"
BOOTSTRAP = S8_DIR / "replica" / "bootstrap_live_shape.sql"
MIGRATIONS = [ROOT / "supabase" / "migrations" / n for n in (
    "20261208120000_matrix_map_s8_release_control.sql", "20261214120000_matrix_map_s8_source_positions.sql",
    "20261217120000_matrix_map_retained_cohort_generalization.sql")]
WRITER = RET / "retained_aquatic_load.py"
IMAGE = "postgis/postgis:17-3.5-alpine"
SUPER, SUPER_PW = "supabase_admin", secrets.token_hex(16)
APPLIER, APPLIER_PW = "postgres", secrets.token_hex(16)
ADMIN, MEMBER = str(uuid.UUID(int=1)), str(uuid.UUID(int=3))
S8_DOC = "1" * 64
S8_DRA = "00000000-0000-4000-8000-0000000000f8"
FILLER_DRA = "00000000-0000-4000-8000-0000000000f9"
WATCHDOG_S = 2400


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


W = _load("_rehearsal_retained_loader", WRITER)
P = W.P


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def volumes() -> list[str]:
    return sorted(x for x in docker("volume", "ls", "-q").stdout.split() if x)


class Container:
    def __init__(self) -> None:
        self.name = f"retained-g2-{uuid.uuid4().hex[:8]}"
        self.port = 0
        self.running = False

    def start(self) -> None:
        atexit.register(self.stop)
        t = threading.Timer(WATCHDOG_S, self._expire)
        t.daemon = True
        t.start()
        docker("run", "-d", "--rm", "--name", self.name, "--tmpfs", "/var/lib/postgresql/data:rw",
               "-e", f"POSTGRES_PASSWORD={SUPER_PW}", "-e", f"POSTGRES_USER={SUPER}", "-e", "POSTGRES_DB=postgres",
               "-p", "127.0.0.1::5432", IMAGE)
        self.running = True
        mounts = json.loads(docker("inspect", "-f", "{{json .Mounts}}", self.name).stdout.strip() or "[]") or []
        if any(m.get("Type") == "volume" for m in mounts):
            raise RuntimeError(f"{self.name} has a volume mount (tmpfs only expected): {mounts}")
        out = docker("port", self.name, "5432/tcp").stdout.strip().splitlines()[0]
        host, port = out.rsplit(":", 1)
        if host not in ("127.0.0.1", "[::1]"):
            raise RuntimeError(f"replica published on {host}, expected loopback")
        self.port = int(port)
        deadline = time.time() + 120
        while True:
            try:
                self.connect(SUPER, SUPER_PW).close()
                time.sleep(2)  # the postgis image restarts once after init
                self.connect(SUPER, SUPER_PW).close()
                return
            except psycopg2.OperationalError:
                if time.time() > deadline:
                    raise
                time.sleep(1)

    def _expire(self) -> None:
        sys.stderr.write(f"rehearsal watchdog: {WATCHDOG_S}s exceeded; stopping {self.name}\n")
        docker("stop", self.name, check=False)
        os._exit(2)

    def stop(self) -> None:
        if self.running:
            docker("stop", self.name, check=False)
            self.running = False

    def dsn(self, user: str = APPLIER, pw: str = APPLIER_PW) -> str:
        return f"host=127.0.0.1 port={self.port} user={user} password={pw} dbname=postgres"

    def connect(self, user: str = APPLIER, pw: str = APPLIER_PW):
        return psycopg2.connect(host="127.0.0.1", port=self.port, user=user, password=pw, dbname="postgres",
                                connect_timeout=5)


def build(c: Container) -> None:
    conn = c.connect(SUPER, SUPER_PW)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"CREATE ROLE {APPLIER} LOGIN PASSWORD %s NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS",
                    (APPLIER_PW,))
        cur.execute(BOOTSTRAP.read_text(encoding="utf-8"))
        cur.execute("INSERT INTO public.user_roles (user_id, role) VALUES (%s,'admin'),(%s,'member')", (ADMIN, MEMBER))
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
    conn.close()
    for path in MIGRATIONS:
        a = c.connect()
        a.autocommit = True
        with a.cursor() as cur:
            cur.execute(path.read_text(encoding="utf-8"))
        a.close()


def q(c: Container, sql: str, params=None, user: str = APPLIER, pw: str = APPLIER_PW, uid: "str | None" = None):
    conn = c.connect(user, pw)
    try:
        with conn.cursor() as cur:
            if uid:
                as_user(cur, uid)
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        conn.rollback()
        conn.close()


def as_user(cur, uid: str) -> None:
    cur.execute("SET LOCAL ROLE authenticated")
    cur.execute("SELECT set_config('request.jwt.claims', %s, true)",
                (json.dumps({"sub": uid, "email": "user@example.invalid"}),))


def seed(c: Container, cand: pathlib.Path, live: pathlib.Path) -> dict:
    snap = json.loads((live / "snapshot_result.json").read_bytes())
    rr = json.loads((live / "overlap_recheck_result.json").read_bytes())
    man = json.loads((cand / "manifest.json").read_bytes())
    binding = json.loads((cand / "location_binding_proposal.json").read_bytes())
    lon, lat = binding["location"]["coordinates"]
    site = str(man["dra"]["site_id"])
    conn = c.connect(SUPER, SUPER_PW)
    with conn.cursor() as cur:
        for s in snap["substances"]:
            cur.execute("INSERT INTO matrix_map.substances (id, key, display_name, cas_number, aliases, contaminant_class)"
                        " VALUES (%s,%s,%s,%s,%s::jsonb,%s)",
                        (s["id"], s["key"], s["display_name"], s["cas_number"], json.dumps(s["aliases"]),
                         s["contaminant_class"]))
        extra = sorted({r[1] for r in snap["site_rows"]} - {s["key"] for s in snap["substances"]}) + ["rehearsal_filler"]
        for k in extra:
            cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (k, k))
        cur.execute("SELECT key, id::text FROM matrix_map.substances")
        sub = dict(cur.fetchall())
        # Every live sample the label-aware re-check sees (same-site ones carry the recorded measurements).
        dras = {}
        for m in rr["label_matches"]:
            _nd, _ns, display, station, dra_id, dsite, doc, public, dates, nmeas = m
            dras.setdefault(dra_id, (dsite, doc, public))
        for dra_id, (dsite, doc, public) in dras.items():
            cur.execute("INSERT INTO matrix_map.dras (id, bnrrm_doc_id, title, citation, site_id, public) VALUES"
                        " (%s,%s,%s,'rehearsal stand-in',%s,%s)", (dra_id, doc, f"REHEARSAL stand-in {doc}", dsite, public))
        site_rows: dict = {}
        for r in snap["site_rows"]:
            site_rows.setdefault((r[5], r[0]), []).append(r)
        for m in rr["label_matches"]:
            _nd, _ns, display, station, dra_id, dsite, doc, public, dates, nmeas = m
            cur.execute("INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, geometry,"
                        " coordinate_quality_tier, coordinate_source, classification, classification_source,"
                        " source_dra_id) VALUES (%s,%s,%s, ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,"
                        " 'medium','bc_csr_centroid','unknown','data_unknown',%s) RETURNING id",
                        (int(station), station, display, lon, lat, dra_id))
            sid = cur.fetchone()[0]
            n = 0
            for d in dates:
                cur.execute("INSERT INTO matrix_map.sample_events (sample_id, event_date) VALUES (%s,%s) RETURNING id",
                            (sid, d))
                eid = cur.fetchone()[0]
                rows = site_rows.get((station, d), []) if dsite == site else []
                for r in rows:
                    cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value,"
                                " unit, detection_limit) VALUES (%s,%s,%s,%s,%s,%s)",
                                (eid, sub[r[1]], "toxicity" if r[1].startswith("tox_") else "sediment", r[3], r[2],
                                 r[4]))
                    n += 1
                while n < nmeas:
                    cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit)"
                                " VALUES (%s,%s,'sediment',%s,'mg/kg')", (eid, sub["rehearsal_filler"], n))
                    n += 1
        # Filler located samples: located-visible total == the recorded live count.
        cur.execute("SELECT count(*) FROM matrix_map.samples s JOIN matrix_map.dras d ON d.id = s.source_dra_id"
                    " WHERE s.longitude IS NOT NULL AND s.latitude IS NOT NULL AND d.is_deleted = false")
        filler = int(snap["located_visible_total"]) - cur.fetchone()[0]
        cur.execute("INSERT INTO matrix_map.dras (id, title, citation, site_id, public) VALUES"
                    " (%s,'REHEARSAL filler','rehearsal stand-in','rehearsal-filler',false)", (FILLER_DRA,))
        cur.execute("INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, geometry,"
                    " coordinate_quality_tier, coordinate_source, classification, classification_source, source_dra_id)"
                    " SELECT 1000000 + g, 'F' || g, 'FILLER-' || g,"
                    " ST_SetSRID(ST_MakePoint(-120.0 + g * 0.0001, 55.0), 4326)::geography, 'low', 'rehearsal_filler',"
                    " 'unknown', 'data_unknown', %s FROM generate_series(1, %s) g", (FILLER_DRA, filler))
    conn.commit()
    conn.close()
    # One synthetic S8-shaped release-controlled DRA, written by the applier with the loader marker.
    conn = c.connect()
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
        cur.execute("INSERT INTO matrix_map.dras (id, title, citation, site_id, public, release_control_ref,"
                    " consumer_hold_ref, statistics_mode, release_caveat) VALUES (%s,'REHEARSAL S8-shaped','cite','5',"
                    " false,'RC-REHEARSAL-S8','HOLD-REHEARSAL-S8','S3','synthetic caveat')", (S8_DRA,))
        cur.execute("INSERT INTO matrix_map.samples (station_id, display_name, coordinate_source, classification,"
                    " classification_source, source_dra_id, source_station_key, coordinate_state) VALUES"
                    " ('S8-STN','S8 synthetic','not_located','unknown','data_unknown',%s,%s,'unlocated') RETURNING id",
                    (S8_DRA, f"{S8_DOC}:stn"))
        sid = cur.fetchone()[0]
        cur.execute("INSERT INTO matrix_map.sample_events (sample_id, event_date, source_event_key) VALUES"
                    " (%s,'2001-01-01',%s) RETURNING id", (sid, f"{S8_DOC}:evt"))
        eid = cur.fetchone()[0]
        cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
                    " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref) VALUES"
                    " (%s,%s,'sediment',0.25,'mg/kg',%s,'S8_NEW','ADJ-S8','DISP-S8') RETURNING id",
                    (eid, sub["rehearsal_filler"], f"{S8_DOC}:M1"))
        mid = cur.fetchone()[0]
        label = "S8 synthetic table"
        tid = f"{S8_DOC}:p1:t{hashlib.sha256(label.encode()).hexdigest()[:16]}"
        for occ, kind, m, text, thr, unit, sub_id, col in (
                ("M1", "MEASURED", mid, "0.25", None, "mg/kg", sub["rehearsal_filler"], 3),
                ("N1", "NOT_ANALYZED", None, "NA", None, None, None, 4),
                ("L1", "PRINTED_LESS_THAN", None, "<0.05", 0.05, "mg/kg", None, 5)):
            cur.execute("INSERT INTO matrix_map.source_positions (source_occurrence_id, sample_event_id, position_kind,"
                        " measurement_id, source_table_id, source_table_label, source_analyte_id, printed_analyte,"
                        " substance_id, printed_text, printed_threshold, printed_unit, source_origin,"
                        " source_adjudication_ref, release_disposition_ref, source_position, original_line_sha256)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s,'S8 analyte',%s,%s,%s,%s,'S8_NEW','ADJ-S8','DISP-S8',%s::jsonb,%s)",
                        (f"{S8_DOC}:{occ}", eid, kind, m, tid, label, f"s8:col:{col}", sub_id, text, thr, unit,
                         json.dumps({"page": 1, "table": label, "row_index": 0, "physical_column_index": col}),
                         "f" * 64))
    conn.commit()
    conn.close()
    return {"filler_located_samples": filler, "seeded_dras": len(dras) + 2, "s8_sample": str(sid)}


COUNT_SQL = """SELECT (SELECT count(*) FROM matrix_map.dras), (SELECT count(*) FROM matrix_map.samples),
  (SELECT count(*) FROM matrix_map.sample_events), (SELECT count(*) FROM matrix_map.measurements),
  (SELECT count(*) FROM matrix_map.source_positions),
  (SELECT count(*) FROM matrix_map.service_role_audit WHERE rpc_name = 'retained_aquatic_load')"""
COUNT_KEYS = ("dras", "samples", "sample_events", "measurements", "source_positions", "audit_retained")


def counts(c: Container) -> dict:
    return dict(zip(COUNT_KEYS, q(c, COUNT_SQL)[0]))


def s8_state(c: Container) -> dict:
    return {"content_sha256": q(c, "SELECT matrix_map.dra_release_content_sha256(%s)", (S8_DRA,))[0][0],
            "rows": q(c, "SELECT (SELECT count(*) FROM matrix_map.source_positions WHERE starts_with(source_occurrence_id,"
                         " %s)), (SELECT count(*) FROM matrix_map.measurements WHERE starts_with(source_occurrence_id, %s))",
                      (S8_DOC + ":", S8_DOC + ":"))[0],
            "v1_admin": q(c, "SELECT matrix_map.fetch_coverage_with_release_state(ARRAY(SELECT id FROM matrix_map.samples"
                             " WHERE source_dra_id = %s), NULL, NULL, 100, 0)", (S8_DRA,), uid=ADMIN)[0][0]}


def make_permission(cand: pathlib.Path, root: pathlib.Path, name: str, classes: list) -> tuple:
    """A SYNTHETIC aquatic-retained-load-permission-v1 file (never issued by Aquatic) pinning the frozen candidate,
    written with its .sha256 sidecar under a temporary folder that mimics the Aquatic outputs folder."""
    man = P.loads_strict((cand / "manifest.json").read_bytes())
    ov = json.loads((cand / "overlap_candidate_list.json").read_bytes())
    origins = sorted(P.ORIGINS)
    scopes = list(man["staging_disposition"]["scopes"])
    mark = W.REHEARSAL_PERMISSION_MARK
    perm = {
        "schema": P.PERMISSION_SCHEMA, "response_id": f"{mark}:{name}", "issued_at": "2001-01-01T00:00:00Z",
        "issuer": mark, "cohort_id": ov["cohort_id"],
        "candidate": {"manifest_sha256": P.sha256_bytes((cand / "manifest.json").read_bytes()),
                      "interchange_sha256": P.sha256_bytes((cand / "interchange.json").read_bytes()),
                      "overlap_candidate_list_sha256": P.sha256_bytes((cand / "overlap_candidate_list.json").read_bytes()),
                      "location_binding_proposal_sha256": P.sha256_bytes((cand / "location_binding_proposal.json").read_bytes()),
                      "candidate_plan_sha256": P.sha256_bytes((cand / "candidate_plan.json").read_bytes())},
        "evidence_answers_sha256": None,
        "granted_scope": {"position_classes": classes, "origins": origins, "disposition_scopes": scopes},
        "overlap_dispositions": [{"sample_label": e["sample_label"], "iso_date": e["iso_date"], "disposition": "HOLD"}
                                 for e in ov["entries"] if e["proposed_disposition"] == "PROPOSED_HOLD"],
        "overlap_adjudication_ref": f"{mark}:overlap",
        "location_binding": {"proposal_sha256": P.sha256_bytes((cand / "location_binding_proposal.json").read_bytes()),
                             "approval_ref": f"{mark}:binding", "precision": dict(P.CENTROID_PRECISION)},
        "unit_mapping_ack": {"ref": f"{mark}:units", "rules": [
            {"analyte_id": u["analyte_id"], "printed_unit": u["printed_unit"], "stored_unit": u["stored_unit"],
             "field": "measurements.unit", "raw_field": "measurements.raw_unit"} for u in man["unit_rules"]]},
        "audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
        "member_hidden_metadata": P.MEMBER_HIDDEN_DENIED, "grants": "NONE", "publication": "NONE",
        "release_control": {"release_control_ref": f"{mark}:release-control", "consumer_hold_ref": f"{mark}:hold"},
        "adjudication_refs": {o: f"{mark}:adjudication:{o}" for o in origins},
        "disposition_refs": {sc: f"{mark}:disposition:{sc}" for sc in scopes}}
    folder = root / f"{mark}-{name}"
    folder.mkdir(parents=True)
    path = folder / "PERMISSION.json"
    data = json.dumps(perm, sort_keys=True, indent=1, ensure_ascii=True).encode("ascii") + b"\n"
    path.write_bytes(data)
    digest = P.sha256_bytes(data)
    pathlib.Path(str(path) + ".sha256").write_text(f"{digest}  PERMISSION.json\n", encoding="ascii")
    return {"path": str(path), "sha256": digest, "root": str(root), "perm": perm}


def writer(c: Container, cand: pathlib.Path, token: "str | None", *extra: str, dsn: "str | None" = None,
           perm: "dict | None" = None, env_extra: "dict | None" = None, rehearsal: bool = True) -> tuple:
    args = [sys.executable, "-I", "-B", str(WRITER), "--export", str(cand / "interchange.json"),
            "--manifest", str(cand / "manifest.json"), "--overlap-list", str(cand / "overlap_candidate_list.json"),
            "--location-binding", str(cand / "location_binding_proposal.json"),
            "--overlap-recheck", str(cand / "overlap_recheck.json"), "--dsn", dsn or c.dsn(), *extra]
    if rehearsal:
        args.append("--rehearsal")
    if perm is not None:
        args += ["--permission", perm["path"], "--permission-sha256", perm["sha256"],
                 "--rehearsal-permission-root", perm["root"]]
    # Review r1 P3-1: the child runs with every libpq PG* variable cleared (and never DATABASE_URL).
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_URL", W.REHEARSAL_TOKEN_ENV) and not k.upper().startswith("PG")}
    if token is not None:
        env[W.REHEARSAL_TOKEN_ENV] = token
    env.update(env_extra or {})
    r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=1200)
    out = None
    if r.returncode == 0 and r.stdout.strip():
        out = json.loads(r.stdout.strip().splitlines()[-1])
    return r.returncode, out, r.stderr.strip()[:600]  # the refusal reason leads the message


class HookAt(psycopg2.extensions.cursor):
    """Runs HOOK once, just before the first statement that starts with PREFIX (then executes that statement)."""
    PREFIX = ""
    HOOK = None

    def execute(self, sql, params=None):
        if (HookAt.HOOK is not None and isinstance(sql, str)
                and " ".join(sql.split()).startswith(HookAt.PREFIX)):
            hook, HookAt.HOOK = HookAt.HOOK, None
            hook()
        return super().execute(sql, params)


def hooked_apply(c: Container, cand: pathlib.Path, token: str, plan_sha: str, perm: dict, prefix: str, hook) -> str:
    """In-process apply (run(), the library entry point) with HOOK run before the first statement starting PREFIX.
    Returns 'NOT_RAISED' or '<ExceptionType>: <message>'."""
    raw = (cand / "interchange.json").read_bytes()
    conn = c.connect()
    conn.cursor_factory = HookAt
    HookAt.PREFIX, HookAt.HOOK = prefix, hook
    try:
        W.run(conn, P.loads_strict(raw), P.sha256_bytes(raw), P.loads_strict((cand / "manifest.json").read_bytes()),
              overlap_raw=(cand / "overlap_candidate_list.json").read_bytes(),
              binding_raw=(cand / "location_binding_proposal.json").read_bytes(),
              recheck_raw=(cand / "overlap_recheck.json").read_bytes(),
              permission_path=perm["path"], permission_sha256=perm["sha256"],
              permission_root_override=perm["root"], apply=True, approved_plan_sha256=plan_sha,
              rehearsal=True, rehearsal_token=token)
        return "NOT_RAISED"
    except Exception as exc:  # noqa: BLE001 -- recorded as evidence
        return f"{type(exc).__name__}: {exc}"[:600]
    finally:
        HookAt.PREFIX, HookAt.HOOK = "", None
        conn.close()


MIGRATION_KEY_SQL = f"hashtextextended('{W.MIGRATION_APPLY_LOCK_KEY}', 0)"
DRIFT_FUNCTION = "matrix_map.dra_release_content_sha256(uuid)"
# review Leg1a G2 r5 P3-1: covered by the final pin read too. The rehearsal replica applies MIGRATIONS only (no group 4a
# migration), so the live overload is the reviewed (jsonb) one; the drift check ALTERs it and expects the writer's
# member-hidden PIN_MISMATCH (labelled by the function name, not a signature).
MEMBER_HIDDEN_FUNCTION = "matrix_map.fetch_samples_with_hidden_summary(jsonb)"
assert MEMBER_HIDDEN_FUNCTION in W.MEMBER_HIDDEN_SUMMARY_ACCEPTED


def concurrency(c: Container, cand: pathlib.Path, token: str, plan_sha: str, perm: dict, dra_id: str) -> dict:
    """Review G2 r4 P2-3 on the replica: (1) another session holding the migration applier's advisory key (as the
    applier does in APPLY / ROLLBACK) makes apply refuse with nothing written; (2) while a load holds the key, the
    applier's own pg_try_advisory_lock fails; (3) a pinned-function change committed by another session AFTER the data
    writes (just before SET CONSTRAINTS) is caught by the FINAL pin read: rollback, nothing written; the pins are
    restored and re-checked afterwards."""
    out: dict = {}
    before = counts(c)
    holder = c.connect(SUPER, SUPER_PW)
    holder.autocommit = True
    with holder.cursor() as cur:
        cur.execute(f"SELECT pg_try_advisory_lock({MIGRATION_KEY_SQL})")
        got = cur.fetchone()[0]
    rc, _, err = writer(c, cand, token, "--apply", "--approved-plan-sha256", plan_sha, perm=perm)
    with holder.cursor() as cur:
        cur.execute(f"SELECT pg_advisory_unlock({MIGRATION_KEY_SQL})")
        released = cur.fetchone()[0]
    holder.close()
    out["applier_key_held"] = {"held_by_other_session": got, "apply_rc": rc, "apply_stderr": err[-300:],
                               "released": released, "counts_unchanged": counts(c) == before,
                               "dra_rows": q(c, "SELECT count(*) FROM matrix_map.dras WHERE id = %s", (dra_id,))[0][0]}
    seen: dict = {}

    def probe() -> None:  # runs inside the load's transaction, after its migration try-lock, before the table locks
        other = c.connect(SUPER, SUPER_PW)
        other.autocommit = True
        try:
            with other.cursor() as cur:
                cur.execute(f"SELECT pg_try_advisory_lock({MIGRATION_KEY_SQL})")
                seen["applier_try_lock_during_load"] = cur.fetchone()[0]
                if seen["applier_try_lock_during_load"]:
                    cur.execute(f"SELECT pg_advisory_unlock({MIGRATION_KEY_SQL})")
        finally:
            other.close()
        raise RuntimeError("forced rehearsal stop after the applier probe")
    raised = hooked_apply(c, cand, token, plan_sha, perm, "LOCK TABLE matrix_map.dras", probe)
    out["load_holds_key"] = {**seen, "raised": raised, "counts_unchanged": counts(c) == before}

    # (3) for a pinned function and (review Leg1a G2 r5 P3-1) for the member-hidden suppression function
    for key, fn in (("final_read_drift", DRIFT_FUNCTION), ("final_read_drift_member_hidden", MEMBER_HIDDEN_FUNCTION)):
        seen.pop("drift_committed", None)

        def drift(fn=fn) -> None:  # runs inside the load's transaction after every data INSERT, before SET CONSTRAINTS
            other = c.connect(SUPER, SUPER_PW)
            other.autocommit = True
            try:
                with other.cursor() as cur:
                    cur.execute("SET lock_timeout = '5s'")
                    cur.execute(f"ALTER FUNCTION {fn} SET work_mem = '64MB'")
                    seen["drift_committed"] = True
            except psycopg2.Error as exc:
                seen["drift_committed"] = f"ALTER refused {exc.pgcode}"
            finally:
                other.close()
        raised = hooked_apply(c, cand, token, plan_sha, perm, "SET CONSTRAINTS ALL IMMEDIATE", drift)
        after = counts(c)
        conn = c.connect(SUPER, SUPER_PW)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(f"ALTER FUNCTION {fn} RESET work_mem")
        conn.close()
        conn = c.connect()
        with conn.cursor() as cur:
            restored = W.check_pins(W.read_pins(cur))
        conn.rollback()
        conn.close()
        out[key] = {"function": fn, "drift_committed": seen.get("drift_committed"), "raised": raised,
                    "counts_unchanged": after == before,
                    "dra_rows": q(c, "SELECT count(*) FROM matrix_map.dras WHERE id = %s", (dra_id,))[0][0],
                    "pin_problems_after_restore": restored}
    return out


class FailAt(psycopg2.extensions.cursor):
    PREFIX = ""

    def execute(self, sql, params=None):
        if isinstance(sql, str) and " ".join(sql.split()).startswith(FailAt.PREFIX):
            raise RuntimeError(f"forced rehearsal failure at: {FailAt.PREFIX}")
        return super().execute(sql, params)


def forced_failure(c: Container, cand: pathlib.Path, token: str, plan_sha: str, prefix: str, perm: dict) -> str:
    raw = (cand / "interchange.json").read_bytes()
    conn = c.connect()
    conn.cursor_factory = FailAt
    FailAt.PREFIX = prefix
    try:
        W.run(conn, P.loads_strict(raw), P.sha256_bytes(raw), P.loads_strict((cand / "manifest.json").read_bytes()),
              overlap_raw=(cand / "overlap_candidate_list.json").read_bytes(),
              binding_raw=(cand / "location_binding_proposal.json").read_bytes(),
              recheck_raw=(cand / "overlap_recheck.json").read_bytes(),
              permission_path=perm["path"], permission_sha256=perm["sha256"],
              permission_root_override=perm["root"], apply=True, approved_plan_sha256=plan_sha,
              rehearsal=True, rehearsal_token=token)
        return "NOT_RAISED"
    except RuntimeError as exc:
        return str(exc)
    finally:
        FailAt.PREFIX = ""
        conn.close()


def _delta(b: dict, a: dict) -> dict:
    return {k: a[k] - b[k] for k in a}


def _v2(c: Container, ids: list, uid: str) -> dict:
    sql = "SELECT matrix_map.fetch_coverage_with_release_state_v2(%s::uuid[], NULL, NULL, 1, 0)"
    try:
        r = q(c, sql, (ids,), uid=uid)[0][0]
        return {"counts_by_kind": r.get("counts_by_kind"), "counts_by_dra": r.get("counts_by_dra"),
                "filtered_total": r.get("filtered_total"), "positions": len(r.get("positions") or [])}
    except psycopg2.Error as exc:
        return {"refused": exc.pgcode}


def _scope_counts(plan: dict) -> dict:
    return {"measured": plan["positions_insert_measured"], "not_analyzed": 0,
            "printed_less_than": plan["positions_insert_printed_less_than"],
            "printed_uninterpreted": plan["positions_insert_printed_uninterpreted"]}


def prove(ev: dict, dra_id: str) -> dict:
    """Every rehearsal claim as an explicit boolean (the run fails unless all hold)."""
    pa, pb = ev["dry_run_A"]["out"]["counts"], ev["dry_run_B"]["out"]["counts"]
    pb2 = ev["dry_run_B2"]["out"]["counts"]
    rb_b2 = (ev["apply_B2"]["out"] or {}).get("readback") or {}
    n_nu = ev["expected_no_unit_positions"]
    b0 = ev["counts_before"]
    rb_a = (ev["apply_A"]["out"] or {}).get("readback") or {}
    rb_b = (ev["apply_B"]["out"] or {}).get("readback") or {}
    ra, rbb = ev["replay_A"]["counts"] or {}, ev["replay_B"]["counts"] or {}
    ms = ev["member_summary"]
    s8b, s8a = ev["s8_before"], ev["s8_after"]
    v1b, v1a = dict(s8b["v1_admin"]), dict(s8a["v1_admin"])
    rmb, rma = v1b.pop("release_controlled_dras", None), v1a.pop("release_controlled_dras", None)
    mem = ev["v2_member"]
    cc = ev["concurrency"]
    zero_insert = ("samples_insert", "events_insert", "measurements_insert", "positions_insert", "positions_update")
    refs = ev["refs_in_db"]
    perm = ev["permission_A_refs"]
    return {
        "guards_refuse_exit_3": all(v[0] == 3 for v in ev["guards"].values()),
        "dry_run_without_permission_reports_absent": ev["dry_run_no_permission"]["rc"] == 0
            and "PERMISSION_ABSENT" in ev["dry_run_no_permission"]["codes"],
        "forced_failures_leave_nothing": all(f["counts_after"] == b0 and f["dra_rows"] == 0
                                             and f["raised"].startswith("forced rehearsal failure")
                                             for f in ev["forced_failures"].values()),
        "dry_run_A_no_write_refusal": ev["dry_run_A"]["out"]["write_refusals"] == [],
        "apply_A_ok_and_readback_ok": ev["apply_A"]["rc"] == 0 and rb_a.get("ok") is True,
        "post_counts_A_equal_plan": _delta(b0, ev["counts_after_A"]) == {
            "dras": int(pa["create_dra"]), "samples": pa["samples_insert"], "sample_events": pa["events_insert"],
            "measurements": pa["measurements_insert"], "source_positions": pa["positions_insert"], "audit_retained": 1},
        "only_granted_classes_written_A": pa["positions_insert_printed_less_than"] == 0
            and pa["positions_insert_printed_uninterpreted"] == 0 and pa["not_granted"] > 0,
        "db_refs_come_from_permission": bool(refs["disposition"]) and set(refs["disposition"]) <= set(perm["disposition"])
            and bool(refs["adjudication"]) and set(refs["adjudication"]) <= set(perm["adjudication"])
            and refs["dra"] == perm["release"],
        "replay_A_adds_zero_and_clean": all(ra.get(k) == 0 for k in zero_insert) and ra.get("create_dra") is False
            and ev["replay_A"]["write_refusals"] == [],
        "foreign_site_rows_fail_closed": all(
            v["dry_rc"] == 0 and v["refusals"] == ["OVERLAP_RECHECK_MISMATCH"]
            for k, v in ev["foreign_site_rows"].items() if k != "after_cleanup")
            and ev["foreign_site_rows"]["new_sample_non_cohort_label"]["apply_rc"] == 3
            and ev["foreign_site_rows"]["new_sample_non_cohort_label"]["counts_unchanged"] is True
            and ev["foreign_site_rows"]["after_cleanup"] == {"dry_rc": 0, "refusals": []},
        "v2_counts_A_equal_scope_A": ev["v2_admin_A"]["counts_by_kind"]["unfiltered"] == _scope_counts(pa),
        "member_v2_sees_nothing": mem.get("refused") is not None or (mem.get("filtered_total") == 0
                                                                     and mem.get("positions") == 0
                                                                     and mem.get("counts_by_dra") == []),
        "member_samples_rpc_suppressed": ms["new_dra_samples_visible"] == 0 and not ms["new_dra_in_hidden_ids"]
            and ms["hidden_sample_count_before_after"][0] == ms["hidden_sample_count_before_after"][1]
            and ms["hidden_dra_count_before_after"][0] == ms["hidden_dra_count_before_after"][1],
        "admin_cap_not_truncated": ev["admin_summary"]["truncated"] is False,
        "grant_insert_refused": ev["grant_insert"].startswith("REFUSED"),
        "publication_refused_without_registration": ev["publish_without_registration"].startswith("REFUSED"),
        "widening_B2_without_no_unit_class_stores_none_of_them": ev["apply_B2"]["rc"] == 0
            and rb_b2.get("ok") is True and n_nu > 0 and pb2["not_granted"] == n_nu
            and ev["null_unit_positions_after_B2"] == 0
            and _delta(ev["counts_before_B2"], ev["counts_after_B2"]) == {
                "dras": 0, "samples": 0, "sample_events": 0, "measurements": 0,
                "source_positions": pb2["positions_insert"], "audit_retained": 1},
        "granting_no_unit_class_adds_exactly_those": pb["positions_insert"] == n_nu
            and pb["positions_insert_printed_uninterpreted"] == n_nu and ev["null_unit_positions_after_B"] == n_nu,
        "widening_B_writes_only_new_classes": ev["apply_B"]["rc"] == 0 and rb_b.get("ok") is True
            and _delta(ev["counts_before_B"], ev["counts_after_B"]) == {
                "dras": 0, "samples": 0, "sample_events": 0, "measurements": 0,
                "source_positions": pb["positions_insert_printed_less_than"] + pb["positions_insert_printed_uninterpreted"],
                "audit_retained": 1}
            and pb["positions_insert"] == pb["positions_insert_printed_less_than"] + pb["positions_insert_printed_uninterpreted"],
        "replay_B_adds_zero_and_clean": all(rbb.get(k) == 0 for k in zero_insert)
            and ev["replay_B"]["write_refusals"] == [],
        "v2_counts_B_equal_full_scope": ev["v2_admin_B"]["counts_by_kind"]["unfiltered"] == {
            "measured": pa["positions_insert_measured"], "not_analyzed": 0,
            "printed_less_than": pb2["positions_insert_printed_less_than"] + pb["positions_insert_printed_less_than"],
            "printed_uninterpreted": pb2["positions_insert_printed_uninterpreted"]
            + pb["positions_insert_printed_uninterpreted"]},
        "narrowing_after_widening_refused": ev["narrowing"][0] == 3 and "no longer authorized" in ev["narrowing"][1],
        "s8_rows_untouched": s8b["content_sha256"] == s8a["content_sha256"] and s8b["rows"] == s8a["rows"]
            and v1b == v1a and [x for x in (rma or []) if x not in (rmb or [])]
            == [x for x in (rma or []) if x.get("dra_id") == dra_id] and len(rma) == len(rmb) + 1,
        "s8_loader_pin_check_match": ev["s8_loader_n1_pin_check_after"] == "MATCH",
        "apply_refused_while_applier_key_held": cc["applier_key_held"]["held_by_other_session"] is True
            and cc["applier_key_held"]["apply_rc"] == 3 and "55P03" in cc["applier_key_held"]["apply_stderr"]
            and cc["applier_key_held"]["released"] is True and cc["applier_key_held"]["counts_unchanged"] is True
            and cc["applier_key_held"]["dra_rows"] == 0,
        "applier_try_lock_fails_during_load": cc["load_holds_key"].get("applier_try_lock_during_load") is False
            and cc["load_holds_key"]["raised"].startswith("RuntimeError: forced rehearsal stop")
            and cc["load_holds_key"]["counts_unchanged"] is True,
        "final_pin_read_catches_late_drift": cc["final_read_drift"]["drift_committed"] is True
            and cc["final_read_drift"]["raised"].startswith("PlanError: preflight pins at the final check before COMMIT")
            and f"PIN_MISMATCH {DRIFT_FUNCTION}" in cc["final_read_drift"]["raised"]
            and cc["final_read_drift"]["counts_unchanged"] is True and cc["final_read_drift"]["dra_rows"] == 0
            and cc["final_read_drift"]["pin_problems_after_restore"] == [],
        "final_pin_read_catches_late_member_hidden_drift": cc["final_read_drift_member_hidden"]["drift_committed"] is True
            and cc["final_read_drift_member_hidden"]["raised"].startswith(
                "PlanError: preflight pins at the final check before COMMIT")
            and f"PIN_MISMATCH {W.MEMBER_HIDDEN_SUMMARY_NAME} (member-hidden" in cc["final_read_drift_member_hidden"]["raised"]
            and cc["final_read_drift_member_hidden"]["counts_unchanged"] is True
            and cc["final_read_drift_member_hidden"]["dra_rows"] == 0
            and cc["final_read_drift_member_hidden"]["pin_problems_after_restore"] == [],
        "audit_row_pins_equal_writer_final_record": ev["audit_pins_A"] == (ev["apply_A"]["out"] or {}).get(
            "preflight", {}).get("pins") and ev["audit_pins_A"]["result"] == "MATCH"
            and bool((ev["apply_A"]["out"] or {}).get("preflight", {}).get("pins_under_locks_sha256")),
        "code_bytes_bound": len(ev["code_sha256"]) == 5
            and all(isinstance(v, str) and len(v) == 64 for v in ev["code_sha256"].values()),
        "no_new_docker_volume": True,  # re-checked after stop (exit 5 otherwise)
    }


def foreign_variants(c: Container, cand: pathlib.Path, token: str, plan_sha: str, dra_id: str, perm: dict) -> dict:
    """After the load, NEW non-cohort rows at the DRA site change the pinned re-check (fail closed): a new sample (any
    label), a half-identity sample, and a new measurement on a LABEL-MATCHED live site sample (review r1 P3-10: the
    re-check covers measurement counts only on label-matched samples; measurements on other site samples are covered by
    the live value screen, not by this re-check). Each variant is inserted, checked (dry run must report
    OVERLAP_RECHECK_MISMATCH; the first also tries an apply, which must refuse and write nothing), then removed."""
    ns = json.loads((cand / "overlap_candidate_list.json").read_bytes())["source_document_sha256"]
    site = str(json.loads((cand / "manifest.json").read_bytes())["dra"]["site_id"])
    live_dra, live_sample = q(c, "SELECT d.id::text, s.id::text FROM matrix_map.samples s JOIN matrix_map.dras d"
                                 " ON d.id = s.source_dra_id WHERE d.site_id = %s AND d.id <> %s ORDER BY s.station_id"
                                 " LIMIT 1", (site, dra_id), user=SUPER, pw=SUPER_PW)[0]
    variants = {
        "new_sample_non_cohort_label": ("sample", "REHEARSAL-FOREIGN-1", None),
        "half_identity_namespace_key_other_dra": ("sample", "REHEARSAL-FOREIGN-2", f"{ns}:stn:rehearsal-foreign"),
        "new_measurement_on_label_matched_live_site_sample": ("measurement", None, None),
    }
    out: dict = {}
    for i, (name, (kind, label, key)) in enumerate(variants.items()):
        conn = c.connect(SUPER, SUPER_PW)
        with conn.cursor() as cur:
            if kind == "sample":
                cur.execute("INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, geometry,"
                            " coordinate_quality_tier, coordinate_source, classification, classification_source,"
                            " source_dra_id, source_station_key) VALUES (%s,%s,%s,"
                            " ST_SetSRID(ST_MakePoint(-120.5, 55.5),4326)::geography,'low','rehearsal_foreign','unknown',"
                            " 'data_unknown',%s,%s) RETURNING id", (2000000 + i, label, label, live_dra, key))
                row = ("sample", cur.fetchone()[0])
            else:
                cur.execute("SELECT id FROM matrix_map.sample_events WHERE sample_id = %s LIMIT 1", (live_sample,))
                eid = cur.fetchone()[0]
                cur.execute("SELECT id FROM matrix_map.substances WHERE key = 'rehearsal_filler'")
                cur.execute("INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit)"
                            " VALUES (%s,%s,'sediment',1,'mg/kg') RETURNING id", (eid, cur.fetchone()[0]))
                row = ("measurement", cur.fetchone()[0])
        conn.commit()
        rc, dry, err = writer(c, cand, token, perm=perm)
        codes = [w["code"] for w in (dry or {}).get("write_refusals", [])]
        res = {"dry_rc": rc, "refusals": codes}
        if i == 0:
            before = counts(c)
            arc, _, aerr = writer(c, cand, token, "--apply", "--approved-plan-sha256", plan_sha, perm=perm)
            res.update(apply_rc=arc, apply_stderr=aerr[-200:], counts_unchanged=counts(c) == before)
        with conn.cursor() as cur:
            if row[0] == "sample":
                cur.execute("DELETE FROM matrix_map.samples WHERE id = %s", (row[1],))
            else:
                cur.execute("DELETE FROM matrix_map.measurements WHERE id = %s", (row[1],))
        conn.commit()
        conn.close()
        out[name] = res
    rc, dry, err = writer(c, cand, token, perm=perm)
    out["after_cleanup"] = {"dry_rc": rc, "refusals": [w["code"] for w in (dry or {}).get("write_refusals", [])]}
    return out


FORM_A_COORDS = [-100.5, 45.5]  # synthetic (the fixture's form (a) test value)


def rehearse_forms_ac(c: Container, tmp: pathlib.Path) -> dict:
    """Form (a) / (c) INSERT paths on the replica with the SYNTHETIC unit-test fixture (one source of truth for the
    synthetic shapes). Runs the writer in-process (run(), the library entry point the release runner uses)."""
    T = _load("_rehearsal_retained_fixture", RET / "test_retained_load_plan.py")
    fx = T.Fx()
    fx.inter["stations"][0]["location"] = {"form": P.FORM_A, "coordinates": list(FORM_A_COORDS), "srid": 4326,
                                           "precision": "SYN-10M", "provenance_ref": "SYN-P",
                                           "coordinate_quality_tier": "high", "coordinate_source": "syn_survey"}
    for st in fx.inter["stations"][1:]:
        st["location"] = {"form": P.FORM_C, "disposition_ref": "SYN-UNLOCATED-DISP", "evidence_ref": "SYN-UNLOCATED-EV"}
    fx.man["location_binding"] = None
    rc_raw = T.dump({"schema": W.OVERLAP_RECHECK_SCHEMA, "query": "SELECT jsonb_build_object('synthetic_forms', true)",
                     "params": {}})
    fx.man["overlap_recheck"] = {"sha256": P.sha256_bytes(rc_raw),
                                 "substantive_sha256": W.substantive_sha256({"synthetic_forms": True})}
    fx.overlap["entries"] = []  # nothing else at the synthetic site on the replica
    fx.overlap["screen"].update(live_result_sha256=fx.man["overlap_recheck"]["substantive_sha256"],
                                recheck_file_sha256=fx.man["overlap_recheck"]["sha256"])
    inter, inter_sha, man, ov, _bd = fx.pack()
    dra_id = man["dra"]["id"]
    conn = c.connect(SUPER, SUPER_PW)
    with conn.cursor() as cur:
        for key, sid in T.SUB_ID.items():
            cur.execute("INSERT INTO matrix_map.substances (id, key, display_name, aliases) VALUES (%s,%s,%s,%s::jsonb)",
                        (sid, key, key, json.dumps([key])))
    conn.commit()
    conn.close()
    token = secrets.token_hex(32)
    mark_replica(c, token)
    root = pathlib.Path(os.path.realpath(tmp)) / "forms-ac-SYNTHETIC" / "outputs"

    def run(perm: "tuple | None" = None, apply: bool = False, approved: "str | None" = None) -> dict:
        conn = c.connect()
        try:
            return W.run(conn, inter, inter_sha, man, overlap_raw=ov, binding_raw=None, recheck_raw=rc_raw,
                         permission_path=None if perm is None else perm[0],
                         permission_sha256=None if perm is None else perm[1],
                         permission_root_override=None if perm is None else str(root), apply=apply,
                         approved_plan_sha256=approved, rehearsal=True, rehearsal_token=token)
        finally:
            conn.close()

    ev: dict = {}
    nop = run()
    ev["dry_no_permission_codes"] = [w["code"] for w in nop["write_refusals"]]
    mark = W.REHEARSAL_PERMISSION_MARK
    fx.candidate_sha = lambda: nop["candidate_plan_sha256"]  # the pin is the LIVE candidate plan (replica state)
    perm = fx.permission(response_id=f"{mark}:forms-ac", issuer=mark, overlap_dispositions=[], location_binding=None)
    perm["candidate"]["location_binding_proposal_sha256"] = None  # no form (b) station, no binding proposal
    folder = root / f"{mark}-forms-ac"
    folder.mkdir(parents=True)
    data = T.dump(perm)
    (folder / "PERMISSION.json").write_bytes(data)
    (folder / "PERMISSION.json.sha256").write_text(f"{P.sha256_bytes(data)}  PERMISSION.json\n", encoding="ascii")
    pt = (str(folder / "PERMISSION.json"), P.sha256_bytes(data))
    dry = run(pt)
    ev["dry_refusals"] = dry["write_refusals"]
    ev["plan_counts"] = pc = dry["counts"]
    ev["plan_samples"] = sorted((s["source_station_key"].split(":", 1)[1], s["coordinate_state"],
                                 s["coordinate_quality_tier"], s["coordinate_source"], s["longitude"], s["latitude"])
                                for s in dry["plan"]["samples"])
    before = counts(c)
    out = run(pt, apply=True, approved=dry["plan_sha256"])
    ev["readback_ok"] = out["readback"]["ok"]
    ev["audit_pins"] = out["preflight"]["pins"]
    ev["delta"] = _delta(before, counts(c))
    ev["stored_samples"] = [list(r) for r in q(c, """SELECT split_part(source_station_key, ':', 2), coordinate_state,
          coordinate_quality_tier, coordinate_source, longitude, latitude, geometry IS NULL, public, bnrrm_station_id
          FROM matrix_map.samples WHERE source_dra_id = %s ORDER BY 1""", (dra_id,))]
    replay = run(pt)
    ev["replay_counts"] = replay["counts"]
    ev["replay_refusals"] = replay["write_refusals"]
    ids = [r[0] for r in q(c, "SELECT id::text FROM matrix_map.samples WHERE source_dra_id = %s", (dra_id,))]
    ev["v2_admin"] = _v2(c, ids, ADMIN)
    ev["v2_member"] = _v2(c, ids, MEMBER)
    zero = ("samples_insert", "events_insert", "measurements_insert", "positions_insert", "positions_update")
    st = {r[0]: r for r in ev["stored_samples"]}
    mem = ev["v2_member"]
    ev["proofs"] = {
        "dry_run_without_permission_reports_absent": ev["dry_no_permission_codes"] == ["PERMISSION_ABSENT"],
        "dry_run_with_permission_no_refusal": ev["dry_refusals"] == [],
        "plan_has_one_form_a_and_two_form_c_samples": [x[1] for x in ev["plan_samples"]] == ["located", "unlocated",
                                                                                           "unlocated"],
        "apply_ok_and_readback_ok": ev["readback_ok"] is True and ev["audit_pins"]["result"] == "MATCH",
        "post_counts_equal_plan": ev["delta"] == {
            "dras": int(pc["create_dra"]), "samples": pc["samples_insert"], "sample_events": pc["events_insert"],
            "measurements": pc["measurements_insert"], "source_positions": pc["positions_insert"], "audit_retained": 1},
        "form_a_stored_located": st.get("st1", [None] * 9)[1:7] == ["located", "high", "syn_survey"] + FORM_A_COORDS
            + [False],
        "form_c_stored_unlocated": all(st.get(k, [None] * 9)[1:7] == ["unlocated", None, "not_located", None, None, True]
                                       for k in ("st2", "st3")),
        "samples_private_and_unlinked": all(r[7] is False and r[8] is None for r in ev["stored_samples"])
            and len(ev["stored_samples"]) == 3,
        "replay_adds_zero_and_clean": all(ev["replay_counts"].get(k) == 0 for k in zero)
            and ev["replay_counts"].get("create_dra") is False and ev["replay_refusals"] == [],
        "v2_admin_counts_equal_plan": (ev["v2_admin"].get("counts_by_kind") or {}).get("unfiltered") == _scope_counts(pc),
        "member_v2_sees_nothing": mem.get("refused") is not None or (mem.get("filtered_total") == 0
                                                                     and mem.get("positions") == 0
                                                                     and mem.get("counts_by_dra") == []),
    }
    return ev


def mark_replica(c: Container, token: str) -> None:
    conn = c.connect(SUPER, SUPER_PW)
    with conn.cursor() as cur:
        cur.execute(f"CREATE TABLE {W.REHEARSAL_MARKER} (token text NOT NULL)")
        cur.execute(f"INSERT INTO {W.REHEARSAL_MARKER} VALUES (%s)", (token,))
        cur.execute(f"GRANT SELECT ON {W.REHEARSAL_MARKER} TO {APPLIER}")
    conn.commit()
    conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate-dir", type=pathlib.Path)
    ap.add_argument("--live-dir", type=pathlib.Path, help="recorded read-only live snapshot + overlap re-check result")
    ap.add_argument("--evidence", required=True, type=pathlib.Path)
    ap.add_argument("--derive-pins", action="store_true")
    ap.add_argument("--forms-ac", action="store_true", help="synthetic form (a) / (c) INSERT-path rehearsal only")
    a = ap.parse_args()
    if a.candidate_dir is None and not a.forms_ac:
        ap.error("--candidate-dir is required (except with --forms-ac)")
    cand, live = a.candidate_dir, a.live_dir
    ev: dict = {"code_sha256": {str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in (WRITER, RET / "retained_load_plan.py", S8_DIR / "s8_load_plan.py",
                                          pathlib.Path(__file__).resolve(), RET / "test_retained_load_plan.py")},
                "migrations": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in MIGRATIONS},
                "bootstrap_sha256": hashlib.sha256(BOOTSTRAP.read_bytes()).hexdigest(),
                "volumes_before": volumes()}
    c = Container()
    ok = False
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="retained-rehearsal-"))
    try:
        c.start()
        ev["container"] = c.name
        build(c)
        conn = c.connect()
        with conn.cursor() as cur:
            ev["pins"] = W.read_pins(cur)
        conn.rollback()
        conn.close()
        ev["pin_problems"] = W.check_pins(ev["pins"])
        if a.derive_pins:
            ok = True
            return 0
        if a.forms_ac:
            ev["forms_ac"] = rehearse_forms_ac(c, tmp)
            ev["proofs"] = ev["forms_ac"]["proofs"]
            ok = all(ev["proofs"].values())
            return 0 if ok else 6
        if live is None:
            raise SystemExit("--live-dir is required for the rehearsal")
        ev["seed"] = seed(c, cand, live)
        token = secrets.token_hex(32)
        # A temporary folder that MIMICS the Aquatic outputs folder (accepted only via --rehearsal-permission-root).
        root = pathlib.Path(os.path.realpath(tmp)) / "aquatic-database-mc-SYNTHETIC" / "outputs"
        perm_a = make_permission(cand, root, "scope-A", [P.CLASS_MEASURED])
        perm_b2 = make_permission(cand, root, "scope-B-without-no-unit",
                                  [k for k in P.GRANT_CLASSES if k != P.CLASS_NO_UNIT])
        perm_b = make_permission(cand, root, "scope-B", list(P.GRANT_CLASSES))
        ev["permissions"] = {k: {"sha256": v["sha256"], "classes": v["perm"]["granted_scope"]["position_classes"],
                                 "candidate": v["perm"]["candidate"]}
                             for k, v in (("A", perm_a), ("B2", perm_b2), ("B", perm_b))}
        ev["guards"] = {}
        ev["guards"]["no_marker_yet"] = writer(c, cand, token, perm=perm_a)[0::2]
        conn = c.connect(SUPER, SUPER_PW)
        with conn.cursor() as cur:
            cur.execute(f"CREATE TABLE {W.REHEARSAL_MARKER} (token text NOT NULL)")
            cur.execute(f"INSERT INTO {W.REHEARSAL_MARKER} VALUES (%s)", (token,))
            cur.execute(f"GRANT SELECT ON {W.REHEARSAL_MARKER} TO {APPLIER}")
        conn.commit()
        conn.close()
        ev["guards"]["wrong_token"] = writer(c, cand, secrets.token_hex(32), perm=perm_a)[0::2]
        ev["guards"]["no_token"] = writer(c, cand, None, perm=perm_a)[0::2]
        ev["guards"]["non_loopback_dsn"] = writer(c, cand, token, perm=perm_a,
                                                  dsn="host=192.0.2.10 port=5432 dbname=postgres")[0::2]
        ev["guards"]["pg_env_set"] = writer(c, cand, token, perm=perm_a, env_extra={"PGHOSTADDR": "192.0.2.10"})[0::2]
        ev["guards"]["permission_root_override_without_rehearsal"] = writer(c, cand, token, perm=perm_a,
                                                                            rehearsal=False)[0::2]
        conn = c.connect(SUPER, SUPER_PW)
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE auth.users (id uuid)")
        conn.commit()
        ev["guards"]["auth_users_present"] = writer(c, cand, token, perm=perm_a)[0::2]
        with conn.cursor() as cur:
            cur.execute("DROP TABLE auth.users")
        conn.commit()
        conn.close()

        rc, nop, err = writer(c, cand, token)
        ev["dry_run_no_permission"] = {"rc": rc, "stderr": err,
                                       "codes": [w["code"] for w in (nop or {}).get("write_refusals", [])],
                                       "candidate_plan_sha256": (nop or {}).get("candidate_plan_sha256")}
        ev["s8_before"] = s8_state(c)
        ev["member_before"] = q(c, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)", uid=MEMBER)[0][0]
        ev["counts_before"] = counts(c)
        dra_id = json.loads((cand / "manifest.json").read_bytes())["dra"]["id"]
        rc, dry, err = writer(c, cand, token, perm=perm_a)
        ev["dry_run_A"] = {"rc": rc, "stderr": err, "out": dry}
        if rc != 0:
            raise RuntimeError(f"rehearsal dry-run A failed: {err}")
        plan_a = dry["plan_sha256"]
        ev["forced_failures"] = {}
        for prefix in ("INSERT INTO matrix_map.source_positions", "INSERT INTO matrix_map.service_role_audit"):
            msg = forced_failure(c, cand, token, plan_a, prefix, perm_a)
            ev["forced_failures"][prefix] = {"raised": msg, "counts_after": counts(c),
                                            "dra_rows": q(c, "SELECT count(*) FROM matrix_map.dras WHERE id = %s",
                                                          (dra_id,))[0][0]}
        ev["concurrency"] = concurrency(c, cand, token, plan_a, perm_a, dra_id)
        rc, applied, err = writer(c, cand, token, "--apply", "--approved-plan-sha256", plan_a, perm=perm_a)
        ev["apply_A"] = {"rc": rc, "stderr": err, "out": applied}
        if rc != 0:
            raise RuntimeError(f"rehearsal apply A failed: {err}")
        ev["counts_after_A"] = counts(c)
        ev["audit_pins_A"] = q(c, "SELECT args_summary->'preflight'->'pins' FROM matrix_map.service_role_audit"
                                  " WHERE rpc_name = 'retained_aquatic_load' ORDER BY invoked_at LIMIT 1")[0][0]
        ev["new_dra_A"] = {
            "units": q(c, """SELECT m.unit, m.raw_unit, count(*) FROM matrix_map.measurements m
                 JOIN matrix_map.sample_events e ON e.id = m.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id
                 WHERE s.source_dra_id = %s GROUP BY 1, 2 ORDER BY 1, 2""", (dra_id,)),
            "positions": q(c, """SELECT p.position_kind, p.source_origin, count(*) FROM matrix_map.source_positions p
                 JOIN matrix_map.sample_events e ON e.id = p.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id
                 WHERE s.source_dra_id = %s GROUP BY 1, 2 ORDER BY 1, 2""", (dra_id,)),
            "audit": q(c, "SELECT rpc_name, affected_rows, notes FROM matrix_map.service_role_audit"
                          " WHERE rpc_name = 'retained_aquatic_load'")}
        ev["refs_in_db"] = {
            "disposition": sorted({r[0] for r in q(c, """SELECT DISTINCT p.release_disposition_ref FROM
                 matrix_map.source_positions p JOIN matrix_map.sample_events e ON e.id = p.sample_event_id
                 JOIN matrix_map.samples s ON s.id = e.sample_id WHERE s.source_dra_id = %s""", (dra_id,))}),
            "adjudication": sorted({r[0] for r in q(c, """SELECT DISTINCT m.source_adjudication_ref FROM
                 matrix_map.measurements m JOIN matrix_map.sample_events e ON e.id = m.sample_event_id
                 JOIN matrix_map.samples s ON s.id = e.sample_id WHERE s.source_dra_id = %s""", (dra_id,))}),
            "dra": list(q(c, "SELECT release_control_ref, consumer_hold_ref FROM matrix_map.dras WHERE id = %s",
                          (dra_id,))[0])}
        pa_perm = perm_a["perm"]
        ev["permission_A_refs"] = {
            "disposition": sorted(pa_perm["disposition_refs"].values()),
            "adjudication": sorted(pa_perm["adjudication_refs"].values()),
            "release": [pa_perm["release_control"]["release_control_ref"], pa_perm["release_control"]["consumer_hold_ref"]]}
        rc, replay, err = writer(c, cand, token, perm=perm_a)
        ev["replay_A"] = {"rc": rc, "stderr": err, "counts": (replay or {}).get("counts"),
                          "write_refusals": (replay or {}).get("write_refusals"),
                          "plan_sha256": (replay or {}).get("plan_sha256")}
        ev["foreign_site_rows"] = foreign_variants(c, cand, token, ev["replay_A"]["plan_sha256"] or "0" * 64, dra_id,
                                                   perm_a)
        ids = [r[0] for r in q(c, "SELECT id::text FROM matrix_map.samples WHERE source_dra_id = %s", (dra_id,))]
        ev["v2_admin_A"] = _v2(c, ids, ADMIN)
        ev["v2_member"] = _v2(c, ids, MEMBER)
        mem_after = q(c, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)", uid=MEMBER)[0][0]
        vis = {x["id"] for x in mem_after["visible_samples"]}
        b = ev["member_before"]
        ev["member_summary"] = {
            "new_dra_samples_visible": len(vis & set(ids)),
            "new_dra_in_hidden_ids": dra_id in (mem_after.get("hidden_dra_ids") or []),
            "hidden_sample_count_before_after": [b["hidden_sample_count"], mem_after["hidden_sample_count"]],
            "hidden_dra_count_before_after": [b["hidden_dra_count"], mem_after["hidden_dra_count"]],
            "visible_before_after": [len(b["visible_samples"]), len(mem_after["visible_samples"])]}
        adm_s = q(c, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)", uid=ADMIN)[0][0]
        ev["admin_summary"] = {"total_in_bbox": adm_s["total_in_bbox"], "truncated": adm_s["truncated"],
                               "returned": adm_s["returned_sample_count"]}
        for name, sql, params in (
                ("grant_insert", "INSERT INTO matrix_map.private_data_grants (user_id, user_email, dra_id, granted_by,"
                 " granted_by_email, rationale) VALUES (%s,'m@example.invalid',%s,%s,'a@example.invalid','r')",
                 (MEMBER, dra_id, ADMIN)),
                ("publish_without_registration", "SELECT matrix_map.flip_dra_public(%s, true, %s, 'rehearsal')",
                 (dra_id, ADMIN))):
            try:
                q(c, sql, params, uid=ADMIN)
                ev[name] = "NOT_REFUSED"
            except psycopg2.Error as exc:
                ev[name] = f"REFUSED {exc.pgcode}"
        # Review r2 P2-1: widening to every class EXCEPT the no-printed-unit token class stores none of those tokens.
        null_unit_sql = """SELECT count(*) FROM matrix_map.source_positions p
             JOIN matrix_map.sample_events e ON e.id = p.sample_event_id JOIN matrix_map.samples s ON s.id = e.sample_id
             WHERE s.source_dra_id = %s AND p.printed_unit IS NULL"""
        ev["expected_no_unit_positions"] = json.loads((cand / "SCOPE_TABLE.json").read_bytes())[
            "per_class"][P.CLASS_NO_UNIT]["positions_total"]
        ev["counts_before_B2"] = counts(c)
        rc, dry_b2, err = writer(c, cand, token, perm=perm_b2)
        ev["dry_run_B2"] = {"rc": rc, "stderr": err, "out": dry_b2}
        if rc != 0:
            raise RuntimeError(f"rehearsal dry-run B2 failed: {err}")
        rc, applied_b2, err = writer(c, cand, token, "--apply", "--approved-plan-sha256", dry_b2["plan_sha256"],
                                     perm=perm_b2)
        ev["apply_B2"] = {"rc": rc, "stderr": err, "out": applied_b2}
        ev["counts_after_B2"] = counts(c)
        ev["null_unit_positions_after_B2"] = q(c, null_unit_sql, (dra_id,))[0][0]
        # Widening: a further (synthetic) permission granting every class adds ONLY the newly granted rows.
        ev["counts_before_B"] = counts(c)
        rc, dry_b, err = writer(c, cand, token, perm=perm_b)
        ev["dry_run_B"] = {"rc": rc, "stderr": err, "out": dry_b}
        if rc != 0:
            raise RuntimeError(f"rehearsal dry-run B failed: {err}")
        rc, applied_b, err = writer(c, cand, token, "--apply", "--approved-plan-sha256", dry_b["plan_sha256"], perm=perm_b)
        ev["apply_B"] = {"rc": rc, "stderr": err, "out": applied_b}
        ev["counts_after_B"] = counts(c)
        ev["null_unit_positions_after_B"] = q(c, null_unit_sql, (dra_id,))[0][0]
        rc, replay_b, err = writer(c, cand, token, perm=perm_b)
        ev["replay_B"] = {"rc": rc, "stderr": err, "counts": (replay_b or {}).get("counts"),
                          "write_refusals": (replay_b or {}).get("write_refusals")}
        ev["v2_admin_B"] = _v2(c, ids, ADMIN)
        ev["narrowing"] = writer(c, cand, token, perm=perm_a)[0::2]  # loaded rows outside the narrower grant
        ev["s8_after"] = s8_state(c)
        s8 = _load("_rehearsal_s8_loader", S8_DIR / "s8_aquatic_load.py")
        conn = c.connect()
        with conn.cursor() as cur:
            ev["s8_loader_n1_pin_check_after"] = s8.verify_n1_objects(cur)["n1_pin_check"]
        conn.rollback()
        conn.close()
        ev["proofs"] = prove(ev, dra_id)
        ok = all(ev["proofs"].values())
        return 0 if ok else 6
    finally:
        c.stop()
        shutil.rmtree(tmp, ignore_errors=True)  # this run's synthetic permission files only
        time.sleep(2)
        ev["volumes_after"] = volumes()
        ev["new_volumes"] = sorted(set(ev["volumes_after"]) - set(ev["volumes_before"]))
        ev["volume_list_sha256"] = [hashlib.sha256("\n".join(ev[k]).encode()).hexdigest()
                                    for k in ("volumes_before", "volumes_after")]
        ev["completed"] = ok
        a.evidence.write_text(json.dumps(ev, indent=1, sort_keys=True, default=str, ensure_ascii=True) + "\n",
                              encoding="ascii")
        if ev["new_volumes"]:
            sys.stderr.write(f"FAILED: new docker volume(s) {ev['new_volumes']}\n")
            sys.exit(5)


if __name__ == "__main__":
    sys.exit(main())
