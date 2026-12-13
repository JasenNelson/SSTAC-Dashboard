"""Unit tests for the pure S8 planner. Synthetic data only (no real stations, labs, analytes or ids)."""
from __future__ import annotations

import copy
import pathlib
import sys
import unittest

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


def _rec(occ: str, ev: str, analyte: str, role: str, number: str | None, origin: str = "S8_NEW",
         line: int = 1) -> dict:
    r = {"occurrence_id": occ, "event_key": ev, "analyte_id": analyte, "printed_analyte": f"Analyte {analyte}",
         "role": role, "original_role": {"POINT": "MEASUREMENT", "BOUND": "BOUND",
                                         "NOT_ANALYZED": "NOT_ANALYZED"}[role],
         "origin": origin, "adjudication_ref": f"ADJ-{occ}", "candidate_id": f"cand-{occ}",
         "candidate_input": "synthetic_candidate", "original_line_number": line,
         "original_line_sha256": "d" * 64,
         "source_position": {"page": 1, "table": "T1", "row_index": 0, "physical_column_index": 0}}
    if role != "NOT_ANALYZED":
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
    # After a first load the dedicated DRA exists: a replay never creates it again.
    return dict(dra=dict(LIVE_DRA), existing_occurrences=occ, existing_station_keys=stations,
                existing_event_keys=events)


class PlannerTests(unittest.TestCase):
    def test_happy_path_counts_and_storage_contract(self):
        p = build_plan(export(), EXPORT_SHA, manifest(), snap())
        c = p.counts()
        self.assertEqual((c["samples_insert"], c["events_insert"], c["measurements_insert"]), (1, 1, 2))
        self.assertEqual(c["na_coverage"], 1)
        self.assertTrue(p.create_dra)
        reasons = {d["occurrence"].split(":")[1]: d["reason"] for d in p.deferred}
        self.assertEqual(reasons, {"R4": "NO_SOURCE_BACKED_EXACT_DATE",
                                   "R5": "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE"})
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
        r2.update(role="NOT_ANALYZED", original_role="NOT_ANALYZED", number=None)
        for k in ("printed_text", "unit"):
            r2.pop(k)
        with self.assertRaises(PlanError):
            build_plan(e, EXPORT_SHA, manifest(), snap(**st))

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
        # Checked for every bound record, also one that is deferred this time (R5: located station).
        m = manifest()
        m["occurrence_bindings"]["R5"] = _bind("R5", "synthetic_b")
        with self.assertRaisesRegex(PlanError, "route_to_key"):
            build_plan(export(), EXPORT_SHA, m, snap())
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
                    self.assertEqual(s8_aquatic_load.main(["--export", str(exp_path), "--manifest", str(man_path),
                                                           "--mode", "validate"]), want)
        m = manifest()
        # R4/R5 are deferred but mapped, so they need bindings; R6 is unmapped and R3 NOT_ANALYZED, so they do not.
        self.assertEqual(unbound_mapped_occurrences(export(), m), ["R4", "R5"])
        m["occurrence_bindings"].update(R4=_bind("R4", "synthetic_a"), R5=_bind("R5", "synthetic_a"))
        self.assertEqual(unbound_mapped_occurrences(export(), m), [])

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
        m = manifest()
        m["occurrence_bindings"]["R3"] = _bind("R3", "synthetic_a")
        with self.assertRaisesRegex(PlanError, "NOT_ANALYZED"):
            build_plan(export(), EXPORT_SHA, m, snap())

    def test_missing_binding_rejects_only_that_row(self):
        m = manifest()
        del m["occurrence_bindings"]["R2"]
        p = build_plan(export(), EXPORT_SHA, m, snap())
        self.assertEqual([m_["source_occurrence_id"].split(":")[1] for m_ in p.measurements], ["R1"])
        self.assertIn({"occurrence": f"{NS}:R2", "reason": "MAPPING_REF_MISSING"}, p.rejected)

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

    def _run_stubbed(self, live, apply=True, raw=None, m=None):
        """run() with identity, snapshot, planner and writer stubbed; returns (sql log, calls, error)."""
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
            def sha256(self):
                return "a" * 64

        def fake_snapshot(cur, manifest, ns, lock=False):
            log.append("READ_SNAPSHOT")

        def fake_apply(*a, **kw):
            log.append("APPLY_PLAN")
            calls.append(("apply_plan", kw))
            raise RuntimeError("stop after apply_plan")
        saved = (lo.verify_code_identity, lo.read_snapshot, lo.build_plan, lo.apply_plan)
        lo.verify_code_identity = lambda _sha: None
        lo.read_snapshot, lo.build_plan, lo.apply_plan = fake_snapshot, (lambda *a, **k: StubPlan()), fake_apply
        err = None
        try:
            lo.run(Conn(), export(), EXPORT_SHA, m, apply=apply, approved_plan_sha256="a" * 64,
                   overlap_recheck_raw=raw)
        except Exception as exc:  # noqa: BLE001 - the test inspects which refusal happened
            err = exc
        finally:
            lo.verify_code_identity, lo.read_snapshot, lo.build_plan, lo.apply_plan = saved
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
        self.assertTrue(calls[0][1]["overlap_substantive_sha256"])

    def test_apply_drift_never_reaches_insert(self):
        log, calls, err = self._run_stubbed({**self.LIVE, "counts": {"n": 4}})
        self.assertIsInstance(err, PlanError)
        self.assertNotIn("APPLY_PLAN", log)
        self.assertNotIn("READ_SNAPSHOT", log)
        self.assertNotIn("commit", calls)
        self.assertEqual(calls[-1], "rollback")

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
                           overlap_recheck_raw=raw)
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
                               overlap_recheck_raw=bad)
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
                base = ["--export", str(ep), "--manifest", str(mp), "--mode", "dry-run"]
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


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
