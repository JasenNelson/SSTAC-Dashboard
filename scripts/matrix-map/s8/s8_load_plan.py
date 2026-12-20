"""Pure planning for the S8 Aquatic R2 loader (plan r29b section 6, 6a). No database access.

Input 1 -- a HELD staging interchange (schema "s8-held-staging-interchange/v1"). Per the Aquatic
response AQ-S8-ADMIN-STAGING-EVIDENCE-20261208 (SHA256 d20d9ef6...), this is NOT a consumer-release
typed export: it carries CONSUMER_HOLD, typed_export NONE, NOT_NORMALIZED and NOT_ASSESSED, keeps the
original interpretation role, raw identifiers and candidate line bindings, and keeps every approval
separate (an interchange's existence implies no approval). Input 2 -- an operator manifest reviewed
with the exact load. Input 3 -- a DB snapshot (s8_aquatic_load.py). Output -- a deterministic plan
whose SHA256 binds the exact input digests, the mapped catalog rows and every planned row.

Policy (owner-approved S8 ADMIN-ONLY STAGING path + Aquatic response, 2026-12-08):
  * dedicated private release-controlled DRA; never a shared/public DRA (6a.5, 6a.6);
  * members never see held S8 counts or ids: refused unless the live samples RPC suppression exists;
  * A3 only: every station is INSERTED 'unlocated'; located stations deferred (A2a/T4 out of scope). A hash-pinned
    Aquatic location correction (manifest.location_correction + the correction file) changes only the EXPECTED live
    identity of the stations it binds (an approximate site centroid, written by the separately reviewed correction
    write, never by this loader); a bound station absent from the database is refused;
  * N1 (coverage contract r14, 2026-12-13): every loaded position is one matrix_map.source_positions row.
    kind_of() decides MEASURED / NOT_ANALYZED / PRINTED_LESS_THAN / DEFERRED (event/station deferral
    first). NOT_ANALYZED is never a measurement: it is a position only with the interchange's
    na_record_permission_ref; a BOUND without B4 becomes a PRINTED_LESS_THAN position (printed number,
    detection-limit meaning NOT established) only with printed_threshold_representation_ref; both need
    d1_destination_ref. Every planned or matched measurement has exactly one MEASURED position;
  * BOUND + LESS_THAN is never a detection-limit conclusion: bounds load only if the interchange
    records B4 ESTABLISHED and the manifest authorizes it (r29b section 6); otherwise none load;
  * statistics mode S3 on the DRA; exact source-backed day dates only, never undated or invented;
  * event identity binds source document + sample + lab + date + depth, never the station label alone;
  * no substance creation; analyte ids are source-local until an approved catalog mapping exists;
  * S8-to-S8 replay by key + provenance + content; non-S8 site matches held as review candidates;
  * reconciliation: rows already loaded must be re-authorized by the current interchange;
  * D1 (owner, 2026-12-19): an optional, mirrored disposition_scopes map lets one cumulative interchange carry S8
    records (S8 origins, existing refs and notes, byte-identical rows) and RETAINED-scope records (RETAINED_* origins,
    their own release and coverage refs, a required approved row_note in place of BASIS_NOTE, and a required verbatim
    unit and raw_basis per record) on the same DRA. Absent, valid legacy inputs behave exactly as before, and a record
    carrying raw_basis is refused (see S8_SCOPE).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

SCHEMA = "s8-held-staging-interchange/v1"
MANIFEST_SCHEMA = "s8-load-manifest/v2"
HEX64 = re.compile(r"^[0-9a-f]{64}\Z")  # \Z: "$" would also accept a trailing newline
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ORIGINS = {"S8_NEW", "REUSED_S6", "REUSED_S7"}
ROLES = {"POINT", "BOUND", "NOT_ANALYZED"}
# Application role -> original interpretation role that must accompany it (Aquatic Q1).
ORIGINAL_ROLE = {"POINT": "MEASUREMENT", "BOUND": "BOUND", "NOT_ANALYZED": "NOT_ANALYZED"}
HOLD_FLAGS = {"consumer_hold": "CONSUMER_HOLD", "typed_export": "NONE",
              "normalization": "NOT_NORMALIZED", "scientific_acceptance": "NOT_ASSESSED"}
MEMBER_HIDDEN_DENIED = "DENIED_MUST_SUPPRESS_BEFORE_LOAD"
BASIS_NOTE = ("basis: not established in retained S8 evidence; method: not established in "
              "retained S8 evidence; fraction: not established in retained S8 evidence")
CLASSIFICATION = ("unknown", "data_unknown", "not established in S8 evidence", None)
CAP = 5000
# N1 position kinds (matrix_map.source_positions.position_kind) and the DEFERRED planner outcome.
KINDS = ("MEASURED", "NOT_ANALYZED", "PRINTED_LESS_THAN")
DEFERRED = "DEFERRED"
# Aquatic refs carried in interchange approvals and mirrored (equal) in the manifest; null when absent.
COVERAGE_REFS = ("d1_destination_ref", "na_record_permission_ref", "printed_threshold_representation_ref")
# Owner decision D1 (route S, 2026-12-19): an OPTIONAL disposition-scope map, carried in interchange approvals and
# mirrored (equal) in the manifest as "disposition_scopes". Absent: valid legacy inputs plan, hash and write exactly as
# before, and a record carrying raw_basis (a retained-scope field) is refused.
# Present: every record belongs to exactly one scope by its source table identity (source_position page + printed
# table label); the S8 scope keeps ORIGINS and the existing single refs (staging_disposition.ref, the approvals
# COVERAGE_REFS), so S8 rows plan and replay byte-identically, and its records never carry raw_basis; every other scope
# is a RETAINED scope with its own release_disposition_ref, optional COVERAGE_REFS and a required row_note, admits
# only RETAINED_ORIGINS (allowed by the source_origin CHECKs of migration 20261217120000), and its records need a
# non-blank unit and raw_basis as printed.
S8_SCOPE = "S8"
RETAINED_ORIGINS = {"RETAINED_BATCH_REUSE", "RETAINED_DIRECT"}
SCOPE_ID = re.compile(r"^[A-Z][A-Z0-9_]{0,31}\Z")
RETAINED_SCOPE_KEYS = {"source_tables", "release_disposition_ref", "row_note", *COVERAGE_REFS}
# Q7 round (owner, 2026-12-19): a retained-scope row never carries BASIS_NOTE (its blanket "fraction: not established"
# would erase a reported fraction label). Its notes are instead, in this fixed order: the kind prefix (positions), the
# scope's approved row_note, then the record's exact printed table label, raw unit and raw basis, verbatim. Nothing
# table-specific is known to code: any reported-fraction wording lives only in the approved row_note.
ROW_NOTE_REQUIRED_PHRASE = "not established in retained S8 evidence"
FRACTION_NEGATIONS = ("not established", "unestablished", "not been established", "unknown", "not known",
                      "not reported")


def blanket_fraction_claim(note: str) -> bool:
    """A LINT, not the control: the authoritative control is the approved, hash-bound row_note itself. Normalized
    (casefold, '-' as a space, whitespace collapsed) and split into clauses on ';' and '.' only (never on commas, so a
    listed limitation stays one clause), a clause naming fraction(s) together with any FRACTION_NEGATIONS phrase, in
    either order, is a blanket fraction claim."""
    text = " ".join(note.casefold().replace("-", " ").split())
    for clause in re.split(r"[;.]", text):
        names_fraction = bool({"fraction", "fractions"} & set(re.findall(r"[a-z]+", clause)))
        if names_fraction and any(n in clause for n in FRACTION_NEGATIONS):
            return True
    return False


NO_CATALOG_MAPPING = "NO_CATALOG_MAPPING"  # literal catalog_mapping_ref of a positions-only packet (14.1)
# Aquatic location-evidence correction: the only accepted shape. The values come
# from the hash-pinned file; nothing here is a literal list of stations or coordinates.
LOCATION_CORRECTION_SCHEMA = "aquatic-s8-location-evidence-correction-v1"
LOCATION_CORRECTION_VERDICT = "SUPPORTED_RETAINED_REGISTRY_SITE_CENTROID_BINDING"
LOCATED_CENTROID = {"coordinate_state": "located", "coordinate_source": "bc_csr_centroid",
                    "coordinate_quality_tier": "medium", "srid": 4326, "location_kind": "APPROXIMATE_SITE_CENTROID"}
# Live sample columns that are NULL on an unlocated S8 station (checked when the snapshot carries them).
UNLOCATED_NULL_FIELDS = ("coordinate_quality_tier", "source_site_id", "longitude", "latitude", "notes")
POSITION_NOTE = {
    "MEASURED": BASIS_NOTE,
    "NOT_ANALYZED": "not analyzed as printed in the source; " + BASIS_NOTE,
    "PRINTED_LESS_THAN": "printed less-than threshold: detection-limit meaning not established; " + BASIS_NOTE,
}
# The kind prefixes of POSITION_NOTE (POSITION_NOTE[k] == KIND_PREFIX[k] + BASIS_NOTE), reused for retained-scope rows.
KIND_PREFIX = {"MEASURED": "", "NOT_ANALYZED": "not analyzed as printed in the source; ",
               "PRINTED_LESS_THAN": "printed less-than threshold: detection-limit meaning not established; "}
# Lineage of a position: never changes, also not in the PRINTED_LESS_THAN -> MEASURED correction.
POSITION_LINEAGE = ("source_event_key", "source_table_id", "source_table_label", "source_analyte_id",
                    "printed_analyte", "printed_text", "printed_unit", "source_position", "original_line_sha256")
# Mass-fraction units normalized to mg/kg before any cross-source numeric comparison (owner rule:
# always normalize units). Unknown unit strings are compared verbatim (never silently converted).
UNIT_TO_MG_PER_KG = {"mg/kg": Decimal("1"), "ppm": Decimal("1"), "ug/g": Decimal("1"),
                     "ug/kg": Decimal("0.001"), "ppb": Decimal("0.001"), "ng/g": Decimal("0.001"),
                     "ng/kg": Decimal("0.000001"), "mg/g": Decimal("1000"), "g/kg": Decimal("1000")}


def normalized_quantity(unit: Any, number: Any) -> tuple[str, Decimal]:
    u = str(unit or "").strip().lower().replace(" ", "")
    n = Decimal(str(number))
    factor = UNIT_TO_MG_PER_KG.get(u)
    if factor is None:
        return (f"raw:{u}", n)
    return ("mg/kg", (n * factor).normalize())


class PlanError(ValueError):
    """Fatal: the whole operation is refused (nothing may be written)."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _req(obj: dict, key: str, ctx: str) -> Any:
    if not isinstance(obj, dict) or key not in obj or obj[key] is None or obj[key] == "":
        raise PlanError(f"{ctx}: missing required field '{key}'")
    return obj[key]


def _is_calendar_date(text: Any) -> bool:
    if not text or not DATE_RE.match(str(text)):
        return False
    try:
        datetime.date.fromisoformat(str(text))
    except ValueError:
        return False
    return True


def _decimal(text: Any, ctx: str) -> Decimal:
    try:
        d = Decimal(str(text))
    except (InvalidOperation, ValueError) as exc:
        raise PlanError(f"{ctx}: not a number: {text!r}") from exc
    if not d.is_finite() or d < 0:
        raise PlanError(f"{ctx}: number must be finite and >= 0: {text!r}")
    return d


# ------------------------------------------------------------------------------------------
# Validation of inputs
# ------------------------------------------------------------------------------------------
# L2 drafts mark every decision Aquatic (or the catalog owner) has not yet made with a literal
# AQUATIC_PENDING_* value, and draft files carry a draft_status starting with DRAFT. Presence-only
# checks would accept those strings as refs, so any such value, anywhere in either input, refuses the
# whole operation (Leg 1a C1 review P2-1). Keys are scanned as well as values.
PENDING_MARKER = "AQUATICPENDING"  # compared after dropping case and every non-alphanumeric char


def _has_marker(text: str) -> bool:
    # Unicode-aware: only non-alphanumeric characters are dropped, so a letter such as an accented
    # E between the two words prevents a match (codex luna C1 R1 P2).
    return PENDING_MARKER in "".join(ch for ch in text.upper() if ch.isalnum())


def _short(text: str) -> str:
    # Never echo long held source text into an error message.
    return repr(text if len(text) <= 60 else text[:57] + "...")


def _refuse_placeholders(obj: Any, ctx: str) -> None:
    if isinstance(obj, dict):
        if "draft_status" in obj:
            status = obj["draft_status"]
            if not isinstance(status, str) or status.strip().upper().startswith("DRAFT"):
                raise PlanError(f"{ctx}: draft_status {_short(str(status))} marks a non-loadable draft")
        for k, v in obj.items():
            if isinstance(k, str) and _has_marker(k):
                raise PlanError(f"{ctx}: unresolved placeholder key {_short(k)}")
            _refuse_placeholders(v, f"{ctx}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _refuse_placeholders(v, f"{ctx}[{i}]")
    elif isinstance(obj, str) and _has_marker(obj):
        raise PlanError(f"{ctx}: unresolved placeholder value {_short(obj)}")


def _no_duplicate_members(pairs: list) -> dict:
    out: dict = {}
    for k, v in pairs:
        if k in out:
            raise PlanError(f"duplicate JSON member {_short(str(k))}: refused (a later value would hide the first)")
        out[k] = v
    return out


def _no_nonstandard_constant(name: str) -> Any:
    raise PlanError(f"non-standard JSON constant {name} refused")


def loads_strict(data: "bytes | str") -> Any:
    """Parse an interchange or manifest. json.loads keeps only the LAST of duplicate object members,
    which would let a clean duplicate hide a placeholder or a DRAFT status from the scan below
    (codex luna C1 R1 P1), so duplicates (and NaN/Infinity) are refused instead."""
    return json.loads(data, object_pairs_hook=_no_duplicate_members, parse_constant=_no_nonstandard_constant)


def validate_manifest(m: dict) -> None:
    _refuse_placeholders(m, "manifest")
    if m.get("schema") != MANIFEST_SCHEMA:
        raise PlanError(f"manifest: schema must be {MANIFEST_SCHEMA}")
    _req(m, "operation_key", "manifest")
    for k in ("export_sha256", "aquatic_response_sha256"):
        if not HEX64.match(str(_req(m, k, "manifest"))):
            raise PlanError(f"manifest: {k} must be 64 lowercase hex")
    disp = _req(m, "staging_disposition", "manifest")
    _req(disp, "ref", "manifest.staging_disposition")
    if disp.get("audience") != "admin_staging":
        raise PlanError("manifest: only audience 'admin_staging' is supported (no member release)")
    if disp.get("statistics_mode") != "S3":
        raise PlanError("manifest: staging statistics_mode must be 'S3' (owner-approved path)")
    if disp.get("member_hidden_metadata") != MEMBER_HIDDEN_DENIED:
        raise PlanError(f"manifest: staging_disposition.member_hidden_metadata must be {MEMBER_HIDDEN_DENIED} "
                        "(Aquatic response: members never see held S8 counts or ids)")
    bs = _req(m, "bound_semantics", "manifest")
    if bs.get("detection_limit_established") not in (True, False):
        raise PlanError("manifest: bound_semantics.detection_limit_established must be true or false")
    if bs.get("detection_limit_established") and not bs.get("ref"):
        raise PlanError("manifest: bound_semantics.ref required when detection limit is established")
    if bs.get("load_bounds_authorized") not in (True, False):
        raise PlanError("manifest: bound_semantics.load_bounds_authorized must be true or false")
    dra = _req(m, "dra", "manifest")
    if not UUID_RE.match(str(_req(dra, "id", "manifest.dra"))):
        raise PlanError("manifest: dra.id must be a lowercase UUID")
    for k in ("title", "citation", "release_control_ref", "consumer_hold_ref", "release_caveat"):
        _req(dra, k, "manifest.dra")
    if "site_id" not in dra:
        raise PlanError("manifest: dra.site_id must be present (null when the site join is not established)")
    # Aquatic Q7: an empty narrow same-site screen never clears duplicates on its own. Every load
    # names the adjudicated live-overlap disposition AND hash-pins the L2 candidate list it covers,
    # whether or not a site_id is established.
    ovl = _req(m, "overlap_disposition_ref", "manifest")
    if not isinstance(ovl, str) or not ovl.strip():
        raise PlanError("manifest: overlap_disposition_ref must be a non-blank string")
    if not HEX64.match(str(_req(m, "overlap_candidate_list_sha256", "manifest"))):
        raise PlanError("manifest: overlap_candidate_list_sha256 must be 64 lowercase hex "
                        "(hash-pinned L2 live-overlap candidate list)")
    # notes are not projected by fetch_measurements_for_samples, so the visible caveat must carry the
    # analytical-basis gap (plan D-S) unless Aquatic establishes the basis.
    if "not established in retained S8 evidence" not in str(dra["release_caveat"]) and not disp.get("basis_established_ref"):
        raise PlanError("manifest: dra.release_caveat must state that basis/method/fraction are not established "
                        "in retained S8 evidence (or cite staging_disposition.basis_established_ref)")
    # N1 14.1: substance_map = {}, occurrence_bindings = {} and catalog_mapping_ref = null (or the literal
    # NO_CATALOG_MAPPING) are accepted here only as SHAPES; validate_bindings (cross-document, kind_of())
    # refuses them unless the operation has no MEASURED record and no display_only binding.
    smap = m.get("substance_map")
    if not isinstance(smap, dict):
        raise PlanError("manifest: substance_map must be an object analyte_id -> substance key")
    for a, k in smap.items():
        if not isinstance(k, str) or not k.strip():
            raise PlanError(f"manifest: substance_map[{_short(str(a))}] must be a non-blank substance key")
    if "catalog_mapping_ref" not in m:
        raise PlanError("manifest: missing required field 'catalog_mapping_ref' (null only for a positions-only packet)")
    cmr = m["catalog_mapping_ref"]
    if cmr is not None and (not isinstance(cmr, str) or not cmr.strip()):
        raise PlanError("manifest: catalog_mapping_ref must be a non-blank string or null")
    # Per-record catalog binding (Aquatic C1 routing decision: each occurrence needs its own exact binding;
    # a decision for one record is never extended silently to another). Every loaded or replayed row must
    # name its own mapping ref and qualification; the planner writes both into that row's notes.
    binds = m.get("occurrence_bindings")
    if not isinstance(binds, dict):
        raise PlanError("manifest: occurrence_bindings must be an object occurrence_id -> binding")
    for occ_id, b in binds.items():
        for f in ("catalog_mapping_ref", "route_to_key", "qualification"):
            if not isinstance(b, dict) or not isinstance(b.get(f), str) or not b[f].strip():
                raise PlanError(f"manifest: occurrence_bindings[{_short(str(occ_id))}].{f} must be a non-blank string")
        if not HEX64.match(str(b.get("decision_sha256"))):
            raise PlanError(f"manifest: occurrence_bindings[{_short(str(occ_id))}].decision_sha256 must be 64 lowercase hex")
        # N1 9.6: a NOT_ANALYZED / PRINTED_LESS_THAN occurrence takes only display_only: true bindings.
        if "display_only" in b and not isinstance(b["display_only"], bool):
            raise PlanError(f"manifest: occurrence_bindings[{_short(str(occ_id))}].display_only must be true or false")
    _validate_ref_shapes(m, "manifest")
    # A prior overlap screen is not evergreen (Aquatic C1 review PCB_R5): every manifest pins the fresh
    # read-only rerun it was built against, so the plan hash binds it.
    # overlap_recheck_sha256 pins the exact query file the loader re-runs inside the write transaction.
    for k in ("overlap_fresh_snapshot_sha256", "overlap_substantive_sha256", "overlap_recheck_sha256"):
        if not HEX64.match(str(_req(m, k, "manifest"))):
            raise PlanError(f"manifest: {k} must be 64 lowercase hex (fresh read-only overlap rerun)")
    if not re.match(r"^[0-9a-f]{40}\Z", str(_req(m, "loader_git_sha", "manifest"))):
        raise PlanError("manifest: loader_git_sha must be a 40-char lowercase commit id")
    # Optional: a hash-pinned Aquatic location-evidence correction (validated against the file in build_plan).
    if "location_correction" in m:
        lc = m["location_correction"]
        if (not isinstance(lc, dict) or set(lc) != {"sha256", "ref"} or not HEX64.match(str(lc.get("sha256")))
                or not isinstance(lc.get("ref"), str) or not lc["ref"].strip()):
            raise PlanError("manifest: location_correction must be {sha256: 64 lowercase hex, ref: non-blank string}")
        if dra.get("site_id") is None:
            raise PlanError("manifest: a location_correction requires dra.site_id (the corrected site)")
    if "disposition_scopes" in m:  # optional (D1); absent keeps this validation unchanged
        _validate_scopes_shape(m["disposition_scopes"], "manifest.disposition_scopes")


def validate_export(e: dict) -> None:
    _refuse_placeholders(e, "interchange")
    if e.get("schema") != SCHEMA:
        raise PlanError(f"interchange: schema must be {SCHEMA}")
    hold = _req(e, "hold", "interchange")
    for k, v in HOLD_FLAGS.items():
        if hold.get(k) != v:
            raise PlanError(f"interchange: hold.{k} must be {v} (held staging interchange, not a release)")
    b = _req(e, "boundaries", "interchange")
    if sorted(b.get("audience") or []) != ["admin", "matrix_admin"]:
        raise PlanError("interchange: boundaries.audience must be exactly admin + matrix_admin")
    if b.get("statistics_mode") != "S3":
        raise PlanError("interchange: boundaries.statistics_mode must be S3")
    if b.get("member_hidden_metadata") != MEMBER_HIDDEN_DENIED:
        raise PlanError(f"interchange: boundaries.member_hidden_metadata must be {MEMBER_HIDDEN_DENIED}")
    ap = _req(e, "approvals", "interchange")
    for k in ("extraction_fidelity_ref", "staging_policy_ack_ref"):
        _req(ap, k, "interchange.approvals")
    if ap.get("load_permission") not in (True, False):
        raise PlanError("interchange: approvals.load_permission must be true or false")
    # A bare boolean is not evidence: a granted permission must name the Aquatic disposition that grants
    # it, so the grant is bound through the interchange SHA256 into the manifest and the plan.
    if ap["load_permission"] is True:
        ref = ap.get("load_permission_ref")
        if not isinstance(ref, str) or not ref.strip():
            raise PlanError("interchange: approvals.load_permission_ref is required when load_permission is true")
    if ap.get("b4") not in ("ESTABLISHED", "NOT_ESTABLISHED"):
        raise PlanError("interchange: approvals.b4 must be ESTABLISHED or NOT_ESTABLISHED")
    _validate_ref_shapes(ap, "interchange.approvals")
    scope_table = None  # D1: (page, table label) -> disposition scope id; None when no scopes are declared
    if "disposition_scopes" in ap:
        _validate_scopes_shape(ap["disposition_scopes"], "interchange.approvals.disposition_scopes")
        scope_table = _scope_table(e)
    scopes_used: set[str] = set()
    src = _req(e, "source_document", "interchange")
    if not HEX64.match(str(_req(src, "sha256", "interchange.source_document"))):
        raise PlanError("interchange: source_document.sha256 must be 64 lowercase hex")
    seen: dict[str, set] = {"station": set(), "event": set(), "occ": set(), "identity": set()}
    cells: dict[tuple, str] = {}         # (page, table label, row_index, column) -> occurrence_id (13.1)
    table_ids: dict[str, str] = {}       # source_table_id -> table label (12.1a)
    page_labels: dict[tuple, str] = {}   # (page, label without case/whitespace) -> label (13.2)
    column_labels: dict[tuple, str] = {}  # (source_table_id, source_analyte_id) -> printed label (contract 6)
    for st in _req(e, "stations", "interchange"):
        k = _req(st, "station_key", "interchange.station")
        if k in seen["station"]:
            raise PlanError(f"interchange: duplicate station_key {k}")
        seen["station"].add(k)
        _req(st, "station_label", f"interchange.station {k}")
        loc = _req(st, "location", f"interchange.station {k}")
        if loc.get("state") not in ("unlocated", "located"):
            raise PlanError(f"interchange.station {k}: location.state must be unlocated|located")
    for ev in _req(e, "events", "interchange"):
        k = _req(ev, "event_key", "interchange.event")
        if k in seen["event"]:
            raise PlanError(f"interchange: duplicate event_key {k}")
        seen["event"].add(k)
        if _req(ev, "station_key", f"interchange.event {k}") not in seen["station"]:
            raise PlanError(f"interchange.event {k}: unknown station_key")
        for f in ("sample_label", "lab_id", "printed_date", "date_basis", "precision",
                  "depth_top_printed", "depth_bottom_printed", "depth_unit", "depth_reference"):
            _req(ev, f, f"interchange.event {k}")
        if ev["depth_unit"] != "m" or ev["depth_reference"] != "below ground surface":
            raise PlanError(f"interchange.event {k}: depth must be metres below ground surface (mbgs)")
        top = _decimal(ev["depth_top_printed"], f"interchange.event {k}")
        bottom = _decimal(ev["depth_bottom_printed"], f"interchange.event {k}")
        if top > bottom:
            raise PlanError(f"interchange.event {k}: inverted depth range (top {top} > bottom {bottom})")
        ident = event_identity(src["sha256"], ev)
        if ident in seen["identity"]:
            raise PlanError(f"interchange.event {k}: duplicate sample/lab/date/depth identity")
        seen["identity"].add(ident)
    for r in _req(e, "records", "interchange"):
        k = _req(r, "occurrence_id", "interchange.record")
        if k in seen["occ"]:
            raise PlanError(f"interchange: duplicate occurrence_id {k}")
        seen["occ"].add(k)
        ctx = f"interchange.record {k}"
        if _req(r, "event_key", ctx) not in seen["event"]:
            raise PlanError(f"{ctx}: unknown event_key")
        if _req(r, "role", ctx) not in ROLES:
            raise PlanError(f"{ctx}: role must be one of {sorted(ROLES)}")
        if _req(r, "original_role", ctx) != ORIGINAL_ROLE[r["role"]]:
            raise PlanError(f"{ctx}: original_role must be {ORIGINAL_ROLE[r['role']]} for role {r['role']}")
        allowed = ORIGINS if scope_table is None else ORIGINS | RETAINED_ORIGINS  # per scope: checked below
        if _req(r, "origin", ctx) not in allowed:
            raise PlanError(f"{ctx}: origin must be one of {sorted(allowed)}")
        for f in ("adjudication_ref", "analyte_id", "printed_analyte", "candidate_id", "candidate_input"):
            _req(r, f, ctx)
        if not isinstance(r.get("original_line_number"), int) or r["original_line_number"] < 1:
            raise PlanError(f"{ctx}: original_line_number must be a positive integer")
        if not HEX64.match(str(_req(r, "original_line_sha256", ctx))):
            raise PlanError(f"{ctx}: original_line_sha256 must be 64 lowercase hex")
        pos = _req(r, "source_position", ctx)
        for f in ("page", "table", "row_index", "physical_column_index"):
            if f not in pos or pos[f] is None:
                raise PlanError(f"{ctx}: source_position.{f} is required")
        # N1 13.2: typed source position (it becomes the stored lineage and the table/analyte ids).
        if not isinstance(pos["table"], str) or not pos["table"].strip():
            raise PlanError(f"{ctx}: source_position.table must be a non-blank string")
        if not _is_int(pos["page"]) or pos["page"] < 1:
            raise PlanError(f"{ctx}: source_position.page must be an integer >= 1")
        for f in ("row_index", "physical_column_index"):
            if not _is_int(pos[f]) or pos[f] < 0:
                raise PlanError(f"{ctx}: source_position.{f} must be an integer >= 0")
        _check_cell_and_labels(src["sha256"], r, cells, table_ids, page_labels, column_labels, ctx)
        if scope_table is None and "raw_basis" in r:  # legacy S8 records never carry it: refused, never discarded
            raise PlanError(f"{ctx}: raw_basis is carried only by retained-scope records (this interchange declares "
                            "no disposition_scopes)")
        if scope_table is not None:
            sid = _record_scope(r, scope_table)  # refuses a record whose source table is in no declared scope
            scope_origins = ORIGINS if sid == S8_SCOPE else RETAINED_ORIGINS
            if r["origin"] not in scope_origins:
                raise PlanError(f"{ctx}: origin {r['origin']} is not allowed in disposition scope {sid} "
                                f"(allowed: {sorted(scope_origins)})")
            if sid == S8_SCOPE:
                if "raw_basis" in r:  # S8 records keep their frozen evidence; raw_basis is a retained-scope field
                    raise PlanError(f"{ctx}: raw_basis is carried only by retained-scope records")
            else:
                for f in ("unit", "raw_basis"):  # verbatim, written into the row notes (Q7 round)
                    if not isinstance(r.get(f), str) or not r[f].strip():
                        raise PlanError(f"{ctx}: a retained-scope record needs a non-blank {f} as printed")
            scopes_used.add(sid)
        if r["origin"] == "REUSED_S7":
            _req(r, "accepted_interpretation_input", ctx)
            if not HEX64.match(str(_req(r, "derivative_line_sha256", ctx))):
                raise PlanError(f"{ctx}: derivative_line_sha256 must be 64 lowercase hex")
        if r["role"] == "NOT_ANALYZED":
            if r.get("number") not in (None, "") or r.get("bound_kind"):
                raise PlanError(f"{ctx}: NOT_ANALYZED carries no number or bound")
            # N1 9.5: the verbatim printed text (e.g. "NA") reaches the plan hash through the position row.
            if not isinstance(r.get("printed_text"), str) or not r["printed_text"].strip():
                raise PlanError(f"{ctx}: NOT_ANALYZED requires a non-blank printed_text (verbatim)")
            continue
        _req(r, "unit", ctx)
        _req(r, "printed_text", ctx)
        _decimal(_req(r, "number", ctx), ctx)
        if r["role"] == "BOUND" and r.get("bound_kind") != "LESS_THAN":
            raise PlanError(f"{ctx}: BOUND requires bound_kind LESS_THAN")
        if r["role"] == "POINT" and r.get("bound_kind"):
            raise PlanError(f"{ctx}: POINT must not carry bound_kind")
    if scope_table is not None:
        unused = sorted(set(ap["disposition_scopes"]) - scopes_used)
        if unused:
            raise PlanError(f"interchange: disposition scope(s) {unused} declared but carry no record (refused)")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _validate_ref_shapes(obj: dict, ctx: str) -> None:
    for k in COVERAGE_REFS:
        v = obj.get(k)
        if v is not None and (not isinstance(v, str) or not v.strip()):
            raise PlanError(f"{ctx}: {k} must be a non-blank string or absent/null")


def _validate_scopes_shape(scopes: Any, ctx: str) -> None:
    """D1 shape of a disposition_scopes object (interchange approvals or manifest; the two must be equal). The S8 scope
    names only its source tables (its refs stay the existing single-valued ones); a retained scope also names its own
    non-blank release_disposition_ref (distinct across scopes), optional COVERAGE_REFS and a required row_note (with
    the required phrase, no BASIS_NOTE, no blanket fraction claim). Every (page, table) pair belongs to one scope."""
    if not isinstance(scopes, dict) or S8_SCOPE not in scopes or len(scopes) < 2:
        raise PlanError(f"{ctx}: must be an object with the {S8_SCOPE} scope and at least one retained scope")
    seen: set[tuple] = set()
    release_refs: dict[str, str] = {}  # normalized release ref -> retained scope id
    for sid, s in scopes.items():
        sctx = f"{ctx}.{_short(str(sid))}"
        if not isinstance(sid, str) or not SCOPE_ID.match(sid):
            raise PlanError(f"{sctx}: scope id must match {SCOPE_ID.pattern}")
        if not isinstance(s, dict):
            raise PlanError(f"{sctx}: must be an object")
        if sid == S8_SCOPE:
            if set(s) != {"source_tables"}:
                raise PlanError(f"{sctx}: the {S8_SCOPE} scope names only source_tables (its refs are the existing "
                                "staging_disposition.ref and approvals refs)")
        else:
            extra = sorted(set(s) - RETAINED_SCOPE_KEYS)
            if extra:
                raise PlanError(f"{sctx}: unknown field(s) {extra}")
            ref = s.get("release_disposition_ref")
            if not isinstance(ref, str) or not ref.strip():
                raise PlanError(f"{sctx}: release_disposition_ref must be a non-blank string")
            # Pairwise DISTINCT, as the retained permission contract requires of disposition refs
            # (retained/PERMISSION_SCHEMA.md disposition_refs; retained_load_plan.py "must be distinct per scope"),
            # compared without surrounding whitespace or case like the S8-ref check in validate_coverage_refs.
            norm = ref.strip().casefold()
            if norm in release_refs:
                raise PlanError(f"{sctx}: release_disposition_ref is shared with scope {release_refs[norm]} "
                                "(one ref per retained scope)")
            release_refs[norm] = sid
            note = s.get("row_note")
            if not isinstance(note, str) or not note.strip():
                raise PlanError(f"{sctx}: row_note must be a non-blank string (the approved retained-row note)")
            if ROW_NOTE_REQUIRED_PHRASE not in note:
                raise PlanError(f"{sctx}: row_note must state '{ROW_NOTE_REQUIRED_PHRASE}'")
            if BASIS_NOTE in note or blanket_fraction_claim(note):
                raise PlanError(f"{sctx}: row_note must not assert that fraction is not established (blanket claim)")
            _validate_ref_shapes(s, sctx)
        tables = s.get("source_tables")
        if not isinstance(tables, list) or not tables:
            raise PlanError(f"{sctx}: source_tables must be a non-empty list")
        for t in tables:
            if (not isinstance(t, dict) or set(t) != {"page", "table"} or not _is_int(t["page"]) or t["page"] < 1
                    or not isinstance(t["table"], str) or not t["table"].strip()):
                raise PlanError(f"{sctx}: each source_tables entry must be {{page: integer >= 1, table: non-blank "
                                "string}")
            # Keyed like the N1 13.2 label rule (case and whitespace dropped), so two scopes can never claim the
            # same printed table through a spelling variant.
            key = (t["page"], _norm_label(t["table"]))
            if key in seen:
                raise PlanError(f"{sctx}: source table page {t['page']} is named twice (one scope per table)")
            seen.add(key)


def _scope_table(interchange: dict) -> "dict[tuple, str] | None":
    """(page, printed table label) -> disposition scope id, from interchange approvals; None without scopes (D1)."""
    scopes = interchange["approvals"].get("disposition_scopes")
    if scopes is None:
        return None
    return {(t["page"], t["table"]): sid for sid, s in scopes.items() for t in s["source_tables"]}


def _record_scope(record: dict, scope_table: dict) -> str:
    pos = record["source_position"]
    sid = scope_table.get((pos["page"], pos["table"]))
    if sid is None:
        raise PlanError(f"interchange.record {record['occurrence_id']}: source table on page {pos['page']} is in no "
                        "declared disposition scope (refused)")
    return sid


def record_scope(record: dict, interchange: dict) -> tuple[str, dict]:
    """(scope id, the object whose refs govern the record). Without scopes, or in the S8 scope: (S8, the interchange
    approvals), i.e. exactly the existing single-valued refs, so S8 rows are unchanged. A retained scope: its own entry
    (release_disposition_ref + optional COVERAGE_REFS + row_note). A record in no declared scope is refused."""
    ap = interchange["approvals"]
    table = _scope_table(interchange)
    sid = S8_SCOPE if table is None else _record_scope(record, table)
    return sid, (ap if sid == S8_SCOPE else ap["disposition_scopes"][sid])


def release_disposition_ref(record: dict, interchange: dict, manifest: dict) -> str:
    """S8 scope (or no scopes): manifest staging_disposition.ref, as before. Retained scope: that scope's own ref."""
    sid, refs = record_scope(record, interchange)
    return manifest["staging_disposition"]["ref"] if sid == S8_SCOPE else refs["release_disposition_ref"]


def retained_row_note(record: dict, interchange: dict) -> str | None:
    """None for the S8 scope or without scopes (BASIS_NOTE stays, byte-identical). A retained-scope record: its scope's
    approved row_note, then its exact printed table label, raw unit and raw basis (verbatim, fixed order)."""
    sid, refs = record_scope(record, interchange)
    if sid == S8_SCOPE:
        return None
    return (f"{refs['row_note']}; table as printed: {record['source_position']['table']}; "
            f"raw unit as printed: {record['unit']}; raw basis as printed: {record['raw_basis']}")


def source_table_id(namespace: str, page: int, table_label: str) -> str:
    """N1 12.1: '<source-document-sha256>:p<page>:t<first 16 hex of sha256(utf-8 label exactly as printed)>'.
    Derived only from interchange fields, so the same table yields the same id across interchanges."""
    return f"{namespace}:p{page}:t{sha256_bytes(table_label.encode('utf-8'))[:16]}"


def source_analyte_id(physical_column_index: int) -> str:
    return f"s8:col:{physical_column_index}"


def _norm_label(label: str) -> str:
    return re.sub(r"\s+", "", label).lower()


def _check_cell_and_labels(ns: str, r: dict, cells: dict, table_ids: dict, page_labels: dict,
                           column_labels: dict, ctx: str, loaded: bool = False) -> None:
    """N1 12.1 / 13.1 / 13.2 / contract 6 label rule, for one record (or one loaded position, loaded=True).
    Refuses: two different occurrences in one cell; two different labels with one table id; two labels on one
    page differing only by case or whitespace; two printed analyte labels in one source analyte column."""
    pos = r["source_position"]
    page, label, row, col = pos["page"], pos["table"], pos["row_index"], pos["physical_column_index"]
    occ = r["occurrence_id"]
    where = "against already-loaded positions" if loaded else "within the operation"
    cell = (page, label, row, col)
    if cells.get(cell, occ) != occ:
        raise PlanError(f"{ctx}: source cell page {page} row {row} column {col} already holds another "
                        f"occurrence {where} (refused)")
    cells[cell] = occ
    tid = source_table_id(ns, page, label)
    if table_ids.get(tid, label) != label:
        raise PlanError(f"{ctx}: two different table labels map to source_table_id {tid} {where}")
    table_ids[tid] = label
    norm = (page, _norm_label(label))
    if page_labels.get(norm, label) != label:
        raise PlanError(f"{ctx}: table labels on page {page} differ only by case or whitespace {where}")
    page_labels[norm] = label
    column = (tid, source_analyte_id(col))
    if column_labels.get(column, r["printed_analyte"]) != r["printed_analyte"]:
        raise PlanError(f"{ctx}: source analyte column {column[1]} of table {tid} carries two printed labels "
                        f"{where} (one printed label per column)")
    column_labels[column] = r["printed_analyte"]


def _event_deferrals(export: dict) -> dict[str, str]:
    """Event/station deferral, decided FIRST for every kind (contract 6)."""
    deferred_stations = {s["station_key"]: "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE"
                         for s in export["stations"] if s["location"]["state"] != "unlocated"}
    out: dict[str, str] = {}
    for ev in export["events"]:
        if ev["station_key"] in deferred_stations:
            out[ev["event_key"]] = deferred_stations[ev["station_key"]]
        elif (not _is_calendar_date(ev.get("iso_date")) or ev.get("date_basis") != "source"
              or ev.get("precision") != "day"):
            out[ev["event_key"]] = "NO_SOURCE_BACKED_EXACT_DATE"
    return out


def bounds_authorized(export: dict, manifest: dict) -> bool:
    bs = manifest["bound_semantics"]
    return bool(bs["detection_limit_established"] and bs["load_bounds_authorized"]
                and export["approvals"]["b4"] == "ESTABLISHED")


def kind_of(record: dict, interchange: dict, manifest: dict, *, _deferrals: dict | None = None,
            _bounds_ok: bool | None = None) -> tuple[str, str | None]:
    """N1 10.6 / 11.2 / 12.5: the ONE decision used by validate_bindings, unbound_mapped_occurrences and
    build_plan. Returns (kind, deferral reason): MEASURED, NOT_ANALYZED, PRINTED_LESS_THAN or DEFERRED."""
    deferrals = _event_deferrals(interchange) if _deferrals is None else _deferrals
    if record["event_key"] in deferrals:
        return DEFERRED, deferrals[record["event_key"]]
    # D1: the record's own scope refs; without scopes (or in the S8 scope) exactly the approvals refs as before.
    sid, ap = record_scope(record, interchange)
    retained = sid != S8_SCOPE
    role = record["role"]
    if role == "NOT_ANALYZED":
        if ap.get("na_record_permission_ref"):
            return "NOT_ANALYZED", None
        return DEFERRED, "NA_PERMISSION_ABSENT"
    if role == "BOUND":
        # B4 (bound_semantics + approvals.b4) is the S8 scope's single value: it never makes a RETAINED-scope bound a
        # measurement (fail closed; such a bound loads only as PRINTED_LESS_THAN under its own scope's ref).
        if not retained and (bounds_authorized(interchange, manifest) if _bounds_ok is None else _bounds_ok):
            return "MEASURED", None
        if ap.get("printed_threshold_representation_ref"):
            return "PRINTED_LESS_THAN", None
        return DEFERRED, "BOUND_B4_OR_DISPOSITION_UNRESOLVED"
    return "MEASURED", None


def _kinds(export: dict, manifest: dict) -> dict[str, tuple[str, str | None]]:
    deferrals = _event_deferrals(export)
    bounds_ok = bounds_authorized(export, manifest)
    return {r["occurrence_id"]: kind_of(r, export, manifest, _deferrals=deferrals, _bounds_ok=bounds_ok)
            for r in export["records"]}


def printed_threshold(record: dict, ctx: str) -> Decimal:
    """N1 9.5: a PRINTED_LESS_THAN record's printed text starts with '<' and the number after it (surrounding
    spaces ignored) equals the record's number, else the whole operation is refused. No DB parsing."""
    text = record.get("printed_text")
    if not isinstance(text, str) or not text.startswith("<"):
        raise PlanError(f"{ctx}: a PRINTED_LESS_THAN record's printed_text must start with '<'")
    try:
        printed = Decimal(text[1:].strip())
    except (InvalidOperation, ValueError) as exc:
        raise PlanError(f"{ctx}: printed_text after '<' is not a number") from exc
    number = _decimal(record.get("number"), ctx)
    if not printed.is_finite() or printed != number:
        raise PlanError(f"{ctx}: printed threshold {_short(text)} does not equal the record number {number}")
    return number


def validate_coverage_refs(export: dict, manifest: dict) -> None:
    """Refs are carried in interchange approvals and mirrored, equal, in the manifest (contract 6); a
    NOT_ANALYZED or PRINTED_LESS_THAN permission needs the N1 destination ref (d1, section 15.1)."""
    ap = export["approvals"]
    for k in COVERAGE_REFS:
        if ap.get(k) != manifest.get(k):
            raise PlanError(f"approvals.{k} does not match the manifest (refs are carried in the interchange and "
                            "mirrored in the manifest)")
    if (ap.get("na_record_permission_ref") or ap.get("printed_threshold_representation_ref")) \
            and not ap.get("d1_destination_ref"):
        raise PlanError("a NOT_ANALYZED or PRINTED_LESS_THAN permission requires approvals.d1_destination_ref "
                        "(source_positions accepted as the N1 destination)")
    # D1 disposition scopes: mirrored exactly, like the single refs; nothing more is checked when both are absent.
    if ("disposition_scopes" in ap) != ("disposition_scopes" in manifest) \
            or ap.get("disposition_scopes") != manifest.get("disposition_scopes"):
        raise PlanError("approvals.disposition_scopes does not match manifest.disposition_scopes (scope refs are "
                        "carried in the interchange and mirrored in the manifest)")
    for sid, s in (ap.get("disposition_scopes") or {}).items():
        if sid == S8_SCOPE:
            continue
        if (s.get("na_record_permission_ref") or s.get("printed_threshold_representation_ref")) \
                and not s.get("d1_destination_ref"):
            raise PlanError(f"disposition scope {sid}: a NOT_ANALYZED or PRINTED_LESS_THAN permission requires the "
                            "scope's own d1_destination_ref")
        # Compared without surrounding whitespace or case, so a spelling variant of the S8 ref cannot pass as new.
        if s["release_disposition_ref"].strip().casefold() == manifest["staging_disposition"]["ref"].strip().casefold():
            raise PlanError(f"disposition scope {sid}: release_disposition_ref repeats the S8 staging_disposition.ref "
                            "(a retained scope carries the ref Aquatic issues for it)")


def validate_bindings(export: dict, manifest: dict) -> None:
    """Cross-document check of the manifest's per-occurrence catalog bindings against the interchange. It
    plans no rows; build_plan runs it before the load-permission refusal, and the validate mode and the C1
    builder run it too, so a candidate pinned for adjudication is already internally consistent.
    N1: also the mirrored coverage refs, the 14.1 catalog requirements and the 9.5 threshold equality."""
    validate_coverage_refs(export, manifest)
    binds = manifest["occurrence_bindings"]
    smap = manifest["substance_map"]
    records = {r["occurrence_id"]: r for r in export["records"]}
    kinds = _kinds(export, manifest)
    unknown = sorted(set(binds) - set(records))
    if unknown:
        raise PlanError(f"manifest: occurrence_bindings name occurrence(s) not in the interchange: "
                        f"{[_short(str(u)) for u in unknown[:5]]}")
    for occ_id, b in binds.items():  # every binding, whether or not its row loads this time
        r = records[occ_id]
        kind = kinds[occ_id][0]
        if kind == "DEFERRED":
            # 11.2: a binding on a record that writes nothing this time (event/station-deferred, or a BOUND without
            # B4 or threshold permission) is optional and unused; unused_bindings() reports it. Never refused here.
            continue
        if b.get("display_only") is True:
            # 9.6 / 12.5(b): display-only bindings label a coverage record; never a measurement's binding.
            if r["role"] == "POINT" or kind == "MEASURED":
                raise PlanError(f"occurrence_bindings[{_short(occ_id)}]: a display_only binding on a MEASURED "
                                "record is refused (a measurement needs its catalog binding)")
            mapped = smap.get(r["analyte_id"])
            if mapped is not None and b["route_to_key"] != mapped:
                raise PlanError(f"occurrence_bindings[{_short(occ_id)}].route_to_key does not match the "
                                "substance_map key for its analyte")
            continue
        if r["role"] == "NOT_ANALYZED" or kind == "PRINTED_LESS_THAN":
            raise PlanError(f"occurrence_bindings[{_short(occ_id)}]: a NOT_ANALYZED or PRINTED_LESS_THAN record "
                            "is never loaded as a measurement; only a display_only binding is accepted")
        if b["route_to_key"] != smap.get(r["analyte_id"]):
            raise PlanError(f"occurrence_bindings[{_short(occ_id)}].route_to_key does not match the "
                            "substance_map key for its analyte")
    # 14.1: empty catalog inputs only for a positions-only packet.
    has_measured = any(k == "MEASURED" for k, _ in kinds.values())
    # A display_only binding on a DEFERRED record is unused (11.2): it never sets the display requirement.
    has_display = any(b.get("display_only") is True and kinds[o][0] != "DEFERRED" for o, b in binds.items())
    cmr = manifest["catalog_mapping_ref"]
    no_catalog = cmr is None or cmr == NO_CATALOG_MAPPING
    if has_measured:
        if not smap:
            raise PlanError("manifest: substance_map must be non-empty when the operation has a MEASURED record")
        if no_catalog:
            raise PlanError("manifest: catalog_mapping_ref is required when the operation has a MEASURED record")
        if not binds:
            raise PlanError("manifest: occurrence_bindings must be non-empty when the operation has a MEASURED record")
        # Every MEASURED occurrence needs its own binding: a packet missing one is refused whole, never partially loaded
        # (contract 11.2 / 14.1; Aquatic: each occurrence needs its own exact binding).
        missing = unbound_mapped_occurrences(export, manifest)  # mapped MEASURED records without their binding
        if missing:
            raise PlanError(f"manifest: MEASURED occurrence(s) without a per-occurrence binding: "
                            f"{[_short(str(x)) for x in missing[:5]]} (the whole operation is refused)")
    if has_display and no_catalog:
        raise PlanError("manifest: catalog_mapping_ref is required when a display_only binding exists")
    for occ_id, (kind, _) in kinds.items():
        if kind == "PRINTED_LESS_THAN":
            printed_threshold(records[occ_id], f"interchange.record {occ_id}")


def unbound_mapped_occurrences(export: dict, manifest: dict) -> list[str]:
    """N1 11.2: records whose kind is MEASURED and whose analyte IS mapped in substance_map (so they would load)
    but which carry no per-occurrence binding. build_plan rejects each such row (MAPPING_REF_MISSING); the
    offline validate mode and the C1 builder treat any of them as an incomplete manifest. A binding is optional
    (display_only) for NOT_ANALYZED / PRINTED_LESS_THAN and optional and unused for every DEFERRED record."""
    binds = manifest["occurrence_bindings"]
    kinds = _kinds(export, manifest)
    return sorted(r["occurrence_id"] for r in export["records"]
                  if kinds[r["occurrence_id"]][0] == "MEASURED" and r["analyte_id"] in manifest["substance_map"]
                  and r["occurrence_id"] not in binds)


def unused_bindings(export: dict, manifest: dict) -> list[str]:
    """Bindings on DEFERRED records: accepted, unused this time, reported (10.6 / 11.2)."""
    kinds = _kinds(export, manifest)
    return sorted(o for o in manifest["occurrence_bindings"] if kinds.get(o, (None,))[0] == DEFERRED)


def display_binding_keys(export: dict, manifest: dict) -> list[str]:
    """Catalog keys named by display_only bindings that are USED this time (never a DEFERRED record's, 11.2)."""
    kinds = _kinds(export, manifest)
    return sorted({b["route_to_key"] for o, b in manifest["occurrence_bindings"].items()
                   if b.get("display_only") is True and kinds.get(o, ("DEFERRED",))[0] != "DEFERRED"})


def _finite_float(v: Any) -> bool:
    return isinstance(v, float) and v == v and v not in (float("inf"), float("-inf"))


def location_expectations(export: dict, manifest: dict, correction_raw: "bytes | None") -> dict[str, dict]:
    """The expected live identity of every station the manifest's hash-pinned location correction binds, keyed by the
    stored source_station_key. {} when the manifest pins none (then a correction file is refused). Offline; refuses on
    any mismatch between the pin, the file, the interchange and the manifest. The values come only from the file."""
    pin = manifest.get("location_correction")
    if pin is None:
        if correction_raw is not None:
            raise PlanError("a location correction file was given but the manifest does not pin one (location_correction)")
        return {}
    if correction_raw is None:
        raise PlanError("the manifest pins a location correction: its file is required (--location-correction)")
    if sha256_bytes(correction_raw) != pin["sha256"]:
        raise PlanError("location correction file does not match manifest.location_correction.sha256")
    doc = loads_strict(correction_raw)
    if not isinstance(doc, dict):
        raise PlanError("location correction: not a JSON object")
    dra = doc.get("dra") or {}
    site = dra.get("site_id")
    ns = export["source_document"]["sha256"]
    if (doc.get("schema") != LOCATION_CORRECTION_SCHEMA or doc.get("reference") != pin["ref"]
            or doc.get("verdict") != LOCATION_CORRECTION_VERDICT):
        raise PlanError("location correction: schema / reference / verdict is not the pinned Aquatic correction")
    if (dra.get("id") != manifest["dra"]["id"] or dra.get("evidence_supported") is not True or not _is_int(site)
            or site < 1 or str(site) != str(manifest["dra"]["site_id"])):
        raise PlanError("location correction: dra.id / evidence_supported / site_id does not match the manifest DRA")
    if (doc.get("source_document") or {}).get("sha256") != ns:
        raise PlanError("location correction: source_document.sha256 is not the interchange's source document")
    binds = doc.get("station_bindings")
    if not isinstance(binds, list) or not binds or doc.get("station_count") != len(binds):
        raise PlanError("location correction: station_bindings must be a non-empty list of station_count entries")
    stations = {s["station_key"]: s for s in export["stations"]}
    events = {e["event_key"]: e for e in export["events"]}
    out: dict[str, dict] = {}
    for b in binds:
        if not isinstance(b, dict):
            raise PlanError("location correction: a station binding is not an object")
        sk = b.get("station_key")
        ctx = f"location correction binding {_short(str(sk))}"
        st, ev = stations.get(sk), events.get(b.get("event_key"))
        if st is None or f"{ns}:{sk}" in out:
            raise PlanError(f"{ctx}: station absent from the interchange or bound twice")
        if (b.get("station_label") != st["station_label"] or ev is None or ev["station_key"] != sk
                or b.get("sample_label") != ev["sample_label"]):
            raise PlanError(f"{ctx}: station label / event / sample label differ from the interchange")
        if st["location"]["state"] != "unlocated":
            # The correction overlays a sealed A3 (unlocated) interchange station; it never authenticates an
            # interchange-located (A2a, deferred) station.
            raise PlanError(f"{ctx}: the interchange station is not 'unlocated'")
        coords = b.get("coordinates")
        if (not isinstance(coords, list) or len(coords) != 2 or not all(_finite_float(c) for c in coords)
                or not (-180 <= coords[0] <= 180 and -90 <= coords[1] <= 90)
                or b.get("geometry_wkt") != f"POINT({coords[0]!r} {coords[1]!r})"):
            raise PlanError(f"{ctx}: coordinates / geometry_wkt are not one finite longitude-latitude point")
        if any(b.get(k) != v for k, v in LOCATED_CENTROID.items()) or b.get("source_site_id") != site:
            raise PlanError(f"{ctx}: not a located, medium-tier bc_csr_centroid binding (SRID 4326) at the DRA site")
        note = b.get("provenance_note")
        if not isinstance(note, str) or not note.strip():
            raise PlanError(f"{ctx}: provenance_note must be a non-blank string")
        out[f"{ns}:{sk}"] = {"coordinate_state": "located", "coordinate_source": "bc_csr_centroid",
                             "coordinate_quality_tier": "medium", "source_site_id": site,
                             "longitude": coords[0], "latitude": coords[1], "notes": note}
    return out


def event_identity(namespace: str, ev: dict) -> str:
    """Stored source_event_key: source document + exact sample/lab/date/depth identity (Aquatic Q1).
    Never merges events by station label alone."""
    parts = [ev.get("sample_label"), ev.get("lab_id"), ev.get("iso_date") or ev.get("printed_date"),
             ev.get("depth_top_printed"), ev.get("depth_bottom_printed"), ev.get("depth_reference")]
    return f"{namespace}:evt:{sha256_bytes(canonical_json([str(p) for p in parts]))[:32]}"


# ------------------------------------------------------------------------------------------
# Snapshot (DB facts) -- produced by s8_aquatic_load.read_snapshot
# ------------------------------------------------------------------------------------------
@dataclass
class Snapshot:
    dra: dict | None                       # live row of manifest DRA id, or None
    active_grants_on_dra: int
    dra_foreign_rows: int                  # rows/aggregates under the DRA not from this namespace
    substances: dict[str, str]             # key -> id
    existing_station_keys: dict[str, dict]
    existing_event_keys: dict[str, dict]
    existing_occurrences: dict[str, dict]  # source_occurrence_id -> projected row
    site_non_s8_rows: list[dict]           # non-S8 measurements at the site: date, substance_key, unit, value, dl
    unlocated_total: int
    substance_rows: dict[str, dict] = field(default_factory=dict)  # key -> canonical catalog row
    member_hidden_suppressed: bool = False  # live samples RPC excludes release-controlled DRAs
    # N1: source_occurrence_id -> projected loaded position (plan-row fields + measurement_occurrence)
    existing_positions: dict[str, dict] = field(default_factory=dict)


@dataclass
class Plan:
    operation_key: str
    namespace: str
    dra: dict
    inputs: dict = field(default_factory=dict)
    substances: dict = field(default_factory=dict)
    samples: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    measurements: list[dict] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    deferred: list[dict] = field(default_factory=list)
    review_candidates: list[dict] = field(default_factory=list)
    na_coverage: list[str] = field(default_factory=list)
    create_dra: bool = False
    # N1 source positions: rows to INSERT (new, or the MEASURED backfill of a loaded measurement), loaded
    # positions replay-matched in full, PRINTED_LESS_THAN -> MEASURED lifecycle corrections (UPDATE), and
    # bindings on DEFERRED records (accepted, unused, reported).
    positions: list[dict] = field(default_factory=list)
    positions_matched: list[dict] = field(default_factory=list)
    positions_update: list[dict] = field(default_factory=list)
    unused_bindings: list[str] = field(default_factory=list)

    def counts(self) -> dict:
        by_kind = {k: sum(1 for p in self.positions if p["position_kind"] == k) for k in KINDS}
        return {
            "samples_insert": len(self.samples), "events_insert": len(self.events),
            "measurements_insert": len(self.measurements), "pre_existing_matched": len(self.matched),
            "rejected": len(self.rejected), "deferred": len(self.deferred),
            "review_candidates": len(self.review_candidates), "na_coverage": len(self.na_coverage),
            "create_dra": self.create_dra,
            "positions_insert": len(self.positions),
            "positions_insert_measured": by_kind["MEASURED"],
            "positions_insert_not_analyzed": by_kind["NOT_ANALYZED"],
            "positions_insert_printed_less_than": by_kind["PRINTED_LESS_THAN"],
            "positions_matched": len(self.positions_matched), "positions_update": len(self.positions_update),
            "unused_bindings": len(self.unused_bindings),
        }

    def to_json(self) -> dict:
        # inputs + substances make the approved hash bind the exact interchange, manifest, Aquatic
        # response and catalog rows, not only the generated rows (sol R2 P1/P2).
        return {"operation_key": self.operation_key, "namespace": self.namespace, "dra": self.dra,
                "inputs": self.inputs, "substances": self.substances,
                "create_dra": self.create_dra, "samples": self.samples, "events": self.events,
                "measurements": self.measurements, "matched": sorted(self.matched),
                "rejected": self.rejected, "deferred": self.deferred,
                "review_candidates": self.review_candidates, "na_coverage": sorted(self.na_coverage),
                "positions": self.positions, "positions_matched": self.positions_matched,
                "positions_update": self.positions_update, "unused_bindings": sorted(self.unused_bindings),
                "counts": self.counts()}

    def sha256(self) -> str:
        return sha256_bytes(canonical_json(self.to_json()))


def _num_text(d: Decimal) -> str:
    return format(d.normalize(), "f") if d == d.to_integral() else format(d, "f")


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except InvalidOperation:
        return str(a) == str(b)


def _check_dra(m: dict, snap: Snapshot) -> bool:
    """Returns True when the DRA must be created. Raises on any identity/visibility mismatch."""
    want = m["dra"]
    live = snap.dra
    if live is None:
        return True
    if live.get("is_deleted"):
        raise PlanError("DRA exists but is soft-deleted: a reviewed restore or a new identity is required")
    if live.get("public") is not False:
        raise PlanError("DRA is public: public-DRA writes need a registered member release (6a.6); refused")
    expected = {"title": want["title"], "citation": want["citation"],
                "site_id": None if want["site_id"] is None else str(want["site_id"]),
                "bnrrm_doc_id": None, "release_control_ref": want["release_control_ref"],
                "consumer_hold_ref": want["consumer_hold_ref"], "statistics_mode": "S3",
                "release_caveat": want["release_caveat"]}
    for k, v in expected.items():
        if live.get(k) != v:
            raise PlanError(f"DRA identity mismatch on '{k}': live {live.get(k)!r} != manifest {v!r}")
    if snap.dra_foreign_rows:
        raise PlanError(f"DRA holds {snap.dra_foreign_rows} row(s) not from this cohort's manifests")
    return False


def _position_row(ns: str, r: dict, kind: str, event_key: str, substance_key: str | None, disp_ref: str,
                  bind: dict | None, retained_note: str | None = None) -> dict:
    """One planned matrix_map.source_positions row (N1 contract 2). MEASURED: substance and provenance equal to
    the measurement's. NOT_ANALYZED / PRINTED_LESS_THAN: source-local (substance NULL) unless an explicit
    display_only per-occurrence binding exists."""
    pos = r["source_position"]
    occ = f"{ns}:{r['occurrence_id']}"
    notes = POSITION_NOTE[kind] if retained_note is None else KIND_PREFIX[kind] + retained_note
    if bind is not None and bind.get("display_only") is True:
        notes += (f"; catalog binding (display only): {bind['catalog_mapping_ref']} "
                  f"(decision sha256 {bind['decision_sha256']}); {bind['qualification']}")
    interpretation = None
    if r["origin"] == "REUSED_S7":
        interpretation = (f"{r['accepted_interpretation_input']} "
                          f"(derivative line sha256 {r['derivative_line_sha256']})")
    return {
        "source_occurrence_id": occ, "source_event_key": event_key, "position_kind": kind,
        "source_table_id": source_table_id(ns, pos["page"], pos["table"]), "source_table_label": pos["table"],
        "source_analyte_id": source_analyte_id(pos["physical_column_index"]),
        "printed_analyte": r["printed_analyte"], "substance_key": substance_key,
        "printed_text": r["printed_text"],
        "printed_threshold": _num_text(printed_threshold(r, occ)) if kind == "PRINTED_LESS_THAN" else None,
        "printed_unit": None if kind == "NOT_ANALYZED" else r["unit"],
        "source_origin": r["origin"], "source_adjudication_ref": r["adjudication_ref"],
        "release_disposition_ref": disp_ref, "interpretation_ref": interpretation,
        "source_position": {"page": pos["page"], "table": pos["table"], "row_index": pos["row_index"],
                            "physical_column_index": pos["physical_column_index"]},
        "original_line_sha256": r["original_line_sha256"], "notes": notes,
    }


def _position_same(existing: dict, row: dict) -> bool:
    """Full-field equality of a loaded position with the planned row (numbers compared as numbers)."""
    for k, v in row.items():
        if k == "printed_threshold":
            if not _same(existing.get(k), v):
                return False
        elif existing.get(k) != v:
            return False
    if row["position_kind"] == "MEASURED" and existing.get("measurement_occurrence") != row["source_occurrence_id"]:
        return False
    return True


def _place_position(plan: Plan, snap: Snapshot, row: dict, ev_key: str, used_events: set, matched_events: set,
                    *, new_measurement: bool = False) -> None:
    """Insert, replay-match, or (only for a newly planned measurement) apply the reviewed PRINTED_LESS_THAN ->
    MEASURED lifecycle correction. Any other difference from a loaded position refuses the whole operation."""
    occ = row["source_occurrence_id"]
    existing = snap.existing_positions.get(occ)
    if existing is None:
        plan.positions.append(row)
        used_events.add(ev_key)
        return
    if new_measurement:
        if (existing.get("position_kind") == "PRINTED_LESS_THAN" and row["position_kind"] == "MEASURED"
                and all(existing.get(k) == row[k] for k in POSITION_LINEAGE)):
            plan.positions_update.append(row)
            matched_events.add(ev_key)
            return
        raise PlanError(f"loaded source position {occ} cannot take a new measurement (only a PRINTED_LESS_THAN "
                        "position with unchanged lineage may become MEASURED); reviewed correction required")
    if _position_same(existing, row):
        plan.positions_matched.append({"occurrence": occ, "position_kind": row["position_kind"]})
        matched_events.add(ev_key)
        return
    raise PlanError(f"loaded source position {occ} differs from the current interchange "
                    "(stale coverage; reviewed correction required)")


def build_plan(export: dict, export_sha256: str, manifest: dict, snap: Snapshot,
               location_correction_raw: "bytes | None" = None) -> Plan:
    validate_manifest(manifest)
    validate_export(export)
    if manifest["export_sha256"] != export_sha256:
        raise PlanError("interchange SHA256 does not match the manifest (hash-pinned input required)")
    if not snap.member_hidden_suppressed:
        raise PlanError("the live fetch_samples_with_hidden_summary does not suppress release-controlled DRAs "
                        "from the member hidden summary; apply the reviewed suppression before any load")
    validate_bindings(export, manifest)
    located = location_expectations(export, manifest, location_correction_raw)  # {} without a pinned correction
    ap = export["approvals"]
    if ap["load_permission"] is not True:
        raise PlanError("the interchange does not grant load permission (approvals.load_permission)")
    binds = manifest["occurrence_bindings"]
    for k in ("overlap_disposition_ref", "overlap_candidate_list_sha256"):
        if not ap.get(k):
            raise PlanError(f"the interchange must carry approvals.{k} (adjudicated, hash-pinned overlap list)")
        if ap[k] != manifest[k]:
            raise PlanError(f"approvals.{k} does not match the manifest; the overlap adjudication must be the same")
    if snap.active_grants_on_dra:
        raise PlanError(f"DRA has {snap.active_grants_on_dra} active private grant(s); refused")
    create = _check_dra(manifest, snap)

    ns = export["source_document"]["sha256"]
    smap = manifest["substance_map"]
    display_keys = display_binding_keys(export, manifest)
    for k in display_keys:  # N1 12.5(c) / 13.3
        if k not in snap.substances:
            raise PlanError(f"a display_only binding names substance key {_short(k)} that is absent from the "
                            "catalog (refused; no substance is ever created)")
    catalog_keys = sorted(set(smap.values()) | set(display_keys))
    inputs = {"interchange_sha256": export_sha256,
              "manifest_sha256": sha256_bytes(canonical_json(manifest)),
              "aquatic_response_sha256": manifest["aquatic_response_sha256"],
              "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"]}
    inputs.update({k: ap.get(k) for k in COVERAGE_REFS})  # null when absent
    if "location_correction" in manifest:  # only when pinned: plans without a correction hash exactly as before
        inputs["location_correction_sha256"] = manifest["location_correction"]["sha256"]
    if "disposition_scopes" in manifest:  # D1, only when declared: plans without scopes hash exactly as before
        inputs["disposition_scopes"] = manifest["disposition_scopes"]
        inputs["s8_release_disposition_ref"] = manifest["staging_disposition"]["ref"]  # S8 rows are checked against it
    plan = Plan(operation_key=manifest["operation_key"], namespace=ns, dra=manifest["dra"], create_dra=create,
                inputs=inputs, substances={k: snap.substance_rows.get(k) for k in catalog_keys})

    stations = {s["station_key"]: s for s in export["stations"]}
    events = {e["event_key"]: e for e in export["events"]}
    ident = {k: event_identity(ns, e) for k, e in events.items()}
    deferrals = _event_deferrals(export)
    bounds_ok = bounds_authorized(export, manifest)

    # N1 12.1 / 13.1 / 13.2 / label rule against positions already loaded under this namespace (the in-operation
    # checks ran in validate_export).
    cells: dict = {}
    table_ids: dict = {}
    page_labels: dict = {}
    column_labels: dict = {}
    for occ_key, lp in sorted(snap.existing_positions.items()):
        loaded = {"occurrence_id": occ_key.split(":", 1)[1], "source_position": lp["source_position"],
                  "printed_analyte": lp["printed_analyte"]}
        _check_cell_and_labels(ns, loaded, cells, table_ids, page_labels, column_labels,
                               f"loaded position {_short(occ_key)}", loaded=True)
    for r in export["records"]:
        _check_cell_and_labels(ns, r, cells, table_ids, page_labels, column_labels,
                               f"interchange.record {r['occurrence_id']}", loaded=True)

    # Index non-S8 site rows for the 6a.4(b) check (only when the site join is established).
    site_index: dict[tuple, list] = {}
    for row in snap.site_non_s8_rows:
        for num in (row.get("value"), row.get("detection_limit")):
            if num is None:
                continue
            k = (str(row.get("event_date")), row.get("substance_key"), *normalized_quantity(row.get("unit"), num))
            site_index.setdefault(k, []).append(row)

    used_events: set[str] = set()
    matched_events: set[str] = set()
    for r in export["records"]:
        occ = f"{ns}:{r['occurrence_id']}"
        ev_key = r["event_key"]
        kind, reason = kind_of(r, export, manifest, _deferrals=deferrals, _bounds_ok=bounds_ok)
        disp_ref = release_disposition_ref(r, export, manifest)  # D1: S8 scope / no scopes -> staging ref as before
        rnote = retained_row_note(r, export)  # None for S8 scope / no scopes: notes exactly as before
        bind = binds.get(r["occurrence_id"])
        if r["role"] == "NOT_ANALYZED":
            plan.na_coverage.append(occ)  # every NA record, written or not (13.3)
        if kind == DEFERRED:
            # Deferral first for every kind; a deferred position writes nothing and stays counted.
            plan.deferred.append({"occurrence": occ, "reason": reason, "role": r["role"]})
            if bind is not None:
                plan.unused_bindings.append(occ)
            continue
        if kind != "MEASURED":
            # NOT_ANALYZED / PRINTED_LESS_THAN: never a measurement; source-local unless display-bound.
            sub = bind["route_to_key"] if bind is not None else None
            _place_position(plan, snap, _position_row(ns, r, kind, ident[ev_key], sub, disp_ref, bind, rnote),
                            ev_key, used_events, matched_events)
            continue
        sub_key = smap.get(r["analyte_id"])
        if not sub_key:
            plan.rejected.append({"occurrence": occ, "reason": "UNMAPPED_ANALYTE"})
            continue
        if sub_key not in snap.substances:
            plan.rejected.append({"occurrence": occ, "reason": "SUBSTANCE_NOT_IN_CATALOG"})
            continue
        if bind is None:
            plan.rejected.append({"occurrence": occ, "reason": "MAPPING_REF_MISSING"})
            continue
        number = _decimal(r["number"], occ)
        ev = events[ev_key]
        is_bound = r["role"] == "BOUND"
        row = {
            "source_occurrence_id": occ, "source_event_key": ident[ev_key],
            "substance_key": sub_key, "medium": "sediment", "value": _num_text(number),
            "unit": r["unit"], "raw_unit": r["unit"],
            "raw_value": None if is_bound else _num_text(number),
            "detection_limit": _num_text(number) if is_bound else None,
            "qualifier": "<" if is_bound else None, "censored": is_bound,
            "notes": (f"printed: {r['printed_text']}; analyte as printed: {r['printed_analyte']}; "
                      f"original role: {r['original_role']}; candidate: {r['candidate_id']} "
                      f"({r['candidate_input']} line {r['original_line_number']} "
                      f"sha256 {r['original_line_sha256']}); {BASIS_NOTE if rnote is None else rnote}; "
                      f"catalog mapping: {bind['catalog_mapping_ref']} (decision sha256 {bind['decision_sha256']}); "
                      f"{bind['qualification']}"),
            "source_origin": r["origin"], "source_adjudication_ref": r["adjudication_ref"],
            "release_disposition_ref": disp_ref,
        }
        pos_row = _position_row(ns, r, "MEASURED", ident[ev_key], sub_key, disp_ref, None, rnote)
        existing = snap.existing_occurrences.get(occ)
        if existing is not None:
            fields = [k for k in row if k not in ("substance_key",)]
            same = all(_same(existing.get(k), row[k]) if k in ("value", "raw_value", "detection_limit")
                       else existing.get(k) == row[k] for k in fields)
            same = same and existing.get("substance_key") == sub_key
            if same:
                plan.matched.append(occ)
                matched_events.add(ev_key)  # its event/station/DRA content is verified below (6a.4a)
                # Replay-match its MEASURED position, or BACKFILL it (C1 / PCB4 loaded before the migration).
                _place_position(plan, snap, pos_row, ev_key, used_events, matched_events)
            else:
                plan.rejected.append({"occurrence": occ, "reason": "SOURCE_KEY_CONFLICT_CONTENT_DIFFERS"})
            continue
        hits = site_index.get((str(ev["iso_date"]), sub_key, *normalized_quantity(r["unit"], number)), [])
        if hits:
            # All S8 stations are unidentified (A3), so no hit can be a same-station hard conflict:
            # every hit is held out as a review candidate for Aquatic adjudication.
            plan.review_candidates.append({"occurrence": occ, "matches": len(hits),
                                           "reason": "NON_S8_SITE_MATCH_REVIEW"})
            continue
        plan.measurements.append(row)
        used_events.add(ev_key)
        _place_position(plan, snap, pos_row, ev_key, used_events, matched_events, new_measurement=True)

    verify_events = used_events | matched_events
    used_stations = {events[k]["station_key"] for k in verify_events}
    for sk in sorted(used_stations):
        key = f"{ns}:{sk}"
        st = stations[sk]
        live_st = snap.existing_station_keys.get(key)
        corrected = located.get(key)
        if live_st is not None:
            expected = {"station_id": st["station_label"], "display_name": st["station_label"],
                        "source_dra_id": manifest["dra"]["id"],
                        "coordinate_state": "unlocated", "coordinate_source": "not_located",
                        "classification": CLASSIFICATION[0], "classification_source": CLASSIFICATION[1],
                        "classification_rationale": CLASSIFICATION[2], "classification_confidence": CLASSIFICATION[3],
                        "bnrrm_station_id": None, "public": False}
            expected.update({k: None for k in UNLOCATED_NULL_FIELDS})
            required = ["station_id", "display_name", "source_dra_id", "coordinate_state"]
            if corrected is not None:
                # The hash-pinned correction's state, written only by the reviewed correction write; every corrected
                # field must be present in the snapshot (never matched by omission).
                expected.update(corrected)
                required += sorted(corrected)
            diff = sorted(k for k, v in expected.items() if k in live_st and live_st[k] != v)
            missing = sorted(k for k in required if k not in live_st)
            if diff or missing:
                hint = (" (the manifest pins the location correction: the live row is not in the corrected state; the "
                        "correction write is its only writer)" if corrected is not None else "")
                raise PlanError(f"station key {key} exists with different identity {diff or missing}; "
                                f"reviewed correction required{hint}")
            continue
        if corrected is not None:
            raise PlanError(f"station key {key} is bound by the location correction but absent from the database; the "
                            "loader never writes the corrected state (the correction write is its only writer)")
        plan.samples.append({
            "source_station_key": key, "station_id": st["station_label"], "display_name": st["station_label"],
            "coordinate_state": "unlocated", "coordinate_source": "not_located",
            "classification": CLASSIFICATION[0], "classification_source": CLASSIFICATION[1],
            "classification_rationale": CLASSIFICATION[2], "classification_confidence": CLASSIFICATION[3],
            "source_dra_id": manifest["dra"]["id"],
        })
    for ek in sorted(verify_events):
        key = ident[ek]
        ev = events[ek]
        live_ev = snap.existing_event_keys.get(key)
        if live_ev is not None:
            if (str(live_ev.get("event_date")) != str(ev["iso_date"])
                    or not _same(live_ev.get("depth_min_m"), ev["depth_top_printed"])
                    or not _same(live_ev.get("depth_max_m"), ev["depth_bottom_printed"])
                    or live_ev.get("source_station_key") != f"{ns}:{ev['station_key']}"):
                raise PlanError(f"event key {key} exists with different content; reviewed correction required")
            continue
        plan.events.append({
            "source_event_key": key, "source_station_key": f"{ns}:{ev['station_key']}",
            "event_date": ev["iso_date"],
            "depth_min_m": _num_text(_decimal(ev["depth_top_printed"], key)),
            "depth_max_m": _num_text(_decimal(ev["depth_bottom_printed"], key)),
            "notes": (f"sample {ev['sample_label']}; lab {ev['lab_id']}; printed date {ev['printed_date']} "
                      f"(day precision, source-backed); depth {ev['depth_top_printed']}-{ev['depth_bottom_printed']} "
                      f"m {ev['depth_reference']} (pinned table context)"),
        })

    # Reconciliation (6a.4/6a.5): every row ALREADY loaded under this namespace must be
    # re-authorized by the current interchange. A key now NOT_ANALYZED, deferred, rejected, held for
    # review, or absent would otherwise stay loaded (and could later be published) without
    # authorization: refuse the whole operation pending a separately reviewed retirement. N1: the same
    # for every loaded source position (replay-matched or lifecycle-corrected, else stale).
    stale_occ = sorted(set(snap.existing_occurrences) - set(plan.matched))
    stale_ev = sorted(set(snap.existing_event_keys) - {ident[k] for k in verify_events})
    stale_st = sorted(set(snap.existing_station_keys) - {f"{ns}:{k}" for k in used_stations})
    kept_positions = ({p["occurrence"] for p in plan.positions_matched}
                      | {p["source_occurrence_id"] for p in plan.positions_update})
    stale_pos = sorted(set(snap.existing_positions) - kept_positions)
    if stale_occ or stale_ev or stale_st or stale_pos:
        raise PlanError(
            "loaded rows no longer authorized by the current interchange (reviewed retirement required): "
            f"occurrences={stale_occ[:20]} events={stale_ev[:20]} stations={stale_st[:20]} "
            f"positions={stale_pos[:20]}")

    if snap.unlocated_total + len(plan.samples) > CAP:
        raise PlanError("unlocated sample total would exceed the 5000-row RPC cap")
    # Never create (and audit) an empty release-controlled DRA: when every record is deferred, unmapped,
    # rejected or held for overlap review there is nothing to stage (luna M13 P2). N1: a DRA is created when
    # at least one measurement or source position is inserted. A replay against an EXISTING DRA that inserts
    # nothing stays valid (no write).
    if plan.create_dra and not plan.measurements and not plan.positions:
        raise PlanError("no loadable measurements or source positions: refusing to create an empty "
                        f"release-controlled DRA (deferred={len(plan.deferred)} rejected={len(plan.rejected)} "
                        f"review_candidates={len(plan.review_candidates)})")
    plan.samples.sort(key=lambda x: x["source_station_key"])
    plan.events.sort(key=lambda x: x["source_event_key"])
    plan.measurements.sort(key=lambda x: x["source_occurrence_id"])
    plan.rejected.sort(key=lambda x: x["occurrence"])
    plan.deferred.sort(key=lambda x: x["occurrence"])
    plan.review_candidates.sort(key=lambda x: x["occurrence"])
    plan.positions.sort(key=lambda x: x["source_occurrence_id"])
    plan.positions_matched.sort(key=lambda x: x["occurrence"])
    plan.positions_update.sort(key=lambda x: x["source_occurrence_id"])
    plan.unused_bindings.sort()
    _assert_plan_invariants(plan)
    return plan


def _invariant(cond: bool, what: str) -> None:
    # explicit raise, not assert: python -O must not strip the validator
    if not cond:
        raise PlanError(f"plan invariant violated: {what}")


def _assert_plan_invariants(plan: Plan) -> None:
    """Validator (plan 6a / Phase 3): defensive re-checks of the produced rows."""
    scopes = plan.inputs.get("disposition_scopes")  # D1: present only when the operation declares scopes
    origins = ORIGINS if scopes is None else ORIGINS | RETAINED_ORIGINS
    for m in plan.measurements:
        _invariant(bool(m["source_occurrence_id"]) and m["source_origin"] in origins, "source key/origin")
        _invariant(bool(m["source_adjudication_ref"] and m["release_disposition_ref"]), "provenance refs")
        if m["censored"]:
            _invariant(m["qualifier"] == "<" and m["detection_limit"] == m["value"] and m["raw_value"] is None,
                       "bound row shape")
        else:
            _invariant(m["qualifier"] is None and m["detection_limit"] is None and m["raw_value"] == m["value"],
                       "point row shape")
    for s in plan.samples:
        _invariant(s["coordinate_state"] == "unlocated" and s["classification"] == "unknown", "sample state")
    for k in {m["substance_key"] for m in plan.measurements}:
        if not plan.substances.get(k):
            raise PlanError(f"mapped substance {k} has no canonical catalog row in the snapshot")
    units: dict[str, set] = {}
    for m in plan.measurements:
        units.setdefault(m["substance_key"], set()).add(m["unit"])
    mixed = {k: v for k, v in units.items() if len(v) > 1}
    if mixed:
        raise PlanError(f"mixed units within a substance: {mixed}")
    # N1 positions.
    keys = ([p["source_occurrence_id"] for p in plan.positions] + [p["occurrence"] for p in plan.positions_matched]
            + [p["source_occurrence_id"] for p in plan.positions_update])
    _invariant(len(keys) == len(set(keys)), "one source position per occurrence")
    # Every planned or matched measurement has exactly one MEASURED position (contract 6), and only those.
    measured = sorted([m["source_occurrence_id"] for m in plan.measurements] + list(plan.matched))
    measured_pos = sorted([p["source_occurrence_id"] for p in plan.positions if p["position_kind"] == "MEASURED"]
                          + [p["occurrence"] for p in plan.positions_matched if p["position_kind"] == "MEASURED"]
                          + [p["source_occurrence_id"] for p in plan.positions_update])
    _invariant(measured == measured_pos, "every planned or matched measurement has exactly one MEASURED position")
    planned = {m["source_occurrence_id"]: m for m in plan.measurements}
    for p in plan.positions_update:
        _invariant(p["source_occurrence_id"] in planned and p["position_kind"] == "MEASURED",
                   "a lifecycle correction belongs to a newly planned measurement")
    for p in plan.positions + plan.positions_update:
        kind = p["position_kind"]
        _invariant(kind in KINDS, "position kind")
        _invariant(isinstance(p["printed_text"], str) and bool(p["printed_text"].strip()), "printed text")
        if kind == "NOT_ANALYZED":
            _invariant(p["printed_threshold"] is None and p["printed_unit"] is None, "not-analyzed row shape")
        elif kind == "PRINTED_LESS_THAN":
            _invariant(p["printed_text"].startswith("<") and p["printed_threshold"] is not None
                       and Decimal(p["printed_threshold"]) >= 0 and p["printed_unit"] is not None,
                       "printed-less-than row shape")
        else:
            _invariant(p["printed_threshold"] is None, "measured row shape")
            m = planned.get(p["source_occurrence_id"])
            if m is not None:
                _invariant(all(p[k] == m[k] for k in ("substance_key", "source_event_key", "source_origin",
                                                      "source_adjudication_ref", "release_disposition_ref")),
                           "MEASURED position equals its measurement (substance, event, provenance)")
        if p["substance_key"] is not None and not plan.substances.get(p["substance_key"]):
            raise PlanError(f"position substance {p['substance_key']} has no canonical catalog row in the snapshot")
    if scopes is not None:
        # D1: every written position (and, through the equality above, its measurement) carries an origin allowed in
        # its own scope and exactly its scope's ref (S8: the staging ref). Independently of kind_of, a retained scope
        # never holds a censored measurement (a bound measured under the S8 B4) or a PRINTED_LESS_THAN -> MEASURED
        # lifecycle correction.
        table = {(t["page"], t["table"]): sid for sid, s in scopes.items() for t in s["source_tables"]}
        s8_ref = plan.inputs["s8_release_disposition_ref"]
        updates = {p["source_occurrence_id"] for p in plan.positions_update}
        for p in plan.positions + plan.positions_update:
            sid = table.get((p["source_position"]["page"], p["source_position"]["table"]))
            _invariant(sid is not None, "position in a declared disposition scope")
            m = planned.get(p["source_occurrence_id"])
            texts = [p["notes"]] + ([m["notes"]] if m is not None else [])
            if sid == S8_SCOPE:
                _invariant(p["source_origin"] in ORIGINS and p["release_disposition_ref"] == s8_ref,
                           "S8-scope position origin / ref")
                _invariant(all(BASIS_NOTE in t for t in texts), "S8-scope row keeps BASIS_NOTE")
                continue
            # Q7 round: a retained row carries its scope's row_note and never the blanket BASIS_NOTE.
            _invariant(all(BASIS_NOTE not in t and scopes[sid]["row_note"] in t for t in texts),
                       "retained-scope row notes carry the scope row_note, never BASIS_NOTE")
            _invariant(p["source_origin"] in RETAINED_ORIGINS
                       and p["release_disposition_ref"] == scopes[sid]["release_disposition_ref"],
                       "retained-scope position origin / ref")
            _invariant(p["source_occurrence_id"] not in updates,
                       "no PRINTED_LESS_THAN -> MEASURED correction in a retained scope")
            _invariant(m is None or not m["censored"], "no censored measurement in a retained scope")
