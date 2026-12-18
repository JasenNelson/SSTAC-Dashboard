"""Measures the lock window of 20261217120000_matrix_map_retained_cohort_generalization.sql at 10x production scale.

Local disposable Docker replica only (PGDATA on tmpfs, retained-g1-<uuid8>, docker rm -f -v), live-like applier
(postgres NOSUPERUSER BYPASSRLS), built with the helpers of test_retained_generalization_replica.py. Never connects
to a hosted database. Synthetic data only.

Seed (about 10x the post-load production size: live 2026-12-17 had 19,390 measurements and 374 source positions,
about 11k positions after the next retained cohort): 200,000 measurements (40,000 S8-keyed, linked to MEASURED
positions; 160,000 ordinary) and 120,000 source positions (40,000 MEASURED, 50,000 NOT_ANALYZED, 30,000
PRINTED_LESS_THAN), all S8-shaped (the old CHECKs must hold for the down). Seeded as the superuser with
session_replication_role = replica (triggers skipped for speed; every row satisfies the CHECKs, which stay enforced).

Measures (client wall clock, seconds): the whole migration file (3 runs, each followed by the DOWN SQL from the
migration header, 2 down runs), and each of the six ADD CONSTRAINT validations separately (3 runs each, inside a
rolled-back transaction that holds the same locks). Prints one JSON object.

Usage:  <venv python> -I -B scripts/matrix-map/retained/replica/measure_migration_lock_window.py
"""
from __future__ import annotations

import json
import pathlib
import statistics
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import test_retained_generalization_replica as T  # noqa: E402  (helpers + the tmpfs-patched replica)

SUB_A = T.SUB_A
DRA_ORD = "00000000-0000-4000-8000-0000000f0001"
DRA_RC = "00000000-0000-4000-8000-0000000f0002"
N_SAMPLES_RC, N_SAMPLES_ORD = 2000, 2000
N_KEYED, N_ORDINARY = 40_000, 160_000
N_POS, N_MEASURED_POS, N_NA_END = 120_000, 40_000, 90_000

CONSTRAINTS = [
    ("matrix_map.source_positions", "source_positions_kind_check"),
    ("matrix_map.source_positions", "source_positions_printed_uninterpreted_check"),
    ("matrix_map.source_positions", "source_positions_origin_check"),
    ("matrix_map.source_positions", "source_positions_position_shape_check"),
    ("matrix_map.source_positions", "source_positions_analyte_id_check"),
    ("matrix_map.measurements", "measurements_source_origin_check"),
]

SEED_SQL = f"""
BEGIN;
SET LOCAL session_replication_role = replica;
INSERT INTO matrix_map.dras (id, title, citation, site_id, public) VALUES ('{DRA_ORD}', 'Ordinary scale', 'cite', '8', false);
INSERT INTO matrix_map.dras (id, title, citation, site_id, public, release_control_ref, consumer_hold_ref,
  statistics_mode, release_caveat)
  VALUES ('{DRA_RC}', 'Controlled scale', 'cite', '9', false, 'RC-SCALE', 'HOLD-SCALE', 'S3', 'Synthetic caveat');
INSERT INTO matrix_map.samples (id, station_id, display_name, coordinate_source, classification, classification_source,
  source_dra_id, source_station_key, coordinate_state)
SELECT md5('s' || g)::uuid, 'STN-' || g, 'Synthetic ' || g, 'none', 'unknown', 'data_unknown',
       CASE WHEN g <= {N_SAMPLES_RC} THEN '{DRA_RC}'::uuid ELSE '{DRA_ORD}'::uuid END, 'scale:' || g, 'unlocated'
FROM generate_series(1, {N_SAMPLES_RC + N_SAMPLES_ORD}) g;
INSERT INTO matrix_map.sample_events (id, sample_id, event_date, date_precision)
SELECT md5('e' || g)::uuid, md5('s' || g)::uuid, date '2020-01-01' + (g % 365), 'exact'
FROM generate_series(1, {N_SAMPLES_RC + N_SAMPLES_ORD}) g;
INSERT INTO matrix_map.measurements (id, sample_event_id, substance_id, medium, value, unit, source_occurrence_id,
  source_origin, source_adjudication_ref, release_disposition_ref)
SELECT md5('m' || g)::uuid, md5('e' || (1 + g % {N_SAMPLES_RC}))::uuid, '{SUB_A}', 'sediment', g * 0.001, 'mg/kg',
       repeat('a', 64) || ':m' || g, (ARRAY['S8_NEW', 'REUSED_S6', 'REUSED_S7'])[1 + g % 3], 'ADJ-SCALE', 'DISP-SCALE'
FROM generate_series(1, {N_KEYED}) g;
INSERT INTO matrix_map.measurements (id, sample_event_id, substance_id, medium, value, unit)
SELECT md5('o' || g)::uuid, md5('e' || ({N_SAMPLES_RC} + 1 + g % {N_SAMPLES_ORD}))::uuid, '{SUB_A}', 'sediment',
       g * 0.001, 'mg/kg'
FROM generate_series(1, {N_ORDINARY}) g;
INSERT INTO matrix_map.source_positions (source_occurrence_id, sample_event_id, position_kind, measurement_id,
  source_table_id, source_table_label, source_analyte_id, printed_analyte, substance_id, printed_text,
  printed_threshold, printed_unit, source_origin, source_adjudication_ref, release_disposition_ref,
  interpretation_ref, source_position, original_line_sha256)
SELECT repeat('a', 64) || ':' || CASE WHEN g <= {N_MEASURED_POS} THEN 'm' || g ELSE 'p' || g END,
       md5('e' || (1 + g % {N_SAMPLES_RC}))::uuid,
       CASE WHEN g <= {N_MEASURED_POS} THEN 'MEASURED' WHEN g <= {N_NA_END} THEN 'NOT_ANALYZED'
            ELSE 'PRINTED_LESS_THAN' END,
       CASE WHEN g <= {N_MEASURED_POS} THEN md5('m' || g)::uuid END,
       repeat('a', 64) || ':p' || (1 + g % 50) || ':t'
         || left(encode(sha256(convert_to('Synthetic table', 'UTF8')), 'hex'), 16),
       'Synthetic table', 's8:col:' || (g % 40), 'Analyte ' || (g % 40),
       CASE WHEN g <= {N_MEASURED_POS} THEN '{SUB_A}'::uuid END,
       CASE WHEN g <= {N_MEASURED_POS} THEN '0.1' WHEN g <= {N_NA_END} THEN 'NA' ELSE '<0.05' END,
       CASE WHEN g > {N_NA_END} THEN 0.05 END,
       CASE WHEN g <= {N_MEASURED_POS} OR g > {N_NA_END} THEN 'mg/kg' END,
       x.origin, 'ADJ-SCALE', 'DISP-SCALE', CASE WHEN x.origin = 'REUSED_S7' THEN 'INT-SCALE' END,
       jsonb_build_object('page', 1 + g % 50, 'table', 'Synthetic table', 'row_index', g % 100,
                          'physical_column_index', g % 40),
       repeat('f', 64)
FROM generate_series(1, {N_POS}) g
CROSS JOIN LATERAL (SELECT CASE WHEN g <= {N_MEASURED_POS} THEN (ARRAY['S8_NEW', 'REUSED_S6', 'REUSED_S7'])[1 + g % 3]
                                ELSE 'S8_NEW' END AS origin) x;
COMMIT;
"""


def timed(fn) -> float:
    t0 = time.perf_counter()
    fn()
    return round(time.perf_counter() - t0, 4)


def per_constraint_seconds(table: str, name: str) -> float:
    """Drop + re-add one constraint (its current definition) under the migration's locks; rolled back."""
    c = T.app()
    try:
        with c.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '60s'")
            cur.execute("LOCK TABLE matrix_map.measurements, matrix_map.source_positions IN ACCESS EXCLUSIVE MODE")
            cur.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = %s::regclass"
                        " AND conname = %s", (table, name))
            definition = cur.fetchone()[0]
            t0 = time.perf_counter()
            cur.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} {definition}")
            return round(time.perf_counter() - t0, 4)
    finally:
        c.rollback()
        c.close()


def main() -> int:
    T.REPLICA.start()
    try:
        T._bootstrap_live_shape()
        T.apply_text(T.M_FILE.read_text(encoding="utf-8"))
        T.apply_text(T.N1_FILE.read_text(encoding="utf-8"))
        seed_s = timed(lambda: T.apply_text_as_superuser(SEED_SQL))
        c = T.su()
        c.autocommit = True
        with c.cursor() as cur:
            cur.execute("VACUUM ANALYZE matrix_map.measurements")
            cur.execute("VACUUM ANALYZE matrix_map.source_positions")
            cur.execute("SELECT (SELECT count(*) FROM matrix_map.measurements),"
                        " (SELECT count(*) FROM matrix_map.source_positions),"
                        " pg_size_pretty(pg_total_relation_size('matrix_map.measurements')),"
                        " pg_size_pretty(pg_total_relation_size('matrix_map.source_positions')),"
                        " current_setting('server_version')")
            n_m, n_p, size_m, size_p, version = cur.fetchone()
        c.close()
        up_text = T.RET_FILE.read_text(encoding="utf-8")
        down_text = T.down_sql()
        up, down = [], []
        for i in range(3):
            up.append(timed(lambda: T.apply_text(up_text)))
            if i < 2:
                down.append(timed(lambda: T.apply_text(down_text)))
        per = {name: [per_constraint_seconds(table, name) for _ in range(3)] for table, name in CONSTRAINTS}
        out = {
            "server_version": version, "measurements": n_m, "source_positions": n_p,
            "size_measurements": size_m, "size_source_positions": size_p, "seed_seconds": seed_s,
            "whole_migration_seconds": up, "whole_down_seconds": down,
            "per_constraint_seconds": per,
            "max_per_constraint_seconds": max(max(v) for v in per.values()),
            "median_whole_migration_seconds": statistics.median(up),
            "containers": T.tmpfs.STARTED,
        }
        print(json.dumps(out, indent=1))
        return 0
    finally:
        T.REPLICA.stop()


if __name__ == "__main__":
    sys.exit(main())
