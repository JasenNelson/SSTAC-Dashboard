"""S8 extraction-batch intake contract: the pre-freeze location gate. No database access.

Contract: docs/design/matrix-map/S8_EXTRACTION_BATCH_INTAKE_CONTRACT.md.

Every station of an extraction batch (and so every sample event under it) must resolve to EXACTLY ONE of:
  (a) AUTHENTICATED_COORDINATES  -- the interchange station is 'located' and carries coordinates [longitude,
      latitude] (SRID 4326), a non-blank precision and a non-blank provenance ref;
  (b) APPROVED_CENTROID_BINDING  -- the station is bound by the hash-pinned source-to-registry-to-site centroid
      binding (manifest.location_correction + its file), validated by s8_load_plan.location_expectations, the
      same check the loader runs (registry site id, precision class, provenance note, pin sha256 + ref);
  (c) UNLOCATED_DISPOSITION      -- the interchange station is 'unlocated' and carries an explicit
      unlocated_disposition {disposition_ref, evidence_ref} (non-blank).
Anything else is INTAKE_LOCATION_UNRESOLVED and the whole batch FAILS. Malformed input fails closed: check_intake
never raises (any exception becomes MALFORMED_INPUT); every station_key and event_key must be a non-blank string and
source_document.sha256 a 64-lowercase-hex string.

Freeze gate: --freeze-dir DIR snapshots each input once (bytes/bytearray only), runs the check on the snapshots and,
ONLY on PASS, performs the freeze: one mkdir of DIR (refused if anything exists at DIR; only that leaf is inspected,
parent junctions/symlinks are followed), then byte copies of the snapshots and, LAST, freeze_record.json. Every file
is created with O_CREAT|O_EXCL and verified through the SAME descriptor it was created with (write, fsync, seek to 0,
read back, compare the sha256; a copy must also equal the digest the check recorded; before the descriptor is closed
the path must still name that same regular file, same st_dev and st_ino); no file is reopened by path.
On FAIL nothing is created. If any step after the mkdir fails the gate reports FREEZE_FAILED, exits 3 and leaves the
partial DIR in place. The gate never deletes, renames, links, replaces or overwrites anything.
The gate's exit status (and returned status) is authoritative: a directory whose freeze reported FREEZE_FAILED is not
a frozen candidate, even if freeze_record.json exists; a consumer must re-hash every file the record lists and refuse
on any mismatch or an unparseable record. Nothing downstream (the out-of-repo candidate builder or the loader) yet
refuses a candidate that was not frozen through this gate. --freeze-dir needs an ordinary local filesystem.

The planner is loaded by explicit file path from the sibling loader folder (../s8/s8_load_plan.py) under a private
module name, so a preloaded sys.modules["s8_load_plan"] and sys.path are never used. This module never imports the
loader (s8_aquatic_load) or a database driver. It lives outside scripts/matrix-map/s8/ on purpose:
s8_aquatic_load.verify_code_identity refuses any entry in that folder that is absent from the pinned loader commit.

CLI: --interchange FILE --manifest FILE [--location-correction FILE] [--json] [--freeze-dir DIR]
Exit 0 on PASS (with --freeze-dir: the freeze completed); 1 on FAIL (every unresolved station listed, nothing created);
3 when the check PASSED but the freeze did not complete: refused (path exists, freeze_dir is not a path (in-process
callers only), mkdir failed e.g. missing parent, or the check code could not be hashed; nothing created) or failed
(partial DIR left in place, or nothing created);
2 on a usage error. Only exit 0 WITH --freeze-dir means "frozen"; check-only exit 0 freezes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import stat
import sys
from typing import Any

PLANNER_PATH = pathlib.Path(__file__).resolve().parent.parent / "s8" / "s8_load_plan.py"
_PLANNER_MODULE_NAME = "_s8_intake_contract_planner"


def _load_planner(path: "pathlib.Path | str"):
    """Load scripts/matrix-map/s8/s8_load_plan.py by explicit file path (never via sys.path or sys.modules)."""
    resolved = pathlib.Path(path).resolve()
    if (resolved != PLANNER_PATH.resolve() or resolved.parts[-3:] != ("matrix-map", "s8", "s8_load_plan.py")
            or not resolved.is_file()):
        raise ImportError(f"refusing planner {resolved}: only {PLANNER_PATH} may be loaded")
    spec = importlib.util.spec_from_file_location(_PLANNER_MODULE_NAME, resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load planner from {resolved}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_PLANNER_MODULE_NAME] = mod  # dataclasses resolve their defining module by name
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(_PLANNER_MODULE_NAME, None)
        raise
    if pathlib.Path(mod.__file__).resolve() != resolved:
        raise ImportError("planner resolved to an unexpected file")
    return mod


_planner = _load_planner(PLANNER_PATH)
PlanError = _planner.PlanError
_finite_float = _planner._finite_float
_is_int = _planner._is_int
loads_strict = _planner.loads_strict
location_expectations = _planner.location_expectations
sha256_bytes = _planner.sha256_bytes
validate_export = _planner.validate_export
validate_manifest = _planner.validate_manifest
HEX64 = _planner.HEX64

RESULT_SCHEMA = "s8-intake-contract-result/v1"
FREEZE_RECORD_SCHEMA = "s8-intake-freeze-record/v2"
CHECK_VERSION = "s8-intake-check/7"
FROZEN, NOT_FROZEN, FREEZE_REFUSED, FREEZE_FAILED = "FROZEN", "NOT_FROZEN", "FREEZE_REFUSED", "FREEZE_FAILED"
COPY_INTERCHANGE, COPY_MANIFEST, COPY_CORRECTION, RECORD_NAME = (
    "interchange.json", "manifest.json", "location_correction.json", "freeze_record.json")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
PASS, FAIL = "PASS", "FAIL"

# Station resolutions (exactly one is required).
AUTHENTICATED_COORDINATES = "AUTHENTICATED_COORDINATES"
APPROVED_CENTROID_BINDING = "APPROVED_CENTROID_BINDING"
UNLOCATED_DISPOSITION = "UNLOCATED_DISPOSITION"
INTAKE_LOCATION_UNRESOLVED = "INTAKE_LOCATION_UNRESOLVED"
RESOLUTIONS = (AUTHENTICATED_COORDINATES, APPROVED_CENTROID_BINDING, UNLOCATED_DISPOSITION)

# Batch-level reason codes.
MALFORMED_INPUT = "MALFORMED_INPUT"
INTERCHANGE_SHA_MISMATCH = "INTERCHANGE_SHA_MISMATCH"
LOCATION_BINDING_REJECTED = "LOCATION_BINDING_REJECTED"
NO_STATIONS = "NO_STATIONS"

# Station-level reason codes (why a station is INTAKE_LOCATION_UNRESOLVED).
NO_LOCATION_RESOLUTION = "NO_LOCATION_RESOLUTION"
MULTIPLE_RESOLUTIONS = "MULTIPLE_RESOLUTIONS"
COORDINATES_INVALID = "COORDINATES_INVALID"
SRID_INVALID = "SRID_INVALID"
PRECISION_MISSING = "PRECISION_MISSING"
PROVENANCE_REF_MISSING = "PROVENANCE_REF_MISSING"
DISPOSITION_INVALID = "DISPOSITION_INVALID"
DISPOSITION_REF_MISSING = "DISPOSITION_REF_MISSING"
EVIDENCE_REF_MISSING = "EVIDENCE_REF_MISSING"

SRID = 4326
DISPOSITION_KEY = "unlocated_disposition"


def _nonblank(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _empty_result() -> dict:
    return {"schema": RESULT_SCHEMA, "check_version": CHECK_VERSION, "status": FAIL, "reasons": [], "details": [],
            "interchange_sha256": None, "manifest_sha256": None, "location_correction_sha256": None,
            "stations": [], "unresolved": [],
            "counts": {"stations": 0, "unresolved": 0, **{k: 0 for k in RESOLUTIONS}}}


def _snapshot(value: Any, what: str) -> bytes:
    """Input policy: bytes or bytearray only (str, memoryview and anything else are refused). Each input is converted
    ONCE to an immutable bytes snapshot; everything after (parsing, hashing, copying) uses only that snapshot, so a
    caller mutating its bytearray later cannot change what was checked or what is frozen."""
    if type(value) is bytes:
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    raise PlanError(f"{what} must be given as bytes or bytearray, got {type(value).__name__}")


def _require_string_keys(export: dict) -> None:
    """Every station_key and event_key (and each event's station_key) must be a non-blank str, and
    source_document.sha256 a 64-lowercase-hex str. validate_export accepts any non-empty JSON scalar keys and checks
    the digest as HEX64.match(str(value)), so a 64-digit JSON integer passes there; an int 7 and a str "7" would
    collide in the station-keyed binding map built from location_expectations (which formats keys as strings)."""
    ns = export["source_document"]["sha256"]
    if not isinstance(ns, str) or not HEX64.match(ns):
        raise PlanError(f"interchange: source_document.sha256 must be 64 lowercase hex as a JSON string, "
                        f"got {type(ns).__name__}")
    for st in export["stations"]:
        if not _nonblank(st.get("station_key")):
            raise PlanError(f"interchange: station_key must be a non-blank string, got {type(st.get('station_key')).__name__}")
    for ev in export["events"]:
        for k in ("event_key", "station_key"):
            if not _nonblank(ev.get(k)):
                raise PlanError(f"interchange.event: {k} must be a non-blank string, got {type(ev.get(k)).__name__}")


def _authenticated_reasons(loc: dict) -> list[str]:
    """(a): coordinates [longitude, latitude] as finite floats in range, SRID 4326, precision, provenance ref.
    Floats only, as for the pinned centroid binding (an integer pair is refused there too). precision and
    provenance_ref are checked for presence only (non-blank strings): there is no precision-class vocabulary."""
    out = []
    coords = loc.get("coordinates")
    if (not isinstance(coords, list) or len(coords) != 2 or not all(_finite_float(c) for c in coords)
            or not (-180 <= coords[0] <= 180 and -90 <= coords[1] <= 90)):
        out.append(COORDINATES_INVALID)
    if not _is_int(loc.get("srid")) or loc.get("srid") != SRID:
        out.append(SRID_INVALID)
    if not _nonblank(loc.get("precision")):
        out.append(PRECISION_MISSING)
    if not _nonblank(loc.get("provenance_ref")):
        out.append(PROVENANCE_REF_MISSING)
    return out


def _disposition_reasons(disp: Any) -> list[str]:
    """(c): an explicit UNLOCATED disposition; both refs checked for presence only (non-blank strings)."""
    if not isinstance(disp, dict):
        return [DISPOSITION_INVALID]
    out = []
    if not _nonblank(disp.get("disposition_ref")):
        out.append(DISPOSITION_REF_MISSING)
    if not _nonblank(disp.get("evidence_ref")):
        out.append(EVIDENCE_REF_MISSING)
    return out


def _station_result(st: dict, events: list[str], bound: dict | None, pin: dict | None) -> dict:
    loc = st["location"]
    claims = []
    if loc.get("state") == "located":
        claims.append(AUTHENTICATED_COORDINATES)
    if bound is not None:
        claims.append(APPROVED_CENTROID_BINDING)
    if DISPOSITION_KEY in loc:
        claims.append(UNLOCATED_DISPOSITION)
    res: dict = {"station_key": st["station_key"], "events": sorted(events), "claims": claims}
    if not claims:
        reasons = [NO_LOCATION_RESOLUTION]
    elif len(claims) > 1:
        reasons = [MULTIPLE_RESOLUTIONS]
    elif claims[0] == AUTHENTICATED_COORDINATES:
        reasons = _authenticated_reasons(loc)
        if not reasons:
            res.update(precision=loc["precision"], provenance_ref=loc["provenance_ref"])
    elif claims[0] == UNLOCATED_DISPOSITION:
        reasons = _disposition_reasons(loc[DISPOSITION_KEY])
        if not reasons:
            res.update(disposition_ref=loc[DISPOSITION_KEY]["disposition_ref"],
                       evidence_ref=loc[DISPOSITION_KEY]["evidence_ref"])
    else:  # (b): already validated whole by location_expectations
        reasons = []
        res.update(binding_ref=pin["ref"], binding_sha256=pin["sha256"], source_site_id=bound["source_site_id"],
                   precision="APPROXIMATE_SITE_CENTROID/" + str(bound["coordinate_quality_tier"]))
    if reasons:
        res.update(resolution=INTAKE_LOCATION_UNRESOLVED, reasons=reasons)
    else:
        res.update(resolution=claims[0], reasons=[])
    return res


def _detail(code: str, exc: BaseException) -> str:
    return f"{code}: {type(exc).__name__}: {exc}"


def check_intake(interchange_raw: bytes, manifest_raw: bytes, correction_raw: "bytes | None" = None) -> dict:
    """The intake check. Pure: bytes in, a JSON-able result out. Never raises: an exception anywhere in the check
    becomes FAIL with MALFORMED_INPUT (fails closed), with every result key present."""
    try:
        return _check_intake_body(interchange_raw, manifest_raw, correction_raw)
    except Exception as exc:  # noqa: BLE001 -- outer boundary: no input may escape as an exception or a PASS
        result = _empty_result()
        result["reasons"].append(MALFORMED_INPUT)
        result["details"].append(_detail(MALFORMED_INPUT, exc))
        return result


def _check_intake_body(interchange_raw: bytes, manifest_raw: bytes, correction_raw: "bytes | None") -> dict:
    result = _empty_result()
    try:
        snap_i = _snapshot(interchange_raw, "the interchange")
        snap_m = _snapshot(manifest_raw, "the manifest")
        snap_c = None if correction_raw is None else _snapshot(correction_raw, "the location correction")
        result["interchange_sha256"] = sha256_bytes(snap_i)
        result["manifest_sha256"] = sha256_bytes(snap_m)
        result["location_correction_sha256"] = None if snap_c is None else sha256_bytes(snap_c)
        export = loads_strict(snap_i)
        manifest = loads_strict(snap_m)
        if not isinstance(export, dict) or not isinstance(manifest, dict):
            raise PlanError("interchange and manifest must each be a JSON object")
        validate_manifest(manifest)
        validate_export(export)
        _require_string_keys(export)
    except Exception as exc:  # noqa: BLE001 -- fail closed: any parse/validation failure is a FAIL, never a pass
        result["reasons"].append(MALFORMED_INPUT)
        result["details"].append(_detail(MALFORMED_INPUT, exc))
        return result
    if manifest["export_sha256"] != result["interchange_sha256"]:
        result["reasons"].append(INTERCHANGE_SHA_MISMATCH)
        result["details"].append(f"{INTERCHANGE_SHA_MISMATCH}: manifest.export_sha256 does not pin these "
                                 "interchange bytes")
    try:
        located = location_expectations(export, manifest, snap_c)
    except Exception as exc:  # noqa: BLE001 -- a rejected binding binds nothing and fails the batch
        result["reasons"].append(LOCATION_BINDING_REJECTED)
        result["details"].append(_detail(LOCATION_BINDING_REJECTED, exc))
        located = {}
    ns = export["source_document"]["sha256"]
    bound = {k[len(ns) + 1:]: v for k, v in located.items()}
    pin = manifest.get("location_correction")
    events: dict[str, list[str]] = {}
    for ev in export["events"]:
        events.setdefault(ev["station_key"], []).append(ev["event_key"])
    if not export["stations"]:
        result["reasons"].append(NO_STATIONS)
    for st in export["stations"]:
        r = _station_result(st, events.get(st["station_key"], []), bound.get(st["station_key"]), pin)
        result["stations"].append(r)
        if r["resolution"] == INTAKE_LOCATION_UNRESOLVED:
            result["unresolved"].append(st["station_key"])
    if result["unresolved"]:
        result["reasons"].append(INTAKE_LOCATION_UNRESOLVED)
    result["counts"] = {"stations": len(result["stations"]), "unresolved": len(result["unresolved"]),
                        **{k: sum(1 for r in result["stations"] if r["resolution"] == k) for k in RESOLUTIONS}}
    if not result["reasons"]:
        result["status"] = PASS
    return result


def _file_sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_reparse(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _inspect_leaf(d: pathlib.Path) -> "str | None":
    """None when nothing exists at d; otherwise what is there. Only the leaf is inspected: parent components are
    resolved normally, so a junction or symlink in a parent is followed."""
    if not os.path.lexists(d):
        return None
    return "a reparse point" if _is_reparse(os.lstat(d)) else "an existing path"


def _between_write_and_readback(path: pathlib.Path) -> None:
    """No-op hook between the write and the read-back of a created file (tests use it to act on the path)."""


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise OSError("write made no progress")
        view = view[n:]


def _read_all(fd: int) -> bytes:
    chunks = []
    while True:
        chunk = os.read(fd, 1 << 20)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _verify_identity(fd: int, path: pathlib.Path) -> None:
    """Before the creating descriptor is closed: the directory entry must still name a regular file, and the very
    file this descriptor created (same st_dev and st_ino). A replacement after this check is the documented
    post-verification residual, handled by the consumer re-hash rule."""
    fst = os.fstat(fd)
    pst = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(pst.st_mode):
        raise OSError(f"{path.name} is no longer a regular file")
    if (fst.st_dev, fst.st_ino) != (pst.st_dev, pst.st_ino):
        raise OSError(f"{path.name} no longer names the file this run created and verified")


def _write_exclusive(path: pathlib.Path, data: bytes) -> str:
    """Create path exclusively (O_RDWR|O_CREAT|O_EXCL), write data, fsync, then verify through the SAME descriptor:
    seek to 0, read back, compare; then, still before closing the descriptor, require that the path names this very
    regular file (_verify_identity). The file is never reopened by path. Returns the sha256 of the bytes read back;
    raises on any mismatch or error (the file is left as it is: nothing is ever removed)."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
    try:
        _write_all(fd, data)
        os.fsync(fd)
        _between_write_and_readback(path)
        os.lseek(fd, 0, os.SEEK_SET)
        back = _read_all(fd)
        _verify_identity(fd, path)
    finally:
        os.close(fd)
    if back != data:
        raise OSError(f"read-back of {path.name} through its creating descriptor differs from the bytes written")
    return sha256_bytes(back)


def freeze_candidate(interchange_raw: bytes, manifest_raw: bytes, correction_raw: "bytes | None",
                     freeze_dir: "pathlib.Path | str") -> dict:
    """The fail-before-freeze gate; on PASS it performs the freeze.

    Every input is snapshotted ONCE to immutable bytes on entry; the check, the copies and the record use only those
    snapshots, and every copy must hash to the digest recorded in the check result. FAIL: nothing is created. PASS:
    hash the check code (failure: FREEZE_REFUSED, nothing created); refuse anything existing at freeze_dir (only the
    leaf is inspected); one os.mkdir (an OSError such as a missing parent: FREEZE_REFUSED, nothing created; any other
    failure before the mkdir: FREEZE_FAILED, nothing created); then exclusive, read-back-verified copies of the
    inputs, and LAST the freeze record, written directly under RECORD_NAME. Every file is created with O_CREAT|O_EXCL
    and verified through its creating descriptor (no reopen by path). Any failure after the mkdir is FREEZE_FAILED and
    leaves the partial directory in place. The gate never deletes, renames, links, replaces or overwrites anything.

    AUTHORITY: the returned status (and the CLI exit status) is authoritative. A directory whose freeze reported
    FREEZE_FAILED is not a frozen candidate, whatever files it holds (even a freeze_record.json); a consumer must
    re-hash every file the record lists and refuse on any mismatch or an unparseable record. Returns {"status", "result", "freeze",
    "record"}; status is PASS only when the freeze completed (freeze.status FROZEN)."""
    try:
        dir_text, dir_error = str(freeze_dir), None
    except Exception as exc:  # noqa: BLE001 -- an object whose __str__ raises: refused below, after the check
        dir_text, dir_error = None, exc
    freeze: dict = {"status": NOT_FROZEN, "dir": dir_text, "files": {}, "detail": None}
    try:
        snaps = (_snapshot(interchange_raw, "the interchange"), _snapshot(manifest_raw, "the manifest"),
                 None if correction_raw is None else _snapshot(correction_raw, "the location correction"))
    except Exception as exc:  # noqa: BLE001
        result = _empty_result()
        result["reasons"].append(MALFORMED_INPUT)
        result["details"].append(_detail(MALFORMED_INPUT, exc))
        freeze["detail"] = "intake check FAIL: nothing created"
        return {"status": FAIL, "result": result, "freeze": freeze, "record": None}
    snap_i, snap_m, snap_c = snaps
    result = check_intake(snap_i, snap_m, snap_c)
    out: dict = {"status": FAIL, "result": result, "freeze": freeze, "record": None}
    if result["status"] != PASS:
        freeze["detail"] = "intake check FAIL: nothing created"
        return out
    try:
        code = {"s8_intake_contract.py": _file_sha256(pathlib.Path(__file__).resolve()),
                "s8_load_plan.py": _file_sha256(PLANNER_PATH)}
    except Exception as exc:  # noqa: BLE001
        freeze.update(status=FREEZE_REFUSED, detail=f"check code could not be hashed ({type(exc).__name__}: {exc}); "
                                                     "nothing created")
        return out
    try:
        if dir_error is not None:
            raise dir_error
        d = pathlib.Path(freeze_dir)
    except Exception as exc:  # noqa: BLE001 -- e.g. None, an int or bytes from an in-process caller
        freeze.update(status=FREEZE_REFUSED, detail=f"freeze dir is not a path ({type(exc).__name__}: {exc}); "
                                                     "nothing created")
        return out
    try:
        existing = _inspect_leaf(d)
    except Exception as exc:  # noqa: BLE001 -- e.g. the path changed between lexists and lstat
        freeze.update(status=FREEZE_FAILED, detail=f"freeze dir could not be inspected ({type(exc).__name__}: {exc}); "
                                                    "nothing created")
        return out
    if existing is not None:
        freeze.update(status=FREEZE_REFUSED, detail=f"freeze dir already exists ({existing}); nothing created")
        return out
    try:
        os.mkdir(d)
    except OSError as exc:
        freeze.update(status=FREEZE_REFUSED, detail=f"freeze dir not created ({type(exc).__name__}: {exc}); "
                                                     "nothing created")
        return out
    except Exception as exc:  # noqa: BLE001 -- e.g. ValueError for an embedded NUL
        freeze.update(status=FREEZE_FAILED, detail=f"freeze dir not created ({type(exc).__name__}: {exc}); "
                                                    "nothing created")
        return out
    # The directory now exists. Any failure below leaves it, and whatever was written, in place.
    try:
        st = os.lstat(d)  # the leaf is checked once, here; parents are not checked
        if _is_reparse(st) or not stat.S_ISDIR(st.st_mode):
            raise OSError("freeze dir is not a plain directory after mkdir")
        # Each copy is written from its snapshot and must hash to the digest the check recorded for that input.
        copies = [(COPY_INTERCHANGE, snap_i, result["interchange_sha256"]),
                  (COPY_MANIFEST, snap_m, result["manifest_sha256"])]
        if snap_c is not None:
            copies.append((COPY_CORRECTION, snap_c, result["location_correction_sha256"]))
        for name, data, checked_sha in copies:
            got = _write_exclusive(d / name, data)
            freeze["files"][name] = got
            if got != checked_sha:
                raise OSError(f"frozen copy {name} does not hash to the checked bytes")
        record = {"schema": FREEZE_RECORD_SCHEMA, "check_version": CHECK_VERSION, "check_code_sha256": code,
                  "inputs": {"interchange_sha256": result["interchange_sha256"],
                             "manifest_sha256": result["manifest_sha256"],
                             "location_correction_sha256": result["location_correction_sha256"]},
                  "files": dict(freeze["files"]), "status": PASS, "result": result,
                  "authority": "the gate's exit status is authoritative; this record is valid only for a FROZEN gate"}
        data = (json.dumps(record, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("ascii")
        # Written LAST, directly under its final name (O_EXCL: an existing file is refused, never replaced), and
        # verified through its creating descriptor like every copy (_write_exclusive raises unless the read-back
        # equals data, so rec_sha is the digest of the record bytes).
        rec_sha = _write_exclusive(d / RECORD_NAME, data)
        freeze["files"][RECORD_NAME] = rec_sha
    except Exception as exc:  # noqa: BLE001
        freeze.update(status=FREEZE_FAILED, detail=f"freeze write failed ({type(exc).__name__}: {exc}); the partial "
                                                    "freeze dir is left in place and is NOT a frozen candidate")
        return out
    freeze["status"] = FROZEN
    out.update(status=PASS, record=record)
    return out


def format_text(result: dict) -> str:
    """Human-readable listing; keys and details are printed with ascii() (escaped repr), so a key can neither forge or
    split a line nor fail to encode on a narrow console codec."""
    lines = [f"S8 intake contract: {result['status']}"]
    for d in result["details"]:
        lines.append(f"  {ascii(d)}")
    for r in result["stations"]:
        if r["resolution"] == INTAKE_LOCATION_UNRESOLVED:
            lines.append(f"  {INTAKE_LOCATION_UNRESOLVED} station_key={ascii(r['station_key'])} "
                         f"reasons={','.join(r['reasons'])} events={','.join(map(ascii, r['events'])) or '-'}")
        else:
            lines.append(f"  ok station_key={ascii(r['station_key'])} resolution={r['resolution']}")
    if result["status"] != PASS:
        lines.append(f"  reasons={','.join(result['reasons'])}; unresolved stations: {len(result['unresolved'])}; "
                     "the candidate must NOT be frozen")
    return "\n".join(lines)


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--interchange", required=True, type=pathlib.Path)
    ap.add_argument("--manifest", required=True, type=pathlib.Path)
    ap.add_argument("--location-correction", type=pathlib.Path,
                    help="binding file pinned by manifest.location_correction.sha256 (required when pinned)")
    ap.add_argument("--json", action="store_true", help="print the full result (and freeze outcome) as JSON")
    ap.add_argument("--freeze-dir", type=pathlib.Path,
                    help="freeze gate: on PASS create this NEW directory (one mkdir) holding exclusive copies of the "
                         "inputs and the freeze record; on FAIL create nothing; an existing path is refused")
    args = ap.parse_args(argv)
    gate = None
    try:
        raw_i = args.interchange.read_bytes()
        raw_m = args.manifest.read_bytes()
        raw_c = args.location_correction.read_bytes() if args.location_correction is not None else None
    except OSError as exc:
        result = _empty_result()
        result["reasons"].append(MALFORMED_INPUT)
        result["details"].append(_detail(MALFORMED_INPUT, exc))
    else:
        if args.freeze_dir is not None:
            gate = freeze_candidate(raw_i, raw_m, raw_c, args.freeze_dir)
            result = gate["result"]
        else:
            result = check_intake(raw_i, raw_m, raw_c)
    if args.json:
        print(json.dumps(gate if gate is not None else result, sort_keys=True, indent=2))
    else:
        print(format_text(result))
        if gate is not None:
            print(f"  freeze: {gate['freeze']['status']} dir={ascii(gate['freeze']['dir'])}")
    if result["status"] != PASS:
        print(f"INTAKE FAIL: {','.join(result['reasons'])}; unresolved stations: "
              f"{','.join(map(ascii, result['unresolved'])) or '-'}; nothing frozen", file=sys.stderr)
        return 1
    if gate is not None and gate["freeze"]["status"] != FROZEN:
        print(f"FREEZE FAIL ({gate['freeze']['status']}): {ascii(gate['freeze']['detail'])}", file=sys.stderr)
        return 3
    if gate is not None:
        print(f"FROZEN: {ascii(gate['freeze']['dir'])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
