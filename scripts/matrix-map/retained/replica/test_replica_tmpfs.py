"""Unit tests (no Docker, no database) for _replica_tmpfs: the docker argument rewrite and the checks-only variant.

Usage:  <venv python> -I -B scripts/matrix-map/retained/replica/test_replica_tmpfs.py
"""
from __future__ import annotations

import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _replica_tmpfs as tmpfs  # noqa: E402

RUN = ["run", "-d", "--rm", "--name", "s8-release-control-replica-0000abcd", "-e", "POSTGRES_PASSWORD=x",
       "-p", "127.0.0.1::5432", "postgis/postgis:17-3.5-alpine"]


class RewriteTests(unittest.TestCase):
    def test_run_gets_tmpfs_and_a_retained_name(self):
        out = tmpfs.rewrite(RUN)
        self.assertEqual(out[:3], ["run", "--tmpfs", "/var/lib/postgresql/data:rw"])
        name = out[out.index("--name") + 1]
        self.assertRegex(name, r"^retained-g1-[0-9a-f]{8}$")
        self.assertIn("--rm", out)
        self.assertEqual(out[-1], RUN[-1])
        self.assertNotEqual(tmpfs.rewrite(RUN)[out.index("--name") + 1], name)   # a fresh name per run

    def test_rm_f_becomes_stop_of_the_current_name(self):
        out = tmpfs.rewrite(RUN)
        name = out[out.index("--name") + 1]
        self.assertEqual(tmpfs.rewrite(["rm", "-f", "s8-release-control-replica-0000abcd"]), ["stop", name])
        self.assertEqual(tmpfs.rewrite(["port", "s8-release-control-replica-0000abcd", "5432/tcp"]),
                         ["port", name, "5432/tcp"])
        self.assertNotIn("rm", tmpfs.rewrite(["rm", "-f", "other"]))

    def test_unrelated_commands_unchanged(self):
        self.assertEqual(tmpfs.rewrite(["volume", "ls", "-q"]), ["volume", "ls", "-q"])


class ChecksOnlyTests(unittest.TestCase):
    def test_removes_exactly_the_rpc_section(self):
        text = tmpfs.RETAINED_MIGRATION.read_text(encoding="utf-8")
        out = tmpfs.checks_only_text(text)
        # Markers that occur only in the executable RPC section (the header comments mention the RPC by name).
        for gone in ("AS $$", "RETURNS jsonb", "RETAINED_COVERAGE_RPC_V2';", "-- 4b.", "GRANT  EXECUTE"):
            with self.subTest(gone=gone):
                self.assertIn(gone, text)
                self.assertNotIn(gone, out)
        for kept in ("SECTION 0", "SECTION 1", "SECTION 2", "SECTION 9", "source_positions_position_shape_check",
                     "measurements_source_origin_check", "REVOKE CREATE ON SCHEMA matrix_map", "COMMIT;"):
            with self.subTest(kept=kept):
                self.assertIn(kept, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
