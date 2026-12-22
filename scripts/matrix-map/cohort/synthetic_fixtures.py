"""In-code synthetic fixtures for cohort_diag.py: both candidate dialects and the supported saved-evidence receipts.

Every value is invented. Nothing here is copied from a retained cell, a private output, an actual case file or the
existing retained test (which imports an executor). Every free-text field carries MARK, and the short invented keys
(stations, events, analytes, the DRA) are listed in PRIVATE_IDS, so the tests can
prove that no report, error or exception ever echoes a private value. Coordinates are invented round numbers.
"""
from __future__ import annotations

import copy
import hashlib
import json

MARK = "QZPRIVMARK"
NS = hashlib.sha256(b"invented synthetic source document").hexdigest()
LINE = hashlib.sha256(b"invented printed line").hexdigest()
DRA_ID = "00000000-0000-4000-8000-0000000000c1"
S8_CAVEAT = "Basis, method and fraction not established in retained S8 evidence."
R_CAVEAT = "Basis, method and fraction not established in retained evidence."
OP_S8 = f"OP-{MARK}-S8"
OP_R = f"OP-{MARK}-R"
# Invented identifier keys a report must never echo (checked alongside MARK on every output).
PRIVATE_IDS = ("ST-1", "ST-2", "ST-3", "EV-1", "EV-2", "EV-3", "AN-A", "AN-B", "AN-C", "\"st1\"", "\"st2\"",
               "\"ev1\"", "\"ev2\"", DRA_ID)
AS_OF = "2026-12-21T12:00:00Z"


def dump(obj) -> bytes:
    """Canonical JSON bytes plus LF (the retained manifest pin form; any stable form works for the others)."""
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def txt(label: str) -> str:
    return f"{label}-{MARK}"


# ---------------------------------------------------------------------------------------------------------------------
# S8 dialect: s8-held-staging-interchange/v1 + s8-load-manifest/v2 (+ optional correction, overlap recheck)
# ---------------------------------------------------------------------------------------------------------------------
def s8_station(key: str, *, state: str = "unlocated", disposition: bool = True) -> dict:
    loc: dict = {"state": state}
    if disposition:
        loc["unlocated_disposition"] = {"disposition_ref": txt("DISP"), "evidence_ref": txt("EVID")}
    if state == "located":
        loc.update(coordinates=[-100.0, 45.0], srid=4326, precision=txt("PREC"), provenance_ref=txt("PROV"))
    return {"station_key": key, "station_label": txt(f"label {key}"), "location": loc}


def s8_event(key: str, station: str, *, iso: "str | None" = "2001-02-03", depth: bool = True, sample: str = "") -> dict:
    ev = {"event_key": key, "station_key": station, "sample_label": txt(f"sample {sample or key}"),
          "lab_id": txt(f"lab {key}"), "printed_date": txt("printed date"), "iso_date": iso,
          "date_basis": "source" if iso else "range_only", "precision": "day"}
    if depth:
        ev.update(depth_top_printed="0.00", depth_bottom_printed="0.10", depth_unit="m",
                  depth_reference="below ground surface")
    return ev


def s8_record(occ: str, ev: str, role: str, number: "str | None", analyte: str, line: int, *, col: int = 1,
              origin: str = "S8_NEW", text: "str | None" = None, unit: "str | None" = "mg/kg") -> dict:
    original = {"POINT": "MEASUREMENT", "BOUND": "BOUND", "NOT_ANALYZED": "NOT_ANALYZED"}.get(role,
                                                                                             "UNINTERPRETED_TOKEN")
    r = {"occurrence_id": txt(occ), "event_key": ev, "analyte_id": analyte, "printed_analyte": txt(f"analyte {analyte}"),
         "role": role, "original_role": original, "origin": origin, "adjudication_ref": txt(f"ADJ {occ}"),
         "candidate_id": txt(f"cand {occ}"), "candidate_input": txt("candidate input"), "original_line_number": line,
         "original_line_sha256": LINE,
         "source_position": {"page": 1, "table": txt("table"), "row_index": line, "physical_column_index": col}}
    if role == "NOT_ANALYZED":
        r["printed_text"] = text or "NA"
        return r
    r.update(unit=unit, number=number, printed_text=text if text is not None else (
        ("<" if role == "BOUND" else "") + str(number)))
    if role == "BOUND":
        r["bound_kind"] = "LESS_THAN"
    if origin == "REUSED_S7":
        r.update(accepted_interpretation_input=txt("s7 interpretation"), derivative_line_sha256=LINE)
    return r


def s8_interchange(**over) -> dict:
    """A structurally valid S8 PRE: load_permission false (awaiting permission), two explicitly unlocated stations."""
    e = {
        "schema": "s8-held-staging-interchange/v1",
        "hold": {"consumer_hold": "CONSUMER_HOLD", "typed_export": "NONE", "normalization": "NOT_NORMALIZED",
                 "scientific_acceptance": "NOT_ASSESSED"},
        "boundaries": {"audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
                       "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD"},
        "approvals": {"extraction_fidelity_ref": txt("FID"), "staging_policy_ack_ref": txt("ACK"),
                      "load_permission": False, "b4": "NOT_ESTABLISHED",
                      "na_record_permission_ref": txt("NA-PERM"),
                      "printed_threshold_representation_ref": txt("PLT-PERM"),
                      "d1_destination_ref": txt("D1")},
        "source_document": {"sha256": NS, "label": txt("source")},
        "stations": [s8_station("ST-1"), s8_station("ST-2")],
        "events": [s8_event("EV-1", "ST-1"), s8_event("EV-2", "ST-2")],
        "records": [
            s8_record("R1", "EV-1", "POINT", "1.5", "AN-A", 1, col=1),
            s8_record("R2", "EV-1", "BOUND", "0.05", "AN-B", 2, col=2),
            s8_record("R3", "EV-2", "NOT_ANALYZED", None, "AN-A", 3, col=1),
            s8_record("R4", "EV-2", "POINT", "2.5", "AN-B", 4, col=2, origin="REUSED_S7"),
        ],
    }
    e.update(over)
    return e


def s8_manifest(inter_bytes: bytes, e: dict, **over) -> dict:
    ap = e.get("approvals") or {}
    measured = [r["occurrence_id"] for r in e.get("records", []) if isinstance(r, dict) and r.get("role") == "POINT"]
    smap = {"AN-A": "synthetic_a", "AN-B": "synthetic_b"}
    m = {
        "schema": "s8-load-manifest/v2", "operation_key": OP_S8, "export_sha256": sha(inter_bytes),
        "aquatic_response_sha256": "1" * 64, "loader_git_sha": "0" * 40, "catalog_mapping_ref": txt("CAT"),
        "overlap_disposition_ref": txt("OVL"), "overlap_candidate_list_sha256": "2" * 64,
        "staging_disposition": {"ref": txt("STAGE"), "audience": "admin_staging", "statistics_mode": "S3",
                                "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD"},
        "bound_semantics": {"detection_limit_established": False, "load_bounds_authorized": False, "ref": None},
        "dra": {"id": DRA_ID, "title": txt("title"), "citation": txt("citation"), "site_id": "7",
                "release_control_ref": txt("RC"), "consumer_hold_ref": txt("HOLD"), "release_caveat": S8_CAVEAT},
        "substance_map": smap,
        "occurrence_bindings": {o: {"catalog_mapping_ref": txt("CAT"), "decision_sha256": "9" * 64,
                                    "route_to_key": smap[next(r["analyte_id"] for r in e["records"]
                                                              if r.get("occurrence_id") == o)],
                                    "qualification": txt("routing only")}
                                for o in measured
                                if next(r["analyte_id"] for r in e["records"] if r.get("occurrence_id") == o) in smap},
        "overlap_fresh_snapshot_sha256": "3" * 64, "overlap_substantive_sha256": "4" * 64,
        "overlap_recheck_sha256": "5" * 64,
    }
    for k in ("d1_destination_ref", "na_record_permission_ref", "printed_threshold_representation_ref"):
        if ap.get(k) is not None:
            m[k] = ap[k]
    m.update(over)
    return m


def s8_pair(e: "dict | None" = None, **man_over) -> tuple:
    """(interchange bytes, manifest bytes) with the manifest pinning the interchange bytes."""
    e = s8_interchange() if e is None else e
    raw = dump(e)
    return raw, dump(s8_manifest(raw, e, **man_over))


def s8_location_case() -> tuple:
    """ST-1 has no location evidence; ST-2 is an evidence-backed unlocated station; ST-3 is bound by a hash-pinned
    approximate site-centroid correction. Returns (interchange, manifest, correction) bytes."""
    e = s8_interchange()
    e["stations"] = [s8_station("ST-1", disposition=False), s8_station("ST-2"),
                     s8_station("ST-3", disposition=False)]
    e["events"] = [s8_event("EV-1", "ST-1"), s8_event("EV-2", "ST-2"), s8_event("EV-3", "ST-3")]
    e["records"] = [s8_record("R1", "EV-1", "POINT", "1.5", "AN-A", 1), s8_record("R2", "EV-2", "POINT", "1.6", "AN-A", 2),
                    s8_record("R3", "EV-3", "POINT", "1.7", "AN-A", 3)]
    correction = {
        "schema": "aquatic-s8-location-evidence-correction-v1", "reference": txt("LOC-REF"),
        "verdict": "SUPPORTED_RETAINED_REGISTRY_SITE_CENTROID_BINDING",
        "dra": {"id": DRA_ID, "evidence_supported": True, "site_id": 7},
        "source_document": {"sha256": NS}, "station_count": 1,
        "station_bindings": [{"station_key": "ST-3", "event_key": "EV-3",
                              "station_label": e["stations"][2]["station_label"],
                              "sample_label": e["events"][2]["sample_label"], "coordinates": [-100.0, 45.0],
                              "geometry_wkt": "POINT(-100.0 45.0)", "coordinate_state": "located",
                              "coordinate_source": "bc_csr_centroid", "coordinate_quality_tier": "medium",
                              "srid": 4326, "location_kind": "APPROXIMATE_SITE_CENTROID", "source_site_id": 7,
                              "provenance_note": txt("approximate centroid note")}]}
    corr = dump(correction)
    raw = dump(e)
    man = dump(s8_manifest(raw, e, location_correction={"sha256": sha(corr), "ref": txt("LOC-REF")}))
    return raw, man, corr


def s8_overlap_recheck() -> bytes:
    """A hash-pinned overlap re-check file. Its query is never executed by the diagnostic."""
    return dump({"schema": "s8-overlap-recheck/v1", "query": "SELECT invented_overlap_screen", "params": {}})


# ---------------------------------------------------------------------------------------------------------------------
# Retained dialect: retained-held-staging-interchange/v2 + retained-load-manifest/v2 + overlap list (+ binding,
# permission)
# ---------------------------------------------------------------------------------------------------------------------
def r_station(key: str, form: str = "UNLOCATED_DISPOSITION") -> dict:
    if form == "AUTHENTICATED_COORDINATES":
        loc = {"form": form, "coordinates": [-101.0, 46.0], "srid": 4326, "precision": txt("PREC"),
               "provenance_ref": txt("PROV"), "coordinate_quality_tier": "high", "coordinate_source": txt("SRC")}
    elif form == "APPROVED_CENTROID_BINDING":
        loc = {"form": form, "binding_ref": txt("BIND")}
    elif form == "UNLOCATED_DISPOSITION":
        loc = {"form": form, "disposition_ref": txt("DISP"), "evidence_ref": txt("EVID")}
    else:
        loc = {"form": form}
    return {"station_key": key, "station_label": txt(f"label {key}"), "location": loc}


def r_event(key: str, station: str, *, iso: "str | None" = "2002-03-04", medium: "str | None" = "sediment",
            sample: str = "") -> dict:
    return {"event_key": key, "station_key": station, "sample_label": txt(f"sample {sample or key}"),
            "printed_date": txt("printed date"), "iso_date": iso, "date_basis": "source" if iso else "range_only",
            "precision": "day", "lab_id": None, "lab_certificate": txt("cert"), "sample_type": txt("grab"),
            "consultant": txt("consultant"), "medium_printed": medium, "depth_top_printed": None,
            "depth_bottom_printed": None, "depth_unit": None, "depth_reference": None}


def r_record(occ: str, ev: str, role: str, text: str, number: "str | None", analyte: str, row: int, *, col: int = 1,
             unit: "str | None" = "mg/kg", origin: str = "RETAINED_BATCH_REUSE", scope: str = "S1") -> dict:
    original = {"POINT": "MEASUREMENT", "BOUND": "BOUND", "UNINTERPRETED": "UNINTERPRETED_TOKEN"}.get(role,
                                                                                                     "NOT_ANALYZED")
    return {"occurrence_id": txt(occ), "event_key": ev, "role": role, "original_role": original, "origin": origin,
            "adjudication_ref": txt(f"ADJ {occ}"), "disposition_scope": scope, "analyte_id": analyte,
            "printed_analyte": txt(f"analyte {analyte}"), "candidate_id": txt(f"cand {occ}"),
            "candidate_input": txt("candidate input"), "printed_text": text, "unit": unit, "number": number,
            "bound_kind": "LESS_THAN" if role == "BOUND" else None, "original_line_number": row,
            "original_line_sha256": LINE,
            "source_position": {"page": 2, "table": txt("table"), "row_index": row, "physical_column_index": col}}


class Retained:
    """A structurally valid retained PRE (no permission file): an authenticated station and an explicitly unlocated
    station, printed sediment medium, all-null depth, a POINT, a BOUND, a dash token and one evidence-only line."""

    def __init__(self) -> None:
        self.inter = {
            "schema": "retained-held-staging-interchange/v2", "cohort_id": txt("cohort"),
            "hold": {"consumer_hold": "CONSUMER_HOLD", "typed_export": "NONE", "normalization": "NOT_NORMALIZED",
                     "scientific_acceptance": "NOT_ASSESSED"},
            "boundaries": {"audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
                           "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD"},
            "evidence": {"extraction_fidelity_ref": txt("FID"), "staging_policy_ack_ref": txt("ACK")},
            "source_document": {"sha256": NS, "registry_id": txt("registry")},
            "stations": [r_station("st1", "AUTHENTICATED_COORDINATES"), r_station("st2")],
            "events": [r_event("ev1", "st1"), r_event("ev2", "st2")],
            "records": [r_record("o1", "ev1", "POINT", "1.50", "1.50", "AN-A", 1, col=1),
                        r_record("o2", "ev1", "BOUND", "<0.20", "0.20", "AN-B", 2, col=2),
                        r_record("o3", "ev2", "UNINTERPRETED", "--", None, "AN-C", 3, col=3)],
            "evidence_only": [{"occurrence_id": txt("crit"), "role": "REFERENCE_CRITERION",
                               "original_line_sha256": LINE}],
            "denominator": None}
        self.man = {
            "schema": "retained-load-manifest/v2", "operation_key": OP_R, "export_sha256": "",
            "aquatic_evidence_sha256": "6" * 64, "overlap_candidate_list_sha256": "",
            "overlap_recheck": {"sha256": "7" * 64, "substantive_sha256": "8" * 64},
            "staging_disposition": {"audience": "admin_staging", "statistics_mode": "S3",
                                    "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD", "scopes": ["S1"]},
            "dra": {"id": DRA_ID, "title": txt("title"), "citation": txt("citation"), "site_id": 7,
                    "release_caveat": R_CAVEAT},
            "substance_map": {"AN-A": {"key": "synthetic_a", "catalog_mapping_ref": txt("CAT"), "match": "EXACT"},
                              "AN-B": {"key": "synthetic_b", "catalog_mapping_ref": txt("CAT"), "match": "EXACT"}},
            "catalog_mapping": {"ref": txt("CAT"), "table_sha256": "a" * 64},
            "deferred_analytes": {},
            "unit_rules": [{"analyte_id": None, "printed_unit": "mg/kg", "stored_unit": "mg/kg", "factor": "1",
                            "ref": txt("UNIT")}],
            "location_binding": None, "permission_root": txt("permission root")}
        self.overlap = {
            "schema": "retained-overlap-candidate-list/v2", "cohort_id": self.inter["cohort_id"],
            "source_document_sha256": NS,
            "screen": {"site_id": 7, "live_result_sha256": "8" * 64, "recheck_file_sha256": "7" * 64,
                       "label_rule": txt("label rule")},
            "entries": []}
        self.binding = None

    def with_binding(self, station_keys: list) -> "Retained":
        self.binding = {
            "schema": "retained-location-binding-proposal/v1", "reference": txt("BIND"),
            "dra": {"id": DRA_ID, "site_id": 7}, "source_document": {"sha256": NS, "registry_id": txt("registry")},
            "location": {"location_kind": "APPROXIMATE_SITE_CENTROID", "coordinate_source": "bc_csr_centroid",
                         "coordinate_quality_tier": "medium", "srid": 4326, "coordinates": [-102.0, 47.0],
                         "geometry_wkt": "POINT(-102.0 47.0)"},
            "provenance_note": txt("centroid note"), "provenance_refs": [txt("ref")],
            "station_keys": sorted(station_keys), "station_count": len(station_keys)}
        return self

    def hold(self, event_key: str) -> "Retained":
        ev = next(x for x in self.inter["events"] if x["event_key"] == event_key)
        self.overlap["entries"].append({"sample_label": ev["sample_label"], "iso_date": ev["iso_date"],
                                        "proposed_disposition": "PROPOSED_HOLD", "reason": txt("reason"),
                                        "live": {"dra_id": "00000000-0000-4000-8000-0000000000c2", "site_id": "7",
                                                 "bnrrm_doc_id": 1, "live_label": txt("live"), "measurements": 1}})
        return self

    def pack(self, *, fix_denominator: bool = True) -> dict:
        """Role -> bytes, with every pin computed from the bytes it pins."""
        inter = copy.deepcopy(self.inter)
        if fix_denominator:
            recs, evo = inter.get("records") or [], inter.get("evidence_only") or []
            inter["denominator"] = {"records": len(recs), "evidence_only": len(evo), "total": len(recs) + len(evo)}
        man = copy.deepcopy(self.man)
        ov = dump(self.overlap)
        out = {"overlap_list": ov}
        man["overlap_candidate_list_sha256"] = sha(ov)
        if self.binding is not None:
            bd = dump(self.binding)
            out["binding_proposal"] = bd
            man["location_binding"] = {"sha256": sha(bd), "ref": self.binding["reference"]}
        raw = dump(inter)
        man["export_sha256"] = sha(raw)
        out.update(interchange=raw, manifest=dump(man))
        return out

    def permission(self, packed: dict) -> bytes:
        """A permission naming the candidate's known pins; the candidate-plan pin is invented (no saved plan)."""
        man = json.loads(packed["manifest"])
        return dump({
            "schema": "aquatic-retained-load-permission-v1", "response_id": txt("resp"),
            "issued_at": "2026-12-01T00:00:00Z", "issuer": txt("issuer"), "cohort_id": self.inter["cohort_id"],
            "candidate": {"manifest_sha256": sha(dump(man)), "interchange_sha256": sha(packed["interchange"]),
                          "overlap_candidate_list_sha256": sha(packed["overlap_list"]),
                          "location_binding_proposal_sha256": sha(packed["binding_proposal"])
                          if "binding_proposal" in packed else None,
                          "candidate_plan_sha256": "b" * 64},
            "evidence_answers_sha256": None,
            "granted_scope": {"position_classes": ["MEASURED_EXACT_MAPPED"], "origins": ["RETAINED_BATCH_REUSE"],
                              "disposition_scopes": ["S1"]},
            "overlap_dispositions": [], "overlap_adjudication_ref": txt("ovl adj"), "location_binding": None,
            "unit_mapping_ack": {"ref": txt("ack"), "rules": [
                {"analyte_id": None, "printed_unit": "mg/kg", "stored_unit": "mg/kg", "field": "measurements.unit",
                 "raw_field": "measurements.raw_unit"}]},
            "audience": ["admin", "matrix_admin"], "statistics_mode": "S3",
            "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD", "grants": "NONE", "publication": "NONE",
            "release_control": {"release_control_ref": txt("rc"), "consumer_hold_ref": txt("hold")},
            "adjudication_refs": {"RETAINED_BATCH_REUSE": txt("adj")}, "disposition_refs": {"S1": txt("disp")}})


# ---------------------------------------------------------------------------------------------------------------------
# Saved-evidence receipts and the evidence index
# ---------------------------------------------------------------------------------------------------------------------
def s8_counting_interchange(n: int) -> bytes:
    """An S8 interchange holding n invented records (an evidence-total receipt)."""
    e = s8_interchange()
    e["records"] = [s8_record(f"N{i}", "EV-1", "NOT_ANALYZED", None, "AN-A", i + 1, col=1) for i in range(n)]
    return dump(e)


def s8_apply_receipt(interchange_sha256: str, *, operation_key: str = OP_S8, inserted: int = 1, deferred: int = 0,
                     readback: bool = True) -> bytes:
    """The shape the S8 loader prints after a committed apply (values invented)."""
    doc = {"mode": "apply", "interchange_sha256": interchange_sha256, "operation_key": operation_key,
           "manifest_sha256": "c" * 64, "plan_sha256": "d" * 64,
           "counts": {"positions_insert": inserted, "positions_matched": 0, "positions_update": 0,
                      "deferred": deferred, "measurements_insert": inserted}}
    if readback:
        doc["readback"] = {"ok": True, "replay_counts": {"positions_matched": inserted, "positions_insert": 0,
                                                          "positions_update": 0}}
    return dump(doc)


def dry_run_receipt() -> bytes:
    """The shape the S8 loader prints after a dry run: it carries no input identity."""
    return dump({"mode": "dry-run", "plan_sha256": "e" * 64, "counts": {"positions_insert": 3},
                 "preflight": {"n1_pin_check": "MATCH"}})


def intake_result(interchange_sha256: str, status: str = "PASS", manifest_sha256: "str | None" = "c" * 64) -> bytes:
    return dump({"schema": "s8-intake-contract-result/v1", "check_version": "s8-intake-check/7", "status": status,
                 "interchange_sha256": interchange_sha256, "manifest_sha256": manifest_sha256,
                 "location_correction_sha256": None, "reasons": [], "details": [],
                 "stations": [{"station_key": "ST-1", "events": ["EV-1"], "claims": ["UNLOCATED_DISPOSITION"],
                               "disposition_ref": txt("DISP"), "evidence_ref": txt("EVID"),
                               "resolution": "UNLOCATED_DISPOSITION", "reasons": []}],
                 "unresolved": [],
                 "counts": {"stations": 1, "unresolved": 0, "AUTHENTICATED_COORDINATES": 0,
                            "APPROVED_CENTROID_BINDING": 0, "UNLOCATED_DISPOSITION": 1}})


def attributed_note(label: str) -> bytes:
    """A file in no supported receipt dialect (it can only be attributed)."""
    return dump({"schema": "invented-note/v1", "note": txt(label)})


def index_entry(role: str, path: str, data: bytes, *, target: dict, scope: str, observed_at: str = "2026-12-21T06:00:00Z",
                dialect: "str | None" = None, stage: "str | None" = None, counts: "dict | None" = None,
                **extra) -> dict:
    claim = {"stage": stage, "counts": counts or {}}
    claim.update(extra)  # e.g. an attributed medium claim
    return {"role": role, "target": target, "scope": scope, "path": path, "expected_sha256": sha(data),
            "observed_at": observed_at, "claim": claim, "receipt_dialect": dialect}


def evidence_index(target: dict, scope: str, entries: list) -> bytes:
    return dump({"schema": "cohort-evidence-index/v1", "target": target, "scope": scope, "entries": entries})
