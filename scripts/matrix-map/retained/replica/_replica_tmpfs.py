"""Run-flag patch for the S8 replica harness (scripts/matrix-map/s8/replica/test_release_control_replica.py).

The S8 harness is reused READ-ONLY (scripts/matrix-map/s8/** stays byte-identical). This module patches, in the
current process only, the harness's `_docker` helper so that every replica container:
  * runs with PGDATA on tmpfs (`--tmpfs /var/lib/postgresql/data:rw`), so no anonymous volume is created;
  * is named `retained-g1-<uuid8>` (a fresh name per `docker run`; later commands naming the harness's original
    container name are mapped to the current one);
  * is stopped with `docker stop <name>` (the container runs with --rm, so stopping removes it) instead of
    `docker rm -f` (never `rm -f` without -v, never prune).
After every `docker run` the container's mounts are inspected; any mount of type 'volume' raises immediately.

Optionally (install_retained_after_n1) the harness's apply_n1_migration also applies the retained-cohort
generalization migration right after N1, so the S8 suites run against the post-generalization state.

Synthetic data only; local Docker only; never a hosted database. Plain ASCII.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import uuid

TMPFS_FLAGS = ["--tmpfs", "/var/lib/postgresql/data:rw"]
CONTAINER_PREFIX = "retained-g1-"
STARTED: list[str] = []          # every container name this process started, in order
_ALIAS: dict[str, str] = {}      # harness name -> current retained-g1 name

ROOT = pathlib.Path(__file__).resolve().parents[4]
# RETAINED_MIGRATION_PATH overrides the file (mutation testing of the replica suite against a modified copy).
RETAINED_MIGRATION = pathlib.Path(os.environ.get("RETAINED_MIGRATION_PATH") or ROOT / "supabase" / "migrations"
                                  / "20261217120000_matrix_map_retained_cohort_generalization.sql")


def _raw_docker(args: list[str], check: bool) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def rewrite(args: list[str]) -> list[str]:
    """Pure: the docker argument list the patched helper actually runs (unit-testable without Docker)."""
    a = list(args)
    if a and a[0] == "run":
        i = a.index("--name")
        new = f"{CONTAINER_PREFIX}{uuid.uuid4().hex[:8]}"
        _ALIAS[a[i + 1]] = new
        a[i + 1] = new
        return ["run", *TMPFS_FLAGS, *a[1:]]
    if a[:2] == ["rm", "-f"]:
        return ["stop", *[_ALIAS.get(x, x) for x in a[2:]]]
    return [_ALIAS.get(x, x) for x in a]


def assert_no_volume(name: str) -> None:
    out = _raw_docker(["inspect", "-f", "{{json .Mounts}}", name], check=True).stdout.strip()
    mounts = json.loads(out or "[]") or []
    volumes = [m for m in mounts if m.get("Type") == "volume"]
    if volumes:
        raise RuntimeError(f"replica container {name} has a volume mount (expected tmpfs only): {volumes}")


def install(rep) -> None:
    """Patch rep._docker (module global looked up at call time by Replica.start/stop and the watchdog)."""
    if getattr(rep, "_retained_tmpfs_installed", False):
        return

    def patched(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        a = rewrite(list(args))
        res = _raw_docker(a, check=check)
        if a[0] == "run":
            name = a[a.index("--name") + 1]
            STARTED.append(name)
            sys.stderr.write(f"replica container started: {name} (tmpfs PGDATA)\n")
            sys.stderr.flush()
            assert_no_volume(name)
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
