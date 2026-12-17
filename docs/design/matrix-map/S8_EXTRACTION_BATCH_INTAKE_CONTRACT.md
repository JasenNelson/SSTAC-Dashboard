# S8 extraction-batch intake contract (pre-freeze location gate)

**Lifecycle:** REFERENCE (registered in `docs/_meta/docs-manifest.json` as
`matrixmap.s8_extraction_batch_intake_contract`). Owner-ordered post-D reproducibility closeout item,
written 2026-12-17. Not a status page: current S8 lane status is `docs/MATRIX_OPTIONS_STATUS.md`
section 1.6, and global status is `docs/INDEX.md`.
**Implementation:** `scripts/matrix-map/s8_intake/s8_intake_contract.py`
**Regression fixture and tests:** `scripts/matrix-map/s8_intake/fixtures/`,
`scripts/matrix-map/s8_intake/test_s8_intake_contract.py`
**ASCII:** plain ASCII only (code point <= 127).

---

## 1. Purpose

Every sample in an S8 extraction batch must arrive at candidate freeze with a known location
status. This contract provides a mechanical, visible gate that fails a batch BEFORE it is frozen,
instead of something discovered after a load. This holds for a candidate frozen through the gate
(section 5). Nothing downstream yet refuses a candidate frozen some other way (section 5, "Not enforced
downstream").

It is a pre-freeze intake gate only. It does not change the S8 loader or its write path:
`scripts/matrix-map/s8/s8_load_plan.py` and `scripts/matrix-map/s8/s8_aquatic_load.py` are unchanged,
and the intake module loads `s8_load_plan.py` read-only from that folder by explicit file path under a
private module name (it is not copied, and neither `sys.path` nor a preloaded `s8_load_plan` module is
used). The intake code itself writes only the freeze directory of section 5, and only on PASS.

Python can also write cached bytecode when it imports the planner, unless it runs with `-B` or a
`pycache_prefix`. If a matching `__pycache__` exists, Python runs that bytecode, while the freeze
record hashes only the source. The loader shares this exposure, and `verify_code_identity` tolerates
`__pycache__`. The documented command therefore uses `-B`, and S8 wrappers follow the
empty-`pycache_prefix` rule in `docs/LESSONS.md`.

The intake work lives in the sibling folder `scripts/matrix-map/s8_intake/`, never in
`scripts/matrix-map/s8/`: the loader's code-identity check (`verify_code_identity` in
`s8_aquatic_load.py`) refuses to run when the loader folder holds any entry absent from the commit
pinned by `manifest.loader_git_sha`. Keeping the intake files out of that folder leaves the loader
folder exactly as reviewed, so existing pins stay valid.

## 2. The incident this closes (generic description)

An extraction batch was frozen whose stations carried no location binding of any kind: no station
coordinates, no approved source-to-registry-to-site binding and no recorded decision that they are
unlocated. Nothing failed. The batch was loaded, and its stations were stored as unlocated by the
loader's default. The location was corrected later by a separate, hash-pinned site-centroid
correction and its own reviewed correction write.

The data ended correct, but the gap was silent: a missing binding and a deliberate "unlocated"
decision looked the same at freeze time. This contract makes the two distinguishable and makes the
missing case fail before freeze.

## 3. The rule

Every station of an extraction batch, and so every sample event under it, must resolve to EXACTLY
ONE of:

- **(a) AUTHENTICATED_COORDINATES** - authenticated station coordinates: coordinates, a precision
  and a provenance reference.
- **(b) APPROVED_CENTROID_BINDING** - an approved source-to-registry-to-site centroid binding: a pinned
  binding record (sha256 + ref), the registry/site id, a precision class and provenance.
- **(c) UNLOCATED_DISPOSITION** - an explicit, evidence-backed UNLOCATED disposition: a disposition
  reference and an evidence reference.

Anything else is **INTAKE_LOCATION_UNRESOLVED**. One unresolved station fails the whole batch, and
the result lists every unresolved station. A station that claims more than one resolution is also
unresolved (MULTIPLE_RESOLUTIONS): "exactly one" is part of the rule.

## 4. Field shapes

The interchange is the held staging interchange (`s8-held-staging-interchange/v1`); the manifest is the
operator manifest (`s8-load-manifest/v2`). Both are parsed and validated by the loader's own functions
(`loads_strict`, `validate_export`, `validate_manifest`), so strict JSON, hold flags, placeholder and
draft-status refusals apply unchanged. The values below are synthetic.

Every `station_key` and `event_key` (and each event's `station_key`) must be a non-blank JSON string;
anything else is MALFORMED_INPUT. The loader's validator accepts any non-empty scalar, but an integer
`7` and a string `"7"` would then collide where the check matches bindings to stations, so a binding
validated for one station could be credited to another. `source_document.sha256` must be a 64-character
lowercase-hex JSON string. The loader's validator also accepts a 64-digit JSON integer there; the intake
check refuses it as MALFORMED_INPUT.

### 4.1 (a) Authenticated coordinates - on the interchange station

```json
{"station_key": "ST-1", "station_label": "Synthetic station 1",
 "location": {"state": "located", "coordinates": [-101.0, 46.0], "srid": 4326,
              "precision": "SYNTHETIC_SURVEYED_10M", "provenance_ref": "SYN-COORD-AUTH-1"}}
```

- `coordinates`: `[longitude, latitude]`, two finite JSON floats, longitude -180..180, latitude
  -90..90 (the same float rule as the pinned centroid binding: an integer pair is refused).
- `srid`: the integer 4326.
- `precision` and `provenance_ref`: non-blank strings.

### 4.2 (b) Approved centroid binding - the existing pinned location correction

```json
"location_correction": {"sha256": "<64 lowercase hex of the binding file>", "ref": "SYN-LOC-1:BINDING"}
```

The manifest pin plus its binding file (`aquatic-s8-location-evidence-correction-v1`, verdict
`SUPPORTED_RETAINED_REGISTRY_SITE_CENTROID_BINDING`) IS form (b). The intake check does not re-implement
it: it calls `s8_load_plan.location_expectations`, the same validation the loader runs, which requires
the file bytes to match the pinned sha256, the file reference to equal the pinned ref, the DRA id and
registry site id to match the manifest, and every station binding to carry the located,
`APPROXIMATE_SITE_CENTROID`, medium-tier `bc_csr_centroid` precision class (SRID 4326) at that site and a
non-blank `provenance_note`. A binding overlays only an interchange station whose state is `unlocated`.
If the pin or file is rejected, nothing is bound, LOCATION_BINDING_REJECTED fails the batch, and the
stations that relied on it are listed as unresolved.

### 4.3 (c) Evidence-backed unlocated disposition - on the interchange station

```json
{"station_key": "ST-3", "station_label": "Synthetic station 3",
 "location": {"state": "unlocated",
              "unlocated_disposition": {"disposition_ref": "SYN-UNLOC-DISP-1",
                                        "evidence_ref": "SYN-UNLOC-EVID-1"}}}
```

Both references are non-blank strings. A bare `{"state": "unlocated"}` with no binding and no
disposition is exactly the incident shape and is INTAKE_LOCATION_UNRESOLVED.

Because (a) and (c) live in the interchange, they are bound into the manifest's `export_sha256` and from
there into the plan hash; (b) is bound by its own pin. The check also refuses an interchange whose
bytes the manifest does not pin (INTERCHANGE_SHA_MISMATCH).

### 4.4 What the check does and does not verify for (a) and (c)

For forms (a) and (c) the check verifies shape and PRESENCE only: coordinates, SRID and non-blank
`precision` / `provenance_ref` for (a), and non-blank `disposition_ref` / `evidence_ref` for (c). It
does not resolve or verify those references. There is no precision-class vocabulary, so any non-blank
precision string is accepted. "Authenticated" in (a) rests only on the interchange bytes being pinned by
the manifest's `export_sha256` (and on the interchange's own extraction approvals). It is not a separate
verifiable record like the form (b) binding file. Form (b) is the only form whose content is checked
against a separately pinned record.

## 5. Where the check runs

- **Freeze gate (fail before freeze).** The gate in `s8_intake_contract.py` performs the freeze
  itself:

  ```
  python -I -B scripts/matrix-map/s8_intake/s8_intake_contract.py --interchange <file> --manifest <file>
         [--location-correction <file>] --freeze-dir <new directory> [--json]
  ```

  **Input snapshot.** Each input must be `bytes` or `bytearray`; `str`, `memoryview` and every other
  type are refused as MALFORMED_INPUT. On entry the gate converts each input ONCE to an immutable
  `bytes` snapshot and uses only those snapshots for the check, the digests, the copies and the
  record. A caller that later mutates its `bytearray` cannot change what was checked or what is
  frozen. The CLI reads each file exactly once.

  Then:
  - **FAIL:** nothing is created (no directory, no file).
  - **PASS:** the steps run in this order.
    1. The gate hashes its own check code (the intake module and `s8_load_plan.py`).
    2. It inspects the leaf path `<new directory>` once and refuses it if anything exists there
       (`lexists`/`lstat`; a reparse point is reported as such).
    3. It creates the directory with a single `mkdir`, so a missing parent is not created.
    4. It runs one `lstat` on the new leaf, which must be a plain directory and not a reparse point.
       Parent components are NOT checked: a junction or symlink in a parent is followed, and the leaf
       is not re-checked before each write.
    5. It writes the files below. Each is created with `O_CREAT|O_EXCL` (opened read-write), so an
       existing file is refused, never overwritten. Each is then verified through the SAME descriptor
       it was created with: write everything, `fsync`, seek to 0, read back, and compare the sha256.
       Then, still before that descriptor is closed, an identity check runs: `os.stat(path,
       follow_symlinks=False)` must show a regular file with the same `st_dev` and `st_ino` as
       `os.fstat` of the descriptor. Any mismatch or stat error is `FREEZE_FAILED`. No file is
       reopened by path after it is created. Each create re-resolves the directory by name (there is
       no directory descriptor); that is covered per file by the identity check and, afterwards, by
       the consumer re-hash rule. A replacement made after a file's identity check is the documented
       post-verification residual, which the consumer re-hash rule handles. The files are:
       - `interchange.json`, `manifest.json` and, when given, `location_correction.json`: the
         snapshot bytes. Each copy's read-back sha256 must equal BOTH the bytes written and the digest
         the check recorded for that input (`interchange_sha256`, `manifest_sha256`,
         `location_correction_sha256` in the result). Any mismatch is `FREEZE_FAILED`.
       - LAST, `freeze_record.json` (`s8-intake-freeze-record/v2`), written directly under that name.
         It holds the input sha256s, the sha256 of each frozen copy, the full PASS result,
         `check_version`, the check-code sha256s and an `authority` note.
       - `check_code_sha256` hashes the intake module and `s8_load_plan.py` as they are on disk at
         freeze time. For the CLI, import and freeze are moments apart. A long-running in-process
         caller could have loaded different code before those files changed on disk.
  - **Anything fails after the mkdir:** the gate reports `FREEZE_FAILED` and exits 3. It leaves the
    partial directory, and whatever was written, in place. A `FREEZE_FAILED` run may leave no record,
    a partial record, or even a complete, parseable `freeze_record.json` whose listed hashes all
    re-check. The last happens when the record was fully written and a later step (`fsync`, the
    read-back or the identity check) failed. Only the exit status distinguishes that directory from a
    frozen one, and the exit status is authoritative.
  - **No removal of any kind.** The gate never deletes, renames, links, replaces or overwrites
    anything.
  - **Authority.** The gate's exit status (and the `status` returned in-process) is authoritative. A
    directory whose freeze reported `FREEZE_FAILED` is not a frozen candidate, whatever files it holds,
    even if a `freeze_record.json` exists. Any consumer of a frozen directory must re-hash every file
    the record lists and refuse on any mismatch, a missing file or an unparseable record.
  - **Filesystem.** `--freeze-dir` needs an ordinary local filesystem: exclusive create, `fsync`, and
    read-back through the same descriptor.

  Exit codes:
  - 0: PASS, and with `--freeze-dir` the freeze completed (`FROZEN`).
  - 1: check FAIL. Every unresolved station is on stdout, a one-line `INTAKE FAIL ... nothing frozen`
    is on stderr, and nothing is created. Keys and details are printed with `ascii()`, so the text
    output is pure ASCII.
  - 3: the check passed but the freeze did not complete. Either it was refused (`FREEZE_REFUSED`,
    nothing created) because the path exists, the `freeze_dir` argument is not a path (in-process
    callers only), the `mkdir` failed with an OS error (for example a missing parent or no permission),
    or the check code could not be hashed. Or it failed
    (`FREEZE_FAILED`): the leaf could not be inspected, or the `mkdir` raised a non-OS error (nothing
    created), or any step after the `mkdir` failed (partial directory left in place).
  - 2: usage error.

  In-process callers use `freeze_candidate(interchange, manifest, correction_or_None, dir)`, which
  returns `status`, `result`, `freeze` and `record`; `status` is PASS only when the freeze completed.
  `check_intake(...)` runs the check alone, with the same snapshot rule. `check_intake` never
  raises: any exception inside the check becomes FAIL with MALFORMED_INPUT.
- **Check only.** Without `--freeze-dir` the command only reports PASS or FAIL (exit 0 / 1) and creates
  nothing. Exit 0 without `--freeze-dir` does NOT mean frozen.
- **Not enforced downstream (stated plainly).** Nothing downstream yet refuses a candidate that was
  not frozen through this gate. The candidate builder is outside this repository: it must freeze only
  by calling this gate, then use the frozen copies, but this repository does not contain or modify that
  builder, and nothing here shows it calls the gate. The loader (`s8_aquatic_load.py`) does not check
  for a freeze record either.
- **Owner decision (recorded, not implemented).** Making the loader refuse a candidate without a
  matching freeze record would change the S8 write path. By owner rule, any change to its connection,
  transaction, overlap, apply or postflight behaviour needs renewed rehearsal and review. Whether and
  when to make that change is an owner decision. This closeout leaves the loader byte-identical.
- **Not a loader change.** The loader keeps its existing behaviour (stations inserted `unlocated`, a
  pinned correction changes only the expected live identity, interchange-located stations deferred as
  A2a out of scope). An intake PASS therefore does not mean "loadable": a station resolved by (a) is
  still deferred by the current loader, and every other loader refusal still applies.
- **No approval implied.** A PASS says only that every station has exactly one well-formed location
  resolution. It grants no load permission, no release and no scientific acceptance.

## 6. Result and reason codes

Result schema `s8-intake-contract-result/v1`: `status`, `check_version`, batch `reasons`, `details`,
`interchange_sha256`, `manifest_sha256`, `location_correction_sha256` (digests of the snapshots
checked; null when not computed), per-station `stations[]` (`station_key`, `events`, `claims`, `resolution`,
`reasons`, and the resolution's refs), `unresolved` (station keys) and `counts`. Every key is always
present. For malformed or unreadable input, `stations` and `unresolved` are empty and every `counts`
value is 0.

| Level | Code | Meaning |
|---|---|---|
| batch | INTAKE_LOCATION_UNRESOLVED | at least one station is unresolved (all are listed) |
| batch | LOCATION_BINDING_REJECTED | the pinned binding or its file was refused by `location_expectations` (includes pin without file and file without pin) |
| batch | INTERCHANGE_SHA_MISMATCH | `manifest.export_sha256` does not pin the interchange bytes checked |
| batch | MALFORMED_INPUT | not bytes, unreadable, not strict JSON, not an object, refused by `validate_export` / `validate_manifest`, a station/event key that is not a non-blank string, a `source_document.sha256` that is not a 64-lowercase-hex string, or any other exception inside the check; no station is evaluated |
| batch | NO_STATIONS | the batch has no stations |
| station | NO_LOCATION_RESOLUTION | none of (a), (b), (c) - the incident shape |
| station | MULTIPLE_RESOLUTIONS | more than one of (a), (b), (c) |
| station | COORDINATES_INVALID, SRID_INVALID, PRECISION_MISSING, PROVENANCE_REF_MISSING | (a) incomplete |
| station | DISPOSITION_INVALID, DISPOSITION_REF_MISSING, EVIDENCE_REF_MISSING | (c) incomplete |

## 7. Regression fixture

`scripts/matrix-map/s8_intake/fixtures/` (synthetic only; byte-exact, so `.gitattributes` marks the
folder `-text`):

- `incident_interchange.json` + `incident_manifest.json` - the incident shape (three stations,
  all unlocated, no binding, no disposition). Must FAIL listing all three.
- `resolved_interchange.json` + `resolved_manifest.json` + `resolved_location_correction.json` - one
  station per resolution (a), (b), (c). Must PASS.

`test_s8_intake_contract.py` (stdlib unittest) covers the incident shape, each resolution alone,
binding without precision or provenance, binding sha mismatch, pin/file pairing, disposition without
evidence or disposition ref, incomplete authenticated coordinates, a mixed batch naming only its one
unresolved station, ambiguous claims, malformed input, an unpinned interchange, an empty batch,
non-string and mixed-type station/event keys (including an int `7` / str `"7"` pair that would
otherwise borrow a binding), the planner loaded by path (a preloaded permissive fake is ignored; any
other planner path is refused), a 64-digit JSON integer `source_document.sha256`, an internal
exception (it becomes MALFORMED_INPUT), an `unlocated` station carrying coordinates but no disposition,
ASCII-escaped keys in the text output (including a non-ASCII key), and the freeze gate:
- PASS creates exactly the input copies and the record, with matching sha256s;
- FAIL creates nothing;
- an existing path is refused and left untouched, and a leaf directory junction is refused as a
  reparse point with its target untouched (Windows; the junction is created with `mklink /J`, which
  needs no admin rights);
- a missing parent is refused and creates nothing;
- a non-OS `mkdir` error (an embedded NUL) and a leaf-inspection race are both `FREEZE_FAILED`, not a
  traceback;
- a failed write exits non-zero and leaves the partial directory;
- a copy that does not hash to the checked digest is `FREEZE_FAILED`;
- a `bytearray` mutated by the caller during the freeze never gets its unchecked bytes frozen;
- non-bytes inputs are refused;
- a record write failure is `FREEZE_FAILED` (exit 3) and removes nothing. A failure after a complete
  record was written leaves a parseable record whose hashes re-check, and the run is still
  `FREEZE_FAILED`;
- a foreign `freeze_record.json` present before the record write is refused (exit 3) and left
  byte-identical;
- the read-back goes through the creating descriptor. Between write and read-back the test tries to
  swap the file at that path, and traps any reopen by name via `open`, `io.open`, `os.open`,
  `Path.open` or `Path.read_bytes`. If the swap succeeds (POSIX), the run must be `FREEZE_FAILED`; if
  it is refused (Windows), the gate finishes `FROZEN` with its own bytes;
- the identity check is platform-independent: `os.stat` patched to report another inode, or a
  non-regular file, for that path gives `FREEZE_FAILED`;
- a full freeze calls no `os.unlink`, `os.remove`, `os.rename`, `os.replace`, `os.link` or `os.rmdir`;
- a non-path `freeze_dir`, or one whose `str()` raises, from an in-process caller is refused cleanly;
- a check-code hash failure exits 3 and creates nothing;
- the CLI exit codes.

Extra cases are built from in-test dictionaries, not new fixture files. Each failing case has a
passing control.

## 8. Out of scope

- No database access, no Supabase, no change to the loader, the correction write or any migration.
  The intake code writes only the freeze directory of section 5, and only on PASS.
- No coordinates are inferred, geocoded or defaulted: the check only reads what the batch declares.
- The out-of-repo candidate builder must freeze through this gate (section 5). Wiring it is not done
  here and is not claimed.
- The loader does not refuse a candidate without a freeze record. Adding that refusal is a write-path
  change, left to an owner decision (section 5).
