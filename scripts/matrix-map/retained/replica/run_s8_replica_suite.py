"""Runs ONE unchanged S8 replica suite (scripts/matrix-map/s8/replica/<suite>.py) with the tmpfs run-flag patch and,
unless --baseline is given, with the retained-cohort generalization migration applied right after N1.

The S8 files are imported read-only and never edited. Local Docker only; synthetic data only.

--checks-only applies the retained migration WITHOUT its coverage-RPC section (diagnostic attribution only).

--after-group4a also applies the group 4a migration (fixture copy) after the retained migration, so the suite runs
against fetch_samples_with_hidden_summary(jsonb, boolean) instead of (jsonb).

Usage:  <venv python> -I -B scripts/matrix-map/retained/replica/run_s8_replica_suite.py <suite_module>
            [--baseline | --checks-only | --after-group4a]
        e.g. test_source_positions_replica
"""
from __future__ import annotations

import importlib
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
S8_REPLICA = HERE.parents[1] / "s8" / "replica"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(S8_REPLICA))
sys.path.insert(0, str(S8_REPLICA.parent))

import _replica_tmpfs as tmpfs  # noqa: E402
import test_release_control_replica as rep  # noqa: E402

SUITES = ("test_release_control_replica", "test_source_positions_replica", "test_s8_loader_replica",
          "test_s8_location_correction_replica", "test_n1_applier_rollback_replica")


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in SUITES:
        sys.stderr.write(f"usage: run_s8_replica_suite.py <one of {', '.join(SUITES)}> [--baseline]\n")
        return 64
    baseline = "--baseline" in argv[1:]
    checks_only = "--checks-only" in argv[1:]
    after_group4a = "--after-group4a" in argv[1:]
    if after_group4a and (baseline or checks_only):
        sys.stderr.write("--after-group4a cannot be combined with --baseline or --checks-only\n")
        return 64
    tmpfs.install(rep)
    if not baseline:
        tmpfs.install_retained_after_n1(rep, checks_only=checks_only)
    if after_group4a:
        tmpfs.install_group4a_after_retained(rep)
    module = rep if argv[0] == "test_release_control_replica" else importlib.import_module(argv[0])
    mode = ("baseline" if baseline else "checks-only" if checks_only
            else "post-group4a" if after_group4a else "post-retained")
    sys.stderr.write(f"suite {argv[0]} mode {mode} (baseline = M + N1; post-retained = M + N1 + 20261217120000; "
                     "checks-only = post-retained without its coverage-RPC section; "
                     "post-group4a = post-retained + 20261219120000 fixture)\n")
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(module))
    sys.stderr.write(f"containers started: {', '.join(tmpfs.STARTED) or '(none)'}\n")
    sys.stderr.write(f"RESULT suite={argv[0]} mode={mode} "
                     f"run={result.testsRun} failures={len(result.failures)} errors={len(result.errors)} "
                     f"skipped={len(result.skipped)}\n")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
