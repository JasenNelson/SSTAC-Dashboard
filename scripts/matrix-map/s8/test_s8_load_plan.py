"""Unit tests for the pure S8 planner. Synthetic data only (no real stations, labs, analytes or ids)."""
from __future__ import annotations

import copy
import hashlib
import pathlib
import sys
import unittest
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from s8_load_plan import BASIS_NOTE, PlanError, Snapshot, build_plan, loads_strict  # noqa: E402

NS = "a" * 64
EXPORT_SHA = "b" * 64
AQ_SHA = "c" * 64
OVL_SHA = "d" * 64
DRA_ID = "00000000-0000-4000-8000-0000000000d8"
CAVEAT = "Basis, method and fraction not established in retained S8 evidence."
QUAL = "routing: synthetic convention only; no synonymy or comparability implied"
DECISION_SHA = "9" * 64


def _bind(occ: str, key: str) -> dict:
    return {"catalog_mapping_ref": f"CAT-1#{occ}", "decision_sha256": DECISION_SHA, "route_to_key": key,
            "qualification": QUAL}


def _event(key: str, station: str, iso: str | None, sample: str, lab: str, basis: str = "source") -> dict:
    return {"event_key": key, "station_key": station, "sample_label": sample, "lab_id": lab,
            "printed_date": iso or "range", "iso_date": iso, "date_basis": basis, "precision": "day",
            "depth_top_printed": "0.00", "depth_bottom_printed": "0.10", "depth_unit": "m",
            "depth_reference": "below ground surface"}


# Synthetic source columns: one physical column per analyte (N1 label rule: one printed label per column).
COLUMN = {"AN-A": 1, "AN-B": 2, "AN-UNMAPPED": 3}


def _rec(occ: str, ev: str, analyte: str, role: str, number: str | None, origin: str = "S8_NEW",
         line: int = 1, page: int = 1, table: str = "T1", col: int | None = None) -> dict:
    # N1 13.1: one occurrence per source cell, so the row index follows the synthetic line number.
    r = {"occurrence_id": occ, "event_key": ev, "analyte_id": analyte, "printed_analyte": f"Analyte {analyte}",
         "role": role, "original_role": {"POINT": "MEASUREMENT", "BOUND": "BOUND",
                                         "NOT_ANALYZED": "NOT_ANALYZED"}[role],
         "origin": origin, "adjudication_ref": f"ADJ-{occ}", "candidate_id": f"cand-{occ}",
         "candidate_input": "synthetic_candidate", "original_line_number": line,
         "original_line_sha256": "d" * 64,
         "source_position": {"page": page, "table": table, "row_index": line,
                             "physical_column_index": COLUMN.get(analyte, 9) if col is None else col}}
    if role == "NOT_ANALYZED":
        r["printed_text"] = "NA"  # N1 9.5: verbatim printed text of a not-analyzed record
    else:
        r.update(unit="mg/kg", number=number, printed_text=("<" if role == "BOUND" else "") + str(number))
    if role == "BOUND":
        r["bound_kind"] = "LESS_THAN"
    if origin == "REUSED_S7":
        r.update(accepted_interpretation_input="s7_interp", derivative_line_sha256="e" * 64)
    return r


def export() -> dict:
    return {
        "schema": "s8-held-staging-interchange/v1",
        "hold": {"consumer_hold": "CONSUMER_HOLD", "typed_export": "NONE", "normalization": "NOT_NORMALIZED",
                 "scientific_acceptance": "NOT_ASSESSED"},
        "boundaries": {"audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
                       "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD"},
        "approvals": {"extraction_fidelity_ref": "AQ-FID-1", "staging_policy_ack_ref": "AQ-ACK-1",
                      "load_permission": True, "load_permission_ref": "AQ-LOADPERM-1", "b4": "ESTABLISHED",
                      "overlap_disposition_ref": "AQ-OVL-1",
                      "overlap_candidate_list_sha256": OVL_SHA},
        "source_document": {"sha256": NS, "label": "synthetic source"},
        "stations": [
            {"station_key": "ST-1", "station_label": "Synthetic 1", "location": {"state": "unlocated"}},
            {"station_key": "ST-2", "station_label": "Synthetic 2", "location": {"state": "unlocated"}},
            {"station_key": "ST-3", "station_label": "Synthetic 3", "location": {"state": "located"}},
        ],
        "events": [
            _event("EV-1", "ST-1", "2009-02-16", "S-1", "L-1"),
            _event("EV-2", "ST-2", None, "S-2", "L-2", basis="range_only"),
            _event("EV-3", "ST-3", "2009-02-17", "S-3", "L-3"),
        ],
        "records": [
            _rec("R1", "EV-1", "AN-A", "BOUND", "0.050", line=1),
            _rec("R2", "EV-1", "AN-B", "POINT", "0.31", origin="REUSED_S7", line=2),
            _rec("R3", "EV-1", "AN-A", "NOT_ANALYZED", None, line=3),
            _rec("R4", "EV-2", "AN-A", "POINT", "1.0", line=4),
            _rec("R5", "EV-3", "AN-A", "POINT", "2.0", line=5),
            _rec("R6", "EV-1", "AN-UNMAPPED", "POINT", "3.0", line=6),
        ],
    }


def manifest(bounds: bool = True) -> dict:
    return {
        "schema": "s8-load-manifest/v2", "operation_key": "OP-1", "export_sha256": EXPORT_SHA,
        "aquatic_response_sha256": AQ_SHA, "loader_git_sha": "0" * 40, "catalog_mapping_ref": "CAT-1",
        "overlap_disposition_ref": "AQ-OVL-1", "overlap_candidate_list_sha256": OVL_SHA,
        "staging_disposition": {"ref": "AQ-STAGE-1", "audience": "admin_staging", "statistics_mode": "S3",
                                "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD"},
        "bound_semantics": {"detection_limit_established": bounds, "load_bounds_authorized": bounds,
                            "ref": "AQ-B4-1" if bounds else None},
        "dra": {"id": DRA_ID, "title": "Synthetic S8 cohort", "citation": "Synthetic citation", "site_id": "5",
                "release_control_ref": "RC-1", "consumer_hold_ref": "HOLD-1", "release_caveat": CAVEAT},
        "substance_map": {"AN-A": "synthetic_a", "AN-B": "synthetic_b"},
        "occurrence_bindings": {"R1": _bind("R1", "synthetic_a"), "R2": _bind("R2", "synthetic_b")},
        "overlap_fresh_snapshot_sha256": "e" * 64, "overlap_substantive_sha256": "f" * 64,
        "overlap_recheck_sha256": "7" * 64,
    }


SUB_ROWS = {"synthetic_a": {"id": "id-a", "key": "synthetic_a", "display_name": "A"},
            "synthetic_b": {"id": "id-b", "key": "synthetic_b", "display_name": "B"}}


# Live row of the dedicated DRA once it exists (after a first load).
LIVE_DRA = {"title": "Synthetic S8 cohort", "citation": "Synthetic citation", "site_id": "5", "bnrrm_doc_id": None,
            "release_control_ref": "RC-1", "consumer_hold_ref": "HOLD-1", "statistics_mode": "S3",
            "release_caveat": CAVEAT, "public": False, "is_deleted": False}


def snap(**kw) -> Snapshot:
    base = dict(dra=None, active_grants_on_dra=0, dra_foreign_rows=0,
                substances={"synthetic_a": "id-a", "synthetic_b": "id-b"}, existing_station_keys={},
                existing_event_keys={}, existing_occurrences={}, site_non_s8_rows=[], unlocated_total=0,
                substance_rows=copy.deepcopy(SUB_ROWS), member_hidden_suppressed=True)
    base.update(kw)
    return Snapshot(**base)


def loaded_state(plan) -> dict:
    occ = {m["source_occurrence_id"]: dict(m) for m in plan.measurements}
    stations = {s["source_station_key"]: {"station_id": s["station_id"], "display_name": s["display_name"],
                                           "source_dra_id": DRA_ID, "coordinate_state": "unlocated"}
                for s in plan.samples}
    events = {e["source_event_key"]: {"event_date": e["event_date"], "depth_min_m": e["depth_min_m"],
                                       "depth_max_m": e["depth_max_m"], "source_station_key": e["source_station_key"]}
              for e in plan.events}
    # N1: positions as read_snapshot projects them (a MEASURED position links its measurement's key).
    positions = {}
    for p in list(plan.positions) + list(plan.positions_update):
        row = copy.deepcopy(p)
        row["measurement_occurrence"] = p["source_occurrence_id"] if p["position_kind"] == "MEASURED" else None
        positions[p["source_occurrence_id"]] = row
    # After a first load the dedicated DRA exists: a replay never creates it again.
    return dict(dra=dict(LIVE_DRA), existing_occurrences=occ, existing_station_keys=stations,
                existing_event_keys=events, existing_positions=positions)


class PlannerTests(unittest.TestCase):
    def test_happy_path_counts_and_storage_contract(self):
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())
        c = p.counts()
        self.assertEqual((c["samples_insert"], c["events_insert"], c["measurements_insert"]), (1, 1, 2))
        self.assertEqual(c["na_coverage"], 1)
        self.assertTrue(p.create_dra)
        reasons = {d["occurrence"].split(":")[1]: d["reason"] for d in p.deferred}
        # N1 13.3: an NA record without na_record_permission_ref is in na_coverage AND deferred.
        self.assertEqual(reasons, {"R3": "NA_PERMISSION_ABSENT", "R4": "NO_SOURCE_BACKED_EXACT_DATE",
                                   "R5": "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE"})
        # Every planned measurement has its MEASURED source position; nothing else is a position here.
        self.assertEqual([(x["source_occurrence_id"], x["position_kind"]) for x in p.positions],
                         [(f"{NS}:R1", "MEASURED"), (f"{NS}:R2", "MEASURED")])
        self.assertEqual([r["reason"] for r in p.rejected], ["UNMAPPED_ANALYTE"])
        bound = next(m for m in p.measurements if m["censored"])
        self.assertEqual((bound["qualifier"], bound["detection_limit"], bound["value"], bound["raw_value"]),
                         ("<", "0.050", "0.050", None))
        point = next(m for m in p.measurements if not m["censored"])
        self.assertEqual((point["value"], point["raw_value"], point["detection_limit"]), ("0.31", "0.31", None))
        self.assertIn(BASIS_NOTE, bound["notes"])
        self.assertIn("original role: MEASUREMENT", point["notes"])
        self.assertTrue(all(m["source_occurrence_id"].startswith(NS + ":") for m in p.measurements))
        self.assertEqual(p.samples[0]["classification"], "unknown")
        self.assertEqual(p.samples[0]["coordinate_state"], "unlocated")
        ev = p.events[0]
        self.assertTrue(ev["source_event_key"].startswith(NS + ":evt:"))
        self.assertIn("m below ground surface", ev["notes"])
        self.assertEqual((ev["depth_min_m"], ev["depth_max_m"]), ("0", "0.10"))

    def test_bounds_not_loaded_without_b4_and_disposition(self):
        p = build_plan(export(), EXPORT_SHA, manifest(bounds=False), snap())
        self.assertFalse(any(m["censored"] for m in p.measurements))
        self.assertIn("BOUND_B4_OR_DISPOSITION_UNRESOLVED", [d["reason"] for d in p.deferred])

    def test_interchange_b4_not_established_overrides_manifest(self):
        e = export()
        e["approvals"]["b4"] = "NOT_ESTABLISHED"
        p = build_plan(e, EXPORT_SHA, manifest(bounds=True), snap())
        self.assertFalse(any(m["censored"] for m in p.measurements))

    def test_na_never_written(self):
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())
        self.assertNotIn(f"{NS}:R3", [m["source_occurrence_id"] for m in p.measurements])

    def test_export_hash_must_match_manifest(self):
        with self.assertRaises(PlanError):
            build_plan(export(), "f" * 64, manifest(), snap())

    def test_hold_flags_and_boundaries_required(self):
        for path, value in ((("hold", "typed_export"), "RELEASED"), (("hold", "consumer_hold"), "RELEASED"),
                            (("boundaries", "member_hidden_metadata"), "AUTHORIZED"),
                            (("boundaries", "statistics_mode"), "S1"), (("boundaries", "audience"), ["members"])):
            e = export()
            e[path[0]][path[1]] = value
            with self.subTest(path=path), self.assertRaises(PlanError):
                build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_load_permission_required(self):
        e = export()
        e["approvals"]["load_permission"] = False
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_unresolved_placeholders_refused_everywhere(self):
        # Any AQUATIC_PENDING value or key, in either input and at any depth, refuses the load
        # (C1 review P2-1: the presence-only ref checks would otherwise accept a placeholder).
        manifest_paths = (("catalog_mapping_ref",), ("overlap_disposition_ref",), ("staging_disposition", "ref"),
                          ("dra", "title"), ("dra", "citation"), ("dra", "release_control_ref"),
                          ("dra", "consumer_hold_ref"), ("substance_map", "AN-A"))
        for path in manifest_paths:
            m = manifest()
            node = m
            for k in path[:-1]:
                node = node[k]
            node[path[-1]] = "AQUATIC_PENDING_SOMETHING"
            with self.subTest(manifest=path), self.assertRaisesRegex(PlanError, "placeholder"):
                build_plan(export(), EXPORT_SHA, m, snap())
        export_paths = (("approvals", "extraction_fidelity_ref"), ("approvals", "staging_policy_ack_ref"),
                        ("approvals", "overlap_disposition_ref"), ("source_document", "label"))
        for path in export_paths:
            e = export()
            e[path[0]][path[1]] = "aquatic_pending_lowercase_too"
            with self.subTest(export=path), self.assertRaisesRegex(PlanError, "placeholder"):
                build_plan(e, EXPORT_SHA, manifest(), snap())
        # A Unicode letter between the words is not a separator, so no match (and no false refusal).
        m = manifest()
        m["dra"]["citation"] = "AQUATIC\u00c9PENDING is a legitimate word here"
        self.assertTrue(build_plan(export(), EXPORT_SHA, m, snap()).measurements)
        for variant in ("AQUATIC-PENDING ref", "aquatic pending ref", "Aquatic.Pending"):
            m = manifest()
            m["catalog_mapping_ref"] = variant
            with self.subTest(variant=variant), self.assertRaisesRegex(PlanError, "placeholder"):
                build_plan(export(), EXPORT_SHA, m, snap())
        e = export()
        e["records"][1]["adjudication_ref"] = "x AQUATIC_PENDING y"
        with self.subTest(export="records[1].adjudication_ref"), self.assertRaisesRegex(PlanError, "placeholder"):
            build_plan(e, EXPORT_SHA, manifest(), snap())
        m = manifest()
        m["substance_map"]["AQUATIC_PENDING_KEY"] = "synthetic_a"
        with self.subTest(manifest="substance_map key"), self.assertRaisesRegex(PlanError, "placeholder key"):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_draft_status_refused(self):
        for target in ("manifest", "interchange"):
            e, m = export(), manifest()
            (m if target == "manifest" else e)["draft_status"] = "DRAFT_L2_NOT_LOADABLE"
            with self.subTest(target=target), self.assertRaisesRegex(PlanError, "draft_status"):
                build_plan(e, EXPORT_SHA, m, snap())
        for bad in (True, None, {"state": "FINAL"}):
            m = manifest()
            m["draft_status"] = bad
            with self.subTest(non_string=bad), self.assertRaisesRegex(PlanError, "draft_status"):
                build_plan(export(), EXPORT_SHA, m, snap())
        # A non-draft status is not itself a refusal (the happy path still plans).
        e, m = export(), manifest()
        m["draft_status"] = "FINAL_FROM_AQUATIC_ANSWERS"
        self.assertTrue(build_plan(e, EXPORT_SHA, m, snap()).measurements)

    def test_duplicate_json_members_refused(self):
        # json.loads keeps the last duplicate, so a clean duplicate could hide a placeholder or a DRAFT
        # status from the scan; the strict parser refuses duplicates at any depth (luna C1 R1 P1).
        for text in ('{"draft_status": "DRAFT_X", "draft_status": "FINAL"}',
                     '{"catalog_mapping_ref": "AQUATIC_PENDING_X", "catalog_mapping_ref": "CAT-1"}',
                     '{"dra": {"title": "a", "title": "b"}}', '[{"k": 1, "k": 2}]'):
            with self.subTest(text=text), self.assertRaisesRegex(PlanError, "duplicate JSON member"):
                loads_strict(text)
        with self.assertRaisesRegex(PlanError, "non-standard"):
            loads_strict('{"number": NaN}')
        self.assertEqual(loads_strict('{"a": {"b": [1, 2]}}'), {"a": {"b": [1, 2]}})

    def test_cli_parses_inputs_strictly(self):
        # CLI level: validate mode (no database driver) must refuse a duplicate-member manifest.
        import json as _json
        import tempfile
        import s8_aquatic_load
        with tempfile.TemporaryDirectory() as td:
            exp_path = pathlib.Path(td) / "export.json"
            exp_path.write_text(_json.dumps(export()), encoding="utf-8")
            good = _json.dumps(manifest())
            dup = good[:-1] + ', "catalog_mapping_ref": "CAT-1"}'
            man_path = pathlib.Path(td) / "manifest.json"
            man_path.write_text(dup, encoding="utf-8")
            with self.assertRaisesRegex(PlanError, "duplicate JSON member"):
                s8_aquatic_load.main(["--export", str(exp_path), "--manifest", str(man_path), "--mode", "validate"])

    def test_member_hidden_suppression_must_be_live(self):
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(member_hidden_suppressed=False))
        m = manifest()
        m["staging_disposition"]["member_hidden_metadata"] = "AUTHORIZED"
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_original_role_and_candidate_binding_required(self):
        for mutate in (lambda r: r.update(original_role="BOUND"),
                       lambda r: r.pop("candidate_id"),
                       lambda r: r.update(original_line_sha256="nothex"),
                       lambda r: r.pop("source_position"),
                       lambda r: r.pop("derivative_line_sha256")):
            e = export()
            mutate(e["records"][1])  # R2: REUSED_S7 POINT
            with self.subTest(mutate=mutate), self.assertRaises(PlanError):
                build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_event_identity_never_merges_by_station_label(self):
        e = export()
        e["events"].append(_event("EV-1b", "ST-1", "2009-02-16", "S-1b", "L-1b"))
        e["records"].append(_rec("R7", "EV-1b", "AN-A", "POINT", "0.2", line=7))
        m = manifest()
        m["occurrence_bindings"]["R7"] = _bind("R7", "synthetic_a")
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(len({x["source_event_key"] for x in p.events}), 2)
        e["events"][-1].update(sample_label="S-1", lab_id="L-1")  # same identity twice
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, m, snap())

    def test_inverted_depth_range_refused(self):
        # luna M4 P2
        e = export()
        e["events"][0]["depth_top_printed"], e["events"][0]["depth_bottom_printed"] = "0.10", "0.00"
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_depth_must_be_mbgs(self):
        e = export()
        e["events"][0]["depth_reference"] = "below water surface"
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_overlap_adjudication_required_and_pinned_even_with_site(self):
        # Leg 1a M1 P2-1: with site_id set, an empty same-site screen must not clear the load.
        for key in ("overlap_disposition_ref", "overlap_candidate_list_sha256"):
            m = manifest()
            m.pop(key)
            with self.assertRaises(PlanError):
                build_plan(export(), EXPORT_SHA, m, snap())
            e = export()
            e["approvals"].pop(key)
            with self.assertRaises(PlanError):
                build_plan(e, EXPORT_SHA, manifest(), snap())
        for blank in ("   ", 7):  # Leg 1a M2 P3-A: same blank/non-string ref on both inputs
            m, e = manifest(), export()
            m["overlap_disposition_ref"] = e["approvals"]["overlap_disposition_ref"] = blank
            with self.assertRaises(PlanError):
                build_plan(e, EXPORT_SHA, m, snap())
        m = manifest()
        m["overlap_candidate_list_sha256"] = "not-a-hash"
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, m, snap())
        e = export()
        e["approvals"]["overlap_disposition_ref"] = "AQ-OVL-OTHER"
        with self.assertRaises(PlanError):  # unrelated refs on the two inputs
            build_plan(e, EXPORT_SHA, manifest(), snap())
        e = export()
        e["approvals"]["overlap_candidate_list_sha256"] = "b" * 64
        with self.assertRaises(PlanError):  # different pinned candidate lists
            build_plan(e, EXPORT_SHA, manifest(), snap())
        p1 = build_plan(export(), EXPORT_SHA, manifest(), snap()).sha256()
        m2, e2 = manifest(), export()
        m2["overlap_candidate_list_sha256"] = e2["approvals"]["overlap_candidate_list_sha256"] = "c" * 64
        self.assertNotEqual(p1, build_plan(e2, EXPORT_SHA, m2, snap()).sha256())

    def test_no_site_skips_site_screen(self):
        m = manifest()
        m["dra"]["site_id"] = None
        rows = [{"event_date": "2009-02-16", "substance_key": "synthetic_a", "unit": "mg/kg",
                 "value": "0.05", "detection_limit": None}]
        p = build_plan(export(), EXPORT_SHA, m, snap())
        self.assertEqual(p.counts()["measurements_insert"], 2)
        e = export()
        e["approvals"].pop("overlap_disposition_ref")
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, m, snap(site_non_s8_rows=rows))

    def test_plan_hash_binds_inputs_and_catalog_rows(self):
        base = build_plan(export(), EXPORT_SHA, manifest(), snap()).sha256()
        m = manifest()
        m["bound_semantics"]["ref"] = "AQ-B4-OTHER"   # same generated rows, different approved input
        self.assertNotEqual(base, build_plan(export(), EXPORT_SHA, m, snap()).sha256())
        m = manifest()
        m["aquatic_response_sha256"] = "9" * 64
        self.assertNotEqual(base, build_plan(export(), EXPORT_SHA, m, snap()).sha256())
        rows = copy.deepcopy(SUB_ROWS)
        rows["synthetic_a"]["display_name"] = "A renamed"
        self.assertNotEqual(base, build_plan(export(), EXPORT_SHA, manifest(), snap(substance_rows=rows)).sha256())

    def test_public_deleted_or_mismatched_dra_refused(self):
        live = dict(LIVE_DRA)
        self.assertFalse(build_plan(export(), EXPORT_SHA, manifest(), snap(dra=dict(live))).create_dra)
        for change in ({"public": True}, {"is_deleted": True}, {"title": "other"}, {"consumer_hold_ref": None},
                       {"statistics_mode": "S1"}):
            with self.subTest(change=change), self.assertRaises(PlanError):
                build_plan(export(), EXPORT_SHA, manifest(), snap(dra={**live, **change}))
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(dra=dict(live), dra_foreign_rows=1))

    def test_active_grant_refused(self):
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(active_grants_on_dra=1))

    def test_replay_matches_and_conflict_rejects(self):
        first = build_plan(export(), EXPORT_SHA, manifest(), snap())
        st = loaded_state(first)
        changed = {k: {**v, "station_id": "OTHER"} for k, v in st["existing_station_keys"].items()}
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**{**st, "existing_station_keys": changed}))
        replay = build_plan(export(), EXPORT_SHA, manifest(), snap(**st))
        self.assertEqual(replay.counts()["measurements_insert"], 0)
        self.assertEqual(replay.counts()["samples_insert"], 0)
        self.assertEqual(len(replay.matched), 2)
        bad = copy.deepcopy(st["existing_occurrences"])
        next(iter(bad.values()))["source_adjudication_ref"] = "DIFFERENT"
        # A content conflict on a loaded key refuses the whole operation (reconciliation).
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**{**st, "existing_occurrences": bad}))
        moved = copy.deepcopy(st["existing_event_keys"])
        next(iter(moved.values()))["event_date"] = "2009-02-18"
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**{**st, "existing_event_keys": moved}))

    def test_matched_occurrence_still_verifies_event_and_station(self):
        first = build_plan(export(), EXPORT_SHA, manifest(), snap())
        st = loaded_state(first)
        drifted = {k: {**v, "event_date": "2009-02-18"} for k, v in st["existing_event_keys"].items()}
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**{**st, "existing_event_keys": drifted}))
        moved = {k: {**v, "source_dra_id": "00000000-0000-4000-8000-000000000999"}
                 for k, v in st["existing_station_keys"].items()}
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**{**st, "existing_station_keys": moved}))

    def test_corrected_export_reclassifying_loaded_value_to_na_is_refused(self):
        st = loaded_state(build_plan(export(), EXPORT_SHA, manifest(), snap()))
        e = export()
        r2 = next(r for r in e["records"] if r["occurrence_id"] == "R2")
        r2.update(role="NOT_ANALYZED", original_role="NOT_ANALYZED", number=None, printed_text="NA")
        r2.pop("unit")
        m = manifest()
        del m["occurrence_bindings"]["R2"]  # an NA record takes no measurement binding
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            build_plan(e, EXPORT_SHA, m, snap(**st))
        # The same holds when NA coverage is permitted: the loaded MEASURED position (and measurement) is never
        # silently turned into a NOT_ANALYZED position.
        e["approvals"].update(d1_destination_ref="D1", na_record_permission_ref="NA-PERM")
        m.update(d1_destination_ref="D1", na_record_permission_ref="NA-PERM")
        with self.assertRaisesRegex(PlanError, "no longer authorized|differs from the current interchange"):
            build_plan(e, EXPORT_SHA, m, snap(**st))

    def test_corrected_export_dropping_loaded_key_is_refused(self):
        st = loaded_state(build_plan(export(), EXPORT_SHA, manifest(), snap()))
        e = export()
        e["records"] = [r for r in e["records"] if r["occurrence_id"] != "R1"]
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, manifest(), snap(**st))

    def test_loaded_bound_no_longer_authorized_is_refused(self):
        st = loaded_state(build_plan(export(), EXPORT_SHA, manifest(), snap()))
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, manifest(bounds=False), snap(**st))

    def test_non_s8_site_match_is_review_candidate_regardless_of_censoring(self):
        rows = [{"event_date": "2009-02-16", "substance_key": "synthetic_a", "unit": "mg/kg",
                 "value": "0.05", "detection_limit": None}]
        p = build_plan(export(), EXPORT_SHA, manifest(), snap(site_non_s8_rows=rows))
        self.assertEqual([r["occurrence"] for r in p.review_candidates], [f"{NS}:R1"])
        self.assertNotIn(f"{NS}:R1", [m["source_occurrence_id"] for m in p.measurements])

    def test_unit_normalized_before_site_match(self):
        rows = [{"event_date": "2009-02-16", "substance_key": "synthetic_a", "unit": "ug/kg",
                 "value": "50", "detection_limit": None}]
        p = build_plan(export(), EXPORT_SHA, manifest(), snap(site_non_s8_rows=rows))
        self.assertEqual([r["occurrence"] for r in p.review_candidates], [f"{NS}:R1"])
        rows[0]["value"] = "51"
        self.assertEqual(build_plan(export(), EXPORT_SHA, manifest(), snap(site_non_s8_rows=rows)).review_candidates, [])
        rows[0].update(unit="ng/g", value="50")  # equivalent alias of ug/kg
        p = build_plan(export(), EXPORT_SHA, manifest(), snap(site_non_s8_rows=rows))
        self.assertEqual([r["occurrence"] for r in p.review_candidates], [f"{NS}:R1"])

    def test_impossible_calendar_date_is_deferred(self):
        e = export()
        e["events"][0]["iso_date"] = "2009-02-31"
        # Fresh DRA and nothing loadable: refused, never an empty release-controlled DRA (luna M13 P2).
        with self.assertRaisesRegex(PlanError, "no loadable measurements"):
            build_plan(e, EXPORT_SHA, manifest(), snap())
        # Existing DRA: the deferral is reported and nothing is written.
        p = build_plan(e, EXPORT_SHA, manifest(), snap(dra=dict(LIVE_DRA)))
        self.assertEqual(p.counts()["measurements_insert"], 0)
        self.assertFalse(p.create_dra)
        self.assertIn("NO_SOURCE_BACKED_EXACT_DATE", [d["reason"] for d in p.deferred])

    def test_empty_cohort_never_creates_dra(self):
        # Every mapped substance absent from the catalog -> nothing loadable -> no DRA creation (luna M13 P2).
        # (An unmapped analyte that still carries a binding is refused earlier, as an inconsistent manifest.)
        m = manifest()
        with self.assertRaisesRegex(PlanError, "no loadable measurements"):
            build_plan(export(), EXPORT_SHA, m, snap(substances={}, substance_rows={}))
        m["substance_map"] = {"AN-NOTHING": "synthetic_a"}
        with self.assertRaisesRegex(PlanError, "route_to_key"):
            build_plan(export(), EXPORT_SHA, m, snap())
        # The same cohort with something loadable still creates the DRA.
        self.assertTrue(build_plan(export(), EXPORT_SHA, manifest(), snap()).create_dra)

    def test_caveat_must_state_basis_gap(self):
        m = manifest()
        m["dra"]["release_caveat"] = "Some other caveat."
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_substance_must_exist_never_created(self):
        p = build_plan(export(), EXPORT_SHA, manifest(), snap(substances={"synthetic_a": "id-a"}))
        self.assertIn("SUBSTANCE_NOT_IN_CATALOG", [r["reason"] for r in p.rejected])

    def test_member_audience_or_s1_refused(self):
        for path, value in ((("staging_disposition", "audience"), "members"),
                            (("staging_disposition", "statistics_mode"), "S1")):
            m = manifest()
            m[path[0]][path[1]] = value
            with self.subTest(path=path), self.assertRaises(PlanError):
                build_plan(export(), EXPORT_SHA, m, snap())

    def test_bound_without_less_than_refused(self):
        e = export()
        e["records"][0]["bound_kind"] = "GREATER_THAN"
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_plan_hash_is_deterministic(self):
        a = build_plan(export(), EXPORT_SHA, manifest(), snap()).sha256()
        e = export()
        e["records"].reverse()
        self.assertEqual(a, build_plan(e, EXPORT_SHA, manifest(), snap()).sha256())


class BindingTests(unittest.TestCase):
    """Granted-permission ref, per-record catalog binding, fresh-overlap and loader pins."""

    def test_granted_permission_needs_a_ref(self):
        for bad in (None, "", "   "):
            e = export()
            if bad is None:
                e["approvals"].pop("load_permission_ref")
            else:
                e["approvals"]["load_permission_ref"] = bad
            with self.subTest(ref=bad), self.assertRaisesRegex(PlanError, "load_permission_ref"):
                build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_occurrence_binding_written_into_notes(self):
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())
        by_occ = {m["source_occurrence_id"].split(":")[1]: m for m in p.measurements}
        self.assertIn(f"catalog mapping: CAT-1#R1 (decision sha256 {DECISION_SHA}); {QUAL}", by_occ["R1"]["notes"])
        self.assertIn(f"catalog mapping: CAT-1#R2 (decision sha256 {DECISION_SHA}); {QUAL}", by_occ["R2"]["notes"])

    def test_binding_route_must_match_substance_map(self):
        m = manifest()
        m["occurrence_bindings"]["R1"]["route_to_key"] = "synthetic_b"
        with self.assertRaisesRegex(PlanError, "route_to_key"):
            build_plan(export(), EXPORT_SHA, m, snap())
        # N1 contract 11.2 (supersedes the C1-era rule "checked for every bound record, also one that is deferred"):
        # a binding on a record that is DEFERRED this time (R5: located station) writes nothing, so it is accepted and
        # reported unused, even with a mismatched route; it is validated again whenever the record becomes loadable.
        m = manifest()
        m["occurrence_bindings"]["R5"] = _bind("R5", "synthetic_b")
        p = build_plan(export(), EXPORT_SHA, m, snap())
        self.assertIn(f"{NS}:R5", p.unused_bindings)
        self.assertNotIn(f"{NS}:R5", [x["source_occurrence_id"] for x in p.measurements])
        m["occurrence_bindings"]["R5"] = _bind("R5", "synthetic_a")
        self.assertTrue(build_plan(export(), EXPORT_SHA, m, snap()).measurements)

    def test_bindings_checked_before_permission_and_in_validate_mode(self):
        # A candidate pinned for adjudication (load permission false) is already checked for binding consistency.
        import json as _json
        import tempfile
        import s8_aquatic_load
        e = export()
        e["approvals"]["load_permission"] = False
        e["approvals"].pop("load_permission_ref")
        m = manifest()
        m["occurrence_bindings"]["R1"]["route_to_key"] = "synthetic_b"
        with self.assertRaisesRegex(PlanError, "route_to_key"):
            build_plan(e, EXPORT_SHA, m, snap())
        with tempfile.TemporaryDirectory() as td:
            exp_path = pathlib.Path(td) / "export.json"
            exp_path.write_text(_json.dumps(e), encoding="utf-8")
            man_path = pathlib.Path(td) / "manifest.json"
            man_path.write_text(_json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(PlanError, "route_to_key"):
                s8_aquatic_load.main(["--export", str(exp_path), "--manifest", str(man_path), "--mode", "validate"])

    def test_validate_mode_requires_complete_bindings(self):
        import contextlib
        import io
        import json as _json
        import tempfile
        import s8_aquatic_load
        from s8_load_plan import unbound_mapped_occurrences
        e = export()
        with tempfile.TemporaryDirectory() as td:
            exp_path = pathlib.Path(td) / "export.json"
            raw = _json.dumps(e).encode("utf-8")
            exp_path.write_bytes(raw)
            import hashlib
            for drop, want in ((None, 0), ("R2", 2)):
                m = manifest()
                m["export_sha256"] = hashlib.sha256(raw).hexdigest()
                # every MAPPED record must be bound, also ones deferred this time (R4/R5)
                m["occurrence_bindings"].update(R4=_bind("R4", "synthetic_a"), R5=_bind("R5", "synthetic_a"))
                if drop:
                    del m["occurrence_bindings"][drop]
                man_path = pathlib.Path(td) / "manifest.json"
                man_path.write_text(_json.dumps(m), encoding="utf-8")
                with self.subTest(drop=drop), contextlib.redirect_stdout(io.StringIO()):
                    argv = ["--export", str(exp_path), "--manifest", str(man_path), "--mode", "validate"]
                    if drop:   # a mapped MEASURED record without its binding: refused whole (CLI exit 3)
                        with self.assertRaisesRegex(PlanError, "without a per-occurrence binding"):
                            s8_aquatic_load.main(argv)
                    else:
                        self.assertEqual(s8_aquatic_load.main(argv), want)
        from s8_load_plan import unused_bindings
        m = manifest()
        # N1 11.2 (supersedes the pre-N1 rule that every MAPPED record needed a binding): a binding is required
        # only for records whose kind_of() is MEASURED. R4/R5 are DEFERRED (undated event / located station), so
        # their bindings are optional and unused; R6 is unmapped and R3 NOT_ANALYZED, so they need none either.
        self.assertEqual(unbound_mapped_occurrences(export(), m), [])
        del m["occurrence_bindings"]["R2"]
        self.assertEqual(unbound_mapped_occurrences(export(), m), ["R2"])   # MEASURED + mapped + unbound
        m = manifest()
        m["occurrence_bindings"].update(R4=_bind("R4", "synthetic_a"), R5=_bind("R5", "synthetic_a"))
        self.assertEqual(unbound_mapped_occurrences(export(), m), [])
        self.assertEqual(unused_bindings(export(), m), ["R4", "R5"])         # accepted, unused, reported

    def test_hex_pins_refuse_trailing_newline(self):
        for key, val in (("overlap_fresh_snapshot_sha256", "e" * 64 + "\n"), ("loader_git_sha", "0" * 40 + "\n")):
            m = manifest()
            m[key] = val
            with self.subTest(key=key), self.assertRaises(PlanError):
                build_plan(export(), EXPORT_SHA, m, snap())
        m = manifest()
        m["occurrence_bindings"]["R1"]["decision_sha256"] = DECISION_SHA + "\n"
        with self.assertRaises(PlanError):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_not_analyzed_never_bound(self):
        # A measurement-style binding on a NOT_ANALYZED record that WILL be written (NA permission present) is refused
        # (9.6: only display_only is accepted) ...
        e, m = with_refs(export(), manifest(), na=True)
        m["occurrence_bindings"]["R3"] = _bind("R3", "synthetic_a")
        with self.assertRaisesRegex(PlanError, "NOT_ANALYZED"):
            build_plan(e, EXPORT_SHA, m, snap())
        # ... while without NA permission the record is DEFERRED (N1 contract 11.2): accepted, unused, never a measurement.
        m2 = manifest()
        m2["occurrence_bindings"]["R3"] = _bind("R3", "synthetic_a")
        p = build_plan(export(), EXPORT_SHA, m2, snap())
        self.assertIn(f"{NS}:R3", p.unused_bindings)
        self.assertNotIn(f"{NS}:R3", [x["source_occurrence_id"] for x in p.measurements])

    def test_missing_binding_rejects_only_that_row(self):
        # N1 (codex sol P2; contract 11.2/14.1) supersedes the C1-era partial rejection: a mapped MEASURED record
        # without its own binding refuses the WHOLE operation; nothing is partially loaded.
        m = manifest()
        del m["occurrence_bindings"]["R2"]
        with self.assertRaisesRegex(PlanError, "without a per-occurrence binding"):
            build_plan(export(), EXPORT_SHA, m, snap())
        from s8_load_plan import validate_bindings
        with self.assertRaisesRegex(PlanError, "without a per-occurrence binding"):
            validate_bindings(export(), m)

    def test_invalid_bindings_refused(self):
        variants = (lambda b: b.clear(), lambda b: b.update(R9=_bind("R9", "synthetic_a")),
                    lambda b: b["R1"].update(qualification=" "), lambda b: b["R1"].pop("catalog_mapping_ref"),
                    lambda b: b["R1"].pop("route_to_key"), lambda b: b["R1"].update(decision_sha256="abc"),
                    lambda b: b.update(R1="CAT-1"))
        for i, mutate in enumerate(variants):
            m = manifest()
            mutate(m["occurrence_bindings"])
            with self.subTest(variant=i), self.assertRaises(PlanError):
                build_plan(export(), EXPORT_SHA, m, snap())
        m = manifest()
        m["occurrence_bindings"]["R1"]["qualification"] = "AQUATIC_PENDING_QUAL"
        with self.assertRaisesRegex(PlanError, "placeholder"):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_binding_change_after_load_is_not_a_silent_replay(self):
        first = build_plan(export(), EXPORT_SHA, manifest(), snap())
        replay = build_plan(export(), EXPORT_SHA, manifest(), snap(**loaded_state(first)))
        self.assertEqual(replay.counts()["pre_existing_matched"], 2)
        m = manifest()
        m["occurrence_bindings"]["R1"]["catalog_mapping_ref"] = "CAT-2#R1"
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            build_plan(export(), EXPORT_SHA, m, snap(**loaded_state(first)))

    def test_fresh_overlap_and_loader_pins_required(self):
        for key, bad in (("overlap_fresh_snapshot_sha256", None), ("overlap_substantive_sha256", "abc"),
                         ("overlap_recheck_sha256", None), ("overlap_recheck_sha256", "7" * 63),
                         ("loader_git_sha", "0" * 39), ("loader_git_sha", "G" * 40)):
            m = manifest()
            if bad is None:
                m.pop(key)
            else:
                m[key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(PlanError):
                build_plan(export(), EXPORT_SHA, m, snap())


D1_REF = "AQ-D1#NA_COVERAGE"
NA_REF = "AQ-NA-PERM-1"
PT_REF = "AQ-PRINTED-THRESHOLD-1"


def with_refs(e: dict, m: dict, na: bool = True, pt: bool = False, d1: bool = True) -> tuple[dict, dict]:
    """N1 refs carried in the interchange approvals and mirrored (equal) in the manifest. When the fixture bound
    R1 becomes PRINTED_LESS_THAN (threshold ref, bounds not authorized), its measurement binding is dropped:
    such a record accepts only a display_only binding (9.6)."""
    if pt and not m["bound_semantics"]["load_bounds_authorized"]:
        m["occurrence_bindings"].pop("R1", None)
    for k, on, v in (("d1_destination_ref", d1, D1_REF), ("na_record_permission_ref", na, NA_REF),
                     ("printed_threshold_representation_ref", pt, PT_REF)):
        if on:
            e["approvals"][k] = v
            m[k] = v
    return e, m


def kinds_of(plan) -> dict:
    return {p["source_occurrence_id"].split(":")[1]: p["position_kind"] for p in plan.positions}


def na_only_packet(n: int = 2) -> tuple[dict, dict]:
    """Positions-only source-local packet (14.1): NA records only, empty catalog inputs."""
    e = export()
    e["records"] = [_rec(f"N{i}", "EV-1", "AN-A", "NOT_ANALYZED", None, line=20 + i) for i in range(n)]
    m = manifest()
    m.update(substance_map={}, occurrence_bindings={}, catalog_mapping_ref=None)
    return with_refs(e, m, na=True)


def plt_only_packet() -> tuple[dict, dict]:
    e = export()
    e["records"] = [_rec("P1", "EV-1", "AN-A", "BOUND", "0.050", line=30),
                    _rec("P2", "EV-1", "AN-B", "BOUND", "1.5", line=31)]
    m = manifest(bounds=False)
    m.update(substance_map={}, occurrence_bindings={}, catalog_mapping_ref=None)
    return with_refs(e, m, na=False, pt=True)


class CoverageTests(unittest.TestCase):
    """N1 coverage contract r14 planner rules (sections 6, 7, 9.5-9.7, 10.6, 11.2, 12.1, 12.5, 13.1-13.3, 14.1).
    Synthetic only; each rule is tested from both sides where a passing side exists."""

    # --- kind_of: deferral first, refs gate only their kinds -----------------------------------------
    def test_deferral_is_decided_before_kind(self):
        from s8_load_plan import kind_of
        e, m = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        e["records"] += [_rec("NA2", "EV-2", "AN-A", "NOT_ANALYZED", None, line=40),   # undated event
                         _rec("NA3", "EV-3", "AN-A", "NOT_ANALYZED", None, line=41),   # located station
                         _rec("B2", "EV-2", "AN-A", "BOUND", "0.2", line=42)]
        rec = {r["occurrence_id"]: r for r in e["records"]}
        self.assertEqual(kind_of(rec["NA2"], e, m), ("DEFERRED", "NO_SOURCE_BACKED_EXACT_DATE"))
        self.assertEqual(kind_of(rec["NA3"], e, m), ("DEFERRED", "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE"))
        self.assertEqual(kind_of(rec["B2"], e, m), ("DEFERRED", "NO_SOURCE_BACKED_EXACT_DATE"))
        # Two-sided: the same kinds on a loadable event become positions.
        self.assertEqual(kind_of(rec["R3"], e, m), ("NOT_ANALYZED", None))
        self.assertEqual(kind_of(rec["R1"], e, m), ("PRINTED_LESS_THAN", None))
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(kinds_of(p), {"R1": "PRINTED_LESS_THAN", "R2": "MEASURED", "R3": "NOT_ANALYZED"})
        deferred = {d["occurrence"].split(":")[1]: (d["reason"], d["role"]) for d in p.deferred}
        self.assertEqual(deferred["NA2"], ("NO_SOURCE_BACKED_EXACT_DATE", "NOT_ANALYZED"))
        self.assertEqual(deferred["NA3"], ("LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE", "NOT_ANALYZED"))
        self.assertEqual(deferred["B2"], ("NO_SOURCE_BACKED_EXACT_DATE", "BOUND"))
        self.assertEqual(sorted(x.split(":")[1] for x in p.na_coverage), ["NA2", "NA3", "R3"])

    def test_refs_gate_only_their_kinds(self):
        # NA permission only: NA becomes a position, the unauthorized bound stays deferred.
        e, m = with_refs(export(), manifest(bounds=False), na=True, pt=False)
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(kinds_of(p), {"R2": "MEASURED", "R3": "NOT_ANALYZED"})
        self.assertIn({"occurrence": f"{NS}:R1", "reason": "BOUND_B4_OR_DISPOSITION_UNRESOLVED", "role": "BOUND"},
                      p.deferred)
        # Threshold permission only: the bound becomes PRINTED_LESS_THAN, NA stays deferred (13.3).
        e, m = with_refs(export(), manifest(bounds=False), na=False, pt=True)
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(kinds_of(p), {"R1": "PRINTED_LESS_THAN", "R2": "MEASURED"})
        self.assertIn({"occurrence": f"{NS}:R3", "reason": "NA_PERMISSION_ABSENT", "role": "NOT_ANALYZED"},
                      p.deferred)
        self.assertEqual(p.na_coverage, [f"{NS}:R3"])
        # B4 ESTABLISHED + load_bounds_authorized wins over the threshold ref: a measurement, not a position.
        e, m = with_refs(export(), manifest(bounds=True), na=False, pt=True)
        self.assertEqual(kinds_of(build_plan(e, EXPORT_SHA, m, snap())), {"R1": "MEASURED", "R2": "MEASURED"})
        # No refs (pre-N1 inputs): exactly today's rows, plus their MEASURED positions.
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())
        self.assertEqual(kinds_of(p), {"R1": "MEASURED", "R2": "MEASURED"})
        self.assertEqual(p.inputs["na_record_permission_ref"], None)
        self.assertEqual(p.inputs["d1_destination_ref"], None)

    def test_refs_are_mirrored_and_need_the_destination_ref(self):
        e, m = with_refs(export(), manifest(), na=True, d1=False)
        with self.assertRaisesRegex(PlanError, "d1_destination_ref"):
            build_plan(e, EXPORT_SHA, m, snap())
        for side in ("manifest", "interchange"):
            e, m = with_refs(export(), manifest(), na=True)
            if side == "manifest":
                m.pop("na_record_permission_ref")
            else:
                e["approvals"]["na_record_permission_ref"] = "AQ-NA-OTHER"
            with self.subTest(side=side), self.assertRaisesRegex(PlanError, "does not match the manifest"):
                build_plan(e, EXPORT_SHA, m, snap())
        e, m = with_refs(export(), manifest(), na=True)
        e["approvals"]["na_record_permission_ref"] = m["na_record_permission_ref"] = "  "
        with self.assertRaisesRegex(PlanError, "non-blank"):
            build_plan(e, EXPORT_SHA, m, snap())
        e, m = with_refs(export(), manifest(), na=True)
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual((p.inputs["d1_destination_ref"], p.inputs["na_record_permission_ref"],
                          p.inputs["printed_threshold_representation_ref"]), (D1_REF, NA_REF, None))

    # --- parents, invariant, backfill ----------------------------------------------------------------
    def test_not_analyzed_position_never_carries_a_unit(self):
        """P3-7: an NA record whose interchange row carries a unit still plans printed_unit NULL (the unit belongs
        to no value). Two-sided: a PRINTED_LESS_THAN record's unit is kept."""
        e, m = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        rec = _rec("NU1", "EV-1", "AN-B", "NOT_ANALYZED", None, line=60)
        rec["unit"] = "mg/kg"
        e["records"].append(rec)
        p = build_plan(e, EXPORT_SHA, m, snap())
        rows = {x["source_occurrence_id"].split(":")[1]: x for x in p.positions}
        self.assertEqual((rows["NU1"]["position_kind"], rows["NU1"]["printed_unit"], rows["NU1"]["printed_threshold"]),
                         ("NOT_ANALYZED", None, None))
        self.assertEqual((rows["R1"]["position_kind"], rows["R1"]["printed_unit"]), ("PRINTED_LESS_THAN", "mg/kg"))

    def test_na_only_event_creates_parents(self):
        e, m = with_refs(export(), manifest(), na=True)
        e["stations"].append({"station_key": "ST-4", "station_label": "Synthetic 4", "location": {"state": "unlocated"}})
        e["events"].append(_event("EV-4", "ST-4", "2009-03-01", "S-4", "L-4"))
        e["records"].append(_rec("R8", "EV-4", "AN-A", "NOT_ANALYZED", None, line=8))
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertIn(f"{NS}:ST-4", [s["source_station_key"] for s in p.samples])
        r8 = next(x for x in p.positions if x["source_occurrence_id"] == f"{NS}:R8")
        self.assertIn(r8["source_event_key"], [ev["source_event_key"] for ev in p.events])
        self.assertEqual((r8["printed_text"], r8["printed_threshold"], r8["printed_unit"], r8["substance_key"]),
                         ("NA", None, None, None))
        # Two-sided: without the NA permission the NA-only event creates nothing.
        e2 = copy.deepcopy(e)
        m2 = copy.deepcopy(m)
        for k in ("na_record_permission_ref", "d1_destination_ref"):
            e2["approvals"].pop(k)
            m2.pop(k)
        p2 = build_plan(e2, EXPORT_SHA, m2, snap())
        self.assertNotIn(f"{NS}:ST-4", [s["source_station_key"] for s in p2.samples])
        # A positions-only operation may create the DRA (at least one position is inserted) ...
        e3, m3 = na_only_packet()
        p3 = build_plan(e3, EXPORT_SHA, m3, snap())
        self.assertTrue(p3.create_dra)
        self.assertEqual((len(p3.measurements), len(p3.positions)), (0, 2))
        # ... but never an empty one.
        for k in ("na_record_permission_ref", "d1_destination_ref"):
            e3["approvals"].pop(k)
            m3.pop(k)
        with self.assertRaisesRegex(PlanError, "no loadable measurements or source positions"):
            build_plan(e3, EXPORT_SHA, m3, snap())

    def test_measured_position_invariant(self):
        from s8_load_plan import _assert_plan_invariants
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())
        self.assertEqual(sorted(x["source_occurrence_id"] for x in p.positions if x["position_kind"] == "MEASURED"),
                         sorted(x["source_occurrence_id"] for x in p.measurements))
        for x in p.positions:
            m = next(mm for mm in p.measurements if mm["source_occurrence_id"] == x["source_occurrence_id"])
            self.assertEqual((x["substance_key"], x["source_origin"], x["source_adjudication_ref"],
                              x["release_disposition_ref"], x["source_event_key"]),
                             (m["substance_key"], m["source_origin"], m["source_adjudication_ref"],
                              m["release_disposition_ref"], m["source_event_key"]))
        r2 = next(x for x in p.positions if x["source_occurrence_id"].endswith(":R2"))
        self.assertEqual(r2["interpretation_ref"], f"s7_interp (derivative line sha256 {'e' * 64})")  # REUSED_S7
        for mutate in (lambda q: q.positions.pop(0),                                      # a measurement unpositioned
                       lambda q: q.positions.append(dict(q.positions[0])),               # two positions, one key
                       lambda q: q.positions[0].update(substance_key="synthetic_b"),     # substance differs
                       lambda q: q.positions[0].update(source_adjudication_ref="X")):    # provenance differs
            q = build_plan(export(), EXPORT_SHA, manifest(), snap())
            mutate(q)
            with self.subTest(mutate=mutate), self.assertRaisesRegex(PlanError, "invariant"):
                _assert_plan_invariants(q)

    def test_backfill_of_loaded_measurements_without_positions(self):
        first = build_plan(export(), EXPORT_SHA, manifest(), snap())
        st = loaded_state(first)
        st["existing_positions"] = {}   # loaded before the migration (C1 / PCB4)
        p = build_plan(export(), EXPORT_SHA, manifest(), snap(**st))
        c = p.counts()
        self.assertEqual((c["measurements_insert"], c["pre_existing_matched"], c["positions_insert_measured"],
                          c["positions_matched"], c["samples_insert"], c["events_insert"]), (0, 2, 2, 0, 0, 0))
        # Once backfilled, a replay adds nothing.
        q = build_plan(export(), EXPORT_SHA, manifest(), snap(**loaded_state(first)))
        self.assertEqual((q.counts()["positions_insert"], q.counts()["positions_matched"]), (0, 2))

    # --- replay / stale -------------------------------------------------------------------------------
    def test_position_replay_matches_and_stale_refuses(self):
        e, m = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        first = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(kinds_of(first), {"R1": "PRINTED_LESS_THAN", "R2": "MEASURED", "R3": "NOT_ANALYZED"})
        st = loaded_state(first)
        replay = build_plan(e, EXPORT_SHA, m, snap(**st))
        c = replay.counts()
        self.assertEqual((c["positions_insert"], c["positions_matched"], c["positions_update"],
                          c["samples_insert"], c["events_insert"]), (0, 3, 0, 0, 0))
        self.assertEqual(replay.positions_matched, [{"occurrence": f"{NS}:R1", "position_kind": "PRINTED_LESS_THAN"},
                                                    {"occurrence": f"{NS}:R2", "position_kind": "MEASURED"},
                                                    {"occurrence": f"{NS}:R3", "position_kind": "NOT_ANALYZED"}])
        # Full-field equality: any differing field of a loaded position refuses the operation.
        for occ, field_, value in (("R3", "printed_text", "n/a"), ("R3", "notes", "changed"),
                                   ("R1", "printed_threshold", "0.051"), ("R2", "measurement_occurrence", None),
                                   ("R3", "substance_key", "synthetic_a")):
            bad = copy.deepcopy(st)
            bad["existing_positions"][f"{NS}:{occ}"][field_] = value
            with self.subTest(field=field_), self.assertRaisesRegex(PlanError, "differs from the current interchange"):
                build_plan(e, EXPORT_SHA, m, snap(**bad))
        # Numbers compare as numbers (DB numeric scale is not a difference).
        ok = copy.deepcopy(st)
        ok["existing_positions"][f"{NS}:R1"]["printed_threshold"] = Decimal("0.0500")
        self.assertEqual(build_plan(e, EXPORT_SHA, m, snap(**ok)).counts()["positions_matched"], 3)
        # A loaded position no longer authorized (NA permission withdrawn) is stale.
        e2, m2 = with_refs(export(), manifest(bounds=False), na=False, pt=True)
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            build_plan(e2, EXPORT_SHA, m2, snap(**st))
        # A loaded position whose record disappeared is stale too.
        e3 = copy.deepcopy(e)
        e3["records"] = [r for r in e3["records"] if r["occurrence_id"] != "R3"]
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            build_plan(e3, EXPORT_SHA, m, snap(**st))

    def test_plan_hash_binds_positions(self):
        e, m = with_refs(export(), manifest(), na=True)
        base = build_plan(e, EXPORT_SHA, m, snap()).sha256()
        e2 = copy.deepcopy(e)
        next(r for r in e2["records"] if r["occurrence_id"] == "R3")["printed_text"] = "N/A"
        self.assertNotEqual(base, build_plan(e2, EXPORT_SHA, m, snap()).sha256())
        e3 = copy.deepcopy(e)
        next(r for r in e3["records"] if r["occurrence_id"] == "R3")["source_position"]["row_index"] = 77
        self.assertNotEqual(base, build_plan(e3, EXPORT_SHA, m, snap()).sha256())
        self.assertNotEqual(base, build_plan(export(), EXPORT_SHA, manifest(), snap()).sha256())

    # --- PRINTED_LESS_THAN ----------------------------------------------------------------------------
    def test_printed_threshold_text_number_equality(self):
        e, m = with_refs(export(), manifest(bounds=False), na=False, pt=True)
        p = build_plan(e, EXPORT_SHA, m, snap())
        r1 = next(x for x in p.positions if x["source_occurrence_id"].endswith(":R1"))
        self.assertEqual((r1["printed_text"], r1["printed_threshold"], r1["printed_unit"], r1["substance_key"]),
                         ("<0.050", "0.050", "mg/kg", None))
        self.assertIn("detection-limit meaning not established", r1["notes"])
        self.assertNotIn("detection_limit", r1)
        for text, ok in (("< 0.05", True), ("<0.0500 ", True), ("<0.06", False), ("0.050", False),
                         (" <0.050", False), ("<abc", False), ("<", False)):
            e2 = copy.deepcopy(e)
            next(r for r in e2["records"] if r["occurrence_id"] == "R1")["printed_text"] = text
            with self.subTest(text=text):
                if ok:
                    self.assertTrue(build_plan(e2, EXPORT_SHA, m, snap()).positions)
                else:
                    with self.assertRaises(PlanError):
                        build_plan(e2, EXPORT_SHA, m, snap())
        # The equality is required only where the record becomes PRINTED_LESS_THAN (a deferred bound keeps
        # today's behaviour).
        e3 = copy.deepcopy(export())
        e3["records"][0]["printed_text"] = "<0.06"
        self.assertTrue(build_plan(e3, EXPORT_SHA, manifest(bounds=False), snap()).measurements)

    def test_lifecycle_printed_less_than_to_measured(self):
        e, m = with_refs(export(), manifest(bounds=False), na=False, pt=True)
        first = build_plan(e, EXPORT_SHA, m, snap())
        st = loaded_state(first)
        # After B4: the same interchange records, bounds authorized -> measurement + position update.
        e2, m2 = with_refs(export(), manifest(bounds=True), na=False, pt=True)
        p = build_plan(e2, EXPORT_SHA, m2, snap(**st))
        c = p.counts()
        self.assertEqual((c["measurements_insert"], c["positions_update"], c["positions_insert"],
                          c["positions_matched"]), (1, 1, 0, 1))
        upd = p.positions_update[0]
        self.assertEqual((upd["source_occurrence_id"], upd["position_kind"], upd["printed_threshold"],
                          upd["printed_text"], upd["printed_unit"], upd["substance_key"]),
                         (f"{NS}:R1", "MEASURED", None, "<0.050", "mg/kg", "synthetic_a"))
        # Replay after the correction matches in full.
        st2 = loaded_state(first)
        st2["existing_occurrences"].update({x["source_occurrence_id"]: dict(x) for x in p.measurements})
        st2["existing_positions"][f"{NS}:R1"] = dict(upd, measurement_occurrence=f"{NS}:R1")
        q = build_plan(e2, EXPORT_SHA, m2, snap(**st2))
        self.assertEqual((q.counts()["positions_update"], q.counts()["positions_matched"],
                          q.counts()["measurements_insert"]), (0, 2, 0))
        # Lineage must be unchanged: a different loaded line hash refuses the correction.
        bad = copy.deepcopy(st)
        bad["existing_positions"][f"{NS}:R1"]["original_line_sha256"] = "0" * 64
        with self.assertRaisesRegex(PlanError, "cannot take a new measurement"):
            build_plan(e2, EXPORT_SHA, m2, snap(**bad))
        # A loaded NOT_ANALYZED position never becomes a measurement.
        na = copy.deepcopy(st)
        na["existing_positions"][f"{NS}:R1"]["position_kind"] = "NOT_ANALYZED"
        with self.assertRaisesRegex(PlanError, "cannot take a new measurement"):
            build_plan(e2, EXPORT_SHA, m2, snap(**na))

    # --- label / table id / cell rules -----------------------------------------------------------------
    def test_label_per_column_in_operation_and_against_loaded(self):
        e = export()
        e["records"].append(_rec("R9", "EV-1", "AN-A", "POINT", "0.4", line=9))
        e["records"][-1]["printed_analyte"] = "Analyte A (other print)"
        with self.assertRaisesRegex(PlanError, "two printed labels"):
            build_plan(e, EXPORT_SHA, manifest(), snap())
        e["records"][-1]["printed_analyte"] = "Analyte AN-A"   # same column, same label: accepted
        m = manifest()
        m["occurrence_bindings"]["R9"] = _bind("R9", "synthetic_a")
        self.assertTrue(build_plan(e, EXPORT_SHA, m, snap()).positions)
        st = loaded_state(build_plan(export(), EXPORT_SHA, manifest(), snap()))
        st["existing_positions"][f"{NS}:R1"]["printed_analyte"] = "Analyte A as loaded"
        with self.assertRaisesRegex(PlanError, "two printed labels.*already-loaded"):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**st))

    def test_missing_not_analyzed_text_refused(self):
        for bad in (None, "", "   ", 5):
            e = export()
            r3 = next(r for r in e["records"] if r["occurrence_id"] == "R3")
            if bad is None:
                r3.pop("printed_text")
            else:
                r3["printed_text"] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(PlanError, "printed_text"):
                build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_table_id_rule(self):
        from s8_load_plan import source_analyte_id, source_table_id
        import hashlib
        tid = source_table_id(NS, 39, "Table 6")
        self.assertEqual(tid, f"{NS}:p39:t{hashlib.sha256(b'Table 6').hexdigest()[:16]}")
        self.assertEqual(source_analyte_id(4), "s8:col:4")
        # The same table yields the same id across two interchanges (different occurrences, same page/label).
        a, b = export(), export()
        for x, occ in ((a, "C1-A"), (b, "PCB4-B")):
            x["records"] = [_rec(occ, "EV-1", "AN-A", "POINT", "0.3", line=5, page=39, table="Table 6", col=4)]
        ma, mb = manifest(), manifest()
        ma["occurrence_bindings"] = {"C1-A": _bind("C1-A", "synthetic_a")}
        mb["occurrence_bindings"] = {"PCB4-B": _bind("PCB4-B", "synthetic_a")}
        ta = build_plan(a, EXPORT_SHA, ma, snap()).positions[0]["source_table_id"]
        tb = build_plan(b, EXPORT_SHA, mb, snap()).positions[0]["source_table_id"]
        self.assertEqual((ta, tb), (tid, tid))
        # 13.1: two DIFFERENT occurrences in one cell are refused, within the operation ...
        e = export()
        e["records"].append(_rec("R9", "EV-1", "AN-A", "POINT", "0.4", line=1))   # R1's cell
        with self.assertRaisesRegex(PlanError, "already holds another occurrence within the operation"):
            build_plan(e, EXPORT_SHA, manifest(), snap())
        # ... and against loaded positions; a replayed occurrence at its own cell is not a duplicate.
        st = loaded_state(build_plan(export(), EXPORT_SHA, manifest(), snap()))
        self.assertEqual(build_plan(export(), EXPORT_SHA, manifest(), snap(**st)).counts()["positions_matched"], 2)
        e = export()
        r1 = next(r for r in e["records"] if r["occurrence_id"] == "R1")
        r1["occurrence_id"] = "R1-RENAMED"
        m = manifest()
        m["occurrence_bindings"]["R1-RENAMED"] = m["occurrence_bindings"].pop("R1")
        with self.assertRaisesRegex(PlanError, "already holds another occurrence against already-loaded"):
            build_plan(e, EXPORT_SHA, m, snap(**st))
        # 13.2: labels on one page differing only by case/whitespace; typed positions.
        e = export()
        e["records"][1]["source_position"]["table"] = "t 1"
        with self.assertRaisesRegex(PlanError, "differ only by case or whitespace"):
            build_plan(e, EXPORT_SHA, manifest(), snap())
        e["records"][1]["source_position"]["page"] = 2     # same text on another page: a different table
        self.assertTrue(build_plan(e, EXPORT_SHA, manifest(), snap()).positions)
        for f, v in (("page", 0), ("page", "1"), ("page", True), ("row_index", -1), ("row_index", 1.0),
                     ("physical_column_index", None), ("table", " "), ("table", 7)):
            e = export()
            e["records"][0]["source_position"][f] = v
            with self.subTest(field=f, value=v), self.assertRaisesRegex(PlanError, "source_position"):
                build_plan(e, EXPORT_SHA, manifest(), snap())

    # --- bindings (9.6, 10.6, 11.2, 12.5) --------------------------------------------------------------
    def test_display_only_bindings(self):
        e, m = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        m["occurrence_bindings"]["R3"] = dict(_bind("R3", "synthetic_a"), display_only=True)
        p = build_plan(e, EXPORT_SHA, m, snap())
        r3 = next(x for x in p.positions if x["source_occurrence_id"].endswith(":R3"))
        self.assertEqual(r3["substance_key"], "synthetic_a")       # display label only; no measurement
        self.assertIn("catalog binding (display only): CAT-1#R3", r3["notes"])
        self.assertNotIn(f"{NS}:R3", [x["source_occurrence_id"] for x in p.measurements])
        # Without the binding the record is source-local.
        m2 = copy.deepcopy(m)
        del m2["occurrence_bindings"]["R3"]
        self.assertIsNone(next(x for x in build_plan(e, EXPORT_SHA, m2, snap()).positions
                               if x["source_occurrence_id"].endswith(":R3"))["substance_key"])
        # 12.5(c): a display_only binding naming a key absent from the catalog refuses the whole operation.
        m3 = copy.deepcopy(m)
        m3["occurrence_bindings"]["R3"]["route_to_key"] = "synthetic_missing"
        m3["substance_map"].pop("AN-A")
        with self.assertRaisesRegex(PlanError, "absent from the"):
            build_plan(e, EXPORT_SHA, m3, snap())
        # 12.5(b): display_only on a MEASURED record (POINT, or a BOUND that becomes a measurement) is refused.
        m4 = manifest()
        m4["occurrence_bindings"]["R2"]["display_only"] = True
        with self.assertRaisesRegex(PlanError, "display_only binding on a MEASURED"):
            build_plan(export(), EXPORT_SHA, m4, snap())
        m5 = manifest(bounds=True)
        m5["occurrence_bindings"]["R1"]["display_only"] = True
        with self.assertRaisesRegex(PlanError, "display_only binding on a MEASURED"):
            build_plan(export(), EXPORT_SHA, m5, snap())
        # 9.6: a measurement-style binding on a NOT_ANALYZED or PRINTED_LESS_THAN record is refused.
        m6 = copy.deepcopy(m)
        m6["occurrence_bindings"]["R3"].pop("display_only")
        with self.assertRaisesRegex(PlanError, "only a display_only binding"):
            build_plan(e, EXPORT_SHA, m6, snap())
        m7 = copy.deepcopy(m)   # R1 is PRINTED_LESS_THAN here; give it a measurement-style binding
        m7["occurrence_bindings"]["R1"] = _bind("R1", "synthetic_a")
        m7["occurrence_bindings"].pop("R3")
        with self.assertRaisesRegex(PlanError, "only a display_only binding"):
            build_plan(e, EXPORT_SHA, m7, snap())
        m7["occurrence_bindings"]["R1"]["display_only"] = True
        self.assertEqual(kinds_of(build_plan(e, EXPORT_SHA, m7, snap()))["R1"], "PRINTED_LESS_THAN")
        bad = copy.deepcopy(m7)
        bad["occurrence_bindings"]["R1"]["display_only"] = "yes"
        with self.assertRaisesRegex(PlanError, "display_only must be true or false"):
            build_plan(e, EXPORT_SHA, bad, snap())

    def test_binding_requirements_follow_kind_of(self):
        from s8_load_plan import unbound_mapped_occurrences, unused_bindings
        # DEFERRED (undated / located / BOUND without B4 or threshold ref): optional, unused, reported.
        m = manifest(bounds=False)
        m["occurrence_bindings"].update(R4=_bind("R4", "synthetic_a"), R5=_bind("R5", "synthetic_a"))
        p = build_plan(export(), EXPORT_SHA, m, snap())
        self.assertEqual([o.split(":")[1] for o in p.unused_bindings], ["R1", "R4", "R5"])
        self.assertEqual(unused_bindings(export(), m), ["R1", "R4", "R5"])
        self.assertEqual(p.counts()["unused_bindings"], 3)
        # 11.2 (codex luna N1 impl P2): ANY binding on a DEFERRED record is accepted and reported unused, never refused --
        # a measurement-style binding on an NA record without NA permission, a display_only binding on a deferred POINT,
        # and a route that does not match the substance_map on a deferred BOUND.
        md = manifest(bounds=False)
        md["occurrence_bindings"].update(R3=_bind("R3", "synthetic_a"),
                                         R4=dict(_bind("R4", "synthetic_a"), display_only=True))
        md["occurrence_bindings"]["R1"] = dict(md["occurrence_bindings"]["R1"], route_to_key="synthetic_b")
        pd = build_plan(export(), EXPORT_SHA, md, snap())
        self.assertEqual({d["occurrence"].split(":")[1] for d in pd.deferred} & {"R1", "R3", "R4"}, {"R1", "R3", "R4"})
        self.assertTrue({"R1", "R3", "R4"} <= {o.split(":")[1] for o in pd.unused_bindings})
        self.assertNotIn(f"{NS}:R3", [x["source_occurrence_id"] for x in pd.measurements])
        # NOT_ANALYZED / PRINTED_LESS_THAN: optional (display only).
        e, m2 = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        self.assertNotIn("R1", m2["occurrence_bindings"])
        self.assertEqual(unbound_mapped_occurrences(e, m2), [])
        # MEASURED: required (missing -> listed, and the whole operation is refused; codex sol N1 P2).
        m3 = manifest()
        m3["occurrence_bindings"].pop("R1")
        self.assertEqual(unbound_mapped_occurrences(export(), m3), ["R1"])
        with self.assertRaisesRegex(PlanError, "without a per-occurrence binding"):
            build_plan(export(), EXPORT_SHA, m3, snap())

    def test_deferred_display_only_binding_is_unused_in_positions_only_packet(self):
        # codex sol N1 r2 P2: a display_only binding on a DEFERRED record is unused (11.2): it neither requires a catalog
        # mapping ref in a source-local positions-only packet nor names a catalog row that must exist.
        e, m = na_only_packet()
        ev4 = next(r for r in export()["records"] if r["occurrence_id"] == "R4")["event_key"]   # undated -> deferred
        e["records"].append(_rec("N9", ev4, "AN-A", "POINT", "0.2", line=40))
        m["occurrence_bindings"]["N9"] = dict(_bind("N9", "synthetic_missing"), display_only=True)
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertIn(f"{NS}:N9", {d["occurrence"] for d in p.deferred})
        self.assertIn(f"{NS}:N9", p.unused_bindings)
        self.assertTrue(p.positions)
        self.assertFalse(p.measurements)
        self.assertNotIn("synthetic_missing", p.substances)
        # Two-sided: the same display_only binding on a record that IS planned still needs a catalog ref and row.
        e2, m2 = na_only_packet()
        m2["occurrence_bindings"]["N0"] = dict(_bind("N0", "synthetic_missing"), display_only=True)
        with self.assertRaises(PlanError):
            build_plan(e2, EXPORT_SHA, m2, snap())

    # --- 14.1 positions-only packets -------------------------------------------------------------------
    def test_positions_only_packets_accept_empty_catalog_inputs(self):
        for name, (e, m) in (("na", na_only_packet()), ("plt", plt_only_packet())):
            for cmr in (None, "NO_CATALOG_MAPPING"):
                m2 = dict(m, catalog_mapping_ref=cmr)
                with self.subTest(packet=name, catalog_mapping_ref=cmr):
                    p = build_plan(e, EXPORT_SHA, m2, snap())
                    self.assertTrue(p.positions)
                    self.assertFalse(p.measurements)
                    self.assertTrue(all(x["substance_key"] is None for x in p.positions))
                    self.assertEqual(p.substances, {})

    def test_positions_only_packets_refuse_any_measured_record(self):
        for name, (e, m) in (("na", na_only_packet()), ("plt", plt_only_packet())):
            # + one MEASURED record without a binding, empty substance_map: refused (14.1).
            e2 = copy.deepcopy(e)
            e2["records"].append(_rec("M1", "EV-1", "AN-B", "POINT", "0.9", line=50))
            with self.subTest(packet=name, case="empty map"), self.assertRaisesRegex(PlanError, "substance_map"):
                build_plan(e2, EXPORT_SHA, m, snap())
            # A non-empty map and a catalog ref, but no binding at all: refused.
            m3 = dict(m, substance_map={"AN-B": "synthetic_b"}, catalog_mapping_ref="CAT-1")
            with self.subTest(packet=name, case="no binding"), \
                    self.assertRaisesRegex(PlanError, "occurrence_bindings must be non-empty"):
                build_plan(e2, EXPORT_SHA, m3, snap())
            # A null catalog ref with a MEASURED record: refused.
            m4 = dict(m3, occurrence_bindings={"M1": _bind("M1", "synthetic_b")}, catalog_mapping_ref=None)
            with self.subTest(packet=name, case="null catalog ref"), \
                    self.assertRaisesRegex(PlanError, "catalog_mapping_ref is required"):
                build_plan(e2, EXPORT_SHA, m4, snap())
            # Complete catalog inputs: the measurement plans as today.
            m5 = dict(m4, catalog_mapping_ref="CAT-1")
            self.assertEqual([x["source_occurrence_id"].split(":")[1]
                              for x in build_plan(e2, EXPORT_SHA, m5, snap()).measurements], ["M1"])
        # A display_only binding needs a real catalog ref even in a positions-only packet.
        e, m = na_only_packet()
        m = dict(m, occurrence_bindings={"N0": dict(_bind("N0", "synthetic_a"), display_only=True)})
        with self.assertRaisesRegex(PlanError, "display_only binding exists"):
            build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(build_plan(e, EXPORT_SHA, dict(m, catalog_mapping_ref="CAT-1"), snap())
                         .positions[0]["substance_key"], "synthetic_a")
        # Pre-N1 manifests keep their full checks (empty map still refused when measurements exist).
        m = manifest()
        m["substance_map"] = {}
        with self.assertRaisesRegex(PlanError, "substance_map"):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_validate_mode_reports_kinds(self):
        import contextlib
        import hashlib
        import io
        import json as _json
        import tempfile
        import s8_aquatic_load
        e, m = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        raw = _json.dumps(e).encode("utf-8")
        m["export_sha256"] = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            ep, mp = pathlib.Path(td) / "e.json", pathlib.Path(td) / "m.json"
            ep.write_bytes(raw)
            mp.write_text(_json.dumps(m), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = s8_aquatic_load.main(["--export", str(ep), "--manifest", str(mp), "--mode", "validate"])
        self.assertEqual(rc, 0)
        report = _json.loads(out.getvalue())
        self.assertEqual(report["kinds"], {"DEFERRED": 2, "MEASURED": 2, "NOT_ANALYZED": 1, "PRINTED_LESS_THAN": 1})
        self.assertEqual(report["unused_bindings"], 0)


def recheck_file(query: str = "SELECT synthetic_overlap", params: dict | None = None) -> tuple[bytes, str]:
    import hashlib
    import json as _json
    raw = _json.dumps({"schema": "s8-overlap-recheck/v1", "query": query,
                       "params": params if params is not None else {}}).encode("utf-8")
    return raw, hashlib.sha256(raw).hexdigest()


def substantive(result: dict) -> str:
    import hashlib
    import json as _json
    return hashlib.sha256(_json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


PREFLIGHT = {"server_version": "17.4", "server_version_num": 170004, "n1_pin_check": "MATCH",
             "n1_functions_pinned": 9, "n1_triggers_pinned": 10}


# An explicit starting-state expectation (release gate): synthetic, never a real content hash.
START = {"expected_dra_content_sha256": "b" * 64}


class FakeCursor:
    """Records SQL; returns `result` for the re-check query (any SQL that is not savepoint/SET plumbing)."""

    def __init__(self, result, log=None, fail=False):
        self.result, self.log, self.fail = result, (log if log is not None else []), fail

    def execute(self, sql, params=None):
        self.log.append(sql)
        if "SELECT synthetic_overlap" in sql and self.fail:
            raise RuntimeError("query failed")

    def fetchall(self):
        return self.result

    def fetchone(self):
        return (True,)  # N1 presence check: matrix_map.source_positions exists

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class OverlapRecheckTests(unittest.TestCase):
    """sol R4 P2: the pinned overlap query is re-run inside the write transaction, under the measurements lock."""
    LIVE = {"leg_b": [], "counts": {"n": 3}, "observed_at": "t1", "pg_snapshot": "s1"}

    def pinned(self, result=None):
        import s8_aquatic_load
        raw, sha = recheck_file()
        m = manifest()
        m["overlap_recheck_sha256"] = sha
        m["overlap_substantive_sha256"] = substantive({"leg_b": [], "counts": {"n": 3}})
        return s8_aquatic_load, raw, m

    def test_match_passes_and_ignores_volatile_keys(self):
        lo, raw, m = self.pinned()
        doc = lo.load_overlap_recheck(raw, m)
        for vol in ({"observed_at": "t2", "pg_snapshot": "s2"}, {}):
            live = {"leg_b": [], "counts": {"n": 3}, **vol}
            with self.subTest(vol=vol):
                self.assertEqual(lo.overlap_recheck(FakeCursor([(live,)]), doc, m), m["overlap_substantive_sha256"])

    def test_drift_refuses(self):
        lo, raw, m = self.pinned()
        doc = lo.load_overlap_recheck(raw, m)
        for live in ({**self.LIVE, "counts": {"n": 4}}, {**self.LIVE, "leg_b": [{"id": 1}]},
                     {**self.LIVE, "role": "other"}):
            with self.subTest(live=live), self.assertRaisesRegex(PlanError, "differs from the dispositioned"):
                lo.overlap_recheck(FakeCursor([(live,)]), doc, m)

    def test_result_shape_refused(self):
        lo, raw, m = self.pinned()
        doc = lo.load_overlap_recheck(raw, m)
        for rows in ([], [(self.LIVE,), (self.LIVE,)], [("text",)], [(self.LIVE, 1)], [(None,)]):
            with self.subTest(rows=rows), self.assertRaisesRegex(PlanError, "exactly one JSON object"):
                lo.overlap_recheck(FakeCursor(rows), doc, m)

    def test_query_runs_in_read_only_savepoint_rolled_back_even_on_error(self):
        lo, raw, m = self.pinned()
        doc = lo.load_overlap_recheck(raw, m)
        for fail in (False, True):
            log = []
            cur = FakeCursor([(self.LIVE,)], log, fail=fail)
            with self.subTest(fail=fail):
                if fail:
                    with self.assertRaisesRegex(RuntimeError, "query failed"):
                        lo.overlap_recheck(cur, doc, m)
                else:
                    lo.overlap_recheck(cur, doc, m)
                self.assertEqual(log, ["SAVEPOINT s8_overlap_recheck", "SET LOCAL transaction_read_only = on",
                                       "SELECT q.r FROM (SELECT synthetic_overlap\n) AS q(r)",
                                       "ROLLBACK TO SAVEPOINT s8_overlap_recheck",
                                       "RELEASE SAVEPOINT s8_overlap_recheck"])

    def test_file_pin_and_shape(self):
        import json as _json
        lo, raw, m = self.pinned()
        with self.assertRaisesRegex(PlanError, "does not match manifest.overlap_recheck_sha256"):
            lo.load_overlap_recheck(raw + b" ", m)
        bad = [{"schema": "s8-overlap-recheck/v2", "query": "SELECT 1", "params": {}},
               {"schema": "s8-overlap-recheck/v1", "query": "  ", "params": {}},
               {"schema": "s8-overlap-recheck/v1", "query": "SELECT 1", "params": []},
               {"schema": "s8-overlap-recheck/v1", "query": "SELECT 1", "params": {}, "extra": 1},
               {"schema": "s8-overlap-recheck/v1", "query": "SELECT 1"}]
        for doc in bad:
            b = _json.dumps(doc).encode()
            m2 = dict(m, overlap_recheck_sha256=__import__("hashlib").sha256(b).hexdigest())
            with self.subTest(doc=doc), self.assertRaisesRegex(PlanError, "must be"):
                lo.load_overlap_recheck(b, m2)
        dup = b'{"schema": "s8-overlap-recheck/v1", "query": "SELECT 1", "query": "SELECT 2", "params": {}}'
        with self.assertRaises(PlanError):
            lo.load_overlap_recheck(dup, dict(m, overlap_recheck_sha256=__import__("hashlib").sha256(dup).hexdigest()))

    def _run_stubbed(self, live, apply=True, raw=None, m=None, pin_mismatch=False, start=None, gate_error=None,
                     create_dra=False, locked_gate_error=None):
        """run() with identity, pins, release gate, snapshot, planner and writer stubbed; returns (sql log, calls,
        error)."""
        lo, raw0, m0 = self.pinned()
        raw, m = raw if raw is not None else raw0, m if m is not None else m0
        log, calls = [], []

        class Conn:
            autocommit = False

            def cursor(self):
                return FakeCursor([(live,)], log)

            def set_session(self, **kw):
                calls.append(("set_session", kw))

            def commit(self):
                calls.append("commit")

            def rollback(self):
                calls.append("rollback")

        class StubPlan:
            def __init__(self):
                self.create_dra = create_dra

            def sha256(self):
                return "a" * 64

            def counts(self):
                return {}

            def to_json(self):
                return {}

        def fake_snapshot(cur, manifest, ns, lock=False):
            log.append("READ_SNAPSHOT")

        def fake_gate(cur, manifest, expected, *, locked):
            log.append("RELEASE_GATE")
            calls.append(("release_gate", expected, locked))
            if gate_error:
                raise PlanError(gate_error)
            if locked_gate_error and locked:   # e.g. a registration committed while the apply waited for its locks
                raise PlanError(locked_gate_error)
            return {"expected": expected, "lock_protected": locked}

        def fake_apply(*a, **kw):
            log.append("APPLY_PLAN")
            calls.append(("apply_plan", kw))
            raise RuntimeError("stop after apply_plan")

        def fake_verify(cur):
            log.append("VERIFY_N1")
            if pin_mismatch:
                raise PlanError("N1 pin mismatch: synthetic")
            return dict(PREFLIGHT)
        saved = (lo.verify_code_identity, lo.read_snapshot, lo.build_plan, lo.apply_plan, lo.verify_n1_objects,
                 lo.release_gate)
        lo.verify_code_identity = lambda _sha: None
        lo.read_snapshot, lo.build_plan, lo.apply_plan = fake_snapshot, (lambda *a, **k: StubPlan()), fake_apply
        lo.verify_n1_objects, lo.release_gate = fake_verify, fake_gate
        err = None
        try:
            out = lo.run(Conn(), export(), EXPORT_SHA, m, apply=apply, approved_plan_sha256="a" * 64,
                         overlap_recheck_raw=raw, **(start if start is not None else START))
            calls.append(("out", out))
        except Exception as exc:  # noqa: BLE001 - the test inspects which refusal happened
            err = exc
        finally:
            (lo.verify_code_identity, lo.read_snapshot, lo.build_plan, lo.apply_plan,
             lo.verify_n1_objects, lo.release_gate) = saved
        return log, calls, err

    def test_apply_rechecks_under_lock_before_any_write(self):
        log, calls, err = self._run_stubbed(self.LIVE)
        self.assertEqual(str(err), "stop after apply_plan")
        self.assertEqual(log[0], "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")  # first statement of apply
        lock = next(i for i, q in enumerate(log) if q.startswith("LOCK TABLE matrix_map.measurements"))
        query = next(i for i, q in enumerate(log) if "SELECT synthetic_overlap" in q)
        self.assertLess(lock, query)
        self.assertLess(query, log.index("READ_SNAPSHOT"))
        self.assertLess(query, log.index("APPLY_PLAN"))
        self.assertEqual(calls[-1], "rollback")
        applied = next(c[1] for c in calls if isinstance(c, tuple) and c[0] == "apply_plan")
        self.assertTrue(applied["overlap_substantive_sha256"])
        self.assertEqual(applied["preflight"], PREFLIGHT)   # P3-5: recorded in the audit summary

    def test_apply_drift_never_reaches_insert(self):
        log, calls, err = self._run_stubbed({**self.LIVE, "counts": {"n": 4}})
        self.assertIsInstance(err, PlanError)
        self.assertNotIn("APPLY_PLAN", log)
        self.assertNotIn("READ_SNAPSHOT", log)
        self.assertNotIn("commit", calls)
        self.assertEqual(calls[-1], "rollback")

    def test_apply_lock_order_n1(self):
        """N1 10.4: advisory lock -> dras, samples, sample_events, substances, measurements, source_positions IN
        SHARE ROW EXCLUSIVE MODE (this order) -> DRA row FOR UPDATE -> overlap re-check -> snapshot."""
        log, calls, err = self._run_stubbed(self.LIVE)
        self.assertEqual(str(err), "stop after apply_plan")
        steps = [q for q in log if q.startswith(("SELECT pg_advisory_xact_lock", "LOCK TABLE", "SELECT 1 FROM matrix_map.dras"))
                 or "SELECT synthetic_overlap" in q or q in ("READ_SNAPSHOT", "VERIFY_N1", "RELEASE_GATE")]
        self.assertEqual(steps, [
            "VERIFY_N1",   # P3-3: the pins are verified before any lock
            "RELEASE_GATE",   # early pass: a drift refuses before the advisory, table and row locks
            "SELECT pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:' || %s::text, 0))",
            "LOCK TABLE matrix_map.dras IN SHARE ROW EXCLUSIVE MODE",
            "LOCK TABLE matrix_map.samples IN SHARE ROW EXCLUSIVE MODE",
            "LOCK TABLE matrix_map.sample_events IN SHARE ROW EXCLUSIVE MODE",
            "LOCK TABLE matrix_map.substances IN SHARE ROW EXCLUSIVE MODE",
            "LOCK TABLE matrix_map.measurements IN SHARE ROW EXCLUSIVE MODE",
            "LOCK TABLE matrix_map.source_positions IN SHARE ROW EXCLUSIVE MODE",
            "SELECT 1 FROM matrix_map.dras WHERE id = %s FOR UPDATE",
            "RELEASE_GATE",   # after every lock wait, before the overlap re-check and any insert
            "SELECT q.r FROM (SELECT synthetic_overlap\n) AS q(r)",
            "READ_SNAPSHOT"])

    def test_release_gate_position_and_record_in_both_modes(self):
        exp = {"dra_state": "present", "content_sha256": "b" * 64}
        for apply in (False, True):
            log, calls, err = self._run_stubbed(self.LIVE, apply=apply)
            with self.subTest(apply=apply):
                gates = [i for i, q in enumerate(log) if q == "RELEASE_GATE"]
                self.assertLess(log.index("VERIFY_N1"), gates[0])
                self.assertLess(gates[-1], next(i for i, q in enumerate(log) if "synthetic_overlap" in q))
                gate_calls = [c[1:] for c in calls if isinstance(c, tuple) and c[0] == "release_gate"]
                if apply:   # early unlocked pass, then the authoritative pass under every lock
                    self.assertEqual(gate_calls, [(exp, False), (exp, True)])
                    self.assertLess(gates[0], next(i for i, q in enumerate(log) if "advisory" in q))
                    self.assertLess(log.index("SELECT 1 FROM matrix_map.dras WHERE id = %s FOR UPDATE"), gates[1])
                    self.assertEqual(calls[-2][1]["release_gate_record"]["lock_protected"], True)  # into the audit
                else:
                    self.assertEqual(gate_calls, [(exp, False)])
                    self.assertIsNone(err)
                    out = next(c[1] for c in calls if isinstance(c, tuple) and c[0] == "out")
                    self.assertEqual(out["release_gate"]["lock_protected"], False)
                    self.assertFalse([q for q in log if "advisory" in q or q.startswith("LOCK")])

    def test_release_gate_refusal_stops_before_overlap_snapshot_and_insert(self):
        for apply in (False, True):
            log, calls, err = self._run_stubbed(self.LIVE, apply=apply, gate_error="release gate: synthetic")
            with self.subTest(apply=apply):
                self.assertIsInstance(err, PlanError)
                self.assertFalse([q for q in log if "synthetic_overlap" in q or q in ("READ_SNAPSHOT", "APPLY_PLAN")])
                # refused by the early pass: no advisory, table or row lock was taken (never blocks other writers)
                self.assertFalse([q for q in log if "advisory" in q or q.startswith("LOCK") or "FOR UPDATE" in q])
                self.assertNotIn("commit", calls)
                self.assertIn("rollback", calls)

    def test_locked_gate_refuses_after_a_passing_early_pass(self):
        """The early pass is not relied on: state that changes while the apply waits for its locks is caught by the
        locked pass, before the overlap re-check, the snapshot and any insert; nothing commits."""
        log, calls, err = self._run_stubbed(self.LIVE, apply=True, locked_gate_error="release gate: synthetic locked")
        self.assertIsInstance(err, PlanError)
        self.assertEqual(str(err), "release gate: synthetic locked")
        self.assertEqual([c[2] for c in calls if isinstance(c, tuple) and c[0] == "release_gate"], [False, True])
        self.assertLess(log.index("SELECT 1 FROM matrix_map.dras WHERE id = %s FOR UPDATE"),
                        [i for i, q in enumerate(log) if q == "RELEASE_GATE"][1])
        self.assertFalse([q for q in log if "synthetic_overlap" in q or q in ("READ_SNAPSHOT", "APPLY_PLAN")])
        self.assertNotIn("commit", calls)
        self.assertEqual(calls[-1], "rollback")

    def test_plan_create_dra_must_agree_with_the_expected_start(self):
        absent = {"expected_dra_absent": True}
        for apply in (False, True):
            for start, create, ok in ((None, False, True), (absent, True, True), (None, True, False),
                                      (absent, False, False)):
                log, calls, err = self._run_stubbed(self.LIVE, apply=apply, start=start, create_dra=create)
                with self.subTest(apply=apply, start=start, create=create):
                    if ok and apply:
                        self.assertEqual(str(err), "stop after apply_plan")
                    elif ok:
                        self.assertIsNone(err)
                    else:
                        self.assertIsInstance(err, PlanError)
                        self.assertIn("create_dra disagrees", str(err))
                        self.assertNotIn("APPLY_PLAN", log)

    def test_expected_start_is_required_and_refused_before_any_database_read(self):
        lo, raw, m = self.pinned()

        class NoDb:
            autocommit = False

            def cursor(self):
                raise AssertionError("database touched before the expected start was validated")
        saved = lo.verify_code_identity
        lo.verify_code_identity = lambda _sha: None
        try:
            bad = ({}, {"expected_dra_content_sha256": "b" * 64, "expected_dra_absent": True},
                   {"expected_dra_content_sha256": "B" * 64}, {"expected_dra_content_sha256": "b" * 63},
                   {"expected_dra_content_sha256": b"b" * 64}, {"expected_dra_absent": "yes"},
                   {"expected_dra_absent": 1}, {"expected_dra_absent": False})
            for apply in (False, True):
                for kw in bad:
                    with self.subTest(apply=apply, kw=kw), self.assertRaisesRegex(PlanError, "expected DRA start"):
                        lo.run(NoDb(), export(), EXPORT_SHA, m, apply=apply, approved_plan_sha256="a" * 64,
                               overlap_recheck_raw=raw, **kw)
        finally:
            lo.verify_code_identity = saved

    def test_parse_expected_start(self):
        import s8_aquatic_load as lo
        self.assertEqual(lo.parse_expected_start("c" * 64, None), {"dra_state": "present", "content_sha256": "c" * 64})
        self.assertEqual(lo.parse_expected_start("c" * 64, False), {"dra_state": "present", "content_sha256": "c" * 64})
        self.assertEqual(lo.parse_expected_start(None, True), {"dra_state": "absent"})
        for args in ((None, None), (None, False), ("c" * 64, True), ("x" * 64, None), ("", None), (None, 0)):
            with self.subTest(args=args), self.assertRaisesRegex(PlanError, "expected DRA start"):
                lo.parse_expected_start(*args)

    def test_cli_expected_start(self):
        import json as _json
        import os
        import tempfile
        lo, raw, m = self.pinned()
        m["export_sha256"] = EXPORT_SHA
        saved_id = lo.verify_code_identity
        lo.verify_code_identity = lambda _sha: None
        saved = os.environ.pop("DATABASE_URL", None)
        try:
            with tempfile.TemporaryDirectory() as td:
                ep, mp, rp = (pathlib.Path(td) / n for n in ("e.json", "m.json", "r.json"))
                ep.write_text(_json.dumps(export()), encoding="utf-8")
                mp.write_text(_json.dumps(m), encoding="utf-8")
                rp.write_bytes(raw)
                base = ["--export", str(ep), "--manifest", str(mp), "--overlap-recheck", str(rp)]
                for extra in ([], ["--expected-dra-absent", "--expected-dra-content-sha256", "b" * 64],
                              ["--expected-dra-content-sha256", "nothex"]):
                    for mode in (["--mode", "dry-run"], ["--apply", "--approved-plan-sha256", "a" * 64]):
                        with self.subTest(extra=extra, mode=mode), self.assertRaisesRegex(PlanError,
                                                                                          "expected DRA start"):
                            lo.main(base + mode + extra)   # refused before any credential is read
                for ok in (["--expected-dra-absent"], ["--expected-dra-content-sha256", "b" * 64]):
                    with self.subTest(ok=ok):
                        self.assertEqual(lo.main(base + ["--mode", "dry-run"] + ok), 2)  # reaches DATABASE_URL
                        # validate reads no database: an expectation there is refused, never silently ignored
                        self.assertEqual(lo.main(base[:4] + ["--mode", "validate"] + ok), 2)
        finally:
            lo.verify_code_identity = saved_id
            if saved is not None:
                os.environ["DATABASE_URL"] = saved

    def test_absent_source_positions_refuses_before_any_lock_or_read(self):
        """Fail closed (documented choice): without the N1 table the loader neither plans nor writes."""
        lo, raw, m = self.pinned()

        class NoTableCursor(FakeCursor):
            def fetchone(self):
                return (False,)
        for apply in (False, True):
            log = []

            class Conn:
                autocommit = False

                def cursor(self):
                    return NoTableCursor([(self_live,)], log)

                def set_session(self, **kw):
                    pass

                def commit(self):
                    raise AssertionError("nothing may commit")

                def rollback(self):
                    pass
            self_live = self.LIVE
            saved = lo.verify_code_identity
            lo.verify_code_identity = lambda _sha: None
            try:
                with self.subTest(apply=apply), self.assertRaisesRegex(PlanError, "source_positions does not exist"):
                    lo.run(Conn(), export(), EXPORT_SHA, m, apply=apply, approved_plan_sha256="a" * 64,
                           overlap_recheck_raw=raw, **START)
            finally:
                lo.verify_code_identity = saved
            self.assertFalse([q for q in log if q.startswith("LOCK") or "synthetic_overlap" in q
                              or "advisory" in q], log)

    def test_pin_mismatch_refuses_before_any_lock_or_overlap_recheck(self):
        """P3-3: a pin mismatch refuses in dry-run and apply before the advisory lock, the six table locks, the DRA
        row lock and the overlap re-check (so it never blocks another matrix_map writer); nothing commits."""
        for apply in (False, True):
            log, calls, err = self._run_stubbed(self.LIVE, apply=apply, pin_mismatch=True)
            with self.subTest(apply=apply):
                self.assertIsInstance(err, PlanError)
                self.assertIn("N1 pin mismatch", str(err))
                self.assertIn("VERIFY_N1", log)
                self.assertFalse([q for q in log if "advisory" in q or q.startswith("LOCK") or "FOR UPDATE" in q
                                  or "synthetic_overlap" in q or q in ("READ_SNAPSHOT", "APPLY_PLAN")], log)
                self.assertNotIn("commit", calls)
                self.assertIn("rollback", calls)
        # Two-sided: with matching pins the same run reaches the overlap re-check (dry-run) / the locks (apply).
        log, _, _ = self._run_stubbed(self.LIVE, apply=False)
        self.assertLess(log.index("VERIFY_N1"), next(i for i, q in enumerate(log) if "synthetic_overlap" in q))

    def test_dry_run_reports_preflight(self):
        """P3-5: dry-run prints the preflight record (server version + pin result): the recorded live pin check."""
        log, calls, err = self._run_stubbed(self.LIVE, apply=False)
        self.assertIsNone(err)
        out = next(c[1] for c in calls if isinstance(c, tuple) and c[0] == "out")
        self.assertEqual(out["preflight"], PREFLIGHT)
        self.assertEqual(out["mode"], "dry-run")

    def test_verify_n1_objects_returns_preflight_and_names_server_version_on_mismatch(self):
        """P3-5: the real verify_n1_objects against a scripted catalog: MATCH record on the reviewed pins; a
        mismatch names the server version (a live re-pin decision needs it)."""
        import s8_aquatic_load as lo

        class Catalog:
            def __init__(self, fn_md5, rpc_priv=(True, False, False), replaced_priv=(False, False, False)):
                self.fn_md5, self.rpc_priv, self.replaced_priv, self.q = fn_md5, rpc_priv, replaced_priv, ""

            def execute(self, sql, params=None):
                self.q, self.params = sql, params

            def fetchone(self):
                if "to_regclass" in self.q:
                    return (True,)
                if "server_version" in self.q:
                    return ("17.4", 170004)
                if "relrowsecurity" in self.q:
                    return (True, True, 0, ["matrix_map_owner:SELECT"])
                if "has_function_privilege" in self.q:
                    return self.rpc_priv if self.params["f"] == lo.COVERAGE_RPC else self.replaced_priv
                raise AssertionError(self.q)

            def fetchall(self):
                if "pg_proc" in self.q:
                    return [(sig, self.fn_md5.get(sig, lo.N1_FUNCTION_DEF_MD5[sig]), "matrix_map_owner")
                            for sig in sorted(lo.N1_FUNCTION_DEF_MD5)]
                if "pg_trigger" in self.q:
                    return [(rel, name, md5_, "O") for (rel, name), md5_ in lo.N1_TRIGGER_DEF_MD5.items()]
                raise AssertionError(self.q)
        self.assertEqual(lo.verify_n1_objects(Catalog({})),
                         {"server_version": "17.4", "server_version_num": 170004, "n1_pin_check": "MATCH",
                          "n1_functions_pinned": 9, "n1_triggers_pinned": 10})
        sig = "matrix_map.dra_release_content_sha256(uuid)"
        with self.assertRaisesRegex(PlanError, r"N1 pin mismatch: .*\(server_version 17\.4\)"):
            lo.verify_n1_objects(Catalog({sig: "0" * 32}))
        # P3-2: the replaced functions must not be executable by an API role.
        with self.assertRaisesRegex(PlanError, "must not be executable"):
            lo.verify_n1_objects(Catalog({}, replaced_priv=(False, False, True)))

    def test_dry_run_also_rechecks(self):
        log, calls, err = self._run_stubbed({**self.LIVE, "counts": {"n": 4}}, apply=False)
        self.assertIsInstance(err, PlanError)
        self.assertTrue(any("SELECT synthetic_overlap" in q for q in log))
        self.assertNotIn("READ_SNAPSHOT", log)

    def test_autocommit_connection_refused_before_any_sql(self):
        lo, raw, m = self.pinned()

        class AutoConn:
            autocommit = True

            def cursor(self):
                raise AssertionError("no SQL may run on an autocommit connection")
        saved = lo.verify_code_identity
        lo.verify_code_identity = lambda _sha: None
        try:
            for apply in (False, True):
                with self.subTest(apply=apply), self.assertRaisesRegex(PlanError, "autocommit off"):
                    lo.run(AutoConn(), export(), EXPORT_SHA, m, apply=apply, approved_plan_sha256="a" * 64,
                           overlap_recheck_raw=raw, **START)
        finally:
            lo.verify_code_identity = saved

    def test_missing_or_unpinned_file_refused_before_database(self):
        lo, raw, m = self.pinned()
        saved = lo.verify_code_identity
        lo.verify_code_identity = lambda _sha: None
        try:
            for apply in (False, True):
                for bad in (None, raw + b"\n"):
                    with self.subTest(apply=apply, bad=bad), self.assertRaises(PlanError):
                        lo.run(None, export(), EXPORT_SHA, m, apply=apply, approved_plan_sha256="a" * 64,
                               overlap_recheck_raw=bad, **START)
        finally:
            lo.verify_code_identity = saved

    def test_cli_requires_pinned_file_before_credentials(self):
        import json as _json
        import os
        import tempfile
        lo, raw, m = self.pinned()
        m["export_sha256"] = EXPORT_SHA
        saved_id = lo.verify_code_identity
        lo.verify_code_identity = lambda _sha: None
        saved = os.environ.pop("DATABASE_URL", None)
        try:
            with tempfile.TemporaryDirectory() as td:
                ep, mp, rp = (pathlib.Path(td) / n for n in ("e.json", "m.json", "r.json"))
                ep.write_text(_json.dumps(export()), encoding="utf-8")
                mp.write_text(_json.dumps(m), encoding="utf-8")
                rp.write_bytes(raw + b" ")
                base = ["--export", str(ep), "--manifest", str(mp), "--mode", "dry-run",
                        "--expected-dra-content-sha256", "b" * 64]
                self.assertEqual(lo.main(base), 2)  # no --overlap-recheck
                with self.assertRaisesRegex(PlanError, "overlap_recheck_sha256"):
                    lo.main(base + ["--overlap-recheck", str(rp)])
                rp.write_bytes(raw)
                self.assertEqual(lo.main(base + ["--overlap-recheck", str(rp)]), 2)  # reaches DATABASE_URL check
        finally:
            lo.verify_code_identity = saved_id
            if saved is not None:
                os.environ["DATABASE_URL"] = saved


class CodeIdentityTests(unittest.TestCase):
    SHA = "1" * 40
    PREFIX = "scripts/matrix-map/s8/"

    def _git(self, blobs=None, resolved=None, tracked=None):
        blobs = blobs or {}  # module -> pinned blob id override (default: the real file's blob id)

        def git(args, cwd):
            if args[:2] == ["rev-parse", "--verify"]:
                return resolved if resolved is not None else self.SHA
            if args == ["rev-parse", "--show-prefix"]:
                return self.PREFIX
            if args[0] == "rev-parse":
                return "blob-" + args[1].rsplit("/", 1)[1]
            if args[0] == "ls-tree":
                assert "--full-tree" in args and "-z" in args, args  # subdirectory-safe, NUL-separated listing
                return "\0".join(tracked or ["replica", "s8_aquatic_load.py", "s8_load_plan.py", "test_s8_load_plan.py"]) + "\0"
            raise AssertionError(args)
        git.blobs = blobs
        return git

    def _check(self, git, entries=("replica", "s8_aquatic_load.py", "s8_load_plan.py", "test_s8_load_plan.py",
                                   "__pycache__")):
        import hashlib
        import s8_aquatic_load
        here = pathlib.Path(__file__).resolve().parent
        real = {m: hashlib.sha1(b"blob %d\0" % len((here / m).read_bytes()) + (here / m).read_bytes()).hexdigest()
                for m in ("s8_aquatic_load.py", "s8_load_plan.py")}

        def pinned_git(args, cwd):
            if args[0] == "rev-parse" and ":" in args[-1]:
                mod = args[-1].rsplit("/", 1)[1]
                return git.blobs.get(mod, real[mod])
            return git(args, cwd)
        pinned_git.blobs = getattr(git, "blobs", {})
        s8_aquatic_load.verify_code_identity(self.SHA, git=pinned_git, loader_dir=here,
                                             listdir=lambda _d: list(entries))

    def test_clean_match_accepted(self):
        self._check(self._git())

    def test_stale_or_unknown_commit_refused(self):
        with self.assertRaisesRegex(PlanError, "exact commit"):
            self._check(self._git(resolved="2" * 40))

    def test_modified_runtime_module_refused(self):
        for mod in ("s8_load_plan.py", "s8_aquatic_load.py"):
            with self.subTest(mod=mod), self.assertRaisesRegex(PlanError, "stale loader pin"):
                self._check(self._git(blobs={mod: "0" * 40}))

    def test_shadow_entry_refused(self):
        for extra in ("psycopg2.py", "psycopg2", "s8_helper.pth"):
            entries = ("replica", "s8_aquatic_load.py", "s8_load_plan.py", "test_s8_load_plan.py", extra)
            with self.subTest(extra=extra), self.assertRaisesRegex(PlanError, "not in the reviewed commit"):
                self._check(self._git(), entries=entries)

    def test_cli_checks_identity_before_any_database_use(self):
        import json as _json
        import os
        import tempfile
        import s8_aquatic_load
        with tempfile.TemporaryDirectory() as td:
            exp_path = pathlib.Path(td) / "export.json"
            exp_path.write_text(_json.dumps(export()), encoding="utf-8")
            man_path = pathlib.Path(td) / "manifest.json"
            man_path.write_text(_json.dumps(manifest()), encoding="utf-8")  # loader_git_sha 000... resolves nowhere
            saved = os.environ.pop("DATABASE_URL", None)
            try:
                with self.assertRaisesRegex(PlanError, "loader_git_sha|git"):
                    s8_aquatic_load.main(["--export", str(exp_path), "--manifest", str(man_path), "--mode", "dry-run"])
            finally:
                if saved is not None:
                    os.environ["DATABASE_URL"] = saved

    def test_run_checks_identity_before_any_database_use(self):
        # In-process callers of run() (dry-run AND apply) get the same pin; conn=None proves no DB access.
        import s8_aquatic_load
        for apply in (False, True):
            with self.subTest(apply=apply), self.assertRaises(PlanError):
                s8_aquatic_load.run(None, export(), EXPORT_SHA, manifest(), apply=apply, approved_plan_sha256="0" * 64)
        seen = []

        def refuse(sha):
            seen.append(sha)
            raise PlanError("stand-in refusal")
        saved = s8_aquatic_load.verify_code_identity
        s8_aquatic_load.verify_code_identity = refuse
        try:
            with self.assertRaisesRegex(PlanError, "stand-in refusal"):
                s8_aquatic_load.run(None, export(), EXPORT_SHA, manifest(), apply=True, approved_plan_sha256="0" * 64)
        finally:
            s8_aquatic_load.verify_code_identity = saved
        self.assertEqual(seen, ["0" * 40])

    def test_real_git_repository(self):
        # Against real git (no fake): the loader modules live in a SUBDIRECTORY, as in the repo. A clean pinned
        # commit is accepted; an edited module, an untracked shadow module and an unknown commit are refused.
        import os
        import shutil as _shutil
        import subprocess as _sp
        import tempfile
        import s8_aquatic_load
        git = _shutil.which("git")
        if not git:
            self.skipTest("git not available")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            sub = root / "scripts" / "matrix-map" / "s8"
            sub.mkdir(parents=True)
            for name in ("s8_aquatic_load.py", "s8_load_plan.py", "test_s8_load_plan.py"):
                (sub / name).write_bytes(pathlib.Path(__file__).with_name(name).read_bytes())
            (sub / "replica").mkdir()
            (sub / "replica" / "x.py").write_text("x = 1\n", encoding="utf-8")

            def g(*a):
                return _sp.run([git, "-C", str(root), *a], capture_output=True, text=True, env=env, check=True).stdout.strip()
            g("init", "-q")
            g("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", "add", ".")
            g("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "c")
            sha = g("rev-parse", "HEAD")
            s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)  # accepted
            saved_env = os.environ.get("GIT_DIR")
            os.environ["GIT_DIR"] = str(root / "no-such-git-dir")  # must not redirect the check
            try:
                s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)
            finally:
                if saved_env is None:
                    os.environ.pop("GIT_DIR")
                else:
                    os.environ["GIT_DIR"] = saved_env
            (sub / "__pycache__").mkdir()
            s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)  # bytecode cache is not an import shadow
            with self.assertRaisesRegex(PlanError, "exact commit|rev-parse failed"):
                s8_aquatic_load.verify_code_identity("f" * 40, loader_dir=sub)
            # A replacement ref must not make unreviewed bytes match the pinned commit (codex sol P2).
            with open(sub / "s8_load_plan.py", "a", encoding="utf-8") as fh:
                fh.write("# unreviewed\n")
            g("-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", ".")
            g("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "unreviewed")
            evil = g("rev-parse", "HEAD")
            g("replace", sha, evil)  # refs/replace/<sha> -> commit holding the unreviewed bytes
            with self.assertRaisesRegex(PlanError, "stale loader pin"):
                s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)
            g("replace", "-d", sha)
            g("reset", "-q", "--hard", sha)
            s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)  # back to the reviewed bytes: accepted
            (sub / "psycopg2.py").write_text("raise SystemExit\n", encoding="utf-8")
            with self.assertRaisesRegex(PlanError, "not in the reviewed commit"):
                s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)
            (sub / "psycopg2.py").unlink()
            with open(sub / "s8_load_plan.py", "a", encoding="utf-8") as fh:
                fh.write("# edited\n")
            with self.assertRaisesRegex(PlanError, "stale loader pin"):
                s8_aquatic_load.verify_code_identity(sha, loader_dir=sub)


# ------------------------------------------------------------------------------------------------------------
# Location correction (the Aquatic location-evidence correction shape; synthetic values only).
LOC_NOTE = "Approximate synthetic site centroid; not a surveyed station location."
LOC_LNG, LOC_LAT = -123.5, 49.25


def loc_doc(**over) -> dict:
    b = {"station_key": "ST-1", "station_label": "Synthetic 1", "event_key": "EV-1", "sample_label": "S-1",
         "source_site_id": 5, "coordinate_state": "located", "geometry_wkt": f"POINT({LOC_LNG!r} {LOC_LAT!r})",
         "coordinates": [LOC_LNG, LOC_LAT], "srid": 4326, "coordinate_quality_tier": "medium",
         "coordinate_source": "bc_csr_centroid", "location_kind": "APPROXIMATE_SITE_CENTROID",
         "provenance_note": LOC_NOTE}
    doc = {"schema": "aquatic-s8-location-evidence-correction-v1", "id": "AQ-LOC-1", "reference": "AQ-LOC-1:SYN",
           "verdict": "SUPPORTED_RETAINED_REGISTRY_SITE_CENTROID_BINDING",
           "dra": {"id": DRA_ID, "evidence_supported": True, "site_id": 5}, "source_document": {"sha256": NS},
           "station_count": 1, "station_bindings": [b]}
    doc.update(over)
    return doc


def loc_raw(doc: dict | None = None) -> bytes:
    import json as _json
    return _json.dumps(doc if doc is not None else loc_doc(), sort_keys=True).encode("ascii")


def pinned_manifest(raw: bytes, ref: str = "AQ-LOC-1:SYN") -> dict:
    import hashlib
    m = manifest()
    m["location_correction"] = {"sha256": hashlib.sha256(raw).hexdigest(), "ref": ref}
    return m


CORRECTED = {"coordinate_state": "located", "coordinate_source": "bc_csr_centroid", "coordinate_quality_tier": "medium",
             "source_site_id": 5, "longitude": LOC_LNG, "latitude": LOC_LAT, "notes": LOC_NOTE}


def replay_state(corrected: bool, full_unlocated: bool = True) -> dict:
    """The live state after a first load of the synthetic cohort (ST-1 / EV-1 / R1 / R2), with ST-1 either still
    unlocated (every location column NULL) or in the corrected state the correction write produces."""
    st = loaded_state(build_plan(export(), EXPORT_SHA, manifest(), snap()))
    row = st["existing_station_keys"][f"{NS}:ST-1"]
    row.update(coordinate_source="not_located", classification="unknown", classification_source="data_unknown",
               classification_rationale="not established in S8 evidence", classification_confidence=None,
               bnrrm_station_id=None, public=False)
    if full_unlocated:
        row.update({k: None for k in ("coordinate_quality_tier", "source_site_id", "longitude", "latitude", "notes")})
    if corrected:
        row.update(CORRECTED)
    return st


class LocationCorrectionTests(unittest.TestCase):
    """The corrected located state is durable only through a hash-pinned correction; the loader never writes it."""

    def test_replay_after_correction_matches_with_the_pinned_file(self):
        raw = loc_raw()
        p = build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**replay_state(corrected=True)),
                       location_correction_raw=raw)
        c = p.counts()
        self.assertEqual((c["samples_insert"], c["events_insert"], c["measurements_insert"], c["pre_existing_matched"]),
                         (0, 0, 0, 2))
        self.assertEqual((c["positions_insert"], c["positions_matched"]), (0, 2))
        import hashlib
        self.assertEqual(p.inputs["location_correction_sha256"], hashlib.sha256(raw).hexdigest())

    def test_no_pin_keeps_the_plan_inputs_unchanged(self):
        p = build_plan(export(), EXPORT_SHA, manifest(), snap(**replay_state(corrected=False)))
        self.assertNotIn("location_correction_sha256", p.inputs)
        self.assertEqual(p.counts()["pre_existing_matched"], 2)

    def test_replay_before_the_correction_refuses_never_fixes(self):
        raw = loc_raw()
        with self.assertRaisesRegex(PlanError, "not in the corrected state; the correction write is its only writer"):
            build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**replay_state(corrected=False)),
                       location_correction_raw=raw)

    def test_stale_manifest_after_the_correction_refuses(self):
        with self.assertRaisesRegex(PlanError, "exists with different identity"):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**replay_state(corrected=True)))

    def test_each_corrected_field_is_checked_two_sided(self):
        raw = loc_raw()
        build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**replay_state(corrected=True)),
                   location_correction_raw=raw)  # control: the exact corrected row passes
        wrong = {"coordinate_state": "unlocated", "coordinate_source": "surveyed", "coordinate_quality_tier": "high",
                 "source_site_id": 6, "longitude": LOC_LNG + 0.000001, "latitude": LOC_LAT - 0.000001,
                 "notes": LOC_NOTE + " ", "public": True, "classification": "impacted"}
        for k, v in wrong.items():
            st = replay_state(corrected=True)
            st["existing_station_keys"][f"{NS}:ST-1"][k] = v
            with self.subTest(field=k), self.assertRaisesRegex(PlanError, "different identity"):
                build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**st), location_correction_raw=raw)

    def test_corrected_fields_are_never_matched_by_omission(self):
        raw = loc_raw()
        for k in CORRECTED:
            st = replay_state(corrected=True)
            del st["existing_station_keys"][f"{NS}:ST-1"][k]
            with self.subTest(field=k), self.assertRaisesRegex(PlanError, "different identity"):
                build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**st), location_correction_raw=raw)

    def test_unlocated_expectation_now_covers_the_location_columns(self):
        build_plan(export(), EXPORT_SHA, manifest(), snap(**replay_state(corrected=False)))  # control
        for k, v in (("coordinate_quality_tier", "medium"), ("source_site_id", 5), ("longitude", LOC_LNG),
                     ("latitude", LOC_LAT), ("notes", "x")):
            st = replay_state(corrected=False)
            st["existing_station_keys"][f"{NS}:ST-1"][k] = v
            with self.subTest(field=k), self.assertRaisesRegex(PlanError, "different identity"):
                build_plan(export(), EXPORT_SHA, manifest(), snap(**st))

    def test_bound_station_absent_is_refused_the_loader_never_writes_it(self):
        raw = loc_raw()
        with self.assertRaisesRegex(PlanError, "bound by the location correction but absent"):
            build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(), location_correction_raw=raw)
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())  # control: without the pin it is inserted unlocated
        self.assertEqual([s["coordinate_state"] for s in p.samples], ["unlocated"])

    def test_pin_and_file_must_go_together(self):
        raw = loc_raw()
        with self.assertRaisesRegex(PlanError, "does not pin one"):
            build_plan(export(), EXPORT_SHA, manifest(), snap(**replay_state(corrected=True)),
                       location_correction_raw=raw)
        with self.assertRaisesRegex(PlanError, "its file is required"):
            build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**replay_state(corrected=True)))
        with self.assertRaisesRegex(PlanError, "does not match manifest.location_correction.sha256"):
            build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**replay_state(corrected=True)),
                       location_correction_raw=raw + b" ")

    def test_manifest_shape(self):
        raw = loc_raw()
        for bad in ({"sha256": "x", "ref": "r"}, {"sha256": "a" * 64}, {"sha256": "a" * 64, "ref": " "},
                    {"sha256": "a" * 64, "ref": "r", "extra": 1}, "a" * 64):
            m = manifest()
            m["location_correction"] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(PlanError, "location_correction must be"):
                build_plan(export(), EXPORT_SHA, m, snap(), location_correction_raw=raw)
        m = pinned_manifest(raw)
        m["dra"]["site_id"] = None
        with self.assertRaisesRegex(PlanError, "requires dra.site_id"):
            build_plan(export(), EXPORT_SHA, m, snap(), location_correction_raw=raw)

    def test_file_content_is_validated_two_sided(self):
        st = replay_state(corrected=True)
        ok = loc_raw()
        build_plan(export(), EXPORT_SHA, pinned_manifest(ok), snap(**st), location_correction_raw=ok)  # control

        def bind(**kw):
            d = loc_doc()
            d["station_bindings"][0].update(kw)
            return d
        cases = {
            "schema": loc_doc(schema="other"), "verdict": loc_doc(verdict="OTHER"),
            "dra_id": loc_doc(dra={"id": "00000000-0000-4000-8000-000000000000", "evidence_supported": True, "site_id": 5}),
            "site_mismatch": loc_doc(dra={"id": DRA_ID, "evidence_supported": True, "site_id": 6}),
            "site_bool": loc_doc(dra={"id": DRA_ID, "evidence_supported": True, "site_id": True}),
            "not_supported": loc_doc(dra={"id": DRA_ID, "evidence_supported": False, "site_id": 5}),
            "source_doc": loc_doc(source_document={"sha256": "f" * 64}), "count": loc_doc(station_count=2),
            "empty": loc_doc(station_bindings=[], station_count=0),
            "duplicate": loc_doc(station_bindings=[loc_doc()["station_bindings"][0]] * 2, station_count=2),
            "station": bind(station_key="ST-9"), "label": bind(station_label="Other"), "event": bind(event_key="EV-2"),
            "sample": bind(sample_label="S-9"), "interchange_located": bind(station_key="ST-3", station_label="Synthetic 3",
                                                                            event_key="EV-3", sample_label="S-3"),
            "coords_nan": bind(coordinates=[float("nan"), LOC_LAT]), "coords_range": bind(coordinates=[LOC_LNG, 91.0],
                                                                                          geometry_wkt=f"POINT({LOC_LNG!r} 91.0)"),
            "coords_int": bind(coordinates=[-123, 49], geometry_wkt="POINT(-123 49)"),
            "wkt": bind(geometry_wkt="POINT(0 0)"), "tier": bind(coordinate_quality_tier="high"),
            "source": bind(coordinate_source="surveyed"), "state": bind(coordinate_state="unlocated"),
            "srid": bind(srid=3857), "kind": bind(location_kind="SURVEYED_STATION"), "binding_site": bind(source_site_id=6),
            "note_blank": bind(provenance_note="  "), "note_missing": bind(provenance_note=None),
        }
        for name, doc in cases.items():
            raw = loc_raw(doc)
            # NaN is refused even earlier, by the strict parser (non-standard JSON constant).
            with self.subTest(case=name), self.assertRaisesRegex(PlanError, "location correction|non-standard JSON"):
                build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**st), location_correction_raw=raw)
        raw = loc_raw()
        with self.assertRaisesRegex(PlanError, "location correction"):  # the manifest ref must equal the file reference
            build_plan(export(), EXPORT_SHA, pinned_manifest(raw, ref="AQ-LOC-1:OTHER"), snap(**st),
                       location_correction_raw=raw)

    def test_duplicate_json_members_in_the_file_are_refused(self):
        raw = loc_raw().replace(b'"schema":', b'"schema": "x", "schema":', 1)
        with self.assertRaisesRegex(PlanError, "duplicate JSON member"):
            build_plan(export(), EXPORT_SHA, pinned_manifest(raw), snap(**replay_state(corrected=True)),
                       location_correction_raw=raw)

    def test_plans_without_a_pin_hash_as_the_reviewed_fc10a364_planner(self):
        """Byte-identity with the reviewed planner for every plan without a correction pin (P / M / D plan shas)."""
        import importlib.util
        import subprocess
        import tempfile
        r = subprocess.run(["git", "-C", str(pathlib.Path(__file__).resolve().parent), "show",
                            "fc10a3645f1184b6807c40dfd526406684fca1bf:scripts/matrix-map/s8/s8_load_plan.py"],
                           capture_output=True)
        if r.returncode != 0:
            self.skipTest("reviewed commit fc10a364 not available in this clone")
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "s8_load_plan_fc10a364.py"
            f.write_bytes(r.stdout)
            spec = importlib.util.spec_from_file_location("s8_load_plan_fc10a364", f)
            old = importlib.util.module_from_spec(spec)
            sys.modules["s8_load_plan_fc10a364"] = old  # dataclasses resolve the defining module by name
            try:
                spec.loader.exec_module(old)
            except BaseException:
                sys.modules.pop("s8_load_plan_fc10a364", None)
                raise
        for name, state in (("first_load", {}), ("replay", replay_state(corrected=False, full_unlocated=False))):
            new_plan = build_plan(export(), EXPORT_SHA, manifest(), snap(**state))
            old_snap = old.Snapshot(**{k: v for k, v in snap(**state).__dict__.items()})
            with self.subTest(case=name):
                self.assertEqual(new_plan.sha256(), old.build_plan(export(), EXPORT_SHA, manifest(), old_snap).sha256())
        sys.modules.pop("s8_load_plan_fc10a364", None)


class LoaderLocationCorrectionTests(unittest.TestCase):
    def test_run_binds_the_correction_before_any_database_read(self):
        import s8_aquatic_load as lo

        class NoDb:
            autocommit = False

            def cursor(self):
                raise AssertionError("database touched before the correction was bound")
        raw_check, sha = recheck_file()
        m = manifest()
        m["overlap_recheck_sha256"] = sha
        lraw = loc_raw()
        saved = lo.verify_code_identity
        lo.verify_code_identity = lambda _s: None
        try:
            with self.assertRaisesRegex(PlanError, "its file is required"):
                lo.run(NoDb(), export(), EXPORT_SHA, dict(m, location_correction=pinned_manifest(lraw)["location_correction"]),
                       overlap_recheck_raw=raw_check, **START)
            with self.assertRaisesRegex(PlanError, "does not pin one"):
                lo.run(NoDb(), export(), EXPORT_SHA, m, overlap_recheck_raw=raw_check, location_correction_raw=lraw,
                       **START)
        finally:
            lo.verify_code_identity = saved

    def test_snapshot_reads_the_location_columns(self):
        import inspect
        import s8_aquatic_load as lo
        src = inspect.getsource(lo.read_snapshot)
        for col in ("coordinate_quality_tier", "source_site_id", "longitude", "latitude", "notes"):
            self.assertIn(col, src.split("FROM matrix_map.samples WHERE source_station_key LIKE")[0])

    def test_cli_validate_reports_bound_stations(self):
        import contextlib
        import io
        import json as _json
        import tempfile
        import s8_aquatic_load as lo
        e = export()
        raw_e = _json.dumps(e).encode("ascii")
        import hashlib
        lraw = loc_raw()
        m = pinned_manifest(lraw)
        m["export_sha256"] = hashlib.sha256(raw_e).hexdigest()
        with tempfile.TemporaryDirectory() as d:
            pe, pm, pl = (pathlib.Path(d) / n for n in ("e.json", "m.json", "l.json"))
            pe.write_bytes(raw_e)
            pm.write_text(_json.dumps(m), encoding="utf-8")
            pl.write_bytes(lraw)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = lo.main(["--export", str(pe), "--manifest", str(pm), "--mode", "validate", "--location-correction",
                              str(pl)])
            self.assertEqual(rc, 0)
            self.assertEqual(_json.loads(out.getvalue())["location_correction_bound_stations"], 1)
            with self.assertRaisesRegex(PlanError, "its file is required"):
                lo.main(["--export", str(pe), "--manifest", str(pm), "--mode", "validate"])



# ------------------------------------------------------------------------------------------
# D1 (owner 2026-12-19): disposition scopes for one cumulative S8 + retained interchange. Synthetic only.
# ------------------------------------------------------------------------------------------
# No-scope plan hashes computed with the UNCHANGED main planner (sha256 c1281587...d74d5) on these fixtures: the D1
# change must leave every no-scope plan byte-identical (fresh and replay).
MAIN_PLAN_SHA = {
    "base_fresh": "28d9a23ffb0a3e0ae2747a7b6301aa232043ee0097dbe252ddad9da14c0ae7a5",
    "base_fresh_replay": "3e93eb4c3efb44c2840bfb299a89952cd5659748dfb885b59301d4874c61cfe6",
    "bounds_false_fresh": "100c77d698995917004d0bde1ada35f1511c9481f779a2c59027659a723596f1",
    "bounds_false_fresh_replay": "31c8cc6b94dcf20f1b06214d54d10bb34ecd67b011bce4c53340a4130d1146f5",
    "refs_na_pt_fresh": "32184710e743d119112d0db878571fdd960a512277400e743ff5fde89e1b5b0f",
    "refs_na_pt_fresh_replay": "1f62da7291316a65b16945676c7d004a8a0578c1bfc217d108b1bed8f1f7cea6",
}
# args_summary keys of the audit row written by the UNCHANGED main loader for a load without a location correction.
AUDIT_KEYS_MAIN = ("aquatic_response_sha256", "catalog_mapping_ref", "counts", "coverage_refs", "dra_content_sha256",
                   "dra_id", "interchange_sha256", "loader_git_sha", "manifest_sha256", "na_coverage_count",
                   "operation_key", "overlap_candidate_list_sha256", "overlap_recheck_sha256",
                   "overlap_recheck_substantive_sha256", "plan_sha256", "positions_by_kind", "preflight")
# Legacy (scope-less) goldens with the REAL export sha256 of the canonical fixture bytes, computed with the UNCHANGED
# main planner and loader (ed4bba0f): (plan sha256 = sha256 of its canonical JSON, canonical JSON length) and the
# sha256 of the audit args_summary JSON (fake cursor, synthetic preflight).
LEGACY_GOLDEN = {
    "base": {"export": "575763d63c76bc34",
             "fresh": ("30408d5716fcc1388f7e088bee36f7e3efc0a67407ab005d8a4c674545f71445", 7216),
             "replay": ("94c244569b63abb015bd297a07b6f13142a97c1f5fcf9baf8c5bed6a9b36fa57", 2569),
             "audit": "f40c1b50380e546f21a4e18665d161f048847018fed7a25c0d5f9fac6af7afc7"},
    "bounds_false": {"export": "575763d63c76bc34",
                     "fresh": ("726be2138773e151e457af29a545e4b2fe4254c3447601d09437fe82ffd9e62c", 5407),
                     "replay": ("1be968479cb35e348163eadffa2c43304c992e708a1f10678bb70901d7266937", 2602),
                     "audit": "8baa35ccd0c9cb7df083a90ed7f370ce1178673888c351754805461bf58d5e58"},
    "refs_na_pt": {"export": "27f4b195d9cbee63",
                   "fresh": ("2e37db60e3eea63517849ad1111582e162e530a9070183f4418cc702a7c6cd77", 7192),
                   "replay": ("c1139816fa045c1bf7787e768421aef286689b6ef3cfbe1f7ef05ff807c5a9ec", 2530),
                   "audit": "a8f512b13f93162f700f300a6122f28ac44e5b36f349dc80bf6fb1a8ac14de95"},
}
T3_DISP, T5_DISP = "AQ-SYN-T3-DISP-1", "AQ-SYN-T5-DISP-1"
S8_RECORDS = ("R1", "R2", "R3", "R4", "R5", "R6")


# Synthetic approved row notes (Q7 round): each keeps the required phrase and asserts nothing about fraction.
T3_NOTE = "Synthetic retained table A result; its basis and methods are not established in retained S8 evidence"
T5_NOTE = "Synthetic retained table B result; reported as total; methods are not established in retained S8 evidence"


def scopes() -> dict:
    return {"S8": {"source_tables": [{"page": 1, "table": "T1"}]},
            "T3": {"source_tables": [{"page": 2, "table": "Syn T3"}], "release_disposition_ref": T3_DISP,
                   "d1_destination_ref": "AQ-SYN-T3-D1", "printed_threshold_representation_ref": "AQ-SYN-T3-PT",
                   "row_note": T3_NOTE},
            "T5": {"source_tables": [{"page": 3, "table": "Syn T5"}], "release_disposition_ref": T5_DISP,
                   "d1_destination_ref": "AQ-SYN-T5-D1", "na_record_permission_ref": "AQ-SYN-T5-NA",
                   "row_note": T5_NOTE}}


def mixed(sc: dict | None = None) -> tuple[dict, dict]:
    """The base S8 fixture plus three retained-scope records on the existing S8 event EV-1 (no new sample or event): a point
    (T3), a printed '<' (T3) and an NA (T5). Scopes mirrored in the interchange approvals and the manifest."""
    e, m = export(), manifest()
    e["records"] += [_rec("X1", "EV-1", "AN-A", "POINT", "0.7", origin="RETAINED_BATCH_REUSE", line=11, page=2,
                          table="Syn T3"),
                     _rec("X2", "EV-1", "AN-A", "BOUND", "0.02", origin="RETAINED_DIRECT", line=12, page=2,
                          table="Syn T3"),
                     _rec("X3", "EV-1", "AN-B", "NOT_ANALYZED", None, origin="RETAINED_BATCH_REUSE", line=13, page=3,
                          table="Syn T5")]
    for r in e["records"][-3:]:  # retained-scope records carry their raw unit and raw basis as printed
        r.update(unit="mg/kg", raw_basis=f"synthetic raw basis {r['occurrence_id']}")
    m["occurrence_bindings"]["X1"] = _bind("X1", "synthetic_a")
    sc = scopes() if sc is None else sc
    e["approvals"]["disposition_scopes"] = copy.deepcopy(sc)
    m["disposition_scopes"] = copy.deepcopy(sc)
    return e, m


def set_scopes(e: dict, m: dict, sc: dict) -> None:
    e["approvals"]["disposition_scopes"] = copy.deepcopy(sc)
    m["disposition_scopes"] = copy.deepcopy(sc)


def _occ(x: str) -> str:
    return x.split(":", 1)[1]


def s8_rows(plan) -> dict:
    """Every planned S8-record row of a plan, keyed by table and occurrence (records R*)."""
    out = {}
    for name in ("measurements", "positions", "positions_update"):
        for row in getattr(plan, name):
            if _occ(row["source_occurrence_id"]) in S8_RECORDS:
                out[(name, row["source_occurrence_id"])] = row
    for name in ("samples", "events"):
        for row in getattr(plan, name):
            out[(name, row.get("source_event_key") or row["source_station_key"])] = row
    return out


class DispositionScopeTests(unittest.TestCase):
    # --- (c) backward compatibility -------------------------------------------------------------------
    def test_no_scope_plans_hash_exactly_as_main(self):
        e2, m2 = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        for name, e, m in (("base_fresh", export(), manifest()), ("bounds_false_fresh", export(), manifest(bounds=False)),
                           ("refs_na_pt_fresh", e2, m2)):
            p = build_plan(copy.deepcopy(e), EXPORT_SHA, copy.deepcopy(m), snap())
            self.assertEqual(p.sha256(), MAIN_PLAN_SHA[name], name)
            self.assertNotIn("disposition_scopes", p.inputs)
            rp = build_plan(copy.deepcopy(e), EXPORT_SHA, copy.deepcopy(m), snap(**loaded_state(p)))
            self.assertEqual(rp.sha256(), MAIN_PLAN_SHA[name + "_replay"], name)

    def test_s8_rows_identical_with_and_without_scopes(self):
        plain = build_plan(export(), EXPORT_SHA, manifest(), snap())
        e, m = mixed()
        scoped = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(s8_rows(scoped), s8_rows(plain))
        self.assertTrue(s8_rows(plain))
        # Two-sided: the scoped plan does carry more (the retained rows) and binds the scopes into its hash.
        self.assertNotEqual(scoped.sha256(), plain.sha256())
        self.assertEqual(scoped.inputs["disposition_scopes"], scopes())

    def test_loaded_s8_rows_replay_unchanged_under_a_mixed_interchange(self):
        # S8 loaded first under the plain interchange, then the cumulative interchange: every loaded S8 row is
        # replay-matched (0 S8 writes) and only the retained rows insert.
        plain = build_plan(export(), EXPORT_SHA, manifest(), snap())
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap(**loaded_state(plain)))
        c = p.counts()
        self.assertEqual((c["samples_insert"], c["events_insert"], c["pre_existing_matched"], c["create_dra"]),
                         (0, 0, 2, False))
        self.assertEqual(sorted(_occ(x["occurrence"]) for x in p.positions_matched), ["R1", "R2"])
        self.assertEqual(sorted(_occ(x["source_occurrence_id"]) for x in p.measurements), ["X1"])
        self.assertEqual(sorted(_occ(x["source_occurrence_id"]) for x in p.positions), ["X1", "X2", "X3"])
        # And the cumulative load replays to zero writes.
        again = build_plan(e, EXPORT_SHA, m, snap(**loaded_state(p) | {
            "existing_occurrences": {**loaded_state(plain)["existing_occurrences"], **loaded_state(p)["existing_occurrences"]},
            "existing_positions": {**loaded_state(plain)["existing_positions"], **loaded_state(p)["existing_positions"]},
            "existing_station_keys": loaded_state(plain)["existing_station_keys"],
            "existing_event_keys": loaded_state(plain)["existing_event_keys"]}))
        c = again.counts()
        self.assertEqual((c["measurements_insert"], c["positions_insert"], c["pre_existing_matched"],
                          c["positions_matched"]), (0, 0, 3, 5))

    def test_a_loaded_s8_row_relabelled_into_a_retained_scope_is_stale(self):
        # Two-sided for the replay guard: moving an S8 table into a retained scope changes its rows' ref/origin,
        # so the loaded S8 rows no longer replay and the whole operation is refused.
        plain = build_plan(export(), EXPORT_SHA, manifest(), snap())
        e, m = mixed()
        for r in e["records"]:
            if r["occurrence_id"] in S8_RECORDS:
                r.update(origin="RETAINED_DIRECT", unit=r.get("unit") or "mg/kg", raw_basis="synthetic raw basis")
        sc = scopes()
        sc["S8"]["source_tables"] = [{"page": 9, "table": "Unused"}]
        sc["T3"]["source_tables"].append({"page": 1, "table": "T1"})
        del sc["T3"]["printed_threshold_representation_ref"]  # so the relabelled bound is not re-kinded
        set_scopes(e, m, sc)
        e["records"].append(_rec("S1", "EV-1", "AN-B", "POINT", "4.0", line=14, page=9, table="Unused"))
        m["occurrence_bindings"]["S1"] = _bind("S1", "synthetic_b")
        with self.assertRaisesRegex(PlanError, "differs from the current interchange|SOURCE_KEY|no longer authorized"):
            build_plan(e, EXPORT_SHA, m, snap(**loaded_state(plain)))

    # --- (a) origins per scope ------------------------------------------------------------------------
    def test_retained_origins_load_only_in_a_retained_scope(self):
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap())
        by_occ = {_occ(x["source_occurrence_id"]): x for x in p.positions}
        self.assertEqual({k: by_occ[k]["source_origin"] for k in ("X1", "X2", "X3")},
                         {"X1": "RETAINED_BATCH_REUSE", "X2": "RETAINED_DIRECT", "X3": "RETAINED_BATCH_REUSE"})
        self.assertEqual({k: by_occ[k]["source_origin"] for k in ("R1", "R2")}, {"R1": "S8_NEW", "R2": "REUSED_S7"})
        x1 = next(x for x in p.measurements if _occ(x["source_occurrence_id"]) == "X1")
        self.assertEqual(x1["source_origin"], "RETAINED_BATCH_REUSE")

    def test_retained_origin_refused_without_scopes(self):
        for origin in ("RETAINED_BATCH_REUSE", "RETAINED_DIRECT"):
            e = export()
            e["records"][1]["origin"] = origin
            with self.assertRaisesRegex(PlanError, "origin must be one of"):
                build_plan(e, EXPORT_SHA, manifest(), snap())

    def test_origin_must_match_its_scope(self):
        cases = (("R2", "RETAINED_DIRECT", "not allowed in disposition scope S8"),
                 ("X1", "S8_NEW", "not allowed in disposition scope T3"),
                 ("X3", "REUSED_S6", "not allowed in disposition scope T5"),
                 ("X2", "REUSED_S7", "not allowed in disposition scope T3"))
        for occ, origin, msg in cases:
            e, m = mixed()
            r = next(x for x in e["records"] if x["occurrence_id"] == occ)
            r["origin"] = origin
            if origin == "REUSED_S7":
                r.update(accepted_interpretation_input="s7_interp", derivative_line_sha256="e" * 64)
            with self.assertRaisesRegex(PlanError, msg):
                build_plan(e, EXPORT_SHA, m, snap())
        e, m = mixed()  # two-sided: the truthful origins plan
        build_plan(e, EXPORT_SHA, m, snap())

    # --- (b) refs per scope ---------------------------------------------------------------------------
    def test_each_row_carries_its_scope_release_ref(self):
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap())
        refs = {_occ(x["source_occurrence_id"]): x["release_disposition_ref"] for x in p.positions + p.measurements}
        self.assertEqual(refs, {"R1": "AQ-STAGE-1", "R2": "AQ-STAGE-1", "X1": T3_DISP, "X2": T3_DISP, "X3": T5_DISP})

    def test_coverage_refs_gate_per_scope(self):
        from s8_load_plan import kind_of
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertEqual(kinds_of(p), {"R1": "MEASURED", "R2": "MEASURED", "X1": "MEASURED",
                                       "X2": "PRINTED_LESS_THAN", "X3": "NOT_ANALYZED"})
        # The S8 NA has no S8 NA permission: deferred, although T5 holds one.
        self.assertIn({"occurrence": f"{NS}:R3", "reason": "NA_PERMISSION_ABSENT", "role": "NOT_ANALYZED"}, p.deferred)
        # Without its scope's threshold ref a retained bound is deferred: B4 ESTABLISHED (the S8 value) never makes
        # it a measurement.
        sc = scopes()
        del sc["T3"]["printed_threshold_representation_ref"]
        set_scopes(e, m, sc)
        rec = next(x for x in e["records"] if x["occurrence_id"] == "X2")
        self.assertEqual(kind_of(rec, e, m), ("DEFERRED", "BOUND_B4_OR_DISPOSITION_UNRESOLVED"))
        self.assertEqual(kind_of(e["records"][0], e, m), ("MEASURED", None))  # the S8 bound R1 under B4
        # Without its scope's NA permission a retained NA is deferred.
        sc = scopes()
        del sc["T5"]["na_record_permission_ref"]
        set_scopes(e, m, sc)
        rec = next(x for x in e["records"] if x["occurrence_id"] == "X3")
        self.assertEqual(kind_of(rec, e, m), ("DEFERRED", "NA_PERMISSION_ABSENT"))
        # The S8 refs never reach a retained scope: S8 NA + threshold refs present, retained scope refs absent.
        e, m = with_refs(*mixed(), na=True, pt=True)
        sc = scopes()
        for s in ("T3", "T5"):
            for k in ("na_record_permission_ref", "printed_threshold_representation_ref"):
                sc[s].pop(k, None)
        set_scopes(e, m, sc)
        rec = {x["occurrence_id"]: x for x in e["records"]}
        self.assertEqual(kind_of(rec["R3"], e, m), ("NOT_ANALYZED", None))
        self.assertEqual(kind_of(rec["X2"], e, m), ("DEFERRED", "BOUND_B4_OR_DISPOSITION_UNRESOLVED"))
        self.assertEqual(kind_of(rec["X3"], e, m), ("DEFERRED", "NA_PERMISSION_ABSENT"))

    def test_record_in_no_declared_scope_is_refused(self):
        e, m = mixed()
        e["records"].append(_rec("X4", "EV-1", "AN-A", "POINT", "0.9", origin="RETAINED_DIRECT", line=15, page=4,
                                 table="Syn T4"))
        e["records"][-1]["raw_basis"] = "synthetic raw basis X4"
        m["occurrence_bindings"]["X4"] = _bind("X4", "synthetic_a")
        with self.assertRaisesRegex(PlanError, "in no declared disposition scope"):
            build_plan(e, EXPORT_SHA, m, snap())
        sc = scopes()  # two-sided: declaring the table admits it
        sc["T4"] = {"source_tables": [{"page": 4, "table": "Syn T4"}], "release_disposition_ref": "AQ-SYN-T4-DISP-1",
                    "row_note": T3_NOTE}
        set_scopes(e, m, sc)
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertIn("X4", [_occ(x["source_occurrence_id"]) for x in p.measurements])
        # Same page, different printed label: not the declared table.
        e, m = mixed()
        e["records"][-1]["source_position"]["table"] = "Syn T5 "
        with self.assertRaisesRegex(PlanError, "in no declared disposition scope"):
            build_plan(e, EXPORT_SHA, m, snap())

    def test_scope_shape_refusals(self):
        def variant(fn):
            sc = scopes()
            fn(sc)
            return sc
        bad = {
            "no S8 scope": variant(lambda s: s.pop("S8")),
            "only S8": {"S8": scopes()["S8"]},
            "not an object": [],
            "S8 names a ref": variant(lambda s: s["S8"].update(release_disposition_ref="AQ-STAGE-1")),
            "S8 names a coverage ref": variant(lambda s: s["S8"].update(na_record_permission_ref="AQ-X")),
            "retained ref missing": variant(lambda s: s["T3"].pop("release_disposition_ref")),
            "retained ref blank": variant(lambda s: s["T3"].update(release_disposition_ref=" ")),
            "retained unknown field": variant(lambda s: s["T3"].update(origins=["RETAINED_DIRECT"])),
            "coverage ref blank": variant(lambda s: s["T5"].update(na_record_permission_ref="")),
            "bad scope id": variant(lambda s: s.update({"t4": {"source_tables": [{"page": 8, "table": "x"}],
                                                               "release_disposition_ref": "AQ-Y"}})),
            "no tables": variant(lambda s: s["T3"].update(source_tables=[])),
            "table extra key": variant(lambda s: s["T3"]["source_tables"][0].update(row=1)),
            "page not int": variant(lambda s: s["T3"]["source_tables"][0].update(page="2")),
            "page bool": variant(lambda s: s["T3"]["source_tables"][0].update(page=True)),
            "page zero": variant(lambda s: s["T3"]["source_tables"][0].update(page=0)),
            "table blank": variant(lambda s: s["T3"]["source_tables"][0].update(table=" ")),
            "table twice": variant(lambda s: s["T5"]["source_tables"].append({"page": 2, "table": "Syn T3"})),
            "S8 table claimed by a retained scope": variant(lambda s: s["T5"]["source_tables"].append(
                {"page": 1, "table": "T1"})),
            "table twice, case/space variant": variant(lambda s: s["T5"]["source_tables"].append(
                {"page": 1, "table": " t1"})),
            "release ref shared": variant(lambda s: s["T5"].update(release_disposition_ref=T3_DISP)),
            "release ref shared, case/space variant": variant(
                lambda s: s["T5"].update(release_disposition_ref=" " + T3_DISP.lower())),
        }
        from s8_load_plan import validate_export, validate_manifest
        bad["null (present is not absent)"] = None
        for name, sc in bad.items():
            # Mirrored on both sides, so only the shape check itself can refuse (never the mirror check).
            e, m = mixed()
            set_scopes(e, m, sc)
            with self.assertRaisesRegex(PlanError, r"^manifest\.disposition_scopes", msg=name):
                validate_manifest(m)
            with self.assertRaisesRegex(PlanError, r"^interchange\.approvals\.disposition_scopes", msg=name):
                validate_export(e)
            with self.assertRaisesRegex(PlanError, r"^manifest\.disposition_scopes", msg=name):
                build_plan(e, EXPORT_SHA, m, snap())
        e, m = mixed()  # two-sided: the well-formed scopes pass both shape checks
        validate_manifest(m)
        validate_export(e)

    def test_declared_scope_without_records_is_refused(self):
        e, m = mixed()
        e["records"] = [r for r in e["records"] if r["occurrence_id"] != "X3"]
        with self.assertRaisesRegex(PlanError, r"\['T5'\] declared but carry no record"):
            build_plan(e, EXPORT_SHA, m, snap())

    def test_scopes_must_be_mirrored(self):
        e, m = mixed()
        del m["disposition_scopes"]
        with self.assertRaisesRegex(PlanError, "does not match manifest.disposition_scopes"):
            build_plan(e, EXPORT_SHA, m, snap())
        e, m = mixed()
        m["disposition_scopes"]["T5"]["release_disposition_ref"] = "AQ-SYN-OTHER"
        with self.assertRaisesRegex(PlanError, "does not match manifest.disposition_scopes"):
            build_plan(e, EXPORT_SHA, m, snap())
        e, m = export(), manifest()  # manifest-only scopes on a plain interchange
        m["disposition_scopes"] = scopes()
        with self.assertRaisesRegex(PlanError, "does not match manifest.disposition_scopes"):
            build_plan(e, EXPORT_SHA, m, snap())

    def test_retained_scope_needs_its_own_d1_and_its_own_release_ref(self):
        sc = scopes()
        del sc["T5"]["d1_destination_ref"]
        with self.assertRaisesRegex(PlanError, "scope T5: a NOT_ANALYZED or PRINTED_LESS_THAN permission requires"):
            self._plan(sc)
        # The S8 d1 (approvals) never satisfies a retained scope.
        with self.assertRaisesRegex(PlanError, "scope T5: a NOT_ANALYZED or PRINTED_LESS_THAN permission requires"):
            self._plan(sc, s8_d1=True)
        for variant in ("AQ-STAGE-1", "AQ-STAGE-1 ", " aq-stage-1"):  # the S8 staging ref, or a spelling of it
            sc = scopes()
            sc["T3"]["release_disposition_ref"] = variant
            with self.assertRaisesRegex(PlanError, "repeats the S8 staging_disposition.ref", msg=repr(variant)):
                self._plan(sc)
        # Two-sided: the scope's own d1 and a distinct ref plan (also with the S8 d1 present).
        self._plan(scopes())
        self._plan(scopes(), s8_d1=True)

    def _plan(self, sc, s8_d1: bool = False):
        e, m = mixed(sc)
        if s8_d1:
            e, m = with_refs(e, m, na=False, pt=False, d1=True)
        return build_plan(e, EXPORT_SHA, m, snap())

    def test_scope_invariant_refuses_a_tampered_row(self):
        from s8_load_plan import _assert_plan_invariants
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap())
        _assert_plan_invariants(p)
        for occ, field, value in (("X2", "release_disposition_ref", "AQ-STAGE-1"), ("X3", "source_origin", "S8_NEW"),
                                  ("R1", "release_disposition_ref", T3_DISP), ("R1", "source_origin", "RETAINED_DIRECT"),
                                  ("R2", "release_disposition_ref", "AQ-SYN-NOT-A-SCOPE-REF")):
            q = copy.deepcopy(p)
            row = next(x for x in q.positions if _occ(x["source_occurrence_id"]) == occ)
            row[field] = value
            if row["position_kind"] == "MEASURED":  # keep the measurement equal so only the scope check can fire
                mrow = next(x for x in q.measurements if x["source_occurrence_id"] == row["source_occurrence_id"])
                mrow[field] = value
            with self.assertRaisesRegex(PlanError, "position origin / ref", msg=f"{occ}.{field}"):
                _assert_plan_invariants(q)
        q = copy.deepcopy(p)
        q.positions[0]["source_position"]["page"] = 7
        with self.assertRaisesRegex(PlanError, "in a declared disposition scope"):
            _assert_plan_invariants(q)

    def test_retained_bound_with_a_binding_is_never_measured(self):
        # A retained bound that HAS a measurement binding, with the S8 B4 established (fixture) and no scope threshold
        # ref: it stays DEFERRED and its binding unused. If kind_of ever measured it under the S8 B4, the plan
        # invariant itself refuses (mutant M5 dies here with "no censored measurement in a retained scope").
        sc = scopes()
        del sc["T3"]["printed_threshold_representation_ref"]
        e, m = mixed(sc)
        m["occurrence_bindings"]["X2"] = _bind("X2", "synthetic_a")
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertIn({"occurrence": f"{NS}:X2", "reason": "BOUND_B4_OR_DISPOSITION_UNRESOLVED", "role": "BOUND"},
                      p.deferred)
        self.assertIn(f"{NS}:X2", p.unused_bindings)
        self.assertFalse(any(x["censored"] for x in p.measurements if _occ(x["source_occurrence_id"]) == "X2"))

    def test_invariant_refuses_censored_measurement_or_promotion_in_a_retained_scope(self):
        from s8_load_plan import _assert_plan_invariants
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap())
        _assert_plan_invariants(p)
        # A censored measurement in scope T3 (shape-valid bound row, equal provenance on its MEASURED position).
        q = copy.deepcopy(p)
        x1 = next(x for x in q.measurements if _occ(x["source_occurrence_id"]) == "X1")
        x1.update(censored=True, qualifier="<", detection_limit=x1["value"], raw_value=None)
        with self.assertRaisesRegex(PlanError, "no censored measurement in a retained scope"):
            _assert_plan_invariants(q)
        # The same tamper on an S8-scope measurement is a legitimate B4 bound (two-sided).
        q = copy.deepcopy(p)
        r2 = next(x for x in q.measurements if _occ(x["source_occurrence_id"]) == "R2")
        r2.update(censored=True, qualifier="<", detection_limit=r2["value"], raw_value=None)
        _assert_plan_invariants(q)
        # A PRINTED_LESS_THAN -> MEASURED lifecycle correction in scope T3.
        q = copy.deepcopy(p)
        pos = next(x for x in q.positions if _occ(x["source_occurrence_id"]) == "X1")
        q.positions.remove(pos)
        q.positions_update.append(pos)
        with self.assertRaisesRegex(PlanError, "no PRINTED_LESS_THAN -> MEASURED correction in a retained scope"):
            _assert_plan_invariants(q)
        # The same move for an S8-scope measurement passes the scope invariant (two-sided).
        q = copy.deepcopy(p)
        pos = next(x for x in q.positions if _occ(x["source_occurrence_id"]) == "R2")
        q.positions.remove(pos)
        q.positions_update.append(pos)
        _assert_plan_invariants(q)

    def test_audit_records_scopes_only_when_declared(self):
        import json as _json
        import s8_aquatic_load as lo

        class AuditCursor:
            def __init__(self):
                self.audit = None
                self.rowcount = 1

            def execute(self, sql, params=None):
                if "service_role_audit" in sql:
                    self.audit = _json.loads(params[1])

            def fetchone(self):
                return ("syn-id",)

            def fetchall(self):
                return []

        def audit(e, m):
            p = build_plan(e, EXPORT_SHA, m, snap())
            cur = AuditCursor()
            summary = lo.apply_plan(cur, p, m, EXPORT_SHA, snap())
            self.assertEqual(cur.audit, _json.loads(_json.dumps(summary)))
            return cur.audit

        plain = audit(export(), manifest())
        # The scope-less audit shape is exactly the pre-D1 key set.
        self.assertEqual(sorted(plain), sorted(AUDIT_KEYS_MAIN))
        e, m = mixed()
        scoped = audit(e, m)
        self.assertEqual(sorted(set(scoped) - set(plain)),
                         ["disposition_scopes", "positions_written_by_scope", "row_note_sha256"])
        self.assertEqual(scoped["row_note_sha256"],
                         {"T3": hashlib.sha256(T3_NOTE.encode()).hexdigest(),
                          "T5": hashlib.sha256(T5_NOTE.encode()).hexdigest()})
        self.assertEqual(scoped["disposition_scopes"], scopes())
        zero = {"MEASURED": 0, "NOT_ANALYZED": 0, "PRINTED_LESS_THAN": 0}
        self.assertEqual(scoped["positions_written_by_scope"],
                         {"S8": {**zero, "MEASURED": 2}, "T3": {**zero, "MEASURED": 1, "PRINTED_LESS_THAN": 1},
                          "T5": {**zero, "NOT_ANALYZED": 1}})
        # The S8 coverage_refs stay the S8 scope's (no NA permission), while T5 names the one that wrote its NA row.
        self.assertIsNone(scoped["coverage_refs"]["na_record_permission_ref"])
        self.assertEqual(scoped["disposition_scopes"]["T5"]["na_record_permission_ref"], "AQ-SYN-T5-NA")

    # --- Q7 round: scope-specific row notes ------------------------------------------------------------
    def test_retained_rows_carry_the_scope_note_never_basis_note(self):
        from s8_load_plan import KIND_PREFIX, POSITION_NOTE
        self.assertEqual({k: KIND_PREFIX[k] + BASIS_NOTE for k in KIND_PREFIX}, POSITION_NOTE)
        e, m = mixed()
        raw_x1 = "Syn-Basis  as Printed, X1"  # verbatim: case, hyphen and double space are kept
        next(r for r in e["records"] if r["occurrence_id"] == "X1")["raw_basis"] = raw_x1
        p = build_plan(e, EXPORT_SHA, m, snap())
        pos = {_occ(x["source_occurrence_id"]): x["notes"] for x in p.positions}
        mea = {_occ(x["source_occurrence_id"]): x["notes"] for x in p.measurements}

        def block(note, table, occ, raw=None):
            return (f"{note}; table as printed: {table}; raw unit as printed: mg/kg; raw basis as printed: "
                    f"{raw or 'synthetic raw basis ' + occ}")
        self.assertEqual(pos["X1"], block(T3_NOTE, "Syn T3", "X1", raw_x1))
        self.assertEqual(pos["X2"], "printed less-than threshold: detection-limit meaning not established; "
                         + block(T3_NOTE, "Syn T3", "X2"))
        self.assertEqual(pos["X3"], "not analyzed as printed in the source; " + block(T5_NOTE, "Syn T5", "X3"))
        # The full measurement note: the S8 notes layout with the scope block in the BASIS_NOTE slot.
        self.assertEqual(mea["X1"], "printed: 0.7; analyte as printed: Analyte AN-A; original role: MEASUREMENT; "
                         f"candidate: cand-X1 (synthetic_candidate line 11 sha256 {'d' * 64}); "
                         + block(T3_NOTE, "Syn T3", "X1", raw_x1)
                         + f"; catalog mapping: CAT-1#X1 (decision sha256 {DECISION_SHA}); {QUAL}")
        for k in ("X1", "X2", "X3"):
            self.assertNotIn(BASIS_NOTE, pos[k])
            self.assertNotRegex(pos[k], r"(?i)fraction[^.;]*not established")
        self.assertNotIn(BASIS_NOTE, mea["X1"])
        # Two-sided: the S8 rows keep BASIS_NOTE, byte-identical to the scope-less plan.
        plain = build_plan(export(), EXPORT_SHA, manifest(), snap())
        self.assertEqual(s8_rows(p), s8_rows(plain))
        self.assertTrue(all(BASIS_NOTE in pos[k] for k in ("R1", "R2")) and BASIS_NOTE in mea["R1"])

    def test_row_note_refusals(self):
        def variant(fn):
            sc = scopes()
            fn(sc)
            return sc
        bad = {
            "missing": variant(lambda s: s["T3"].pop("row_note")),
            "blank": variant(lambda s: s["T3"].update(row_note="  ")),
            "not a string": variant(lambda s: s["T3"].update(row_note=["x"])),
            "no required phrase": variant(lambda s: s["T3"].update(row_note="Synthetic note without the limitation")),
            "contains BASIS_NOTE": variant(lambda s: s["T3"].update(row_note=BASIS_NOTE)),
            "blanket fraction claim": variant(lambda s: s["T3"].update(
                row_note="Synthetic; fraction: not established in retained S8 evidence")),
            "blanket fraction claim, plural": variant(lambda s: s["T5"].update(
                row_note="Synthetic; basis and fractions are not established in retained S8 evidence")),
            "S8 declares a row_note": variant(lambda s: s["S8"].update(row_note=T3_NOTE)),
        }
        from s8_load_plan import validate_export, validate_manifest
        for name, sc in bad.items():
            e, m = mixed()
            set_scopes(e, m, sc)
            with self.assertRaisesRegex(PlanError, r"^manifest\.disposition_scopes", msg=name):
                validate_manifest(m)
            with self.assertRaisesRegex(PlanError, r"^interchange\.approvals\.disposition_scopes", msg=name):
                validate_export(e)
        # Two-sided: a note that names a reported fraction label (no blanket claim) is accepted.
        sc = scopes()
        sc["T3"]["row_note"] = "Synthetic table reports a total fraction label; methods are not established in " \
                               "retained S8 evidence"
        e, m = mixed(sc)
        p = build_plan(e, EXPORT_SHA, m, snap())
        self.assertIn("reports a total fraction label", next(x["notes"] for x in p.positions
                                                              if _occ(x["source_occurrence_id"]) == "X1"))

    def test_blanket_fraction_claim_lint_by_clause(self):
        from s8_load_plan import blanket_fraction_claim, validate_manifest
        tail = "; methods are not established in retained S8 evidence"
        refused = ("Synthetic: fraction is entirely unestablished", "Synthetic: fraction has not been established",
                   "Synthetic: fraction is not-established", "Synthetic fraction: unknown",
                   "Not established: the synthetic fraction", "Synthetic fractions are not known",
                   "Synthetic fraction not reported", "Synthetic FRACTION: NOT ESTABLISHED",
                   "Synthetic fraction, basis and methods are not established in retained S8 evidence")
        accepted = ("Synthetic retained result, keeping alpha, beta and gamma as printed. Synthetic delta, epsilon "
                    "and zeta are not established in retained S8 evidence",
                    "Synthetic table reports analytes as total, with fraction labels kept as printed; alpha, beta "
                    "and gamma are not established in retained S8 evidence",
                    "Synthetic fraction is as printed. Basis is not established in retained S8 evidence")
        for note in refused:
            self.assertTrue(blanket_fraction_claim(note + tail), note)
            e, m = mixed()
            sc = scopes()
            sc["T3"]["row_note"] = note + tail
            set_scopes(e, m, sc)
            with self.assertRaisesRegex(PlanError, "blanket claim", msg=note):
                validate_manifest(m)
        for note in accepted:  # two-sided: comma lists and fraction labels without a negation pass
            self.assertFalse(blanket_fraction_claim(note), note)
            sc = scopes()
            sc["T3"]["row_note"] = note
            e, m = mixed(sc)
            build_plan(e, EXPORT_SHA, m, snap())

    def test_retained_record_needs_raw_unit_and_raw_basis(self):
        for f, value in (("raw_basis", None), ("raw_basis", " "), ("unit", None), ("unit", "")):
            e, m = mixed()
            r = next(x for x in e["records"] if x["occurrence_id"] == "X3")
            if value is None:
                r.pop(f, None)
            else:
                r[f] = value
            with self.assertRaisesRegex(PlanError, f"retained-scope record needs a non-blank {f}",
                                        msg=f"{f}={value!r}"):
                build_plan(e, EXPORT_SHA, m, snap())
        for i in (0, 2):  # a scoped S8-scope record never carries raw_basis (R1 BOUND, R3 NOT_ANALYZED)
            e, m = mixed()
            e["records"][i]["raw_basis"] = "synthetic"
            with self.assertRaisesRegex(PlanError, rf"record R{i + 1}: raw_basis is carried only by retained-scope "
                                                   r"records$"):
                build_plan(e, EXPORT_SHA, m, snap())

    def test_unscoped_raw_basis_is_refused(self):
        from s8_load_plan import validate_export
        # Refused on key presence, whatever the value (a null or empty raw_basis is still the field).
        for i, value in [(i, "synthetic") for i in range(6)] + [(0, None), (1, ""), (2, None), (3, "")]:
            e = export()
            e["records"][i]["raw_basis"] = value
            with self.assertRaisesRegex(PlanError, rf"record R{i + 1}: raw_basis is carried only by retained-scope "
                                                   r"records \(this interchange declares no disposition_scopes\)",
                                        msg=f"R{i + 1} raw_basis={value!r}"):
                validate_export(e)
            with self.assertRaisesRegex(PlanError, "declares no disposition_scopes"):
                build_plan(e, EXPORT_SHA, manifest(), snap())
        validate_export(export())  # two-sided: the valid legacy interchange (no raw_basis) validates

    def test_retained_unit_and_raw_basis_are_verbatim(self):
        # Leading/trailing and inner spaces of raw_basis, and the spelling, case and spacing of a non-mg/kg unit, reach
        # the composed notes, measurements.unit / raw_unit and the position printed_unit byte-for-byte.
        raw = "  Syn  Basis, padded  "
        unit = "uG /  g"
        e, m = mixed()
        for r in e["records"]:
            if r["occurrence_id"] in ("X1", "X2", "X3"):
                r.update(raw_basis=raw, unit=unit)
        x1 = next(r for r in e["records"] if r["occurrence_id"] == "X1")
        # Its own analyte/substance, so the unit cannot mix with the S8 measurements of synthetic_a.
        x1.update(analyte_id="AN-C", printed_analyte="Analyte AN-C")
        x1["source_position"]["physical_column_index"] = 4
        m["substance_map"]["AN-C"] = "synthetic_c"
        m["occurrence_bindings"]["X1"] = _bind("X1", "synthetic_c")
        rows = {**copy.deepcopy(SUB_ROWS), "synthetic_c": {"id": "id-c", "key": "synthetic_c", "display_name": "C"}}
        p = build_plan(e, EXPORT_SHA, m, snap(substances={"synthetic_a": "id-a", "synthetic_b": "id-b",
                                                         "synthetic_c": "id-c"}, substance_rows=rows))
        pos = {_occ(x["source_occurrence_id"]): x for x in p.positions}
        mea = {_occ(x["source_occurrence_id"]): x for x in p.measurements}

        def block(note, table):
            return f"{note}; table as printed: {table}; raw unit as printed: {unit}; raw basis as printed: {raw}"
        self.assertEqual(pos["X1"]["notes"], block(T3_NOTE, "Syn T3"))
        self.assertEqual(pos["X2"]["notes"], "printed less-than threshold: detection-limit meaning not established; "
                         + block(T3_NOTE, "Syn T3"))
        self.assertEqual(pos["X3"]["notes"], "not analyzed as printed in the source; " + block(T5_NOTE, "Syn T5"))
        self.assertEqual(mea["X1"]["notes"],
                         "printed: 0.7; analyte as printed: Analyte AN-C; original role: MEASUREMENT; "
                         f"candidate: cand-X1 (synthetic_candidate line 11 sha256 {'d' * 64}); "
                         + block(T3_NOTE, "Syn T3")
                         + f"; catalog mapping: CAT-1#X1 (decision sha256 {DECISION_SHA}); {QUAL}")
        self.assertEqual((mea["X1"]["unit"], mea["X1"]["raw_unit"]), (unit, unit))
        self.assertEqual((pos["X1"]["printed_unit"], pos["X2"]["printed_unit"], pos["X3"]["printed_unit"]),
                         (unit, unit, None))

    def test_legacy_unscoped_inputs_match_main_golden_with_real_export_sha(self):
        # Valid legacy inputs (no scopes, no raw_basis): plan canonical JSON, plan hash and audit row bytes are pinned
        # to the UNCHANGED main planner and loader. The export sha256 is computed from the actual export bytes and
        # pinned into the manifest, never a reused constant.
        import json as _json
        import s8_aquatic_load as lo
        from s8_load_plan import canonical_json

        class AuditCursor:
            rowcount = 1

            def __init__(self):
                self.audit = None

            def execute(self, sql, params=None):
                if "service_role_audit" in sql:
                    self.audit = params[1]

            def fetchone(self):
                return ("syn-id",)

            def fetchall(self):
                return []

        e2, m2 = with_refs(export(), manifest(bounds=False), na=True, pt=True)
        cases = (("base", export(), manifest()), ("bounds_false", export(), manifest(bounds=False)),
                 ("refs_na_pt", e2, m2))
        for name, e, m in cases:
            raw = canonical_json(e)
            sha = hashlib.sha256(raw).hexdigest()
            self.assertNotEqual(sha, EXPORT_SHA)
            m = dict(m, export_sha256=sha)
            fresh = build_plan(loads_strict(raw), sha, copy.deepcopy(m), snap())
            replay = build_plan(loads_strict(raw), sha, copy.deepcopy(m), snap(**loaded_state(fresh)))
            gold = LEGACY_GOLDEN[name]
            self.assertEqual(sha[:16], gold["export"], name)
            self.assertEqual(fresh.inputs["interchange_sha256"], sha)
            for label, plan in (("fresh", fresh), ("replay", replay)):
                body = canonical_json(plan.to_json())
                self.assertEqual((hashlib.sha256(body).hexdigest(), len(body)), gold[label], f"{name} {label}")
                self.assertEqual(plan.sha256(), gold[label][0])
            cur = AuditCursor()
            lo.apply_plan(cur, fresh, m, sha, snap(), overlap_substantive_sha256="f" * 64, preflight={"x": 1})
            self.assertEqual(hashlib.sha256(cur.audit.encode()).hexdigest(), gold["audit"], name)
            self.assertNotIn("disposition_scopes", _json.loads(cur.audit))

    def test_note_invariant_refuses_tampered_notes(self):
        from s8_load_plan import _assert_plan_invariants
        e, m = mixed()
        p = build_plan(e, EXPORT_SHA, m, snap())
        for occ, notes in (("X3", "not analyzed as printed in the source; " + BASIS_NOTE),  # blanket note on retained
                           ("X2", "printed less-than threshold: detection-limit meaning not established"),  # no note
                           ("R1", "synthetic note without the basis text")):  # S8 row loses BASIS_NOTE
            q = copy.deepcopy(p)
            row = next(x for x in q.positions if _occ(x["source_occurrence_id"]) == occ)
            row["notes"] = notes
            with self.assertRaisesRegex(PlanError, "BASIS_NOTE", msg=occ):
                _assert_plan_invariants(q)
        q = copy.deepcopy(p)  # the measurement's notes are checked too
        next(x for x in q.measurements if _occ(x["source_occurrence_id"]) == "X1")["notes"] += "; " + BASIS_NOTE
        with self.assertRaisesRegex(PlanError, "never BASIS_NOTE"):
            _assert_plan_invariants(q)

    # --- D2 compatibility (not executed): a changed release caveat --------------------------------------
    def test_changed_caveat_validates_and_old_caveat_manifest_cannot_replay(self):
        from s8_load_plan import validate_manifest
        changed = ("Synthetic changed caveat: for the retained tables, basis and methods are not established in "
                   "retained S8 evidence; a reported fraction label is preserved without inference.")
        m_new = manifest()
        m_new["dra"]["release_caveat"] = changed
        validate_manifest(m_new)  # keeps the mandated phrase, no basis_established_ref
        self.assertNotIn("basis_established_ref", m_new["staging_disposition"])
        m_bad = manifest()
        m_bad["dra"]["release_caveat"] = "Synthetic changed caveat without the mandated limitation."
        with self.assertRaisesRegex(PlanError, "release_caveat must state"):
            validate_manifest(m_bad)
        live_new = {**LIVE_DRA, "release_caveat": changed}
        # After the (separately reviewed) caveat change, the old-caveat manifest is refused ...
        with self.assertRaisesRegex(PlanError, "DRA identity mismatch on 'release_caveat'"):
            build_plan(export(), EXPORT_SHA, manifest(), snap(dra=dict(live_new)))
        # ... a changed-caveat manifest is refused before the change ...
        with self.assertRaisesRegex(PlanError, "DRA identity mismatch on 'release_caveat'"):
            build_plan(export(), EXPORT_SHA, m_new, snap(dra=dict(LIVE_DRA)))
        # ... and it replays once the live DRA carries it.
        self.assertFalse(build_plan(export(), EXPORT_SHA, m_new, snap(dra=dict(live_new))).create_dra)

    def test_loader_validate_mode_accepts_a_mixed_interchange(self):
        import contextlib
        import io
        import json as _json
        import tempfile
        import s8_aquatic_load as lo
        e, m = mixed()
        with tempfile.TemporaryDirectory() as d:
            pe, pm = pathlib.Path(d) / "e.json", pathlib.Path(d) / "m.json"
            raw = _json.dumps(e).encode("utf-8")
            pe.write_bytes(raw)
            m["export_sha256"] = __import__("hashlib").sha256(raw).hexdigest()
            pm.write_text(_json.dumps(m), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = lo.main(["--export", str(pe), "--manifest", str(pm), "--mode", "validate"])
            self.assertEqual(rc, 0)
            self.assertEqual(_json.loads(out.getvalue())["kinds"],
                             {"DEFERRED": 3, "MEASURED": 4, "NOT_ANALYZED": 1, "PRINTED_LESS_THAN": 1})


class ReleaseGateEvaluationTests(unittest.TestCase):
    """The release gate's pure evaluation of its one-statement result (A1 visibility, serializer pin, open
    registrations, explicit expected start). Every case is two-sided against the passing row."""
    H = "c" * 64

    def row(self, **over):
        import s8_aquatic_load as lo
        s = lo.RELEASE_SERIALIZER
        r = {"role": "postgres", "session_replication_role": "origin",
             "visibility": [[rel, True, False] for rel in sorted(lo.RELEASE_GATE_RELATIONS)],
             "serializer_function_md5": s["function_def_md5"],
             "serializer_triggers": [[s["trigger"], s["trigger_def_md5"], "O", True]],
             "dra_rows": 1, "open_registrations": 0, "content_sha256": self.H}
        r.update(over)
        return r

    def ev(self, row, expected=None):
        import s8_aquatic_load as lo
        return lo.evaluate_release_gate(row, expected or {"dra_state": "present", "content_sha256": self.H},
                                        DRA_ID, locked=True)

    def test_passing_present_and_absent(self):
        out = self.ev(self.row())
        self.assertEqual((out["open_registrations"], out["serializer_pin"], out["lock_protected"]), (0, "MATCH", True))
        self.assertEqual(out["observed_content_sha256"], self.H)
        out = self.ev(self.row(dra_rows=0, content_sha256=None), {"dra_state": "absent"})
        self.assertIsNone(out["observed_content_sha256"])

    def test_refusals(self):
        import s8_aquatic_load as lo
        vis = [[rel, True, False] for rel in sorted(lo.RELEASE_GATE_RELATIONS)]
        s = lo.RELEASE_SERIALIZER
        trig = [s["trigger"], s["trigger_def_md5"], "O", True]
        absent = {"dra_state": "absent"}
        cases = {
            "open_registration": (self.row(open_registrations=1), None),
            "null_open_registrations": (self.row(open_registrations=None), None),
            "content_mismatch": (self.row(content_sha256="d" * 64), None),
            "present_expected_but_absent": (self.row(dra_rows=0, content_sha256=None), None),
            "absent_expected_but_exists": (self.row(), absent),
            "absent_expected_count_only": (self.row(dra_rows=1, content_sha256=None), absent),
            "rls_active": (self.row(visibility=[[vis[0][0], True, True]] + vis[1:]), None),
            "no_select": (self.row(visibility=vis[:-1] + [[vis[-1][0], False, False]]), None),
            "null_visibility": (self.row(visibility=vis[:-1] + [[vis[-1][0], None, None]]), None),
            "missing_relation": (self.row(visibility=vis[1:]), None),
            "duplicate_relation": (self.row(visibility=vis + [vis[0]]), None),
            "unexpected_relation": (self.row(visibility=vis[1:] + [["matrix_map.export_audit", True, False]]), None),
            "visibility_not_list": (self.row(visibility=None), None),
            "short_visibility_item": (self.row(visibility=vis[1:] + [[vis[0][0], True]]), None),
            "serializer_function_drift": (self.row(serializer_function_md5="0" * 32), None),
            "serializer_function_missing": (self.row(serializer_function_md5=None), None),
            "trigger_disabled": (self.row(serializer_triggers=[trig[:2] + ["D", True]]), None),
            "trigger_drift": (self.row(serializer_triggers=[[trig[0], "0" * 32, "O", True]]), None),
            "trigger_wrong_function": (self.row(serializer_triggers=[trig[:3] + [False]]), None),
            "trigger_missing": (self.row(serializer_triggers=[]), None),
            "replication_role_replica": (self.row(session_replication_role="replica"), None),
            "missing_key": ({k: v for k, v in self.row().items() if k != "role"}, None),
            "extra_key": (dict(self.row(), extra=1), None),
            "not_a_dict": (None, None),
        }
        for name, (row, expected) in cases.items():
            with self.subTest(name=name), self.assertRaisesRegex(PlanError, "release gate"):
                self.ev(row, expected)

    def test_gate_read_failure_is_a_refusal(self):
        import s8_aquatic_load as lo

        class Failing:
            def execute(self, sql, params=None):
                raise RuntimeError("permission denied for table dra_release_registrations")

        class Shape:
            def __init__(self, rows):
                self.rows = rows

            def execute(self, sql, params=None):
                self.sql, self.params = sql, params

            def fetchall(self):
                return self.rows
        m = manifest()
        exp = {"dra_state": "present", "content_sha256": self.H}
        with self.assertRaisesRegex(PlanError, "gate read failed"):
            lo.release_gate(Failing(), m, exp, locked=True)
        for rows in ([], [(self.row(),), (self.row(),)], [(self.row(), 1)]):
            with self.subTest(rows=len(rows)), self.assertRaisesRegex(PlanError, "unexpected result shape"):
                lo.release_gate(Shape(rows), m, exp, locked=True)
        cur = Shape([(self.row(),)])
        out = lo.release_gate(cur, m, exp, locked=False)
        self.assertFalse(out["lock_protected"])
        self.assertEqual(cur.params["rels"], list(lo.RELEASE_GATE_RELATIONS))
        self.assertEqual(cur.params["dra"], m["dra"]["id"])
        self.assertIn("row_security_active(x.rel::regclass)", cur.sql)
        self.assertIn("consumed_at IS NULL AND r.voided_at IS NULL", cur.sql)

    def test_gate_relations_cover_the_dra_and_every_absence_read(self):
        import s8_aquatic_load as lo
        self.assertEqual(set(lo.RELEASE_GATE_RELATIONS), {
            "matrix_map.dras", "matrix_map.dra_release_registrations", "matrix_map.private_data_grants",
            "matrix_map.service_role_audit", "matrix_map.measurements", "matrix_map.source_positions",
            # the content hash and the foreign-row / site-aggregate absence reads go through these as well
            "matrix_map.samples", "matrix_map.sample_events", "matrix_map.substances",
            "matrix_map.site_aggregate_publications"})
        self.assertEqual(len(lo.RELEASE_GATE_RELATIONS), 10)
        import inspect
        snapshot_src = inspect.getsource(lo.read_snapshot)
        for rel in ("matrix_map.samples", "matrix_map.sample_events", "matrix_map.site_aggregate_publications"):
            self.assertIn(rel, snapshot_src)   # each absence relation the snapshot reads is in the visibility set


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
