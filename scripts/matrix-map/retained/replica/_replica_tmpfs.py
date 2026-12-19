"""Run-flag patch for the S8 replica harness (scripts/matrix-map/s8/replica/test_release_control_replica.py).

The S8 harness is reused without editing it from here. This module patches, in the current process only, the
harness's `_docker` helper so that every replica container:
  * runs with PGDATA on tmpfs (`--tmpfs /var/lib/postgresql/data:rw`), so no anonymous volume is created;
  * is named `retained-g1-<uuid8>` (a fresh name per `docker run`; later commands naming the harness's original
    container name are mapped to the current one);
  * is removed with `docker rm -f -v <current name or id>` (also removes a container that was created but never
    started; tmpfs means there is no volume to keep) (never prune);
  * does not get the harness's named PGDATA volume: the harness's `--mount ...target=/var/lib/postgresql/data` is
    dropped from `docker run` and its `docker volume create` is skipped (not run), so no volume exists at all; the
    harness's own nonce-label cleanup and residue assertion still run unchanged. Every call keeps the harness's
    docker call timeout (default rep.DOCKER_CALL_TIMEOUT).
After every `docker run` the container's mounts are inspected; any mount of type 'volume' raises immediately.

Optionally (install_retained_after_n1) the harness's apply_n1_migration also applies the retained-cohort
generalization migration right after N1, so the S8 suites run against the post-generalization state.

Synthetic data only; local Docker only; never a hosted database. Plain ASCII.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import uuid

DATA_DIR = "/var/lib/postgresql/data"
TMPFS_FLAGS = ["--tmpfs", f"{DATA_DIR}:rw"]
CONTAINER_PREFIX = "retained-g1-"
STARTED: list[str] = []          # every container name this process started, in order
_ALIAS: dict[str, str] = {}      # harness name -> current retained-g1 name

ROOT = pathlib.Path(__file__).resolve().parents[4]
# RETAINED_MIGRATION_PATH overrides the file (mutation testing of the replica suite against a modified copy).
RETAINED_MIGRATION = pathlib.Path(os.environ.get("RETAINED_MIGRATION_PATH") or ROOT / "supabase" / "migrations"
                                  / "20261217120000_matrix_map_retained_cohort_generalization.sql")
# Group 4a: verbatim copy of supabase/migrations/20261219120000_matrix_map_hide_empty_samples.sql (that PR is separate
# and not yet merged or applied). Applied after the retained migration only with --after-group4a, so the loaders are
# exercised against the exact new member-hidden summary definition as well as the current one.
GROUP4A_MIGRATION = (ROOT / "scripts" / "matrix-map" / "s8" / "replica" / "fixtures"
                     / "group4a_20261219120000_matrix_map_hide_empty_samples.sql")


def _raw_docker(args: list[str], check: bool, timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=timeout)


HARNESS_PGDATA = re.compile(r"^.+-pgdata-[0-9a-f]{8}$")
HARNESS_RUN_LABEL = "com.sstac.replica.run="


def _is_harness_pgdata(a: list[str]) -> bool:
    """The S8 harness's per-start PGDATA volume: `<container>-pgdata-<nonce8>` carrying the harness run label."""
    return bool(a) and HARNESS_PGDATA.match(a[-1]) is not None and any(
        x.startswith(HARNESS_RUN_LABEL) for x in a)


def rewrite(args: list[str]) -> list[str] | None:
    """Pure: the docker argument list the patched helper actually runs (unit-testable without Docker); None means the
    command is skipped (the harness's PGDATA `volume create`, which tmpfs replaces)."""
    a = list(args)
    if a[:2] == ["volume", "create"] and _is_harness_pgdata(a):
        return None
    if a and a[0] == "run":
        i = a.index("--name")
        new = f"{CONTAINER_PREFIX}{uuid.uuid4().hex[:8]}"
        _ALIAS[a[i + 1]] = new
        a[i + 1] = new
        out: list[str] = []
        skip = False
        for j, x in enumerate(a[1:], start=1):
            if skip:
                skip = False
                continue
            if x == "--mount" and j + 1 < len(a) and f"target={DATA_DIR}" in a[j + 1].split(","):
                skip = True
                continue
            out.append(x)
        return ["run", *TMPFS_FLAGS, *out]
    if a and a[0] == "rm":
        return ["rm", "-f", "-v", *[_ALIAS.get(x, x) for x in a[1:] if not x.startswith("-")]]
    return [_ALIAS.get(x, x) for x in a]


def assert_no_volume(name: str, timeout: float | None = None) -> None:
    out = _raw_docker(["inspect", "-f", "{{json .Mounts}}", name], check=True, timeout=timeout).stdout.strip()
    mounts = json.loads(out or "[]") or []
    volumes = [m for m in mounts if m.get("Type") == "volume"]
    if volumes:
        raise RuntimeError(f"replica container {name} has a volume mount (expected tmpfs only): {volumes}")


def install(rep) -> None:
    """Patch rep._docker (module global looked up at call time by Replica.start/stop and the watchdog)."""
    if getattr(rep, "_retained_tmpfs_installed", False):
        return

    default_timeout = getattr(rep, "DOCKER_CALL_TIMEOUT", None)

    def patched(*args: str, check: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess:
        timeout = default_timeout if timeout is None else timeout
        a = rewrite(list(args))
        if a is None:
            return subprocess.CompletedProcess(["docker", *args], 0, "", "")
        res = _raw_docker(a, check=check, timeout=timeout)
        if a[0] == "run":
            name = a[a.index("--name") + 1]
            STARTED.append(name)
            sys.stderr.write(f"replica container started: {name} (tmpfs PGDATA)\n")
            sys.stderr.flush()
            assert_no_volume(name, timeout=timeout)
        return res

    rep._docker = patched
    rep._retained_tmpfs_installed = True


def checks_only_text(text: str) -> str:
    """Diagnostic variant: the migration without its SECTION 4 (the coverage RPC replacement), i.e. only the CHECK
    changes plus the transient-grant bracket. Used to attribute S8 suite results to the CHECKs vs the RPC."""
    start = text.index("-- SECTION 4 --")
    start = text.rindex("-- -----", 0, start)
    end = text.index("-- SECTION 9 --")
    end = text.rindex("-- -----", 0, end)
    return text[:start] + text[end:]


def install_retained_after_n1(rep, path: pathlib.Path = RETAINED_MIGRATION, checks_only: bool = False) -> None:
    """After the harness applies N1 (rep.apply_n1_migration), also apply the retained generalization migration
    (or, with checks_only, the migration without its coverage-RPC section)."""
    if getattr(rep, "_retained_after_n1_installed", False):
        return
    original = rep.apply_n1_migration
    text = path.read_text(encoding="utf-8")
    if checks_only:
        text = checks_only_text(text)

    def patched(cur) -> None:
        original(cur)
        if rep.N1_MIGRATION is not None:
            cur.execute(text)

    rep.apply_n1_migration = patched
    rep._retained_after_n1_installed = True


def install_group4a_after_retained(rep, path: pathlib.Path = GROUP4A_MIGRATION) -> None:
    """After the retained migration (install_retained_after_n1 must run first), also apply the group 4a migration, so
    the suite runs against fetch_samples_with_hidden_summary(jsonb, boolean). Sets rep._group4a_installed."""
    if not getattr(rep, "_retained_after_n1_installed", False):
        raise RuntimeError("install_group4a_after_retained needs install_retained_after_n1 first")
    if getattr(rep, "_group4a_installed", False):
        return
    original = rep.apply_n1_migration
    text = path.read_text(encoding="utf-8")

    def patched(cur) -> None:
        original(cur)
        if rep.N1_MIGRATION is not None:
            cur.execute(text)

    rep.apply_n1_migration = patched
    rep._group4a_installed = True
