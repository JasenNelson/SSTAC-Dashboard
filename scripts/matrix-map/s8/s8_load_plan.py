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
  * A3 only: every station 'unlocated'; located stations deferred (A2a/T4 out of scope);
  * N1: NOT_ANALYZED never written, counted in coverage;
  * BOUND + LESS_THAN is never a detection-limit conclusion: bounds load only if the interchange
    records B4 ESTABLISHED and the manifest authorizes it (r29b section 6); otherwise none load;
  * statistics mode S3 on the DRA; exact source-backed day dates only, never undated or invented;
  * event identity binds source document + sample + lab + date + depth, never the station label alone;
  * no substance creation; analyte ids are source-local until an approved catalog mapping exists;
  * S8-to-S8 replay by key + provenance + content; non-S8 site matches held as review candidates;
  * reconciliation: rows already loaded must be re-authorized by the current interchange.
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
    smap = _req(m, "substance_map", "manifest")
    if not isinstance(smap, dict) or not smap:
        raise PlanError("manifest: substance_map must be a non-empty object analyte_id -> substance key")
    _req(m, "catalog_mapping_ref", "manifest")
    # Per-record catalog binding (Aquatic C1 routing decision: each occurrence needs its own exact binding;
    # a decision for one record is never extended silently to another). Every loaded or replayed row must
    # name its own mapping ref and qualification; the planner writes both into that row's notes.
    binds = _req(m, "occurrence_bindings", "manifest")
    if not isinstance(binds, dict) or not binds:
        raise PlanError("manifest: occurrence_bindings must be a non-empty object occurrence_id -> binding")
    for occ_id, b in binds.items():
        for f in ("catalog_mapping_ref", "route_to_key", "qualification"):
            if not isinstance(b, dict) or not isinstance(b.get(f), str) or not b[f].strip():
                raise PlanError(f"manifest: occurrence_bindings[{_short(str(occ_id))}].{f} must be a non-blank string")
        if not HEX64.match(str(b.get("decision_sha256"))):
            raise PlanError(f"manifest: occurrence_bindings[{_short(str(occ_id))}].decision_sha256 must be 64 lowercase hex")
    # A prior overlap screen is not evergreen (Aquatic C1 review PCB_R5): every manifest pins the fresh
    # read-only rerun it was built against, so the plan hash binds it.
    # overlap_recheck_sha256 pins the exact query file the loader re-runs inside the write transaction.
    for k in ("overlap_fresh_snapshot_sha256", "overlap_substantive_sha256", "overlap_recheck_sha256"):
        if not HEX64.match(str(_req(m, k, "manifest"))):
            raise PlanError(f"manifest: {k} must be 64 lowercase hex (fresh read-only overlap rerun)")
    if not re.match(r"^[0-9a-f]{40}\Z", str(_req(m, "loader_git_sha", "manifest"))):
        raise PlanError("manifest: loader_git_sha must be a 40-char lowercase commit id")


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
    src = _req(e, "source_document", "interchange")
    if not HEX64.match(str(_req(src, "sha256", "interchange.source_document"))):
        raise PlanError("interchange: source_document.sha256 must be 64 lowercase hex")
    seen: dict[str, set] = {"station": set(), "event": set(), "occ": set(), "identity": set()}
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
        if _req(r, "origin", ctx) not in ORIGINS:
            raise PlanError(f"{ctx}: origin must be one of {sorted(ORIGINS)}")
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
        if r["origin"] == "REUSED_S7":
            _req(r, "accepted_interpretation_input", ctx)
            if not HEX64.match(str(_req(r, "derivative_line_sha256", ctx))):
                raise PlanError(f"{ctx}: derivative_line_sha256 must be 64 lowercase hex")
        if r["role"] == "NOT_ANALYZED":
            if r.get("number") not in (None, "") or r.get("bound_kind"):
                raise PlanError(f"{ctx}: NOT_ANALYZED carries no number or bound")
            continue
        _req(r, "unit", ctx)
        _req(r, "printed_text", ctx)
        _decimal(_req(r, "number", ctx), ctx)
        if r["role"] == "BOUND" and r.get("bound_kind") != "LESS_THAN":
            raise PlanError(f"{ctx}: BOUND requires bound_kind LESS_THAN")
        if r["role"] == "POINT" and r.get("bound_kind"):
            raise PlanError(f"{ctx}: POINT must not carry bound_kind")


def validate_bindings(export: dict, manifest: dict) -> None:
    """Cross-document check of the manifest's per-occurrence catalog bindings against the interchange. It
    plans no rows; build_plan runs it before the load-permission refusal, and the validate mode and the C1
    builder run it too, so a candidate pinned for adjudication is already internally consistent."""
    binds = manifest["occurrence_bindings"]
    records = {r["occurrence_id"]: r for r in export["records"]}
    unknown = sorted(set(binds) - set(records))
    if unknown:
        raise PlanError(f"manifest: occurrence_bindings name occurrence(s) not in the interchange: "
                        f"{[_short(str(u)) for u in unknown[:5]]}")
    for occ_id, b in binds.items():  # every binding, whether or not its row loads this time
        r = records[occ_id]
        if r["role"] == "NOT_ANALYZED":
            raise PlanError(f"occurrence_bindings[{_short(occ_id)}]: NOT_ANALYZED is never loaded or bound")
        if b["route_to_key"] != manifest["substance_map"].get(r["analyte_id"]):
            raise PlanError(f"occurrence_bindings[{_short(occ_id)}].route_to_key does not match the "
                            "substance_map key for its analyte")


def unbound_mapped_occurrences(export: dict, manifest: dict) -> list[str]:
    """Records whose analyte IS mapped in substance_map (so they could load) but which carry no per-occurrence
    binding. build_plan rejects each such row (MAPPING_REF_MISSING); the offline validate mode and the C1
    builder treat any of them as an incomplete manifest."""
    binds = manifest["occurrence_bindings"]
    return sorted(r["occurrence_id"] for r in export["records"]
                  if r["role"] != "NOT_ANALYZED" and r["analyte_id"] in manifest["substance_map"]
                  and r["occurrence_id"] not in binds)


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

    def counts(self) -> dict:
        return {
            "samples_insert": len(self.samples), "events_insert": len(self.events),
            "measurements_insert": len(self.measurements), "pre_existing_matched": len(self.matched),
            "rejected": len(self.rejected), "deferred": len(self.deferred),
            "review_candidates": len(self.review_candidates), "na_coverage": len(self.na_coverage),
            "create_dra": self.create_dra,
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


def build_plan(export: dict, export_sha256: str, manifest: dict, snap: Snapshot) -> Plan:
    validate_manifest(manifest)
    validate_export(export)
    if manifest["export_sha256"] != export_sha256:
        raise PlanError("interchange SHA256 does not match the manifest (hash-pinned input required)")
    if not snap.member_hidden_suppressed:
        raise PlanError("the live fetch_samples_with_hidden_summary does not suppress release-controlled DRAs "
                        "from the member hidden summary; apply the reviewed suppression before any load")
    validate_bindings(export, manifest)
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
    disp_ref = manifest["staging_disposition"]["ref"]
    bs = manifest["bound_semantics"]
    bounds_ok = bool(bs["detection_limit_established"] and bs["load_bounds_authorized"]
                     and ap["b4"] == "ESTABLISHED")
    smap = manifest["substance_map"]
    mapped_keys = sorted(set(smap.values()))
    plan = Plan(operation_key=manifest["operation_key"], namespace=ns, dra=manifest["dra"], create_dra=create,
                inputs={"interchange_sha256": export_sha256,
                        "manifest_sha256": sha256_bytes(canonical_json(manifest)),
                        "aquatic_response_sha256": manifest["aquatic_response_sha256"],
                        "overlap_candidate_list_sha256": manifest["overlap_candidate_list_sha256"]},
                substances={k: snap.substance_rows.get(k) for k in mapped_keys})

    stations = {s["station_key"]: s for s in export["stations"]}
    events = {e["event_key"]: e for e in export["events"]}
    ident = {k: event_identity(ns, e) for k, e in events.items()}
    deferred_events: dict[str, str] = {}
    deferred_stations: dict[str, str] = {}

    for key, st in stations.items():
        if st["location"]["state"] != "unlocated":
            deferred_stations[key] = "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE"
    for key, ev in events.items():
        if ev["station_key"] in deferred_stations:
            deferred_events[key] = deferred_stations[ev["station_key"]]
        elif (not _is_calendar_date(ev.get("iso_date")) or ev.get("date_basis") != "source"
              or ev.get("precision") != "day"):
            deferred_events[key] = "NO_SOURCE_BACKED_EXACT_DATE"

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
        if r["role"] == "NOT_ANALYZED":
            plan.na_coverage.append(occ)
            continue
        if ev_key in deferred_events:
            plan.deferred.append({"occurrence": occ, "reason": deferred_events[ev_key]})
            continue
        if r["role"] == "BOUND" and not bounds_ok:
            plan.deferred.append({"occurrence": occ, "reason": "BOUND_B4_OR_DISPOSITION_UNRESOLVED"})
            continue
        sub_key = smap.get(r["analyte_id"])
        if not sub_key:
            plan.rejected.append({"occurrence": occ, "reason": "UNMAPPED_ANALYTE"})
            continue
        if sub_key not in snap.substances:
            plan.rejected.append({"occurrence": occ, "reason": "SUBSTANCE_NOT_IN_CATALOG"})
            continue
        bind = binds.get(r["occurrence_id"])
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
                      f"sha256 {r['original_line_sha256']}); {BASIS_NOTE}; "
                      f"catalog mapping: {bind['catalog_mapping_ref']} (decision sha256 {bind['decision_sha256']}); "
                      f"{bind['qualification']}"),
            "source_origin": r["origin"], "source_adjudication_ref": r["adjudication_ref"],
            "release_disposition_ref": disp_ref,
        }
        existing = snap.existing_occurrences.get(occ)
        if existing is not None:
            fields = [k for k in row if k not in ("substance_key",)]
            same = all(_same(existing.get(k), row[k]) if k in ("value", "raw_value", "detection_limit")
                       else existing.get(k) == row[k] for k in fields)
            same = same and existing.get("substance_key") == sub_key
            if same:
                plan.matched.append(occ)
                matched_events.add(ev_key)  # its event/station/DRA content is verified below (6a.4a)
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

    verify_events = used_events | matched_events
    used_stations = {events[k]["station_key"] for k in verify_events}
    for sk in sorted(used_stations):
        key = f"{ns}:{sk}"
        st = stations[sk]
        live_st = snap.existing_station_keys.get(key)
        if live_st is not None:
            expected = {"station_id": st["station_label"], "display_name": st["station_label"],
                        "source_dra_id": manifest["dra"]["id"],
                        "coordinate_state": "unlocated", "coordinate_source": "not_located",
                        "classification": CLASSIFICATION[0], "classification_source": CLASSIFICATION[1],
                        "classification_rationale": CLASSIFICATION[2], "classification_confidence": CLASSIFICATION[3],
                        "bnrrm_station_id": None, "public": False}
            diff = sorted(k for k, v in expected.items() if k in live_st and live_st[k] != v)
            missing = sorted(k for k in ("station_id", "display_name", "source_dra_id", "coordinate_state")
                             if k not in live_st)
            if diff or missing:
                raise PlanError(f"station key {key} exists with different identity {diff or missing}; "
                                "reviewed correction required")
            continue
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
    # authorization: refuse the whole operation pending a separately reviewed retirement.
    stale_occ = sorted(set(snap.existing_occurrences) - set(plan.matched))
    stale_ev = sorted(set(snap.existing_event_keys) - {ident[k] for k in verify_events})
    stale_st = sorted(set(snap.existing_station_keys) - {f"{ns}:{k}" for k in used_stations})
    if stale_occ or stale_ev or stale_st:
        raise PlanError(
            "loaded rows no longer authorized by the current interchange (reviewed retirement required): "
            f"occurrences={stale_occ[:20]} events={stale_ev[:20]} stations={stale_st[:20]}")

    if snap.unlocated_total + len(plan.samples) > CAP:
        raise PlanError("unlocated sample total would exceed the 5000-row RPC cap")
    # Never create (and audit) an empty release-controlled DRA: when every record is NOT_ANALYZED,
    # deferred, unmapped, rejected or held for overlap review there is nothing to stage (luna M13 P2).
    # A replay against an EXISTING DRA that inserts nothing stays valid (no write).
    if plan.create_dra and not plan.measurements:
        raise PlanError("no loadable measurements: refusing to create an empty release-controlled DRA "
                        f"(deferred={len(plan.deferred)} rejected={len(plan.rejected)} "
                        f"review_candidates={len(plan.review_candidates)})")
    plan.samples.sort(key=lambda x: x["source_station_key"])
    plan.events.sort(key=lambda x: x["source_event_key"])
    plan.measurements.sort(key=lambda x: x["source_occurrence_id"])
    plan.rejected.sort(key=lambda x: x["occurrence"])
    plan.deferred.sort(key=lambda x: x["occurrence"])
    plan.review_candidates.sort(key=lambda x: x["occurrence"])
    _assert_plan_invariants(plan)
    return plan


def _invariant(cond: bool, what: str) -> None:
    # explicit raise, not assert: python -O must not strip the validator
    if not cond:
        raise PlanError(f"plan invariant violated: {what}")


def _assert_plan_invariants(plan: Plan) -> None:
    """Validator (plan 6a / Phase 3): defensive re-checks of the produced rows."""
    for m in plan.measurements:
        _invariant(bool(m["source_occurrence_id"]) and m["source_origin"] in ORIGINS, "source key/origin")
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
