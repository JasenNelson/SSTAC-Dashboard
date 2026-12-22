"""Offline cohort readiness diagnostic (Phase 1): the `check` and `status` commands. Standard library only.

Reference: docs/design/matrix-map/COHORT_READINESS_DIAGNOSTIC.md (inputs, report schema, terms, authority limits).

DIAGNOSTIC ONLY. Nothing here runs a loader dry-run, calls build_plan or an executor, assembles a candidate, binds a
reference, opens a network connection or a database, starts a process or a shell, reads the clock, scans a directory
or grants anything (permission, approval, acceptance, statistical eligibility or completion). It reads only the files
named on the command line (and, for an evidence index, the files its complete entries name with an expected SHA-256),
each once as bytes, and writes at most one NEW report file.

`check --dialect s8|retained ...` collects every actionable independent structural and dependency finding over the
supplied candidate inputs. `status --evidence-index F` reports which stages the supplied saved evidence independently
establishes, which it only attributes, and which stay NOT_ESTABLISHED. Exit 0 means a report was produced, whatever it
lists. Exit 2 is a refused invocation (bad arguments, bad as-of or limit, an output path that exists or aliases an
input); no report is written. Exit 3 is an internal error (only its class name is printed).

The audited pure planners (../s8/s8_load_plan.py, ../retained/retained_load_plan.py) and the pure check_intake path of
../s8_intake/s8_intake_contract.py are loaded by explicit file path under private module names, with bytecode writes
disabled (the loader folders refuse unknown entries). Their validators stop at the first fault, so they serve only as
an ORACLE for the equivalent structural stage; this module supplies the collect-all enumeration. Validator messages
can quote source strings, so they are never echoed: a finding carries a check id, a group, a state, a safe
field/schema locator and a count, never a value, label, path, row identifier or occurrence id.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import stat
import sys
from decimal import Decimal, InvalidOperation
from typing import Any

REPORT_SCHEMA = "cohort-diagnostic-report/v1"
INDEX_SCHEMA = "cohort-evidence-index/v1"
DIAGNOSTIC_ONLY = ("Diagnostic only. This report cannot grant permission, approval or acceptance. It describes only "
                   "the supplied inputs under the supplied as-of time and states nothing about live database, "
                   "deployment or frontend state.")

# Finding states (kept distinct; section 15).
OK, ISSUE, UNKNOWN, NOT_ASSESSED = "OK", "ISSUE", "UNKNOWN", "NOT_ASSESSED"
UNEVALUABLE, NOT_ESTABLISHED, VERIFIED_REFUSAL = "UNEVALUABLE", "NOT_ESTABLISHED", "VERIFIED_REFUSAL"
SUPPORTED_ABSENCE, ZERO = "SUPPORTED_ABSENCE", "ZERO"
AWAITING_PERMISSION = "AWAITING_PERMISSION"
ESTABLISHED = "ESTABLISHED"
# Destination classes.
SUPPORTED_MEASUREMENT = "SUPPORTED_MEASUREMENT"
SUPPORTED_EXPLICIT_UNKNOWN = "SUPPORTED_EXPLICIT_UNKNOWN"
PERMISSIBLE_COVERAGE_ONLY = "PERMISSIBLE_COVERAGE_ONLY"
DEFERRED_PENDING_EVIDENCE = "DEFERRED_PENDING_EVIDENCE"
DEFERRED_PENDING_DESTINATION = "DEFERRED_PENDING_DESTINATION"
# Per-record destination classes. SUPPORTED_EXPLICIT_UNKNOWN is station-level (an evidence-backed unlocated station,
# reported on LOCATION.EXPLICIT_UNLOCATED), never a per-record class.
DESTINATION_CLASSES = (SUPPORTED_MEASUREMENT, PERMISSIBLE_COVERAGE_ONLY, DEFERRED_PENDING_EVIDENCE,
                       DEFERRED_PENDING_DESTINATION, VERIFIED_REFUSAL)
# Top-level results.
EXCEPTIONS_LISTED = "EXCEPTIONS_LISTED"
NO_EXC_DECISIONS_PENDING = "NO_EXCEPTIONS_LISTED_DECISIONS_PENDING"
NO_EXC_PERMISSION_NOT_EVALUATED = "NO_EXCEPTIONS_LISTED_PERMISSION_NOT_EVALUATED"
# Reuse states.
RECHECK_REQUIRED = "RECHECK_REQUIRED"
REUSE_CANDIDATE_NOT_A_GRANT = "REUSE_CANDIDATE_NOT_A_GRANT"
TARGETED_DECISION_REQUIRED = "TARGETED_DECISION_REQUIRED"
REUSE_DEPENDENCIES = ("overlap", "catalog", "scientific_role", "audience", "location", "target", "medium_evidence")

GROUPS = ("inputs", "fields_roles", "source_provenance", "event_location", "medium_destination", "catalog_units_basis",
          "scope_audience_hold_statistics", "permission", "overlap_capacity_evidence", "denominators",
          "dependency_reuse")
TOKEN_CLASSES = ("POINT", "PRINTED_BOUND", "NOT_ANALYZED", "UNINTERPRETED_DASH", "UNPARSED_LESS_THAN",
                 "NO_UNIT_TOKEN", "UNRECOGNIZED_ROLE")

ROLE_SCHEMAS = {
    "s8": {"interchange": "s8-held-staging-interchange/v1", "manifest": "s8-load-manifest/v2",
           "location_correction": "aquatic-s8-location-evidence-correction-v1",
           "overlap_recheck": "s8-overlap-recheck/v1"},
    "retained": {"interchange": "retained-held-staging-interchange/v2", "manifest": "retained-load-manifest/v2",
                 "overlap_list": "retained-overlap-candidate-list/v2",
                 "binding_proposal": "retained-location-binding-proposal/v1",
                 "permission": "aquatic-retained-load-permission-v1"},
}
COMMON_ROLES = {"evidence_index": INDEX_SCHEMA, "prior_report": REPORT_SCHEMA}
REQUIRED_ROLES = {"s8": ("interchange", "manifest"), "retained": ("interchange", "manifest", "overlap_list")}
ALL_ROLES = sorted({r for d in ROLE_SCHEMAS.values() for r in d} | set(COMMON_ROLES))

# Saved-evidence receipt dialects that this version reconciles (all others stay attributed).
RECEIPT_S8_APPLY = "s8_aquatic_load:apply"
RECEIPT_RETAINED_APPLY = "retained_aquatic_load:apply"
RECEIPT_S8_DRY_RUN = "s8_aquatic_load:dry-run"
RECEIPT_RETAINED_DRY_RUN = "retained_aquatic_load:dry-run"
RECEIPT_INTAKE = "s8-intake-contract-result/v1"
SUPPORTED_RECEIPTS = (ROLE_SCHEMAS["s8"]["interchange"], ROLE_SCHEMAS["retained"]["interchange"], RECEIPT_INTAKE,
                      RECEIPT_S8_APPLY, RECEIPT_RETAINED_APPLY, RECEIPT_S8_DRY_RUN, RECEIPT_RETAINED_DRY_RUN)
EVIDENCE_ROLES = ("evidence_total", "intake", "loader_dry_run", "loader_apply", "overlap", "capacity", "medium",
                  "frontend", "owner_acceptance")
STAGES = ("evidence_total", "selected", "deferred", "excluded_evidence_only", "overlap_held", "intake_location_gate",
          "backend_represented", "backend_verified", "frontend_verified", "owner_hitl_accepted")
# Which supported receipt dialects may establish anything for an evidence role (none for overlap, capacity, medium,
# frontend or owner acceptance in this release: those entries stay attributed).
ROLE_DIALECTS = {
    "evidence_total": ("s8-held-staging-interchange/v1", "retained-held-staging-interchange/v2"),
    "intake": ("s8-intake-contract-result/v1",),
    "loader_apply": ("s8_aquatic_load:apply", "retained_aquatic_load:apply"),
    "loader_dry_run": ("s8_aquatic_load:dry-run", "retained_aquatic_load:dry-run"),
}
# Each supported receipt dialect belongs to exactly one target dialect (an S8 receipt never establishes retained).
RECEIPT_TARGET_DIALECT = {d: ("s8" if d.startswith("s8") else "retained") for ds in ROLE_DIALECTS.values() for d in ds}
INDEX_ENTRY_KEYS = ("role", "target", "scope", "path", "expected_sha256", "observed_at", "claim", "receipt_dialect")
# Reasons for which a supported receipt dialect is rejected (an exception): integrity, shape, readback or binding.
REJECTED_RECEIPT_REASONS = frozenset({
    "UNREADABLE", "EXPECTED_SHA256_MISMATCH", "REJECTED_DUPLICATE_KEY", "REJECTED_NONSTANDARD_CONSTANT",
    "REJECTED_MALFORMED", "RECEIPT_SHAPE", "PARTIAL_RECEIPT", "INCONSISTENT_READBACK", "RECEIPT_INTERCHANGE_INVALID",
    "TARGET_MISMATCH", "SCOPE_MISMATCH", "TARGET_OR_SCOPE_MISMATCH", "MANIFEST_MISMATCH", "MANIFEST_UNAVAILABLE",
    "DENOMINATOR_UNVERIFIED", "REHEARSAL_OR_UNSTATED"})

HEX64 = re.compile(r"^[0-9a-f]{64}\Z")
UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z\Z")
MAX_AGE_LIMIT_HOURS = 24 * 366

HERE = pathlib.Path(__file__).resolve().parent
_PLANNER_FILES = {
    "s8": (HERE.parent / "s8" / "s8_load_plan.py", "_cohort_diag_s8_planner"),
    "retained": (HERE.parent / "retained" / "retained_load_plan.py", "_cohort_diag_retained_planner"),
    "intake": (HERE.parent / "s8_intake" / "s8_intake_contract.py", "_cohort_diag_intake_contract"),
}
_LOADED: dict = {}


class Refused(Exception):
    """An invocation refused before any report is produced (exit 2). The message never names a path or value."""


def planner(name: str):
    """Load an audited pure module by explicit file path under a private name; bytecode writes stay disabled."""
    if name in _LOADED:
        return _LOADED[name]
    sys.dont_write_bytecode = True
    path, modname = _PLANNER_FILES[name]
    spec = importlib.util.spec_from_file_location(modname, path)
    if spec is None or spec.loader is None:
        raise ImportError("audited module could not be located")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[modname] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(modname, None)
        raise
    _LOADED[name] = mod
    return mod


def _guard(fd, stage: str, fn, *args, default=None):
    """Run one stage; an unexpected exception becomes a DIAGNOSTIC.STAGE_FAILED ISSUE (class name only) and the run
    continues, so independent diagnostics still report and nothing is reported clean."""
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 -- never echo the message
        fd.add("DIAGNOSTIC.STAGE_FAILED", "inputs", f"stage.{stage}", blocks="CANDIDATE", reason=type(exc).__name__)
        return default


# ---------------------------------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------------------------------
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def fingerprint(obj: Any) -> "str | None":
    try:
        return sha256_hex(canon(obj))
    except (TypeError, ValueError):
        return None


def parse_utc(text: Any) -> "datetime.datetime | None":
    m = UTC_RE.match(text) if isinstance(text, str) else None
    if not m:
        return None
    try:
        return datetime.datetime(*(int(g) for g in m.groups()), tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _nb(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _present(obj: Any, key: str) -> bool:
    """Mirror of the S8 planner's _req: present, not None, not the empty string."""
    return isinstance(obj, dict) and key in obj and obj[key] is not None and obj[key] != ""


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _hex(v: Any) -> bool:
    return isinstance(v, str) and bool(HEX64.match(v))


def _hexish(v: Any) -> bool:
    """S8 planner form: HEX64.match(str(value))."""
    return bool(HEX64.match(str(v)))


def _items(v: Any) -> "list | None":
    try:
        return list(v)
    except TypeError:
        return None


def _hashable(v: Any) -> bool:
    try:
        hash(v)
    except TypeError:
        return False
    return True


def _decimal_ok(v: Any) -> bool:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return False
    return d.is_finite() and d >= 0


def _calendar_date(v: Any) -> bool:
    if not isinstance(v, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        return False
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def placeholder_hits(obj: Any, has_marker) -> int:
    """Count the planners' placeholder refusals (DRAFT draft_status, pending-marker keys and values)."""
    n = 0
    if isinstance(obj, dict):
        if "draft_status" in obj:
            s = obj["draft_status"]
            if not isinstance(s, str) or s.strip().upper().startswith("DRAFT"):
                n += 1
        for k, v in obj.items():
            if isinstance(k, str) and has_marker(k):
                n += 1
            n += placeholder_hits(v, has_marker)
    elif isinstance(obj, list):
        n += sum(placeholder_hits(v, has_marker) for v in obj)
    elif isinstance(obj, str) and has_marker(obj):
        n += 1
    return n


class Findings:
    """Collect-all finding store: (check_id, locator) -> one finding with a summed count."""

    def __init__(self) -> None:
        self._f: dict = {}

    def add(self, check_id: str, group: str, locator: str, state: str = ISSUE, n: int = 1, *, blocks: str = "",
            depends_on: tuple = (), reason: "str | None" = None) -> None:
        if n <= 0:
            return
        key = (check_id, locator)
        if key in self._f:
            self._f[key]["count"] += n
            return
        self._f[key] = {"check_id": check_id, "group": group, "locator": locator, "state": state, "count": n,
                        "blocks": blocks, "depends_on": sorted(depends_on), "reason": reason}

    def has_issue(self, locator_prefix: "str | None" = None) -> bool:
        return any(f["state"] == ISSUE and (locator_prefix is None or f["locator"].startswith(locator_prefix))
                   for f in self._f.values())

    def has_group_issue(self, group: str) -> bool:
        return any(f["state"] == ISSUE and f["group"] == group for f in self._f.values())

    def stage_failed(self, stage: str) -> bool:
        """Exact stage match (stage.kinds never matches stage.kinds_oracle)."""
        return any(f["state"] == ISSUE and f["check_id"] == "DIAGNOSTIC.STAGE_FAILED"
                   and f["locator"] == f"stage.{stage}" for f in self._f.values())

    def issues_at(self, locator_prefix: str) -> int:
        return sum(1 for f in self._f.values() if f["state"] == ISSUE and f["locator"].startswith(locator_prefix))

    def as_list(self) -> list:
        order = {g: i for i, g in enumerate(GROUPS)}
        return sorted(self._f.values(), key=lambda f: (order.get(f["group"], 99), f["check_id"], f["locator"]))


# ---------------------------------------------------------------------------------------------------------------------
# Inputs: read once as bytes, expected hash before strict parse
# ---------------------------------------------------------------------------------------------------------------------
def local_path_ok(path: Any) -> bool:
    """A plain local file path, decided from the string alone (no filesystem call): never a UNC or network share
    (\\\\server\\share, //server/share), a device or extended path (\\\\.\\, \\\\?\\, including named pipes), or an
    NTFS alternate data stream (any ':' other than the drive letter's)."""
    if not isinstance(path, str) or not path or "\x00" in path:
        return False
    p = path.replace("/", "\\")
    if p.startswith("\\\\") or p.startswith("\\??\\"):  # UNC, device, extended or NT object paths
        return False
    rest = p[2:] if len(p) >= 2 and p[1] == ":" and p[0].isalpha() else p
    if ":" in rest:
        return False
    # Windows DOS device names in any component (NUL, CON, COM1, NUL.txt, "nul. " ...) open a device, not a file.
    for part in rest.split("\\"):
        if part not in ("", ".", "..") and part[-1] in ". ":  # Win32 strips these: an alias in disguise
            return False
        stem = part.split(".")[0].rstrip(" .").upper()
        if stem in _DOS_DEVICES:
            return False
    return True


def no_reparse(path: str) -> bool:
    """No existing component of the absolute path is a symlink, junction or other reparse point (each checked with
    lstat, never followed), so a local-looking path cannot be redirected to a share, a cloud provider or a device.
    Components that do not exist yet (a new output file) end the walk."""
    try:
        p = os.path.abspath(path)
    except (OSError, ValueError):
        return False
    drive, tail = os.path.splitdrive(p)
    cur = drive + os.sep
    for comp in [c for c in tail.replace("/", "\\").split("\\") if c]:
        cur = os.path.join(cur, comp)
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            return False
    return True


_DOS_DEVICES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$"}
                         | {f"{d}{n}" for d in ("COM", "LPT") for n in list(range(10)) + ["\u00b9", "\u00b2", "\u00b3"]})


class Reader:
    """Reads each named file once (cached by normalized real path). Paths never reach the report."""

    def __init__(self) -> None:
        self._cache: dict = {}
        self._reserved: set = set()
        self.unsafe_seen = False  # a named or reserved path was refused: its true alias identity is unknown

    @staticmethod
    def key(path: str) -> str:
        if not local_path_ok(path):  # never resolved (no UNC/SMB, device or stream access)
            return "refused:" + os.path.normcase(str(path))
        if not no_reparse(path):  # never followed: keyed by its unresolved absolute form
            return "refused:" + os.path.normcase(os.path.abspath(path))
        try:
            return os.path.normcase(os.path.realpath(path))
        except (OSError, ValueError):  # e.g. an embedded NUL: unreadable, never a crash
            return "unresolvable:" + os.path.normcase(str(path))

    def reserve(self, path: str) -> None:
        """A path named by an input but never read (e.g. an incomplete index entry): never an output alias."""
        k = self.key(path)
        self.unsafe_seen = self.unsafe_seen or k.startswith(("refused:", "unresolvable:"))
        self._reserved.add(k)

    def has(self, key: str) -> bool:
        return key in self._cache or key in self._reserved

    def read(self, path: str) -> "bytes | None":
        k = self.key(path)
        if k.startswith(("refused:", "unresolvable:")):  # unsafe string or a reparse point: never opened
            self.unsafe_seen = True
            self._cache[k] = None
        if k not in self._cache:
            try:
                with open(path, "rb") as fh:
                    # only a regular local file is read (never a device or pipe the open resolved to)
                    self._cache[k] = fh.read() if stat.S_ISREG(os.fstat(fh.fileno()).st_mode) else None
            except (OSError, ValueError):
                self._cache[k] = None
        return self._cache[k]


class Input:
    def __init__(self, role: str, expected_schema: "str | None") -> None:
        self.role = role
        self.expected_schema = expected_schema
        self.raw: "bytes | None" = None
        self.byte_sha256: "str | None" = None
        self.canonical_sha256: "str | None" = None
        self.expected: "str | None" = None
        self.hash_state = "NOT_PINNED"
        self.parse_state = "NOT_SUPPLIED"
        self.schema_state = "NOT_SUPPLIED"
        self.doc: Any = None
        self.parsed: Any = None  # the parsed object even when its schema is unsupported

    @property
    def usable(self) -> bool:
        return self.schema_state == "SUPPORTED"

    def to_json(self) -> dict:
        return {"role": self.role, "schema": self.expected_schema if self.usable else None,
                "byte_sha256": self.byte_sha256, "canonical_sha256": self.canonical_sha256,
                "hash_state": self.hash_state, "parse_state": self.parse_state, "schema_state": self.schema_state}


def strict_parse(raw: bytes) -> tuple:
    """(doc, parse_state). Malformed, duplicate-key or non-standard-constant JSON yields (None, REJECTED_*): no object
    is consumed."""
    S = planner("s8")
    try:
        return S.loads_strict(raw), "PARSED"
    except S.PlanError as exc:
        return None, ("REJECTED_DUPLICATE_KEY" if "duplicate" in str(exc) else "REJECTED_NONSTANDARD_CONSTANT")
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None, "REJECTED_MALFORMED"


def load_input(role: str, path: str, expected: "str | None", expected_schema: "str | None", reader: Reader) -> Input:
    inp = Input(role, expected_schema)
    inp.expected = expected
    raw = reader.read(path)
    if raw is None:
        inp.hash_state, inp.parse_state, inp.schema_state = "UNREADABLE", "NOT_PARSED", "NOT_PARSED"
        return inp
    inp.raw = raw
    inp.byte_sha256 = sha256_hex(raw)
    # One or more expected digests (an explicit --expect and a manifest pin): the bytes must match every one.
    wanted = (expected,) if isinstance(expected, str) else tuple(expected or ())
    if wanted:
        if any(inp.byte_sha256 != w for w in wanted):
            # Never parse bytes whose expected digest does not match.
            inp.hash_state, inp.parse_state, inp.schema_state = "MISMATCH", "NOT_PARSED", "NOT_PARSED"
            return inp
        inp.hash_state = "MATCH"
    doc, state = strict_parse(raw)
    inp.parse_state = state
    if doc is None:
        inp.schema_state = "NOT_PARSED"
        return inp
    if not isinstance(doc, dict):
        inp.schema_state = "NOT_AN_OBJECT"
        return inp
    inp.parsed = doc  # strictly parsed after the hash check; used only to reserve paths it names, never evaluated
    if expected_schema is None or doc.get("schema") != expected_schema:
        inp.schema_state = "UNSUPPORTED_VERSION"
        return inp
    inp.schema_state = "SUPPORTED"
    inp.doc = doc
    return inp


def input_findings(inputs: dict, fd: Findings) -> None:
    for role, inp in sorted(inputs.items()):
        loc = f"input.{role}"
        if inp.hash_state == "UNREADABLE":
            fd.add("INPUT.UNREADABLE", "inputs", loc, blocks="CHECKS_ON_THIS_INPUT")
        elif inp.hash_state == "MISMATCH":
            fd.add("INPUT.EXPECTED_SHA256_MISMATCH", "inputs", loc, blocks="CHECKS_ON_THIS_INPUT",
                   reason="NOT_PARSED")
        elif inp.parse_state.startswith("REJECTED"):
            fd.add("INPUT.PARSE_REJECTED", "inputs", loc, blocks="CHECKS_ON_THIS_INPUT", reason=inp.parse_state)
        elif inp.schema_state in ("UNSUPPORTED_VERSION", "NOT_AN_OBJECT"):
            fd.add("INPUT.UNSUPPORTED_VERSION", "inputs", loc, blocks="CHECKS_ON_THIS_INPUT",
                   reason=inp.schema_state)


# ---------------------------------------------------------------------------------------------------------------------
# Oracle: an existing first-fault validator compared with the collect-all enumeration of the same stage
# ---------------------------------------------------------------------------------------------------------------------
def oracle_refuses(fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 -- any exception is a refusal; its message is never echoed
        return True
    return False


class Oracles:
    def __init__(self) -> None:
        self.stages: dict = {}

    def compare(self, stage: str, refused: bool, enumerated_issue: bool, failed: bool = False) -> None:
        """Refusal-level agreement for a structural stage, on the same inputs at the same stage. After the
        enumeration stage failed there is nothing to compare: NOT_APPLICABLE (the failure is its own finding)."""
        if failed:
            self.stages[stage] = {"stage": stage, "state": "NOT_APPLICABLE", "oracle": "REFUSED" if refused
                                  else "ACCEPTED", "enumeration": "STAGE_FAILED", "reason": "STAGE_FAILED"}
            return
        self.stages[stage] = {"stage": stage, "state": "AGREES" if refused == enumerated_issue else "DISAGREES",
                              "oracle": "REFUSED" if refused else "ACCEPTED",
                              "enumeration": ISSUE if enumerated_issue else OK}

    def agreement(self, stage: str, agree: bool, failed: bool = False) -> None:
        """Value-level agreement (kinds, station resolutions)."""
        if failed:
            self.not_applicable(stage, "STAGE_FAILED")
            return
        self.stages[stage] = {"stage": stage, "state": "AGREES" if agree else "DISAGREES", "oracle": "COMPARED",
                              "enumeration": "COMPARED"}

    def not_applicable(self, stage: str, reason: str) -> None:
        self.stages[stage] = {"stage": stage, "state": "NOT_APPLICABLE", "oracle": None, "enumeration": None,
                              "reason": reason}

    def finish(self, fd: Findings) -> None:
        """A disagreement is never silent, and a stage the existing validator refuses is never reported clean."""
        for s in self.stages.values():
            if s["state"] == "DISAGREES":
                fd.add("ORACLE.DISAGREEMENT", "fields_roles", f"stage.{s['stage']}", blocks="CANDIDATE")

    def to_json(self) -> list:
        return [self.stages[k] for k in sorted(self.stages)]


# ---------------------------------------------------------------------------------------------------------------------
# Token classes (dialect independent; never coerced)
# ---------------------------------------------------------------------------------------------------------------------
def token_class(r: Any) -> str:
    role = r.get("role") if isinstance(r, dict) else None
    if role == "POINT":
        return "POINT"
    if role == "BOUND":
        return "PRINTED_BOUND"
    if role == "NOT_ANALYZED":
        return "NOT_ANALYZED"
    if role == "UNINTERPRETED":
        if r.get("unit") is None:
            return "NO_UNIT_TOKEN"
        text = r.get("printed_text")
        if isinstance(text, str) and text.lstrip().startswith("<"):
            return "UNPARSED_LESS_THAN"
        return "UNINTERPRETED_DASH"
    return "UNRECOGNIZED_ROLE"


class Shape:
    """Per-object structural validity learned during enumeration (a record, event or station with an issue makes the
    checks that depend on it UNEVALUABLE)."""

    def __init__(self) -> None:
        self.bad_records: set = set()
        self.bad_events: set = set()
        self.bad_stations: set = set()
        self.events: dict = {}
        self.stations: dict = {}
        self.records: list = []
        self.evidence_only: "int | None" = None
        self.records_listed = False
        self.scope_table: "dict | None" = None
        self.record_faults: dict = {}  # record index -> check ids (a foreign role alone is not a structural fault)
        self.stations_complete = True  # every station element was a uniquely keyed object (counts are established)

    def structural(self, i: int) -> bool:
        """The record has a structural fault other than a role outside the dialect."""
        if i not in self.bad_records:
            return False
        faults = self.record_faults.get(i)
        return faults is None or bool(faults - {"FIELDS.ROLE_NOT_IN_DIALECT"})


# ---------------------------------------------------------------------------------------------------------------------
# S8 dialect
# ---------------------------------------------------------------------------------------------------------------------
S8_RECORD_REQUIRED = ("adjudication_ref", "analyte_id", "printed_analyte", "candidate_id", "candidate_input")
S8_EVENT_REQUIRED = ("sample_label", "lab_id", "printed_date", "date_basis", "precision")
DEPTH_FIELDS = ("depth_top_printed", "depth_bottom_printed", "depth_unit", "depth_reference")
SC = "scope_audience_hold_statistics"


def s8_interchange(e: dict, fd: Findings) -> Shape:
    S = planner("s8")
    sh = Shape()
    fd.add("FIELDS.PLACEHOLDER_OR_DRAFT", "fields_roles", "interchange", n=placeholder_hits(e, S._has_marker),
           blocks="CANDIDATE")
    hold = e.get("hold")
    if not _present(e, "hold"):
        fd.add("SCOPE.HOLD", SC, "interchange.hold", blocks="CANDIDATE")
    else:
        for k, v in S.HOLD_FLAGS.items():
            if not isinstance(hold, dict) or hold.get(k) != v:
                fd.add("SCOPE.HOLD_FLAG", SC, f"interchange.hold.{k}", blocks="CANDIDATE")
    b = e.get("boundaries")
    if not _present(e, "boundaries") or not isinstance(b, dict):
        fd.add("SCOPE.BOUNDARIES", SC, "interchange.boundaries", blocks="CANDIDATE")
    else:
        try:
            aud_ok = sorted(b.get("audience") or []) == ["admin", "matrix_admin"]
        except TypeError:
            aud_ok = False
        if not aud_ok:
            fd.add("SCOPE.AUDIENCE", SC, "interchange.boundaries.audience", blocks="CANDIDATE")
        if b.get("statistics_mode") != "S3":
            fd.add("SCOPE.STATISTICS_MODE", SC, "interchange.boundaries.statistics_mode", blocks="CANDIDATE")
        if b.get("member_hidden_metadata") != S.MEMBER_HIDDEN_DENIED:
            fd.add("SCOPE.MEMBER_HIDDEN", SC, "interchange.boundaries.member_hidden_metadata", blocks="CANDIDATE")
    ap = e.get("approvals")
    scope_table = None
    if not _present(e, "approvals") or not isinstance(ap, dict):
        fd.add("FIELDS.APPROVALS", "permission", "interchange.approvals", blocks="CANDIDATE")
        ap = {}
    else:
        for k in ("extraction_fidelity_ref", "staging_policy_ack_ref"):
            if not _present(ap, k):
                fd.add("PROVENANCE.APPROVAL_REF", "source_provenance", f"interchange.approvals.{k}", blocks="CANDIDATE")
        if ap.get("load_permission") not in (True, False):
            fd.add("PERMISSION.LOAD_PERMISSION_FLAG", "permission", "interchange.approvals.load_permission",
                   blocks="CANDIDATE")
        elif ap["load_permission"] is True and not _nb(ap.get("load_permission_ref")):
            fd.add("PERMISSION.LOAD_PERMISSION_REF", "permission", "interchange.approvals.load_permission_ref",
                   blocks="CANDIDATE")
        if ap.get("b4") not in ("ESTABLISHED", "NOT_ESTABLISHED"):
            fd.add("BASIS.B4_STATE", "catalog_units_basis", "interchange.approvals.b4", blocks="CANDIDATE")
        for k in S.COVERAGE_REFS:
            v = ap.get(k)
            if v is not None and not _nb(v):
                fd.add("DESTINATION.COVERAGE_REF_SHAPE", "medium_destination", f"interchange.approvals.{k}",
                       blocks="CANDIDATE")
        if "disposition_scopes" in ap:
            if oracle_refuses(S._validate_scopes_shape, ap["disposition_scopes"], "x"):
                fd.add("SCOPE.DISPOSITION_SCOPES", SC, "interchange.approvals.disposition_scopes", blocks="CANDIDATE")
            else:
                scope_table = sh.scope_table = S._scope_table(e)
    src = e.get("source_document")
    ns = None
    if not _present(e, "source_document") or not _present(src, "sha256") or not _hexish(src["sha256"]):
        fd.add("PROVENANCE.SOURCE_DOCUMENT", "source_provenance", "interchange.source_document.sha256",
               blocks="CANDIDATE")
    else:
        ns = src["sha256"]
    stations = e["stations"] if isinstance(e.get("stations"), list) else None  # a string is never iterated
    if stations is None:
        fd.add("FIELDS.STATIONS", "fields_roles", "interchange.stations", blocks="CANDIDATE")
        sh.stations_complete = False
        stations = []
    elif not stations:  # an empty list establishes no station count either
        sh.stations_complete = False
    for st in stations:
        if not _present(st, "station_key") or not _hashable(st["station_key"]):
            fd.add("FIELDS.STATION_KEY", "fields_roles", "interchange.stations[*].station_key", blocks="CANDIDATE")
            sh.stations_complete = False
            continue
        k = st["station_key"]
        bad = False
        if k in sh.stations:
            sh.stations_complete = False
            fd.add("FIELDS.DUPLICATE_STATION_KEY", "fields_roles", "interchange.stations[*].station_key",
                   blocks="CANDIDATE")
            bad = True
        if not _present(st, "station_label"):
            fd.add("FIELDS.STATION_LABEL", "fields_roles", "interchange.stations[*].station_label", blocks="CANDIDATE")
            bad = True
        loc = st.get("location")
        if not _present(st, "location") or not isinstance(loc, dict) or loc.get("state") not in ("unlocated",
                                                                                                  "located"):
            fd.add("LOCATION.STATE", "event_location", "interchange.stations[*].location.state", blocks="CANDIDATE")
            bad = True
        if bad:
            sh.bad_stations.add(k)
        sh.stations.setdefault(k, st)
    events = e["events"] if isinstance(e.get("events"), list) else None  # a string is never iterated
    if events is None:
        fd.add("FIELDS.EVENTS", "fields_roles", "interchange.events", blocks="CANDIDATE")
        events = []
    idents: dict = {}  # event identity -> first event key
    for ev in events:
        if not _present(ev, "event_key") or not _hashable(ev["event_key"]):
            fd.add("FIELDS.EVENT_KEY", "fields_roles", "interchange.events[*].event_key", blocks="CANDIDATE")
            continue
        k = ev["event_key"]
        bad = False
        if k in sh.events:
            fd.add("EVENT.DUPLICATE_KEY", "event_location", "interchange.events[*].event_key", blocks="CANDIDATE")
            bad = True
        if not _present(ev, "station_key") or not _hashable(ev["station_key"]) or ev["station_key"] not in sh.stations:
            fd.add("EVENT.UNKNOWN_STATION", "event_location", "interchange.events[*].station_key", blocks="CANDIDATE")
            bad = True
        for f in S8_EVENT_REQUIRED:
            if not _present(ev, f):
                fd.add("EVENT.FIELD_MISSING", "event_location", f"interchange.events[*].{f}", blocks="CANDIDATE")
                bad = True
        depth_ok = True
        for f in DEPTH_FIELDS:
            if not _present(ev, f):
                fd.add("EVENT.DEPTH_MISSING", "event_location", f"interchange.events[*].{f}", blocks="CANDIDATE")
                bad, depth_ok = True, False
        if depth_ok:
            if ev["depth_unit"] != "m" or ev["depth_reference"] != "below ground surface":
                fd.add("EVENT.DEPTH_UNIT_OR_REFERENCE", "event_location", "interchange.events[*].depth_unit",
                       blocks="CANDIDATE")
                bad = True
            if not (_decimal_ok(ev["depth_top_printed"]) and _decimal_ok(ev["depth_bottom_printed"])):
                fd.add("EVENT.DEPTH_NUMBER", "event_location", "interchange.events[*].depth_top_printed",
                       blocks="CANDIDATE")
                bad = True
            elif Decimal(str(ev["depth_top_printed"])) > Decimal(str(ev["depth_bottom_printed"])):
                fd.add("EVENT.DEPTH_INVERTED", "event_location", "interchange.events[*].depth_top_printed",
                       blocks="CANDIDATE")
                bad = True
        if ns is not None:
            ident = S.event_identity(ns, ev)
            if ident in idents:  # both events of a duplicated identity are untrusted, whatever their order
                fd.add("EVENT.DUPLICATE_IDENTITY", "event_location", "interchange.events[*]", blocks="CANDIDATE")
                sh.bad_events.add(idents[ident])
                bad = True
            idents.setdefault(ident, k)
        if bad:
            sh.bad_events.add(k)
        sh.events.setdefault(k, ev)
    records = e.get("records") if isinstance(e.get("records"), list) else None  # a string is never iterated
    sh.records_listed = records is not None
    if records is None:
        fd.add("FIELDS.RECORDS", "fields_roles", "interchange.records", blocks="CANDIDATE")
        records = []
    occs: set = set()
    cells: dict = {}
    table_ids: dict = {}
    page_labels: dict = {}
    col_labels: dict = {}
    scopes_used: set = set()
    allowed = S.ORIGINS if scope_table is None else S.ORIGINS | S.RETAINED_ORIGINS
    for i, r in enumerate(records):
        sh.records.append(r)
        bad = False

        def issue(cid: str, group: str, field: str) -> None:
            nonlocal bad
            fd.add(cid, group, f"interchange.records[*].{field}", blocks="CANDIDATE")
            sh.record_faults.setdefault(i, set()).add(cid)
            bad = True

        if not _present(r, "occurrence_id") or not _hashable(r["occurrence_id"]):
            issue("FIELDS.OCCURRENCE_ID", "fields_roles", "occurrence_id")
            sh.bad_records.add(i)
            continue
        if r["occurrence_id"] in occs:
            issue("FIELDS.DUPLICATE_OCCURRENCE", "fields_roles", "occurrence_id")
        occs.add(r["occurrence_id"])
        if not _present(r, "event_key") or not _hashable(r["event_key"]) or r["event_key"] not in sh.events:
            issue("FIELDS.UNKNOWN_EVENT", "fields_roles", "event_key")
        role = r.get("role") if _hashable(r.get("role")) and r.get("role") in S.ROLES else None
        if role is None:
            issue("FIELDS.ROLE_NOT_IN_DIALECT", "fields_roles", "role")
        elif r.get("original_role") != S.ORIGINAL_ROLE[role]:
            issue("FIELDS.ORIGINAL_ROLE", "fields_roles", "original_role")
        if not _present(r, "origin") or not _hashable(r["origin"]) or r["origin"] not in allowed:
            issue("PROVENANCE.ORIGIN", "source_provenance", "origin")
        for f in S8_RECORD_REQUIRED:
            if not _present(r, f):
                issue("PROVENANCE.ADJUDICATION_REF" if f == "adjudication_ref" else "PROVENANCE.RECORD_FIELD",
                      "source_provenance", f)
        if _present(r, "analyte_id") and not _hashable(r["analyte_id"]):  # stricter than the planner: surfaced
            issue("FIELDS.ANALYTE_ID_TYPE", "fields_roles", "analyte_id")
        if not _is_int(r.get("original_line_number")) or r["original_line_number"] < 1:
            issue("PROVENANCE.LINE_NUMBER", "source_provenance", "original_line_number")
        if not _present(r, "original_line_sha256") or not _hexish(r["original_line_sha256"]):
            issue("PROVENANCE.LINE_SHA256", "source_provenance", "original_line_sha256")
        pos = r.get("source_position")
        pos_ok = _present(r, "source_position") and isinstance(pos, dict) and all(
            f in pos and pos[f] is not None for f in ("page", "table", "row_index", "physical_column_index"))
        if pos_ok:
            pos_ok = (_nb(pos["table"]) and _is_int(pos["page"]) and pos["page"] >= 1
                      and all(_is_int(pos[f]) and pos[f] >= 0 for f in ("row_index", "physical_column_index")))
        if not pos_ok:
            issue("PROVENANCE.SOURCE_POSITION", "source_provenance", "source_position")
        elif ns is not None and _present(r, "printed_analyte"):
            if oracle_refuses(S._check_cell_and_labels, ns, r, cells, table_ids, page_labels, col_labels, "x"):
                issue("PROVENANCE.CELL_OR_LABEL_CONFLICT", "source_provenance", "source_position")
        if scope_table is None and "raw_basis" in r:
            issue("SCOPE.RAW_BASIS_WITHOUT_SCOPES", SC, "raw_basis")
        if scope_table is not None and pos_ok:
            sid = scope_table.get((pos["page"], pos["table"]))
            if sid is None:
                issue("SCOPE.RECORD_OUTSIDE_SCOPES", SC, "source_position")
            else:
                scope_origins = S.ORIGINS if sid == S.S8_SCOPE else S.RETAINED_ORIGINS
                if _hashable(r.get("origin")) and r.get("origin") in allowed and r["origin"] not in scope_origins:
                    issue("SCOPE.ORIGIN_NOT_IN_SCOPE", SC, "origin")
                if sid == S.S8_SCOPE and "raw_basis" in r:
                    issue("SCOPE.RAW_BASIS_IN_S8_SCOPE", SC, "raw_basis")
                if sid != S.S8_SCOPE and not (_nb(r.get("unit")) and _nb(r.get("raw_basis"))):
                    issue("SCOPE.RETAINED_SCOPE_UNIT_OR_BASIS", SC, "raw_basis")
                scopes_used.add(sid)
        if r.get("origin") == "REUSED_S7":
            if not _present(r, "accepted_interpretation_input"):
                issue("PROVENANCE.REUSED_INTERPRETATION", "source_provenance", "accepted_interpretation_input")
            if not _present(r, "derivative_line_sha256") or not _hexish(r["derivative_line_sha256"]):
                issue("PROVENANCE.REUSED_DERIVATIVE_SHA256", "source_provenance", "derivative_line_sha256")
        if role == "NOT_ANALYZED":
            if r.get("number") not in (None, "") or r.get("bound_kind"):
                issue("FIELDS.NOT_ANALYZED_CARRIES_VALUE", "fields_roles", "number")
            if not _nb(r.get("printed_text")):
                issue("FIELDS.PRINTED_TEXT", "fields_roles", "printed_text")
        elif role in ("POINT", "BOUND"):
            if not _present(r, "unit"):
                issue("UNITS.PRINTED_UNIT", "catalog_units_basis", "unit")
            if not _present(r, "printed_text"):
                issue("FIELDS.PRINTED_TEXT", "fields_roles", "printed_text")
            if not _present(r, "number") or not _decimal_ok(r["number"]):
                issue("FIELDS.NUMBER", "fields_roles", "number")
            if role == "BOUND" and r.get("bound_kind") != "LESS_THAN":
                issue("FIELDS.BOUND_KIND", "fields_roles", "bound_kind")
            if role == "POINT" and r.get("bound_kind"):
                issue("FIELDS.BOUND_KIND", "fields_roles", "bound_kind")
        if bad:
            sh.bad_records.add(i)
    if scope_table is not None:
        fd.add("SCOPE.DECLARED_SCOPE_UNUSED", SC, "interchange.approvals.disposition_scopes",
               n=len(set(ap["disposition_scopes"]) - scopes_used), blocks="CANDIDATE")
    return sh


def s8_manifest(m: dict, fd: Findings) -> None:
    S = planner("s8")
    fd.add("FIELDS.PLACEHOLDER_OR_DRAFT", "fields_roles", "manifest", n=placeholder_hits(m, S._has_marker),
           blocks="CANDIDATE")
    if not _present(m, "operation_key"):
        fd.add("FIELDS.OPERATION_KEY", "fields_roles", "manifest.operation_key", blocks="CANDIDATE")
    for k in ("export_sha256", "aquatic_response_sha256"):
        if not _present(m, k) or not _hexish(m[k]):
            fd.add("PROVENANCE.PIN", "source_provenance", f"manifest.{k}", blocks="CANDIDATE")
    disp = m.get("staging_disposition")
    if not _present(m, "staging_disposition") or not isinstance(disp, dict):
        fd.add("SCOPE.STAGING_DISPOSITION", SC, "manifest.staging_disposition", blocks="CANDIDATE")
        disp = {}
    else:
        if not _present(disp, "ref"):
            fd.add("SCOPE.RELEASE_REF", SC, "manifest.staging_disposition.ref", blocks="CANDIDATE")
        if disp.get("audience") != "admin_staging":
            fd.add("SCOPE.AUDIENCE", SC, "manifest.staging_disposition.audience", blocks="CANDIDATE")
        if disp.get("statistics_mode") != "S3":
            fd.add("SCOPE.STATISTICS_MODE", SC, "manifest.staging_disposition.statistics_mode", blocks="CANDIDATE")
        if disp.get("member_hidden_metadata") != S.MEMBER_HIDDEN_DENIED:
            fd.add("SCOPE.MEMBER_HIDDEN", SC, "manifest.staging_disposition.member_hidden_metadata",
                   blocks="CANDIDATE")
    bs = m.get("bound_semantics")
    if not _present(m, "bound_semantics") or not isinstance(bs, dict):
        fd.add("BASIS.BOUND_SEMANTICS", "catalog_units_basis", "manifest.bound_semantics", blocks="CANDIDATE")
    else:
        if bs.get("detection_limit_established") not in (True, False):
            fd.add("BASIS.BOUND_SEMANTICS", "catalog_units_basis",
                   "manifest.bound_semantics.detection_limit_established", blocks="CANDIDATE")
        elif bs.get("detection_limit_established") and not bs.get("ref"):
            fd.add("BASIS.BOUND_SEMANTICS_REF", "catalog_units_basis", "manifest.bound_semantics.ref",
                   blocks="CANDIDATE")
        if bs.get("load_bounds_authorized") not in (True, False):
            fd.add("BASIS.BOUND_SEMANTICS", "catalog_units_basis", "manifest.bound_semantics.load_bounds_authorized",
                   blocks="CANDIDATE")
    dra = m.get("dra")
    if not _present(m, "dra") or not isinstance(dra, dict):
        fd.add("SCOPE.DRA", SC, "manifest.dra", blocks="CANDIDATE")
        dra = {}
    else:
        if not _present(dra, "id") or not S.UUID_RE.match(str(dra["id"])):
            fd.add("SCOPE.DRA_ID", SC, "manifest.dra.id", blocks="CANDIDATE")
        for k in ("title", "citation", "release_control_ref", "consumer_hold_ref", "release_caveat"):
            if not _present(dra, k):
                fd.add("SCOPE.DRA_FIELD", SC, f"manifest.dra.{k}", blocks="CANDIDATE")
        if "site_id" not in dra:
            fd.add("SCOPE.DRA_FIELD", SC, "manifest.dra.site_id", blocks="CANDIDATE")
        if (_present(dra, "release_caveat") and S.ROW_NOTE_REQUIRED_PHRASE not in str(dra["release_caveat"])
                and not disp.get("basis_established_ref")):
            fd.add("BASIS.RELEASE_CAVEAT", "catalog_units_basis", "manifest.dra.release_caveat", blocks="CANDIDATE")
    if not _present(m, "overlap_disposition_ref") or not _nb(m["overlap_disposition_ref"]):
        fd.add("OVERLAP.DISPOSITION_REF", "overlap_capacity_evidence", "manifest.overlap_disposition_ref",
               blocks="CANDIDATE")
    if not _present(m, "overlap_candidate_list_sha256") or not _hexish(m["overlap_candidate_list_sha256"]):
        fd.add("OVERLAP.CANDIDATE_LIST_PIN", "overlap_capacity_evidence", "manifest.overlap_candidate_list_sha256",
               blocks="CANDIDATE")
    smap = m.get("substance_map")
    if not isinstance(smap, dict):
        fd.add("CATALOG.SUBSTANCE_MAP", "catalog_units_basis", "manifest.substance_map", blocks="CANDIDATE")
    else:
        fd.add("CATALOG.SUBSTANCE_KEY", "catalog_units_basis", "manifest.substance_map[*]",
               n=sum(1 for v in smap.values() if not _nb(v)), blocks="CANDIDATE")
    if "catalog_mapping_ref" not in m or (m["catalog_mapping_ref"] is not None and not _nb(m["catalog_mapping_ref"])):
        fd.add("CATALOG.MAPPING_REF", "catalog_units_basis", "manifest.catalog_mapping_ref", blocks="CANDIDATE")
    binds = m.get("occurrence_bindings")
    if not isinstance(binds, dict):
        fd.add("CATALOG.BINDINGS", "catalog_units_basis", "manifest.occurrence_bindings", blocks="CANDIDATE")
    else:
        bad = sum(1 for b in binds.values()
                  if not isinstance(b, dict) or not all(_nb(b.get(f)) for f in ("catalog_mapping_ref", "route_to_key",
                                                                                "qualification"))
                  or not _hexish(b.get("decision_sha256"))
                  or ("display_only" in b and not isinstance(b["display_only"], bool)))
        fd.add("CATALOG.BINDING_SHAPE", "catalog_units_basis", "manifest.occurrence_bindings[*]", n=bad,
               blocks="CANDIDATE")
    for k in S.COVERAGE_REFS:
        v = m.get(k)
        if v is not None and not _nb(v):
            fd.add("DESTINATION.COVERAGE_REF_SHAPE", "medium_destination", f"manifest.{k}", blocks="CANDIDATE")
    for k in ("overlap_fresh_snapshot_sha256", "overlap_substantive_sha256", "overlap_recheck_sha256"):
        if not _present(m, k) or not _hexish(m[k]):
            fd.add("OVERLAP.RERUN_PIN", "overlap_capacity_evidence", f"manifest.{k}", blocks="CANDIDATE")
    if not _present(m, "loader_git_sha") or not re.match(r"^[0-9a-f]{40}\Z", str(m["loader_git_sha"])):
        fd.add("PROVENANCE.LOADER_COMMIT", "source_provenance", "manifest.loader_git_sha", blocks="CANDIDATE")
    if "location_correction" in m:
        lc = m["location_correction"]
        if (not isinstance(lc, dict) or set(lc) != {"sha256", "ref"} or not _hexish(lc.get("sha256"))
                or not _nb(lc.get("ref"))):
            fd.add("LOCATION.CORRECTION_PIN", "event_location", "manifest.location_correction", blocks="CANDIDATE")
        elif dra.get("site_id") is None:
            fd.add("LOCATION.CORRECTION_SITE", "event_location", "manifest.dra.site_id", blocks="CANDIDATE")
    if "disposition_scopes" in m and oracle_refuses(S._validate_scopes_shape, m["disposition_scopes"], "x"):
        fd.add("SCOPE.DISPOSITION_SCOPES", SC, "manifest.disposition_scopes", blocks="CANDIDATE")


def s8_cross(e: dict, m: dict, fd: Findings) -> None:
    """Collect-all form of validate_bindings (run only when both documents are structurally valid)."""
    S = planner("s8")
    ap = e["approvals"]
    G, C = "medium_destination", "catalog_units_basis"
    for k in S.COVERAGE_REFS:
        if ap.get(k) != m.get(k):
            fd.add("DESTINATION.COVERAGE_REF_MIRROR", G, f"manifest.{k}", blocks="CANDIDATE")
    if (ap.get("na_record_permission_ref") or ap.get("printed_threshold_representation_ref")) \
            and not ap.get("d1_destination_ref"):
        fd.add("DESTINATION.D1_REF", G, "interchange.approvals.d1_destination_ref", blocks="CANDIDATE")
    if ("disposition_scopes" in ap) != ("disposition_scopes" in m) or ap.get("disposition_scopes") != m.get(
            "disposition_scopes"):
        fd.add("SCOPE.DISPOSITION_SCOPES_MIRROR", SC, "manifest.disposition_scopes", blocks="CANDIDATE")
    for sid, s in (ap.get("disposition_scopes") or {}).items():
        if sid == S.S8_SCOPE:
            continue
        if (s.get("na_record_permission_ref") or s.get("printed_threshold_representation_ref")) \
                and not s.get("d1_destination_ref"):
            fd.add("DESTINATION.D1_REF", G, "interchange.approvals.disposition_scopes[*].d1_destination_ref",
                   blocks="CANDIDATE")
        if s["release_disposition_ref"].strip().casefold() == m["staging_disposition"]["ref"].strip().casefold():
            fd.add("SCOPE.RETAINED_SCOPE_REPEATS_S8_REF", SC,
                   "interchange.approvals.disposition_scopes[*].release_disposition_ref", blocks="CANDIDATE")
    binds, smap = m["occurrence_bindings"], m["substance_map"]
    records = {r["occurrence_id"]: r for r in e["records"]}
    kinds = S._kinds(e, m)
    fd.add("CATALOG.BINDING_UNKNOWN_OCCURRENCE", C, "manifest.occurrence_bindings[*]",
           n=len(set(binds) - set(records)), blocks="CANDIDATE")
    for occ, b in binds.items():
        if occ not in records or kinds[occ][0] == "DEFERRED":
            continue
        r, kind = records[occ], kinds[occ][0]
        if b.get("display_only") is True:
            if r["role"] == "POINT" or kind == "MEASURED":
                fd.add("CATALOG.DISPLAY_ONLY_ON_MEASURED", C, "manifest.occurrence_bindings[*].display_only",
                       blocks="CANDIDATE")
            elif smap.get(r["analyte_id"]) is not None and b["route_to_key"] != smap.get(r["analyte_id"]):
                fd.add("CATALOG.ROUTE_MISMATCH", C, "manifest.occurrence_bindings[*].route_to_key", blocks="CANDIDATE")
            continue
        if r["role"] == "NOT_ANALYZED" or kind == "PRINTED_LESS_THAN":
            fd.add("CATALOG.MEASUREMENT_BINDING_ON_COVERAGE", C, "manifest.occurrence_bindings[*].display_only",
                   blocks="CANDIDATE")
        elif b["route_to_key"] != smap.get(r["analyte_id"]):
            fd.add("CATALOG.ROUTE_MISMATCH", C, "manifest.occurrence_bindings[*].route_to_key", blocks="CANDIDATE")
    has_measured = any(k == "MEASURED" for k, _ in kinds.values())
    has_display = any(b.get("display_only") is True and kinds.get(o, ("DEFERRED",))[0] != "DEFERRED"
                      for o, b in binds.items())
    no_catalog = m["catalog_mapping_ref"] is None or m["catalog_mapping_ref"] == S.NO_CATALOG_MAPPING
    if has_measured:
        if not smap:
            fd.add("CATALOG.SUBSTANCE_MAP_EMPTY", C, "manifest.substance_map", blocks="CANDIDATE")
        if not binds:
            fd.add("CATALOG.BINDINGS_EMPTY", C, "manifest.occurrence_bindings", blocks="CANDIDATE")
        fd.add("CATALOG.MEASURED_WITHOUT_BINDING", C, "manifest.occurrence_bindings",
               n=len(S.unbound_mapped_occurrences(e, m)), blocks="CANDIDATE")
    if (has_measured or has_display) and no_catalog:  # one missing field, one finding
        fd.add("CATALOG.MAPPING_REF_REQUIRED", C, "manifest.catalog_mapping_ref", blocks="CANDIDATE")
    fd.add("DESTINATION.PRINTED_THRESHOLD", G, "interchange.records[*].printed_text", blocks="CANDIDATE",
           n=sum(1 for o, (k, _) in kinds.items()
                 if k == "PRINTED_LESS_THAN" and oracle_refuses(S.printed_threshold, records[o], "x")))


def s8_event_deferrals(sh: Shape) -> dict:
    out: dict = {}
    for k, ev in sh.events.items():
        st = sh.stations.get(ev.get("station_key")) if _hashable(ev.get("station_key")) else None
        loc = st.get("location") if isinstance(st, dict) else None
        if isinstance(loc, dict) and loc.get("state") != "unlocated":
            out[k] = "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE"
        elif (not _calendar_date(ev.get("iso_date")) or ev.get("date_basis") != "source"
              or ev.get("precision") != "day"):
            out[k] = "NO_SOURCE_BACKED_EXACT_DATE"
    return out


def s8_kind(r: dict, e: dict, m: dict, deferral: dict, scope_table: "dict | None" = None) -> tuple:
    """Mirror of the S8 planner kind_of: (kind, deferral reason). Compared with kind_of when the inputs are valid."""
    S = planner("s8")
    if r.get("event_key") in deferral:
        return S.DEFERRED, deferral[r["event_key"]]
    ap = e.get("approvals") or {}
    refs, retained = ap, False
    if scope_table is not None:  # only a validated disposition-scope table (never re-derived from raw input)
        pos = r.get("source_position") or {}
        sid = scope_table.get((pos.get("page"), pos.get("table")))
        if sid is not None and sid != S.S8_SCOPE:
            refs, retained = ap["disposition_scopes"][sid], True
    role = r.get("role")
    if role == "NOT_ANALYZED":
        return ("NOT_ANALYZED", None) if refs.get("na_record_permission_ref") else (S.DEFERRED,
                                                                                     "NA_PERMISSION_ABSENT")
    if role == "BOUND":
        bs = m.get("bound_semantics") or {}
        bounds_ok = bool(bs.get("detection_limit_established") and bs.get("load_bounds_authorized")
                         and ap.get("b4") == "ESTABLISHED")
        if not retained and bounds_ok:
            return "MEASURED", None
        if refs.get("printed_threshold_representation_ref"):
            return "PRINTED_LESS_THAN", None
        return S.DEFERRED, "BOUND_B4_OR_DISPOSITION_UNRESOLVED"
    return "MEASURED", None


def s8_locations(sh: Shape, bound: "dict | None") -> dict:
    """Intake-contract station resolution: exactly one of authenticated coordinates, the approved centroid binding or
    an evidence-backed unlocated disposition. bound is the correction's station map, or None when unevaluable."""
    I = planner("intake")
    out: dict = {}
    for k, st in sh.stations.items():
        if k in sh.bad_stations:
            out[k] = UNEVALUABLE
            continue
        loc = st["location"]
        claims = []
        if loc.get("state") == "located":
            claims.append("AUTHENTICATED_COORDINATES")
        if I.DISPOSITION_KEY in loc:
            claims.append("UNLOCATED_DISPOSITION")
        if bound is None:
            # The correction binding cannot be evaluated: only two in-band claims already decide the station.
            out[k] = "UNRESOLVED" if len(claims) > 1 else UNEVALUABLE
            continue
        if str(k) in bound:
            claims.append("APPROVED_CENTROID_BINDING")
        if len(claims) != 1:
            out[k] = "UNRESOLVED"
        elif claims[0] == "AUTHENTICATED_COORDINATES":
            out[k] = "UNRESOLVED" if I._authenticated_reasons(loc) else "AUTHENTICATED_COORDINATES"
        elif claims[0] == "UNLOCATED_DISPOSITION":
            out[k] = "UNRESOLVED" if I._disposition_reasons(loc[I.DISPOSITION_KEY]) else "UNLOCATED_DISPOSITION"
        else:
            out[k] = "APPROVED_CENTROID_BINDING"
    return out


def _pinned(m: Any, inter: "Input | None") -> bool:
    """The manifest pins exactly these interchange bytes (an unbound pair supports no dependent check)."""
    return (isinstance(m, dict) and inter is not None and inter.byte_sha256 is not None
            and m.get("export_sha256") == inter.byte_sha256)


def _valid_pair(e: Any, m: Any, orc: Oracles, fd: Findings, inter: "Input | None") -> bool:
    ok = (e is not None and m is not None and orc.stages["interchange_structure"]["oracle"] == "ACCEPTED"
          and orc.stages["manifest_structure"]["oracle"] == "ACCEPTED"
          and not fd.has_issue("interchange") and not fd.has_issue("manifest") and not fd.has_issue("stage."))
    if ok and not _pinned(m, inter):
        fd.add("PROVENANCE.EXPORT_PIN_MISMATCH", "source_provenance", "manifest.export_sha256", blocks="CANDIDATE")
        return False
    return ok


def check_s8(inputs: dict, fd: Findings, orc: Oracles, ctx: dict) -> tuple:
    S = planner("s8")
    I = planner("intake")
    inter, man = inputs.get("interchange"), inputs.get("manifest")
    e = inter.doc if inter is not None and inter.usable else None
    m = man.doc if man is not None and man.usable else None
    sh = Shape()
    if e is not None:
        sh = _guard(fd, "interchange_enumeration", s8_interchange, e, fd, default=None) or Shape()
        orc.compare("interchange_structure", oracle_refuses(S.validate_export, e), fd.has_issue("interchange"),
                    failed=fd.stage_failed("interchange_enumeration"))
    else:
        orc.not_applicable("interchange_structure", "INPUT_UNAVAILABLE")
    if m is not None:
        man.canonical_sha256 = fingerprint(m)  # the S8 loader's manifest_sha256: sha256 of canonical JSON
        _guard(fd, "manifest_enumeration", s8_manifest, m, fd)
        orc.compare("manifest_structure", oracle_refuses(S.validate_manifest, m), fd.has_issue("manifest"),
                    failed=fd.stage_failed("manifest_enumeration"))
    else:
        orc.not_applicable("manifest_structure", "INPUT_UNAVAILABLE")
    valid = _valid_pair(e, m, orc, fd, inter)
    cross_bad = False  # a cross-binding issue: no record may be reported as a supported or selected outcome
    if valid:
        before = fd.issues_at("manifest.") + fd.issues_at("interchange.")
        if _guard(fd, "cross_bindings", lambda: (s8_cross(e, m, fd), True)[1], default=False):
            cross_bad = fd.issues_at("manifest.") + fd.issues_at("interchange.") > before
            orc.compare("cross_bindings", oracle_refuses(S.validate_bindings, e, m), cross_bad)
        else:
            orc.not_applicable("cross_bindings", "STAGE_FAILED")
    else:
        orc.not_applicable("cross_bindings", "DEPENDS_ON_VALID_INTERCHANGE_AND_MANIFEST")
        fd.add("CROSS.BINDINGS_AND_COVERAGE_REFS", "catalog_units_basis", "manifest.occurrence_bindings",
               state=UNEVALUABLE, depends_on=("interchange_structure", "manifest_structure"))
    lc_inp = inputs.get("location_correction")
    lc_raw = lc_inp.raw if lc_inp is not None and lc_inp.hash_state != "MISMATCH" else None
    bound: "dict | None" = {}
    pinned = isinstance(m, dict) and "location_correction" in m
    if pinned or lc_raw is not None:
        if not valid:
            bound = None
            fd.add("LOCATION.CORRECTION", "event_location", "manifest.location_correction", state=UNEVALUABLE,
                   depends_on=("interchange_structure", "manifest_structure"))
        elif pinned and lc_raw is None:
            bound = None
            fd.add("LOCATION.CORRECTION_FILE_MISSING", "event_location", "input.location_correction",
                   blocks="CANDIDATE")
        else:
            try:
                got = S.location_expectations(e, m, lc_raw)
                ns = e["source_document"]["sha256"]
                bound = {k[len(ns) + 1:]: v for k, v in got.items()}
            except Exception:  # noqa: BLE001 -- refusal; the message is never echoed
                bound = None
                fd.add("LOCATION.CORRECTION_REJECTED", "event_location", "input.location_correction",
                       blocks="CANDIDATE")
    locs = _guard(fd, "locations", s8_locations, sh, bound, default={})
    if fd.stage_failed("locations"):
        orc.not_applicable("location_resolution", "STAGE_FAILED")
    elif valid and bound is not None:
        res = I.check_intake(inter.raw, man.raw, lc_raw)
        if "MALFORMED_INPUT" in res.get("reasons", []):  # the intake contract refuses an input the loader accepts
            fd.add("LOCATION.INTAKE_INPUT_REFUSED", "event_location", "stage.location_resolution", blocks="CANDIDATE")
            orc.not_applicable("location_resolution", "INTAKE_CONTRACT_REFUSED_INPUT")
        else:
            mine = {str(k): (v if v != "UNRESOLVED" else "INTAKE_LOCATION_UNRESOLVED") for k, v in locs.items()}
            theirs = {r["station_key"]: r["resolution"] for r in res.get("stations", [])}
            orc.agreement("location_resolution", bool(theirs) and mine == theirs)
    else:
        orc.not_applicable("location_resolution", "DEPENDS_ON_VALID_INPUTS_AND_CORRECTION")
    if orc.stages.get("location_resolution", {}).get("state") == "DISAGREES" or fd.has_issue("stage.location_resolution"):
        locs = {k: UNEVALUABLE for k in locs}  # the intake contract refused or disagrees: no station is resolved
    deferral = s8_event_deferrals(sh)
    kinds: dict = {}
    m_ok = isinstance(m, dict) and isinstance(m.get("bound_semantics"), dict) and _pinned(m, inter)
    for i, r in enumerate(sh.records):
        if not isinstance(r, dict):
            kinds[i] = (UNEVALUABLE, "RECORD_MALFORMED")
        elif sh.structural(i):  # structural faults take precedence over every location-independent rule
            kinds[i] = (UNEVALUABLE, "RECORD_OR_EVENT_MALFORMED")
        elif not _hashable(r.get("role")) or r.get("role") not in S.ROLES:
            kinds[i] = ("ROLE_NOT_IN_DIALECT", None)
        elif i in sh.bad_records or r["event_key"] in sh.bad_events or sh.events[r["event_key"]].get(
                "station_key") in sh.bad_stations:
            kinds[i] = (UNEVALUABLE, "RECORD_OR_EVENT_MALFORMED")
        elif not m_ok:
            kinds[i] = (UNEVALUABLE, "MANIFEST_UNAVAILABLE_OR_UNBOUND")
        elif isinstance(e.get("approvals"), dict) and "disposition_scopes" in e["approvals"] and sh.scope_table is None:
            kinds[i] = (UNEVALUABLE, "DISPOSITION_SCOPES_INVALID")
        else:
            kinds[i] = _guard(fd, "kinds", s8_kind, r, e, m, deferral, sh.scope_table,
                              default=(UNEVALUABLE, "KIND_EVALUATION_FAILED"))
    if valid:
        same = _guard(fd, "kinds_oracle", lambda: {sh.records[i]["occurrence_id"]: v for i, v in kinds.items()}
                      == S._kinds(e, m), default=None)
        if same is None:
            orc.not_applicable("kinds", "STAGE_FAILED")
        else:
            orc.agreement("kinds", same, failed=fd.stage_failed("kinds"))
    else:
        orc.not_applicable("kinds", "DEPENDS_ON_VALID_INTERCHANGE_AND_MANIFEST")
    smap = m.get("substance_map") if isinstance(m, dict) and isinstance(m.get("substance_map"), dict) else None
    ap = e.get("approvals") if isinstance(e, dict) and isinstance(e.get("approvals"), dict) else None
    if ap is None or ap.get("load_permission") not in (True, False):
        perm = {"state": UNEVALUABLE, "reason": "APPROVALS_UNAVAILABLE"}
    elif ap["load_permission"] is False:
        perm = {"state": AWAITING_PERMISSION, "reason": "LOAD_PERMISSION_FALSE"}
    elif _nb(ap.get("load_permission_ref")):
        perm = {"state": "REFERENCED", "reason": "PERMISSION_REFERENCE_PRESENT_NOT_GRANTED_BY_THIS_REPORT"}
    else:
        perm = {"state": ISSUE, "reason": "PERMISSION_REFERENCE_MISSING"}
    ctx.update(shape=sh, kinds=kinds, locations=locs, smap=smap, overlap=None, permission=perm,
               pair_ok=valid and not cross_bad and orc.stages.get("cross_bindings", {}).get("state") == "AGREES")
    return e, m


# ---------------------------------------------------------------------------------------------------------------------
# Retained dialect
# ---------------------------------------------------------------------------------------------------------------------
def _exact(obj: Any, keys: set, loc: str, fd: Findings, group: str = "fields_roles") -> bool:
    if not isinstance(obj, dict):
        fd.add("FIELDS.EXACT_KEYS", group, loc, blocks="CANDIDATE")
        return False
    n = len(set(obj) ^ keys)
    fd.add("FIELDS.EXACT_KEYS", group, loc, n=n, blocks="CANDIDATE")
    return n == 0


def r_interchange(e: dict, fd: Findings) -> Shape:
    P = planner("retained")
    S = planner("s8")
    sh = Shape()
    fd.add("FIELDS.PLACEHOLDER_OR_DRAFT", "fields_roles", "interchange", n=placeholder_hits(e, S._has_marker),
           blocks="CANDIDATE")
    _exact(e, P.INTERCHANGE_KEYS, "interchange", fd)
    hold = e.get("hold")
    _exact(hold, P.HOLD_KEYS, "interchange.hold", fd, SC)
    for k, v in P.HOLD_FLAGS.items():
        if not isinstance(hold, dict) or hold.get(k) != v:
            fd.add("SCOPE.HOLD_FLAG", SC, f"interchange.hold.{k}", blocks="CANDIDATE")
    b = e.get("boundaries")
    _exact(b, P.BOUNDARY_KEYS, "interchange.boundaries", fd, SC)
    b = b if isinstance(b, dict) else {}
    if not P._is_audience(b.get("audience")):
        fd.add("SCOPE.AUDIENCE", SC, "interchange.boundaries.audience", blocks="CANDIDATE")
    if b.get("statistics_mode") != "S3":
        fd.add("SCOPE.STATISTICS_MODE", SC, "interchange.boundaries.statistics_mode", blocks="CANDIDATE")
    if b.get("member_hidden_metadata") != P.MEMBER_HIDDEN_DENIED:
        fd.add("SCOPE.MEMBER_HIDDEN", SC, "interchange.boundaries.member_hidden_metadata", blocks="CANDIDATE")
    if not _nb(e.get("cohort_id")):
        fd.add("SCOPE.COHORT_ID", SC, "interchange.cohort_id", blocks="CANDIDATE")
    evr = e.get("evidence")
    if _exact(evr, {"extraction_fidelity_ref", "staging_policy_ack_ref"}, "interchange.evidence", fd,
              "source_provenance"):
        fd.add("PROVENANCE.APPROVAL_REF", "source_provenance", "interchange.evidence[*]",
               n=sum(1 for v in evr.values() if not _nb(v)), blocks="CANDIDATE")
    src = e.get("source_document")
    _exact(src, P.SOURCE_DOCUMENT_KEYS, "interchange.source_document", fd, "source_provenance")
    ns = src.get("sha256") if isinstance(src, dict) and _hex(src.get("sha256")) else None
    if ns is None:
        fd.add("PROVENANCE.SOURCE_DOCUMENT", "source_provenance", "interchange.source_document.sha256",
               blocks="CANDIDATE")
    if not (isinstance(src, dict) and _nb(src.get("registry_id"))):
        fd.add("PROVENANCE.SOURCE_DOCUMENT", "source_provenance", "interchange.source_document.registry_id",
               blocks="CANDIDATE")
    stations = e["stations"] if isinstance(e.get("stations"), list) else []
    if not stations:  # a scalar container or a genuine empty list: one finding either way
        fd.add("FIELDS.STATIONS", "fields_roles", "interchange.stations", blocks="CANDIDATE")
        sh.stations_complete = False
    for st in stations:
        if not isinstance(st, dict):
            fd.add("FIELDS.EXACT_KEYS", "fields_roles", "interchange.stations[*]", blocks="CANDIDATE")
            sh.stations_complete = False
            continue
        bad = not _exact(st, P.STATION_KEYS, "interchange.stations[*]", fd)
        k = st.get("station_key")
        if not _nb(k):
            fd.add("FIELDS.STATION_KEY", "fields_roles", "interchange.stations[*].station_key", blocks="CANDIDATE")
            sh.stations_complete = False
            continue
        if k in sh.stations:
            sh.stations_complete = False
            fd.add("FIELDS.DUPLICATE_STATION_KEY", "fields_roles", "interchange.stations[*].station_key",
                   blocks="CANDIDATE")
            bad = True
        if not _nb(st.get("station_label")):
            fd.add("FIELDS.STATION_LABEL", "fields_roles", "interchange.stations[*].station_label", blocks="CANDIDATE")
            bad = True
        loc = st.get("location")
        if not isinstance(loc, dict) or not isinstance(loc.get("form"), str):  # never an unhashable form to the planner
            fd.add("LOCATION.FORM", "event_location", "interchange.stations[*].location.form", blocks="CANDIDATE")
            bad = True
        elif P.station_location_problems(loc):
            fd.add("LOCATION.UNRESOLVED", "event_location", "interchange.stations[*].location", blocks="CANDIDATE")
            bad = True
        if bad:
            sh.bad_stations.add(k)
        sh.stations.setdefault(k, st)
    idents: dict = {}  # event identity -> first event key
    if not isinstance(e.get("events"), list):  # a scalar container is a finding, never an empty list
        fd.add("FIELDS.EVENTS", "fields_roles", "interchange.events", blocks="CANDIDATE")
    for ev in e["events"] if isinstance(e.get("events"), list) else []:
        if not isinstance(ev, dict):
            fd.add("FIELDS.EXACT_KEYS", "fields_roles", "interchange.events[*]", blocks="CANDIDATE")
            continue
        bad = not _exact(ev, P.EVENT_KEYS, "interchange.events[*]", fd, "event_location")
        k = ev.get("event_key")
        if not _nb(k):
            fd.add("FIELDS.EVENT_KEY", "fields_roles", "interchange.events[*].event_key", blocks="CANDIDATE")
            continue
        if k in sh.events:
            fd.add("EVENT.DUPLICATE_KEY", "event_location", "interchange.events[*].event_key", blocks="CANDIDATE")
            bad = True
        if not _hashable(ev.get("station_key")) or ev.get("station_key") not in sh.stations:
            fd.add("EVENT.UNKNOWN_STATION", "event_location", "interchange.events[*].station_key", blocks="CANDIDATE")
            bad = True
        for f in ("sample_label", "printed_date", "date_basis", "precision"):
            if not _nb(ev.get(f)):
                fd.add("EVENT.FIELD_MISSING", "event_location", f"interchange.events[*].{f}", blocks="CANDIDATE")
                bad = True
        for f in ("lab_id", "lab_certificate", "sample_type", "consultant", "medium_printed"):
            if ev.get(f) is not None and not _nb(ev.get(f)):
                fd.add("EVENT.OPTIONAL_TEXT", "event_location", f"interchange.events[*].{f}", blocks="CANDIDATE")
                bad = True
        if _nb(ev.get("medium_printed")) and ev["medium_printed"] != "sediment":
            fd.add("MEDIUM.PRINTED_NOT_SEDIMENT", "medium_destination", "interchange.events[*].medium_printed",
                   blocks="CANDIDATE", reason="CURRENT_RETAINED_PATH_STORES_SEDIMENT_ONLY")
        if any(ev.get(f) is not None for f in DEPTH_FIELDS):
            if ev.get("depth_unit") != "m" or ev.get("depth_reference") != "below ground surface":
                fd.add("EVENT.DEPTH_UNIT_OR_REFERENCE", "event_location", "interchange.events[*].depth_unit",
                       blocks="CANDIDATE")
                bad = True
            if not (_decimal_ok(ev.get("depth_top_printed")) and _decimal_ok(ev.get("depth_bottom_printed"))):
                fd.add("EVENT.DEPTH_NUMBER", "event_location", "interchange.events[*].depth_top_printed",
                       blocks="CANDIDATE")
                bad = True
            elif Decimal(str(ev["depth_top_printed"])) > Decimal(str(ev["depth_bottom_printed"])):
                fd.add("EVENT.DEPTH_INVERTED", "event_location", "interchange.events[*].depth_top_printed",
                       blocks="CANDIDATE")
                bad = True
        if ns is not None:
            ident = P.event_identity(ns, ev)
            if ident in idents:  # both events of a duplicated identity are untrusted, whatever their order
                fd.add("EVENT.DUPLICATE_IDENTITY", "event_location", "interchange.events[*]", blocks="CANDIDATE")
                sh.bad_events.add(idents[ident])
                bad = True
            idents.setdefault(ident, k)
        if bad:
            sh.bad_events.add(k)
        sh.events.setdefault(k, ev)
    occs: set = set()
    cells: dict = {}
    table_ids: dict = {}
    page_labels: dict = {}
    labels: dict = {}
    if not isinstance(e.get("records"), list):  # a string is never iterated as records
        fd.add("FIELDS.RECORDS", "fields_roles", "interchange.records", blocks="CANDIDATE")
    for i, r in enumerate(e.get("records") if isinstance(e.get("records"), list) else []):
        sh.records.append(r)
        bad = False

        def issue(cid: str, group: str, field: str) -> None:
            nonlocal bad
            fd.add(cid, group, f"interchange.records[*].{field}", blocks="CANDIDATE")
            sh.record_faults.setdefault(i, set()).add(cid)
            bad = True

        if not isinstance(r, dict):
            issue("FIELDS.EXACT_KEYS", "fields_roles", "*")
            sh.bad_records.add(i)
            continue
        if not _exact(r, P.RECORD_KEYS, "interchange.records[*]", fd):
            sh.record_faults.setdefault(i, set()).add("FIELDS.EXACT_KEYS")
            bad = True
        k = r.get("occurrence_id")
        if not _nb(k):
            issue("FIELDS.OCCURRENCE_ID", "fields_roles", "occurrence_id")
            sh.bad_records.add(i)
            continue
        if k in occs:
            issue("FIELDS.DUPLICATE_OCCURRENCE", "fields_roles", "occurrence_id")
        occs.add(k)
        if not _hashable(r.get("event_key")) or r.get("event_key") not in sh.events:
            issue("FIELDS.UNKNOWN_EVENT", "fields_roles", "event_key")
        role = r.get("role") if _hashable(r.get("role")) and r.get("role") in P.ROLES else None
        if role is None:
            issue("FIELDS.ROLE_NOT_IN_DIALECT", "fields_roles", "role")
        elif r.get("original_role") != P.ORIGINAL_ROLE[role]:
            issue("FIELDS.ORIGINAL_ROLE", "fields_roles", "original_role")
        if not _hashable(r.get("origin")) or r.get("origin") not in P.ORIGINS:
            issue("PROVENANCE.ORIGIN", "source_provenance", "origin")
        for f in ("adjudication_ref", "disposition_scope", "analyte_id", "printed_analyte", "candidate_id",
                  "candidate_input", "printed_text"):
            if not _nb(r.get(f)):
                issue("PROVENANCE.ADJUDICATION_REF" if f == "adjudication_ref" else "PROVENANCE.RECORD_FIELD",
                      "source_provenance", f)
        if not _is_int(r.get("original_line_number")) or r["original_line_number"] < 1:
            issue("PROVENANCE.LINE_NUMBER", "source_provenance", "original_line_number")
        if not _hex(r.get("original_line_sha256")):
            issue("PROVENANCE.LINE_SHA256", "source_provenance", "original_line_sha256")
        if r.get("unit") is not None and not _nb(r.get("unit")):
            issue("UNITS.PRINTED_UNIT", "catalog_units_basis", "unit")
        if oracle_refuses(P.validate_position, r.get("source_position"), "x"):
            issue("PROVENANCE.SOURCE_POSITION", "source_provenance", "source_position")
        elif ns is not None and _nb(r.get("printed_analyte")):
            if oracle_refuses(P._check_cell_and_labels, ns, r, cells, table_ids, page_labels, labels, "x"):
                issue("PROVENANCE.CELL_OR_LABEL_CONFLICT", "source_provenance", "source_position")
        if role == "UNINTERPRETED":
            if r.get("number") is not None or r.get("bound_kind") is not None:
                issue("FIELDS.UNINTERPRETED_CARRIES_VALUE", "fields_roles", "number")
        elif role in ("POINT", "BOUND"):
            if not _present(r, "number") or not _decimal_ok(r.get("number")):
                issue("FIELDS.NUMBER", "fields_roles", "number")
            elif role == "BOUND":
                if r.get("bound_kind") != "LESS_THAN":
                    issue("FIELDS.BOUND_KIND", "fields_roles", "bound_kind")
                elif oracle_refuses(P.printed_threshold, r, "x"):
                    issue("DESTINATION.PRINTED_THRESHOLD", "medium_destination", "printed_text")
            else:
                if r.get("bound_kind") is not None:
                    issue("FIELDS.BOUND_KIND", "fields_roles", "bound_kind")
                try:
                    pt = Decimal(r["printed_text"].strip()) if isinstance(r.get("printed_text"), str) else None
                    same = pt is not None and pt.is_finite() and pt == Decimal(str(r["number"]))
                except (InvalidOperation, ValueError):
                    same = False
                if not same:
                    issue("FIELDS.POINT_TEXT_NUMBER", "fields_roles", "printed_text")
        if bad:
            sh.bad_records.add(i)
    evo = e.get("evidence_only")
    evo_listed = isinstance(evo, list)
    sh.records_listed = isinstance(e.get("records"), list)
    if not evo_listed:
        fd.add("DENOMINATOR.EVIDENCE_ONLY_LIST", "denominators", "interchange.evidence_only", blocks="CANDIDATE")
        evo = []
    bad_evo = 0
    for x in evo:
        if (not isinstance(x, dict) or set(x) != {"occurrence_id", "role", "original_line_sha256"}
                or not _nb(x.get("occurrence_id")) or x.get("role") not in P.EVIDENCE_ONLY_ROLES
                or not _hex(x.get("original_line_sha256"))):
            bad_evo += 1
            continue
        if x["occurrence_id"] in occs:
            bad_evo += 1
        occs.add(x["occurrence_id"])
    fd.add("DENOMINATOR.EVIDENCE_ONLY_ENTRY", "denominators", "interchange.evidence_only[*]", n=bad_evo,
           blocks="CANDIDATE")
    if e.get("denominator") != {"records": len(sh.records), "evidence_only": len(evo),
                                "total": len(sh.records) + len(evo)}:
        fd.add("DENOMINATOR.DECLARED", "denominators", "interchange.denominator", blocks="CANDIDATE")
    sh.evidence_only = len(evo) if evo_listed else None  # never a substituted zero
    return sh


def r_manifest(m: dict, fd: Findings) -> None:
    P = planner("retained")
    S = planner("s8")
    C = "catalog_units_basis"
    fd.add("FIELDS.PLACEHOLDER_OR_DRAFT", "fields_roles", "manifest", n=placeholder_hits(m, S._has_marker),
           blocks="CANDIDATE")
    _exact(m, P.MANIFEST_KEYS, "manifest", fd)
    if not _nb(m.get("operation_key")):
        fd.add("FIELDS.OPERATION_KEY", "fields_roles", "manifest.operation_key", blocks="CANDIDATE")
    for k in ("export_sha256", "aquatic_evidence_sha256", "overlap_candidate_list_sha256"):
        if not _hex(m.get(k)):
            fd.add("PROVENANCE.PIN", "source_provenance", f"manifest.{k}", blocks="CANDIDATE")
    disp = m.get("staging_disposition")
    if _exact(disp, {"audience", "statistics_mode", "member_hidden_metadata", "scopes"},
              "manifest.staging_disposition", fd, SC):
        if disp["audience"] != "admin_staging":
            fd.add("SCOPE.AUDIENCE", SC, "manifest.staging_disposition.audience", blocks="CANDIDATE")
        if disp["statistics_mode"] != "S3":
            fd.add("SCOPE.STATISTICS_MODE", SC, "manifest.staging_disposition.statistics_mode", blocks="CANDIDATE")
        if disp["member_hidden_metadata"] != P.MEMBER_HIDDEN_DENIED:
            fd.add("SCOPE.MEMBER_HIDDEN", SC, "manifest.staging_disposition.member_hidden_metadata",
                   blocks="CANDIDATE")
        sc = disp["scopes"]
        if not isinstance(sc, list) or not sc or not all(_nb(x) for x in sc) or len(set(sc)) != len(sc):
            fd.add("SCOPE.RELEASE_SCOPES", SC, "manifest.staging_disposition.scopes", blocks="CANDIDATE")
    dra = m.get("dra")
    if _exact(dra, {"id", "title", "citation", "site_id", "release_caveat"}, "manifest.dra", fd, SC):
        if not isinstance(dra["id"], str) or not P.UUID_RE.match(dra["id"]):
            fd.add("SCOPE.DRA_ID", SC, "manifest.dra.id", blocks="CANDIDATE")
        for k in ("title", "citation", "release_caveat"):
            if not _nb(dra[k]):
                fd.add("SCOPE.DRA_FIELD", SC, f"manifest.dra.{k}", blocks="CANDIDATE")
        if not _is_int(dra["site_id"]) or dra["site_id"] < 1:
            fd.add("SCOPE.DRA_FIELD", SC, "manifest.dra.site_id", blocks="CANDIDATE")
        if _nb(dra["release_caveat"]) and "not established in retained evidence" not in dra["release_caveat"]:
            fd.add("BASIS.RELEASE_CAVEAT", C, "manifest.dra.release_caveat", blocks="CANDIDATE")
    ov = m.get("overlap_recheck")
    if not isinstance(ov, dict) or set(ov) != {"sha256", "substantive_sha256"} or not all(_hex(ov[k]) for k in ov):
        fd.add("OVERLAP.RERUN_PIN", "overlap_capacity_evidence", "manifest.overlap_recheck", blocks="CANDIDATE")
    smap = m.get("substance_map")
    if not isinstance(smap, dict):
        fd.add("CATALOG.SUBSTANCE_MAP", C, "manifest.substance_map", blocks="CANDIDATE")
        smap = {}
    else:
        fd.add("CATALOG.SUBSTANCE_KEY", C, "manifest.substance_map[*]", blocks="CANDIDATE",
               n=sum(1 for b in smap.values() if not isinstance(b, dict)
                     or set(b) != {"key", "catalog_mapping_ref", "match"} or not all(_nb(b[f]) for f in b)))
    cm = m.get("catalog_mapping")
    if (cm is not None or smap) and _exact(cm, P.CATALOG_MAPPING_KEYS, "manifest.catalog_mapping", fd, C) and smap \
            and (not _nb(cm.get("ref")) or not _hex(cm.get("table_sha256"))):
        fd.add("CATALOG.MAPPING_REF_REQUIRED", C, "manifest.catalog_mapping", blocks="CANDIDATE")
    dfa = m.get("deferred_analytes")
    if not isinstance(dfa, dict) or not all(_nb(v) for v in dfa.values()):
        fd.add("CATALOG.DEFERRED_ANALYTES", C, "manifest.deferred_analytes", blocks="CANDIDATE")
    else:
        fd.add("CATALOG.MAPPED_AND_DEFERRED", C, "manifest.deferred_analytes", n=len(set(smap) & set(dfa)),
               blocks="CANDIDATE")
    if oracle_refuses(P.validate_unit_rules, m.get("unit_rules")):
        fd.add("UNITS.RULES", C, "manifest.unit_rules", blocks="CANDIDATE")
    lb = m.get("location_binding")
    if lb is not None and (not isinstance(lb, dict) or set(lb) != {"sha256", "ref"} or not _hex(lb.get("sha256"))
                           or not _nb(lb.get("ref"))):
        fd.add("LOCATION.BINDING_PIN", "event_location", "manifest.location_binding", blocks="CANDIDATE")
    if not _nb(m.get("permission_root")):
        fd.add("PERMISSION.ROOT", "permission", "manifest.permission_root", blocks="CANDIDATE")


def r_cross(e: dict, m: dict, fd: Findings) -> None:
    scopes = set(m["staging_disposition"]["scopes"])
    smap, dfa = m["substance_map"], m["deferred_analytes"]
    analytes = {r["analyte_id"] for r in e["records"]}
    fd.add("SCOPE.RECORD_SCOPE_NOT_RELEASED", SC, "interchange.records[*].disposition_scope",
           n=sum(1 for r in e["records"] if r["disposition_scope"] not in scopes), blocks="CANDIDATE")
    fd.add("CATALOG.ANALYTE_UNCLASSIFIED", "catalog_units_basis", "interchange.records[*].analyte_id",
           n=sum(1 for r in e["records"] if r["role"] in ("POINT", "BOUND") and r["analyte_id"] not in smap
                 and r["analyte_id"] not in dfa), blocks="CANDIDATE")
    stray = (set(smap) | set(dfa) | {u["analyte_id"] for u in m["unit_rules"] if u["analyte_id"]}) - analytes
    fd.add("CATALOG.MANIFEST_ANALYTE_ABSENT", "catalog_units_basis", "manifest.substance_map", n=len(stray),
           blocks="CANDIDATE")


def r_kind(r: dict, m: dict, deferral: dict, held: dict) -> tuple:
    """Mirror of the retained planner kind_of: (kind, reason). A manifest deferral reason code is never echoed."""
    P = planner("retained")
    ev = r["event_key"]
    if ev in deferral:
        return P.DEFERRED, deferral[ev]
    if ev in held:
        return P.HELD, "OVERLAP_PROPOSED_HOLD"
    role = r["role"]
    if role == "UNINTERPRETED":
        return "PRINTED_UNINTERPRETED", None
    if role == "BOUND":
        return (P.DEFERRED, P.PRINTED_UNIT_ABSENT) if r.get("unit") is None else ("PRINTED_LESS_THAN", None)
    if r["analyte_id"] in m["deferred_analytes"]:
        return P.DEFERRED, "ANALYTE_DEFERRED_BY_MANIFEST"
    if r.get("unit") is None:
        return P.DEFERRED, P.PRINTED_UNIT_ABSENT
    return "MEASURED", None


def check_retained(inputs: dict, fd: Findings, orc: Oracles, ctx: dict) -> tuple:
    P = planner("retained")
    inter, man = inputs.get("interchange"), inputs.get("manifest")
    ovl_inp, bnd_inp, perm_inp = inputs.get("overlap_list"), inputs.get("binding_proposal"), inputs.get("permission")
    e = inter.doc if inter is not None and inter.usable else None
    m = man.doc if man is not None and man.usable else None
    sh = Shape()
    if e is not None:
        sh = _guard(fd, "interchange_enumeration", r_interchange, e, fd, default=None) or Shape()
        orc.compare("interchange_structure", oracle_refuses(P.validate_export, e), fd.has_issue("interchange"),
                    failed=fd.stage_failed("interchange_enumeration"))
    else:
        orc.not_applicable("interchange_structure", "INPUT_UNAVAILABLE")
    if m is not None:
        try:
            man.canonical_sha256 = P.manifest_sha256(m)  # canonical JSON + LF, the retained manifest pin
        except (TypeError, ValueError):
            man.canonical_sha256 = None
        # The retained loader refuses a manifest FILE that is not exactly canonical JSON plus one LF.
        if man.canonical_sha256 is None or man.byte_sha256 != man.canonical_sha256:
            fd.add("MANIFEST.NOT_CANONICAL_SERIALIZATION", "inputs", "input.manifest.serialization",
                   blocks="CANDIDATE")
        _guard(fd, "manifest_enumeration", r_manifest, m, fd)
        orc.compare("manifest_structure", oracle_refuses(P.validate_manifest, m), fd.has_issue("manifest"),
                    failed=fd.stage_failed("manifest_enumeration"))
    else:
        orc.not_applicable("manifest_structure", "INPUT_UNAVAILABLE")
    valid = _valid_pair(e, m, orc, fd, inter) and not fd.has_issue("input.manifest.serialization")
    cross_bad = False  # a cross-binding issue: no record may be reported as a supported or selected outcome
    overlap = None
    if valid:
        before = fd.issues_at("manifest.") + fd.issues_at("interchange.")
        if _guard(fd, "cross", lambda: (r_cross(e, m, fd), True)[1], default=False):
            cross_bad = fd.issues_at("manifest.") + fd.issues_at("interchange.") > before
            orc.compare("cross", oracle_refuses(P.validate_cross, e, m), cross_bad)
        else:
            orc.not_applicable("cross", "STAGE_FAILED")
        if ovl_inp is not None and ovl_inp.usable:
            try:
                overlap = P.validate_overlap_list(e, m, ovl_inp.raw)
            except Exception:  # noqa: BLE001
                fd.add("OVERLAP.CANDIDATE_LIST_REJECTED", "overlap_capacity_evidence", "input.overlap_list",
                       blocks="CANDIDATE")
        else:
            fd.add("OVERLAP.CANDIDATE_LIST", "overlap_capacity_evidence", "input.overlap_list", state=UNEVALUABLE,
                   depends_on=("overlap_list",))
    else:
        orc.not_applicable("cross", "DEPENDS_ON_VALID_INTERCHANGE_AND_MANIFEST")
        fd.add("CROSS.SCOPES_AND_ANALYTES", "catalog_units_basis", "manifest.substance_map", state=UNEVALUABLE,
               depends_on=("interchange_structure", "manifest_structure"))
        fd.add("OVERLAP.CANDIDATE_LIST", "overlap_capacity_evidence", "input.overlap_list", state=UNEVALUABLE,
               depends_on=("interchange_structure", "manifest_structure"))
    form_b: "bool | None" = None
    has_form_b = any(s["location"].get("form") == P.FORM_B for k_, s in sh.stations.items()
                     if k_ not in sh.bad_stations and isinstance(s.get("location"), dict))
    binding_val: Any = None
    binding_known = False  # the planner's binding value is known (needed to validate permission contents)
    if valid and not has_form_b:
        # A supplied proposal is validated even when no station uses Form B (the planner refuses an irrelevant one).
        braw = bnd_inp.raw if bnd_inp is not None and bnd_inp.hash_state != "MISMATCH" else None
        try:
            binding_val, binding_known = P.location_binding_proposal(e, m, braw), True
        except Exception:  # noqa: BLE001 -- the message is never echoed
            binding_known = False
            if bnd_inp is not None:
                fd.add("LOCATION.BINDING_PROPOSAL_REJECTED", "event_location", "input.binding_proposal",
                       blocks="CANDIDATE")
            elif m.get("location_binding") is not None:  # the manifest names a proposal the loader needs
                fd.add("LOCATION.BINDING_PROPOSAL_MISSING", "event_location", "input.binding_proposal",
                       blocks="CANDIDATE")
    if has_form_b:
        if not valid:
            form_b = None
        elif bnd_inp is None or bnd_inp.raw is None:
            form_b = False
            fd.add("LOCATION.BINDING_PROPOSAL_MISSING", "event_location", "input.binding_proposal", blocks="CANDIDATE")
        else:
            try:
                binding_val = P.location_binding_proposal(e, m, bnd_inp.raw if bnd_inp.hash_state != "MISMATCH"
                                                          else None)
                binding_known = True
                form_b = True
            except Exception:  # noqa: BLE001
                form_b = False
                fd.add("LOCATION.BINDING_PROPOSAL_REJECTED", "event_location", "input.binding_proposal",
                       blocks="CANDIDATE")
    locs: dict = {}
    for k, st in sh.stations.items():
        loc = st.get("location")
        if (k in sh.bad_stations or not isinstance(loc, dict) or not isinstance(loc.get("form"), str)
                or P.station_location_problems(loc)):
            locs[k] = UNEVALUABLE  # a malformed location form cannot be evaluated (dependent records UNEVALUABLE)
        elif loc["form"] == P.FORM_A:
            locs[k] = "AUTHENTICATED_COORDINATES"
        elif loc["form"] == P.FORM_C:
            locs[k] = "UNLOCATED_DISPOSITION"
        else:
            locs[k] = {True: "APPROVED_CENTROID_BINDING", False: "UNRESOLVED", None: UNEVALUABLE}[form_b]
    deferral = {k: P.NO_SOURCE_BACKED_EXACT_DATE for k, ev in sh.events.items()
                if not _calendar_date(ev.get("iso_date")) or ev.get("date_basis") != "source"
                or ev.get("precision") != "day"}
    held: dict = {}
    if overlap is not None:
        held = {k: True for k, ev in sh.events.items()
                if (P._label_key(ev["sample_label"]), ev.get("iso_date")) in overlap["proposed_hold"]}
    kinds: dict = {}
    m_ok = isinstance(m, dict) and isinstance(m.get("deferred_analytes"), dict) and _pinned(m, inter)
    for i, r in enumerate(sh.records):
        if not isinstance(r, dict):
            kinds[i] = (UNEVALUABLE, "RECORD_MALFORMED")
        elif sh.structural(i):  # structural faults take precedence over every location-independent rule
            kinds[i] = (UNEVALUABLE, "RECORD_OR_EVENT_MALFORMED")
        elif not _hashable(r.get("role")) or r.get("role") not in P.ROLES:
            kinds[i] = ("ROLE_NOT_IN_DIALECT", None)
        elif i in sh.bad_records or r["event_key"] in sh.bad_events:
            kinds[i] = (UNEVALUABLE, "RECORD_OR_EVENT_MALFORMED")
        elif not m_ok:
            kinds[i] = (UNEVALUABLE, "MANIFEST_UNAVAILABLE_OR_UNBOUND")
        elif overlap is None and r["event_key"] not in deferral:
            kinds[i] = (UNEVALUABLE, "OVERLAP_LIST_UNAVAILABLE")
        else:
            kinds[i] = _guard(fd, "kinds", r_kind, r, m, deferral, held,
                              default=(UNEVALUABLE, "KIND_EVALUATION_FAILED"))
    if valid and overlap is not None:
        def _agree() -> bool:
            agree = True
            for i, r in enumerate(e["records"]):
                k, rsn, _cls = P.kind_of(r, m, deferral, held)
                mk, mrsn = kinds[i]
                if mrsn == "ANALYTE_DEFERRED_BY_MANIFEST":
                    mrsn = m["deferred_analytes"][r["analyte_id"]]
                agree = agree and (k, rsn) == (mk, mrsn)
            return agree
        same = _guard(fd, "kinds_oracle", _agree, default=None)
        if same is None:
            orc.not_applicable("kinds", "STAGE_FAILED")
        else:
            orc.agreement("kinds", same, failed=fd.stage_failed("kinds"))
    else:
        orc.not_applicable("kinds", "DEPENDS_ON_VALID_INPUTS_AND_OVERLAP_LIST")
    # Permission (a later stage): absent = awaiting; present = shape and the known pins only. The candidate-plan pin
    # needs saved plan evidence and stays UNEVALUABLE.
    perm = {"state": AWAITING_PERMISSION, "reason": "NO_PERMISSION_FILE_SUPPLIED"}
    if perm_inp is not None:
        doc = perm_inp.doc if perm_inp.usable else None
        if doc is None:
            perm = {"state": UNEVALUABLE, "reason": "PERMISSION_INPUT_UNUSABLE"}
        elif set(doc) != P.PERMISSION_KEYS or not isinstance(doc.get("candidate"), dict) or set(
                doc["candidate"]) != set(P.PERMISSION_CANDIDATE_KEYS):
            fd.add("PERMISSION.SHAPE", "permission", "permission", blocks="PERMISSION")
            perm = {"state": ISSUE, "reason": "PERMISSION_SHAPE"}
        else:
            known = {"interchange_sha256": inter.byte_sha256 if inter else None,
                     "manifest_sha256": man.canonical_sha256 if man else None,
                     "overlap_candidate_list_sha256": ovl_inp.byte_sha256 if ovl_inp else None,
                     "location_binding_proposal_sha256": bnd_inp.byte_sha256 if bnd_inp else None}
            bad = [k for k, v in known.items() if v is not None and doc["candidate"].get(k) != v]
            # Without a supplied proposal, a valid pair's manifest still says what the binding pin must be: its
            # location_binding.sha256, or a KNOWN null when it names none. Either way it is compared, never skipped.
            lb = m.get("location_binding") if isinstance(m, dict) else None
            if bnd_inp is None and valid:
                want = lb.get("sha256") if isinstance(lb, dict) and _hex(lb.get("sha256")) else None
                if (lb is None or want is not None) and doc["candidate"].get("location_binding_proposal_sha256") != want:
                    bad.append("location_binding_proposal_sha256")
            fd.add("PERMISSION.CANDIDATE_PIN_MISMATCH", "permission", "permission.candidate", n=len(bad),
                   blocks="PERMISSION")
            # Contents (scope, refs, release control, overlap dispositions) through the existing pure validator. The
            # candidate pins are compared above; here the permission's own pins stand in so only contents are judged.
            if overlap is None or not binding_known:
                fd.add("PERMISSION.CONTENTS", "permission", "permission", state=UNEVALUABLE,
                       depends_on=("overlap_list", "binding_proposal"))
            elif oracle_refuses(P.validate_permission, doc,
                                candidate={**doc["candidate"], "cohort_id": e.get("cohort_id")},
                                manifest=m, overlap=overlap, binding=binding_val, has_form_b=has_form_b):
                fd.add("PERMISSION.CONTENTS", "permission", "permission", blocks="PERMISSION")
                bad.append("contents")
            fd.add("PERMISSION.CANDIDATE_PLAN_PIN", "permission", "permission.candidate.candidate_plan_sha256",
                   state=UNEVALUABLE, depends_on=("saved_plan_evidence",),
                   reason="CANDIDATE_PLAN_PIN_NEEDS_SAVED_PLAN_EVIDENCE")
            perm = {"state": ISSUE if bad else UNEVALUABLE,
                    "reason": ("CANDIDATE_PIN_MISMATCH" if [b for b in bad if b != "contents"] else
                               "PERMISSION_CONTENTS_REFUSED" if bad else "CANDIDATE_PLAN_PIN_NEEDS_SAVED_PLAN_EVIDENCE")}
    smap = m.get("substance_map") if isinstance(m, dict) and isinstance(m.get("substance_map"), dict) else None
    ctx.update(shape=sh, kinds=kinds, locations=locs, smap=smap, overlap=overlap, permission=perm, manifest=m,
               pair_ok=valid and not cross_bad and orc.stages.get("cross", {}).get("state") == "AGREES")
    return e, m


# ---------------------------------------------------------------------------------------------------------------------
# Destinations, counts, reuse fingerprints
# ---------------------------------------------------------------------------------------------------------------------
EVIDENCE_REASONS = {"NO_SOURCE_BACKED_EXACT_DATE", "LOCATION_NOT_AUTHENTICATED_A2A_OUT_OF_SCOPE", "PRINTED_UNIT_ABSENT",
                    "MEDIUM_NOT_ESTABLISHED", "MEDIUM_CONFLICT", "OVERLAP_PROPOSED_HOLD"}


def medium_state(dialect: str, ev: Any, claims: set) -> str:
    """AFFIRMATIVE only from a printed retained medium of 'sediment'. Attributed claims never establish medium; they
    can only reveal a conflict."""
    printed = ev.get("medium_printed") if dialect == "retained" and isinstance(ev, dict) else None
    sources = set(claims)
    if isinstance(printed, str):
        sources.add(printed.strip().casefold())
    if printed is not None and printed != "sediment":  # the printed refusal holds whatever a claim says
        return "REFUSED"
    if len(sources) > 1:
        return "CONFLICT"
    return "AFFIRMATIVE" if printed == "sediment" else "UNKNOWN"


def _unit_rule(m: Any, r: Any) -> Any:
    """The retained planner's pure unit_rule for this record, or None when absent or not computable."""
    try:
        return planner("retained").unit_rule(m, r.get("analyte_id"), r.get("unit"))
    except Exception:  # noqa: BLE001 -- an uncomputable rule is an absent rule (never a crash)
        return None


def destinations(dialect: str, ctx: dict, medium_claims: set, fd: Findings) -> tuple:
    """Per-record destination class: (class counts, deferred by reason, medium summary)."""
    sh: Shape = ctx["shape"]
    out: list = []
    failed: set = set()
    for i, r in enumerate(sh.records):
        try:
            structural = (not isinstance(r, dict) or sh.structural(i)
                          or (_hashable(r.get("event_key")) and r.get("event_key") in sh.bad_events))
            out.append(_destination(dialect, r, sh, ctx, ctx["kinds"][i], medium_claims, structural))
        except Exception as exc:  # noqa: BLE001 -- the record is UNEVALUABLE and the failure is listed, never clean
            out.append((UNEVALUABLE, "DESTINATION_EVALUATION_FAILED", "UNKNOWN"))
            failed.add(type(exc).__name__)
    for name in sorted(failed):
        fd.add("DIAGNOSTIC.STAGE_FAILED", "inputs", "stage.destinations", blocks="CANDIDATE", reason=name)
    classes = {c: 0 for c in DESTINATION_CLASSES + (UNEVALUABLE,)}
    reasons: dict = {}
    for cls, reason, _med in out:
        classes[cls] += 1
        if cls in (DEFERRED_PENDING_EVIDENCE, DEFERRED_PENDING_DESTINATION) and reason != "OVERLAP_PROPOSED_HOLD":
            reasons[reason] = reasons.get(reason, 0) + 1
    medium = {"coverage_only_medium_not_affirmative": sum(1 for c, _r, md in out if c == PERMISSIBLE_COVERAGE_ONLY
                                                         and md != "AFFIRMATIVE"),
              "medium_conflict": sum(1 for _c, rsn, _m in out if rsn == "MEDIUM_CONFLICT"),
              "overlap_held": sum(1 for _c, rsn, _m in out if rsn == "OVERLAP_PROPOSED_HOLD")}
    return classes, dict(sorted(reasons.items())), medium


def _destination(dialect: str, r: Any, sh: Shape, ctx: dict, kind_reason: tuple, medium_claims: set,
                 structural: bool = False) -> tuple:
    """One record's (class, reason, medium state)."""
    out: list = []
    kind, reason = kind_reason
    if True:
        ev = sh.events.get(r.get("event_key")) if isinstance(r, dict) and _hashable(r.get("event_key")) else None
        med = medium_state(dialect, ev, medium_claims)
        if structural:  # a structurally malformed record or event is never reported as a verified outcome
            out.append((UNEVALUABLE, reason if kind == UNEVALUABLE else "RECORD_OR_EVENT_MALFORMED", med))
        elif med == "REFUSED":  # the current retained path refuses a printed non-sediment medium (event-level fact)
            out.append((VERIFIED_REFUSAL, "PRINTED_MEDIUM_REFUSED_BY_CURRENT_PATH", med))
        elif kind == "ROLE_NOT_IN_DIALECT":  # location-independent: no destination whatever the location
            out.append((DEFERRED_PENDING_DESTINATION, "ROLE_NOT_IN_DIALECT", med))
        elif kind == UNEVALUABLE:  # a dependency (manifest, overlap list, ...) is unavailable
            out.append((UNEVALUABLE, reason, med))
        elif ev is not None and \
                ctx.get("locations", {}).get(ev.get("station_key") if _hashable(ev.get("station_key")) else None) \
                in (None, UNEVALUABLE):  # a record depends on its station's location resolution
            out.append((UNEVALUABLE, "STATION_LOCATION_UNEVALUABLE", med))
        elif ev is not None and ctx["locations"].get(ev.get("station_key")) == "UNRESOLVED":
            out.append((DEFERRED_PENDING_EVIDENCE, "STATION_LOCATION_UNRESOLVED", med))
        elif kind in ("DEFERRED", "OVERLAP_HELD"):
            out.append((DEFERRED_PENDING_EVIDENCE if reason in EVIDENCE_REASONS else DEFERRED_PENDING_DESTINATION,
                        reason, med))
        elif kind in ("NOT_ANALYZED", "PRINTED_LESS_THAN", "PRINTED_UNINTERPRETED"):
            out.append((PERMISSIBLE_COVERAGE_ONLY, None, med))
        elif kind == "MEASURED":
            smap = ctx.get("smap")
            if dialect == "s8" and (smap is None or r.get("analyte_id") not in smap):
                out.append((DEFERRED_PENDING_DESTINATION, "CATALOG_MAPPING_ABSENT", med))
            elif dialect == "retained" and _unit_rule(ctx.get("manifest"), r) is None:
                # no applicable storage-unit rule for this printed unit: the existing path has no destination
                out.append((DEFERRED_PENDING_DESTINATION, "UNIT_MAPPING_ABSENT", med))
            elif med == "AFFIRMATIVE":
                out.append((SUPPORTED_MEASUREMENT, None, med))
            else:
                out.append((DEFERRED_PENDING_EVIDENCE,
                            "MEDIUM_CONFLICT" if med == "CONFLICT" else "MEDIUM_NOT_ESTABLISHED", med))
        else:
            out.append((UNEVALUABLE, "UNKNOWN_KIND", med))
    cls, rsn, md = out[0]
    if cls in (SUPPORTED_MEASUREMENT, PERMISSIBLE_COVERAGE_ONLY) and not ctx.get("pair_ok", False):
        # a positive outcome needs a structurally valid, export-pinned, cross-checked pair
        return UNEVALUABLE, "DEPENDS_ON_VALID_CROSS_CHECKED_PAIR", md
    return cls, rsn, md


def count(value: "int | None", *, reason: str = "NOT_SUPPLIED", not_established: bool = False) -> dict:
    if value is None:
        return {"state": NOT_ESTABLISHED if not_established else UNKNOWN, "value": None, "reason": reason}
    return {"state": ZERO if value == 0 else ESTABLISHED, "value": value, "reason": None}


def reuse_fingerprints(dialect: str, e: Any, m: Any, inputs: dict, medium_claims: "set | None" = None) -> dict:
    def safe(fn):
        try:
            return fingerprint(fn())
        except Exception:  # noqa: BLE001 -- an uncomputable term is unknown
            return None

    role_keys = ("role", "original_role", "bound_kind", "adjudication_ref")
    if not isinstance(e, dict) or not isinstance(m, dict):
        return {"planned_rows": None, **{d: None for d in REUSE_DEPENDENCIES}}
    rows = safe(lambda: {"source": e["source_document"], "stations": e["stations"], "events": e["events"],
                         "records": [{k: v for k, v in r.items() if k not in role_keys} for r in e["records"]]})
    recs = e.get("records") if isinstance(e.get("records"), list) else []  # a scalar is never iterated
    sci_records = [{k: r.get(k) for k in role_keys} for r in recs if isinstance(r, dict)]
    ap_all = e.get("approvals") if isinstance(e.get("approvals"), dict) else {}
    # Audience: hold, boundaries, staging, and the declared disposition scopes (interchange and manifest).
    aud = safe(lambda: {"hold": e["hold"], "boundaries": e["boundaries"], "staging": m["staging_disposition"],
                        "scopes": {"interchange": ap_all.get("disposition_scopes"),
                                   "manifest": m.get("disposition_scopes")}})
    if dialect == "s8":
        ap = e.get("approvals") if isinstance(e.get("approvals"), dict) else {}
        overlap = safe(lambda: {"approvals": {k: ap.get(k) for k in ("overlap_disposition_ref",
                                                                     "overlap_candidate_list_sha256")},
                                "manifest": {k: m[k] for k in ("overlap_disposition_ref",
                                                               "overlap_candidate_list_sha256",
                                                               "overlap_fresh_snapshot_sha256",
                                                               "overlap_substantive_sha256",
                                                               "overlap_recheck_sha256")}})
        catalog = safe(lambda: {k: m[k] for k in ("substance_map", "occurrence_bindings", "catalog_mapping_ref")})
        sci = safe(lambda: {"records": sci_records, "b4": ap["b4"], "bound_semantics": m["bound_semantics"],
                            "coverage": {k: ap.get(k) for k in planner("s8").COVERAGE_REFS}})
    else:
        ovl = inputs.get("overlap_list")
        overlap = safe(lambda: {"pin": m["overlap_candidate_list_sha256"], "recheck": m["overlap_recheck"],
                                "list": ovl.byte_sha256 if ovl is not None else None})
        catalog = safe(lambda: {k: m[k] for k in ("substance_map", "catalog_mapping", "deferred_analytes",
                                                   "unit_rules")})
        sci = safe(lambda: {"records": sci_records})

    def byte_sha(role):
        inp = inputs.get(role)
        return inp.byte_sha256 if inp is not None else None
    # Row-driving location inputs and the write target (DRA identity, operation) are dependencies too.
    if dialect == "s8":
        location = safe(lambda: {"pin": m.get("location_correction"), "bytes": byte_sha("location_correction")})
    else:
        location = safe(lambda: {"pin": m.get("location_binding"), "bytes": byte_sha("binding_proposal")})
    target = safe(lambda: {"dra": m.get("dra"), "operation_key": m.get("operation_key")})
    return {"planned_rows": rows, "overlap": overlap, "catalog": catalog, "scientific_role": sci, "audience": aud,
            "location": location, "target": target,
            # each accepted medium entry by its matched byte digest and claim (target and scope are the index's)
            "medium_evidence": None if medium_claims is None else fingerprint(sorted(medium_claims))}


def reuse_compare(dialect: str, current: dict, prior: "Input | None") -> dict:
    base = {"recheck_required": [], "unknown_terms": [], "reason": None}
    if prior is None:
        return {**base, "state": NOT_ASSESSED, "reason": "NO_PRIOR_REPORT_SUPPLIED"}
    doc = prior.doc if prior.usable else None
    reuse = doc.get("reuse") if isinstance(doc, dict) else None
    pfp = reuse.get("fingerprints") if isinstance(reuse, dict) else None
    if not isinstance(pfp, dict) or doc.get("dialect") != dialect or doc.get("command") != "check":
        return {**base, "state": UNEVALUABLE, "reason": "PRIOR_REPORT_UNUSABLE"}
    if current["planned_rows"] is None or pfp.get("planned_rows") is None:
        return {**base, "state": UNEVALUABLE, "reason": "PLANNED_ROW_FINGERPRINT_UNKNOWN"}
    if current["planned_rows"] != pfp.get("planned_rows"):
        return {**base, "state": "NOT_REUSABLE", "reason": "PLANNED_ROWS_CHANGED"}
    unknown = sorted(d for d in REUSE_DEPENDENCIES if current.get(d) is None or pfp.get(d) is None)
    changed = sorted(d for d in REUSE_DEPENDENCIES if d not in unknown and current[d] != pfp[d])
    state = RECHECK_REQUIRED if changed else (TARGETED_DECISION_REQUIRED if unknown else REUSE_CANDIDATE_NOT_A_GRANT)
    return {**base, "state": state, "recheck_required": changed, "unknown_terms": unknown}


# ---------------------------------------------------------------------------------------------------------------------
# Evidence index (status, and check when an index is supplied)
# ---------------------------------------------------------------------------------------------------------------------
def freshness(observed: Any, as_of: datetime.datetime, max_age: "int | None") -> tuple:
    t = parse_utc(observed)
    if t is None:
        return "INVALID_TIMESTAMP", "MALFORMED"
    if t > as_of:
        return "INVALID_TIMESTAMP", "FUTURE"
    if max_age is None:
        return "NOT_EVALUATED", "NO_THRESHOLD"
    return ("STALE", None) if (as_of - t).total_seconds() > max_age * 3600 else ("FRESH", None)


def _receipt_values(dialect: str, doc: Any, raw: bytes, target: dict, scope: Any,
                    manifest_sha256: "str | None" = None, canonical_manifest: "str | None" = None) -> tuple:
    """(established stage values, target_state, scope_state, reason) for a supported receipt dialect."""
    if dialect in (ROLE_SCHEMAS["s8"]["interchange"], ROLE_SCHEMAS["retained"]["interchange"]):
        if not isinstance(doc, dict) or doc.get("schema") != dialect or not isinstance(doc.get("records"), list):
            return {}, "UNKNOWN", "NOT_APPLICABLE", "RECEIPT_SHAPE"
        if sha256_hex(raw) != target["interchange_sha256"]:
            return {}, "MISMATCH", "NOT_APPLICABLE", "TARGET_MISMATCH"
        name = "s8" if dialect == ROLE_SCHEMAS["s8"]["interchange"] else "retained"
        if oracle_refuses(planner(name).validate_export, doc):  # the existing pure validator must accept it
            return {}, "MATCH", "NOT_APPLICABLE", "RECEIPT_INTERCHANGE_INVALID"
        recs = doc["records"]
        if dialect == ROLE_SCHEMAS["s8"]["interchange"]:
            return {"evidence_total": len(recs)}, "MATCH", "NOT_APPLICABLE", None
        evo = doc.get("evidence_only")
        if not isinstance(evo, list) or doc.get("denominator") != {"records": len(recs), "evidence_only": len(evo),
                                                                    "total": len(recs) + len(evo)}:
            return {}, "MATCH", "NOT_APPLICABLE", "DENOMINATOR_UNVERIFIED"
        return {"evidence_total": len(recs) + len(evo), "excluded_evidence_only": len(evo)}, "MATCH", \
            "NOT_APPLICABLE", None
    if dialect == RECEIPT_INTAKE:
        if not isinstance(doc, dict) or doc.get("schema") != RECEIPT_INTAKE or doc.get("status") not in ("PASS",
                                                                                                         "FAIL"):
            return {}, "UNKNOWN", "NOT_APPLICABLE", "RECEIPT_SHAPE"
        if not _intake_receipt_complete(doc):
            return {}, "UNKNOWN", "NOT_APPLICABLE", "RECEIPT_SHAPE"
        if doc.get("interchange_sha256") != target["interchange_sha256"]:
            return {}, "MISMATCH", "NOT_APPLICABLE", "TARGET_MISMATCH"
        if manifest_sha256 == "":
            return {}, "MATCH", "UNKNOWN", "MANIFEST_UNAVAILABLE"  # check mode without manifest bytes: never bound
        if manifest_sha256 is not None and doc.get("manifest_sha256") != manifest_sha256:
            return {}, "MATCH", "MISMATCH", "MANIFEST_MISMATCH"  # check mode: a receipt for another manifest
        # The receipt's own status, attributed to it by name (never a pass token of this report).
        return {"intake_location_gate": f"RECEIPT_REPORTS_{doc['status']}"}, "MATCH", "NOT_APPLICABLE", None
    if dialect in (RECEIPT_S8_DRY_RUN, RECEIPT_RETAINED_DRY_RUN):
        if not isinstance(doc, dict) or doc.get("mode") != "dry-run" or not isinstance(doc.get("counts"), dict):
            return {}, "UNKNOWN", "UNKNOWN", "RECEIPT_SHAPE"
        # A printed dry-run receipt carries no input identity: its target cannot be matched, so nothing is established.
        return {}, "NOT_IN_RECEIPT", "UNKNOWN", "TARGET_NOT_IN_RECEIPT"
    if dialect in (RECEIPT_S8_APPLY, RECEIPT_RETAINED_APPLY):
        if not isinstance(doc, dict) or doc.get("mode") != "apply" or not isinstance(doc.get("counts"), dict):
            return {}, "UNKNOWN", "UNKNOWN", "RECEIPT_SHAPE"
        if doc.get("interchange_sha256") != target["interchange_sha256"]:
            return {}, "MISMATCH", "UNKNOWN", "TARGET_MISMATCH"
        if doc.get("operation_key") != scope:
            return {}, "MATCH", "MISMATCH", "SCOPE_MISMATCH"
        if canonical_manifest is not None and doc.get("manifest_sha256") != canonical_manifest:
            return {}, "MATCH", "MISMATCH", "MANIFEST_MISMATCH"  # check mode: an apply for another manifest
        if dialect == RECEIPT_RETAINED_APPLY and doc.get("rehearsal") is not False:
            return {}, "MATCH", "MATCH", "REHEARSAL_OR_UNSTATED"
        c = doc["counts"]
        if not all(_is_int(c.get(k)) and c[k] >= 0 for k in ("positions_insert", "positions_matched",
                                                               "positions_update", "deferred")):
            return {}, "MATCH", "MATCH", "PARTIAL_RECEIPT"
        rb = doc.get("readback")
        if not (isinstance(rb, dict) and rb.get("ok") is True and isinstance(rb.get("replay_counts"), dict)
                and _is_int(rb["replay_counts"].get("positions_matched"))):
            return {}, "MATCH", "MATCH", "PARTIAL_RECEIPT"
        if not all(_hex(doc.get(k)) for k in ("manifest_sha256", "plan_sha256")):  # the printed summary's pins
            return {}, "MATCH", "MATCH", "PARTIAL_RECEIPT"
        rc = rb["replay_counts"]
        if not all(_is_int(rc.get(k)) for k in ("positions_insert", "positions_update", "positions_matched")):
            return {}, "MATCH", "MATCH", "PARTIAL_RECEIPT"
        represented = c["positions_insert"] + c["positions_matched"] + c["positions_update"]
        verified = rc["positions_matched"]
        # The loader prints readback ok only when every written position replays exactly: nothing left to insert
        # or correct and every represented position matched. Anything else is not the loader's own receipt.
        if rc["positions_insert"] != 0 or rc["positions_update"] != 0 or verified != represented:
            return {}, "MATCH", "MATCH", "INCONSISTENT_READBACK"
        if dialect == RECEIPT_RETAINED_APPLY and not (  # the retained apply output always carries overlap_held
                _is_int(c.get("overlap_held")) and c["overlap_held"] >= 0):
            return {}, "MATCH", "MATCH", "PARTIAL_RECEIPT"
        vals = {"backend_represented": represented, "backend_verified": verified, "deferred": c["deferred"]}
        if dialect == RECEIPT_RETAINED_APPLY and _is_int(c.get("overlap_held")):
            vals["overlap_held"] = c["overlap_held"]
        return vals, "MATCH", "MATCH", None
    return {}, "UNKNOWN", "UNKNOWN", "UNSUPPORTED_RECEIPT_DIALECT"


def _intake_receipt_complete(doc: dict) -> bool:
    """The full s8-intake-contract-result/v1 shape the audited intake contract emits: exactly its keys, its check
    version, list fields, nonnegative integer counts consistent with the listed stations and unresolved entries, and
    a PASS only with no reasons and nothing unresolved."""
    intake = planner("intake")
    shape = intake._empty_result()
    lists = ("reasons", "details", "stations", "unresolved")
    if set(doc) != set(shape) or doc.get("check_version") != intake.CHECK_VERSION:
        return False
    if not all(isinstance(doc[k], list) for k in lists):
        return False
    c = doc["counts"]
    if not isinstance(c, dict) or set(c) != set(shape["counts"]) or not all(_is_int(v) and v >= 0 for v in c.values()):
        return False
    if c["stations"] != len(doc["stations"]) or c["unresolved"] != len(doc["unresolved"]):
        return False
    # Hash causality of the builder: the three hashes are set together after every input is snapshotted, so they
    # are all null only for a MALFORMED_INPUT raised while snapshotting; any other result has both main hashes.
    hashes = [doc[k] for k in ("interchange_sha256", "manifest_sha256", "location_correction_sha256")]
    if any(h is not None and not _hex(h) for h in hashes):
        return False
    if intake.MALFORMED_INPUT in (doc["reasons"] if isinstance(doc["reasons"], list) else ()):
        if not (all(h is None for h in hashes) or (_hex(hashes[0]) and _hex(hashes[1]))):
            return False
    elif not (_hex(hashes[0]) and _hex(hashes[1])):
        return False
    outcomes = tuple(intake.RESOLUTIONS) + (intake.INTAKE_LOCATION_UNRESOLVED,)
    for st in doc["stations"]:  # each station result as the contract builds it
        if (not isinstance(st, dict) or not _nb(st.get("station_key")) or not isinstance(st.get("events"), list)
                or not isinstance(st.get("claims"), list) or not isinstance(st.get("reasons"), list)
                or st.get("resolution") not in outcomes):
            return False
    keys = [st["station_key"] for st in doc["stations"]]
    if len(set(keys)) != len(keys):  # one result per station
        return False
    all_events = [str(ev) for st in doc["stations"] for ev in st["events"]]
    if len(set(all_events)) != len(all_events):  # every event belongs to exactly one station
        return False
    resolved = {r: sum(1 for st in doc["stations"] if st["resolution"] == r) for r in intake.RESOLUTIONS}
    if any(c[r] != n for r, n in resolved.items()) or sum(resolved.values()) + c["unresolved"] != c["stations"]:
        return False
    # the unresolved list names exactly the stations whose resolution is unresolved
    if sorted(map(str, doc["unresolved"])) != sorted(str(st["station_key"]) for st in doc["stations"]
                                                     if st["resolution"] == intake.INTAKE_LOCATION_UNRESOLVED):
        return False
    # Every station result, in either status: a resolved station has exactly its own claim, that resolution's
    # evidence fields and no reasons; an unresolved station carries its reasons.
    required = {intake.AUTHENTICATED_COORDINATES: ("precision", "provenance_ref"),
                intake.UNLOCATED_DISPOSITION: ("disposition_ref", "evidence_ref"),
                intake.APPROVED_CENTROID_BINDING: ("binding_ref", "binding_sha256", "source_site_id", "precision")}
    base = {"station_key", "events", "claims", "resolution", "reasons"}

    def field_ok(name: str, v: Any) -> bool:
        if name == "binding_sha256":
            return _hex(v)
        if name == "source_site_id":
            return _is_int(v) and v > 0
        return _nb(v)  # references and precision: non-blank strings
    for st in doc["stations"]:
        if not all(_nb(x) for x in st["events"]) or not all(_nb(x) for x in st["reasons"]):
            return False
        if not all(x in intake.RESOLUTIONS for x in st["claims"]):
            return False
        # each element at most once, claims in the builder's own order, events sorted as the builder sorts them
        if (st["claims"] != sorted(set(st["claims"]), key=intake.RESOLUTIONS.index)
                or len(set(st["reasons"])) != len(st["reasons"]) or st["events"] != sorted(set(st["events"]))):
            return False
        if st["resolution"] in intake.RESOLUTIONS:  # exactly that form's keys, typed, no reasons, its own claim
            need = required[st["resolution"]]
            if (set(st) != base | set(need) or st["reasons"] or st["claims"] != [st["resolution"]]
                    or not all(field_ok(f, st[f]) for f in need)):
                return False
        elif set(st) != base or not st["reasons"]:  # unresolved: the base keys only, with its reasons
            return False
    # Reason vocabularies and the batch-reason consistency of the contract's own result builder.
    batch_vocab = {intake.MALFORMED_INPUT, intake.INTERCHANGE_SHA_MISMATCH, intake.LOCATION_BINDING_REJECTED,
                   intake.NO_STATIONS, intake.INTAKE_LOCATION_UNRESOLVED}
    station_vocab = {intake.NO_LOCATION_RESOLUTION, intake.MULTIPLE_RESOLUTIONS, intake.COORDINATES_INVALID,
                     intake.SRID_INVALID, intake.PRECISION_MISSING, intake.PROVENANCE_REF_MISSING,
                     intake.DISPOSITION_INVALID, intake.DISPOSITION_REF_MISSING, intake.EVIDENCE_REF_MISSING}
    if (not all(isinstance(x, str) and x in batch_vocab for x in doc["reasons"])
            or not all(_nb(x) for x in doc["details"]) or not all(_nb(x) for x in doc["unresolved"])
            or not all(x in station_vocab for st in doc["stations"] for x in st["reasons"])):
        return False
    if bool(doc["unresolved"]) != (intake.INTAKE_LOCATION_UNRESOLVED in doc["reasons"]):
        return False
    if intake.NO_STATIONS in doc["reasons"] and doc["stations"]:  # emitted only for an empty station list
        return False
    # The builder's causal states: MALFORMED_INPUT returns at once (that reason and one detail alone, no station
    # results, zero counts); otherwise an empty station list always adds NO_STATIONS, each batch reason appears once,
    # and a rejected location binding binds nothing (no centroid claims).
    if len(set(doc["reasons"])) != len(doc["reasons"]):
        return False
    if intake.MALFORMED_INPUT in doc["reasons"]:
        if (doc["reasons"] != [intake.MALFORMED_INPUT] or len(doc["details"]) != 1 or doc["stations"]
                or doc["unresolved"] or any(v != 0 for v in c.values())):
            return False
    elif not doc["stations"] and intake.NO_STATIONS not in doc["reasons"]:
        return False
    if intake.LOCATION_BINDING_REJECTED in doc["reasons"] and any(
            intake.APPROVED_CENTROID_BINDING in st["claims"] for st in doc["stations"]):
        return False
    # Details come only from the detail-bearing batch reasons, and each such reason carries its detail.
    detailed = {intake.MALFORMED_INPUT, intake.INTERCHANGE_SHA_MISMATCH, intake.LOCATION_BINDING_REJECTED}
    codes = [d.split(":", 1)[0] for d in doc["details"]]
    if len(set(codes)) != len(codes) or any(c_ not in detailed or c_ not in doc["reasons"] for c_ in codes):
        return False
    if any(r_ in detailed and r_ not in codes for r_ in doc["reasons"]):
        return False
    # An unresolved station's reasons match its claims: none -> NO_LOCATION_RESOLUTION; several ->
    # MULTIPLE_RESOLUTIONS; one -> that claim's own reason codes (a centroid binding is never unresolved).
    coord = {intake.COORDINATES_INVALID, intake.SRID_INVALID, intake.PRECISION_MISSING, intake.PROVENANCE_REF_MISSING}
    disp = {intake.DISPOSITION_INVALID, intake.DISPOSITION_REF_MISSING, intake.EVIDENCE_REF_MISSING}
    for st in doc["stations"]:
        if st["resolution"] != intake.INTAKE_LOCATION_UNRESOLVED:
            continue
        cl, rs = st["claims"], set(st["reasons"])
        ok = ((not cl and rs == {intake.NO_LOCATION_RESOLUTION})
              or (len(cl) > 1 and rs == {intake.MULTIPLE_RESOLUTIONS})
              or (cl == [intake.AUTHENTICATED_COORDINATES] and rs and rs <= coord)
              or (cl == [intake.UNLOCATED_DISPOSITION] and rs and rs <= disp))
        if not ok:
            return False
    if doc["status"] == "FAIL":  # the contract fails exactly when a batch reason exists
        return bool(doc["reasons"])
    # A PASS: bound to a manifest, at least one station, no batch reasons or details, nothing unresolved.
    return (_hex(doc["manifest_sha256"]) and bool(doc["stations"]) and not doc["reasons"] and not doc["details"]
            and not doc["unresolved"])


def _claim_complete(claim: Any) -> bool:
    """A claim names its stage (a supported stage, or null for none) and its counts (supported stages, nonnegative
    integers). Anything less is a bare pointer, never read."""
    if not isinstance(claim, dict) or "stage" not in claim or not isinstance(claim.get("counts"), dict):
        return False
    if claim["stage"] is not None and claim["stage"] not in STAGES:
        return False
    return all(k in STAGES and _is_int(v) and v >= 0 for k, v in claim["counts"].items())


def _role_freshness(entries: list) -> dict:
    out: dict = {}
    for role in ("overlap", "capacity"):
        rows = [r for r in entries if r["role"] == role]
        if not rows:
            out[role] = {"state": NOT_ESTABLISHED, "freshness": "NOT_EVALUATED", "entries": [],
                         "reason": "NO_EVIDENCE_SUPPLIED"}
            continue
        states = sorted({r["freshness"] for r in rows})
        out[role] = {"state": NOT_ESTABLISHED,  # no receipt dialect can establish live overlap or capacity offline
                     "freshness": states[0] if len(states) == 1 else "MIXED", "entries": [r["entry"] for r in rows],
                     "reason": "ATTRIBUTED_ONLY_NO_LIVE_CLAIM"}
    return out


def evaluate_index(idx: Input, as_of: datetime.datetime, max_age: "int | None", reader: Reader,
                   expect_target: "dict | None", expect_scope: Any, fd: Findings,
                   expect_manifest: "str | None" = None, canonical_manifest: "str | None" = None) -> dict:
    """Entries, stages, medium claims and per-role freshness from a cohort-evidence-index/v1 document. An entry is
    read only when it is complete and names this index's exact target and scope; its bytes are parsed only after
    they match the entry's expected SHA-256, and only a supported receipt dialect can establish a stage."""
    stages = {s: {"stage": s, "state": NOT_ESTABLISHED, "value": None, "reason": "NO_SUPPORTING_RECEIPT",
                  "sources": [], "attributed": []} for s in STAGES}
    out = {"entries": [], "stages": stages, "medium_claims": set(), "medium_evidence": None,  # unknown until read
           "freshness": _role_freshness([]), "target_state": None, "scope_state": None}
    doc = idx.doc
    if doc is None:
        return out
    target, scope = doc.get("target"), doc.get("scope")
    if (not isinstance(target, dict) or set(target) != {"dialect", "interchange_sha256"}
            or not isinstance(target.get("dialect"), str) or target.get("dialect") not in ROLE_SCHEMAS
            or not _hex(target.get("interchange_sha256"))
            or not _nb(scope)):
        fd.add("EVIDENCE.INDEX_TARGET_OR_SCOPE", "overlap_capacity_evidence", "evidence_index.target",
               blocks="EVIDENCE")
        return out
    out["target_state"] = "MATCH" if expect_target is None or expect_target == target else "MISMATCH"
    out["scope_state"] = "MATCH" if expect_scope is None or expect_scope == scope else "MISMATCH"
    if out["target_state"] == "MISMATCH" or out["scope_state"] == "MISMATCH":
        fd.add("EVIDENCE.INDEX_NOT_FOR_THIS_CANDIDATE", "overlap_capacity_evidence", "evidence_index.target",
               blocks="EVIDENCE")
        return out
    entries = doc.get("entries")
    if not isinstance(entries, list):
        fd.add("EVIDENCE.INDEX_ENTRIES", "overlap_capacity_evidence", "evidence_index.entries", blocks="EVIDENCE")
        return out
    out["medium_evidence"] = []  # the index is read from here on: an empty list is a real evaluation
    observed: dict = {}  # pre-pass: one receipt observed at two different times is detected before any read
    for x in entries:
        if isinstance(x, dict) and _hex(x.get("expected_sha256")) and parse_utc(x.get("observed_at")) is not None:
            # keyed by receipt identity only: the same bytes listed under two roles are still one receipt
            observed.setdefault(x["expected_sha256"], set()).add(x["observed_at"])
    values: dict = {}
    for n, x in enumerate(entries, start=1):
        row = {"entry": n, "role": None, "receipt_dialect": None, "hash_state": "NOT_READ", "target_state": None,
               "scope_state": None, "freshness": None, "freshness_reason": None, "state": NOT_ESTABLISHED,
               "reason": None, "established": {}, "attributed_stage": None, "attributed_counts": {}}
        out["entries"].append(row)
        if not isinstance(x, dict):
            row["reason"] = "MALFORMED_ENTRY"
            continue
        role = x.get("role") if x.get("role") in EVIDENCE_ROLES else "UNRECOGNIZED"
        row["role"] = role
        rd = x.get("receipt_dialect")
        row["receipt_dialect"] = rd if rd in SUPPORTED_RECEIPTS else ("UNSUPPORTED" if rd is not None else None)
        claim = x.get("claim") if isinstance(x.get("claim"), dict) else {}
        if claim.get("stage") in STAGES:
            row["attributed_stage"] = claim["stage"]
            stages[claim["stage"]]["attributed"].append(n)
        counts = claim.get("counts") if isinstance(claim.get("counts"), dict) else {}
        row["attributed_counts"] = {k: v for k, v in sorted(counts.items()) if k in STAGES and _is_int(v) and v >= 0}
        if "observed_at" not in x:  # absent: a bare pointer (below), never an invalid-timestamp diagnostic
            row["freshness"], row["freshness_reason"] = "NOT_EVALUATED", "OBSERVED_AT_ABSENT"
        else:
            row["freshness"], row["freshness_reason"] = freshness(x.get("observed_at"), as_of, max_age)
        if _hex(x.get("expected_sha256")) and len(observed.get(x["expected_sha256"], ())) > 1:
            row["freshness"], row["freshness_reason"] = "INVALID_TIMESTAMP", "INCONSISTENT"
        if "observed_at" in x and row["freshness"] == "INVALID_TIMESTAMP":
            # a present but malformed, future or inconsistent timestamp is decided first and never read (an absent one
            # is a bare pointer, below)
            row["reason"] = f"INVALID_TIMESTAMP_{row['freshness_reason']}"
            continue
        # any present role value other than null or a blank string is named (strings and non-strings alike)
        if role == "UNRECOGNIZED" and x.get("role") is not None and not (isinstance(x.get("role"), str)
                                                                     and not x["role"].strip()):
            row["reason"] = "UNSUPPORTED_ROLE"  # attributed only, never read
            fd.add("EVIDENCE.UNSUPPORTED_ROLE", "overlap_capacity_evidence", "evidence_index.entries[*].role",
                   state=NOT_ESTABLISHED, reason="ATTRIBUTED_ONLY_NEVER_READ")
            continue
        if (any(k not in x for k in INDEX_ENTRY_KEYS) or not _nb(x.get("path")) or not _hex(x.get("expected_sha256"))
                or role == "UNRECOGNIZED" or not _claim_complete(x.get("claim"))
                or not (rd is None or _nb(rd))):  # null = an explicitly undeclared (attributed-only) dialect
            row["reason"] = "BARE_POINTER_OR_INCOMPLETE_ENTRY"  # never read
            continue
        row["target_state"] = "MATCH" if x.get("target") == target else "MISMATCH"
        row["scope_state"] = "MATCH" if x.get("scope") == scope else "MISMATCH"
        if row["target_state"] != "MATCH" or row["scope_state"] != "MATCH":
            row["reason"] = "TARGET_OR_SCOPE_MISMATCH"  # never read
            continue
        raw = reader.read(x["path"])
        if raw is None:
            row["hash_state"], row["reason"] = "UNREADABLE", "UNREADABLE"
            continue
        if sha256_hex(raw) != x["expected_sha256"]:
            row["hash_state"], row["reason"] = "MISMATCH", "EXPECTED_SHA256_MISMATCH"  # never parsed
            continue
        row["hash_state"] = "MATCH"
        if role == "medium" and _nb(claim.get("medium")):  # a blank claim never creates a conflict
            # Hash, target and scope matched. An attributed medium claim still never establishes medium; it can only
            # reveal a conflict.
            out["medium_claims"].add(claim["medium"].strip().casefold())
            out["medium_evidence"].append([x["expected_sha256"], claim["medium"].strip().casefold()])
        if row["receipt_dialect"] in (None, "UNSUPPORTED"):
            row["reason"] = "ATTRIBUTED_UNSUPPORTED_RECEIPT"
            continue
        if row["receipt_dialect"] not in ROLE_DIALECTS.get(role, ()):
            row["reason"] = "ROLE_DIALECT_MISMATCH"  # stays attributed
            continue
        if RECEIPT_TARGET_DIALECT.get(row["receipt_dialect"]) != target.get("dialect"):
            row["reason"] = "RECEIPT_NOT_FOR_TARGET_DIALECT"  # stays attributed, never parsed
            continue
        rdoc, pstate = strict_parse(raw)
        if rdoc is None:
            row["reason"] = pstate
            continue
        vals, tstate, sstate, reason = _receipt_values(row["receipt_dialect"], rdoc, raw, target, scope,
                                                       expect_manifest, canonical_manifest)
        if tstate != "MATCH":
            row["target_state"] = tstate
        if sstate == "MISMATCH":
            row["scope_state"] = "MISMATCH"
        row["reason"] = reason
        disputed = [k for k, v in row["attributed_counts"].items() if k in vals and vals[k] != v]
        if disputed:
            row["reason"] = "CLAIM_DISPUTED_BY_RECEIPT"
            for k in disputed:
                values.setdefault(k, []).append(("DISPUTED", n))
            vals = {k: v for k, v in vals.items() if k not in disputed}
        if vals:
            row["state"] = ESTABLISHED
            row["established"] = dict(sorted(vals.items()))
            for k, v in vals.items():
                values.setdefault(k, []).append((v, n))
    # A supported receipt that was rejected (bad timestamp, hash, shape, readback, binding) is an exception, never a
    # silent entry reason; deliberately unsupported or attributed-only entries stay attributed.
    rejected = sum(1 for r in out["entries"] if r["receipt_dialect"] in SUPPORTED_RECEIPTS
                   and isinstance(r["reason"], str) and r["reason"] in REJECTED_RECEIPT_REASONS
                   or isinstance(r["reason"], str) and r["reason"].startswith("INVALID_TIMESTAMP_")
                   and r["receipt_dialect"] in SUPPORTED_RECEIPTS)
    fd.add("EVIDENCE.SUPPORTED_RECEIPT_REJECTED", "overlap_capacity_evidence", "evidence_index.entries[*]",
           n=rejected, blocks="EVIDENCE")
    for k, vs in values.items():
        distinct = {v for v, _ in vs}
        st = stages[k]
        st["sources"] = sorted(n for _, n in vs)
        if "DISPUTED" in distinct or len(distinct) > 1:
            st.update(state=UNKNOWN, value=None, reason="DISPUTED")
        else:
            v = next(iter(distinct))
            st.update(state=ZERO if v == 0 else ESTABLISHED, value=v, reason=None)
    out["freshness"] = _role_freshness(out["entries"])
    return out


def evidence_findings(ev: dict, fd: Findings) -> None:
    for role in ("overlap", "capacity"):
        f = ev["freshness"][role]
        fd.add(f"EVIDENCE.{role.upper()}", "overlap_capacity_evidence", f"evidence.{role}", state=f["state"],
               reason=f"{f['reason']}:{f['freshness']}")


def _reconcile_partition(stages: dict, total: dict, fd: Findings) -> None:
    """Receipt-sourced outcomes are a partition of the evidence total: represented + deferred (+ retained
    overlap_held) can never exceed it. A contradiction makes every contributing stage UNKNOWN (COUNTS.INCONSISTENT).
    Only receipt-sourced stage values are summed (never the diagnostic's own record classes)."""
    if total["state"] not in (ESTABLISHED, ZERO) or not _is_int(total["value"]):
        return
    parts = [k for k in ("backend_represented", "deferred", "overlap_held")
             if stages[k]["state"] in (ESTABLISHED, ZERO) and _is_int(stages[k]["value"])]
    if sum(stages[k]["value"] for k in parts) > total["value"]:
        # backend_verified comes from the same receipt and equals represented: it falls with it
        if "backend_represented" in parts and stages["backend_verified"]["state"] in (ESTABLISHED, ZERO):
            parts.append("backend_verified")
        for k in parts:
            stages[k].update(state=UNKNOWN, value=None, reason="INCONSISTENT_WITH_OTHER_COUNTS")
            fd.add("COUNTS.INCONSISTENT", "denominators", f"stage.{k}", state=UNKNOWN,
                   reason="PARTITION_EXCEEDS_EVIDENCE_TOTAL")


def _reconcile_counts(c: dict, fd: Findings) -> None:
    """Impossible relationships between established counts (represented or verified above the evidence total,
    verified above represented) make the larger count UNKNOWN, with an explicit finding; never a fraction above 1."""
    def est(k):
        return c[k]["state"] in (ESTABLISHED, ZERO) and _is_int(c[k]["value"])
    # Each count here is a subset of the evidence total (or of what was represented); no cross-receipt sums.
    checks = (("backend_represented", "evidence_total"), ("backend_verified", "evidence_total"),
              ("backend_verified", "backend_represented"), ("deferred", "evidence_total"),
              ("overlap_held", "evidence_total"), ("selected", "evidence_total"),
              ("excluded_evidence_only", "evidence_total"))
    bad = sorted({hi for hi, lo in checks if hi in c and lo in c and est(hi) and est(lo)
                  and c[hi]["value"] > c[lo]["value"]})
    for k in bad:
        c[k].update(state=UNKNOWN, value=None, reason="INCONSISTENT_WITH_OTHER_COUNTS")
        fd.add("COUNTS.INCONSISTENT", "denominators", f"stage.{k}", state=UNKNOWN,
               reason="EXCEEDS_A_COUNT_IT_IS_PART_OF")


def lane_summary(total: dict, rep: dict) -> dict:
    if total["state"] not in (ESTABLISHED, ZERO):
        return {"denominator": UNKNOWN, "backend_represented_of_total": None, "lane": UNKNOWN}
    if rep["state"] not in (ESTABLISHED, ZERO):
        return {"denominator": ESTABLISHED, "backend_represented_of_total": None, "lane": NOT_ESTABLISHED}
    lane = "INCOMPLETE" if rep["value"] < total["value"] else NOT_ESTABLISHED  # completion is never asserted
    return {"denominator": ESTABLISHED, "backend_represented_of_total": f"{rep['value']}/{total['value']}",
            "lane": lane}


# ---------------------------------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------------------------------
def _base_report(command: str, dialect: "str | None", as_of: str, max_age: "int | None") -> dict:
    return {"schema": REPORT_SCHEMA, "command": command, "dialect": dialect, "as_of": as_of,
            "max_age_hours": max_age, "diagnostic_only": DIAGNOSTIC_ONLY,
            "statistical_eligibility": NOT_ASSESSED, "scientific_classification": NOT_ASSESSED}


def _mark_index_failed(ev: dict, reason: str = "STAGE_FAILED") -> None:
    """A supplied index that was not evaluated reads as such (STAGE_FAILED or an unavailable binding), never as
    absent evidence."""
    ev["target_state"] = ev["scope_state"] = reason
    ev["medium_evidence"] = None  # never evaluated: unknown, not a confirmed absence
    for role in ev["freshness"]:
        ev["freshness"][role]["reason"] = reason
    for st in ev["stages"].values():
        st["reason"] = reason


def _stage_count(st: dict) -> dict:
    return {"state": st["state"], "value": st["value"], "reason": st["reason"]}


def top_result(findings: list, perm: "dict | None") -> str:
    if any(f["state"] == ISSUE for f in findings):
        return EXCEPTIONS_LISTED
    if perm is None or perm.get("state") in (AWAITING_PERMISSION, UNEVALUABLE, NOT_ASSESSED):
        return NO_EXC_PERMISSION_NOT_EVALUATED
    return NO_EXC_DECISIONS_PENDING


MANIFEST_PINS = {"s8": {"overlap_recheck": ("overlap_recheck_sha256",), "location_correction": ("location_correction",
                                                                                                "sha256")},
                 "retained": {"overlap_list": ("overlap_candidate_list_sha256",),
                              "binding_proposal": ("location_binding", "sha256")}}


def reserve_index_paths(idx: "Input | None", reader: Reader) -> None:
    """Every non-blank path an index entry names is reserved against --out as soon as the index is parsed, whatever
    later happens to the index (unbound candidate, target/scope mismatch, incomplete entry) and whether or not the
    entry is ever read."""
    doc = idx.parsed if idx is not None else None  # also an unsupported-version index (never evaluated)
    entries = doc.get("entries") if isinstance(doc, dict) else None
    for x in entries if isinstance(entries, list) else ():
        if isinstance(x, dict) and _nb(x.get("path")):
            reader.reserve(x["path"])


def _manifest_pin(dialect: str, role: str, man: "Input | None") -> "str | None":
    """The manifest's pin for a secondary input, when the manifest is usable and the pin is a valid digest."""
    path = MANIFEST_PINS.get(dialect, {}).get(role)
    if path is None or man is None or not man.usable:
        return None
    v: Any = man.doc
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
    return v if _hex(v) else None


def run_check(dialect: str, paths: dict, expect: dict, as_of_text: str, max_age: "int | None",
              reader: "Reader | None" = None) -> dict:
    reader = reader or Reader()
    as_of = parse_utc(as_of_text)
    fd, orc, ctx = Findings(), Oracles(), {}
    schemas = {**ROLE_SCHEMAS[dialect], **COMMON_ROLES}
    inputs: dict = {}
    # Primary inputs first, so a manifest pin can serve as the expected hash of a secondary input (checked before
    # that input is ever parsed).
    for role in sorted(paths, key=lambda r: (r not in ("interchange", "manifest"), r)):
        if role not in schemas:
            fd.add("INPUT.ROLE_NOT_IN_DIALECT", "inputs", f"input.{role}", blocks="NOTHING_READ")
            continue
        # An explicit expectation supplements, never overrides, the manifest pin: the bytes must match both.
        wanted = tuple(x for x in (expect.get(role), _manifest_pin(dialect, role, inputs.get("manifest")))
                       if x is not None)
        inputs[role] = load_input(role, paths[role], wanted or None, schemas[role], reader)
    for role in sorted(expect):
        if role not in paths:
            fd.add("INPUT.EXPECTED_ROLE_NOT_SUPPLIED", "inputs", f"input.{role}", blocks="NOTHING")
    for role in REQUIRED_ROLES[dialect]:
        if role not in inputs:
            fd.add("INPUT.REQUIRED_MISSING", "inputs", f"input.{role}", blocks="CHECKS_ON_THIS_INPUT")
    input_findings(inputs, fd)
    e, m = (check_s8 if dialect == "s8" else check_retained)(inputs, fd, orc, ctx)
    inter = inputs.get("interchange")
    if dialect == "s8":  # the overlap recheck is a hash pin only, never executed
        rc = inputs.get("overlap_recheck")
        if rc is None:
            fd.add("OVERLAP.RECHECK_FILE", "overlap_capacity_evidence", "input.overlap_recheck", state=NOT_ASSESSED,
                   reason="NOT_SUPPLIED_HASH_PIN_ONLY")
        elif rc.hash_state == "MISMATCH":  # checked against the manifest pin before parsing (never parsed)
            fd.add("OVERLAP.RECHECK_PIN_MISMATCH", "overlap_capacity_evidence", "manifest.overlap_recheck_sha256",
                   blocks="CANDIDATE")
        elif not rc.usable:  # an unreadable, malformed or unsupported file pins nothing
            fd.add("OVERLAP.RECHECK_PIN", "overlap_capacity_evidence", "manifest.overlap_recheck_sha256",
                   state=UNEVALUABLE, depends_on=("overlap_recheck",))
        elif rc.byte_sha256 is not None and isinstance(m, dict) and _present(m, "overlap_recheck_sha256"):
            if rc.byte_sha256 != m["overlap_recheck_sha256"]:
                fd.add("OVERLAP.RECHECK_PIN_MISMATCH", "overlap_capacity_evidence", "manifest.overlap_recheck_sha256",
                       blocks="CANDIDATE")
            else:
                fd.add("OVERLAP.RECHECK_PIN", "overlap_capacity_evidence", "manifest.overlap_recheck_sha256",
                       state=OK, reason="HASH_PIN_ONLY_NEVER_EXECUTED")
    # Only a usable, non-mismatched interchange is a candidate target (an unusable one binds no evidence).
    target = ({"dialect": dialect, "interchange_sha256": inter.byte_sha256}
              if inter is not None and inter.byte_sha256 and inter.usable and inter.hash_state != "MISMATCH" else None)
    scope = m.get("operation_key") if isinstance(m, dict) else None
    idx = inputs.get("evidence_index")
    reserve_index_paths(idx, reader)
    man_inp = inputs.get("manifest")
    empty = Input("evidence_index", INDEX_SCHEMA)
    # A missing binding is never a wildcard, and neither is a manifest that pins other interchange bytes or a pair
    # that is not structurally valid, canonical and cross-checked: evidence is reconciled only against a valid pair.
    bound = target is not None and _nb(scope) and _pinned(m, inter) and bool(ctx.get("pair_ok"))
    if idx is not None and not bound:
        # No interchange target or manifest operation key: no index entry is read or reconciled.
        fd.add("EVIDENCE.CANDIDATE_BINDING_UNAVAILABLE", "overlap_capacity_evidence", "evidence_index.target",
               state=UNEVALUABLE, depends_on=("interchange", "manifest.operation_key", "valid_cross_checked_pair"))
        ev = evaluate_index(empty, as_of, max_age, reader, target, scope, fd)
        _mark_index_failed(ev, "CANDIDATE_BINDING_UNAVAILABLE")
    else:
        ev = _guard(fd, "evidence_index", evaluate_index, idx if idx is not None and idx.usable else empty, as_of,
                    max_age, reader, target, scope, fd,
                    # check mode always binds an intake receipt to a manifest; "" = no manifest bytes (never skipped)
                    man_inp.byte_sha256 if man_inp is not None and man_inp.byte_sha256 else "",
                    # the loader prints the canonical manifest hash: an apply receipt must name this candidate's
                    man_inp.canonical_sha256 if man_inp is not None and man_inp.canonical_sha256 else "",
                    default=None)
        if ev is None:
            ev = evaluate_index(empty, as_of, max_age, reader, target, scope, fd)
            if idx is not None:  # an index was supplied: its evaluation failed, it was not absent
                _mark_index_failed(ev)
        elif idx is not None and not idx.usable:  # a named but unusable index is not "no evidence supplied"
            _mark_index_failed(ev, "INDEX_INPUT_UNUSABLE")
    if idx is None:  # no index supplied at all: no medium evidence, a real (empty) state
        ev["medium_evidence"] = []
    evidence_findings(ev, fd)
    sh: Shape = ctx["shape"]
    # Nothing derived from a substituted empty Shape is reported as a measured value (null or UNKNOWN instead).
    have = e is not None
    enum_ok = have and not fd.stage_failed("interchange_enumeration")
    rec_listed = enum_ok and sh.records_listed
    rec_ok = rec_listed and orc.stages.get("kinds", {}).get("state") != "DISAGREES" and not any(
        fd.stage_failed(s) for s in ("kinds", "kinds_oracle", "destinations", "locations",
                                                                 "cross_bindings", "cross"))
    cap = planner("s8").CAP
    if enum_ok and fd.has_issue("interchange.stations"):  # a malformed station list gives no trustworthy count
        fd.add("CAPACITY.COHORT_STATIONS", "overlap_capacity_evidence", "interchange.stations", state=UNEVALUABLE,
               depends_on=("interchange.stations",))
    elif enum_ok:
        fd.add("CAPACITY.COHORT_STATIONS", "overlap_capacity_evidence", "interchange.stations",
               state=OK if len(sh.stations) <= cap else ISSUE, reason="COHORT_ONLY_NOT_LIVE_TOTALS",
               blocks="" if len(sh.stations) <= cap else "CANDIDATE")
    locs = ctx["locations"]
    loc_counts: "dict | None" = None  # null after an enumeration or locations failure: never measured zeros
    if enum_ok and sh.stations_complete and not fd.stage_failed("locations"):
        loc_counts = {k: sum(1 for v in locs.values() if v == k)
                      for k in ("AUTHENTICATED_COORDINATES", "APPROVED_CENTROID_BINDING", "UNLOCATED_DISPOSITION",
                                "UNRESOLVED", UNEVALUABLE)}
        loc_counts["station_coordinate_established"] = loc_counts["AUTHENTICATED_COORDINATES"]
        if dialect == "s8":
            fd.add("LOCATION.UNRESOLVED", "event_location", "interchange.stations[*].location",
                   n=loc_counts["UNRESOLVED"], blocks="CANDIDATE")
        fd.add("LOCATION.STATION_UNEVALUABLE", "event_location", "interchange.stations[*].location",
               state=UNEVALUABLE, n=loc_counts[UNEVALUABLE], depends_on=("location_correction_or_binding",))
        fd.add("LOCATION.APPROXIMATE_CENTROID", "event_location", "interchange.stations[*].location",
               state=NOT_ESTABLISHED, n=loc_counts["APPROVED_CENTROID_BINDING"],
               reason="APPROXIMATE_SITE_CENTROID_IS_NOT_A_STATION_COORDINATE")
        fd.add("LOCATION.EXPLICIT_UNLOCATED", "event_location", "interchange.stations[*].location", state=OK,
               n=loc_counts["UNLOCATED_DISPOSITION"], reason=SUPPORTED_EXPLICIT_UNKNOWN)
    fd.add("EVENT.SOURCE_BACKED_EXACT_DATE", "event_location", "interchange.events[*].iso_date",
           state=NOT_ESTABLISHED, blocks="RECORDS_DEFERRED", reason="NO_SOURCE_BACKED_EXACT_DATE",
           n=sum(1 for x in sh.events.values() if not _calendar_date(x.get("iso_date"))
                 or x.get("date_basis") != "source" or x.get("precision") != "day"))
    if dialect == "retained":
        fd.add("EVENT.DEPTH_NOT_PRINTED", "event_location", "interchange.events[*].depth_top_printed",
               state=SUPPORTED_ABSENCE, n=sum(1 for x in sh.events.values() if all(f in x and x[f] is None
                                                                                     for f in DEPTH_FIELDS)))
    classes, reasons, medium = destinations(dialect, ctx, ev["medium_claims"], fd)
    rec_ok = rec_ok and not fd.stage_failed("destinations")
    tokens: "dict | None" = None
    if rec_listed:
        tokens = {t: 0 for t in TOKEN_CLASSES}
        for r in sh.records:
            tokens[token_class(r)] += 1
    if rec_ok:
        fd.add("DESTINATION.RECORD_UNEVALUABLE", "medium_destination", "interchange.records[*]", state=UNEVALUABLE,
               n=classes[UNEVALUABLE], depends_on=("record_event_station_manifest",))
        fd.add("MEDIUM.CONFLICT", "medium_destination", "interchange.events[*].medium", state=UNKNOWN,
               n=medium["medium_conflict"], reason="CONFLICTING_MEDIUM_DEFERRED_AND_COUNTED")
        if dialect == "retained":
            fd.add("UNITS.MAPPING_ABSENT", "catalog_units_basis", "interchange.records[*].unit",
                   state=NOT_ESTABLISHED, n=reasons.get("UNIT_MAPPING_ABSENT", 0), blocks="RECORDS_DEFERRED",
                   reason="NO_APPLICABLE_UNIT_RULE_DEFERRED")
    orc.finish(fd)  # oracle disagreements are findings: they must exist before pre_state is computed
    perm = dict(ctx["permission"])
    exceptions = fd.has_issue()
    perm["pre_state"] = ("PRE_WITH_EXCEPTIONS" if exceptions else
                         {AWAITING_PERMISSION: "VALID_PRE_AWAITING_PERMISSION",
                          UNEVALUABLE: "VALID_PRE_PERMISSION_UNEVALUABLE"}.get(perm["state"],
                                                                               "VALID_PRE_PERMISSION_REFERENCED"))
    # A denominator is established only from listed records (and, retained, a listed evidence-only part) with no
    # denominators-group issue; otherwise it is UNKNOWN (unverified or disputed), never a substituted zero.
    den_ok = (have and sh.records_listed and not fd.has_group_issue("denominators")
              and not any(sh.structural(i) for i in range(len(sh.records)))  # every listed record is well formed
              and (dialect == "s8" or sh.evidence_only is not None))
    # Per-record counts need records enumerated and classified without a stage failure (enumeration, kinds,
    # destinations): never a ZERO derived from a substituted empty list or a failed classification.
    rec_reason = "RECORDS_NOT_ENUMERATED"
    stages = ev["stages"]
    counts = {
        "evidence_total": count(len(sh.records) + (sh.evidence_only or 0) if den_ok else None,
                                reason="DENOMINATOR_UNVERIFIED_OR_DISPUTED"),
        "selected": count(classes[SUPPORTED_MEASUREMENT] + classes[PERMISSIBLE_COVERAGE_ONLY] if rec_ok else None,
                          reason=rec_reason),
        "deferred": count(sum(reasons.values()) if rec_ok else None, reason=rec_reason),
        "deferred_by_reason": reasons if rec_ok else None,
        "excluded_evidence_only": (count(sh.evidence_only if den_ok else None,
                                         reason="DENOMINATOR_UNVERIFIED_OR_DISPUTED") if dialect == "retained" else
                                   {"state": NOT_ASSESSED, "value": None, "reason": "DIALECT_HAS_NO_EVIDENCE_ONLY_LIST"}),
        "overlap_held": (count(medium["overlap_held"] if rec_ok else None, reason=rec_reason)
                         if dialect == "retained" and ctx["overlap"] is not None
                         else count(None, reason="LIVE_OVERLAP_NOT_ESTABLISHED", not_established=True)),
        "verified_refusal": count(classes[VERIFIED_REFUSAL] if rec_ok else None, reason=rec_reason),
        "unevaluable": count(classes[UNEVALUABLE] if rec_ok else None, reason=rec_reason),
    }
    _reconcile_partition(stages, counts["evidence_total"], fd)
    for s in ("backend_represented", "backend_verified", "frontend_verified", "owner_hitl_accepted"):
        counts[s] = _stage_count(stages[s])
    _reconcile_counts(counts, fd)
    fps = reuse_fingerprints(dialect, e, m, inputs, ev.get("medium_evidence"))
    reuse = reuse_compare(dialect, fps, inputs.get("prior_report"))
    reuse["fingerprints"] = fps
    if reuse["state"] == RECHECK_REQUIRED:
        fd.add("REUSE.RECHECK_REQUIRED", "dependency_reuse", "prior_report", state=NOT_ESTABLISHED,
               n=len(reuse["recheck_required"]), reason=",".join(reuse["recheck_required"]))
    findings = fd.as_list()
    report = _base_report("check", dialect, as_of_text, max_age)
    report.update({
        "inputs": [inputs[r].to_json() for r in sorted(inputs)],
        "findings": findings,
        "oracle": orc.to_json(),
        "permission": perm,
        "locations": loc_counts,
        "tokens": tokens,
        "destinations": {"classes": classes, "medium": medium} if rec_ok else None,
        "counts": counts,
        "lane": lane_summary(counts["evidence_total"], counts["backend_represented"]),
        "evidence": {"target_state": ev["target_state"], "scope_state": ev["scope_state"], "entries": ev["entries"],
                     "freshness": ev["freshness"]},
        "reuse": reuse,
        "result": top_result(findings, perm),
    })
    return report


def run_status(index_path: str, expect: dict, as_of_text: str, max_age: "int | None",
               reader: "Reader | None" = None) -> dict:
    reader = reader or Reader()
    as_of = parse_utc(as_of_text)
    fd = Findings()
    for role in sorted(expect):
        if role != "evidence_index":
            fd.add("INPUT.EXPECTED_ROLE_NOT_SUPPLIED", "inputs", f"input.{role}", blocks="NOTHING")
    idx = load_input("evidence_index", index_path, expect.get("evidence_index"), INDEX_SCHEMA, reader)
    reserve_index_paths(idx, reader)
    input_findings({"evidence_index": idx}, fd)
    ev = _guard(fd, "evidence_index", evaluate_index, idx, as_of, max_age, reader, None, None, fd, default=None)
    if ev is None:
        ev = evaluate_index(Input("evidence_index", INDEX_SCHEMA), as_of, max_age, reader, None, None, fd)
        _mark_index_failed(ev)  # status always names an index
    elif not idx.usable:  # a named but unusable index is not "no evidence supplied"
        _mark_index_failed(ev, "INDEX_INPUT_UNUSABLE")
    evidence_findings(ev, fd)
    _reconcile_partition(ev["stages"], ev["stages"]["evidence_total"], fd)
    _reconcile_counts(ev["stages"], fd)
    tgt = idx.doc.get("target") if isinstance(idx.doc, dict) else None
    dialect = (tgt.get("dialect") if isinstance(tgt, dict) and isinstance(tgt.get("dialect"), str)
               and tgt.get("dialect") in ROLE_SCHEMAS else None)
    findings = fd.as_list()
    report = _base_report("status", dialect, as_of_text, max_age)
    report.update({
        "inputs": [idx.to_json()],
        "findings": findings,
        "stages": [ev["stages"][s] for s in STAGES],
        "lane": lane_summary(ev["stages"]["evidence_total"], ev["stages"]["backend_represented"]),
        "evidence": {"target_state": ev["target_state"], "scope_state": ev["scope_state"], "entries": ev["entries"],
                     "freshness": ev["freshness"]},
        "result": top_result(findings, None),
    })
    return report


# ---------------------------------------------------------------------------------------------------------------------
# Rendering, output and CLI
# ---------------------------------------------------------------------------------------------------------------------
def to_json_bytes(report: dict) -> bytes:
    return canon(report) + b"\n"


def _kv(d: dict) -> str:
    return " ".join(f"{k}={json.dumps(d[k], sort_keys=True)}" for k in sorted(d))


def to_text(report: dict) -> str:
    """Fixed-order ASCII rendering of the same report."""
    lines = [f"{k}: {json.dumps(report[k])}" for k in ("schema", "command", "dialect", "as_of", "max_age_hours",
                                                        "result", "diagnostic_only", "statistical_eligibility",
                                                        "scientific_classification")]
    lines.append("inputs:")
    lines += [f"  - {_kv(i)}" for i in report["inputs"]]
    lines.append("findings:")
    lines += [f"  - {_kv(f)}" for f in report["findings"]]
    for key in ("oracle", "stages"):
        if key in report:
            lines.append(f"{key}:")
            lines += [f"  - {_kv(o)}" for o in report[key]]
    for key in ("permission", "locations", "tokens", "destinations", "counts", "lane", "evidence", "reuse"):
        if key in report:
            lines.append(f"{key}: {json.dumps(report[key], sort_keys=True)}")
    return "\n".join(lines) + "\n"


def write_new(out_path: str, data: bytes, input_paths: list, reader: "Reader | None" = None) -> None:
    """Create a NEW file. Refuses an existing path, or a path aliasing any input named or read (nothing written)."""
    if not local_path_ok(out_path):  # decided before any filesystem call
        raise Refused("--out: only a plain local file path is accepted; refused")
    if not no_reparse(out_path):  # no symlink, junction or other reparse point anywhere on the output path
        raise Refused("--out: the output path crosses a link or reparse point; refused")
    if os.path.lexists(out_path):
        raise Refused("--out: the output path already exists; refused (never overwritten)")
    key = Reader.key(out_path)
    if (reader is not None and reader.unsafe_seen) or any(Reader.key(p).startswith(("refused:", "unresolvable:"))
                                                        for p in input_paths):
        # a refused input's true identity is unknown, so no output can be proved not to alias it
        raise Refused("--out: an input path was refused for safety, so no report file is written; refused")
    if any(Reader.key(p) == key for p in input_paths) or (reader is not None and reader.has(key)):
        raise Refused("--out: the output path aliases an input; refused")
    try:
        fh = open(out_path, "xb")
    except OSError as exc:
        raise Refused(f"--out: the output file could not be created ({type(exc).__name__}); refused") from None
    try:
        with fh:
            created = os.fstat(fh.fileno())  # identity of exactly the file this call created
            fh.write(data)
    except OSError as exc:  # never leave a partial report, and never remove a file this call did not create
        removed = False
        try:
            now = os.lstat(out_path)
            if (now.st_dev, now.st_ino) == (created.st_dev, created.st_ino):
                os.remove(out_path)
                removed = True
        except (OSError, NameError):
            removed = False
        if not removed:
            raise Refused(f"--out: the write failed ({type(exc).__name__}) and the partial output file could not "
                          "be safely removed; refused") from None
        raise Refused(f"--out: the output file could not be written ({type(exc).__name__}); refused") from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # never echo argument values (they can be private paths)
        raise Refused("invalid arguments (see --help)")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="cohort_diag.py", description="Offline cohort readiness diagnostic (diagnostic only).")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)
    c = sub.add_parser("check", help="collect-all structural and dependency findings for candidate inputs")
    c.add_argument("--dialect", required=True, choices=("s8", "retained"))
    for role in ALL_ROLES:
        c.add_argument("--" + role.replace("_", "-"), dest=role, default=None)
    s = sub.add_parser("status", help="stages established, attributed or not established by saved evidence")
    s.add_argument("--evidence-index", dest="evidence_index", required=True)
    for q in (c, s):
        q.add_argument("--as-of", dest="as_of", required=True)
        q.add_argument("--max-age-hours", dest="max_age_hours", default=None)
        q.add_argument("--expect-sha256", dest="expect", action="append", default=[], metavar="ROLE=HEX")
        q.add_argument("--format", choices=("json", "text"), default="json")
        q.add_argument("--out", default=None)
    return p


def parse_common(args) -> tuple:
    if parse_utc(args.as_of) is None:
        raise Refused("--as-of must be a UTC time YYYY-MM-DDTHH:MM:SSZ (the clock is never read)")
    max_age = None
    if args.max_age_hours is not None:
        if (not re.match(r"^[0-9]{1,5}\Z", args.max_age_hours)
                or not 1 <= int(args.max_age_hours) <= MAX_AGE_LIMIT_HOURS):
            raise Refused(f"--max-age-hours must be an integer from 1 to {MAX_AGE_LIMIT_HOURS}")
        max_age = int(args.max_age_hours)
    expect: dict = {}
    for item in args.expect:
        role, _, hexv = item.partition("=")
        if role not in ALL_ROLES or not _hex(hexv) or role in expect:
            raise Refused("--expect-sha256 must be ROLE=<64 lowercase hex>, once per known role")
        expect[role] = hexv
    return max_age, expect


def main(argv: "list | None" = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        max_age, expect = parse_common(args)
        if args.out is not None and not local_path_ok(args.out):
            raise Refused("--out: only a plain local file path is accepted; refused")
        if args.out is not None and not no_reparse(args.out):  # before any lexists that could follow a link
            raise Refused("--out: the output path crosses a link or reparse point; refused")
        if args.out is not None and os.path.lexists(args.out):
            raise Refused("--out: the output path already exists; refused (never overwritten)")
        reader = Reader()
        if args.command == "check":
            paths = {r: getattr(args, r) for r in ALL_ROLES if getattr(args, r) is not None}
            report = run_check(args.dialect, paths, expect, args.as_of, max_age, reader)
        else:
            paths = {"evidence_index": args.evidence_index}
            report = run_status(args.evidence_index, expect, args.as_of, max_age, reader)
        data = to_json_bytes(report) if args.format == "json" else to_text(report).encode("ascii")
        if args.out is not None:
            write_new(args.out, data, list(paths.values()), reader)
            sys.stdout.write(f"cohort_diag: report written (sha256 {sha256_hex(data)})\n")
        else:
            sys.stdout.write(data.decode("ascii"))
        return 0
    except Refused as exc:
        sys.stderr.write(f"cohort_diag: {exc}\n")
        return 2
    except Exception as exc:  # noqa: BLE001 -- never echo a message that could quote an input value
        sys.stderr.write(f"cohort_diag: internal error ({type(exc).__name__}); no report produced\n")
        return 3


if __name__ == "__main__":
    sys.exit(main())
