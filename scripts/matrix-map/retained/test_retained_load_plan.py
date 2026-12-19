"""Unit tests for the retained-cohort planner and the loader's offline parts. SYNTHETIC fixtures only (no real
identifiers, values, coordinates or paths). Each test pairs a passing control with the failing case. Which guards are
proven load-bearing (the test fails when the guard is removed from a scratch copy) is recorded, guard by guard, in the
mutation table of the G2 report; no wider coverage is claimed here.

Run: python -I -B -m unittest discover -s scripts/matrix-map/retained -p "test_*.py"
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
OLD_MH_SIG = "matrix_map.fetch_samples_with_hidden_summary(jsonb)"
NEW_MH_SIG = "matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean)"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


W = _load("_test_retained_loader", HERE / "retained_aquatic_load.py")
P = W.P
PlanError = P.PlanError

NS = hashlib.sha256(b"synthetic source document").hexdigest()
DRA = "00000000-0000-4000-8000-000000000001"
OTHER_DRA = "00000000-0000-4000-8000-000000000002"
LIVE_DRA = "00000000-0000-4000-8000-000000000003"
SUB_ID = {"syn-metal-a": "00000000-0000-4000-8000-0000000000a1", "syn-metal-b": "00000000-0000-4000-8000-0000000000a2"}
MICRO = chr(0x00B5) + "g/g"
LINE = "0" * 64
ALL_CLASSES = list(P.GRANT_CLASSES)


def dump(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def rec(occ, ev, role, text, number, analyte="SYN Metal A", row=1, col=1, unit=MICRO, page=1, table="SYN TABLE 1",
        origin="RETAINED_BATCH_REUSE", scope="S1"):
    return {"occurrence_id": occ, "event_key": ev, "role": role,
            "original_role": {"POINT": "MEASUREMENT", "BOUND": "BOUND", "UNINTERPRETED": "UNINTERPRETED_TOKEN"}[role],
            "origin": origin, "adjudication_ref": "SYN-EVIDENCE-1", "disposition_scope": scope,
            "analyte_id": f"T:{analyte}", "printed_analyte": analyte, "printed_text": text, "unit": unit,
            "number": number, "bound_kind": "LESS_THAN" if role == "BOUND" else None, "candidate_id": occ,
            "candidate_input": "SYN-INPUT", "original_line_number": 1, "original_line_sha256": LINE,
            "source_position": {"page": page, "table": table, "row_index": row, "physical_column_index": col,
                                "analyte_axis": "row", "physical_row_index": row}}


def event(key, station, label, iso="2001-02-03", lab_id=None, cert="SYN-CERT"):
    return {"event_key": key, "station_key": station, "sample_label": label, "printed_date": "03-Feb-01",
            "iso_date": iso, "date_basis": "source", "precision": "day", "lab_id": lab_id, "lab_certificate": cert,
            "sample_type": "Grab", "consultant": "SYN", "medium_printed": None, "depth_top_printed": None,
            "depth_bottom_printed": None, "depth_unit": None, "depth_reference": None}


GENERALIZED = {
    "source_positions.source_positions_origin_check": "CHECK (... 'RETAINED_BATCH_REUSE' 'RETAINED_DIRECT' ...)",
    "measurements.measurements_source_origin_check": "CHECK (... 'RETAINED_BATCH_REUSE' 'RETAINED_DIRECT' ...)",
    "source_positions.source_positions_kind_check": "CHECK (... 'PRINTED_UNINTERPRETED' ...)",
    "source_positions.source_positions_analyte_id_check": "CHECK (... 'row:' ...)",
    "source_positions.source_positions_position_shape_check": "CHECK (... physical_row_index ...)",
}


class Fx:
    """A synthetic candidate: 3 stations (form b), 3 events, records of every class; station SYN-3 overlaps live."""

    def __init__(self):
        b = {"form": "APPROVED_CENTROID_BINDING", "binding_ref": "SYN-BIND-1"}
        self.inter = {
            "schema": P.SCHEMA, "cohort_id": "SYN-COHORT", "hold": dict(P.HOLD_FLAGS),
            "boundaries": {"audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
                           "member_hidden_metadata": P.MEMBER_HIDDEN_DENIED},
            "evidence": {"extraction_fidelity_ref": "SYN-FID", "staging_policy_ack_ref": "SYN-ACK"},
            "source_document": {"sha256": NS, "registry_id": "SYN-REG"},
            "stations": [{"station_key": f"st{i}", "station_label": f"SYN-{i}", "location": dict(b)} for i in (1, 2, 3)],
            "events": [event("ev1", "st1", "SYN-1", lab_id="L1"), event("ev2", "st2", "SYN-2"),
                       event("ev3", "st3", "SYN-3")],
            "records": [
                rec("o1", "ev1", "POINT", "1.50", "1.50", row=1, col=1),
                rec("o2", "ev1", "BOUND", "<0.20", "0.20", analyte="SYN Metal B", row=2, col=1),
                rec("o3", "ev1", "UNINTERPRETED", "--", None, analyte="SYN Metal C", row=3, col=1),
                rec("o4", "ev2", "POINT", "2.5", "2.5", row=1, col=2, origin="RETAINED_DIRECT", scope="S2"),
                rec("o5", "ev2", "POINT", "9", "9", analyte="SYN Routed", row=4, col=2),
                rec("o6", "ev3", "POINT", "3.0", "3.0", row=1, col=3),
                rec("o7", "ev2", "UNINTERPRETED", "<0,5*", None, analyte="SYN Metal C", row=3, col=2),
            ],
            "evidence_only": [{"occurrence_id": "c1", "role": "REFERENCE_CRITERION", "original_line_sha256": LINE}],
            "denominator": None}
        self.man = {
            "schema": P.MANIFEST_SCHEMA, "operation_key": "SYN-OP", "export_sha256": "",
            "aquatic_evidence_sha256": "1" * 64, "overlap_candidate_list_sha256": "",
            "overlap_recheck": {"sha256": "2" * 64, "substantive_sha256": "3" * 64},
            "staging_disposition": {"audience": "admin_staging", "statistics_mode": "S3",
                                    "member_hidden_metadata": P.MEMBER_HIDDEN_DENIED, "scopes": ["S1", "S2"]},
            "dra": {"id": DRA, "title": "SYN DRA", "citation": "SYN citation", "site_id": 7,
                    "release_caveat": "basis not established in retained evidence"},
            "substance_map": {"T:SYN Metal A": {"key": "syn-metal-a", "catalog_mapping_ref": "SYN-CAT", "match": "EXACT"},
                              "T:SYN Metal B": {"key": "syn-metal-b", "catalog_mapping_ref": "SYN-CAT", "match": "EXACT"}},
            "catalog_mapping": {"ref": "SYN-CAT", "table_sha256": "4" * 64},
            "deferred_analytes": {"T:SYN Routed": "SYN_ROUTING_PENDING"},
            "unit_rules": [{"analyte_id": None, "printed_unit": MICRO, "stored_unit": "mg/kg", "factor": "1",
                            "ref": "SYN-UNIT-1"}],
            "location_binding": {"sha256": "", "ref": "SYN-BIND-1"},
            "permission_root": "SYN-PERMISSION-ROOT"}
        self.overlap = {
            "schema": P.OVERLAP_LIST_SCHEMA, "cohort_id": "SYN-COHORT", "source_document_sha256": NS,
            "screen": {"site_id": 7, "live_result_sha256": "3" * 64, "recheck_file_sha256": "2" * 64,
                       "label_rule": "SYN rule"},
            "entries": [{"sample_label": "SYN-3", "iso_date": "2001-02-03", "proposed_disposition": "PROPOSED_HOLD",
                         "reason": "SYN", "live": {"dra_id": LIVE_DRA, "site_id": "7", "bnrrm_doc_id": 901,
                                                   "live_label": "SYN-3", "measurements": 1}}]}
        self.binding = {
            "schema": P.BINDING_PROPOSAL_SCHEMA, "reference": "SYN-BIND-1",
            "dra": {"id": DRA, "site_id": 7}, "source_document": {"sha256": NS, "registry_id": "SYN-REG"},
            "location": {"location_kind": "APPROXIMATE_SITE_CENTROID", "coordinate_source": "bc_csr_centroid",
                         "coordinate_quality_tier": "medium", "srid": 4326, "coordinates": [-101.0, 46.0],
                         "geometry_wkt": "POINT(-101.0 46.0)"},
            "provenance_note": "SYN centroid", "provenance_refs": ["SYN-REF"],
            "station_keys": ["st1", "st2", "st3"], "station_count": 3}
        self.snap_doc = {
            "server_version": "SYN", "dra": None, "active_grants": 0, "foreign_rows": 0,
            "substances": [{"key": k, "id": v, "display_name": k, "cas_number": None, "aliases": [k],
                            "contaminant_class": None} for k, v in SUB_ID.items()],
            "stations": [], "events": [], "occurrences": [], "positions": [],
            "site_rows": [["2001-02-03", "syn-metal-a", "mg/kg", "3.0", None, "901", LIVE_DRA, "SYN-3"]],
            "site_samples": [["901", ["2001-02-03"], LIVE_DRA, "SYN-3"]],
            "located_visible_total": 10, "unlocated_total": 0,
            "member_hidden": [[OLD_MH_SIG, W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[OLD_MH_SIG], True]],
            "constraints": dict(GENERALIZED)}
        self.perm_overrides: dict = {}

    def pack(self):
        self.inter["denominator"] = {"records": len(self.inter["records"]),
                                     "evidence_only": len(self.inter["evidence_only"]),
                                     "total": len(self.inter["records"]) + len(self.inter["evidence_only"])}
        ov = dump(self.overlap)
        self.man["overlap_candidate_list_sha256"] = sha(ov)
        bd = dump(self.binding)
        if self.man.get("location_binding") is not None:
            self.man["location_binding"]["sha256"] = sha(bd)
        raw = dump(self.inter)
        self.man["export_sha256"] = sha(raw)
        return P.loads_strict(raw), sha(raw), copy.deepcopy(self.man), ov, bd

    def snap(self):
        return W.snapshot_from_dict(copy.deepcopy(self.snap_doc), self.man)

    def candidate_sha(self) -> str:
        inter, s, man, ov, bd = self.pack()
        return P.candidate_plan(inter, s, man, self.snap(), overlap_raw=ov, binding_raw=bd)[1]

    def permission(self, **over) -> dict:
        inter, s, man, ov, bd = self.pack()
        perm = {
            "schema": P.PERMISSION_SCHEMA, "response_id": "SYN-RESPONSE-1", "issued_at": "2001-01-01T00:00:00Z",
            "issuer": "SYN-ISSUER", "cohort_id": "SYN-COHORT",
            "candidate": {"manifest_sha256": sha(dump(man)), "interchange_sha256": s,
                          "overlap_candidate_list_sha256": sha(ov), "location_binding_proposal_sha256": sha(bd),
                          "candidate_plan_sha256": self.candidate_sha()},
            "evidence_answers_sha256": None,
            "granted_scope": {"position_classes": list(ALL_CLASSES), "origins": list(P.ORIGINS),
                              "disposition_scopes": ["S1", "S2"]},
            "overlap_dispositions": [{"sample_label": "SYN-3", "iso_date": "2001-02-03", "disposition": "HOLD"}],
            "overlap_adjudication_ref": "SYN-OVERLAP-ADJ",
            "location_binding": {"proposal_sha256": sha(bd), "approval_ref": "SYN-BIND-APPROVAL",
                                 "precision": dict(P.CENTROID_PRECISION)},
            "unit_mapping_ack": {"ref": "SYN-UNIT-ACK", "rules": [
                {"analyte_id": None, "printed_unit": MICRO, "stored_unit": "mg/kg", "field": "measurements.unit",
                 "raw_field": "measurements.raw_unit"}]},
            "audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
            "member_hidden_metadata": P.MEMBER_HIDDEN_DENIED, "grants": "NONE", "publication": "NONE",
            "release_control": {"release_control_ref": "SYN-RC", "consumer_hold_ref": "SYN-HOLD"},
            "adjudication_refs": {"RETAINED_BATCH_REUSE": "SYN-ADJ-BATCH", "RETAINED_DIRECT": "SYN-ADJ-DIRECT"},
            "disposition_refs": {"S1": "SYN-DISP-1", "S2": "SYN-DISP-2"}}
        perm.update(over)
        return perm

    def plan(self, perm: "dict | bytes | None" = None):
        inter, s, man, ov, bd = self.pack()
        raw = perm if isinstance(perm, (bytes, type(None))) else dump(perm)
        return P.build_plan(inter, s, man, self.snap(), overlap_raw=ov, binding_raw=bd, permission_raw=raw)


def kinds(plan) -> dict:
    out: dict = {}
    for p in plan.positions:
        out[p["position_kind"]] = out.get(p["position_kind"], 0) + 1
    return out


class CandidateWithoutPermission(unittest.TestCase):
    def test_candidate_rows_and_permission_absent(self):
        p = Fx().plan()
        self.assertEqual(kinds(p), {"MEASURED": 2, "PRINTED_LESS_THAN": 1, "PRINTED_UNINTERPRETED": 2})
        self.assertEqual(p.counts()["overlap_held"], 1)
        self.assertEqual(p.counts()["deferred_by_reason"], {"SYN_ROUTING_PENDING": 1})
        self.assertEqual([w["code"] for w in p.write_refusals], [P.PERMISSION_ABSENT])
        self.assertTrue(all(m["release_disposition_ref"].startswith(P.SYMBOLIC) for m in p.measurements))
        self.assertTrue(p.dra["release_control_ref"].startswith(P.SYMBOLIC))

    def test_candidate_files_carry_no_approval_state(self):
        for target, key, val in (("inter", "approvals", {"load_permission": True}),
                                 ("man", "loader_git_sha", "5" * 40), ("man", "aquatic_answers_sha256", "1" * 64),
                                 ("overlap", "status", "ADJUDICATED"), ("binding", "approval", {"status": "APPROVED"})):
            with self.subTest(f"{target}.{key}"):
                fx = Fx()
                getattr(fx, target)[key] = val
                with self.assertRaisesRegex(PlanError, "exactly the documented keys"):
                    fx.plan()
        fx = Fx()
        fx.overlap["entries"][0]["proposed_disposition"] = "HOLD"  # only proposals in the candidate
        with self.assertRaisesRegex(PlanError, "proposed_disposition"):
            fx.plan()

    def test_candidate_sha_is_deterministic_and_replay_stable(self):
        fx = Fx()
        a = fx.candidate_sha()
        self.assertEqual(a, Fx().candidate_sha())
        p = fx.plan(fx.permission())
        _replay_state(fx, p)
        self.assertEqual(fx.candidate_sha(), a)  # own rows are cleared before the candidate is computed


def _replay_state(fx: Fx, p) -> None:
    mid = {m["source_occurrence_id"]: f"m-{i}" for i, m in enumerate(p.measurements)}
    fx.snap_doc["dra"] = {"id": DRA, "title": "SYN DRA", "citation": "SYN citation", "site_id": "7",
                          "bnrrm_doc_id": None, "public": False, "is_deleted": False, "release_control_ref": "SYN-RC",
                          "consumer_hold_ref": "SYN-HOLD", "statistics_mode": "S3",
                          "release_caveat": "basis not established in retained evidence"}
    fx.snap_doc["stations"] = [dict({k: v for k, v in s.items() if k not in ("source_station_key", "location_form")},
                                    key=s["source_station_key"]) for s in p.samples]
    fx.snap_doc["events"] = [{"key": e["source_event_key"], "event_date": e["event_date"], "depth_min_m": None,
                              "depth_max_m": None, "source_station_key": e["source_station_key"], "source_dra_id": DRA}
                             for e in p.events]
    fx.snap_doc["occurrences"] = [dict(m, measurement_id=mid[m["source_occurrence_id"]], source_dra_id=DRA)
                                  for m in p.measurements]
    fx.snap_doc["positions"] = [dict(x, source_dra_id=DRA, measurement_occurrence=(
        x["source_occurrence_id"] if x["position_kind"] == "MEASURED" else None)) for x in p.positions]


class Permission(unittest.TestCase):
    def test_full_grant_writes_every_class_with_permission_refs(self):
        fx = Fx()
        p = fx.plan(fx.permission())
        self.assertEqual(p.write_refusals, [])
        self.assertEqual(kinds(p), {"MEASURED": 2, "PRINTED_LESS_THAN": 1, "PRINTED_UNINTERPRETED": 2})
        m = {x["source_occurrence_id"]: x for x in p.measurements}
        self.assertEqual((m[f"{NS}:o1"]["release_disposition_ref"], m[f"{NS}:o1"]["source_adjudication_ref"]),
                         ("SYN-DISP-1", "SYN-ADJ-BATCH"))
        self.assertEqual((m[f"{NS}:o4"]["release_disposition_ref"], m[f"{NS}:o4"]["source_adjudication_ref"]),
                         ("SYN-DISP-2", "SYN-ADJ-DIRECT"))
        self.assertIn("evidence: SYN-EVIDENCE-1", m[f"{NS}:o1"]["notes"])
        self.assertEqual((p.dra["release_control_ref"], p.dra["consumer_hold_ref"]), ("SYN-RC", "SYN-HOLD"))
        self.assertEqual(p.permission["response_id"], "SYN-RESPONSE-1")
        self.assertEqual(p.candidate_plan_sha256, fx.candidate_sha())

    def test_each_class_is_separately_grantable(self):
        expect = {P.CLASS_MEASURED: {"MEASURED": 2}, P.CLASS_PLT: {"PRINTED_LESS_THAN": 1},
                  P.CLASS_DASH: {"PRINTED_UNINTERPRETED": 1}, P.CLASS_UNPARSED_LT: {"PRINTED_UNINTERPRETED": 1}}
        for cls, want in expect.items():
            with self.subTest(cls):
                fx = Fx()
                p = fx.plan(fx.permission(granted_scope={"position_classes": [cls], "origins": list(P.ORIGINS),
                                                         "disposition_scopes": ["S1", "S2"]}))
                self.assertEqual(kinds(p), want)
                self.assertEqual(p.counts()["not_granted"], 5 - sum(want.values()))
                self.assertEqual(len(p.measurements), want.get("MEASURED", 0))

    def test_origin_and_scope_restriction(self):
        fx = Fx()
        p = fx.plan(fx.permission(granted_scope={"position_classes": list(ALL_CLASSES), "origins": ["RETAINED_BATCH_REUSE"],
                                                 "disposition_scopes": ["S1", "S2"]},
                                  adjudication_refs={"RETAINED_BATCH_REUSE": "SYN-ADJ-BATCH"}))
        self.assertNotIn(f"{NS}:o4", {x["source_occurrence_id"] for x in p.positions})
        p = fx.plan(fx.permission(granted_scope={"position_classes": list(ALL_CLASSES), "origins": list(P.ORIGINS),
                                                 "disposition_scopes": ["S1"]}, disposition_refs={"S1": "SYN-DISP-1"}))
        self.assertEqual({x["release_disposition_ref"] for x in p.positions}, {"SYN-DISP-1"})

    def test_candidate_pins(self):
        for k in P.PERMISSION_CANDIDATE_KEYS:
            with self.subTest(k):
                fx = Fx()
                perm = fx.permission()
                perm["candidate"][k] = "9" * 64
                with self.assertRaisesRegex(PlanError, f"candidate.{k} does not equal"):
                    fx.plan(perm)

    def test_live_drift_breaks_the_candidate_plan_pin(self):
        fx = Fx()
        perm = fx.permission()
        fx.snap_doc["site_rows"].append(["2001-02-03", "syn-metal-a", "mg/kg", "1.5", None, "902", LIVE_DRA, "X"])
        with self.assertRaisesRegex(PlanError, "candidate_plan_sha256 does not equal"):
            fx.plan(perm)

    def test_shape_and_terms(self):
        bad = {
            "schema": ("schema", "x"), "extra key": ("approved", True), "cohort": ("cohort_id", "OTHER"),
            "response_id": ("response_id", " "), "answers": ("evidence_answers_sha256", "x"),
            "classes unknown": ("granted_scope", {"position_classes": ["NOT_A_CLASS"], "origins": list(P.ORIGINS),
                                                  "disposition_scopes": ["S1", "S2"]}),
            "classes empty": ("granted_scope", {"position_classes": [], "origins": list(P.ORIGINS),
                                                "disposition_scopes": ["S1", "S2"]}),
            "origin unknown": ("granted_scope", {"position_classes": ALL_CLASSES, "origins": ["S8_NEW"],
                                                 "disposition_scopes": ["S1", "S2"]}),
            "scope unknown": ("granted_scope", {"position_classes": ALL_CLASSES, "origins": list(P.ORIGINS),
                                                "disposition_scopes": ["S9"]}),
            "disp refs keys": ("disposition_refs", {"S1": "A"}),
            "disp refs dup": ("disposition_refs", {"S1": "A", "S2": "A"}),
            "adj refs keys": ("adjudication_refs", {"RETAINED_DIRECT": "A"}),
            "release blank": ("release_control", {"release_control_ref": " ", "consumer_hold_ref": "H"}),
            "overlap missing": ("overlap_dispositions", []),
            "overlap extra": ("overlap_dispositions", [
                {"sample_label": "SYN-3", "iso_date": "2001-02-03", "disposition": "HOLD"},
                {"sample_label": "SYN-9", "iso_date": "2001-02-03", "disposition": "HOLD"}]),
            "overlap not hold": ("overlap_dispositions", [
                {"sample_label": "SYN-3", "iso_date": "2001-02-03", "disposition": "LOAD_AS_DUPLICATE"}]),
            "binding null": ("location_binding", None),
            "binding sha": ("location_binding", {"proposal_sha256": "9" * 64, "approval_ref": "A",
                                                 "precision": dict(P.CENTROID_PRECISION)}),
            "binding precision": ("location_binding", {"proposal_sha256": None, "approval_ref": "A",
                                                       "precision": {**P.CENTROID_PRECISION, "coordinate_quality_tier": "high"}}),
            "unit ack missing": ("unit_mapping_ack", {"ref": "U", "rules": []}),
            "unit ack field": ("unit_mapping_ack", {"ref": "U", "rules": [
                {"analyte_id": None, "printed_unit": MICRO, "stored_unit": "mg/kg", "field": "measurements.value",
                 "raw_field": "measurements.raw_unit"}]}),
            "audience": ("audience", ["admin", "matrix_admin", "member"]), "stats": ("statistics_mode", "S1"),
            "member": ("member_hidden_metadata", "ALLOWED"), "grants": ("grants", "SOME"),
            "publication": ("publication", "MEMBERS"), "placeholder": ("issuer", "Aquatic pending issuer"),
        }
        Fx().plan(Fx().permission())  # control
        for name, (k, v) in bad.items():
            with self.subTest(name):
                fx = Fx()
                perm = fx.permission()
                if k == "location_binding" and isinstance(v, dict) and v.get("proposal_sha256") is None:
                    v = dict(v, proposal_sha256=perm["location_binding"]["proposal_sha256"])
                perm[k] = v
                with self.assertRaises(PlanError):
                    fx.plan(perm)

    def test_rows_conform_to_the_candidate(self):
        fx = Fx()
        perm = fx.permission()
        p = fx.plan(perm)
        inter, s, man, ov, bd = fx.pack()
        cand, _ = P.candidate_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=bd)
        grant = {"disposition_refs": perm["disposition_refs"], "adjudication_refs": perm["adjudication_refs"]}
        P._assert_conforms(p, cand, grant)
        cand["measurements"][0] = dict(cand["measurements"][0], value="99")
        with self.assertRaisesRegex(PlanError, "not the frozen candidate"):
            P._assert_conforms(p, cand, grant)

    def test_replay_inserts_nothing_and_stale_row_refused(self):
        fx = Fx()
        perm = fx.permission()
        p = fx.plan(perm)
        _replay_state(fx, p)
        again = fx.plan(perm).counts()
        self.assertEqual((again["samples_insert"], again["events_insert"], again["measurements_insert"],
                          again["positions_insert"], again["pre_existing_matched"], again["positions_matched"]),
                         (0, 0, 0, 0, len(p.measurements), len(p.positions)))
        narrower = fx.permission(granted_scope={"position_classes": [P.CLASS_MEASURED], "origins": list(P.ORIGINS),
                                                "disposition_scopes": ["S1", "S2"]})
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            fx.plan(narrower)  # loaded positions outside a narrower grant are never silently kept


class Units(unittest.TestCase):
    def test_measurement_unit_from_rule_raw_unit_verbatim(self):
        fx = Fx()
        m = {x["source_occurrence_id"]: x for x in fx.plan(fx.permission()).measurements}
        self.assertEqual((m[f"{NS}:o1"]["unit"], m[f"{NS}:o1"]["raw_unit"], m[f"{NS}:o1"]["value"]),
                         ("mg/kg", MICRO, "1.50"))
        fx.man["unit_rules"] = []
        with self.assertRaisesRegex(PlanError, "no unit rule"):
            fx.plan()

    def test_rule_shapes(self):
        good = {"analyte_id": None, "printed_unit": "ug/g", "stored_unit": "mg/kg", "factor": "1", "ref": "R"}
        P.validate_unit_rules([good])
        for bad in (dict(good, factor="1.0"), dict(good, printed_unit="ug/kg"),
                    dict(good, printed_unit="--", stored_unit="pH units"), dict(good, stored_unit="mg/g"),
                    {k: v for k, v in good.items() if k != "ref"}):
            with self.subTest(bad=bad), self.assertRaises(PlanError):
                P.validate_unit_rules([bad])
        with self.assertRaisesRegex(PlanError, "duplicate"):
            P.validate_unit_rules([good, dict(good, ref="R2")])

    def test_site_screen_uses_the_stored_unit_too(self):
        fx = Fx()
        fx.inter["records"][3].update(unit="--", analyte_id="T:SYN pH", printed_analyte="SYN pH", printed_text="7.5",
                                      number="7.5")
        fx.inter["records"][3]["source_position"].update(row_index=5, physical_row_index=5)
        fx.man["substance_map"]["T:SYN pH"] = {"key": "syn-metal-b", "catalog_mapping_ref": "SYN-CAT", "match": "EXACT"}
        fx.man["unit_rules"].append({"analyte_id": "T:SYN pH", "printed_unit": "--", "stored_unit": "pH units",
                                     "factor": "1", "ref": "SYN-UNIT-PH"})
        self.assertEqual(fx.plan().review_candidates, [])
        fx.snap_doc["site_rows"].append(["2001-02-03", "syn-metal-b", "pH units", "7.5", None, "903", LIVE_DRA, "Y"])
        self.assertEqual([r["occurrence"] for r in fx.plan().review_candidates], [f"{NS}:o4"])  # review r1 P3-3


class Positions(unittest.TestCase):
    def test_shapes(self):
        ok_row = {"page": 1, "table": "T", "row_index": 2, "physical_column_index": 3, "analyte_axis": "row",
                  "physical_row_index": 2}
        ok_col = {"page": 1, "table": "T", "row_index": 2, "physical_column_index": 3}
        P.validate_position(ok_row, "x")
        P.validate_position(ok_col, "x")
        for bad in ({**ok_col, "analyte_axis": "column"}, {**ok_row, "physical_row_index": "2"},
                    {**ok_row, "physical_row_index": 4}, {**ok_row, "extra": 1}, {**ok_col, "page": 0}):
            with self.subTest(bad=bad), self.assertRaises(PlanError):
                P.validate_position(bad, "x")

    def test_one_label_per_row_analyte_and_one_occurrence_per_cell(self):
        fx = Fx()
        fx.inter["records"][4]["source_position"].update(row_index=1, physical_row_index=1, physical_column_index=9)
        with self.assertRaisesRegex(PlanError, "two printed labels"):
            fx.plan()
        fx = Fx()
        fx.inter["records"][3]["source_position"]["physical_column_index"] = 1
        with self.assertRaisesRegex(PlanError, "already holds another occurrence"):
            fx.plan()


class Locations(unittest.TestCase):
    def test_unresolved_forms_refuse(self):
        for loc in ({"state": "unlocated"},
                    {"form": "APPROVED_CENTROID_BINDING", "binding_ref": "SYN-BIND-1", "evidence_ref": "x"},
                    {"form": "UNLOCATED_DISPOSITION", "disposition_ref": "D", "evidence_ref": " "}):
            with self.subTest(loc=loc):
                fx = Fx()
                fx.inter["stations"][1]["location"] = loc
                with self.assertRaisesRegex(PlanError, "INTAKE_LOCATION_UNRESOLVED"):
                    fx.plan()

    def test_binding_proposal_pins_and_station_set(self):
        fx = Fx()
        inter, s, man, ov, bd = fx.pack()
        with self.assertRaisesRegex(PlanError, "does not match manifest.location_binding.sha256"):
            P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=bd + b" ")
        fx = Fx()
        fx.binding["station_keys"] = ["st1", "st2"]
        fx.binding["station_count"] = 2
        with self.assertRaisesRegex(PlanError, "must equal exactly"):
            fx.plan()
        fx = Fx()
        fx.binding["location"]["coordinate_quality_tier"] = "high"
        with self.assertRaisesRegex(PlanError, "APPROXIMATE_SITE_CENTROID"):
            fx.plan()


class Overlap(unittest.TestCase):
    def test_label_aware_completeness_case_and_whitespace(self):
        fx = Fx()
        fx.overlap["entries"] = []
        with self.assertRaisesRegex(PlanError, "overlap list incomplete"):
            fx.plan()
        fx = Fx()
        fx.overlap["entries"] = []
        fx.snap_doc["site_samples"] = [["901", ["2001-02-03"], LIVE_DRA, "syn-3"]]  # case differs (review r1 P3-5)
        with self.assertRaisesRegex(PlanError, "overlap list incomplete"):
            fx.plan()
        fx = Fx()
        fx.inter["events"][2]["sample_label"] = " syn-3 "
        fx.inter["stations"][2]["station_label"] = " syn-3 "
        self.assertEqual(fx.plan().counts()["overlap_held"], 1)

    def test_value_screen_with_micro_sign(self):
        fx = Fx()
        fx.overlap["entries"] = []
        fx.snap_doc["site_samples"] = []
        fx.snap_doc["site_rows"] = [["2001-02-03", "syn-metal-a", "mg/kg", "1.5", None, "901", LIVE_DRA, "X"]]
        self.assertEqual([r["occurrence"] for r in fx.plan().review_candidates], [f"{NS}:o1"])


class Candidate(unittest.TestCase):
    def test_medium_and_site(self):
        fx = Fx()
        fx.inter["events"][0]["medium_printed"] = "sediment"
        fx.plan()
        fx.inter["events"][0]["medium_printed"] = "water"  # review r1 P3-4
        with self.assertRaisesRegex(PlanError, "medium_printed"):
            fx.plan()
        fx = Fx()
        fx.man["dra"]["site_id"] = None  # review r1 P3-6
        with self.assertRaisesRegex(PlanError, "site_id must be a positive integer"):
            fx.plan()

    def test_classification_and_depth(self):
        fx = Fx()
        del fx.man["deferred_analytes"]["T:SYN Routed"]
        with self.assertRaisesRegex(PlanError, "neither mapped nor deferred"):
            fx.plan()
        fx = Fx()
        fx.inter["events"][0].update(depth_top_printed="0.5", depth_bottom_printed="0.1", depth_unit="m",
                                     depth_reference="below ground surface")
        with self.assertRaisesRegex(PlanError, "inverted"):
            fx.plan()

    def test_live_state(self):
        fx = Fx()
        fx.snap_doc["located_visible_total"] = 4998  # + 2 located stations used = 5000: allowed
        fx.plan()
        fx.snap_doc["located_visible_total"] = 4999
        with self.assertRaisesRegex(PlanError, "cap"):
            fx.plan()
        fx = Fx()
        fx.snap_doc["positions"] = [{"source_occurrence_id": f"{NS}:o1", "source_dra_id": OTHER_DRA}]
        with self.assertRaisesRegex(PlanError, "another DRA"):
            fx.plan()
        fx = Fx()  # a grant that selects no candidate row never creates an empty DRA
        with self.assertRaisesRegex(PlanError, "empty release-controlled"):
            fx.plan(fx.permission(granted_scope={"position_classes": [P.CLASS_PLT], "origins": ["RETAINED_DIRECT"],
                                                 "disposition_scopes": ["S2"]},
                                  adjudication_refs={"RETAINED_DIRECT": "A"}, disposition_refs={"S2": "D"}))

    def test_reused_s8_helpers_by_path_and_pins(self):
        self.assertEqual(pathlib.Path(P._s8.__file__).resolve(), (HERE.parent / "s8" / "s8_load_plan.py").resolve())
        with self.assertRaises(ImportError):
            P._load_s8_planner(HERE / "retained_load_plan.py")
        text = (HERE.parent / "s8" / "s8_aquatic_load.py").read_text(encoding="ascii")
        s8 = dict(re.findall(r'"(matrix_map\.[^"]+)": "([0-9a-f]{32})"', text))
        for sig, m in W.MEMBER_HIDDEN_SUMMARY_ACCEPTED.items():  # the reviewed member-hidden pairs are identical
            self.assertEqual(s8.get(sig), m, sig)
        shared = {s: m for s, m in W.RETAINED_FUNCTION_DEF_MD5.items() if s != W.COVERAGE_RPCS[1]}
        self.assertEqual(len(shared), 9)
        for s_, m in shared.items():
            self.assertEqual(s8.get(s_), m, s_)
        trig = {(t, n): m for t, n, m in re.findall(r'\("(\w+)", "(\w+)"\): "([0-9a-f]{32})"', text)}
        self.assertEqual(W.RETAINED_TRIGGER_DEF_MD5, trig)
        self.assertEqual(W.RPC_NAME, "retained_aquatic_load")


class LockOrder(unittest.TestCase):
    def test_constant_equals_s8_and_migration_order(self):
        text = (HERE.parent / "s8" / "s8_aquatic_load.py").read_text(encoding="ascii")
        s8 = tuple(re.findall(r'"(\w+)"', re.search(r"APPLY_LOCK_TABLES = \(([^)]*)\)", text).group(1)))
        self.assertEqual(W.APPLY_LOCK_TABLES, s8)
        mig = (HERE.parents[2] / "supabase" / "migrations"
               / "20261217120000_matrix_map_retained_cohort_generalization.sql").read_text(encoding="utf-8")
        locks = re.findall(r"^LOCK TABLE ([^;]+) IN ", mig, flags=re.M)
        self.assertTrue(locks)
        for stmt in locks:
            names = [x.strip().split(".")[-1] for x in stmt.split(",")]
            self.assertEqual(names, sorted(names, key=W.APPLY_LOCK_TABLES.index))

    def test_apply_executes_locks_in_order(self):
        class Stop(Exception):
            pass

        class Cur:
            def __init__(self, log):
                self.log = log

            def execute(self, sql, params=None):
                self.log.append(" ".join(sql.split()))
                if "FOR UPDATE" in sql:
                    raise Stop()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class Conn:
            autocommit = False

            def __init__(self):
                self.log = []

            def cursor(self):
                return Cur(self.log)

            def rollback(self):
                self.log.append("ROLLBACK")

        fx = Fx()
        inter, s, man, ov, bd = fx.pack()
        rc = dump({"schema": W.OVERLAP_RECHECK_SCHEMA, "query": "SELECT 1", "params": {}})
        man["overlap_recheck"]["sha256"] = sha(rc)
        saved = (W.read_pins, W.check_pins, W.verify_code_identity)
        W.read_pins, W.check_pins, W.verify_code_identity = (lambda cur: {}), (lambda live: []), (lambda s_: None)
        conn = Conn()
        tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(os.path.realpath(tmp.name))
        man["permission_root"] = str(root)
        path, psha = write_permission(root, {"response_id": "SYN"})
        try:
            with self.assertRaises(Stop):
                W.run(conn, inter, s, man, overlap_raw=ov, binding_raw=bd, recheck_raw=rc, permission_path=path,
                      permission_sha256=psha, loader_git_sha="5" * 40, apply=True, approved_plan_sha256="0" * 64)
        finally:
            W.read_pins, W.check_pins, W.verify_code_identity = saved
            tmp.cleanup()
        locks = [x for x in conn.log if x.startswith("LOCK TABLE") or "pg_advisory_xact_lock" in x or "FOR UPDATE" in x]
        self.assertIn("pg_advisory_xact_lock", locks[0])
        self.assertEqual([x.split()[2] for x in locks[1:7]], [f"matrix_map.{t}" for t in W.APPLY_LOCK_TABLES])
        self.assertIn("FOR UPDATE", locks[7])


class PermissionFile(unittest.TestCase):
    """The permission file location, sidecar and expected hash; the rehearsal-only root override."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(os.path.realpath(self.tmp.name)) / "outputs"
        (self.root / "answers").mkdir(parents=True)
        self.data = dump({"synthetic": True})
        self.file = self.root / "answers" / "PERMISSION.json"
        self.file.write_bytes(self.data)
        pathlib.Path(str(self.file) + ".sha256").write_text(f"{sha(self.data)}  PERMISSION.json\n", encoding="ascii")

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_and_each_refusal(self):
        self.assertEqual(W.load_permission_file(self.file, sha(self.data), self.root), self.data)
        with self.assertRaisesRegex(PlanError, "owner's token"):
            W.load_permission_file(self.file, "9" * 64, self.root)
        with self.assertRaisesRegex(PlanError, "64-hex"):
            W.load_permission_file(self.file, None, self.root)
        with self.assertRaisesRegex(PlanError, "not inside"):
            W.load_permission_file(self.file, sha(self.data), self.root / "answers" / "sub")
        with self.assertRaisesRegex(PlanError, "absolute"):
            W.load_permission_file(pathlib.Path("PERMISSION.json"), sha(self.data), self.root)
        with self.assertRaisesRegex(PlanError, "not canonical"):
            W.load_permission_file(pathlib.Path(str(self.root / "answers" / ".." / "answers" / "PERMISSION.json")),
                                   sha(self.data), self.root)
        pathlib.Path(str(self.file) + ".sha256").write_text("0" * 64 + "\n", encoding="ascii")
        with self.assertRaisesRegex(PlanError, "sidecar sha256"):
            W.load_permission_file(self.file, sha(self.data), self.root)
        os.remove(str(self.file) + ".sha256")
        with self.assertRaisesRegex(PlanError, "sidecar"):
            W.load_permission_file(self.file, sha(self.data), self.root)

    @unittest.skipUnless(os.name == "nt", "directory junctions are a Windows feature")
    def test_reparse_point_refused(self):
        link = self.root / "linked"
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.root / "answers")], capture_output=True)
        if r.returncode != 0:
            self.skipTest("cannot create a junction here")
        try:
            with self.assertRaises(PlanError):
                W.load_permission_file(link / "PERMISSION.json", sha(self.data), self.root)
        finally:
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)  # removes the junction only

    def test_root_override_only_in_rehearsal(self):
        man = {"permission_root": str(self.root)}
        self.assertEqual(W.resolve_permission_root(man, None, False), self.root)
        self.assertEqual(W.resolve_permission_root(man, "C:/elsewhere", True), pathlib.Path("C:/elsewhere"))
        with self.assertRaisesRegex(PlanError, "only in --rehearsal"):
            W.resolve_permission_root(man, "C:/elsewhere", False)

    def test_rehearsal_mark(self):
        mark = W.REHEARSAL_PERMISSION_MARK
        marked = dump({"response_id": f"{mark}:x", "issuer": mark})
        W._permission_mark_check(marked, True)
        W._permission_mark_check(self.data, False)
        with self.assertRaisesRegex(PlanError, "outside --rehearsal"):
            W._permission_mark_check(marked, False)
        # review r2 P3-5: a JSON-escaped mark is still refused outside rehearsal (parsed fields are checked)
        escaped = marked.replace(mark.encode("ascii"), ("\\u" + format(ord(mark[0]), "04x") + mark[1:]).encode("ascii"))
        self.assertNotIn(mark.encode("ascii"), escaped)
        with self.assertRaisesRegex(PlanError, "outside --rehearsal"):
            W._permission_mark_check(escaped, False)
        with self.assertRaisesRegex(PlanError, "accepts only a synthetic"):
            W._permission_mark_check(self.data, True)
        with self.assertRaisesRegex(PlanError, "accepts only a synthetic"):
            W._permission_mark_check(dump({"response_id": f"{mark}:x", "issuer": "SYN"}), True)


class Rehearsal(unittest.TestCase):
    def test_dsn_and_env_guards(self):
        W.rehearsal_check_dsn("host=127.0.0.1 port=5432 dbname=postgres", environ={})
        for bad in ("", "host=10.0.0.5 dbname=postgres", "host=127.0.0.1 hostaddr=10.0.0.1 dbname=postgres",
                    "host=localhost service=prod", "postgresql://u:p@db.example.supabase.co:5432/postgres"):
            with self.subTest(bad=bad), self.assertRaises(PlanError):
                W.rehearsal_check_dsn(bad, environ={})
        W.rehearsal_check_env({"PATH": "x"})
        for var in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGPASSFILE", "PGHOST", "pgport"):
            with self.subTest(var=var), self.assertRaisesRegex(PlanError, "PG"):
                W.rehearsal_check_env({var: "x"})

    class Cur:
        def __init__(self, hosted, marker, count):
            self.rows, self.sql = [(hosted, marker), (count,)], []

        def execute(self, sql, params=None):
            self.sql.append(sql)

        def fetchone(self):
            return self.rows.pop(0)

    def test_server_guard(self):
        tok = "ab" * 32
        W.rehearsal_check_server(self.Cur(False, True, 1), tok)
        for cur, msg in ((self.Cur(True, True, 1), "auth.users"), (self.Cur(False, False, 1), "absent"),
                         (self.Cur(False, True, 0), "token")):
            with self.subTest(msg), self.assertRaisesRegex(PlanError, msg):
                W.rehearsal_check_server(cur, tok)

    def test_main_guards_before_connecting(self):
        fx = Fx()
        inter, s, man, ov, bd = fx.pack()
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for name, data in (("i", dump(inter)), ("m", dump(man)), ("o", ov), ("b", bd)):
                paths[name] = pathlib.Path(d) / name
                paths[name].write_bytes(data)
            base = ["--export", str(paths["i"]), "--manifest", str(paths["m"]), "--overlap-list", str(paths["o"]),
                    "--location-binding", str(paths["b"])]
            import psycopg2
            saved_connect, saved_verify = psycopg2.connect, W.verify_code_identity

            def no_connect(*a, **k):
                raise AssertionError("must not connect")
            psycopg2.connect = no_connect
            try:
                with self.assertRaisesRegex(PlanError, "explicit local --dsn"):
                    W.main(base + ["--rehearsal"])
                with self.assertRaisesRegex(PlanError, "only in --rehearsal"):
                    W.main(base + ["--rehearsal-permission-root", d])
                saved_env = dict(os.environ)
                os.environ["PGHOSTADDR"] = "192.0.2.10"
                try:
                    with self.assertRaisesRegex(PlanError, "PG"):
                        W.main(base + ["--rehearsal", "--dsn", "host=127.0.0.1 dbname=postgres"])
                finally:
                    os.environ.clear()
                    os.environ.update(saved_env)

                def refuse(sha_):
                    raise PlanError("CODE IDENTITY REFUSED")
                W.verify_code_identity = refuse  # review r1 P3-7: verified before any connection
                with self.assertRaisesRegex(PlanError, "CODE IDENTITY REFUSED"):
                    W.main(base + ["--apply", "--loader-git-sha", "5" * 40, "--approved-plan-sha256", "0" * 64,
                                   "--dsn", "host=127.0.0.1 dbname=postgres"])
                with self.assertRaisesRegex(PlanError, "--loader-git-sha"):
                    W.main(base + ["--apply", "--approved-plan-sha256", "0" * 64, "--dsn", "host=127.0.0.1"])
            finally:
                psycopg2.connect, W.verify_code_identity = saved_connect, saved_verify


class LoaderOffline(unittest.TestCase):
    def test_render_snapshot_sql_and_snapshot(self):
        sql = W.render_snapshot_sql({"dra": DRA, "nsc": NS + ":", "site": "7", "keys": ["a", "b'c"]})
        self.assertNotIn("%(", sql)
        self.assertIn("ARRAY['a', 'b''c']::text[]", sql)
        self.assertNotIn("%", W.SNAPSHOT_SQL.replace("%(", ""))
        fx = Fx()
        fx.snap_doc["stations"] = [{"key": f"{NS}:x", "source_dra_id": OTHER_DRA}]
        snap = fx.snap()
        self.assertEqual(snap.other_dra_keys, {f"{NS}:x"})
        self.assertTrue(snap.schema_generalized)
        self.assertFalse(W._schema_generalized({}))

    @staticmethod
    def _live():
        return {"functions": {s: {"md5": m, "owner": "matrix_map_owner"} for s, m in W.RETAINED_FUNCTION_DEF_MD5.items()},
                "member_hidden": [[OLD_MH_SIG, W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[OLD_MH_SIG], True]],
                "constraints": {f"{t}.{n}": m for (t, n), m in W.RETAINED_CONSTRAINT_DEF_MD5.items()},
                "triggers": {f"{t}.{n}": [m, "O"] for (t, n), m in W.RETAINED_TRIGGER_DEF_MD5.items()},
                "source_positions_security": {"rls": True, "force": True, "policies": 0,
                                              "grants": ["matrix_map_owner:SELECT"]},
                "coverage_rpc_execute": {s: [True, False, False] for s in W.COVERAGE_RPCS}}

    def test_check_pins(self):
        self.assertEqual(W.check_pins(self._live()), [])
        for mut, needle in (
                (lambda L: L["functions"]["matrix_map.dra_release_content_sha256(uuid)"].update(md5="0" * 32), "PIN_MISMATCH"),
                (lambda L: L["constraints"].update({"source_positions.source_positions_kind_check": "1" * 32}), "kind_check"),
                (lambda L: L["triggers"].update({"source_positions.trg_source_positions_linkage":
                                                 ["20440d2c64846761b9dfc1f1823fce24", "D"]}), "trigger"),
                (lambda L: L["source_positions_security"].update(force=False), "RLS"),
                (lambda L: L["coverage_rpc_execute"].update({W.COVERAGE_RPCS[1]: None}), "authenticated only")):
            with self.subTest(needle):
                live = self._live()
                mut(live)
                self.assertTrue(any(needle in p for p in W.check_pins(live)))

    def test_check_pins_covers_the_member_hidden_function(self):
        """Review Leg1a G2 r5 P3-1 + group 4a: every pin read (so the FINAL one before COMMIT too) checks the member-hidden
        suppression function: exactly one overload, a reviewed (signature, md5) pair, both release-control predicates.
        Either reviewed pair passes; anything else refuses."""
        self.assertEqual(set(W.MEMBER_HIDDEN_SUMMARY_ACCEPTED), {OLD_MH_SIG, NEW_MH_SIG})
        self.assertEqual(W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[OLD_MH_SIG], "809ddce47f5934fefef5b469fea727ac")
        self.assertEqual(W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[NEW_MH_SIG], "1265357a7beb9a9f14759eaeeca9a284")
        old_md5, new_md5 = W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[OLD_MH_SIG], W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[NEW_MH_SIG]
        self.assertEqual(W.check_pins(self._live()), [])
        live = self._live()
        live["member_hidden"] = [[NEW_MH_SIG, new_md5, True]]
        self.assertEqual(W.check_pins(live), [])
        want = [f"PIN_MISMATCH {W.MEMBER_HIDDEN_SUMMARY_NAME} (member-hidden suppression signature / md5 / predicates)"]
        for name, rows in (("md5", [[OLD_MH_SIG, "0" * 32, True]]),
                           ("old_sig_new_md5", [[OLD_MH_SIG, new_md5, True]]),
                           ("new_sig_old_md5", [[NEW_MH_SIG, old_md5, True]]),
                           ("unknown_sig", [["matrix_map.fetch_samples_with_hidden_summary(text)", old_md5, True]]),
                           ("predicates_false", [[NEW_MH_SIG, new_md5, False]]),
                           ("predicates_null", [[OLD_MH_SIG, old_md5, None]]),
                           ("both_overloads", [[OLD_MH_SIG, old_md5, True], [NEW_MH_SIG, new_md5, True]]),
                           ("function_absent", []),
                           ("short_row", [[OLD_MH_SIG, old_md5]]),
                           ("entry_none", None),
                           ("entry_missing", "POP")):
            with self.subTest(name):
                live = self._live()
                if rows == "POP":
                    live.pop("member_hidden")
                else:
                    live["member_hidden"] = rows
                self.assertEqual(W.check_pins(live), want)

    def test_member_hidden_machinery_identical_in_both_loaders(self):
        """The retained writer must apply the same member-hidden rule as the S8 writer (same pairs, SQL, predicates)."""
        sys.path.insert(0, str(HERE.parent / "s8"))
        import s8_aquatic_load as s8w
        self.assertEqual(s8w.MEMBER_HIDDEN_SUMMARY_ACCEPTED, W.MEMBER_HIDDEN_SUMMARY_ACCEPTED)
        self.assertEqual(s8w.MEMBER_HIDDEN_SUMMARY_SQL, W.MEMBER_HIDDEN_SUMMARY_SQL)
        self.assertEqual(s8w.MEMBER_HIDDEN_PREDICATES, W.MEMBER_HIDDEN_PREDICATES)
        self.assertEqual(s8w.MEMBER_HIDDEN_SUMMARY_NAME, W.MEMBER_HIDDEN_SUMMARY_NAME)
        old_md5 = W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[OLD_MH_SIG]
        for rows, ok in (([[OLD_MH_SIG, old_md5, True]], True), ([[OLD_MH_SIG, old_md5, False]], False),
                         ([[NEW_MH_SIG, old_md5, True]], False), ([], False), (None, False)):
            with self.subTest(rows=rows):
                self.assertIs(s8w.member_hidden_suppressed(rows), ok)
                self.assertIs(W.member_hidden_suppressed(rows), ok)

    def test_read_pins_reads_the_member_hidden_function(self):
        """read_pins issues the member-hidden overload read and records exactly what the server returned."""
        class Cur:
            def __init__(self, member_rows):
                self.sql, self.params, self.member_rows = [], [], member_rows

            def execute(self, sql, params=None):
                self.sql.append(sql)
                self.params.append(params)

            def fetchall(self):
                return list(self.member_rows) if self.sql[-1] == W.MEMBER_HIDDEN_SUMMARY_SQL else []

            def fetchone(self):
                if "relrowsecurity" in self.sql[-1]:
                    return None
                return [None]
        old_md5 = W.MEMBER_HIDDEN_SUMMARY_ACCEPTED[OLD_MH_SIG]
        good = Cur([(OLD_MH_SIG, old_md5, True)])
        live = W.read_pins(good)
        self.assertEqual(live["member_hidden"], [[OLD_MH_SIG, old_md5, True]])
        idx = [i for i, s in enumerate(good.sql) if s == W.MEMBER_HIDDEN_SUMMARY_SQL]
        self.assertEqual(len(idx), 1)
        self.assertEqual(good.params[idx[0]], {"p1": "AND d.release_control_ref IS NULL",
                                               "p2": "AND d2.release_control_ref IS NULL"})
        sql = " ".join(W.MEMBER_HIDDEN_SUMMARY_SQL.split())
        self.assertIn("md5(f.d)", sql)
        self.assertIn("position(%(p1)s IN f.d) > 0 AND position(%(p2)s IN f.d) > 0", sql)
        self.assertIn("n.nspname = 'matrix_map' AND p.proname = 'fetch_samples_with_hidden_summary'", sql)
        self.assertNotIn("(member-hidden", " ".join(W.check_pins(live)))
        for rows in ([(OLD_MH_SIG, old_md5, False)], [(OLD_MH_SIG, "0" * 32, True)], []):
            with self.subTest(rows=rows):
                bad = W.read_pins(Cur(rows))
                self.assertEqual(bad["member_hidden"], [list(r) for r in rows])
                self.assertIn(f"PIN_MISMATCH {W.MEMBER_HIDDEN_SUMMARY_NAME} (member-hidden suppression signature / md5 "
                              "/ predicates)", W.check_pins(bad))

    def test_manifest_file_must_be_canonical(self):
        fx = Fx()
        inter, s_, man, ov, bd = fx.pack()
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for name, data in (("i", dump(inter)), ("m", dump(man)), ("o", ov), ("b", bd)):
                paths[name] = pathlib.Path(d) / name
                paths[name].write_bytes(data)

            class A:
                export, manifest, overlap_list, location_binding = paths["i"], paths["m"], paths["o"], paths["b"]
            self.assertEqual(W._read_inputs(A)[2], man)
            paths["m"].write_bytes(json.dumps(man, indent=1).encode("ascii"))
            with self.assertRaisesRegex(PlanError, "canonical form"):
                W._read_inputs(A)

    def test_overlap_recheck_file(self):
        doc = {"schema": W.OVERLAP_RECHECK_SCHEMA, "query": "SELECT 1", "params": {}}
        raw = dump(doc)
        man = {"overlap_recheck": {"sha256": sha(raw), "substantive_sha256": "0" * 64}}
        self.assertEqual(W.load_overlap_recheck(raw, man)["query"], "SELECT 1")
        with self.assertRaises(PlanError):
            W.load_overlap_recheck(raw + b" ", man)
        self.assertEqual(W.substantive_sha256({"a": 1, "observed_at": "t1"}),
                         W.substantive_sha256({"a": 1, "observed_at": "t2"}))

    def test_apply_plan_refuses_without_permission_or_with_refusals(self):
        class Cur:
            def execute(self, *a, **k):
                raise AssertionError("no SQL may run")
        fx = Fx()
        with self.assertRaisesRegex(PlanError, "write-time refusals"):
            W.apply_plan(Cur(), fx.plan(), fx.man, "x", None, "y", {})
        p = fx.plan()
        p.write_refusals = []
        with self.assertRaisesRegex(PlanError, "no permission"):
            W.apply_plan(Cur(), p, fx.man, "x", None, "y", {})

    def test_code_identity(self):
        files = {name: (HERE / rel / name).resolve().read_bytes() for rel, name in W.RUNTIME_MODULES}
        blob = {n: hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest() for n, d in files.items()}
        listing = lambda d: ["retained_aquatic_load.py", "retained_load_plan.py"]  # noqa: E731

        def git(args, cwd, stale=None):
            if args[0] == "rev-parse" and args[1] == "--verify":
                return "5" * 40
            if args == ["rev-parse", "--show-prefix"]:
                return "scripts/matrix-map/retained/"
            if args[0] == "rev-parse":
                name = args[1].split(":", 1)[1].rsplit("/", 1)[1]
                return "0" * 40 if name == stale else blob[name]
            return "\0".join(listing(None))
        W.verify_code_identity("5" * 40, git=git, listdir=listing)
        with self.assertRaisesRegex(PlanError, "stale loader pin"):
            W.verify_code_identity("5" * 40, git=lambda a, c: git(a, c, stale="s8_load_plan.py"), listdir=listing)
        with self.assertRaisesRegex(PlanError, "not in the reviewed commit"):
            W.verify_code_identity("5" * 40, git=git, listdir=lambda d: listing(d) + ["shadow.py"])


def write_permission(root: pathlib.Path, perm: dict) -> tuple:
    """A permission file + its .sha256 sidecar under `root` (synthetic)."""
    folder = root / "answers"
    folder.mkdir(parents=True, exist_ok=True)
    data = dump(perm)
    path = folder / "PERMISSION.json"
    path.write_bytes(data)
    pathlib.Path(str(path) + ".sha256").write_text(f"{sha(data)}  PERMISSION.json\n", encoding="ascii")
    return str(path), sha(data)


def live_dra(**over) -> dict:
    return {"id": DRA, "title": "SYN DRA", "citation": "SYN citation", "site_id": "7", "bnrrm_doc_id": None,
            "public": False, "is_deleted": False, "release_control_ref": "SYN-RC", "consumer_hold_ref": "SYN-HOLD",
            "statistics_mode": "S3", "release_caveat": "basis not established in retained evidence", **over}


class GuardRegression(unittest.TestCase):
    """Review r2 P1-1: two-sided tests restored for every guard listed (control passes, failing case refuses)."""

    def test_dra_exposure_and_identity(self):
        fx = Fx()
        perm = fx.permission()
        fx.snap_doc["dra"] = live_dra()
        self.assertFalse(fx.plan(perm).create_dra)  # control: the matching existing DRA is reused
        for name, over, doc_over, msg in (
                ("public", {"public": True}, {}, "DRA is public"),
                ("soft-deleted", {"is_deleted": True}, {}, "soft-deleted"),
                ("identity", {"title": "OTHER"}, {}, "identity mismatch on 'title'"),
                ("release ref", {"release_control_ref": "OTHER"}, {}, "identity mismatch on 'release_control_ref'"),
                ("foreign rows", {}, {"foreign_rows": 1}, "not from this cohort"),
                ("active grants", {}, {"active_grants": 1}, "active private grant")):
            with self.subTest(name):
                fx.snap_doc["dra"] = live_dra(**over)
                fx.snap_doc.update({"foreign_rows": 0, "active_grants": 0, **doc_over})
                with self.assertRaisesRegex(PlanError, msg):
                    fx.plan(perm)
        fx.snap_doc.update({"foreign_rows": 0, "active_grants": 0, "dra": live_dra()})
        fx.plan()  # control without a permission
        fx.snap_doc["dra"] = live_dra(release_control_ref=None)
        with self.assertRaisesRegex(PlanError, "without release control"):
            fx.plan()

    def test_record_checks(self):
        Fx().plan()  # control
        for name, mut, msg in (
                ("origin", lambda r: r.update(origin="S8_NEW"), "origin must be"),
                ("original_role", lambda r: r.update(original_role="BOUND"), "original_role must be"),
                ("scope", lambda r: r.update(disposition_scope="S9"), "disposition_scope is not in the manifest"),
                ("point equality", lambda r: r.update(printed_text="1.6"), "does not equal its number"),
                ("point bound_kind", lambda r: r.update(bound_kind="LESS_THAN"), "POINT must not carry bound_kind"),
                ("token number", lambda r: r.update(role="UNINTERPRETED", original_role="UNINTERPRETED_TOKEN"),
                 "carries no number and no bound")):
            with self.subTest(name):
                fx = Fx()
                mut(fx.inter["records"][0])
                with self.assertRaisesRegex(PlanError, msg):
                    fx.plan()
        fx = Fx()
        fx.inter["records"][1]["bound_kind"] = None
        with self.assertRaisesRegex(PlanError, "BOUND requires bound_kind LESS_THAN"):
            fx.plan()

    def test_event_checks(self):
        Fx().plan()
        fx = Fx()
        fx.inter["events"].append(dict(fx.inter["events"][1], event_key="ev2b"))
        with self.assertRaisesRegex(PlanError, "duplicate sample/lab"):
            fx.plan()
        fx = Fx()
        fx.inter["events"][1]["lab_id"] = ""
        with self.assertRaisesRegex(PlanError, "lab_id must be a non-blank string or null"):
            fx.plan()
        fx = Fx()
        fx.inter["events"][0].update(depth_top_printed="0.0", depth_bottom_printed="0.1", depth_unit="cm",
                                     depth_reference="below ground surface")
        with self.assertRaisesRegex(PlanError, "mbgs"):
            fx.plan()
        fx.inter["events"][0]["depth_unit"] = "m"
        self.assertEqual({e["depth_max_m"] for e in fx.plan().events} - {None}, {"0.1"})

    def test_classification(self):
        fx = Fx()
        fx.man["deferred_analytes"]["T:SYN Metal A"] = "X"
        with self.assertRaisesRegex(PlanError, "both mapped and deferred"):
            fx.plan()
        fx = Fx()
        fx.man["deferred_analytes"]["T:SYN Absent"] = "X"
        with self.assertRaisesRegex(PlanError, "absent from the interchange"):
            fx.plan()

    def test_location_form_a(self):
        fx = Fx()
        fx.inter["stations"][0]["location"] = {"form": "AUTHENTICATED_COORDINATES", "coordinates": [-100.5, 45.5],
                                               "srid": 4326, "precision": "SYN-10M", "provenance_ref": "SYN-P",
                                               "coordinate_quality_tier": "high", "coordinate_source": "syn_survey"}
        fx.binding["station_keys"] = ["st2", "st3"]
        fx.binding["station_count"] = 2
        s = {x["station_id"]: x for x in fx.plan().samples}
        self.assertEqual((s["SYN-1"]["coordinate_state"], s["SYN-1"]["coordinate_quality_tier"]), ("located", "high"))
        for name, mut in (("integer coordinates", {"coordinates": [-100, 45]}),
                          ("tier", {"coordinate_quality_tier": "x"})):
            with self.subTest(name):
                fx.inter["stations"][0]["location"].update(mut)
                with self.assertRaisesRegex(PlanError, "INTAKE_LOCATION_UNRESOLVED"):
                    fx.plan()
                fx.inter["stations"][0]["location"].update(coordinates=[-100.5, 45.5], coordinate_quality_tier="high")

    def test_overlap_list_guards(self):
        fx = Fx()
        inter, s, man, ov, bd = fx.pack()
        P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=bd)
        with self.assertRaisesRegex(PlanError, "mandatory"):
            P.build_plan(inter, s, man, fx.snap(), overlap_raw=None, binding_raw=bd)
        with self.assertRaisesRegex(PlanError, "does not match manifest.overlap_candidate_list_sha256"):
            P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov + b" ", binding_raw=bd)
        fx = Fx()
        fx.overlap["screen"]["live_result_sha256"] = "9" * 64
        with self.assertRaisesRegex(PlanError, "screen"):
            fx.plan()
        fx = Fx()
        fx.snap_doc["site_samples"] = [["SYN-3", ["2001-02-03"], LIVE_DRA, "901"]]  # label in station_id
        fx.plan()
        fx.overlap["entries"] = []
        with self.assertRaisesRegex(PlanError, "overlap list incomplete"):
            fx.plan()

    def test_binding_pin_without_file(self):
        fx = Fx()
        inter, s, man, ov, bd = fx.pack()
        P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=bd)
        with self.assertRaisesRegex(PlanError, "its file is required"):
            P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=None)

    def test_unit_absent_deferral(self):
        fx = Fx()
        p = fx.plan()
        self.assertNotIn(f"{NS}:o1", {d["occurrence"] for d in p.deferred})
        self.assertNotIn(f"{NS}:o2", {d["occurrence"] for d in p.deferred})
        fx.inter["records"][0]["unit"] = None
        fx.inter["records"][1]["unit"] = None
        reasons = {d["occurrence"]: d["reason"] for d in fx.plan().deferred}
        self.assertEqual((reasons[f"{NS}:o1"], reasons[f"{NS}:o2"]), (P.PRINTED_UNIT_ABSENT, P.PRINTED_UNIT_ABSENT))

    def test_write_time_refusals_each_alone(self):
        fx = Fx()
        perm = fx.permission()
        self.assertEqual(fx.plan(perm).write_refusals, [])
        fx.snap_doc["member_hidden"] = [[OLD_MH_SIG, "0" * 32, True]]
        self.assertEqual([w["code"] for w in fx.plan(perm).write_refusals], [P.MEMBER_HIDDEN_SUPPRESSION_ABSENT])
        fx = Fx()
        perm = fx.permission()
        fx.snap_doc["constraints"] = {}
        self.assertEqual([w["code"] for w in fx.plan(perm).write_refusals], [P.SCHEMA_GENERALIZATION_ABSENT])

    def test_unitless_tokens_are_their_own_class(self):
        fx = Fx()
        fx.inter["records"].append(rec("o8", "ev1", "UNINTERPRETED", "--", None, analyte="SYN Unitless", row=6,
                                       col=1, unit=None))

        def grant(classes):
            return fx.permission(granted_scope={"position_classes": classes, "origins": list(P.ORIGINS),
                                                "disposition_scopes": ["S1", "S2"]})
        written = lambda p: {x["source_occurrence_id"] for x in p.positions}  # noqa: E731
        p = fx.plan(grant([P.CLASS_DASH, P.CLASS_UNPARSED_LT]))  # Q2 + Q3 granted: the unitless token is NOT stored
        self.assertNotIn(f"{NS}:o8", written(p))
        self.assertIn(f"{NS}:o3", written(p))
        self.assertIn(f"{NS}:o8", {x["occurrence"] for x in p.not_granted})
        p = fx.plan(grant([P.CLASS_NO_UNIT]))
        self.assertEqual({x["source_occurrence_id"] for x in p.positions}, {f"{NS}:o8"})
        self.assertIsNone(p.positions[0]["printed_unit"])

    def test_more_live_state_guards(self):
        fx = Fx()
        fx.snap_doc["stations"] = [{"key": f"{NS}:st1", "source_dra_id": OTHER_DRA}]
        with self.assertRaisesRegex(PlanError, "station key .* another DRA"):
            fx.plan()
        fx = Fx()
        for st in fx.inter["stations"]:
            st["location"] = {"form": "UNLOCATED_DISPOSITION", "disposition_ref": "D", "evidence_ref": "E"}
        fx.man["location_binding"] = None
        fx.snap_doc["unlocated_total"] = 4998
        inter, s, man, ov, _ = fx.pack()
        P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=None)
        fx.snap_doc["unlocated_total"] = 4999
        with self.assertRaisesRegex(PlanError, "unlocated samples would exceed"):
            P.build_plan(inter, s, man, fx.snap(), overlap_raw=ov, binding_raw=None)
        fx = Fx()
        fx.inter["records"][3].update(analyte_id="T:SYN Alt", printed_analyte="SYN Alt")
        fx.inter["records"][3]["source_position"].update(row_index=7, physical_row_index=7)
        fx.man["substance_map"]["T:SYN Alt"] = {"key": "syn-metal-a", "catalog_mapping_ref": "SYN-CAT", "match": "EXACT"}
        fx.plan()
        fx.man["unit_rules"].append({"analyte_id": "T:SYN Alt", "printed_unit": MICRO, "stored_unit": "other",
                                     "factor": "1", "ref": "R"})
        with self.assertRaisesRegex(PlanError, "mixed units"):
            fx.plan()
        fx = Fx()
        perm = fx.permission()
        _replay_state(fx, fx.plan(perm))
        fx.plan(perm)
        fx.snap_doc["positions"][0]["printed_text"] = "CHANGED"
        with self.assertRaisesRegex(PlanError, "differs from the current interchange|cannot take a new measurement"):
            fx.plan(perm)
        for k in ("issued_at", "issuer"):
            with self.subTest(k):
                fx = Fx()
                with self.assertRaises(PlanError):
                    fx.plan(fx.permission(**{k: " "}))

    def test_occurrence_content_conflict_is_rejected(self):
        fx = Fx()
        perm = fx.permission()
        _replay_state(fx, fx.plan(perm))
        self.assertEqual(fx.plan(perm).rejected, [])  # control: identical loaded content matches
        fx.snap_doc["occurrences"][0]["raw_value"] = "999"
        # the conflicting occurrence is rejected, so the loaded row is no longer authorized: the plan refuses
        with self.assertRaisesRegex(PlanError, "no longer authorized"):
            fx.plan(perm)

    def test_loaded_position_cannot_take_a_new_measurement(self):
        fx = Fx()
        perm = fx.permission()
        _replay_state(fx, fx.plan(perm))
        fx.plan(perm)  # control
        occ = next(x["source_occurrence_id"] for x in fx.snap_doc["positions"] if x["position_kind"] == "MEASURED")
        fx.snap_doc["occurrences"] = [m for m in fx.snap_doc["occurrences"] if m["source_occurrence_id"] != occ]
        with self.assertRaisesRegex(PlanError, "cannot take a new measurement"):
            fx.plan(perm)

    def test_build_plan_calls_assert_conforms(self):
        fx = Fx()
        perm = fx.permission()
        fx.plan(perm)  # control
        real = P._build

        def tampered(*a, **k):
            plan = real(*a, **k)
            if a[-1] is not None and plan.measurements:  # only the granted build (the candidate stays honest)
                plan.measurements[0] = dict(plan.measurements[0], value="999")
            return plan
        P._build = tampered
        try:
            with self.assertRaisesRegex(PlanError, "is not the frozen candidate's"):
                fx.plan(perm)
        finally:
            P._build = real


class FakeCur:
    def __init__(self, log, hosted=False):
        self.log, self.rowcount, self.hosted = log, 1, hosted

    def execute(self, sql, params=None):
        self.log.append(" ".join(str(sql).split()))

    def fetchone(self):
        last = self.log[-1]
        if "to_regclass('auth.users')" in last:
            return (self.hosted, True)
        if "retained_rehearsal_marker WHERE token" in last:
            return (1,)
        return ("CONTENT",)

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    autocommit = False

    def __init__(self, hosted=False):
        self.log, self.hosted = [], hosted

    def cursor(self):
        return FakeCur(self.log, self.hosted)

    def rollback(self):
        self.log.append("ROLLBACK")

    def commit(self):
        self.log.append("COMMIT")

    def set_session(self, **k):
        pass


class ApplyPath(unittest.TestCase):
    """run(apply=True) with a recording fake connection: the approved-plan check and the post-commit readback."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(os.path.realpath(self.tmp.name))
        self.fx = fx = Fx()
        self.rc = dump({"schema": W.OVERLAP_RECHECK_SCHEMA, "query": "SELECT 1", "params": {}})
        fx.man["overlap_recheck"]["sha256"] = sha(self.rc)
        fx.overlap["screen"]["recheck_file_sha256"] = sha(self.rc)
        fx.man["permission_root"] = str(self.root)
        self.perm = fx.permission()
        self.path, self.psha = write_permission(self.root, self.perm)
        self.inter, self.s, self.man, self.ov, self.bd = fx.pack()
        self.pre = fx.snap()
        self.plan = P.build_plan(self.inter, self.s, self.man, self.pre, overlap_raw=self.ov, binding_raw=self.bd,
                                 permission_raw=pathlib.Path(self.path).read_bytes())
        self.saved = (W.read_pins, W.check_pins, W.verify_code_identity, W.overlap_recheck, W.read_snapshot)
        W.read_pins, W.check_pins, W.verify_code_identity = (lambda cur: {}), (lambda live: []), (lambda s_: None)
        W.overlap_recheck = lambda cur, recheck: self.man["overlap_recheck"]["substantive_sha256"]

    def tearDown(self):
        W.read_pins, W.check_pins, W.verify_code_identity, W.overlap_recheck, W.read_snapshot = self.saved
        self.tmp.cleanup()

    def _run(self, conn, approved, snaps, **kw):
        it = iter(snaps)
        W.read_snapshot = lambda cur, manifest, ns, lock=False: next(it)
        args = dict(overlap_raw=self.ov, binding_raw=self.bd, recheck_raw=self.rc, permission_path=self.path,
                    permission_sha256=self.psha, loader_git_sha="5" * 40, apply=True, approved_plan_sha256=approved)
        args.update(kw)
        return W.run(conn, self.inter, self.s, self.man, **args)

    def _replay_snap(self):
        _replay_state(self.fx, self.plan)
        return self.fx.snap()

    def test_approved_sha_must_equal_the_live_plan(self):
        conn = FakeConn()
        with self.assertRaisesRegex(PlanError, "!= approved"):
            self._run(conn, "0" * 64, [self.pre])
        self.assertFalse([x for x in conn.log if x.startswith("INSERT")])
        self.assertEqual(conn.log[-1], "ROLLBACK")
        conn = FakeConn()  # control: the matching approved sha writes, commits and reads back
        out = self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        self.assertTrue(out["readback"]["ok"])
        self.assertIn("COMMIT", conn.log)
        self.assertTrue(any(x.startswith("INSERT INTO matrix_map.service_role_audit") for x in conn.log))

    def test_readback_mismatch_raises(self):
        conn = FakeConn()
        with self.assertRaises(W.PostCommitReadbackError):  # the replan after COMMIT still finds rows to insert
            self._run(conn, self.plan.sha256(), [self.pre, self.pre])

    def test_readback_requires_no_write_refusal_after_commit(self):
        """Review Leg1a G2 r5 P3-1: the post-commit replay must carry NO write-time refusal. Here the replay counts all
        match but the member-hidden suppression is gone after COMMIT (a visibility refusal): STOP, never ok."""
        _replay_state(self.fx, self.plan)
        self.fx.snap_doc["member_hidden"] = [[OLD_MH_SIG, "0" * 32, True]]
        after = self.fx.snap()
        replay = P.build_plan(self.inter, self.s, self.man, after, overlap_raw=self.ov, binding_raw=self.bd,
                              permission_raw=pathlib.Path(self.path).read_bytes())
        self.assertEqual([w["code"] for w in replay.write_refusals], [P.MEMBER_HIDDEN_SUPPRESSION_ABSENT])
        self.assertEqual(replay.counts()["measurements_insert"], 0)  # the counts alone would pass
        conn = FakeConn()
        with self.assertRaisesRegex(W.PostCommitReadbackError, P.MEMBER_HIDDEN_SUPPRESSION_ABSENT):
            self._run(conn, self.plan.sha256(), [self.pre, after])
        self.assertIn("COMMIT", conn.log)

    def test_apply_needs_a_permission_and_marks(self):
        with self.assertRaisesRegex(PlanError, "requires the Aquatic permission file"):
            self._run(FakeConn(), self.plan.sha256(), [self.pre], permission_path=None, permission_sha256=None)
        mark = W.REHEARSAL_PERMISSION_MARK
        path, psha = write_permission(self.root / "m", dict(self.perm, response_id=f"{mark}:x", issuer=mark))
        with self.assertRaisesRegex(PlanError, "outside --rehearsal"):
            self._run(FakeConn(), self.plan.sha256(), [self.pre], permission_path=path, permission_sha256=psha)

    def test_run_enforces_permission_custody(self):
        """Review r2 P3-6: run() itself (not only main()) applies the file custody checks."""
        with self.assertRaisesRegex(PlanError, "sha256"):
            self._run(FakeConn(), self.plan.sha256(), [self.pre], permission_sha256="0" * 64)
        outside = tempfile.TemporaryDirectory()
        try:
            path, psha = write_permission(pathlib.Path(os.path.realpath(outside.name)), self.perm)
            with self.assertRaisesRegex(PlanError, "inside"):
                self._run(FakeConn(), self.plan.sha256(), [self.pre], permission_path=path, permission_sha256=psha)
        finally:
            outside.cleanup()
        with self.assertRaisesRegex(PlanError, "without a permission file"):
            self._run(FakeConn(), self.plan.sha256(), [self.pre], permission_path=None)

    def test_rehearsal_server_guard_runs_first(self):
        conn = FakeConn(hosted=True)
        with self.assertRaisesRegex(PlanError, "auth.users"):
            W.run(conn, self.inter, self.s, self.man, overlap_raw=self.ov, binding_raw=self.bd, recheck_raw=None,
                  rehearsal=True, rehearsal_token="ab" * 32)
        self.assertEqual(len([x for x in conn.log if x != "ROLLBACK"]), 1)
        conn = FakeConn(hosted=False)  # control: the guard passes and is the first statement
        W.read_snapshot = lambda cur, manifest, ns, lock=False: self.pre
        W.run(conn, self.inter, self.s, self.man, overlap_raw=self.ov, binding_raw=self.bd, recheck_raw=None,
              rehearsal=True, rehearsal_token="ab" * 32)
        self.assertIn("to_regclass('auth.users')", conn.log[0])

    # ---- review r3 P2-1: a schema-pin MISMATCH driven through run() (dry run, apply before and under the locks) ----
    @staticmethod
    def _no_write(log) -> bool:
        return not [x for x in log if x.startswith(("INSERT", "UPDATE", "DELETE"))] and "COMMIT" not in log

    def test_dry_run_reports_a_pin_mismatch(self):
        W.read_snapshot = lambda cur, manifest, ns, lock=False: self.pre
        args = dict(overlap_raw=self.ov, binding_raw=self.bd, recheck_raw=self.rc, permission_path=self.path,
                    permission_sha256=self.psha, loader_git_sha="5" * 40)
        conn = FakeConn()  # control: pins match, no refusal at all
        out = W.run(conn, self.inter, self.s, self.man, **args)
        self.assertEqual(out["write_refusals"], [])
        self.assertEqual(out["preflight"]["problems"], [])
        W.check_pins = lambda live: ["PIN_MISMATCH synthetic"]
        conn = FakeConn()
        out = W.run(conn, self.inter, self.s, self.man, **args)
        self.assertEqual(out["write_refusals"], [{"code": "PREFLIGHT_PINS", "detail": ["PIN_MISMATCH synthetic"]}])
        self.assertEqual(out["preflight"]["problems"], ["PIN_MISMATCH synthetic"])
        self.assertTrue(self._no_write(conn.log))

    def test_apply_refuses_a_pin_mismatch_before_the_locks(self):
        W.check_pins = lambda live: ["PIN_MISMATCH synthetic"]
        conn = FakeConn()
        with self.assertRaisesRegex(PlanError, r"^preflight pins: \['PIN_MISMATCH synthetic'\]"):
            self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        self.assertFalse([x for x in conn.log if "LOCK" in x or "pg_advisory_xact_lock" in x or "FOR UPDATE" in x])
        self.assertTrue(self._no_write(conn.log))
        self.assertEqual(conn.log[-1], "ROLLBACK")

    def test_apply_rechecks_the_pins_under_the_locks(self):
        calls = []

        def check(live):  # matches before the locks; a mismatch appears between the two reads
            calls.append(live)
            return [] if len(calls) == 1 else ["PIN_MISMATCH introduced"]
        W.check_pins = check
        conn = FakeConn()
        with self.assertRaisesRegex(PlanError, r"^preflight pins under the locks: \['PIN_MISMATCH introduced'\]"):
            self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        self.assertEqual(len(calls), 2)
        self.assertTrue(any(x.startswith("LOCK TABLE") for x in conn.log))  # the re-check ran under the locks
        self.assertTrue(self._no_write(conn.log))
        self.assertEqual(conn.log[-1], "ROLLBACK")

    def test_audit_records_the_computed_pins_not_a_literal(self):
        live = {"synthetic": ["pins", 1]}
        W.read_pins = lambda cur: live
        conn = FakeConn()
        out = self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        want = {"result": "MATCH", "problems": [], "live_pins_sha256": sha(P.canonical_json(live))}
        self.assertEqual(out["preflight"]["pins"], want)
        self.assertNotEqual(want["live_pins_sha256"], sha(P.canonical_json({})))  # depends on what was read
        self.assertEqual(W.pins_audit_record({"x": 1}, ["PIN_MISMATCH z"]),
                         {"result": "MISMATCH", "problems": ["PIN_MISMATCH z"],
                          "live_pins_sha256": sha(P.canonical_json({"x": 1}))})

    # ---- review r3 P3-3: the second-line guards inside the apply transaction ----
    def test_overlap_recheck_under_the_locks_refuses(self):
        W.overlap_recheck = lambda cur, recheck: "f" * 64  # live result differs from the dispositioned one
        conn = FakeConn()
        with self.assertRaisesRegex(PlanError, "live overlap result differs"):
            self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        self.assertTrue(any(x.startswith("LOCK TABLE") for x in conn.log))
        self.assertTrue(self._no_write(conn.log))
        self.assertEqual(conn.log[-1], "ROLLBACK")

    def test_rehearsal_server_guard_is_repeated_inside_the_apply_transaction(self):
        mark = W.REHEARSAL_PERMISSION_MARK
        path, psha = write_permission(self.root / "rehearsal", dict(self.perm, response_id=f"{mark}:x", issuer=mark))
        kw = dict(permission_path=path, permission_sha256=psha, permission_root_override=str(self.root),
                  loader_git_sha=None, rehearsal=True, rehearsal_token="ab" * 32)
        conn = ProbeConn(hosted_from=99)  # control: both probes pass; the run reaches the approved-plan check
        with self.assertRaisesRegex(PlanError, "!= approved"):
            self._run(conn, "0" * 64, [self.pre], **kw)
        self.assertEqual(conn.state["probes"], 2)
        conn = ProbeConn(hosted_from=2)  # the server turns hosted between run()'s first probe and the transaction's
        with self.assertRaisesRegex(PlanError, "auth.users"):
            self._run(conn, "0" * 64, [self.pre], **kw)
        self.assertEqual(conn.state["probes"], 2)
        self.assertFalse([x for x in conn.log if "LOCK" in x or "pg_advisory_xact_lock" in x])
        self.assertTrue(self._no_write(conn.log))
        self.assertEqual(conn.log[-1], "ROLLBACK")


class ProbeConn(FakeConn):
    """FakeConn whose auth.users probe reports a hosted server from its n-th call on (counted per connection)."""

    def __init__(self, hosted_from: int):
        super().__init__()
        self.state = {"probes": 0, "hosted_from": hosted_from}

    def cursor(self):
        conn = self

        class Cur(FakeCur):
            def fetchone(self):
                if "to_regclass('auth.users')" in self.log[-1]:
                    conn.state["probes"] += 1
                    return (conn.state["probes"] >= conn.state["hosted_from"], True)
                return super().fetchone()
        return Cur(self.log)


class ReviewR3Guards(unittest.TestCase):
    """Review r3 P3-2 / P3-4 / P3-5: refs distinctness message, junction refusal by each line, audience list only."""

    def test_refs_must_be_distinct(self):
        fx = Fx()
        fx.plan(fx.permission())  # control: distinct refs
        for k, v in (("disposition_refs", {"S1": "SYN-SAME", "S2": "SYN-SAME"}),
                     ("adjudication_refs", {"RETAINED_BATCH_REUSE": "SYN-SAME", "RETAINED_DIRECT": "SYN-SAME"})):
            with self.subTest(k):
                fx = Fx()
                with self.assertRaisesRegex(PlanError, "must be distinct per scope / origin"):
                    fx.plan(fx.permission(**{k: v}))

    def test_audience_is_a_json_list_only(self):
        fx = Fx()
        fx.plan(fx.permission(audience=["matrix_admin", "admin"]))  # control: a list, any order
        for bad in ({"admin": True, "matrix_admin": True}, ["admin", "admin", "matrix_admin"], "admin", None):
            with self.subTest(bad=bad):
                fx = Fx()
                with self.assertRaisesRegex(PlanError, r"permission: audience must be exactly the list"):
                    fx.plan(fx.permission(audience=bad))
        fx = Fx()
        fx.inter["boundaries"]["audience"] = ["matrix_admin", "admin"]
        fx.plan()  # control
        fx.inter["boundaries"]["audience"] = {"admin": True, "matrix_admin": True}
        with self.assertRaisesRegex(PlanError, r"boundaries.audience must be exactly the list"):
            fx.plan()

    @unittest.skipUnless(os.name == "nt", "directory junctions are a Windows feature")
    def test_junction_refused_by_the_walk_and_by_realpath_alone(self):
        tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(os.path.realpath(tmp.name)) / "outputs"
        path, psha = write_permission(root, {"synthetic": True})
        link = root / "linked"
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(root / "answers")], capture_output=True)
        if r.returncode != 0:
            tmp.cleanup()
            self.skipTest("cannot create a junction here")
        try:
            self.assertEqual(W.load_permission_file(path, psha, root), pathlib.Path(path).read_bytes())  # control
            via = link / "PERMISSION.json"
            with self.assertRaisesRegex(PlanError, "linked is a link or reparse point"):
                W.load_permission_file(via, psha, root)  # first line: the component walk, before realpath
            saved = W._no_reparse_components
            W._no_reparse_components = lambda p: None
            try:  # second line alone: realpath sees the indirection
                with self.assertRaisesRegex(PlanError, "not canonical"):
                    W.load_permission_file(via, psha, root)
            finally:
                W._no_reparse_components = saved
        finally:
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)  # removes the junction only
            if not link.exists():
                tmp.cleanup()


AUTHORITY_KEYS = ("load_permission", "approval", "adjudication")


def _form(fx: Fx, form: str) -> None:
    """Station st1 uses form (a) or (c); the binding proposal then covers st2 and st3 only."""
    fx.inter["stations"][0]["location"] = (
        {"form": P.FORM_A, "coordinates": [-100.5, 45.5], "srid": 4326, "precision": "SYN-10M",
         "provenance_ref": "SYN-P", "coordinate_quality_tier": "high", "coordinate_source": "syn_survey"}
        if form == "a" else {"form": P.FORM_C, "disposition_ref": "SYN-D", "evidence_ref": "SYN-E"})
    fx.binding["station_keys"] = ["st2", "st3"]
    fx.binding["station_count"] = 2


NESTED = (  # (name, setup or None, getter of the nested object, refusal message)
    ("interchange.hold", None, lambda fx: fx.inter["hold"], r"interchange\.hold: must have exactly"),
    ("interchange.boundaries", None, lambda fx: fx.inter["boundaries"], r"interchange\.boundaries: must have exactly"),
    ("interchange.evidence", None, lambda fx: fx.inter["evidence"], r"interchange\.evidence: must have exactly"),
    ("interchange.source_document", None, lambda fx: fx.inter["source_document"],
     r"interchange\.source_document: must have exactly"),
    ("interchange.station", None, lambda fx: fx.inter["stations"][1], r"interchange\.station: must have exactly"),
    ("station location form (b)", None, lambda fx: fx.inter["stations"][1]["location"],
     r"INTAKE_LOCATION_UNRESOLVED.*MULTIPLE_RESOLUTIONS_OR_UNKNOWN_FIELDS"),
    ("station location form (a)", lambda fx: _form(fx, "a"), lambda fx: fx.inter["stations"][0]["location"],
     r"INTAKE_LOCATION_UNRESOLVED.*MULTIPLE_RESOLUTIONS_OR_UNKNOWN_FIELDS"),
    ("station location form (c)", lambda fx: _form(fx, "c"), lambda fx: fx.inter["stations"][0]["location"],
     r"INTAKE_LOCATION_UNRESOLVED.*MULTIPLE_RESOLUTIONS_OR_UNKNOWN_FIELDS"),
    ("interchange.event", None, lambda fx: fx.inter["events"][1], r"interchange\.event: must have exactly"),
    ("interchange.record", None, lambda fx: fx.inter["records"][1], r"interchange\.record: must have exactly"),
    ("record.source_position", None, lambda fx: fx.inter["records"][1]["source_position"],
     r"source_position may add only"),
    ("interchange.evidence_only entry", None, lambda fx: fx.inter["evidence_only"][0], r"evidence_only entries are"),
    ("overlap list.screen", None, lambda fx: fx.overlap["screen"], r"overlap list\.screen: must have exactly"),
    ("overlap list.entry", None, lambda fx: fx.overlap["entries"][0], r"overlap list\.entry: must have exactly"),
    ("overlap list.entry.live", None, lambda fx: fx.overlap["entries"][0]["live"],
     r"overlap list\.entry\.live: must have exactly"),
    ("binding.dra", None, lambda fx: fx.binding["dra"], r"location binding proposal\.dra: must have exactly"),
    ("binding.source_document", None, lambda fx: fx.binding["source_document"],
     r"location binding proposal\.source_document: must have exactly"),
    ("binding.location", None, lambda fx: fx.binding["location"],
     r"location binding proposal\.location: must have exactly"),
    ("manifest.staging_disposition", None, lambda fx: fx.man["staging_disposition"],
     r"manifest\.staging_disposition: must have exactly"),
    ("manifest.dra", None, lambda fx: fx.man["dra"], r"manifest\.dra: must have exactly"),
    ("manifest.overlap_recheck", None, lambda fx: fx.man["overlap_recheck"], r"overlap_recheck must be"),
    ("manifest.substance_map entry", None, lambda fx: fx.man["substance_map"]["T:SYN Metal A"],
     r"substance_map\[.*must be"),
    ("manifest.catalog_mapping", None, lambda fx: fx.man["catalog_mapping"],
     r"manifest\.catalog_mapping: must have exactly"),
    ("manifest.unit_rules entry", None, lambda fx: fx.man["unit_rules"][0], r"unit_rules\[0\]: must be exactly"),
    ("manifest.location_binding", None, lambda fx: fx.man["location_binding"], r"location_binding must be"),
)


class NestedExactKeys(unittest.TestCase):
    """Review G2 r4 P2-1: an authority-looking key at EVERY documented nested level of every candidate document refuses
    (the top levels are covered by test_candidate_files_carry_no_approval_state)."""

    def test_authority_key_refused_at_every_nested_level(self):
        for name, setup, get, msg in NESTED:
            fx = Fx()
            if setup:
                setup(fx)
            fx.plan()  # control: the documented shape plans
            for key in AUTHORITY_KEYS:
                with self.subTest(name=name, key=key):
                    fx = Fx()
                    if setup:
                        setup(fx)
                    get(fx)[key] = {"status": "APPROVED"}
                    with self.assertRaisesRegex(PlanError, msg):
                        fx.plan()

    def test_real_builder_shape_of_the_live_match_is_the_documented_one(self):
        self.assertEqual(set(Fx().overlap["entries"][0]["live"]), P.OVERLAP_LIVE_KEYS)
        fx = Fx()
        del fx.overlap["entries"][0]["live"]["measurements"]  # a missing documented key refuses too
        with self.assertRaisesRegex(PlanError, r"overlap list\.entry\.live: must have exactly"):
            fx.plan()


class FinalPinsAndMigrationLock(unittest.TestCase):
    """Review G2 r4 P2-3 (codex) + Leg1a P3-1: a FRESH pin read after the last lock is checked under the locks, a FINAL
    read after all data DML is checked before the audit row and COMMIT, the audit hashes the final read, and the
    migration applier's advisory key is try-locked before the table locks."""

    setUp = ApplyPath.setUp
    tearDown = ApplyPath.tearDown
    _run = ApplyPath._run
    _replay_snap = ApplyPath._replay_snap

    def _logging_pins(self, bad_read: "int | None" = None):
        reads, checked = [], []

        def read(cur):
            n = len(reads) + 1
            cur.execute(f"READ_PINS#{n}")
            obj = {"read": n, "synthetic": [n]}
            reads.append(obj)
            return obj

        def check(live):
            checked.append(live)
            return ["PIN_MISMATCH synthetic final"] if live.get("read") == bad_read else []
        W.read_pins, W.check_pins = read, check
        return reads, checked

    @staticmethod
    def _last(log, pred, before=None):
        idx = [i for i, x in enumerate(log[:before]) if pred(x)]
        return idx[-1] if idx else -1

    def test_reads_are_fresh_ordered_and_the_audit_hashes_the_final_read(self):
        reads, checked = self._logging_pins()
        conn = FakeConn()
        out = self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        log = conn.log
        self.assertEqual(len(reads), 3)
        self.assertEqual(len(checked), 3)
        for i in range(3):
            self.assertIs(checked[i], reads[i])  # each check uses its own, distinct read
        commit = log.index("COMMIT")
        last_lock = self._last(log, lambda x: x.startswith("LOCK TABLE") or "FOR UPDATE" in x, commit)
        last_dml = self._last(log, lambda x: x.startswith(("INSERT INTO matrix_map.samples",
                                                             "INSERT INTO matrix_map.sample_events",
                                                             "INSERT INTO matrix_map.measurements",
                                                             "INSERT INTO matrix_map.source_positions",
                                                             "UPDATE matrix_map.source_positions")), commit)
        content = self._last(log, lambda x: "matrix_map.dra_release_content_sha256" in x, commit)
        audit = self._last(log, lambda x: x.startswith("INSERT INTO matrix_map.service_role_audit"), commit)
        self.assertLess(log.index("READ_PINS#1"), last_lock)
        self.assertGreater(log.index("READ_PINS#2"), last_lock)  # under-lock check: read after the last lock
        self.assertTrue(0 <= last_dml < content < log.index("READ_PINS#3") < audit < commit)  # final check
        self.assertEqual(len([x for x in log if x.startswith("INSERT INTO matrix_map.service_role_audit")]), 1)
        pins = out["preflight"]["pins"]
        self.assertEqual(pins, {"result": "MATCH", "problems": [], "live_pins_sha256": sha(P.canonical_json(reads[2]))})
        self.assertNotEqual(pins["live_pins_sha256"], sha(P.canonical_json(reads[1])))
        self.assertEqual(out["preflight"]["pins_under_locks_sha256"], sha(P.canonical_json(reads[1])))

    def test_mismatch_only_on_the_final_read_refuses_without_commit(self):
        reads, _ = self._logging_pins(bad_read=3)
        conn = FakeConn()
        with self.assertRaisesRegex(PlanError, r"^preflight pins at the final check before COMMIT: "
                                               r"\['PIN_MISMATCH synthetic final'\]"):
            self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        log = conn.log
        self.assertEqual(len(reads), 3)
        self.assertNotIn("COMMIT", log)
        self.assertEqual(log[-1], "ROLLBACK")
        self.assertFalse([x for x in log if x.startswith("INSERT INTO matrix_map.service_role_audit")])
        first_dml = log.index(next(x for x in log if x.startswith("INSERT INTO matrix_map.source_positions")))
        self.assertGreater(log.index("READ_PINS#3"), first_dml)  # the final read came after the data writes
        reads, _ = self._logging_pins(bad_read=None)  # control: the same run with a matching final read commits
        conn = FakeConn()
        self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        self.assertIn("COMMIT", conn.log)

    def test_apply_plan_refuses_without_the_final_check(self):
        class Cur:
            def execute(self, *a, **k):
                raise AssertionError("no SQL may run")
        fx = Fx()
        p = fx.plan(fx.permission())
        self.assertEqual(p.write_refusals, [])
        with self.assertRaisesRegex(PlanError, "requires the final pin check"):
            W.apply_plan(Cur(), p, fx.man, "x", None, "y", {})

    def test_migration_lock_key_and_position(self):
        self.assertIn("pg_try_advisory_xact_lock(hashtextextended('retained-migration-apply:20261217120000', 0))",
                      W.MIGRATION_LOCK_SQL)  # the applier's APPLY_LOCK_SQL key (session lock in APPLY / ROLLBACK)
        self.assertIn("ERRCODE = '55P03'", W.MIGRATION_LOCK_SQL)
        self._logging_pins()
        conn = FakeConn()
        self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        log = conn.log
        mig = log.index(" ".join(W.MIGRATION_LOCK_SQL.split()))
        rc_lock = next(i for i, x in enumerate(log) if "pg_advisory_xact_lock(hashtextextended('matrix_map.release_control:" in x)
        first_table = next(i for i, x in enumerate(log) if x.startswith("LOCK TABLE"))
        self.assertTrue(log.index("READ_PINS#1") < mig < rc_lock < first_table)

    def test_migration_lock_held_refuses_before_any_table_lock(self):
        class LockNotAvailable(Exception):
            pgcode = "55P03"

        class Busy(FakeConn):
            def cursor(self):
                log = self.log

                class Cur(FakeCur):
                    def execute(self, sql, params=None):
                        super().execute(sql, params)
                        if "pg_try_advisory_xact_lock" in str(sql):
                            raise LockNotAvailable("applier holds the lock")
                return Cur(log)
        self._logging_pins()
        conn = Busy()
        with self.assertRaises(LockNotAvailable):
            self._run(conn, self.plan.sha256(), [self.pre, self._replay_snap()])
        log = conn.log
        self.assertFalse([x for x in log if x.startswith("LOCK TABLE") or "FOR UPDATE" in x
                          or "matrix_map.release_control:" in x])
        self.assertTrue(ApplyPath._no_write(log))
        self.assertEqual(log[-1], "ROLLBACK")


class ReviewG2R4Guards(unittest.TestCase):
    """Leg1a G2 r4 P3-2 / P3-3: a junctioned permission ROOT and a junction / symlink SIDECAR are refused by their own
    checks."""

    @unittest.skipUnless(os.name == "nt", "directory junctions are a Windows feature")
    def test_junctioned_root_with_the_file_named_by_its_target_path(self):
        tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(os.path.realpath(tmp.name))
        root = base / "outputs"
        path, psha = write_permission(root, {"synthetic": True})
        link = base / "rootlink"
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(root)], capture_output=True)
        if r.returncode != 0:
            tmp.cleanup()
            self.skipTest("cannot create a junction here")
        try:
            self.assertEqual(W.load_permission_file(path, psha, root), pathlib.Path(path).read_bytes())  # control
            with self.assertRaisesRegex(PlanError, "permission root is not canonical"):
                W.load_permission_file(path, psha, link)  # the file by its target path; the root is the junction
        finally:
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)  # removes the junction only
            if not link.exists():
                tmp.cleanup()

    @unittest.skipUnless(os.name == "nt", "directory junctions are a Windows feature")
    def test_sidecar_link_refused_by_the_walk(self):
        tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(os.path.realpath(tmp.name))
        root = base / "outputs"
        path, psha = write_permission(root, {"synthetic": True})
        side = pathlib.Path(path + ".sha256")
        self.assertEqual(W.load_permission_file(path, psha, root), pathlib.Path(path).read_bytes())  # control
        good = side.read_bytes()
        (base / "sidecar-target").mkdir()
        (base / "sidecar-file").write_bytes(good)
        os.remove(side)
        made = []
        try:
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(side), str(base / "sidecar-target")],
                               capture_output=True)
            if r.returncode != 0:
                self.skipTest("cannot create a junction here")
            made.append("junction")
            with self.assertRaisesRegex(PlanError, r"PERMISSION\.json\.sha256 is a link or reparse point"):
                W.load_permission_file(path, psha, root)
            subprocess.run(["cmd", "/c", "rmdir", str(side)], capture_output=True)  # removes the junction only
            self.assertFalse(os.path.lexists(side))
            made.pop()
            try:  # a file symlink to a VALID sidecar (needs the symlink privilege; skipped quietly otherwise)
                os.symlink(base / "sidecar-file", side)
                made.append("symlink")
            except OSError:
                pass
            if made:
                with self.assertRaisesRegex(PlanError, r"PERMISSION\.json\.sha256 is a link or reparse point"):
                    W.load_permission_file(path, psha, root)
        finally:
            if "junction" in made:
                subprocess.run(["cmd", "/c", "rmdir", str(side)], capture_output=True)
            if "symlink" in made:
                os.remove(side)  # removes the link only
            if not os.path.lexists(side):
                tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
