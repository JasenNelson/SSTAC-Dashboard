"""Pure planning for the RETAINED-cohort Aquatic loader (generalized sibling of ../s8/s8_load_plan.py). No database.

Why a sibling: the S8 planner and loader stay byte-identical (their reviewed pins and code identity). This module
loads ../s8/s8_load_plan.py READ-ONLY by explicit file path under a private module name (never sys.path, never a
preloaded sys.modules entry) and reuses every helper that is identical for a retained cohort; only the S8-specific
rules are copied here and adapted.

Authority split (review r1 P2-1): the L2 CANDIDATE carries no approval state at all; it is frozen once and its hashes
are what Aquatic names. Every gate comes from ONE Aquatic-issued permission file (schema
aquatic-retained-load-permission-v1, documented in PERMISSION_SCHEMA.md) that pins the frozen candidate hashes. The
planned rows are the intersection of the candidate and the granted scope; every ref written to the database comes from
the permission file.

Candidate inputs (all hash-bound into the plan; exact key sets at the top level AND on every documented nested object
-- hold, boundaries, evidence, source_document, station, location form, event, record, source position, evidence-only
entry, denominator, overlap screen / entry / live match, binding dra / source_document / location, every manifest
sub-object -- so no approval field can be added anywhere):
  1. interchange  "retained-held-staging-interchange/v2": hold/boundaries, cohort_id, evidence refs (citations of
     existing Aquatic acceptances), source_document, stations (exactly one location form each), events, records
     (POINT | BOUND | UNINTERPRETED), evidence_only roles, denominator.
  2. manifest     "retained-load-manifest/v2": candidate pins, staging terms, DRA identity, catalog mapping, deferred
     analytes, unit rules, location-binding proposal pin, overlap re-check pin, permission_root (where Aquatic issues
     permission files; kept out of committed code).
  3. overlap list "retained-overlap-candidate-list/v2" (MANDATORY, label-aware): live candidates with L2 PROPOSED
     dispositions (PROPOSED_HOLD | NOT_A_CANDIDATE) only.
  4. binding proposal "retained-location-binding-proposal/v1" (form (b) only): a proposal, no approval.
  5. snapshot     live facts (retained_aquatic_load.read_snapshot, or a recorded read-only snapshot).
Authority input: 6. permission "aquatic-retained-load-permission-v1" (optional for a dry run; required to write).

The candidate plan (grant classes MEASURED_EXACT_MAPPED, PRINTED_LESS_THAN (Q4), PRINTED_UNINTERPRETED_DASH (Q2),
PRINTED_UNINTERPRETED_UNPARSED_LESS_THAN (Q3), PRINTED_UNINTERPRETED_NO_PRINTED_UNIT (Q8 part 1: any uninterpreted
token printed without a unit, kept out of Q2/Q3 so that no grant stores it implicitly); refs symbolic 'PERMISSION:...')
is computed against the live state with
this cohort's own rows cleared, so its SHA256 is replay-stable; the permission must pin it exactly.

Other rules: depth optional (all null or full mbgs); lab_id optional; per-record origin RETAINED_BATCH_REUSE |
RETAINED_DIRECT; row-axis analyte ids 'row:<physical_row_index>' (row_index must equal physical_row_index); the C2 kind
PRINTED_UNINTERPRETED; micro-sign ug/g compares as mg/kg in the overlap screen and measurements.unit comes from the
hash-bound unit rules (factor exactly 1; raw_unit / printed_unit verbatim); label-aware overlap completeness
(whitespace- and case-insensitive); located-visible cap against the samples RPC cap; location forms (a)/(b)/(c).
Never: substance creation, a measured value for a censored or uninterpreted token, a not-analyzed claim, merging
events by label alone, a public DRA, a grant.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import pathlib
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

S8_PLANNER_PATH = pathlib.Path(__file__).resolve().parent.parent / "s8" / "s8_load_plan.py"
_S8_MODULE_NAME = "_retained_s8_planner"


def _load_s8_planner(path: "pathlib.Path | str"):
    """Load scripts/matrix-map/s8/s8_load_plan.py by explicit file path (never via sys.path or sys.modules)."""
    resolved = pathlib.Path(path).resolve()
    if (resolved != S8_PLANNER_PATH.resolve() or resolved.parts[-3:] != ("matrix-map", "s8", "s8_load_plan.py")
            or not resolved.is_file()):
        raise ImportError(f"refusing planner {resolved}: only {S8_PLANNER_PATH} may be loaded")
    spec = importlib.util.spec_from_file_location(_S8_MODULE_NAME, resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load planner from {resolved}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_S8_MODULE_NAME] = mod  # dataclasses resolve their defining module by name
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(_S8_MODULE_NAME, None)
        raise
    if pathlib.Path(mod.__file__).resolve() != resolved:
        raise ImportError("planner resolved to an unexpected file")
    return mod


_s8 = _load_s8_planner(S8_PLANNER_PATH)

# Reused unchanged from the S8 planner (identical semantics for a retained cohort).
PlanError = _s8.PlanError
HEX64 = _s8.HEX64
UUID_RE = _s8.UUID_RE
HOLD_FLAGS = _s8.HOLD_FLAGS
MEMBER_HIDDEN_DENIED = _s8.MEMBER_HIDDEN_DENIED
CLASSIFICATION = _s8.CLASSIFICATION
CAP = _s8.CAP
canonical_json = _s8.canonical_json
sha256_bytes = _s8.sha256_bytes
loads_strict = _s8.loads_strict
source_table_id = _s8.source_table_id
printed_threshold = _s8.printed_threshold
_refuse_placeholders = _s8._refuse_placeholders
_req = _s8._req
_decimal = _s8._decimal
_is_calendar_date = _s8._is_calendar_date
_is_int = _s8._is_int
_finite_float = _s8._finite_float
_same = _s8._same
_num_text = _s8._num_text
_short = _s8._short
_norm_label = _s8._norm_label

SCHEMA = "retained-held-staging-interchange/v2"
MANIFEST_SCHEMA = "retained-load-manifest/v2"
OVERLAP_LIST_SCHEMA = "retained-overlap-candidate-list/v2"
BINDING_PROPOSAL_SCHEMA = "retained-location-binding-proposal/v1"
PERMISSION_SCHEMA = "aquatic-retained-load-permission-v1"
ORIGINS = ("RETAINED_BATCH_REUSE", "RETAINED_DIRECT")  # C1
ROLES = ("POINT", "BOUND", "UNINTERPRETED")
ORIGINAL_ROLE = {"POINT": "MEASUREMENT", "BOUND": "BOUND", "UNINTERPRETED": "UNINTERPRETED_TOKEN"}
KINDS = ("MEASURED", "PRINTED_LESS_THAN", "PRINTED_UNINTERPRETED")  # kinds this loader writes (C2)
UNINTERPRETED_UI_LABEL = "Printed token, meaning not established"  # C2 UI label (never "not analyzed")
# Separately grantable position classes (Aquatic questions in brackets).
CLASS_MEASURED = "MEASURED_EXACT_MAPPED"                       # scope A
CLASS_PLT = "PRINTED_LESS_THAN"                                # Q4
CLASS_DASH = "PRINTED_UNINTERPRETED_DASH"                      # Q2 ('--', '-', any token not starting with '<')
CLASS_UNPARSED_LT = "PRINTED_UNINTERPRETED_UNPARSED_LESS_THAN"  # Q3 ('<' with no parseable threshold)
CLASS_NO_UNIT = "PRINTED_UNINTERPRETED_NO_PRINTED_UNIT"        # Q8 part 1 (a token printed without a unit)
GRANT_CLASSES = (CLASS_MEASURED, CLASS_PLT, CLASS_DASH, CLASS_UNPARSED_LT, CLASS_NO_UNIT)
DEFERRED = "DEFERRED"
HELD = "OVERLAP_HELD"
EVIDENCE_ONLY_ROLES = ("REFERENCE_CRITERION", "QAQC_COMPARISON", "AUTHOR_ASSESSMENT")
BASIS_NOTE = ("basis: not established in retained evidence; method: not established in retained evidence; "
              "fraction: not established in retained evidence")
POSITION_NOTE = {
    "MEASURED": BASIS_NOTE,
    "PRINTED_LESS_THAN": "printed less-than threshold: detection-limit meaning not established; " + BASIS_NOTE,
    "PRINTED_UNINTERPRETED": (UNINTERPRETED_UI_LABEL + " (verbatim printed text; no threshold, no measurement; "
                              "not a not-analyzed claim); " + BASIS_NOTE),
}
POSITION_LINEAGE = ("source_event_key", "source_table_id", "source_table_label", "source_analyte_id",
                    "printed_analyte", "printed_text", "printed_unit", "source_position", "original_line_sha256")
# Deferral reasons (a deferred record writes nothing and stays counted).
NO_SOURCE_BACKED_EXACT_DATE = "NO_SOURCE_BACKED_EXACT_DATE"
PRINTED_UNIT_ABSENT = "PRINTED_UNIT_ABSENT"
# Write-time refusals: reported by a dry run, refused by apply.
PERMISSION_ABSENT = "PERMISSION_ABSENT"
SCHEMA_GENERALIZATION_ABSENT = "SCHEMA_GENERALIZATION_ABSENT"
MEMBER_HIDDEN_SUPPRESSION_ABSENT = "MEMBER_HIDDEN_SUPPRESSION_ABSENT"
# Location forms (intake contract section 3, generalized to this schema).
FORM_A = "AUTHENTICATED_COORDINATES"
FORM_B = "APPROVED_CENTROID_BINDING"
FORM_C = "UNLOCATED_DISPOSITION"
FORM_KEYS = {
    FORM_A: {"form", "coordinates", "srid", "precision", "provenance_ref", "coordinate_quality_tier",
             "coordinate_source"},
    FORM_B: {"form", "binding_ref"},
    FORM_C: {"form", "disposition_ref", "evidence_ref"},
}
CENTROID_PRECISION = {"location_kind": "APPROXIMATE_SITE_CENTROID", "coordinate_source": "bc_csr_centroid",
                      "coordinate_quality_tier": "medium"}
PROPOSED_DISPOSITIONS = ("PROPOSED_HOLD", "NOT_A_CANDIDATE")
POSITION_BASE_KEYS = ("page", "table", "row_index", "physical_column_index")
# Symbolic refs in the candidate plan; the permission supplies the real ones.
SYMBOLIC = "PERMISSION:"
# Mass-fraction units normalized to mg/kg for the overlap screen only. The S8 map plus the micro-sign spelling of
# ug/g (U+00B5), factor 1. Stored values are never converted; stored unit labels come from manifest.unit_rules.
MICRO_SIGN_UG_PER_G = chr(0x00B5) + "g/g"
UNIT_TO_MG_PER_KG = {**_s8.UNIT_TO_MG_PER_KG, MICRO_SIGN_UG_PER_G: Decimal("1")}

INTERCHANGE_KEYS = {"schema", "cohort_id", "hold", "boundaries", "evidence", "source_document", "stations", "events",
                    "records", "evidence_only", "denominator"}
MANIFEST_KEYS = {"schema", "operation_key", "export_sha256", "aquatic_evidence_sha256", "overlap_candidate_list_sha256",
                 "overlap_recheck", "staging_disposition", "dra", "substance_map", "catalog_mapping",
                 "deferred_analytes", "unit_rules", "location_binding", "permission_root"}
OVERLAP_KEYS = {"schema", "cohort_id", "source_document_sha256", "screen", "entries"}
BINDING_KEYS = {"schema", "reference", "dra", "source_document", "location", "provenance_note", "provenance_refs",
                "station_keys", "station_count"}
PERMISSION_KEYS = {"schema", "response_id", "issued_at", "issuer", "cohort_id", "candidate", "evidence_answers_sha256",
                   "granted_scope", "overlap_dispositions", "overlap_adjudication_ref", "location_binding",
                   "unit_mapping_ack", "audience", "statistics_mode", "member_hidden_metadata", "grants", "publication",
                   "release_control", "adjudication_refs", "disposition_refs"}
# Review G2 r4 P2-1: every documented NESTED object of every candidate document has an exact key set too, so no
# approval / adjudication / permission field can ride inside a nested object (the location forms use FORM_KEYS and
# source positions validate_position; evidence_only entries, manifest sub-objects and the denominator were exact already).
HOLD_KEYS = set(HOLD_FLAGS)
BOUNDARY_KEYS = {"audience", "statistics_mode", "member_hidden_metadata"}
SOURCE_DOCUMENT_KEYS = {"sha256", "registry_id"}
STATION_KEYS = {"station_key", "station_label", "location"}
EVENT_KEYS = {"event_key", "station_key", "sample_label", "printed_date", "iso_date", "date_basis", "precision", "lab_id",
              "lab_certificate", "sample_type", "consultant", "medium_printed", "depth_top_printed",
              "depth_bottom_printed", "depth_unit", "depth_reference"}
RECORD_KEYS = {"occurrence_id", "event_key", "role", "original_role", "origin", "adjudication_ref", "disposition_scope",
               "analyte_id", "printed_analyte", "candidate_id", "candidate_input", "printed_text", "unit", "number",
               "bound_kind", "original_line_number", "original_line_sha256", "source_position"}
OVERLAP_SCREEN_KEYS = {"site_id", "live_result_sha256", "recheck_file_sha256", "label_rule"}
OVERLAP_ENTRY_KEYS = {"sample_label", "iso_date", "proposed_disposition", "reason", "live"}
OVERLAP_LIVE_KEYS = {"dra_id", "site_id", "bnrrm_doc_id", "live_label", "measurements"}
BINDING_DRA_KEYS = {"id", "site_id"}
BINDING_LOCATION_KEYS = {"location_kind", "coordinate_source", "coordinate_quality_tier", "srid", "coordinates",
                         "geometry_wkt"}
CATALOG_MAPPING_KEYS = {"ref", "table_sha256"}
PERMISSION_CANDIDATE_KEYS = ("manifest_sha256", "interchange_sha256", "overlap_candidate_list_sha256",
                             "location_binding_proposal_sha256", "candidate_plan_sha256")


def manifest_sha256(m: dict) -> str:
    """The manifest pin: sha256 of its canonical JSON plus one LF, i.e. the sha256 of the manifest FILE as frozen
    (the loader refuses a manifest file that is not in exactly this canonical form)."""
    return sha256_bytes(canonical_json(m) + b"\n")


def normalized_quantity(unit: Any, number: Any) -> tuple[str, Decimal]:
    u = str(unit or "").strip().lower().replace(" ", "")
    n = Decimal(str(number))
    factor = UNIT_TO_MG_PER_KG.get(u)
    if factor is None:
        return (f"raw:{u}", n)
    return ("mg/kg", (n * factor).normalize())


def _nonblank(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _opt_text(obj: dict, key: str, ctx: str) -> "str | None":
    v = obj.get(key)
    if v is None:
        return None
    if not _nonblank(v):
        raise PlanError(f"{ctx}: {key} must be a non-blank string or null")
    return v


def _exact_keys(obj: Any, keys: set, ctx: str) -> None:
    if not isinstance(obj, dict) or set(obj) != keys:
        extra = sorted(set(obj) - keys) if isinstance(obj, dict) else []
        missing = sorted(keys - set(obj)) if isinstance(obj, dict) else sorted(keys)
        raise PlanError(f"{ctx}: must have exactly the documented keys (extra {extra[:5]}, missing {missing[:5]})")


def _hex(v: Any) -> bool:
    return isinstance(v, str) and bool(HEX64.match(v))


# ------------------------------------------------------------------------------------------
# Source positions and analyte ids (C3)
# ------------------------------------------------------------------------------------------
def source_analyte_id(pos: dict) -> str:
    if pos.get("analyte_axis") == "row":
        return f"row:{pos['physical_row_index']}"
    return f"s8:col:{pos['physical_column_index']}"


def validate_position(pos: Any, ctx: str) -> None:
    if not isinstance(pos, dict):
        raise PlanError(f"{ctx}: source_position must be an object")
    for f in POSITION_BASE_KEYS:
        if f not in pos or pos[f] is None:
            raise PlanError(f"{ctx}: source_position.{f} is required")
    if not _nonblank(pos["table"]):
        raise PlanError(f"{ctx}: source_position.table must be a non-blank string")
    if not _is_int(pos["page"]) or pos["page"] < 1:
        raise PlanError(f"{ctx}: source_position.page must be an integer >= 1")
    for f in ("row_index", "physical_column_index"):
        if not _is_int(pos[f]) or pos[f] < 0:
            raise PlanError(f"{ctx}: source_position.{f} must be an integer >= 0")
    extra = set(pos) - set(POSITION_BASE_KEYS)
    if not extra:
        return  # column axis: the S8 shape exactly
    if extra != {"analyte_axis", "physical_row_index"} or pos["analyte_axis"] != "row":
        raise PlanError(f"{ctx}: source_position may add only analyte_axis 'row' with physical_row_index "
                        "(column axis omits analyte_axis)")
    if not _is_int(pos["physical_row_index"]) or pos["physical_row_index"] < 0:
        raise PlanError(f"{ctx}: source_position.physical_row_index must be an integer >= 0")
    if pos["row_index"] != pos["physical_row_index"]:  # review r1 P3-2: one cell identity per physical row
        raise PlanError(f"{ctx}: on the row axis row_index must equal physical_row_index")


def _check_cell_and_labels(ns: str, r: dict, cells: dict, table_ids: dict, page_labels: dict,
                           analyte_labels: dict, ctx: str) -> None:
    """S8 cell/label rules generalized to the analyte axis: one occurrence per cell, one label per table id,
    no two labels on one page differing only by case or whitespace, one printed analyte label per source analyte
    (column or row)."""
    pos = r["source_position"]
    page, label, row, col = pos["page"], pos["table"], pos["row_index"], pos["physical_column_index"]
    occ = r["occurrence_id"]
    cell = (page, label, row, col)
    if cells.get(cell, occ) != occ:
        raise PlanError(f"{ctx}: source cell page {page} row {row} column {col} already holds another occurrence")
    cells[cell] = occ
    tid = source_table_id(ns, page, label)
    if table_ids.get(tid, label) != label:
        raise PlanError(f"{ctx}: two different table labels map to source_table_id {tid}")
    table_ids[tid] = label
    norm = (page, _norm_label(label))
    if page_labels.get(norm, label) != label:
        raise PlanError(f"{ctx}: table labels on page {page} differ only by case or whitespace")
    page_labels[norm] = label
    key = (tid, source_analyte_id(pos))
    if analyte_labels.get(key, r["printed_analyte"]) != r["printed_analyte"]:
        raise PlanError(f"{ctx}: source analyte {key[1]} of table {tid} carries two printed labels "
                        "(one printed label per analyte column or row)")
    analyte_labels[key] = r["printed_analyte"]


# ------------------------------------------------------------------------------------------
# Location forms
# ------------------------------------------------------------------------------------------
def station_location_problems(loc: Any) -> list[str]:
    """[] when the station resolves to exactly one well-formed form, else the reasons (intake contract codes)."""
    if not isinstance(loc, dict) or loc.get("form") not in FORM_KEYS:
        return ["NO_LOCATION_RESOLUTION"]
    form = loc["form"]
    if set(loc) != FORM_KEYS[form]:
        return ["MULTIPLE_RESOLUTIONS_OR_UNKNOWN_FIELDS"]
    out = []
    if form == FORM_A:
        c = loc.get("coordinates")
        if (not isinstance(c, list) or len(c) != 2 or not all(_finite_float(x) for x in c)
                or not (-180 <= c[0] <= 180 and -90 <= c[1] <= 90)):
            out.append("COORDINATES_INVALID")
        if not _is_int(loc.get("srid")) or loc["srid"] != 4326:
            out.append("SRID_INVALID")
        if not _nonblank(loc.get("precision")):
            out.append("PRECISION_MISSING")
        if not _nonblank(loc.get("provenance_ref")):
            out.append("PROVENANCE_REF_MISSING")
        if loc.get("coordinate_quality_tier") not in ("high", "medium", "low"):
            out.append("QUALITY_TIER_INVALID")
        if not _nonblank(loc.get("coordinate_source")):
            out.append("COORDINATE_SOURCE_MISSING")
    elif form == FORM_B:
        if not _nonblank(loc.get("binding_ref")):
            out.append("BINDING_REF_MISSING")
    else:
        if not _nonblank(loc.get("disposition_ref")):
            out.append("DISPOSITION_REF_MISSING")
        if not _nonblank(loc.get("evidence_ref")):
            out.append("EVIDENCE_REF_MISSING")
    return out


def location_binding_proposal(export: dict, manifest: dict, raw: "bytes | None") -> dict:
    """Validate the hash-pinned form (b) binding PROPOSAL (no approval inside). Returns
    {"ref", "sha256", "stations": {station_key: located}}; the approval comes only from the permission."""
    form_b = sorted(s["station_key"] for s in export["stations"] if s["location"]["form"] == FORM_B)
    pin = manifest.get("location_binding")
    if pin is None:
        if raw is not None:
            raise PlanError("a location binding proposal was given but the manifest does not pin one")
        if form_b:
            raise PlanError(f"stations use {FORM_B} but the manifest pins no location binding proposal: {form_b[:5]}")
        return {"ref": None, "sha256": None, "stations": {}}
    if raw is None:
        raise PlanError("the manifest pins a location binding proposal: its file is required")
    if sha256_bytes(raw) != pin["sha256"]:
        raise PlanError("location binding proposal does not match manifest.location_binding.sha256")
    doc = loads_strict(raw)
    _exact_keys(doc, BINDING_KEYS, "location binding proposal")
    if doc["schema"] != BINDING_PROPOSAL_SCHEMA or doc["reference"] != pin["ref"]:
        raise PlanError("location binding proposal: schema / reference is not the pinned proposal")
    _refuse_placeholders(doc, "location_binding")
    _exact_keys(doc["dra"], BINDING_DRA_KEYS, "location binding proposal.dra")
    _exact_keys(doc["source_document"], SOURCE_DOCUMENT_KEYS, "location binding proposal.source_document")
    _exact_keys(doc["location"], BINDING_LOCATION_KEYS, "location binding proposal.location")
    dra = doc["dra"]
    site = dra.get("site_id")
    if dra.get("id") != manifest["dra"]["id"] or not _is_int(site) or site < 1 or site != manifest["dra"]["site_id"]:
        raise PlanError("location binding proposal: dra.id / site_id does not match the manifest DRA")
    src = doc["source_document"]
    if (src.get("sha256") != export["source_document"]["sha256"]
            or src.get("registry_id") != export["source_document"]["registry_id"]):
        raise PlanError("location binding proposal: source_document does not match the interchange")
    loc = doc["location"]
    if any(loc.get(k) != v for k, v in CENTROID_PRECISION.items()) or loc.get("srid") != 4326:
        raise PlanError("location binding proposal: not an APPROXIMATE_SITE_CENTROID, bc_csr_centroid, medium, "
                        "SRID 4326 binding")
    c = loc.get("coordinates")
    if (not isinstance(c, list) or len(c) != 2 or not all(_finite_float(x) for x in c)
            or not (-180 <= c[0] <= 180 and -90 <= c[1] <= 90) or loc.get("geometry_wkt") != f"POINT({c[0]!r} {c[1]!r})"):
        raise PlanError("location binding proposal: coordinates / geometry_wkt are not one finite longitude-latitude point")
    if not _nonblank(doc.get("provenance_note")):
        raise PlanError("location binding proposal: provenance_note must be a non-blank string")
    refs = doc.get("provenance_refs")
    if not isinstance(refs, list) or not refs or not all(_nonblank(x) for x in refs):
        raise PlanError("location binding proposal: provenance_refs must be a non-empty list of non-blank strings")
    keys = doc.get("station_keys")
    if (not isinstance(keys, list) or not all(_nonblank(k) for k in keys) or len(set(keys)) != len(keys)
            or doc.get("station_count") != len(keys)):
        raise PlanError("location binding proposal: station_keys must be unique non-blank strings counted by "
                        "station_count")
    if sorted(keys) != form_b:
        raise PlanError("location binding proposal: station_keys must equal exactly the interchange stations that use "
                        f"{FORM_B} (missing {sorted(set(form_b) - set(keys))[:5]}, extra {sorted(set(keys) - set(form_b))[:5]})")
    for s in export["stations"]:
        if s["location"]["form"] == FORM_B and s["location"]["binding_ref"] != pin["ref"]:
            raise PlanError(f"station {_short(s['station_key'])}: binding_ref is not the pinned proposal reference")
    located = {"coordinate_state": "located", "coordinate_source": "bc_csr_centroid", "coordinate_quality_tier": "medium",
               "source_site_id": site, "longitude": c[0], "latitude": c[1], "notes": doc["provenance_note"]}
    return {"ref": pin["ref"], "sha256": pin["sha256"], "stations": {k: dict(located) for k in keys}}


# ------------------------------------------------------------------------------------------
# Validation of the candidate
# ------------------------------------------------------------------------------------------
def validate_unit_rules(rules: Any) -> None:
    """manifest.unit_rules: how a MEASURED row's printed unit becomes measurements.unit (raw_unit keeps the printed text
    verbatim; source positions keep printed_unit verbatim). Factor is always exactly 1: the value is never changed. A
    generic rule (analyte_id null) may only name a mass-fraction unit whose factor to mg/kg is 1 and store 'mg/kg'; any
    other unit (e.g. the pH '--') needs an analyte-specific rule."""
    if not isinstance(rules, list):
        raise PlanError("manifest: unit_rules must be a list of {analyte_id, printed_unit, stored_unit, factor, ref}")
    seen: set = set()
    for i, u in enumerate(rules):
        ctx = f"manifest.unit_rules[{i}]"
        if not isinstance(u, dict) or set(u) != {"analyte_id", "printed_unit", "stored_unit", "factor", "ref"}:
            raise PlanError(f"{ctx}: must be exactly {{analyte_id, printed_unit, stored_unit, factor, ref}}")
        if u["analyte_id"] is not None and not _nonblank(u["analyte_id"]):
            raise PlanError(f"{ctx}: analyte_id must be a non-blank string or null")
        for f in ("printed_unit", "stored_unit", "ref"):
            if not _nonblank(u[f]):
                raise PlanError(f"{ctx}: {f} must be a non-blank string")
        if u["factor"] != "1":
            raise PlanError(f"{ctx}: factor must be exactly \"1\" (a stored value is never converted)")
        if u["analyte_id"] is None:
            norm = normalized_quantity(u["printed_unit"], "1")
            if norm != ("mg/kg", Decimal("1")) or u["stored_unit"] != "mg/kg":
                raise PlanError(f"{ctx}: a generic rule may only store 'mg/kg' for a mass-fraction unit with factor 1 "
                                f"(printed {_short(u['printed_unit'])}); use an analyte-specific rule")
        key = (u["analyte_id"], u["printed_unit"])
        if key in seen:
            raise PlanError(f"{ctx}: duplicate rule for analyte {_short(str(u['analyte_id']))} / printed unit")
        seen.add(key)


def unit_rule(manifest: dict, analyte_id: str, printed_unit: "str | None") -> "dict | None":
    """The analyte-specific rule for this printed unit, else the generic one, else None."""
    rules = manifest["unit_rules"]
    for want in (analyte_id, None):
        for u in rules:
            if u["analyte_id"] == want and u["printed_unit"] == printed_unit:
                return u
    return None


def validate_manifest(m: dict) -> None:
    if not isinstance(m, dict):
        raise PlanError("manifest: not a JSON object")
    _refuse_placeholders(m, "manifest")
    _exact_keys(m, MANIFEST_KEYS, "manifest")
    if m["schema"] != MANIFEST_SCHEMA:
        raise PlanError(f"manifest: schema must be {MANIFEST_SCHEMA}")
    if not _nonblank(m["operation_key"]):
        raise PlanError("manifest: operation_key must be a non-blank string")
    for k in ("export_sha256", "aquatic_evidence_sha256", "overlap_candidate_list_sha256"):
        if not _hex(m[k]):
            raise PlanError(f"manifest: {k} must be 64 lowercase hex")
    disp = m["staging_disposition"]
    _exact_keys(disp, {"audience", "statistics_mode", "member_hidden_metadata", "scopes"}, "manifest.staging_disposition")
    if disp["audience"] != "admin_staging":
        raise PlanError("manifest: only audience 'admin_staging' is supported (no member release)")
    if disp["statistics_mode"] != "S3":
        raise PlanError("manifest: staging statistics_mode must be 'S3'")
    if disp["member_hidden_metadata"] != MEMBER_HIDDEN_DENIED:
        raise PlanError(f"manifest: staging_disposition.member_hidden_metadata must be {MEMBER_HIDDEN_DENIED}")
    scopes = disp["scopes"]
    if (not isinstance(scopes, list) or not scopes or not all(_nonblank(x) for x in scopes)
            or len(set(scopes)) != len(scopes)):
        raise PlanError("manifest: staging_disposition.scopes must be a list of unique non-blank scope ids")
    dra = m["dra"]
    _exact_keys(dra, {"id", "title", "citation", "site_id", "release_caveat"}, "manifest.dra")
    if not isinstance(dra["id"], str) or not UUID_RE.match(dra["id"]):
        raise PlanError("manifest: dra.id must be a lowercase UUID")
    for k in ("title", "citation", "release_caveat"):
        if not _nonblank(dra[k]):
            raise PlanError(f"manifest: dra.{k} must be a non-blank string")
    if not _is_int(dra["site_id"]) or dra["site_id"] < 1:  # review r1 P3-6: the overlap screen needs a site
        raise PlanError("manifest: dra.site_id must be a positive integer (the same-site overlap screen needs a site)")
    if "not established in retained evidence" not in dra["release_caveat"]:
        raise PlanError("manifest: dra.release_caveat must state that basis/method/fraction are not established in "
                        "retained evidence")
    ov = m["overlap_recheck"]
    if not isinstance(ov, dict) or set(ov) != {"sha256", "substantive_sha256"} or not all(_hex(ov[k]) for k in ov):
        raise PlanError("manifest: overlap_recheck must be {sha256, substantive_sha256} (64 lowercase hex each)")
    smap = m["substance_map"]
    if not isinstance(smap, dict):
        raise PlanError("manifest: substance_map must be an object analyte_id -> {key, catalog_mapping_ref, match}")
    for a, b in smap.items():
        if not isinstance(b, dict) or set(b) != {"key", "catalog_mapping_ref", "match"} or not all(_nonblank(b[f]) for f in b):
            raise PlanError(f"manifest: substance_map[{_short(str(a))}] must be {{key, catalog_mapping_ref, match}} non-blank")
    cm = m["catalog_mapping"]
    if cm is not None or smap:
        _exact_keys(cm, CATALOG_MAPPING_KEYS, "manifest.catalog_mapping")
    if smap and (not isinstance(cm, dict) or not _nonblank(cm.get("ref")) or not _hex(cm.get("table_sha256"))):
        raise PlanError("manifest: catalog_mapping {ref, table_sha256} is required when substance_map is non-empty")
    dfa = m["deferred_analytes"]
    if not isinstance(dfa, dict) or not all(_nonblank(v) for v in dfa.values()):
        raise PlanError("manifest: deferred_analytes must map analyte ids to non-blank reason codes")
    both = sorted(set(smap) & set(dfa))
    if both:
        raise PlanError(f"manifest: analyte(s) both mapped and deferred: {[_short(x) for x in both[:5]]}")
    validate_unit_rules(m["unit_rules"])
    lb = m["location_binding"]
    if lb is not None and (not isinstance(lb, dict) or set(lb) != {"sha256", "ref"} or not _hex(lb["sha256"])
                           or not _nonblank(lb["ref"])):
        raise PlanError("manifest: location_binding must be {sha256: 64 lowercase hex, ref: non-blank} or null")
    if not _nonblank(m["permission_root"]):
        raise PlanError("manifest: permission_root must name the folder Aquatic issues permission files into")


def event_identity(namespace: str, ev: dict) -> str:
    """Stored source_event_key: source document + exact printed sample label, lab id, lab certificate, date, depth
    (possibly null), sample type and consultant. Never merges events by station label alone."""
    parts = [ev.get("sample_label"), ev.get("lab_id"), ev.get("lab_certificate"), ev.get("iso_date"),
             ev.get("depth_top_printed"), ev.get("depth_bottom_printed"), ev.get("depth_reference"),
             ev.get("sample_type"), ev.get("consultant")]
    return f"{namespace}:revt:{sha256_bytes(canonical_json(parts))[:32]}"


def _is_audience(v: Any) -> bool:
    """The staging audience: a JSON LIST holding exactly admin and matrix_admin (any order). A JSON object with
    those keys, a string or a duplicate is refused (review r3 P3-5)."""
    return isinstance(v, list) and all(isinstance(x, str) for x in v) and sorted(v) == ["admin", "matrix_admin"]


def validate_export(e: dict) -> None:
    if not isinstance(e, dict):
        raise PlanError("interchange: not a JSON object")
    _refuse_placeholders(e, "interchange")
    _exact_keys(e, INTERCHANGE_KEYS, "interchange")
    if e["schema"] != SCHEMA:
        raise PlanError(f"interchange: schema must be {SCHEMA}")
    hold = e["hold"]
    _exact_keys(hold, HOLD_KEYS, "interchange.hold")
    for k, v in HOLD_FLAGS.items():
        if not isinstance(hold, dict) or hold.get(k) != v:
            raise PlanError(f"interchange: hold.{k} must be {v} (held staging interchange, not a release)")
    b = e["boundaries"]
    _exact_keys(b, BOUNDARY_KEYS, "interchange.boundaries")
    if not _is_audience(b.get("audience")):  # review r3 P3-5: a JSON list only (an object is refused)
        raise PlanError("interchange: boundaries.audience must be exactly the list [admin, matrix_admin]")
    if b.get("statistics_mode") != "S3":
        raise PlanError("interchange: boundaries.statistics_mode must be S3")
    if b.get("member_hidden_metadata") != MEMBER_HIDDEN_DENIED:
        raise PlanError(f"interchange: boundaries.member_hidden_metadata must be {MEMBER_HIDDEN_DENIED}")
    if not _nonblank(e["cohort_id"]):
        raise PlanError("interchange: cohort_id must be a non-blank string")
    ev_refs = e["evidence"]
    _exact_keys(ev_refs, {"extraction_fidelity_ref", "staging_policy_ack_ref"}, "interchange.evidence")
    if not all(_nonblank(v) for v in ev_refs.values()):
        raise PlanError("interchange.evidence: refs must be non-blank strings")
    src = e["source_document"]
    _exact_keys(src, SOURCE_DOCUMENT_KEYS, "interchange.source_document")
    if not isinstance(src, dict) or not _hex(src.get("sha256")):
        raise PlanError("interchange: source_document.sha256 must be 64 lowercase hex (string)")
    if not _nonblank(src.get("registry_id")):
        raise PlanError("interchange: source_document.registry_id must be a non-blank string")
    ns = src["sha256"]
    stations: set = set()
    unresolved: list = []
    for st in e["stations"]:
        _exact_keys(st, STATION_KEYS, "interchange.station")
        k = st.get("station_key")
        if not _nonblank(k):
            raise PlanError("interchange.station: station_key must be a non-blank string")
        if k in stations:
            raise PlanError(f"interchange: duplicate station_key {_short(k)}")
        stations.add(k)
        if not _nonblank(st.get("station_label")):
            raise PlanError(f"interchange.station {_short(k)}: station_label must be a non-blank string")
        probs = station_location_problems(st.get("location"))
        if probs:
            unresolved.append((k, probs))
    if not stations:
        raise PlanError("interchange: no stations")
    if unresolved:
        raise PlanError(f"INTAKE_LOCATION_UNRESOLVED: {len(unresolved)} station(s) without exactly one well-formed "
                        f"location form: {[(_short(k), p) for k, p in unresolved[:10]]}")
    events: set = set()
    idents: set = set()
    for ev in e["events"]:
        _exact_keys(ev, EVENT_KEYS, "interchange.event")
        k = ev.get("event_key")
        if not _nonblank(k):
            raise PlanError("interchange.event: event_key must be a non-blank string")
        if k in events:
            raise PlanError(f"interchange: duplicate event_key {_short(k)}")
        events.add(k)
        ctx = f"interchange.event {_short(k)}"
        if ev.get("station_key") not in stations:
            raise PlanError(f"{ctx}: unknown station_key")
        for f in ("sample_label", "printed_date", "date_basis", "precision"):
            if not _nonblank(ev.get(f)):
                raise PlanError(f"{ctx}: {f} must be a non-blank string")
        if "iso_date" not in ev:
            raise PlanError(f"{ctx}: iso_date must be present (null when no source-backed exact date)")
        for f in ("lab_id", "lab_certificate", "sample_type", "consultant", "medium_printed"):
            if f not in ev:
                raise PlanError(f"{ctx}: {f} must be present (null when not printed)")
            _opt_text(ev, f, ctx)
        if ev["medium_printed"] is not None and ev["medium_printed"] != "sediment":  # review r1 P3-4
            raise PlanError(f"{ctx}: medium_printed {_short(ev['medium_printed'])} is not 'sediment' (this loader stores "
                            "medium 'sediment' only)")
        depth = [ev.get(f) for f in ("depth_top_printed", "depth_bottom_printed", "depth_unit", "depth_reference")]
        if not all(f in ev for f in ("depth_top_printed", "depth_bottom_printed", "depth_unit", "depth_reference")):
            raise PlanError(f"{ctx}: the four depth fields must be present (all null when no depth is printed)")
        if any(d is not None for d in depth):
            if ev["depth_unit"] != "m" or ev["depth_reference"] != "below ground surface":
                raise PlanError(f"{ctx}: a printed depth must be metres below ground surface (mbgs)")
            top = _decimal(ev["depth_top_printed"], ctx)
            bottom = _decimal(ev["depth_bottom_printed"], ctx)
            if top > bottom:
                raise PlanError(f"{ctx}: inverted depth range (top {top} > bottom {bottom})")
        ident = event_identity(ns, ev)
        if ident in idents:
            raise PlanError(f"{ctx}: duplicate sample/lab/certificate/date/depth/type/consultant identity")
        idents.add(ident)
    occs: set = set()
    cells: dict = {}
    table_ids: dict = {}
    page_labels: dict = {}
    analyte_labels: dict = {}
    for r in e["records"]:
        _exact_keys(r, RECORD_KEYS, "interchange.record")
        k = r.get("occurrence_id")
        if not _nonblank(k):
            raise PlanError("interchange.record: occurrence_id must be a non-blank string")
        if k in occs:
            raise PlanError(f"interchange: duplicate occurrence_id {_short(k)}")
        occs.add(k)
        ctx = f"interchange.record {_short(k)}"
        if r.get("event_key") not in events:
            raise PlanError(f"{ctx}: unknown event_key")
        if r.get("role") not in ROLES:
            raise PlanError(f"{ctx}: role must be one of {list(ROLES)}")
        if r.get("original_role") != ORIGINAL_ROLE[r["role"]]:
            raise PlanError(f"{ctx}: original_role must be {ORIGINAL_ROLE[r['role']]} for role {r['role']}")
        if r.get("origin") not in ORIGINS:
            raise PlanError(f"{ctx}: origin must be one of {list(ORIGINS)}")
        for f in ("adjudication_ref", "disposition_scope", "analyte_id", "printed_analyte", "candidate_id",
                  "candidate_input", "printed_text"):
            if not _nonblank(r.get(f)):
                raise PlanError(f"{ctx}: {f} must be a non-blank string")
        if not _is_int(r.get("original_line_number")) or r["original_line_number"] < 1:
            raise PlanError(f"{ctx}: original_line_number must be a positive integer")
        if not _hex(r.get("original_line_sha256")):
            raise PlanError(f"{ctx}: original_line_sha256 must be 64 lowercase hex")
        if "unit" not in r:
            raise PlanError(f"{ctx}: unit must be present (null when no unit is printed)")
        _opt_text(r, "unit", ctx)
        validate_position(r.get("source_position"), ctx)
        _check_cell_and_labels(ns, r, cells, table_ids, page_labels, analyte_labels, ctx)
        if r["role"] == "UNINTERPRETED":
            if r.get("number") is not None or r.get("bound_kind") is not None:
                raise PlanError(f"{ctx}: an UNINTERPRETED token carries no number and no bound")
            continue
        number = _decimal(_req(r, "number", ctx), ctx)
        if r["role"] == "BOUND":
            if r.get("bound_kind") != "LESS_THAN":
                raise PlanError(f"{ctx}: BOUND requires bound_kind LESS_THAN")
            printed_threshold(r, ctx)  # the printed number after '<' equals the record number
            continue
        if r.get("bound_kind") is not None:
            raise PlanError(f"{ctx}: POINT must not carry bound_kind")
        try:
            printed = Decimal(r["printed_text"].strip())
        except Exception as exc:  # noqa: BLE001 -- any parse failure refuses
            raise PlanError(f"{ctx}: a POINT's printed_text is not a plain number") from exc
        if not printed.is_finite() or printed != number:
            raise PlanError(f"{ctx}: a POINT's printed_text does not equal its number")
    evo = e["evidence_only"]
    if not isinstance(evo, list):
        raise PlanError("interchange: evidence_only must be a list (criteria, QA/QC, author assessments)")
    for x in evo:
        if (not isinstance(x, dict) or set(x) != {"occurrence_id", "role", "original_line_sha256"}
                or not _nonblank(x["occurrence_id"]) or x["role"] not in EVIDENCE_ONLY_ROLES
                or not _hex(x["original_line_sha256"])):
            raise PlanError("interchange: evidence_only entries are {occurrence_id, role, original_line_sha256}")
        if x["occurrence_id"] in occs:
            raise PlanError(f"interchange: {_short(x['occurrence_id'])} is both a record and evidence-only (or repeated)")
        occs.add(x["occurrence_id"])
    if e["denominator"] != {"records": len(e["records"]), "evidence_only": len(evo), "total": len(e["records"]) + len(evo)}:
        raise PlanError("interchange: denominator must state exactly {records, evidence_only, total}")


def _label_key(label: str) -> str:
    # Label-aware matching: whitespace-insensitive and case-insensitive (review r1 P3-5; S8's _norm_label folds case).
    return " ".join(label.split()).casefold()


def validate_overlap_list(export: dict, manifest: dict, raw: "bytes | None") -> dict:
    """The MANDATORY label-aware overlap candidate list (L2 proposals only, no disposition authority). Returns
    {"proposed_hold": {(label key, iso date): entry}, "entries": [...]}."""
    if raw is None:
        raise PlanError("the label-aware overlap candidate list is mandatory input")
    if sha256_bytes(raw) != manifest["overlap_candidate_list_sha256"]:
        raise PlanError("overlap candidate list does not match manifest.overlap_candidate_list_sha256")
    doc = loads_strict(raw)
    _exact_keys(doc, OVERLAP_KEYS, "overlap list")
    if doc["schema"] != OVERLAP_LIST_SCHEMA:
        raise PlanError(f"overlap list: schema must be {OVERLAP_LIST_SCHEMA}")
    _refuse_placeholders(doc, "overlap_list")
    if (doc["source_document_sha256"] != export["source_document"]["sha256"]
            or doc["cohort_id"] != export["cohort_id"]):
        raise PlanError("overlap list: source_document_sha256 / cohort_id do not match the interchange")
    scr = doc["screen"]
    _exact_keys(scr, OVERLAP_SCREEN_KEYS, "overlap list.screen")
    if (not isinstance(scr, dict) or scr.get("site_id") != manifest["dra"]["site_id"]
            or scr.get("live_result_sha256") != manifest["overlap_recheck"]["substantive_sha256"]
            or scr.get("recheck_file_sha256") != manifest["overlap_recheck"]["sha256"]
            or not _nonblank(scr.get("label_rule"))):
        raise PlanError("overlap list: screen {site_id = manifest DRA site, live_result_sha256 = "
                        "manifest.overlap_recheck.substantive_sha256, recheck_file_sha256 = manifest.overlap_recheck.sha256, "
                        "label_rule} is required")
    entries = doc["entries"]
    if not isinstance(entries, list):
        raise PlanError("overlap list: entries must be a list")
    held: dict = {}
    seen: set = set()
    for x in entries:
        _exact_keys(x, OVERLAP_ENTRY_KEYS, "overlap list.entry")
        _exact_keys(x["live"], OVERLAP_LIVE_KEYS, "overlap list.entry.live")
        if (not isinstance(x, dict) or not _nonblank(x.get("sample_label")) or not _is_calendar_date(x.get("iso_date"))
                or not _nonblank(x.get("reason")) or not isinstance(x.get("live"), dict)):
            raise PlanError("overlap list: an entry needs sample_label, iso_date, proposed_disposition, reason and live")
        if x.get("proposed_disposition") not in PROPOSED_DISPOSITIONS:
            raise PlanError(f"overlap list: proposed_disposition must be one of {list(PROPOSED_DISPOSITIONS)}")
        key = (_label_key(x["sample_label"]), x["iso_date"], x["live"].get("dra_id"))
        if key in seen:
            raise PlanError("overlap list: duplicate entry")
        seen.add(key)
        if x["proposed_disposition"] == "PROPOSED_HOLD":
            held[(key[0], key[1])] = x
    return {"proposed_hold": held, "entries": entries}


def validate_cross(export: dict, manifest: dict) -> None:
    """Cross-document checks that plan no rows (the validate mode and the candidate builder run them too)."""
    scopes = set(manifest["staging_disposition"]["scopes"])
    smap, dfa = manifest["substance_map"], manifest["deferred_analytes"]
    analytes = {r["analyte_id"] for r in export["records"]}
    for r in export["records"]:
        if r["disposition_scope"] not in scopes:
            raise PlanError(f"record {_short(r['occurrence_id'])}: disposition_scope is not in the manifest scopes")
        if r["role"] in ("POINT", "BOUND") and r["analyte_id"] not in smap and r["analyte_id"] not in dfa:
            raise PlanError(f"record {_short(r['occurrence_id'])}: analyte {_short(r['analyte_id'])} is neither mapped "
                            "nor deferred (the manifest must classify every analyte that carries a number)")
    stray = sorted((set(smap) | set(dfa) | {u["analyte_id"] for u in manifest["unit_rules"] if u["analyte_id"]})
                   - analytes)
    if stray:
        raise PlanError(f"manifest: substance_map / deferred_analytes / unit_rules name analyte(s) absent from the "
                        f"interchange: {[_short(x) for x in stray[:5]]}")


# ------------------------------------------------------------------------------------------
# The Aquatic permission (the only authority)
# ------------------------------------------------------------------------------------------
def validate_permission(perm: Any, *, candidate: dict, manifest: dict, overlap: dict, binding: dict,
                        has_form_b: bool) -> dict:
    """Validate an aquatic-retained-load-permission-v1 document against the frozen candidate. Returns the grant:
    {classes, origins, scopes, disposition_refs, adjudication_refs, release_control, unit_ack_ref, binding_ref,
    overlap_ref, response_id}. Any mismatch refuses the whole operation (a wrong permission file is never planned
    around)."""
    _refuse_placeholders(perm, "permission")
    _exact_keys(perm, PERMISSION_KEYS, "permission")
    if perm["schema"] != PERMISSION_SCHEMA:
        raise PlanError(f"permission: schema must be {PERMISSION_SCHEMA}")
    for k in ("response_id", "issued_at", "issuer", "overlap_adjudication_ref"):
        if not _nonblank(perm[k]):
            raise PlanError(f"permission: {k} must be a non-blank string")
    if perm["cohort_id"] != candidate["cohort_id"]:
        raise PlanError("permission: cohort_id is not the candidate's")
    pins = perm["candidate"]
    _exact_keys(pins, set(PERMISSION_CANDIDATE_KEYS), "permission.candidate")
    for k in PERMISSION_CANDIDATE_KEYS:
        if pins[k] != candidate[k]:
            raise PlanError(f"permission: candidate.{k} does not equal the frozen candidate (the permission names other "
                            "bytes, or the live state no longer reproduces the candidate plan)")
    ans = perm["evidence_answers_sha256"]
    if ans is not None and not _hex(ans):
        raise PlanError("permission: evidence_answers_sha256 must be 64 lowercase hex or null (context only)")
    scope = perm["granted_scope"]
    _exact_keys(scope, {"position_classes", "origins", "disposition_scopes"}, "permission.granted_scope")
    for k, allowed in (("position_classes", GRANT_CLASSES), ("origins", ORIGINS),
                       ("disposition_scopes", tuple(manifest["staging_disposition"]["scopes"]))):
        v = scope[k]
        if not isinstance(v, list) or not v or len(set(v)) != len(v) or any(x not in allowed for x in v):
            raise PlanError(f"permission: granted_scope.{k} must be a non-empty list of unique values from {list(allowed)}")
    refs = perm["disposition_refs"]
    if not isinstance(refs, dict) or set(refs) != set(scope["disposition_scopes"]) or not all(_nonblank(v) for v in refs.values()):
        raise PlanError("permission: disposition_refs must name a non-blank ref for exactly the granted disposition scopes")
    adj = perm["adjudication_refs"]
    if not isinstance(adj, dict) or set(adj) != set(scope["origins"]) or not all(_nonblank(v) for v in adj.values()):
        raise PlanError("permission: adjudication_refs must name a non-blank ref for exactly the granted origins")
    if len(set(refs.values())) != len(refs) or len(set(adj.values())) != len(adj):
        raise PlanError("permission: disposition_refs and adjudication_refs must be distinct per scope / origin")
    rc = perm["release_control"]
    _exact_keys(rc, {"release_control_ref", "consumer_hold_ref"}, "permission.release_control")
    if not all(_nonblank(v) for v in rc.values()):
        raise PlanError("permission: release_control refs must be non-blank strings")
    ods = perm["overlap_dispositions"]
    if not isinstance(ods, list):
        raise PlanError("permission: overlap_dispositions must be a list")
    got: dict = {}
    for x in ods:
        if not isinstance(x, dict) or set(x) != {"sample_label", "iso_date", "disposition"}:
            raise PlanError("permission: an overlap disposition is exactly {sample_label, iso_date, disposition}")
        if x["disposition"] != "HOLD":
            raise PlanError(f"permission: overlap disposition {_short(str(x['disposition']))} is not supported by this "
                            "candidate (HOLD only; any other disposition needs a new candidate and a reviewed change)")
        k = (_label_key(str(x["sample_label"])), x["iso_date"])
        if k in got:
            raise PlanError("permission: duplicate overlap disposition")
        got[k] = x
    if set(got) != set(overlap["proposed_hold"]):
        raise PlanError("permission: overlap_dispositions must cover exactly the candidate's proposed holds "
                        f"(missing {len(set(overlap['proposed_hold']) - set(got))}, extra {len(set(got) - set(overlap['proposed_hold']))})")
    lb = perm["location_binding"]
    if has_form_b or lb is not None:
        _exact_keys(lb, {"proposal_sha256", "approval_ref", "precision"}, "permission.location_binding")
        if lb["proposal_sha256"] != binding["sha256"] or not _nonblank(lb["approval_ref"]):
            raise PlanError("permission: location_binding must name the frozen binding proposal sha and an approval ref")
        if lb["precision"] != CENTROID_PRECISION:
            raise PlanError("permission: location_binding.precision must be exactly APPROXIMATE_SITE_CENTROID / "
                            "bc_csr_centroid / medium")
    ua = perm["unit_mapping_ack"]
    _exact_keys(ua, {"ref", "rules"}, "permission.unit_mapping_ack")
    want = sorted((u["analyte_id"] or "", u["printed_unit"], u["stored_unit"]) for u in manifest["unit_rules"])
    rules = ua["rules"]
    if not isinstance(rules, list) or not _nonblank(ua["ref"]):
        raise PlanError("permission: unit_mapping_ack needs a ref and a rules list")
    for x in rules:
        if (not isinstance(x, dict) or set(x) != {"analyte_id", "printed_unit", "stored_unit", "field", "raw_field"}
                or x["field"] != "measurements.unit" or x["raw_field"] != "measurements.raw_unit"):
            raise PlanError("permission: a unit_mapping_ack rule is {analyte_id, printed_unit, stored_unit, field "
                            "'measurements.unit', raw_field 'measurements.raw_unit'}")
    if sorted((x["analyte_id"] or "", x["printed_unit"], x["stored_unit"]) for x in rules) != want:
        raise PlanError("permission: unit_mapping_ack.rules must acknowledge exactly the candidate's unit rules")
    if not _is_audience(perm["audience"]):  # review r3 P3-5: a JSON list only (an object is refused)
        raise PlanError("permission: audience must be exactly the list [admin, matrix_admin] (staging)")
    if perm["statistics_mode"] != "S3":
        raise PlanError("permission: statistics_mode must be S3")
    if perm["member_hidden_metadata"] != MEMBER_HIDDEN_DENIED:
        raise PlanError(f"permission: member_hidden_metadata must be {MEMBER_HIDDEN_DENIED}")
    if perm["grants"] != "NONE" or perm["publication"] != "NONE":
        raise PlanError("permission: grants and publication must both be NONE")
    return {"classes": set(scope["position_classes"]), "origins": set(scope["origins"]),
            "scopes": set(scope["disposition_scopes"]), "disposition_refs": dict(refs), "adjudication_refs": dict(adj),
            "release_control": dict(rc), "unit_ack_ref": ua["ref"], "response_id": perm["response_id"],
            "binding_ref": None if lb is None else lb["approval_ref"], "overlap_ref": perm["overlap_adjudication_ref"]}


# ------------------------------------------------------------------------------------------
# Snapshot and plan
# ------------------------------------------------------------------------------------------
@dataclass
class Snapshot:
    dra: dict | None
    active_grants_on_dra: int
    dra_foreign_rows: int
    substances: dict[str, str]                       # key -> id
    substance_rows: dict[str, dict]
    existing_station_keys: dict[str, dict]           # namespace keys of THIS DRA
    existing_event_keys: dict[str, dict]
    existing_occurrences: dict[str, dict]
    existing_positions: dict[str, dict]
    other_dra_keys: set                              # namespace keys owned by another DRA
    site_rows: list[dict]                            # measurements at the DRA site outside this namespace
    site_samples: list[dict]                         # {display_name, station_id, dates, dra_id} at the DRA site
    located_visible_total: int                       # excluding this cohort's own rows
    unlocated_total: int                             # excluding this cohort's own rows
    member_hidden_suppressed: bool
    schema_generalized: bool
    facts: dict = field(default_factory=dict)        # informational (pins, server version)


def cleared(snap: Snapshot) -> Snapshot:
    """The live state with this cohort's own rows removed (the candidate plan's reference state)."""
    return dataclasses.replace(snap, dra=None, active_grants_on_dra=0, dra_foreign_rows=0, existing_station_keys={},
                               existing_event_keys={}, existing_occurrences={}, existing_positions={},
                               other_dra_keys=set(snap.other_dra_keys))


@dataclass
class Plan:
    operation_key: str
    namespace: str
    dra: dict
    inputs: dict = field(default_factory=dict)
    substances: dict = field(default_factory=dict)
    create_dra: bool = False
    samples: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    measurements: list[dict] = field(default_factory=list)
    positions: list[dict] = field(default_factory=list)
    positions_matched: list[dict] = field(default_factory=list)
    positions_update: list[dict] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    deferred: list[dict] = field(default_factory=list)
    held: list[dict] = field(default_factory=list)
    not_granted: list[dict] = field(default_factory=list)
    review_candidates: list[dict] = field(default_factory=list)
    evidence_only: int = 0
    write_refusals: list[dict] = field(default_factory=list)
    candidate_plan_sha256: str | None = None
    permission: dict | None = None

    def counts(self) -> dict:
        by_kind = {k: sum(1 for p in self.positions if p["position_kind"] == k) for k in KINDS}
        reasons: dict = {}
        for d in self.deferred:
            reasons[d["reason"]] = reasons.get(d["reason"], 0) + 1
        return {
            "create_dra": self.create_dra, "samples_insert": len(self.samples), "events_insert": len(self.events),
            "measurements_insert": len(self.measurements), "pre_existing_matched": len(self.matched),
            "positions_insert": len(self.positions),
            "positions_insert_measured": by_kind["MEASURED"],
            "positions_insert_printed_less_than": by_kind["PRINTED_LESS_THAN"],
            "positions_insert_printed_uninterpreted": by_kind["PRINTED_UNINTERPRETED"],
            "positions_matched": len(self.positions_matched), "positions_update": len(self.positions_update),
            "rejected": len(self.rejected), "deferred": len(self.deferred),
            "deferred_by_reason": dict(sorted(reasons.items())), "overlap_held": len(self.held),
            "not_granted": len(self.not_granted), "review_candidates": len(self.review_candidates),
            "evidence_only": self.evidence_only,
            "write_refusals": sorted({w["code"] for w in self.write_refusals}),
        }

    def candidate_json(self) -> dict:
        """The state-independent candidate object Aquatic pins (no refusals, no permission)."""
        c = self.counts()
        c.pop("write_refusals")
        return {"operation_key": self.operation_key, "namespace": self.namespace, "dra": self.dra,
                "inputs": self.inputs, "substances": self.substances, "create_dra": self.create_dra,
                "samples": self.samples, "events": self.events, "measurements": self.measurements,
                "positions": self.positions, "rejected": self.rejected, "deferred": self.deferred, "held": self.held,
                "review_candidates": self.review_candidates, "counts": c}

    def to_json(self) -> dict:
        return {"operation_key": self.operation_key, "namespace": self.namespace, "dra": self.dra,
                "inputs": self.inputs, "substances": self.substances, "create_dra": self.create_dra,
                "samples": self.samples, "events": self.events, "measurements": self.measurements,
                "positions": self.positions, "positions_matched": self.positions_matched,
                "positions_update": self.positions_update, "matched": sorted(self.matched),
                "rejected": self.rejected, "deferred": self.deferred, "held": self.held,
                "not_granted": self.not_granted, "review_candidates": self.review_candidates,
                "write_refusals": self.write_refusals, "candidate_plan_sha256": self.candidate_plan_sha256,
                "permission": self.permission, "counts": self.counts()}

    def sha256(self) -> str:
        return sha256_bytes(canonical_json(self.to_json()))


def _event_deferrals(export: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for ev in export["events"]:
        if (not _is_calendar_date(ev.get("iso_date")) or ev.get("date_basis") != "source"
                or ev.get("precision") != "day"):
            out[ev["event_key"]] = NO_SOURCE_BACKED_EXACT_DATE
    return out


def _held_events(export: dict, overlap: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for ev in export["events"]:
        x = overlap["proposed_hold"].get((_label_key(ev["sample_label"]), ev.get("iso_date")))
        if x is not None:
            out[ev["event_key"]] = x
    return out


def kind_of(record: dict, manifest: dict, deferrals: dict, held: dict) -> tuple[str, "str | None", "str | None"]:
    """The ONE decision: event deferral first, then the overlap hold, then the role. Returns (kind, deferral reason,
    grant class). No approval enters here: the grant filters the result afterwards."""
    ev = record["event_key"]
    if ev in deferrals:
        return DEFERRED, deferrals[ev], None
    if ev in held:
        return HELD, "OVERLAP_PROPOSED_HOLD", None
    role = record["role"]
    if role == "UNINTERPRETED":
        if record.get("unit") is None:
            cls = CLASS_NO_UNIT  # checked first: a Q2/Q3 grant never stores a token printed without a unit
        else:
            cls = CLASS_UNPARSED_LT if record["printed_text"].lstrip().startswith("<") else CLASS_DASH
        return "PRINTED_UNINTERPRETED", None, cls
    dfa = manifest["deferred_analytes"]
    if role == "BOUND":
        if record.get("unit") is None:
            return DEFERRED, PRINTED_UNIT_ABSENT, None  # PRINTED_LESS_THAN needs its printed unit (N1 CHECK)
        return "PRINTED_LESS_THAN", None, CLASS_PLT
    if record["analyte_id"] in dfa:
        return DEFERRED, dfa[record["analyte_id"]], None
    if record.get("unit") is None:
        return DEFERRED, PRINTED_UNIT_ABSENT, None
    return "MEASURED", None, CLASS_MEASURED


def _check_dra(m: dict, snap: Snapshot, release: "dict | None") -> bool:
    want = m["dra"]
    live = snap.dra
    if live is None:
        return True
    if live.get("is_deleted"):
        raise PlanError("DRA exists but is soft-deleted: a reviewed restore or a new identity is required")
    if live.get("public") is not False:
        raise PlanError("DRA is public: refused")
    expected = {"title": want["title"], "citation": want["citation"], "site_id": str(want["site_id"]),
                "bnrrm_doc_id": None, "statistics_mode": "S3", "release_caveat": want["release_caveat"]}
    if release is not None:
        expected.update(release)
    elif live.get("release_control_ref") is None:
        raise PlanError("DRA exists without release control: refused")
    for k, v in expected.items():
        if live.get(k) != v:
            raise PlanError(f"DRA identity mismatch on '{k}': live {live.get(k)!r} != expected {v!r}")
    if snap.dra_foreign_rows:
        raise PlanError(f"DRA holds {snap.dra_foreign_rows} row(s) not from this cohort's namespace")
    return False


def _position_row(ns: str, r: dict, kind: str, event_key: str, substance_key: "str | None", disp_ref: str,
                  adj_ref: str) -> dict:
    pos = r["source_position"]
    return {
        "source_occurrence_id": f"{ns}:{r['occurrence_id']}", "source_event_key": event_key, "position_kind": kind,
        "source_table_id": source_table_id(ns, pos["page"], pos["table"]), "source_table_label": pos["table"],
        "source_analyte_id": source_analyte_id(pos), "printed_analyte": r["printed_analyte"],
        "substance_key": substance_key, "printed_text": r["printed_text"],
        "printed_threshold": (_num_text(printed_threshold(r, r["occurrence_id"])) if kind == "PRINTED_LESS_THAN"
                              else None),
        "printed_unit": r.get("unit"),
        "source_origin": r["origin"], "source_adjudication_ref": adj_ref,
        "release_disposition_ref": disp_ref, "interpretation_ref": None,
        "source_position": dict(pos), "original_line_sha256": r["original_line_sha256"],
        "notes": f"{POSITION_NOTE[kind]}; evidence: {r['adjudication_ref']}",
    }


def _position_same(existing: dict, row: dict) -> bool:
    for k, v in row.items():
        if k == "printed_threshold":
            if not _same(existing.get(k), v):
                return False
        elif existing.get(k) != v:
            return False
    if row["position_kind"] == "MEASURED" and existing.get("measurement_occurrence") != row["source_occurrence_id"]:
        return False
    return True


def _place_position(plan: Plan, snap: Snapshot, row: dict, ev_key: str, used: set, matched_ev: set,
                    *, new_measurement: bool = False) -> None:
    occ = row["source_occurrence_id"]
    existing = snap.existing_positions.get(occ)
    if existing is None:
        plan.positions.append(row)
        used.add(ev_key)
        return
    if new_measurement:
        if (existing.get("position_kind") == "PRINTED_LESS_THAN" and row["position_kind"] == "MEASURED"
                and all(existing.get(k) == row[k] for k in POSITION_LINEAGE)):
            plan.positions_update.append(row)
            matched_ev.add(ev_key)
            return
        raise PlanError(f"loaded source position {occ} cannot take a new measurement (reviewed correction required)")
    if _position_same(existing, row):
        plan.positions_matched.append({"occurrence": occ, "position_kind": row["position_kind"]})
        matched_ev.add(ev_key)
        return
    raise PlanError(f"loaded source position {occ} differs from the current interchange (reviewed correction required)")


def _station_expectation(st: dict, located: dict) -> dict:
    """The stored identity of a station by its location form."""
    loc = st["location"]
    base = {"station_id": st["station_label"], "display_name": st["station_label"],
            "classification": CLASSIFICATION[0], "classification_source": CLASSIFICATION[1],
            "classification_rationale": CLASSIFICATION[2], "classification_confidence": CLASSIFICATION[3],
            "bnrrm_station_id": None, "public": False}
    if loc["form"] == FORM_B:
        base.update(located[st["station_key"]])
    elif loc["form"] == FORM_A:
        base.update({"coordinate_state": "located", "coordinate_source": loc["coordinate_source"],
                     "coordinate_quality_tier": loc["coordinate_quality_tier"], "source_site_id": None,
                     "longitude": loc["coordinates"][0], "latitude": loc["coordinates"][1],
                     "notes": f"authenticated coordinates: precision {loc['precision']}; provenance {loc['provenance_ref']}"})
    else:
        base.update({"coordinate_state": "unlocated", "coordinate_source": "not_located", "coordinate_quality_tier": None,
                     "source_site_id": None, "longitude": None, "latitude": None,
                     "notes": f"unlocated disposition {loc['disposition_ref']}; evidence {loc['evidence_ref']}"})
    return base


def _event_notes(ev: dict) -> str:
    depth = ("depth not printed (null)" if ev.get("depth_top_printed") is None else
             f"depth {ev['depth_top_printed']}-{ev['depth_bottom_printed']} m {ev['depth_reference']}")
    return (f"sample {ev['sample_label']}; lab id {ev['lab_id'] if ev['lab_id'] is not None else 'not printed'}; "
            f"lab certificate {ev['lab_certificate'] if ev['lab_certificate'] is not None else 'not printed'}; "
            f"sample type {ev['sample_type']}; consultant {ev['consultant']}; printed date {ev['printed_date']} "
            f"(day precision, source-backed); {depth}")


def _symbolic_release() -> dict:
    return {"release_control_ref": f"{SYMBOLIC}release_control.release_control_ref",
            "consumer_hold_ref": f"{SYMBOLIC}release_control.consumer_hold_ref"}


def _refs(grant: "dict | None", scope: str, origin: str) -> tuple[str, str]:
    if grant is None:
        return f"{SYMBOLIC}disposition_refs.{scope}", f"{SYMBOLIC}adjudication_refs.{origin}"
    return grant["disposition_refs"][scope], grant["adjudication_refs"][origin]


def _build(export: dict, export_sha256: str, manifest: dict, snap: Snapshot, overlap: dict, binding: dict,
           grant: "dict | None") -> Plan:
    """The plan for one state. grant None = the candidate (every grantable class, symbolic refs)."""
    if snap.active_grants_on_dra:
        raise PlanError(f"DRA has {snap.active_grants_on_dra} active private grant(s); refused")
    release = None if grant is None else grant["release_control"]
    create = _check_dra(manifest, snap, release)
    ns = export["source_document"]["sha256"]
    smap = manifest["substance_map"]
    catalog_keys = sorted({b["key"] for b in smap.values()})
    inputs = {"interchange_sha256": export_sha256, "manifest_sha256": manifest_sha256(manifest),
              "aquatic_evidence_sha256": manifest["aquatic_evidence_sha256"],
              "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"],
              "overlap_recheck_substantive_sha256": manifest["overlap_recheck"]["substantive_sha256"],
              "location_binding_proposal_sha256": binding["sha256"]}
    plan = Plan(operation_key=manifest["operation_key"], namespace=ns,
                dra={**manifest["dra"], **(release or _symbolic_release())}, create_dra=create,
                inputs=inputs, substances={k: snap.substance_rows.get(k) for k in catalog_keys},
                evidence_only=len(export["evidence_only"]))

    stations = {s["station_key"]: s for s in export["stations"]}
    events = {e["event_key"]: e for e in export["events"]}
    ident = {k: event_identity(ns, e) for k, e in events.items()}
    deferrals = _event_deferrals(export)
    held = _held_events(export, overlap)

    # Label-aware completeness: every live sample at the DRA site whose label and date equal a cohort event must be a
    # proposed hold (and, with a permission, an Aquatic HOLD). A date screen alone is insufficient.
    cohort = {(_label_key(e["sample_label"]), e.get("iso_date")) for e in export["events"]}
    live_pairs = {(_label_key(s[f]), d) for s in snap.site_samples for f in ("display_name", "station_id")
                  if s.get(f) for d in s["dates"]}
    missing = sorted((live_pairs & cohort) - set(overlap["proposed_hold"]))
    if missing:
        raise PlanError(f"overlap list incomplete: live same-site sample(s) with the same label and date are not held: "
                        f"{len(missing)} e.g. {[_short(x[0]) for x in missing[:5]]}")

    cells: dict = {}
    table_ids: dict = {}
    page_labels: dict = {}
    analyte_labels: dict = {}
    for occ_key, lp in sorted(snap.existing_positions.items()):
        loaded = {"occurrence_id": occ_key.split(":", 1)[1], "source_position": lp["source_position"],
                  "printed_analyte": lp["printed_analyte"]}
        _check_cell_and_labels(ns, loaded, cells, table_ids, page_labels, analyte_labels,
                               f"loaded position {_short(occ_key)}")
    for r in export["records"]:
        _check_cell_and_labels(ns, r, cells, table_ids, page_labels, analyte_labels,
                               f"interchange.record {_short(r['occurrence_id'])}")

    site_index: dict[tuple, list] = {}
    for row in snap.site_rows:
        for num in (row.get("value"), row.get("detection_limit")):
            if num is None:
                continue
            k = (str(row.get("event_date")), row.get("substance_key"), *normalized_quantity(row.get("unit"), num))
            site_index.setdefault(k, []).append(row)

    used: set = set()
    matched_ev: set = set()
    for r in export["records"]:
        occ = f"{ns}:{r['occurrence_id']}"
        if occ in snap.other_dra_keys:
            raise PlanError(f"source key {_short(occ)} is already owned by another DRA; refused")
        ev_key = r["event_key"]
        kind, reason, cls = kind_of(r, manifest, deferrals, held)
        if kind == HELD:
            plan.held.append({"occurrence": occ, "role": r["role"], "sample_label": events[ev_key]["sample_label"]})
            continue
        if kind == DEFERRED:
            plan.deferred.append({"occurrence": occ, "reason": reason, "role": r["role"]})
            continue
        if grant is not None and (cls not in grant["classes"] or r["origin"] not in grant["origins"]
                                  or r["disposition_scope"] not in grant["scopes"]):
            plan.not_granted.append({"occurrence": occ, "grant_class": cls, "origin": r["origin"],
                                     "scope": r["disposition_scope"]})
            continue
        disp_ref, adj_ref = _refs(grant, r["disposition_scope"], r["origin"])
        if kind != "MEASURED":
            _place_position(plan, snap, _position_row(ns, r, kind, ident[ev_key], None, disp_ref, adj_ref), ev_key,
                            used, matched_ev)
            continue
        sub_key = smap[r["analyte_id"]]["key"]
        if sub_key not in snap.substances:
            plan.rejected.append({"occurrence": occ, "reason": "SUBSTANCE_NOT_IN_CATALOG"})
            continue
        b = smap[r["analyte_id"]]
        number = _decimal(r["number"], occ)
        ev = events[ev_key]
        urule = unit_rule(manifest, r["analyte_id"], r["unit"])
        if urule is None:
            raise PlanError(f"no unit rule for printed unit {_short(str(r['unit']))} of analyte {_short(r['analyte_id'])}"
                            " (manifest.unit_rules; the whole operation is refused)")
        row = {
            "source_occurrence_id": occ, "source_event_key": ident[ev_key], "substance_key": sub_key,
            "medium": "sediment", "value": _num_text(number), "unit": urule["stored_unit"], "raw_unit": r["unit"],
            "raw_value": _num_text(number), "detection_limit": None, "qualifier": None, "censored": False,
            "notes": (f"printed: {r['printed_text']}; analyte as printed: {r['printed_analyte']}; original role: "
                      f"{r['original_role']}; candidate: {r['candidate_id']} ({r['candidate_input']} line "
                      f"{r['original_line_number']} sha256 {r['original_line_sha256']}); evidence: {r['adjudication_ref']}; "
                      f"{BASIS_NOTE}; catalog mapping: {b['catalog_mapping_ref']} ({b['match']}; table sha256 "
                      f"{manifest['catalog_mapping']['table_sha256']}); unit: printed {r['unit']} stored as "
                      f"{urule['stored_unit']} (factor 1, value unchanged; {urule['ref']})"),
            "source_origin": r["origin"], "source_adjudication_ref": adj_ref, "release_disposition_ref": disp_ref,
        }
        pos_row = _position_row(ns, r, "MEASURED", ident[ev_key], sub_key, disp_ref, adj_ref)
        existing = snap.existing_occurrences.get(occ)
        if existing is not None:
            same = all(_same(existing.get(k), row[k]) if k in ("value", "raw_value", "detection_limit")
                       else existing.get(k) == row[k] for k in row)
            if same:
                plan.matched.append(occ)
                matched_ev.add(ev_key)
                _place_position(plan, snap, pos_row, ev_key, used, matched_ev)
            else:
                plan.rejected.append({"occurrence": occ, "reason": "SOURCE_KEY_CONFLICT_CONTENT_DIFFERS"})
            continue
        # Review r1 P3-3: screen with the printed AND the stored unit (live rows carry stored units).
        hits = []
        for u in sorted({str(r["unit"]), urule["stored_unit"]}):
            hits += site_index.get((str(ev["iso_date"]), sub_key, *normalized_quantity(u, number)), [])
        if hits:
            plan.review_candidates.append({"occurrence": occ, "matches": len(hits), "reason": "SITE_MATCH_REVIEW"})
            continue
        plan.measurements.append(row)
        used.add(ev_key)
        _place_position(plan, snap, pos_row, ev_key, used, matched_ev, new_measurement=True)

    verify_events = used | matched_ev
    used_stations = {events[k]["station_key"] for k in verify_events}
    located = binding["stations"]
    located_needed = unlocated_needed = 0
    for sk in sorted(used_stations):
        key = f"{ns}:{sk}"
        if key in snap.other_dra_keys:
            raise PlanError(f"station key {_short(key)} is already owned by another DRA; refused")
        st = stations[sk]
        expected = _station_expectation(st, located)
        if expected["coordinate_state"] == "located":
            located_needed += 1
        else:
            unlocated_needed += 1
        live_st = snap.existing_station_keys.get(key)
        if live_st is not None:
            expected["source_dra_id"] = manifest["dra"]["id"]
            diff = sorted(k for k, v in expected.items() if live_st.get(k) != v)
            if diff:
                raise PlanError(f"station key {_short(key)} exists with different identity {diff}; reviewed correction "
                                "required")
            continue
        plan.samples.append({"source_station_key": key, "source_dra_id": manifest["dra"]["id"],
                             "location_form": st["location"]["form"], **expected})
    for ek in sorted(verify_events):
        key = ident[ek]
        ev = events[ek]
        live_ev = snap.existing_event_keys.get(key)
        if key in snap.other_dra_keys:
            raise PlanError(f"event key {_short(key)} is already owned by another DRA; refused")
        if live_ev is not None:
            if (str(live_ev.get("event_date")) != str(ev["iso_date"])
                    or not _same(live_ev.get("depth_min_m"), ev["depth_top_printed"])
                    or not _same(live_ev.get("depth_max_m"), ev["depth_bottom_printed"])
                    or live_ev.get("source_station_key") != f"{ns}:{ev['station_key']}"):
                raise PlanError(f"event key {_short(key)} exists with different content; reviewed correction required")
            continue
        plan.events.append({
            "source_event_key": key, "source_station_key": f"{ns}:{ev['station_key']}", "event_date": ev["iso_date"],
            "depth_min_m": None if ev["depth_top_printed"] is None else _num_text(_decimal(ev["depth_top_printed"], key)),
            "depth_max_m": None if ev["depth_bottom_printed"] is None else _num_text(_decimal(ev["depth_bottom_printed"], key)),
            "notes": _event_notes(ev)})

    stale_occ = sorted(set(snap.existing_occurrences) - set(plan.matched))
    stale_ev = sorted(set(snap.existing_event_keys) - {ident[k] for k in verify_events})
    stale_st = sorted(set(snap.existing_station_keys) - {f"{ns}:{k}" for k in used_stations})
    kept = ({p["occurrence"] for p in plan.positions_matched} | {p["source_occurrence_id"] for p in plan.positions_update})
    stale_pos = sorted(set(snap.existing_positions) - kept)
    if stale_occ or stale_ev or stale_st or stale_pos:
        raise PlanError("loaded rows no longer authorized by the current interchange / permission (reviewed retirement "
                        f"required): occurrences={stale_occ[:10]} events={stale_ev[:10]} stations={stale_st[:10]} "
                        f"positions={stale_pos[:10]}")

    # Cap: located-visible total WITHOUT this cohort's rows, plus every located station the cohort uses.
    if snap.located_visible_total + located_needed > CAP:
        raise PlanError(f"located visible samples {snap.located_visible_total} + {located_needed} of this cohort would "
                        f"exceed the {CAP}-row samples RPC cap (rows past the cap are silently truncated); paginate first")
    if snap.unlocated_total + unlocated_needed > CAP:
        raise PlanError(f"unlocated samples would exceed the {CAP}-row cap")
    if plan.create_dra and not plan.measurements and not plan.positions:
        raise PlanError("no loadable measurements or source positions: refusing to create an empty release-controlled "
                        f"DRA (deferred={len(plan.deferred)} held={len(plan.held)} not_granted={len(plan.not_granted)})")

    for lst, k in ((plan.samples, "source_station_key"), (plan.events, "source_event_key"),
                   (plan.measurements, "source_occurrence_id"), (plan.positions, "source_occurrence_id"),
                   (plan.positions_update, "source_occurrence_id")):
        lst.sort(key=lambda x, k=k: x[k])
    for lst in (plan.rejected, plan.deferred, plan.held, plan.not_granted, plan.review_candidates,
                plan.positions_matched):
        lst.sort(key=lambda x: x["occurrence"])
    _assert_plan_invariants(plan)
    return plan


def _validate_candidate(export: dict, export_sha256: str, manifest: dict, overlap_raw, binding_raw) -> tuple:
    validate_manifest(manifest)
    validate_export(export)
    if manifest["export_sha256"] != export_sha256:
        raise PlanError("interchange SHA256 does not match the manifest (hash-pinned input required)")
    validate_cross(export, manifest)
    overlap = validate_overlap_list(export, manifest, overlap_raw)
    binding = location_binding_proposal(export, manifest, binding_raw)
    return overlap, binding


def candidate_plan(export: dict, export_sha256: str, manifest: dict, snap: Snapshot, *,
                   overlap_raw: "bytes | None", binding_raw: "bytes | None") -> tuple[dict, str]:
    """The frozen candidate plan object and its SHA256 (what Aquatic pins as candidate.candidate_plan_sha256)."""
    overlap, binding = _validate_candidate(export, export_sha256, manifest, overlap_raw, binding_raw)
    obj = _build(export, export_sha256, manifest, cleared(snap), overlap, binding, None).candidate_json()
    return obj, sha256_bytes(canonical_json(obj))


def build_plan(export: dict, export_sha256: str, manifest: dict, snap: Snapshot, *,
               overlap_raw: "bytes | None", binding_raw: "bytes | None",
               permission_raw: "bytes | None" = None) -> Plan:
    """The plan. Without a permission: the candidate rows with PERMISSION_ABSENT (a dry run reports it; nothing can be
    written). With a permission: validated against the frozen candidate (including the live candidate plan SHA256),
    and the rows are the candidate's restricted to the granted scope, carrying the permission's refs."""
    overlap, binding = _validate_candidate(export, export_sha256, manifest, overlap_raw, binding_raw)
    cand_obj = _build(export, export_sha256, manifest, cleared(snap), overlap, binding, None).candidate_json()
    cand_sha = sha256_bytes(canonical_json(cand_obj))
    has_form_b = any(s["location"]["form"] == FORM_B for s in export["stations"])
    grant = None
    perm_info = None
    if permission_raw is not None:
        perm = loads_strict(permission_raw)
        candidate = {"cohort_id": export["cohort_id"], "manifest_sha256": manifest_sha256(manifest),
                     "interchange_sha256": export_sha256,
                     "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"],
                     "location_binding_proposal_sha256": binding["sha256"], "candidate_plan_sha256": cand_sha}
        grant = validate_permission(perm, candidate=candidate, manifest=manifest, overlap=overlap, binding=binding,
                                    has_form_b=has_form_b)
        perm_info = {"sha256": sha256_bytes(permission_raw), "response_id": grant["response_id"],
                     "granted_classes": sorted(grant["classes"]), "granted_origins": sorted(grant["origins"]),
                     "granted_scopes": sorted(grant["scopes"]), "unit_ack_ref": grant["unit_ack_ref"],
                     "binding_approval_ref": grant["binding_ref"], "overlap_adjudication_ref": grant["overlap_ref"]}
    plan = _build(export, export_sha256, manifest, snap, overlap, binding, grant)
    plan.candidate_plan_sha256 = cand_sha
    plan.permission = perm_info
    if grant is not None:
        _assert_conforms(plan, cand_obj, grant)
    refusals = []
    if grant is None:
        refusals.append({"code": PERMISSION_ABSENT,
                         "detail": "no Aquatic permission file (aquatic-retained-load-permission-v1) was given"})
    if not snap.schema_generalized:
        refusals.append({"code": SCHEMA_GENERALIZATION_ABSENT,
                         "detail": "the live CHECKs do not accept the retained origins / PRINTED_UNINTERPRETED / "
                                   "row-axis analyte ids (retained-cohort generalization migration not applied)"})
    if not snap.member_hidden_suppressed:
        refusals.append({"code": MEMBER_HIDDEN_SUPPRESSION_ABSENT,
                         "detail": "the live samples RPC does not carry the reviewed member-hidden suppression"})
    plan.write_refusals = refusals
    return plan


def _assert_conforms(plan: Plan, cand: dict, grant: dict) -> None:
    """Every row the applied plan writes is the candidate's row with the same key, refs aside (defense in depth)."""
    inv_disp = {v: k for k, v in grant["disposition_refs"].items()}
    inv_adj = {v: k for k, v in grant["adjudication_refs"].items()}

    def sym(row: dict) -> dict:
        out = dict(row)
        if "release_disposition_ref" in out:
            out["release_disposition_ref"] = f"{SYMBOLIC}disposition_refs.{inv_disp[out['release_disposition_ref']]}"
            out["source_adjudication_ref"] = f"{SYMBOLIC}adjudication_refs.{inv_adj[out['source_adjudication_ref']]}"
        return out
    for name, key in (("samples", "source_station_key"), ("events", "source_event_key"),
                      ("measurements", "source_occurrence_id"), ("positions", "source_occurrence_id")):
        cand_rows = {r[key]: r for r in cand[name]}
        for row in getattr(plan, name):
            if cand_rows.get(row[key]) != sym(row):
                raise PlanError(f"plan invariant violated: {name} row {_short(row[key])} is not the frozen candidate's")


def _invariant(cond: bool, what: str) -> None:
    if not cond:  # explicit raise, not assert: python -O must not strip the validator
        raise PlanError(f"plan invariant violated: {what}")


def _assert_plan_invariants(plan: Plan) -> None:
    for m in plan.measurements:
        _invariant(m["source_origin"] in ORIGINS and bool(m["source_adjudication_ref"] and m["release_disposition_ref"]),
                   "measurement origin / provenance")
        _invariant(m["qualifier"] is None and m["detection_limit"] is None and m["raw_value"] == m["value"]
                   and m["censored"] is False, "point row shape")
        _invariant(isinstance(m["unit"], str) and bool(m["unit"].strip()), "measurement unit present")
    for s in plan.samples:
        _invariant(s["classification"] == "unknown" and s["public"] is False, "sample state")
        _invariant((s["coordinate_state"] == "located") == (s["longitude"] is not None and s["latitude"] is not None
                                                            and s["coordinate_quality_tier"] is not None),
                   "sample location consistency")
    for k in {m["substance_key"] for m in plan.measurements}:
        if not plan.substances.get(k):
            raise PlanError(f"mapped substance {k} has no canonical catalog row in the snapshot")
    units: dict[str, set] = {}
    for m in plan.measurements:
        units.setdefault(m["substance_key"], set()).add(m["unit"])
    mixed = {k: sorted(v) for k, v in units.items() if len(v) > 1}
    if mixed:
        raise PlanError(f"mixed units within a substance: {mixed}")
    keys = ([p["source_occurrence_id"] for p in plan.positions] + [p["occurrence"] for p in plan.positions_matched]
            + [p["source_occurrence_id"] for p in plan.positions_update])
    _invariant(len(keys) == len(set(keys)), "one source position per occurrence")
    measured = sorted([m["source_occurrence_id"] for m in plan.measurements] + list(plan.matched))
    measured_pos = sorted([p["source_occurrence_id"] for p in plan.positions if p["position_kind"] == "MEASURED"]
                          + [p["occurrence"] for p in plan.positions_matched if p["position_kind"] == "MEASURED"]
                          + [p["source_occurrence_id"] for p in plan.positions_update])
    _invariant(measured == measured_pos, "every planned or matched measurement has exactly one MEASURED position")
    planned = {m["source_occurrence_id"]: m for m in plan.measurements}
    for p in plan.positions + plan.positions_update:
        kind = p["position_kind"]
        _invariant(kind in KINDS, "position kind")
        _invariant(p["source_origin"] in ORIGINS, "position origin")
        _invariant(isinstance(p["printed_text"], str) and bool(p["printed_text"].strip()), "printed text")
        if kind == "PRINTED_UNINTERPRETED":
            _invariant(p["printed_threshold"] is None and p["substance_key"] is None, "uninterpreted row shape")
        elif kind == "PRINTED_LESS_THAN":
            _invariant(p["printed_text"].startswith("<") and p["printed_threshold"] is not None
                       and Decimal(p["printed_threshold"]) >= 0 and p["printed_unit"] is not None
                       and p["substance_key"] is None, "printed-less-than row shape")
        else:
            _invariant(p["printed_threshold"] is None, "measured row shape")
            m = planned.get(p["source_occurrence_id"])
            if m is not None:
                _invariant(all(p[k] == m[k] for k in ("substance_key", "source_event_key", "source_origin",
                                                      "source_adjudication_ref", "release_disposition_ref")),
                           "MEASURED position equals its measurement (substance, event, provenance)")
        if p["substance_key"] is not None and not plan.substances.get(p["substance_key"]):
            raise PlanError(f"position substance {p['substance_key']} has no canonical catalog row in the snapshot")
