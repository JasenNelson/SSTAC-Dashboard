"""Unit tests (no Docker, no database) for the S8 replica harness's container + volume custody.

A small in-memory fake of the docker CLI models what matters for the leak: `docker run` of this image creates a
PGDATA volume (anonymous unless a named volume is mounted there), `docker rm -f` without -v leaves an anonymous
volume behind, and labels are queryable. The tests check that every run, whether it completes, fails or hits the
watchdog, ends with no container and no volume of that run.

Usage:  <venv python> -I -B scripts/matrix-map/s8/replica/test_replica_custody.py
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest
import uuid
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import test_release_control_replica as rep  # noqa: E402

DATA_DIR = "/var/lib/postgresql/data"


class FakeDocker:
    """Containers: name -> {labels, volume, anonymous}. Volumes: name -> labels."""

    def __init__(self, fail_on: str | None = None, sticky_volume: bool = False) -> None:
        self.containers: dict[str, dict] = {}
        self.volumes: dict[str, dict[str, str]] = {}
        self.calls: list[list[str]] = []
        self.fail_on = fail_on
        self.sticky_volume = sticky_volume
        self.on_run_created = None  # optional hook called right after `docker run` created its container
        self.run_times_out = False
        self.late_unlabelled_volume: str | None = None
        self.inspect_fails = False
        self.timeouts: list[float | None] = []

    @staticmethod
    def _labels(args: list[str]) -> dict[str, str]:
        out = {}
        for i, x in enumerate(args):
            if x == "--label":
                k, _, v = args[i + 1].partition("=")
                out[k] = v
        return out

    @staticmethod
    def _filter_match(labels: dict[str, str], args: list[str]) -> bool:
        if "--filter" not in args:
            return True
        k, _, v = args[args.index("--filter") + 1].removeprefix("label=").partition("=")
        return labels.get(k) == v

    def _do_run(self, a: list[str]) -> str:
        name = a[a.index("--name") + 1]
        mount = next((a[i + 1] for i, x in enumerate(a) if x == "--mount"), "")
        parts = dict(p.split("=", 1) for p in mount.split(",") if "=" in p)
        if f"{DATA_DIR}:rw" in a:  # --tmpfs PGDATA: no volume at all
            vol, anonymous = None, False
        elif parts.get("target") == DATA_DIR:
            vol, anonymous = parts["source"], False
        else:  # image VOLUME declaration -> anonymous volume
            vol, anonymous = uuid.uuid4().hex + uuid.uuid4().hex, True
            self.volumes[vol] = {"com.docker.volume.anonymous": ""}
        self.containers[name] = {"labels": self._labels(a), "volume": vol, "anonymous": anonymous}
        if self.on_run_created:
            self.on_run_created()
        return name + "\n"

    def __call__(self, *args: str, check: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess:
        a = list(args)
        self.calls.append(a)
        self.timeouts.append(timeout)
        rc, out, err = 0, "", ""
        if self.run_times_out and a[0] == "run":
            self.run_times_out = False
            self._do_run(a)  # the daemon completes the create after the CLI call timed out
            if self.late_unlabelled_volume:
                self.volumes[self.late_unlabelled_volume] = {}
            raise subprocess.TimeoutExpired(["docker", *a], timeout or 0)
        if self.fail_on and (a[0] == self.fail_on or " ".join(a[:2]) == self.fail_on):
            rc = 1
        elif a[0] == "run" and a[a.index("--name") + 1] in self.containers:
            rc = 125  # name conflict: docker creates nothing
        elif a[:2] == ["volume", "create"]:
            self.volumes[a[-1]] = self._labels(a)
        elif a[0] == "run":
            out = self._do_run(a)
        elif a[0] == "port":
            out = "127.0.0.1:55432\n"
        elif a[0] == "stop":  # every replica container runs with --rm, so stopping removes it
            for n in a[1:]:
                c = self.containers.pop(n, None)
                if c and c["anonymous"]:
                    self.volumes.pop(c["volume"], None)
        elif a[:2] == ["image", "inspect"] or a[0] == "pull":
            pass
        elif a[0] == "inspect":
            c = self.containers.get(a[-1])
            out = "[]" if c is None or c["volume"] is None else '[{"Type": "volume"}]'

        elif a[0] == "rm":
            names = [x for x in a[1:] if not x.startswith("-")]
            for n in names:
                c = self.containers.pop(n, None)
                if c and c["anonymous"] and "-v" in a:
                    self.volumes.pop(c["volume"], None)
        elif a[:2] == ["volume", "rm"]:
            v = a[2]
            in_use = any(c["volume"] == v for c in self.containers.values())
            if v not in self.volumes or in_use or self.sticky_volume:
                rc = 1
            else:
                del self.volumes[v]
        elif a[:2] == ["volume", "inspect"]:
            name = a[-1]
            if self.inspect_fails:
                rc, err = 1, "Cannot connect to the Docker daemon"
            elif name in self.volumes:
                out = json.dumps(self.volumes[name] or None) if "-f" in a else "[]"
            else:
                rc, err = 1, f"Error response from daemon: get {name}: no such volume"
        elif a[:2] == ["volume", "ls"]:
            out = "\n".join(v for v, lab in self.volumes.items() if self._filter_match(lab, a))
        elif a[:2] == ["ps", "-a"]:
            out = "\n".join(n for n, c in self.containers.items() if self._filter_match(c["labels"], a))
        if check and rc:
            raise subprocess.CalledProcessError(rc, ["docker", *a])
        return subprocess.CompletedProcess(["docker", *a], rc, out, err)


class FakeConn:
    def close(self) -> None:
        pass


class CustodyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.docker = FakeDocker()
        patches = [
            mock.patch.object(rep, "_docker", self.docker),
            mock.patch.object(rep.atexit, "register"),
            mock.patch.object(rep.time, "sleep"),
            mock.patch.object(rep, "CLEANUP_BUDGET_SECONDS", 0),
            mock.patch.object(rep, "LATE_CREATE_GRACE_SECONDS", 0),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.replica = rep.Replica(container=f"s8-custody-test-{uuid.uuid4().hex[:8]}")
        self.addCleanup(lambda: self.replica._watchdog and self.replica._watchdog.cancel())

    def assert_nothing_left(self) -> None:
        self.assertEqual(self.docker.containers, {})
        self.assertEqual(self.docker.volumes, {})

    def test_normal_completion_leaves_no_container_or_volume(self):
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            self.replica.start()
        self.assertEqual(set(self.docker.volumes), {self.replica.volume})
        labels = self.docker.volumes[self.replica.volume]
        self.assertEqual(labels, {rep.LANE_LABEL: rep.LANE, rep.RUN_LABEL: self.replica.container,
                                  rep.NONCE_LABEL: self.replica.nonces[-1]})
        c = self.docker.containers[self.replica.container]
        self.assertFalse(c["anonymous"])
        self.assertEqual(c["labels"], labels)
        self.replica.stop()
        self.assert_nothing_left()
        self.assertIn(["rm", "-f", "-v", self.replica.container], self.docker.calls)
        self.assertIn(["volume", "rm", self.replica.volume], self.docker.calls)
        self.assertFalse(any(c[:2] == ["volume", "prune"] or c[:2] == ["system", "prune"] for c in self.docker.calls))

    def test_failure_during_start_cleans_up_and_reraises(self):
        self.docker.fail_on = "port"  # container and volume exist, then start fails
        with self.assertRaises(subprocess.CalledProcessError):
            self.replica.start()
        self.assert_nothing_left()

    def test_server_never_ready_cleans_up_and_reraises(self):
        import psycopg2
        clock = iter(range(0, 10_000, 50))
        with mock.patch.object(rep.Replica, "connect", side_effect=psycopg2.OperationalError("down")), \
                mock.patch.object(rep.time, "time", side_effect=lambda: next(clock)):
            with self.assertRaises(psycopg2.OperationalError):
                self.replica.start()
        self.assert_nothing_left()

    def test_watchdog_timeout_cleans_up_then_exits_2(self):
        exits: list[int] = []
        timers: list = []

        class Timer:
            def __init__(self, seconds, fn):
                self.fn, self.daemon = fn, False
                timers.append(self)

            def start(self):
                pass

            def cancel(self):
                pass

        with mock.patch.object(rep.threading, "Timer", Timer), \
                mock.patch.object(rep.os, "_exit", side_effect=exits.append), \
                mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            self.replica.start()
            self.assertTrue(self.docker.containers)
            timers[-1].fn()  # the watchdog fires
        self.assertEqual(exits, [2])
        self.assert_nothing_left()

    def test_residue_makes_stop_fail_loudly(self):
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            self.replica.start()
        self.docker.sticky_volume = True  # the volume cannot be removed
        with self.assertRaises(rep.ReplicaResidueError) as cm:
            self.replica.stop()
        self.assertIn(f"volume:{self.replica.volume}", str(cm.exception))

    def test_cleanup_is_idempotent(self):
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            self.replica.start()
        self.replica.stop()
        self.replica.stop()  # e.g. setUpModule failure path, then atexit
        self.assert_nothing_left()

    def test_watchdog_expiry_before_create_creates_nothing(self):
        self.replica._expired = True
        with self.assertRaises(RuntimeError):
            self.replica.start()
        self.assertFalse(any(c[0] == "run" or c[:2] == ["volume", "create"] for c in self.docker.calls))
        self.assert_nothing_left()

    def test_existing_volume_is_never_reused_or_deleted(self):
        fixed = uuid.UUID(int=7)
        vol = f"{self.replica.container}-pgdata-{fixed.hex[:8]}"
        self.docker.volumes[vol] = {"someone": "else"}  # not ours: no nonce label
        with mock.patch.object(rep.uuid, "uuid4", return_value=fixed):
            with self.assertRaises(rep.ReplicaResidueError):
                self.replica.start()
        self.assertFalse(any(c[0] == "run" or c[:2] == ["volume", "create"] for c in self.docker.calls))
        self.assertEqual(self.docker.volumes, {vol: {"someone": "else"}})  # left untouched

    def test_name_collision_never_removes_the_other_container(self):
        other = {"labels": {"owner": "another-run"}, "volume": "othervol", "anonymous": False}
        self.docker.containers[self.replica.container] = other
        self.docker.volumes["othervol"] = {"owner": "another-run"}
        with self.assertRaises(subprocess.CalledProcessError):
            self.replica.start()
        self.assertEqual(self.docker.containers, {self.replica.container: other})
        self.assertEqual(self.docker.volumes, {"othervol": {"owner": "another-run"}})
        self.assertFalse(any(c[0] == "rm" and self.replica.container in c for c in self.docker.calls))

    def test_failed_residue_query_is_reported_not_treated_as_clean(self):
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            self.replica.start()
        self.docker.fail_on = "volume ls"
        with self.assertRaises(rep.ReplicaResidueError) as cm:
            self.replica.stop()
        self.assertIn("volume-query-failed", str(cm.exception))

    def test_keyboard_interrupt_during_start_cleans_up(self):
        with mock.patch.object(rep.Replica, "connect", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.replica.start()
        self.assert_nothing_left()

    def test_second_start_then_one_stop_removes_both(self):
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            self.replica.start()
            first_volume = self.replica.volume
            self.replica.container = self.replica.container + "-b"  # a second container under the same instance
            self.replica.start()
        self.assertEqual(len(self.docker.containers), 2)
        self.assertIn(first_volume, self.docker.volumes)
        self.replica.stop()
        self.assert_nothing_left()

    def test_watchdog_firing_during_docker_run_leaves_nothing(self):
        """The watchdog fires while start() holds the custody lock and the daemon has just created the container
        (its CLI call outlived the lock wait). State is checked at the moment os._exit is called, because in
        production nothing runs after that."""
        timers: list = []
        at_exit: list[tuple[int, dict, dict]] = []

        class Exited(BaseException):
            pass

        class Timer:
            def __init__(self, seconds, fn):
                self.fn, self.daemon = fn, False
                timers.append(self)

            def start(self):
                pass

            def cancel(self):
                pass

        def fake_exit(code):
            at_exit.append((code, dict(self.docker.containers), dict(self.docker.volumes)))
            raise Exited

        self.docker.on_run_created = lambda: timers[-1].fn()
        with mock.patch.object(rep.threading, "Timer", Timer), \
                mock.patch.object(rep, "DOCKER_CALL_TIMEOUT", -29.95), \
                mock.patch.object(rep.os, "_exit", side_effect=fake_exit), \
                mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            with self.assertRaises(Exited):
                self.replica.start()
        self.assertEqual(at_exit, [(2, {}, {})])

    def test_every_docker_call_is_time_bounded_under_the_tmpfs_patch(self):
        import types
        sys.path.insert(0, str(HERE.parents[1] / "retained" / "replica"))
        import _replica_tmpfs as tmpfs
        ns = types.SimpleNamespace(DOCKER_CALL_TIMEOUT=rep.DOCKER_CALL_TIMEOUT)
        with mock.patch.object(tmpfs, "_raw_docker",
                               lambda args, check, timeout=None: self.docker(*args, check=check, timeout=timeout)):
            tmpfs.install(ns)
            with mock.patch.object(rep, "_docker", ns._docker), \
                    mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
                self.replica.start()
                self.replica.stop()
        self.assertTrue(self.docker.timeouts)
        self.assertNotIn(None, self.docker.timeouts)

    def test_tmpfs_patch_over_the_harness_leaves_nothing(self):
        """The retained suites' run-flag patch (_replica_tmpfs) layered over the harness: tmpfs PGDATA, no volume
        created, container stopped via --rm, and the harness's residue assertion passes."""
        import types
        sys.path.insert(0, str(HERE.parents[1] / "retained" / "replica"))
        import _replica_tmpfs as tmpfs
        ns = types.SimpleNamespace()
        with mock.patch.object(tmpfs, "_raw_docker",
                               lambda args, check, timeout=None: self.docker(*args, check=check, timeout=timeout)):
            tmpfs.install(ns)
            with mock.patch.object(rep, "_docker", ns._docker), \
                    mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
                self.replica.start()
                self.assertFalse(self.docker.volumes)
                (name,) = self.docker.containers
                self.assertTrue(name.startswith(tmpfs.CONTAINER_PREFIX))
                self.replica.stop()
        self.assertTrue(any(c[:3] == ["rm", "-f", "-v"] for c in self.docker.calls))
        self.assertFalse(any(c[:2] == ["volume", "create"] for c in self.docker.calls))
        self.assert_nothing_left()

    def test_unverifiable_volume_absence_refuses_to_start(self):
        self.docker.inspect_fails = True
        with self.assertRaises(rep.ReplicaResidueError):
            self.replica.start()
        self.assertFalse(any(c[0] == "run" or c[:2] == ["volume", "create"] for c in self.docker.calls))

    def test_timed_out_run_that_completes_late_is_still_removed(self):
        self.docker.run_times_out = True
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.replica.start()
        self.assertTrue(self.replica._late_create_possible)
        self.assert_nothing_left()

    def test_late_unlabelled_auto_created_volume_is_removed_but_foreign_one_is_not(self):
        fixed = uuid.UUID(int=9)
        vol = f"{self.replica.container}-pgdata-{fixed.hex[:8]}"
        self.docker.run_times_out = True
        self.docker.late_unlabelled_volume = vol
        orig_create = self.docker.__call__

        def drop_named_volume(*args, **kw):  # the named volume never got created: --mount auto-creates it late
            if list(args[:2]) == ["volume", "create"]:
                self.docker.calls.append(list(args))
                return subprocess.CompletedProcess(["docker", *args], 0, "", "")
            return orig_create(*args, **kw)

        with mock.patch.object(rep.uuid, "uuid4", return_value=fixed), \
                mock.patch.object(rep, "_docker", drop_named_volume):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.replica.start()
        self.assert_nothing_left()
        self.docker.volumes[vol] = {"owner": "someone-else"}  # same planned name, foreign labels
        with self.assertRaises(rep.ReplicaResidueError):
            self.replica.stop()
        self.assertIn(vol, self.docker.volumes)

    def test_watchdog_during_run_with_returning_exit_hits_the_post_create_check(self):
        exits: list[int] = []
        timers: list = []

        class Timer:
            def __init__(self, seconds, fn):
                self.fn, self.daemon = fn, False
                timers.append(self)

            def start(self):
                pass

            def cancel(self):
                pass

        self.docker.on_run_created = lambda: timers[-1].fn()
        with mock.patch.object(rep.threading, "Timer", Timer), \
                mock.patch.object(rep, "DOCKER_CALL_TIMEOUT", -29.95), \
                mock.patch.object(rep.os, "_exit", side_effect=exits.append), \
                mock.patch.object(rep.Replica, "connect", return_value=FakeConn()):
            with self.assertRaisesRegex(RuntimeError, "expired during start"):
                self.replica.start()
        self.assertEqual(exits, [2])
        self.assertFalse(any(c[0] == "port" for c in self.docker.calls))
        self.assert_nothing_left()

    def test_create_landing_during_the_grace_wait_is_caught_by_the_second_sweep(self):
        pending: list[list[str]] = []
        orig = self.docker.__call__

        def docker(*args, **kw):  # the run CLI times out; the daemon creates the container only later
            if args and args[0] == "run":
                self.docker.calls.append(list(args))
                pending.append(list(args))
                raise subprocess.TimeoutExpired(["docker", *args], 1)
            return orig(*args, **kw)

        def sleep(seconds):
            if seconds == rep.LATE_CREATE_GRACE_SECONDS and pending:
                self.docker._do_run(pending.pop())

        with mock.patch.object(rep, "_docker", docker), \
                mock.patch.object(rep, "LATE_CREATE_GRACE_SECONDS", 0.5), \
                mock.patch.object(rep.time, "sleep", side_effect=sleep):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.replica.start()
        self.assertEqual(pending, [])  # the late create did land, during the grace wait
        self.assert_nothing_left()

    def test_late_create_warning_names_the_planned_volume(self):
        self.docker.run_times_out = True
        with mock.patch.object(rep.Replica, "connect", return_value=FakeConn()), \
                mock.patch.object(rep.sys, "stderr") as err:
            with self.assertRaises(subprocess.TimeoutExpired):
                self.replica.start()
        text = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn(f"docker volume inspect {self.replica.volume}", text)  # unlabelled late re-creation
        self.assertIn(f"label={rep.NONCE_LABEL}={self.replica.nonces[-1]}", text)

    def test_fake_reproduces_the_original_leak(self):
        """Guards the fake itself: the pre-fix command form (anonymous PGDATA, rm -f without -v) leaks a volume."""
        self.docker("run", "-d", "--rm", "--name", "old-form", rep.IMAGE)
        self.docker("rm", "-f", "old-form", check=False)
        self.assertEqual(self.docker.containers, {})
        self.assertEqual(len(self.docker.volumes), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
