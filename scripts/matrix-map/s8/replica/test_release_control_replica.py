"""Local replica tests for 20261208120000_matrix_map_s8_release_control.sql.

Runs ONLY against a disposable local Docker container (postgis/postgis:17-3.5-alpine) started by
this file. Never connects to a hosted database. Synthetic data only.

Usage:  <venv python> scripts/matrix-map/s8/replica/test_release_control_replica.py
"""
from __future__ import annotations

import atexit
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import unittest
import uuid

import psycopg2
import psycopg2.errors

ROOT = pathlib.Path(__file__).resolve().parents[4]
BOOTSTRAP = pathlib.Path(__file__).with_name("bootstrap_live_shape.sql")
MIGRATION = pathlib.Path(os.environ.get("S8_MIGRATION_PATH") or
                         ROOT / "supabase" / "migrations" / "20261208120000_matrix_map_s8_release_control.sql")
# N1 coverage migration (source positions). Applied after MIGRATION by default, so every replica suite
# runs against the post-N1 state; S8_N1_MIGRATION_PATH=none runs the suites against M alone.
_N1_ENV = os.environ.get("S8_N1_MIGRATION_PATH")
N1_MIGRATION = (None if (_N1_ENV or "").strip().lower() == "none" else pathlib.Path(
    _N1_ENV or ROOT / "supabase" / "migrations" / "20261214120000_matrix_map_s8_source_positions.sql"))
IMAGE = "postgis/postgis:17-3.5-alpine"
CONTAINER = f"s8-release-control-replica-{uuid.uuid4().hex[:8]}"
PASSWORD = "local-replica-only"
# Hang safety (N1 review P3-8): every replica connection carries a session statement_timeout and lock_timeout
# (a test or the loader may SET LOCAL tighter ones), and a watchdog removes the container and exits the process
# if a suite runs longer than S8_REPLICA_WATCHDOG_S seconds; atexit removes it on any normal exit.
SESSION_OPTIONS = "-c statement_timeout=300s -c lock_timeout=60s"
WATCHDOG_SECONDS = int(os.environ.get("S8_REPLICA_WATCHDOG_S") or 1800)
# Volume custody: the image declares VOLUME /var/lib/postgresql/data, so a plain `docker run` creates an anonymous
# volume that `docker rm -f` (without -v) leaves behind (reproduced 2026-12-18). Each start() therefore creates ONE
# named PGDATA volume and the container, both labelled with the lane, the run (container name) and a fresh random
# NONCE. Cleanup removes only resources carrying one of this instance's nonces (found by label filter, never by name
# alone), then asserts that none remain; a failed Docker query counts as residue. Never prune.
DATA_DIR = "/var/lib/postgresql/data"
LANE_LABEL = "com.sstac.replica.lane"
LANE = "matrix-map-s8-replica"
RUN_LABEL = "com.sstac.replica.run"
NONCE_LABEL = "com.sstac.replica.nonce"
DOCKER_CALL_TIMEOUT = 180  # seconds; bounds every docker CLI call so no lock is held forever
IMAGE_PULL_TIMEOUT = 1800  # seconds; a first-time pull runs before the watchdog and outside the custody lock
LATE_CREATE_GRACE_SECONDS = 5  # second sweep for a create the daemon may complete after its CLI call timed out
CLEANUP_BUDGET_SECONDS = 120  # wall-clock bound for one cleanup (every docker call inside shares it)


ADMIN = str(uuid.UUID(int=1))
ADMIN2 = str(uuid.UUID(int=2))
MEMBER = str(uuid.UUID(int=3))


def _docker(*args: str, check: bool = True, timeout: float | None = DOCKER_CALL_TIMEOUT) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=timeout)


class ReplicaResidueError(RuntimeError):
    """Raised when a replica run's container or volume is still present (or cannot be checked) after cleanup."""


class Replica:
    """One disposable container plus one named PGDATA volume per start(), labelled with the lane, the run and a
    per-start nonce. `superuser` is the bootstrap superuser (POSTGRES_USER); the default keeps the historical shape
    (postgres is SUPERUSER). The N1 applier suite uses superuser='supabase_admin' so that a separately created
    `postgres` can be shaped like live (NOSUPERUSER, BYPASSRLS)."""
    port: int
    _watchdog: threading.Timer | None = None

    def __init__(self, container: str = CONTAINER, superuser: str = "postgres") -> None:
        self.container, self.superuser = container, superuser
        self.nonces: list[str] = []          # every nonce this instance has labelled resources with
        self.planned_volumes: list[str] = []  # per-start volume names, verified absent before creation
        self.volume = ""
        # start() holds this lock only around each single (time-bounded) create call; the watchdog waits for it at
        # most DOCKER_CALL_TIMEOUT + 30 s, marks the run expired and cleans up, so nothing is created after that.
        self._custody = threading.Lock()
        self._expired = False
        self._late_create_possible = False  # a create call timed out; the daemon may still complete it

    def labels(self, nonce: str) -> list[str]:
        return ["--label", f"{LANE_LABEL}={LANE}", "--label", f"{RUN_LABEL}={self.container}",
                "--label", f"{NONCE_LABEL}={nonce}"]

    def _create(self, *args: str) -> None:
        with self._custody:
            if self._expired:
                raise RuntimeError(f"replica watchdog expired; not creating more resources for {self.container}")
            try:
                _docker(*args)
            except subprocess.TimeoutExpired:
                self._late_create_possible = True
                raise
        if self._expired:  # the watchdog fired while the call ran: the caller's except path cleans up
            raise RuntimeError(f"replica watchdog expired during start of {self.container}")

    def _volume_absent(self, name: str) -> bool:
        """True only when Docker positively reports that the volume does not exist; any other failure raises."""
        res = _docker("volume", "inspect", name, check=False)
        if res.returncode == 0:
            return False
        if "no such volume" in (res.stderr or "").lower():
            return True
        raise ReplicaResidueError(f"cannot verify that volume {name} is absent: rc={res.returncode} "
                                  f"{(res.stderr or '').strip()[:200]}")

    def start(self) -> None:
        if _docker("image", "inspect", IMAGE, check=False).returncode != 0:
            _docker("pull", IMAGE, timeout=IMAGE_PULL_TIMEOUT)
        atexit.register(self._stop_at_exit)
        self._arm_watchdog()
        nonce = uuid.uuid4().hex
        self.nonces.append(nonce)
        self.volume = f"{self.container}-pgdata-{nonce[:8]}"
        try:
            # Never reuse an existing PGDATA (it would skip initdb and carry old state); never delete it either.
            if not self._volume_absent(self.volume):
                raise ReplicaResidueError(f"replica volume {self.volume} already exists; refusing to reuse it")
            self.planned_volumes.append(self.volume)
            self._create("volume", "create", *self.labels(nonce), self.volume)
            self._create("run", "-d", "--rm", "--name", self.container, *self.labels(nonce),
                         "--mount", f"type=volume,source={self.volume},target={DATA_DIR}",
                         "-e", f"POSTGRES_PASSWORD={PASSWORD}",
                         "-e", f"POSTGRES_USER={self.superuser}", "-e", "POSTGRES_DB=postgres",
                         "-p", "127.0.0.1::5432", IMAGE)
            out = _docker("port", self.container, "5432/tcp").stdout.strip().splitlines()[0]
            self.port = int(out.rsplit(":", 1)[1])
            deadline = time.time() + 90
            while True:
                try:
                    c = self.connect()
                    c.close()
                    # The postgis image restarts once after init; wait for the stable server.
                    time.sleep(2)
                    c = self.connect()
                    c.close()
                    return
                except psycopg2.OperationalError:
                    if time.time() > deadline:
                        raise
                    time.sleep(1)
        except BaseException:
            self.stop()  # failure during start: remove exactly what this instance created, then re-raise
            raise

    def _arm_watchdog(self) -> None:
        def expire() -> None:
            sys.stderr.write(f"replica watchdog: suite exceeded {WATCHDOG_SECONDS}s; removing the resources of "
                             f"{self.container} and exiting with status 2\n")
            sys.stderr.flush()
            got = self._custody.acquire(timeout=DOCKER_CALL_TIMEOUT + 30)
            try:
                self._expired = True
                if not got:  # a create call outlived the lock wait; the daemon may still complete it
                    self._late_create_possible = True
                    sys.stderr.write("replica watchdog: a docker create is still in flight; late resources are "
                                     "possible\n")
                residue = self._full_cleanup()
            finally:
                if got:
                    self._custody.release()
            if residue:
                sys.stderr.write(f"replica watchdog: RESIDUE after cleanup: {residue}\n")
                sys.stderr.flush()
            os._exit(2)
        if self._watchdog is not None:
            self._watchdog.cancel()
        self._watchdog = threading.Timer(WATCHDOG_SECONDS, expire)
        self._watchdog.daemon = True
        self._watchdog.start()

    def _call(self, deadline: float, *args: str) -> subprocess.CompletedProcess:
        return _docker(*args, check=False, timeout=max(1.0, min(DOCKER_CALL_TIMEOUT, deadline - time.time())))

    def _owned(self, deadline: float) -> tuple[list[str], list[str], list[str]]:
        """(container ids, volume names, failures) owned by this instance: labelled with one of its nonces, or an
        unlabelled volume with one of its planned per-start names (a `--mount` of a missing source auto-creates it).
        A failed or timed-out query is reported as a failure, never as absence."""
        ctrs: list[str] = []
        vols: set[str] = set()
        failed: list[str] = []

        def query(tag: str, *args: str) -> subprocess.CompletedProcess | None:
            try:
                res = self._call(deadline, *args)
            except (OSError, subprocess.SubprocessError) as exc:
                failed.append(f"{tag}-query-failed:{type(exc).__name__}")
                return None
            if res.returncode != 0:
                failed.append(f"{tag}-query-failed:rc={res.returncode}")
                return None
            return res

        for nonce in self.nonces:
            flt = f"label={NONCE_LABEL}={nonce}"
            res = query("container", "ps", "-a", "-q", "--filter", flt)
            if res is not None:
                ctrs.extend(x for x in res.stdout.split() if x)
            res = query("volume", "volume", "ls", "-q", "--filter", flt)
            if res is not None:
                vols.update(x for x in res.stdout.split() if x)
        for name in self.planned_volumes:
            if name in vols:
                continue
            try:
                res = self._call(deadline, "volume", "inspect", "-f", "{{json .Labels}}", name)
            except (OSError, subprocess.SubprocessError) as exc:
                failed.append(f"volume-query-failed:{type(exc).__name__}")
                continue
            if res.returncode == 0:
                labels = (res.stdout or "").strip()
                if labels in ("", "null", "{}"):
                    vols.add(name)
                else:
                    failed.append(f"volume-not-owned:{name}")  # same planned name, foreign labels: never removed
            elif "no such volume" not in (res.stderr or "").lower():
                failed.append(f"volume-query-failed:rc={res.returncode}")
        return ctrs, sorted(vols), failed

    def residue(self, budget: float | None = None) -> list[str]:
        """What this instance still owns, or could not verify."""
        ctrs, vols, failed = self._owned(time.time() + (CLEANUP_BUDGET_SECONDS if budget is None else budget))
        return [f"container:{c}" for c in ctrs] + [f"volume:{v}" for v in vols] + failed

    def cleanup(self, budget: float | None = None) -> list[str]:
        """Remove only what this instance owns (containers with -v, then volumes); return what remains. Every docker
        call shares one wall-clock budget, so a hung daemon cannot stretch cleanup beyond it."""
        deadline = time.time() + (CLEANUP_BUDGET_SECONDS if budget is None else budget)
        while True:
            ctrs, vols, failed = self._owned(deadline)
            try:
                if ctrs:
                    self._call(deadline, "rm", "-f", "-v", *ctrs)
                for v in vols:
                    self._call(deadline, "volume", "rm", v)
            except (OSError, subprocess.SubprocessError):
                pass  # reported by the residue check below
            ctrs, vols, failed = self._owned(deadline)
            residue = [f"container:{c}" for c in ctrs] + [f"volume:{v}" for v in vols] + failed
            if not residue or time.time() >= deadline:
                return residue
            time.sleep(1)

    def _full_cleanup(self) -> list[str]:
        residue = self.cleanup()
        if self._late_create_possible:  # sweep again for a create the daemon completed after its CLI timed out
            time.sleep(LATE_CREATE_GRACE_SECONDS)
            residue = self.cleanup()
            # A create can still land after this sweep (stalled daemon). Make that checkable by hand: the container
            # carries the nonce label; a late `docker run` re-creates its missing PGDATA source WITHOUT labels, so the
            # exact planned volume names are printed too.
            for nonce in self.nonces:
                sys.stderr.write(f"replica {self.container}: a docker create timed out; check later with "
                                 f"`docker ps -a --filter label={NONCE_LABEL}={nonce}` and "
                                 f"`docker volume ls --filter label={NONCE_LABEL}={nonce}`\n")
            for name in self.planned_volumes:
                sys.stderr.write(f"replica {self.container}: also check for an unlabelled late volume with "
                                 f"`docker volume inspect {name}`\n")
            sys.stderr.flush()
        return residue

    def stop(self) -> None:
        """Cancel the watchdog, clean up, and assert that nothing owned by this instance remains."""
        if self._watchdog is not None:
            self._watchdog.cancel()
        residue = self._full_cleanup()
        if residue:
            raise ReplicaResidueError(f"replica {self.container}: resources remain after cleanup: {residue}")

    def _stop_at_exit(self) -> None:
        try:
            self.stop()
        except Exception as exc:  # atexit cannot fail the run; make any leak or cleanup error loud instead
            sys.stderr.write(f"REPLICA RESIDUE: {type(exc).__name__}: {exc}\n")
            sys.stderr.flush()

    def connect(self, user: str | None = None, password: str = PASSWORD, **kw):
        return psycopg2.connect(host="127.0.0.1", port=self.port, user=user or self.superuser, password=password,
                                dbname="postgres", connect_timeout=3, options=SESSION_OPTIONS, **kw)


REPLICA = Replica()
PRE_S8_SNAPSHOTS: dict[str, str | None] = {}
START_KEYS = ("expected_dra_content_sha256", "expected_dra_absent")


def expected_start(dra_id: str) -> dict:
    """The loader's explicit starting-state expectation (release gate) for a test run, read by the TEST from the
    replica on its own superuser connection: the existing DRA's content hash, or expected-absent. Callers that test
    the gate itself pass their own expectation instead."""
    c = REPLICA.connect()
    c.autocommit = True
    try:
        with c.cursor() as cur:
            cur.execute("SELECT matrix_map.dra_release_content_sha256(id) FROM matrix_map.dras WHERE id = %s", (dra_id,))
            row = cur.fetchone()
    finally:
        c.close()
    return {"expected_dra_absent": True} if row is None else {"expected_dra_content_sha256": row[0]}


def with_expected_start(manifest_: dict, kwargs: dict) -> dict:
    if not set(START_KEYS) & set(kwargs):
        kwargs = dict(kwargs, **expected_start(manifest_["dra"]["id"]))
    return kwargs


def setUpModule() -> None:  # noqa: N802
    REPLICA.start()
    try:
        _bootstrap()
    except BaseException:
        REPLICA.stop()  # unittest skips tearDownModule when setUpModule raises
        raise


def apply_n1_migration(cur) -> None:
    if N1_MIGRATION is not None:
        cur.execute(N1_MIGRATION.read_text(encoding="utf-8"))


def _bootstrap(apply_n1: bool = True) -> None:
    conn = REPLICA.connect()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(BOOTSTRAP.read_text(encoding="utf-8"))
        cur.execute("INSERT INTO public.user_roles (user_id, role) VALUES (%s,'admin'),(%s,'matrix_admin'),(%s,'member')",
                    (ADMIN, ADMIN2, MEMBER))
        # Pre-migration synthetic rows: one ordinary private DRA with a located sample.
        cur.execute("""
          INSERT INTO matrix_map.substances (id, key, display_name) VALUES
            ('00000000-0000-0000-0000-0000000000a1', 'synthetic_a', 'Synthetic A');
          INSERT INTO matrix_map.dras (id, title, citation, site_id, public) VALUES
            ('00000000-0000-0000-0000-00000000d001', 'Ordinary DRA', 'cite', '99', false);
          INSERT INTO matrix_map.samples (id, bnrrm_station_id, station_id, display_name, geometry,
            coordinate_quality_tier, coordinate_source, classification, classification_source, source_dra_id)
          VALUES ('00000000-0000-0000-0000-00000000a001', 900001, 'X1', 'Located One',
            ST_SetSRID(ST_MakePoint(-123.0, 49.0), 4326)::geography,
            'high', 'surveyed', 'unknown', 'data_unknown', '00000000-0000-0000-0000-00000000d001');
        """)
        # Pre-S8 samples RPC output, captured BEFORE the migration (luna M9 P2 dispute): the export
        # route proves a pre-S8 deployment from a data_snapshot_version without the '|rc:' marker.
        for uid in (ADMIN, MEMBER):
            cur.execute("BEGIN")
            cur.execute("SET LOCAL ROLE authenticated")
            cur.execute("SELECT set_config('request.jwt.claims', %s, true)",
                        (json.dumps({"sub": uid, "email": "user@example.invalid"}),))
            cur.execute("SELECT matrix_map.fetch_samples_with_hidden_summary("
                        "'{\"min_lng\":0,\"min_lat\":0,\"max_lng\":0,\"max_lat\":0}'::jsonb)"
                        " ->> 'data_snapshot_version'")
            PRE_S8_SNAPSHOTS[uid] = cur.fetchone()[0]
            cur.execute("ROLLBACK")
        cur.execute(MIGRATION.read_text(encoding="utf-8"))
        if apply_n1:
            apply_n1_migration(cur)
    conn.close()


def tearDownModule() -> None:  # noqa: N802
    REPLICA.stop()


ORD_DRA = "00000000-0000-0000-0000-00000000d001"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = REPLICA.connect()
        self.cur = self.conn.cursor()

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn.close()

    # helpers ---------------------------------------------------------------------------
    def as_user(self, uid: str, email: str = "user@example.invalid") -> None:
        self.cur.execute("SET LOCAL ROLE authenticated")
        self.cur.execute("SELECT set_config('request.jwt.claims', %s, true)",
                         (json.dumps({"sub": uid, "email": email}),))

    def reset_role(self) -> None:
        self.cur.execute("RESET ROLE")
        self.cur.execute("SELECT set_config('request.jwt.claims', '', true)")

    def loader(self) -> None:
        self.cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")

    def create_controlled_dra(self, hold: str | None = "AQ-HOLD-1", mode: str = "S3") -> str:
        dra = str(uuid.uuid4())
        self.loader()
        self.cur.execute(
            "INSERT INTO matrix_map.dras (id, title, citation, site_id, public, release_control_ref,"
            " consumer_hold_ref, statistics_mode, release_caveat) VALUES (%s,'S8 synthetic','cite','5',false,"
            " 'S8-RC-1', %s, %s, 'Basis, method and fraction not established in retained S8 evidence.')",
            (dra, hold, mode))
        self.cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
        return dra

    def add_unlocated_sample(self, dra: str, key: str = "src:STN-1") -> str:
        sid = str(uuid.uuid4())
        self.loader()
        self.cur.execute(
            "INSERT INTO matrix_map.samples (id, bnrrm_station_id, station_id, display_name, geometry,"
            " coordinate_quality_tier, coordinate_source, coordinate_state, classification, classification_source,"
            " classification_rationale, source_dra_id, source_station_key) VALUES (%s, NULL, 'STN-1', 'Station 1',"
            " NULL, NULL, 'not_located', 'unlocated', 'unknown', 'data_unknown', 'not established in S8 evidence',"
            " %s, %s)", (sid, dra, key))
        return sid

    def add_event_and_bound(self, sample: str, occ: str = "src:OCC-1") -> str:
        ev = str(uuid.uuid4())
        self.loader()
        self.cur.execute("INSERT INTO matrix_map.sample_events (id, sample_id, event_date, source_event_key)"
                         " VALUES (%s, %s, '2009-02-16', %s)", (ev, sample, occ + ":ev"))
        self.cur.execute(
            "INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit, raw_unit,"
            " detection_limit, qualifier, censored, notes, source_occurrence_id, source_origin,"
            " source_adjudication_ref, release_disposition_ref) VALUES (%s,'00000000-0000-0000-0000-0000000000a1',"
            " 'sediment', 0.05, 'mg/kg', 'mg/kg', 0.05, '<', true, 'printed <0.05', %s, 'S8_NEW', 'ADJ-1', 'REL-1')",
            (ev, occ))
        return ev

    def expect_denied(self, sql: str, params=None) -> None:
        self.cur.execute("SAVEPOINT sp")
        with self.assertRaises(psycopg2.Error):
            self.cur.execute(sql, params)
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")


class SchemaTests(Base):
    def test_existing_rows_default_to_located(self):
        self.cur.execute("SELECT coordinate_state, coordinate_quality_tier FROM matrix_map.samples")
        self.assertEqual(self.cur.fetchall(), [("located", "high")])

    def test_unlocated_requires_null_geometry_and_tier(self):
        dra = self.create_controlled_dra()
        self.add_unlocated_sample(dra)
        # unlocated with a tier is refused (no overloaded tier)
        self.expect_denied(
            "INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, coordinate_quality_tier,"
            " coordinate_source, coordinate_state, classification, classification_source, source_dra_id,"
            " source_station_key) VALUES (NULL,'s','s','low','x','unlocated','unknown','data_unknown',%s,'k2')", (dra,))
        # located without geometry is refused
        self.expect_denied(
            "INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, coordinate_quality_tier,"
            " coordinate_source, classification, classification_source, source_dra_id, source_station_key)"
            " VALUES (NULL,'s','s','high','x','unknown','data_unknown',%s,'k3')", (dra,))
        # no identity at all is refused
        self.expect_denied(
            "INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, coordinate_source,"
            " coordinate_state, classification, classification_source, source_dra_id) VALUES"
            " (NULL,'s','s','x','unlocated','unknown','data_unknown',%s)", (dra,))
        # duplicate source station key is refused
        self.expect_denied(
            "INSERT INTO matrix_map.samples (bnrrm_station_id, station_id, display_name, coordinate_source,"
            " coordinate_state, classification, classification_source, source_dra_id, source_station_key)"
            " VALUES (NULL,'s','s','x','unlocated','unknown','data_unknown',%s,'src:STN-1')", (dra,))

    def test_measurement_provenance_required_with_source_key(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        ev = self.add_event_and_bound(s)
        self.expect_denied(
            "INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
            " source_occurrence_id) VALUES (%s,'00000000-0000-0000-0000-0000000000a1','sediment',1,'mg/kg','src:X')",
            (ev,))
        self.expect_denied(  # duplicate occurrence key
            "INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
            " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref)"
            " VALUES (%s,'00000000-0000-0000-0000-0000000000a1','sediment',1,'mg/kg','src:OCC-1','S8_NEW','a','r')",
            (ev,))
        self.expect_denied(  # unknown origin
            "INSERT INTO matrix_map.measurements (sample_event_id, substance_id, medium, value, unit,"
            " source_occurrence_id, source_origin, source_adjudication_ref, release_disposition_ref)"
            " VALUES (%s,'00000000-0000-0000-0000-0000000000a1','sediment',1,'mg/kg','src:Z','S9','a','r')",
            (ev,))


class ControlStateTests(Base):
    def test_controlled_dra_cannot_be_hard_deleted(self):
        # luna M4 P2: deleting then recreating the UUID as an ordinary DRA would drop release control.
        dra = self.create_controlled_dra()
        self.expect_denied("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))
        self.loader()
        self.expect_denied("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))  # not even the loader
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true WHERE id = %s", (dra,))  # soft delete ok
        plain = str(uuid.uuid4())
        self.cur.execute("INSERT INTO matrix_map.dras (id, title, citation, public) VALUES (%s,'p','c',false)",
                         (plain,))
        self.cur.execute("DELETE FROM matrix_map.dras WHERE id = %s", (plain,))  # ordinary DRA unaffected
        self.assertEqual(self.cur.rowcount, 1)

    def test_controlled_dra_creation_requires_loader(self):
        self.expect_denied(
            "INSERT INTO matrix_map.dras (title, citation, public, release_control_ref, statistics_mode)"
            " VALUES ('t','c',false,'RC','S3')")
        self.loader()
        self.expect_denied(  # never created public
            "INSERT INTO matrix_map.dras (title, citation, public, release_control_ref, statistics_mode)"
            " VALUES ('t','c',true,'RC','S3')")
        self.expect_denied(  # statistics mode is mandatory
            "INSERT INTO matrix_map.dras (title, citation, public, release_control_ref) VALUES ('t','c',false,'RC')")

    def test_authenticated_admin_cannot_insert_or_update_dras(self):
        dra = self.create_controlled_dra()
        self.as_user(ADMIN)
        self.expect_denied("INSERT INTO matrix_map.dras (title, citation) VALUES ('t','c')")
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = NULL WHERE id = %s", (dra,))

    def test_release_control_ref_is_permanent_even_for_loader(self):
        dra = self.create_controlled_dra()
        self.loader()
        self.expect_denied("UPDATE matrix_map.dras SET release_control_ref = 'OTHER' WHERE id = %s", (dra,))
        self.expect_denied("UPDATE matrix_map.dras SET release_control_ref = NULL WHERE id = %s", (dra,))

    def test_hold_change_requires_loader_or_guarded_publish(self):
        dra = self.create_controlled_dra()
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = NULL WHERE id = %s", (dra,))
        self.cur.execute("SET LOCAL ROLE matrix_map_owner")
        self.cur.execute("SELECT set_config('matrix_map.audited_flip', '1', true)")
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = NULL WHERE id = %s", (dra,))
        self.expect_denied("UPDATE matrix_map.dras SET public = true WHERE id = %s", (dra,))
        self.reset_role()
        self.loader()
        # On an already-controlled DRA the loader may only tighten (re-arm a cleared hold).
        self.expect_denied("UPDATE matrix_map.dras SET release_caveat = 'updated caveat' WHERE id = %s", (dra,))
        self.expect_denied("UPDATE matrix_map.dras SET statistics_mode = 'S1' WHERE id = %s", (dra,))
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = NULL WHERE id = %s", (dra,))
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = 'OTHER' WHERE id = %s", (dra,))

    def test_loader_may_rearm_a_cleared_hold(self):
        dra = self.create_controlled_dra(hold=None)
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = 'AQ-HOLD-2' WHERE id = %s", (dra,))
        self.loader()
        self.cur.execute("UPDATE matrix_map.dras SET consumer_hold_ref = 'AQ-HOLD-2' WHERE id = %s", (dra,))

    def test_conversion_refused_while_active_grants_exist(self):
        self.cur.execute(
            "INSERT INTO matrix_map.private_data_grants (user_id, user_email, dra_id, granted_by,"
            " granted_by_email, rationale) VALUES (%s,'m',%s,%s,'a','r')", (MEMBER, ORD_DRA, ADMIN))
        self.loader()
        self.expect_denied("UPDATE matrix_map.dras SET release_control_ref = 'RC', statistics_mode = 'S3'"
                           " WHERE id = %s", (ORD_DRA,))

    def test_conversion_of_existing_private_dra_always_refused(self):
        self.loader()  # even the loader, on a private DRA with no grants
        self.expect_denied("UPDATE matrix_map.dras SET release_control_ref = 'RC', statistics_mode = 'S3'"
                           " WHERE id = %s", (ORD_DRA,))

    def test_grant_waits_for_dra_being_created_as_controlled(self):
        import threading
        dra = "00000000-0000-0000-0000-00000000d0c2"
        a_conn = REPLICA.connect()
        b_conn = REPLICA.connect()
        outcome = {}
        try:
            with a_conn.cursor() as ac:
                ac.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                ac.execute("INSERT INTO matrix_map.dras (id, title, citation, public, release_control_ref,"
                           " statistics_mode) VALUES (%s,'t','c',false,'RC-NEW','S3')", (dra,))

                def grant():
                    try:
                        with b_conn.cursor() as bc:
                            bc.execute("INSERT INTO matrix_map.private_data_grants (user_id, user_email, dra_id,"
                                       " granted_by, granted_by_email, rationale) VALUES (%s,'m',%s,%s,'a','r')",
                                       (MEMBER, dra, ADMIN))
                        b_conn.commit()
                        outcome["ok"] = True
                    except psycopg2.Error as exc:
                        b_conn.rollback()
                        outcome["err"] = exc.pgcode

                t = threading.Thread(target=grant)
                t.start()
                time.sleep(1.5)
                a_conn.commit()
                t.join(15)
            self.assertEqual(outcome, {"err": "42501"})
        finally:
            a_conn.close()
            b_conn.close()
            w = REPLICA.connect()
            w.autocommit = True
            with w.cursor() as c:
                c.execute("DELETE FROM matrix_map.private_data_grants WHERE dra_id = %s", (dra,))
                # test-only cleanup of committed rows: bypass the no-hard-delete guard (replica superuser)
                c.execute("SET session_replication_role = replica")
                c.execute("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))
                c.execute("RESET session_replication_role")
            w.close()

    def test_control_cannot_be_added_to_public_dra(self):
        self.cur.execute("SELECT set_config('matrix_map.audited_flip', '1', true)")
        self.cur.execute("SET LOCAL ROLE matrix_map_owner")
        self.cur.execute("UPDATE matrix_map.dras SET public = true WHERE id = %s", (ORD_DRA,))
        self.reset_role()
        self.loader()
        self.expect_denied("UPDATE matrix_map.dras SET release_control_ref = 'RC', statistics_mode = 'S3'"
                           " WHERE id = %s", (ORD_DRA,))


class GrantAndAggregateTests(Base):
    def test_admin_grant_refused_on_controlled_but_allowed_on_ordinary(self):
        dra = self.create_controlled_dra()
        self.as_user(ADMIN, "admin@example.invalid")
        sql = ("INSERT INTO matrix_map.private_data_grants (user_id, user_email, dra_id, granted_by,"
               " granted_by_email, rationale) VALUES (%s,'m@example.invalid',%s,%s,'admin@example.invalid','r')")
        self.expect_denied(sql, (MEMBER, dra, ADMIN))
        self.cur.execute(sql, (MEMBER, ORD_DRA, ADMIN))

    def test_grant_refused_even_after_publication_cycle(self):
        dra = self.create_controlled_dra(hold=None)
        self.expect_denied(  # service_role path also refused
            "INSERT INTO matrix_map.private_data_grants (user_id, user_email, dra_id, granted_by,"
            " granted_by_email, rationale) VALUES (%s,'m',%s,%s,'a','r')", (MEMBER, dra, ADMIN))

    def test_revocation_update_is_allowed(self):
        self.cur.execute(
            "INSERT INTO matrix_map.private_data_grants (id, user_id, user_email, dra_id, granted_by,"
            " granted_by_email, rationale) VALUES ('00000000-0000-0000-0000-00000000f001',%s,'m',%s,%s,'a','r')",
            (MEMBER, ORD_DRA, ADMIN))
        self.cur.execute("UPDATE matrix_map.private_data_grants SET revoked_at = now()"
                         " WHERE id = '00000000-0000-0000-0000-00000000f001'")

    def test_controlled_creation_refused_when_aggregate_names_the_id(self):
        dra = str(uuid.uuid4())
        self.cur.execute("INSERT INTO matrix_map.site_aggregate_publications (source_dra_id) VALUES (%s)", (dra,))
        self.loader()
        self.expect_denied(
            "INSERT INTO matrix_map.dras (id, title, citation, public, release_control_ref, statistics_mode)"
            " VALUES (%s,'t','c',false,'RC','S3')", (dra,))

    def test_aggregate_write_as_matrix_map_owner_still_works_for_ordinary_dra(self):
        """The live RPC upsert_site_aggregate_candidate writes as matrix_map_owner (SECURITY DEFINER)."""
        dra = self.create_controlled_dra()
        self.cur.execute("SET LOCAL ROLE matrix_map_owner")
        self.cur.execute("INSERT INTO matrix_map.site_aggregate_publications (source_dra_id) VALUES (%s)", (ORD_DRA,))
        self.cur.execute("UPDATE matrix_map.site_aggregate_publications SET is_published = true WHERE source_dra_id = %s",
                         (ORD_DRA,))
        self.expect_denied("INSERT INTO matrix_map.site_aggregate_publications (source_dra_id) VALUES (%s)", (dra,))
        self.reset_role()

    def test_site_aggregate_refused_for_controlled(self):
        dra = self.create_controlled_dra()
        self.expect_denied("INSERT INTO matrix_map.site_aggregate_publications (source_dra_id) VALUES (%s)", (dra,))
        self.cur.execute("INSERT INTO matrix_map.site_aggregate_publications (source_dra_id) VALUES (%s)", (ORD_DRA,))


class PublicationTests(Base):
    def flip(self, uid: str, dra: str, value: bool, email: str = "admin@example.invalid") -> None:
        self.as_user(uid, email)
        self.cur.execute("SELECT matrix_map.flip_dra_public(%s, %s, %s, 'synthetic reason')", (dra, value, uid))
        self.reset_role()

    def flip_denied(self, uid: str, dra: str, value: bool) -> None:
        self.cur.execute("SAVEPOINT sp")
        self.as_user(uid, "admin@example.invalid")
        with self.assertRaises(psycopg2.Error):
            self.cur.execute("SELECT matrix_map.flip_dra_public(%s, %s, %s, 'r')", (dra, value, uid))
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")

    def register(self, dra: str, publisher: str, content: str | None = None) -> None:
        if content is None:
            self.cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))
            content = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref,"
            " statistics_mode, statistics_authorization_ref, publisher_user_id, content_sha256)"
            " VALUES (%s,'members','AQ-REL-1','S3','AQ-STATS-1',%s,%s)", (dra, publisher, content))

    def test_ordinary_flip_unchanged(self):
        self.flip(ADMIN, ORD_DRA, True)
        self.cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (ORD_DRA,))
        self.assertTrue(self.cur.fetchone()[0])
        self.cur.execute("SELECT reason FROM matrix_map.dra_visibility_audit WHERE dra_id = %s", (ORD_DRA,))
        self.assertEqual(self.cur.fetchone()[0], "synthetic reason")
        self.flip(ADMIN2, ORD_DRA, False)  # matrix_admin may unpublish an ordinary DRA
        self.flip_denied(MEMBER, ORD_DRA, True)

    def test_controlled_publish_requires_registration_publisher_and_hash(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.flip_denied(ADMIN, dra, True)                       # no registration
        self.register(dra, ADMIN2)
        self.flip_denied(ADMIN, dra, True)                       # wrong publisher
        # content drift after registration blocks publication
        self.add_event_and_bound(s, occ="src:OCC-2")
        self.flip_denied(ADMIN2, dra, True)

    def snapshot(self, uid: str) -> str:
        self.as_user(uid)
        self.cur.execute("SELECT matrix_map.fetch_samples_with_hidden_summary(NULL) ->> 'data_snapshot_version'")
        out = self.cur.fetchone()[0]
        self.reset_role()
        return out

    def test_snapshot_moves_with_release_state_without_sample_writes(self):
        # Leg 1a M4 P2-1: publication and soft delete/restore change what the release RPC returns
        # without touching samples.updated_at; the snapshot must still move for the affected callers.
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        adm0, mem0 = self.snapshot(ADMIN), self.snapshot(MEMBER)
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true WHERE id = %s", (dra,))
        adm1 = self.snapshot(ADMIN)
        self.assertNotEqual(adm1, adm0)                        # soft delete moves the admin snapshot
        self.assertEqual(self.snapshot(MEMBER), mem0)          # held: nothing changes for members
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = false WHERE id = %s", (dra,))
        self.assertEqual(self.snapshot(ADMIN), adm0)           # restore moves it back
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.assertNotEqual(self.snapshot(MEMBER), mem0)       # publication moves the member snapshot
        self.assertNotEqual(self.snapshot(ADMIN), adm0)        # hold cleared: admin view changed too

    # --- luna M15 P2 / Leg 1a M22 P2-1: a release-controlled DRA is immutable as a whole row,
    # apart from public, consumer_hold_ref, statistics_mode and the soft-delete fields ----------
    # Columns an ordinary DRA may change too (two-sided: refused on controlled, allowed on ordinary).
    METADATA_CHANGES = (
        ("title", "'Changed title'"),
        ("citation", "'Changed citation'"),
        ("site_id", "'77'"),
        ("bnrrm_doc_id", "4242"),   # NULL -> value: the comparison must be null-safe
        ("agency", "'Changed agency'"),
        ("year", "1999"),
        ("document_url", "'https://example.invalid/swapped'"),
        ("confidentiality_notes", "'changed'"),
        ("created_at", "now() - interval '1 day'"),
    )

    # Live grants on matrix_map.dras (read-only check, 2026-12-09): service_role has UPDATE;
    # matrix_map_owner has SELECT, UPDATE (the identity of the SECURITY DEFINER admin RPCs, i.e.
    # the admin write path); authenticated has SELECT only, so an admin cannot UPDATE dras
    # directly at all (test_admin_direct_dras_update_is_denied_by_privilege).
    WRITE_ROLES = ("service_role", "matrix_map_owner")

    def _as(self, who: str) -> None:
        self.cur.execute(f"SET LOCAL ROLE {who}")

    def _expect_immutable(self, sql: str, params) -> None:
        self.cur.execute("SAVEPOINT sp")
        with self.assertRaises(psycopg2.Error) as ctx:
            self.cur.execute(sql, params)
        self.assertIn("immutable", str(ctx.exception))
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")

    def _assert_metadata_frozen(self, dra: str) -> None:
        for who in self.WRITE_ROLES:
            for col, value in self.METADATA_CHANGES:
                with self.subTest(role=who, column=col):
                    # try/finally: a failing subtest must not leave a role or savepoint behind
                    # (Leg 1a M22 P3-1), so later phases still run.
                    self.cur.execute("SAVEPOINT case_sp")
                    try:
                        self._as(who)
                        sql = f"UPDATE matrix_map.dras SET {col} = {value} WHERE id = %s"
                        self._expect_immutable(sql, (dra,))
                        # The same update by the same role is allowed on an ordinary DRA (two-sided:
                        # the refusal comes from the release-control rule, not from grants or RLS).
                        self.cur.execute(sql + " RETURNING id", (ORD_DRA,))
                        row = self.cur.fetchone()
                        self.assertIsNotNone(row)  # the ordinary DRA row was updated
                        self.assertEqual(str(row[0]), ORD_DRA)
                    finally:
                        self.cur.execute("ROLLBACK TO SAVEPOINT case_sp")
                        self.reset_role()
            # Release-only columns: refused on a controlled DRA for every write role.
            for col, value in (("release_caveat", "'changed caveat'"),
                               ("release_control_ref", "'OTHER-RC'")):
                with self.subTest(role=who, column=col):
                    self.cur.execute("SAVEPOINT case_sp")
                    try:
                        self._as(who)
                        self.expect_denied(f"UPDATE matrix_map.dras SET {col} = {value} WHERE id = %s", (dra,))
                    finally:
                        self.cur.execute("ROLLBACK TO SAVEPOINT case_sp")
                        self.reset_role()

    def test_controlled_metadata_immutable_for_service_role_and_admin_private_and_public(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self._assert_metadata_frozen(dra)                      # private (held)
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)                            # guarded publication still works
        self.cur.execute("SELECT public, consumer_hold_ref FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertEqual(self.cur.fetchone(), (True, None))
        self._assert_metadata_frozen(dra)                      # public
        # Unpublication and the soft-delete rollback path still work on a controlled DRA, with all
        # three deletion fields.
        self.flip(ADMIN, dra, False)
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true, deleted_at = now(), deleted_by = %s"
                         " WHERE id = %s", (ADMIN, dra))
        self.cur.execute("SELECT public, is_deleted, deleted_by IS NOT NULL FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertEqual(self.cur.fetchone(), (False, True, True))
        # A restore is allowed, but republication still needs the reviewed lifecycle: the consumed
        # registration cannot be reused, and a new one must match the current content hash.
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = false, deleted_at = NULL, deleted_by = NULL"
                         " WHERE id = %s", (dra,))
        # Refused for the right reason: the earlier registration was consumed (Leg 1a M23 P3-2).
        self.cur.execute("SAVEPOINT sp")
        self.as_user(ADMIN, "admin@example.invalid")
        with self.assertRaises(psycopg2.Error) as ctx:
            self.cur.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'r')", (dra, ADMIN))
        self.assertIn("no registered member release", str(ctx.exception))
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertTrue(self.cur.fetchone()[0])

    def test_published_controlled_dra_soft_delete_or_restore_refused_until_unpublished(self):
        # Leg 1a M23 P2-1: a published controlled DRA cannot be soft-deleted, restored or have its
        # deletion fields edited; unpublish through flip_dra_public first. Ordinary DRAs unaffected.
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.flip(ADMIN, ORD_DRA, True)                      # an ordinary DRA, also public
        changes = (("is_deleted", "true"), ("deleted_at", "now()"), ("deleted_by", f"'{ADMIN}'"))
        for who in self.WRITE_ROLES:
            for col, value in changes:
                with self.subTest(role=who, column=col):
                    self.cur.execute("SAVEPOINT case_sp")
                    try:
                        self._as(who)
                        sql = f"UPDATE matrix_map.dras SET {col} = {value} WHERE id = %s"
                        self.cur.execute("SAVEPOINT sp")
                        with self.assertRaises(psycopg2.Error) as ctx:
                            self.cur.execute(sql, (dra,))
                        self.assertIn("unpublish it through flip_dra_public", str(ctx.exception))
                        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
                        self.cur.execute(sql + " RETURNING id", (ORD_DRA,))   # ordinary: allowed
                        self.assertEqual(str(self.cur.fetchone()[0]), ORD_DRA)
                    finally:
                        self.cur.execute("ROLLBACK TO SAVEPOINT case_sp")
                        self.reset_role()
        # After unpublication the held DRA may be soft-deleted again (rollback path).
        self.flip(ADMIN, dra, False)
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true WHERE id = %s", (dra,))

    def test_controlled_dra_id_is_frozen_and_identical_rewrites_pass_for_write_roles(self):
        dra = self.create_controlled_dra()
        for who in self.WRITE_ROLES:
            with self.subTest(role=who):
                self.cur.execute("SAVEPOINT case_sp")
                try:
                    self._as(who)
                    self._expect_immutable("UPDATE matrix_map.dras SET id = gen_random_uuid() WHERE id = %s", (dra,))
                    # Rewriting every frozen column with its current value is not a change.
                    self.cur.execute(
                        "UPDATE matrix_map.dras SET title = title, citation = citation, site_id = site_id,"
                        " bnrrm_doc_id = bnrrm_doc_id, agency = agency, year = year, document_url = document_url,"
                        " confidentiality_notes = confidentiality_notes, created_at = created_at,"
                        " release_caveat = release_caveat, release_control_ref = release_control_ref"
                        " WHERE id = %s RETURNING id", (dra,))
                    self.assertEqual(str(self.cur.fetchone()[0]), dra)
                finally:
                    self.cur.execute("ROLLBACK TO SAVEPOINT case_sp")
                    self.reset_role()

    # --- luna M16 P2: a soft delete voids open registrations; a restore needs a new one ---------
    def _open_registrations(self, dra: str) -> int:
        self.cur.execute("SELECT count(*) FROM matrix_map.dra_release_registrations"
                         " WHERE dra_id = %s AND consumed_at IS NULL AND voided_at IS NULL", (dra,))
        return self.cur.fetchone()[0]

    def test_soft_delete_voids_open_registration_atomically_and_restore_needs_a_new_one(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.register(dra, ADMIN)
        self.cur.execute("SELECT content_sha256 FROM matrix_map.dra_release_registrations WHERE dra_id = %s", (dra,))
        registered_hash = self.cur.fetchone()[0]
        self.assertEqual(self._open_registrations(dra), 1)
        # Atomic: a rolled-back soft delete leaves the registration open and the DRA live.
        self.cur.execute("SAVEPOINT atomic")
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true WHERE id = %s", (dra,))
        self.assertEqual(self._open_registrations(dra), 0)
        self.cur.execute("ROLLBACK TO SAVEPOINT atomic")
        self.assertEqual(self._open_registrations(dra), 1)
        self.cur.execute("SELECT is_deleted FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertFalse(self.cur.fetchone()[0])
        # A soft delete by service_role (no privilege on registrations) still voids, via the
        # definer trigger, with the fixed audited reason.
        self.cur.execute("SET LOCAL ROLE service_role")
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true WHERE id = %s", (dra,))
        self.reset_role()
        self.cur.execute("SELECT voided_by_role, void_reason FROM matrix_map.dra_release_registrations"
                         " WHERE dra_id = %s", (dra,))
        self.assertEqual(self.cur.fetchone(), ("matrix_map_owner", "DRA soft-deleted: registration voided"))
        # Restore to byte-identical content: the hash matches the old registration, yet it cannot publish.
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = false WHERE id = %s", (dra,))
        self.cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))
        self.assertEqual(self.cur.fetchone()[0], registered_hash)
        self.cur.execute("SAVEPOINT sp")
        self.as_user(ADMIN, "admin@example.invalid")
        with self.assertRaises(psycopg2.Error) as ctx:
            self.cur.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'r')", (dra, ADMIN))
        self.assertIn("no registered member release", str(ctx.exception))
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
        self.reset_role()
        # A new registration publishes.
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertTrue(self.cur.fetchone()[0])

    # --- final sol P1-a: re-arming the hold voids open registrations; a new one is required ------
    def test_hold_rearm_voids_open_registration_atomically_and_needs_a_new_one(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)                      # published: hold cleared, registration consumed
        self.flip(ADMIN, dra, False)                     # unpublished: hold stays NULL
        self.register(dra, ADMIN)                        # an open republication registration
        self.assertEqual(self._open_registrations(dra), 1)
        # Atomic: a rolled-back re-arm leaves the registration open and the hold NULL.
        self.cur.execute("SAVEPOINT atomic")
        self.loader()
        self.cur.execute("UPDATE matrix_map.dras SET consumer_hold_ref = 'AQ-HOLD-2' WHERE id = %s", (dra,))
        self.assertEqual(self._open_registrations(dra), 0)
        self.cur.execute("ROLLBACK TO SAVEPOINT atomic")
        self.assertEqual(self._open_registrations(dra), 1)
        self.cur.execute("SELECT consumer_hold_ref FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertIsNone(self.cur.fetchone()[0])
        # The re-arm voids it with the fixed audited reason.
        self.loader()
        self.cur.execute("UPDATE matrix_map.dras SET consumer_hold_ref = 'AQ-HOLD-2' WHERE id = %s", (dra,))
        self.cur.execute("SELECT voided_by_role, void_reason FROM matrix_map.dra_release_registrations"
                         " WHERE dra_id = %s AND voided_at IS NOT NULL", (dra,))
        self.assertEqual(self.cur.fetchone(), ("matrix_map_owner", "DRA hold re-armed: registration voided"))
        # The old registration cannot publish (and so cannot clear the new hold).
        self.cur.execute("SAVEPOINT sp")
        self.as_user(ADMIN, "admin@example.invalid")
        with self.assertRaises(psycopg2.Error) as ctx:
            self.cur.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'r')", (dra, ADMIN))
        self.assertIn("no registered member release", str(ctx.exception))
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
        self.reset_role()
        self.cur.execute("SELECT public, consumer_hold_ref FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertEqual(self.cur.fetchone(), (False, "AQ-HOLD-2"))
        # A new registration publishes.
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.cur.execute("SELECT public, consumer_hold_ref FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertEqual(self.cur.fetchone(), (True, None))
        # Ordinary DRAs are unaffected.
        self.cur.execute("UPDATE matrix_map.dras SET title = 'Ordinary title' WHERE id = %s RETURNING id", (ORD_DRA,))
        self.assertEqual(str(self.cur.fetchone()[0]), ORD_DRA)

    def test_registration_racing_a_hold_rearm_cannot_survive_it(self):
        import threading
        dra = "00000000-0000-0000-0000-00000000d0c3"
        w = REPLICA.connect()
        w.autocommit = True
        with w.cursor() as c:  # a committed, unpublished, unheld controlled DRA
            c.execute("SELECT set_config('matrix_map.release_control_write', 'loader', false)")
            c.execute("INSERT INTO matrix_map.dras (id, title, citation, public, release_control_ref,"
                      " consumer_hold_ref, statistics_mode, release_caveat) VALUES"
                      " (%s,'t','c',false,'RC-RACE',NULL,'S3','Basis, method and fraction not established.')", (dra,))
        w.close()
        a_conn = REPLICA.connect()
        b_conn = REPLICA.connect()
        outcome = {}
        try:
            with a_conn.cursor() as ac:   # registration inserted, NOT yet committed
                ac.execute(
                    "INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref,"
                    " statistics_mode, statistics_authorization_ref, publisher_user_id, content_sha256)"
                    " VALUES (%s,'members','AQ-REL-R','S3','AQ-STATS-R',%s,%s)", (dra, ADMIN, "0" * 64))

                def rearm():
                    try:
                        with b_conn.cursor() as bc:
                            bc.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                            bc.execute("UPDATE matrix_map.dras SET consumer_hold_ref = 'H-RACE' WHERE id = %s", (dra,))
                        b_conn.commit()
                        outcome["ok"] = True
                    except psycopg2.Error as exc:
                        b_conn.rollback()
                        outcome["err"] = exc.pgcode

                t = threading.Thread(target=rearm)
                t.start()
                time.sleep(1.5)
                self.assertNotIn("ok", outcome)  # the re-arm waits for the in-flight registration
                a_conn.commit()
                t.join(15)
            self.assertEqual(outcome, {"ok": True})
            r = REPLICA.connect()
            with r.cursor() as c:
                c.execute("SELECT count(*) FROM matrix_map.dra_release_registrations"
                          " WHERE dra_id = %s AND consumed_at IS NULL AND voided_at IS NULL", (dra,))
                self.assertEqual(c.fetchone()[0], 0)  # the raced registration did not survive
            r.close()
        finally:
            a_conn.close()
            b_conn.close()
            w = REPLICA.connect()
            w.autocommit = True
            with w.cursor() as c:
                # test-only cleanup of committed rows: bypass the append-only / no-hard-delete guards
                c.execute("SET session_replication_role = replica")
                c.execute("DELETE FROM matrix_map.dra_release_registrations WHERE dra_id = %s", (dra,))
                c.execute("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))
                c.execute("RESET session_replication_role")
            w.close()

    def test_ordinary_dra_soft_delete_unaffected(self):
        self.cur.execute("UPDATE matrix_map.dras SET is_deleted = true WHERE id = %s RETURNING id", (ORD_DRA,))
        self.assertEqual(str(self.cur.fetchone()[0]), ORD_DRA)

    def test_void_marker_alone_cannot_void_a_live_drAs_registration(self):
        # The automatic-void branch also requires the DRA to really be soft-deleted.
        dra = self.create_controlled_dra()
        self.register(dra, ADMIN, content="0" * 64)
        self.cur.execute("SET LOCAL ROLE matrix_map_owner")
        self.cur.execute("SELECT set_config('matrix_map.release_soft_delete_void', %s, true)", (dra,))
        self.expect_denied(
            "UPDATE matrix_map.dra_release_registrations SET voided_at = now(), voided_by_role = 'matrix_map_owner',"
            " void_reason = 'DRA soft-deleted: registration voided' WHERE dra_id = %s", (dra,))
        self.reset_role()
        self.assertEqual(self._open_registrations(dra), 1)

    def test_admin_direct_dras_update_is_denied_by_privilege(self):
        # Matches live: authenticated (admins included) holds SELECT only on dras; the admin write
        # path is the matrix_map_owner SECURITY DEFINER RPCs covered above.
        dra = self.create_controlled_dra()
        for target in (dra, ORD_DRA):
            self.as_user(ADMIN, "admin@example.invalid")
            self.cur.execute("SAVEPOINT sp")
            with self.assertRaises(psycopg2.Error) as ctx:
                self.cur.execute("UPDATE matrix_map.dras SET title = 'x' WHERE id = %s", (target,))
            self.assertIn("permission denied", str(ctx.exception))
            self.cur.execute("ROLLBACK TO SAVEPOINT sp")
            self.reset_role()

    def test_controlled_metadata_unchanged_values_are_not_a_change(self):
        # Rewriting the same values (e.g. a whole-row upsert) is allowed: only an actual change is refused.
        dra = self.create_controlled_dra()
        self.cur.execute("UPDATE matrix_map.dras SET title = title, citation = citation, site_id = site_id,"
                         " bnrrm_doc_id = bnrrm_doc_id WHERE id = %s", (dra,))

    def test_controlled_publish_happy_path_and_republish_needs_new_registration(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.cur.execute("SELECT public, consumer_hold_ref, statistics_mode FROM matrix_map.dras WHERE id = %s",
                         (dra,))
        self.assertEqual(self.cur.fetchone(), (True, None, "S3"))
        self.cur.execute("SELECT consumed_by::text FROM matrix_map.dra_release_registrations WHERE dra_id = %s",
                         (dra,))
        self.assertEqual(self.cur.fetchone()[0], ADMIN)
        self.cur.execute("SELECT reason FROM matrix_map.dra_visibility_audit WHERE dra_id = %s", (dra,))
        self.assertIn("release registration", self.cur.fetchone()[0])
        self.flip(ADMIN, dra, False)                              # unpublish allowed
        self.cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertFalse(self.cur.fetchone()[0])
        self.flip_denied(ADMIN, dra, True)                        # registration already consumed

    def test_content_hash_independent_of_session_timezone(self):
        dra = self.create_controlled_dra()
        # deleted_at is a timestamptz inside the hashed DRA row: makes the test discriminating.
        self.cur.execute("UPDATE matrix_map.dras SET deleted_at = '2026-01-01 12:00:00+00' WHERE id = %s", (dra,))
        self.cur.execute("SET LOCAL TimeZone = 'UTC'")
        self.cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))
        a = self.cur.fetchone()[0]
        self.cur.execute("SET LOCAL TimeZone = 'America/Vancouver'")
        self.cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))
        self.assertEqual(a, self.cur.fetchone()[0])

    def test_hold_cannot_be_rearmed_on_public_dra(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.loader()
        self.expect_denied("UPDATE matrix_map.dras SET consumer_hold_ref = 'AQ-HOLD-2' WHERE id = %s", (dra,))
        self.cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
        self.flip(ADMIN, dra, False)
        self.loader()
        self.cur.execute("UPDATE matrix_map.dras SET consumer_hold_ref = 'AQ-HOLD-2' WHERE id = %s", (dra,))

    def test_content_writes_need_loader_and_private_dra(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        ev = self.add_event_and_bound(s)
        self.cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
        # postgres without the loader setting, and service_role, are refused on every child table
        self.expect_denied("UPDATE matrix_map.measurements SET value = 9 WHERE sample_event_id = %s", (ev,))
        self.expect_denied("UPDATE matrix_map.sample_events SET depth_min_m = 1 WHERE id = %s", (ev,))
        self.expect_denied("UPDATE matrix_map.samples SET display_name = 'x' WHERE id = %s", (s,))
        self.expect_denied("DELETE FROM matrix_map.measurements WHERE sample_event_id = %s", (ev,))
        self.cur.execute("SET LOCAL ROLE service_role")
        self.expect_denied("UPDATE matrix_map.measurements SET value = 9 WHERE sample_event_id = %s", (ev,))
        self.reset_role()
        # moving an ordinary sample INTO a controlled DRA is refused too
        self.expect_denied("UPDATE matrix_map.samples SET source_dra_id = %s"
                           " WHERE id = '00000000-0000-0000-0000-00000000a001'", (dra,))
        # ordinary DRA content is unaffected
        self.cur.execute("UPDATE matrix_map.samples SET display_name = 'Located One b'"
                         " WHERE id = '00000000-0000-0000-0000-00000000a001'")
        # after publication even the loader is refused
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.loader()
        self.expect_denied("UPDATE matrix_map.measurements SET value = 9 WHERE sample_event_id = %s", (ev,))

    def test_content_write_waits_for_publication_lock(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.conn.commit()
        holder = REPLICA.connect()
        try:
            with holder.cursor() as h:
                h.execute("SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s, 0))", (dra,))
                self.cur.execute("SET lock_timeout = '1s'")
                self.loader()
                self.expect_denied("UPDATE matrix_map.samples SET display_name = 'y' WHERE id = %s", (s,))
            holder.rollback()
        finally:
            holder.close()
            self.cur.execute("RESET lock_timeout")
            self.loader()
            self.cur.execute("DELETE FROM matrix_map.samples WHERE id = %s", (s,))
            # test-only cleanup of committed rows: bypass the no-hard-delete guard (replica superuser)
            self.cur.execute("SET session_replication_role = replica")
            self.cur.execute("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))
            self.cur.execute("RESET session_replication_role")
            self.cur.execute("SELECT set_config('matrix_map.release_control_write', '', false)")
            self.conn.commit()

    def test_referenced_substance_write_waits_for_publication_lock(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)            # references synthetic_a
        self.cur.execute("SELECT set_config('matrix_map.release_control_write', '', true)")
        self.cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES ('unrefd_z', 'Z')")
        self.conn.commit()
        holder = REPLICA.connect()
        try:
            with holder.cursor() as h:
                h.execute("SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s, 0))", (dra,))
                self.cur.execute("SET lock_timeout = '1s'")
                self.expect_denied("UPDATE matrix_map.substances SET display_name = 'A changed'"
                                   " WHERE key = 'synthetic_a'")
                self.cur.execute("UPDATE matrix_map.substances SET display_name = 'Z2' WHERE key = 'unrefd_z'")
            holder.rollback()
        finally:
            holder.close()
            self.conn.rollback()
            self.cur.execute("RESET lock_timeout")
            self.loader()
            self.cur.execute("DELETE FROM matrix_map.samples WHERE id = %s", (s,))
            # test-only cleanup of committed rows: bypass the no-hard-delete guard (replica superuser)
            self.cur.execute("SET session_replication_role = replica")
            self.cur.execute("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))
            self.cur.execute("RESET session_replication_role")
            self.cur.execute("DELETE FROM matrix_map.substances WHERE key = 'unrefd_z'")
            self.conn.commit()

    def test_publication_with_s1_registration_keeps_hash_valid(self):
        dra = self.create_controlled_dra(mode="S3")
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.cur.execute("SELECT matrix_map.dra_release_content_sha256(%s)", (dra,))
        content = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO matrix_map.dra_release_registrations (dra_id, audience, disposition_ref,"
            " statistics_mode, statistics_authorization_ref, publisher_user_id, content_sha256)"
            " VALUES (%s,'members','AQ-REL-1','S1','AQ-STATS-1',%s,%s)", (dra, ADMIN, content))
        self.flip(ADMIN, dra, True)
        self.cur.execute("SELECT statistics_mode, matrix_map.dra_release_content_sha256(id) FROM matrix_map.dras"
                         " WHERE id = %s", (dra,))
        self.assertEqual(self.cur.fetchone(), ("S1", content))

    def test_flip_cannot_publish_a_dra_still_being_created(self):
        """Release control exists only from creation; a flip racing an uncommitted controlled DRA
        must not publish it (conversion of an existing DRA is refused outright)."""
        import threading
        dra = "00000000-0000-0000-0000-00000000d0c1"
        a_conn = REPLICA.connect()
        b_conn = REPLICA.connect()
        outcome = {}
        try:
            with a_conn.cursor() as ac:
                ac.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
                ac.execute("INSERT INTO matrix_map.dras (id, title, citation, public, release_control_ref,"
                           " statistics_mode) VALUES (%s,'t','c',false,'RC-RACE','S3')", (dra,))

                def flip():
                    try:
                        with b_conn.cursor() as bc:
                            bc.execute("SET ROLE authenticated")
                            bc.execute("SELECT set_config('request.jwt.claims', %s, false)",
                                       (json.dumps({"sub": ADMIN, "email": "a@example.invalid"}),))
                            bc.execute("SELECT matrix_map.flip_dra_public(%s, true, %s, 'race')", (dra, ADMIN))
                        b_conn.commit()
                        outcome["ok"] = True
                    except psycopg2.Error as exc:
                        b_conn.rollback()
                        outcome["err"] = exc.pgcode

                t = threading.Thread(target=flip)
                t.start()
                time.sleep(1.5)
                a_conn.commit()
                t.join(15)
            self.assertNotIn("ok", outcome)
            w = REPLICA.connect()
            with w.cursor() as c:
                c.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (dra,))
                self.assertFalse(c.fetchone()[0])
            w.close()
        finally:
            a_conn.close()
            b_conn.close()
            w = REPLICA.connect()
            w.autocommit = True
            with w.cursor() as c:
                # test-only cleanup of committed rows: bypass the no-hard-delete guard (replica superuser)
                c.execute("SET session_replication_role = replica")
                c.execute("DELETE FROM matrix_map.dras WHERE id = %s", (dra,))
                c.execute("RESET session_replication_role")
            w.close()

    def test_stale_registration_can_be_voided_once_and_replaced(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        self.register(dra, ADMIN2)                               # wrong publisher registered
        self.flip_denied(ADMIN, dra, True)
        # replacement blocked while the stale one is open
        self.cur.execute("SAVEPOINT r1")
        with self.assertRaises(psycopg2.Error):
            self.register(dra, ADMIN)
        self.cur.execute("ROLLBACK TO SAVEPOINT r1")
        # matrix_map_owner cannot void; postgres (reviewed owner write) can, once
        self.cur.execute("SET LOCAL ROLE matrix_map_owner")
        self.expect_denied("UPDATE matrix_map.dra_release_registrations SET voided_at = now(),"
                           " voided_by_role = 'postgres', void_reason = 'x' WHERE dra_id = %s", (dra,))
        self.reset_role()
        self.expect_denied("UPDATE matrix_map.dra_release_registrations SET voided_at = now(),"
                           " voided_by_role = 'postgres', void_reason = 'x', publisher_user_id = %s"
                           " WHERE dra_id = %s", (ADMIN, dra))   # may not change anything else
        self.cur.execute("UPDATE matrix_map.dra_release_registrations SET voided_at = now(),"
                         " voided_by_role = 'postgres', void_reason = 'wrong publisher' WHERE dra_id = %s", (dra,))
        self.expect_denied("UPDATE matrix_map.dra_release_registrations SET void_reason = 'again'"
                           " WHERE dra_id = %s", (dra,))         # voided is final
        self.flip_denied(ADMIN2, dra, True)                       # voided registration never publishes
        self.register(dra, ADMIN)
        self.flip(ADMIN, dra, True)
        self.cur.execute("SELECT public FROM matrix_map.dras WHERE id = %s", (dra,))
        self.assertTrue(self.cur.fetchone()[0])

    def test_registration_rows_are_immutable(self):
        dra = self.create_controlled_dra()
        self.register(dra, ADMIN)
        self.expect_denied("UPDATE matrix_map.dra_release_registrations SET publisher_user_id = %s"
                           " WHERE dra_id = %s", (ADMIN2, dra))
        self.expect_denied("DELETE FROM matrix_map.dra_release_registrations WHERE dra_id = %s", (dra,))
        self.as_user(ADMIN)
        self.expect_denied("SELECT * FROM matrix_map.dra_release_registrations")


class ReadRpcTests(Base):
    def call(self, uid: str, sql: str, params=()):
        self.as_user(uid)
        self.cur.execute(sql, params)
        out = self.cur.fetchone()[0]
        self.reset_role()
        return out

    def test_unlocated_visibility_and_existing_rpcs(self):
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        admin = self.call(ADMIN2, "SELECT matrix_map.fetch_unlocated_samples()")
        self.assertEqual(admin["total_unlocated"], 1)
        row = admin["unlocated_samples"][0]
        self.assertIsNone(row["geometry"])
        self.assertIsNone(row["coordinate_quality_tier"])
        self.assertEqual(row["coordinate_state"], "unlocated")
        member = self.call(MEMBER, "SELECT matrix_map.fetch_unlocated_samples()")
        self.assertEqual(member["total_unlocated"], 0)
        # existing samples RPC: unlocated never in visible_samples; member hidden counts include it
        adm_samples = self.call(ADMIN, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
        self.assertNotIn(s, [r["id"] for r in adm_samples["visible_samples"]])
        mem_samples = self.call(MEMBER, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
        # Aquatic response: held (release-controlled) DRAs are suppressed from the member hidden summary,
        # while ordinary private DRAs are still counted exactly as before.
        self.assertNotIn(dra, mem_samples["hidden_dra_ids"])
        if globals().get("_group4a_installed", False):
            # run_s8_replica_suite --after-group4a: the ordinary located sample has no measurement and no source
            # position, so the group 4a RPC excludes it from the member hidden summary (MEMBER-HIDDEN-COUNT=EXCLUDE-EMPTY).
            self.assertNotIn(ORD_DRA, mem_samples["hidden_dra_ids"])
            self.assertEqual(mem_samples["hidden_sample_count"], 0)
            self.assertEqual(mem_samples["hidden_dra_count"], 0)
        else:
            self.assertIn(ORD_DRA, mem_samples["hidden_dra_ids"])
            self.assertEqual(mem_samples["hidden_sample_count"], 1)   # the ordinary located sample only
            self.assertEqual(mem_samples["hidden_dra_count"], 1)
        self.assertEqual(adm_samples["hidden_sample_count"], 0)
        self.assertEqual(adm_samples["hidden_dra_ids"], [])
        # existing measurements RPC returns the S8 bound for admin with a null tier
        rows = self.call(ADMIN, "SELECT matrix_map.fetch_measurements_for_samples(%s::uuid[])", ([s],))
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["coordinate_quality_tier"])
        self.assertTrue(rows[0]["censored"])
        self.assertEqual(rows[0]["qualifier"], "<")
        self.assertEqual(self.call(MEMBER, "SELECT matrix_map.fetch_measurements_for_samples(%s::uuid[])",
                                   ([s],)), [])

    def test_pre_s8_zero_area_probe_proves_absence_and_post_s8_carries_marker(self):
        # The export route's snapshotProvesPreS8: zero-area probe, version present and marker-free.
        for uid in (ADMIN, MEMBER):
            pre = PRE_S8_SNAPSHOTS.get(uid)
            self.assertIsInstance(pre, str)
            self.assertNotIn("|rc:", pre)
            self.as_user(uid)
            self.cur.execute("SELECT matrix_map.fetch_samples_with_hidden_summary("
                             "'{\"min_lng\":0,\"min_lat\":0,\"max_lng\":0,\"max_lat\":0}'::jsonb)"
                             " ->> 'data_snapshot_version'")
            post = self.cur.fetchone()[0]
            self.reset_role()
            self.assertIn("|rc:", post)

    def test_member_snapshot_version_ignores_held_cohort(self):
        # sol final P2: the member data_snapshot_version must not reveal when a held cohort changed.
        mem_before = self.call(MEMBER, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
        dra = self.create_controlled_dra()
        self.add_unlocated_sample(dra)
        mem_after = self.call(MEMBER, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
        adm_after = self.call(ADMIN, "SELECT matrix_map.fetch_samples_with_hidden_summary(NULL)")
        self.assertEqual(mem_after["data_snapshot_version"], mem_before["data_snapshot_version"])
        self.assertNotEqual(adm_after["data_snapshot_version"], mem_after["data_snapshot_version"])
        self.cur.execute("SELECT max(updated_at)::text FROM matrix_map.samples")
        adm_ts, adm_rc = adm_after["data_snapshot_version"].split("|rc:")
        self.assertEqual(adm_ts, self.cur.fetchone()[0])  # admin timestamp part: verbatim
        self.assertEqual(len(adm_rc), 32)

    def test_measurements_with_release_state_matches_both_rpcs(self):
        # Leg 1a M6 P2-1: rows and their release map come from one call (one snapshot).
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        self.add_event_and_bound(s)
        for uid in (ADMIN, ADMIN2, MEMBER):
            both = self.call(uid, "SELECT matrix_map.fetch_measurements_with_release_state(%s::uuid[])", ([s],))
            self.assertEqual(both["rows"], self.call(
                uid, "SELECT matrix_map.fetch_measurements_for_samples(%s::uuid[])", ([s],)))
            self.assertEqual(both["release_controlled_dras"], self.call(
                uid, "SELECT matrix_map.fetch_release_controlled_dras()"))
        member = self.call(MEMBER, "SELECT matrix_map.fetch_measurements_with_release_state(%s::uuid[])", ([s],))
        self.assertEqual(member, {"rows": [], "release_controlled_dras": []})
        self.cur.execute("SAVEPOINT sp")
        self.cur.execute("SET LOCAL ROLE anon")
        with self.assertRaises(psycopg2.Error):
            self.cur.execute("SELECT matrix_map.fetch_measurements_with_release_state(%s::uuid[])", ([s],))
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
        self.cur.execute("SELECT p.provolatile, p.prosecdef FROM pg_proc p WHERE p.proname = ANY("
                         "ARRAY['fetch_measurements_with_release_state','fetch_measurements_for_samples',"
                         "'fetch_release_controlled_dras'])")
        self.assertEqual({r[0] for r in self.cur.fetchall()}, {"s"})  # all STABLE: one snapshot

    def test_member_direct_table_reads_never_see_held_rows(self):
        # luna M6b claim (disputed with live pg_policy evidence): base-table RLS on samples,
        # sample_events and measurements (transcribed from live) hides held rows from members.
        dra = self.create_controlled_dra()
        s = self.add_unlocated_sample(dra)
        ev = self.add_event_and_bound(s)
        q = ("SELECT (SELECT count(*) FROM matrix_map.samples WHERE id = %(s)s),"
             " (SELECT count(*) FROM matrix_map.sample_events WHERE id = %(e)s),"
             " (SELECT count(*) FROM matrix_map.measurements WHERE sample_event_id = %(e)s),"
             " (SELECT count(*) FROM matrix_map.dras WHERE id = %(d)s)")
        args = {"s": s, "e": ev, "d": dra}
        self.as_user(MEMBER)
        self.cur.execute(q, args)
        self.assertEqual(self.cur.fetchone(), (0, 0, 0, 0))
        self.reset_role()
        self.as_user(ADMIN2)
        self.cur.execute(q, args)
        self.assertEqual(self.cur.fetchone(), (1, 1, 1, 1))
        self.reset_role()

    def test_release_controlled_dras_rpc(self):
        dra = self.create_controlled_dra()
        admin = self.call(ADMIN, "SELECT matrix_map.fetch_release_controlled_dras()")
        self.assertEqual(admin, [{"dra_id": dra, "statistics_mode": "S3", "on_hold": True,
                                  "release_caveat": "Basis, method and fraction not established in retained S8 evidence."}])
        self.assertEqual(self.call(MEMBER, "SELECT matrix_map.fetch_release_controlled_dras()"), [])

    def test_anon_and_unallowlisted_refused(self):
        self.cur.execute("SAVEPOINT sp")
        self.as_user(str(uuid.UUID(int=99)))
        with self.assertRaises(psycopg2.Error):
            self.cur.execute("SELECT matrix_map.fetch_unlocated_samples()")
        self.cur.execute("ROLLBACK TO SAVEPOINT sp")
        self.cur.execute("SAVEPOINT sp2")
        self.cur.execute("SET LOCAL ROLE anon")
        with self.assertRaises(psycopg2.Error):
            self.cur.execute("SELECT matrix_map.fetch_release_controlled_dras()")
        self.cur.execute("ROLLBACK TO SAVEPOINT sp2")


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if result.wasSuccessful() else 1)
