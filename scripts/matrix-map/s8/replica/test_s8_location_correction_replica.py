"""Loader integration tests for a hash-pinned Aquatic location-evidence correction, against a disposable LOCAL Docker
replica (never a hosted database). SYNTHETIC data only: the synthetic cohort of test_s8_load_plan (synthetic DRA id,
namespace, stations and values) and a synthetic correction file.

Exercises the real database types the planner compares (float8 longitude / latitude, integer source_site_id, text
notes) through read_snapshot: a replay with the pinned correction REFUSES while the stations are still unlocated (the
loader never fixes them), matches once the stations carry exactly the corrected values (written here, as the separately
reviewed correction write would, through the reviewed-loader content guard), adds 0 when applied, and a manifest
without the pin refuses the corrected state.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import test_release_control_replica as rep  # noqa: E402
import s8_aquatic_load  # noqa: E402
from s8_aquatic_load import run as _run  # noqa: E402
from s8_load_plan import PlanError  # noqa: E402
from test_s8_load_plan import (  # noqa: E402
    DRA_ID, EXPORT_SHA, LOC_LAT, LOC_LNG, LOC_NOTE, NS, export, loc_raw, manifest, pinned_manifest)

RECHECK_RAW = json.dumps({"schema": "s8-overlap-recheck/v1", "params": {"k": "synthetic_a"}, "query":
                          "SELECT jsonb_build_object('non_s8_synthetic_a', (SELECT count(*) FROM matrix_map.measurements m"
                          " JOIN matrix_map.substances s ON s.id = m.substance_id WHERE s.key = %(k)s"
                          " AND m.source_occurrence_id IS NULL), 'observed_at', now()::text,"
                          " 'pg_snapshot', pg_current_snapshot()::text)"}).encode("utf-8")
PINNED: dict = {}
STATION = f"{NS}:ST-1"

setUpModule = rep.setUpModule  # noqa: N816
tearDownModule = rep.tearDownModule  # noqa: N816


def run(conn, manifest_, **kwargs):
    # Synthetic manifests pin no real commit; the code-identity pin is unit-tested in test_s8_load_plan.py.
    manifest_ = dict(manifest_, overlap_recheck_sha256=hashlib.sha256(RECHECK_RAW).hexdigest(),
                     overlap_substantive_sha256=PINNED["sha"])
    kwargs.setdefault("overlap_recheck_raw", RECHECK_RAW)
    kwargs = rep.with_expected_start(manifest_, kwargs)
    saved = s8_aquatic_load.verify_code_identity
    s8_aquatic_load.verify_code_identity = lambda _sha: None
    try:
        return _run(conn, export(), EXPORT_SHA, manifest_, **kwargs)
    finally:
        s8_aquatic_load.verify_code_identity = saved


class LocationCorrectionReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = rep.REPLICA.connect()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES"
                        " ('synthetic_a','Synthetic A ref') ON CONFLICT (key) DO NOTHING")
            cur.execute("INSERT INTO matrix_map.substances (key, display_name) VALUES ('synthetic_b','Synthetic B')")
            q = json.loads(RECHECK_RAW)
            cur.execute(q["query"], q["params"])
            live = {k: v for k, v in cur.fetchone()[0].items() if k not in ("observed_at", "pg_snapshot")}
        conn.close()
        PINNED["sha"] = hashlib.sha256(json.dumps(live, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def connect(self):
        return rep.REPLICA.connect()

    def correct_station(self) -> None:
        """What the separately reviewed correction write does to a bound station (synthetic values), through the
        reviewed-loader content guard of the release-controlled DRA."""
        c = self.connect()
        with c.cursor() as cur:
            cur.execute("SELECT set_config('matrix_map.release_control_write', 'loader', true)")
            cur.execute("UPDATE matrix_map.samples SET geometry = ST_SetSRID(ST_MakePoint(%s::float8, %s::float8), 4326)"
                        "::geography, coordinate_quality_tier = 'medium', coordinate_source = 'bc_csr_centroid',"
                        " coordinate_state = 'located', source_site_id = 5, notes = %s, updated_at = now()"
                        " WHERE source_station_key = %s AND source_dra_id = %s",
                        (LOC_LNG, LOC_LAT, LOC_NOTE, STATION, DRA_ID))
            self.assertEqual(cur.rowcount, 1)
        c.commit()
        c.close()

    def test_lifecycle(self):
        raw = loc_raw()
        pinned = pinned_manifest(raw)
        conn = self.connect()
        try:
            # First load (no pin): the station is inserted unlocated.
            plan = run(conn, manifest())["plan_sha256"]
            out = run(conn, manifest(), apply=True, approved_plan_sha256=plan)
            self.assertTrue(out["readback"]["ok"])
            self.assertNotIn("location_correction_sha256", out)
            # Before the correction: the pinned replay refuses (the loader never writes the corrected state).
            with self.assertRaisesRegex(PlanError, "not in the corrected state"):
                run(conn, pinned, location_correction_raw=raw)
            # A correction file without the pin refuses before any read.
            with self.assertRaisesRegex(PlanError, "does not pin one"):
                run(conn, manifest(), location_correction_raw=raw)
            self.correct_station()
            # After the correction: the pinned replay matches through the real column types.
            dry = run(conn, pinned, location_correction_raw=raw)
            c = dry["counts"]
            self.assertEqual((c["samples_insert"], c["events_insert"], c["measurements_insert"], c["positions_insert"],
                              c["pre_existing_matched"], c["create_dra"]), (0, 0, 0, 0, 2, False))
            applied = run(conn, pinned, apply=True, approved_plan_sha256=dry["plan_sha256"], location_correction_raw=raw)
            self.assertTrue(applied["readback"]["ok"])
            self.assertEqual(applied["location_correction_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(applied["counts"]["measurements_insert"], 0)
            # The stale (unpinned) manifest refuses the corrected state.
            with self.assertRaisesRegex(PlanError, "different identity"):
                run(conn, manifest())
            # The loader left the corrected row exactly as written.
            with conn.cursor() as cur:
                cur.execute("SELECT coordinate_state, coordinate_quality_tier, coordinate_source, source_site_id,"
                            " longitude, latitude, notes FROM matrix_map.samples WHERE source_station_key = %s",
                            (STATION,))
                self.assertEqual(cur.fetchone(), ("located", "medium", "bc_csr_centroid", 5, LOC_LNG, LOC_LAT, LOC_NOTE))
            conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
